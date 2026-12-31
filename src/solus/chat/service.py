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

_TOOL_WEB_GUIDANCE = (
    "Aturan tool web:\n"
    "- Tanggal hari ini & besok sudah tersedia di atas; jangan panggil get_current_time kecuali pengguna menanyakan jam/pukul sekarang.\n"
    "- Untuk berita, jadwal, cuaca, harga, atau info terkini, wajib panggil web_search dulu.\n"
    "- Jika pengguna tidak menyebut kota, gunakan lokasi dari memori relevan pengguna.\n"
    "- Ubah 'hari ini'/'besok' menjadi tanggal absolut di query pencarian.\n"
    "- Jika isi web_search belum cukup, panggil fetch_url ke URL lain dari hasil.\n"
    "- Jawab hanya dari isi halaman yang terbaca dan sebutkan tanggal/sumbernya."
)

_LOCATION_HINT_RE = re.compile(
    r"\b(cuaca|hujan|suhu|iklim|prakiraan|bmkg|sholat|shalat|salat|imsak|buka puasa|terdekat|sekitar|di sini|lokal)\b",
    re.I,
)
_LOCATION_MEMORY_QUERY = "tinggal lokasi kota alamat domisili rumah daerah"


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
                    get_default_tools(self.store, outputs_dir=self.config.outputs_dir)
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
