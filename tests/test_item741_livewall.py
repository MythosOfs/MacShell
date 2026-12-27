"""Item 741 / follow-up of item 725: the animated wallpaper really plays, pauses, unloads and resumes at runtime.

Runs LiveWall.qml + LiveWallPlayer.qml in quickshell on Qt's offscreen platform with a small generated video.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
FILES = ("LiveWall.qml", "LiveWallPlayer.qml", "LiveWallRegistry.js")
RUN_TIMEOUT_S = 60 if STRICT_TIMING else 120
FFMPEG_TIMEOUT_S = 30 if STRICT_TIMING else 90
MAX_TICKS = 400 if STRICT_TIMING else 1600
OTHER_START_MS = 700 if STRICT_TIMING else 1100

SHELL = """
import QtQuick
import Quickshell
ShellRoot {
    FloatingWindow {
        visible: true
        implicitWidth: 160; implicitHeight: 90
        LiveWall { id: wall; anchors.fill: parent; role: "bar"; live: true; unloadAfterMs: 300; video: Quickshell.env("VIDEO") }
        LiveWall { id: second; anchors.fill: parent; role: "bar"; live: true; unloadAfterMs: 300; video: Quickshell.env("VIDEO") }
    }
    function box(w) {
        for (var i = 0; i < w.children.length; i++) if (w.children[i].item) return w.children[i].item;
        return null;
    }
    function player(w) {
        var b = box(w);
        for (var i = 0; b && i < b.data.length; i++) if (b.data[i].playbackState !== undefined) return b.data[i];
        return null;
    }
    property var out: ({})
    property int step: 0
    property int ticks: 0
    property int maxTicks: parseInt(Quickshell.env("MAX_TICKS") || "400")
    function next(key, value) { out[key] = value; step++; ticks = 0; }
    Timer {
        interval: 20; repeat: true; running: true
        onTriggered: {
            var p = player(wall);
            if (++ticks > maxTicks) { out.stuck = step; step = 99; }
            if (step === 0 && p && p.position > 1200) {
                out.drawn = box(wall).children[0].visible;
                out.decoders = (player(wall) ? 1 : 0) + (player(second) ? 1 : 0);
                second.paused = true; wall.paused = true;
                next("playedTo", p.position);
            } else if (step === 1) {
                next("pausedState", p.playbackState);
            } else if (step === 2 && !p && !player(second)) {
                next("resumePos", wall.resumePos);
                wall.paused = false;
            } else if (step === 3 && p && p.hasVideo && p.position > 0) {
                next("resumedAt", p.position);
            } else if (step === 4 && p.position < out.resumedAt - 100) {
                next("looped", true);
            } else if (step === 5 && p.position > 1200) {
                wall.paused = true; wall.video = Quickshell.env("VIDEO2"); wall.paused = false;
                next("switched", true);
            } else if (step === 6 && p && String(p.source).indexOf("other") > 0 && p.hasVideo && p.position > 0) {
                next("otherAt", p.position);
                wall.video = "";  second.video = "";
            } else if (step === 7 && !p) {
                next("stopped", true);
            } else if (step >= 8) {
                console.log("RESULT:" + JSON.stringify(out));
                Qt.quit();
            }
        }
    }
}
"""


class LiveWallRuntime(unittest.TestCase):
    def test_play_pause_unload_resume_loop_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name in FILES:
                shutil.copy2(ROOT / "MacShell" / name, tmp / name)
            shutil.copytree(ROOT / "shared", tmp / "shared")
            (tmp / "shell.qml").write_text(SHELL, encoding="utf-8")
            video = tmp / "wall paper #1.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=30:duration=3",
                            "-pix_fmt", "yuv420p", str(video)], check=True, timeout=FFMPEG_TIMEOUT_S)
            other = shutil.copy2(video, tmp / "other.mp4")
            env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "XDG_RUNTIME_DIR": str(tmp), "LANG": "C.UTF-8",
                   "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "QT_FFMPEG_DECODING_HW_DEVICE_TYPES": ",",
                   "VIDEO": str(video), "VIDEO2": str(other), "MAX_TICKS": str(MAX_TICKS)}
            tmp.chmod(0o700)
            run = subprocess.run(["quickshell", "-p", str(tmp / "shell.qml")], env=env, capture_output=True, text=True,
                                 timeout=RUN_TIMEOUT_S)
            log = run.stdout + run.stderr
        found = re.search(r"RESULT:(\{.*\})", log)
        self.assertTrue(found, log[-3000:])
        out = json.loads(found.group(1))
        self.assertNotIn("stuck", out, log[-3000:])
        self.assertNotIn("cannot play", log)
        self.assertTrue(out["drawn"], out)
        self.assertEqual(out["decoders"], 1, "two monitors share one decoder")
        self.assertEqual(out["pausedState"], 2)
        self.assertGreater(out["resumePos"], 1000, out)
        self.assertGreater(out["resumedAt"], out["resumePos"] - 300, "the wallpaper jumped back to the start")
        self.assertLess(out["otherAt"], OTHER_START_MS, "a new wallpaper starts at the place of the old one")


if __name__ == "__main__":
    unittest.main()
