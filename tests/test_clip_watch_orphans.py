import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MACBAR = ROOT / "MacShell" / "MacBar.qml"


def qml_string(name):
    """The value of `readonly property string <name>: "..." + "..."` in MacBar.qml (JS string literals concatenated)."""
    src = MACBAR.read_text()
    m = re.search(r"readonly property string " + name + r":((?:\s*\+?\s*\"(?:[^\"\\]|\\.)*\")+)", src)
    return "".join(json.loads(p) for p in re.findall(r"\"(?:[^\"\\]|\\.)*\"", m.group(1)))


class ClipWatchOrphanTest(unittest.TestCase):
    """The clipboard watcher MacBar starts must not outlive the shell process that started it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.pidfile = d / "watcher.pid"
        (d / "wl-paste").write_text(f'#!/bin/sh\necho $$ > "{self.pidfile}"\nexec sleep 60\n')
        (d / "wl-paste").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}"}

    def test_history_watcher_dies_with_the_shell(self):
        self.assert_dies_with_shell(["sh", "-c", qml_string("clipWatchCmd"), "sh", qml_string("clipStoreCmd")])

    def test_copy_toast_only_watcher_dies_with_the_shell(self):
        self.assert_dies_with_shell(["sh", "-c", qml_string("clipWatchCmd"), "sh", ""])

    def assert_dies_with_shell(self, cmd):
        # stand-in for qs: starts the watcher like Process does, then is killed without cleanup
        shell = subprocess.Popen([sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen(sys.argv[1:]); time.sleep(60)", *cmd],
                                 env=self.env)
        self.addCleanup(shell.kill)
        for _ in range(100):
            if self.pidfile.exists() and self.pidfile.read_text().strip(): break
            time.sleep(0.05)
        pid = int(self.pidfile.read_text())
        self.addCleanup(lambda: os.kill(pid, signal.SIGKILL) if os.path.exists(f"/proc/{pid}") else None)
        shell.send_signal(signal.SIGKILL); shell.wait()
        for _ in range(100):
            if not os.path.exists(f"/proc/{pid}"): break
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{pid}"), "clipboard watcher outlived the shell")


if __name__ == "__main__":
    unittest.main()
