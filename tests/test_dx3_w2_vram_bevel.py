"""DX3-W2: bar/backdrop/Spotlight idle VRAM and bar bevel (source-level contracts; VRAM itself is measured by the headless harness)."""
from __future__ import annotations

import pathlib
import re
import unittest

MS = pathlib.Path(__file__).resolve().parent.parent / "MacShell"


def read(name):
    return (MS / name).read_text()


class BackdropVram(unittest.TestCase):
    def test_downscale_threshold_is_4px_everywhere(self):
        self.assertIn("barRef.glassBlur >= 4 ? 0.5 * winRef.devicePixelRatio : 0", read("Backdrop.qml"))
        self.assertIn("barRef.glassBlur >= 4 ? 0.5 *", read("BackdropPool.qml"))
        self.assertNotIn("glassBlur >= 8", read("Backdrop.qml") + read("BackdropPool.qml"))

    def test_flat_copy_follows_needed_only(self):
        self.assertIn("readonly property bool flatIdle: !flatRoot.needed\n", read("Backdrop.qml"))

    def test_strip_only_captures_top_strip(self):
        bd = read("Backdrop.qml")
        m = re.search(r"id: flatSrc(.*?)textureSize", bd, re.S)
        self.assertTrue(m)
        self.assertIn("height: flatRoot.stripOnly ? flatRoot.stripH : parent.height", m.group(1))
        self.assertIn("sourceRect: Qt.rect(0, 0, width, height)", m.group(1))
        self.assertRegex(bd, r"stripH: Math\.min\(height, barRef\.barH \+ \d+\)")

    def test_strip_mode_ends_before_any_popover_needs_the_full_region(self):
        bar = read("MacBarScreen.qml")
        m = re.search(r"it\.stripOnly = Qt\.binding\(function \(\) \{ return (.*?); \}\);", bar)
        self.assertTrue(m)
        for cond in ("barRef.barGlass", "!ui.anyVisible", 'ui.pop === ""', "!ui.barCaptureWarm"):
            self.assertIn(cond, m.group(1))


class LazyWindows(unittest.TestCase):
    def test_wifi_bt_spotlight_load_by_url(self):
        bar = read("MacBarScreen.qml")
        for lid, kind, cond, url in (
            ("wifiPopL", "PopLoader", 'ui.pop === "wifi"', "WifiPopover.qml"),
            ("btPopL", "PopLoader", 'ui.pop === "bt"', "BtPopover.qml"),
            ("spotWinL", "OverlayLoader", 'ui.pop === "spot"', "SpotlightWindow.qml"),
        ):
            with self.subTest(loader=lid):
                m = re.search(kind + r" \{\s*id: " + lid + r"\b(.*?)\n\s*\}", bar, re.S)
                self.assertTrue(m)
                self.assertIn("open: " + cond, m.group(1))
                self.assertIn(f'{lid}.setSource(Qt.resolvedUrl("{url}")', m.group(1))
                self.assertTrue((MS / url).exists())
        self.assertNotRegex(bar, r"PanelWindow \{\s*id: spotWin\b")
        self.assertNotIn("sourceComponent: Item {\n                            id: wifiPop", bar)

    def test_unload_collects_the_js_heap(self):
        bar = read("MacBarScreen.qml")
        for timer in ("popIdleT", "overlayIdleT"):
            self.assertRegex(bar, rf"id: {timer}; interval: 45000; onTriggered: if \(![a-zA-Z]+\.open\) \{{ [a-zA-Z]+\.active = false; gc\(\); [a-z]+FrameT\.start\(\); \}}")

    def test_spotlight_window_keeps_layer_and_focus(self):
        win = read("SpotlightWindow.qml")
        self.assertIn('WlrLayershell.namespace: "macspot"', win)
        self.assertIn('WlrKeyboardFocus.Exclusive', win)
        self.assertIn("Qt.Key_Escape", read("MacBarSpotlightKeys.qml"))

    def test_spotlight_popcount_balanced_on_destruction(self):
        win = read("SpotlightWindow.qml")
        self.assertIn("Component.onDestruction: if (countedPop)", win)
        self.assertIn("Component.onCompleted: syncPopCount()", win)


class BarBevel(unittest.TestCase):
    def test_bar_strip_is_flat_without_shadow(self):
        bar = read("MacBarScreen.qml")
        m = re.search(r"id: barGlassStrip(.*?)onShaderError", bar, re.S)
        self.assertTrue(m)
        self.assertIn("shadowAmt: 0", m.group(1))
        self.assertIn("flatInner: 1", m.group(1))

    def test_full_width_strip_clamps_bezel(self):
        self.assertIn("g.cornerR === 0 ? Math.min(g.height * 0.36, 6)", read("LGlass.qml"))

    def test_tray_icon_falls_back_to_a_glyph(self):
        bar = read("BarTray.qml")
        self.assertIn("id: trayImg", bar)
        self.assertRegex(bar, r"Glyph \{\s*visible: trayImg\.status !== Image\.Ready")


if __name__ == "__main__":
    unittest.main()
