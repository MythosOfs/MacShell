"""Header-only image size for the desktop Quick Preview (MAC-048).

MacShell/assets/image-dims.py must print the same size Qt reports for the file (the old full-decode `probe` Image),
and nothing for files it cannot read, so Desktop.qml falls back to that probe. Runs the real script on images written
by Pillow and compares with QImageReader when PyQt6 is installed.
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "MacShell" / "assets" / "image-dims.py"
DESKTOP_QML = ROOT / "MacShell" / "Desktop.qml"

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

try:
    from PyQt6.QtGui import QImageReader
except ImportError:  # pragma: no cover
    QImageReader = None


def run(path: Path) -> str:
    return subprocess.run(["python3", "-I", str(SCRIPT), str(path)], capture_output=True, text=True, check=True).stdout


@unittest.skipIf(Image is None, "Pillow not installed")
class ImageDims(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, size: tuple[int, int], **kw) -> Path:
        p = self.dir / name
        mode = "RGBA" if name.endswith((".png", ".webp")) else "RGB"
        Image.new(mode, size, (200, 40, 90)).save(p, **kw)
        return p

    def check(self, p: Path, size: tuple[int, int]) -> None:
        self.assertEqual(run(p), "%dx%d\n" % size, p.name)
        if QImageReader is not None:
            r = QImageReader(str(p))
            r.setAutoTransform(False)          # Image.autoTransform is off in Desktop.qml
            q = r.size()
            if q.isValid():                    # format plugin present
                self.assertEqual((q.width(), q.height()), size, p.name + " vs Qt")

    def test_formats_match_qt(self) -> None:
        cases = [
            ("a.png", (1919, 1081), {}),
            ("b.jpg", (4000, 3000), {"quality": 60}),
            ("c.jpg", (641, 479), {"progressive": True}),
            ("d.gif", (321, 123), {}),
            ("e.webp", (1234, 567), {"lossless": True}),
            ("f.webp", (999, 401), {"quality": 50}),
            ("g.png", (1, 1), {}),
            ("h.jpg", (16383, 9), {}),
        ]
        for name, size, kw in cases:
            self.check(self.write(name, size, **kw), size)

    def test_jpeg_with_exif_orientation_reports_raw_size(self) -> None:
        exif = Image.Exif()
        exif[0x0112] = 6                       # rotate 90 CW; Qt without autoTransform keeps the stored size
        self.check(self.write("rot.jpg", (300, 200), exif=exif.tobytes()), (300, 200))

    def test_animated_webp_uses_canvas(self) -> None:
        p = self.dir / "anim.webp"
        frames = [Image.new("RGBA", (420, 260), (i * 60, 0, 0, 255)) for i in range(3)]
        frames[0].save(p, save_all=True, append_images=frames[1:], duration=50)
        self.check(p, (420, 260))

    def test_unknown_or_broken_prints_nothing(self) -> None:
        bmp = self.write("x.bmp", (10, 10))
        trunc = self.dir / "t.jpg"
        trunc.write_bytes(self.write("full.jpg", (50, 50)).read_bytes()[:40])
        empty = self.dir / "empty.png"
        empty.write_bytes(b"")
        for p in (bmp, trunc, empty, self.dir / "missing.png"):
            self.assertEqual(run(p), "", p.name)

    def test_desktop_uses_header_before_probe(self) -> None:
        src = DESKTOP_QML.read_text(encoding="utf-8")
        self.assertIn('assets/image-dims.py', src)
        self.assertIn('dims: (l[3] || "").trim()', src)
        # the full-decode probe only runs when the header read gave nothing
        self.assertRegex(src, r'id: probe;[^\n]*\n[^\n]*root\.info\.ready && !root\.info\.dims')


if __name__ == "__main__":
    unittest.main()
