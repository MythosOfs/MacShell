"""Mission Control black-box regression on a private 3-output compositor (tests/e2e/mission-control.sh).

Starts mutter + nested Hyprland + qs per monitor profile, a few minutes; runs only with MACSHELL_E2E=1, always through gpu-job
(GPU guard, cgroup cleanup, private display)."""
import os
import shutil
from pathlib import Path
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parent / "e2e" / "mission-control.sh"

try:
    import numpy as np
    import importlib.util
    _spec = importlib.util.spec_from_file_location("mc_frames", SCRIPT.parent / "mc_frames.py")
    mc_frames = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(mc_frames)
except ImportError:
    mc_frames = None


@unittest.skipUnless(os.environ.get("MACSHELL_E2E") == "1", "set MACSHELL_E2E=1 to run the compositor test")
@unittest.skipUnless(shutil.which("gpu-job"), "needs gpu-job")
class MissionControlE2E(unittest.TestCase):
    def test_morph_frames_pick_interrupt_capture_off(self):
        r = subprocess.run(["gpu-job", str(SCRIPT)], capture_output=True, text=True, timeout=900)
        if r.returncode == 77:
            self.skipTest(r.stdout.strip())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(mc_frames, "needs numpy and Pillow")
class FramePath(unittest.TestCase):
    """mc_frames.fit: a card flies as its whole rect, the output cuts each frame off; a window partly past the edge is no special path."""
    LIM = np.array([1280, 720, 1280, 720], float)

    def fit(self, seen, R, T):
        return mc_frames.fit(np.array(seen, float), [(np.array(R, float), np.array(T, float))], self.LIM)

    def test_partly_off_the_output_on_its_path(self):
        for seen, R, T, p in (([0, 0, 200, 100], [-100, 0, 100, 100], [100, 0, 300, 100], 0.5),            # left edge (R3 review)
                              ([1100, 100, 1280, 300], [1200, 100, 1400, 300], [800, 100, 1000, 300], 0.25),  # right edge
                              ([300, 0, 500, 250], [300, -200, 500, 200], [300, 100, 500, 300], 0.5)):      # top edge, growing
            out, fp = self.fit(seen, R, T)[:2]
            self.assertLessEqual(out, 0.5, (seen, R, T))
            self.assertAlmostEqual(fp, p, delta=0.01)

    def test_off_the_path(self):
        self.assertGreater(self.fit([0, 50, 200, 150], [-100, 0, 100, 100], [100, 0, 300, 100])[0], mc_frames.TOL)

    def test_strip_inside_the_path(self):
        # a window seen only as a strip under the fading dim (g14leon s5): the best-p fit calls it off, the whole path holds it
        R, T = np.array([9, 23, 635, 711], float), np.array([480, 40, 660, 700], float)
        self.assertGreater(self.fit([513, 29, 635, 710], R, T)[0], mc_frames.TOL)
        self.assertEqual(mc_frames.fit(np.array([513, 29, 635, 710], float), [(R, T)], self.LIM, 0)[0], 0)
        self.assertGreater(mc_frames.fit(np.array([700, 29, 800, 710], float), [(R, T)], self.LIM, 0)[0], mc_frames.TOL)


if __name__ == "__main__":
    unittest.main()
