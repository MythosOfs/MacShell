"""R2-Wave 6 tests for contrib/hypr-terminal-glass logic (R2-BUG-004, R2-BUG-006)."""
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMGLASS_SRC = ROOT / "contrib" / "hypr-terminal-glass" / "src"
GLASS_PLUGIN = ROOT / "contrib" / "hypr-terminal-glass" / "macshell-glass-plugin"

CPP_HARNESS = r"""
#include <cassert>
#include <climits>
#include <cmath>
#include <iostream>
#include <string>
#include "termglass_logic.hpp"

static int expectedBlurPad(float blurPx, int ds) {
  ds = std::clamp(ds, 1, 4);
  if (!std::isfinite(blurPx) || blurPx < 0.5f) return ds;
  double lod = std::log2(std::max((double)blurPx * 0.443 / (double)ds, 1.0)) + 0.35;
  int lvl = std::isfinite(lod) ? std::clamp((int)std::ceil(lod), 0, 10) : 10;
  double total = std::ceil((double)blurPx) + std::ceil(1.5 * (double)((1 << lvl) * ds));
  if (total >= (double)INT_MAX) return INT_MAX;
  return (int)total;
}

static void testBlurPadTable() {
  const float Rs[] = {0.f, 0.5f, 4.f, 16.f, 20.f, 40.f, 200.f};
  for (float R : Rs) {
    for (int ds = 1; ds <= 4; ++ds) {
      int got = termglass::blurPadPx(R, ds);
      int exp = expectedBlurPad(R, ds);
      assert(got == exp);
      assert(got >= (int)std::ceil(R));
    }
  }
  // R=20, ds=2 must cover the ~1.5 texel bilinear footprint on mip level 3 -> 44 (was 36).
  assert(termglass::blurPadPx(20.f, 2) == 44);
  // Boundaries: R below threshold returns ds; ds clamps to [1,4].
  assert(termglass::blurPadPx(0.f, 1) == 1);
  assert(termglass::blurPadPx(0.f, 2) == 2);
  assert(termglass::blurPadPx(-5.f, 3) == 3);
  assert(termglass::blurPadPx(0.f, 0) == 1);
  assert(termglass::blurPadPx(0.f, 9) == 4);
  // High lod / ds, lod=0 boundary, and extreme inputs do not overflow/UB.
  assert(termglass::blurPadPx(200.f, 4) == expectedBlurPad(200.f, 4));
  assert(termglass::blurPadPx(0.5f, 1) == expectedBlurPad(0.5f, 1));
  assert(termglass::blurPadPx(1e30f, 2) == INT_MAX);
  assert(termglass::blurPadPx(1e30f, 4) == INT_MAX);
  assert(termglass::blurPadPx(-1e30f, 2) == 2);
  assert(termglass::blurPadPx(std::numeric_limits<float>::infinity(), 2) == 2);
  assert(termglass::blurPadPx(std::numeric_limits<float>::quiet_NaN(), 2) == 2);
}

static void testInvalidRegexCache() {
  termglass::CClassMatcher m;
  int w1 = 1, w2 = 2;
  termglass::SMatchEntry c1{}, c2{};

  // Invalid regex: compiled exactly once across 100 draw calls, no exception loop.
  m.setPattern("[unclosed");
  for (int i = 0; i < 100; ++i) {
    assert(m.matches(&w1, "kitty", &c1) == false);
    assert(m.matches(&w2, "firefox", &c2) == false);
  }
  assert(m.regexCompileCount() == 1);
  assert(m.regexSearchCount() == 0);

  // Re-setting the same invalid pattern does not recompile.
  for (int i = 0; i < 100; ++i) m.setPattern("[unclosed");
  assert(m.regexCompileCount() == 1);

  // Switching to a valid pattern recompiles immediately and activates matching.
  m.setPattern("^kitty$");
  assert(m.regexCompileCount() == 2);
  assert(m.matches(&w1, "kitty", &c1) == true);
  assert(m.matches(&w2, "firefox", &c2) == false);

  // Switching back to the same invalid regex compiles exactly once again.
  m.setPattern("[unclosed");
  for (int i = 0; i < 100; ++i) {
    assert(m.matches(&w1, "kitty", &c1) == false);
  }
  assert(m.regexCompileCount() == 3);

  // A different invalid regex invalidates the cached failure once.
  m.setPattern("[bad");
  for (int i = 0; i < 100; ++i) {
    assert(m.matches(&w1, "kitty", &c1) == false);
  }
  assert(m.regexCompileCount() == 4);
  assert(m.matches(&w1, "kitty", &c1) == false);
  assert(m.regexCompileCount() == 4);
}

int main() {
  testBlurPadTable();
  testInvalidRegexCache();
  std::cout << "r2-wave6 termglass harness: ok\n";
  return 0;
}
"""


class R2Wave6TermglassTest(unittest.TestCase):
    def test_termglass_logic_isolated(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        self.assertIsNotNone(compiler, "C++ compiler required for termglass_logic test")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "harness.cpp"
            exe = Path(td) / "harness"
            src.write_text(CPP_HARNESS)
            cmd = [compiler, "-std=c++23", "-O2", "-Wall", "-Wextra",
                   f"-I{TERMGLASS_SRC}", str(src), "-o", str(exe)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"compile failed:\n{r.stderr}")
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, f"harness failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("r2-wave6 termglass harness: ok", run.stdout)
            # Only newly compiled invalid patterns log; repeated invalid patterns stay silent.
            log_lines = [ln for ln in run.stderr.splitlines() if "invalid class regex" in ln]
            self.assertEqual(len(log_lines), 3, run.stderr)

    def test_source_invariants(self):
        logic = (TERMGLASS_SRC / "termglass_logic.hpp").read_text()
        self.assertIn("m_lastPattern", logic)
        self.assertIn("1.5 * (double)((1 << mipLevel) * ds)", logic)
        main = (TERMGLASS_SRC / "main.cpp").read_text()
        self.assertIn("g_matcher.setPattern(cfg.classes->value())", main)


class GlassPluginStampTest(unittest.TestCase):
    """Item 563 · R6-Wave 7: the plugin source hash keeps relative paths, so a renamed source file
    changes the stamp (before, the path was stripped and the stamp could stay the same)."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="macshell-r6w7-stamp-")
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        hypr = self.bin / "Hyprland"
        hypr.write_text("#!/bin/sh\necho 'Hyprland 0.0.0-r6test'\n", encoding="utf-8")
        hypr.chmod(0o755)

    def make_home(self, name, files):
        home = self.root / name
        src = home / "src"
        src.mkdir(parents=True)
        for rel, content in files.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return home

    def stamp(self, home):
        env = dict(os.environ)
        env["MACSHELL_GLASS_HOME"] = str(home)
        env["PATH"] = f"{self.bin}:{env.get('PATH', '/usr/bin:/bin')}"
        r = subprocess.run(["bash", str(GLASS_PLUGIN), "stamp"], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def test_renaming_a_source_file_changes_the_stamp(self):
        before = self.make_home("before", {"a.cpp": "int x;\n"})
        after = self.make_home("after", {"b.cpp": "int x;\n"})
        self.assertNotEqual(self.stamp(before), self.stamp(after),
                            "a renamed source file must invalidate the plugin stamp")

    def test_unchanged_source_keeps_the_stamp(self):
        home = self.make_home("stable", {"a.cpp": "int x;\n", "sub/b.hpp": "// b\n"})
        self.assertEqual(self.stamp(home), self.stamp(home))

    def test_stamp_hash_uses_relative_paths_not_just_contents(self):
        text = GLASS_PLUGIN.read_text(encoding="utf-8")
        start = text.index("hypr_stamp() {")
        body = text[start:text.index("\n}\n", start) + 3]
        self.assertIn('cd "$SRC"', body)
        self.assertNotIn("sed 's# .*##'", body)


class GlassPluginRebuildTest(unittest.TestCase):
    """What `load` does at login when the rebuild for a new Hyprland fails (stubbed compiler, compositor and notifications)."""

    API_ERROR = "/x/src/main.cpp:499:21: error: 'class Render::IHyprRenderer' has no member named 'damageWindow'"

    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix="macshell-glass-rebuild-")
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.home = self.root / "glass"
        (self.home / "src").mkdir(parents=True)
        (self.home / "src/CMakeLists.txt").write_text("")
        (self.root / "version").write_text("Hyprland 1 commit aaaa\n")
        self.stub("Hyprland", f'cat "{self.root}/version"')
        self.stub("hyprctl", f'case "$1" in version) cat "{self.root}/version";; notify) echo "$*" >> "{self.root}/overlay";; esac')
        self.stub("notify-send", f'echo "$*" >> "{self.root}/notified"')
        self.stub("sleep", f'echo "$1" >> "{self.root}/slept"')
        self.stub("pkg-config", "exit 0")
        self.stub("g++", "exit 0")

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def compiler(self, *outcomes):
        """One shell snippet per build; the last one repeats. The snippet runs for `cmake --build DIR`."""
        cases = "\n".join(f"{i}) {body};;" for i, body in enumerate(outcomes[:-1], 1))
        self.stub("cmake", f'''[ "$1" = --build ] || exit 0
echo x >> "{self.root}/builds"
case $(wc -l < "{self.root}/builds") in
{cases}
*) {outcomes[-1]};;
esac''')

    def tool(self, command):
        env = {"HOME": str(self.root), "MACSHELL_GLASS_HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin",
               "XDG_RUNTIME_DIR": str(self.root)}
        r = subprocess.run(["bash", str(GLASS_PLUGIN), command], env=env, capture_output=True, text=True, timeout=60)
        return r.stdout + r.stderr

    def text(self, name):
        path = self.root / name
        return path.read_text() if path.exists() else ""

    def test_api_break_is_named_and_not_retried(self):
        self.compiler(f'echo "{self.API_ERROR}"; exit 1')
        out = self.tool("load")
        self.assertEqual(self.text("builds").count("x"), 1)
        for where in (out, self.text("notified"), self.tool("status")):
            self.assertIn("changed its plugin API", where)
            self.assertIn("damageWindow", where)
            self.assertIn("macshell-update", where)

    def test_failure_is_shown_by_hyprland_while_no_notification_daemon_runs(self):
        self.stub("notify-send", "exit 1")
        self.compiler("exit 1")
        self.tool("load")
        self.assertIn("rebuild failed", self.text("overlay"))

    def test_package_update_during_the_build_is_built_again(self):
        self.compiler(f'echo "Hyprland 2 commit bbbb" > "{self.root}/version"; echo "{self.API_ERROR}"; exit 1',
                      'touch "$2/termglass.so"')
        self.tool("load")
        self.assertEqual(self.text("builds").count("x"), 2)
        self.assertIn("bbbb", (self.home / "termglass.stamp").read_text())
        self.assertEqual(self.text("notified"), "")
        self.assertNotIn("last build failed", self.tool("status"))

    def test_plugin_built_against_replaced_headers_is_not_installed(self):
        self.compiler(f'touch "$2/termglass.so"; echo "Hyprland 2 commit bbbb" > "{self.root}/version"', "exit 1")
        self.tool("load")
        self.assertFalse((self.home / "termglass.so").exists())

    def test_out_of_memory_gives_up_after_three_builds(self):
        self.compiler('echo "g++: fatal error: Killed signal terminated program cc1plus"; exit 1')
        self.tool("load")
        self.assertEqual(self.text("builds").count("x"), 3)
        self.assertIn("out of memory", self.text("notified"))

    def test_missing_headers_are_named(self):
        self.stub("pkg-config", "exit 1")
        self.compiler("exit 1")
        self.tool("load")
        self.assertIn("headers are missing", self.text("notified"))


if __name__ == "__main__":
    unittest.main()
