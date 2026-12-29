"""Hillclimb Wave 7 (Item 546, PERF-004 + PERF-022): one shared backdrop provider per screen.

Runs the real MacShell/Backdrop.qml and MacShell/BackdropPool.qml offscreen (stubbed window captures) with several glass
views per screen, each in its own window like the bar / Spotlight / switcher / OSD, and checks from outside:
  * one pool per screen, one window-list sync per change no matter how many views draw it
  * one wallpaper decode per screen and decode key, shared across windows (Qt's pixmap cache)
  * a closed window's row stays until no view holds its capture, then goes
  * unplugging a screen drops its pool and views without errors
  * the windows behind an open panel stream only while what the panel shows changes
plus source checks that Mission Control / Dock / Desktop ask for the same half-res wallpaper decode and that the
Spotlight backdrop unloads while Spotlight stays closed.
"""
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHELL = ROOT / "MacShell"
QS_STUB = ROOT / "tests" / "fixtures" / "qml_runtime" / "Quickshell"

STUBS = {
    "Probe.qml": """pragma Singleton
import QtQuick
QtObject {
    property var caps: []
    property int snaps: 0
    function add(c) { caps.push(c); }
    function remove(c) { var i = caps.indexOf(c); if (i >= 0) caps.splice(i, 1); }
}
""",
    "qmldir": "singleton Probe 1.0 Probe.qml\n",
    "GlassCapture.qml": """import QtQuick
Item {
    property color placeholder
    property bool glassOn
    property var want: null
    property bool hold
    property bool retiling
    property bool wantLive
    property var held: null
    property bool armed: true
    property bool hasContent
    property bool settling
    property bool reviving
    property bool dead
    property int tries
    function snap() { Probe.snaps++; }
    function kick() {}
    function heal() {}
    function nudge() {}
    Component.onCompleted: Probe.add(this)
    Component.onDestruction: Probe.remove(this)
}
""",
    "LiveWall.qml": """import QtQuick
Item { property string role; property string video; property bool live; property bool keepVisible
       property int priority; property bool preferred; property bool paused }
""",
    "WidgetGlassSource.qml": "import QtQuick\nItem { property real screenW; property real screenH; property string wallUrl; property string wallVideo; property var sharedWall; property real glassBlur; property bool hasGlassWidgets }\n",
    "WidgetVisual.qml": "import QtQuick\nItem { property var host; property var sharedWall; property var glassSource; property string wtype; property string wstyle; property string wsize; property string wmode; property string wsrc; property real sx; property real sy; property string sname; property real sw; property real sh }\n",
    "DesktopIcon.qml": "import QtQuick\nItem { property var item; property string fam; property real iconSize; property url iconUrl }\n",
}

HARNESS = r"""import QtQuick
import QtQuick.Window
import "."

Item {
    id: top
    readonly property var scr1: ({ name: "DP-1", width: 1920, height: 1080, x: 0, y: 0, devicePixelRatio: 1 })
    readonly property var scr2: ({ name: "HDMI-A-1", width: 1280, height: 720, x: 1920, y: 0, devicePixelRatio: 1 })
    property var screens: [scr1, scr2]
    // the glass views: 3 on DP-1 (bar, Spotlight, switcher), 1 on HDMI-A-1 (bar); the first of each screen is the bar's own
    property var viewSpecs: [{ s: scr1, primary: true }, { s: scr1, primary: false }, { s: scr1, primary: false }, { s: scr2, primary: true }]

    function win(addr, mon, x, y, w, h) {
        return { address: addr, mapped: true, hidden: false, monitor: mon, workspace: { id: mon + 1 }, at: [x, y], size: [w, h], floating: false, focusHistoryID: 0 };
    }

    QtObject {
        id: bar
        signal barRelayout()
        property real glassBlur: 5
        property string glassVideo: ""
        property bool gaming: false
        property var screenCovered: ({})
        property bool barGlass: true
        property real barH: 30
        property bool backdropDraining: false
        property bool captureQuiet: false
        property bool captureHeld: false
        property bool darkMode: true
        property bool glassRealtime: false
        property string fontFamily: "sans"
        property var hub: ({ closingWins: ({}), retiling: false, tlTick: 0, tlFor: function (a) { return null; }, widgets: null, desktop: null })
        property var monData: [
            { name: "DP-1", id: 0, x: 0, y: 0, activeWorkspace: { id: 1 }, specialWorkspace: { id: 0 } },
            { name: "HDMI-A-1", id: 1, x: 1920, y: 0, activeWorkspace: { id: 2 }, specialWorkspace: { id: 0 } }
        ]
        property var glassClients: []
        // what the panel's glass shows (a new number = a new picture) and the area it was read from
        property int picture: 1
        property var measured: null
        property Component toneProbeComp: Component {
            Item {
                property var tex: null
                property var screen: null
                property bool diffOnly: false
                function measure(rect, inner, cb) { bar.measured = rect; cb({ v: bar.picture, sd: 0 }); }
            }
        }
        function wallpaperFor(n) { return "@WALLDIR@/wall-" + n + ".png"; }
        function fileUrl(p) { return p ? "file://" + p : ""; }
        function backdropPool(name) {
            for (var i = 0; i < pools.count; i++) {
                var p = pools.objectAt(i);
                if (p && p.name === name) return p;
            }
            return null;
        }
    }
    QtObject { id: ui; property bool anyVisible: false }

    Instantiator {
        id: pools
        model: top.screens
        delegate: BackdropPool { required property var modelData; screen: modelData; barRef: bar }
    }
    Instantiator {
        id: views
        model: top.viewSpecs
        delegate: Window {
            required property var modelData
            visible: true
            width: 320; height: 180
            property alias view: bdv
            Backdrop {
                id: bdv
                barRef: bar; uiRef: ui
                winRef: ({ modelData: modelData.s, scrName: modelData.s.name, scrW: modelData.s.width, scrH: modelData.s.height, devicePixelRatio: 1 })
                primary: modelData.primary
            }
        }
    }

    function pool(n) { return bar.backdropPool(n); }
    function capsFor(addr) { var r = []; for (var i = 0; i < Probe.caps.length; i++) if (Probe.caps[i].parent && Probe.caps[i].parent.addr === addr) r.push(Probe.caps[i]); return r; }
    function rows(n) { var p = pool(n); if (!p) return []; var r = []; for (var i = 0; i < p.model.count; i++) r.push(p.model.get(i).addr + (p.model.get(i).gone ? "!" : "")); return r; }
    function rowY(addr) { var m = pool("DP-1").model; for (var i = 0; i < m.count; i++) if (m.get(i).addr === addr) return m.get(i).wy; return -1; }
    function out(tag, o) { o.tag = tag; console.log("W7 " + JSON.stringify(o)); }
    function snapshot(tag) {
        var p1 = pool("DP-1"), p2 = pool("HDMI-A-1");
        var shared = true;
        for (var i = 0; i < views.count; i++) {
            var w = views.objectAt(i);
            if (w && w.view.pool && w.view.pool !== pool(w.modelData.s.name)) shared = false;
        }
        out(tag, { pools: pools.count, sync1: p1 ? p1.syncCount : -1, sync2: p2 ? p2.syncCount : -1,
                   rows1: rows("DP-1"), rows2: rows("HDMI-A-1"), caps: Probe.caps.length,
                   views: views.count, viewsShareModel: shared, snaps: Probe.snaps,
                   tex1: !!(p1 && p1.texture), tex1IsPrimary: !!(p1 && views.objectAt(0) && p1.texture === views.objectAt(0).view.texture),
                   tex2: !!(p2 && p2.texture),
                   wall1: p1 ? String(p1.wallUrl) : "", decodeW1: p1 ? p1.wallDecodeW : -1 });
    }

    property bool keepChanging: false
    Timer { interval: 100; repeat: true; running: top.keepChanging; onTriggered: bar.picture++ }
    function live(addr) { return capsFor(addr).some(function (c) { return c.wantLive; }); }
    function panelOut(tag) { out(tag, { behind: live("p1"), beside: live("p2") }); }

    property int step: 0
    property double waitUntil: 0
    Timer {
        interval: 50; repeat: true; running: true
        onTriggered: {
            if (Date.now() < top.waitUntil) return;
            switch (top.step++) {
            case 0:
                top.snapshot("start");
                bar.glassClients = [top.win("a1", 0, 100, 100, 800, 600), top.win("a2", 0, 900, 100, 600, 500), top.win("b1", 1, 2000, 50, 500, 400)];
                break;
            case 1:
                top.snapshot("clients");
                // three more changes (a window moved three times)
                for (var k = 1; k <= 3; k++)
                    bar.glassClients = [top.win("a1", 0, 100 + k, 100, 800, 600), top.win("a2", 0, 900, 100, 600, 500), top.win("b1", 1, 2000, 50, 500, 400)];
                break;
            case 2:
                top.snapshot("moved");
                // a2 closes while ONE view (the Spotlight one) still has a frame of it in flight
                var held = top.capsFor("a2");
                top.out("a2caps", { n: held.length });
                if (held.length > 1) held[1].held = ({ frame: 1 });
                bar.glassClients = [top.win("a1", 0, 103, 100, 800, 600), top.win("b1", 1, 2000, 50, 500, 400)];
                top.waitUntil = Date.now() + 1000;
                break;
            case 3:
                top.snapshot("heldAfterSweep");
                var h2 = top.capsFor("a2");
                for (var j = 0; j < h2.length; j++) h2[j].held = null;
                top.waitUntil = Date.now() + 1000;
                break;
            case 4:
                top.snapshot("released");
                bar.barRelayout();
                top.waitUntil = Date.now() + 150;
                break;
            case 5:
                top.snapshot("relayout");
                // unplug the second screen: its views (bar window) and its pool go
                top.viewSpecs = [top.viewSpecs[0], top.viewSpecs[1], top.viewSpecs[2]];
                top.screens = [top.scr1];
                top.waitUntil = Date.now() + 200;
                break;
            case 6:
                top.snapshot("unplugged");
                // the bar's own view goes (e.g. its Loader unloads): the pool must not keep a dangling texture
                top.viewSpecs = [top.viewSpecs[1], top.viewSpecs[2]];
                top.waitUntil = Date.now() + 200;
                break;
            case 7:
                top.snapshot("primaryGone");
                // idle bar: one view reads only the strip under the bar, the other one's window is hidden
                bar.glassClients = [top.win("s1", 0, 100, 500, 400, 300)];
                views.objectAt(0).view.stripOnly = true;
                views.objectAt(0).view.captureDemand = false;
                views.objectAt(1).view.hostShown = false;
                bar.glassClients = [top.win("s1", 0, 100, 700, 400, 300)];
                top.out("idleBelow", { y: top.rowY("s1") });
                bar.glassClients = [top.win("s1", 0, 100, 40, 400, 300)];
                top.out("idleIntoStrip", { y: top.rowY("s1") });
                bar.glassClients = [top.win("s1", 0, 100, 600, 400, 300)];
                top.out("idleOutOfStrip", { y: top.rowY("s1") });
                bar.glassClients = [top.win("s1", 0, 100, 800, 400, 300)];
                views.objectAt(0).view.captureDemand = true;
                top.out("popover", { y: top.rowY("s1") });
                views.objectAt(0).view.captureDemand = false;
                bar.glassClients = [top.win("s1", 0, 100, 650, 400, 300)];
                views.objectAt(1).view.hostShown = true;
                top.out("overlayShown", { y: top.rowY("s1") });
                // f1 floats, m1 is tiled and maximized (or fullscreen) and focused last: it covers f1. f2 floats and is focused after that.
                var tiled = top.win("m1", 0, 10, 40, 1900, 1000), f1 = top.win("f1", 0, 500, 300, 400, 300), f2 = top.win("f2", 0, 600, 300, 400, 300);
                f1.floating = f2.floating = true; f1.focusHistoryID = 2; tiled.focusHistoryID = 1; f2.focusHistoryID = 0;
                var order = [0, 1, 2, "pinned"].map(function (state) {
                    if (state === "pinned") f1.pinned = true; else tiled.fullscreen = state; bar.glassClients = [tiled, f1, f2].map(function (o) { return Object.assign({}, o); });
                    var m = top.pool("DP-1").model, z = [];
                    for (var i = 0; i < m.count; i++) if (!m.get(i).gone) z.push(m.get(i));
                    return z.sort(function (p, q) { return p.wz - q.wz; }).map(function (r) { return r.addr; }).join(" ");
                });
                top.out("stacking", { order: order });
                // a panel (partly past the screen's right edge) opens over p1; p2 is not behind it
                views.objectAt(1).view.hostShown = false;
                views.objectAt(0).view.stripOnly = false;
                views.objectAt(0).view.captureDemand = true;
                views.objectAt(0).view.region = Qt.rect(1500, -20, 500, 520);
                bar.glassClients = [top.win("p1", 0, 1400, 100, 400, 300), top.win("p2", 0, 100, 100, 400, 300)];
                top.waitUntil = Date.now() + 1000;
                break;
            case 8:
                top.panelOut("panelOpen");
                top.waitUntil = Date.now() + 3000;
                break;
            case 9:
                top.panelOut("panelStill");
                top.out("panelArea", { r: [bar.measured.x, bar.measured.y, bar.measured.width, bar.measured.height] });
                bar.picture++;
                top.waitUntil = Date.now() + 800;
                break;
            case 10:
                top.panelOut("panelChanged");
                top.waitUntil = Date.now() + 3000;
                break;
            case 11:
                top.panelOut("panelStillAgain");
                // the next menu opens over the other window
                views.objectAt(0).view.region = Qt.rect(200, 0, 200, 300);
                top.out("menuSwitched", { behind: live("p2"), beside: live("p1") });
                views.objectAt(0).view.region = Qt.rect(1500, -20, 500, 520);
                top.waitUntil = Date.now() + 3000;
                break;
            case 12:
                top.panelOut("panelStillAfterSwitch");
                bar.glassClients = [top.win("p1", 0, 1420, 100, 400, 300), top.win("p2", 0, 100, 100, 400, 300)];
                top.panelOut("panelWindowMoved");
                top.keepChanging = true;
                top.waitUntil = Date.now() + 3500;
                break;
            case 13:
                top.panelOut("panelVideo");
                top.keepChanging = false;
                bar.glassRealtime = true;
                top.waitUntil = Date.now() + 3500;
                break;
            case 14:
                top.panelOut("panelRealtime");
                Qt.quit();
                break;
            default:
                Qt.quit();
                break;
            }
        }
    }
}
"""


def _png(w, h):
    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x30\x60\x90" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def run_harness():
    qml_bin = shutil.which("qml") or "/usr/lib/qt6/bin/qml"
    assert os.path.exists(qml_bin), "qml binary missing (qt6-declarative)"
    with tempfile.TemporaryDirectory(prefix="w7-backdrop-") as td:
        d = pathlib.Path(td)
        app = d / "app"
        app.mkdir()
        shutil.copy(SHELL / "Backdrop.qml", app / "Backdrop.qml")
        shutil.copy(SHELL / "BackdropPool.qml", app / "BackdropPool.qml")
        shutil.copy(SHELL / "GlassWall.js", app / "GlassWall.js")
        (app / "shared").mkdir()
        shutil.copy(ROOT / "shared" / "FileUrl.js", app / "shared" / "FileUrl.js")
        for name, body in STUBS.items():
            (app / name).write_text(body)
        imports = d / "imports"
        shutil.copytree(QS_STUB, imports / "Quickshell")
        # the stub Quickshell singleton lists one screen; the harness drives its own screen list
        walls = d / "walls"
        walls.mkdir()
        # two tiny PNGs (one per screen) so the decode log can tell them apart
        for n in ("DP-1", "HDMI-A-1"):
            (walls / f"wall-{n}.png").write_bytes(_png(32, 18))
        (app / "main.qml").write_text(HARNESS.replace("@WALLDIR@", str(walls)))
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
        env.update(QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1", QML_IMPORT_PATH=str(imports),
                   QT_LOGGING_RULES="qt.quick.image.debug=true", QT_QUICK_BACKEND="software")
        p = subprocess.run([qml_bin, str(app / "main.qml")], cwd=str(app), env=env, capture_output=True, text=True, timeout=60)
        log = p.stdout + p.stderr
    snaps = {}
    for line in log.splitlines():
        m = re.search(r"W7 (\{.*\})", line)
        if m:
            o = json.loads(m.group(1))
            snaps[o["tag"]] = o
    return p.returncode, log, snaps


class SharedBackdropRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc, cls.log, cls.s = run_harness()

    def test_harness_ran_clean(self):
        self.assertIn("primaryGone", self.s, self.log[-3000:])
        bad = [l for l in self.log.splitlines() if re.search(r"TypeError|ReferenceError|Cannot read|is not a function|Unable to assign|QML .*Error|\.qml:\d+:.*(?:error|Error)", l)]
        self.assertEqual(bad, [], "QML errors:\n" + "\n".join(bad[:20]))

    def test_one_pool_per_screen_one_sync_per_change(self):
        start, clients, moved = self.s["start"], self.s["clients"], self.s["moved"]
        self.assertEqual(start["pools"], 2)
        self.assertEqual(start["views"], 4)
        self.assertTrue(start["viewsShareModel"])
        # one window-list rebuild per glassClients change per screen, however many views (3 on DP-1) draw it
        self.assertEqual(clients["sync1"] - start["sync1"], 1)
        self.assertEqual(moved["sync1"] - clients["sync1"], 3)
        self.assertEqual(moved["sync2"] - clients["sync2"], 3)
        self.assertEqual(clients["rows1"], ["a1", "a2"])
        self.assertEqual(clients["rows2"], ["b1"])
        # every view draws the shared rows: 2 windows x 3 views on DP-1 + 1 x 1 on the second screen
        self.assertEqual(clients["caps"], 2 * 3 + 1)

    def test_sweep_waits_for_every_view(self):
        self.assertEqual(self.s["a2caps"]["n"], 3)
        held = self.s["heldAfterSweep"]
        self.assertEqual(held["rows1"], ["a1", "a2!"], "row dropped while one view still held its capture")
        rel = self.s["released"]
        self.assertEqual(rel["rows1"], ["a1"])
        self.assertEqual(rel["caps"], 1 * 3 + 1)

    def test_relayout_resyncs_then_recaptures_every_view(self):
        rel, lay = self.s["released"], self.s["relayout"]
        self.assertEqual(lay["sync1"] - rel["sync1"], 1)
        self.assertGreaterEqual(lay["snaps"] - rel["snaps"], 3 + 1)

    def test_idle_bar_ignores_windows_below_its_strip_until_a_view_reads_them(self):
        y = {t: self.s[t]["y"] for t in ("idleBelow", "idleIntoStrip", "idleOutOfStrip", "popover", "overlayShown")}
        self.assertEqual(y["idleBelow"], 500, "a move below the strip redrew the idle bar")
        self.assertEqual(y["idleIntoStrip"], 40)
        self.assertEqual(y["idleOutOfStrip"], 600, "a window that left the strip must leave it on screen too")
        self.assertEqual(y["popover"], 800, "a popover must open on the current layout")
        self.assertEqual(y["overlayShown"], 650, "an overlay must open on the current layout")

    def test_maximized_window_covers_the_floating_ones_behind_it(self):
        self.assertEqual(self.s["stacking"]["order"], ["m1 f1 f2", "f1 m1 f2", "f1 m1 f2", "m1 f2 f1"])

    def test_panel_streams_the_windows_behind_it_only_while_they_change(self):
        behind = {t: self.s[t]["behind"] for t in self.s if t.startswith("panel") and "behind" in self.s[t]}
        self.assertEqual(behind, {"panelOpen": True, "panelStill": False, "panelChanged": True, "panelStillAgain": False, "panelStillAfterSwitch": False,
                                  "panelWindowMoved": True, "panelVideo": True, "panelRealtime": True})
        self.assertFalse(any(self.s[t]["beside"] for t in behind if t != "panelRealtime"), "a window beside the panel streamed")
        self.assertEqual([self.s["menuSwitched"][k] for k in ("behind", "beside")], [True, False])
        self.assertEqual(self.s["panelArea"]["r"], [1500, 0, 420, 500])

    def test_texture_reference_for_luminance(self):
        st = self.s["start"]
        self.assertTrue(st["tex1"] and st["tex1IsPrimary"] and st["tex2"])
        self.assertFalse(self.s["primaryGone"]["tex1"], "pool kept the destroyed bar view's texture")

    def test_unplug_drops_pool_and_views(self):
        u = self.s["unplugged"]
        self.assertEqual(u["pools"], 1)
        self.assertEqual(u["sync2"], -1)
        self.assertEqual(u["caps"], 1 * 3)
        self.assertEqual(self.s["primaryGone"]["caps"], 1 * 2)

    def test_one_wallpaper_decode_per_screen(self):
        decodes = [l for l in self.log.splitlines() if "QImageReader size" in l and "scSize" in l]
        per = {n: sum(1 for l in decodes if f"wall-{n}.png" in l) for n in ("DP-1", "HDMI-A-1")}
        # 3 views (3 windows) on DP-1 share one decode, the second screen has its own
        self.assertEqual(per, {"DP-1": 1, "HDMI-A-1": 1}, "\n".join(decodes))
        st = self.s["start"]
        self.assertTrue(st["wall1"].endswith("wall-DP-1.png"))
        self.assertEqual(st["decodeW1"], 960)


def _read(rel):
    return (ROOT / rel).read_text()


class SharedBackdropSource(unittest.TestCase):
    def test_bar_keeps_one_pool_per_screen(self):
        bar = _read("MacShell/MacBar.qml") + "\n" + _read("MacShell/MacBarScreen.qml")
        self.assertRegex(bar, r"Variants \{\s*id: backdropPools\s*model: root\.backdropLoaded \? Quickshell\.screens : \[\]\s*Loader \{\s*id: poolL\s[\s\S]*?setSource\(Qt\.resolvedUrl\(\x22BackdropPool\.qml\x22\)")
        self.assertIn("function backdropPool(name)", bar)
        self.assertIn("it.primary = true;", bar)
        bd = _read("MacShell/Backdrop.qml")
        self.assertIn("model: flatRoot.pool ? flatRoot.pool.model : null", bd)
        self.assertNotIn("ListModel", bd, "views must draw the pool's list, not keep their own")
        self.assertNotIn("function sync()", bd)

    def test_spotlight_backdrop_unloads_while_closed(self):
        bar = _read("MacShell/SpotlightWindow.qml")
        self.assertRegex(bar, r"id: spotBackdrop\s*\n\s*active: barRef\.backdropLoaded && spotWin\.bdWarm")
        self.assertIn("readonly property bool bdWarm: openish || bdLinger", bar)
        self.assertRegex(bar, r"interval: barRef\.overlayUnloadMs; running: !spotWin\.openish && spotWin\.bdLinger")

    def test_mc_dock_desktop_share_the_half_res_decode(self):
        # Mission Control, Dock and Desktop each live in their own window; they share the wallpaper through Qt's pixmap
        # cache, which keys on url + requested size (+ fill mode), so all three must ask for the same half-res size.
        mc = _read("MacShell/MissionControl.qml")
        dock = _read("MacShell/MacDock.qml") + "\n" + _read("MacShell/DockBackdrop.qml")
        desk = _read("MacShell/Desktop.qml")
        mc_key = r"sourceSize\.width: Math\.max\(1, Math\.round\(mcWin\.modelData\.width \* 0\.5 \* \(mcWin\.modelData\.devicePixelRatio \|\| 1\)\)\)"
        # the dimmed wallpaper backdrop and the desktop thumbnail ask for the same decode
        self.assertEqual(len(re.findall(mc_key, mc)), 2)
        # the dock's blur is always >= 8 (glassBlur + dockBlurBoost), so its decode is half the physical width too
        self.assertRegex(dock, r"readonly property real dockBlurBoost: 8|property real dockBlurBoost: 8")
        self.assertRegex(dock, r"readonly property real ts: root\.glassBlur \+ root\.dockBlurBoost >= 8 \? 0\.5 \* win\.devicePixelRatio : 0")
        self.assertRegex(dock, r"sourceSize\.width: flatRoot\.ts > 0 \? bd\.width \* flatRoot\.ts : bd\.width")
        self.assertRegex(desk, r"sourceSize\.width: Math\.max\(1, Math\.round\(width \* 0\.5 \* Math\.max\(1, w\.devicePixelRatio \|\| 1\)\)\)")


if __name__ == "__main__":
    unittest.main()
