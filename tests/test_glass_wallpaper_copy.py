"""The glass reads a small copy of the wallpaper: glass-wall.sh in a private cache, and GlassWallpaper.qml + GlassWall.js in quickshell
on Qt's offscreen platform."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell/assets/glass-wall.sh"

SHELL = """
import QtQuick
import Quickshell
import "GlassWall.js" as GlassWall
import "shared/FileUrl.js" as FileUrl
ShellRoot {
    id: hub
    readonly property var glassWall: gw
    GlassWallpaper { id: gw }
    property var paths: JSON.parse(Quickshell.env("PATHS"))
    property var small: paths.map(p => FileUrl.fromPath(GlassWall.file(hub, p, 1)))
    property var wide: paths.map(p => FileUrl.fromPath(GlassWall.file(hub, p, 100000)))
    property var seen: []
    property string shown: paths[0]
    property string back: FileUrl.fromPath(GlassWall.file(hub, shown, 1))
    property int step: 0
    Timer {     // another wallpaper, then the first one again
        interval: 700; repeat: true; running: Quickshell.env("SWITCH") !== ""
        onTriggered: {
            step++;
            if (step === 1) shown = paths[1];
            else if (step === 2) Quickshell.execDetached(["sh", "-c", Quickshell.env("SWITCH")]);
            else if (step === 3) shown = paths[0];
        }
    }
    onSmallChanged: seen.push(small[0])
    Component.onCompleted: seen.push(small[0])
    Timer {
        interval: Number(Quickshell.env("WAIT")); running: true
        onTriggered: {
            console.log("RESULT:" + JSON.stringify({ small: small, wide: wide, seen: seen, back: back, accent: paths.map(p => gw.fileFor(p)),
                                                     nohub: FileUrl.fromPath(GlassWall.file(null, paths[0], 1)) }));
            Qt.quit();
        }
    }
}
"""


class GlassWallpaperCopy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.tmp.chmod(0o700)
        self.cache = self.tmp / "cache/macshell/glass-wall"
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "XDG_CACHE_HOME": str(self.tmp / "cache"),
                    "XDG_RUNTIME_DIR": str(self.tmp), "LANG": "C.UTF-8", "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"}

    def picture(self, name, spec="gradient:#204060-#e0a040", size="1600x1000"):
        p = self.tmp / name
        subprocess.run(["magick", "-size", size, spec, "png:-" if name.endswith(".png") else "jpeg:-"],
                       stdout=p.open("wb"), check=True, timeout=30)
        return p

    def sh(self, *args, **env):
        return subprocess.run(["/bin/sh", str(SCRIPT), *map(str, args)], env={**self.env, **env}, capture_output=True, text=True, timeout=60)

    def lookup(self, *files):
        return self.sh("lookup", 400, *files).stdout.split("\n")[:-1]

    def identify(self, path, fmt):
        return subprocess.run(["magick", f"jpeg:{path}", "-format", fmt, "info:"], capture_output=True, text=True, check=True,
                              timeout=30).stdout

    def test_copy_belongs_to_exactly_this_file(self):
        odd = self.picture("-wall [0] 100% $(x) 'q' ü.jpg")
        other = self.picture("other.jpg", "xc:#ff0000")
        self.assertEqual(self.lookup(odd, other, self.tmp / "missing.jpg"), ["", "", ""])
        self.assertEqual(self.sh("make", 400, odd).returncode, 0)
        copy, none = self.lookup(odd, other)
        self.assertEqual(none, "")
        self.assertEqual(self.identify(copy, "%wx%h"), "400x250")
        self.assertEqual(Path(copy).stat().st_mode & 0o077, 0)
        # other content under the same name, same size in bytes and same mtime
        st = odd.stat()
        data = other.read_bytes()
        odd.write_bytes((data + bytes(st.st_size))[:st.st_size])
        os.utime(odd, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.lookup(odd), [""])

    def test_copy_shows_the_same_picture(self):
        wall = self.picture("wall.png")
        self.sh("make", 400, wall)
        diff = subprocess.run(["magick", "compare", "-metric", "RMSE", "(", str(wall), "-resize", "400x250!", ")", self.lookup(wall)[0],
                               "null:"], capture_output=True, text=True, timeout=30).stderr
        self.assertLess(float(re.search(r"\(([\d.e-]+)\)", diff).group(1)), 0.01, diff)

    def test_no_copy_of_transparent_broken_or_unreadable_pictures(self):
        clear = self.picture("clear.png", "gradient:#20406080-#e0a040")
        broken = self.tmp / "broken.jpg"
        broken.write_bytes(b"\xff\xd8\xff\xe0 no picture")
        self.assertEqual(self.sh("make", 400, clear).returncode, 0)
        self.assertNotEqual(self.sh("make", 400, broken).returncode, 0)
        self.assertNotEqual(self.sh("make", 400, self.tmp / "missing.jpg").returncode, 0)
        self.assertEqual(self.lookup(clear, broken), ["", ""])
        self.assertEqual([p.suffix for p in self.cache.iterdir()], [".none"], "a leftover, or no note that this one needs no copy")

    def test_without_imagemagick_nothing_is_written(self):
        tools = self.tmp / "bin"
        tools.mkdir()
        for t in ("stat", "mkdir", "mktemp", "rm"):
            (tools / t).symlink_to(shutil.which(t))
        self.assertNotEqual(self.sh("make", 400, self.picture("wall.jpg"), PATH=str(tools)).returncode, 0)
        self.assertFalse(self.cache.exists())

    def test_old_copies_go(self):
        used = self.picture("used.jpg", "xc:#00ff00")
        self.sh("make", 400, used)
        for f in self.cache.iterdir():
            os.utime(f, (0, 0))
        self.assertNotEqual(self.lookup(used), [""])
        for i in range(40):
            f = self.cache / f"400-{i}.jpg"
            f.write_bytes(b"x")
            os.utime(f, (i, i))
        wall = self.picture("wall.jpg")
        self.sh("make", 400, wall)
        self.assertEqual(len(list(self.cache.iterdir())), 24)
        self.assertNotIn("", self.lookup(wall, used), "a copy in use was dropped")

    def test_prune_handles_edge_spaces_and_subdirs(self):
        self.cache.mkdir(parents=True)
        spaced = self.cache / "  old spaced  .jpg"
        spaced.write_bytes(b"x")
        os.utime(spaced, (1, 1))
        subdir = self.cache / "old-subdir"
        subdir.mkdir()
        os.utime(subdir, (0, 0))
        for i in range(25):
            f = self.cache / f"400-{i}.jpg"
            f.write_bytes(b"x")
            os.utime(f, (i + 2, i + 2))
        wall = self.picture("wall.jpg")
        res = self.sh("make", 400, wall)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(spaced.exists(), "old file with leading/trailing spaces was not pruned")
        self.assertTrue(subdir.is_dir(), "unexpected removal of subdirectory in cache")
        files = [p for p in self.cache.iterdir() if p.is_file() or p.is_symlink()]
        self.assertEqual(len(files), 24)

    def qs(self, paths, wait, switch=""):
        conf = self.tmp / "conf"
        shutil.rmtree(conf, ignore_errors=True)
        (conf / "assets").mkdir(parents=True)
        for name in ("GlassWallpaper.qml", "GlassWall.js", "assets/glass-wall.sh"):
            shutil.copy2(ROOT / "MacShell" / name, conf / name)
        qml = conf / "GlassWallpaper.qml"
        text, n = re.subn(r"interval: 15000\b", "interval: 100", qml.read_text())
        self.assertEqual(n, 1)
        qml.write_text(text)
        shutil.copytree(ROOT / "shared", conf / "shared")
        (conf / "shell.qml").write_text(SHELL)
        run = subprocess.run(["quickshell", "-p", str(conf / "shell.qml")], capture_output=True, text=True, timeout=60,
                             env={**self.env, "PATHS": json.dumps([str(p) for p in paths]), "WAIT": str(wait), "SWITCH": switch})
        found = re.search(r"RESULT:(\{.*\})", run.stdout + run.stderr)
        self.assertTrue(found, (run.stdout + run.stderr)[-3000:])
        return json.loads(found.group(1))

    def test_first_start_reads_the_picture_and_the_next_one_the_copy(self):
        wall, second, svg = self.picture("wall #1.jpg"), self.picture("b.png"), self.tmp / "c.svg"
        original = "file://" + str(wall).replace(" ", "%20").replace("#", "%23")
        first = self.qs([wall, second, svg], 4000)
        self.assertEqual(first["small"], [original, f"file://{second}", f"file://{svg}"])
        self.assertEqual([s for s in first["seen"] if s], [original], "the picture on screen changed its source")
        self.assertEqual(first["accent"][0], str(wall))
        self.assertEqual(first["nohub"], original)
        self.assertEqual(len(list(self.cache.glob("*.jpg"))), 2)
        again = self.qs([wall, second, svg], 1500)
        self.assertTrue(again["small"][0].startswith(f"file://{self.cache}/"), again)
        self.assertTrue(again["small"][1].startswith(f"file://{self.cache}/"), again)
        self.assertNotIn(original, again["seen"], "the full picture was read as well")
        self.assertEqual("file://" + again["accent"][0], again["small"][0])
        self.assertEqual(again["wide"], [original, f"file://{second}", f"file://{svg}"], "a copy too small for this surface")

    def test_picture_that_comes_back_is_looked_up_again(self):
        a, b, other = self.picture("a.jpg"), self.picture("b.jpg", "xc:#0000ff"), self.picture("other.jpg", "xc:#ff0000")
        self.qs([a, b], 4000)
        copy = self.qs([a, b], 4000, "true")
        self.assertTrue(copy["back"].startswith(f"file://{self.cache}/"), copy)
        edited = self.qs([a, b], 4000, f"cp '{other}' '{a}'")
        self.assertEqual(edited["back"], f"file://{a}", "the copy of the old picture is still shown")
        gone = self.qs([a, b], 4000, f"rm '{self.cache}'/*")
        self.assertEqual(gone["back"], f"file://{a}", "a deleted copy is still read")


if __name__ == "__main__":
    unittest.main()
