"""Shared animated wallpaper for the glass widgets (MAC-050).

MacWidgets keeps one LiveWall per desktop window; the widgets show it through WallCrop. The wall may only decode while some
WallCrop shows it, so WallCrop must keep LiveWall.users exact while crops come and go, switch walls or outlive the wall.
Runs the real WallCrop.qml / LiveWall.qml in Qt's `qml` tool (offscreen, no video needed) and checks the count.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QML = shutil.which("qml6") or ("/usr/lib/qt6/bin/qml" if os.access("/usr/lib/qt6/bin/qml", os.X_OK) else None)

HARNESS = """
import QtQuick
import "file://%(dir)s"
Item {
    id: top
    property var log: []
    function say(s) { log.push(s); }
    LiveWall { id: a; video: "/nonexistent.mp4"; live: users > 0; visible: users > 0 }
    LiveWall { id: b; video: "/nonexistent.mp4"; live: users > 0; visible: users > 0 }
    Component { id: cropC; WallCrop { width: 10; height: 10 } }
    Component { id: wallC; LiveWall { video: "/nonexistent.mp4" } }
    Component.onCompleted: {
        say("start " + a.users + " " + a.active);
        var c1 = cropC.createObject(top, { wall: a });
        var c2 = cropC.createObject(top, { wall: a });
        var c3 = cropC.createObject(top, { wall: null });
        say("three " + a.users + " " + a.active + " " + a.visible);
        c3.wall = a;
        say("c3on " + a.users);
        c3.wall = b;
        say("c3moved " + a.users + " " + b.users);
        c3.wall = null;
        say("c3off " + a.users + " " + b.users);
        c1.destroy(); c2.destroy(); c3.destroy();
        Qt.callLater(function () {
            say("gone " + a.users + " " + a.active + " " + a.visible);
            var w = wallC.createObject(top);
            var c4 = cropC.createObject(top, { wall: w });
            say("own " + w.users);
            w.destroy();
            Qt.callLater(function () {
                c4.destroy();       // must not touch the destroyed wall
                Qt.callLater(function () { say("done"); console.log("RESULT " + log.join("|")); Qt.quit(); });
            });
        });
    }
}
"""


@unittest.skipIf(QML is None, "Qt 6 qml tool not installed")
class WallCrop(unittest.TestCase):
    def test_users_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "h.qml"
            f.write_text(HARNESS % {"dir": ROOT / "MacShell"}, encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
            out = subprocess.run([QML, str(f)], capture_output=True, text=True, timeout=60, env=env)
        log = out.stdout + out.stderr
        lines = [l for l in log.splitlines() if "RESULT " in l]
        self.assertTrue(lines, log[-2000:])
        steps = lines[0].split("RESULT ", 1)[1].split("|")
        self.assertEqual(steps, [
            "start 0 false",
            "three 2 true true",
            "c3on 3",
            "c3moved 2 1",
            "c3off 2 0",
            "gone 0 false false",
            "own 1",
            "done",
        ])

    def test_livewall_pause_unload(self) -> None:
        harness = """
import QtQuick
import "file://%(dir)s"
Item {
    id: top
    property var log: []
    function say(s) { log.push(s); }
    LiveWall { id: lw; video: "/nonexistent.mp4"; live: true; paused: false; unloadAfterMs: 60 }
    Timer {
        id: t1; interval: 140
        onTriggered: {
            say("afterPause " + lw.unloaded);
            lw.paused = false;
            say("resumed " + lw.unloaded);
            console.log("RESULT " + log.join("|"));
            Qt.quit();
        }
    }
    Component.onCompleted: {
        say("init " + lw.active + " " + lw.unloaded);
        lw.paused = true;
        say("pausedNow " + lw.unloaded);
        t1.start();
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "p.qml"
            f.write_text(harness % {"dir": ROOT / "MacShell"}, encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
            out = subprocess.run([QML, str(f)], capture_output=True, text=True, timeout=60, env=env)
        log = out.stdout + out.stderr
        lines = [l for l in log.splitlines() if "RESULT " in l]
        self.assertTrue(lines, log[-2000:])
        steps = lines[0].split("RESULT ", 1)[1].split("|")
        self.assertEqual(steps, [
            "init true false",
            "pausedNow false",
            "afterPause true",
            "resumed false",
        ])
        self.assertNotIn("TypeError", log)
        self.assertNotIn("ReferenceError", log)

    def test_livewall_decoder_dedup_across_monitors(self) -> None:
        harness = """
import QtQuick
import "file://%(dir)s"
import "file://%(dir)s/LiveWallRegistry.js" as Reg
Item {
    id: top
    property var log: []
    function say(s) { log.push(s); }
    LiveWall { id: bar0; role: "bar"; video: "/same.mp4"; live: true; priority: 10; preferred: true }
    LiveWall { id: bar1; role: "bar"; video: "/same.mp4"; live: true; priority: 10; preferred: false }
    LiveWall { id: dock0; role: "dock"; video: "/same.mp4"; live: true; priority: 30; preferred: true }
    LiveWall { id: dock1; role: "dock"; video: "/same.mp4"; live: true; priority: 30; preferred: false }
    WallCrop { id: crop0; wall: bar0; width: 10; height: 10 }
    WallCrop { id: crop1; wall: bar1; width: 10; height: 10 }
    Component.onCompleted: {
        say("init " + Reg.activeDecoderCount("bar", "/same.mp4") + " " + Reg.activeDecoderCount("dock", "/same.mp4") + " " + bar0.ownsDecoder + " " + bar1.ownsDecoder + " " + dock0.ownsDecoder + " " + dock1.ownsDecoder + " " + crop0.visible + " " + crop1.visible);
        bar0.paused = true;
        say("bar0Paused " + Reg.activeDecoderCount("bar", "/same.mp4") + " " + bar0.ownsDecoder + " " + bar1.ownsDecoder + " " + crop0.visible + " " + crop1.visible);
        bar1.live = false;
        say("bar1Off " + Reg.activeDecoderCount("bar", "/same.mp4") + " " + bar1.ownsDecoder);
        bar0.paused = false;
        say("bar0Resumed " + Reg.activeDecoderCount("bar", "/same.mp4") + " " + bar0.ownsDecoder);
        console.log("RESULT " + log.join("|"));
        Qt.quit();
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "d.qml"
            f.write_text(harness % {"dir": ROOT / "MacShell"}, encoding="utf-8")
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
            out = subprocess.run([QML, str(f)], capture_output=True, text=True, timeout=60, env=env)
        log = out.stdout + out.stderr
        lines = [l for l in log.splitlines() if "RESULT " in l]
        self.assertTrue(lines, log[-2000:])
        steps = lines[0].split("RESULT ", 1)[1].split("|")
        self.assertEqual(steps, [
            "init 1 1 true false true false true false",
            "bar0Paused 1 false true false true",
            "bar1Off 0 false",
            "bar0Resumed 1 true",
        ])
        self.assertNotIn("TypeError", log)
        self.assertNotIn("ReferenceError", log)


if __name__ == "__main__":
    unittest.main()
