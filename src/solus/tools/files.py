"""Sandboxed workspace file tools (list, create, read, edit, delete) inside outputs_dir."""

from __future__ import annotations

import os
import re
import tempfile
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
MAX_READ_CHARS = 3000


def _safe_filename(raw: str) -> str:
    name = Path(str(raw or "").strip()).name
    if not name:
        return "output.txt"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._-") or "output"
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        ext = ".txt"
    return f"{stem[:60]}{ext}"


def _resolve_existing_file(outputs_dir: Path, raw: str) -> tuple[Path | None, str]:
    """Strictly resolve a filename inside outputs_dir. Blocks traversal, dotfiles, and symlinks outside."""
    text = str(raw or "").strip()
    if not text:
        return None, "Nama file tidak boleh kosong."
    if "/" in text or "\\" in text or ".." in text or text.startswith("."):
        return None, "Akses ditolak: hanya boleh mengakses nama file di dalam workspace SOLUS."
    root = outputs_dir.resolve()
    candidate = (root / text).resolve()
    if candidate.parent != root:
        return None, "Akses ditolak: path berada di luar workspace SOLUS."
    if not candidate.exists() or not candidate.is_file():
        return None, f"File '{text}' tidak ditemukan di workspace SOLUS."
    if candidate.suffix.lower() not in ALLOWED_EXTS:
        return None, f"Ekstensi file '{candidate.suffix}' tidak didukung."
    return candidate, ""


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
        """Buat file baru (teks, kode, md, csv, json, html, svg) di workspace SOLUS."""
        safe_name = _safe_filename(filename)
        payload = str(content or "")
        encoded = payload.encode("utf-8")
        if not encoded.strip():
            return "Isi file tidak boleh kosong."
        if len(encoded) > MAX_BYTES:
            return f"Isi file terlalu besar ({len(encoded)} byte, maks {MAX_BYTES} byte)."

        emit_tool_event("create_file", safe_name, "running")
        tmp_name = ""
        try:
            outputs_dir.mkdir(parents=True, exist_ok=True)
            target = _unique_path(outputs_dir, safe_name)
            fd, tmp_name = tempfile.mkstemp(prefix=".solus_new_", suffix=".tmp", dir=str(target.parent))
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
            os.replace(tmp_name, target)
            tmp_name = ""
        except Exception as exc:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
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

    def list_files() -> str:
        """Lihat daftar semua file di folder workspace SOLUS (outputs_dir)."""
        emit_tool_event("list_files", "workspace", "running")
        try:
            if not outputs_dir.exists():
                emit_tool_event("list_files", "workspace", "done")
                return "Workspace SOLUS masih kosong."
            files = sorted(
                (p for p in outputs_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in ALLOWED_EXTS),
                key=lambda p: p.name.lower(),
            )
        except Exception as exc:
            emit_tool_event("list_files", "workspace", "done")
            return f"Gagal membaca daftar file: {exc}"
        emit_tool_event("list_files", "workspace", "done")
        if not files:
            return "Workspace SOLUS masih kosong."
        lines = [f"{i}. {p.name} ({p.stat().st_size} byte)" for i, p in enumerate(files[:50], start=1)]
        if len(files) > 50:
            lines.append(f"... (+{len(files) - 50} file lainnya)")
        return "File di workspace SOLUS:\n" + "\n".join(lines)

    def read_file(filename: str) -> str:
        """Baca isi file teks di dalam folder workspace SOLUS."""
        emit_tool_event("read_file", str(filename or "")[:40], "running")
        target, err = _resolve_existing_file(outputs_dir, filename)
        if err or target is None:
            emit_tool_event("read_file", str(filename or "")[:40], "done")
            return err
        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            emit_tool_event("read_file", target.name, "done")
            return f"Gagal membaca file {target.name}: {exc}"
        emit_tool_event("read_file", target.name, "done")
        if len(content) > MAX_READ_CHARS:
            return f"Isi {target.name} (dipotong ke {MAX_READ_CHARS} karakter pertama):\n{content[:MAX_READ_CHARS]}..."
        return f"Isi {target.name}:\n{content}"

    def edit_file(filename: str, old_text: str, new_text: str) -> str:
        """Ganti old_text yang persis sama dengan new_text di file workspace SOLUS."""
        emit_tool_event("edit_file", str(filename or "")[:40], "running")
        target, err = _resolve_existing_file(outputs_dir, filename)
        if err or target is None:
            emit_tool_event("edit_file", str(filename or "")[:40], "done")
            return err
        needle = str(old_text or "")
        replacement = str(new_text or "")
        if not needle:
            emit_tool_event("edit_file", target.name, "done")
            return "old_text tidak boleh kosong."
        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            emit_tool_event("edit_file", target.name, "done")
            return f"Gagal membaca file {target.name}: {exc}"
        count = content.count(needle)
        if count == 0:
            emit_tool_event("edit_file", target.name, "done")
            return f"Teks lama tidak ditemukan di {target.name}. Panggil read_file dulu untuk menyalin teks persisnya."
        if count > 1:
            emit_tool_event("edit_file", target.name, "done")
            return f"Teks lama cocok {count} kali di {target.name}; sertakan konteks lebih spesifik."
        updated = content.replace(needle, replacement, 1)
        encoded = updated.encode("utf-8")
        if len(encoded) > MAX_BYTES:
            emit_tool_event("edit_file", target.name, "done")
            return f"Ukuran file hasil edit melebihi batas ({MAX_BYTES} byte)."
        fd, tmp_name = tempfile.mkstemp(prefix=".solus_edit_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
            os.replace(tmp_name, target)
        except Exception as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            emit_tool_event("edit_file", target.name, "done")
            return f"Gagal menyimpan perubahan {target.name}: {exc}"
        emit_tool_event("edit_file", target.name, "done")
        return f"File {target.name} berhasil diperbarui ({len(encoded)} byte)."

    def delete_file(filename: str) -> str:
        """Hapus file di dalam folder workspace SOLUS."""
        emit_tool_event("delete_file", str(filename or "")[:40], "running")
        target, err = _resolve_existing_file(outputs_dir, filename)
        if err or target is None:
            emit_tool_event("delete_file", str(filename or "")[:40], "done")
            return err
        name = target.name
        try:
            target.unlink()
        except Exception as exc:
            emit_tool_event("delete_file", name, "done")
            return f"Gagal menghapus file {name}: {exc}"
        emit_tool_event("delete_file", name, "done")
        return f"File {name} berhasil dihapus dari workspace SOLUS."

    return [create_file, list_files, read_file, edit_file, delete_file]
