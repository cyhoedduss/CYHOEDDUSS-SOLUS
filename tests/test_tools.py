import unittest
from unittest import mock

from solus.tools import available_tools, fetch_url, get_current_time, get_default_tools, web_search
from solus.tools.web import _clean_html, _is_safe_public_url, _unwrap_ddg_url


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

    def test_fetch_url_blocks_private_host(self):
        self.assertIn("diblokir", fetch_url("http://127.0.0.1:8765"))

    def test_web_search_parses_mock_html(self):
        sample = (
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com">Contoh Judul</a>'
            '<a class="result__snippet">Ringkasan singkat.</a>'
        )
        fake_resp = mock.MagicMock()
        fake_resp.read.return_value = sample.encode("utf-8")
        fake_resp.__enter__.return_value = fake_resp
        with mock.patch("urllib.request.urlopen", return_value=fake_resp):
            out = web_search("tes", max_results=3)
            self.assertIn("Contoh Judul", out)
            self.assertIn("https://example.com", out)
            self.assertIn("Ringkasan singkat.", out)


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

if __name__ == "__main__":
    unittest.main()
