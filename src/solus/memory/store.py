"""SQLite + FTS5 local persistence for SOLUS (sessions, messages, memories)."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any


def _now() -> int:
    return int(time.time())


_ID_STOPWORDS = frozenset(
    """ada adalah agar aku anda apa apakah atau bagaimana bagi bahwa banyak berapa bisa buat buatkan dalam dan dari dengan di dia dong ini itu jadi jangan jelaskan juga kah kalau kami kamu karena ke kenapa kita lagi lalu mana mau mengapa mereka pada paling punya saja sama sangat saya sebagai seperti siapa sih sudah tanpa tapi tentang tidak tolong untuk ya yang""".split()
)


def _query_tokens(raw: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for tok in re.findall(r"[\w]+", (raw or "").lower()):
        if len(tok) < 2 or tok in _ID_STOPWORDS or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
        if len(out) >= 8:
            break
    return out


def _fts_query(raw: str) -> str:
    clean = _query_tokens(raw)
    if not clean:
        return ""
    return " OR ".join(f'"{t}"*' for t in clean)


class SolusStore:
    """Thread-safe local SQLite store with optional FTS5 memory recall."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._fts_enabled = False
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA temp_store=MEMORY;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA busy_timeout=3000;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    tag TEXT NOT NULL DEFAULT 'umum',
                    created_at INTEGER NOT NULL
                );

                """
            )
            try:
                cur.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(id UNINDEXED, content, tag);"
                )
                self._fts_enabled = True
            except sqlite3.OperationalError:
                self._fts_enabled = False
            self._conn.commit()

    # ---------- Sessions & Messages ----------
    def create_session(self, title: str = "Sesi Baru") -> dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        ts = _now()
        clean_title = (title or "Sesi Baru").strip()[:80]
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions(id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (sid, clean_title, ts, ts),
            )
            self._conn.commit()
        return {"id": sid, "title": clean_title, "created_at": ts, "updated_at": ts}

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, created_at, updated_at FROM sessions ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, title, created_at, updated_at FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        return dict(row) if row else None

    def rename_session(self, session_id: str, title: str) -> bool:
        clean = (title or "").strip()[:80]
        if not clean:
            return False
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
                (clean, _now(), session_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def add_message(self, session_id: str, role: str, content: str) -> dict[str, Any]:
        ts = _now()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages(session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, content, ts),
            )
            self._conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (ts, session_id),
            )
            self._conn.commit()
            mid = cur.lastrowid
        return {"id": mid, "session_id": session_id, "role": role, "content": content, "created_at": ts}

    def list_messages(
        self,
        session_id: str,
        limit: int = 100,
        *,
        before_id: int | None = None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if before_id is not None:
                rows = self._conn.execute(
                    """
                    SELECT id, session_id, role, content, created_at
                    FROM messages
                    WHERE session_id = ? AND id < ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (session_id, int(before_id), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, session_id, role, content, created_at
                    FROM messages
                    WHERE session_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (session_id, limit),
                ).fetchall()
        rows.reverse()
        return [dict(r) for r in rows]

    # ---------- Memories (FTS5) ----------
    def add_memory(self, content: str, tag: str = "umum") -> dict[str, Any]:
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Isi memori tidak boleh kosong.")
        mid = uuid.uuid4().hex[:12]
        clean_tag = (tag or "umum").strip()[:40]
        ts = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO memories(id, content, tag, created_at) VALUES (?, ?, ?, ?)",
                (mid, clean, clean_tag, ts),
            )
            if self._fts_enabled:
                self._conn.execute(
                    "INSERT INTO memories_fts(id, content, tag) VALUES (?, ?, ?)",
                    (mid, clean, clean_tag),
                )
            self._conn.commit()
        return {"id": mid, "content": clean, "tag": clean_tag, "created_at": ts}

    def count_memories(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        return int(row[0]) if row else 0

    def list_memories(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, content, tag, created_at FROM memories ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def search_memories(self, query: str, limit: int = 4) -> list[dict[str, Any]]:
        tokens = _query_tokens(query)
        if not tokens:
            return []
        fts_q = " OR ".join(f'"{t}"*' for t in tokens)
        with self._lock:
            if self._fts_enabled:
                try:
                    rows = self._conn.execute(
                        """
                        SELECT m.id, m.content, m.tag, m.created_at
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.id
                        WHERE memories_fts MATCH ?
                        ORDER BY rank
                        LIMIT ?
                        """,
                        (fts_q, limit),
                    ).fetchall()
                    return [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    pass
            clauses = " OR ".join(["(content LIKE ? OR tag LIKE ?)"] * len(tokens))
            params: list[Any] = []
            for tok in tokens:
                pat = f"%{tok}%"
                params.extend([pat, pat])
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT id, content, tag, created_at FROM memories WHERE {clauses} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def update_memory(self, memory_id: str, content: str, tag: str | None = None) -> dict[str, Any] | None:
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Isi memori tidak boleh kosong.")
        with self._lock:
            row = self._conn.execute(
                "SELECT id, content, tag, created_at FROM memories WHERE id = ?",
                (memory_id,),
            ).fetchone()
            if not row:
                return None
            new_tag = ((tag if tag is not None else row["tag"]) or "umum").strip()[:40]
            self._conn.execute(
                "UPDATE memories SET content = ?, tag = ? WHERE id = ?",
                (clean, new_tag, memory_id),
            )
            if self._fts_enabled:
                self._conn.execute("DELETE FROM memories_fts WHERE id = ?", (memory_id,))
                self._conn.execute(
                    "INSERT INTO memories_fts(id, content, tag) VALUES (?, ?, ?)",
                    (memory_id, clean, new_tag),
                )
            self._conn.commit()
            return {"id": memory_id, "content": clean, "tag": new_tag, "created_at": row["created_at"]}

    def delete_memory(self, memory_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            if self._fts_enabled:
                self._conn.execute("DELETE FROM memories_fts WHERE id = ?", (memory_id,))
            self._conn.commit()
            return cur.rowcount > 0
