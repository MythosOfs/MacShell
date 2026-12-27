import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

const ROOT = new URL("..", import.meta.url);
const read = (rel) => readFileSync(new URL(rel, ROOT), "utf8");
const QML = ["/usr/lib/qt6/bin/qml", "/usr/bin/qml6"].find(existsSync);

function runQml(name, source) {
    assert.ok(QML, "Qt 6 qml runtime not installed");
    const dir = mkdtempSync(join(tmpdir(), `wave11-${name}-`));
    try {
        const file = join(dir, "harness.qml");
        writeFileSync(file, source, "utf8");
        const r = spawnSync(QML, [file], {
            env: { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_FORCE_STDERR_LOGGING: "1" },
            encoding: "utf8",
            timeout: 30000,
        });
        const out = (r.stdout || "") + (r.stderr || "");
        const m = /RESULT (\{.*\})/.exec(out);
        assert.ok(m, `no RESULT from ${name} (status ${r.status}, signal ${r.signal}):\n${out.slice(-3000)}`);
        return JSON.parse(m[1]);
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

function close(actual, expected, label) {
    assert.ok(Math.abs(actual - expected) < 0.01, `${label}: expected ${expected}, got ${actual}`);
}

test("ClockWidget medium layout is 358x168 and obeys scaleF", () => {
    const dir = new URL("../MacShell/", import.meta.url).href;
    const r = runQml("clock", `
import QtQuick
import "${dir}"
Item {
    ClockWidget { id: small; size: "small"; scaleF: 1.0; preview: true }
    ClockWidget { id: medium; size: "medium"; scaleF: 1.0; preview: true }
    ClockWidget { id: mediumScaled; size: "medium"; scaleF: 0.8; preview: true }
    ClockWidget { id: large; size: "large"; scaleF: 1.0; preview: true }
    Timer { interval: 100; running: true; onTriggered: {
        console.log("RESULT " + JSON.stringify({
            small: [small.width, small.height],
            medium: [medium.width, medium.height],
            mediumScaled: [mediumScaled.width, mediumScaled.height],
            large: [large.width, large.height]
        }));
        Qt.quit();
    } }
}
`);
    close(r.small[0], 168, "small width");
    close(r.small[1], 168, "small height");
    close(r.medium[0], 358, "medium width");
    close(r.medium[1], 168, "medium height");
    close(r.mediumScaled[0], 286.4, "scaled medium width");
    close(r.mediumScaled[1], 134.4, "scaled medium height");
    close(r.large[0], 358, "large width");
    close(r.large[1], 354, "large height");
});

test("WidgetGlassSource drops the shared wall decoder while no widget reads it and restores it", () => {
    const dir = new URL("../MacShell/", import.meta.url).href;
    const r = runQml("wgs", `
import QtQuick
import "${dir}"
Item {
    id: top
    property int before: -1
    property int dropped: -1
    property bool droppedTex: false
    property int restored: -1
    property bool restoredTex: false
    LiveWall { id: wall; video: "/nonexistent.mp4"; live: true; ownsDecoder: false; role: "widgets" }
    WidgetGlassSource { id: src; screenW: 320; screenH: 180; wallUrl: ""; wallVideo: "/nonexistent.mp4"; sharedWall: wall; hasGlassWidgets: true; glassBlur: 12 }
    Timer { interval: 60; running: true; onTriggered: { top.before = wall.users; src.hasGlassWidgets = false; t2.start(); } }
    Timer { id: t2; interval: 450; onTriggered: { top.dropped = wall.users; top.droppedTex = src.texDropped; src.hasGlassWidgets = true; t3.start(); } }
    Timer { id: t3; interval: 120; onTriggered: {
        top.restored = wall.users; top.restoredTex = src.texDropped;
        console.log("RESULT " + JSON.stringify({ before: top.before, dropped: top.dropped, droppedTex: top.droppedTex, restored: top.restored, restoredTex: top.restoredTex }));
        Qt.quit();
    } }
}
`);
    assert.equal(r.before, 1, "wall in use while the shared glass reads it");
    assert.equal(r.dropped, 0, "wall decoder released once glass is no longer needed");
    assert.equal(r.droppedTex, true, "glass textures dropped");
    assert.equal(r.restored, 1, "wall in use again when glass returns");
    assert.equal(r.restoredTex, false, "glass textures restored");
});

test("SafeCapture treats Hyprland numeric fullscreen states as fullscreen", () => {
    const src = read("MacShell/SafeCapture.qml");
    const bitChecks = [...src.matchAll(/typeof want\.fullscreen === "number" && \(want\.fullscreen & 2\) !== 0/g)];
    assert.equal(bitChecks.length, 3, "gone, recover and attach must all recognize numeric fullscreen");
    assert.match(src, /readonly property bool gone:.*!alive\(want\).*want\.fullscreen === true.*want\.fullscreen & 2/, "gone must gate on fullscreen");
    const isFullscreen = new Function("want", `return (${bitChecks[0][0]}) || want.fullscreen === true;`);
    assert.equal(isFullscreen({ fullscreen: 0 }), false, "0 is not fullscreen");
    assert.equal(isFullscreen({ fullscreen: 1 }), false, "1 (maximized) is not fullscreen");
    assert.equal(isFullscreen({ fullscreen: 2 }), true, "2 (fullscreen) is fullscreen");
    assert.equal(isFullscreen({ fullscreen: 3 }), true, "3 (fullscreen+maximized) is fullscreen");
    assert.equal(isFullscreen({ fullscreen: true }), true, "legacy boolean true is fullscreen");
    assert.equal(isFullscreen({ fullscreen: false }), false, "false is not fullscreen");
});
