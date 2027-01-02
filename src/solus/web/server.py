"""Lean ThreadingHTTPServer serving separated static Web UI and REST/SSE APIs."""

from __future__ import annotations

import base64
import json
import re
import uuid
import mimetypes
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from solus.chat.service import ChatService
from solus.config import DEFAULT_PERSONA_PROMPT, RuntimeSettings, SolusConfig
from solus.engine.base import BaseEngine
from solus.engine.registry import available_engines, create_engine
from solus.memory.store import SolusStore
from solus.tools.events import set_file_listener, set_tool_listener

STATIC_DIR = Path(__file__).parent / "static"
_STATIC_CACHE: dict[str, tuple[int, str, bytes]] = {}
_STREAM_CHUNK = 65536
_MAX_JSON_BYTES = 1 * 1024 * 1024
_MAX_UPLOAD_JSON_BYTES = 15 * 1024 * 1024


class SolusApp:
    """Shared runtime state injected into HTTP request handlers."""

    def __init__(
        self,
        config: SolusConfig,
        *,
        engine: BaseEngine | None = None,
        store: SolusStore | None = None,
    ) -> None:
        self.config = config
        self.config.ensure_dirs()
        self.settings = config.load_settings()
        self.store = store or SolusStore(config.db_path)
        self.engine = engine or create_engine(config, self.settings)
        self.chat = ChatService(config, self.store, self.engine, self.settings)
        self._lock = threading.RLock()
        self._cancel_event = threading.Event()
        self.server: ThreadingHTTPServer | None = None

    def apply_settings(self, patch: dict[str, Any]) -> RuntimeSettings:
        with self._lock:
            current = self.settings
            allowed = set(RuntimeSettings.__dataclass_fields__.keys())
            merged = {k: getattr(current, k) for k in allowed}
            for k, v in patch.items():
                if k in allowed and v is not None:
                    merged[k] = v
            new_settings = RuntimeSettings(**merged).normalized()
            need_rebuild = (
                new_settings.engine != current.engine
                or new_settings.model_path != current.model_path
                or new_settings.backend != current.backend
                or new_settings.cache != current.cache
                or new_settings.max_num_tokens != current.max_num_tokens
                or new_settings.vision_enabled != current.vision_enabled
                or new_settings.openai_base_url != current.openai_base_url
                or new_settings.openai_api_key != current.openai_api_key
                or new_settings.openai_model != current.openai_model
            )
            self.config.save_settings(new_settings)
            self.settings = new_settings
            if need_rebuild:
                try:
                    self.engine.unload()
                except Exception:
                    pass
                self.engine = create_engine(self.config, new_settings)
            elif new_settings.tools_enabled != current.tools_enabled:
                reset_fn = getattr(self.engine, "reset_conversation", None)
                if callable(reset_fn):
                    reset_fn()
            self.chat.set_engine(self.engine, new_settings)
            return new_settings

    def reset_cancel(self) -> threading.Event:
        with self._lock:
            self._cancel_event = threading.Event()
            return self._cancel_event

    def request_cancel(self) -> None:
        with self._lock:
            ev = self._cancel_event
        ev.set()
        cancel_fn = getattr(self.engine, "cancel_active", None)
        if callable(cancel_fn):
            try:
                cancel_fn()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            try:
                self.engine.unload()
            except Exception:
                pass
            self.store.close()


def _make_handler(app: SolusApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/")
            if not clean:
                clean = "index.html"
            target = (STATIC_DIR / clean).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self._send_json({"error": "File tidak ditemukan"}, 404)
                return
            key = str(target)
            try:
                mtime_ns = target.stat().st_mtime_ns
            except OSError:
                mtime_ns = 0
            cached = _STATIC_CACHE.get(key)
            if cached is not None and cached[0] == mtime_ns:
                _, mime_str, data = cached
            else:
                mime, _ = mimetypes.guess_type(key)
                mime_str = f"{mime or 'application/octet-stream'}; charset=utf-8"
                data = target.read_bytes()
                _STATIC_CACHE[key] = (mtime_ns, mime_str, data)
            self.send_response(200)
            self.send_header("Content-Type", mime_str)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _stream_file(self, target: Path, mime: str, *, disposition: str | None = None, nosniff: bool = False) -> None:
            size = target.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", mime)
            if disposition:
                self.send_header("Content-Disposition", disposition)
            self.send_header("Content-Length", str(size))
            if nosniff:
                self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "private, max-age=3600")
            self.end_headers()
            with target.open("rb") as fh:
                while True:
                    chunk = fh.read(_STREAM_CHUNK)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

        def _read_json(self, *, max_bytes: int = _MAX_JSON_BYTES) -> tuple[dict[str, Any], int]:
            raw_len = (self.headers.get("Content-Length") or "0").strip()
            try:
                length = int(raw_len)
            except ValueError:
                return {}, 400
            if length < 0:
                return {}, 400
            if length == 0:
                return {}, 0
            if length > max_bytes:
                return {}, 413
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
                return (data, 0) if isinstance(data, dict) else ({}, 400)
            except json.JSONDecodeError:
                return {}, 400

        def _sse_send(self, event: dict[str, Any]) -> None:
            chunk = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._send_static("index.html")
                return
            if path.startswith("/static/"):
                self._send_static(path[len("/static/") :])
                return
            if path == "/health":
                from solus import __version__ as solus_version
                st = app.engine.status().to_dict()
                is_online = bool(st.get("online"))
                self._send_json({
                    "ok": True,
                    "service": "solus",
                    "version": solus_version,
                    "state": "online" if is_online else "offline",
                    "online": is_online,
                    "loaded": is_online,
                    "engine": st.get("engine", ""),
                    "backend": st.get("backend", ""),
                    "model": st.get("model", ""),
                    "detail": st.get("detail", ""),
                })
                return
            if path == "/api/status":
                st = app.engine.status().to_dict()
                st["available_engines"] = available_engines()
                self._send_json(st)
                return
            if path == "/api/commands":
                from solus.ui.commands import COMMAND_SPECS

                cmds = [
                    {
                        "cmd": base,
                        "usage": usage,
                        "desc": desc,
                        "category": cat,
                        "insert": f"{base} " if ("<" in usage or "[" in usage) else base,
                    }
                    for cat, base, usage, desc in COMMAND_SPECS
                    if base not in ("/clear", "/back", "/exit", "/file")
                ]
                self._send_json({"commands": cmds})
                return
            if path == "/api/sessions":
                self._send_json({"sessions": app.store.list_sessions()})
                return
            if path == "/api/messages":
                sid = (qs.get("session_id") or [""])[0]
                if not sid:
                    self._send_json({"title": "", "messages": []})
                    return
                sess = app.store.get_session(sid)
                try:
                    limit = max(1, min(200, int((qs.get("limit") or ["40"])[0])))
                except ValueError:
                    limit = 40
                before_raw = (qs.get("before_id") or [""])[0].strip()
                before_id = int(before_raw) if before_raw.isdigit() else None
                rows = app.store.list_messages(sid, limit=limit + 1, before_id=before_id)
                has_more = len(rows) > limit
                msgs = rows[-limit:] if has_more else rows
                self._send_json({"title": sess["title"] if sess else "", "messages": msgs, "has_more": has_more})
                return
            if path == "/api/memories":
                self._send_json({"memories": app.store.list_memories()})
                return
            if path == "/api/notes":
                from datetime import datetime
                from solus.tools.notes import _countdown_label, _format_id_date, _load_and_prune

                today_iso = datetime.now().strftime("%Y-%m-%d")
                entries = _load_and_prune(app.config.notes_path)
                items = []
                for idx, e in enumerate(entries, start=1):
                    cd = _countdown_label(e.target_date, today_iso) if e.target_date else ""
                    items.append({
                        "num": idx,
                        "text": e.text,
                        "date_label": _format_id_date(e.date),
                        "target_label": _format_id_date(e.target_date) if e.target_date else "",
                        "countdown": cd,
                        "line": e.format_line(idx, today_iso=today_iso),
                    })
                self._send_json({"items": items, "count": len(items)})
                return
            if path == "/api/persona":
                self._send_json({"persona": app.config.load_persona()})
                return
            if path == "/api/models":
                self._send_json({"models": app.engine.list_models()})
                return
            if path == "/api/settings":
                self._send_json(
                    {
                        "settings": app.settings.to_public_dict(),
                        "available_engines": available_engines(),
                    }
                )
                return
            if path.startswith("/api/uploads/"):
                fname = urllib.parse.unquote(path[len("/api/uploads/") :]).strip()
                uploads_root = app.config.uploads_dir.resolve()
                target = (uploads_root / Path(fname).name).resolve()
                if not str(target).startswith(str(uploads_root)) or not target.is_file():
                    self._send_json({"error": "File tidak ditemukan"}, 404)
                    return
                mime, _ = mimetypes.guess_type(str(target))
                self._stream_file(target, mime or "application/octet-stream")
                return
            if path.startswith("/api/outputs/"):
                fname = urllib.parse.unquote(path[len("/api/outputs/") :]).strip()
                outputs_root = app.config.outputs_dir.resolve()
                target = (outputs_root / Path(fname).name).resolve()
                if not str(target).startswith(str(outputs_root)) or not target.is_file():
                    self._send_json({"error": "File output tidak ditemukan"}, 404)
                    return
                mime, _ = mimetypes.guess_type(str(target))
                if target.suffix.lower() == ".svg":
                    mime = "image/svg+xml"
                inline = (qs.get("inline") or ["0"])[0] == "1"
                disp = "inline" if inline else "attachment"
                safe_disp = target.name.replace('"', "")
                self._stream_file(
                    target,
                    mime or "application/octet-stream",
                    disposition=f'{disp}; filename="{safe_disp}"',
                    nosniff=True,
                )
                return
            self._send_json({"error": "Endpoint tidak ditemukan"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            limit = _MAX_UPLOAD_JSON_BYTES if path == "/api/upload" else _MAX_JSON_BYTES
            data, read_err = self._read_json(max_bytes=limit)
            if read_err == 413:
                self._send_json({"error": "Ukuran payload melebihi batas."}, 413)
                return
            if read_err == 400:
                self._send_json({"error": "Payload JSON tidak valid."}, 400)
                return

            if path == "/api/sessions":
                sess = app.store.create_session(str(data.get("title") or "Sesi Baru"))
                self._send_json({"session": sess}, 201)
                return
            if path == "/api/notes":
                from solus.tools.notes import add_note_entry, complete_note_entry

                action = str(data.get("action") or "").strip().lower()
                if action == "add":
                    msg = add_note_entry(app.config.notes_path, str(data.get("text") or ""))
                    self._send_json({"ok": True, "message": msg})
                    return
                if action == "complete":
                    msg = complete_note_entry(app.config.notes_path, str(data.get("target") or ""))
                    self._send_json({"ok": True, "message": msg})
                    return
                self._send_json({"error": "Aksi catatan tidak valid."}, 400)
                return

            if path == "/api/memories/update":
                mid = str(data.get("id") or "").strip()
                if not mid:
                    self._send_json({"error": "ID memori wajib diisi."}, 400)
                    return
                try:
                    raw_tag = data.get("tag")
                    mem = app.store.update_memory(
                        mid,
                        str(data.get("content") or ""),
                        str(raw_tag) if raw_tag is not None else None,
                    )
                    if not mem:
                        self._send_json({"error": "Memori tidak ditemukan."}, 404)
                        return
                    if callable(getattr(app.engine, "reset_conversation", None)):
                        app.engine.reset_conversation()
                    self._send_json({"memory": mem})
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, 400)
                return

            if path == "/api/memories":
                try:
                    mem = app.store.add_memory(str(data.get("content") or ""), str(data.get("tag") or "umum"))
                    if callable(getattr(app.engine, "reset_conversation", None)):
                        app.engine.reset_conversation()
                    self._send_json({"memory": mem}, 201)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, 400)
                return

            if path == "/api/persona":
                if data.get("reset"):
                    saved = app.config.save_persona(DEFAULT_PERSONA_PROMPT)
                else:
                    saved = app.config.save_persona(str(data.get("persona") or ""))
                if callable(getattr(app.engine, "reset_conversation", None)):
                    app.engine.reset_conversation()
                self._send_json({"persona": saved})
                return

            if path == "/api/settings":
                new_st = app.apply_settings(data)
                self._send_json({"settings": new_st.to_public_dict()})
                return

            if path == "/api/models/load":
                try:
                    st = app.engine.load()
                    self._send_json({"status": st.to_dict()})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, 500)
                return

            if path == "/api/upload":
                self._handle_upload(data)
                return

            if path == "/ask":
                self._handle_imperium_ask(data)
                return

            if path == "/api/chat":
                self._handle_chat_sse(data)
                return

            if path == "/api/stop":
                app.request_cancel()
                self._send_json({"ok": True})
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True})
                if app.server is not None:
                    threading.Thread(target=app.server.shutdown, daemon=True).start()
                return

            self._send_json({"error": "Endpoint tidak ditemukan"}, 404)

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path.startswith("/api/sessions/"):
                sid = path[len("/api/sessions/") :].strip("/")
                ok = app.store.delete_session(sid)
                if ok and callable(getattr(app.engine, "reset_conversation", None)):
                    app.engine.reset_conversation()
                self._send_json({"ok": ok}, 200 if ok else 404)
                return
            if path.startswith("/api/memories/"):
                mid = path[len("/api/memories/") :].strip("/")
                ok = app.store.delete_memory(mid)
                if ok and callable(getattr(app.engine, "reset_conversation", None)):
                    app.engine.reset_conversation()
                self._send_json({"ok": ok}, 200 if ok else 404)
                return

            self._send_json({"error": "Endpoint tidak ditemukan"}, 404)

        def _handle_upload(self, data: dict[str, Any]) -> None:
            orig_name = Path(str(data.get("name") or "file")).name
            safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(orig_name).stem)[:40] or "upload"
            ext = Path(orig_name).suffix.lower()[:12]
            b64_raw = str(data.get("data_b64") or "")
            if "," in b64_raw and b64_raw.startswith("data:"):
                b64_raw = b64_raw.split(",", 1)[1]
            try:
                blob = base64.b64decode(b64_raw, validate=False)
            except Exception:
                self._send_json({"error": "Format base64 tidak valid."}, 400)
                return
            if not blob:
                self._send_json({"error": "File kosong."}, 400)
                return
            if len(blob) > 10 * 1024 * 1024:
                self._send_json({"error": "Ukuran file maksimal 10 MB."}, 413)
                return
            uploads_dir = app.config.uploads_dir
            uploads_dir.mkdir(parents=True, exist_ok=True)
            saved_name = f"{uuid.uuid4().hex[:8]}_{safe_stem}{ext}"
            saved_path = uploads_dir / saved_name
            saved_path.write_bytes(blob)
            img_exts = {".jpg", ".jpeg", ".png", ".webp"}
            kind = "image" if ext in img_exts else "text"
            text_excerpt = ""
            if kind == "text":
                try:
                    text_excerpt = blob.decode("utf-8", errors="replace").strip()[:3000]
                except Exception:
                    text_excerpt = ""
            self._send_json({"attachment": {"id": saved_name, "name": orig_name, "saved_name": saved_name, "kind": kind, "path": str(saved_path), "size_bytes": len(blob), "preview_url": f"/api/uploads/{urllib.parse.quote(saved_name)}", "text_excerpt": text_excerpt}}, 201)

        def _handle_imperium_ask(self, data: dict[str, Any]) -> None:
            st = app.engine.status().to_dict()
            if not st.get("online"):
                self._send_json(
                    {
                        "ok": False,
                        "error": "Model lokal SOLUS belum aktif atau belum dimuat.",
                    },
                    503,
                )
                return

            question = str(data.get("question") or "").strip()
            if not question:
                self._send_json({"ok": False, "error": "Pertanyaan kosong"}, 400)
                return

            ctx_parts = [f"Pertanyaan dari IMPERIUM: {question}"]
            folder = data.get("folder")
            if isinstance(folder, dict) and folder.get("path") is not None:
                ctx_parts.append(
                    f"Folder aktif: /workspace/{folder.get('path', '')} "
                    f"({folder.get('dirs', 0)} folder, {folder.get('files', 0)} file)"
                )
            tail = str(data.get("terminal_tail") or "").strip()
            if tail:
                ctx_parts.append(f"Ekor terminal terakhir:\n{tail[-3000:]}")
            active_file = data.get("active_file")
            if isinstance(active_file, dict) and active_file.get("path"):
                snippet = str(active_file.get("snippet") or "")[:1500]
                ctx_parts.append(f"File aktif ({active_file['path']}):\n{snippet}")
            last_bk = data.get("last_bengkel")
            if isinstance(last_bk, dict) and last_bk.get("tool"):
                ctx_parts.append(
                    f"Hasil Bengkel terakhir ({last_bk['tool']}): {str(last_bk.get('summary') or '')[:800]}"
                )
            ctx_parts.append(
                "Jawab ringkas dalam Bahasa Indonesia (sapa Partner). Jelaskan apa yang terjadi "
                "dan alasan langkah yang disarankan sebelum memberi perintah."
            )
            prompt = "\n\n".join(ctx_parts)

            if not app._lock.acquire(blocking=False):
                self._send_json({"ok": False, "error": "SOLUS sedang sibuk memproses permintaan lain."}, 503)
                return
            try:
                cancel_ev = app.reset_cancel()
                session_id = str(data.get("session_id") or "").strip() or None
                _, gen = app.chat.stream_turn(
                    session_id or "",
                    prompt,
                    display_text=question,
                    cancel_check=cancel_ev.is_set,
                )
                chunks: list[str] = []
                for chunk in gen:
                    if cancel_ev.is_set():
                        break
                    chunks.append(chunk)
                answer = "".join(chunks).strip()
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
                return
            finally:
                app._lock.release()

            actions: list[dict[str, str]] = []
            for m in re.finditer(r"```(?:bash|sh|shell)?\n([^`]+?)```", answer, flags=re.IGNORECASE):
                cmd = m.group(1).strip().splitlines()[0].strip()
                if cmd and not cmd.startswith("#"):
                    actions.append({"type": "terminal", "label": f"Tempel: {cmd[:32]}", "command": cmd})
                    if len(actions) >= 3:
                        break

            self._send_json({
                "ok": True,
                "answer": answer or "SOLUS tidak menghasilkan jawaban.",
                "findings": [],
                "actions": actions,
                "model": st.get("model", ""),
            })

        def _handle_chat_sse(self, data: dict[str, Any]) -> None:
            raw_text = str(data.get("message") or "").strip()
            attachments = data.get("attachments") or []
            if not isinstance(attachments, list):
                attachments = []
            image_paths: list[str] = []
            text_blocks: list[str] = []
            attached_names: list[str] = []
            uploads_root = app.config.uploads_dir.resolve()
            for att in attachments[:4]:
                if not isinstance(att, dict):
                    continue
                saved_name = Path(str(att.get("saved_name") or "")).name
                if not saved_name:
                    continue
                fpath = (uploads_root / saved_name).resolve()
                if not str(fpath).startswith(str(uploads_root)) or not fpath.is_file():
                    continue
                if att.get("kind") == "image":
                    image_paths.append(str(fpath))
                else:
                    try:
                        content = fpath.read_text(encoding="utf-8", errors="replace").strip()[:3000]
                    except Exception:
                        content = ""
                    if content:
                        fname_disp = str(att.get("name") or saved_name)
                        attached_names.append(fname_disp)
                        text_blocks.append(
                            f'Berikut isi lengkap file "{fname_disp}" yang sudah dibaca sistem:\n'
                            f"---\n{content}\n---\n"
                            "Gunakan teks di atas untuk menjawab; jangan katakan tidak bisa mengakses file lokal."
                        )
            text = raw_text
            if text_blocks:
                joined = "\n\n".join(text_blocks)
                text = f"{joined}\n\n{raw_text}" if raw_text else joined
            if not text and image_paths:
                text = "Jelaskan isi gambar ini."
            if attached_names:
                prefix = " ".join(f"[Lampiran: {n}]" for n in attached_names)
                display_text = f"{prefix}\n{raw_text}" if raw_text else prefix
            elif not raw_text and image_paths:
                display_text = "Jelaskan isi gambar ini."
            else:
                display_text = raw_text
            if not text:
                self._send_json({"error": "Pesan kosong."}, 400)
                return

            session = app.chat.ensure_session(data.get("session_id"))
            sid = session["id"]

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

            quick = app.chat.maybe_quick_action(text) if ((not image_paths and not text_blocks) or text.startswith("/")) else None
            if quick and quick.handled:
                title = session["title"]
                if title == "Sesi Baru":
                    short_title = display_text.splitlines()[0][:40]
                    if short_title:
                        app.store.rename_session(sid, short_title)
                        title = short_title
                app.store.add_message(sid, "user", display_text)
                app.store.add_message(sid, "assistant", quick.reply)
                self._sse_send({"type": "session", "session_id": sid, "title": title})
                self._sse_send({"type": "delta", "text": quick.reply})
                self._sse_send({"type": "done", "badge": quick.badge, "tok_per_s": 0})
                return
            if text.startswith("/"):
                from solus.ui.commands import handle_slash_command

                cmd_res = handle_slash_command(text, app, sid, color=False)
                if cmd_res.handled and cmd_res.prompt_override is None:
                    next_sid = cmd_res.new_session_id or sid
                    next_sess = app.store.get_session(next_sid) or session
                    reply_text = cmd_res.output or "OK."
                    # Jangan mengotori sesi baru yang baru dibuat lewat /new atau /delete all.
                    if next_sid == sid:
                        app.store.add_message(next_sid, "user", display_text)
                        app.store.add_message(next_sid, "assistant", reply_text)
                    self._sse_send({"type": "session", "session_id": next_sid, "title": next_sess["title"]})
                    self._sse_send({"type": "delta", "text": reply_text})
                    self._sse_send({"type": "done", "badge": "perintah", "tok_per_s": 0})
                    return

            started = time.perf_counter()
            first_delta_t = None
            tokens_est = 0
            sse_lock = threading.Lock()

            def _safe_sse(event: dict[str, Any]) -> None:
                with sse_lock:
                    self._sse_send(event)

            def _on_tool(tool_name: str, label: str, state: str = "running") -> None:
                try:
                    _safe_sse({"type": "tool", "name": tool_name, "label": label, "state": state})
                except Exception:
                    return

            created_files: list[str] = []

            def _on_file(meta: dict[str, Any]) -> None:
                sname = str(meta.get("saved_name") or "").strip()
                if sname and sname not in created_files:
                    created_files.append(sname)
                try:
                    _safe_sse({"type": "file", "file": meta})
                except Exception:
                    return

            def _file_suffix() -> str:
                return "\n".join(f"[File: {n}]" for n in created_files)

            set_tool_listener(_on_tool)
            set_file_listener(_on_file)
            try:
                if text_blocks:
                    _on_tool("file_reader", "Baca file", "done")
                cancel_ev = app.reset_cancel()
                recalled, stream = app.chat.stream_turn(
                    sid,
                    text,
                    display_text=display_text,
                    images=image_paths,
                    cancel_check=cancel_ev.is_set,
                    extra_assistant_suffix=_file_suffix,
                )
                refreshed = app.store.get_session(sid) or session
                _safe_sse({"type": "session", "session_id": sid, "title": refreshed["title"]})
                for delta in stream:
                    if cancel_ev.is_set():
                        break
                    if first_delta_t is None and delta:
                        first_delta_t = time.perf_counter()
                    tokens_est += max(1, len(delta.split()))
                    _safe_sse({"type": "delta", "text": delta})
                elapsed = max(0.05, time.perf_counter() - (first_delta_t if first_delta_t is not None else started))
                badge = f"{len(recalled)} memori dipakai" if recalled else ""
                if not cancel_ev.is_set():
                    _safe_sse({"type": "done", "tok_per_s": round(tokens_est / elapsed, 2) if elapsed > 0.2 else 0, "badge": badge})
            except (BrokenPipeError, ConnectionResetError, OSError):
                app.request_cancel()
                return
            except Exception as exc:
                try:
                    _safe_sse({"type": "error", "error": str(exc)})
                except Exception:
                    return
            finally:
                set_tool_listener(None)
                set_file_listener(None)

    return Handler


def create_server(app: SolusApp) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((app.config.host, app.config.port), _make_handler(app))
    app.server = server
    return server
