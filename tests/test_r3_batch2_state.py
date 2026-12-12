"""R3-Batch 2 source invariants for the lock/greeter state machines.

These guard the crash/callback fixes that cannot be exercised without a live PAM/greetd:
- every PAM/greetd callback is fenced by an auth sequence guard,
- a password is only ever answered once per attempt,
- MacLock re-reads settings per lock and re-locks instead of quitting when it loses the lock,
- a null session-lock surface is never treated as the primary monitor,
- the canvas fetcher default is consistently "off".
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACLOCK = (ROOT / "MacLock" / "shell.qml").read_text(encoding="utf-8")
GREETER = (ROOT / "MacGreeter" / "shell.qml").read_text(encoding="utf-8")


class MacLockStateTest(unittest.TestCase):
    def test_pam_callbacks_are_sequence_guarded(self) -> None:
        self.assertIn("lockState.activeSeq !== lockState.authSeq", MACLOCK)
        self.assertIn("authSeq++", MACLOCK)
        self.assertIn("activeSeq = authSeq", MACLOCK)

    def test_password_is_answered_only_once(self) -> None:
        self.assertIn("lockState.responded", MACLOCK)
        self.assertRegex(MACLOCK, r"if \(lockState\.responded\)\s*\{")

    def test_settings_refreshed_per_lock(self) -> None:
        self.assertIn("lockState.refreshSettings()", MACLOCK)
        self.assertRegex(MACLOCK, r"function requestLock\(\)\s*\{[^}]*refreshSettings")

    def test_lost_lock_relocks_instead_of_just_quitting(self) -> None:
        self.assertIn("root.relock()", MACLOCK)
        self.assertIn("lock-via-ipc.sh", MACLOCK)

    def test_null_surface_is_not_primary(self) -> None:
        self.assertNotRegex(MACLOCK, r"surf\.screen === null\s*\|\|")
        self.assertIn("surf.screen !== null && surf.screen.name === root.primary", MACLOCK)

    def test_canvas_mode_default_is_off_everywhere(self) -> None:
        # only the canvasMode defaults/fallbacks, not the valid "both" fetcher mode in LockScreen
        self.assertNotRegex(MACLOCK, r"canvasMode = .*: \"both\"")
        self.assertEqual(len(re.findall(r'property string canvasMode: "off"', MACLOCK)), 1)


class GreeterStateTest(unittest.TestCase):
    def test_greetd_callbacks_are_sequence_guarded(self) -> None:
        self.assertIn("gs.activeSeq !== gs.authSeq", GREETER)
        self.assertIn("gs.authSeq++", GREETER)

    def test_password_is_answered_only_once(self) -> None:
        self.assertIn("gs.responded", GREETER)
        self.assertRegex(GREETER, r"if \(gs\.responded\)\s*\{")


if __name__ == "__main__":
    unittest.main()
