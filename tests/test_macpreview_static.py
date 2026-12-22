import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "MacPreview"
FILES = [
    "shell.qml", "PreviewCanvas.qml", "PreviewToolbar.qml", "ZoomPill.qml",
    "InfoPopover.qml", "zoom_math.js", "folder_images.js", "exif-info.py", "trash-uri.py", "README.md",
]
QML = ["shell.qml", "PreviewCanvas.qml", "PreviewToolbar.qml", "ZoomPill.qml", "InfoPopover.qml"]


class MacPreviewStatic(unittest.TestCase):
    def read(self, name):
        return (APP / name).read_text(encoding="utf-8")

    def test_required_files_and_shared_symlink(self):
        for name in FILES:
            self.assertTrue((APP / name).is_file(), f"missing MacPreview/{name}")
        link = APP / "shared"
        self.assertTrue(link.is_symlink(), "MacPreview/shared must be a symlink")
        self.assertEqual(os.readlink(link), "../shared")

    def test_no_hygiene_leftovers_or_ticket_comments(self):
        for path in list(APP.rglob("*")) + list((ROOT / "tests").glob("test_macpreview_*")):
            if path.is_dir() and path.name == "__pycache__":
                self.fail(f"__pycache__ left behind: {path}")
            if not path.is_file() or path.is_symlink():
                continue
            if path.suffix not in (".qml", ".js", ".py", ".md", ".sh", ".mjs"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pat in (r"\bItem\s*610\b", r"\bWave\s*W?1\b", r"#\s*W1\b", r"//\s*W1\b"):
                self.assertIsNone(re.search(pat, text), f"ticket/wave tag {pat!r} in {path}")

    def test_shell_contract(self):
        s = self.read("shell.qml")
        self.assertIn("MACPREVIEW_FILE", s)
        self.assertIn("Qt.quit()", s)
        self.assertIn("FileView", s)
        self.assertIn("watchChanges: true", s)
        self.assertIn("readonly property var pal", s)
        self.assertIn("darkMode", s)
        self.assertIn("I18n.tr", s)
        self.assertIn("FileUrl", s)
        self.assertIn("DropArea", s)
        self.assertTrue(any("tnum" in self.read(n) for n in QML))
        self.assertIn("#1c1c1e", s.lower())
        self.assertIn("fullscreen", s.lower())
        self.assertIn("hyprland", s.lower())

    def test_shortcuts_present(self):
        s = self.read("shell.qml")
        for seq in ["+", "=", "-", "0", "1", "2", "Left", "Right", "R", "Shift+R",
                    "I", "Space", "Ctrl+C", "Delete", "F", "F11", "Ctrl+O",
                    "Escape", "Ctrl+W", "Q"]:
            self.assertIn(f'sequence: "{seq}"', s, f"missing shortcut {seq}")

    def test_canvas_features(self):
        s = self.read("PreviewCanvas.qml")
        for token in ["WheelHandler", "PinchHandler", "DragHandler", "TapHandler",
                      "AnimatedImage", "autoTransform: true", "asynchronous: true",
                      "sourceSize: Qt.size(8192, 8192)", "smooth: !canvas.nearest",
                      "zoom > 8", "rubberBand", "projectMomentum", "zoomAt"]:
            self.assertIn(token, s, f"missing canvas feature {token}")
        self.assertIn("SpringAnimation", s)
        self.assertIn("rotation", s)

    def test_no_hardcoded_hex_in_components(self):
        for name in ["PreviewCanvas.qml", "PreviewToolbar.qml", "ZoomPill.qml", "InfoPopover.qml"]:
            text = self.read(name)
            hits = re.findall(r'#[0-9a-fA-F]{3,8}\b', text)
            self.assertEqual(hits, [], f"hardcoded hex colours in {name}: {hits}")

    def test_palette_has_dark_and_light_surfaces(self):
        s = self.read("shell.qml")
        self.assertIn("#1c1c1ec7", s)
        self.assertIn("#f2f2f7c7", s)
        self.assertIn("darkMode", s)

    def test_toolbar_label_follows_the_zoom(self):
        self.assertIn('label: bar.fitMode ? I18n.tr("Fit") : bar.zoomPercent + " %"', self.read("PreviewToolbar.qml"))
        self.assertIn("zoomPercent: canvas.zoomPercent", self.read("shell.qml"))

    def test_glass_fallback_and_radii(self):
        for name in ["PreviewToolbar.qml", "ZoomPill.qml", "InfoPopover.qml"]:
            s = self.read(name)
            self.assertIn("GlassSlab", s)
            self.assertIn("CornerBorder", s)
            self.assertIn("onFailed:", s)
            self.assertIn("cornerR: 14", s)
        s = self.read("PreviewToolbar.qml")
        self.assertIn("TLGlyph", s)
        self.assertIn("radius: 10", s)
        self.assertIn("radius: 18", self.read("shell.qml"))

    def test_shell_processes_are_safe(self):
        s = self.read("shell.qml")
        self.assertNotIn("eval(", s)
        self.assertNotIn("/dev/uinput", s)
        self.assertNotIn("ydotool", s)
        self.assertNotIn("urllib", s)
        self.assertIn('["gio", "trash", trashTarget]', s)
        self.assertIn('["gio", "trash", "--restore", root.trashUri]', s)
        self.assertIn("trash-uri.py", s)
        self.assertIn('\\"$1\\"', s)
        self.assertNotIn("shell=True", s)
        self.assertNotIn("/proc/self/cmdline", s)
        self.assertIn("FolderImages.cliFileCommand()", s)

    def test_cmdline_parser_picks_existing_file_argument(self):
        js = self.read("folder_images.js")
        self.assertIn("/proc/$PPID/cmdline", js)
        self.assertNotIn("/proc/self/cmdline", js)
        self.assertNotIn("<(", js)
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "photo with space.png"
            img.write_bytes(b"png")
            cmd = subprocess.check_output(
                ["node", "-e", "const F=require('./MacPreview/folder_images.js'); process.stdout.write(F.cliFileCommand())"],
                cwd=str(ROOT), text=True)
            parent = ("import subprocess,sys; "
                      "r=subprocess.run(['sh','-c',sys.argv[1]],capture_output=True,text=True); "
                      "sys.stdout.write(r.stdout); sys.exit(r.returncode)")
            r = subprocess.run(["python3", "-I", "-c", parent, cmd, str(img)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), str(img))
            s = self.read("shell.qml")
            self.assertIn('Quickshell.env("MACPREVIEW_FILE")', s)
            self.assertIn("else cmdlineProc.running = true", s)

    def test_trash_find_and_restore_black_box(self):
        helper = APP / "trash-uri.py"
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            data = home / ".local" / "share"
            files = Path(td) / "files"
            data.mkdir(parents=True)
            files.mkdir()
            img = files / "undo me.png"
            payload = b"\x89PNG\r\n\x1a\nundo-content-123"
            img.write_bytes(payload)
            env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(data),
                       XDG_CONFIG_HOME=str(home / ".config"),
                       DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent-macpreview-bus")
            r = subprocess.run(["gio", "trash", str(img)], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(img.exists())
            f = subprocess.run(["python3", "-B", str(helper), "find", str(img)], capture_output=True, text=True, env=env)
            self.assertEqual(f.returncode, 0, f.stdout + f.stderr)
            uri = f.stdout.strip()
            self.assertTrue(uri.startswith("trash:///"), uri)
            self.assertIn("undo%20me.png", uri)
            g = subprocess.run(["gio", "trash", "--restore", uri], capture_output=True, text=True, env=env)
            if g.returncode != 0 or not img.exists():
                rr = subprocess.run(["python3", "-B", str(helper), "restore", str(img)], capture_output=True, text=True, env=env)
                self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)
            self.assertTrue(img.exists())
            self.assertEqual(img.read_bytes(), payload)
            info_files = list((data / "Trash" / "info").glob("*.trashinfo"))
            self.assertEqual(info_files, [])
            img2 = files / "direct.png"
            payload2 = b"direct-restore-content"
            img2.write_bytes(payload2)
            r2 = subprocess.run(["gio", "trash", str(img2)], capture_output=True, text=True, env=env)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            f2 = subprocess.run(["python3", "-B", str(helper), "find", str(img2)], capture_output=True, text=True, env=env)
            self.assertEqual(f2.returncode, 0, f2.stdout + f2.stderr)
            self.assertTrue(f2.stdout.strip().startswith("trash:///"))
            rr2 = subprocess.run(["python3", "-B", str(helper), "restore", str(img2)], capture_output=True, text=True, env=env)
            self.assertEqual(rr2.returncode, 0, rr2.stdout + rr2.stderr)
            self.assertTrue(img2.exists())
            self.assertEqual(img2.read_bytes(), payload2)
            missing = subprocess.run(["python3", "-B", str(helper), "find", str(files / "nope.png")], capture_output=True, text=True, env=env)
            self.assertNotEqual(missing.returncode, 0)

    def test_exif_helper_png_jpeg_and_errors(self):
        try:
            from PIL import Image
        except Exception:
            self.skipTest("Pillow not installed")
        helper = APP / "exif-info.py"
        text = helper.read_text(encoding="utf-8")
        for forbidden in ["urllib", "requests", "socket", "http://", "https://", "shell=True"]:
            self.assertNotIn(forbidden, text)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        with tempfile.TemporaryDirectory() as td:
            png = Path(td) / "alpha.png"
            Image.new("RGBA", (64, 48), (10, 20, 30, 128)).save(png)
            r = subprocess.run(["python3", "-B", str(helper), str(png)], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            o = json.loads(r.stdout)
            self.assertTrue(o["ok"])
            self.assertEqual((o["width"], o["height"]), (64, 48))
            self.assertEqual(o["format"], "PNG")
            self.assertGreater(o["bytes"], 0)

            jpg = Path(td) / "photo.jpg"
            im = Image.new("RGB", (120, 80), (200, 100, 50))
            exif = Image.Exif()
            exif[0x010F] = "TestCam"
            exif[0x0110] = "Model X"
            exif[0x0132] = "2026:01:02 03:04:05"
            im.save(jpg, exif=exif)
            r = subprocess.run(["python3", "-B", str(helper), str(jpg)], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            o = json.loads(r.stdout)
            self.assertEqual((o["width"], o["height"]), (120, 80))
            self.assertEqual(o["format"], "JPEG")
            self.assertEqual(o.get("make"), "TestCam")
            self.assertEqual(o.get("model"), "Model X")
            self.assertEqual(o.get("date"), "2026:01:02 03:04:05")

            bad = subprocess.run(["python3", "-B", str(helper), str(Path(td) / "missing.png")],
                                 capture_output=True, text=True, env=env)
            self.assertNotEqual(bad.returncode, 0)
            self.assertFalse(json.loads(bad.stdout)["ok"])

            junk = Path(td) / "junk.png"
            junk.write_bytes(b"not an image")
            rj = subprocess.run(["python3", "-B", str(helper), str(junk)], capture_output=True, text=True, env=env)
            self.assertNotEqual(rj.returncode, 0)
            self.assertFalse(json.loads(rj.stdout)["ok"])

    def test_info_popover_lazy_and_tabular(self):
        s = self.read("InfoPopover.qml")
        self.assertIn("tnum", s)
        self.assertIn("Reading metadata", s)
        shell = self.read("shell.qml")
        self.assertIn("if (infoOpen && infoData === null && !infoLoading) loadExif()", shell)


if __name__ == "__main__":
    unittest.main()
