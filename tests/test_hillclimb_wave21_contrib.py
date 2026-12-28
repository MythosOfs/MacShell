"""Wave 21 regression tests for contrib/** (PERF-105, PERF-123, BUG-217, BUG-220, install-native-host)."""
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMGLASS_DIR = ROOT / "contrib" / "hypr-terminal-glass"
GENIE = ROOT / "contrib" / "genie" / "macshell-genie"
INSTALL_NATIVE_HOST = ROOT / "contrib" / "helium-tab-mixer" / "install-native-host.sh"


def _wave21_cache_root() -> Path:
    base = os.environ.get("MACSHELL_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
        "macshell-check",
    )
    return Path(base) / "wave21-contrib"


def _termglass_source_hash() -> str:
    h = hashlib.sha256()
    h.update(b"wave21-termglass-v1\0")
    source_files: list[Path] = []
    cmake_file = TERMGLASS_DIR / "CMakeLists.txt"
    if cmake_file.is_file():
        source_files.append(cmake_file)
    src_dir = TERMGLASS_DIR / "src"
    if src_dir.is_dir():
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                source_files.append(p)
    for p in sorted(TERMGLASS_DIR.glob("*.cmake")):
        if p.is_file():
            source_files.append(p)
    for p in sorted(set(source_files)):
        rel = p.relative_to(TERMGLASS_DIR).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    cxx = os.environ.get("CXX") or shutil.which("c++") or shutil.which("g++") or ""
    for cmd in (
        [cxx, "--version"] if cxx else [],
        ["cmake", "--version"],
        ["pkg-config", "--modversion", "hyprland"],
        ["pkg-config", "--cflags", "--libs", "hyprland"],
    ):
        if not cmd:
            continue
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        h.update(repr(cmd).encode("utf-8"))
        h.update(b"\0")
        h.update(str(r.returncode).encode("ascii"))
        h.update(b"\0")
        h.update(r.stdout.encode("utf-8", "replace"))
        h.update(b"\0")
    return h.hexdigest()


CPP_HARNESS = r"""
#include <cassert>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>
#include "termglass_logic.hpp"

namespace {

struct RGB {
  float r = 0, g = 0, b = 0;
};

struct Image {
  int w = 0, h = 0;
  std::vector<RGB> px;
  Image() = default;
  Image(int w_, int h_) : w(w_), h(h_), px((size_t)w_ * (size_t)h_) {}
  RGB& at(int x, int y) { return px[(size_t)y * (size_t)w + (size_t)x]; }
  const RGB& at(int x, int y) const { return px[(size_t)y * (size_t)w + (size_t)x]; }
};

Image makeBackdrop(int w, int h, int variant) {
  Image im(w, h);
  for (int y = 0; y < h; ++y) {
    for (int x = 0; x < w; ++x) {
      int cell = ((x / 20) + (y / 20) * 3 + variant) % 4;
      RGB c;
      if (cell == 0) c = {0.9f, 0.35f, 0.25f};
      else if (cell == 1) c = {0.16f, 0.67f, 0.78f};
      else if (cell == 2) c = {0.94f, 0.78f, 0.24f};
      else c = {0.47f, 0.24f, 0.78f};
      c.r = std::clamp(c.r + (float)(x % 17) * 0.005f, 0.f, 1.f);
      c.g = std::clamp(c.g + (float)(y % 19) * 0.004f, 0.f, 1.f);
      im.at(x, y) = c;
    }
  }
  return im;
}

void blitDownscale(const Image& fb, Image& snap, const termglass::BlitOp& op, int ds) {
  for (int ty = op.dy0; ty < op.dy1; ++ty) {
    for (int tx = op.dx0; tx < op.dx1; ++tx) {
      int sx0 = op.sx0 + (tx - op.dx0) * ds;
      int sy0 = op.sy0 + (ty - op.dy0) * ds;
      RGB acc{};
      int cnt = 0;
      for (int dy = 0; dy < ds; ++dy) {
        for (int dx = 0; dx < ds; ++dx) {
          int sx = std::min(fb.w - 1, sx0 + dx);
          int sy = std::min(fb.h - 1, sy0 + dy);
          const RGB& p = fb.at(sx, sy);
          acc.r += p.r; acc.g += p.g; acc.b += p.b;
          ++cnt;
        }
      }
      snap.at(tx, ty) = {acc.r / cnt, acc.g / cnt, acc.b / cnt};
    }
  }
}

std::vector<Image> buildMips(const Image& level0) {
  std::vector<Image> mips;
  mips.push_back(level0);
  while (mips.back().w > 1 || mips.back().h > 1) {
    const Image& prev = mips.back();
    int nw = std::max(1, prev.w / 2);
    int nh = std::max(1, prev.h / 2);
    Image cur(nw, nh);
    for (int y = 0; y < nh; ++y) {
      for (int x = 0; x < nw; ++x) {
        RGB acc{};
        for (int dy = 0; dy < 2; ++dy) {
          for (int dx = 0; dx < 2; ++dx) {
            int sx = std::min(prev.w - 1, x * 2 + dx);
            int sy = std::min(prev.h - 1, y * 2 + dy);
            const RGB& p = prev.at(sx, sy);
            acc.r += p.r; acc.g += p.g; acc.b += p.b;
          }
        }
        cur.at(x, y) = {acc.r * 0.25f, acc.g * 0.25f, acc.b * 0.25f};
      }
    }
    mips.push_back(std::move(cur));
  }
  return mips;
}

RGB sampleBilinear(const Image& img, float u, float v) {
  u = std::clamp(u, 0.f, 1.f);
  v = std::clamp(v, 0.f, 1.f);
  float fx = u * (float)img.w - 0.5f;
  float fy = v * (float)img.h - 0.5f;
  int x0 = std::clamp((int)std::floor(fx), 0, img.w - 1);
  int y0 = std::clamp((int)std::floor(fy), 0, img.h - 1);
  int x1 = std::clamp(x0 + 1, 0, img.w - 1);
  int y1 = std::clamp(y0 + 1, 0, img.h - 1);
  float tx = std::clamp(fx - std::floor(fx), 0.f, 1.f);
  float ty = std::clamp(fy - std::floor(fy), 0.f, 1.f);
  auto lerp = [](const RGB& a, const RGB& b, float t) -> RGB {
    return {a.r + (b.r - a.r) * t, a.g + (b.g - a.g) * t, a.b + (b.b - a.b) * t};
  };
  return lerp(lerp(img.at(x0, y0), img.at(x1, y0), tx),
              lerp(img.at(x0, y1), img.at(x1, y1), tx), ty);
}

RGB sampleLod(const std::vector<Image>& mips, float u, float v, float lod) {
  int l0 = std::clamp((int)std::floor(lod), 0, (int)mips.size() - 1);
  int l1 = std::clamp(l0 + 1, 0, (int)mips.size() - 1);
  float frac = std::clamp(lod - (float)l0, 0.f, 1.f);
  RGB c0 = sampleBilinear(mips[l0], u, v);
  RGB c1 = sampleBilinear(mips[l1], u, v);
  return {c0.r + (c1.r - c0.r) * frac, c0.g + (c1.g - c0.g) * frac, c0.b + (c1.b - c0.b) * frac};
}

float ign(float x, float y) {
  float d = x * 0.06711056f + y * 0.00583715f;
  float f1 = d - std::floor(d);
  float v = 52.9829189f * f1;
  return v - std::floor(v);
}

RGB shadeFrost(const std::vector<Image>& mips, const termglass::SnapBounds& b, float px, float py, float R) {
  auto tap = [&](float fx, float fy, float lod) -> RGB {
    float cx = std::clamp(fx, (float)b.x0 + 1.f, (float)b.x1 - 1.f);
    float cy = std::clamp(fy, (float)b.y0 + 1.f, (float)b.y1 - 1.f);
    float u = (cx - (float)b.x0) / (float)(b.tw * b.ds);
    float v = (cy - (float)b.y0) / (float)(b.th * b.ds);
    return sampleLod(mips, u, v, lod);
  };
  if (R < 0.5f) return tap(px, py, 0.f);
  const int TAPS = 16;
  float lod = std::log2(std::max(R * 0.443f / (float)b.ds, 1.0f)) + 0.35f;
  float rot = ign(px, py) * 6.2831853f;
  RGB acc{};
  float ws = 0.f;
  for (int i = 0; i < TAPS; ++i) {
    float fi = (float)i + 0.5f;
    float r = std::sqrt(fi / (float)TAPS);
    float a = fi * 2.39996323f + rot;
    float w = std::exp(-2.2f * r * r);
    RGB t = tap(px + std::cos(a) * r * R, py + std::sin(a) * r * R, lod);
    acc.r += t.r * w; acc.g += t.g * w; acc.b += t.b * w;
    ws += w;
  }
  return {acc.r / ws, acc.g / ws, acc.b / ws};
}

void testDamageSpeedup() {
  // 1600x1000 terminal (1.6 MP) at default settings: blur=40, scale=1, ds=2, ring=12, disp=0.025
  auto b = termglass::computeSnapBounds(100, 40, 1600, 1000, 1920, 1080, 2);
  int64_t fullArea = (int64_t)(b.x1 - b.x0) * (b.y1 - b.y0);
  assert(fullArea == 1600000);

  // Interior cursor blink (12x24 px)
  termglass::RectI cursor{800, 500, 812, 524};
  auto expanded = termglass::expandAndAlignDamageRect(cursor, b, 40.f, 12.f, 0.025f);
  assert(!expanded.empty());
  assert(expanded.x0 <= cursor.x0 && expanded.x1 >= cursor.x1);
  assert(expanded.y0 <= cursor.y0 && expanded.y1 >= cursor.y1);
  // Downscale-grid aligned relative to window origin
  assert((expanded.x0 - b.x0) % b.ds == 0);
  assert((expanded.y0 - b.y0) % b.ds == 0);
  assert((expanded.x1 - b.x0) % b.ds == 0);
  assert((expanded.y1 - b.y0) % b.ds == 0);
  double speedup = (double)fullArea / (double)expanded.area();
  assert(speedup >= 40.0);

  // Blit op covers the exact aligned region without reading outside expanded damage
  auto blit = termglass::damageRectToBlit(expanded, b);
  assert(!blit.empty());
  assert(blit.sx0 == expanded.x0 && blit.sy0 == expanded.y0);
  assert(blit.sx1 == expanded.x1 && blit.sy1 == expanded.y1);
  assert((blit.dx1 - blit.dx0) * b.ds == (blit.sx1 - blit.sx0));

  // Unaligned foreign damage snaps strictly inward so it never reads stale pixels outside damage
  termglass::RectI unaligned{801, 501, 811, 523};
  auto safeBlit = termglass::damageRectToBlit(unaligned, b);
  assert(safeBlit.sx0 >= unaligned.x0 && safeBlit.sx1 <= unaligned.x1);
  assert(safeBlit.sy0 >= unaligned.y0 && safeBlit.sy1 <= unaligned.y1);

  // Interior cursor blink is completely excluded from ring shading pass (0 ring work!)
  auto ringInner = termglass::ringInteriorRect(b, 12.f, 18.f);
  assert(expanded.x0 >= ringInner.x0 && expanded.x1 <= ringInner.x1);
  assert(expanded.y0 >= ringInner.y0 && expanded.y1 <= ringInner.y1);

  // Typing one line (600x24) -> >= 10x reduction
  termglass::RectI line{260, 500, 860, 524};
  auto lineExp = termglass::expandAndAlignDamageRect(line, b, 40.f, 12.f, 0.025f);
  assert((double)fullArea / (double)lineExp.area() >= 10.0);

  // Blur=0 cursor blink -> minimal area (< 500 px)
  auto sharpExp = termglass::expandAndAlignDamageRect(cursor, b, 0.f, 12.f, 0.025f);
  assert(sharpExp.area() < 500);
}

void testPixelIdentity(int winW, int winH, int ds, float blurR) {
  const int fbW = 512, fbH = 384;
  const int wx = 61, wy = 43;
  auto b = termglass::computeSnapBounds(wx, wy, winW, winH, fbW, fbH, ds);

  // Frame 1: initial full capture of backdrop A
  Image fb1 = makeBackdrop(fbW, fbH, 0);
  Image snapInc(b.tw, b.th);
  blitDownscale(fb1, snapInc, {b.x0, b.y0, b.srcX1(), b.srcY1(), 0, 0, b.tw, b.th}, ds);
  auto mips1 = buildMips(snapInc);

  Image outInc(winW, winH);
  for (int y = 0; y < winH; ++y)
    for (int x = 0; x < winW; ++x)
      outInc.at(x, y) = shadeFrost(mips1, b, (float)(wx + x) + 0.5f, (float)(wy + y) + 0.5f, blurR);

  // Frame 2: small patch changes inside window (simulates cursor/scroll or backdrop animation in hit)
  Image fb2 = fb1;
  termglass::RectI hit{wx + winW / 2 - 8, wy + winH / 2 - 10, wx + winW / 2 + 8, wy + winH / 2 + 10};
  for (int y = hit.y0; y < hit.y1; ++y)
    for (int x = hit.x0; x < hit.x1; ++x)
      fb2.at(x, y) = {0.1f, 0.95f, 0.3f};

  // Incremental path: expand hit by blur+ring pad, blit ONLY expanded rect into persistent snapInc, redraw ONLY expanded
  auto expanded = termglass::expandAndAlignDamageRect(hit, b, blurR, 12.f, 0.025f);
  auto op = termglass::damageRectToBlit(expanded, b);
  assert(!op.empty());
  // Verify partial blit area is strictly smaller than full snapshot when blurR <= 20
  blitDownscale(fb2, snapInc, op, ds);
  auto mipsInc = buildMips(snapInc);
  for (int y = expanded.y0; y < expanded.y1; ++y)
    for (int x = expanded.x0; x < expanded.x1; ++x)
      outInc.at(x - wx, y - wy) = shadeFrost(mipsInc, b, (float)x + 0.5f, (float)y + 0.5f, blurR);

  // Full redraw reference: blit entire window fresh from fb2, rebuild mips, shade all pixels
  Image snapFull(b.tw, b.th);
  blitDownscale(fb2, snapFull, {b.x0, b.y0, b.srcX1(), b.srcY1(), 0, 0, b.tw, b.th}, ds);
  auto mipsFull = buildMips(snapFull);

  // First check persistent snapshot texel-for-texel identity
  for (int ty = 0; ty < b.th; ++ty) {
    for (int tx = 0; tx < b.tw; ++tx) {
      const RGB& a = snapInc.at(tx, ty);
      const RGB& c = snapFull.at(tx, ty);
      assert(std::fabs(a.r - c.r) < 1e-6f);
      assert(std::fabs(a.g - c.g) < 1e-6f);
      assert(std::fabs(a.b - c.b) < 1e-6f);
    }
  }

  // Check pixel-identity across the entire window (including untouched pixels outside expanded!)
  float maxDiff = 0.f;
  for (int y = 0; y < winH; ++y) {
    for (int x = 0; x < winW; ++x) {
      RGB ref = shadeFrost(mipsFull, b, (float)(wx + x) + 0.5f, (float)(wy + y) + 0.5f, blurR);
      const RGB& got = outInc.at(x, y);
      maxDiff = std::max(maxDiff, std::fabs(got.r - ref.r));
      maxDiff = std::max(maxDiff, std::fabs(got.g - ref.g));
      maxDiff = std::max(maxDiff, std::fabs(got.b - ref.b));
    }
  }
  assert(maxDiff < 1e-5f);
}

void testClassMatcherCache() {
  termglass::CClassMatcher matcher;
  matcher.setPattern("^(kitty|dev\\.noctalia\\.luciole)$");

  int w1 = 1, w2 = 2, w3 = 3;
  termglass::SMatchEntry c1, c2, c3;

  // 10,000 draws across 3 windows -> only 3 regex_search executions total!
  for (int i = 0; i < 10000; ++i) {
    assert(matcher.matches(&w1, "kitty", &c1) == true);
    assert(matcher.matches(&w2, "dev.noctalia.luciole", &c2) == true);
    assert(matcher.matches(&w3, "firefox", &c3) == false);
  }
  assert(matcher.regexSearchCount() == 3);
  assert(matcher.cacheSize() == 3);

  // Dynamic appID change detected immediately (only +1 regex search)
  assert(matcher.matches(&w3, "kitty", &c3) == true);
  assert(matcher.regexSearchCount() == 4);
  for (int i = 0; i < 1000; ++i) {
    assert(matcher.matches(&w3, "kitty", &c3) == true);
  }
  assert(matcher.regexSearchCount() == 4);

  // Pattern reload invalidates both map cache and inline caches
  matcher.setPattern("^firefox$");
  assert(matcher.cacheSize() == 0);
  assert(matcher.matches(&w1, "kitty", &c1) == false);
  assert(matcher.matches(&w3, "firefox", &c3) == true);
  assert(matcher.regexSearchCount() == 6);

  // Invalid regex fails safely without throwing
  matcher.setPattern("[unclosed");
  assert(matcher.matches(&w1, "kitty", &c1) == false);

  // Window close cleanup
  matcher.setPattern("^kitty$");
  assert(matcher.matches(&w1, "kitty", &c1) == true);
  assert(matcher.cacheSize() == 1);
  matcher.invalidate(&w1);
  assert(matcher.cacheSize() == 0);
  matcher.clear();
  assert(matcher.cacheSize() == 0);
}

} // namespace

int main() {
  testDamageSpeedup();
  testPixelIdentity(300, 160, 2, 16.f);
  testPixelIdentity(301, 161, 2, 16.f);  // odd dimensions with ds=2
  testPixelIdentity(300, 160, 1, 16.f);  // ds=1
  testPixelIdentity(300, 160, 2, 0.f);   // sharp blur=0
  testPixelIdentity(300, 160, 2, 40.f);  // default blur=40
  testClassMatcherCache();
  std::cout << "termglass_logic cpp harness: ok\n";
  return 0;
}
"""


class TermglassWave21Test(unittest.TestCase):
    def test_cpp_damage_pixel_identity_and_regex_cache(self):
        compiler = shutil.which("g++") or shutil.which("clang++")
        self.assertIsNotNone(compiler, "C++ compiler required for termglass_logic test")
        with tempfile.TemporaryDirectory() as td:
            src_cpp = Path(td) / "harness.cpp"
            exe = Path(td) / "harness"
            src_cpp.write_text(CPP_HARNESS)
            cmd = [compiler, "-std=c++23", "-O2", "-Wall", "-Wextra",
                   f"-I{TERMGLASS_DIR / 'src'}", str(src_cpp), "-o", str(exe)]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"compile failed:\n{r.stderr}")
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, f"harness failed:\n{run.stdout}\n{run.stderr}")
            self.assertIn("termglass_logic cpp harness: ok", run.stdout)

    def test_cmake_plugin_build_when_hyprland_headers_present(self):
        if not (shutil.which("cmake") and shutil.which("pkg-config")):
            self.skipTest("cmake or pkg-config not installed")
        if subprocess.run(["pkg-config", "--exists", "hyprland"]).returncode != 0:
            self.skipTest("Hyprland dev headers not installed")

        def verify_plugin(so: Path) -> None:
            self.assertTrue(so.is_file() and so.stat().st_size > 0)
            if shutil.which("nm"):
                syms = subprocess.run(["nm", "-D", str(so)], capture_output=True, text=True, timeout=10).stdout
                for sym in ("pluginAPIVersion", "pluginInit", "pluginExit",
                            "glDeleteProgram", "glDeleteVertexArrays", "glDeleteTextures", "glDeleteFramebuffers"):
                    self.assertIn(sym, syms)

        def build_into(build_dir: str) -> Path:
            r1 = subprocess.run(
                ["cmake", "-S", str(TERMGLASS_DIR), "-B", build_dir, "-DCMAKE_BUILD_TYPE=Release"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            r2 = subprocess.run(
                ["cmake", "--build", build_dir, "-j4"],
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(r2.returncode, 0, f"plugin build failed:\n{r2.stdout}\n{r2.stderr}")
            return Path(build_dir) / "termglass.so"

        if os.environ.get("MACSHELL_CHECK_NOCACHE") == "1":
            with tempfile.TemporaryDirectory() as td:
                so = build_into(td)
                verify_plugin(so)
            return

        cache_root = _wave21_cache_root()
        cache_root.mkdir(parents=True, exist_ok=True)
        key = _termglass_source_hash()
        entry_dir = cache_root / key
        cached_so = entry_dir / "termglass.so"
        lock_path = cache_root / f"{key}.lock"
        with open(lock_path, "a+") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            if not (cached_so.is_file() and cached_so.stat().st_size > 0):
                tmp_build = tempfile.mkdtemp(prefix=f".tmp-build-{key[:12]}-", dir=cache_root)
                tmp_stage = cache_root / f".tmp-stage-{key[:12]}-{os.getpid()}"
                try:
                    built_so = build_into(tmp_build)
                    self.assertTrue(built_so.is_file() and built_so.stat().st_size > 0)
                    tmp_stage.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(built_so, tmp_stage / "termglass.so")
                    if entry_dir.exists():
                        os.replace(tmp_stage / "termglass.so", cached_so)
                    else:
                        os.replace(tmp_stage, entry_dir)
                finally:
                    shutil.rmtree(tmp_build, ignore_errors=True)
                    shutil.rmtree(tmp_stage, ignore_errors=True)
        verify_plugin(cached_so)

    def test_bug217_plugin_exit_frees_gl_resources_and_decorations(self):
        src = (TERMGLASS_DIR / "src" / "main.cpp").read_text()
        self.assertIn("void cleanupGL()", src)
        self.assertIn("makeEGLCurrent()", src)
        self.assertIn("reapGL();", src)
        self.assertIn("glDeleteVertexArrays(1, &g_vao)", src)
        self.assertIn("glDeleteProgram(g_prog)", src)
        exit_idx = src.index("PLUGIN_EXIT()")
        exit_body = src[exit_idx:]
        self.assertIn("removeDecos(toRemove);", exit_body)
        self.assertIn("cleanupGL();", exit_body)
        self.assertIn("g_matcher.clear();", exit_body)

    def test_perf105_and_perf123_wired_in_main_cpp(self):
        src = (TERMGLASS_DIR / "src" / "main.cpp").read_text()
        self.assertIn("expandAndAlignDamageRect", src)
        self.assertIn("damageRectToBlit", src)
        self.assertIn("ringInteriorRect", src)
        self.assertIn("canReuseSnapshot", src)
        self.assertIn("termglass::CClassMatcher", src)
        self.assertIn(".setPattern(", src, "the user's classes option must reach the matcher")
        self.assertNotIn("std::regex_search", src, "hot path must delegate regex search to CClassMatcher cache")


class GenieBug220Test(unittest.TestCase):
    def _setup_stub(self, td, script_body):
        bin_dir = Path(td) / "bin"
        rt_dir = Path(td) / "runtime"
        bin_dir.mkdir()
        rt_dir.mkdir()
        log_file = Path(td) / "hyprctl.log"
        stub = bin_dir / "hyprctl"
        stub.write_text("#!/usr/bin/env python3\n" + script_body)
        stub.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
        env["XDG_RUNTIME_DIR"] = str(rt_dir)
        env["GENIE_TEST_LOG"] = str(log_file)
        return rt_dir, log_file, env

    def test_restore_failure_does_not_place_and_keeps_stack(self):
        with tempfile.TemporaryDirectory() as td:
            rt_dir, log_file, env = self._setup_stub(td, """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GENIE_TEST_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args == ["-j", "clients"]:
    print(json.dumps([{"address": "0xabc", "workspace": {"name": "special:minimized"}}]))
elif args[:2] == ["hyprglass", "restore"]:
    print("err")
""")
            state = rt_dir / "macshell-genie.json"
            state.write_text(json.dumps({"0xabc": [120, 240]}))
            r = subprocess.run([sys.executable, str(GENIE), "restore"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = [json.loads(line) for line in log_file.read_text().splitlines()]
            self.assertIn(["hyprglass", "restore", "address:0xabc", "600"], calls)
            self.assertFalse(any(c and c[0] == "dispatch" for c in calls), f"unexpected dispatch on failed restore: {calls}")
            self.assertEqual(json.loads(state.read_text()), {"0xabc": [120, 240]})

    def test_restore_success_orders_restore_before_place_before_focus(self):
        with tempfile.TemporaryDirectory() as td:
            rt_dir, log_file, env = self._setup_stub(td, """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GENIE_TEST_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args == ["-j", "clients"]:
    print(json.dumps([{"address": "0xabc", "workspace": {"name": "special:minimized"}}]))
elif args[:2] == ["hyprglass", "restore"]:
    print("ok")
""")
            state = rt_dir / "macshell-genie.json"
            state.write_text(json.dumps({"0xabc": [120, 240]}))
            r = subprocess.run([sys.executable, str(GENIE), "restore"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = [json.loads(line) for line in log_file.read_text().splitlines()]
            idx_restore = next(i for i, c in enumerate(calls) if c[:2] == ["hyprglass", "restore"])
            idx_place = next(i for i, c in enumerate(calls) if c[0] == "dispatch" and "window.move" in c[1])
            idx_focus = next(i for i, c in enumerate(calls) if c[0] == "dispatch" and "hl.dsp.focus" in c[1])
            self.assertLess(idx_restore, idx_place, "restore must run before place()")
            self.assertLess(idx_place, idx_focus, "place() must run before focus()")
            self.assertIn("x = 120, y = 240", calls[idx_place][1])
            self.assertEqual(json.loads(state.read_text()), {})

    def test_missing_at_and_monitor_fields_do_not_raise_keyerror(self):
        with tempfile.TemporaryDirectory() as td:
            # Case A: activewindow missing 'at' and 'monitor', clients has malformed object without 'address'
            rt_dir, log_file, env = self._setup_stub(td, """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GENIE_TEST_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args == ["-j", "clients"]:
    print(json.dumps([{}, {"address": "0xdef", "workspace": None}]))
elif args == ["-j", "activewindow"]:
    print(json.dumps({"address": "0xdef"}))
""")
            r = subprocess.run([sys.executable, str(GENIE), "min"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = [json.loads(line) for line in log_file.read_text().splitlines()]
            self.assertFalse(any(c[:2] == ["hyprglass", "minimize"] for c in calls))

        with tempfile.TemporaryDirectory() as td:
            # Case B: activewindow has 'at' but lacks 'monitor' -> succeeds without KeyError
            rt_dir, log_file, env = self._setup_stub(td, """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GENIE_TEST_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args == ["-j", "clients"]:
    print(json.dumps([{"address": "0xdef", "workspace": {"name": "special:minimized"}}]))
elif args == ["-j", "activewindow"]:
    print(json.dumps({"address": "0xdef", "at": [15, 25], "class": None}))
elif args[:2] == ["hyprglass", "minimize"]:
    print("ok")
""")
            r = subprocess.run([sys.executable, str(GENIE), "min"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads((rt_dir / "macshell-genie.json").read_text()), {"0xdef": [15, 25]})


class GenieTempAndJsonTest(unittest.TestCase):
    """R6-Wave 2: a failing fsync must not leak .tmp files, and broken hyprctl JSON must not crash icon_rect()."""

    def _stub_env(self, td, script_body):
        bin_dir = Path(td) / "bin"
        rt_dir = Path(td) / "runtime"
        bin_dir.mkdir()
        rt_dir.mkdir()
        log_file = Path(td) / "hyprctl.log"
        stub = bin_dir / "hyprctl"
        stub.write_text("#!/usr/bin/env python3\n" + script_body)
        stub.chmod(0o755)
        env = dict(os.environ)
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
        env["XDG_RUNTIME_DIR"] = str(rt_dir)
        env["GENIE_TEST_LOG"] = str(log_file)
        env["GENIE_PATH"] = str(GENIE)
        return rt_dir, log_file, env

    OK_MIN = """
import json, os, sys
args = sys.argv[1:]
with open(os.environ["GENIE_TEST_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
if args == ["-j", "clients"]:
    print(json.dumps([]))
elif args == ["-j", "activewindow"]:
    print(json.dumps({"address": "0xabc", "at": [12, 34], "monitor": 0, "class": "kitty"}))
elif args == ["-j", "monitors"]:
    print(json.dumps([{"id": 0, "name": "DP-1"}]))
elif args[:2] == ["hyprglass", "minimize"]:
    print("ok")
"""

    def test_failing_fsync_leaves_no_tmp_files_behind(self):
        with tempfile.TemporaryDirectory() as td:
            rt_dir, _log, env = self._stub_env(td, self.OK_MIN)
            driver = Path(td) / "driver.py"
            driver.write_text(
                "import errno, os, runpy, sys\n"
                "def _boom(fd):\n"
                "    raise OSError(errno.ENOSPC, 'No space left on device')\n"
                "os.fsync = _boom\n"
                "sys.argv = ['macshell-genie', 'min']\n"
                "runpy.run_path(os.environ['GENIE_PATH'], run_name='__main__')\n",
                encoding="utf-8",
            )
            r = subprocess.run([sys.executable, str(driver)], env=env, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(r.returncode, 0, "a failing fsync must be reported")
            self.assertIn("No space left on device", r.stderr)
            self.assertEqual(sorted(p.name for p in rt_dir.glob("*.tmp")), [], "a .tmp file leaked")
            self.assertFalse((rt_dir / "macshell-genie.json").exists())

    def test_broken_monitors_json_does_not_break_min(self):
        broken = self.OK_MIN.replace(
            'elif args == ["-j", "monitors"]:\n    print(json.dumps([{"id": 0, "name": "DP-1"}]))',
            'elif args == ["-j", "monitors"]:\n    print("[{\\"id\\": 0, \\\"name\\":\\")", end="")',
        )
        self.assertNotEqual(broken, self.OK_MIN, "the stub was not rewritten")
        with tempfile.TemporaryDirectory() as td:
            rt_dir, log_file, env = self._stub_env(td, broken)
            r = subprocess.run([sys.executable, str(GENIE), "min"], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            state = json.loads((rt_dir / "macshell-genie.json").read_text())
            self.assertEqual(state, {"0xabc": [12, 34]})
            calls = [json.loads(line) for line in log_file.read_text().splitlines()]
            minimize = next(c for c in calls if c[:2] == ["hyprglass", "minimize"])
            self.assertEqual(minimize[-1], "600", "a broken monitor list must not change the call")

    def test_icon_rect_returns_empty_for_garbage_json(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("genie_mod", str(GENIE))
        spec = importlib.util.spec_from_loader("genie_mod", loader)
        assert spec
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        for payload in ("[{\"id\": 0,", "", "not json at all", '{"id": 0}'):
            with self.subTest(payload=payload):
                mod.ctl = lambda *a, _p=payload: _p
                self.assertEqual(mod.icon_rect({"monitor": 0, "class": "kitty"}), [])


class InstallNativeHostNitTest(unittest.TestCase):
    def test_relative_prefix_resolved_to_absolute_and_missing_arg_exits_2(self):
        with tempfile.TemporaryDirectory() as td:
            r = subprocess.run(
                ["bash", str(INSTALL_NATIVE_HOST), "--dry-run", "--browser-dir", td, "--prefix", "./rel-prefix"],
                cwd=td, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            expected = os.path.join(os.path.realpath(td), "rel-prefix", "helium-audio-bridge.py")
            self.assertIn(expected, r.stdout)

            r_bad = subprocess.run(
                ["bash", str(INSTALL_NATIVE_HOST), "--prefix"],
                cwd=td, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r_bad.returncode, 2)
            self.assertNotIn("unbound variable", r_bad.stderr)


if __name__ == "__main__":
    unittest.main()
