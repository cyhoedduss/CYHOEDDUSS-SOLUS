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

    def create_conversation(self, **kwargs):
        return FakeConversation(kwargs.get("messages"))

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


if __name__ == "__main__":
    unittest.main()
