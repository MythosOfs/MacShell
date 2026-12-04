"""Mission Control black-box regression on a private 3-output compositor (tests/e2e/mission-control.sh).

Starts mutter + nested Hyprland + qs, about a minute; runs only with MACSHELL_E2E=1."""
import os
from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parent / "e2e" / "mission-control.sh"


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
class MissionControlE2E(unittest.TestCase):
    def test_pick_per_monitor_capture_off_interrupt(self):
        r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, timeout=300)
        if r.returncode == 77:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
