"""Control Center: keyboard use of the sliders and pages, Bluetooth failures, missing brightness control, readable errors.

Runs the shipped MacBar, hub backend and ControlCenterPanel offscreen (tests/macbar_rt.py: own sandbox, stubbed bluetoothctl).
Only the layer-shell window is a stand-in; its key handling is cut out of MacBarScreen.qml.
CC_SHOTS=<dir> also saves the pictures of the states under test.
"""
import os
import re
import shutil
import unittest
from pathlib import Path

from macbar_rt import ROOT, SCREEN, Sandbox

SHOTS = os.environ.get("CC_SHOTS")
MAC = "AA:BB:CC:DD:EE:FF"
SINK = """
pw-cli create-node adapter '{ factory.name=support.null-audio-sink node.name=testsink node.description=testsink media.class=Audio/Sink object.linger=true audio.position=[FL FR] }' >/dev/null
i=0; until pw-metadata 0 default.audio.sink 2>/dev/null | grep -q testsink || [ $i -gt 60 ]; do
    pw-metadata 0 default.audio.sink '{"name":"testsink"}' Spa:String:JSON >/dev/null 2>&1; sleep 0.05; i=$((i+1)); done
"""


def contrast(a, b):
    lin = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    la, lb = (0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]) for c in (a, b))
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def function(source, name):
    start = source.index(f"function {name}(")
    depth = 0
    for i in range(source.index("{", start), len(source)):
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        if depth == 0:
            return source[start:i + 1]
    raise AssertionError(name)


def screen():
    src = (ROOT / "MacShell/MacBarScreen.qml").read_text(encoding="utf-8")
    keys = (ROOT / "MacShell/MacBarPopKeys.qml").read_text(encoding="utf-8").replace("uiCtx.", "ui.")
    # the panel's signals and the state they carry, as declared next to the key handler
    decl = "\n".join(re.findall(r"^\s*(?:property (?:string|int) ccKb\w+: \S+|signal ccKb\w+\(.*?\))", src, re.M))
    params = SCREEN.split("{", 1)[1].rsplit("}", 1)[0]
    return """
import QtQuick
import QtQuick.Window
import "MenuBar.js" as MenuBar
Window {
    id: win
    visible: true; width: 460; height: 560
    %s
    function start() {
        barRef.testUi = ui;
        btC.createObject(null);
        ccL.setSource(Qt.resolvedUrl("ControlCenterPanel.qml"), { barCtx: barRef, uiCtx: ui, ccPalCtx: barCcPal, palCtx: barPal,
            hostLoader: ccL, wifiContentComp: wifiC, btContentComp: btC });
    }
    Timer { interval: 20; running: true; onTriggered: win.start() }
    Component { id: wifiC; Item { property var pp; property bool showBack; signal back() } }
    Component { id: btC; Loader {
        id: btL
        property var pp: barPal
        property bool showBack: false
        signal back()
        Component.onCompleted: setSource(Qt.resolvedUrl("BluetoothContent.qml"), { barRef: barRef, uiRef: ui, palRef: barPal, pp: Qt.binding(() => btL.pp), showBack: true })
    } }
    Item {
        id: ui
        anchors.fill: parent
        property string pop: "cc"
        property string ccPage: ""
        property string ccQuery: ""
        property bool ccEdit: false
        property string ccPinHover: ""
        property string wifiPrompt: ""
        property bool isMenu: false
        property var menuSubStack: []
        property var trayStack: []
        property var glassSrc: null
        function openPop(p) { pop = p; }
        %s
        %s
        %s
        function key(k) { var ev = { key: k, accepted: false }; popKey(ev); return ev.accepted; }
        function each(o, fn) { if (!o) return; fn(o); for (var i = 0; o.children && i < o.children.length; i++) each(o.children[i], fn); }
        function text(s) { var r = null; each(ccL, o => { if (o.text === s && o.visible && r === null) r = o; }); return r; }
        function shot(name, fn) { ui.parent.grabToImage(r => { r.saveToFile("@DIR@/" + name + ".png"); fn(); }); }
        Rectangle { anchors.fill: parent; color: barCcPal.dark ? "#3a3f4a" : "#b9c4d6" }
        Loader { id: ccL; anchors.fill: parent }
    }
}
""" % (params, decl, function(keys, "ccStep"), function(keys, "popKey"))


class ControlCenter(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        shell = self.box.dir / "cfg/MacShell"
        (shell / "MacBarScreen.qml").write_text(screen().replace("@DIR@", str(self.box.dir)), encoding="utf-8")
        bar = shell / "MacBar.qml"
        src = bar.read_text(encoding="utf-8").replace("Scope {\n", "Scope {\n    property var testUi: null\n    property var testDevices: null\n", 1)
        src = src.replace("btDevices: BluetoothModel", "btDevices: testDevices || BluetoothModel", 1)
        bar.write_text(src, encoding="utf-8")
        self.box.stub("ddcutil", "exit 1")
        self.box.stub("rfkill", "exit 0")
        self.box.stub("bluetoothctl", "exit 0")
        self.box.settings(language="en", reduceMotion=True)

    def run_cc(self, js, name="", controls=("wifi", "bluetooth", "focus", "display", "sound", "kbbacklight"), **kw):
        settings = kw.pop("settings", {})
        self.box.settings(**{"language": "en", "reduceMotion": True, "ccControls": list(controls), **settings})
        end = f'ui.shot("{name}", () => done(out))' if name and SHOTS else "done(out)"
        out = self.box.bar("""
            var ui, out = {};
            function finish() { after(500, () => { %s; }); }
            when(() => bar.testUi && bar.testUi.text("Sound") !== null, () => after(900, () => { ui = bar.testUi; %s }));
        """ % (end, js), **kw)
        if SHOTS and name:
            Path(SHOTS).mkdir(parents=True, exist_ok=True)
            shutil.copy(self.box.dir / f"{name}.png", SHOTS)
        return out

    # ── keyboard ──
    def test_arrows_move_the_focused_slider(self):
        out = self.run_cc("""
            bar.brightMode = "bl"; bar.brightness = 0.5;
            bar.kbBrightAvailable = true; bar.kbBrightness = 0.2;
            ui.ccKbId = "display"; ui.key(Qt.Key_Right); ui.key(Qt.Key_Right); out.up = bar.brightness;
            ui.key(Qt.Key_Left); out.down = bar.brightness;
            ui.ccKbId = "kbbacklight"; ui.key(Qt.Key_Right); out.kb = bar.kbBrightness;
            out.other = bar.brightness;
            finish();""", "keyboard-slider")
        self.assertAlmostEqual(out["up"], 0.6)
        self.assertAlmostEqual(out["down"], 0.55)
        self.assertAlmostEqual(out["kb"], 0.25)
        self.assertAlmostEqual(out["other"], 0.55, msg="only the focused control moves")

    def test_sound_by_keyboard(self):
        out = self.run_cc("""
            when(() => bar.sink && bar.sink.audio && bar.sink.ready, () => {
                var a = bar.sink.audio;
                a.muted = false; a.volume = 0.5; ui.ccKbId = "sound";
                after(200, () => { ui.key(Qt.Key_Right);
                after(200, () => { out.up = a.volume; ui.key(Qt.Key_Return);
                after(200, () => { out.muted = a.muted; ui.key(Qt.Key_Left);
                after(200, () => { out.leftKeepsMute = a.muted; ui.key(Qt.Key_Right);
                after(200, () => { out.rightUnmutes = !a.muted; finish(); }); }); }); }); });
            });""", pipewire=True, before=SINK)
        self.assertAlmostEqual(out["up"], 0.55, places=2)
        self.assertTrue(out["muted"], "Return mutes")
        self.assertTrue(out["leftKeepsMute"])
        self.assertTrue(out["rightUnmutes"])

    def test_right_opens_the_page_of_a_control(self):
        out = self.run_cc("""
            var pages = [];
            for (var id of ["wifi", "bluetooth", "focus"]) {
                ui.ccPage = ""; ui.ccKbId = id; ui.key(Qt.Key_Left); pages.push(ui.ccPage); ui.key(Qt.Key_Right); pages.push(ui.ccPage);
            }
            ui.key(Qt.Key_Escape); pages.push(ui.ccPage);
            out.pages = pages; finish();""")
        self.assertEqual(out["pages"], ["", "wifi", "", "bt", "", "focus", ""])

    def test_arrows_without_a_focused_control_do_nothing(self):
        out = self.run_cc("""bar.brightMode = "bl"; bar.brightness = 0.5;
            out.used = ui.key(Qt.Key_Right); out.v = bar.brightness; out.page = ui.ccPage; finish();""")
        self.assertEqual(out, {"used": False, "v": 0.5, "page": ""})

    # ── Bluetooth ──
    def test_refused_disconnect_is_reported(self):
        self.box.stub("bluetoothctl", 'case "$1" in info) echo "Connected: yes";; disconnect) echo "Failed to disconnect"; exit 1;; esac')
        out = self.run_cc(f"""bar.connectBt("{MAC}", true);
            when(() => bar.btBusy === "", () => after(200, () => {{ out.error = bar.btError; finish(); }}));""")
        self.assertEqual(out["error"], "Could not disconnect the device.")

    def test_device_that_is_gone_anyway_is_no_error(self):
        self.box.stub("bluetoothctl", 'case "$1" in info) echo "Connected: no";; disconnect) exit 1;; esac')
        out = self.run_cc(f"""bar.connectBt("{MAC}", true);
            when(() => bar.btBusy === "", () => after(200, () => {{ out.error = bar.btError; finish(); }}));""")
        self.assertEqual(out["error"], "")

    def test_errors_are_translated(self):
        self.box.stub("bluetoothctl", 'case "$1" in info) echo "Paired: yes";; connect) echo nothing; exit 1;; esac')
        out = self.run_cc(f"""bar.language = "de"; bar.connectBt("{MAC}", false);
            when(() => bar.btBusy === "", () => after(200, () => {{ out.error = bar.btError; finish(); }}));""")
        self.assertEqual(out["error"], "Verbindung zum Gerät fehlgeschlagen.")

    def test_refused_power_on_is_reported(self):
        self.box.stub("bluetoothctl", "exit 1")
        out = self.run_cc("""bar.toggleBt(); out.during = bar.btOn;
            when(() => !bar.btOn, () => after(100, () => {
                out.tile = ui.text("Unavailable") !== null;
                ui.ccKbId = "bluetooth"; ui.key(Qt.Key_Right);
                after(300, () => { out.page = ui.text("Could not turn Bluetooth on.") !== null; finish(); });
            }));""", "bluetooth-power", controls=("wifi", "bluetooth", "sound"))
        self.assertEqual(out, {"during": True, "tile": True, "page": True})

    def test_next_toggle_clears_the_power_error(self):
        self.box.stub("bluetoothctl", "exit 1")
        out = self.run_cc("""bar.toggleBt();
            when(() => !bar.btOn, () => { bar.toggleBt(); out.error = bar.btError; finish(); });""")
        self.assertEqual(out["error"], "")

    def test_other_devices_wait_while_one_connects(self):
        out = self.run_cc(f"""
            bar.testDevices = ["Headphones", "Mouse"].map((n, i) => ({{ mac: "0" + i, name: n, icon: "", connected: false, paired: true }}));
            bar.btOpt = 1; ui.ccPage = "bt"; bar.btBusy = "00";
            function row(n) {{ return ui.text(n).parent; }}
            function clickable(n) {{ var r = false; ui.each(row(n), o => {{ if (o.containsMouse !== undefined && o.enabled) r = true; }}); return r; }}
            after(400, () => {{
                out.busy = [row("Headphones").opacity, row("Mouse").opacity < 0.6, clickable("Headphones"), clickable("Mouse")];
                var fin = () => {{ bar.btBusy = ""; after(100, () => {{ out.idle = [row("Mouse").opacity, clickable("Headphones"), clickable("Mouse")]; done(out); }}); }};
                {'ui.shot("bluetooth-busy", fin)' if SHOTS else "fin()"};
            }});""", "bluetooth-busy")
        self.assertEqual(out["busy"], [1, True, False, False])
        self.assertEqual(out["idle"], [1, True, True])

    def test_error_text_is_readable(self):
        for dark, backing in ((False, (0.96, 0.96, 0.98)), (True, (0.11, 0.11, 0.13))):
            with self.subTest(dark=dark):
                self.setUp()
                out = self.run_cc("""bar.btError = "Broken"; ui.ccPage = "bt";
                    after(400, () => { var c = ui.text("Broken").color; out.c = [c.r, c.g, c.b]; out.dark = bar.ccDark; finish(); });""",
                    f"error-{'dark' if dark else 'light'}", settings={"darkMode": dark})
                self.assertEqual(out["dark"], dark)
                self.assertGreaterEqual(contrast(out["c"], backing), 4.5)

    # ── layout and missing hardware ──
    def test_display_without_brightness_control_says_so(self):
        out = self.run_cc("""
            var slider = t => { var r = null; ui.each(ui.text(t).parent, o => { if (o.leftKind !== undefined) r = o; }); return r; };
            bar.kbBrightAvailable = true; bar.brightness = 0.5; bar.brightMode = "none";
            out.off = [slider("Display").enabled, ui.text("Unavailable") !== null];
            ui.ccKbId = "display"; ui.key(Qt.Key_Right); out.v = bar.brightness;
            bar.brightMode = "ddc"; out.on = [slider("Display").enabled, ui.text("Unavailable") !== null];
            bar.brightMode = "none"; finish();""", "display-unavailable")
        self.assertEqual(out, {"off": [False, True], "v": 0.5, "on": [True, False]})

    def test_edit_badge_leaves_every_slider_title_free(self):
        out = self.run_cc("""ui.ccEdit = true;
            after(400, () => { out.x = ["Display", "Sound", "Keyboard Brightness"].map(t => ui.text(t).x); finish(); });""", "edit-mode")
        self.assertEqual(out["x"], [28, 28, 28])     # the remove badge covers the first 17 px of a tile


if __name__ == "__main__":
    unittest.main()
