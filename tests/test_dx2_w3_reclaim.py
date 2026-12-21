"""Overlays are reclaimed after use: the window switcher, wallpaper picker, OSD, Spotlight UI, notification popups and the
desktop's right-click menu are URL-loaded and dropped 45 s after they closed; idle glass textures are given back.

The idle-unload, texture-drop and flat-backdrop release logic is run in a headless Qt `qml` process (the blocks are cut
out of the real files, timer intervals shortened); the wiring that needs Quickshell is checked on the source.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MS = ROOT / "MacShell"


def read(name: str) -> str:
    return (MS / name).read_text(encoding="utf-8")


def qml_runtime() -> str:
    for c in (shutil.which("qml6"), "/usr/lib/qt6/bin/qml", shutil.which("qml")):
        if c and os.path.exists(c):
            return c
    raise AssertionError("Qt qml runtime (qt6-declarative) not found")


def run_qml(source: str, timeout: int = 30) -> dict:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
    with tempfile.TemporaryDirectory(prefix="dx2w3-qml-") as td:
        p = Path(td) / "harness.qml"
        p.write_text(source, encoding="utf-8")
        r = subprocess.run([qml_runtime(), str(p)], env=env, capture_output=True, text=True, timeout=timeout)
    out = r.stdout + r.stderr
    m = re.search(r"RESULT (\{.*\})", out)
    if not m:
        raise AssertionError(out[-3000:])
    return json.loads(m.group(1))


def block(text: str, start: str) -> str:
    """The brace-balanced block that `start` opens (or, without a brace on its line, sits in)."""
    k = text.index(start)
    line_end = text.index("\n", k)
    j = text.index("{", k) if "{" in text[k:line_end] else text.rindex("{", 0, k)
    i = text.rindex("\n", 0, j) + 1
    depth = 0
    while True:
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[i:j + 1]
        j += 1


# drives a loader through open / close / reopen / close and records `active` and whether the item exists
LOADER_SCRIPT = """
    property var log: []
    function snap(tag) { log.push(tag + ":" + ldr.active + ":" + (ldr.item !== null)); }
    Component { id: payload; Item { } }
    Timer { running: true; interval: 30; onTriggered: { h.snap("start"); h.openIt(true); tA.start(); } }
    Timer { id: tA; interval: 30; onTriggered: { h.snap("opened"); h.openIt(false); tB.start(); } }
    Timer { id: tB; interval: 60; onTriggered: { h.snap("closedShort"); h.openIt(true); tC.start(); } }
    Timer { id: tC; interval: 200; onTriggered: { h.snap("reopenedPastGrace"); h.openIt(false); tD.start(); } }
    Timer { id: tD; interval: 400; onTriggered: { h.snap("closedLong"); console.log("RESULT " + JSON.stringify({ log: h.log })); Qt.quit(); } }
"""

LOADER_EXPECTED = ["start:false:false", "opened:true:true", "closedShort:true:true",
                   "reopenedPastGrace:true:true", "closedLong:false:false"]


class OverlayIdleUnloadTest(unittest.TestCase):
    """MacBarScreen's OverlayLoader: built on open, kept through a short close, dropped (and the heap collected) 45 s after."""

    def setUp(self):
        self.src = read("MacBarScreen.qml")

    def test_idle_unload_runs(self):
        comp = block(self.src, "component OverlayLoader: Loader {")
        self.assertIn("interval: 45000", comp)
        self.assertRegex(comp, r"active = false; gc\(\);")
        comp = comp.replace("interval: 45000", "interval: 150")
        res = run_qml(f"""import QtQuick
Item {{
    id: h
{comp}
    property bool want: false
    function openIt(v) {{ want = v; }}
    OverlayLoader {{ id: ldr; open: h.want; sourceComponent: payload }}
{LOADER_SCRIPT}
}}
""")
        self.assertEqual(res["log"], LOADER_EXPECTED)

    def test_overlays_use_it_with_literal_urls(self):
        expect = {
            "swWinL": ("barRef.swOpen", "WindowSwitcherWindow.qml"),
            "wpWinL": ("barRef.wpOpen", "WallpaperPickerWindow.qml"),
            "osdWinL": ("barRef.osdVisible", "OsdWindow.qml"),
            "spotWinL": ('ui.pop === "spot"', "SpotlightWindow.qml"),
            "toastL": ("ui.toastsShown && barRef.notificationsEnabled", "NotificationPopups.qml"),
        }
        for lid, (cond, url) in expect.items():
            with self.subTest(loader=lid):
                m = re.search(r"OverlayLoader \{\s*id: " + lid + r"\b(.*?)\n\s*\}", self.src, re.S)
                self.assertTrue(m, lid)
                body = m.group(1)
                self.assertIn("open: " + cond, body)
                self.assertIn(f'{lid}.setSource(Qt.resolvedUrl("{url}"), {{', body)
                self.assertTrue((MS / url).exists(), url)

    def test_no_inline_copies_or_forever_flags_left(self):
        for gone in (r"spotEver", r"wpEver", r"osdEver", r"swEver", r"NotificationPopups \{", r"id: wpWin\b", r"id: osdWin\b", r"id: swWin\b"):
            with self.subTest(gone=gone):
                self.assertIsNone(re.search(gone, self.src), gone)

    def test_popups_geometry_follows_loaded_item(self):
        self.assertRegex(self.src, r"PopGeom \{ id: toastArea; it: toastL\.item \}")


class PaletteTest(unittest.TestCase):
    def test_osd_glyph_and_pips_follow_glass_tint(self):
        src = read("OsdWindow.qml")
        tint = 'barRef.effDark ? "white" : "#1D1D1F"'
        glyph = block(src, "Glyph {")
        self.assertIn("color: " + tint, glyph)
        pips = src[src.index("Repeater"):]
        self.assertIn("color: " + tint, block(pips, "Rectangle {"))
        self.assertNotRegex(src, r'color:\s*"white"\s*$', "an OSD element still has a fixed white")

    def test_wallpaper_picker_uses_panel_palette(self):
        self.assertIn("palRef: barPanelPal", block(read("MacBarScreen.qml"), "id: wpWinL"))
        self.assertNotIn("barPal", read("WallpaperPickerWindow.qml"))

    def test_light_mode_scrim_keeps_dark_text_readable_over_black(self):
        """LGlass draws no light veil: the picker and the OSD put a frosted white layer over it in light mode. #1D1D1F over
        that layer on a black wallpaper must reach WCAG 4.5:1 at every glass setting (alpha evaluated by Qt)."""
        def lin(c):
            return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

        def lum(r, g, b):
            return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

        text = lum(0x1D / 255, 0x1D / 255, 0x1F / 255)
        for name, radius in (("WallpaperPickerWindow.qml", "radius: 28"), ("OsdWindow.qml", "radius: height / 2")):
            with self.subTest(file=name):
                src = read(name)
                scrim = block(src, "color: Qt.rgba(1, 1, 1, ")
                self.assertLess(src.index("LGlass {"), src.index(scrim), "the scrim lies over the glass")
                self.assertLess(src.index(scrim), src.index("MenuBorder {"), "and under the border and content")
                self.assertIn(radius, scrim)
                self.assertIn("visible: !barRef.effDark", scrim)
                self.assertIn("anchors.fill: parent", scrim)
                m = re.search(r"color: Qt\.rgba\(1, 1, 1, (.+)\)\n", scrim)
                self.assertTrue(m, scrim)
                cases = [(rt, gi) for rt in ("false", "true") for gi in (0.35, 0.5, 1.0, 1.6)]
                checks = ",".join(f"(function (barRef) {{ return {m.group(1)}; }})({{ reduceTransparency: {rt}, glassIntensity: {gi} }})"
                                  for rt, gi in cases)
                res = run_qml(f"import QtQuick\nItem {{ Component.onCompleted: {{ console.log('RESULT ' + JSON.stringify({{ a: [{checks}] }})); Qt.quit(); }} }}\n")
                for (rt, gi), a in zip(cases, res["a"]):
                    bg = lum(a, a, a)       # white at alpha a over black
                    self.assertGreaterEqual((bg + 0.05) / (text + 0.05), 4.5, f"reduceTransparency={rt} intensity={gi} alpha={a}")

    def test_wallpaper_picker_secondary_text_uses_fg2(self):
        src = read("WallpaperPickerWindow.qml")
        self.assertIn("color: palRef.fg2", block(src, 'text: I18n.tr("Search")'))
        self.assertIn("color: palRef.fg2", block(src, "id: wpSub"))


class DesktopContextOverlayTest(unittest.TestCase):
    def setUp(self):
        self.desk = read("Desktop.qml")
        self.ov = read("DesktopContextOverlay.qml")

    def test_menu_and_sheets_live_on_top_layer(self):
        self.assertIn("WlrLayershell.layer: WlrLayer.Top", self.ov)
        for part in ("DockGlassPanel {", "id: renameSheet", "id: linkSheet", "ov.ctx.run(mrow.modelData.k)"):
            self.assertIn(part, self.ov)
        for gone in ("id: renameSheet", "id: linkSheet", "DockGlassPanel {\n                    id: dctx"):
            self.assertNotIn(gone, self.desk)

    def test_desktop_loads_it_lazily(self):
        ldr = block(self.desk, "id: ctxL")
        self.assertIn('ctxL.setSource(Qt.resolvedUrl("DesktopContextOverlay.qml"), {', ldr)
        self.assertIn("active: false", ldr)
        self.assertIn("interval: 45000", ldr)
        self.assertRegex(ldr, r"ctxL\.active = false; gc\(\);")
        self.assertIn("readonly property var ctxOverlay: ctxL.item", self.desk)

    def test_overlay_loader_unloads_after_menu_and_sheets_close(self):
        ldr = block(self.desk, "id: ctxL").replace("interval: 45000", "interval: 150")
        ldr = ldr.replace("Component.onCompleted: ctxL.setSource(", "// ").replace("Loader {", "Loader {\n sourceComponent: payload", 1)
        ldr = ldr.replace("id: ctxL", "id: ldr").replace("ctxL.", "ldr.")
        res = run_qml(f"""import QtQuick
Item {{
    id: h
    QtObject {{ id: dctx; property bool open: false }}
    QtObject {{ id: w; property bool ctxSheetOpen: false }}
    function openIt(v) {{ dctx.open = v; }}
{ldr}
{LOADER_SCRIPT}
}}
""")
        self.assertEqual(res["log"], LOADER_EXPECTED)

    def test_menu_closes_after_its_action(self):
        run = block(self.desk, "function run(k)")
        self.assertIn("w.ctxOverlay.beginRename(it)", run)
        self.assertIn("w.ctxOverlay.beginLink()", run)
        body = [ln.strip() for ln in run.splitlines() if ln.strip() and not ln.strip().startswith("//")]
        self.assertEqual(body[-2], "dctx.item = undefined;", "the menu must close after the sheet it opens, not before")

    def test_rename_rescans(self):
        self.assertIn("ov.app.rescanSoon();", self.ov)
        self.assertRegex(self.desk, r"function rescanSoon\(\) \{ rescan\.restart\(\); \}")

    def test_probe_decode_is_capped(self):
        self.assertRegex(self.desk, r"readonly property int probeCap: 4096")
        self.assertRegex(self.desk, r"id: probe;[^\n]*sourceSize: Qt\.size\(previewSheet\.probeCap, previewSheet\.probeCap\)")
        self.assertRegex(self.desk, r"Math\.max\(probe\.implicitWidth, probe\.implicitHeight\) < previewSheet\.probeCap")

    def test_capped_probe_reports_real_size_only_below_cap(self):
        with tempfile.TemporaryDirectory(prefix="dx2w3-png-") as td:
            for name, (w, hgt) in {"small": (100, 50), "big": (5000, 300)}.items():
                write_gray_png(Path(td) / f"{name}.png", w, hgt)
            res = run_qml(f"""import QtQuick
Item {{
    Image {{ id: small; asynchronous: false; sourceSize: Qt.size(4096, 4096); source: "{Path(td).as_uri()}/small.png" }}
    Image {{ id: big; asynchronous: false; sourceSize: Qt.size(4096, 4096); source: "{Path(td).as_uri()}/big.png" }}
    Component.onCompleted: {{
        console.log("RESULT " + JSON.stringify({{ small: [small.implicitWidth, small.implicitHeight], big: [big.implicitWidth, big.implicitHeight] }}));
        Qt.quit();
    }}
}}
""")
        self.assertEqual(res["small"], [100, 50])
        self.assertEqual(max(res["big"]), 4096, "a capped decode no longer has the picture's real size")


def write_gray_png(path: Path, w: int, h: int) -> None:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = (b"\x00" + b"\x80" * w) * h
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class GlassTextureReleaseTest(unittest.TestCase):
    def test_widget_glass_drops_and_recaptures(self):
        res = run_qml(f"""import QtQuick
import "{MS.as_uri()}" as MS
Item {{
    id: h
    width: 200; height: 200
    MS.WidgetGlassSource {{ id: gs; screenW: 320; screenH: 180; wallUrl: "/tmp/none.png"; glassBlur: 12 }}
    function find(o, prop) {{
        var r = [];
        for (var i = 0; i < o.children.length; i++) {{
            var c = o.children[i];
            if (c[prop] !== undefined) r.push(c);
            r = r.concat(h.find(c, prop));
        }}
        return r;
    }}
    function state() {{
        var srcs = [], img = h.find(gs, "fillMode")[0];
        for (var i = 0; i < gs.children.length; i++) if (gs.children[i].hideSource !== undefined) srcs.push(gs.children[i]);
        return {{ dropped: gs.texDropped, img: String(img.source), live: srcs.map(function (s) {{ return s.live; }}),
                 held: srcs.map(function (s) {{ return s.sourceItem !== null; }}), step: gs.capStep }};
    }}
    property var snap: ({{}})
    Timer {{ running: true; interval: 50; onTriggered: {{ h.snap.on = h.state(); gs.hasGlassWidgets = false; h.snap.leaving = h.state(); tA.start(); }} }}
    Timer {{ id: tA; interval: 400; onTriggered: {{ h.snap.off = h.state(); gs.hasGlassWidgets = true; tB.start(); }} }}
    Timer {{ id: tB; interval: 100; onTriggered: {{ h.snap.back = h.state(); console.log("RESULT " + JSON.stringify(h.snap)); Qt.quit(); }} }}
}}
""")
        self.assertEqual(res["on"]["held"], [True, True])
        self.assertEqual(res["on"]["live"], [False, False])
        self.assertTrue(res["on"]["img"].endswith("/tmp/none.png"))
        # first live with the source still set (Qt frees a layer only while live), then the source is dropped
        self.assertEqual(res["leaving"]["live"], [True, True])
        self.assertEqual(res["leaving"]["held"], [True, True])
        self.assertTrue(res["off"]["dropped"])
        self.assertEqual(res["off"]["held"], [False, False])
        self.assertEqual(res["off"]["img"], "")
        self.assertEqual(res["back"]["held"], [True, True])
        self.assertEqual(res["back"]["live"], [False, False])
        self.assertTrue(res["back"]["img"].endswith("/tmp/none.png"))
        self.assertEqual(res["back"]["step"], 2, "turning back on recaptures both stages")

    def test_backdrop_passes_release_to_widget_glass(self):
        src = read("Backdrop.qml")
        self.assertIn("hasGlassWidgets: !flatRoot.flatReleased", block(src, "sourceComponent: WidgetGlassSource {"))

    def test_backdrop_flat_copy_released_when_idle(self):
        src = read("Backdrop.qml")
        flat = block(src, "id: flatSrc")
        self.assertIn("sourceItem: flatRoot.flatReleased ? null : bd", flat)
        self.assertIn("live: flatRoot.flatReleasing || (bd.hostShown && flatRoot.needed)", flat)
        i = src.index("readonly property bool flatIdle")
        logic = src[i:src.index("\n", src.index("id: flatDropT"))]
        self.assertIn("interval: 5000", logic)
        logic = logic.replace("interval: 5000", "interval: 150")
        # `log` records every change of "live:source set"; "@tag" marks a step. Qt frees the layer only if the source goes
        # away after a frame synced it live, and the empty source is synced while still live: so a release must read
        # true:true -> (frames) -> true:false -> false:false, and must wait while the window renders nothing.
        res = run_qml(f"""import QtQuick
import QtQuick.Window
Window {{
    id: h
    width: 64; height: 64; visible: true
    Item {{
        id: flatRoot
        property bool needed: true
        Item {{ id: bd; property bool hostShown: true }}
        ShaderEffectSource {{
            id: flatSrc
            sourceItem: flatRoot.flatReleased ? null : bd
            live: flatRoot.flatReleasing || (bd.hostShown && flatRoot.needed)
            onLiveChanged: h.rec()
            onSourceItemChanged: {{ if (!sourceItem) h.dropFrames.push(flatRoot.flatFrames); h.rec(); }}
        }}
        {logic}
    }}
    property var log: []
    property var dropFrames: []
    function rec() {{ var s = flatSrc.live + ":" + (flatSrc.sourceItem !== null); if (log[log.length - 1] !== s) log.push(s); }}
    function mark(tag) {{ log.push("@" + tag); }}
    Timer {{ running: true; interval: 20; onTriggered: {{ h.rec(); flatRoot.needed = false; tA.start(); }} }}
    Timer {{ id: tA; interval: 250; onTriggered: {{ bd.hostShown = false; tB.start(); }} }}
    Timer {{ id: tB; interval: 80; onTriggered: {{ h.mark("grace"); tC.start(); }} }}
    Timer {{ id: tC; interval: 500; onTriggered: {{ h.mark("released"); flatRoot.needed = true; bd.hostShown = true; h.mark("back"); tD.start(); }} }}
    Timer {{ id: tD; interval: 20; onTriggered: {{ bd.hostShown = false; flatRoot.needed = false; tE.start(); }} }}
    Timer {{ id: tE; interval: 60; onTriggered: {{ flatRoot.needed = true; tF.start(); }} }}
    Timer {{ id: tF; interval: 300; onTriggered: {{ h.mark("cancelled"); h.visible = false; flatRoot.needed = false; tG.start(); }} }}
    Timer {{ id: tG; interval: 500; onTriggered: {{ h.mark("hiddenWaits"); h.visible = true; tH.start(); }} }}
    Timer {{ id: tH; interval: 500; onTriggered: {{ h.mark("shownReleases"); console.log("RESULT " + JSON.stringify({{ log: h.log, dropFrames: h.dropFrames }})); Qt.quit(); }} }}
}}
""")
        self.assertEqual(res["log"], [
            "true:true",
            "false:true",                   # not needed: the release starts even while the window is still shown
            "true:true",                    # live with the source still set
            "true:false",                   # source dropped while still live
            "@grace",
            "false:false",
            "@released",
            "false:true",                   # needed again: the source comes back first ...
            "true:true",                    # ... and is live once its window shows
            "@back",
            "false:true",                   # needed again during the grace: nothing is dropped
            "@cancelled",
            "true:true",                    # window renders nothing: the release waits for frames
            "@hiddenWaits",
            "true:false",
            "false:false",
            "@shownReleases",
        ])
        self.assertTrue(res["dropFrames"] and all(n >= 2 for n in res["dropFrames"]), res["dropFrames"])


if __name__ == "__main__":
    unittest.main()
