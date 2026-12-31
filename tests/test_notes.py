import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from solus.chat.service import ChatService
from solus.config import RuntimeSettings, SolusConfig
from solus.engine.base import BaseEngine, EngineStatus
from solus.memory.store import SolusStore
from solus.tools import available_tools, get_default_tools
from solus.tools.notes import (
    add_note_entry,
    complete_note_entry,
    edit_note_entry,
    format_notes_output,
)


class _DummyEngine(BaseEngine):
    def list_models(self):
        return []

    def load(self, settings):
        return None

    def unload(self):
        return None

    def stream_chat(self, messages, *, max_tokens=512, temperature=0.7, tools=None, images=None, cancel_check=None):
        yield "ok"

    def status(self) -> EngineStatus:
        return EngineStatus(name="dummy", ready=True, extra={"loaded": True})


class TestNotesTool(unittest.TestCase):
    def test_add_edit_filter_and_complete_notes(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catatan.md"
            t_yesterday = datetime(2026, 12, 30, 9, 15)
            t_today = datetime(2026, 12, 31, 12, 5)
            t_edit = datetime(2026, 12, 31, 14, 20)

            out1 = add_note_entry(path, "Cek backup", now=t_yesterday)
            self.assertIn("Rabu, 30 Des 2026 09:15", out1)
            out2 = add_note_entry(path, "Beli baterai AA", now=t_today)
            self.assertIn("2. [Kamis, 31 Des 2026 12:05] Beli baterai AA", out2)
            add_note_entry(path, "Beli kabel USB", now=t_today)

            self.assertIn("Cek backup", format_notes_output(path, "kemarin", now=t_today))
            self.assertNotIn("Beli baterai", format_notes_output(path, "kemarin", now=t_today))
            today_out = format_notes_output(path, "hari ini", now=t_today)
            self.assertIn("Beli baterai AA", today_out)
            self.assertNotIn("Cek backup", today_out)

            edited = edit_note_entry(path, "2", "Beli baterai AAA", now=t_edit)
            self.assertIn("Kamis, 31 Des 2026 12:05 | diedit 31 Des 2026 14:20", edited)
            self.assertIn("Beli baterai AAA", edited)

            amb = complete_note_entry(path, "Beli", now=t_today)
            self.assertIn("Ditemukan 2 catatan", amb)

            cleared = complete_note_entry(path, "hari ini", now=t_today)
            self.assertIn("menghapus 2 catatan tanggal 31 Des 2026", cleared)
            self.assertIn("1. [Rabu, 30 Des 2026 09:15] Cek backup", cleared)

            done = complete_note_entry(path, "1", now=t_today)
            self.assertIn("Tidak ada catatan aktif tersisa", done)

    def test_relative_target_date_and_dynamic_countdown(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catatan.md"
            t_day0 = datetime(2026, 12, 31, 12, 0)
            t_day2 = datetime(2027, 1, 2, 9, 0)
            t_day3 = datetime(2027, 1, 3, 9, 0)
            t_day4 = datetime(2027, 1, 4, 9, 0)

            out = add_note_entry(path, "3 hari lagi meeting", now=t_day0)
            self.assertIn("target: 3 Jan 2027 | 3 hari lagi", out)
            self.assertIn("meeting", out)

            saved = path.read_text(encoding="utf-8")
            self.assertIn("target: 3 Jan 2027", saved)
            self.assertNotIn("3 hari lagi", saved)

            self.assertIn("target: 3 Jan 2027 | besok", format_notes_output(path, "", now=t_day2))
            self.assertIn("target: 3 Jan 2027 | HARI INI", format_notes_output(path, "hari ini", now=t_day3))
            self.assertIn("target: 3 Jan 2027 | kemarin", format_notes_output(path, "", now=t_day4))
            self.assertIn("target: 3 Jan 2027 | HARI INI", format_notes_output(path, "Meeting", now=t_day3))
            self.assertIn("target: 3 Jan 2027 | 3 hari lagi", format_notes_output(path, "3 hari kedepan", now=t_day0))
            self.assertIn("target: 3 Jan 2027 | besok", format_notes_output(path, "1", now=t_day2))
            self.assertIn("Tidak ditemukan catatan", format_notes_output(path, "zzz", now=t_day2))

    def test_legacy_iso_format_and_checkbox_pruned(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catatan.md"
            path.write_text(
                "# Catatan Aktif\n\n"
                "- [x] Tugas lama selesai\n"
                "1. [Kamis, 2026-12-31 12:05] Tugas aktif lama\n",
                encoding="utf-8",
            )
            out = format_notes_output(path, now=datetime(2026, 12, 31, 13, 0))
            self.assertNotIn("Tugas lama selesai", out)
            self.assertIn("1. [Kamis, 31 Des 2026 12:05] Tugas aktif lama", out)
            self.assertNotIn("[x]", path.read_text(encoding="utf-8"))

    def test_registry_and_quick_actions(self):
        names = available_tools()
        for expected in ("read_notes", "add_note", "edit_note", "complete_note"):
            self.assertIn(expected, names)

        with tempfile.TemporaryDirectory() as td:
            cfg = SolusConfig(base_dir=Path(td))
            cfg.ensure_dirs()
            store = SolusStore(cfg.db_path)
            settings = RuntimeSettings(tools_enabled=True)
            svc = ChatService(cfg, store, _DummyEngine(), settings)

            r1 = svc.maybe_quick_action("/catat Uji catatan cepat")
            self.assertTrue(r1.handled)
            self.assertIn("Uji catatan cepat", r1.reply)

            r2 = svc.maybe_quick_action("/catatan hari ini")
            self.assertTrue(r2.handled)
            self.assertIn("Uji catatan cepat", r2.reply)

            r3 = svc.maybe_quick_action("/selesai 1")
            self.assertTrue(r3.handled)
            self.assertIn("selesai & dihapus", r3.reply)

            sess = store.create_session("Test")
            messages, _ = svc.build_messages(sess["id"], "apa catatan hari ini")
            self.assertIn("LANGSUNG panggil add_note", messages[0]["content"])
            self.assertIn("complete_note", messages[0]["content"])

            tools = get_default_tools(store, outputs_dir=cfg.outputs_dir, notes_path=cfg.notes_path)
            tool_names = {t.__name__ for t in tools}
            self.assertTrue({"read_notes", "add_note", "edit_note", "complete_note"}.issubset(tool_names))

    def test_terminal_commands_include_notes(self):
        from solus.ui.commands import SLASH_COMMANDS, format_command_table, handle_slash_command

        for cmd in ("/catat", "/catatan", "/selesai"):
            self.assertIn(cmd, SLASH_COMMANDS)
        table = format_command_table("/c")
        self.assertIn("/catat", table)
        self.assertIn("/catatan", table)

        with tempfile.TemporaryDirectory() as td:
            cfg = SolusConfig(base_dir=Path(td))
            cfg.ensure_dirs()
            store = SolusStore(cfg.db_path)
            svc = ChatService(cfg, store, _DummyEngine(), RuntimeSettings())

            class _App:
                pass

            app = _App()
            app.config = cfg
            app.store = store
            app.chat = svc
            app.engine = _DummyEngine()

            r1 = handle_slash_command("/catat Beli kopi", app, "s1")
            self.assertTrue(r1.handled)
            self.assertIn("Beli kopi", r1.output)

            r2 = handle_slash_command("/catatan hari ini", app, "s1")
            self.assertTrue(r2.handled)
            self.assertIn("Beli kopi", r2.output)

            r3 = handle_slash_command("/selesai 1", app, "s1")
            self.assertTrue(r3.handled)
            self.assertIn("selesai & dihapus", r3.output)

    def test_edit_memory_command_and_store(self):
        from solus.ui.commands import SLASH_COMMANDS, handle_slash_command

        self.assertIn("/edit", SLASH_COMMANDS)
        with tempfile.TemporaryDirectory() as td:
            cfg = SolusConfig(base_dir=Path(td))
            cfg.ensure_dirs()
            store = SolusStore(cfg.db_path)
            svc = ChatService(cfg, store, _DummyEngine(), RuntimeSettings())
            mem = store.add_memory("Tinggal di Pontianak", tag="lokasi")

            class _App:
                pass

            app = _App()
            app.config = cfg
            app.store = store
            app.chat = svc
            app.engine = _DummyEngine()

            listed = handle_slash_command("/memory", app, "s1")
            self.assertIn("1. [lokasi] Tinggal di Pontianak", listed.output)

            upd = handle_slash_command("/edit memory 1 Tinggal di Singkawang", app, "s1")
            self.assertTrue(upd.handled)
            self.assertIn("Singkawang", upd.output)
            recalled = store.search_memories("Singkawang")
            self.assertEqual(len(recalled), 1)
            self.assertEqual(recalled[0]["id"], mem["id"])

    def test_storage_command(self):
        from solus.ui.commands import SLASH_COMMANDS, handle_slash_command

        self.assertIn("/storage", SLASH_COMMANDS)
        with tempfile.TemporaryDirectory() as td:
            cfg = SolusConfig(base_dir=Path(td))
            cfg.ensure_dirs()
            store = SolusStore(cfg.db_path)
            svc = ChatService(cfg, store, _DummyEngine(), RuntimeSettings())

            class _App:
                pass

            app = _App()
            app.config = cfg
            app.store = store
            app.chat = svc
            app.engine = _DummyEngine()

            self.assertIn("kosong", handle_slash_command("/storage", app, "s1").output)
            cfg.outputs_dir.mkdir(parents=True, exist_ok=True)
            (cfg.outputs_dir / "halo.txt").write_text("Halo workspace", encoding="utf-8")
            self.assertIn("halo.txt", handle_slash_command("/storage", app, "s1").output)
            self.assertIn("Halo workspace", handle_slash_command("/storage halo.txt", app, "s1").output)
            self.assertIn("Akses ditolak", handle_slash_command("/storage ../x.txt", app, "s1").output)

    def test_daily_briefing_and_natural_trigger(self):
        from solus.tools.notes import build_daily_briefing
        from solus.ui.commands import SLASH_COMMANDS, handle_slash_command

        self.assertIn("/ringkas", SLASH_COMMANDS)
        with tempfile.TemporaryDirectory() as td:
            cfg = SolusConfig(base_dir=Path(td))
            cfg.ensure_dirs()
            store = SolusStore(cfg.db_path)
            store.add_memory("Suka kopi hitam", tag="preferensi")
            cfg.outputs_dir.mkdir(parents=True, exist_ok=True)
            (cfg.outputs_dir / "draft.txt").write_text("isi", encoding="utf-8")

            t_today = datetime(2026, 12, 31, 14, 5)
            add_note_entry(cfg.notes_path, "Beli kopi bubuk", now=t_today)
            add_note_entry(cfg.notes_path, "besok cek server", now=t_today)
            add_note_entry(cfg.notes_path, "3 hari lagi meeting", now=t_today)

            brief = build_daily_briefing(cfg.notes_path, memory_count=1, file_count=1, now=t_today)
            self.assertIn("Selamat siang", brief)
            self.assertIn("Hari ini (1):", brief)
            self.assertIn("Beli kopi bubuk", brief)
            self.assertIn("Besok (1):", brief)
            self.assertIn("cek server", brief)
            self.assertIn("Mendatang (1):", brief)
            self.assertIn("meeting", brief)
            self.assertIn("1 memori, 1 file di workspace", brief)
            self.assertNotIn("Baterai", brief)

            t_later = datetime(2027, 1, 4, 8, 30)
            brief_later = build_daily_briefing(cfg.notes_path, now=t_later)
            self.assertIn("Selamat pagi", brief_later)
            self.assertIn("Terlambat (2):", brief_later)

            svc = ChatService(cfg, store, _DummyEngine(), RuntimeSettings(tools_enabled=False))
            for phrase in ("/ringkas", "ringkasan hari ini", "Tolong ringkas hari ini?", "briefing hari ini"):
                qa = svc.maybe_quick_action(phrase)
                self.assertTrue(qa.handled, f"not handled: {phrase}")
                self.assertIn("Beli kopi bubuk", qa.reply)

            class _App:
                pass

            app = _App()
            app.config = cfg
            app.store = store
            app.chat = svc
            app.engine = _DummyEngine()
            res = handle_slash_command("/ringkas", app, "s1")
            self.assertTrue(res.handled)
            self.assertIn("Beli kopi bubuk", res.output)
