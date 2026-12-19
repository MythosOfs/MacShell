"""scripts/check.sh must never hand the live session to a check (Item 546, BUG-001).

A test that inherited WAYLAND_DISPLAY / DISPLAY / HYPRLAND_INSTANCE_SIGNATURE / SWAYSOCK could open a window on the
user's desktop or drive the live compositor. Under the gate (MACSHELL_GATE=1) this checks the running test process
itself; the wiring check guards that the gate drops them before its first step.
"""
import os
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8")
LIVE = ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")


class CheckIsolationTest(unittest.TestCase):
    def test_gate_drops_live_session_before_any_step(self):
        unset = re.search(r"^unset ([A-Z_ ]+)$", CHECK, re.M)
        self.assertIsNotNone(unset, "check.sh must unset the live session variables")
        self.assertEqual(set(LIVE) - set(unset.group(1).split()), set())
        first_step = CHECK.index('\nstep "')
        self.assertLess(unset.start(), first_step, "the live session must be dropped before the first check runs")
        self.assertIn("export MACSHELL_GATE=1", CHECK)
        if os.environ.get("MACSHELL_GATE") == "1":
            leaked = [v for v in LIVE if v in os.environ]
            self.assertEqual(leaked, [], "a gate test process inherited the live session")


if __name__ == "__main__":
    unittest.main()
