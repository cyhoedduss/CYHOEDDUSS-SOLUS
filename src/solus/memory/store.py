"""SQLite + FTS5 personal memory store with encrypted chat history, notes, and reminders."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from difflib import SequenceMatcher
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_NEGATION_WORDS = frozenset({"tidak", "tak", "nggak", "ngga", "gak", "bukan", "jangan", "anti"})
_PRONOUN_MAP = {"aku": "saya", "gue": "saya", "gw": "saya"}
_STOPWORDS = frozenset({
    "saya", "kamu", "dia", "kami", "kita", "dan", "atau", "yang",
    "di", "ke", "dari", "adalah", "itu", "ini", "untuk", "dengan", "pada",
})


def _normalize_memory_text(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    tokens = [_PRONOUN_MAP.get(t, t) for t in cleaned.split()]
    return " ".join(tokens)


_CHANGE_WORDS = frozenset({
    "sekarang", "kini", "pindah", "ganti", "ubah", "berhenti",
    "sudah", "lagi", "dulu",
})

_EXCLUSIVE_SLOTS: dict[str, frozenset[str]] = {
    "residence": frozenset({"tinggal", "domisili", "alamat", "menetap", "pindah", "kota"}),
    "work": frozenset({"kerja", "bekerja", "pekerjaan", "profesi", "kantor", "jabatan"}),
    "device": frozenset({"hp", "ponsel", "handphone", "laptop", "perangkat", "device"}),
    "name": frozenset({"nama", "dipanggil", "panggilan"}),
}


def _are_memories_similar(a: str, b: str) -> bool:
    na = _normalize_memory_text(a)
    nb = _normalize_memory_text(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta = na.split()
    tb = nb.split()
    if (set(ta) & _NEGATION_WORDS) != (set(tb) & _NEGATION_WORDS):
        return False
    sa, sb = set(ta), set(tb)
    ca = sa - _STOPWORDS
    cb = sb - _STOPWORDS
    ratio = SequenceMatcher(None, na, nb).ratio()
    if ratio >= 0.93:
        return True
    if (ca - cb) and (cb - ca):
        return False
    if ratio >= 0.85:
        return True
    if len(sa) >= 3 and len(sb) >= 3:
        if (len(sa & sb) / len(sa | sb)) >= 0.82:
            return True
    if len(ca) >= 2 and len(cb) >= 2:
        shorter, longer = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
        if shorter <= longer:
            return True
    return False


def _classify_supersede(old_text: str, new_text: str) -> str | None:
    """Return 'negate' if new_text retracts old_text, 'replace' if exclusive slot update, else None."""
    na = _normalize_memory_text(old_text)
    nb = _normalize_memory_text(new_text)
    if not na or not nb or na == nb:
        return None
    sa = set(na.split())
    sb = set(nb.split())

    neg_a = sa & _NEGATION_WORDS
    neg_b = sb & _NEGATION_WORDS
    if bool(neg_a) != bool(neg_b) and (sb & _CHANGE_WORDS):
        ignored = _STOPWORDS | _NEGATION_WORDS | _CHANGE_WORDS | {"partner"}
        core_a = sa - ignored
        core_b = sb - ignored
        if core_a and core_a == core_b:
            return "negate" if neg_b else "replace"

    for slot_words in _EXCLUSIVE_SLOTS.values():
        if (sa & slot_words) and (sb & slot_words):
            return "replace"
    return None


_QUERY_STOPWORDS = _STOPWORDS | frozenset({
    "apa", "siapa", "kapan", "mana", "berapa", "kenapa", "mengapa",
    "bagaimana", "gimana", "sebutkan", "tolong", "saja", "aja",
    "gak", "nggak", "ngga", "tidak", "bukan", "aku", "gue", "gw",
})


def _sanitize_fts_query(text: str) -> str:
    """Turn arbitrary user text into a safe OR-joined FTS5 query (filtering stopwords + stemming)."""
    tokens = re.findall(r"[0-9A-Za-z_]{2,}", text.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok in _QUERY_STOPWORDS:
            continue
        candidates = [tok]
        if len(tok) >= 5 and tok.endswith("kan"):
            candidates.append(tok[:-3])
        elif len(tok) >= 5 and tok.endswith("nya"):
            candidates.append(tok[:-3])
        elif len(tok) >= 4 and tok.endswith("i"):
            candidates.append(tok[:-1])
        for cand in candidates:
            if len(cand) >= 2 and cand not in seen:
                seen.append(cand)
            if len(seen) >= 8:
                break
        if len(seen) >= 8:
            break
    if not seen:
        return ""
    return " OR ".join(f'"{t}"' for t in seen)


@dataclass(frozen=True)
class MemoryItem:
    id: int
    category: str
    key: str
    content: str
    importance: int
    updated_at: str


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    title: str
    compass: dict[str, Any]
    updated_at: str


@dataclass(frozen=True)
class NoteItem:
    id: int
    content: str
    done: bool
    created_at: str


@dataclass(frozen=True)
class ReminderItem:
    id: int
    content: str
    due_at: str
    done: bool
    created_at: str


class MemoryStore:
    """Manages FTS5 owner memories, Fernet-encrypted messages, daily notes, and reminders."""

    def __init__(self, db_path: Path, key_path: Path | None = None) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path = key_path or (db_path.parent / "solus.key")
        self._fernet = self._load_or_create_fernet()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _load_or_create_fernet(self) -> Fernet:
        if self.key_path.exists():
            key = self.key_path.read_bytes().strip()
        else:
            key = Fernet.generate_key()
            self.key_path.write_bytes(key)
            try:
                os.chmod(self.key_path, 0o600)
            except OSError:
                pass
        return Fernet(key)

    def _encrypt(self, text: str) -> str:
        return self._fernet.encrypt(text.encode("utf-8")).decode("ascii")

    def _decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return token

    def _init_schema(self) -> None:
        with self._lock:
            with self._conn:
                self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS owner_memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL DEFAULT 'general',
                        key TEXT NOT NULL UNIQUE,
                        content TEXT NOT NULL,
                        importance INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL
                    );

                    CREATE VIRTUAL TABLE IF NOT EXISTS owner_memories_fts USING fts5(
                        key,
                        category,
                        content,
                        content='owner_memories',
                        content_rowid='id'
                    );

                    CREATE TRIGGER IF NOT EXISTS owner_memories_ai AFTER INSERT ON owner_memories BEGIN
                        INSERT INTO owner_memories_fts(rowid, key, category, content)
                        VALUES (new.id, new.key, new.category, new.content);
                    END;

                    CREATE TRIGGER IF NOT EXISTS owner_memories_ad AFTER DELETE ON owner_memories BEGIN
                        INSERT INTO owner_memories_fts(owner_memories_fts, rowid, key, category, content)
                        VALUES ('delete', old.id, old.key, old.category, old.content);
                    END;

                    CREATE TRIGGER IF NOT EXISTS owner_memories_au AFTER UPDATE ON owner_memories BEGIN
                        INSERT INTO owner_memories_fts(owner_memories_fts, rowid, key, category, content)
                        VALUES ('delete', old.id, old.key, old.category, old.content);
                        INSERT INTO owner_memories_fts(rowid, key, category, content)
                        VALUES (new.id, new.key, new.category, new.content);
                    END;

                    CREATE TABLE IF NOT EXISTS sessions (
                        session_id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        compass_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content_enc TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                    );

                    CREATE TABLE IF NOT EXISTS daily_notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        content TEXT NOT NULL,
                        done INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS reminders (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        content TEXT NOT NULL,
                        due_at TEXT NOT NULL DEFAULT '',
                        done INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    """
                )
            self.deduplicate_memories()

    def upsert_memory(
        self,
        key: str,
        content: str,
        category: str = "general",
        importance: int = 1,
    ) -> None:
        with self._lock:
            now = _utc_now_iso()
            clean_key = key.strip().lower().replace(" ", "_")
            clean_cat = category.strip() or "general"
            clean_content = content.strip()
            if not clean_content:
                return

            with self._conn:
                by_key = self._conn.execute(
                    "SELECT id FROM owner_memories WHERE key = ?",
                    (clean_key,),
                ).fetchone()
                if by_key is not None:
                    self._conn.execute(
                        """
                        UPDATE owner_memories
                        SET category = ?, content = ?, importance = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (clean_cat, clean_content, importance, now, by_key["id"]),
                    )
                    return

                existing_rows = self._conn.execute(
                    "SELECT id, category, content, importance FROM owner_memories ORDER BY importance DESC, updated_at DESC, id ASC"
                ).fetchall()
                for row in existing_rows:
                    action = _classify_supersede(row["content"], clean_content)
                    if action in {"negate", "replace"}:
                        if row["category"] == "profile" and clean_cat != "profile":
                            continue
                        merged_cat = clean_cat if clean_cat != "general" else row["category"]
                        merged_imp = max(int(row["importance"]), importance)
                        self._conn.execute(
                            """
                            UPDATE owner_memories
                            SET key = ?, category = ?, content = ?, importance = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (clean_key, merged_cat, clean_content, merged_imp, now, row["id"]),
                        )
                        return
                for row in existing_rows:
                    if _are_memories_similar(row["content"], clean_content):
                        merged_cat = clean_cat if row["category"] == "general" and clean_cat != "general" else row["category"]
                        merged_content = clean_content if len(clean_content) > len(row["content"]) else row["content"]
                        merged_imp = max(int(row["importance"]), importance)
                        self._conn.execute(
                            """
                            UPDATE owner_memories
                            SET category = ?, content = ?, importance = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (merged_cat, merged_content, merged_imp, now, row["id"]),
                        )
                        if len(merged_content) > len(row["content"]):
                            self.deduplicate_memories()
                        return

                self._conn.execute(
                    """
                    INSERT INTO owner_memories (category, key, content, importance, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (clean_cat, clean_key, clean_content, importance, now),
                )

    def deduplicate_memories(self) -> int:
        """Remove exact and near-duplicate owner memories, keeping the highest-priority entry."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content FROM owner_memories ORDER BY importance DESC, LENGTH(content) DESC, updated_at DESC, id ASC"
            ).fetchall()
            kept_contents: list[str] = []
            to_delete: list[int] = []
            for row in rows:
                if any(_are_memories_similar(row["content"], k) for k in kept_contents):
                    to_delete.append(int(row["id"]))
                else:
                    kept_contents.append(row["content"])
            if to_delete:
                placeholders = ",".join("?" for _ in to_delete)
                with self._conn:
                    self._conn.execute(
                        f"DELETE FROM owner_memories WHERE id IN ({placeholders})",
                        to_delete,
                    )
            return len(to_delete)

    def list_memories(self, category: str | None = None, limit: int = 20) -> list[MemoryItem]:
        with self._lock:
            if category:
                rows = self._conn.execute(
                    "SELECT * FROM owner_memories WHERE category = ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (category, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM owner_memories ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                MemoryItem(
                    id=r["id"],
                    category=r["category"],
                    key=r["key"],
                    content=r["content"],
                    importance=r["importance"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def update_memory(self, memory_id: int, content: str, category: str | None = None) -> bool:
        with self._lock:
            clean_content = content.strip()
            if not clean_content:
                return False
            now = _utc_now_iso()
            with self._conn:
                if category is not None and category.strip():
                    cur = self._conn.execute(
                        "UPDATE owner_memories SET content = ?, category = ?, updated_at = ? WHERE id = ?",
                        (clean_content, category.strip().lower(), now, memory_id),
                    )
                else:
                    cur = self._conn.execute(
                        "UPDATE owner_memories SET content = ?, updated_at = ? WHERE id = ?",
                        (clean_content, now, memory_id),
                    )
                return cur.rowcount > 0

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM owner_memories WHERE id = ?", (memory_id,))
                return cur.rowcount > 0

    def search_memories(self, query: str, limit: int = 3) -> list[MemoryItem]:
        """Fast FTS5 search for pre-fetching relevant owner context."""
        with self._lock:
            fts_query = _sanitize_fts_query(query)
            if not fts_query:
                return []
            rows = self._conn.execute(
                """
                SELECT m.*
                FROM owner_memories_fts f
                JOIN owner_memories m ON m.id = f.rowid
                WHERE owner_memories_fts MATCH ?
                ORDER BY bm25(owner_memories_fts), m.importance DESC
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
            return [
                MemoryItem(
                    id=r["id"],
                    category=r["category"],
                    key=r["key"],
                    content=r["content"],
                    importance=r["importance"],
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def ensure_session(self, session_id: str, title: str = "Obrolan Baru") -> SessionRecord:
        with self._lock:
            now = _utc_now_iso()
            with self._conn:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO sessions (session_id, title, compass_json, created_at, updated_at)
                    VALUES (?, ?, '{}', ?, ?)
                    """,
                    (session_id, title, now, now),
                )
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            assert row is not None
            return SessionRecord(
                session_id=row["session_id"],
                title=row["title"],
                compass=json.loads(row["compass_json"] or "{}"),
                updated_at=row["updated_at"],
            )

    def list_sessions(self, limit: int = 30) -> list[SessionRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [
                SessionRecord(
                    session_id=r["session_id"],
                    title=r["title"],
                    compass=json.loads(r["compass_json"] or "{}"),
                    updated_at=r["updated_at"],
                )
                for r in rows
            ]

    def rename_session(self, session_id: str, title: str) -> None:
        with self._lock:
            now = _utc_now_iso()
            with self._conn:
                self._conn.execute(
                    "UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                    (title.strip()[:80] or "Obrolan", now, session_id),
                )

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
                cur = self._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
                return cur.rowcount > 0

    def update_compass(self, session_id: str, compass: dict[str, Any]) -> None:
        with self._lock:
            now = _utc_now_iso()
            with self._conn:
                self._conn.execute(
                    "UPDATE sessions SET compass_json = ?, updated_at = ? WHERE session_id = ?",
                    (json.dumps(compass, ensure_ascii=False), now, session_id),
                )

    def append_message(self, session_id: str, role: str, content: str) -> None:
        with self._lock:
            now = _utc_now_iso()
            self.ensure_session(session_id)
            with self._conn:
                self._conn.execute(
                    "INSERT INTO messages (session_id, role, content_enc, created_at) VALUES (?, ?, ?, ?)",
                    (session_id, role, self._encrypt(content), now),
                )
                self._conn.execute(
                    "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
                    (now, session_id),
                )

    def get_previous_session_context(self, exclude_session_id: str) -> dict[str, str] | None:
        """Return topic/open_thread from the most recent prior session with a non-empty compass."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT title, compass_json
                FROM sessions
                WHERE session_id != ? AND compass_json != '{}'
                ORDER BY updated_at DESC
                LIMIT 5
                """,
                (exclude_session_id,),
            ).fetchall()
            for r in rows:
                data = json.loads(r["compass_json"] or "{}")
                topic = str(data.get("topic") or "").strip()
                open_thread = str(data.get("open_thread") or "").strip()
                if topic or open_thread:
                    return {
                        "title": str(r["title"] or ""),
                        "topic": topic,
                        "open_thread": open_thread,
                    }
            return None

    def search_messages(
        self,
        query: str,
        session_id: str,
        limit: int = 3,
        skip_recent: int = 8,
    ) -> list[dict[str, str]]:
        """Search older encrypted messages within the active session only."""
        raw_tokens = re.findall(r"[0-9A-Za-z_]{2,}", query.lower())
        q_tokens: set[str] = set()
        for t in raw_tokens:
            if t in _QUERY_STOPWORDS:
                continue
            q_tokens.add(t)
            for suf in ("kan", "nya", "an", "i"):
                if len(t) > len(suf) + 2 and t.endswith(suf):
                    q_tokens.add(t[: -len(suf)])
                    break
        if not q_tokens:
            return []

        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content_enc
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT 150
                """,
                (session_id,),
            ).fetchall()
            older = rows[skip_recent:] if skip_recent > 0 else rows
            scored: list[tuple[int, str, str]] = []
            for r in older:
                plain = self._decrypt(r["content_enc"])
                msg_tokens = set(re.findall(r"[0-9A-Za-z_]{2,}", plain.lower()))
                hits = len(q_tokens & msg_tokens)
                if hits > 0:
                    snippet = plain.strip().replace("\n", " ")[:140]
                    scored.append((hits, r["role"], snippet))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [{"role": role, "content": snip} for _, role, snip in scored[:limit]]

    def get_recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, str]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT role, content_enc
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
            return [
                {"role": r["role"], "content": self._decrypt(r["content_enc"])}
                for r in reversed(rows)
            ]

    def add_note(self, content: str) -> int:
        with self._lock:
            now = _utc_now_iso()
            with self._conn:
                active = self._conn.execute("SELECT COUNT(*) FROM daily_notes WHERE done = 0").fetchone()[0]
                if active == 0:
                    self._conn.execute("DELETE FROM daily_notes WHERE done = 1")
                    self._conn.execute("DELETE FROM sqlite_sequence WHERE name = 'daily_notes'")
                cur = self._conn.execute(
                    "INSERT INTO daily_notes (content, done, created_at) VALUES (?, 0, ?)",
                    (content.strip(), now),
                )
                return int(cur.lastrowid or 0)

    def list_notes(self, include_done: bool = False, limit: int = 20) -> list[NoteItem]:
        with self._lock:
            if include_done:
                rows = self._conn.execute(
                    "SELECT * FROM daily_notes ORDER BY done ASC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM daily_notes WHERE done = 0 ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                NoteItem(
                    id=r["id"],
                    content=r["content"],
                    done=bool(r["done"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def mark_note_done(self, note_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("UPDATE daily_notes SET done = 1 WHERE id = ?", (note_id,))
                return cur.rowcount > 0

    def update_note(self, note_id: int, content: str) -> bool:
        with self._lock:
            clean = content.strip()
            if not clean:
                return False
            with self._conn:
                cur = self._conn.execute("UPDATE daily_notes SET content = ? WHERE id = ?", (clean, note_id))
                return cur.rowcount > 0

    def delete_note(self, note_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM daily_notes WHERE id = ?", (note_id,))
                return cur.rowcount > 0

    def add_reminder(self, content: str, due_at: str = "") -> int:
        with self._lock:
            now = _utc_now_iso()
            with self._conn:
                active = self._conn.execute("SELECT COUNT(*) FROM reminders WHERE done = 0").fetchone()[0]
                if active == 0:
                    self._conn.execute("DELETE FROM reminders WHERE done = 1")
                    self._conn.execute("DELETE FROM sqlite_sequence WHERE name = 'reminders'")
                cur = self._conn.execute(
                    "INSERT INTO reminders (content, due_at, done, created_at) VALUES (?, ?, 0, ?)",
                    (content.strip(), due_at.strip(), now),
                )
                return int(cur.lastrowid or 0)

    def list_reminders(self, include_done: bool = False, limit: int = 20) -> list[ReminderItem]:
        with self._lock:
            if include_done:
                rows = self._conn.execute(
                    "SELECT * FROM reminders ORDER BY done ASC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM reminders WHERE done = 0 ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [
                ReminderItem(
                    id=r["id"],
                    content=r["content"],
                    due_at=r["due_at"],
                    done=bool(r["done"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def mark_reminder_done(self, reminder_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (reminder_id,))
                return cur.rowcount > 0

    def update_reminder(self, reminder_id: int, content: str, due_at: str | None = None) -> bool:
        with self._lock:
            clean = content.strip()
            if not clean:
                return False
            with self._conn:
                if due_at is not None:
                    cur = self._conn.execute(
                        "UPDATE reminders SET content = ?, due_at = ? WHERE id = ?",
                        (clean, due_at.strip(), reminder_id),
                    )
                else:
                    cur = self._conn.execute(
                        "UPDATE reminders SET content = ? WHERE id = ?",
                        (clean, reminder_id),
                    )
                return cur.rowcount > 0

    def delete_reminder(self, reminder_id: int) -> bool:
        with self._lock:
            with self._conn:
                cur = self._conn.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
                return cur.rowcount > 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
