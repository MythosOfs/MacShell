"""M27-B1: the menu bar clock keeps one width while its digits change, and "Reduce transparency" turns Liquid Glass off
for good (persisted, backdrop unloaded, opaque panes). The clock item and the glass properties are cut out of the real
MacBar.qml and run in Qt's offscreen platform; what they render is read back from the outside."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

QML = Path("/usr/lib/qt6/bin/qml")
MACSHELL = Path(__file__).resolve().parent.parent / "MacShell"
SHARED = Path(__file__).resolve().parent.parent / "shared"
BAR = MACSHELL / "MacBar.qml"
BAR_SCREEN = MACSHELL / "MacBarScreen.qml"


def block_at(src, marker):
    """The QML object `Item {` ... `}` that directly contains `marker`."""
    i = src.index(marker)
    start = src.rindex("Item {", 0, i)
    depth = 0
    for j in range(start, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start:j + 1]
    raise ValueError(marker)


def line_of(src, prefix):
    m = re.search(r"^\s*" + re.escape(prefix) + r".*$", src, re.M)
    if not m:
        raise ValueError(prefix)
    return m.group(0)


def run_qml(text):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "t.qml"
        f.write_text(text)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
        out = subprocess.run([str(QML) if QML.exists() else "qml", str(f)], env=env, capture_output=True, text=True, timeout=30)
    line = next((l for l in (out.stdout + out.stderr).splitlines() if "RESULT " in l), None)
    if line is None:
        raise AssertionError(out.stderr[-3000:])
    return json.loads(line.split("RESULT ", 1)[1])


CLOCK = """
import QtQuick
import "file://%(dir)s/Fonts.js" as Fonts
Item {
    width: 400; height: 40
    QtObject { id: barRef; property string clockText: "12:00"; property string boldFontFamily: "%(font)s"; property bool sidebarWidgets: false
               function barWidgetEnabled(id) { return true; } }
    QtObject { id: rightRow; property var slotX: ({}); property string dragId: ""; property real dragDx: 0; property real dragDy: 0; property bool dragHideArmed: false }
    QtObject { id: ui; property string pop: ""; function openPop(a, b) { } }
    QtObject { id: bpal; property color hover: "gray"; property color fg: "white" }
    %(block)s
    property var res: ({})
    property var texts: %(texts)s
    property int k: 0
    Timer {
        interval: 50; repeat: true; running: true
        onTriggered: {
            if (k > 0) res[barRef.clockText] = { item: clockBtn.width, text: clockText.implicitWidth, right: clockText.x + clockText.width };
            if (k >= texts.length) { console.log("RESULT " + JSON.stringify(res)); Qt.quit(); return; }
            barRef.clockText = texts[k]; k++;
        }
    }
}
"""

TEXTS = ["12:00", "11:11", "10:47", "Wed 9 Dec  12:00:00", "Wed 9 Dec  11:11:11", "1:11 PM", "8:08 PM"]


def clock_widths(bar_src, font):
    block = block_at(bar_src, "id: clockBtn")
    return run_qml(CLOCK % {"dir": SHARED, "font": font, "block": block, "texts": json.dumps(TEXTS)})


GLASS = """
import QtQuick
Item {
    id: root
    property string barStyle: "liquid"
    property string glassState: "ready"
    property bool gaming: false
    property real barBgOpacity: 0.10
    %(rt)s
    %(rtTint)s
    %(fill)s
    %(liquid)s
    %(loaded)s
    %(draining)s
    %(changed)s
    %(timer)s
    property var res: ({})
    function snap(tag) { res[tag] = { liquid: liquidActive, loaded: backdropLoaded, fill: barFillOpacity,
                                      darkAlpha: rtTint(true, 0.42), lightAlpha: rtTint(false, 0.42) * 0.55 }; }
    property int step: 0
    Timer {
        interval: 600; repeat: true; running: true; triggeredOnStart: true
        onTriggered: {
            if (step === 0) { snap("off"); reduceTransparency = true; snap("onNow"); step = 1; }
            else {
                snap("on"); barBgOpacity = 0.95; snap("onHighFill"); reduceTransparency = false;
                snap("offAgain"); stop(); console.log("RESULT " + JSON.stringify(res)); Qt.quit();
            }
        }
    }
}
"""


@unittest.skipUnless(QML.exists() or shutil.which("qml"), "Qt qml runtime not installed")
class ClockWidth(unittest.TestCase):
    FONT = "Inter"

    def test_clock_width_does_not_follow_the_digits(self):
        r = clock_widths(BAR_SCREEN.read_text(), self.FONT)
        # precondition: the font has proportional digits, otherwise this proves nothing (the unfixed item was 12:00 != 11:11)
        self.assertNotEqual(r["12:00"]["text"], r["11:11"]["text"], f"{self.FONT} has tabular digits here, pick a proportional font")
        for group in (["12:00", "11:11", "10:47"], ["Wed 9 Dec  12:00:00", "Wed 9 Dec  11:11:11"], ["1:11 PM", "8:08 PM"]):
            widths = {t: r[t]["item"] for t in group}
            self.assertEqual(len(set(widths.values())), 1, f"clock width changes with the digits: {widths}")
            rights = {t: round(r[t]["right"], 2) for t in group}
            self.assertEqual(len(set(rights.values())), 1, f"text is not right-aligned in the reserved width: {rights}")
        for t, v in r.items():
            self.assertGreaterEqual(v["item"], v["text"] + 16 - 0.01, f"{t}: text wider than its reserved width")


@unittest.skipUnless(QML.exists() or shutil.which("qml"), "Qt qml runtime not installed")
class ReduceTransparency(unittest.TestCase):
    def test_switch_turns_glass_off_and_panes_opaque(self):
        src = BAR.read_text()
        parts = {
            "rt": line_of(src, "property bool reduceTransparency:"),
            "rtTint": line_of(src, "function rtTint("),
            "fill": line_of(src, "readonly property real barFillOpacity:"),
            "liquid": line_of(src, "readonly property bool liquidActive:"),
            "loaded": line_of(src, "property bool backdropLoaded:"),
            "draining": line_of(src, "property bool backdropDraining:"),
            "changed": block_after(src, "onLiquidActiveChanged: {"),
            "timer": line_of(src, "Timer { id: backdropUnloadT;"),
        }
        r = run_qml(GLASS % parts)
        self.assertTrue(r["off"]["liquid"] and r["off"]["loaded"], "default (switch off) must keep Liquid Glass")
        self.assertAlmostEqual(r["off"]["fill"], 0.10)
        self.assertAlmostEqual(r["off"]["darkAlpha"], 0.42, msg="switch off must not change the glass tint")
        self.assertFalse(r["onNow"]["liquid"], "liquidActive must drop as soon as the switch is on")
        self.assertFalse(r["on"]["loaded"], "the backdrop loaders must unload with the switch on")
        self.assertGreaterEqual(r["on"]["fill"], 0.85, "bar strip must be opaque (>= 0.85)")
        self.assertGreaterEqual(r["on"]["darkAlpha"], 0.85)
        self.assertGreaterEqual(r["on"]["lightAlpha"], 0.85)
        self.assertLessEqual(r["on"]["lightAlpha"], 1.0)
        self.assertAlmostEqual(r["onHighFill"]["fill"], 0.95, msg="a fill already above 0.85 stays")
        self.assertTrue(r["offAgain"]["liquid"] and r["offAgain"]["loaded"], "switching off brings Liquid Glass back")

    def test_switch_is_persisted_and_in_accessibility(self):
        src = BAR.read_text()
        keys = re.search(r"readonly property var settingKeys: \[(.*?)\]", src, re.S).group(1)
        self.assertIn('"reduceTransparency"', keys)
        sw = "\n".join(p.read_text() for p in [MACSHELL / "SettingsWindow.qml", MACSHELL / "SettingsControls.qml", *sorted(MACSHELL.glob("SettingsPane*.qml"))])
        acc = sw[sw.index("id: paneAccessibility"):]
        motion = acc.index('I18n.tr("Reduce motion")')
        transp = acc.index('I18n.tr("Reduce transparency")')
        self.assertLess(motion, transp)
        self.assertNotIn("SRow {", acc[motion:transp].split("SRow {", 1)[1], "Reduce transparency must sit right under Reduce motion")
        self.assertIn("root.bar.reduceTransparency = v", acc[transp:transp + 600])


def block_after(src, opener):
    i = src.index(opener)
    depth = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    raise ValueError(opener)


class Strings(unittest.TestCase):
    def test_settings_strings_translated_and_lua_rule(self):
        sw = "\n".join(p.read_text() for p in [MACSHELL / "SettingsWindow.qml", MACSHELL / "SettingsControls.qml", *sorted(MACSHELL.glob("SettingsPane*.qml"))])
        self.assertNotIn("layerrule = blur, macbarbg", sw)
        self.assertIn('hl.layer_rule({ name = \\"macbarbg\\", match = { namespace = \\"macbarbg\\" }, blur = true', sw)
        keys = [
            "Reduce transparency",
            "Solid menu bar, menus and Control Center instead of Liquid Glass. Saves GPU memory, animations stay",
            'A separate layer (macbarbg) so Hyprland can blur it. Needs: hl.layer_rule({ name = \\"macbarbg\\", match = { namespace = \\"macbarbg\\" }, blur = true, ignore_alpha = 0.05 })',
        ]
        for k in keys:
            self.assertIn('I18n.tr("%s")' % k, sw)
        for lang in sorted((SHARED / "lang").glob("*.js")):
            text = lang.read_text()
            for k in keys:
                self.assertIn('    "%s": "' % k, text, f"{lang.name} misses {k!r}")


if __name__ == "__main__":
    unittest.main()
