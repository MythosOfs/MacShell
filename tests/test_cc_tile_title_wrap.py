"""Control Center tile titles ("Do Not Disturb") wrap to a second line instead of losing their last word."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QML_BIN = shutil.which("qml6") or "/usr/lib/qt6/bin/qml"
CC_BUTTON = (ROOT / "MacShell" / "CCButton.qml").read_text(encoding="utf-8")

HARNESS = r"""
import QtQuick
import "%s"

Window {
    visible: true; width: 300; height: 200
    component Title: MorphText { animateWidth: false; font.pixelSize: 13; %s }
    Title { id: full }
    Title { id: tile; width: 80; text: "Focus" }
    Timer {
        interval: 100; running: true
        onTriggered: {
            full.text = tile.text = "Do Not Disturb";
            console.log("LINES", Math.round(tile.implicitHeight / one.implicitHeight), tile.implicitWidth > tile.width);
            Qt.quit();
        }
    }
    Text { id: one; text: "Focus"; font.pixelSize: 13 }
}
"""


class TileTitleTests(unittest.TestCase):
    def test_long_title_wraps(self):
        title = re.search(r"MorphText \{(?:(?!MorphText).)*?text: btn\.title", CC_BUTTON, re.S).group(0)
        layout = "; ".join(re.findall(r"elide: [\w.]+|maximumLineCount: \d+", title))
        with tempfile.TemporaryDirectory(prefix="cc-title-") as d:
            harness = Path(d) / "harness.qml"
            harness.write_text(HARNESS % ((ROOT / "shared").as_uri(), layout), encoding="utf-8")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
            env.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_FORCE_STDERR_LOGGING="1")
            proc = subprocess.run([QML_BIN, str(harness)], env=env, capture_output=True, text=True, timeout=20)
        output = proc.stdout + proc.stderr
        self.assertIn("LINES 2 true", output)
        self.assertNotRegex(output, r"Error|Binding loop|Unable to assign")


if __name__ == "__main__":
    unittest.main()
