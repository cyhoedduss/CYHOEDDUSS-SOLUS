import unittest

from solus.tools import available_tools, get_current_time, get_default_tools


class TestTools(unittest.TestCase):
    def test_clock_tool_returns_indonesian_datetime(self):
        out = get_current_time()
        self.assertIn("pukul", out)
        self.assertIn("get_current_time", available_tools())
        self.assertIn(get_current_time, get_default_tools())


if __name__ == "__main__":
    unittest.main()
