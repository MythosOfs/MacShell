"""Startup compile set of the MacShell config.

Every QML type that shell.qml reaches through a static reference (`Type {`, `as Type`) is compiled when the
shell starts; files loaded by URL (`loader.setSource(Qt.resolvedUrl("X.qml"), ...)`) are compiled on first use. These tests
walk the static reference graph from shell.qml and pin the lazy wiring that keeps it small.

    python3 -B -m unittest tests.test_dx1_w1_startup_lazy
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
QML = ROOT / "MacShell"

STARTUP_LINE_BUDGET = 11_300
LAZY_FILES = (
    "SettingsBackup", "SettingsWindow", "SettingsWindowHost", "ControlCenterPanel", "SpotlightPanel", "NotifCenterPanel", "MacHub",
    "MissionControl", "WritingToolsWindow", "WritingTools", "Desktop", "MacWidgets", "WindowDecor", "WindowMgmt",
    "AppMenuDropdown", "TrayMenuPopup", "MenuBarOverflow", "KeyboardLayoutPopover", "LiveTranscribePopover",
    "SystemMonitorPopover", "CalendarPopover", "BatteryPopover", "WeatherPopover", "VolumePopover",
    "WifiContent", "BluetoothContent", "WindowSwitcherPanel", "WidgetVisual", "DesktopIcon",
    "SpotlightContent", "ScreenshotSearch", "NotifAi", "ClockApp",
    "ToneProbe", "MacBarSpotlightKeys", "MacBarPopKeys", "MacBarToneBackend", "MacBarControlsBackend", "ShellMinimizeBackend",
    "BarAim", "BarTray", "BarLiveActivities", "BarFocusPill", "BarPinned", "BarWeather", "BarSystemMonitor", "BarBattery",
    "BarMediaIsland", "MediaIslandBtn", "MediaIslandPopover",
    "DockTip", "DockThumb", "DockBackdrop", "DockGlass", "Backdrop", "BackdropPool", "GlassCapture", "LiveWall",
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
    seen, todo = set(), ["shell", "ShellMain"]  # shell.qml loads ShellMain.qml by URL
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
        shell = read("ShellMain")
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
        self.assertRegex(bar, r"interval: 45000; onTriggered: if \(!popLoader\.open\) \{ popLoader\.active = false; gc\(\); popFrameT\.start\(\); \}")
        self.assertRegex(bar, r"id: popFrameT; interval: 250; onTriggered: if \(popLoader\.Window\.window\) popLoader\.Window\.window\.update\(\)")
        dock = read("MacDock")
        self.assertRegex(dock, r"onPrefsShownChanged: if \(prefsShown\) prefsUnloadT\.stop\(\); else prefsUnloadT\.restart\(\)")
        self.assertRegex(dock, r"interval: 45000; onTriggered: if \(!root\.prefsShown\) prefsLoader\.active = false")

    def test_wallpaper_preview_fbo_only_live_while_picker_shown(self):
        self.assertRegex(read("WallpaperPickerWindow"),
                         r"id: wpTilePreviewTex\s*sourceItem: wpTilePreview\s*hideSource: true\s*live: wpWin\.visible")

    def test_dock_glass_fbos_are_gated(self):
        dock = read("DockGlass")
        self.assertRegex(dock, r"id: bsrc[\s\S]*?live: dg\.fboLive")
        self.assertRegex(dock, r"id: bblur\b[\s\S]*?live: dg\.fboLive")
        self.assertRegex(dock, r"id: bblur2[\s\S]*?live: dg\.bn > 1\.0 && dg\.fboLive")
        self.assertRegex(read("DockBackdrop"), r"id: flatSrc[\s\S]*?live: false")

    def test_idle_dock_glass_repaints_on_wallpaper_swap(self):
        self.assertRegex(read("DockBackdrop"), r"id: wpShown\n[^}]*?onSourceChanged: ui\.pokeGlass\(\)")

    def test_live_activity_wave_bars_contrast_with_pill(self):
        bar = read("BarLiveActivities")
        m = re.search(r"id: actWaveBar\n[\s\S]*?\n\s*color: ([^\n]+)", bar)
        self.assertIsNotNone(m)
        self.assertTrue(m.group(1).startswith("barBpal.fg"), m.group(1))


QML_TOOL = Path("/usr/lib/qt6/bin/qml")
GLASS_HARNESS = """import QtQml
import QtQml.Models
QtObject {
    id: root
    property QtObject ui: QtObject { property int glassWindows: 0 }
    property ListModel wm: ListModel {}
    property Instantiator inst: Instantiator {
        model: root.wm
        delegate: QtObject {
            required property bool ov
            property bool overlap: ov
            property bool visible: true
            property bool near: false
            readonly property bool nearNow: false
            readonly property QtObject ui: root.ui
%s
        }
    }
    Component.onCompleted: {
        var seen = [];
        wm.append({ ov: true }); wm.append({ ov: true }); wm.append({ ov: false });
        seen.push(ui.glassWindows);
        wm.setProperty(0, "ov", false);
        seen.push(ui.glassWindows);
        wm.setProperty(2, "ov", true);
        seen.push(ui.glassWindows);
        wm.clear();
        seen.push(ui.glassWindows);
        console.log("GLASS " + seen.join(" "));
        Qt.quit();
    }
}
"""


def glass_counts(dock_src: str) -> list[int]:
    """Run the Dock window delegate's glass-count lines in a QtQml-only (QCoreApplication) engine."""
    m = re.search(r"^([ \t]*)readonly property bool reachesGlass:.*?^\1Component\.onDestruction:[^\n]*\n", dock_src, re.S | re.M)
    if not m:
        raise AssertionError("window delegate glass-count block not found in DockBackdrop.qml")
    with tempfile.TemporaryDirectory() as td:
        qml = Path(td) / "glass.qml"
        qml.write_text(GLASS_HARNESS % m.group(0), encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "HOME": td, "QT_QPA_PLATFORM": "offscreen", "QML_DISABLE_DISK_CACHE": "1",
               "QT_FORCE_STDERR_LOGGING": "1"}
        r = subprocess.run([str(QML_TOOL), "-a", "core", str(qml)], capture_output=True, text=True, timeout=60, env=env)
    found = re.search(r"GLASS ([\d ]+)", r.stderr)
    if not found:
        raise AssertionError(f"harness printed no counts (rc={r.returncode}): {r.stderr[-2000:]}")
    return [int(x) for x in found.group(1).split()]


class DockGlassCountTests(unittest.TestCase):
    # three windows (two over the Dock) -> one leaves -> the third moves over -> all close
    EXPECTED = [2, 1, 2, 0]

    def test_glass_window_count_matches_windows_over_the_dock(self):
        self.assertEqual(glass_counts(read("DockBackdrop")), self.EXPECTED)

    def test_harness_catches_double_count_on_creation(self):
        # the unguarded counter: the first binding pass and onCompleted both count a window created over the Dock
        unguarded = ("readonly property bool reachesGlass: overlap && visible\n"
                     "onReachesGlassChanged: ui.glassWindows += reachesGlass ? 1 : -1\n"
                     "Component.onCompleted: { near = nearNow; if (reachesGlass) ui.glassWindows++; }\n"
                     "Component.onDestruction: if (reachesGlass) ui.glassWindows--\n")
        self.assertNotEqual(glass_counts(unguarded), self.EXPECTED)



def run_qml(src: str, tag: str, app: str = "gui") -> str:
    """Run a QML harness offscreen (no compositor) and return what it logged after `tag `."""
    with tempfile.TemporaryDirectory() as td:
        qml = Path(td) / "harness.qml"
        qml.write_text(src, encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "HOME": td, "QT_QPA_PLATFORM": "offscreen", "QML_DISABLE_DISK_CACHE": "1",
               "QT_FORCE_STDERR_LOGGING": "1", "QT_QUICK_BACKEND": "software"}
        r = subprocess.run([str(QML_TOOL), "-a", app, str(qml)], capture_output=True, text=True, timeout=60, env=env)
    found = re.search(r"%s ([^\n]*)" % tag, r.stderr)
    if not found:
        raise AssertionError(f"harness printed no {tag} line (rc={r.returncode}): {r.stderr[-2000:]}")
    return found.group(1).strip()


# The shipped pill in an offscreen window; `ACT` logs, per state, the frames drawn in 2 s and the pill's text.
LIVE_ACT_HARNESS = """import QtQuick
import QtQuick.Window
import "%(macshell)s"
Window {
    id: win
    visible: true; width: 300; height: 40
    property int frames: 0
    onFrameSwapped: frames++
    property bool barShown: true
    property var modelData: ({ name: "DP-1" })
    property string scrName: "DP-1"
    Item { id: uiItem; property string pop: "" }
    Item { id: right; property var over: ({}) }
    QtObject {
        id: bar
        property var hub: null
        property bool liveActivities: true
        property bool recording: false
        property bool recRun: false
        property int recSecs: 0
        property bool txRecording: false
        property bool txBusy: false
        property string txState: ""
        property int txSecs: 0
        property string txSource: ""
        property bool txEnabled: false
        property bool reduceMotion: false
        property bool gaming: false
        property var screenFullscreen: ({})
        property var discordState: ({ running: true, inCall: true, muted: false, deafened: false })
        function fontForWeight(w, f) { return f; }
        function syncLiveActs(model, list) {
            model.clear();
            for (const a of list) model.append({ actKind: a.kind, actText: a.text, actColor: a.color, actPulse: !!a.pulse,
                                                 actAction: a.action, actStop: a.stopAction || "" });
        }
    }
    BarLiveActivities { id: pill; barRef: bar; ui: uiItem; rightRow: right; win: win; barBpal: ({ fg: "#ffffff", fam: "Sans" }) }
    property var log: []
    property int at: -1
    readonly property var states: [
        ["call", () => {}],
        ["fullscreen", () => { bar.screenFullscreen = { "DP-1": true }; }],
        ["other-fullscreen", () => { bar.screenFullscreen = { "DP-2": true }; }],
        ["wave", () => { bar.discordState = {}; bar.txRecording = true; }],
        ["deaf", () => { bar.txRecording = false; bar.discordState = { running: true, inCall: true, muted: false, deafened: true }; }],
    ]
    function next() {
        if (at >= 0) log.push(states[at][0] + "=" + frames + "=" + pill.activities[0].text);
        if (++at >= states.length) { console.log("ACT " + log.join(" ")); Qt.quit(); return; }
        states[at][1]();
        settle.restart();
    }
    Timer { id: settle; interval: 300; running: true; onTriggered: { if (win.at < 0) { win.next(); return; } win.frames = 0; count.restart(); } }
    Timer { id: count; interval: 2000; onTriggered: win.next() }
}
"""


class LiveActivityFrameRateTests(unittest.TestCase):
    def test_pulsing_pill_draws_at_most_8_frames_a_second_and_none_in_fullscreen_or_deafened(self):
        out = run_qml(LIVE_ACT_HARNESS % {"macshell": QML.as_uri()}, "ACT", "widget")
        got = {name: (int(frames), text) for name, frames, text in (e.split("=") for e in out.split())}
        for state in ("call", "other-fullscreen", "wave"):
            self.assertGreaterEqual(got[state][0], 6, f"{state}: the pill no longer pulses: {out}")
            self.assertLessEqual(got[state][0], 16, f"{state}: more than 8 frames/s: {out}")
        self.assertEqual(got["call"][1], "Call")
        self.assertEqual(got["fullscreen"][0], 0, out)
        self.assertEqual(got["deaf"], (0, "Deaf"), out)


def block(src: str, start: str, file: str) -> str:
    """The lines from the one starting with `start` (4-space member level) through the member's closing brace.

    A child object there becomes a property, so the harness root (a plain QtObject) can hold it."""
    m = re.search(r"^    %s.*?^    \}\n" % re.escape(start), src, re.S | re.M)
    if not m:
        raise AssertionError(f"{start!r} block not found in {file}")
    return re.sub(r"^    (Timer|QtObject) \{", r"    property \1 child%d: \1 {" % m.start(), m.group(0), flags=re.M)


# Loaders are stand-ins that log when they turn active (ms after both settings are ready, -1 before). The driver
# ticks every 50 ms: tick 1 runs `early` (a call before the first frame), tick 4 readies the bar, tick 6 the Dock.
# The second module blocks the event loop for `stall_ms`, as a busy host does. "+" marks a module that turned active in
# the same step (event loop turn) as the one before; that holds however late the step runs.
STAGE_HARNESS = """import QtQml
QtObject {
    id: %(root)s
    property bool settingsReady: false
    property QtObject bar: QtObject { id: macBar; property bool settingsReady: false }
    property QtObject dock: QtObject { id: macDock; property bool settingsReady: false }
    property real t0: 0
    property var log: []
    property bool sameStep: false
    function endStep() { sameStep = false; }
    function mod(l) { l.active = true; return l; }
    component Fake: QtObject {
        property bool active: false
        onActiveChanged: {
            if (!active) return;
            %(root)s.log.push((%(root)s.sameStep ? "+" : "") + objectName + "@" + (%(root)s.t0 ? Date.now() - %(root)s.t0 : -1));
            %(root)s.sameStep = true; Qt.callLater(%(root)s.endStep);
            if (%(root)s.log.length === 2) for (const end = Date.now() + %(stall_ms)d; Date.now() < end;) {}
        }
    }
%(fakes)s
%(code)s
    property Timer driver: Timer {
        property int n: 0
        interval: 50; repeat: true; running: true
        onTriggered: {
            n++;
            if (n === 1) { %(early)s }
            if (n === 4) macBar.settingsReady = true;
            if (n === 6) { %(root)s.t0 = Date.now(); macDock.settingsReady = true; %(root)s.settingsReady = true; }
            if (n === 30) { console.log("STAGE " + %(root)s.log.join(" ")); Qt.quit(); }
        }
    }
}
"""


def stage_log(code: str, root: str, loaders: tuple[str, ...], early: str = "", stall_ms: int = 0) -> list[tuple[str, int]]:
    fakes = "\n".join('    property Fake f_%s: Fake { id: %s; objectName: "%s" }' % (l, l, l) for l in loaders)
    out = run_qml(STAGE_HARNESS % {"root": root, "fakes": fakes, "code": code, "early": early, "stall_ms": stall_ms}, "STAGE")
    return [(name, int(ms)) for name, ms in (e.split("@") for e in out.split())]


SHELL_MODULES = ("desktopL", "widgetsL", "clockL", "decorL", "wmL")
BAR_SERVICES = ("spotContentL", "screenshotSearchL", "notifAiL")


class PostFirstFrameStagingTests(unittest.TestCase):
    def assert_staged(self, log, order):
        self.assertEqual([n for n, _ in log], list(order), log)
        # Module n is due 150 + 80 n ms after the settings. Not the gap to the one before: after a late tick a repeating
        # Timer is on schedule again with the next one, so that gap shrinks without anything loading early.
        for n, (_, ms) in enumerate(log):
            self.assertGreaterEqual(ms, 140 + 80 * n, f"module {n} before its step: {log}")

    def shell_stage(self, early="", stall_ms=0):
        shell = read("ShellMain")
        code = block(shell, "property int moduleStage:", "shell.qml") + block(shell, "property bool clockWanted:", "shell.qml")
        return stage_log(code, "shellRoot", SHELL_MODULES, early, stall_ms)

    def test_shell_modules_load_one_per_step_after_the_first_frame(self):
        self.assert_staged(self.shell_stage(), ("desktopL", "widgetsL", "wmL", "decorL"))

    def test_a_late_step_is_not_taken_for_two_modules_in_one(self):
        log = self.shell_stage(stall_ms=140)
        self.assertGreaterEqual(log[2][1], 360, f"the stall did not delay the third step: {log}")
        self.assert_staged(log, ("desktopL", "widgetsL", "wmL", "decorL"))

    def test_harness_catches_two_modules_in_one_step(self):
        double = """    property int stage: 0
    property Timer stageT: Timer {
        interval: shellRoot.stage === 0 ? 150 : 80
        repeat: true
        running: macBar.settingsReady && macDock.settingsReady && shellRoot.stage < 2
        onTriggered: [[desktopL, widgetsL], [wmL, decorL]][shellRoot.stage++].forEach(function (l) { l.active = true; })
    }
"""
        for stall_ms in (0, 300):      # 300: the second step is late enough to meet the time bounds
            with self.subTest(stall_ms=stall_ms), self.assertRaisesRegex(AssertionError, r"\+widgetsL.*\+decorL"):
                self.assert_staged(stage_log(double, "shellRoot", SHELL_MODULES, stall_ms=stall_ms),
                                   ("desktopL", "widgetsL", "wmL", "decorL"))

    def test_early_call_loads_its_module_at_once_and_the_stage_skips_it(self):
        log = self.shell_stage("wmL.active = true;")
        self.assertEqual(log[0], ("wmL", -1), log)
        self.assertEqual([n for n, _ in log[1:]], ["desktopL", "widgetsL", "decorL"], log)
        self.assertGreaterEqual(log[1][1], 140, log)

    def test_clock_is_not_staged(self):
        self.assertNotIn("clockL", [n for n, _ in self.shell_stage()])

    def test_clock_with_something_to_keep_loads_one_step_after_the_modules(self):
        self.assert_staged(self.shell_stage("shellRoot.clockWanted = true;"), ("desktopL", "widgetsL", "wmL", "decorL", "clockL"))

    def test_harness_catches_loading_everything_at_startup(self):
        old = "    Component.onCompleted: Qt.callLater(function () { [desktopL, widgetsL, clockL, decorL, wmL].forEach(function (l) { l.active = true; }); })\n"
        log = stage_log(old, "shellRoot", SHELL_MODULES)
        with self.assertRaises(AssertionError):
            self.assert_staged(log, ("desktopL", "widgetsL", "wmL", "decorL"))

    def test_bar_services_load_one_per_step_after_the_first_frame(self):
        code = block(read("MacBar"), "property int serviceStage:", "MacBar.qml")
        self.assert_staged(stage_log(code, "root", BAR_SERVICES), BAR_SERVICES)

    def test_file_search_starts_once_after_the_shell_modules_and_leaves_again(self):
        # the file index is built off the startup path; the idle timer stops the client again unless Spotlight is open
        bar = read("MacBar")
        timers = "".join(block(bar, "Timer {\n        id: %s\n" % t, "MacBar.qml") for t in ("spotPrewarmT", "spotSearchIdleTimer"))
        timers = timers.replace("45000", "2000").replace("12000", "300").replace("interval: 1000", "interval: 200")
        # an unused client leaves early, one that was searched with stays for the next search
        for panel_open, requests, expected in (("false", 0, ["start", "stop"]), ("false", 1, ["start"]), ("true", 0, ["start"])):
            out = run_qml("""import QtQml
QtObject {
    id: root
    property var hub: null
    property QtObject spotContent: QtObject { property bool panelOpen: %s }
    property int fileSearchReqSeq: %d
    property var log: []
    property real t0: 0
    function prewarmSpotlightSearch() { log.push("start@" + (t0 ? Date.now() - t0 : -1)); }
    function stopSpotlightSearchClients() { log.push("stop@" + (Date.now() - t0)); }
    property QtObject fakeHub: QtObject { property int moduleStage: 0 }
%s
    property Timer driver: Timer {
        property int n: 0
        interval: 50; repeat: true; running: true
        onTriggered: {
            n++;
            if (n === 2) root.hub = root.fakeHub;
            if (n > 2 && n < 10) root.fakeHub.moduleStage = Math.floor(n / 2) - 1;
            if (n === 10) { root.t0 = Date.now(); root.fakeHub.moduleStage = 4; }
            if (n === 30) { console.log("SPOT " + root.log.join(" ")); Qt.quit(); }
        }
    }
}
""" % (panel_open, requests, timers), "SPOT").split()
            self.assertEqual([e.split("@")[0] for e in out], expected, out)
            self.assertGreaterEqual(int(out[0].split("@")[1]), 190, out)

    def test_bar_services_are_url_loaders(self):
        bar = read("MacBar")
        for lid, file in (("spotContentL", "SpotlightContent"), ("screenshotSearchL", "ScreenshotSearch"), ("notifAiL", "NotifAi")):
            self.assertRegex(bar, r'Loader \{ id: %s; active: false; Component\.onCompleted: %s\.setSource\(Qt\.resolvedUrl\("%s\.qml"\)'
                             % (lid, lid, file) if lid != "screenshotSearchL" else
                             r'id: screenshotSearchL\n\s*active: false\n\s*Component\.onCompleted: screenshotSearchL\.setSource\(Qt\.resolvedUrl\("ScreenshotSearch\.qml"\)')
        # opening Spotlight loads both Spotlight services before any bar window reacts
        self.assertRegex(bar, r"function spotOpen\(mode\) \{ if \(!spotlightEnabled\) return; loadSpotlight\(\);")
        self.assertRegex(bar, r"else \{ loadSpotlight\(\); spotRequest\+\+; \}")


MC_HARNESS = """import QtQml
QtObject {
    id: shellRoot
    function loaded(l) { return l.item; }
    property QtObject mc: QtObject { id: mcItem; property bool shown: true }
    property QtObject loader: QtObject { id: mcL; property bool active: true; readonly property var item: active ? mcItem : null }
%(code)s
    property var seen: []
    property Timer driver: Timer {
        property int n: 0
        interval: 50; repeat: true; running: true
        onTriggered: {
            n++;
            if (n === 1) mcItem.shown = false;          // closes
            if (n === 3) mcItem.shown = true;           // reopened before the idle time is up
            if (n === 8) { shellRoot.seen.push(mcL.active); mcItem.shown = false; }
            if (n === 16) { shellRoot.seen.push(mcL.active); console.log("MC " + shellRoot.seen.join(" ")); Qt.quit(); }
        }
    }
}
"""


class MissionControlIdleUnloadTests(unittest.TestCase):
    def unload_trace(self, code: str) -> str:
        return run_qml(MC_HARNESS % {"code": code}, "MC")

    def test_mission_control_unloads_a_minute_after_it_closes(self):
        code = block(read("ShellMain"), "Timer {\n        id: mcIdleUnload", "shell.qml")
        self.assertIn("interval: 60000", code)
        # same timer at 200 ms: the reopen at 100 ms cancels the first countdown, the close at 400 ms unloads at 600 ms
        self.assertEqual(self.unload_trace(code.replace("interval: 60000", "interval: 200")), "true false")

    def test_harness_catches_unload_while_open(self):
        eager = "    property Timer t: Timer { interval: 200; running: !!mcL.item; onTriggered: { mcL.active = false; gc(); } }\n"
        self.assertNotEqual(self.unload_trace(eager), "true false")


CLOCK_HARNESS = """import QtQml
QtObject {
    id: shellRoot
    property bool clockWanted: false
    property string raw: ""
    function text() { return raw; }
    function onLoaded() %(body)s
    Component.onCompleted: {
        var out = [];
        for (const c of %(cases)s) { clockWanted = false; raw = c; onLoaded(); out.push(clockWanted ? 1 : 0); }
        console.log("CLOCK " + out.join(""));
        Qt.quit();
    }
}
"""


class ClockOnDemandTests(unittest.TestCase):
    CASES = {
        "": 0, "{}": 0, "not json": 0,
        '{"alarms": [{"on": false}], "timer": {"state": "idle"}, "sw": {"running": false, "acc": 0}, "snoozes": []}': 0,
        '{"alarms": [{"on": false}, {"on": true}]}': 1,
        '{"timer": {"state": "running"}}': 1,
        '{"timer": {"state": "paused"}}': 1,
        '{"sw": {"running": true, "acc": 0}}': 1,
        '{"sw": {"running": false, "acc": 1200}}': 1,
        '{"snoozes": [{"at": 1}]}': 1,
        '{"ringing": {"kind": "alarm"}}': 1,
    }

    def test_clock_is_wanted_only_with_something_to_keep(self):
        m = re.search(r"id: clockState\n.*?onLoaded: (\{.*?^        \})\n", read("ShellMain"), re.S | re.M)
        self.assertIsNotNone(m, "clockState FileView onLoaded not found in shell.qml")
        import json
        out = run_qml(CLOCK_HARNESS % {"body": m.group(1), "cases": json.dumps(list(self.CASES))}, "CLOCK")
        self.assertEqual(out, "".join(str(v) for v in self.CASES.values()))

    def test_hub_clock_calls_load_the_module(self):
        shell = read("ShellMain")
        self.assertRegex(shell, r"property var clock: clockL\.item \|\| \(\{")
        for fn in ("open", "startTimer"):
            self.assertIn("%s: (...a) => shellRoot.mod(clockL).%s(...a)" % (fn, fn), shell)


# ClockApp persistence with a fake store: each case starts cold (file not loaded yet), may start a timer, then the
# store reports loaded (or failed). Prints "<timer state>/<label> saves=<n> recents=<ms,...>" per case.
TIMER_HARNESS = """import QtQml
QtObject {
    id: root
    property bool loaded: false
    property var alarms: []
    property var cities: []
    property var timer: ({ state: "idle", total: 0, label: "" })
    property var sw: ({ running: false, startAt: 0, acc: 0, laps: [] })
    property var recents: []
    property var snoozes: []
    property int saves: 0
    property string raw: ""
    property QtObject later: QtObject { id: saveLater; function restart() { root.saves++; } }
    function text() { return raw; }
    function refreshTz() { }
    function storeLoaded() %(loaded)s
    function storeFailed() { %(failed)s }
%(code)s
    Component.onCompleted: {
        const disk = '{"timer": {"state": "idle", "total": 5000, "label": "disk"}, "recents": [5000]}';
        const cases = [
            [true, disk, true], [false, disk, true], [true, "", false],
            [false, '{"timer": {"state": "paused", "total": 9000, "left": 4000, "label": "disk"}}', true]];
        var out = [];
        for (const [cold, file, ok] of cases) {
            loaded = false; timerDirty = false; saves = 0; recents = []; raw = file;
            timer = ({ state: "idle", total: 0, label: "" });
            if (cold) startTimer(60000, "tea");
            if (ok) storeLoaded(); else storeFailed();
            out.push(timer.state + "/" + timer.label + " saves=" + saves + " recents=" + recents.join(","));
        }
        loaded = true; saves = 0; startTimer(1000, "warm");
        out.push(timer.state + "/" + timer.label + " saves=" + saves);
        console.log("TIMER " + out.join(";"));
        Qt.quit();
    }
}
"""


class ClockColdTimerTests(unittest.TestCase):
    """A hub startTimer can load ClockApp and start the timer before clock.json has loaded."""

    def timer_trace(self, clock: str) -> list[str]:
        loaded = re.search(r"id: store\n.*?onLoaded: (\{.*?^        \})\n", clock, re.S | re.M)
        failed = re.search(r"id: store\n.*?onLoadFailed: ([^\n]*)\n", clock, re.S)
        self.assertTrue(loaded and failed, "store FileView handlers not found in ClockApp.qml")
        code = "".join(re.search(r"^    %s.*\n" % re.escape(s), clock, re.M).group(0) for s in ("property bool timerDirty:", "function save()"))
        code += block(clock, "function finishLoad()", "ClockApp.qml") + block(clock, "function startTimer(", "ClockApp.qml")
        return run_qml(TIMER_HARNESS % {"loaded": loaded.group(1), "failed": failed.group(1), "code": code}, "TIMER").split(";")

    def test_timer_started_before_the_file_loads_survives_and_is_saved(self):
        self.assertEqual(self.timer_trace(read("ClockApp")), [
            "running/tea saves=1 recents=60000,5000",      # disk's idle timer does not overwrite it, written once loaded
            "idle/disk saves=0 recents=5000",              # nothing started: the file wins and nothing is rewritten
            "running/tea saves=1 recents=60000",           # no file yet: still written once the load gives up
            "paused/disk saves=0 recents=",
            "running/warm saves=1",                        # after the load a start saves at once
        ])

    def test_harness_catches_load_overwriting_the_running_timer(self):
        clock = read("ClockApp")
        old = clock.replace("if (o.timer && !root.timerDirty)", "if (o.timer)", 1)
        self.assertNotEqual(old, clock)
        self.assertEqual(self.timer_trace(old)[0].split()[0], "idle/disk")


# MacBar's Spotlight / screenshot search / notification AI services with fake Loaders (item only while active). Each
# case starts with nothing loaded and does what a bar window, Spotlight or System Settings may do before the services'
# post-first-frame stage; it prints the result or the error it hit.
BAR_STUB_HARNESS = """import QtQml
QtObject {
    id: root
    property bool screenshotSearchEnabled: true
    function tr(s) { return s; }
    property QtObject spotImpl: QtObject { property var calls: []; property bool panelOpen: true
        function ensureConfig() { calls.push("ensureConfig"); } function loadConfig() { calls.push("loadConfig"); }
        function setConfig(k, v) { calls.push(k); } function maybePrewarm(q) { calls.push("prewarm " + q); } }
    property QtObject ssImpl: QtObject { property string request: ""; property string script: "/s.py" }
    property QtObject naImpl: QtObject { property var calls: []; function setConfig(k, v) { calls.push(k + "=" + v); } }
    property QtObject l1: QtObject { id: spotContentL; property bool active: false; readonly property var item: active ? root.spotImpl : null }
    property QtObject l2: QtObject { id: screenshotSearchL; property bool active: false; readonly property var item: active ? root.ssImpl : null }
    property QtObject l3: QtObject { id: notifAiL; property bool active: false; readonly property var item: active ? root.naImpl : null }
    property var barScreenshotSearch: root.screenshotSearch
    readonly property var settingsSpot: root.spotContent
    function loaders() { return [spotContentL.active, screenshotSearchL.active, notifAiL.active].map(a => a ? 1 : 0).join(""); }
%(code)s
    Component.onCompleted: {
        const cases = {
            reads: () => {
                const s = root.spotContent, ss = root.screenshotSearch, n = root.notifAi;
                return [s.panelOpen, s.asking, s.streamBodyText.length, s.streamFirstLine.length, s.isAsk("? x"),
                    s.items("x", []).length, s.semanticItems("~ x", []).length, s.askItems("? x").length, s.aiEnabled,
                    s.contentDirs.join(","), s.models.length, ss.script, ss.hits.length, ss.failed || ss.indexFailed,
                    ss.pending || ss.indexing, n.loaded, n.aiEnabled, n.summaryOn, n.model, n.modelReady].join(",") + " " + loaders();
            },
            shotRow: () => root.screenshotItems("shot cat")[0].title + " " + loaders(),
            spotlightClick: () => { root.spotContent.ensureConfig(); return root.spotImpl.calls.join(",") + " " + (root.spotContent === root.spotImpl) + " " + loaders(); },
            shotQuery: () => { root.barScreenshotSearch.request = "shot cat";
                return root.ssImpl.request + " " + (root.barScreenshotSearch === root.ssImpl) + " " + loaders(); },
            prewarm: () => { root.spotContent.maybePrewarm("? hi"); return root.spotImpl.calls.join(",") + " " + loaders(); },
            settings: () => { root.settingsSpot.loadConfig(); root.settingsSpot.setConfig("aiEnabled", true); return root.spotImpl.calls.join(","); },
            notifSettings: () => { root.notifAi.setConfig("notifAiSummary", true); return root.naImpl.calls.join(",") + " " + (root.notifAi === root.naImpl) + " " + loaders(); },
            idle: () => { root.spotContent.cancelAsk(); root.spotContent.onPanelClosed(); root.spotContent.request(""); return root.spotImpl.calls.join(",") + " " + loaders(); }
        };
        var out = [];
        for (const name in cases) {
            spotContentL.active = screenshotSearchL.active = notifAiL.active = false;
            spotImpl.calls = []; naImpl.calls = []; ssImpl.request = "";
            try { out.push(name + ": " + cases[name]()); } catch (e) { out.push(name + ": ERR " + e); }
        }
        console.log("STUB " + out.join(";"));
        Qt.quit();
    }
}
"""


class BarServiceStubTests(unittest.TestCase):
    """Until the bar services load, readers get closed/empty stand-ins and calls that need a service load it first."""

    def stub_trace(self, bar: str, spot: str) -> dict[str, str]:
        lines = "".join(re.search(r"^    %s.*\n" % re.escape(s), bar, re.M).group(0) for s in (
            "readonly property var spotContent:", "readonly property var screenshotSearch:", "readonly property var notifAi:",
            "readonly property bool screenshotSearchLoaded:", "function loadSpotlight()"))
        code = lines + "".join(block(bar, "QtObject {\n        id: %s" % i, "MacBar.qml")
                               for i in ("spotContentStub", "screenshotSearchStub", "notifAiStub"))
        # screenshotItems runs in the lazy Spotlight backend; its barCtx is the bar (this harness root)
        code += block(spot, "function screenshotItems(q)", "MacBarSpotlightBackend.qml").replace("I18n.tr(", "tr(").replace("barCtx.", "root.")
        out = run_qml(BAR_STUB_HARNESS % {"code": code}, "STUB")
        return dict(e.split(": ", 1) for e in out.split(";"))

    def test_early_reads_and_calls_never_hit_a_missing_service(self):
        self.assertEqual(self.stub_trace(read("MacBar"), read("MacBarSpotlightBackend")), {
            "reads": "false,false,0,0,false,0,0,0,false,,0,,0,false,false,false,false,false,,false 000",
            "shotRow": "Searching screenshots… 000",
            "spotlightClick": "ensureConfig true 110",   # the bar icon opens Spotlight without spotOpen()
            "shotQuery": "shot cat true 110",           # the query reaches the loaded search, which bar windows now read
            "prewarm": "prewarm ? hi 110",
            "settings": "loadConfig,aiEnabled",
            "notifSettings": "notifAiSummary=true true 001",
            "idle": " 000",                              # closing or the idle stop does not load anything
        })

    def test_harness_catches_null_services(self):
        bar, spot = read("MacBar"), read("MacBarSpotlightBackend")
        old_spot = spot.replace("!barCtx.screenshotSearchLoaded || q !== barCtx.screenshotSearch.request", "q !== barCtx.screenshotSearch.request", 1)
        self.assertNotEqual(old_spot, spot)
        old = bar
        for s in ("spotContent", "screenshotSearch", "notifAi"):
            old = old.replace("readonly property var %s: %sL.item || %sStub" % (s, s, s), "readonly property var %s: %sL.item" % (s, s), 1)
        self.assertNotEqual(old, bar)
        trace = self.stub_trace(old, old_spot)
        for case in ("reads", "shotRow", "spotlightClick", "shotQuery", "notifSettings"):
            self.assertIn("ERR TypeError", trace[case], case)


CC_HARNESS = """import QtQuick
QtObject {
    id: root
    property bool panelTextWhite: false
    readonly property bool panelTextDark: !panelTextWhite
    property real ptk: panelTextDark ? 0 : 1
    readonly property bool ccDark: true
    property real ccDk: ccDark ? 1 : 0
    property bool increaseContrast: false
    property color accent: "#0A84FF"
    property string boldFontFamily: ""
%(fns)s
%(pal)s
    Component.onCompleted: {
        var out = [];
        for (const dark of [false, true]) {
            panelTextWhite = dark;
            out.push([ccPal.fg, ccPal.fg2, ccPal.fg3].map(function (c) { return (0.2126 * c.r + 0.7152 * c.g + 0.0722 * c.b).toFixed(2); }).join(","));
        }
        console.log("CC " + out.join(" "));
        Qt.quit();
    }
}
"""


class ControlCenterContrastTests(unittest.TestCase):
    """V-L1: the Control Center is always dark glass, so its text stays light whatever the panel text tone is."""

    def cc_luma(self, bar: str) -> list[str]:
        fns = "\n".join(re.search(r"^    function %s\(l, d\).*$" % f, bar, re.M).group(0) for f in ("mixp", "ccMix"))
        pal = block(bar, "QtObject {\n        id: ccPal", "MacBar.qml")
        return run_qml(CC_HARNESS % {"fns": fns, "pal": pal}, "CC").split()

    def test_cc_text_is_light_in_light_and_dark_mode(self):
        for mode in self.cc_luma(read("MacBar")):
            self.assertTrue(all(float(v) > 0.9 for v in mode.split(",")), mode)

    def test_harness_catches_text_following_the_panel_tone(self):
        bar = read("MacBar")
        old = bar.replace("readonly property color fg: root.ccMix(", "readonly property color fg: root.mixp(", 1)
        self.assertNotEqual(old, bar)
        light, dark = self.cc_luma(old)
        self.assertLess(float(light.split(",")[0]), 0.5, light)


class GrabImageSizeTests(unittest.TestCase):
    """Qt ignores sourceSize on an itemgrabber: url and warns on every grab: the size goes to grabToImage as targetSize."""

    def test_tone_probe_grab_is_capped_by_target_size_not_source_size(self):
        bar = read("ToneProbe")
        grab = re.search(r"var ok = grabSrc\.grabToImage\(function \(r\) \{.*?\}, Qt\.size\(gtw, gth\)\);", bar, re.S)
        self.assertIsNotNone(grab, "grabToImage must get a targetSize")
        for dim, src in (("gtw", "gw"), ("gth", "gh")):
            self.assertRegex(bar, r"%s = Math\.max\(1, Math\.min\(4096, %s\)\)" % (dim, src))
        img = re.search(r"Image \{\s*id: grabImg\b.*?\n    \}", bar, re.S).group(0)
        self.assertNotIn("sourceSize", img)
        self.assertIn("tp.grabUrl", img)


if __name__ == "__main__":
    unittest.main()
