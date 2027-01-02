import tempfile
import unittest
from pathlib import Path

from solus.chat.service import ChatService
from solus.config import DEFAULT_PERSONA_PROMPT, RuntimeSettings, SolusConfig
from solus.engine.base import BaseEngine, EngineStatus
from solus.memory.store import SolusStore


class MockEngine(BaseEngine):
    engine_name = "mock"

    def status(self):
        return EngineStatus(online=True, engine="mock", backend="test", model="mock-model")

    def load(self):
        return self.status()

    def unload(self):
        pass

    def list_models(self):
        return [{"id": "mock-model", "name": "mock-model.litertlm", "path": "", "size_gb": 2.5}]

    def stream_chat(self, messages, *, max_tokens=512, temperature=0.7, tools=None, images=None, cancel_check=None):
        self.last_messages = messages
        self.last_tools = tools
        yield "Jawaban "
        yield "mock."


class TestMemoryAndChat(unittest.TestCase):
    def test_store_crud_and_fts_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SolusStore(Path(tmp) / "solus.db")
            sess = store.create_session("Tes")
            store.add_message(sess["id"], "user", "halo")
            self.assertEqual(len(store.list_messages(sess["id"])), 1)

            mem = store.add_memory("HP utama memakai Helio G99 dan Mali-G57", "perangkat")
            hits = store.search_memories("Helio G99")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["id"], mem["id"])
            self.assertTrue(store.delete_memory(mem["id"]))

            store.close()

    def test_chat_service_uses_clean_persona_and_quick_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            store = SolusStore(cfg.db_path)
            eng = MockEngine()
            svc = ChatService(cfg, store, eng, RuntimeSettings())

            self.assertNotIn("JANGAN gunakan 'Saya'", DEFAULT_PERSONA_PROMPT)
            qa = svc.maybe_quick_action("/ingat suka kopi hitam")
            self.assertTrue(qa.handled)
            self.assertEqual(len(store.list_memories()), 1)
            self.assertTrue(svc.maybe_quick_action("/catat tes").handled)
            self.assertFalse(svc.maybe_quick_action("/ingatkan tes").handled)

            sess = store.create_session("Sesi Baru")
            recalled, stream = svc.stream_turn(sess["id"], "apa minum kesukaan kopi?")
            self.assertEqual("".join(stream), "Jawaban mock.")
            self.assertEqual(len(recalled), 1)
            self.assertIn("suka kopi hitam", eng.last_messages[-1]["content"])
            store.close()

    def test_system_prompt_date_always_on_and_web_rules_when_tools_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            store = SolusStore(cfg.db_path)
            eng = MockEngine()
            sess = store.create_session("Sesi")

            svc_off = ChatService(cfg, store, eng, RuntimeSettings(tools_enabled=False))
            msgs_off, _ = svc_off.build_messages(sess["id"], "besok hari apa?")
            sys_off = msgs_off[0]["content"]
            self.assertIn("Tanggal lokal:", sys_off)
            self.assertIn("Besok:", sys_off)
            self.assertNotIn("Aturan tool web:", sys_off)

            svc_on = ChatService(cfg, store, eng, RuntimeSettings(tools_enabled=True))
            msgs_on, _ = svc_on.build_messages(sess["id"], "berita hari ini")
            sys_on = msgs_on[0]["content"]
            self.assertIn("Tanggal lokal:", sys_on)
            self.assertIn("Aturan kerja saat menerima permintaan:", sys_on)
            self.assertIn("Waktu saat ini:", msgs_on[-1]["content"])
            self.assertIn("Besok:", msgs_on[-1]["content"])
            store.close()

    def test_store_list_messages_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SolusStore(Path(tmp) / "solus.db")
            sess = store.create_session("Panjang")
            for i in range(1, 11):
                store.add_message(sess["id"], "user", f"msg-{i}")
            latest = store.list_messages(sess["id"], limit=4)
            self.assertEqual([m["content"] for m in latest], ["msg-7", "msg-8", "msg-9", "msg-10"])
            older = store.list_messages(sess["id"], limit=4, before_id=latest[0]["id"])
            self.assertEqual([m["content"] for m in older], ["msg-3", "msg-4", "msg-5", "msg-6"])
            store.close()


    def test_intents_quick_actions_and_tool_scoping_wired(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            store = SolusStore(cfg.db_path)
            eng = MockEngine()
            svc = ChatService(cfg, store, eng, RuntimeSettings(tools_enabled=True))

            # Natural regex shortcuts (0-token) are active
            self.assertTrue(svc.maybe_quick_action("catat beli beras").handled)
            self.assertTrue(svc.maybe_quick_action("jam berapa sekarang?").handled)
            self.assertTrue(svc.maybe_quick_action("cek baterai").handled)
            self.assertTrue(svc.maybe_quick_action("daftar file di storage").handled)

            # /carikan must not be misread as /cari
            sess = store.create_session("Sesi Baru")
            _, stream = svc.stream_turn(sess["id"], "/carikan ide menu makan malam")
            self.assertEqual("".join(stream), "Jawaban mock.")
            self.assertEqual(eng.last_messages[-1]["content"].splitlines()[-1], "/carikan ide menu makan malam")

            # select_tools_for_message scopes tools for notes-only prompt
            _, stream_notes = svc.stream_turn(sess["id"], "tolong rapikan agenda rapat minggu depan")
            self.assertEqual("".join(stream_notes), "Jawaban mock.")
            tool_names = [t.__name__ for t in (eng.last_tools or [])]
            self.assertIn("read_notes", tool_names)
            self.assertNotIn("web_search", tool_names)
            store.close()


if __name__ == "__main__":
    unittest.main()
