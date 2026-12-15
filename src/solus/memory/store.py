"""SQLite + FTS5 personal memory store with encrypted chat history, notes, and reminders."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitize_fts_query(text: str) -> str:
    """Turn arbitrary user text into a safe OR-joined FTS5 query."""
    tokens = re.findall(r"[0-9A-Za-z_]{2,}", text.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok not in seen:
            seen.append(tok)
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

    def upsert_memory(
        self,
        key: str,
        content: str,
        category: str = "general",
        importance: int = 1,
    ) -> None:
        now = _utc_now_iso()
        clean_key = key.strip().lower().replace(" ", "_")
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO owner_memories (category, key, content, importance, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    category = excluded.category,
                    content = excluded.content,
                    importance = excluded.importance,
                    updated_at = excluded.updated_at
                """,
                (category.strip(), clean_key, content.strip(), importance, now),
            )

    def list_memories(self, category: str | None = None, limit: int = 20) -> list[MemoryItem]:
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

    def delete_memory(self, memory_id: int) -> bool:
        with self._conn:
            cur = self._conn.execute("DELETE FROM owner_memories WHERE id = ?", (memory_id,))
            return cur.rowcount > 0

    def search_memories(self, query: str, limit: int = 3) -> list[MemoryItem]:
        """Fast FTS5 search for pre-fetching relevant owner context."""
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
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                (title.strip()[:80] or "Obrolan", now, session_id),
            )

    def delete_session(self, session_id: str) -> bool:
        with self._conn:
            self._conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
            cur = self._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0

    def update_compass(self, session_id: str, compass: dict[str, Any]) -> None:
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                "UPDATE sessions SET compass_json = ?, updated_at = ? WHERE session_id = ?",
                (json.dumps(compass, ensure_ascii=False), now, session_id),
            )

    def append_message(self, session_id: str, role: str, content: str) -> None:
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

    def get_recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, str]]:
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
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO daily_notes (content, done, created_at) VALUES (?, 0, ?)",
                (content.strip(), now),
            )
            return int(cur.lastrowid or 0)

    def list_notes(self, include_done: bool = False, limit: int = 20) -> list[NoteItem]:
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
        with self._conn:
            cur = self._conn.execute("UPDATE daily_notes SET done = 1 WHERE id = ?", (note_id,))
            return cur.rowcount > 0

    def add_reminder(self, content: str, due_at: str = "") -> int:
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                "INSERT INTO reminders (content, due_at, done, created_at) VALUES (?, ?, 0, ?)",
                (content.strip(), due_at.strip(), now),
            )
            return int(cur.lastrowid or 0)

    def list_reminders(self, include_done: bool = False, limit: int = 20) -> list[ReminderItem]:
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
        with self._conn:
            cur = self._conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (reminder_id,))
            return cur.rowcount > 0

    def close(self) -> None:
        self._conn.close()
