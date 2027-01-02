"""Chat orchestration: prompt assembly, thin FTS5 memory recall, and quick local commands."""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from typing import Callable, Iterator

from solus.config import RuntimeSettings, SolusConfig
from solus.chat import intents
from solus.engine.base import VISION_IGNORED_NOTE, BaseEngine
from solus.memory.store import SolusStore
from solus.tools import web_search
from solus.tools.clock import format_date_context, format_time_context, get_current_time
from solus.tools.device import device_status
from solus.tools.files import ALLOWED_EXTS as _WORKSPACE_EXTS, make_file_tools
from solus.tools.notes import add_note_entry, build_daily_briefing, complete_note_entry, format_notes_output
from solus.tools.registry import select_tools_for_message

_TOOL_GUIDE = (
    "Aturan kerja saat menerima permintaan:\n"
    "- Info terbaru/real-time apa pun topiknya (cuaca, berita, olahraga, teknologi, skor, jadwal, harga, kurs): panggil web_search dulu dengan kata kunci pendek (3-5 kata inti). "
    "Jika pengguna tidak menyebut lokasi/kota, LANGSUNG masukkan kota dari Catatan latar ke dalam query web_search—jangan pernah meminta pengguna menyebutkan kota lagi. "
    "Jika hasil kosong/kurang atau halaman hanya berisi menu/daftar tautan, ulangi web_search lebih singkat atau ikuti tautan terkait memakai fetch_url—jangan menyuruh pengguna membuka situsnya sendiri.\n"
    "- Fakta atau preferensi permanen tentang pengguna: simpan dengan save_memory, cari dengan search_memories.\n"
    "- Tugas, agenda, atau daftar harian (catatan.md): LANGSUNG panggil add_note (jangan tanya detail tambahan), "
    "read_notes (jangan salin daftar lama dari chat), edit_note, atau complete_note.\n"
    "- File dokumen/kode di workspace SOLUS: pakai list_files, read_file (wajib sebelum edit_file bila belum yakin isi persisnya), "
    "create_file, edit_file, atau delete_file. Sebut nama file persis seperti hasil tool.\n"
    "- Waktu saat ini & tanggal besok sudah tertera di atas pesan pengguna; jangan panggil get_current_time atau menanyakan tanggal besok. Baterai/RAM/penyimpanan: device_status.\n"
    "- Salin tanggal, bulan, jam, angka, dan nama file persis dari hasil tool dan konteks lokal (jangan diubah/dikarang). Ringkas bagian yang relevan saja dalam 2-4 kalimat."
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
        cmd = intents.to_command(raw)
        if cmd:
            raw = cmd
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
            mem_n = self.store.count_memories() if hasattr(self.store, "count_memories") else len(self.store.list_memories())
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
        qt = intents.quick_tool(raw)
        if qt == "time":
            return QuickActionResult(True, get_current_time(), "waktu lokal")
        if qt == "device":
            return QuickActionResult(True, device_status(), "status perangkat")
        if qt == "files":
            file_tools = {getattr(fn, "__name__", ""): fn for fn in make_file_tools(self.config.outputs_dir)}
            list_fn = file_tools.get("list_files")
            if list_fn is not None:
                return QuickActionResult(True, str(list_fn()), "daftar file")
        return QuickActionResult(False)

    def _web_prompt(self, kind: str, query: str) -> tuple[str, str]:
        """Cari di web lewat Python. Kembalikan (balasan_langsung, prompt_model)."""
        if not query:
            return "Mau cari apa? Contoh: /cari harga emas hari ini", ""
        asked = query
        if kind == "weather" and not re.search(r"\bdi\s+\w", query, re.I):
            place = intents.place_from_memories(
                self.store.search_memories(_LOCATION_MEMORY_QUERY, limit=4)
            )
            if not place:
                return "Kota mana, Partner? Contoh: cuaca hari ini di Medan", ""
        else:
            place = ""
        rule = ""
        if kind == "weather":
            place = place or re.split(r"\bdi\s+", query, maxsplit=1, flags=re.I)[-1]
            place = re.sub(rf"^(?:kota|kabupaten)\s+|\s+(?:{intents._TIME})\b.*$", "", place.strip(" ?.!"), flags=re.I)
            low = asked.lower()
            day = "lusa" if "lusa" in low else "besok" if "besok" in low else "hari ini"
            query = f"prakiraan cuaca {place} {day} BMKG"
            rule = (
                f" Pakai hanya prakiraan harian untuk {place}. Rata-rata bulanan, data iklim, atau cuaca kota lain "
                f"bukan jawaban: bila hanya itu yang ada, katakan prakiraan untuk {place} tidak ditemukan."
            )
            result = web_search(query, max_results=5)
            if (
                result.startswith("Tidak ditemukan hasil")
                or "gagal dibaca otomatis" in result
            ):
                alt_result = web_search(f"cuaca {place} {day}", max_results=5)
                if not alt_result.startswith(("Pencarian web gagal", "Tidak ditemukan hasil")):
                    result = alt_result
        elif kind == "news":
            result = web_search(intents.add_date(query), max_results=4)
            if result.startswith("Tidak ditemukan hasil"):
                alt_result = web_search(query, max_results=4)
                if not alt_result.startswith(("Pencarian web gagal", "Tidak ditemukan hasil")):
                    result = alt_result
        else:
            result = web_search(query, max_results=4)
        if result.startswith(("Pencarian web gagal", "Tidak ditemukan hasil")):
            return result, ""
        prompt = (
            f"{format_date_context()}\nHasil pencarian web:\n---\n{result[:3000]}\n---\n"
            f"Pertanyaan: {asked}\n"
            "Jawab singkat hanya dari hasil di atas, sebutkan sumber dan tanggalnya. "
            "Jika jawabannya tidak ada di hasil, katakan tidak ditemukan." + rule
        )
        return "", prompt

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
            system_parts.append(_TOOL_GUIDE)
        system_prompt = "\n\n".join(p for p in system_parts if p)

        recalled = list(self.store.search_memories(user_text, limit=4))
        if _LOCATION_HINT_RE.search(user_text or ""):
            seen_ids = {m["id"] for m in recalled}
            for loc_mem in self.store.search_memories(_LOCATION_MEMORY_QUERY, limit=2):
                if loc_mem["id"] not in seen_ids:
                    recalled.append(loc_mem)
                    seen_ids.add(loc_mem["id"])

        time_ctx = format_time_context()
        if recalled:
            lines = "\n".join(f"- {m['content']}" for m in recalled)
            prompt = f"{time_ctx}\nCatatan latar tentang pengguna (pakai hanya jika relevan):\n{lines}\n\n---\nPesan pengguna:\n{user_text}"
        else:
            prompt = f"{time_ctx}\n---\nPesan pengguna:\n{user_text}"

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

        # Perintah natural dijalankan di sini agar berlaku di semua UI.
        plain_turn = not images and saved_user_text == user_text.strip()
        if plain_turn:
            quick = self.maybe_quick_action(user_text)
            if quick.handled:
                self.store.add_message(sid, "user", saved_user_text)
                self.store.add_message(sid, "assistant", quick.reply)
                return [], iter([quick.reply])
        stripped = user_text.strip()
        low = stripped.lower()
        if plain_turn and (low == "/cari" or low.startswith("/cari ")):
            web = ("search", stripped[len("/cari"):].strip(" ?.!"))
        elif plain_turn:
            web = intents.web_intent(stripped)
        else:
            web = None

        messages, recalled = self.build_messages(sid, user_text)
        self.store.add_message(sid, "user", saved_user_text)

        def _gen() -> Iterator[str]:
            buf: list[str] = []
            try:
                if web:
                    note, prompt = self._web_prompt(*web)
                    if note:
                        buf.append(note)
                        yield note
                        return
                    messages[-1] = {"role": "user", "content": prompt}
                active_tools = (
                    select_tools_for_message(
                        user_text,
                        store=self.store,
                        outputs_dir=self.config.outputs_dir,
                        notes_path=self.config.notes_path,
                    )[0]
                    if self.settings.tools_enabled and not web
                    else None
                )
                eff_temp = self.settings.temperature
                extra_kwargs = {}
                try:
                    if "session_id" in inspect.signature(self.engine.stream_chat).parameters:
                        extra_kwargs["session_id"] = sid
                except (TypeError, ValueError):
                    pass
                for delta in self.engine.stream_chat(
                    messages,
                    max_tokens=self.settings.max_tokens,
                    temperature=eff_temp,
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
