"""mac-preview and mac-text from the outside: the real programs in a private headless sway, keys and pointer in,
files, pixels, clipboard and window titles out."""
import io
import os
import re
import subprocess
import time
import unittest
from pathlib import Path

from mac_apps import BUILD_TOOLS, DESK_TOOLS, ROOT, Desk, binaries, missing, until

APPS = ROOT / "apps"
RED, GREEN, BLUE, YELLOW = (220, 40, 40), (40, 180, 60), (40, 70, 220), (240, 210, 40)


class DeskTests(unittest.TestCase):
    app = ""

    @classmethod
    def setUpClass(cls):
        if gone := missing(DESK_TOOLS):
            raise unittest.SkipTest("missing: " + ", ".join(gone))
        cls.d = Desk()
        cls.addClassCleanup(cls.d.close)

    def tearDown(self):
        if self.d.proc:
            self.d.stop()
            noise = [ln for ln in self.d.output().splitlines() if not ln.startswith("libpng error")]      # from the broken picture
            self.assertEqual(noise, [], "the program wrote warnings")

    def file(self, name: str, data: bytes) -> Path:
        p = self.d.files / name
        p.write_bytes(data)
        return p

    def open(self, *args, **kw):
        self.d.start(self.app, *args, **kw)


class MacTextFiles(DeskTests):
    app = "mac-text"

    def assert_saved(self, path: Path, data: bytes):
        self.d.key("ctrl+s")
        until(lambda: path.read_bytes() == data, 3)
        self.assertEqual(path.read_bytes(), data)

    def assert_title(self, title: str):
        until(lambda: self.d.title == title, 3)
        self.assertEqual(self.d.title, title)

    def test_encoding_and_line_ends_survive_an_edit(self):
        for name, before, after in (
                ("crlf.txt", b"eins\r\nzwei\r\n", b"Xeins\r\nzwei\r\n"),
                ("lf.txt", b"a\nb", b"Xa\nb"),
                ("latin1.txt", "Grüße\n".encode("latin-1"), "XGrüße\n".encode("latin-1")),
                ("bom.txt", "\ufeffhallo\u00a0x\n".encode(), "\ufeffXhallo\u00a0x\n".encode()),
                ("utf16.txt", b"\xff\xfe" + "héllo\n".encode("utf-16le"), b"\xff\xfe" + "Xhéllo\n".encode("utf-16le"))):
            with self.subTest(name):
                p = self.file(name, before)
                self.open(p)
                self.d.type("X")
                self.assert_saved(p, after)

    def test_a_character_latin1_lacks_is_asked_about(self):
        p = self.file("eng.txt", "ä\n".encode("latin-1"))
        self.open(p)
        self.d.type("€")
        self.d.key("ctrl+s")
        time.sleep(0.6)
        self.assertEqual(p.read_bytes(), "ä\n".encode("latin-1"))
        self.d.key("Return")
        until(lambda: p.read_bytes() == "€ä\n".encode(), 3)
        self.assertEqual(p.read_bytes(), "€ä\n".encode())

    def test_title_shows_unsaved_changes_and_undo_takes_them_back(self):
        p = self.file("dot.txt", b"a")
        self.open(p)
        self.assert_title("dot.txt — MacText")
        self.d.type("b")
        self.assert_title("• dot.txt — MacText")
        self.d.key("ctrl+z")
        self.assert_title("dot.txt — MacText")

    def test_binary_files_are_refused(self):
        p = self.file("bin.dat", b"ab\0cd")
        self.open(p)
        self.assert_title("Untitled — MacText")
        self.assertEqual(p.read_bytes(), b"ab\0cd")

    def test_symlink_and_mode_are_kept(self):
        real = self.file("real.txt", b"a\n")
        real.chmod(0o640)
        link = self.d.files / "link.txt"
        link.symlink_to("real.txt")
        self.open(link)
        self.d.type("b")
        self.assert_saved(real, b"ba\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.stat().st_mode & 0o777, 0o640)

    def test_read_only_files_cannot_be_changed(self):
        p = self.file("ro.txt", b"a\n")
        p.chmod(0o444)
        self.open(p)
        self.d.type("x")
        time.sleep(0.3)
        self.assert_title("ro.txt — MacText")

    def test_outside_changes_reload_but_never_overwrite_edits(self):
        p = self.file("ext.txt", b"alt\n")
        self.open(p)
        p.write_bytes(b"neu\n")
        time.sleep(0.8)
        self.d.key("ctrl+End")
        self.d.type("!")
        self.assert_saved(p, b"neu\n!")
        self.d.type("?")
        p.write_bytes(b"fremd\n")
        time.sleep(0.8)
        self.d.key("ctrl+s")
        time.sleep(0.6)
        self.assertEqual(p.read_bytes(), b"fremd\n")
        self.d.key("Escape")
        self.assert_title("• ext.txt — MacText")

    def test_stdin_becomes_an_unsaved_document(self):
        r, w = os.pipe()
        os.write(w, b"aus der Pipe\n")
        os.close(w)
        self.open("-", stdin=r)
        os.close(r)
        self.assert_title("• Untitled — MacText")

    def test_names_that_look_like_options_or_shell_code(self):
        for name in ("-dash.txt", 'quo"te\'s $(id) `x`.txt', "ümläut ß 日本.txt"):
            with self.subTest(name):
                self.file(name, b"x")
                self.open("--", self.d.files / name) if name[0] != "-" else self.open("--", f"{self.d.files}/{name}")
                self.assert_title(f"{name} — MacText")


class MacTextEditing(DeskTests):
    app = "mac-text"
    assert_saved = MacTextFiles.assert_saved
    assert_title = MacTextFiles.assert_title

    def test_return_keeps_the_indent_and_blocks_shift(self):
        p = self.file("neu.py", b"")
        self.open(p)
        self.d.type("def f(x):")
        self.d.key("Return")
        self.d.type("return {")
        self.d.key("Return")
        self.d.type("1")
        self.assert_saved(p, b"def f(x):\n    return {\n        1")
        self.d.key("ctrl+a", "ctrl+slash")
        self.assert_saved(p, b"# def f(x):\n#     return {\n#         1")
        self.d.key("ctrl+slash")
        self.assert_saved(p, b"def f(x):\n    return {\n        1")
        self.d.key("shift+Tab")
        self.assert_saved(p, b"def f(x):\nreturn {\n    1")
        self.d.key("Tab")
        self.assert_saved(p, b"    def f(x):\n    return {\n        1")

    def test_lines_move(self):
        p = self.file("mv.txt", b"a\nb\nc")
        self.open(p)
        self.d.key("alt+Down")
        self.assert_saved(p, b"b\na\nc")
        self.d.key("alt+Down")
        self.assert_saved(p, b"b\nc\na")
        self.d.key("alt+Up", "alt+Up")
        self.assert_saved(p, b"a\nb\nc")

    def test_replace_all_respects_case_and_words_and_is_one_undo_step(self):
        before = b"foo Foo food\nfoo(1) foo(22)\n"
        p = self.file("such.txt", before)
        self.open(p)
        self.d.key("ctrl+h")
        self.d.type("foo")
        self.d.key("alt+w", "alt+c", "Tab")
        self.d.type("bar")
        self.d.key("ctrl+Return", "Escape")
        self.assert_saved(p, b"bar Foo food\nbar(1) bar(22)\n")
        self.d.key("ctrl+z")
        self.assert_saved(p, before)

    def test_replace_one_and_with_a_pattern(self):
        p = self.file("muster.txt", b"foo foo(22)\n")
        self.open(p)
        self.d.key("ctrl+h", "alt+r")
        self.d.type("foo\\((\\d+)\\)")
        self.d.key("Tab")
        self.d.type("<$1>")
        self.d.key("Return", "Escape")
        self.assert_saved(p, b"foo <22>\n")

    def test_clipboard_round_trip(self):
        p = self.file("clip.txt", b"abc")
        self.open(p)
        self.d.key("ctrl+a", "ctrl+c", "End", "Return", "ctrl+v", "ctrl+v")
        self.assert_saved(p, b"abc\nabcabc")
        self.d.key("ctrl+a", "ctrl+x")
        self.assert_saved(p, b"")

    def test_tabs_and_the_question_before_closing(self):
        a, b = self.file("a.md", b"# A\n"), self.file("b.rs", b"fn main() {}\n")
        self.open(a, b)
        self.assert_title("b.rs — MacText")
        self.d.key("ctrl+shift+Tab")
        self.assert_title("a.md — MacText")
        self.d.type("zz")
        self.d.key("ctrl+Tab")
        self.assert_title("b.rs — MacText")
        self.d.key("ctrl+q")
        self.assert_title("• a.md — MacText")       # goes to the document it asks about
        time.sleep(0.4)
        self.d.key("Escape")
        time.sleep(0.4)
        self.assertTrue(self.d.alive())
        self.d.key("ctrl+q")
        time.sleep(0.6)
        self.d.key("Tab", "Tab", "Return")           # Save, Cancel, Don't Save
        self.assertTrue(self.d.ended())
        self.assertEqual(a.read_bytes(), b"# A\n")

    def test_wheel_scrolls(self):
        p = self.file("lang.txt", b"".join(b"Zeile %d\n" % i for i in range(500)))
        self.open(p)
        self.d.move(300, 300)
        time.sleep(1)
        before = self.d.shot().crop((0, 60, 40, 500)).tobytes()
        self.d.wheel(5)
        time.sleep(0.8)
        self.d.move(300, 301)
        down = self.d.shot().crop((0, 60, 40, 500)).tobytes()
        self.assertNotEqual(before, down)

    def test_search_panel_covers_no_text(self):
        self.open(self.file("oben.txt", b"XXXXXXXXXX" * 6 + b"\n"))
        self.d.resize(560, 420)
        self.d.move(280, 400)
        time.sleep(0.4)

        def row():                    # first row with text next to the line numbers
            im = self.d.shot().convert("L")
            return next((y for y in range(52, 300) if max(im.getpixel((x, y)) for x in range(60, 130)) > 150), None)
        before = row()
        self.d.key("ctrl+f")
        time.sleep(0.5)
        self.assertGreaterEqual(row(), before + 48)
        self.d.key("Escape")
        time.sleep(0.5)
        self.assertEqual(row(), before)

    def test_find_marks_in_a_large_file_stay_responsive(self):
        p = self.file("gross.py", b"".join(b"def funktion_%d(x):  # Kommentar\n    return x + %d\n" % (i, i) for i in range(100_000)))
        t = time.monotonic()
        self.open(p)
        self.d.key("ctrl+End")
        self.d.type("x")
        self.assert_title("• gross.py — MacText")
        self.assertLess(time.monotonic() - t, 5)
        self.d.key("ctrl+z", "ctrl+w")
        self.assertTrue(self.d.ended())


class MacPreview(DeskTests):
    app = "mac-preview"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from PIL import Image
        cls.Image = Image
        q = Image.new("RGB", (400, 300))
        for box, c in (((0, 0, 200, 150), RED), ((200, 0, 400, 150), GREEN), ((0, 150, 200, 300), BLUE), ((200, 150, 400, 300), YELLOW)):
            q.paste(c, box)
        cls.quads = q

    def save(self, name: str, im=None, **kw) -> Path:
        p = self.d.files / name
        p.parent.mkdir(exist_ok=True)
        (im or self.quads).save(p, **kw)
        return p

    def corners(self) -> list:
        """The colours left-top, right-top, left-bottom, right-bottom of the middle of the picture, by name."""
        im = self.d.shot()
        # the canvas starts below the 44 px title bar and leaves 12 px at the other sides
        cx, cy = im.width // 2, (44 + im.height - 12) // 2
        names = {RED: "R", GREEN: "G", BLUE: "B", YELLOW: "Y"}
        near = lambda p: next((n for c, n in names.items() if max(abs(a - b) for a, b in zip(c, p)) < 24), "?")
        return "".join(near(im.getpixel((cx + x, cy + y))) for x, y in ((-60, -60), (60, -60), (-60, 60), (60, 60)))

    def assert_corners(self, want: str):
        until(lambda: self.corners() == want, 3)
        self.assertEqual(self.corners(), want)

    def clipboard(self):
        types = subprocess.run(["wl-paste", "-l"], env=self.d.env, capture_output=True, text=True).stdout.split()
        png = subprocess.run(["wl-paste", "-t", "image/png"], env=self.d.env, capture_output=True).stdout
        return types, self.Image.open(io.BytesIO(png)).convert("RGB") if png else None

    def test_formats(self):
        self.save("a.png")
        for ext, kw in (("jpg", {"quality": 95}), ("webp", {"lossless": True}), ("bmp", {}), ("tiff", {}), ("gif", {}), ("avif", {"quality": 95})):
            with self.subTest(ext):
                try:
                    p = self.save(f"formate.{ext}", **kw)
                except (KeyError, OSError):
                    continue            # this Pillow cannot write it
                self.open(p)
                self.assert_corners("RGBY")
                self.assertEqual(self.d.title, "Preview")
        rects = "".join(f'<rect x="{x}" y="{y}" width="200" height="150" fill="rgb{c}"/>'
                        for x, y, c in ((0, 0, RED), (200, 0, GREEN), (0, 150, BLUE), (200, 150, YELLOW)))
        self.open(self.file("v.svg", f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300">{rects}</svg>'.encode()))
        self.assert_corners("RGBY")

    def test_exif_orientation(self):
        ex = self.Image.Exif()
        ex[0x0112] = 6      # the camera was held upright: show it turned clockwise
        self.open(self.save("hoch.jpg", exif=ex, quality=95))
        self.assert_corners("BRYG")

    def test_rotate_mirror_and_copy_agree(self):
        self.open(self.save("dreh.png"))
        self.assert_corners("RGBY")
        self.d.key("r")
        self.assert_corners("BRYG")
        self.d.key("m")
        self.assert_corners("RBGY")
        self.d.key("r")                 # clockwise on screen, also when mirrored
        self.assert_corners("GRYB")
        self.d.key("shift+r", "shift+r")
        self.assert_corners("BYRG")
        if missing(["wl-paste"]):
            return
        self.d.key("ctrl+c")
        self.assertTrue(until(lambda: self.clipboard()[1], 3))
        types, im = self.clipboard()
        self.assertEqual(im.size, (400, 300))
        near = [min((RED, GREEN, BLUE, YELLOW), key=lambda c: sum(abs(a - b) for a, b in zip(c, im.getpixel(p))))
                for p in ((50, 50), (350, 50), (50, 250), (350, 250))]
        self.assertEqual(near, [BLUE, YELLOW, RED, GREEN])
        self.assertNotIn("text/uri-list", types)        # the file on disk looks different

    def test_copy_of_an_untouched_picture_offers_the_file_too(self):
        if missing(["wl-paste"]):
            self.skipTest("wl-paste is missing")
        self.open(self.save("kopie.png"))
        self.d.key("ctrl+c")
        self.assertTrue(until(lambda: "text/uri-list" in self.clipboard()[0], 3))
        self.assertEqual(self.clipboard()[1].tobytes(), self.quads.tobytes())

    def test_arrows_walk_the_folder_in_natural_order(self):
        for n, c in (("2.png", GREEN), ("10.png", BLUE), ("1.png", RED)):
            self.save(f"ordner/{n}", self.Image.new("RGB", (400, 300), c))
        (self.d.files / "ordner/notiz.txt").write_text("kein Bild")
        self.open(self.d.files / "ordner/1.png")
        self.assert_corners("RRRR")
        for key, want in (("Right", "GGGG"), ("Right", "BBBB"), ("Right", "BBBB"), ("Left", "GGGG")):
            self.d.key(key)
            self.assert_corners(want)
        self.open(self.d.files / "ordner")
        self.assert_corners("RRRR")
        self.open(self.d.files / "ordner/10.png", self.d.files / "ordner/2.png")
        self.assert_corners("BBBB")
        self.d.key("Right")
        self.assert_corners("GGGG")

    def test_zoom_and_pan(self):
        big = self.quads.resize((2400, 1800), self.Image.Resampling.NEAREST)
        self.open(self.save("gross.png", big))
        self.assert_corners("RGBY")
        self.d.key("1")                 # 100 %: the middle stays the middle
        self.assert_corners("RGBY")
        time.sleep(0.5)
        self.d.move(300, 300)
        self.d.send("down l")
        for i in range(1, 11):
            self.d.move(300 + 20 * i, 300 + 20 * i)
        time.sleep(0.2)
        self.d.send("up l")
        self.assert_corners("RRRR")
        self.d.key("0")
        self.assert_corners("RGBY")

    def test_trash_and_undo_with_the_theme_and_info_panel_open(self):
        p = self.save("weg/a.png")
        self.open(p)
        self.d.key("i")
        self.d.theme(False)
        time.sleep(0.6)
        self.assertGreater(sum(self.d.shot().getpixel((300, 20))), 600, "the window follows the light theme")
        self.d.theme(True)
        self.d.key("i", "Delete")
        self.assertTrue(until(lambda: not p.exists(), 3))
        trash = self.d.home / ".local/share/Trash"
        self.assertTrue((trash / "files/a.png").exists() and (trash / "info/a.png.trashinfo").exists())
        time.sleep(0.5)
        r = self.d.window()["rect"]
        for x in range(r["width"] // 2 + 20, r["width"] // 2 + 140, 20):     # the Undo button of the message
            self.d.click(x, r["height"] - 94)
            if p.exists():
                break
        self.assertTrue(until(p.exists, 2))
        self.assertFalse((trash / "info/a.png.trashinfo").exists())

    def test_broken_missing_and_empty_input(self):
        (self.d.files / "leer").mkdir()
        for args in ((self.file("kaputt.png", b"\x89PNG\r\n\x1a\nmuell"),), ("/gibt/es/nicht.png",), (self.d.files / "leer",), ()):
            with self.subTest(args):
                self.open(*args)
                self.d.key("Right", "r", "m", "1", "ctrl+c", "i", "space", "Delete")
                self.assertTrue(self.d.alive())
                self.d.key("q")
                self.assertTrue(self.d.ended())

    def test_escape_closes_at_once_also_with_the_panel_open(self):
        self.open(self.save("esc.png"))
        self.d.key("i", "Escape")
        self.assertTrue(self.d.ended())


class CommandLineAndStrings(unittest.TestCase):
    @unittest.skipIf(missing(BUILD_TOOLS), "no build tools")
    def test_help_needs_no_display_and_the_build_has_no_warnings(self):
        b = binaries()
        for app in ("mac-preview", "mac-text"):
            r = subprocess.run([str(b / app), "--help"], env={"PATH": "/usr/bin"}, capture_output=True, text=True, timeout=20)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            self.assertTrue(r.stdout.startswith(f"usage: {app}"))
        self.assertNotIn("warning:", (b / "build.log").read_text())

    def test_every_string_has_a_german_translation(self):
        src = {p: p.read_text("utf-8") for p in APPS.rglob("*.cpp")}
        table = re.search(r"&german\(\) \{(.*?)\n\}", src[APPS / "common/ui.cpp"], re.S).group(1)
        shared = (ROOT / "shared/lang/de.js").read_text("utf-8")
        keys = {k for t in src.values() for k in re.findall(r'i18n\("((?:[^"\\]|\\.)*)"', t)}
        self.assertGreater(len(keys), 40)
        self.assertEqual([k for k in sorted(keys) if f'"{k}"' not in table and f'"{k}":' not in shared], [])
        self.assertEqual([k for k in keys if re.search("[äöüß]", k)], [])


if __name__ == "__main__":
    unittest.main()
