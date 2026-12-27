"""Item 546 wave 19: Liquid Glass sampling (PERF-104), CornerBorder on the GPU (PERF-109).

PERF-104: every glass caller passes blurPx 1.0-1.5 on a backdrop that MultiEffect already blurred, and the 24-tap disk
cost 73 texture fetches per glass pixel with dispersion on. Small radii now take one mip fetch per colour channel. The
render test below draws the shipped .qsb and the pre-change shader (compiled from REF_REV) for every caller's
parameters over a colourful backdrop and holds the output to the old look.

PERF-109: CornerBorder was a Canvas that re-rasterised on the CPU (and uploaded a texture) on every size or tint
change. It is an SDF ShaderEffect now; the render test compares it with the old Canvas and counts Canvas repaints.

The renders run on Qt's real Wayland platform inside a private headless sway (pixman, no input devices, own
XDG_RUNTIME_DIR) with Mesa's llvmpipe, like test_wpclip_qt6.py, so the shaders really run without touching the GPU or
the live desktop.

`python3 tests/test_hillclimb_wave19_glass_shaders.py --bench OUT` (through `gpu-job`, it is a timing run) measures
the GPU time per full-window glass pass of the old and the new shader on the real GPU and writes composited
screenshots of both to OUT.
"""
import hashlib
import itertools
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
QML = Path("/usr/lib/qt6/bin/qml")
QSB = Path("/usr/lib/qt6/bin/qsb")
REF_REV = "8ebc3bc7d3de8469da6ae5874af5f421ff407c32"   # last revision before PERF-104 / PERF-109
LIVE_SESSION_VARS = ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK",
                     "DBUS_SESSION_BUS_ADDRESS")
SHADERS = {"liquidglass": "shared/liquidglass.frag", "dockglass": "MacShell/dockglass.frag"}

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:  # pragma: no cover - the render tests then fail in require_tools()
    np = None


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def braced(src, start):
    """The brace-balanced block that opens at the first `{` at or after `start`."""
    i = src.index("{", start)
    depth = 0
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise ValueError("unbalanced braces")


def cheap_branch(src):
    """blurredDisp's small-radius branch: everything from its `if (rad <= CHEAP_RAD)` to the matching brace."""
    fn = src.index("blurredDisp(")
    return braced(src, src.index("if (rad <= CHEAP_RAD)", fn))


# ── caller parameters, copied from the QML call sites (LGlass, GGlass, WidgetGlass, GlassSlab, GlassSegmented, MacDock) ──
CALLERS = {
    "cc-popover": dict(shader="liquidglass", x=90, y=70, w=520, h=340, pad=10, radius=26, bezel=26, thickness=25.6,
                       dispersion=0.078, magnify=0.08, rim=0.1125, grain=0.006, blurPx=1.5, tintMix=0.23, dark=1,
                       shadowAmt=1, flatInner=0, rimTint=1, ringW=-0.8),
    "menubar": dict(shader="liquidglass", x=40, y=12, w=1100, h=34, pad=10, radius=17, bezel=12.24, thickness=38.4,
                    dispersion=0.078, magnify=0.08, rim=0.1125, grain=0.006, blurPx=1.5, tintMix=0.23, dark=0,
                    shadowAmt=0, flatInner=1, rimTint=0, ringW=0),
    "widget": dict(shader="liquidglass", x=700, y=90, w=360, h=170, pad=10, radius=24, bezel=26, thickness=30,
                   dispersion=0.06, magnify=0.042, rim=0.1, grain=0.0045, blurPx=1.0, tintMix=0.3, dark=0,
                   shadowAmt=1, flatInner=0, rimTint=1, ringW=0),
    "lock-glass": dict(shader="liquidglass", x=700, y=330, w=420, h=120, pad=10, radius=30, bezel=26, thickness=25.6,
                       dispersion=0.078, magnify=0.08, rim=0.1125, grain=0.006, blurPx=1.5, tintMix=0.2, dark=1,
                       shadowAmt=0.6, flatInner=1, rimTint=1, ringW=0),
    "settings-pill-blur6": dict(shader="liquidglass", x=150, y=470, w=110, h=40, pad=10, radius=20, bezel=14.4,
                                thickness=25.6, dispersion=0.078, magnify=0.08, rim=0.1125, grain=0.006, blurPx=6,
                                tintMix=0.23, dark=1, shadowAmt=0, flatInner=1, rimTint=1, ringW=0),
    "segmented-blur0": dict(shader="liquidglass", x=330, y=470, w=260, h=36, pad=10, radius=18, bezel=12.96,
                            thickness=25.6, dispersion=0.078, magnify=0.08, rim=0.1125, grain=0.006, blurPx=0,
                            tintMix=0.1, dark=0, shadowAmt=0, flatInner=1, rimTint=1, ringW=0),
    "dock": dict(shader="dockglass", x=230, y=640, w=820, h=72, pad=30, radius=22, bezel=25.92, thickness=30,
                 dispersion=0.06, magnify=0.08, rim=0.09, grain=0.006, blurPx=1.5, tintMix=0.23, dark=1,
                 shadowAmt=0, edgeTint=[0.55, 0.35, 0.85, 0.5]),
}
# Callers whose look must not move at all (they keep the 24-tap disk or the old single fetch).
UNCHANGED = {"settings-pill-blur6", "segmented-blur0"}

GLASS_HARNESS = r"""
import QtQuick
Window {
    id: win
    visible: true; width: __W__; height: __H__; color: "black"
    property var jobs: __JOBS__
    property int idx: -1
    property var job: idx >= 0 && idx < jobs.length ? jobs[idx] : ({})
    function u(name, dflt) { return win.job[name] !== undefined ? win.job[name] : dflt }
    function next() {
        idx++;
        if (idx >= jobs.length) { console.log("HARNESS-DONE"); Qt.quit(); return }
        settle.restart();
    }
    Component.onCompleted: next()
    Item {
        id: stage
        width: win.width; height: win.height
        Image { id: bg; anchors.fill: parent; source: win.job.bg ? "file://" + win.job.bg : ""; cache: false; smooth: true }
        ShaderEffectSource { id: tex; sourceItem: bg; mipmap: true; live: true; hideSource: false; smooth: true }
        Repeater {
            model: win.u("copies", 1)
            ShaderEffect {
                id: glass
                x: win.u("x", 0) - win.u("pad", 0); y: win.u("y", 0) - win.u("pad", 0)
                width: win.u("w", 1) + 2 * win.u("pad", 0); height: win.u("h", 1) + 2 * win.u("pad", 0)
                fragmentShader: win.job.shader ? "file://" + win.job.shader : ""
                property variant src: tex
                property vector2d itemSize: Qt.vector2d(width, height)
                property vector2d glassSize: Qt.vector2d(win.u("w", 1), win.u("h", 1))
                property vector2d srcSize: Qt.vector2d(stage.width, stage.height)
                property vector2d srcOffset: Qt.vector2d(x, y)
                property real pad: win.u("pad", 0)
                property real radius: win.u("radius", 0)
                property real bezel: win.u("bezel", 1)
                property real thickness: win.u("thickness", 0)
                property real dispersion: win.u("dispersion", 0)
                property real blurPx: win.u("blurPx", 0)
                property real tintMix: win.u("tintMix", 0)
                property real saturation: win.u("saturation", 1.25)
                property real dark: win.u("dark", 0)
                property real debug: 0
                property real rim: win.u("rim", 0)
                property real grain: win.u("grain", 0)
                property real magnify: win.u("magnify", 0)
                property real shadowAmt: win.u("shadowAmt", 0)
                property real rimTint: win.u("rimTint", 0)
                property real ringW: win.u("ringW", 0)
                property real flatInner: win.u("flatInner", 0)
                property vector4d edgeTint: Qt.vector4d(win.u("edgeTint", [0, 0, 0, 0])[0], win.u("edgeTint", [0, 0, 0, 0])[1],
                                                        win.u("edgeTint", [0, 0, 0, 0])[2], win.u("edgeTint", [0, 0, 0, 0])[3])
            }
        }
        // something that changes every frame, so the bench renders continuously
        Rectangle { width: 2; height: 2; color: "#010101"; NumberAnimation on x { running: win.job.settleMs !== undefined; from: 0; to: 4; duration: 500; loops: Animation.Infinite } }
    }
    Timer {
        id: settle; interval: win.u("settleMs", 150)
        onTriggered: {
            if (bg.status !== Image.Ready) { settle.restart(); return }
            if (win.job.out)
                stage.grabToImage(function(r) { r.saveToFile(win.job.out); console.log("GRABBED " + win.job.name); win.next() })
            else { console.log("BENCH-END " + win.job.name); win.next() }
        }
    }
    Timer {
        // bench: mark where a job's measured window starts (after its shader compiled and the first frames settled)
        running: win.job.settleMs !== undefined; interval: 600; repeat: false
        onTriggered: console.log("BENCH-START " + win.job.name)
    }
}
"""

BORDER_HARNESS = r"""
import QtQuick
Window {
    id: win
    visible: true; width: 640; height: 640; color: "transparent"
    property var jobs: __JOBS__
    property int doneCount: 0
    function canvases(it) {
        var n = 0;
        for (var i = 0; i < it.children.length; i++) {
            var c = it.children[i];
            if (typeof c.requestPaint === "function") n++;
            n += canvases(c);
        }
        return n;
    }
    function connectPaints(it, cb) {
        for (var i = 0; i < it.children.length; i++) {
            var c = it.children[i];
            if (typeof c.requestPaint === "function") c.paint.connect(cb);
            connectPaints(c, cb);
        }
    }
    function markDone() {
        doneCount++;
        if (doneCount >= jobs.length) { console.log("HARNESS-DONE"); Qt.quit(); }
    }
    Item {
        id: stage
        anchors.fill: parent
        Repeater {
            model: win.jobs
            Item {
                id: slot
                property var job: modelData
                property var obj: null
                property int paints: 0
                property int steps: 0
                Component.onCompleted: {
                    var comp = Qt.createComponent(job.url);
                    if (comp.status !== Component.Ready) { console.log("COMPONENT-ERROR " + comp.errorString()); Qt.quit(); return }
                    obj = comp.createObject(slot, job.props);
                    obj.x = 10; obj.y = 10;
                    win.connectPaints(obj, function() { slot.paints++ });
                    settle.restart();
                }
                Timer {
                    id: settle; interval: 400
                    onTriggered: slot.obj.grabToImage(function(r) {
                        r.saveToFile(slot.job.out);
                        console.log("GRABBED " + slot.job.name + " canvases=" + win.canvases(slot.obj));
                        slot.paints = 0;
                        drag.restart();
                    })
                }
                // "dragging a knob": one geometry change per frame for 60 frames, then the same for the tint
                Timer {
                    id: drag; interval: 16; repeat: true
                    onTriggered: {
                        slot.steps++;
                        if (slot.steps <= 60) slot.obj.cornerR = slot.job.props.cornerR + (slot.steps % 2 ? 0.5 : 0);
                        else if (slot.steps <= 120) slot.obj.tint = Qt.rgba((slot.steps % 7) / 7, 0.5, 0.6, 1);
                        else { stop(); after.restart() }
                    }
                }
                Timer {
                    id: after; interval: 700
                    onTriggered: {
                        console.log("PAINTS " + slot.job.name + " " + slot.paints);
                        if (slot.obj) { slot.obj.destroy(); slot.obj = null }
                        win.markDone();
                    }
                }
            }
        }
    }
}
"""


def make_backdrops(d, w, h):
    """A colourful, structured wallpaper (colour bands, a checkerboard, discs, thin white lines), plus the same blurred
    the way the shell pre-blurs it (MultiEffect, >= 8 px) before the glass shader sees it."""
    pal = [(20, 30, 90), (150, 30, 130), (10, 130, 140), (230, 110, 20), (30, 160, 60), (240, 220, 60)]
    yy, xx = np.mgrid[0:h, 0:w]
    idx = ((xx + yy) // 90) % len(pal)
    img = np.array(pal, dtype=np.float32)[idx]
    check = (((xx // 64) + (yy // 64)) % 2 == 1) & (xx > w * 0.3) & (xx < w * 0.7)
    img[check] = np.minimum(255, img[check] * 1.4)
    im = Image.fromarray(img.astype(np.uint8), "RGB")
    dr = ImageDraw.Draw(im)
    for cx, cy, r in ((300, 250, 150), (520, 560, 110), (1000, 220, 120), (900, 620, 170)):
        dr.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 200, 0))
        dr.ellipse((cx - r // 2, cy - r // 2, cx + r // 2, cy + r // 2), fill=(240, 240, 255))
    for k in range(0, h, 50):
        dr.line((0, k, w, k + 260), fill=(255, 255, 255), width=3)
    sharp, blurred = d / "backdrop-sharp.png", d / "backdrop-blurred.png"
    im.save(sharp)
    im.filter(ImageFilter.GaussianBlur(8)).save(blurred)
    return sharp, blurred


_QSB_CACHE = {}
_QSB_LOCK = threading.Lock()
_HARNESS_SEQ = itertools.count(1)


def compile_ref(rel, out_dir):
    """The pre-change shader (REF_REV) compiled to a .qsb (cached by source hash), or None when history is absent."""
    src = subprocess.run(["git", "-C", str(ROOT), "show", f"{REF_REV}:{rel}"], capture_output=True, text=True)
    if src.returncode != 0:
        return None
    digest = hashlib.sha256(src.stdout.encode("utf-8")).hexdigest()
    out_qsb = out_dir / ("ref-" + Path(rel).name + ".qsb")
    with _QSB_LOCK:
        cached = _QSB_CACHE.get(digest)
    if cached is not None:
        out_qsb.write_bytes(cached)
        return out_qsb
    f = out_dir / ("ref-" + Path(rel).name)
    f.write_text(src.stdout)
    subprocess.run([str(QSB), "--qt6", "-o", str(out_qsb), str(f)], check=True, capture_output=True)
    with _QSB_LOCK:
        _QSB_CACHE[digest] = out_qsb.read_bytes()
    return out_qsb


def compile_refs(shaders, out_dir):
    """Compile all reference shaders in parallel (bounded by min(4, cpu_count))."""
    workers = min(4, os.cpu_count() or 2, max(1, len(shaders)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {k: pool.submit(compile_ref, v, out_dir) for k, v in shaders.items()}
        return {k: f.result() for k, f in futs.items()}


def private_sway_env(runtime, gpu=False):
    """Start a private headless sway in `runtime`; return (process, env for a Qt client on it)."""
    cfg = runtime / "sway.cfg"
    cfg.write_text("xwayland disable\noutput * mode 1920x1080\ndefault_border none\nfor_window [app_id=\".*\"] floating enable\n")
    env = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": str(runtime), "XDG_RUNTIME_DIR": str(runtime),
           "WLR_BACKENDS": "headless", "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "gles2" if gpu else "pixman"}
    log = open(runtime / "sway.log", "w")
    sway = subprocess.Popen(["sway", "-c", str(cfg)], stdout=log, stderr=subprocess.STDOUT, env=env)
    log.close()
    deadline = time.monotonic() + (15 if STRICT_TIMING else 45)
    sockets = []
    while time.monotonic() < deadline and sway.poll() is None:
        sockets = [p for p in runtime.glob("wayland-*") if p.is_socket()]
        if sockets:
            break
        time.sleep(0.02)
    if not sockets:
        sway.kill()
        sway.wait()
        raise RuntimeError("private headless sway did not come up:\n" + (runtime / "sway.log").read_text(errors="replace"))
    qenv = {k: v for k, v in os.environ.items() if k not in LIVE_SESSION_VARS}
    qenv.update(XDG_RUNTIME_DIR=str(runtime), WAYLAND_DISPLAY=sockets[0].name, QT_QPA_PLATFORM="wayland",
                QT_FORCE_STDERR_LOGGING="1")
    if not gpu:
        qenv["LIBGL_ALWAYS_SOFTWARE"] = "1"
    return sway, qenv


def run_harness(template, jobs, d, env, timeout, size=(1280, 800)):
    qml_file = d / f"harness-{next(_HARNESS_SEQ)}-{time.monotonic_ns()}.qml"
    qml_file.write_text(template.replace("__JOBS__", json.dumps(jobs))
                        .replace("__W__", str(size[0])).replace("__H__", str(size[1])))
    proc = subprocess.run([str(QML), str(qml_file)], env=env, capture_output=True, text=True, timeout=timeout)
    out = proc.stdout + proc.stderr
    if "HARNESS-DONE" not in out:
        raise AssertionError(f"harness did not finish (exit {proc.returncode}):\n{out[-4000:]}")
    return out


def run_harness_parallel(template, jobs, d, env, timeout, size=(1280, 800), max_workers=None):
    """Shard `jobs` across parallel `qml` processes sharing the same headless sway."""
    workers = min(max_workers or min(4, os.cpu_count() or 2), len(jobs))
    if workers <= 1:
        return run_harness(template, jobs, d, env, timeout, size=size)
    shards = [jobs[i::workers] for i in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(run_harness, template, shard, d, env, timeout, size) for shard in shards if shard]
        return "\n".join(f.result() for f in futs)


def glass_jobs(d, shaders, backdrops):
    jobs = []
    for bg_name, bg in backdrops.items():
        for name, p in CALLERS.items():
            for variant, sh in shaders.items():
                job = dict(p, name=f"{name}.{bg_name}.{variant}", bg=str(bg), shader=str(sh[p["shader"]]),
                           out=str(d / f"{name}.{bg_name}.{variant}.png"))
                jobs.append(job)
    return jobs


def region(p, pad):
    return (p["x"] - pad, p["y"] - pad, p["x"] + p["w"] + pad, p["y"] + p["h"] + pad)


def diff_stats(a_path, b_path, box):
    a = np.asarray(Image.open(a_path).convert("RGB").crop(box), dtype=np.float32)
    b = np.asarray(Image.open(b_path).convert("RGB").crop(box), dtype=np.float32)
    dd = np.abs(a - b)
    return {"mean": float(dd.mean()), "p99": float(np.percentile(dd, 99)), "max": float(dd.max())}


def require_tools():
    if not (np is not None and QML.exists() and QSB.exists() and shutil.which("sway") and shutil.which("git")):
        raise RuntimeError("the render tests need numpy+Pillow, Qt qml + qsb, git and sway (private headless compositor)")


class ShaderSourceTests(unittest.TestCase):
    """Static checks: what a glass pixel costs, counted from the shader source."""

    def test_small_radius_branch_is_three_or_four_fetches(self):
        for rel, budget in (("shared/liquidglass.frag", 4), ("MacShell/dockglass.frag", 3)):
            src = read(rel)
            m = re.search(r"const\s+float\s+CHEAP_RAD\s*=\s*([0-9.]+)\s*;", src)
            self.assertIsNotNone(m, f"{rel}: CHEAP_RAD missing")
            branch = cheap_branch(src)
            self.assertNotRegex(branch, r"\bfor\s*\(", f"{rel}: the small-radius branch must not loop")
            fetch = r"\bbackdropLod\s*\(|\btexture(?:Lod)?\s*\("
            mono = re.compile(r"if\s*\(mono\)\s*(\{[^{}]*\}\s*else|[^;]*;)")
            self.assertIsNotNone(mono.search(branch), f"{rel}: mono sub-branch not found")
            # dispersion on (every caller with Liquid strength > 0): the mono sub-branch is skipped
            fetches = len(re.findall(fetch, mono.sub("", branch, count=1)))
            self.assertLessEqual(fetches, budget, f"{rel}: {fetches} fetches in the small-radius branch")
            self.assertGreaterEqual(fetches, 3, f"{rel}: dispersion still needs one fetch per colour channel")
            # mono: one colour fetch (+ alpha)
            mono_fetches = fetches - 3 + len(re.findall(fetch, mono.search(branch).group(0)))
            self.assertLessEqual(mono_fetches, budget - 2, f"{rel}: mono path {mono_fetches} fetches")
            # the disk (and its LUT, see test_r2_batch2_shader_perf.mjs) stays for real blurs
            self.assertIn("for (int i = 0; i < TAPS; ++i)", src)

    def test_every_small_blur_caller_takes_the_cheap_branch(self):
        cheap = {rel: float(re.search(r"CHEAP_RAD\s*=\s*([0-9.]+)", read(rel)).group(1)) for rel in SHADERS.values()}
        sites = {
            "MacShell/LGlass.qml": r"property real blurPx:\s*([0-9.]+)",
            "MacShell/GGlass.qml": r"property real blurPx:\s*([0-9.]+)",
            "MacShell/WidgetGlass.qml": r"property real blurPx:\s*([0-9.]+)",
            "MacShell/MacDock.qml": r"property real blurPx:\s*([0-9.]+)",
            "MacLock/Glass.qml": r"property real blurPx:\s*([0-9.]+)",
            "shared/GlassSlab.qml": r"property real blurPx:\s*([0-9.]+)",
        }
        for rel, pat in sites.items():
            for v in re.findall(pat, read(rel)):
                # rad = blurPx * mix(0.45, 1, ...) <= blurPx in both shaders
                self.assertLessEqual(float(v), min(cheap.values()), f"{rel}: blurPx {v} would fall back to the 24-tap disk")


class GlassRenderTests(unittest.TestCase):
    """Old vs new Liquid Glass on llvmpipe, for every caller's parameters."""

    @classmethod
    def setUpClass(cls):
        require_tools()
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.d = Path(cls.tmp.name)
        refs = compile_refs(SHADERS, d)
        if None in refs.values():
            cls.tmp.cleanup()
            raise RuntimeError(f"git history without {REF_REV} (fetch it; a shallow clone cannot compare)")
        runtime = d / "run"
        runtime.mkdir(mode=0o700)
        cls.sway, env = private_sway_env(runtime)
        try:
            sharp, blurred = make_backdrops(d, 1280, 800)
            new = {k: ROOT / f"{v}.qsb" for k, v in SHADERS.items()}
            jobs = glass_jobs(d, {"old": refs, "new": new}, {"blurred": blurred, "sharp": sharp})
            run_harness_parallel(GLASS_HARNESS, jobs, d, env, 240 if STRICT_TIMING else 480)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.sway.kill()
        cls.sway.wait()
        cls.tmp.cleanup()

    def stats(self, name, bg):
        p = CALLERS[name]
        return diff_stats(self.d / f"{name}.{bg}.old.png", self.d / f"{name}.{bg}.new.png", region(p, p["pad"]))

    def test_glass_rendered(self):
        # sanity: the glass really ran (it differs from the bare backdrop inside the slab)
        p = CALLERS["cc-popover"]
        a = np.asarray(Image.open(self.d / "cc-popover.blurred.new.png").convert("RGB"), dtype=np.float32)
        b = np.asarray(Image.open(self.d / "backdrop-blurred.png").convert("RGB"), dtype=np.float32)
        box = (slice(p["y"], p["y"] + p["h"]), slice(p["x"], p["x"] + p["w"]))
        self.assertGreater(float(np.abs(a[box] - b[box]).mean()), 5.0, "glass shader output missing")

    def test_preblurred_backdrop_keeps_the_look(self):
        for name in CALLERS:
            s = self.stats(name, "blurred")
            self.assertLess(s["mean"], 1.0, f"{name}: mean |old-new| {s} over the pre-blurred backdrop")

    def test_sharp_backdrop_worst_case_stays_close(self):
        for name in CALLERS:
            s = self.stats(name, "sharp")
            self.assertLess(s["mean"], 3.0, f"{name}: mean |old-new| {s} over the unblurred backdrop")

    def test_big_blur_and_no_blur_callers_unchanged(self):
        for name in UNCHANGED:
            for bg in ("blurred", "sharp"):
                s = self.stats(name, bg)
                self.assertEqual(s["max"], 0.0, f"{name}/{bg}: {s}")


class CornerBorderRenderTests(unittest.TestCase):
    CASES = {
        "cc-fade": dict(width=380, height=520, cornerR=26, lineW=0.8, dark=True, tint="#8A9AB5", amount=1),
        "chip-even": dict(width=220, height=60, cornerR=14, lineW=1.0, dark=False, tint="#c04080", amount=1, fade=False),
        "knob": dict(width=44, height=44, cornerR=22, lineW=0.8, dark=True, tint="#40a0ff", amount=0.7),
        "hairline": dict(width=300, height=120, cornerR=20, lineW=0.35, dark=False, tint="#30c060", amount=1),
        "pod": dict(width=90, height=90, cornerR=45, lineW=1.25, dark=True, tint="#ffaa00", amount=1),
    }

    @classmethod
    def setUpClass(cls):
        require_tools()
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.d = Path(cls.tmp.name)
        old = subprocess.run(["git", "-C", str(ROOT), "show", f"{REF_REV}:shared/CornerBorder.qml"],
                             capture_output=True, text=True)
        if old.returncode != 0:
            cls.tmp.cleanup()
            raise RuntimeError(f"git history without {REF_REV} (fetch it; a shallow clone cannot compare)")
        (d / "old").mkdir()
        (d / "old" / "CornerBorder.qml").write_text(old.stdout)
        runtime = d / "run"
        runtime.mkdir(mode=0o700)
        cls.sway, env = private_sway_env(runtime)
        jobs = []
        for name, props in cls.CASES.items():
            for variant, url in (("old", d / "old" / "CornerBorder.qml"), ("new", ROOT / "shared" / "CornerBorder.qml")):
                jobs.append(dict(name=f"{name}.{variant}", url="file://" + str(url), props=props,
                                 out=str(d / f"{name}.{variant}.png")))
        try:
            cls.log = run_harness_parallel(BORDER_HARNESS, jobs, d, env, 120 if STRICT_TIMING else 360)
        except BaseException:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.sway.kill()
        cls.sway.wait()
        cls.tmp.cleanup()

    def rgba(self, name, variant):
        a = np.asarray(Image.open(self.d / f"{name}.{variant}.png").convert("RGBA"), dtype=np.float32)
        return a[..., :3] * a[..., 3:] / 255.0, a[..., 3]      # premultiplied colour, alpha

    def test_no_canvas_and_no_repaints(self):
        paints = dict(re.findall(r"PAINTS (\S+) (\d+)", self.log))
        for name in self.CASES:
            self.assertIn(f"GRABBED {name}.new canvases=0", self.log)
            self.assertEqual(paints[f"{name}.new"], "0")
            # the old Canvas repainted on (nearly) every step of the drag; the comparison proves the counter works
            self.assertGreater(int(paints[f"{name}.old"]), 20, f"{name}: old Canvas paint counter did not fire")

    def test_border_matches_canvas(self):
        for name in self.CASES:
            (oc, oa), (nc, na) = self.rgba(name, "old"), self.rgba(name, "new")
            self.assertEqual(oa.shape, na.shape)
            ring = (oa > 0) | (na > 0)
            self.assertTrue(ring.any(), f"{name}: nothing drawn")
            whole = float(np.abs(oa - na).mean())
            on_ring = float(np.abs(oa - na)[ring].mean())
            self.assertLess(whole, 1.0, f"{name}: mean alpha diff over the item {whole:.3f}/255")
            self.assertLess(on_ring, 24.0, f"{name}: mean alpha diff on the line {on_ring:.2f}/255")
            # same total ink (coverage x alpha) within 8 %, and the same colour where both draw
            self.assertAlmostEqual(float(na.sum()) / float(oa.sum()), 1.0, delta=0.08, msg=name)
            both = (oa > 40) & (na > 40)
            if both.any():
                cd = np.abs(oc[both] / oa[both, None] - nc[both] / na[both, None]).mean() * 255
                self.assertLess(cd, 6.0, f"{name}: colour differs by {cd:.2f}/255 on the line")


# ── GPU bench (not a unit test): `gpu-job python3 tests/test_hillclimb_wave19_glass_shaders.py --bench OUT` ──
def bench(out_dir):
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.TemporaryDirectory()
    d = Path(tmp.name)
    refs = {k: compile_ref(v, d) for k, v in SHADERS.items()}
    new = {k: ROOT / f"{v}.qsb" for k, v in SHADERS.items()}
    runtime = d / "run"
    runtime.mkdir(mode=0o700)
    sway, env = private_sway_env(runtime, gpu=True)
    env.update(QSG_RHI_PROFILE="1", QSG_INFO="1", QT_LOGGING_RULES="qt.scenegraph.time.renderloop=true")
    report = {}
    try:
        sharp, blurred = make_backdrops(d, 1280, 800)
        # 1. screenshots on the real GPU: every caller, old and new, over both backdrops
        jobs = glass_jobs(out_dir, {"old": refs, "new": new}, {"blurred": blurred, "sharp": sharp})
        log = run_harness(GLASS_HARNESS, jobs, d, env, 240 if STRICT_TIMING else 480)
        report["renderer"] = sorted(set(re.findall(r"(?:GL_RENDERER|Renderer|device)[^\n]{0,120}", log)))[:4]
        diffs = {}
        for name, p in CALLERS.items():
            for bg in ("blurred", "sharp"):
                diffs[f"{name}.{bg}"] = diff_stats(out_dir / f"{name}.{bg}.old.png", out_dir / f"{name}.{bg}.new.png",
                                                   region(p, p["pad"]))
        report["gpu_render_diff"] = diffs
        # 2. GPU time: 8 stacked full-window glass passes (dispersion on, blurPx 1.5), old vs new vs none, 3 runs each
        full = dict(CALLERS["cc-popover"], x=10, y=10, w=1260, h=780, copies=8, settleMs=4000)
        times = {}
        for rnd in range(3):
            for variant, shaders in (("none", None), ("old", refs), ("new", new)):
                for sh in ("liquidglass", "dockglass"):
                    job = dict(full, shader=str((shaders or new)[sh]), bg=str(blurred), name=f"{variant}.{sh}.{rnd}")
                    if sh == "dockglass":
                        job.update(pad=30, edgeTint=[0.55, 0.35, 0.85, 0.5])
                    if variant == "none":
                        job["copies"] = 0
                    log = run_harness(GLASS_HARNESS, [job], d, env, 60 if STRICT_TIMING else 180)
                    seg = log.split(f"BENCH-START {job['name']}", 1)[-1].split(f"BENCH-END {job['name']}", 1)[0]
                    vals = [float(v) for v in re.findall(r"GPU frame time was ([0-9.]+) ms", seg)]
                    times.setdefault(f"{variant}.{sh}", []).extend(vals)
        med = {k: statistics.median(v) for k, v in times.items() if v}
        report["gpu_frame_ms_median"] = med
        report["gpu_frame_samples"] = {k: len(v) for k, v in times.items()}
        for sh in ("liquidglass", "dockglass"):
            base = med.get(f"none.{sh}", 0.0)
            o, n = med.get(f"old.{sh}"), med.get(f"new.{sh}")
            if o is not None and n is not None:
                report[f"{sh}_ms_per_fullwindow_pass"] = {"old": (o - base) / 8, "new": (n - base) / 8,
                                                         "speedup": (o - base) / max(n - base, 1e-6)}
        # composited before/after screenshots for people: the Control Center popover and the Dock over the sharp wall
        for name in ("cc-popover", "dock", "widget", "menubar"):
            p = CALLERS[name]
            box = region(p, p["pad"] + 20)
            pair = [Image.open(out_dir / f"{name}.sharp.{v}.png").convert("RGB").crop(box) for v in ("old", "new")]
            side = Image.new("RGB", (pair[0].width * 2 + 10, pair[0].height), (0, 0, 0))
            side.paste(pair[0], (0, 0))
            side.paste(pair[1], (pair[0].width + 10, 0))
            side.save(out_dir / f"side-by-side-{name}-old-left-new-right.png")
    finally:
        sway.kill()
        sway.wait()
        tmp.cleanup()
    (out_dir / "bench.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--bench":
        if not os.environ.get("GPU_JOB_SUPERVISOR"):
            sys.exit("run through gpu-job (timing run)")
        bench(sys.argv[2])
    else:
        unittest.main()
