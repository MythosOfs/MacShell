"""Edge-case hardening checks for contrib/hypr-terminal-glass/src/termglass_logic.hpp."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "contrib" / "hypr-terminal-glass" / "src"

HARNESS = r"""
#include <cassert>
#include <climits>
#include <cmath>
#include <limits>
#include <iostream>
#include "termglass_logic.hpp"

int main() {
  const float nan = std::numeric_limits<float>::quiet_NaN();
  const float inf = std::numeric_limits<float>::infinity();

  assert(termglass::ringPadPx(0.f, 0.f) == 0);
  assert(termglass::ringPadPx(-5.f, 0.f) == 0);
  assert(termglass::ringPadPx(nan, 0.f) == 0);
  assert(termglass::ringPadPx(inf, 0.f) == 0);
  assert(termglass::ringPadPx(-inf, 0.f) == 0);
  assert(termglass::ringPadPx(12.f, 0.025f) == 15);
  assert(termglass::ringPadPx(10.f, nan) == 12);
  assert(termglass::ringPadPx(10.f, inf) == INT_MAX);
  assert(termglass::ringPadPx(1e30f, 0.f) == INT_MAX);

  const termglass::SnapBounds b{0, 0, 100, 100, 50, 50, 2};
  const auto eq = [](termglass::RectI r, int x0, int y0, int x1, int y1) {
    return r.x0 == x0 && r.y0 == y0 && r.x1 == x1 && r.y1 == y1;
  };
  assert(eq(termglass::ringInteriorRect(b, nan, 0.f), 2, 2, 98, 98));
  assert(eq(termglass::ringInteriorRect(b, -5.f, -5.f), 2, 2, 98, 98));
  assert(termglass::ringInteriorRect(b, inf, 0.f).empty());
  assert(eq(termglass::ringInteriorRect(b, 0.f, 18.f), 20, 20, 80, 80));

  const termglass::RectI hit{40, 40, 60, 60};
  const auto full = termglass::expandAndAlignDamageRect(hit, b, 1e30f, 1e30f, 0.f);
  assert(full.x0 == 0 && full.y0 == 0 && full.x1 == 100 && full.y1 == 100);
  const auto hugeDisp = termglass::expandAndAlignDamageRect(hit, b, 4.f, 4.f, 1e30f);
  assert(hugeDisp.x0 == 0 && hugeDisp.y0 == 0 && hugeDisp.x1 == 100 && hugeDisp.y1 == 100);

  const termglass::SnapBounds noGrid{0, 0, 100, 100, 50, 50, 0};
  assert(termglass::expandAndAlignDamageRect(hit, noGrid, 4.f, 4.f, 0.f).empty());
  assert(termglass::damageRectToBlit(hit, noGrid).empty());

  std::cout << "termglass-logic-hardening: ok\n";
  return 0;
}
"""


class TermglassLogicHardening(unittest.TestCase):
    def test_nonfinite_padding_and_overflow_are_safe(self):
        cxx = shutil.which("g++") or shutil.which("clang++")
        self.assertIsNotNone(cxx)
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "harness.cpp"
            exe = Path(td) / "harness"
            src.write_text(HARNESS, encoding="utf-8")
            cmd = [cxx, "-std=c++23", "-O2", "-Wall", "-Wextra",
                   "-fsanitize=undefined", "-fno-sanitize-recover=all",
                   f"-I{SRC}", str(src), "-o", str(exe)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("termglass-logic-hardening: ok", run.stdout)


if __name__ == "__main__":
    unittest.main()
