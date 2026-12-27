"""Qt 6.12 pixel check for the wallpaper-picker clip shader (Item 469 R1/R2).

The reviewer found two Qt 6 problems: a `visible: false` Image used directly as a ShaderEffect
source gets no texture, and `live: false` on the wrapping ShaderEffectSource never re-renders after
an *asynchronous* decode or after the GridView recycles a delegate (source swap). This test renders
the real MacShell/wpclip.frag.qsb over real images in a window, with exactly the delegate's
`asynchronous: true` + `scheduleUpdate()` hooks, and checks actual pixels:

  * first (red) image: middle opaque and red, rounded corners transparent
  * after switching the Image source to green: middle must be green, not the stale red
  * the AnimatedImage preview: middle opaque and shows a frame

The offscreen QPA falls back to the software scene graph, which never runs a ShaderEffect, so the
harness renders on the real Qt 6 Wayland platform inside a private headless sway (pixman renderer,
no input devices, own XDG_RUNTIME_DIR) with Mesa's llvmpipe for GL: the shader really compiles and
runs, without the GPU and without ever reaching the live desktop. The live WAYLAND_DISPLAY / DISPLAY
/ HYPRLAND_INSTANCE_SIGNATURE / SWAYSOCK are never passed on (they used to put this window on the
user's desktop, where it could stall until the 60 s timeout).
"""
import os
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import zlib
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
QSB = ROOT / "MacShell" / "wpclip.frag.qsb"
QML = Path("/usr/lib/qt6/bin/qml")
LIVE_SESSION_VARS = ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK",
                     "DBUS_SESSION_BUS_ADDRESS")

HARNESS = r"""
import QtQuick
Window {
    id: win
    visible: true; width: 200; height: 260; color: "#0000ff"
    property string phase: "red"

    function finish() { console.log("GRABBED"); Qt.quit() }

    Item {
        id: staticTile
        x: 50; y: 20; width: 100; height: 100
        Image {
            id: sImg
            anchors.fill: parent
            source: "file://__RED__"
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            cache: false
            smooth: true
            // Same hooks the real delegate uses: live: false only re-renders on scheduleUpdate().
            onStatusChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            onSourceChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            onPaintedWidthChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            onPaintedHeightChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            onWidthChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            onHeightChanged: if (status === Image.Ready) sTex.scheduleUpdate()
            Component.onCompleted: if (status === Image.Ready) sTex.scheduleUpdate()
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
            asynchronous: true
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

    Connections {
        target: sImg
        function onStatusChanged() {
            if (sImg.status !== Image.Ready) return
            if (win.phase === "red") { win.phase = "redsnap"; redSnap.restart() }
            else if (win.phase === "green") { win.phase = "greensnap"; greensnap.restart() }
        }
    }

    Timer {
        id: redSnap; interval: __REDSNAP__
        onTriggered: staticTile.grabToImage(function(r) {
            r.saveToFile("__REDOUT__")
            win.phase = "green"
            sImg.source = "file://__GREEN__"       // the GridView recycling / source-swap case
        })
    }
    Timer {
        id: greensnap; interval: __GREENSNAP__
        onTriggered: {
            win.phase = "done"
            var pending = 2
            staticTile.grabToImage(function(r) { r.saveToFile("__GREENOUT__"); if (--pending === 0) win.finish() })
            animTile.grabToImage(function(r) { r.saveToFile("__GIFOUT__"); if (--pending === 0) win.finish() })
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


def run_bounded(test, argv, env, timeout):
    """Run argv; on timeout kill it, reap it and fail with its stdout/stderr instead of a traceback."""
    proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        test.fail(f"{argv[0]} did not finish within {timeout} s (killed)\n--- stdout ---\n{out}\n--- stderr ---\n{err}")
    return proc.returncode, out, err


def private_platform_env(test, runtime):
    """Start a private headless sway in `runtime` and return the env for a Qt client on it."""
    cfg = runtime / "sway.cfg"
    cfg.write_text("xwayland disable\n")
    log = open(runtime / "sway.log", "w")
    test.addCleanup(log.close)
    sway = subprocess.Popen(
        ["sway", "-c", str(cfg)], stdout=log, stderr=subprocess.STDOUT,
        env={"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": str(runtime), "XDG_RUNTIME_DIR": str(runtime),
             "WLR_BACKENDS": "headless", "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "pixman"})

    def stop():
        sway.kill()
        sway.wait()
    test.addCleanup(stop)
    deadline = time.monotonic() + (15 if STRICT_TIMING else 45)
    sockets = []
    while time.monotonic() < deadline and sway.poll() is None:
        sockets = [p for p in runtime.glob("wayland-*") if p.is_socket()]
        if sockets:
            break
        time.sleep(0.05)
    if not sockets:
        test.fail(f"private headless sway did not come up (exit {sway.poll()}):\n"
                  + (runtime / "sway.log").read_text(errors="replace"))
    env = {k: v for k, v in os.environ.items() if k not in LIVE_SESSION_VARS}
    env.update(XDG_RUNTIME_DIR=str(runtime), WAYLAND_DISPLAY=sockets[0].name, QT_QPA_PLATFORM="wayland",
               LIBGL_ALWAYS_SOFTWARE="1", QT_FORCE_STDERR_LOGGING="1")
    return env


@unittest.skipUnless(QML.exists() and QSB.is_file() and shutil.which("magick") and shutil.which("sway"),
                     "requires Qt qml, the built wpclip shader, ImageMagick and sway (private headless compositor)")
class WpclipQt6RenderTest(unittest.TestCase):
    def test_async_thumbnail_recycles_and_renders_both_images(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        d = Path(scratch.name)
        runtime = d / "run"
        runtime.mkdir(mode=0o700)
        env = private_platform_env(self, runtime)
        red = d / "red.png"
        green = d / "green.png"
        gif = d / "green.gif"
        subprocess.run(["magick", "-size", "64x64", "xc:rgb(220,20,20)", str(red)], check=True)
        subprocess.run(["magick", "-size", "64x64", "xc:rgb(20,200,20)", str(green)], check=True)
        subprocess.run(["magick", "-size", "64x64", "xc:rgb(20,200,20)", "-size", "64x64",
                        "xc:rgb(30,220,30)", "-delay", "10", "-loop", "0", str(gif)], check=True)
        red_out = d / "static-red.png"
        green_out = d / "static-green.png"
        anim_out = d / "anim.png"
        qml_file = d / "harness.qml"
        qml_file.write_text(
            HARNESS.replace("__RED__", str(red)).replace("__GREEN__", str(green))
            .replace("__GIF__", str(gif)).replace("__QSB__", str(QSB))
            .replace("__REDOUT__", str(red_out)).replace("__GREENOUT__", str(green_out))
            .replace("__GIFOUT__", str(anim_out))
            .replace("__REDSNAP__", "180" if STRICT_TIMING else "600")
            .replace("__GREENSNAP__", "300" if STRICT_TIMING else "1000"))
        rc, out, err = run_bounded(self, [str(QML), str(qml_file)], env, 60 if STRICT_TIMING else 180)
        self.assertTrue("GRABBED" in out + err and red_out.is_file() and green_out.is_file() and anim_out.is_file(),
                        f"Qt did not render/grab the ShaderEffect (exit {rc})\n--- stdout ---\n{out}\n--- stderr ---\n{err}")

        for out in (red_out, green_out, anim_out):
            self.assertEqual(read_png(out)[:2], (100, 100))

        _, _, red_px = read_png(red_out)
        red_center = red_px(50, 50)
        self.assertGreater(red_center[3], 200, f"first tile middle must be opaque, got {red_center}")
        self.assertGreater(red_center[0], 150, f"first tile must show the red image, got {red_center}")
        self.assertLess(red_center[2], 100, f"first tile must not be the blue background, got {red_center}")
        self.assertLess(red_px(2, 2)[3], 40, f"rounded corner must be transparent, got {red_px(2, 2)}")
        self.assertGreater(red_px(6, 6)[3], 200, "inside the 12 px radius the image must reach the edge")

        _, _, green_px = read_png(green_out)
        green_center = green_px(50, 50)
        self.assertGreater(green_center[3], 200, f"recycled tile middle must be opaque, got {green_center}")
        self.assertGreater(green_center[1], 150, f"after the source swap the tile must show green, got {green_center}")
        self.assertLess(green_center[0], 120, f"the recycled tile must not keep the stale red image, got {green_center}")
        self.assertLess(green_px(2, 2)[3], 40, f"recycled tile corner must be transparent, got {green_px(2, 2)}")

        _, _, anim_px = read_png(anim_out)
        anim_center = anim_px(50, 50)
        self.assertGreater(anim_center[3], 200, f"preview middle must be opaque, got {anim_center}")
        self.assertGreater(anim_center[1], 150, f"preview middle must show a frame, got {anim_center}")
        self.assertLess(anim_px(2, 2)[3], 40, f"preview rounded corner must be transparent, got {anim_px(2, 2)}")


if __name__ == "__main__":
    unittest.main()
