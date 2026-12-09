"""MAC-006: Desktop.qml's moveMany must never overwrite a same-named file in the target folder."""
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "MacShell" / "Desktop.qml"


def _move_many_script() -> str:
    """Extract the inline `sh -c` script from Desktop.qml's moveMany()."""
    src = DESKTOP.read_text(encoding="utf-8")
    fn_at = src.index("function moveMany(")
    body = src[fn_at : src.index("\n    }", fn_at)]
    m = re.search(r'execDetached\(\["sh",\s*"-c",\s*"((?:[^"\\]|\\.)*)"', body)
    if not m:
        raise AssertionError("moveMany sh -c script not found")
    # unescape the QML string literal back to the shell script
    return bytes(m.group(1), "utf-8").decode("unicode_escape")


class MoveManyCollisionTest(unittest.TestCase):
    def run_move(self, src_dir, dst_dir, *names):
        script = _move_many_script()
        paths = [str(pathlib.Path(src_dir) / n) for n in names]
        return subprocess.run(["sh", "-c", script, "sh", str(dst_dir), *paths], capture_output=True, text=True, timeout=20)

    def test_same_named_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            src = pathlib.Path(d) / "src"
            dst = pathlib.Path(d) / "dst"
            src.mkdir()
            dst.mkdir()
            (src / "x.txt").write_text("A\n", encoding="utf-8")
            (dst / "x.txt").write_text("B\n", encoding="utf-8")
            r = self.run_move(src, dst, "x.txt")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((dst / "x.txt").read_text(encoding="utf-8"), "B\n", "existing file must survive")
            self.assertFalse((src / "x.txt").exists(), "source must have moved")
            moved = sorted(p.name for p in dst.iterdir())
            self.assertIn("x 2.txt", moved)
            self.assertEqual((dst / "x 2.txt").read_text(encoding="utf-8"), "A\n")

    def test_free_name_moves_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            src = pathlib.Path(d) / "src"
            dst = pathlib.Path(d) / "dst"
            src.mkdir()
            dst.mkdir()
            (src / "only.txt").write_text("hi\n", encoding="utf-8")
            r = self.run_move(src, dst, "only.txt")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((dst / "only.txt").read_text(encoding="utf-8"), "hi\n")

    def test_extensionless_and_multiple_collisions_bump_the_counter(self):
        with tempfile.TemporaryDirectory() as d:
            src = pathlib.Path(d) / "src"
            dst = pathlib.Path(d) / "dst"
            src.mkdir()
            dst.mkdir()
            (src / "notes").write_text("new\n", encoding="utf-8")
            (dst / "notes").write_text("old\n", encoding="utf-8")
            (dst / "notes 2").write_text("old2\n", encoding="utf-8")
            r = self.run_move(src, dst, "notes")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((dst / "notes").read_text(encoding="utf-8"), "old\n")
            self.assertEqual((dst / "notes 2").read_text(encoding="utf-8"), "old2\n")
            self.assertEqual((dst / "notes 3").read_text(encoding="utf-8"), "new\n")


if __name__ == "__main__":
    unittest.main()
