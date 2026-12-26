"""mac-preview and mac-text from the outside: the real programs in a private headless sway, keys and pointer in,
files, pixels, clipboard and window titles out."""
import io
import os
import random
import re
import subprocess
import time
import unittest
from pathlib import Path

from mac_apps import BUILD_TOOLS, DESK_TOOLS, ROOT, Desk, binaries, missing, until
from strict_timing import STRICT_TIMING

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

    def click_message(self, bottom: int, done):
        """Presses the button in the message above the lower window edge."""
        r = self.d.window()["rect"]
        for x in range(r["width"] // 2 + 20, r["width"] // 2 + 180, 20):
            self.d.click(x, r["height"] - bottom)
            if until(done, 0.15):
                return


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

    def test_a_file_that_appeared_meanwhile_is_not_overwritten(self):
        for name, before in (("nie-da.txt", None), ("geloescht.txt", b"alt\n")):
            with self.subTest(name):
                p = self.d.files / name
                if before is not None:
                    p.write_bytes(before)
                self.open(p)
                self.d.type("meins")
                if before is not None:
                    p.unlink()
                    time.sleep(0.6)
                p.write_bytes(b"fremd\n")
                time.sleep(0.6)
                self.d.key("ctrl+s")
                time.sleep(0.6)
                self.assertEqual(p.read_bytes(), b"fremd\n")
                self.d.key("Return")            # Overwrite
                until(lambda: p.read_bytes() != b"fremd\n", 3)
                self.assertTrue(p.read_bytes().startswith(b"meins"))

    def test_reload_of_a_deleted_file_keeps_the_text(self):
        p = self.file("weg.txt", b"alt\n")
        self.open(p)
        self.d.type("meins ")
        p.write_bytes(b"fremd\n")
        time.sleep(0.6)
        p.unlink()
        time.sleep(0.3)
        self.click_message(46 + 18, lambda: False)      # Reload
        self.assert_title("• weg.txt — MacText")
        self.assert_saved_new(p, b"meins alt\n")

    def test_reload_is_offered_only_for_the_visible_tab(self):
        a, b = self.file("eins.txt", b"alt\n"), self.file("zwei.txt", b"b\n")
        self.open(a, b)
        self.d.type("B")
        self.d.key("ctrl+shift+Tab")
        self.d.type("A")
        self.d.key("ctrl+Tab")
        a.write_bytes(b"fremd\n")
        time.sleep(0.6)
        self.click_message(46 + 18, lambda: False)      # nothing there: eins.txt is hidden
        self.assert_title("• zwei.txt — MacText")
        self.d.key("ctrl+shift+Tab")
        self.assert_title("• eins.txt — MacText")
        self.d.key("ctrl+Tab")                          # the offer goes away with its tab
        time.sleep(0.3)
        self.click_message(46 + 18, lambda: False)
        self.d.key("ctrl+shift+Tab")
        self.assert_title("• eins.txt — MacText")
        time.sleep(0.4)
        self.click_message(46 + 18, lambda: self.d.title == "eins.txt — MacText")
        self.assert_title("eins.txt — MacText")

    def test_reload_can_be_undone(self):
        p = self.file("zurueck.txt", b"alt\n")
        self.open(p)
        self.d.type("meins ")
        p.write_bytes(b"fremd\n")
        time.sleep(0.6)
        self.click_message(46 + 18, lambda: self.d.title == "zurueck.txt — MacText")
        self.assert_title("zurueck.txt — MacText")
        self.d.key("ctrl+z")
        self.assert_title("• zurueck.txt — MacText")
        self.assert_saved(p, b"meins alt\n")

    def test_reload_never_traps_edits_in_a_read_only_tab(self):
        p = self.file("wuchs.log", b"alt\n")
        self.open(p)
        self.d.type("meins ")
        p.write_bytes(b"0123456789abcde\n" * ((21 << 20) // 16))
        time.sleep(0.6)
        self.click_message(46 + 18, lambda: False)
        self.assert_title("• wuchs.log — MacText")
        p.write_bytes(b"fremd\n")
        time.sleep(0.6)
        self.d.key("ctrl+s")
        time.sleep(0.6)
        self.d.key("Return")                            # Overwrite
        until(lambda: p.read_bytes() == b"meins alt\n", 3)
        self.assertEqual(p.read_bytes(), b"meins alt\n")

    def assert_saved_new(self, path: Path, data: bytes):
        self.d.key("ctrl+s")
        self.assertTrue(until(path.exists, 3))
        self.assertEqual(path.read_bytes(), data)

    def test_dont_save_counts_only_for_the_close_it_was_said_in(self):
        p = self.file("a.txt", b"alt\n")
        close = lambda: (self.d.msg('[title=".*"] kill'), time.sleep(0.6))
        self.open(p)
        self.d.type("x")
        self.d.key("ctrl+n")
        self.d.type("y")
        self.d.key("ctrl+o")
        self.assertTrue(until(self.d.dialog, 3))
        close()
        self.d.key("Tab", "Tab", "Return")      # a.txt: Don't Save
        time.sleep(0.6)
        self.d.key("Return")                    # Untitled: Save, but a file dialog is open already
        time.sleep(0.4)
        self.d.pick()
        self.assert_title("• Untitled — MacText")
        self.d.key("ctrl+s")
        self.d.pick(self.d.files / "b.txt")
        self.assertEqual((self.d.files / "b.txt").read_bytes(), b"y")
        close()
        self.assertTrue(self.d.alive(), "a.txt still has unsaved changes")
        self.assert_title("• a.txt — MacText")

    def test_text_typed_after_dont_save_is_asked_about_again(self):
        close = lambda: (self.d.msg('[title=".*"] kill'), time.sleep(0.6))
        with self.subTest("typed while the file dialog is open"):
            p = self.file("s1.txt", b"a\n")
            self.open(p)
            self.d.type("x")
            self.d.key("ctrl+n")
            self.d.type("y")
            close()
            self.d.key("Tab", "Tab", "Return")      # s1.txt: Don't Save
            time.sleep(0.6)
            self.d.key("Return")                    # Untitled: Save
            self.assertTrue(until(self.d.dialog, 3))
            self.d.key("ctrl+shift+Tab")
            self.d.type("neu")
            self.d.pick(self.d.files / "s1b.txt")
            time.sleep(0.6)
            self.assertTrue(self.d.alive())
            self.assert_title("• s1.txt — MacText")
        with self.subTest("the next file cannot be saved"):
            p, big = self.file("s2.txt", b"a\n"), self.file("big.log", b"0123456789abcde\n" * ((21 << 20) // 16))
            self.open(p, big)
            self.d.key("ctrl+shift+Tab")
            self.d.type("x")
            big.unlink()
            time.sleep(0.6)
            close()
            self.d.key("Tab", "Tab", "Return")      # s2.txt: Don't Save
            time.sleep(0.6)
            self.d.key("Return")                    # big.log: Save is refused
            time.sleep(0.6)
            self.assert_title("• big.log — MacText")
            close()
            self.assert_title("• s2.txt — MacText")

    def test_large_files_show_their_start_and_are_never_written(self):
        line = b"0123456789abcde\n"
        p = self.file("gross.log", line * ((21 << 20) // len(line)))
        before = p.stat()
        self.open(p)
        self.assert_title("gross.log — MacText")
        self.d.type("X")
        self.d.key("ctrl+s", "ctrl+shift+s")
        time.sleep(0.5)
        self.assertFalse(self.d.dialog())
        after = p.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns, after.st_ino), (before.st_size, before.st_mtime_ns, before.st_ino))
        self.d.key("ctrl+a", "ctrl+c")
        paste = lambda: subprocess.run(["wl-paste", "-n"], env=self.d.env, capture_output=True).stdout
        until(paste, 10)
        self.assertEqual(paste(), line * ((256 << 10) // len(line)))

    def test_binary_with_nul_after_the_first_8_kib_is_refused(self):
        p = self.file("spaet.bin", b"a" * 9000 + b"\0\x01\x02")
        self.open(p)
        self.assert_title("Untitled — MacText")
        self.assertEqual(p.read_bytes(), b"a" * 9000 + b"\0\x01\x02")

    def test_large_utf8_preview_does_not_split_a_character(self):
        p = self.file("lang-utf8.log", "€".encode() * (7 << 20))
        self.open(p)
        self.d.key("ctrl+a", "ctrl+c")
        time.sleep(0.5)
        out = subprocess.run(["wl-paste", "-n"], env=self.d.env, capture_output=True).stdout
        self.assertEqual(out, ("€" * ((256 << 10) // 3)).encode())

    def test_large_utf16_preview_stays_utf16_and_whole(self):
        line = ("a" * 1023 + "\n").encode("utf-16-le")
        p = self.file("lang-utf16.log", b"\xff\xfe" + line * ((21 << 20) // len(line)))
        self.open(p)
        self.d.key("ctrl+a", "ctrl+c")
        self.assertTrue(until(lambda: subprocess.run(["wl-paste", "-n"], env=self.d.env, capture_output=True).stdout, 3))
        out = subprocess.run(["wl-paste", "-n"], env=self.d.env, capture_output=True).stdout
        self.assertTrue(out.startswith(b"a" * 1023 + b"\n"), "UTF-16 text was decoded as Latin-1")
        self.assertNotIn(b"\0", out[:1000])

    def test_cr_only_line_ends_survive_an_edit(self):
        p = self.file("mac.txt", b"eins\rzwei\r")
        self.open(p)
        self.d.type("X")
        self.assert_saved(p, b"Xeins\rzwei\r")

    def test_mixed_lf_and_cr_progress_output_keeps_lf(self):
        lines = b"".join(b"line %d\n" % i for i in range(103))
        progress = b"".join(b"\rprogress %d" % i for i in range(150))
        p = self.file("misch.log", lines + progress)
        self.open(p)
        self.d.type("X")
        self.assert_saved(p, b"X" + lines + b"".join(b"\nprogress %d" % i for i in range(150)))

    def test_too_large_and_special_files_are_refused(self):
        huge = self.file("riesig.log", b"")
        os.truncate(huge, (200 << 20) + 1)
        fifo = self.d.files / "rohr"
        os.mkfifo(fifo)
        for p in (huge, fifo, self.d.files):
            with self.subTest(p):
                self.open(p)
                self.assert_title("Untitled — MacText")
        self.assertEqual(huge.stat().st_size, (200 << 20) + 1)

    def test_a_failed_save_keeps_the_text_and_leaves_nothing_behind(self):
        d = self.d.files / "zu"
        d.mkdir()
        p = d / "a.txt"
        p.write_bytes(b"alt\n")
        self.open(p)
        self.d.type("neu ")
        d.chmod(0o555)
        try:
            self.d.key("ctrl+s")
            time.sleep(0.6)
            self.assert_title("• a.txt — MacText")
            self.assertEqual(([f.name for f in d.iterdir()], p.read_bytes()), (["a.txt"], b"alt\n"))
        finally:
            d.chmod(0o755)
        self.d.key("Return")
        time.sleep(0.4)
        self.assert_saved(p, b"neu alt\n")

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
            return next((y for y in range(300) if max(im.getpixel((x, y)) for x in range(60, 130)) > 150), 0)
        before = row()
        self.d.key("ctrl+f")
        time.sleep(0.5)
        self.assertGreaterEqual(row(), before + 48)
        self.d.key("Escape")
        time.sleep(0.5)
        self.assertEqual(row(), before)

    def flat(self, im, box) -> bool:
        """One colour only (blending may round by a step)."""
        return all(b - a <= 6 for a, b in im.crop(box).getextrema())

    def test_one_file_shows_text_and_a_quiet_status_line_only(self):
        for dark in (True, False):
            with self.subTest(dark=dark):
                self.d.theme(dark)
                self.addCleanup(self.d.theme, True)
                self.open(self.file("ruhig.txt", b"eins\n"))
                self.d.resize(800, 500)
                time.sleep(0.5)
                im = self.d.shot()
                w, h = im.size
                self.assertTrue(self.flat(im, (0, 0, w, 11)), "something is drawn above the text")
                self.assertTrue(self.flat(im, (0, 0, 4, h)) and self.flat(im, (w - 4, 0, w, h)) and self.flat(im, (0, h - 3, w, h)),
                                "a frame of its own")
                self.assertTrue(self.flat(im, (120, 40, w, h - 32)), "something is drawn next to the text")
                self.assertFalse(self.flat(im, (8, h - 26, 80, h - 4)), "the status line names the file")
                self.d.key("alt+s")
                self.assertTrue(until(lambda: self.flat(self.d.shot(), (0, h - 28, w, h)), 2), "Alt+S hides the status line")
                self.d.stop()
                self.open(self.d.files / "ruhig.txt")
                self.d.resize(800, 500)
                time.sleep(0.4)
                self.assertTrue(self.flat(self.d.shot(), (0, h - 28, w, h)), "it stays hidden the next time")
                self.d.key("alt+s")
                self.assertTrue(until(lambda: not self.flat(self.d.shot(), (0, h - 28, w, h)), 2))

    def test_a_dot_marks_unsaved_changes_when_nothing_else_does(self):
        for dark in (True, False):
            with self.subTest(dark=dark):
                self.d.theme(dark)
                self.addCleanup(self.d.theme, True)
                p = self.file("punkt.txt", b"eins\n")
                self.open(p)
                self.d.resize(800, 500)
                self.d.move(400, 300)
                corner = lambda: not self.flat(self.d.shot(), (783, 0, 800, 16))
                self.d.type("x")
                time.sleep(0.4)
                self.assertFalse(corner(), "the status line has its own mark")
                self.d.key("alt+s")
                self.assertTrue(until(corner, 2), "nothing shows the unsaved change")
                im = self.d.shot()
                self.assertTrue(self.flat(im, (120, 34, 800, 500)) and self.flat(im, (120, 0, 783, 11)), "more than a dot")
                self.d.key("ctrl+z")
                self.assertTrue(until(lambda: not corner(), 2), "undone")
                self.d.type("x")
                self.assertTrue(until(corner, 2))
                self.d.key("ctrl+s")
                self.assertTrue(until(lambda: not corner(), 2), "saved")
                self.d.key("alt+s")
                time.sleep(0.2)

    def test_find_works_in_a_narrow_window(self):
        self.open(self.file("schmal.txt", b"anton berta anton\n"))
        self.d.resize(260, 400)
        self.assertEqual(self.d.window()["rect"]["width"], 260)
        self.d.key("ctrl+f")
        time.sleep(0.5)
        # the field takes the first row up to the three buttons: typed text is visible in it
        field = lambda: self.d.shot().crop((30, 20, 130, 44)).convert("L")
        empty = field()
        self.d.type("berta anton")
        time.sleep(0.4)
        dark = lambda im: sum(im.histogram()[150:])
        self.assertGreater(dark(field()), dark(empty) + 40, "the search text cannot be read")
        self.d.key("ctrl+h")
        self.d.type("Z")
        self.d.key("ctrl+Return")
        self.assert_saved(self.d.files / "schmal.txt", b"anton Z\n")

    def test_marks_in_one_very_long_line_do_not_block_typing(self):
        p = self.file("lang.json", b'{"key":"wert, eeee"},' * 25_000)
        self.open(p)
        self.d.key("ctrl+f")
        self.d.type("e")
        time.sleep(1.5)
        self.d.key("Escape")
        ticks = lambda: sum(map(int, Path(f"/proc/{self.d.proc.pid}/stat").read_text().rsplit(")", 1)[1].split()[11:13]))
        before = ticks()
        for c in "abcd":
            self.d.type(c)
        self.assert_title("• lang.json — MacText")
        self.d.shot()
        if STRICT_TIMING:
            self.assertLess((ticks() - before) / os.sysconf("SC_CLK_TCK"), 2)

    def test_tabs_show_from_the_second_file_on(self):
        a, b = self.file("eins.txt", b"1\n"), self.file("zwei.txt", b"2\n")
        self.open(a)
        self.d.resize(800, 500)
        self.d.move(400, 300)
        strip = lambda: not self.flat(self.d.shot(), (0, 0, 800, 11))       # the tint of the open tab
        time.sleep(0.5)
        self.assertFalse(strip())
        self.d.key("ctrl+t")
        self.assertTrue(until(strip, 2))
        self.d.key("ctrl+w")
        self.assertTrue(until(lambda: not strip(), 2))
        self.d.key("ctrl+o")
        self.d.pick(b)
        self.assertTrue(until(strip, 2))
        self.d.click(100, 16)               # the first tab
        self.assertTrue(until(lambda: self.d.title == "eins.txt — MacText", 2))
        self.d.click(100, 16, "m")          # the middle button closes it
        self.assertTrue(until(lambda: self.d.title == "zwei.txt — MacText", 2))
        self.assertTrue(until(lambda: not strip(), 2))
        self.assertTrue(self.d.alive())

    def test_find_marks_in_a_large_file_stay_responsive(self):
        p = self.file("gross.py", b"".join(b"def funktion_%d(x):  # Kommentar\n    return x + %d\n" % (i, i) for i in range(100_000)))
        t = time.monotonic()
        self.open(p)
        self.d.key("ctrl+End")
        self.d.type("x")
        self.assert_title("• gross.py — MacText")
        if STRICT_TIMING:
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
        cx, cy = im.width // 2, im.height // 2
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

    def test_navigation_skips_files_deleted_after_opening(self):
        folder = self.d.files / "weg"
        folder.mkdir()
        for n, c in (("1.png", RED), ("2.png", GREEN), ("3.png", BLUE)):
            self.save(f"weg/{n}", self.Image.new("RGB", (400, 300), c))
        self.open(folder / "1.png")
        self.assert_corners("RRRR")
        (folder / "2.png").unlink()
        self.d.key("Right")
        self.assert_corners("BBBB")
        self.d.key("Left")
        self.assert_corners("RRRR")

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
        self.d.key("ctrl+c")
        self.assertTrue(until(lambda: self.clipboard()[1], 3))
        types, im = self.clipboard()
        self.assertEqual(im.size, (400, 300))
        near = [min((RED, GREEN, BLUE, YELLOW), key=lambda c: sum(abs(a - b) for a, b in zip(c, im.getpixel(p))))
                for p in ((50, 50), (350, 50), (50, 250), (350, 250))]
        self.assertEqual(near, [BLUE, YELLOW, RED, GREEN])
        self.assertNotIn("text/uri-list", types)        # the file on disk looks different

    def test_copy_of_an_untouched_picture_offers_the_file_too(self):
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

    def test_the_picture_fills_the_window_and_controls_come_on_demand(self):
        self.open(self.save("voll.png", self.Image.new("RGB", (800, 600), RED)))
        self.d.resize(800, 600)
        everywhere = lambda im: all(b - a <= 2 for a, b in im.getextrema())
        self.assertTrue(until(lambda: everywhere(self.d.shot()), 6), "at rest only the picture is visible, up to the edges")
        self.d.move(300, 300)
        self.d.move(330, 310)
        time.sleep(0.5)
        im = self.d.shot()
        self.assertFalse(everywhere(im.crop((300, 0, 500, 60))), "the name label")
        self.assertFalse(everywhere(im.crop((200, 520, 600, 590))), "the controls")
        self.assertTrue(everywhere(im.crop((0, 60, 800, 510))), "nothing over the middle")
        self.assertTrue(until(lambda: everywhere(self.d.shot()), 6), "gone again without the pointer moving")

    def test_a_small_picture_keeps_its_size_until_the_user_zooms(self):
        from PIL import ImageChops
        for scale in (1, 2):
            with self.subTest(scale=scale):
                if scale == 2:          # HiDPI: one picture pixel is one device pixel
                    d = Desk(size=(1600, 1200), scale=2)
                    self.addCleanup(d.close)
                else:
                    d = self.d
                p = d.files / "klein.png"
                self.Image.new("RGB", (64, 48), RED).save(p)
                d.start("mac-preview", p)
                d.move(5, 300)

                def box():
                    im = d.shot()
                    return im.size, ImageChops.subtract(im.getchannel("R"), im.getchannel("G")).point(lambda v: 255 * (v > 90)).getbbox()     # red only
                until(lambda: box()[1], 3)
                (w, h), b = box()
                self.assertEqual((b[2] - b[0], b[3] - b[1]), (64, 48))
                self.assertLessEqual(max(abs(b[0] + b[2] - w), abs(b[1] + b[3] - h)), 2, "not in the middle")
                d.key(*["plus"] * 7)      # 1.25 ** 7 = 477 %
                time.sleep(0.8)
                b = box()[1]
                self.assertAlmostEqual(b[2] - b[0], 64 * 1.25 ** 7, delta=4)
                d.key("0")
                time.sleep(0.8)
                b = box()[1]
                self.assertEqual((b[2] - b[0], b[3] - b[1]), (64, 48))
                if scale == 2:
                    d.stop()

    def test_the_bar_fits_into_a_narrow_window(self):
        im = self.Image.new("RGB", (2100, 1200), (200, 200, 200))        # fills every one of these windows
        self.save("eng/a.png", im)
        self.save("eng/b.gif", im, save_all=True, append_images=[self.Image.new("RGB", (2100, 1200), (198, 198, 198))], duration=5000, loop=0)
        for name in ("a.png", "b.gif"):
            for width in (240, 300, 340, 450, 700):
                with self.subTest(name=name, width=width):
                    if width == 240:
                        self.open(self.d.files / "eng" / name)
                    self.d.resize(width, 400)
                    self.assertEqual(self.d.window()["rect"]["width"], width)
                    self.d.key("1")
                    row = lambda: self.d.shot().crop((0, 355, width, 356)).convert("L").tobytes()
                    self.d.move(width // 2, 150)
                    self.d.move(width // 2 + 9, 160)
                    time.sleep(0.5)
                    shown = row()
                    self.assertTrue(until(lambda: max(row()) - min(row()) < 8, 5), "the bar stays")
                    inside = [x for x in range(width) if shown[x] < 120]       # the panel, not its shadow
                    self.assertTrue(inside, "no bar")
                    left, right = inside[0], width - 1 - inside[-1]
                    self.assertGreaterEqual(min(left, right), 11, "cut off")
                    self.assertLessEqual(abs(left - right), 2)

    def test_space_presses_the_button_with_the_focus(self):
        self.open(self.save("fokus/1.png", self.Image.new("RGB", (400, 300), RED)))
        self.save("fokus/2.png", self.Image.new("RGB", (400, 300), GREEN))
        self.open(self.d.files / "fokus/1.png")
        self.assert_corners("RRRR")
        self.d.move(200, 200)
        self.d.move(210, 200)
        time.sleep(0.4)
        self.d.key("Tab", "space")
        self.assert_corners("GGGG")

    def test_the_empty_window_offers_to_open_a_picture(self):
        p = self.save("wahl.png")
        self.open()
        r = self.d.window()["rect"]
        for y in range(40, 110, 10):
            self.d.click(r["width"] // 2, r["height"] // 2 + y)
            if until(self.d.dialog, 0.3):
                break
        self.d.pick(p)
        self.assert_corners("RGBY")

    def test_trash_and_undo_with_the_theme_and_info_panel_open(self):
        p = self.save("weg/a.png")
        self.open(p)
        self.d.key("i")
        self.d.theme(False)
        time.sleep(0.6)
        self.d.resize(700, 700)         # wider than the picture: canvas above it
        time.sleep(0.4)
        self.assertGreater(sum(self.d.shot().getpixel((60, 20))), 600, "the window follows the light theme")
        self.d.theme(True)
        self.d.key("i", "Delete")
        self.assertTrue(until(lambda: not p.exists(), 3))
        trash = self.d.home / ".local/share/Trash"
        self.assertTrue((trash / "files/a.png").exists() and (trash / "info/a.png.trashinfo").exists())
        time.sleep(0.5)
        self.click_message(94, p.exists)
        self.assertTrue(until(p.exists, 2))
        self.assertFalse((trash / "info/a.png.trashinfo").exists())
        time.sleep(0.3)
        self.d.key("Delete")
        self.assertTrue(until(lambda: not p.exists(), 3))
        p.write_bytes(b"ein anderes Bild")
        time.sleep(0.5)
        self.click_message(94, lambda: False)
        self.assertEqual(p.read_bytes(), b"ein anderes Bild")
        self.assertTrue((trash / "files/a.png").exists())

    def test_holding_delete_trashes_one_picture(self):
        for i in range(8):
            self.save(f"halten/{i}.png")
        self.open(self.d.files / "halten")
        self.d.send("hold 1200 Delete")
        time.sleep(0.3)
        self.assertEqual(len(list((self.d.files / "halten").iterdir())), 7)

    def test_nothing_of_the_old_picture_is_left_in_an_empty_folder(self):
        (self.d.files / "nichts").mkdir()
        self.open(self.save("film.gif", save_all=True, append_images=[self.quads.rotate(180)], duration=80, loop=0))
        self.d.key("ctrl+o")
        self.d.pick(self.d.files / "nichts")
        self.assertEqual(self.corners(), "????")
        subprocess.run(["wl-copy", "vorher"], env=self.d.env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.d.key("ctrl+c")
        time.sleep(0.5)
        self.assertNotIn("image/png", self.clipboard()[0])

    def test_info_panel_shows_exif_and_survives_broken_exif(self):
        ex = self.Image.Exif()
        ex[0x010F], ex[0x0110] = "Kamerawerk", "K 1"
        ex[0x8769] = {0xA434: "35mm F2", 0x920A: 35.0, 0x829D: 2.0, 0x829A: 0.004, 0x8827: 200, 0x9003: "2026:12:24 18:00:00"}
        ex[0x8825] = {1: "N", 2: (52.0, 30.0, 0.0), 3: "E", 4: (13.0, 24.0, 0.0)}

        def panel_top(p: Path) -> int:
            from PIL import ImageChops
            self.open(p)
            self.d.resize(700, 600)
            time.sleep(0.4)
            before = self.d.shot()
            self.d.key("i")
            time.sleep(0.9)
            im = self.d.shot()
            area = (im.width - 300, 60, im.width - 40, im.height - 80)
            return ImageChops.difference(before.crop(area), im.crop(area)).getbbox()[1]
        plain, full = self.save("exif/ohne.jpg", quality=95), self.save("exif/mit.jpg", exif=ex, quality=95)
        self.assertAlmostEqual(panel_top(plain) - panel_top(full), 4 * 24, delta=3)     # camera, lens, exposure, place
        raw = full.read_bytes()
        at = raw.index(b"Exif\0\0") + 6
        end = at + len(ex.tobytes()) - 6
        rng = random.Random(1190)
        for i in range(30):
            bad = bytearray(raw)
            for _ in range(1 + i % 6):
                bad[rng.randrange(at + 4, end)] = rng.choice((0, 1, 0x7F, 0x80, 0xFF))
            self.file(f"exif/x{i}.jpg", bytes(bad))
        self.open(self.d.files / "exif")
        self.d.key("i")
        for _ in range(32):
            self.d.key("Right")
            time.sleep(0.05)
        self.assertTrue(self.d.alive())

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
