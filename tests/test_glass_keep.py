"""Black-box check of the kept last frame in MacShell/GlassCapture.qml (the copy that covers a window while its capture is rebuilt).

Runs the real GlassCapture.qml + SafeCapture.qml in Qt's offscreen platform. Only Quickshell is faked: `Quickshell.env()` and a
ScreencopyView that behaves like Quickshell's (a frame lands `frameDelay` ms after a request; `live` going true requests one; a live view
requests the next one after each frame; the first frame comes by itself after attach). Every frame paints a colour that encodes its number.
A scenario then makes the compositor end the capture (`lose`) and grabs what the glass shows: the kept copy, whose colour says which
frame it holds.

Guards: a single-shot capture still lands every snapped frame in the copy within 0.5 s (also a frame that lands after the next tick, the
last frame of a stopped stream, a frame taken while fading / hidden / glass off), a window switch never shows the old window, a stream
keeps its 2 Hz copy, and a single-shot capture that asks for nothing does not refresh the copy (no periodic redraw of the glass chain).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from strict_timing import STRICT_TIMING

QML = Path("/usr/lib/qt6/bin/qml")
MACSHELL = Path(__file__).resolve().parent.parent / "MacShell"

STREAM_COPY_MIN = 3 if STRICT_TIMING else 1
STREAM_COPY_MAX = 5 if STRICT_TIMING else 8
STREAM_COPY_MAX_AGE_MS = 560 if STRICT_TIMING else 2500
DOCK_COPIES_MIN = 4 if STRICT_TIMING else 1
DOCK_COPIES_MAX = 8 if STRICT_TIMING else 12

FAKE_VIEW = """
import QtQuick
Item {
    id: v
    property var captureSource: null
    property bool live: false
    property bool paintCursor: false
    property bool hasContent: false
    property int frame: 0
    property int frameDelay: 20
    property bool ctx: false
    property bool pending: false
    property int contexts: 0
    property var frames: []               // [frame, ms] of every frame that landed
    signal stopped()
    function captureFrame() { if (ctx && !pending) { pending = true; reqT.interval = frameDelay; reqT.restart(); } }
    function lose() { reqT.stop(); pending = false; ctx = false; hasContent = false; implicitWidth = 0; implicitHeight = 0; stopped(); }
    onCaptureSourceChanged: { reqT.stop(); pending = false; hasContent = false; implicitWidth = 0; implicitHeight = 0;
                              ctx = captureSource !== null; if (ctx) { contexts++; captureFrame(); } }
    onLiveChanged: if (live) captureFrame()
    Component.onDestruction: console.log("GONE " + (captureSource !== null ? "attached" : "released"))
    Timer {
        id: reqT
        onTriggered: {
            v.pending = false;
            if (!v.ctx) return;
            v.frame = (v.captureSource && v.captureSource.base || 0) + v.frames.length + 1;
            v.frames.push([v.frame, Date.now()]);
            // Quickshell fits the frame into its unset constraint size (-1 x -1): only the aspect ratio shows, and always negative
            v.implicitWidth = Math.min(-1, -v.width / v.height); v.implicitHeight = Math.min(-1, -v.height / v.width);
            v.hasContent = true;
            if (v.live) v.captureFrame();
        }
    }
    Rectangle { anchors.fill: parent; visible: v.hasContent; color: Qt.rgba((v.frame % 256) / 255, Math.floor(v.frame / 256) / 255, 200 / 255, 1) }
}
"""

HARNESS = """
import QtQuick
import "file://%(macshell)s"
Window {
    id: w
    visible: true; width: 64; height: 64; color: "black"
    property var steps: %(steps)s
    property int si: 0
    property real t0: 0
    property int grabs: 0
    property var view: null
    property var tlA: ({ base: 0 })
    property var tlB: ({ base: 1000 })
    GlassCapture { id: g; anchors.fill: parent }
    function log(o) { console.log("EV " + JSON.stringify(o)); }
    function act(s) {
        var a = s[1], v = s[2];
        if (a === "want") g.want = v === "A" ? tlA : v === "B" ? tlB : null;
        else if (a === "live") g.wantLive = v;
        else if (a === "glassOn") g.glassOn = v;
        else if (a === "visible") g.visible = v;
        else if (a === "snap") g.snap();
        else if (a === "delay") view.frameDelay = v;
        else if (a === "resize") { g.anchors.fill = undefined; g.width = v; g.height = 64; }
        else if (a === "pace") g.paceIdle = v;
        else if (a === "retiling") g.retiling = v;
        else if (a === "fading") log({ ev: "fading", tag: v, on: g.fading });
        else if (a === "count") log({ ev: "count", tag: v, grabs: grabs });
        else if (a === "probe") {
            // the compositor ends the capture: the glass now shows the kept copy (grabbed in the same instant)
            var last = view.frames.length ? view.frames[view.frames.length - 1] : [0, 0];
            var f = "%(out)s/" + v + ".ppm";
            view.lose();
            g.grabToImage(function (r) { r.saveToFile(f); log({ ev: "probe", tag: v, file: f, last: last[0], lastAge: Date.now() - last[1] }); });
        }
        else if (a === "end") { log({ ev: "frames", contexts: view.contexts, frames: view.frames.map(function (x) { return [x[0], x[1] - w.t0]; }) }); Qt.quit(); }
    }
    Component.onCompleted: {
        for (var i = 0; i < g.children.length; i++) {
            var c = g.children[i];
            if (String(c).indexOf("ShaderEffectSource") >= 0) c.scheduledUpdateCompleted.connect(function () { w.grabs++; });
            if (String(c).indexOf("SafeCapture") >= 0) w.view = c;     // SafeCapture is the (fake) ScreencopyView
        }
        t0 = Date.now();
        tick.start();
    }
    Timer {
        id: tick
        interval: 4; repeat: true
        onTriggered: { while (w.si < w.steps.length && Date.now() - w.t0 >= w.steps[w.si][0]) w.act(w.steps[w.si++]); }
    }
}
"""


# A Dock cell with the lines that decide about its thumbnail, taken from MacDock.qml. Its window closes while the thumbnail streams:
# the cell stays as an empty "leaving" cell for leaveMs + 30, then it is destroyed.
DOCK_CELL = """
import QtQuick
Window {
    id: w
    visible: true; width: 64; height: 64
    QtObject { id: root; property var hub: null; property bool previewHold: false; property bool dockDark: false; readonly property int leaveMs: %(leave)s }
    QtObject { id: ui; property bool tucked: false; function hyprOf(t) { return null; } }
    QtObject { id: hh; property bool hovered: true }
    MouseArea { id: ma }
    Loader {
        id: cellL
        sourceComponent: Item {
            id: cell
            width: 64; height: 64
            property var modelData: ({ kind: "win", tl: { base: 0 } })
            readonly property bool isSep: false
            readonly property bool leavingCell: modelData.leaving === true
            %(props)s
            Component.onCompleted: heldTl = thumbWin
            Item { id: img; anchors.fill: parent }
            %(loader)s
        }
    }
    Timer { interval: 400; running: true; onTriggered: { console.log("STREAM " + (cellL.item.sv !== null && cellL.item.sv.live)); cellL.item.modelData = { kind: "win", tl: null, leaving: true }; leaveT.start(); } }
    Timer { id: leaveT; interval: root.leaveMs + 30; onTriggered: { console.log("CELL ends"); cellL.active = false; quitT.start(); } }
    Timer { id: quitT; interval: 100; onTriggered: Qt.quit() }
}
"""


def dock_cell():
    dock = (MACSHELL / "MacDock.qml").read_text()
    at = dock.index("id: thumbLoad")
    start = dock.rindex("Loader {", 0, at)
    indent = dock[dock.rindex("\n", 0, start):start]
    loader = dock[start:dock.index(indent + "}", at)] + "\n}"
    return DOCK_CELL % {
        "leave": re.search(r"property int leaveMs: (\d+)", dock)[1],
        "props": dock[dock.index("readonly property var thumbWin:"):dock.index("property real dx: {")],
        "loader": loader.replace('Qt.resolvedUrl("DockThumb.qml")', f'"file://{MACSHELL}/DockThumb.qml"'),
    }


def frame_of(ppm):
    """Frame number painted at the centre of a binary PPM (P6) grab; None if it is not a frame colour."""
    data = ppm.read_bytes()
    parts, pos = [], 0
    while len(parts) < 4:
        while data[pos:pos + 1].isspace():
            pos += 1
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        parts.append(data[pos:end])
        pos = end
    w, h = int(parts[1]), int(parts[2])
    px = data[pos + 1:]
    o = ((h // 2) * w + w // 2) * 3
    r, g, b = px[o], px[o + 1], px[o + 2]
    return r + 256 * g if b == 200 else None


def run_qml(d, text):
    fake = Path(d) / "fake" / "Quickshell"
    (fake / "Wayland").mkdir(parents=True)
    (fake / "qmldir").write_text("module Quickshell\nsingleton Quickshell 1.0 Quickshell.qml\n")
    (fake / "Quickshell.qml").write_text("pragma Singleton\nimport QtQml\nQtObject { function env(k) { return undefined; } }\n")
    (fake / "Wayland" / "qmldir").write_text("module Quickshell.Wayland\nScreencopyView 1.0 ScreencopyView.qml\n")
    (fake / "Wayland" / "ScreencopyView.qml").write_text(FAKE_VIEW)
    f = Path(d) / "t.qml"
    f.write_text(text)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
    qml = str(QML) if QML.exists() else "qml"
    return subprocess.run([qml, "-I", str(Path(d) / "fake"), str(f)], env=env, capture_output=True, text=True, timeout=60)


def run(steps):
    with tempfile.TemporaryDirectory() as d:
        out = run_qml(d, HARNESS % {"macshell": MACSHELL, "steps": json.dumps(steps), "out": d})
        evs = [json.loads(l.split("EV ", 1)[1]) for l in (out.stdout + out.stderr).splitlines() if "EV " in l]
        res = {"count": {}, "probe": {}, "fading": {}, "contexts": None, "frames": None, "log": out.stderr[-3000:]}
        for e in evs:
            if e["ev"] == "count":
                res["count"][e["tag"]] = e["grabs"]
            elif e["ev"] == "probe":
                e["kept"] = frame_of(Path(e["file"]))
                res["probe"][e["tag"]] = e
            elif e["ev"] == "fading":
                res["fading"][e["tag"]] = e["on"]
            elif e["ev"] == "frames":
                res["frames"], res["contexts"] = e["frames"], e["contexts"]
    return res


# first frame at ~50 ms (attach in a CaptureGate slot + 20 ms), crossfade 100 ms: the capture is settled by 400 ms
START = [[0, "want", "A"]]
SINGLE_STEPS = START + [[600, "snap"], [700, "snap"], [1300, "probe", "snapped"], [1400, "end"]]
TICK_STEPS = START + [[600, "snap"], [800, "delay", 150], [1050, "snap"], [1700, "probe", "late"], [1800, "end"]]
STOP_STEPS = START + [[500, "live", True], [1000, "delay", 200], [1210, "live", False], [2000, "probe", "stopped"], [2100, "end"]]
FADING_STEPS = START + [[60, "snap"], [500, "probe", "fading"], [600, "end"]]
SHOWN_STEPS = START + [[500, "visible", False], [600, "snap"], [800, "visible", True], [900, "probe", "shown"], [1000, "end"]]
GLASS_STEPS = START + [[500, "glassOn", False], [600, "snap"], [800, "glassOn", True], [900, "probe", "glass"], [1000, "end"]]
SWITCH_STEPS = START + [[500, "snap"], [1100, "want", "B"], [1700, "probe", "switched"], [1800, "end"]]
STREAM_STEPS = START + [[400, "live", True], [500, "count", "a"], [2500, "count", "b"], [2510, "probe", "live"], [2600, "end"]]
IDLE_STEPS = START + [[500, "count", "a"], [2500, "count", "b"], [2510, "probe", "idle"], [2600, "end"]]
DOCK_STEPS = (START + [[500, "count", "a"]] + [[600 + 1200 * k, "snap"] for k in range(4)]
              + [[5300, "count", "b"], [5310, "probe", "dock"], [5400, "end"]])
RESIZE_STEPS = START + [[600, "resize", 128], [1700, "end"]]
FRESH_STEPS = START + [[20, "fading", "menu"], [500, "end"]]
FRESH_DOCK_STEPS = [[0, "pace", True]] + START + [[20, "fading", "dock"], [500, "end"]]
RETILE_STREAM_STEPS = START + [[400, "live", True], [800, "retiling", True], [1000, "retiling", False], [1300, "end"]]
RETILE_SNAP_STEPS = START + [[500, "retiling", True], [550, "snap"], [700, "retiling", False], [1000, "end"]]
RETILE_ATTACH_STEPS = [[0, "retiling", True], [10, "want", "A"], [300, "retiling", False], [700, "end"]]
_ALL_STEPS = (RETILE_ATTACH_STEPS, RETILE_STREAM_STEPS, RETILE_SNAP_STEPS, RESIZE_STEPS, FRESH_STEPS, FRESH_DOCK_STEPS, DOCK_STEPS, STREAM_STEPS, IDLE_STEPS, STOP_STEPS, TICK_STEPS, SWITCH_STEPS,
              SINGLE_STEPS, FADING_STEPS, SHOWN_STEPS, GLASS_STEPS)
_FUTURES = {}
_POOL = None
_LOCK = threading.Lock()


def _prefetch():
    global _POOL
    with _LOCK:
        if _POOL is None:
            _POOL = ThreadPoolExecutor(max_workers=len(_ALL_STEPS))
            for steps in _ALL_STEPS:
                _FUTURES[json.dumps(steps)] = _POOL.submit(run, steps)


def get_run(steps):
    _prefetch()
    return _FUTURES[json.dumps(steps)].result()


@unittest.skipUnless(QML.exists() or shutil.which("qml"), "Qt qml runtime not installed")
class GlassKeep(unittest.TestCase):
    def check(self, r, tag, frame=None):
        p = r["probe"].get(tag)
        self.assertIsNotNone(p, f"probe {tag} missing\n{r['log']}")
        self.assertEqual(p["kept"], p["last"] if frame is None else frame,
                         f"{tag}: the glass shows frame {p['kept']} but the last frame ({p['last']}) landed {p['lastAge']} ms ago")

    def test_closed_window_releases_its_dock_thumbnail_before_it_is_destroyed(self):
        with tempfile.TemporaryDirectory() as d:
            out = run_qml(d, dock_cell())
        log = re.findall(r"STREAM \w+|CELL ends|GONE \w+", out.stdout + out.stderr)
        self.assertEqual(log, ["STREAM true", "CELL ends", "GONE released"], out.stderr[-3000:])

    def test_first_resize_takes_a_new_frame(self):
        r = get_run(RESIZE_STEPS)
        after = [t for _, t in r["frames"] if t > 650]
        self.assertEqual(r["contexts"], 1, "a frame with another aspect ratio is not a lost picture: the capture stays")
        self.assertEqual(len(after), 1, f"one fresh frame once the new size has settled, got {r['frames']}\n{r['log']}")

    def test_no_frame_is_asked_for_while_windows_are_retiled(self):
        # Hyprland fails a frame whose window changes its size meanwhile, and with it the whole capture
        r = get_run(RETILE_STREAM_STEPS)
        t = [ms for _, ms in r["frames"]]
        if STRICT_TIMING:
            self.assertEqual([ms for ms in t if 850 < ms < 1000], [], r["log"])
            self.assertTrue([ms for ms in t if 700 < ms < 800] and [ms for ms in t if ms > 1010], f"the stream runs before and after: {t}")
        else:
            self.assertGreaterEqual(len(t), 2, f"the stream runs before and after: {t}\n{r['log']}")
        r = get_run(RETILE_SNAP_STEPS)
        if STRICT_TIMING:
            self.assertEqual([ms >= 700 for _, ms in r["frames"] if ms > 500], [True], f"a single shot waits, but is not lost: {r['frames']}")
        else:
            self.assertTrue([ms for _, ms in r["frames"] if ms > 500], f"a single shot waits, but is not lost: {r['frames']}")

    def test_a_window_that_reaches_the_glass_while_windows_are_retiled_is_captured_afterwards(self):
        # a new capture asks for its first frame by itself
        r = get_run(RETILE_ATTACH_STEPS)
        if STRICT_TIMING:
            self.assertEqual([ms >= 300 for _, ms in r["frames"]], [True], f"one capture, after the re-tiling: {r['frames']}\n{r['log']}")
        else:
            self.assertTrue(r["frames"], f"one capture, after the re-tiling: {r['frames']}\n{r['log']}")
        self.assertEqual(r["contexts"], 1)

    def test_first_dock_picture_does_not_fade(self):
        self.assertTrue(get_run(FRESH_STEPS)["fading"]["menu"], "a menu fades its first window picture in")
        self.assertFalse(get_run(FRESH_DOCK_STEPS)["fading"]["dock"], "the Dock would redraw its glass on every fade step")

    def test_single_shot_lands_in_keep(self):
        r = get_run(SINGLE_STEPS)
        self.check(r, "snapped")

    def test_single_shot_frame_after_the_tick(self):
        # second request just before the tick that the first one started, and its frame lands after that tick
        r = get_run(TICK_STEPS)
        self.check(r, "late")

    def test_stream_stop_lands_in_keep(self):
        r = get_run(STOP_STEPS)
        self.check(r, "stopped")

    def test_snap_while_fading_hidden_or_glass_off(self):
        r = get_run(FADING_STEPS)
        self.check(r, "fading")
        r = get_run(SHOWN_STEPS)
        self.check(r, "shown")
        r = get_run(GLASS_STEPS)
        self.check(r, "glass")

    def test_window_switch_never_keeps_the_old_window(self):
        r = get_run(SWITCH_STEPS)
        self.check(r, "switched")
        self.assertGreater(r["probe"]["switched"]["kept"], 1000, "the kept copy still shows the previous window")

    def test_stream_keeps_its_2hz_copy(self):
        r = get_run(STREAM_STEPS)
        n = r["count"]["b"] - r["count"]["a"]
        self.assertTrue(STREAM_COPY_MIN <= n <= STREAM_COPY_MAX,
                        f"a stream refreshed its kept copy {n} times in 2 s, expected about 4 (2 Hz)")
        p = r["probe"]["live"]
        landed = {f: t for f, t in r["frames"]}
        self.assertIsNotNone(p["kept"], r["log"])
        self.assertGreaterEqual(landed[p["kept"]], landed[p["last"]] - STREAM_COPY_MAX_AGE_MS,
                                "the kept copy of a stream is stale")

    def test_idle_single_shot_does_not_refresh(self):
        r = get_run(IDLE_STEPS)
        self.check(r, "idle")
        n = r["count"]["b"] - r["count"]["a"]
        self.assertLessEqual(n, 1, f"a capture that asked for no frame refreshed its kept copy {n} times in 2 s")

    def test_dock_cadence_copies_once_per_frame(self):
        # the Dock's windows away from it snap every 1.2 s: one copy per snapped frame (plus at most one late tick), not 2 Hz
        r = get_run(DOCK_STEPS)
        self.check(r, "dock")
        n = r["count"]["b"] - r["count"]["a"]
        self.assertLessEqual(n, DOCK_COPIES_MAX, f"{n} copies for 4 snapped frames")
        self.assertGreaterEqual(n, DOCK_COPIES_MIN, f"{n} copies for 4 snapped frames")


if __name__ == "__main__":
    unittest.main()
