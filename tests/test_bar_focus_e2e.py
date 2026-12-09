"""Menu bar keyboard focus on a private 2-output compositor (tests/e2e/bar-focus.sh, Review 276-P1): an open menu or popover
must not keep typing from an app clicked below the bar surface or on the other output; Esc, arrows and Return still work.
R1-R5: the same for the Wi-Fi, Bluetooth, volume, notification and hub popovers.

About two minutes; runs only with MACSHELL_E2E=1, always through gpu-job (GPU guard, cgroup cleanup, private display)."""
import os
import shutil
from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parent / "e2e" / "bar-focus.sh"


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
@unittest.skipUnless(shutil.which("gpu-job"), "needs gpu-job")
class BarFocusE2E(unittest.TestCase):
    def test_open_menu_does_not_keep_typing_from_apps(self):
        r = subprocess.run(["gpu-job", "--shared", str(SCRIPT)], capture_output=True, text=True, timeout=600)
        if r.returncode == 77:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
