import unittest
from pathlib import Path

from solus.config import RuntimeSettings, SolusConfig
from solus.engine.litert_engine import LiteRTEngine


class _Conv:
    def send_message(self, message, **kwargs):
        return "ok"


class _Fake:
    def create_conversation(self, **kwargs):
        return _Conv()


class ContextBudgetTest(unittest.TestCase):
    def setUp(self):
        self.engine = LiteRTEngine(SolusConfig(base_dir=Path(".")), RuntimeSettings())
        self.engine.load = lambda: None
        self.engine._engine = _Fake()

    def _send(self, text):
        msgs = [{"role": "user", "content": text}]
        list(self.engine.stream_chat(msgs, session_id="s"))

    def test_reused_conversation_counts_prompt(self):
        self._send("a" * 100)
        before = self.engine._active_conv_chars
        self._send("b" * 100)
        self.assertEqual(self.engine._active_conv_chars, before + 100 + 2)

    def test_tool_result_counted_and_truncated(self):
        def big() -> str:
            """Tool uji."""
            return "x" * 9000

        wrapped = self.engine._count_tool(big, 3000)
        out = wrapped()
        self.assertLess(len(out), 1100)
        self.assertEqual(self.engine._active_conv_chars, len(out))
        self.assertEqual(wrapped.__name__, "big")
        self.assertEqual(wrapped.__doc__, "Tool uji.")
