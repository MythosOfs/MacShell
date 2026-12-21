import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QML = ROOT / "MacShell" / "DockContextMenu.qml"
QML_BIN = shutil.which("qml6") or "/usr/lib/qt6/bin/qml"

HARNESS = r"""
import QtQuick
import "%s"

Window {
    visible: true
    width: 300
    height: 200
    DockContextMenu { id: m; visible: true; width: 160; height: 80; app: null; hostUi: null }
    Timer { interval: 150; running: true; onTriggered: { console.log("LOADED_NULLS"); Qt.quit(); } }
}
"""

FAULT = re.compile(
    r"\b(?:ReferenceError|TypeError|RangeError|SyntaxError)\b"
    r"|Cannot read property"
    r"|is not a function"
    r"|Unable to assign"
    r"|Binding loop detected"
)


class DockContextMenuNullGuardTests(unittest.TestCase):
    def test_offscreen_load_with_null_context_emits_no_type_errors(self):
        with tempfile.TemporaryDirectory(prefix="qa-w5-") as d:
            work = Path(d)
            harness = work / "harness.qml"
            harness.write_text(HARNESS % (ROOT / "MacShell").as_uri(), encoding="utf-8")
            env = dict(os.environ)
            for name in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
                env.pop(name, None)
            env.update({
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
                "QT_FORCE_STDERR_LOGGING": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            })
            proc = subprocess.run(
                [QML_BIN, str(harness)],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            output = proc.stdout + proc.stderr
            faults = [line for line in output.splitlines() if FAULT.search(line)]
            self.assertEqual(proc.returncode, 0, output)
            self.assertIn("LOADED_NULLS", output)
            self.assertEqual(faults, [], output)

    def test_original_typeerror_bindings_are_guarded(self):
        src = QML.read_text(encoding="utf-8")
        for snippet in (
            "opacity: hostUi && hostUi.menuOpen",
            "width: hostUi ? hostUi.menuW : 0",
            "x: app && hostUi ?",
            "y: app && hostUi ?",
            "tailX: hostUi && hostUi.menuTailX",
        ):
            self.assertIn(snippet, src)


if __name__ == "__main__":
    unittest.main()
