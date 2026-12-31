"""Memory tools bound to the active SolusStore (SQLite + FTS5)."""

from __future__ import annotations

from typing import Callable

from solus.memory.store import SolusStore
from solus.tools.events import emit_tool_event


def make_memory_tools(store: SolusStore) -> list[Callable[..., str]]:
    def save_memory(content: str, tag: str = "umum") -> str:
        """Simpan fakta atau preferensi permanen tentang pengguna ke memori jangka panjang (bukan catatan harian)."""
        clean = (content or "").strip()
        if not clean:
            return "Isi memori tidak boleh kosong."
        emit_tool_event("save_memory", "Menyimpan ke memori...")
        mem = store.add_memory(clean, tag=tag or "umum")
        return f"Tersimpan di memori (tag: {mem['tag']}): {mem['content']}"

    def search_memories(query: str) -> str:
        """Cari fakta atau preferensi pengguna yang pernah disimpan di memori jangka panjang."""
        q = (query or "").strip()
        if not q:
            return "Kata kunci pencarian memori tidak boleh kosong."
        emit_tool_event("search_memories", f'Mencari memori: "{q[:30]}"...')
        hits = store.search_memories(q, limit=6)
        if not hits:
            return f"Tidak ada memori yang cocok dengan: {q}"
        lines = [f"Memori ditemukan untuk '{q}':"]
        for m in hits:
            lines.append(f"- [{m['tag']}] {m['content']}")
        return "\n".join(lines)

    return [save_memory, search_memories]
