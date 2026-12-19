"""Hillclimb Wave 12 (Item 546): MacLock + shared/MorphGlyph regressions.

Covers BUG-198 (shader build paths), BUG-199/PERF-124 (MorphGlyph offscreen layer release),
BUG-205 (motion prune vs negative markers), BUG-206 (Spotify token + capped error log),
BUG-207 (Spotify Canvas cache pruning) and the README fixes for BUG-208/BUG-048.
"""
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load(rel, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


canvas = load("MacLock/canvas_fetcher.py", "wave12_canvas_fetcher")
spotify = load("MacLock/spotify-canvas.py", "wave12_spotify_canvas")


class SpotResponse:
    def __init__(self, body, url="https://spclient.wg.spotify.com/canvaz-cache/v0/canvases"):
        self._body = body
        self._url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def geturl(self):
        return self._url


class ShaderBuildTest(unittest.TestCase):
    def test_bug198_build_shaders_resolves_shared_sources(self):
        script = ROOT / "MacLock" / "build-shaders.sh"
        env = dict(os.environ, QSB="echo")
        proc = subprocess.run(["sh", str(script)], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for name in ("shared/liquidglass", "shared/burn", "shared/contourglow", "shared/fade"):
            self.assertIn(f"-o {name}.frag.qsb {name}.frag", proc.stdout)
            self.assertTrue((ROOT / "MacLock" / f"{name}.frag").is_file(), name)
            self.assertTrue((ROOT / "MacLock" / f"{name}.frag.qsb").is_file(), name)
        self.assertIn("-o glasstext.frag.qsb glasstext.frag", proc.stdout)


class MotionCacheTest(unittest.TestCase):
    def test_bug205_negative_markers_do_not_evict_motion_videos(self):
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d)
            now = time.time()
            videos = []
            for i in range(4):
                p = folder / f"video{i}.mp4"
                p.write_bytes(b"v" * 32)
                os.utime(p, (now - 300 + i, now - 300 + i))
                videos.append(p)
            negatives = []
            for i in range(5):
                p = folder / f"miss{i}.none"
                p.write_text("")
                os.utime(p, (now - 10 + i, now - 10 + i))
                negatives.append(p)
            canvas.prune(folder, 4, canvas.MAX_MOTION_BYTES, min_age=0, suffixes=(".mp4",))
            self.assertEqual(sorted(p.name for p in videos if p.exists()), sorted(p.name for p in videos))
            for p in negatives:
                self.assertTrue(p.exists(), ".none markers are not motion-video cache entries")

    def test_bug205_negative_ttl_prunes_expired_markers_only(self):
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d)
            now = time.time()
            old = folder / "old.none"
            old.write_text("")
            os.utime(old, (now - canvas.NEGATIVE_TTL - 5, now - canvas.NEGATIVE_TTL - 5))
            fresh = folder / "fresh.none"
            fresh.write_text("")
            os.utime(fresh, (now, now))
            canvas.prune_negatives(folder)
            self.assertFalse(old.exists(), "expired .none marker must be pruned after NEGATIVE_TTL")
            self.assertTrue(fresh.exists(), "fresh .none marker stays honored")
            src = (ROOT / "MacLock" / "canvas_fetcher.py").read_text(encoding="utf-8")
            self.assertIn('prune(MOTION_CACHE, 4, MAX_MOTION_BYTES, min_age=60, suffixes=(".mp4",))', src)


class SpotifyCanvasTest(unittest.TestCase):
    def test_bug206_token_requires_sp_dc_and_does_not_hit_blocked_anonymous_endpoint(self):
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(spotify, "read_sp_dc", return_value=""), \
                unittest.mock.patch.object(spotify.urllib.request, "urlopen", side_effect=AssertionError("network called without sp_dc")):
            self.assertIsNone(spotify.get_token(d, "ua"))
            log = (pathlib.Path(d) / "last-error.log").read_text(encoding="utf-8")
            self.assertIn("sp_dc", log)

    def test_bug206_token_with_sp_dc_still_works(self):
        body = json.dumps({"accessToken": "tok"}).encode()
        with tempfile.TemporaryDirectory() as d, \
                unittest.mock.patch.object(spotify, "read_sp_dc", return_value="cookie"), \
                unittest.mock.patch.object(spotify.urllib.request, "urlopen", return_value=SpotResponse(body)):
            self.assertEqual(spotify.get_token(d, "ua"), "tok")

    def test_bug206_error_log_is_bounded(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(6000):
                spotify.log_err(d, "failure %d %s" % (i, "x" * 160))
            path = pathlib.Path(d) / "last-error.log"
            self.assertTrue(path.is_file())
            self.assertLessEqual(path.stat().st_size, spotify.ERROR_LOG_MAX_BYTES)

    def test_bug207_canvas_cache_is_pruned_after_fetch(self):
        with tempfile.TemporaryDirectory() as d:
            folder = pathlib.Path(d)
            now = time.time()
            for i in range(20):
                p = folder / f"old{i:02d}.mp4"
                p.write_bytes(b"x" * 100)
                os.utime(p, (now - 1000 + i, now - 1000 + i))
            (folder / "keep.none").write_text("")
            canvas_url = b"https://cdn.scdn.co/canvas/abc.mp4"
            responses = [SpotResponse(b"meta " + canvas_url), SpotResponse(b"m" * 2048, "https://cdn.scdn.co/canvas/abc.mp4")]
            with unittest.mock.patch.object(spotify, "get_token", lambda *a, **k: "token"), \
                    unittest.mock.patch.object(spotify.urllib.request, "urlopen", side_effect=responses):
                result = spotify.fetch_canvas("newtrack", d)
            self.assertEqual(result, str(folder / "newtrack.mp4"))
            self.assertTrue((folder / "newtrack.mp4").is_file())
            mp4s = sorted(p.name for p in folder.glob("*.mp4"))
            self.assertEqual(len(mp4s), spotify.MAX_CANVAS_FILES)
            self.assertNotIn("old00.mp4", mp4s, "oldest canvas is evicted first")
            self.assertTrue((folder / "keep.none").exists(), "negative markers are kept outside the video cache limit")
            self.assertEqual(spotify.MAX_CANVAS_CACHE_BYTES, 64 * 1024 * 1024)


class MorphGlyphTest(unittest.TestCase):
    def test_bug199_perf124_layer_blur_bound_and_released(self):
        src = (ROOT / "shared" / "MorphGlyph.qml").read_text(encoding="utf-8")
        self.assertIn("blur: gitem.bl", src)
        self.assertNotIn("blur: mg.blurOf(parent)", src)
        self.assertIn("onFinished: { ga.bl = 0; gb.bl = 0; }", src)
        # every config sees the same single shared file through its symlink
        for cfg in ("MacShell", "MacLock", "MacInstaller"):
            self.assertEqual((ROOT / cfg / "shared" / "MorphGlyph.qml").resolve(), (ROOT / "shared" / "MorphGlyph.qml").resolve())

    def test_bug199_perf124_offscreen_morph_releases_layer(self):
        qml = shutil.which("qml6") or ("/usr/lib/qt6/bin/qml" if pathlib.Path("/usr/lib/qt6/bin/qml").is_file() else "")
        if not qml:
            self.skipTest("qml6 not installed")
        with tempfile.TemporaryDirectory() as d:
            work = pathlib.Path(d)
            shutil.copy(ROOT / "shared" / "MorphGlyph.qml", work / "MorphGlyph.qml")
            shutil.copy(ROOT / "shared" / "WGlyph.qml", work / "WGlyph.qml")
            (work / "Test.qml").write_text(
                """import QtQuick
import QtQuick.Window
import QtQuick.Effects
Window {
    visible: true; width: 80; height: 80
    MorphGlyph { id: mg; anchors.fill: parent; kind: "play"; duration: 30 }
    Timer { interval: 40; running: true; onTriggered: mg.kind = "pause" }
    Timer {
        interval: 220; running: true
        onTriggered: {
            var ok = true, seen = 0;
            for (var i = 0; i < mg.children.length; i++) {
                var c = mg.children[i];
                if ("bl" in c) { seen++; if (c.bl > 0.0001 || c.layer.enabled) ok = false; }
            }
            console.error(ok && seen === 2 ? "MORPH_OK" : "MORPH_FAIL seen=" + seen);
            Qt.exit(ok && seen === 2 ? 0 : 1);
        }
    }
}
""", encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1",
                       QT_QUICK_BACKEND="software")
            proc = subprocess.run([qml, "-I", "/usr/lib/qt6/qml", str(work / "Test.qml")],
                                  env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("MORPH_OK", proc.stderr + proc.stdout)


class ReadmeDocsTest(unittest.TestCase):
    def test_bug208_canvas_mode_default_and_bug048_lyrics_disclosure(self):
        readme = (ROOT / "MacLock" / "README.md").read_text(encoding="utf-8")
        self.assertIn("`off` (default: `off`)", readme)
        self.assertNotIn("`both` (default)", readme)
        self.assertIn("Online lyrics are opt-in", readme)
        self.assertIn('"lyricsOnline": true', readme)
        self.assertIn("music.163.com", readme)
        self.assertIn("lrclib.net", readme)


if __name__ == "__main__":
    unittest.main()
