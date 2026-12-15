"""Pure-Python offline Web UI & SSE API server for CYHOEDDUSS-SOLUS."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

from solus import __version__
from solus.config import SolusConfig
from solus.memory import MemoryStore
from solus.runtime import LlamaServerError, LlamaServerManager, LocalLLMClient
from solus.session import ContextBuilder, SessionCompass, update_compass_and_memories
from solus.tools import DailyToolset, detect_needed_tools, parse_tool_call

HTML_PAGE = r"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>CYHOEDDUSS-SOLUS</title>
  <style>
    :root {
      --bg: #0f1115;
      --panel: #171a21;
      --panel-2: #1f242d;
      --border: #2a303c;
      --text: #e9edf5;
      --muted: #98a2b3;
      --accent: #eab308;
      --accent-soft: rgba(234, 179, 8, 0.14);
      --ok: #22c55e;
      --warn: #f59e0b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; background: var(--bg); color: var(--text);
      font-family: system-ui, -apple-system, sans-serif;
      height: 100dvh; display: flex; flex-direction: column; overflow: hidden;
    }
    header {
      display: flex; align-items: center; justify-content: space-between;
      padding: 10px 14px; background: var(--panel); border-bottom: 1px solid var(--border);
      gap: 10px;
    }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; letter-spacing: 0.4px; }
    .brand span.badge {
      font-size: 11px; padding: 2px 8px; border-radius: 999px;
      background: var(--accent-soft); color: var(--accent); border: 1px solid rgba(234,179,8,0.35);
    }
    .telemetry { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
    .pill { padding: 3px 8px; border-radius: 999px; background: var(--panel-2); border: 1px solid var(--border); }
    .dot { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; background: var(--warn); }
    .dot.on { background: var(--ok); }
    button {
      background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 10px; cursor: pointer; font-size: 13px;
    }
    button:hover { border-color: var(--accent); }
    button.primary { background: var(--accent); color: #111; border-color: var(--accent); font-weight: 600; }
    .main { flex: 1; display: flex; position: relative; overflow: hidden; }
    aside {
      width: 290px; background: var(--panel); border-right: 1px solid var(--border);
      display: flex; flex-direction: column; transition: transform 0.2s ease; z-index: 20;
    }
    @media (max-width: 780px) {
      aside { position: absolute; top: 0; bottom: 0; left: 0; transform: translateX(-100%); }
      aside.open { transform: translateX(0); }
    }
    .side-tabs { display: flex; border-bottom: 1px solid var(--border); }
    .side-tabs button { flex: 1; border: none; border-radius: 0; padding: 10px 6px; background: transparent; color: var(--muted); }
    .side-tabs button.active { color: var(--accent); border-bottom: 2px solid var(--accent); }
    .side-body { flex: 1; overflow-y: auto; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
    .item-card {
      padding: 8px 10px; border-radius: 8px; background: var(--panel-2); border: 1px solid var(--border);
      font-size: 13px; display: flex; justify-content: space-between; align-items: center; gap: 6px;
    }
    .item-card.active { border-color: var(--accent); }
    .chat-wrap { flex: 1; display: flex; flex-direction: column; overflow: hidden; }
    .compass-bar {
      padding: 6px 14px; font-size: 12px; color: var(--muted);
      background: rgba(23,26,33,0.7); border-bottom: 1px solid var(--border);
    }
    .messages { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px; }
    .msg { max-width: 82%; padding: 10px 14px; border-radius: 12px; line-height: 1.5; font-size: 14px; }
    .msg.user { align-self: flex-end; background: var(--accent-soft); border: 1px solid rgba(234,179,8,0.35); }
    .msg.assistant { align-self: flex-start; background: var(--panel); border: 1px solid var(--border); }
    .chip-row { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 6px; }
    .tool-chip {
      font-size: 11px; padding: 2px 8px; border-radius: 999px;
      background: var(--panel-2); color: var(--accent); border: 1px solid var(--border);
    }
    .composer {
      padding: 10px 14px; background: var(--panel); border-top: 1px solid var(--border);
      display: flex; gap: 8px; align-items: flex-end;
    }
    textarea {
      flex: 1; resize: none; background: var(--panel-2); color: var(--text);
      border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px;
      font-family: inherit; font-size: 14px; min-height: 42px; max-height: 140px;
    }
    pre { background: #0b0d11; padding: 8px; border-radius: 8px; overflow-x: auto; }
    code { font-family: ui-monospace, monospace; font-size: 12.5px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <button onclick="toggleSidebar()">☰</button>
      <span>CYHOEDDUSS-SOLUS</span>
      <span class="badge">OFFLINE</span>
    </div>
    <div class="telemetry">
      <span class="pill"><span id="srvDot" class="dot"></span><span id="srvText">...</span></span>
      <span class="pill" id="modelPill">model: -</span>
      <span class="pill" id="tpsPill">0 tok/s</span>
    </div>
  </header>
  <div class="main">
    <aside id="sidebar">
      <div class="side-tabs">
        <button class="active" onclick="switchTab('sessions', this)">Sesi</button>
        <button onclick="switchTab('daily', this)">Harian</button>
        <button onclick="switchTab('models', this)">Model</button>
      </div>
      <div id="sideBody" class="side-body"></div>
    </aside>
    <div class="chat-wrap">
      <div id="compassBar" class="compass-bar">Kompas Sesi: siap mengobrol</div>
      <div id="messages" class="messages"></div>
      <div class="composer">
        <textarea id="input" rows="1" placeholder="Tulis pesan ke SOLUS..." onkeydown="onKey(event)"></textarea>
        <button class="primary" onclick="send()">Kirim</button>
      </div>
    </div>
  </div>
<script>
let currentSession = null;
let currentTab = 'sessions';

function toggleSidebar() {
  document.getElementById('sidebar').classList.toggle('open');
}

function escapeHtml(s) {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function renderMarkdown(text) {
  let h = escapeHtml(text);
  h = h.replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>');
  h = h.replace(/`([^`]+)`/g, '<code>$1</code>');
  h = h.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  h = h.replace(/\*([^*]+)\*/g, '<em>$1</em>');
  h = h.replace(/\n/g, '<br>');
  return h;
}

function appendMsg(role, text, tools=[]) {
  const box = document.getElementById('messages');
  const div = document.createElement('div');
  div.className = 'msg ' + role;
  if (tools.length) {
    const row = document.createElement('div');
    row.className = 'chip-row';
    tools.forEach(t => {
      const c = document.createElement('span');
      c.className = 'tool-chip';
      c.textContent = '⚙ ' + t.tool_name + ': ' + t.result;
      row.appendChild(c);
    });
    div.appendChild(row);
  }
  const body = document.createElement('div');
  body.className = 'msg-body';
  body.innerHTML = renderMarkdown(text);
  div.appendChild(body);
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return body;
}

async function refreshStatus() {
  const r = await fetch('/api/status');
  const d = await r.json();
  document.getElementById('srvDot').className = 'dot' + (d.healthy ? ' on' : '');
  document.getElementById('srvText').textContent = d.healthy ? 'ONLINE' : 'OFFLINE';
  document.getElementById('modelPill').textContent = d.active_model || d.default_model;
}

async function loadSessions() {
  const r = await fetch('/api/sessions');
  const d = await r.json();
  if (!currentSession && d.sessions.length) {
    currentSession = d.sessions[0].session_id;
  }
  if (!currentSession) {
    await newSession();
    return;
  }
  if (currentTab === 'sessions') {
    const body = document.getElementById('sideBody');
    body.innerHTML = '<button class="primary" onclick="newSession()">+ Sesi Baru</button>';
    d.sessions.forEach(s => {
      const card = document.createElement('div');
      card.className = 'item-card' + (s.session_id === currentSession ? ' active' : '');
      const title = document.createElement('span');
      title.textContent = s.title;
      title.style.cursor = 'pointer';
      title.onclick = () => selectSession(s.session_id);
      const ren = document.createElement('button');
      ren.textContent = '✎';
      ren.onclick = async () => {
        const next = prompt('Ganti judul sesi:', s.title);
        if (next) {
          await fetch('/api/sessions/rename', {
            method: 'POST', headers: {'Content-Type':'application/json'},
            body: JSON.stringify({session_id: s.session_id, title: next})
          });
          loadSessions();
        }
      };
      card.appendChild(title);
      card.appendChild(ren);
      body.appendChild(card);
    });
  }
  await loadMessages();
}

async function newSession() {
  const r = await fetch('/api/sessions', {method: 'POST'});
  const d = await r.json();
  currentSession = d.session_id;
  await loadSessions();
}

async function selectSession(id) {
  currentSession = id;
  await loadSessions();
}

async function loadMessages() {
  if (!currentSession) return;
  const r = await fetch('/api/messages?session_id=' + encodeURIComponent(currentSession));
  const d = await r.json();
  const box = document.getElementById('messages');
  box.innerHTML = '';
  d.messages.forEach(m => appendMsg(m.role, m.content));
  const c = d.compass || {};
  document.getElementById('compassBar').textContent = c.topic
    ? 'Kompas Sesi: ' + c.topic + (c.open_thread ? ' · Fokus: ' + c.open_thread : '')
    : 'Kompas Sesi: siap mengobrol';
}

async function switchTab(tab, btn) {
  currentTab = tab;
  document.querySelectorAll('.side-tabs button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  const body = document.getElementById('sideBody');
  body.innerHTML = '';
  if (tab === 'sessions') return loadSessions();
  if (tab === 'daily') {
    const r = await fetch('/api/daily');
    const d = await r.json();
    body.innerHTML = '<strong>Catatan</strong>';
    d.notes.forEach(n => {
      const el = document.createElement('div'); el.className = 'item-card';
      el.textContent = '#' + n.id + ' ' + n.content;
      body.appendChild(el);
    });
    const h = document.createElement('strong'); h.textContent = 'Pengingat'; body.appendChild(h);
    d.reminders.forEach(rm => {
      const el = document.createElement('div'); el.className = 'item-card';
      el.textContent = '#' + rm.id + ' ' + rm.content + (rm.due_at ? ' [' + rm.due_at + ']' : '');
      body.appendChild(el);
    });
  }
  if (tab === 'models') {
    const r = await fetch('/api/models');
    const d = await r.json();
    d.models.forEach(m => {
      const card = document.createElement('div'); card.className = 'item-card';
      card.innerHTML = `<span>${m.name} (${m.size_gb} GB)</span>`;
      const btnUse = document.createElement('button'); btnUse.textContent = 'Pakai';
      btnUse.onclick = async () => {
        await fetch('/api/models/use', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({model: m.name})
        });
        refreshStatus();
      };
      card.appendChild(btnUse);
      body.appendChild(card);
    });
  }
}

function onKey(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
}

async function send() {
  const inp = document.getElementById('input');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  appendMsg('user', text);
  const bodyEl = appendMsg('assistant', '...');

  const resp = await fetch('/api/chat', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({session_id: currentSession, message: text})
  });
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let full = '';
  let buf = '';
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    buf += dec.decode(value, {stream: true});
    const lines = buf.split('\n');
    buf = lines.pop();
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue;
      const payload = JSON.parse(line.slice(6));
      if (payload.delta) {
        full += payload.delta;
        bodyEl.innerHTML = renderMarkdown(full);
      }
      if (payload.tps) {
        document.getElementById('tpsPill').textContent = payload.tps + ' tok/s';
      }
      if (payload.done) {
        await loadMessages();
      }
    }
  }
}

refreshStatus();
loadSessions();
</script>
</body>
</html>
"""


class SolusWebApp:
    """Controller backing the offline HTTP/SSE Web UI."""

    def __init__(
        self,
        config: SolusConfig,
        store: MemoryStore,
        manager: LlamaServerManager,
        client: LocalLLMClient,
    ) -> None:
        self.config = config
        self.store = store
        self.manager = manager
        self.client = client
        self.context_builder = ContextBuilder(store=store, window_turns=6)
        self.toolset = DailyToolset(store=store)

    def get_status(self) -> dict[str, Any]:
        return {
            "version": __version__,
            "healthy": self.manager.is_healthy(),
            "active_model": self.manager.active_model.name if self.manager.active_model else None,
            "default_model": self.config.default_model,
            "ctx_size": self.config.ctx_size,
        }


def _make_handler(app: SolusWebApp) -> type[BaseHTTPRequestHandler]:
    class SolusHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path

            if path == "/":
                raw = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/status":
                self._send_json(app.get_status())
                return

            if path == "/api/sessions":
                sessions = [asdict(s) for s in app.store.list_sessions()]
                self._send_json({"sessions": sessions})
                return

            if path == "/api/messages":
                from urllib.parse import parse_qs

                qs = parse_qs(parsed.query)
                sid = (qs.get("session_id") or [""])[0]
                rec = app.store.ensure_session(sid) if sid else None
                msgs = app.store.get_recent_messages(sid, limit=40) if sid else []
                self._send_json(
                    {
                        "messages": msgs,
                        "compass": rec.compass if rec else {},
                    }
                )
                return

            if path == "/api/daily":
                self._send_json(
                    {
                        "notes": [asdict(n) for n in app.store.list_notes()],
                        "reminders": [asdict(r) for r in app.store.list_reminders()],
                    }
                )
                return

            if path == "/api/memories":
                self._send_json({"memories": [asdict(m) for m in app.store.list_memories()]})
                return

            if path == "/api/models":
                models = [
                    {"name": m.name, "size_gb": m.size_gb}
                    for m in app.config.discover_models()
                ]
                self._send_json({"models": models})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path

            if path == "/api/sessions":
                sid = uuid.uuid4().hex[:12]
                rec = app.store.ensure_session(sid)
                self._send_json(asdict(rec), status=HTTPStatus.CREATED)
                return

            if path == "/api/sessions/rename":
                body = self._read_json()
                app.store.rename_session(body.get("session_id", ""), body.get("title", ""))
                self._send_json({"ok": True})
                return

            if path == "/api/models/use":
                body = self._read_json()
                try:
                    active = app.manager.restart(body.get("model", ""))
                    self._send_json({"ok": True, "active_model": active.name})
                except LlamaServerError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/chat":
                body = self._read_json()
                sid = body.get("session_id") or uuid.uuid4().hex[:12]
                user_text = str(body.get("message") or "").strip()
                if not user_text:
                    self._send_json({"error": "Pesan kosong"}, status=HTTPStatus.BAD_REQUEST)
                    return

                rec = app.store.ensure_session(sid)
                compass = SessionCompass.from_dict(rec.compass)
                needed_tools = detect_needed_tools(user_text)
                messages = app.context_builder.build_messages(
                    session_id=sid,
                    user_text=user_text,
                    compass=compass,
                )
                if needed_tools:
                    tool_prompt = app.toolset.build_tool_prompt(needed_tools)
                    messages.insert(-1, {"role": "system", "content": tool_prompt})

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()

                def emit(obj: dict[str, Any]) -> None:
                    line = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(line)
                    self.wfile.flush()

                try:
                    reply_parts: list[str] = []
                    last_tps: float | None = None

                    if needed_tools:
                        first = app.client.chat(messages, mode="precise")
                        parsed_call = parse_tool_call(first.content)
                        if parsed_call:
                            t_name, t_arg = parsed_call
                            exec_res = app.toolset.execute(t_name, t_arg)
                            emit({"tool": asdict(exec_res)})
                            messages.append({"role": "assistant", "content": first.content})
                            messages.append(
                                {
                                    "role": "system",
                                    "content": f"[Hasil Tool {exec_res.tool_name}]: {exec_res.result}\nSampaikan hasilnya secara natural ke pengguna.",
                                }
                            )
                        else:
                            reply_parts.append(first.content)
                            emit({"delta": first.content})
                            last_tps = first.tokens_per_second

                    if not reply_parts:
                        for chunk in app.client.stream_chat(messages, mode="chat"):
                            if chunk.delta:
                                reply_parts.append(chunk.delta)
                                emit({"delta": chunk.delta})
                            if chunk.tokens_per_second is not None:
                                last_tps = chunk.tokens_per_second
                                emit({"tps": last_tps})

                    assistant_text = "".join(reply_parts)
                    app.store.append_message(sid, "user", user_text)
                    app.store.append_message(sid, "assistant", assistant_text)
                    update_compass_and_memories(
                        client=app.client,
                        store=app.store,
                        session_id=sid,
                        compass=compass,
                        user_text=user_text,
                        assistant_text=assistant_text,
                    )
                    emit({"done": True, "tps": last_tps})
                except Exception as exc:
                    emit({"delta": f"\n[Error]: {exc}", "done": True})
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return SolusHandler


def create_web_server(
    app: SolusWebApp,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), _make_handler(app))


def run_web_server(
    app: SolusWebApp,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> None:
    server = create_web_server(app, host=host, port=port)
    print(f"[SOLUS Web UI] Aktif di http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[SOLUS Web UI] Dihentikan.")
    finally:
        server.server_close()
