from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from solus.config import SolusConfig
from solus.engine.base import BaseEngine, EngineStatus
from solus.web.server import SolusApp, _make_handler


class _FakeEngine(BaseEngine):
    def __init__(self, online: bool = True, reply: str = "Coba cek izin folder.\n```bash\nls -la\n```"):
        self._online = online
        self._reply = reply

    def status(self) -> EngineStatus:
        return EngineStatus(
            online=self._online,
            engine="fake-gemma",
            backend="cpu",
            model="gemma-test",
            detail="siap" if self._online else "belum dimuat",
        )

    def load(self) -> EngineStatus:
        self._online = True
        return self.status()

    def unload(self) -> None:
        self._online = False

    def list_models(self):
        return [{"name": "gemma-test"}]

    def stream_chat(self, messages, **kwargs):
        yield self._reply


def _start_test_server(tmp_path, online=True):
    cfg = SolusConfig(base_dir=tmp_path / "solus", host="127.0.0.1", port=0)
    app = SolusApp(cfg, engine=_FakeEngine(online=online))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(app))
    app.server = srv
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return app, srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_solus_health_reports_status_without_loading(tmp_path):
    app, srv, base = _start_test_server(tmp_path, online=False)
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True
        assert data["service"] == "solus"
        assert data["online"] is False
        assert data["loaded"] is False
        assert data["model"] == "gemma-test"
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_solus_ask_returns_503_when_offline(tmp_path):
    app, srv, base = _start_test_server(tmp_path, online=False)
    try:
        req = urllib.request.Request(
            f"{base}/ask",
            data=json.dumps({"question": "Apa error ini?"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(req, timeout=3)
            raise AssertionError("Seharusnya mengembalikan 503")
        except urllib.error.HTTPError as exc:
            assert exc.code == 503
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()


def test_solus_ask_answers_and_extracts_command(tmp_path):
    app, srv, base = _start_test_server(tmp_path, online=True)
    try:
        req = urllib.request.Request(
            f"{base}/ask",
            data=json.dumps({
                "question": "Kenapa permission denied?",
                "folder": {"path": "Projects", "dirs": 1, "files": 2},
                "terminal_tail": "Permission denied",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True
        assert "izin folder" in data["answer"]
        assert any(a["command"] == "ls -la" for a in data["actions"])
    finally:
        srv.shutdown()
        srv.server_close()
        app.close()
