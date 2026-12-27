"""Item 792 (R13d-3, R13d-10, R13d-12): the Wi-Fi password survives a finishing scan, tiles show what really runs."""
import unittest

from macbar_rt import Sandbox
from strict_timing import STRICT_TIMING

WIFI_SETTLE_MS = 200 if STRICT_TIMING else 500
NIGHT_SETTLE_MS = 4000 if STRICT_TIMING else 6000
KILL_SETTLE_MS = 500 if STRICT_TIMING else 1200
RESTART_SETTLE_MS = 2500 if STRICT_TIMING else 4000
TEMP_CHANGE_MS = 500 if STRICT_TIMING else 1200
TEMP_CHECK_MS = 1500 if STRICT_TIMING else 3000
OFF_STOP_MS = 3500 if STRICT_TIMING else 6000
BG_WARMUP_S = "0.3" if STRICT_TIMING else "1.0"

WIFI = """
property string wifiPrompt: ""
function wifiPick(n) { wifiPrompt = n.ssid; }
function wifiSubmit(ssid, pw) { wifiPrompt = ""; }
property var pop: ""
readonly property alias wifi: wifiL.item
FloatingWindow { visible: true; implicitWidth: 340; implicitHeight: 500
    FocusScope { anchors.fill: parent; focus: true; Loader { id: wifiL; width: 340; active: false; source: "WifiContent.qml" } } }
function find(item, cond) {
    if (cond(item)) return item;
    for (var i = 0; i < item.children.length; i++) { var f = find(item.children[i], cond); if (f) return f; }
    return null;
}
function field() { return find(wifi, o => o.echoMode === TextInput.Password && o.visible); }
function row(name) { return find(wifi, o => o.text === name && o.visible) !== null; }
function net(ssid, signal) { return { ssid: ssid, signal: signal, secure: true, inUse: false, saved: false }; }
"""


class WifiPasswordTest(unittest.TestCase):
    def test_password_and_focus_survive_the_end_of_a_scan(self):
        out = Sandbox(self).bar("""
            bar.wifiOpt = 1; bar.wifiNets = [net("Home", 80)];
            wifiL.setSource("WifiContent.qml", { barRef: bar, uiRef: t, palRef: bar.ccPal, wifiAfterRef: null }); wifiL.active = true;
            when(() => wifi && row("Home"), () => {
                wifiPrompt = "Home";
                when(() => field() !== null, () => {
                    field().text = "geheim12";
                    var before = field().focus, o = {};
                    bar.wifiNets = [net("Home", 78), net("Cafe", 40)];
                    after(200, () => {
                        o = { before: before, text: field().text, focus: field().focus };
                        bar.wifiNets = [];
                        after(200, () => {
                            o.empty = field() ? field().text : "gone";
                            bar.wifiNets = [net("Home", 78), net("Cafe", 40)];
                            wifiPrompt = "";
                            when(() => row("Cafe"), () => done(o));
                        });
                    });
                });
            });""".replace("after(200,", f"after({WIFI_SETTLE_MS},"), items=WIFI)
        self.assertEqual(out, {"before": True, "text": "geheim12", "focus": True, "empty": "geheim12"})


class RealStateTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox(self)
        self.box.stub("notify-send", "")

    def switch_on(self, prop, js=None):
        if js is None:
            js = "after(" + str(NIGHT_SETTLE_MS) + ", () => done({ on: bar.%s }))"
        return self.box.bar(f"bar.{prop} = true; " + js.replace("%s", prop))

    def test_night_shift_goes_off_when_hyprsunset_keeps_failing(self):
        self.box.stub("hyprsunset", "exit 1")
        self.assertEqual(self.switch_on("nightOn"), {"on": False})
        self.assertEqual(len(self.box.calls("hyprsunset")), 2, "one restart")
        self.assertEqual(len(self.box.calls("notify-send")), 1)

    def test_night_shift_goes_off_without_hyprsunset(self):
        (self.box.bin / "hyprsunset").write_text("#!/nonexistent/interpreter\n")
        (self.box.bin / "hyprsunset").chmod(0o755)
        self.assertEqual(self.switch_on("nightOn"), {"on": False})
        self.assertEqual(len(self.box.calls("notify-send")), 1)

    def test_killed_hyprsunset_comes_back_once(self):
        self.box.stub("hyprsunset", "exec sleep 1000")
        js = """after(500, () => { sh("pkill -x sleep"); after(2500, () =>
            proc.createObject(t, { command: ["pgrep", "-c", "-r", "R,S", "-x", "sleep"], fn: n => done({ on: bar.%s, n: n }) })); })"""
        js = js.replace("after(500,", f"after({KILL_SETTLE_MS},").replace("after(2500,", f"after({RESTART_SETTLE_MS},")
        out = self.switch_on("nightOn", js)
        self.assertEqual(out, {"on": True, "n": "1"})
        self.assertEqual(self.box.calls("notify-send"), [])

    def test_colour_temperature_change_is_no_failure(self):
        self.box.stub("hyprsunset", "exec sleep 1000")
        js = """after(500, () => { bar.nightTemp = 3000; after(1500, () => { bar.nightTemp = 3500;
            after(1500, () => done({ on: bar.%s })); }); })"""
        js = js.replace("after(500,", f"after({TEMP_CHANGE_MS},").replace("after(1500,", f"after({TEMP_CHECK_MS},")
        out = self.switch_on("nightOn", js)
        self.assertEqual(out, {"on": True})
        self.assertEqual([c.split()[-1] for c in self.box.calls("hyprsunset")][1:], ["3000", "3500"])
        self.assertEqual(self.box.calls("notify-send"), [])

    def test_keep_awake_goes_off_when_the_inhibitor_fails(self):
        self.box.stub("systemd-inhibit", "exit 1")
        self.assertEqual(self.switch_on("keepAwake"), {"on": False})
        self.assertEqual(len(self.box.calls("notify-send")), 1)


class WarpinatorTest(unittest.TestCase):
    PROBE = "bar.refreshAirDrop(); when(() => bar.airdropTool !== '', () => done({ tool: bar.airdropTool, on: bar.airdropActive }));"

    def setUp(self):
        self.box = Sandbox(self)
        self.box.stub("warpinator", "sleep 1000")

    def test_installed_but_not_started_is_off(self):
        self.assertEqual(self.box.bar(self.PROBE), {"tool": "warpinator", "on": False})

    def test_started_is_on(self):
        self.assertEqual(self.box.bar(self.PROBE, before=f"warpinator &\nsleep {BG_WARMUP_S}"), {"tool": "warpinator", "on": True})

    def test_python_app_is_on(self):
        app = self.box.dir / "warpinator.py"
        app.write_text("import time; time.sleep(1000)")
        self.assertEqual(self.box.bar(self.PROBE, before=f"python3 {app} &\nsleep {BG_WARMUP_S}"), {"tool": "warpinator", "on": True})

    def test_off_stops_only_the_app(self):
        log = self.box.dir / "warpinator.log"
        log.write_text("")
        out = self.box.bar("""bar.refreshAirDrop(); when(() => bar.airdropActive, () => { bar.toggleAirDrop();
            after(""" + str(OFF_STOP_MS) + """, () => sh("pgrep -c -r R,S -x tail; pgrep -c -r R,S -x warpinator", s => done({ on: bar.airdropActive, left: s }))); });""",
                           before=f"warpinator &\ntail -f {log} &\nsleep {BG_WARMUP_S}")
        self.assertEqual(out, {"on": False, "left": "1\n0"})


if __name__ == "__main__":
    unittest.main()
