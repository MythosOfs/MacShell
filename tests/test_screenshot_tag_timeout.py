"""Hardening check for MacShell/assets/_screenshot_tag.py hyprctl timeout handling."""
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "_screenshot_tag.py"

RUNNER = r"""
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("_tag_under_test", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
t0 = time.monotonic()
res = mod.hyprctl_json("activewindow")
dt = time.monotonic() - t0
print("%s %.3f" % ("none" if res is None else "dict", dt))
"""


class ScreenshotTagTimeout(unittest.TestCase):
    def run_tag(self, script_body: str, timeout: float):
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td) / "bin"
            bindir.mkdir()
            fake = bindir / "hyprctl"
            fake.write_text(script_body, encoding="utf-8")
            fake.chmod(0o755)
            env = dict(os.environ, PATH=str(bindir) + ":/usr/bin:/bin")
            proc = subprocess.Popen(
                [sys.executable, "-I", "-B", "-c", RUNNER, str(SCRIPT)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=env, start_new_session=True,
            )
            try:
                out, err = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                self.fail("hyprctl_json hung after the child closed stdout")
            self.assertEqual(proc.returncode, 0, err)
            return out.strip()

    def test_normal_exit_still_parses_json(self):
        out = self.run_tag("#!/bin/sh\nprintf '{\"ok\":true}'\n", timeout=5 if STRICT_TIMING else 15)
        self.assertTrue(out.startswith("dict "), out)

    def test_child_that_closes_stdout_and_hangs_is_killed_at_deadline(self):
        out = self.run_tag(
            "#!/bin/sh\nprintf '{\"ok\":true}'\nexec 1>&-\nexec sleep 30\n",
            timeout=4.5 if STRICT_TIMING else 13.5,
        )
        kind, elapsed = out.split()
        self.assertEqual(kind, "none", out)
        self.assertLess(float(elapsed), 3.5 if STRICT_TIMING else 10.5, out)
        self.assertGreaterEqual(float(elapsed), 1.5, out)


if __name__ == "__main__":
    unittest.main()
