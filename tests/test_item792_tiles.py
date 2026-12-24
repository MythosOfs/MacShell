"""Item 792 (R13d-3, R13d-10, R13d-12): the Wi-Fi password survives a finishing scan, tiles show what really runs."""
import unittest

from macbar_rt import Sandbox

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
            });""", items=WIFI)
        self.assertEqual(out, {"before": True, "text": "geheim12", "focus": True, "empty": "geheim12"})


if __name__ == "__main__":
    unittest.main()
