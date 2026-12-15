"""Unit tests for Stage 3 daily tools and offline Web UI server."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solus.config import SolusConfig
from solus.memory import MemoryStore
from solus.runtime import LlamaServerManager, LocalLLMClient
from solus.tools import DailyToolset, detect_needed_tools, parse_tool_call
from solus.tools.daily import extract_explicit_calc, extract_explicit_reminder_add, is_note_list_query, is_reminder_list_query, safe_calc
from solus.web.server import SolusWebApp, create_web_server


class TestDailyTools(unittest.TestCase):
    def test_safe_calc_and_security(self) -> None:
        self.assertEqual(safe_calc("15000 * 3 + 5000"), "50000")
        self.assertEqual(safe_calc("sqrt(144)"), "12")
        self.assertIn("tidak diizinkan", safe_calc("__import__('os').system('ls')"))

    def test_intent_detection_and_tool_execution(self) -> None:
        self.assertEqual(detect_needed_tools("Halo, apa kabar hari ini?"), [])
        self.assertIn("quick_calc", detect_needed_tools("Tolong hitung 25000 * 4"))
        self.assertIn("note_list", detect_needed_tools("Tolong catat beli kopi"))
        self.assertIn("reminder", detect_needed_tools("Ingatkan saya rapat jam 9"))
        self.assertIn("memory_recall", detect_needed_tools("Kamu ingat gak dulu aku cerita apa?"))
        self.assertTrue(is_note_list_query("apa catatan saya hari ini"))
        self.assertFalse(is_note_list_query("catat beli kopi"))
        self.assertTrue(is_reminder_list_query("apa pengingat saya hari ini"))
        self.assertFalse(is_reminder_list_query("ingatkan saya rapat jam 9"))
        self.assertEqual(extract_explicit_reminder_add("ingatkan saya rapat jam 9 malam"), "rapat | jam 9 malam")
        self.assertEqual(extract_explicit_calc("hitung 25000 * 4"), "25000 * 4")
        self.assertEqual(extract_explicit_calc("25000 x 4"), "25000 * 4")
        self.assertEqual(extract_explicit_calc("100 ÷ 4"), "100 / 4")
        self.assertEqual(safe_calc("25000 × 4"), "100000")
        self.assertEqual(safe_calc("sqrt(144)"), "12")
        self.assertIsNone(extract_explicit_calc("2026"))

        parsed = parse_tool_call("[TOOL_CALL: note_list | add:Beli beras]")
        self.assertEqual(parsed, ("note_list", "add:Beli beras"))
        self.assertEqual(parse_tool_call("[TOOL_CALL: note_list]"), ("note_list", ""))

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "solus.db")
            toolset = DailyToolset(store)
            r1 = toolset.execute("note_list", "add:Beli kopi")
            self.assertIn("tersimpan", r1.result)
            r2 = toolset.execute("note_list", "list")
            self.assertIn("Beli kopi", r2.result)
            r3 = toolset.execute("reminder", "add:Minum vitamin|08:00")
            self.assertIn("Minum vitamin", r3.result)
            self.assertIn("dihapus", toolset.execute("note_list", "del:1").result)
            self.assertIn("dihapus", toolset.execute("reminder", "del:1").result)
            store.close()


class TestWebServer(unittest.TestCase):
    def test_web_endpoints_sse_chat_and_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = SolusConfig(home_dir=Path(tmp))
            cfg.ensure_dirs()
            store = MemoryStore(Path(tmp) / "solus.db")

            def handler(request: httpx.Request) -> httpx.Response:
                if request.url.path == "/health":
                    return httpx.Response(200, json={"status": "ok"})
                body = json.loads(request.content.decode())
                if body.get("stream"):
                    sse = (
                        'data: {"choices":[{"delta":{"content":"Halo Partner!"}}]}\n'
                        'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"timings":{"predicted_per_second":29.5}}\n'
                        "data: [DONE]\n"
                    ).encode()
                    return httpx.Response(200, content=sse)
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {
                                            "topic": "Sapaan",
                                            "agreed_points": [],
                                            "open_thread": "",
                                            "new_memory": None,
                                        }
                                    )
                                }
                            }
                        ]
                    },
                )

            http = httpx.Client(transport=httpx.MockTransport(handler))
            mgr = LlamaServerManager(cfg, http_client=http)
            client = LocalLLMClient(cfg, http_client=http)
            app = SolusWebApp(config=cfg, store=store, manager=mgr, client=client)

            server = create_web_server(app, host="127.0.0.1", port=0)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            try:
                base = f"http://127.0.0.1:{port}"
                with httpx.Client() as web_http:
                    home = web_http.get(f"{base}/")
                    self.assertEqual(home.status_code, 200)
                    self.assertIn("CYHOEDDUSS-SOLUS", home.text)
                    self.assertIn("/api/shutdown", home.text)
                    self.assertIn("toggleFullscreen", home.text)

                    st = web_http.get(f"{base}/api/status").json()
                    self.assertTrue(st["healthy"])

                    created = web_http.post(f"{base}/api/sessions").json()
                    sid = created["session_id"]

                    web_http.post(
                        f"{base}/api/sessions/rename",
                        json={"session_id": sid, "title": "Obrolan Pagi"},
                    )
                    sessions = web_http.get(f"{base}/api/sessions").json()["sessions"]
                    self.assertEqual(sessions[0]["title"], "Obrolan Pagi")

                    chat_res = web_http.post(
                        f"{base}/api/chat",
                        json={"session_id": sid, "message": "Halo SOLUS"},
                    )
                    self.assertEqual(chat_res.status_code, 200)
                    self.assertIn("Halo Partner!", chat_res.text)

                    n_add = web_http.post(f"{base}/api/daily/notes", json={"content": "Beli biji kopi"}).json()
                    r_add = web_http.post(f"{base}/api/daily/reminders", json={"content": "Meeting tim", "due_at": "16:00"}).json()
                    self.assertTrue(n_add["ok"] and r_add["ok"])
                    dn = web_http.get(f"{base}/api/daily").json()
                    self.assertEqual((len(dn["notes"]), len(dn["reminders"])), (1, 1))
                    self.assertTrue(web_http.post(f"{base}/api/daily/notes/update", json={"id": n_add["id"], "content": "Beli kopi arabika"}).json()["ok"])
                    self.assertTrue(web_http.post(f"{base}/api/daily/reminders/update", json={"id": r_add["id"], "content": "Meeting tim", "due_at": "17:00"}).json()["ok"])
                    self.assertTrue(web_http.post(f"{base}/api/daily/notes/done", json={"id": n_add["id"]}).json()["ok"])
                    self.assertTrue(web_http.post(f"{base}/api/daily/reminders/done", json={"id": r_add["id"]}).json()["ok"])
                    self.assertTrue(web_http.post(f"{base}/api/memories", json={"category": "preference", "content": "Suka kerja malam"}).json()["ok"])
                    self.assertTrue(web_http.post(f"{base}/api/memories", json={"category": "personal", "content": "suka kerja malam."}).json()["ok"])
                    dedup_res = web_http.post(f"{base}/api/memories/dedup").json()
                    self.assertTrue(dedup_res["ok"])
                    mems = web_http.get(f"{base}/api/memories").json()["memories"]
                    self.assertEqual(len(mems), 1)
                    self.assertTrue(web_http.post(f"{base}/api/memories/update", json={"id": mems[0]["id"], "content": "Suka kerja pagi"}).json()["ok"])
                    self.assertEqual(web_http.get(f"{base}/api/memories").json()["memories"][0]["content"], "Suka kerja pagi")
                    self.assertTrue(web_http.post(f"{base}/api/memories/delete", json={"id": mems[0]["id"]}).json()["ok"])
                    self.assertEqual(web_http.get(f"{base}/api/memories").json()["memories"], [])

                    del_res = web_http.post(f"{base}/api/sessions/delete", json={"session_id": sid}).json()
                    self.assertTrue(del_res["ok"])
                    self.assertEqual(web_http.get(f"{base}/api/sessions").json()["sessions"], [])

                    shut = web_http.post(f"{base}/api/shutdown")
                    self.assertEqual(shut.status_code, 200)
                    self.assertTrue(app.shutdown_event.wait(timeout=1.0))
            finally:
                server.shutdown()
                server.server_close()
                http.close()
                store.close()


    def test_opinion_query_does_not_bypass_note_list(self) -> None:
        from solus.tools.daily import is_note_list_query
        self.assertTrue(is_note_list_query("tampilkan catatan saya"))
        self.assertFalse(is_note_list_query("bagaimana menurutmu dengan catatan saya"))
        from solus.tools.daily import detect_needed_tools
        self.assertNotIn("note_list", detect_needed_tools("bagaimana menurutmu dengan catatan saya"))


    def test_safe_calc_multiarg_and_explicit_daily_done_del(self) -> None:
        from solus.tools.daily import extract_explicit_daily_action, safe_calc
        self.assertEqual(safe_calc("max(3, 9) + min(10, 4)"), "13")
        self.assertEqual(safe_calc("10,000 + 500"), "10500")
        self.assertEqual(extract_explicit_daily_action("selesai catatan #1"), ("note_list", "done:1"))
        self.assertEqual(extract_explicit_daily_action("hapus pengingat 2"), ("reminder", "del:2"))


if __name__ == "__main__":
    unittest.main()
