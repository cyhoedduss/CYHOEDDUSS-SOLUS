"""3-layer context assembly and Session Compass for lightweight model coherence."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from solus.memory.store import MemoryItem, MemoryStore
from solus.runtime.client import LocalLLMClient

BASE_PERSONA_PROMPT = (
    "Kamu adalah SOLUS, asisten AI pribadi yang berjalan 100% offline dan lokal di perangkat pemilikmu. "
    "Jawablah dalam bahasa Indonesia yang hangat, natural, ringkas, dan langsung ke inti. "
    "Pahami kelanjutan topik dari Kompas Sesi dan gunakan Catatan Memori jika relevan."
)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


@dataclass
class SessionCompass:
    """Compact rolling state keeping lightweight models aligned on session direction."""

    topic: str = ""
    agreed_points: list[str] = field(default_factory=list)
    open_thread: str = ""

    def is_empty(self) -> bool:
        return not (self.topic or self.agreed_points or self.open_thread)

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "agreed_points": self.agreed_points[:4],
            "open_thread": self.open_thread,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SessionCompass":
        if not data:
            return cls()
        points = data.get("agreed_points") or []
        return cls(
            topic=str(data.get("topic") or "").strip(),
            agreed_points=[str(p).strip() for p in points if str(p).strip()][:4],
            open_thread=str(data.get("open_thread") or "").strip(),
        )

    def to_prompt_block(self) -> str:
        if self.is_empty():
            return ""
        lines = ["[Kompas Sesi]"]
        if self.topic:
            lines.append(f"- Topik aktif: {self.topic}")
        if self.agreed_points:
            lines.append("- Poin/kesepakatan: " + "; ".join(self.agreed_points[:4]))
        if self.open_thread:
            lines.append(f"- Kelanjutan/fokus: {self.open_thread}")
        return "\n".join(lines)


class ContextBuilder:
    """Builds the 3-layer prompt optimized for llama-server prefix caching."""

    def __init__(self, store: MemoryStore, window_turns: int = 6) -> None:
        self.store = store
        self.window_turns = window_turns

    def build_static_prefix(self) -> str:
        """Layer 1: Stable personality + core owner profile (cached across turns)."""
        core_items = self.store.list_memories(category="profile", limit=6)
        if not core_items:
            return BASE_PERSONA_PROMPT
        profile_lines = [f"- {item.content}" for item in core_items]
        return (
            f"{BASE_PERSONA_PROMPT}\n\n"
            "[Profil Inti Pemilik]\n" + "\n".join(profile_lines)
        )

    def build_dynamic_context(
        self,
        user_text: str,
        compass: SessionCompass,
        now: datetime | None = None,
    ) -> str:
        """Layer 2: Rolling Session Compass + FTS5 pre-fetched owner memories + local time."""
        blocks: list[str] = []
        current = now or datetime.now()
        blocks.append(f"[Waktu Lokal: {current.strftime('%Y-%m-%d %H:%M')}]")

        compass_block = compass.to_prompt_block()
        if compass_block:
            blocks.append(compass_block)

        recalled: list[MemoryItem] = self.store.search_memories(user_text, limit=3)
        non_profile = [m for m in recalled if m.category != "profile"]
        if non_profile:
            mem_lines = [f"- ({m.category}) {m.content}" for m in non_profile]
            blocks.append("[Catatan Memori Terkait]\n" + "\n".join(mem_lines))

        return "\n\n".join(blocks)

    def build_messages(
        self,
        session_id: str,
        user_text: str,
        compass: SessionCompass,
        now: datetime | None = None,
    ) -> list[dict[str, str]]:
        """Assemble Layer 1 (cached system) + Layer 3 (sliding window) + Layer 2 + user message."""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": self.build_static_prefix()}
        ]

        recent = self.store.get_recent_messages(session_id, limit=self.window_turns * 2)
        messages.extend(recent)

        dynamic = self.build_dynamic_context(user_text, compass, now=now)
        messages.append({"role": "system", "content": dynamic})
        messages.append({"role": "user", "content": user_text})
        return messages


def update_compass_and_memories(
    client: LocalLLMClient,
    store: MemoryStore,
    session_id: str,
    compass: SessionCompass,
    user_text: str,
    assistant_text: str,
) -> SessionCompass:
    """Use precise local inference to update Session Compass and extract new personal facts."""
    prompt = (
        "Perbarui Kompas Sesi dan ekstrak fakta pribadi baru tentang pemilik (jika ada) "
        "dari giliran obrolan terakhir. Balas HANYA JSON valid dengan format:\n"
        '{"topic":"...","agreed_points":["..."],"open_thread":"...",'
        '"new_memory":{"key":"...","category":"personal|work|preference","content":"..."}}\n'
        "Isi new_memory dengan null jika tidak ada fakta baru yang penting.\n\n"
        f"Kompas sebelumnya: {json.dumps(compass.to_dict(), ensure_ascii=False)}\n"
        f"User: {user_text}\n"
        f"SOLUS: {assistant_text}"
    )
    try:
        res = client.chat(
            [{"role": "user", "content": prompt}],
            mode="precise",
            max_tokens=220,
            enable_thinking=False,
        )
        match = _JSON_OBJ_RE.search(res.content)
        if not match:
            raise ValueError("No JSON object in compass update")
        data = json.loads(match.group(0))
        updated = SessionCompass.from_dict(data)
        if not updated.is_empty():
            store.update_compass(session_id, updated.to_dict())
            compass = updated

        new_mem = data.get("new_memory")
        if isinstance(new_mem, dict) and new_mem.get("content"):
            key = str(new_mem.get("key") or f"fact_{len(user_text)}")
            category = str(new_mem.get("category") or "personal")
            store.upsert_memory(key=key, content=str(new_mem["content"]), category=category)
        return compass
    except Exception:
        if not compass.topic:
            compass.topic = user_text[:80].strip()
        compass.open_thread = user_text[:100].strip()
        store.update_compass(session_id, compass.to_dict())
        return compass
