"""Black-box check of MacShell/SpotlightAgentPanel.qml, the Shell AI conversation: it grows out of the search pill, keeps the
newest turn in view, shrinks back when the conversation is cleared and logs no QML warnings. Runs the real component in Qt's
offscreen platform; only the glass shader is a stub."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

QML = Path("/usr/lib/qt6/bin/qml")
MACSHELL = Path(__file__).resolve().parent.parent / "MacShell"
PARTS = ("SpotlightAgentPanel.qml", "Spring.qml", "MenuBorder.qml", "LiquidScrollBar.qml", "Glyph.qml", "Spotlight.js")

GLASS = """import QtQuick
Item { property var gx; property real cornerR; property real thickness; property real strengthMul; property real shadowAmt }
"""
HARNESS = """
import QtQuick
import "cfg"
Window {
    id: win
    visible: true; width: 2560; height: 1440
    property var out: ({})
    QtObject {
        id: content
        property ListModel chat: ListModel {}
        property bool asking: false
        property bool confirming: false
        property string streamBodyText: ""
        property var pendingClose: []
        signal asked()
        function turn(q, status, answer, tools) { chat.append({ q: q, mode: "", answer: answer || "", tools: tools || "", status: status }); asked(); }
    }
    QtObject {
        id: bar
        property var spotContent: content
        property bool panelDarkMode: true
        property bool reduceMotion: false
        property color accent: "#0a84ff"
        property color menuBorderColor: "#8A9AB5"
        function fontForWeight(w, fam) { return fam; }
    }
    QtObject { id: ui; property string pop: "spot" }
    QtObject { id: pal; property color fg: "white"; property color fg2: "#bbb"; property string fam: "sans-serif" }
    SpotlightAgentPanel { id: panel; barCtx: bar; uiCtx: ui; panelPalCtx: pal; screenW: win.width; screenH: win.height }
    function find(item, test) {
        if (test(item)) return item;
        for (var i = 0; i < item.children.length; i++) { var hit = find(item.children[i], test); if (hit) return hit; }
        return null;
    }
    property Item flick: null
    function atEnd() { return flick.contentHeight - flick.height - flick.contentY < 1; }
    function note(k) { out[k] = { w: Math.round(panel.width), h: Math.round(panel.height), opacity: panel.opacity, visible: panel.visible, end: atEnd() }; }
    property string longText: Array(30).fill("Zeile mit Text").join("\\n")
    property var steps: [
        function () { flick = find(panel, function (i) { return i.boundsBehavior !== undefined && i.contentHeight !== undefined; }); note("closed"); },
        function () { content.turn("Hallo", "done", "Kurz."); panel.open = true; note("opening"); },
        function () { note("short"); content.turn("Mehr", "running"); content.streamBodyText = longText; },
        function () { note("long"); panel.scrollPages(-1); panel.scrollPages(-1); },
        function () { note("scrolledUp"); content.streamBodyText = longText + "\\n" + longText; },
        function () { note("streamingWhileUp"); content.turn("Neue Frage", "running"); },
        function () { note("asked"); content.chat.set(2, { status: "error", answer: longText }); },
        function () { note("answered"); content.chat.clear(); panel.open = false; },
        function () { note("cleared"); console.log("RESULT " + JSON.stringify(out)); Qt.quit(); }
    ]
    property int step: 0
    Timer { interval: 900; repeat: true; running: true; triggeredOnStart: true; onTriggered: win.steps[win.step++]() }
}
"""


class AgentPanel(unittest.TestCase):
    def test_grows_follows_and_shrinks(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "cfg"
            shutil.copytree(MACSHELL / "shared", cfg / "shared")
            for name in PARTS:
                shutil.copy(MACSHELL / name, cfg / name)
            (cfg / "GGlass.qml").write_text(GLASS)
            f = Path(d) / "t.qml"
            f.write_text(HARNESS)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1", QT_QUICK_BACKEND="software")
            run = subprocess.run([str(QML) if QML.exists() else "qml", str(f)], env=env, capture_output=True, text=True, timeout=60)
        log = (run.stdout + run.stderr).splitlines()
        line = next((l for l in log if "RESULT " in l), None)
        self.assertIsNotNone(line, "\n".join(log)[-2000:])
        r = json.loads(line.split("RESULT ", 1)[1])
        self.assertEqual([l for l in log if ".qml" in l and "RESULT" not in l], [], "QML warnings")
        self.assertEqual((r["closed"]["w"], r["closed"]["h"], r["closed"]["visible"]), (640, 52, False), "closed it is the search pill")
        self.assertEqual(r["opening"]["opacity"], 1, "the glass covers the pill from the first frame")
        self.assertLess(r["opening"]["h"], 100, "it grows from the pill instead of jumping")
        self.assertGreaterEqual(r["short"]["w"], 900)
        self.assertTrue(400 <= r["short"]["h"] < r["long"]["h"] <= 1440 * 0.7, "a long conversation gets the taller panel")
        self.assertTrue(r["long"]["end"], "streaming text stays in view")
        self.assertFalse(r["scrolledUp"]["end"])
        self.assertFalse(r["streamingWhileUp"]["end"], "new text must not pull a reader down who scrolled up")
        self.assertTrue(r["asked"]["end"], "a new question scrolls to the end")
        self.assertTrue(r["answered"]["end"], "and its answer stays in view")
        self.assertEqual((r["cleared"]["w"], r["cleared"]["h"], r["cleared"]["visible"]), (640, 52, False))


if __name__ == "__main__":
    unittest.main()
