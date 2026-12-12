"""R3-Batch 2: lock-via-ipc.sh state machine (findings 172/53).

Runs the real script with a stubbed `qs` that serves a scripted sequence of lock states and
records every call. Verifies that a "stopping" instance is waited out and the state is
re-evaluated (lock when it becomes "ready", exit when it becomes "busy") instead of falling
through to starting a second daemon.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacLock" / "lock-via-ipc.sh"


class LockViaIpcStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.states = self.base / "states"
        self.counter = self.base / "counter"
        self.actions = self.base / "actions"
        self.actions.write_text("", encoding="utf-8")
        qs = self.bin / "qs"
        qs.write_text(
            "#!/bin/sh\n"
            f'printf \'%s\\n\' "$*" >> "{self.actions}"\n'
            'case "$*" in\n'
            '  *"lockscreen state")\n'
            f'    n=$(cat "{self.counter}" 2>/dev/null || echo 0)\n'
            f'    line=$(sed -n "$((n+1))p" "{self.states}" 2>/dev/null)\n'
            f'    echo $((n+1)) > "{self.counter}"\n'
            '    [ -n "$line" ] && printf \'%s\\n\' "$line"\n'
            '    ;;\n'
            'esac\n',
            encoding="utf-8",
        )
        qs.chmod(0o755)
        sleep = self.bin / "sleep"
        sleep.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sleep.chmod(0o755)

    def run_script(self, states: str) -> tuple[int, list[str]]:
        self.states.write_text(states, encoding="utf-8")
        self.counter.unlink(missing_ok=True)
        self.actions.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.base / "home"),
            "XDG_RUNTIME_DIR": str(self.base / "run"),
        }
        (self.base / "run").mkdir(exist_ok=True)
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        return r.returncode, self.actions.read_text(encoding="utf-8").splitlines()

    def test_ready_locks_without_starting_a_daemon(self) -> None:
        rc, calls = self.run_script("ready\n")
        self.assertEqual(rc, 0)
        self.assertTrue(any(c.endswith("lockscreen lock") for c in calls), calls)
        self.assertNotIn("-c MacLock", calls, "ready must not start a second daemon")

    def test_busy_does_nothing(self) -> None:
        rc, calls = self.run_script("busy\n")
        self.assertEqual(rc, 0)
        self.assertFalse(any(c.endswith("lockscreen lock") for c in calls), calls)

    def test_stopping_then_ready_locks_and_never_falls_through(self) -> None:
        rc, calls = self.run_script("stopping\nready\n")
        self.assertEqual(rc, 0)
        self.assertTrue(any(c.endswith("lockscreen lock") for c in calls), calls)
        self.assertNotIn("-c MacLock", calls, "stopping must not start a new daemon")

    def test_stopping_then_busy_exits_cleanly(self) -> None:
        rc, calls = self.run_script("stopping\nbusy\n")
        self.assertEqual(rc, 0)
        self.assertFalse(any(c.endswith("lockscreen lock") for c in calls), calls)
        self.assertNotIn("-c MacLock", calls, "stopping must not start a new daemon")


if __name__ == "__main__":
    unittest.main()
