"""Black-box check of MacShell/Spring.qml, the spring every popover open/close rides on (macOS: popovers settle without
overshoot). Runs the real component in Qt's offscreen platform and reads the motion it produces."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

QML = Path("/usr/lib/qt6/bin/qml")
MACSHELL = Path(__file__).resolve().parent.parent / "MacShell"

HARNESS = """
import QtQuick
import "file://%s"
Window {
    visible: true; width: 10; height: 10
    property real t0: 0
    property real smax: 0; property real bmax: 0; property real t99: -1
    Spring { id: s; response: 0.28 }                 // a popover opening (critically damped default)
    Spring { id: b; response: 0.34; damping: 0.62 }  // a bouncy spring, for contrast
    Spring { id: r; response: 0.28; animated: false } // reduced motion
    Timer { interval: 100; running: true; onTriggered: { t0 = Date.now(); s.target = 1; b.target = 1; r.target = 1; rNow = r.value; } }
    property real rNow: -1
    Connections { target: s; function onValueChanged() { smax = Math.max(smax, s.value); if (t99 < 0 && s.value >= 0.99) t99 = (Date.now() - t0) / 1000; } }
    Connections { target: b; function onValueChanged() { bmax = Math.max(bmax, b.value); } }
    // Dock landing (launch bounce, Trash hop): dropped from 27 px onto the Dock, the height is |value| of a 0.34 / 0.62 spring
    Spring { id: d; response: 0.34; damping: 0.62; epsilon: 0.3 }
    property var dPeaks: []; property real dLast: 0; property bool dUp: false; property bool dDone: false
    Timer { interval: 100; running: true; onTriggered: { dLast = 27; d.value = 27; d.fling(0); } }
    Connections { target: d; function onValueChanged() { var h = Math.abs(d.value); if (h > dLast) dUp = true; else if (dUp && h < dLast) { dPeaks.push(dLast); dUp = false; } dLast = h; } }
    Connections { target: d; function onRunningChanged() { if (!d.running) dDone = true; } }
    Timer { interval: 1400; running: true; onTriggered: { console.log("RESULT " + JSON.stringify({ smax: smax, t99: t99, send: s.value, bmax: bmax, bend: b.value, rNow: rNow, dPeaks: dPeaks.filter(function (p) { return p >= 0.5; }), dEnd: d.value, dDone: dDone })); Qt.quit(); } }
}
"""


@unittest.skipUnless(QML.exists() or shutil.which("qml"), "Qt qml runtime not installed")
class SpringMotion(unittest.TestCase):
    def test_spring_settles_without_overshoot(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "t.qml"
            f.write_text(HARNESS % MACSHELL)
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
            out = subprocess.run([str(QML) if QML.exists() else "qml", str(f)], env=env, capture_output=True, text=True, timeout=30 if STRICT_TIMING else 120)
        line = next((l for l in (out.stdout + out.stderr).splitlines() if "RESULT " in l), None)
        self.assertIsNotNone(line, out.stderr[-2000:])
        r = json.loads(line.split("RESULT ", 1)[1])
        self.assertLessEqual(r["smax"], 1.0, "critically damped spring overshot")
        self.assertEqual(r["send"], 1, "spring did not rest exactly on its target")
        self.assertGreaterEqual(r["t99"], 0, "spring never reached its target")
        if STRICT_TIMING:
            self.assertTrue(0.2 < r["t99"] < 0.6, f"99 %% reached after {r['t99']} s, expected about the 0.28 s response")
        self.assertGreater(r["bmax"], 1.02, "damping < 1 must overshoot")
        self.assertEqual(r["bend"], 1)
        self.assertEqual(r["rNow"], 1, "animated: false (reduced motion) must jump at once")
        self.assertEqual(len(r["dPeaks"]), 1, f"the Dock landing must rebound exactly once (visible peaks {r['dPeaks']})")
        self.assertTrue(1.0 < r["dPeaks"][0] < 4.0, "one small rebound, about 8 %% of the drop")
        self.assertTrue(r["dDone"] and r["dEnd"] == 0, "the landing must come to rest on the Dock")


if __name__ == "__main__":
    unittest.main()
