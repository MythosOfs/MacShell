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
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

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
            '  "-c MacLock")\n'
            '    # long-lived daemon: record whether the flock fd was inherited, then stay alive\n'
            f'    printf \'%s\' "$$" > "$DAEMON_PID"\n'
            '    if [ -e "/proc/$$/fd/9" ]; then printf open > "$DAEMON_FD9"; else printf closed > "$DAEMON_FD9"; fi\n'
            '    exec /bin/sleep 30\n'
            '    ;;\n'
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
        # the state query must run under a hard `timeout 2`: log every call and then run the command
        self.timeout_log = self.base / "timeout.log"
        timeout = self.bin / "timeout"
        timeout.write_text(
            "#!/bin/sh\n"
            f'printf \'%s\\n\' "$*" >> "{self.timeout_log}"\n'
            'shift\nexec "$@"\n',
            encoding="utf-8",
        )
        timeout.chmod(0o755)
        self.daemon_pid = self.base / "daemon.pid"
        self.daemon_fd9 = self.base / "daemon.fd9"

    def tearDown(self) -> None:
        pid = 0
        try:
            pid = int(self.daemon_pid.read_text(encoding="utf-8").strip() or "0")
        except (FileNotFoundError, ValueError):
            pass
        if pid > 0:
            try:
                os.kill(pid, 9)
            except OSError:
                pass

    def run_script(self, states: str) -> tuple[int, list[str]]:
        self.states.write_text(states, encoding="utf-8")
        self.counter.unlink(missing_ok=True)
        self.actions.write_text("", encoding="utf-8")
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.base / "home"),
            "XDG_RUNTIME_DIR": str(self.base / "run"),
            "DAEMON_PID": str(self.daemon_pid),
            "DAEMON_FD9": str(self.daemon_fd9),
        }
        (self.base / "run").mkdir(exist_ok=True)
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        return r.returncode, self.actions.read_text(encoding="utf-8").splitlines()

    def test_ready_locks_without_starting_a_daemon(self) -> None:
        rc, calls = self.run_script("ready\n")
        self.assertEqual(rc, 0)
        self.assertTrue(any(c.endswith("lockscreen lock") for c in calls), calls)
        self.assertNotIn("-c MacLock", calls, "ready must not start a second daemon")

    def test_instance_gone_between_ready_and_lock_starts_a_fresh_one(self) -> None:
        qs = self.bin / "qs"
        qs.write_text(qs.read_text(encoding="utf-8").replace(
            "esac\n", f'  *"lockscreen lock") [ -e "{self.base}/second" ] || {{ touch "{self.base}/second"; exit 255; }} ;;\nesac\n'),
            encoding="utf-8")
        rc, calls = self.run_script("ready\n\nready\n")
        self.assertEqual(rc, 0)
        self.assertEqual([c for c in calls if not c.endswith("state")],
                         ["-c MacLock ipc call lockscreen lock", "-c MacLock", "-c MacLock ipc call lockscreen lock"])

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

    def test_daemon_does_not_inherit_the_flock_fd(self) -> None:
        # First run has no live endpoint, so it spawns the long-lived daemon and locks. The daemon
        # must not inherit fd 9, otherwise it keeps the flock forever after the script exits.
        rc, calls = self.run_script("\nready\n")
        self.assertEqual(rc, 0)
        self.assertIn("-c MacLock", calls, f"expected a daemon start: {calls}")
        deadline = time.monotonic() + (2 if STRICT_TIMING else 30)
        while time.monotonic() < deadline and not self.daemon_fd9.exists():
            time.sleep(0.02)
        self.assertTrue(self.daemon_fd9.exists(), "daemon did not start")
        self.assertEqual(self.daemon_fd9.read_text(encoding="utf-8"), "closed",
                         "daemon inherited the flock fd and would hold the lock forever")
        # While that daemon is still alive, a second lock request must acquire the lock at once.
        rc, calls = self.run_script("ready\n")
        self.assertEqual(rc, 0)
        self.assertTrue(any(c.endswith("lockscreen lock") for c in calls),
                        f"a running daemon must not block later lock calls: {calls}")

    def test_state_queries_run_under_timeout_two(self) -> None:
        self.states.write_text("ready\n", encoding="utf-8")
        self.counter.unlink(missing_ok=True)
        self.timeout_log.unlink(missing_ok=True)
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.base / "home"),
            "XDG_RUNTIME_DIR": str(self.base / "run"),
            "DAEMON_PID": str(self.daemon_pid),
            "DAEMON_FD9": str(self.daemon_fd9),
        }
        (self.base / "run").mkdir(exist_ok=True)
        r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        logged = self.timeout_log.read_text(encoding="utf-8") if self.timeout_log.exists() else ""
        self.assertIn("2 qs -c MacLock ipc call lockscreen state", logged,
                      "a hanging qs state query must be bounded by timeout 2")
        # the locking call itself is not put behind a timeout
        self.assertNotIn("lockscreen lock", logged)

    def test_a_symlinked_lock_dir_is_never_chmod_ed(self) -> None:
        foreign = self.base / "foreign"
        foreign.mkdir()
        os.chmod(foreign, 0o777)
        run_dir = self.base / "run"
        run_dir.mkdir(exist_ok=True)
        (run_dir / "maclock").symlink_to(foreign, target_is_directory=True)
        rc, calls = self.run_script("ready\n")
        self.assertEqual(rc, 0, calls)
        self.assertEqual(foreign.stat().st_mode & 0o777, 0o777,
                         "chmod followed a symlinked lock directory")

    def test_source_guards_the_lock_dir_chmod(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertEqual(text.count('[ ! -L "$lock_dir" ] && chmod 700'), 2, text)
        self.assertIn("timeout 2 qs -c MacLock ipc call lockscreen state", text)


if __name__ == "__main__":
    unittest.main()
