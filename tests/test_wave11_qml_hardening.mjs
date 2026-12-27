import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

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

