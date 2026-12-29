import unittest
from pathlib import Path

from solus.config import RuntimeSettings, SolusConfig
from solus.engine.litert_engine import LiteRTEngine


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
