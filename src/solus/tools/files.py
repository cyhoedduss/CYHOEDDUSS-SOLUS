"""File output tool so SOLUS can save text/code/SVG files and send them to the Web UI."""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path
from typing import Callable

from solus.tools.events import emit_file_event, emit_tool_event

ALLOWED_EXTS = {
    ".txt", ".md", ".csv", ".json", ".py", ".js", ".ts",
    ".html", ".css", ".svg", ".sh", ".xml", ".yaml", ".yml",
    ".ini", ".cfg", ".log",
}
IMAGE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp"}
MAX_BYTES = 512 * 1024


def _safe_filename(raw: str) -> str:
    name = Path(str(raw or "").strip()).name
    if not name:
        return "output.txt"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._-") or "output"
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        ext = ".txt"
    return f"{stem[:60]}{ext}"


def _unique_path(outputs_dir: Path, filename: str) -> Path:
    candidate = outputs_dir / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    ext = candidate.suffix
    for i in range(2, 100):
        alt = outputs_dir / f"{stem}_{i}{ext}"
        if not alt.exists():
            return alt
    return outputs_dir / f"{stem}_out{ext}"


def make_file_tools(outputs_dir: Path) -> list[Callable[..., str]]:
    def create_file(filename: str, content: str) -> str:
        """Create a downloadable file (text, code, markdown, csv, json, html, or svg) for the user."""
        safe_name = _safe_filename(filename)
        payload = str(content or "")
        encoded = payload.encode("utf-8")
        if not encoded.strip():
            return "Isi file tidak boleh kosong."
        if len(encoded) > MAX_BYTES:
            return f"Isi file terlalu besar ({len(encoded)} byte, maks {MAX_BYTES} byte)."

        emit_tool_event("create_file", safe_name, "running")
        try:
            outputs_dir.mkdir(parents=True, exist_ok=True)
            target = _unique_path(outputs_dir, safe_name)
            target.write_bytes(encoded)
        except Exception as exc:
            emit_tool_event("create_file", safe_name, "done")
            return f"Gagal menyimpan file {safe_name}: {exc}"

        saved_name = target.name
        ext = target.suffix.lower()
        kind = "image" if ext in IMAGE_EXTS else "file"
        meta = {
            "name": saved_name,
            "saved_name": saved_name,
            "kind": kind,
            "size_bytes": len(encoded),
            "url": f"/api/outputs/{urllib.parse.quote(saved_name)}",
            "preview_url": f"/api/outputs/{urllib.parse.quote(saved_name)}?inline=1",
        }
        emit_file_event(meta)
        emit_tool_event("create_file", saved_name, "done")
        return f"File berhasil dibuat dan dikirim ke pengguna: {saved_name} ({len(encoded)} byte). Sertakan keterangan singkat saja."

    return [create_file]
