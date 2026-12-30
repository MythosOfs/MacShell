// Sizes and speeds: one formatter (shared/Units.js) with the locale's decimal separator everywhere.   node tests/test_units.mjs
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const Units = new Function(read("../shared/Units.js").replace(".pragma library", "") + "\nreturn { size, rate, decimals };")();

const KB = 1024, MB = KB * 1024, GB = MB * 1024, TB = GB * 1024;
const inputs = [0, 512, 1.5 * KB, 1.5 * MB, 1.5 * GB, 1.82 * TB];
assert.deepEqual(inputs.map((b) => Units.size(b, ",")), ["0 B", "512 B", "1,5 KB", "1,5 MB", "1,50 GB", "1,82 TB"]);
assert.deepEqual(inputs.map((b) => Units.size(b, ".")), ["0 B", "512 B", "1.5 KB", "1.5 MB", "1.50 GB", "1.82 TB"]);
assert.equal(Units.size(1.5 * KB), "1.5 KB");
for (const none of [NaN, undefined, "x", -1]) assert.equal(Units.size(none, ","), "");
assert.deepEqual([0, 900, 84 * KB, 1.25 * MB].map((b) => Units.rate(b, ",")), ["0 B/s", "900 B/s", "84 KB/s", "1,3 MB/s"]);
assert.equal(Units.decimals("15.6 / 31.2 GB", ","), "15,6 / 31,2 GB");
assert.equal(Units.decimals("1.2 MB/s", ","), "1,2 MB/s");
assert.equal(Units.decimals(16, ","), "16");
assert.equal(Units.decimals("—", ","), "—");

// No QML file builds a size of its own, and every call passes the locale's separator.
const dir = new URL("../MacShell/", import.meta.url);
const callers = [];
for (const f of readdirSync(dir).filter((n) => /\.(qml|js)$/.test(n))) {
    const src = read("../MacShell/" + f);
    assert.doesNotMatch(src, /toFixed\(\d\)\)?\s*\+\s*" ?([KMGT]?B|bytes)(\/s)?\b/, `${f}: use shared/Units.js for sizes`);
    assert.doesNotMatch(src, /function (formatBytes|humanSize)\b/, `${f}: use shared/Units.js for sizes`);
    // the argument list of each call, brackets counted
    for (const m of src.matchAll(/\bUnits\.(size|rate|decimals)\(/g)) {
        let i = m.index + m[0].length;
        for (let d = 1; d > 0 && i < src.length; i++) d += src[i] === "(" ? 1 : src[i] === ")" ? -1 : 0;
        assert.match(src.slice(m.index, i), /, (Qt\.locale\(\)\.decimalPoint|dec)\)$/, `${f}: ${src.slice(m.index, i)}`);
        callers.push(f);
    }
}
for (const f of ["QuickLook", "SpotlightPanel", "Desktop", "SettingsPaneSystem", "SystemMonitorPopover", "SystemMonitorWidget",
    "MacWidgets", "MacBarHubBackend", "SystemDialogs", "AboutApp"])
    assert.ok(callers.includes(f + ".qml"), `${f}.qml shows sizes through shared/Units.js`);
// finished speed texts of sysmon_reader.py ("1.2 MB/s") get the separator where they come in
for (const f of ["SystemDialogs", "SystemMonitorWidget"])
    assert.match(read(`../MacShell/${f}.qml`), /etSpeed = Units\.decimals\(o\.net \|\|/, f);
console.log("units ok");
