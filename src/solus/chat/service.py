"""Chat orchestration: prompt assembly, thin FTS5 memory recall, and quick local commands."""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from typing import Callable, Iterator

from solus.config import RuntimeSettings, SolusConfig
from solus.engine.base import VISION_IGNORED_NOTE, BaseEngine
from solus.memory.store import SolusStore
from solus.tools import get_default_tools
from solus.tools.clock import format_date_context
from solus.tools.notes import add_note_entry, build_daily_briefing, complete_note_entry, format_notes_output
from solus.tools.files import ALLOWED_EXTS as _WORKSPACE_EXTS

_TOOL_WEB_GUIDANCE = (
    "Aturan tool web:\n"
    "- Tanggal hari ini & besok sudah tersedia di atas; jangan panggil get_current_time kecuali pengguna menanyakan jam/pukul sekarang.\n"
    "- Untuk berita, jadwal, cuaca, harga, atau info terkini, wajib panggil web_search dulu.\n"
    "- Jika pengguna tidak menyebut kota, gunakan lokasi dari memori relevan pengguna.\n"
    "- Ubah 'hari ini'/'besok' menjadi tanggal absolut di query pencarian.\n"
    "- Jika isi web_search belum cukup, panggil fetch_url ke URL lain dari hasil.\n"
    "- Jawab hanya dari isi halaman yang terbaca dan sebutkan tanggal/sumbernya."
)

_TOOL_NOTES_GUIDANCE = (
    "Aturan tool catatan harian (catatan.md):\n"
    "- Untuk 'buat/tambah catatan ...', LANGSUNG panggil add_note tanpa bertanya detail tambahan (merek/harga/waktu).\n"
    "- Setiap kali diminta melihat/menanyakan catatan (semua/'hari ini'/'kemarin'/'besok'/'N hari lagi'/'N hari kedepan'), WAJIB panggil read_notes terbaru—jangan menyalin daftar lama dari chat.\n"
    "- Untuk mengedit catatan, panggil edit_note dengan nomor atau kata kunci.\n"
    "- Untuk menghapus/selesai (nomor, kata kunci, 'hari ini', 'kemarin', atau 'besok'), panggil complete_note.\n"
    "- Sampaikan isi hasil tool singkat dan apa adanya tanpa mengulang angka tanggal."
)

_TOOL_FILES_GUIDANCE = (
    "Aturan tool file workspace SOLUS:\n"
    "- Gunakan list_files, read_file, edit_file, delete_file, dan create_file hanya untuk file di dalam workspace SOLUS."
)

_LOCATION_HINT_RE = re.compile(
    r"\b(cuaca|hujan|suhu|iklim|prakiraan|bmkg|sholat|shalat|salat|imsak|buka puasa|terdekat|sekitar|di sini|lokal)\b",
    re.I,
)
_LOCATION_MEMORY_QUERY = "tinggal lokasi kota alamat domisili rumah daerah"
_BRIEFING_RE = re.compile(
    r"^\s*(?:tolong\s+|tampilkan\s+|cek\s+|lihat\s+|minta\s+)?(?:ringkasan|ringkas|briefing|rekap)(?:\s+hari\s+ini)?\s*[?.!]*\s*$",
    re.I,
)


@dataclass
class QuickActionResult:
    handled: bool
    reply: str = ""
    badge: str = ""


class ChatService:
    """Coordinates persona, memory recall, session history, and the active BaseEngine."""

    def __init__(
        self,
        config: SolusConfig,
        store: SolusStore,
        engine: BaseEngine,
        settings: RuntimeSettings,
    ) -> None:
        self.config = config
        self.store = store
        self.engine = engine
        self.settings = settings

    def set_engine(self, engine: BaseEngine, settings: RuntimeSettings) -> None:
        self.engine = engine
        self.settings = settings

    def ensure_session(self, session_id: str | None) -> dict:
        if session_id:
            existing = self.store.get_session(session_id)
            if existing:
                return existing
        sessions = self.store.list_sessions()
        if sessions:
            return sessions[0]
        return self.store.create_session("Sesi Baru")

    def maybe_quick_action(self, text: str) -> QuickActionResult:
        raw = text.strip()
        lower = raw.lower()
        if lower.startswith("/ingat "):
            payload = raw[len("/ingat ") :].strip()
            if not payload:
                return QuickActionResult(True, "Isi perintah tidak boleh kosong.")
            self.store.add_memory(payload)
            return QuickActionResult(True, f"Tersimpan di memori: {payload}", "memori disimpan")
        if lower == "/catat" or lower.startswith("/catat "):
            payload = raw[len("/catat") :].strip()
            if not payload:
                return QuickActionResult(True, "Format: /catat <isi catatan>")
            out = add_note_entry(self.config.notes_path, payload)
            return QuickActionResult(True, out, "catatan disimpan")
        if lower == "/catatan" or lower.startswith("/catatan "):
            filt = raw[len("/catatan") :].strip()
            out = format_notes_output(self.config.notes_path, filt)
            return QuickActionResult(True, out, "catatan aktif")
        if lower == "/selesai" or lower.startswith("/selesai "):
            target = raw[len("/selesai") :].strip()
            if not target:
                return QuickActionResult(True, "Format: /selesai <nomor|kata kunci|hari ini|kemarin>")
            out = complete_note_entry(self.config.notes_path, target)
            return QuickActionResult(True, out, "catatan diperbarui")
        if lower == "/ringkas" or _BRIEFING_RE.match(raw):
            mem_n = len(self.store.list_memories())
            file_n = 0
            out_dir = self.config.outputs_dir
            if out_dir.exists():
                file_n = sum(
                    1
                    for p in out_dir.iterdir()
                    if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in _WORKSPACE_EXTS
                )
            out = build_daily_briefing(
                self.config.notes_path,
                memory_count=mem_n,
                file_count=file_n,
            )
            return QuickActionResult(True, out, "ringkasan hari ini")
        return QuickActionResult(False)

    def build_messages(
        self,
        session_id: str,
        user_text: str,
        *,
        max_history: int = 16,
    ) -> tuple[list[dict[str, str]], list[dict]]:
        persona = self.config.load_persona()
        system_parts = [persona, format_date_context()]
        if self.settings.tools_enabled:
            system_parts.append(_TOOL_WEB_GUIDANCE)
            system_parts.append(_TOOL_NOTES_GUIDANCE)
            system_parts.append(_TOOL_FILES_GUIDANCE)
        system_prompt = "\n\n".join(p for p in system_parts if p)

        recalled = list(self.store.search_memories(user_text, limit=4))
        if _LOCATION_HINT_RE.search(user_text or ""):
            seen_ids = {m["id"] for m in recalled}
            for loc_mem in self.store.search_memories(_LOCATION_MEMORY_QUERY, limit=2):
                if loc_mem["id"] not in seen_ids:
                    recalled.append(loc_mem)
                    seen_ids.add(loc_mem["id"])

        prompt = user_text
        if recalled:
            lines = "\n".join(f"- {m['content']}" for m in recalled)
            prompt = f"Catatan latar tentang pengguna (pakai hanya jika relevan):\n{lines}\n\n---\nPesan pengguna:\n{user_text}"

        recent = self.store.list_messages(session_id, limit=max_history)

        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for row in recent:
            if row["role"] in ("user", "assistant") and row["content"]:
                messages.append({"role": row["role"], "content": row["content"]})
        messages.append({"role": "user", "content": prompt})
        return messages, recalled

    def stream_turn(
        self,
        session_id: str,
        user_text: str,
        *,
        display_text: str | None = None,
        images: list[str] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        extra_assistant_suffix: Callable[[], str] | None = None,
    ) -> tuple[list[dict], Iterator[str]]:
        session = self.ensure_session(session_id)
        sid = session["id"]
        saved_user_text = (display_text if display_text is not None else user_text).strip() or user_text
        if session["title"] == "Sesi Baru":
            short_title = saved_user_text.splitlines()[0][:40]
            if short_title:
                self.store.rename_session(sid, short_title)

        messages, recalled = self.build_messages(sid, user_text)
        self.store.add_message(sid, "user", saved_user_text)

        def _gen() -> Iterator[str]:
            buf: list[str] = []
            try:
                active_tools = (
                    get_default_tools(self.store, outputs_dir=self.config.outputs_dir, notes_path=self.config.notes_path)
                    if self.settings.tools_enabled
                    else None
                )
                extra_kwargs = {}
                try:
                    if "session_id" in inspect.signature(self.engine.stream_chat).parameters:
                        extra_kwargs["session_id"] = sid
                except (TypeError, ValueError):
                    pass
                for delta in self.engine.stream_chat(
                    messages,
                    max_tokens=self.settings.max_tokens,
                    temperature=self.settings.temperature,
                    tools=active_tools,
                    images=images,
                    cancel_check=cancel_check,
                    **extra_kwargs,
                ):
                    buf.append(delta)
                    yield delta
            finally:
                full = "".join(buf).replace(VISION_IGNORED_NOTE, "").strip()
                if extra_assistant_suffix:
                    suffix = (extra_assistant_suffix() or "").strip()
                    if suffix:
                        full = f"{full}\n\n{suffix}" if full else suffix
                if full:
                    self.store.add_message(sid, "assistant", full)

        return recalled, _gen()
