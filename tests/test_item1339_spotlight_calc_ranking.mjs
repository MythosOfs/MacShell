// Item 1339: regression tests for Spotlight calculator, unit/dimension parsers and app ranking edge cases.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const SP = loadPragmaLib("MacShell/Spotlight.js", [
    "parseCalculator", "evalMath", "evalPercent", "parseDimension", "convertUnit",
    "parseDurationMs", "parseQuickAction"
]);
const SC = loadPragmaLib("MacShell/SearchCore.js", ["buildAppIndex", "searchApps"]);

// ── durations: adjacent and decimal components ──
assert.equal(SP.parseDurationMs("1h30m"), 5400000, "adjacent hour and minute components");
assert.equal(SP.parseDurationMs("1h30m15s"), 5415000, "adjacent h/m/s components");
assert.equal(SP.parseDurationMs("1.5h"), 5400000, "decimal hours");
assert.equal(SP.parseDurationMs("0,5h"), 1800000, "decimal comma hours");
assert.equal(SP.parseDurationMs("1h 30m"), 5400000, "spaced components stay intact");
assert.equal(SP.parseDurationMs("5m"), 300000);
assert.equal(SP.parseDurationMs("10"), 600000);
for (let r = 0; r < 3; r++) assert.equal(SP.parseDurationMs("1h30m"), 5400000, "no lastIndex leak");
assert.deepEqual(SP.parseQuickAction("t 1h30m Tea"), { kind: "timer", ms: 5400000, label: "Tea" });
assert.deepEqual(SP.parseQuickAction("timer 1,5h Pause"), { kind: "timer", ms: 5400000, label: "Pause" });
assert.deepEqual(SP.parseQuickAction("t 2h15m30s Lauf"), { kind: "timer", ms: 8130000, label: "Lauf" });
assert.deepEqual(SP.parseQuickAction("t 1h2h"), { kind: "timer", ms: 10800000, label: "" });
assert.deepEqual(SP.parseQuickAction("t 5 h264 render"), { kind: "timer", ms: 300000, label: "h264 render" });
assert.deepEqual(SP.parseQuickAction("t 30 h264 export"), { kind: "timer", ms: 1800000, label: "h264 export" });
assert.deepEqual(SP.parseQuickAction("t 10 s3 sync"), { kind: "timer", ms: 600000, label: "s3 sync" });
assert.equal(SP.parseQuickAction("t 1.5.2h"), null, "malformed decimals are not a timer");
assert.equal(SP.parseDurationMs("1.5.2h"), 0, "malformed decimals do not match a partial duration");

// ── data units: SI decimal vs IEC binary ──
assert.equal(SP.convertUnit(1, "GB", "MB"), 1000, "SI GB is decimal");
assert.equal(SP.convertUnit(1, "MiB", "KiB"), 1024, "IEC MiB is binary");
assert.equal(SP.convertUnit(1, "GiB", "MiB"), 1024);
assert.ok(Math.abs(SP.convertUnit(1, "MB", "MiB") - 1000000 / 1048576) < 1e-12);
assert.equal(SP.parseCalculator("1 MiB in KiB", null).valueText, "1024 kib");
assert.equal(SP.parseCalculator("1 GiB in MiB", null).valueText, "1024 mib");
assert.equal(SP.parseCalculator("1 GB in MB", null).valueText, "1000 mb");
assert.equal(SP.parseCalculator("1 gibibyte in mebibyte", null).valueText, "1024 mebibyte");
assert.equal(SP.parseCalculator("1 widget in mibibyte", null), null, "unknown alias stays unknown");

// ── dimensions: fractional sizes keep a clean aspect ratio and area ──
const tiny = SP.parseDimension("0.4x0.4");
assert.ok(tiny, "fractional dimensions remain supported");
assert.equal(tiny.detail.includes("NaN"), false, "aspect ratio must not be NaN:NaN");
assert.equal(tiny.detail.includes("Infinity"), false, "aspect ratio must not be Infinity");
assert.ok(tiny.detail.endsWith("1:1"), `expected 1:1 aspect, got ${tiny.detail}`);
assert.ok(tiny.detail.includes("0.16 px"), `expected clean area, got ${tiny.detail}`);
assert.equal(SP.parseDimension("0.1x0.05").detail.endsWith("2:1"), true);
const full = SP.parseDimension("1920x1080");
assert.ok(full.detail.includes("16:9") && full.detail.includes("2.07 MP"), full.detail);

// ── SearchCore: optional usage map never throws ──
const apps = [
    { id: "books", name: "Bücher", genericName: "Bibliothek", comment: "Romane und Sachbücher", keywords: ["Lesen"] },
    { id: "large", name: "Größe Dateien", genericName: "", comment: "", keywords: [] },
    { id: "code", name: "Visual-Studio-Code", genericName: "Editor", comment: "", keywords: [] },
    { id: "book2", name: "Bücherverwaltung", genericName: "", comment: "", keywords: [] }
];
const index = SC.buildAppIndex(apps);
assert.deepEqual(SC.searchApps(index, "bücher").map((e) => e.id), ["books", "book2"]);
assert.deepEqual(SC.searchApps(index, "buecher", {}).map((e) => e.id), ["books", "book2"], "ae transliteration finds umlaut");
assert.deepEqual(SC.searchApps(index, "BUEcher", {}).map((e) => e.id), ["books", "book2"]);
assert.deepEqual(SC.searchApps(index, "groesse", {}).map((e) => e.id), ["large"], "ss matches ß");
assert.deepEqual(SC.searchApps(index, "visual studio", {}).map((e) => e.id), ["code"], "space matches hyphen");
assert.deepEqual(SC.searchApps(index, "visual-studio", {}).map((e) => e.id), ["code"], "hyphen matches hyphen");
assert.deepEqual(SC.searchApps(index, "bibliothek", {}).map((e) => e.id), ["books"], "generic name folded");
assert.deepEqual(SC.searchApps(index, "sachbuecher", {}).map((e) => e.id), ["books"], "comment folded");
assert.deepEqual(SC.searchApps(index, "lesen", {}).map((e) => e.id), ["books"], "keywords folded");
assert.deepEqual(SC.searchApps(index, "buecher").map((e) => e.id), ["books", "book2"], "missing usage map is optional");
assert.deepEqual(SC.searchApps(index, "", undefined), []);

console.log("test_item1339_spotlight_calc_ranking: ok");
