"""Startup compile set of the MacShell config.

Every QML type that shell.qml reaches through a static reference (`Type {`, `as Type`) is compiled when the
shell starts; files loaded by URL (`loader.setSource(Qt.resolvedUrl("X.qml"), ...)`) are compiled on first use. These tests
walk the static reference graph from shell.qml and pin the lazy wiring that keeps it small.

    python3 -B -m unittest tests.test_dx1_w1_startup_lazy
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parent.parent
QML = ROOT / "MacShell"

STARTUP_LINE_BUDGET = 22_000
LAZY_FILES = (
    "SettingsWindow", "SettingsWindowHost", "ControlCenterPanel", "SpotlightPanel", "NotifCenterPanel", "MacHub",
    "MissionControl", "WritingToolsWindow", "WritingTools", "Desktop", "MacWidgets", "WindowDecor", "WindowMgmt",
    "AppMenuDropdown", "TrayMenuPopup", "MenuBarOverflow", "KeyboardLayoutPopover", "LiveTranscribePopover",
    "SystemMonitorPopover", "CalendarPopover", "BatteryPopover", "WeatherPopover", "VolumePopover",
    "WifiContent", "BluetoothContent", "WindowSwitcherPanel", "WidgetVisual", "DesktopIcon",
)


def strip_code(src: str) -> str:
    """Drop comments and string literals so only code references remain."""
    out, i, n = [], 0, len(src)
    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        c = src[i]
        if c in "\"'`":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append('""')
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def startup_set(files: dict[str, str]) -> set[str]:
    names = "|".join(sorted(files, key=len, reverse=True))
    edge = re.compile(r"(?<![\w.])(%s)\s*\{|\bas\s+(%s)\b" % (names, names))
    code = {stem: strip_code(src) for stem, src in files.items()}
    seen, todo = set(), ["shell"]
    while todo:
        stem = todo.pop()
        if stem in seen:
            continue
        seen.add(stem)
        todo.extend({a or b for a, b in edge.findall(code[stem])} - seen)
    return seen


def read(name: str) -> str:
    return (QML / f"{name}.qml").read_text(encoding="utf-8")


class StartupReachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {p.stem: p.read_text(encoding="utf-8") for p in QML.glob("*.qml")}
        cls.reached = startup_set(cls.files)

    def test_startup_line_budget(self):
        lines = sum(len(self.files[s].splitlines()) for s in self.reached)
        self.assertLess(lines, STARTUP_LINE_BUDGET, f"startup QML set grew to {lines} lines: {sorted(self.reached)}")

    def test_heavy_files_load_on_first_use(self):
        self.assertFalse(self.reached & set(LAZY_FILES), "statically referenced, so compiled at startup")

    def test_graph_detects_static_reference(self):
        files = dict(self.files)
        files["MacBarScreen"] += "\nItem { ControlCenterPanel { } }\n"
        files["MacDock"] += "\nfunction f(x) { return x as SettingsWindowHost; }\n"
        reached = startup_set(files)
        self.assertIn("ControlCenterPanel", reached)
        self.assertIn("SettingsWindow", reached)
        # references inside comments and strings compile nothing
        files = dict(self.files)
        files["MacBarScreen"] += '\n// ControlCenterPanel {\nproperty string s: "MacHub { }"\n'
        self.assertNotIn("ControlCenterPanel", startup_set(files))
        self.assertNotIn("MacHub", startup_set(files))


class LazyWiringTests(unittest.TestCase):
    def test_no_type_casts_to_lazy_windows(self):
        self.assertNotRegex(strip_code(read("MacDock")), r"\bas\s+SettingsWindowHost\b")
        self.assertNotRegex(strip_code(read("WritingTools")), r"\bas\s+WritingToolsWindow\b")

    def test_shell_modules_are_url_loaders(self):
        shell = read("shell")
        self.assertRegex(shell, r"component Module: Loader \{\s*active: false\s*\}")
        for lid, file in (("desktopL", "Desktop"), ("mcL", "MissionControl"), ("writingL", "WritingTools"), ("ecoL", "EcosystemApps")):
            self.assertRegex(shell, r'Module \{ id: %s; Component\.onCompleted: %s\.setSource\(Qt\.resolvedUrl\("%s\.qml"\), \{ hub: sharedHub \}\)'
                             % (lid, lid, file))

    def test_popovers_idle_unload(self):
        bar = read("MacBarScreen")
        self.assertRegex(bar, r"component PopLoader: Loader \{[\s\S]*?\n\s*active: false\n")
        for lid, file in (("hubPopL", "MacHub"), ("ccL", "ControlCenterPanel"), ("calL", "CalendarPopover")):
            self.assertRegex(bar, r'PopLoader \{\n\s*id: %s\n[\s\S]*?\n\s*Component\.onCompleted: %s\.setSource\(Qt\.resolvedUrl\("%s\.qml"\), \{'
                             % (lid, lid, file))
        self.assertRegex(bar, r"onOpenChanged: if \(open\) \{ popIdleT\.stop\(\); active = true; \} else popIdleT\.restart\(\)")
        self.assertRegex(bar, r"interval: 45000; onTriggered: if \(!popLoader\.open\) popLoader\.active = false")
        dock = read("MacDock")
        self.assertRegex(dock, r"onPrefsShownChanged: if \(prefsShown\) prefsUnloadT\.stop\(\); else prefsUnloadT\.restart\(\)")
        self.assertRegex(dock, r"interval: 45000; onTriggered: if \(!root\.prefsShown\) prefsLoader\.active = false")

    def test_wallpaper_preview_fbo_only_live_while_picker_shown(self):
        self.assertRegex(read("MacBarScreen"),
                         r"id: wpTilePreviewTex\s*sourceItem: wpTilePreview\s*hideSource: true\s*live: wpWin\.visible")

    def test_dock_glass_fbos_are_gated(self):
        dock = read("MacDock")
        self.assertRegex(dock, r"id: bsrc[\s\S]*?live: dg\.fboLive")
        self.assertRegex(dock, r"id: bblur\b[\s\S]*?live: dg\.fboLive")
        self.assertRegex(dock, r"id: bblur2[\s\S]*?live: dg\.bn > 1\.0 && dg\.fboLive")
        self.assertRegex(dock, r"id: flatSrc[\s\S]*?live: false")

    def test_live_activity_wave_bars_contrast_with_pill(self):
        bar = read("MacBarScreen")
        m = re.search(r"id: actWaveBar\n[\s\S]*?\n\s*color: ([^\n]+)", bar)
        self.assertIsNotNone(m)
        self.assertTrue(m.group(1).startswith("barBpal.fg"), m.group(1))


if __name__ == "__main__":
    unittest.main()
