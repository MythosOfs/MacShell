import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "MacShell"
FIXTURES = ROOT / "tests" / "fixtures" / "qml_runtime"
QML_BIN = shutil.which("qml6") or "/usr/lib/qt6/bin/qml"

FAULT = re.compile(
    r"\b(?:ReferenceError|TypeError|RangeError|SyntaxError)\b"
    r"|Cannot read property"
    r"|is not a function"
    r"|Unable to assign"
    r"|Binding loop detected"
)

PAL = """QtObject { id: pal
    property bool dark: true
    property string fam: "sans"
    property color accent: "#0a84ff"
    property color fg: "white"
    property color fg2: "gray"
    property color fg3: "gray"
    property color sep: "#333"
    property color hover: "#333"
    property color tile: "#333"
    property color tileBorder: "#444"
    property color btnOff: "#333"
    property color btnHover: "#444"
    property color track: "#444"
    property color content: "#fff"
    property color card: "#222"
    property color cardBorder: "#333"
    property color switchOff: "#333"
}"""


def run_qml(body: str) -> str:
    harness = 'import QtQuick\nimport "%s"\nWindow { visible: true; width: 800; height: 600\n%s\n}\n' % (MAC.as_uri(), body)
    with tempfile.TemporaryDirectory(prefix="item1312-") as d:
        path = Path(d) / "harness.qml"
        path.write_text(harness, encoding="utf-8")
        env = dict(os.environ)
        for name in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(name, None)
        env.update({
            "QT_QPA_PLATFORM": "offscreen",
            "QT_QUICK_BACKEND": "software",
            "QT_FORCE_STDERR_LOGGING": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        proc = subprocess.run([QML_BIN, "-I", str(FIXTURES), str(path)], env=env, capture_output=True, text=True, timeout=20)
        output = proc.stdout + proc.stderr
        faults = [line for line in output.splitlines() if FAULT.search(line)]
        if proc.returncode != 0 or faults:
            raise AssertionError(output)
        return output


class SplitPaletteReferenceTests(unittest.TestCase):
    def test_bar_screen_injects_every_declared_reference(self):
        screen = (MAC / "MacBarScreen.qml").read_text(encoding="utf-8")
        for name in ("NotificationPopups.qml", "WifiContent.qml", "BluetoothContent.qml"):
            src = (MAC / name).read_text(encoding="utf-8")
            declared = set(re.findall(r"^    property var (\w+): null", src, re.M))
            call = re.search(r'setSource\(Qt\.resolvedUrl\("' + re.escape(name) + r'"\),\s*\{(.*?)\}\)', screen, re.S)
            self.assertIsNotNone(call, name)
            injected = dict(re.findall(r"(\w+): ([^,]+?)(?=, \w+:|\s*$)", call.group(1)))
            self.assertGreaterEqual(len(declared), 3, name)
            self.assertEqual(declared - set(injected), set(), f"{name}: references left null")
            self.assertNotIn("null", injected.values(), name)
            self.assertEqual(injected["palRef"], "barPal", name)
            for own in ("menuPop", "cal", "trayPop", "kbPop"):
                self.assertEqual(injected.get(own, own), own, name)
            self.assertEqual(injected.get("notifToastsRef", "barNotifToasts"), "barNotifToasts", name)

    def test_wifi_and_bluetooth_load_without_reference_errors(self):
        out = run_qml(PAL + r"""
  QtObject { id: ui
    property string wifiPrompt: ""
    property int pop: 0
    function wifiPick() {}
    function wifiSubmit() {}
  }
  QtObject { id: after; function restart() {} }
  QtObject { id: bar
    property bool wifiOn: true
    property string wifiSsid: ""
    property int wifiSignal: 0
    property string wifiIp: ""
    property bool wifiScanning: false
    property string wifiError: ""
    property string wifiBusy: ""
    property var wifiNets: []
    property var otherConnections: []
    property color accent: "#0a84ff"
    property bool btOn: true
    property var btDevices: []
    property bool btScanning: false
    property string btError: ""
    property string btBusy: ""
    property bool liquidActive: false
    property string glassShaderUrl: ""
    property real glassLiquid: 1
    property real glassRim: .4
    property real glassGrain: 0.03
    property real glassOpacity: .5
    property color menuBorderColor: "#888"
    property string glassState: ""
    function fontForWeight() { return "sans" }
    function sigLevel() { return 0 }
    function toggleWifi() {}
    function connPendingEntry() { return null }
    function toggleConnection() {}
    function toggleBt() {}
    function scanBt() {}
    function connectBt() {}
    function openSettings() {}
  }
  WifiContent { id: wifi; width: 296; barRef: bar; uiRef: ui; palRef: pal; wifiAfterRef: after }
  BluetoothContent { id: bt; width: 296; barRef: bar; uiRef: ui; palRef: pal }
  property var altPal: ({ dark: true, fam: "sans", accent: "#0a84ff", fg: "white", fg2: "gray", fg3: "gray", sep: "#333", hover: "#333", tile: "#333", tileBorder: "#444", btnOff: "#333", btnHover: "#444", track: "#444", content: "#fff", card: "#222", cardBorder: "#333", switchOff: "#333" })
  Timer { interval: 200; running: true; onTriggered: {
    var before = wifi.inControlCenter || bt.inControlCenter
    wifi.pp = altPal
    bt.pp = altPal
    console.log("WB_OK", before, wifi.inControlCenter, bt.inControlCenter)
    Qt.quit()
  } }
""")
        self.assertIn("WB_OK false true true", out)

    def test_notification_popups_load_with_injected_context(self):
        out = run_qml(PAL + r"""
  ListModel { id: model }
  QtObject { id: bar
    property var notifSummaries: ({})
    property bool notificationsEnabled: true
    property real barH: 28
    property bool effDark: true
    property var notifAi: ({ aiEnabled: false, summaryOn: false })
    property color accent: "#0a84ff"
    property bool notifOpen: false
    property int notifReplyNid: -1
    property string notifReplyScreen: ""
    property var activeFocusProfile: null
    property bool liquidActive: false
    property bool glassDebug: false
    property real glassOpacity: 0.5
    property real glassLiquid: 1
    property real glassRim: 0.4
    property real glassGrain: 0.03
    property real notifBlur: 20
    property color menuBorderColor: "#888"
    property string glassShaderUrl: ""
    property string glassState: ""
    property var glassSrc: null
    function fontForWeight() { return "sans" }
    function notifLifeTick(s) { return s }
  }
  QtObject { id: ui
    property real width: 800
    property real height: 600
    property string pop: "wifi"
    property bool toastsShown: true
    property string ccPage: ""
  }
  QtObject { id: clock; property var date: new Date() }
  QtObject { id: screen; property var modelData: ({ name: "DP-1" }) }
  QtObject { id: ld; property var item: null }
  NotificationPopups { id: popups; barRef: bar; uiRef: ui; clockRef: clock; perScreenRef: screen; batPopLoader: ld; ccLoader: ld; volPopLoader: ld; wifiPopLoader: ld; wxPopLoader: ld; palRef: pal; notifToastsRef: model; menuPop: ld; cal: ld; trayPop: ld; kbPop: ld }
  Timer { interval: 200; running: true; onTriggered: { console.log("INJECTED_OK", popups.palColors === pal, popups.toastsModel === model); Qt.quit() } }
""")
        self.assertIn("INJECTED_OK true true", out)

    def test_notification_popups_fall_back_to_injected_context_names(self):
        out = run_qml(PAL.replace("id: pal", "id: palObj") + r"""
  ListModel { id: model }
  property var pal: palObj
  property var notifToasts: model
  QtObject { id: bar
    property var notifSummaries: ({})
    property bool notificationsEnabled: true
    property real barH: 28
    property bool effDark: true
    property var notifAi: ({ aiEnabled: false, summaryOn: false })
    property color accent: "#0a84ff"
    property bool notifOpen: false
    property int notifReplyNid: -1
    property string notifReplyScreen: ""
    property var activeFocusProfile: null
    property bool liquidActive: false
    property bool glassDebug: false
    property real glassOpacity: 0.5
    property real glassLiquid: 1
    property real glassRim: 0.4
    property real glassGrain: 0.03
    property real notifBlur: 20
    property color menuBorderColor: "#888"
    property string glassShaderUrl: ""
    property string glassState: ""
    property var glassSrc: null
    function fontForWeight() { return "sans" }
    function notifLifeTick(s) { return s }
  }
  QtObject { id: ui
    property real width: 800
    property real height: 600
    property string pop: "spot"
    property bool toastsShown: true
    property string ccPage: ""
  }
  QtObject { id: clock; property var date: new Date() }
  QtObject { id: screen; property var modelData: ({ name: "DP-1" }) }
  QtObject { id: ld; property var item: null }
  NotificationPopups { id: popups; barRef: bar; uiRef: ui; clockRef: clock; perScreenRef: screen; batPopLoader: ld; ccLoader: ld; volPopLoader: ld; wifiPopLoader: ld; wxPopLoader: ld }
  Timer { interval: 200; running: true; onTriggered: {
    console.log("FALLBACK_OK", popups.palColors === pal, popups.toastsModel === notifToasts)
    Qt.quit()
  } }
""")
        self.assertIn("FALLBACK_OK true true", out)

    def test_lglass_tolerates_null_context(self):
        out = run_qml('''LGlass { width: 200; height: 30 }
  Timer { interval: 150; running: true; onTriggered: { console.log("LGLASS_OK"); Qt.quit() } }''')
        self.assertIn("LGLASS_OK", out)


if __name__ == "__main__":
    unittest.main()
