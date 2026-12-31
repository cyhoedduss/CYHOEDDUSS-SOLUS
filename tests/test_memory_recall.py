import tempfile
import unittest
from pathlib import Path

from solus.chat.service import ChatService
from solus.config import DEFAULT_PERSONA_PROMPT, RuntimeSettings, SolusConfig
from solus.engine.base import BaseEngine, EngineStatus
from solus.memory.store import SolusStore


class _MockEngine(BaseEngine):
    engine_name = "mock"

    def status(self):
        return EngineStatus(online=True, engine="mock", backend="test", model="mock-model")

    def load(self):
        return self.status()

    def unload(self):
        pass

    def list_models(self):
        return []

    def stream_chat(self, messages, *, max_tokens=512, temperature=0.7, tools=None, images=None, cancel_check=None):
        yield "ok"


class TestMemoryRecallAndPersona(unittest.TestCase):
    def test_recall_ignores_common_words_fts_and_like(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SolusStore(Path(tmp) / "a.db")
            try:
                store.add_memory("Saya suka kopi tanpa gula")
                # FTS5 aktif
                self.assertEqual(store.search_memories("Saya punya 50 ribu, beli 3 barang. Sisa berapa?"), [])
                self.assertEqual(store.search_memories("saya yang di"), [])
                self.assertTrue(store.search_memories("kopi apa"))
                # Fallback LIKE (per token, bukan frasa mentah)
                store._fts_enabled = False
                self.assertEqual(store.search_memories("saya"), [])
                self.assertEqual(store.search_memories("Saya punya 50 ribu, beli 3 barang. Sisa berapa?"), [])
                self.assertTrue(store.search_memories("kopi apa"))
            finally:
                store.close()

    def test_build_messages_separates_background_note_and_persona_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(base_dir=Path(tmp))
            store = SolusStore(cfg.db_path)
            try:
                store.add_memory("Saya suka kopi tanpa gula")
                svc = ChatService(cfg, store, _MockEngine(), RuntimeSettings(tools_enabled=False))
                sess = store.create_session("Sesi")
                msgs, _ = svc.build_messages(sess["id"], "rekomendasi kopi pagi")
                user_msg = msgs[-1]["content"]
                self.assertIn("Catatan latar tentang pengguna (pakai hanya jika relevan):", user_msg)
                self.assertIn("\n---\nPesan pengguna:\n", user_msg)
                self.assertIn("tanpa tabel atau format rumit", DEFAULT_PERSONA_PROMPT)
                self.assertIn("Untuk hitungan, tulis langkahnya", DEFAULT_PERSONA_PROMPT)
                self.assertIn("Jika tidak tahu atau tidak yakin", DEFAULT_PERSONA_PROMPT)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
