import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from solus.config import SolusConfig
from solus.engine.base import BaseEngine, EngineStatus
from solus.web.server import SolusApp, create_server


class StubEngine(BaseEngine):
    engine_name = "litert"

    def status(self):
        return EngineStatus(online=True, engine="litert", backend="gpu", model="gemma-4-E2B-it")

    def load(self):
        return self.status()

    def unload(self):
        pass

    def list_models(self):
        return [{"id": "gemma-4-E2B-it", "name": "gemma-4-E2B-it.litertlm", "path": "/tmp/g.litertlm", "size_gb": 2.5}]

    def stream_chat(self, messages, *, max_tokens=512, temperature=0.7, tools=None, images=None, cancel_check=None):
        yield "Halo "
        yield "Partner!"


class TestWebServer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = SolusConfig(base_dir=Path(self.tmp.name), host="127.0.0.1", port=0)
        self.app = SolusApp(self.cfg, engine=StubEngine())
        self.server = create_server(self.app)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        self.tmp.cleanup()

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    def _post(self, path, payload):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    def test_static_and_get_endpoints(self):
        code, html = self._get("/")
        self.assertEqual(code, 200)
        self.assertIn("CYHOEDDUSS-SOLUS", html)
        for path in ("/static/style.css", "/static/app.js", "/api/status", "/api/sessions", "/api/memories", "/api/persona", "/api/models", "/api/settings"):
            c, _ = self._get(path)
            self.assertEqual(c, 200, path)
        with self.assertRaises(Exception):
            self._get("/api/daily")

    def test_chat_sse_and_persona_update(self):
        c, raw = self._post("/api/persona", {"persona": "Asisten singkat dan jelas."})
        self.assertEqual(c, 200)
        self.assertIn("singkat dan jelas", raw)

        c, sse = self._post("/api/chat", {"message": "Halo SOLUS"})
        self.assertEqual(c, 200)
        self.assertIn("Halo ", sse)
        self.assertIn("Partner!", sse)
        self.assertIn('"type": "done"', sse)


if __name__ == "__main__":
    unittest.main()
