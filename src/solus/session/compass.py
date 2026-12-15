"""3-layer context assembly and Session Compass for lightweight model coherence."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import datetime
from typing import Any

from solus.config import DEFAULT_PERSONA_PROMPT
from solus.memory.store import MemoryItem, MemoryStore
from solus.runtime.client import LocalLLMClient

BASE_PERSONA_PROMPT = DEFAULT_PERSONA_PROMPT
_OWNER_PRONOUN_RE = re.compile(r"^\s*(?:saya|aku|gue|gw)\b", re.IGNORECASE)


def _format_owner_fact(text: str) -> str:
    return _OWNER_PRONOUN_RE.sub("Partner", text.strip(), count=1)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_QUESTION_RE = re.compile(
    r"(\?$|\b(?:apa|apakah|siapa|kapan|dimana|di\s+mana|kemana|berapa|kenapa|mengapa|bagaimana|gimana|sebutkan|jelaskan|bisakah|ingat\s+gak|inget\s+gak)\b)",
    re.IGNORECASE,
)
_PERSONAL_FACT_RE = re.compile(
    r"\b(?:saya|aku|gue|gw|nama|tinggal|kerja|bekerja|hobi|suka|benci|alergi|favorit|punya)\b",
    re.IGNORECASE,
)
_EPHEMERAL_MEM_RE = re.compile(
    r"\b(?:saat\s+ini|pukul\s+\d|jam\s+\d{1,2}[.:]\d{2}|hari\s+ini|sekarang)\b",
    re.IGNORECASE,
)


_AUTO_FACT_RE = re.compile(
    r"^(?:sekarang\s+)?(?:saya|aku|gue|gw)\s+(?:juga\s+)?(?:sudah\s+)?(?:tidak\s+|bukan\s+|gak\s+|nggak\s+)?(?:suka|menyukai|senang|hobi|tinggal|pindah|kerja|bekerja|punya|alergi|pakai|memakai)\b.+",
    re.IGNORECASE,
)


def extract_auto_memory_fact(user_text: str) -> str | None:
    """Deterministically extract a clean declarative personal fact from user_text."""
    stripped = user_text.strip().rstrip(".!")
    if not stripped or _QUESTION_RE.search(stripped) or _EPHEMERAL_MEM_RE.search(stripped):
        return None
    if _AUTO_FACT_RE.match(stripped):
        cleaned = re.sub(r"\s+juga\s+", " ", stripped, count=1, flags=re.IGNORECASE)
        return _format_owner_fact(cleaned)
    return None


def _should_extract_memory(user_text: str, allow_memory_extract: bool) -> bool:
    if not allow_memory_extract:
        return False
    stripped = user_text.strip()
    if not stripped or _QUESTION_RE.search(stripped):
        return False
    return bool(_PERSONAL_FACT_RE.search(stripped))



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
        lines = ["[Ringkasan arah obrolan saat ini]"]
        if self.topic:
            lines.append(f"- Topik: {self.topic}")
        if self.agreed_points:
            lines.append("- Poin disepakati: " + "; ".join(self.agreed_points[:4]))
        if self.open_thread:
            lines.append(f"- Fokus lanjutan: {self.open_thread}")
        return "\n".join(lines)


class ContextBuilder:
    """Builds the 3-layer prompt optimized for llama-server prefix caching."""

    def __init__(
        self,
        store: MemoryStore,
        window_turns: int = 6,
        active_model_name: str | None = None,
        persona_provider: Callable[[], str] | None = None,
    ) -> None:
        self.store = store
        self.window_turns = window_turns
        self.active_model_name = active_model_name
        self.persona_provider = persona_provider

    def build_static_prefix(self) -> str:
        """Layer 1: Stable personality + core owner profile (cached across turns)."""
        persona = (self.persona_provider() if self.persona_provider else BASE_PERSONA_PROMPT).strip() or BASE_PERSONA_PROMPT
        parts = [persona]
        if self.active_model_name:
            parts.append(f"Model lokal yang sedang kamu gunakan: {self.active_model_name}.")

        core_items = self.store.list_memories(category="profile", limit=6)
        if core_items:
            profile_lines = [f"- {item.content}" for item in core_items]
            parts.append("[Profil Pemilik]\n" + "\n".join(profile_lines))

        return "\n\n".join(parts)

    _CONTINUE_SIGNAL_RE = re.compile(
        r"\b(?:lanjut(?:kan)?|sambung|tadi|kemarin|sebelumnya|bahas\s+lagi)\b",
        re.IGNORECASE,
    )
    _PAST_SESSION_RE = re.compile(
        r"\b(?:tadi|sebelumnya|pernah\s+bahas|sempat\s+bahas|di\s+atas|awal\s+tadi|ingat\s+gak|inget\s+gak)\b",
        re.IGNORECASE,
    )

    def build_dynamic_context(
        self,
        user_text: str,
        compass: SessionCompass,
        now: datetime | None = None,
        session_id: str | None = None,
        is_first_turn: bool = False,
    ) -> str:
        """Layer 2: Rolling Session Compass + FTS5 pre-fetched owner memories + local time."""
        blocks: list[str] = []
        current = now or datetime.now()
        blocks.append(f"[Waktu Lokal: {current.strftime('%Y-%m-%d %H:%M')}]")

        compass_block = compass.to_prompt_block()
        if compass_block:
            blocks.append(compass_block)

        recalled: list[MemoryItem] = self.store.search_memories(user_text, limit=5)
        low_q = user_text.lower()
        if len(recalled) < 3 and any(w in low_q for w in ("saya", "aku", "gue", "gw", "favorit", "suka", "hobi")):
            seen_ids = {m.id for m in recalled}
            for extra in self.store.list_memories(limit=8):
                if extra.id not in seen_ids and extra.category != "profile":
                    recalled.append(extra)
                    seen_ids.add(extra.id)
        non_profile = [m for m in recalled if m.category != "profile"]
        if non_profile:
            neg_re = re.compile(r"\b(?:tidak|bukan|gak|nggak|enggak|tak)\b", re.IGNORECASE)
            def _as_anda(s: str) -> str:
                return re.sub(r"^\s*(?:Partner|saya|aku|gue|gw)\b", "Anda", s.strip(), count=1, flags=re.IGNORECASE)
            pos_lines = [f"- {_as_anda(m.content)}" for m in non_profile if not neg_re.search(m.content)]
            neg_lines = [f"- {_as_anda(m.content)}" for m in non_profile if neg_re.search(m.content)]
            parts_mem: list[str] = []
            if pos_lines:
                parts_mem.append(
                    "[Hal yang Anda sukai / berlaku saat ini — jawab singkat mulai dengan 'Anda ...':]\n"
                    + "\n".join(pos_lines)
                )
            if neg_lines:
                parts_mem.append(
                    "[Hal yang Anda TIDAK sukai / sudah berhenti — sebutkan persis dari daftar ini jika ditanya:]\n"
                    + "\n".join(neg_lines)
                )
            blocks.append("\n".join(parts_mem))
        elif any(w in low_q for w in ("saya", "aku", "gue", "gw")) and low_q.strip().endswith("?"):
            blocks.append("[Fakta tentang Partner: belum ada data tersimpan. Katakan belum tahu, dilarang mengarang.]")

        if any(k in low_q for k in ("catatan", "to-do", "todo", "daftar belanja")):
            notes = self.store.list_notes(include_done=False)
            if notes:
                blocks.append("[Catatan Aktif Partner]\n" + "\n".join(f"- #{n.id} {n.content}" for n in notes[:10]))
        if any(k in low_q for k in ("pengingat", "reminder", "jadwal", "agenda")):
            rems = self.store.list_reminders(include_done=False)
            if rems:
                blocks.append("[Pengingat Aktif Partner]\n" + "\n".join(
                    f"- #{r.id} {r.content}" + (f" ({r.due_at})" if r.due_at else "") for r in rems[:10]
                ))

        if is_first_turn and session_id and self._CONTINUE_SIGNAL_RE.search(user_text):
            prev = self.store.get_previous_session_context(exclude_session_id=session_id)
            if prev:
                parts = []
                if prev.get("topic"):
                    parts.append(f"Topik: {prev['topic']}")
                if prev.get("open_thread"):
                    parts.append(f"Fokus terakhir: {prev['open_thread']}")
                if parts:
                    blocks.append("[Sesi Sebelumnya: " + " | ".join(parts) + "]")

        if session_id and not is_first_turn and self._PAST_SESSION_RE.search(user_text):
            msg_hits = self.store.search_messages(
                user_text,
                session_id=session_id,
                limit=3,
                skip_recent=self.window_turns * 2,
            )
            if msg_hits:
                lines = [f"- ({h['role']}) {h['content']}" for h in msg_hits]
                blocks.append("[Cuplikan Obrolan Sebelumnya di Sesi Ini]\n" + "\n".join(lines))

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

        is_first_turn = (not recent) and compass.is_empty()
        dynamic = self.build_dynamic_context(
            user_text,
            compass,
            now=now,
            session_id=session_id,
            is_first_turn=is_first_turn,
        )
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
    allow_memory_extract: bool = True,
) -> SessionCompass:
    """Use precise local inference to update Session Compass and extract new personal facts."""
    if len(user_text.split()) < 3 and compass.is_empty():
        compass.topic = user_text[:60].strip()
        store.update_compass(session_id, compass.to_dict())
        return compass

    should_extract = _should_extract_memory(user_text, allow_memory_extract)
    if should_extract:
        prompt = (
            "Perbarui ringkasan arah obrolan dan ekstrak fakta pribadi baru tentang pemilik (jika ada). "
            "Balas HANYA JSON valid dengan format:\n"
            '{"topic":"...","agreed_points":["..."],"open_thread":"...",'
            '"new_memory":{"key":"...","category":"personal|work|preference","content":"..."}}\n'
            "ATURAN: Ekstrak new_memory HANYA dari pernyataan fakta baru di pesan User. "
            "Isi new_memory dengan null jika pesan User berupa pertanyaan, catatan/pengingat sementara, atau fakta yang sudah ada/berasal dari jawaban SOLUS.\n\n"
            f"Ringkasan sebelumnya: {json.dumps(compass.to_dict(), ensure_ascii=False)}\n"
            f"User: {user_text}\n"
            f"SOLUS: {assistant_text}"
        )
    else:
        prompt = (
            "Perbarui ringkasan arah obrolan. Balas HANYA JSON valid dengan format:\n"
            '{"topic":"...","agreed_points":["..."],"open_thread":"..."}\n\n'
            f"Ringkasan sebelumnya: {json.dumps(compass.to_dict(), ensure_ascii=False)}\n"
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

        auto_fact = extract_auto_memory_fact(user_text) if should_extract else None
        new_mem = data.get("new_memory") if should_extract else None
        if auto_fact:
            digest = hashlib.sha1(auto_fact.lower().encode("utf-8")).hexdigest()[:6]
            store.upsert_memory(key=f"auto_{digest}", content=auto_fact, category="personal")
        elif isinstance(new_mem, dict) and new_mem.get("content"):
            mem_content = str(new_mem["content"]).strip()
            if mem_content and not _EPHEMERAL_MEM_RE.search(mem_content):
                norm_content = _format_owner_fact(mem_content)
                raw_key = str(new_mem.get("key") or "fact").strip().lower().replace(" ", "_")
                digest = hashlib.sha1(norm_content.lower().encode("utf-8")).hexdigest()[:6]
                key = f"{raw_key}_{digest}"
                category = str(new_mem.get("category") or "personal")
                store.upsert_memory(key=key, content=norm_content, category=category)
        return compass
    except Exception:
        if should_extract:
            auto_fact = extract_auto_memory_fact(user_text)
            if auto_fact:
                digest = hashlib.sha1(auto_fact.lower().encode("utf-8")).hexdigest()[:6]
                store.upsert_memory(key=f"auto_{digest}", content=auto_fact, category="personal")
        if not compass.topic:
            compass.topic = user_text[:80].strip()
        compass.open_thread = user_text[:100].strip()
        store.update_compass(session_id, compass.to_dict())
        return compass
