"""Mission Control black-box regression on a private 3-output compositor (tests/e2e/mission-control.sh).

Starts mutter + nested Hyprland + qs per monitor profile, a few minutes; runs only with MACSHELL_E2E=1, always through gpu-job
(GPU guard, cgroup cleanup, private display)."""
import os
import shutil
from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parent / "e2e" / "mission-control.sh"


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
@unittest.skipUnless(shutil.which("gpu-job"), "needs gpu-job")
class MissionControlE2E(unittest.TestCase):
    def test_morph_frames_pick_interrupt_capture_off(self):
        r = subprocess.run(["gpu-job", str(SCRIPT)], capture_output=True, text=True, timeout=900)
        if r.returncode == 77:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
