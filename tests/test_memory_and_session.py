"""Unit tests for CYHOEDDUSS-SOLUS Stage 2 memory and 3-layer session context."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solus.config import SolusConfig
from solus.memory import MemoryStore
from solus.runtime import LocalLLMClient
from solus.session import ContextBuilder, SessionCompass, update_compass_and_memories


class TestMemoryStore(unittest.TestCase):
    def test_fts5_search_and_encrypted_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "solus.db"
            store = MemoryStore(db_path)

            store.upsert_memory("coffee_pref", "Partner suka kopi hitam tanpa gula", category="preference", importance=2)
            store.upsert_memory("name", "Pemilik dipanggil Partner", category="profile", importance=3)

            hits = store.search_memories("kopi tanpa gula", limit=3)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].key, "coffee_pref")

            store.upsert_memory("pets", "saya suka kucing dan anjing", category="personal", importance=2)
            pet_hits = store.search_memories("sebutkan hewan apa saja yang saya sukai", limit=3)
            self.assertTrue(any("kucing" in h.content for h in pet_hits))

            store.append_message("s1", "user", "Rahasia jadwal besok jam 8")
            store.append_message("s1", "assistant", "Baik, dicatat.")

            raw_conn = sqlite3.connect(str(db_path))
            raw_row = raw_conn.execute("SELECT content_enc FROM messages LIMIT 1").fetchone()
            raw_conn.close()
            self.assertIsNotNone(raw_row)
            self.assertNotIn("Rahasia jadwal", raw_row[0])

            recent = store.get_recent_messages("s1", limit=10)
            self.assertEqual(len(recent), 2)
            self.assertEqual(recent[0]["content"], "Rahasia jadwal besok jam 8")
            store.close()


    def test_memory_deduplication_and_negation_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "solus.db"
            store = MemoryStore(db_path)

            store.upsert_memory("k1", "saya suka kopi tanpa gula", category="personal", importance=2)
            store.upsert_memory("k2", "Saya sukai kopi tanpa gula.", category="personal", importance=2)
            store.upsert_memory("k3", "saya suka hewan kucing", category="personal", importance=2)
            store.upsert_memory("k4", "saya suka hewan kucing", category="preference", importance=2)
            store.upsert_memory("k5", "saya tidak suka anjing", category="personal", importance=2)
            store.upsert_memory("k6", "saya suka anjing", category="personal", importance=2)
            store.upsert_memory("k7", "Kucing dan anjing", category="personal", importance=2)
            store.upsert_memory("k8", "Saya suka kucing.", category="personal", importance=2)
            store.upsert_memory("k9", "saya suka kucing dan anjing", category="personal", importance=2)

            mems = store.list_memories(limit=50)
            self.assertEqual(len(mems), 4)
            store.close()

            # Simulate legacy duplicate rows already in DB, verify auto-cleanup on init
            raw = sqlite3.connect(str(db_path))
            raw.execute(
                "INSERT INTO owner_memories (category, key, content, importance, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("personal", "legacy_dup_1", "saya tidak suka anjing", 1, "2026-12-01T00:00:00+00:00"),
            )
            raw.execute(
                "INSERT INTO owner_memories (category, key, content, importance, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("preference", "legacy_dup_2", "aku suka kopi tanpa gula", 1, "2026-12-01T00:00:00+00:00"),
            )
            raw.commit()
            raw.close()

            reopened = MemoryStore(db_path)
            self.assertEqual(len(reopened.list_memories(limit=50)), 4)
            n1 = reopened.add_note("Catatan satu")
            self.assertEqual(n1, 1)
            reopened.mark_note_done(n1)
            n2 = reopened.add_note("Catatan baru setelah selesai")
            self.assertEqual(n2, 1)
            r1 = reopened.add_reminder("Rapat 1")
            self.assertEqual(r1, 1)
            reopened.delete_reminder(r1)
            r2 = reopened.add_reminder("Rapat baru")
            self.assertEqual(r2, 1)
            reopened.close()


    def test_concurrent_memory_store_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            errors: list[Exception] = []
            def worker(idx: int) -> None:
                try:
                    for j in range(10):
                        store.upsert_memory(f"k_{idx}_{j}", f"Fakta unik {idx}-{j}", category="personal")
                        store.append_message(f"s_{idx}", "user", f"Pesan {j}")
                        store.list_memories(limit=10)
                except Exception as exc:
                    errors.append(exc)
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
            for t in threads: t.start()
            for t in threads: t.join()
            self.assertEqual(errors, [])
            store.close()


class TestContextBuilderAndCompass(unittest.TestCase):
    def test_three_layer_prompt_assembly_and_window(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            store.upsert_memory("owner_name", "Pemilik dipanggil Partner", category="profile", importance=3)
            store.upsert_memory("work_stack", "Menggunakan Python di Termux Android", category="work", importance=2)

            for i in range(8):
                store.append_message("s2", "user", f"Pesan user {i}")
                store.append_message("s2", "assistant", f"Balasan {i}")

            compass = SessionCompass(
                topic="Merancang SOLUS offline",
                agreed_points=["Pakai Qwen3-1.7B", "Fokus obrolan lancar"],
                open_thread="Menyiapkan memori FTS5",
            )
            builder = ContextBuilder(store=store, window_turns=2)
            msgs = builder.build_messages(
                session_id="s2",
                user_text="Gimana cara optimasi Termux untuk Python?",
                compass=compass,
                now=datetime(2026, 12, 15, 13, 45),
            )

            self.assertEqual(msgs[0]["role"], "system")
            self.assertIn("Pemilik dipanggil Partner", msgs[0]["content"])
            self.assertEqual(len(msgs), 1 + 4 + 2)
            self.assertEqual(msgs[1]["content"], "Pesan user 6")

            dynamic_msg = msgs[-2]["content"]
            self.assertIn("[Waktu Lokal: 2026-12-15 13:45]", dynamic_msg)
            self.assertIn("Merancang SOLUS offline", dynamic_msg)
            self.assertIn("Termux Android", dynamic_msg)
            self.assertEqual(msgs[-1]["role"], "user")
            store.close()

    def test_update_compass_and_extract_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            store.ensure_session("s3")

            payload_json = {
                "topic": "Rencana olahraga pagi",
                "agreed_points": ["Lari 20 menit"],
                "open_thread": "Tentukan jam bangun",
                "new_memory": {
                    "key": "morning_run",
                    "category": "personal",
                    "content": "Partner ingin rutin lari pagi 20 menit",
                },
            }
            http = httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200,
                        json={"choices": [{"message": {"content": json.dumps(payload_json)}}]},
                    )
                )
            )
            client = LocalLLMClient(SolusConfig(), http_client=http)
            updated = update_compass_and_memories(
                client=client,
                store=store,
                session_id="s3",
                compass=SessionCompass(),
                user_text="Aku mau mulai lari pagi 20 menit",
                assistant_text="Bagus sekali, Partner! Jam berapa biasanya bangun?",
            )

            self.assertEqual(updated.topic, "Rencana olahraga pagi")
            hits = store.search_memories("lari pagi")
            self.assertEqual(len(hits), 1)
            self.assertIn("20 menit", hits[0].content)

            # Question without '?' (e.g. "jam berapa sekarang") must NEVER extract memory
            update_compass_and_memories(
                client=client,
                store=store,
                session_id="s3",
                compass=updated,
                user_text="jam berapa sekarang",
                assistant_text="Saat ini pukul 18.23, 15 Desember 2026.",
            )
            self.assertEqual(store.search_memories("18.23"), [])
            http.close()
            store.close()


    def test_supersede_and_distinct_preferences(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            store.upsert_memory(key="fav_1", content="Partner suka musik rock", category="preference")
            store.upsert_memory(key="fav_2", content="Partner suka musik dangdut", category="preference")
            store.upsert_memory(key="fav_3", content="Partner menyukai musik pop", category="preference")
            store.upsert_memory(key="fav_4", content="Partner menyukai musik rap", category="preference")
            items = store.list_memories(limit=10)
            self.assertEqual(len(items), 4)

            store.upsert_memory(key="kopi_1", content="Partner suka kopi", category="preference")
            store.upsert_memory(key="kopi_2", content="Partner sudah tidak suka kopi", category="preference")
            contents = [m.content for m in store.list_memories(limit=10)]
            self.assertNotIn("Partner suka kopi", contents)
            self.assertIn("Partner sudah tidak suka kopi", contents)

            from solus.session.compass import extract_auto_memory_fact
            self.assertEqual(extract_auto_memory_fact("saya juga suka musik dangdut"), "Partner suka musik dangdut")
            self.assertEqual(extract_auto_memory_fact("saya sudah tidak suka musik dangdut"), "Partner sudah tidak suka musik dangdut")

            store.upsert_memory(key="kota_1", content="Partner tinggal di Bandung", category="personal")
            store.upsert_memory(key="kota_2", content="Partner pindah ke Jakarta", category="personal")
            contents2 = [m.content for m in store.list_memories(limit=10)]
            self.assertIn("Partner pindah ke Jakarta", contents2)
            self.assertNotIn("Partner tinggal di Bandung", contents2)
            store.close()

    def test_cross_session_first_turn_and_active_session_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            store.ensure_session("s1", "Sesi Lama")
            store.update_compass("s1", {"topic": "Proyek SOLUS", "open_thread": "Optimasi memori"})
            store.ensure_session("s2", "Obrolan Baru")

            builder = ContextBuilder(store=store, window_turns=2)
            msgs_new = builder.build_messages("s2", "Halo selamat malam", SessionCompass())
            self.assertNotIn("[Sesi Sebelumnya:", msgs_new[-2]["content"])

            msgs_cont = builder.build_messages("s2", "Lanjutkan pembahasan kemarin", SessionCompass())
            self.assertIn("Proyek SOLUS", msgs_cont[-2]["content"])

            for i in range(6):
                role = "user" if i % 2 == 0 else "assistant"
                txt = "Kita bahas arsitektur database SQLite kemarin" if i == 0 else f"pesan rutin {i}"
                store.append_message("s2", role, txt)
            hits = store.search_messages("arsitektur SQLite", session_id="s2", limit=3, skip_recent=4)
            self.assertEqual(len(hits), 1)
            self.assertIn("SQLite", hits[0]["content"])
            store.close()


if __name__ == "__main__":
    unittest.main()
