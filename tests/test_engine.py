import tempfile
import unittest
from pathlib import Path
from unittest import mock

from solus.config import RuntimeSettings, SolusConfig, discover_litert_models
from solus.engine.litert_engine import LiteRTEngine
from solus.engine.registry import available_engines, create_engine, register_engine


class FakeBackend:
    @staticmethod
    def GPU():
        return "GPU_OBJ"

    @staticmethod
    def CPU():
        return "CPU_OBJ"


class FakeConversation:
    def __init__(self, messages=None):
        self.messages = messages or []

    def send_message_async(self, prompt):
        yield {"content": "Halo "}
        yield {"content": f"Partner ({prompt})"}


class FakeEngineInstance:
    def __init__(self, model_path, **kwargs):
        self.model_path = model_path
        self.kwargs = kwargs
        self.closed = False
        self.created_convs = []

    def create_conversation(self, **kwargs):
        conv = FakeConversation(kwargs.get("messages"))
        self.created_convs.append(conv)
        return conv

    def close(self):
        self.closed = True


class FakeSDK:
    Backend = FakeBackend
    Engine = FakeEngineInstance


class TestEngineAndConfig(unittest.TestCase):
    def test_discover_litert_models_deduplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            d1 = base / "models"
            d2 = base / "extra"
            d1.mkdir()
            d2.mkdir()
            (d1 / "gemma-4-E2B-it.litertlm").write_bytes(b"123456")
            (d2 / "gemma-4-E2B-it.litertlm").write_bytes(b"123456")
            (d2 / "ignore.gguf").write_bytes(b"999")

            cfg = SolusConfig(base_dir=base)
            with mock.patch.dict("os.environ", {"SOLUS_MODEL_DIRS": f"{d1}:{d2}"}):
                found = discover_litert_models(cfg)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["id"], "gemma-4-E2B-it")

    def test_settings_normalization_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            st = RuntimeSettings(engine="unknown", backend="gpu", max_num_tokens=100, cpu_threads=99)
            saved = cfg.save_settings(st)
            self.assertEqual(saved.engine, "litert")
            self.assertEqual(saved.max_num_tokens, 512)
            self.assertEqual(saved.cpu_threads, 16)
            reloaded = cfg.load_settings()
            self.assertEqual(reloaded.backend, "gpu")

    def test_registry_supports_custom_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            self.assertIn("litert", available_engines())
            self.assertIn("openai", available_engines())

            dummy_obj = object()
            register_engine("dummy_test", lambda c, s: dummy_obj)
            self.assertIs(create_engine(cfg, RuntimeSettings(engine="dummy_test")), dummy_obj)

    def test_litert_engine_load_and_stream_with_mock_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = SolusConfig(base_dir=base)
            cfg.ensure_dirs()
            model_file = cfg.models_dir / "gemma-4-E2B-it.litertlm"
            model_file.write_bytes(b"fake-model")

            st = RuntimeSettings(engine="litert", model_path=str(model_file), backend="gpu", cache="disk")
            engine = LiteRTEngine(cfg, st)
            with mock.patch("solus.engine.litert_engine.importlib.import_module", return_value=FakeSDK):
                status = engine.load()
                self.assertTrue(status.online)
                self.assertEqual(status.backend, "gpu")
                chunks = list(engine.stream_chat([{"role": "system", "content": "Halo"}, {"role": "user", "content": "tes"}]))
                self.assertEqual("".join(chunks), "Halo Partner (tes)")
                engine.unload()
                self.assertIsNone(engine._engine)


    def test_vision_off_ignores_images_and_notifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = SolusConfig(base_dir=base)
            cfg.ensure_dirs()
            model_file = cfg.models_dir / "gemma-4-E2B-it.litertlm"
            model_file.write_bytes(b"fake-model")
            img_file = base / "foto.png"
            img_file.write_bytes(b"fake-png")

            st = RuntimeSettings(engine="litert", model_path=str(model_file), vision_enabled=False)
            engine = LiteRTEngine(cfg, st)
            with mock.patch("solus.engine.litert_engine.importlib.import_module", return_value=FakeSDK):
                out = "".join(
                    engine.stream_chat(
                        [{"role": "user", "content": "apa isi foto ini?"}],
                        images=[str(img_file)],
                        session_id="s-vis",
                    )
                )
            self.assertIn("Vision nonaktif", out)
            self.assertIn("diabaikan", out)
            self.assertNotIn("vision_backend", engine._engine.kwargs)
            self.assertNotIn("max_num_images", engine._engine.kwargs)
            self.assertIn("apa isi foto ini?", out)

    def test_active_conv_resets_and_trims_when_over_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = SolusConfig(base_dir=base)
            cfg.ensure_dirs()
            model_file = cfg.models_dir / "gemma-4-E2B-it.litertlm"
            model_file.write_bytes(b"fake-model")

            st = RuntimeSettings(
                engine="litert",
                model_path=str(model_file),
                max_num_tokens=4096,
                max_tokens=512,
                vision_enabled=False,
            )
            engine = LiteRTEngine(cfg, st)
            with mock.patch("solus.engine.litert_engine.importlib.import_module", return_value=FakeSDK):
                list(engine.stream_chat(
                    [{"role": "system", "content": "SYS"}, {"role": "user", "content": "halo"}],
                    max_tokens=512,
                    session_id="s-ctx",
                ))
                self.assertEqual(len(engine._engine.created_convs), 1)
                first_conv = engine._active_conv

                list(engine.stream_chat(
                    [{"role": "system", "content": "SYS"}, {"role": "user", "content": "halo"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "lanjut"}],
                    max_tokens=512,
                    session_id="s-ctx",
                ))
                self.assertEqual(len(engine._engine.created_convs), 1)
                self.assertIs(engine._active_conv, first_conv)

                old_msg = "LAMA_" + ("x" * 3500)
                mid_msg = "TENGAH_" + ("y" * 2000)
                new_msg = "BARU_" + ("z" * 400)
                engine._active_conv_chars = engine._conv_char_budget(512)
                list(engine.stream_chat(
                    [
                        {"role": "system", "content": "SYS"},
                        {"role": "user", "content": old_msg},
                        {"role": "assistant", "content": mid_msg},
                        {"role": "user", "content": new_msg},
                        {"role": "user", "content": "pertanyaan terakhir"},
                    ],
                    max_tokens=512,
                    session_id="s-ctx",
                ))
                self.assertEqual(len(engine._engine.created_convs), 2)
                rebuilt_msgs = engine._engine.created_convs[1].messages
                contents = [m["content"] for m in rebuilt_msgs]
                self.assertEqual(contents[0], "SYS")
                self.assertIn(new_msg, contents)
                self.assertNotIn(old_msg, contents)
                self.assertLessEqual(engine._active_conv_chars, engine._conv_char_budget(512))

    def test_cli_vision_and_tool_slash_commands(self):
        from solus.ui.commands import handle_slash_command

        class DummyApp:
            def __init__(self):
                self.settings = RuntimeSettings(vision_enabled=False, tools_enabled=False)
                self.patches = []

            def apply_settings(self, patch):
                self.patches.append(patch)
                for k, v in patch.items():
                    setattr(self.settings, k, v)
                return self.settings

        app = DummyApp()
        r = handle_slash_command("/vision", app, "s1")
        self.assertTrue(r.handled)
        self.assertIn("OFF", r.output)
        r = handle_slash_command("/vision on", app, "s1")
        self.assertTrue(app.settings.vision_enabled)
        self.assertIn("ON", r.output)
        r = handle_slash_command("/vision off", app, "s1")
        self.assertFalse(app.settings.vision_enabled)

        r = handle_slash_command("/tool", app, "s1")
        self.assertTrue(r.handled)
        self.assertIn("OFF", r.output)
        r = handle_slash_command("/tool on", app, "s1")
        self.assertTrue(app.settings.tools_enabled)
        self.assertIn("ON", r.output)
        r = handle_slash_command("/tool off", app, "s1")
        self.assertFalse(app.settings.tools_enabled)


if __name__ == "__main__":
    unittest.main()
