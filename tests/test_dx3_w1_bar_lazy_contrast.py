"""DX3-W1: lazy MacBar backends and light-mode bar/Control Center contrast."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QML = ROOT / "MacShell"
BAR = QML / "MacBar.qml"
SHELL = QML / "ShellMain.qml"
QML_TOOL = Path("/usr/lib/qt6/bin/qml")

BACKENDS = {
    "spotlightBackendL": "MacBarSpotlightBackend.qml",
    "globalMenuBackendL": "MacBarGlobalMenuBackend.qml",
    "transcribeBackendL": "MacBarTranscribeBackend.qml",
    "updateBackendL": "MacBarUpdateBackend.qml",
    "wallPickerBackendL": "MacBarWallPickerBackend.qml",
    "screenshotBackendL": "MacBarScreenshotBackend.qml",
    "hubBackendL": "MacBarHubBackend.qml",
    "iphoneBackendL": "MacBarIPhoneBackend.qml",
    "switcherBackendL": "MacBarSwitcherBackend.qml",
    "toneBackendL": "MacBarToneBackend.qml",
    "controlsBackendL": "MacBarControlsBackend.qml",
}


def lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(rgb):
    return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])


def contrast(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def hex_rgb(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))


class LazyBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bar = BAR.read_text(encoding="utf-8")
        cls.shell = SHELL.read_text(encoding="utf-8")

    def test_backends_are_url_loaders_inactive_until_used(self):
        for loader_id, filename in BACKENDS.items():
            path = QML / filename
            self.assertTrue(path.is_file(), f"missing lazy backend {filename}")
            body = path.read_text(encoding="utf-8")
            self.assertRegex(body, r"(?m)^Scope \{", filename)
            self.assertIn("property var barCtx: null", body, filename)
            self.assertNotRegex(body, r"\broot\.", f"{filename} must use barCtx, not root")
            if loader_id == "globalMenuBackendL":
                self.assertRegex(
                    self.bar,
                    r'Loader \{ id: globalMenuBackendL; active: !!root\.hub && root\.hub\.moduleStage >= 4; '
                    r'Component\.onCompleted: globalMenuBackendL\.setSource\(Qt\.resolvedUrl\("MacBarGlobalMenuBackend\.qml"\), \{ barCtx: root \}\) \}',
                )
            else:
                self.assertRegex(
                    self.bar,
                    r'Loader \{ id: %s; active: false; Component\.onCompleted: %s\.setSource\(Qt\.resolvedUrl\("%s"\), \{ barCtx: root \}\) \}'
                    % (re.escape(loader_id), re.escape(loader_id), re.escape(filename)),
                )

    def test_backend_forwarders_target_existing_methods(self):
        pairs = re.findall(r"var b = root\.(\w+Backend)\(\); return b \? b\.(\w+)\(", self.bar)
        self.assertGreater(len(pairs), 100)
        for receiver, method in pairs:
            filename = BACKENDS[receiver + "L"]
            body = (QML / filename).read_text(encoding="utf-8")
            self.assertRegex(
                body,
                r"(?m)^\s*function\s+%s\s*\(" % re.escape(method),
                f"{receiver}().{method} has no definition in {filename}",
            )

    def test_forwarders_survive_a_null_backend(self):
        # hot-reload / teardown: a lazy Loader has no item, so no forwarder may throw
        lines = re.findall(r"(?m)^    (function \w+\([^)]*\) \{ var b = root\.\w+Backend\(\);.*)$", self.bar)
        self.assertGreater(len(lines), 100)
        js = "var root = { " + ", ".join(f"{r}Backend: function () {{ return null; }}" for r in
            ("spotlight", "globalMenu", "transcribe", "update", "wallPicker", "screenshot", "hub", "iphone", "switcher", "tone", "controls")) + " };\n"
        js += "\n".join(lines) + "\nvar bad = [];\n"
        for name in re.findall(r"function (\w+)\(", "\n".join(lines)):
            js += f"try {{ {name}(); }} catch (e) {{ bad.push('{name}: ' + e.message); }}\n"
        js += "if (bad.length) { console.log(bad.join('\\n')); process.exit(1); }"
        proc = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_backends_are_not_statically_referenced(self):
        names = [Path(f).stem for f in BACKENDS.values()]
        sources = [self.bar, self.shell]
        for name in names:
            self.assertNotRegex(self.bar, r"\b%s\s*\{|\bas\s+%s\b" % (name, name))
            sources.append((QML / f"{name}.qml").read_text(encoding="utf-8"))
        for src in (self.bar, self.shell):
            for name in names:
                self.assertNotRegex(src, r"\b%s\s*\{|\bas\s+%s\b" % (name, name))

    def test_eager_bar_and_shell_are_smaller_than_the_unplit_baseline(self):
        baseline = 7805 + 1259
        eager = len(self.bar.splitlines()) + len(self.shell.splitlines())
        self.assertLessEqual(eager, baseline - 1000, f"eager MacBar+shell lines: {eager}")
        moved = sum(len((QML / f).read_text(encoding="utf-8").splitlines()) for f in BACKENDS.values())
        self.assertGreaterEqual(moved, 1000, f"lazy backend lines: {moved}")

    def test_startup_probes_are_batched_and_config_gated(self):
        self.assertIn("function queueBootLayerRule(name, rule)", self.shell)
        self.assertIn('Quickshell.execDetached(["hyprctl", "eval", parts.join("; ")])', self.shell)
        self.assertIn("function ensureWallpaperTools()", self.shell)
        self.assertIn("if (force !== true && macBar.wallpaperPath !== \"\") return;", self.shell)
        self.assertIn("notifAiCfgKnown", self.bar)
        self.assertIn("notifAiCfgEnabled", self.bar)


class ContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bar = BAR.read_text(encoding="utf-8")

    def test_tone_aware_light_dark_bindings(self):
        self.assertRegex(
            self.bar,
            r"readonly property bool barTextDark: root\.autoContrast && root\.barTone !== 0 \? root\.barTone > 0 : !root\.effDark",
        )
        self.assertRegex(self.bar, r"readonly property bool ccDark: root\.effDark")
        self.assertNotRegex(self.bar, r"readonly property bool barTextDark: false")
        self.assertNotRegex(self.bar, r"readonly property bool ccDark: true")

    def test_binding_truth_table_through_qml(self):
        m_bar = re.search(r"^    (readonly property bool barTextDark:[^\n]+)$", self.bar, re.M)
        m_cc = re.search(r"^    (readonly property bool ccDark:[^\n]+)$", self.bar, re.M)
        self.assertIsNotNone(m_bar)
        self.assertIsNotNone(m_cc)
        src = """import QtQml
QtObject {
    id: root
    property bool autoContrast: true
    property int barTone: 0
    property bool effDark: false
    %s
    %s
    Component.onCompleted: {
        var cases = [
            ["light", true, 0, false],
            ["dark", true, 0, true],
            ["toneBright", true, 1, true],
            ["toneDark", true, -1, false],
            ["noAutoToneBright", false, 1, true],
            ["noAutoDark", false, 0, true]
        ];
        var out = [];
        for (var i = 0; i < cases.length; i++) {
            var c = cases[i];
            root.autoContrast = c[1]; root.barTone = c[2]; root.effDark = c[3];
            out.push(c[0] + "=" + root.barTextDark + "/" + root.ccDark);
        }
        console.log("CASES " + out.join(" "));
        Qt.quit();
    }
}
""" % (m_bar.group(1), m_cc.group(1))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "harness.qml"
            path.write_text(src, encoding="utf-8")
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "QT_QPA_PLATFORM": "offscreen",
                "QML_DISABLE_DISK_CACHE": "1",
                "QT_FORCE_STDERR_LOGGING": "1",
            }
            proc = subprocess.run([str(QML_TOOL), "-a", "core", str(path)], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1000:])
        self.assertIn(
            "CASES light=true/false dark=false/true toneBright=true/true toneDark=false/false "
            "noAutoToneBright=false/true noAutoDark=false/true",
            proc.stderr,
        )

    def test_light_bar_text_contrast_and_dark_bar_text_contrast(self):
        self.assertIn('readonly property color fg: root.mixb(Qt.color("#1D1D1F"), Qt.color("#FFFFFF"))', self.bar)
        self.assertIn("readonly property bool dark: !root.barTextDark", self.bar)
        self.assertIn("readonly property bool dark: root.ccDark", self.bar)
        self.assertGreaterEqual(contrast(hex_rgb("#1D1D1F"), hex_rgb("#F5F5F7")), 4.5)
        self.assertGreaterEqual(contrast(hex_rgb("#1D1D1F"), hex_rgb("#FFFFFF")), 4.5)
        self.assertGreaterEqual(contrast(hex_rgb("#FFFFFF"), hex_rgb("#1E1E1E")), 4.5)
        self.assertGreaterEqual(contrast(hex_rgb("#FFFFFF"), hex_rgb("#2B2B2D")), 4.5)


if __name__ == "__main__":
    unittest.main()
