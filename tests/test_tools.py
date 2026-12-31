import unittest
from unittest import mock

from solus.tools import available_tools, fetch_url, get_current_time, get_default_tools, web_search
from solus.tools.web import (
    _clean_html,
    _infer_ddg_freshness,
    _is_safe_public_url,
    _select_relevant_excerpt,
    _should_skip_auto_fetch,
    _strip_boilerplate,
    _unwrap_ddg_url,
)


class TestTools(unittest.TestCase):
    def test_clock_tool_returns_indonesian_datetime(self):
        out = get_current_time()
        self.assertIn("pukul", out)
        self.assertIn("get_current_time", available_tools())
        self.assertIn(get_current_time, get_default_tools())

    def test_web_helpers_and_ssrf_guard(self):
        self.assertIn("web_search", available_tools())
        self.assertIn("fetch_url", available_tools())
        self.assertFalse(_is_safe_public_url("http://127.0.0.1:8765")[0])
        self.assertFalse(_is_safe_public_url("http://localhost/admin")[0])
        self.assertFalse(_is_safe_public_url("file:///etc/passwd")[0])
        self.assertEqual(
            _unwrap_ddg_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fabc"),
            "https://example.com/abc",
        )
        self.assertEqual(_clean_html("<html><script>x=1</script><body><p>Halo dunia</p></body></html>"), "Halo dunia")

    def test_web_search_optimization_helpers(self):
        self.assertEqual(_infer_ddg_freshness("berita terbaru hari ini"), "d")
        self.assertEqual(_infer_ddg_freshness("cuaca minggu ini Singkawang"), "w")
        self.assertEqual(_infer_ddg_freshness("sejarah kota Singkawang"), "")

        self.assertTrue(_should_skip_auto_fetch("https://www.youtube.com/watch?v=123"))
        self.assertTrue(_should_skip_auto_fetch("https://tiktok.com/@user/video/1"))
        self.assertFalse(_should_skip_auto_fetch("https://www.bmkg.go.id/cuaca"))

        noisy = (
            "Menu Utama\n"
            "Menu Utama\n"
            "Baca juga: artikel lain yang tidak terkait\n"
            "Advertisement\n"
            "Prakiraan cuaca Singkawang Barat pada 31 Desember 2026 suhu 27 °C hujan ringan pukul 19:00 WIB."
        )
        cleaned = _strip_boilerplate(noisy)
        self.assertEqual(cleaned.count("Menu Utama"), 1)
        self.assertNotIn("Baca juga", cleaned)
        self.assertNotIn("Advertisement", cleaned)

        long_doc = "\n".join(
            [f"Paragraf pengantar umum nomor {i} " + ("x " * 40) for i in range(1, 15)]
            + ["Prakiraan cuaca Singkawang Barat hujan petir pukul 21:00 WIB suhu 25 °C."]
            + [f"Penutup umum nomor {i} " + ("y " * 30) for i in range(1, 5)]
        )
        excerpt = _select_relevant_excerpt(long_doc, "cuaca hujan Singkawang Barat", max_chars=400)
        self.assertIn("Singkawang Barat hujan petir pukul 21:00 WIB", excerpt)
        self.assertLessEqual(len(excerpt), 420)

    def test_fetch_url_blocks_private_host(self):
        self.assertIn("diblokir", fetch_url("http://127.0.0.1:8765"))

    def test_web_search_parses_mock_html_and_skips_social(self):
        ddg_html = (
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3D1">Video Cuaca</a>'
            '<a class="result__snippet">Video youtube.</a>'
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbmkg.example.com%2Fcuaca">BMKG Singkawang</a>'
            '<a class="result__snippet">Ringkasan singkat cuaca.</a>'
        )
        page_html = (
            "<html><body><main>"
            + "<p>" + ("Pengantar umum portal berita. " * 20) + "</p>"
            + "<p>Prakiraan cuaca Singkawang Barat hari ini berawan menuju hujan ringan pukul 20:00 WIB suhu 26 °C.</p>"
            + "</main></body></html>"
        )
        called_urls = []

        def _fake_urlopen(req, timeout=12):
            called_urls.append(req.full_url)
            resp = mock.MagicMock()
            if "duckduckgo.com" in req.full_url:
                resp.read.return_value = ddg_html.encode("utf-8")
                resp.headers = {"Content-Type": "text/html"}
            else:
                resp.read.return_value = page_html.encode("utf-8")
                resp.headers = {"Content-Type": "text/html"}
            resp.__enter__.return_value = resp
            return resp

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            out = web_search("cuaca Singkawang Barat hari ini", max_results=3)

        self.assertTrue(any("kl=id-id" in u and "df=d" in u for u in called_urls))
        self.assertFalse(any("youtube.com/watch" in u for u in called_urls))
        self.assertIn("BMKG Singkawang", out)
        self.assertIn("hujan ringan pukul 20:00 WIB", out)

    def test_create_file_tool_writes_and_emits_event(self) -> None:
        import tempfile
        from pathlib import Path
        from solus.tools.events import set_file_listener
        from solus.tools.files import make_file_tools

        seen = []
        set_file_listener(lambda meta: seen.append(meta))
        try:
            with tempfile.TemporaryDirectory() as td:
                create_file = make_file_tools(Path(td))[0]
                out = create_file("../halo dunia.svg", "<svg xmlns='http://www.w3.org/2000/svg'></svg>")
                self.assertIn("halo_dunia.svg", out)
                self.assertTrue((Path(td) / "halo_dunia.svg").is_file())
                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0]["kind"], "image")
        finally:
            set_file_listener(None)


    def test_workspace_file_crud_and_sandbox_guard(self) -> None:
        import tempfile
        from pathlib import Path
        from solus.tools.files import make_file_tools

        for name in ("create_file", "list_files", "read_file", "edit_file", "delete_file"):
            self.assertIn(name, available_tools())

        with tempfile.TemporaryDirectory() as td:
            create_file, list_files, read_file, edit_file, delete_file = make_file_tools(Path(td))
            self.assertIn("kosong", list_files())
            create_file("catatan_kerja.md", "Baris satu\nBaris dua")
            self.assertIn("catatan_kerja.md", list_files())
            self.assertIn("Baris dua", read_file("catatan_kerja.md"))

            upd = edit_file("catatan_kerja.md", "Baris dua", "Baris dua revisi")
            self.assertIn("berhasil diperbarui", upd)
            self.assertIn("Baris dua revisi", read_file("catatan_kerja.md"))

            self.assertIn("Akses ditolak", read_file("../secret.txt"))
            self.assertIn("Akses ditolak", edit_file("../../etc/passwd", "a", "b"))
            self.assertIn("Akses ditolak", delete_file(".env"))

            self.assertIn("berhasil dihapus", delete_file("catatan_kerja.md"))
            self.assertIn("kosong", list_files())

    def test_web_meta_jsonld_and_links_extraction(self):
        from solus.tools.clock import format_time_context
        from solus.tools.web import _extract_links, _extract_structured_summary
        from datetime import datetime

        html_doc = (
            '<html><head>'
            '<meta name="description" content="Prakiraan cuaca resmi untuk wilayah Kota Singkawang.">'
            '<script type="application/ld+json">{"headline":"Cuaca Singkawang","datePublished":"2026-12-31"}</script>'
            '</head><body><main>'
            '<a href="/cuaca/singkawang-tengah">Singkawang Tengah</a>'
            '<a href="#skip">Lompat</a>'
            '</main></body></html>'
        )
        summary = _extract_structured_summary(html_doc)
        self.assertIn("Prakiraan cuaca resmi", summary)
        self.assertIn("Cuaca Singkawang", summary)
        links = _extract_links(html_doc, "https://example.com/cuaca")
        self.assertEqual(links, [("Singkawang Tengah", "https://example.com/cuaca/singkawang-tengah")])
        tctx = format_time_context(datetime(2026, 12, 31, 21, 0).astimezone())
        self.assertIn("Kemarin:", tctx)
        self.assertIn("Besok:", tctx)
        self.assertIn("Lusa:", tctx)

    def test_mnemos_view_js_fallback(self):
        from unittest import mock
        import io
        import json
        from solus.tools.web import _looks_js_placeholder, fetch_url

        self.assertTrue(_looks_js_placeholder("Memuat data prakiraan cuaca BMKG..."))
        self.assertFalse(_looks_js_placeholder("Suhu hari ini 31 C, kelembapan 78 persen, angin 12 km/jam dari barat daya. " * 4))

        class _FakeResp(io.BytesIO):
            def __init__(self, body: bytes, ctype: str = "text/html; charset=utf-8"):
                super().__init__(body)
                self.headers = {"Content-Type": ctype}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def _fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.startswith("http://127.0.0.1:8788/fetch"):
                data = json.dumps({"ok": True, "text": "Singkawang Tengah: 29 C, Cerah Berawan, Kelembapan 80%"}).encode()
                return _FakeResp(data, "application/json")
            return _FakeResp(b"<html><body><p>Memuat data prakiraan cuaca BMKG...</p></body></html>")

        with mock.patch("solus.tools.web._is_safe_public_url", return_value=(True, "")),              mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            out = fetch_url("https://stamet-singkawang.bmkg.go.id/")
        self.assertIn("29 C", out)
        self.assertIn("Cerah Berawan", out)

if __name__ == "__main__":
    unittest.main()
