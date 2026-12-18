"""Lean ThreadingHTTPServer serving separated static Web UI and REST/SSE APIs."""

from __future__ import annotations

import json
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

STATIC_DIR = Path(__file__).parent / "static"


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
            self.chat.set_engine(self.engine, new_settings)
            return new_settings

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
            mime, _ = mimetypes.guess_type(str(target))
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                return {}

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
            if path == "/api/status":
                st = app.engine.status().to_dict()
                st["available_engines"] = available_engines()
                self._send_json(st)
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
                msgs = app.store.list_messages(sid)
                self._send_json({"title": sess["title"] if sess else "", "messages": msgs})
                return
            if path == "/api/memories":
                self._send_json({"memories": app.store.list_memories()})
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
            self._send_json({"error": "Endpoint tidak ditemukan"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            data = self._read_json()

            if path == "/api/sessions":
                sess = app.store.create_session(str(data.get("title") or "Sesi Baru"))
                self._send_json({"session": sess}, 201)
                return

            if path == "/api/memories":
                try:
                    mem = app.store.add_memory(str(data.get("content") or ""), str(data.get("tag") or "umum"))
                    self._send_json({"memory": mem}, 201)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, 400)
                return

            if path == "/api/persona":
                if data.get("reset"):
                    saved = app.config.save_persona(DEFAULT_PERSONA_PROMPT)
                else:
                    saved = app.config.save_persona(str(data.get("persona") or ""))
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

            if path == "/api/chat":
                self._handle_chat_sse(data)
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
                self._send_json({"ok": ok}, 200 if ok else 404)
                return
            if path.startswith("/api/memories/"):
                mid = path[len("/api/memories/") :].strip("/")
                ok = app.store.delete_memory(mid)
                self._send_json({"ok": ok}, 200 if ok else 404)
                return

            self._send_json({"error": "Endpoint tidak ditemukan"}, 404)

        def _handle_chat_sse(self, data: dict[str, Any]) -> None:
            text = str(data.get("message") or "").strip()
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

            quick = app.chat.maybe_quick_action(text)
            if quick.handled:
                app.store.add_message(sid, "user", text)
                app.store.add_message(sid, "assistant", quick.reply)
                self._sse_send({"type": "session", "session_id": sid, "title": session["title"]})
                self._sse_send({"type": "delta", "text": quick.reply})
                self._sse_send({"type": "done", "badge": quick.badge, "tok_per_s": 0})
                return

            started = time.perf_counter()
            tokens_est = 0
            try:
                recalled, stream = app.chat.stream_turn(sid, text)
                refreshed = app.store.get_session(sid) or session
                self._sse_send({"type": "session", "session_id": sid, "title": refreshed["title"]})
                for delta in stream:
                    tokens_est += max(1, len(delta.split()))
                    self._sse_send({"type": "delta", "text": delta})
                elapsed = max(0.05, time.perf_counter() - started)
                badge = f"{len(recalled)} memori dipakai" if recalled else ""
                self._sse_send({"type": "done", "tok_per_s": round(tokens_est / elapsed, 2), "badge": badge})
            except BrokenPipeError:
                return
            except Exception as exc:
                try:
                    self._sse_send({"type": "error", "error": str(exc)})
                except Exception:
                    return

    return Handler


def create_server(app: SolusApp) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((app.config.host, app.config.port), _make_handler(app))
    app.server = server
    return server
