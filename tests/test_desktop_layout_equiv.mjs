// MAC-055: Desktop.qml computeLayout()/nearestFreePlace() must give exactly the same layout as the old
// O(items x cells x (widgets + occupied)) version. The reference below is the pre-MAC-055 code, verbatim.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import os from "node:os";
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";

const qml = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
const desktopWidgetsSrc = readFileSync(new URL("../MacShell/DesktopWidgets.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*$/m, "");
const DesktopWidgets = (() => {
    const c = vm.createContext({});
    vm.runInContext(desktopWidgetsSrc, c);
    return c;
})();

function extract(src, name) {
    const start = src.indexOf(`    function ${name}(`);
    assert.ok(start >= 0, `function ${name} not found`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

const shared = ["positionKey", "rectanglesOverlap", "widgetRects", "dockRect"];
const newSrc = [...shared, "gridCells", "isCellFree", "layoutGrid", "nearestFreeCell", "computeLayout", "nearestFreePlace"].map((n) => extract(qml, n)).join("\n");
const refSrc = shared.map((n) => extract(qml, n)).join("\n") + `
    function gridCells(screenW, screenH) {
        var cols = Math.max(0, Math.floor((screenW - 2 * gridSide) / cellW));
        var rows = Math.max(0, Math.floor((screenH - gridTop - gridBottom) / cellH));
        var left = screenW - gridSide - cols * cellW, cells = [];
        for (var col = cols - 1; col >= 0; col--)
            for (var row = 0; row < rows; row++)
                cells.push({ x: left + col * cellW, y: gridTop + row * cellH });
        return cells;
    }
    function referenceGrid(screenName, screenW, screenH) {
        var cells = gridCells(screenW, screenH), wr = widgetRects(screenName), dr = dockRect(screenName, screenW, screenH);
        var blocked = [];
        for (var j = 0; j < cells.length; j++) {
            var c = cells[j], hit = false;
            for (var i = 0; i < wr.length; i++)
                if (rectanglesOverlap(c.x, c.y, cellW, cellH, wr[i], 8)) { hit = true; break; }
            if (!hit && dr && rectanglesOverlap(c.x, c.y, cellW, cellH, dr, 4)) hit = true;
            blocked.push(hit);
        }
        return { cells: cells, blocked: blocked };
    }
    function computeLayout(screenName, screenW, screenH) {
        var g = referenceGrid(screenName, screenW, screenH), cells = g.cells, occupied = g.blocked.slice(), result = ({});
        var legacyAllowed = Quickshell.screens.length > 0 && screenName === Quickshell.screens[0].name;
        for (var i = 0; i < items.length; i++) {
            var name = items[i].name, wanted = places[positionKey(screenName, name)];
            if (!wanted && legacyAllowed) wanted = places[name];
            var best = null, bestJ = -1, bestDistance = Infinity;
            for (var j = 0; j < cells.length; j++) {
                if (occupied[j]) continue;
                var c = cells[j];
                if (!wanted) { best = c; bestJ = j; break; }
                var wantedX = Number(wanted.x) < 0 ? screenW + Number(wanted.x) : Number(wanted.x);
                var dx = c.x - wantedX, dy = c.y - Number(wanted.y), dist = dx * dx + dy * dy;
                if (dist < bestDistance) { bestDistance = dist; best = c; bestJ = j; if (dist === 0) break; }
            }
            result[name] = best;
            if (bestJ >= 0) occupied[bestJ] = true;
        }
        return result;
    }
    function nearestFreePlace(name, screenName, x, y, screenW, screenH, layout) {
        var g = referenceGrid(screenName, screenW, screenH), cells = g.cells, occupied = g.blocked.slice();
        var index = ({});
        for (var j = 0; j < cells.length; j++) index[cells[j].x + "," + cells[j].y] = j;
        for (var key in layout) {
            var p = layout[key];
            if (key === name || !p) continue;
            var j = index[p.x + "," + p.y];
            if (j === undefined) {
                for (var i = 0; i < cells.length; i++)
                    if (rectanglesOverlap(cells[i].x, cells[i].y, cellW, cellH, { x: p.x, y: p.y, width: cellW, height: cellH }, 0)) occupied[i] = true;
            } else occupied[j] = true;
        }
        var best = null, bestDistance = Infinity;
        for (var i = 0; i < cells.length; i++) {
            if (occupied[i]) continue;
            var c = cells[i];
            var dx = c.x - x, dy = c.y - y, dist = dx * dx + dy * dy;
            if (dist < bestDistance) { bestDistance = dist; best = c; }
        }
        return best;
    }`;

// deterministic PRNG so a failure is reproducible
// Scenario generation and the icon-drag sample points use separate streams, so a scenario does not depend on how many
// samples the previous ones drew: the scenarios can then be checked in parallel (one worker thread per slice).
const lcg = (init) => { let seed = init; return () => ((seed = (seed * 1103515245 + 12345) >>> 0) / 4294967296); };
let rnd = lcg(0x5eed);
const ri = (a, b) => a + Math.floor(rnd() * (b - a + 1));

const refScript = new vm.Script(refSrc), newScript = new vm.Script(newSrc);
function makeCtx(script) {
    const ctx = vm.createContext({ Math, Number, String, Infinity, DesktopWidgets, gridMemo: {} });
    script.runInContext(ctx);
    return ctx;
}

function scenario(full) {
    const iconSize = [48, 64, 80][ri(0, 2)];
    const widgets = [];
    for (let i = 0, n = full ? 4 : ri(0, 6); i < n; i++) widgets.push({ wx: ri(0, 2400), wy: ri(0, 1300), wsize: ["s", "m", "l"][ri(0, 2)], wscreen: ["", "DP-1", "HDMI-A-1"][ri(0, 2)] });
    const items = [];
    for (let i = 0, n = full ? 200 : ri(1, 200); i < n; i++) items.push({ name: `file${i}.txt` });
    const places = {};
    for (const it of items) {
        const r = rnd();
        if (r < 0.4) places[`DP-1::${it.name}`] = { x: ri(-2500, 2500), y: ri(0, 1400) };
        else if (r < 0.55) places[it.name] = { x: ri(0, 2500), y: ri(0, 1400) };   // legacy key (primary screen only)
        else if (r < 0.65) places[`HDMI-A-1::${it.name}`] = { x: String(ri(-1900, 1900)), y: String(ri(0, 1000)) };
    }
    const dock = rnd() < 0.2 ? null : {
        dockEnabled: rnd() < 0.9, monitor: ["", "DP-1", "HDMI-A-1"][ri(0, 2)], dockPosition: ["bottom", "left", "right"][ri(0, 2)],
        bgHeight: ri(60, 120), bgWidth: ri(300, 1600), totalW0: ri(0, 900),
    };
    return {
        cellW: Math.max(96, iconSize + 32), cellH: iconSize + 56, gridTop: 42, gridBottom: 24, gridSide: 16,
        items, places, dock,
        hub: { widgets: { model: { count: widgets.length, get: (i) => widgets[i] }, dims: (s) => (s === "s" ? [170, 170] : s === "m" ? [360, 170] : [360, 380]) } },
        Quickshell: { screens: [{ name: "DP-1" }, { name: "HDMI-A-1" }] },
    };
}

const screens = [["DP-1", 2560, 1440], ["DP-1", 1920, 1080], ["HDMI-A-1", 1920, 1080], ["HDMI-A-1", 1706.6666666666667, 960.5], ["DP-1", 1366.4, 768]];
function checkScenarios(ids) {
    let compared = 0, tRef = 0, tNew = 0;
    rnd = lcg(0x5eed);
    const ref = makeCtx(refScript), neu = makeCtx(newScript);
    for (let s = 0; s < 20; s++) {
        const env = scenario(s < 2);   // the first two: full desktop (200 items, 4 widgets)
        if (!ids.includes(s)) continue;
        Object.assign(ref, env, { gridMemo: {} });
        Object.assign(neu, env, { gridMemo: {} });
        const drag = lcg(0xd1a9 + s);
        const rd = (a, b) => a + Math.floor(drag() * (b - a + 1));
        for (const [name, w, h] of screens) {
            let t = performance.now();
            const a = ref.computeLayout(name, w, h);
            tRef += performance.now() - t; t = performance.now();
            const b = neu.computeLayout(name, w, h);
            const b2 = neu.computeLayout(name, w, h);   // second pass hits the gridCells memo
            tNew += performance.now() - t;
            // JSON keeps key order and compares exact numbers; objects from two vm contexts have different prototypes
            assert.equal(JSON.stringify(b), JSON.stringify(a), `layout differs (scenario ${s}, ${name} ${w}x${h})`);
            assert.equal(JSON.stringify(b2), JSON.stringify(a));
            // icon drag: nearest free cell around random points, with the item itself removed from the layout
            for (let k = 0; k < 5; k++) {
                const keys = Object.keys(a), n = keys[rd(0, keys.length - 1)], x = rd(-200, w + 200), y = rd(-200, h + 200);
                assert.equal(JSON.stringify(neu.nearestFreePlace(n, name, x, y, w, h, b)), JSON.stringify(ref.nearestFreePlace(n, name, x, y, w, h, a)));
            }
            compared++;
        }
    }
    return { compared, tRef, tNew };
}

if (!isMainThread) {
    parentPort.postMessage(checkScenarios(workerData.ids));
} else {
    const nWorkers = Math.max(1, Math.min(4, os.availableParallelism()));
    const slices = Array.from({ length: nWorkers }, () => []);
    for (let s = 0; s < 20; s++) slices[s % nWorkers].push(s);   // heaviest (full) scenarios are 0 and 1: separate workers
    const results = await Promise.all(slices.filter((ids) => ids.length).map((ids) => new Promise((resolve, reject) => {
        const w = new Worker(new URL(import.meta.url), { workerData: { ids } });
        w.once("message", resolve);
        w.once("error", reject);
        w.once("exit", (code) => { if (code !== 0) reject(new Error(`worker exited with ${code}`)); });
    })));
    const compared = results.reduce((n, r) => n + r.compared, 0);
    const tRef = results.reduce((n, r) => n + r.tRef, 0), tNew = results.reduce((n, r) => n + r.tNew, 0);
    assert.equal(compared, 100);
    console.log(`ok (${compared} layouts identical; computeLayout ref ${tRef.toFixed(0)} ms vs new ${(tNew / 2).toFixed(0)} ms per pass, summed over workers)`);
}
