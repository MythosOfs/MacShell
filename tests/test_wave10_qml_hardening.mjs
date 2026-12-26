// Wave 10: edge-case hardening in untouched QML modules.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => readFileSync(join(root, rel), "utf8");

function extractFunction(src, name) {
    const start = src.indexOf("function " + name + "(");
    assert.ok(start >= 0, name + " exists");
    let depth = 0;
    for (let i = src.indexOf("{", start); i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(start, i + 1);
    }
    assert.fail(name + " has no end");
}

const failures = [];
function check(name, fn) {
    try {
        fn();
    } catch (err) {
        failures.push(`${name}: ${err.message}`);
    }
}

// SystemMonitorWidget: swapping the shared stats object while visible must move the demand
// registration to the new object instead of leaving it on the old one.
check("SystemMonitorWidget stats swap", () => {
    const src = read("MacShell/SystemMonitorWidget.qml");
    const oldStats = { sysmonDemand: 0 };
    const newStats = { sysmonDemand: 0 };
    const state = { stats: oldStats, readerOn: true, _demandRegistered: false, _demandStats: null };
    const ctx = vm.createContext(state);
    vm.runInContext(extractFunction(src, "_syncReaderDemand"), ctx);
    ctx._syncReaderDemand();
    assert.equal(oldStats.sysmonDemand, 1, "initial demand");
    ctx.stats = newStats;
    ctx._syncReaderDemand();
    assert.equal(oldStats.sysmonDemand, 0, "old stats released");
    assert.equal(newStats.sysmonDemand, 1, "new stats acquired");
    ctx.readerOn = false;
    ctx._syncReaderDemand();
    assert.equal(newStats.sysmonDemand, 0, "hidden releases demand");
    ctx.readerOn = true;
    ctx._syncReaderDemand();
    ctx.stats = null;
    ctx._syncReaderDemand();
    assert.equal(newStats.sysmonDemand, 0, "stats removed while visible releases demand");
});

// GlassSlider: snapping a value to stepSize must never leave the slider's [from, to] range.
check("GlassSlider step clamp", () => {
    const src = read("MacShell/GlassSlider.qml");
    const emitted = [];
    const s = { from: 1, to: 10, stepSize: 4, decimals: 3, trackX: 14, trackW: 100, moved: v => emitted.push(v) };
    const ctx = vm.createContext({ s, Math, isFinite });
    vm.runInContext(extractFunction(src, "setFrom"), ctx);
    ctx.setFrom(14);
    ctx.setFrom(114);
    assert.ok(emitted.every(v => Number.isFinite(v) && v >= 1 && v <= 10), "emitted out of range: " + JSON.stringify(emitted));
    assert.equal(emitted[1], 10, "right edge stays at to");
});

// GlassSegmented: an empty model has no selected option, so no marker may be shown and idxAt
// must not fabricate index 0.
check("GlassSegmented empty model", () => {
    const src = read("shared/GlassSegmented.qml");
    const state = {
        count: 0, current: 0, inset: 2, pL: 0, pR: 0, tgtIdx: -1,
        segX: () => 2, segW: () => 0,
        g: { count: 0, segX: () => 2, segW: () => 0 },
        hold: false, holdT: { restart() {} }, want: -2, picked: () => assert.fail("empty model must not emit picked")
    };
    const ctx = vm.createContext(state);
    for (const fn of ["snap", "idxAt", "commit"]) vm.runInContext(extractFunction(src, fn), ctx);
    ctx.snap();
    assert.equal(ctx.tgtIdx, -1, "empty model hides marker");
    assert.equal(ctx.idxAt(50), -1, "empty model has no index");
    ctx.commit(-1);
    assert.equal(ctx.tgtIdx, -1, "empty commit leaves state untouched");
});

// WeatherPopover: a cached hourly entry without a usable temperature must not render "NaN°".
check("WeatherPopover missing temperature", () => {
    const src = read("MacShell/WeatherPopover.qml");
    const line = src.split("\n").find(l => l.includes("text:") && l.includes("modelData.t"));
    assert.ok(line, "hourly temperature binding exists");
    const expr = line.slice(line.indexOf("text:") + 5).trim();
    const evalTemp = t => new Function("modelData", `return (${expr});`)({ t });
    for (const bad of [undefined, null, "", "n/a", NaN]) {
        const out = evalTemp(bad);
        assert.ok(!String(out).includes("NaN"), `bad temperature ${String(bad)} rendered as ${out}`);
        assert.equal(out, "\u2014", "missing temperature uses em dash");
    }
    assert.equal(evalTemp(58), "58\u00b0", "numeric temperature");
    assert.equal(evalTemp("58"), "58\u00b0", "numeric string temperature");
});

if (failures.length) {
    for (const f of failures) console.error("FAIL: " + f);
    assert.fail(`${failures.length} wave10 check(s) failed`);
}
console.log("test_wave10_qml_hardening: ok");
