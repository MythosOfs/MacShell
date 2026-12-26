"""Regression tests for native app edge cases in mac-preview image helpers and mac-text highlighter."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE_CPP = ROOT / "apps" / "preview" / "image.cpp"
IMAGE_H = ROOT / "apps" / "preview" / "image.h"
HIGHLIGHTER_CPP = ROOT / "apps" / "text" / "highlighter.cpp"
HIGHLIGHTER_H = ROOT / "apps" / "text" / "highlighter.h"


def _qt_flags():
    def pkg(args):
        r = subprocess.run(["pkg-config", *args, "Qt6Gui"], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            raise unittest.SkipTest("Qt6Gui development files not installed")
        return r.stdout.split()
    return pkg(["--cflags"]), pkg(["--libs"])


IMAGE_HARNESS = r'''
#include "image.h"
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <cstdio>

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    if (argc < 3) return 2;
    const QString mode = QString::fromUtf8(argv[1]);
    if (mode == "imagesIn") {
        for (const QString &p : imagesIn(QString::fromUtf8(argv[2])))
            printf("%s\n", QFileInfo(p).fileName().toUtf8().constData());
        return 0;
    }
    if (mode == "decodeSize") {
        const ImageInfo info = probe(QString::fromUtf8(argv[2]));
        if (!info.error.isEmpty()) { fprintf(stderr, "%s\n", info.error.toUtf8().constData()); return 3; }
        const int w = atoi(argv[3]), h = atoi(argv[4]);
        const Decoded d = decode(info, QSize(w, h));
        if (!d.error.isEmpty()) { fprintf(stderr, "%s\n", d.error.toUtf8().constData()); return 3; }
        printf("%dx%d\n", d.image.width(), d.image.height());
        return 0;
    }
    if (mode == "exif") {
        for (const auto &kv : exif(QString::fromUtf8(argv[2])))
            printf("%s=%s\n", kv.first, kv.second.toUtf8().constData());
        return 0;
    }
    return 2;
}
'''

HIGHLIGHTER_HARNESS = r'''
#include "highlighter.h"
#include <QGuiApplication>
#include <QTextBlock>
#include <QTextDocument>
#include <QTextLayout>
#include <cstdio>

static QString colorAt(const QTextBlock &b, int pos) {
    for (const QTextLayout::FormatRange &r : b.layout()->formats()) {
        if (pos >= r.start && pos < r.start + r.length) {
            if (r.format.foreground().style() == Qt::NoBrush) return QStringLiteral("none");
            return r.format.foreground().color().name();
        }
    }
    return QStringLiteral("none");
}

int main(int argc, char **argv) {
    QGuiApplication app(argc, argv);
    if (argc < 2) return 2;
    Highlighter::setDark(false);
    const QString mode = QString::fromUtf8(argv[1]);
    QStringList lines;
    const Language *lang = nullptr;
    if (mode == "longComment") {
        lines << "/*" << QString(6000, 'x') + " */" << "int x;";
        lang = languageFor("x.cpp", {});
    } else if (mode == "rustNested") {
        lines << QString("/*").repeated(64) << "let x = 1;" << QString("*/").repeated(64) << "fn f() {}";
        lang = languageFor("x.rs", {});
    } else if (mode == "luaLong") {
        const QString eq = QString("=").repeated(64);
        lines << "x = [" + eq + "[" << "still string" << "]" + eq + "]" << "local y = 1";
        lang = languageFor("x.lua", {});
    } else {
        return 2;
    }
    QTextDocument doc(lines.join('\n'));
    Highlighter h(&doc);
    h.setLanguage(lang);
    h.rehighlight();
    for (int i = 0; i < doc.blockCount(); ++i) {
        const QTextBlock b = doc.findBlockByNumber(i);
        printf("%d %s %s\n", i, colorAt(b, 0).toUtf8().constData(),
               b.length() > 5 ? colorAt(b, 4).toUtf8().constData() : "-");
    }
    return 0;
}
'''


class ImageHelpersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cflags, libs = _qt_flags()
        cls.tmp = tempfile.TemporaryDirectory(prefix="macshell-img-edge-")
        cls.addClassCleanup(cls.tmp.cleanup)
        td = Path(cls.tmp.name)
        src = td / "image_harness.cpp"
        src.write_text(IMAGE_HARNESS, encoding="utf-8")
        cls.exe = td / "image_harness"
        r = subprocess.run(
            ["g++", "-std=c++20", "-fPIC", "-I", str(IMAGE_H.parent), *cflags, str(src), str(IMAGE_CPP), *libs,
             "-o", str(cls.exe)],
            capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            raise AssertionError(f"image harness compile failed:\n{r.stdout}\n{r.stderr}")

    def run_harness(self, *args, timeout=30):
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        return subprocess.run([str(self.exe), *args], env=env, capture_output=True, text=True, timeout=timeout)

    def test_images_in_ignores_extensionless_file_named_like_an_extension(self):
        with tempfile.TemporaryDirectory(prefix="macshell-images-") as td:
            d = Path(td)
            (d / "png").write_bytes(b"not an image")
            (d / "jpg").write_bytes(b"not an image")
            (d / "real.png").write_bytes(b"x")
            (d / "notes.txt").write_bytes(b"x")
            r = self.run_harness("imagesIn", str(d))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), ["real.png"])

    def test_decode_exceeding_only_height_clamps_target(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory(prefix="macshell-decode-") as td:
            p = Path(td) / "small.png"
            Image.new("RGB", (4, 2), (10, 20, 30)).save(p)
            r = self.run_harness("decodeSize", str(p), "4", "4")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "4x2")

    def test_exif_large_shutter_denominator_does_not_overflow(self):
        import struct
        with tempfile.TemporaryDirectory(prefix="macshell-exif-") as td:
            p = Path(td) / "exposure.tif"
            main_ifd = 8
            exif_ifd = 26
            rational = 44
            data = bytearray()
            data += b"II*\0" + struct.pack("<I", main_ifd)
            data += struct.pack("<H", 1) + struct.pack("<HHII", 0x8769, 4, 1, exif_ifd)
            data += struct.pack("<I", 0)
            data += struct.pack("<H", 1) + struct.pack("<HHII", 0x829A, 5, 1, rational)
            data += struct.pack("<I", 0)
            self.assertEqual(len(data), rational)
            data += struct.pack("<II", 1, 0xFFFFFFFF)
            p.write_bytes(bytes(data))
            r = self.run_harness("exif", str(p))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Exposure=1/4294967295 s", r.stdout.splitlines())


class HighlighterEdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cflags, libs = _qt_flags()
        cls.tmp = tempfile.TemporaryDirectory(prefix="macshell-hl-edge-")
        cls.addClassCleanup(cls.tmp.cleanup)
        td = Path(cls.tmp.name)
        src = td / "hl_harness.cpp"
        src.write_text(HIGHLIGHTER_HARNESS, encoding="utf-8")
        cls.exe = td / "hl_harness"
        r = subprocess.run(
            ["g++", "-std=c++20", "-fPIC", "-I", str(HIGHLIGHTER_H.parent), *cflags, str(src),
             str(HIGHLIGHTER_CPP), *libs, "-o", str(cls.exe)],
            capture_output=True, text=True, timeout=120,
        )
        if r.returncode != 0:
            raise AssertionError(f"highlighter harness compile failed:\n{r.stdout}\n{r.stderr}")

    def colors(self, mode):
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        r = subprocess.run([str(self.exe), mode], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = {}
        for line in r.stdout.splitlines():
            parts = line.split()
            out[int(parts[0])] = (parts[1], parts[2])
        return out

    def test_comment_closing_after_5000_chars_does_not_leak_state(self):
        colors = self.colors("longComment")
        self.assertEqual(colors[2][0], "#9b2393", colors)

    def test_rust_nested_comment_depth_over_63_keeps_comment_state(self):
        colors = self.colors("rustNested")
        self.assertEqual(colors[1][0], "#5d6c79", colors)
        self.assertEqual(colors[3][0], "#9b2393", colors)

    def test_lua_long_bracket_with_64_equals_closes(self):
        colors = self.colors("luaLong")
        self.assertEqual(colors[3][0], "#9b2393", colors)


if __name__ == "__main__":
    unittest.main()
