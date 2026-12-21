import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HELPER = Path(__file__).resolve().parent.parent / "MacText" / "file-io.py"


def run_helper(args, stdin=""):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.run(
        [sys.executable, "-B", str(HELPER), *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
    )
    return json.loads(proc.stdout)


class MacTextIoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_save_creates_file_and_no_temp_leftovers(self):
        target = self.dir / "note.txt"
        res = run_helper(["write", str(target)], json.dumps({"content": "hello\nworld\n", "encoding": "UTF-8", "eol": "LF"}))
        self.assertTrue(res["ok"])
        self.assertEqual(target.read_text("utf-8"), "hello\nworld\n")
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["note.txt"])
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)

    def test_atomic_save_replaces_existing_and_preserves_mode(self):
        target = self.dir / "script.sh"
        target.write_text("old\n", "utf-8")
        os.chmod(target, 0o750)
        res = run_helper(["write", str(target)], json.dumps({"content": "new\n", "encoding": "UTF-8", "eol": "LF"}))
        self.assertTrue(res["ok"])
        self.assertEqual(target.read_text("utf-8"), "new\n")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o750)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["script.sh"])

    def test_write_uses_same_directory_temp_and_fsyncs(self):
        src = HELPER.read_text("utf-8")
        self.assertIn("tempfile.mkstemp", src)
        self.assertIn("os.replace", src)
        self.assertIn("os.fsync", src)
        self.assertIn("dir=directory", src)

    def test_read_utf8_and_latin1(self):
        utf8 = self.dir / "u.txt"
        utf8.write_text("Grüße\nzwei\n", "utf-8")
        res = run_helper(["read", str(utf8)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["encoding"], "UTF-8")
        self.assertEqual(res["eol"], "LF")
        self.assertEqual(res["content"], "Grüße\nzwei\n")
        self.assertEqual(res["mode"], "edit")

        latin = self.dir / "l.txt"
        latin.write_bytes("café\r\n".encode("latin-1"))
        res = run_helper(["read", str(latin)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["encoding"], "Latin-1")
        self.assertEqual(res["eol"], "CRLF")
        self.assertEqual(res["content"], "café\r\n")

        saved = run_helper(["write", str(latin)], json.dumps({"content": "café\n", "encoding": "Latin-1", "eol": "CRLF"}))
        self.assertTrue(saved["ok"])
        self.assertEqual(latin.read_bytes(), "café\r\n".encode("latin-1"))

    def test_read_utf16_bom(self):
        target = self.dir / "w.txt"
        target.write_bytes(b"\xff\xfe" + "hi\n".encode("utf-16-le"))
        res = run_helper(["read", str(target)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["encoding"], "UTF-16LE")
        self.assertEqual(res["content"], "hi\n")

    def test_binary_detection(self):
        target = self.dir / "blob.bin"
        target.write_bytes(b"abc\x00def")
        res = run_helper(["read", str(target)])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "binary")

    def test_large_file_readonly_guard(self):
        target = self.dir / "large.txt"
        with open(target, "wb") as fh:
            fh.write(b"a\n" * (10 * 1024 * 1024 + 1))
        res = run_helper(["read", str(target)])
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "readonly")
        self.assertEqual(res["reason"], "large")
        self.assertTrue(res["truncated"])
        self.assertEqual(res["size"], 20 * 1024 * 1024 + 2)

    def test_reject_over_200_mib(self):
        target = self.dir / "huge.txt"
        with open(target, "wb") as fh:
            fh.truncate(200 * 1024 * 1024 + 1)
        res = run_helper(["read", str(target)])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "too-large")

    def test_readonly_permissions(self):
        target = self.dir / "ro.txt"
        target.write_text("locked\n", "utf-8")
        os.chmod(target, 0o444)
        try:
            res = run_helper(["read", str(target)])
            self.assertTrue(res["ok"])
            self.assertEqual(res["mode"], "readonly")
            self.assertEqual(res["reason"], "permissions")
        finally:
            os.chmod(target, 0o644)

    def test_symlink_write_is_refused(self):
        real = self.dir / "real.txt"
        real.write_text("keep\n", "utf-8")
        link = self.dir / "link.txt"
        link.symlink_to(real)
        res = run_helper(["write", str(link)], json.dumps({"content": "hacked\n", "encoding": "UTF-8", "eol": "LF"}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "symlink")
        self.assertEqual(real.read_text("utf-8"), "keep\n")
        self.assertTrue(link.is_symlink())

    def test_non_regular_target_is_refused(self):
        fifo = self.dir / "pipe"
        os.mkfifo(fifo)
        res = run_helper(["read", str(fifo)])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "not-regular")
        res = run_helper(["write", str(fifo)], json.dumps({"content": "x", "encoding": "UTF-8", "eol": "LF"}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "not-regular")

    def test_stat_reports_change(self):
        target = self.dir / "s.txt"
        target.write_text("a", "utf-8")
        first = run_helper(["stat", str(target)])
        self.assertTrue(first["ok"] and first["exists"] and first["regular"])
        target.write_text("abcd", "utf-8")
        second = run_helper(["stat", str(target)])
        self.assertNotEqual(first["mtime_ns"], second["mtime_ns"])
        self.assertEqual(second["size"], 4)
        missing = run_helper(["stat", str(self.dir / "nope.txt")])
        self.assertTrue(missing["ok"])
        self.assertFalse(missing["exists"])

    def test_invalid_requests(self):
        res = run_helper(["write", str(self.dir / "x.txt")], "not json")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "bad-request")
        res = run_helper(["read", ""])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid-path")
        res = run_helper(["write", str(self.dir / "x.txt")], json.dumps({"content": "€", "encoding": "Latin-1", "eol": "LF"}))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "encoding-error")
        self.assertFalse((self.dir / "x.txt").exists())


if __name__ == "__main__":
    unittest.main()
