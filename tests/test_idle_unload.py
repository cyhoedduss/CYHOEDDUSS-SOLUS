import unittest
from pathlib import Path

from solus.config import RuntimeSettings, SolusConfig
from solus.engine.litert_engine import LiteRTEngine


class _Closable:
    def __init__(self, label: str, log: list[str]) -> None:
        self._label = label
        self._log = log

    def close(self) -> None:
        self._log.append(f"{self._label}.close")


class IdleUnloadTest(unittest.TestCase):
    def setUp(self):
        self.engine = LiteRTEngine(SolusConfig(base_dir=Path(".")), RuntimeSettings())
        self.engine._engine = object()

    def tearDown(self):
        self.engine.unload()

    def test_unloads_when_idle(self):
        self.engine._idle_seconds = 0.05
        self.engine._arm_idle_timer()
        self.engine._idle_timer.join(1)
        self.assertIsNone(self.engine._engine)
        self.assertTrue(self.engine.status().to_dict()["idle_unloaded"])

    def test_no_timer_while_busy_or_disabled(self):
        self.engine._busy = 1
        self.engine._arm_idle_timer()
        self.assertIsNone(self.engine._idle_timer)
        self.engine._busy = 0
        self.engine._idle_seconds = 0
        self.engine._arm_idle_timer()
        self.assertIsNone(self.engine._idle_timer)

    def test_unload_closes_conv_before_engine(self):
        log: list[str] = []
        conv = _Closable("conv", log)
        eng = _Closable("engine", log)
        self.engine._active_conv = conv
        self.engine._inflight_conv = conv
        self.engine._engine = eng
        self.engine.unload()
        self.assertEqual(log, ["conv.close", "engine.close"])
        self.assertIsNone(self.engine._active_conv)
        self.assertIsNone(self.engine._inflight_conv)
        self.assertIsNone(self.engine._engine)

    def test_reset_conversation_skips_closing_inflight(self):
        log: list[str] = []
        inflight = _Closable("inflight", log)
        self.engine._active_conv = inflight
        self.engine._inflight_conv = inflight
        self.engine.reset_conversation()
        self.assertEqual(log, [])
        other = _Closable("other", log)
        self.engine._active_conv = other
        self.engine._inflight_conv = None
        self.engine.reset_conversation()
        self.assertEqual(log, ["other.close"])
