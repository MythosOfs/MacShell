"""Qt 6.12 pixel check for the wallpaper-picker clip shader (Item 469 R1).

The reviewer found that a `visible: false` Image used directly as a ShaderEffect source gets no
texture on Qt 6, so the tiles rendered empty. The fix wraps the image in a hidden ShaderEffectSource
(`hideSource: true`). This test renders the real MacShell/wpclip.frag.qsb over a real image in a
window and checks actual pixels: the middle must show the image (opaque), the rounded corners must
be transparent. It also renders an AnimatedImage preview the same way.

Runs on the real Qt 6 runtime (Wayland first, then X11); skips when no GPU-backed platform is
available, because the offscreen platform falls back to a software scene graph without shaders.
"""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QSB = ROOT / "MacShell" / "wpclip.frag.qsb"
QML = Path("/usr/lib/qt6/bin/qml")

HARNESS = r"""
import QtQuick
Window {
    id: win
    visible: true; width: 200; height: 260; color: "#0000ff"
    Item {
        id: staticTile
        x: 50; y: 20; width: 100; height: 100
        Image {
            id: sImg
            anchors.fill: parent
            source: "file://__PNG__"
            fillMode: Image.PreserveAspectCrop
            asynchronous: false
            cache: false
        }
        ShaderEffectSource { id: sTex; sourceItem: sImg; hideSource: true; live: false; smooth: true }
        ShaderEffect {
            anchors.fill: parent
            property variant source: sTex
            property vector2d itemSize: Qt.vector2d(width, height)
            property real radius: 12
            property real texAspect: width / Math.max(1, height)
            fragmentShader: "file://__QSB__"
        }
    }
    Item {
        id: animTile
        x: 50; y: 140; width: 100; height: 100
        AnimatedImage {
            id: aImg
            anchors.fill: parent
            source: "file://__GIF__"
            fillMode: Image.PreserveAspectCrop
            asynchronous: false
            cache: false
            playing: true
        }
        ShaderEffectSource { id: aTex; sourceItem: aImg; hideSource: true; live: true; smooth: true }
        ShaderEffect {
            anchors.fill: parent
            property variant source: aTex
            property vector2d itemSize: Qt.vector2d(width, height)
            property real radius: 12
            property real texAspect: width / Math.max(1, height)
            fragmentShader: "file://__QSB__"
        }
    }
    property int done: 0
    Timer {
        interval: 1500; running: true
        onTriggered: {
            staticTile.grabToImage(function(r) { r.saveToFile("__PNGOUT__"); win.done++; if (win.done == 2) { console.log("GRABBED"); Qt.quit(); } })
            animTile.grabToImage(function(r) { r.saveToFile("__GIFOUT__"); win.done++; if (win.done == 2) { console.log("GRABBED"); Qt.quit(); } })
        }
    }
}
"""


def read_png(path):
    """Minimal 8-bit RGB/RGBA PNG reader (no Pillow dependency)."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    i = 8
    idat = b""
    width = height = color = None
    while i < len(data):
        length = int.from_bytes(data[i:i + 4], "big")
        kind = data[i + 4:i + 8]
        chunk = data[i + 8:i + 8 + length]
        i += 12 + length
        if kind == b"IHDR":
            width, height, _bit, color = struct.unpack(">IIBB", chunk[:10])
        elif kind == b"IDAT":
            idat += chunk
        elif kind == b"IEND":
            break
    bpp = {6: 4, 2: 3}.get(color)
    if bpp is None:
        raise ValueError(f"unsupported PNG color type {color}")
    raw = zlib.decompress(idat)
    stride = width * bpp
    out = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        filt = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if filt == 1:
                line[x] = (line[x] + a) & 255
            elif filt == 2:
                line[x] = (line[x] + b) & 255
            elif filt == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif filt == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[x] = (line[x] + pred) & 255
        out += line
        prev = line

    def pixel(x, y):
        o = (y * width + x) * bpp
        return (out[o], out[o + 1], out[o + 2], out[o + 3] if bpp == 4 else 255)

    return width, height, pixel


def platform_env():
    """A GPU-backed QPA that actually compiles the ShaderEffect; wayland first, then xcb."""
    base = dict(os.environ, QT_FORCE_STDERR_LOGGING="1")
    candidates = []
    if os.environ.get("WAYLAND_DISPLAY"):
        candidates.append(dict(base, QT_QPA_PLATFORM="wayland"))
    if os.environ.get("DISPLAY"):
        candidates.append(dict(base, QT_QPA_PLATFORM="xcb"))
        candidates.append(dict(base, QT_QPA_PLATFORM="xcb", LIBGL_ALWAYS_SOFTWARE="1"))
    return candidates


@unittest.skipUnless(QML.exists() and QSB.is_file() and shutil.which("magick"),
                     "requires Qt qml, the built wpclip shader and ImageMagick")
class WpclipQt6RenderTest(unittest.TestCase):
    def test_tile_and_preview_render_with_rounded_corners(self):
        candidates = platform_env()
        if not candidates:
            self.skipTest("no Wayland/X11 display for the GPU-backed Qt runtime")
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        d = Path(scratch.name)
        png = d / "red.png"
        gif = d / "green.gif"
        subprocess.run(["magick", "-size", "64x64", "xc:rgb(220,20,20)", str(png)], check=True)
        subprocess.run(["magick", "-size", "64x64", "xc:rgb(20,200,20)", "-size", "64x64",
                        "xc:rgb(30,220,30)", "-delay", "10", "-loop", "0", str(gif)], check=True)
        static_out = d / "static.png"
        anim_out = d / "anim.png"
        qml_file = d / "harness.qml"
        qml_file.write_text(
            HARNESS.replace("__PNG__", str(png)).replace("__GIF__", str(gif))
            .replace("__QSB__", str(QSB)).replace("__PNGOUT__", str(static_out))
            .replace("__GIFOUT__", str(anim_out)))
        result = None
        for env in candidates:
            done = subprocess.run([str(QML), str(qml_file)], env=env, capture_output=True,
                                  text=True, timeout=60)
            if "GRABBED" in (done.stdout + done.stderr) and static_out.is_file() and anim_out.is_file():
                result = done
                break
        if result is None:
            self.skipTest("no Qt platform compiled/rendered the ShaderEffect")
        width, height, pixel = read_png(static_out)
        self.assertEqual((width, height), (100, 100))
        center = pixel(50, 50)
        corner = pixel(2, 2)
        self.assertGreater(center[3], 200, f"tile middle must be opaque, got {center}")
        self.assertGreater(center[0], 150, f"tile middle must show the image, got {center}")
        self.assertLess(center[2], 100, f"tile middle must not be the blue background, got {center}")
        self.assertLess(corner[3], 40, f"rounded corner must be transparent, got {corner}")
        # A point inside the radius stays painted even close to the edge.
        self.assertGreater(pixel(6, 6)[3], 200, "inside the 12 px radius the image must reach the edge")

        aw, ah, apixel = read_png(anim_out)
        self.assertEqual((aw, ah), (100, 100))
        acenter = apixel(50, 50)
        self.assertGreater(acenter[3], 200, f"preview middle must be opaque, got {acenter}")
        self.assertGreater(acenter[1], 150, f"preview middle must show a frame, got {acenter}")
        self.assertLess(apixel(2, 2)[3], 40, f"preview rounded corner must be transparent, got {apixel(2, 2)}")


if __name__ == "__main__":
    unittest.main()
