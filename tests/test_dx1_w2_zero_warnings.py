import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("e2e_interactive_hyprland", ROOT / "tests" / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)

NOISE = [
    "ERROR quickshell.service.pipewire.loop: Failed to connect pipewire context. Errno: 112",
    "ERROR quickshell.network: Network will not work. Could not find an available backend.",
    "WARN quickshell.service.powerprofiles: Could not start PowerProfilesDaemon. The PowerProfiles service will not work.",
    'WARN qt.qpa.services: Failed to register with host portal QDBusError("org.freedesktop.DBus.Error.ServiceUnknown", '
    '"The name org.freedesktop.portal.Desktop was not provided by any .service files")',
]
ANSI_NOISE = [
    "\x1b[31m ERROR\x1b[97m quickshell.service.pipewire.loop\x1b[0m: Failed to connect pipewire context. Errno: 112",
    "\x1b[31m ERROR\x1b[97m quickshell.network\x1b[0m: Network will not work. Could not find an available backend.",
    "\x1b[33m  WARN\x1b[97m quickshell.service.powerprofiles\x1b[0m: Could not start PowerProfilesDaemon. The PowerProfiles service will not work.",
    '\x1b[33m  WARN\x1b[97m qt.qpa.services\x1b[0m: Failed to register with host portal QDBusError("org.freedesktop.DBus.Error.ServiceUnknown", '
    '"The name org.freedesktop.portal.Desktop was not provided by any .service files")',
]
ANSI_REAL = [
    "\x1b[33m  WARN\x1b[97m scene\x1b[0m: Binding loop detected for property width",
    "\x1b[33m  WARN\x1b[97m quickshell.wayland.screencopy.hyprland\x1b[0m: Ending recording due to screencopy failure for qs::wayland::screencopy::ScreencopyContext(0x5582)",
    "\x1b[33m  WARN\x1b[97m quickshell.io.fileview\x1b[0m: got operation finished from dropped operation qs::io::FileViewOperation(0x5581)",
]

REAL = [
    "WARN quickshell.io.fileview: got operation finished from dropped operation qs::io::FileViewOperation(0x5581)",
    "WARN quickshell.wayland.screencopy.hyprland: Ending recording due to screencopy failure for qs::wayland::screencopy::ScreencopyContext(0x5582)",
    "WARN qt.core.plugin.factoryloader: Qt ABI mismatch: plugin was built against a different Qt version",
]
FAULTS = ["WARN scene: Binding loop detected for property width", "ERROR qml: TypeError: Cannot read property 'x' of null", "WARN qml: ReferenceError: foo is not defined", "WARN Unable to assign [undefined] to int"]


class ClassifyTests(unittest.TestCase):
    def test_sandbox_daemon_lines_are_env_noise(self):
        r = e2e.classify_log_warnings(NOISE)
        self.assertEqual(r["qs_env_noise_warnings"], 4)
        self.assertEqual(r["qs_qml_warnings"], 0)

    def test_real_warnings_never_swallowed(self):
        for ln in REAL:
            r = e2e.classify_log_warnings([ln])
            self.assertEqual((r["qs_qml_warnings"], r["qs_env_noise_warnings"]), (1, 0), ln)


    def test_ansi_escaped_env_noise_is_classified_and_real_warnings_survive(self):
        r = e2e.classify_log_warnings(ANSI_NOISE)
        self.assertEqual(r["qs_env_noise_warnings"], 4)
        self.assertEqual(r["qs_qml_warnings"], 0)
        self.assertEqual(r["faults"], [])
        r = e2e.classify_log_warnings(ANSI_REAL[:1])
        self.assertEqual((len(r["faults"]), r["qs_qml_warnings"], r["qs_env_noise_warnings"]), (1, 0, 0))
        for ln in ANSI_REAL[1:]:
            r = e2e.classify_log_warnings([ln])
            self.assertEqual((r["qs_qml_warnings"], r["qs_env_noise_warnings"]), (1, 0), ln)

    def test_faults_stay_faults(self):
        r = e2e.classify_log_warnings(FAULTS)
        self.assertEqual(len(r["faults"]), 4)
        self.assertEqual(r["qs_env_noise_warnings"], 0)


class StructureTests(unittest.TestCase):
    def test_extra_widgets_no_settext_reload_race(self):
        s = (ROOT / "MacShell" / "ExtraWidgets.qml").read_text()
        self.assertIsNone(re.search(r"setText\([^;]*\);\s*(?:\w+\.)?reload\(\)", s))
        for flag in ("_writingNotes", "_writingRem"):
            self.assertIn(f"root.{flag} = false", s)
        self.assertIn("onSaveFailed: { root._writingNotes = false", s)
        self.assertIn("onSaveFailed: { root._writingRem = false", s)
        self.assertIn("function reloadRem() { if (_writingRem || _reloadingRem) return;", s)
        self.assertIn("if (!remCool.running) root.reloadRem()", s)
        self.assertIn("Qt.callLater(root.reloadRem)", s)
        self.assertIn("error === FileViewError.FileNotFound", s)
        self.assertIn('"mkdir", "-p"', s)
        # seeded flags are only set after a successful save, so a failed first write can be retried
        self.assertIn("root._notesSeeded = true", s)
        self.assertIn("root._remSeeded = true", s)
        self.assertNotRegex(s, r"_(?:notes|rem)Seeded = true;\s*_writing")

    def test_safe_capture_gates_on_fullscreen_unmap(self):
        s = (ROOT / "MacShell" / "SafeCapture.qml").read_text()
        self.assertRegex(s, r"readonly property bool gone:.*!alive\(want\).*fullscreen === true")
        self.assertRegex(s, r"live:.*!gone")
        self.assertIn("captureSource: held", s)
        self.assertIn("t.appId !== undefined || t.fullscreen !== undefined", s)
        self.assertIn("rejoinT.stop(); reviveA.stop(); reviveB.stop(); reviving = false;", s)
        self.assertRegex(s, r"readonly property bool armed:.*!gone")
        self.assertRegex(s, r"if \(gone\) return;\s*Gate\.noteFail\(\);")
        self.assertIn("sc.held = null", s)
        self.assertRegex(s, r"if \(want === null \|\| !alive\(want\) \|\| want\.fullscreen === true\) return;")


if __name__ == "__main__":
    unittest.main()
