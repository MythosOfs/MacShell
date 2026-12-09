// Offscreen-QML probe for the lazy Help search pool: rebuilds only while the Help menu is
// open, and the cached hits stay identical to a direct computation across app/menu/language
// dependency changes.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const PROBE = `
import QtQuick
Item {
    property bool open: false
    property int tick: 0
    property string lang: "en"
    property var counter: ({ n: 0 })
    function build() { counter.n++; return [lang + "-" + tick] }
    readonly property var pool: {
        if (!open) return [];
        var _r = tick;
        return build();
    }
    readonly property var hits: (open && query.trim() !== "") ? pool : []
    property string query: ""
    function ref() { return (open && query.trim() !== "") ? [lang + "-" + tick] : [] }
    function step(label) {
        var ok = JSON.stringify(hits) === JSON.stringify(ref());
        console.log(label + " builds=" + counter.n + " hits=" + hits.length + " hit=[" + hits.join(",") + "] match=" + ok);
    }
    Component.onCompleted: {
        step("create");
        tick = 1; tick = 2; tick = 3;
        step("closedTicks");
        open = true;
        step("openNoQuery");
        query = "a";
        step("openQuery");
        tick = 4;
        step("openTick");
        lang = "ru";
        step("openLang");
        open = false;
        step("closed");
        tick = 5; lang = "es";
        step("closedChanges");
        Qt.quit();
    }
}
`;

const dir = mkdtempSync(join(tmpdir(), "help-pool-probe-"));
try {
    const file = join(dir, "probe.qml");
    writeFileSync(file, PROBE);
    const r = spawnSync("qml6", [file], {
        encoding: "utf8",
        env: { ...process.env, QT_QPA_PLATFORM: "offscreen", QT_ASSUME_STDERR_HAS_CONSOLE: "1" },
    });
    if (r.error && r.error.code === "ENOENT") {
        console.log("skipped: qml6 not installed");
        process.exit(0);
    }
    assert.equal(r.status, 0, `qml6 failed: ${r.stderr || r.stdout}`);
    const seen = {};
    for (const line of String(r.stderr).split("\n")) {
        const m = /^qml: (\w+) builds=(\d+) hits=(\d+) hit=\[(.*?)\] match=(true|false)$/.exec(line.trim());
        if (m) seen[m[1]] = { builds: Number(m[2]), hits: Number(m[3]), hit: m[4], match: m[5] === "true" };
    }
    for (const label of ["create", "closedTicks", "openNoQuery", "openQuery", "openTick", "openLang", "closed", "closedChanges"]) {
        assert.ok(seen[label], `probe did not report ${label}: ${r.stderr}`);
        assert.equal(seen[label].match, true, `${label}: cached hits differ from the direct computation`);
    }
    // closed: changes of tick/lang must not rebuild the pool at all
    assert.equal(seen.create.builds, 0);
    assert.equal(seen.closedTicks.builds, 0, "dependency change rebuilt the pool while Help was closed");
    // open: the first build happens on open, then every tick/lang change invalidates once
    assert.equal(seen.openNoQuery.builds, 1, "opening Help should build the pool exactly once");
    assert.equal(seen.openQuery.builds, 1, "typing must reuse the cache");
    assert.equal(seen.openTick.builds, 2, "menu revision change while open must invalidate");
    assert.equal(seen.openLang.builds, 3, "language change while open must invalidate");
    assert.equal(seen.openTick.hit, "en-4");
    assert.equal(seen.openLang.hit, "ru-4");
    // closed again: no further rebuilds
    assert.equal(seen.closed.builds, 3);
    assert.equal(seen.closedChanges.builds, 3, "dependency change rebuilt the pool after Help closed");
    console.log("ok");
} finally {
    rmSync(dir, { recursive: true, force: true });
}
