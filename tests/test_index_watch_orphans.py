import ast
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "MacShell" / "ScreenshotSearch.qml"


def qml_watch_script():
    """The shell script in `readonly property string watchScript: [ '...', ... ].join('\\n')`."""
    src = QML.read_text()
    match = re.search(r"readonly property string watchScript: \[(.*?)\]\.join\('\\n'\)", src, re.S)
    literals = re.findall(r"'((?:[^'\\]|\\.)*)'", match.group(1))
    return "\n".join(ast.literal_eval("'" + literal + "'") for literal in literals)


@unittest.skipUnless(shutil.which("setpriv") and shutil.which("sh"), "requires util-linux setpriv")
class IndexWatchOrphanTest(unittest.TestCase):
    """The screenshot folder watcher must not outlive the shell process that started it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.pidfile = d / "watcher.pid"
        (d / "inotifywait").write_text(f'#!/bin/sh\necho $$ > "{self.pidfile}"\nexec sleep 60\n')
        (d / "inotifywait").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}", "HOME": str(d),
                    "XDG_CONFIG_HOME": str(d / ".config")}

    def test_watcher_dies_with_the_shell(self):
        cmd = ["sh", "-c", qml_watch_script(), "sh", ""]
        # stand-in for qs: starts the watcher like Process does, then is killed without cleanup
        shell = subprocess.Popen(
            [sys.executable, "-c", "import subprocess, sys, time; subprocess.Popen(sys.argv[1:]); time.sleep(60)", *cmd],
            env=self.env)
        self.addCleanup(shell.kill)
        deadline = time.monotonic() + (5 if STRICT_TIMING else 30)
        while time.monotonic() < deadline and not (self.pidfile.exists() and self.pidfile.read_text().strip()):
            time.sleep(0.05)
        self.assertTrue(self.pidfile.exists() and self.pidfile.read_text().strip(), "watcher never started")
        pid = int(self.pidfile.read_text())
        self.addCleanup(lambda: os.kill(pid, signal.SIGKILL) if os.path.exists(f"/proc/{pid}") else None)
        shell.send_signal(signal.SIGKILL)
        shell.wait()
        deadline = time.monotonic() + (5 if STRICT_TIMING else 30)
        while time.monotonic() < deadline and os.path.exists(f"/proc/{pid}"):
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{pid}"), "screenshot watcher outlived the shell")


if __name__ == "__main__":
    unittest.main()
