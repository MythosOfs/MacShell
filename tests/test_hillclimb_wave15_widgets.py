"""Hillclimb Wave 15 (Item 546): offscreen Qt6/Quickshell verification for widget fixes & speedups.

- PERF-102: Alarms timer ring (30-minute timer) repaints <=1 fps steady-state (was ~63 fps) and 0 when occluded.
- PERF-122: MarqueeText allocates 0 MultiEffect / edgeMask layers when text fits and releases them when shrinking back.
- PERF-117 & PERF-023: PlayerWidget 40 ms timer is strictly gated on visible/playing/lyricsView/lyricsSynced/!occluded,
  lyrics lines keep 0 persistent blur FBOs at rest, briefly blur during the 420 ms line transition, and release all
  lyrics mask/list layers when lyrics close.
- BUG-159: SystemMonitorWidget rings repaint on size switch (small -> large) and dark/light theme switch without any
  metric change.
- BUG-197: WidgetGlassSource triggers recap() when wallVideo turns off while wallUrl stays unchanged.
- BUG-221: ScreenshotSearch restarts a running inotifywait with the new folder path on folder change.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
MACSHELL = ROOT / "MacShell"
MS_URL = MACSHELL.as_uri()


def headless_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_FORCE_STDERR_LOGGING"] = "1"
    return env


def qml_runtime() -> str:
    for c in (shutil.which("qml6"), "/usr/lib/qt6/bin/qml", shutil.which("qml")):
        if c and os.access(c, os.X_OK):
            return c
    raise AssertionError("Qt qml runtime (qt6-declarative) not found")


def qs_runtime() -> str:
    qs = shutil.which("qs")
    if qs and os.access(qs, os.X_OK):
        return qs
    raise AssertionError("quickshell (qs) binary not found")


def run_qml(source: str, timeout: int | None = None) -> str:
    if timeout is None:
        timeout = 30 if STRICT_TIMING else 120
    with tempfile.TemporaryDirectory(prefix="wave15-qml-") as td:
        p = Path(td) / "harness.qml"
        p.write_text(source, encoding="utf-8")
        r = subprocess.run([qml_runtime(), str(p)], env=headless_env(), capture_output=True, text=True, timeout=timeout)
        return r.stdout + r.stderr


class Perf102TimerRingTest(unittest.TestCase):
    """PERF-102: 30-minute Alarms timer ring must paint <=1 fps (was ~63 fps) and 0 while occluded."""

    def test_30min_timer_ring_paints_at_most_1fps_and_pauses_when_occluded(self):
        extra = (MACSHELL / "ExtraWidgets.qml").read_text(encoding="utf-8")
        start = extra.index("Canvas {\n                        id: tring")
        depth, i = 0, extra.index("{", start)
        while True:
            depth += {"{": 1, "}": -1}.get(extra[i], 0)
            if depth == 0:
                break
            i += 1
        tring_block = extra[start:i + 1]
        self.assertNotRegex(tring_block, r"Behavior on f\b", "PERF-102: 1000 ms Behavior on f must be removed")
        col_start = tring_block.index("Column {")
        tring_clean = (
            tring_block[:col_start]
            + "    onPainted: { h.totalPaints++; h.lastF = f; if (h.measuring) { h.steadyPaints++; h.stepPaints++; } }\n}"
        )
        tring_clean = tring_clean.replace("ca.size", '"s"').replace("ca.orange", '"#FF9F0A"')

        out = run_qml(f"""import QtQuick
Window {{
    id: h
    visible: true; width: 200; height: 200
    property real frac: 1.0
    property bool measuring: false
    property int totalPaints: 0
    property int steadyPaints: 0
    property int occludedPaints: 0
    property real lastF: -1
    property int step: 0
    property int stepPaints: 0
    property real paintDeadline: 0
    function finishSteady() {{
        h.measuring = false;
        var beforeOcc = h.totalPaints;
        ca.occluded = true;
        h.frac = (1800 - 4) / 1800.0;
        h.frac = (1800 - 5) / 1800.0;
        h.occludedPaints = h.totalPaints - beforeOcc;
        ca.occluded = false;
        finishT.start();
    }}
    Item {{
        id: ca
        anchors.fill: parent
        property bool occluded: false
        readonly property real frac: h.frac
        {tring_clean}
    }}
    // Start steady-state window after initial paint; each f change waits for its paint signal
    Timer {{ interval: {200 if STRICT_TIMING else 800}; running: true; onTriggered: {{ h.measuring = true; h.step = 0; h.steadyPaints = 0; tick.start(); }} }}
    Timer {{
        id: tick
        interval: 1000; repeat: false; running: false
        onTriggered: {{
            h.step++;
            h.stepPaints = 0;
            h.frac = (1800 - h.step) / 1800.0;
            h.paintDeadline = Date.now() + {2000 if STRICT_TIMING else 15000};
            paintPoll.start();
        }}
    }}
    Timer {{
        id: paintPoll; interval: 20; repeat: true; running: false
        onTriggered: {{
            if (h.stepPaints > 0 || Date.now() >= h.paintDeadline) {{
                paintPoll.stop();
                if (h.step < 3 && h.stepPaints > 0) tick.start();
                else h.finishSteady();
            }}
        }}
    }}
    Timer {{
        id: finishT; interval: {150 if STRICT_TIMING else 600}
        onTriggered: {{
            console.log("RESULT " + JSON.stringify({{
                steadyPaints: h.steadyPaints,
                steadyFps: +(h.steadyPaints / 3.0).toFixed(2),
                occludedPaints: h.occludedPaints,
                lastF: h.lastF,
                frac: h.frac
            }}));
            Qt.quit();
        }}
    }}
}}
""")
        m = re.search(r"RESULT (\{.*\})", out)
        self.assertTrue(m, out[-2000:])
        res = json.loads(m.group(1))
        self.assertLessEqual(res["steadyFps"], 1.0, f"steady repaint rate must be <= 1 fps, got {res}")
        self.assertGreaterEqual(res["steadyPaints"], 2, f"ring must still paint on second ticks: {res}")
        self.assertEqual(res["occludedPaints"], 0, f"occluded ring must not repaint: {res}")
        self.assertAlmostEqual(res["lastF"], res["frac"], places=6, msg="ring must snap to exact frac on un-occlude")


class Perf122MarqueeTextTest(unittest.TestCase):
    """PERF-122: MultiEffect + edgeMask layer exist only while text overflows."""

    def test_zero_fbo_layers_when_text_fits_and_released_on_shrink(self):
        out = run_qml(f"""import QtQuick
import "{MS_URL}" as MS
Window {{
    id: h
    visible: true; width: 400; height: 200
    function stats(item) {{
        var layers = 0, effects = 0, seen = [];
        function walk(o) {{
            if (!o || seen.indexOf(o) >= 0) return;
            seen.push(o);
            if (String(o).indexOf("QQuickMultiEffect") >= 0) effects++;
            if (o.layer && o.layer.enabled) layers++;
            var ch = o.children || [];
            for (var i = 0; i < ch.length; i++) walk(ch[i]);
        }}
        walk(item);
        return {{ layers: layers, effects: effects, overflow: item.overflow }};
    }}
    MS.MarqueeText {{ id: fit; width: 300; text: "Short title"; pixelSize: 16 }}
    MS.MarqueeText {{ id: dyn; y: 40; width: 120; text: "A very long artist and album title that definitely overflows"; pixelSize: 16 }}
    property var snap: ({{}})
    Timer {{
        interval: {120 if STRICT_TIMING else 600}; running: true
        onTriggered: {{
            h.snap.fit = h.stats(fit);
            h.snap.overflowing = h.stats(dyn);
            dyn.text = "Fits now";
            t2.start();
        }}
    }}
    Timer {{
        id: t2; interval: {120 if STRICT_TIMING else 600}
        onTriggered: {{
            h.snap.afterShrink = h.stats(dyn);
            console.log("RESULT " + JSON.stringify(h.snap));
            Qt.quit();
        }}
    }}
}}
""")
        m = re.search(r"RESULT (\{.*\})", out)
        self.assertTrue(m, out[-2000:])
        res = json.loads(m.group(1))
        self.assertEqual(res["fit"], {"layers": 0, "effects": 0, "overflow": False})
        self.assertEqual(res["overflowing"], {"layers": 1, "effects": 1, "overflow": True})
        self.assertEqual(res["afterShrink"], {"layers": 0, "effects": 0, "overflow": False})


class Perf117And023PlayerWidgetTest(unittest.TestCase):
    """PERF-117 & PERF-023: strict 40 ms timer gating and 0 persistent blur FBOs on lyrics lines."""

    def test_lyrics_timer_gates_and_transition_only_blur(self):
        out = run_qml(f"""import QtQuick
import "{MS_URL}" as MS
Window {{
    id: h
    visible: true; width: 420; height: 420
    function probe(pw) {{
        var timers40 = 0, listMaskLayers = 0, lineBlurLayers = 0, seen = [];
        function walk(o) {{
            if (!o || seen.indexOf(o) >= 0) return;
            seen.push(o);
            if (o.layer && o.layer.enabled) {{
                var s = String(o);
                if (s.indexOf("QQuickListView") >= 0 || (s.indexOf("QQuickRectangle") >= 0 && Math.round(o.height) > 200))
                    listMaskLayers++;
                else if (Math.round(o.height) > 5 && Math.round(o.height) < 80 && Math.round(o.width) > 180)
                    lineBlurLayers++;
            }}
            var res = o.resources || [];
            for (var j = 0; j < res.length; j++) {{
                if (String(res[j]).indexOf("Timer") >= 0 && res[j].interval === 40 && res[j].running)
                    timers40++;
            }}
            var ch = o.children || [];
            for (var i = 0; i < ch.length; i++) walk(ch[i]);
            if (o.contentItem) walk(o.contentItem);
        }}
        walk(pw);
        return {{ timers40: timers40, listMaskLayers: listMaskLayers, lineBlurLayers: lineBlurLayers }};
    }}
    MS.PlayerWidget {{
        id: smallP; x: 20; y: 20; size: "small"; style: "dark"; hasPlayer: true; playing: true; lyricsOn: true; lyricsSynced: true
        lyrics: [{{t:0,text:"A"}},{{t:5,text:"B"}}]
    }}
    MS.PlayerWidget {{
        id: largeP; x: 20; y: 20; size: "large"; style: "dark"; hasPlayer: true; playing: true; lyricsOn: true; lyricsSynced: true; position: 5.5
        lyrics: [
            {{t:0,text:"Line zero alpha"}}, {{t:2,text:"Line one beta"}}, {{t:5,text:"Line two current"}},
            {{t:8,text:"Line three gamma"}}, {{t:11,text:"Line four delta"}}, {{t:14,text:"Line five epsilon"}},
            {{t:17,text:"Line six zeta"}}, {{t:20,text:"Line seven eta"}}, {{t:23,text:"Line eight theta"}},
            {{t:26,text:"Line nine iota"}}
        ]
    }}
    property var snap: ({{}})
    property int blurAttempt: 0
    property real blurDeadline: 0
    property real nextBlurAt: 0
    Timer {{
        interval: 600; running: true
        onTriggered: {{
            h.snap.smallLyricsOn = h.probe(smallP);
            h.snap.largeOpenAtRest = h.probe(largeP);
            // Occlude -> 40 ms timer must stop
            largeP.desktopCovered = true;
            h.snap.largeOccluded = h.probe(largeP);
            largeP.desktopCovered = false;
            // Pause -> 40 ms timer must stop
            largeP.playing = false;
            h.snap.largePaused = h.probe(largeP);
            largeP.playing = true;
            // Unsynced -> 40 ms timer must stop
            largeP.lyricsSynced = false;
            h.snap.largeUnsynced = h.probe(largeP);
            largeP.lyricsSynced = true;
            // Advance to next line -> transient blur fires briefly, then returns to 0
            largeP.position = 8.5;
            h.snap.duringTransition = h.probe(largeP);
            h.blurAttempt = 0;
            h.blurDeadline = Date.now() + {500 if STRICT_TIMING else 15000};
            h.nextBlurAt = Date.now() + 300;
            blurPoll.start();
        }}
    }}
    Timer {{
        id: blurPoll; interval: 10; repeat: true; running: false
        onTriggered: {{
            var now = Date.now();
            var p = h.probe(largeP);
            if (p.lineBlurLayers >= 1 || now >= h.blurDeadline) {{
                h.snap.duringTransition = p;
                blurPoll.stop();
                tSettled.start();
                return;
            }}
            if (now >= h.nextBlurAt) {{
                var positions = [11.5, 14.5, 17.5, 20.5, 23.5, 26.5];
                largeP.position = positions[h.blurAttempt % positions.length];
                h.blurAttempt++;
                h.nextBlurAt = now + 300;
            }}
        }}
    }}
    Timer {{
        id: tSettled; interval: {520 if STRICT_TIMING else 1000}
        onTriggered: {{
            h.snap.afterTransition = h.probe(largeP);
            largeP.lyricsOn = false;
            tClosed.start();
        }}
    }}
    Timer {{
        id: tClosed; interval: {520 if STRICT_TIMING else 1000}
        onTriggered: {{
            h.snap.largeClosed = h.probe(largeP);
            console.log("RESULT " + JSON.stringify(h.snap));
            Qt.quit();
        }}
    }}
}}
""")
        m = re.search(r"RESULT (\{.*\})", out)
        self.assertTrue(m, out[-2000:])
        res = json.loads(m.group(1))
        self.assertEqual(res["smallLyricsOn"]["timers40"], 0, "small widget must never run 40 ms lyrics tick")
        self.assertEqual(res["largeOccluded"]["timers40"], 0, "occluded widget must not run 40 ms lyrics tick")
        self.assertEqual(res["largePaused"]["timers40"], 0, "paused widget must not run 40 ms lyrics tick")
        self.assertEqual(res["largeUnsynced"]["timers40"], 0, "unsynced lyrics must not run 40 ms lyrics tick")
        self.assertEqual(res["largeOpenAtRest"]["timers40"], 1)
        self.assertEqual(res["largeOpenAtRest"]["lineBlurLayers"], 0, f"expected 0 persistent line blur FBOs at rest: {res}")
        self.assertGreaterEqual(res["duringTransition"]["lineBlurLayers"], 1, f"expected transient blur during 420 ms line change: {res}")
        self.assertEqual(res["afterTransition"]["lineBlurLayers"], 0, f"blur FBOs must release after 420 ms transition: {res}")
        self.assertEqual(res["largeClosed"]["timers40"], 0)
        self.assertEqual(res["largeClosed"]["listMaskLayers"], 0, f"lyrics mask/list layers must disable when closed: {res}")
        self.assertEqual(res["largeClosed"]["lineBlurLayers"], 0)


class Bug159SysmonRingsTest(unittest.TestCase):
    """BUG-159: SystemMonitorWidget rings repaint on size and theme changes without metric changes."""

    def test_rings_repaint_on_size_and_dark_theme_switch(self):
        with tempfile.TemporaryDirectory(prefix="wave15-sysmon-") as td:
            shell_qml = Path(td) / "shell.qml"
            shell_qml.write_text(f"""import QtQuick
import Quickshell
import "{MS_URL}" as MS
Scope {{
    Window {{
        id: h
        visible: true; width: 420; height: 420
        property var statsObj: QtObject {{
            property int sysmonDemand: 0
            property int sysmonCpu: 42
            property int sysmonGpu: 15
            property int sysmonRam: 60
            property string sysmonRamUsed: "9G"
            property string sysmonRamTotal: "16G"
            property int sysmonDisk: 75
            property string sysmonDiskFree: "120 GB"
            property string sysmonDiskTotal: "500 GB"
            property int sysmonTemp: 55
            property string sysmonNet: "1 MB/s"
        }}
        MS.SystemMonitorWidget {{
            id: sm
            stats: h.statsObj
            style: "normal"
            size: "small"
            darkGlass: true
        }}
        property int largeDiskPaints: 0
        property var snap: ({{}})
        function findCanvases(item) {{
            var out = [], seen = [];
            function walk(o) {{
                if (!o || seen.indexOf(o) >= 0) return;
                seen.push(o);
                if (String(o).indexOf("GaugeRing") >= 0 && o.pctVal === 75 && o.strokeBase === 5) out.push(o);
                var ch = o.children || [];
                for (var i = 0; i < ch.length; i++) walk(ch[i]);
            }}
            walk(item);
            return out;
        }}
        Component.onCompleted: {{
            var rings = findCanvases(sm);
            var disk = rings[0];
            h._disk = disk;
            if (disk) disk.painted.connect(function() {{ h.largeDiskPaints++; }});
        }}
        property var _disk: null
        Timer {{
            interval: {200 if STRICT_TIMING else 600}; running: true
            onTriggered: {{
                h.snap.found = h._disk !== null;
                h.snap.beforeSwitch = h.largeDiskPaints;
                sm.size = "large";
                tTheme.start();
            }}
        }}
        Timer {{
            id: tTheme; interval: {220 if STRICT_TIMING else 600}
            onTriggered: {{
                h.snap.afterSizeSwitch = h.largeDiskPaints;
                sm.style = "dark";
                tLight.start();
            }}
        }}
        Timer {{
            id: tLight; interval: {200 if STRICT_TIMING else 600}
            onTriggered: {{
                h.snap.afterDark = h.largeDiskPaints;
                sm.style = "normal";
                tEnd.start();
            }}
        }}
        Timer {{
            id: tEnd; interval: {220 if STRICT_TIMING else 600}
            onTriggered: {{
                h.snap.afterLight = h.largeDiskPaints;
                console.log("RESULT " + JSON.stringify(h.snap));
                Qt.quit();
            }}
        }}
    }}
}}
""", encoding="utf-8")
            r = subprocess.run([qs_runtime(), "-p", str(shell_qml)], cwd=td, env=headless_env(), capture_output=True, text=True, timeout=30 if STRICT_TIMING else 120)
            out = r.stdout + r.stderr
        m = re.search(r"RESULT (\{.*\})", out)
        self.assertTrue(m, out[-2000:])
        res = json.loads(m.group(1))
        self.assertGreater(res["afterSizeSwitch"], res["beforeSwitch"], f"lDiskRing must repaint on small->large switch: {res}")
        self.assertGreater(res["afterLight"], res["afterDark"], f"lDiskRing must repaint on dark->light switch: {res}")


class Bug197WidgetGlassSourceTest(unittest.TestCase):
    """BUG-197: turning off wallVideo with identical wallUrl must trigger recap()."""

    def test_recap_runs_when_video_wallpaper_turns_off(self):
        out = run_qml(f"""import QtQuick
import "{MS_URL}" as MS
Window {{
    id: h
    visible: true; width: 200; height: 200
    Item {{ id: fakeWall; width: 100; height: 100; property int users: 0 }}
    MS.WidgetGlassSource {{
        id: gs
        screenW: 320; screenH: 180
        wallUrl: "file:///tmp/still.png"
        wallVideo: "/tmp/loop.mp4"
        sharedWall: fakeWall
        glassBlur: 12
    }}
    property int sigChanges: 0
    property int capStepTicks: 0
    Connections {{
        target: gs
        function onCapSigChanged() {{ h.sigChanges++; }}
        function onCapStepChanged() {{ h.capStepTicks++; }}
    }}
    property var snap: ({{}})
    Timer {{
        interval: {150 if STRICT_TIMING else 600}; running: true
        onTriggered: {{
            h.snap.before = {{ sigChanges: h.sigChanges, capStepTicks: h.capStepTicks, streaming: gs.streaming }};
            // Turn off animated wallpaper, keeping the exact same still wallUrl
            gs.wallVideo = "";
            tEnd.start();
        }}
    }}
    Timer {{
        id: tEnd; interval: {180 if STRICT_TIMING else 600}
        onTriggered: {{
            h.snap.after = {{ sigChanges: h.sigChanges, capStepTicks: h.capStepTicks, streaming: gs.streaming }};
            console.log("RESULT " + JSON.stringify(h.snap));
            Qt.quit();
        }}
    }}
}}
""")
        m = re.search(r"RESULT (\{.*\})", out)
        self.assertTrue(m, out[-2000:])
        res = json.loads(m.group(1))
        self.assertTrue(res["before"]["streaming"])
        self.assertFalse(res["after"]["streaming"])
        self.assertGreater(res["after"]["sigChanges"], res["before"]["sigChanges"], f"capSig must change when wallVideo turns off: {res}")
        self.assertGreater(res["after"]["capStepTicks"], res["before"]["capStepTicks"], f"recap() must run when wallVideo turns off: {res}")


class Bug221ScreenshotSearchFolderRestartTest(unittest.TestCase):
    """BUG-221: changing ScreenshotSearch.folder restarts running inotifywait on the new folder."""

    def test_watcher_restarts_with_new_folder_argv(self):
        with tempfile.TemporaryDirectory(prefix="wave15-shot-") as td:
            d = Path(td)
            bin_dir = d / "bin"
            bin_dir.mkdir()
            dir_a = d / "shotsA"
            dir_b = d / "shotsB"
            dir_a.mkdir()
            dir_b.mkdir()
            log_file = d / "inotify.log"
            shim = bin_dir / "inotifywait"
            shim.write_text(
                f"#!/bin/sh\necho \"$$|$*\" >> \"{log_file}\"\nexec sleep 30\n",
                encoding="utf-8",
            )
            shim.chmod(0o755)

            shell_qml = d / "shell.qml"
            shell_qml.write_text(f"""import QtQuick
import Quickshell
import "{MS_URL}" as MS
Scope {{
    MS.ScreenshotSearch {{
        id: ss
        enabled: true
        folder: "{dir_a}"
    }}
    Timer {{
        interval: {800 if STRICT_TIMING else 2000}; running: true
        onTriggered: ss.folder = "{dir_b}"
    }}
    Timer {{
        interval: {2200 if STRICT_TIMING else 6000}; running: true
        onTriggered: {{ ss.enabled = false; Qt.quit(); }}
    }}
}}
""", encoding="utf-8")
            env = headless_env()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}"
            env["HOME"] = str(d)
            env["XDG_CONFIG_HOME"] = str(d / ".config")
            env["XDG_CACHE_HOME"] = str(d / ".cache")
            # Exercise the BUG-221 fallback watcher: force the daemon to answer watch_fallback
            # instead of confirming a push watch, which would (correctly) keep inotifywait off.
            env["MACSHELL_SCREENSHOT_PUSH_INOTIFY"] = "0"
            subprocess.run([qs_runtime(), "-p", str(shell_qml)], cwd=d, env=env, capture_output=True, text=True, timeout=20 if STRICT_TIMING else 120)
            self.assertTrue(log_file.exists(), "fake inotifywait was never started")
            lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertGreaterEqual(len(lines), 2, f"expected watcher restart on folder change, got: {lines}")
            self.assertIn(str(dir_a), lines[0], f"first watch must target dirA: {lines}")
            self.assertIn(str(dir_b), lines[-1], f"restarted watch must target dirB: {lines}")
            # Confirm old PID is no longer alive
            old_pid = int(lines[0].split("|", 1)[0])
            deadline = time.monotonic() + (0.1 if STRICT_TIMING else 10.0)
            while time.monotonic() < deadline and os.path.exists(f"/proc/{old_pid}"):
                time.sleep(0.05)
            self.assertFalse(os.path.exists(f"/proc/{old_pid}"), f"old watcher pid {old_pid} still alive")


if __name__ == "__main__":
    unittest.main()
