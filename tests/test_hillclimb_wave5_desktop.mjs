// Item 546 (wave 5) Desktop.qml regressions, run on the functions as they are in the file:
//   PERF-011  computeLayout / nearestFreePlace / placeNear give exactly the pre-wave-5 answers (verbatim reference below),
//             and the 200-icon benchmark prints before/after medians
//   BUG-027   the Stacks menu rows translate text and value separately (no joined string reaches I18n.tr)
//   BUG-035   date stacks regroup when a file crosses its 24 h line (no frozen Date.now() in the binding)
//   BUG-036   the trash fallback's Path= is percent-encoded per segment and decodes back to the original path
//   BUG-037   rename never overwrites an existing name and never moves into a same-named folder
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync, chmodSync, existsSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";

const qml = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
const ctxQml = readFileSync(new URL("../MacShell/DesktopContextOverlay.qml", import.meta.url), "utf8");
const DesktopWidgets = (() => {
    const c = vm.createContext({});
    vm.runInContext(readFileSync(new URL("../MacShell/DesktopWidgets.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*$/m, ""), c);
    return c;
})();

function extract(src, name, indent = "    ") {
    const start = src.indexOf(`${indent}function ${name}(`);
    assert.ok(start >= 0, `function ${name} not found`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
const fns = (names) => names.map((n) => extract(qml, n)).join("\n");

// ── PERF-011: golden equivalence against the pre-wave-5 code (main 8ebc3bc), verbatim ──
const shared = ["positionKey", "rectanglesOverlap", "widgetRects", "dockRect", "barBottom", "blockers", "gridCells", "isCellFree"];
const newSrc = fns([...shared, "placeNear", "layoutGrid", "nearestFreeCell", "computeLayout", "nearestFreePlace"]);
const refSrc = fns(shared) + `
    function placeNear(w, h, px, py, screenName, screenW, screenH) {
        var bl = blockers(screenName, screenW, screenH);
        var x0 = 8, x1 = Math.max(8, screenW - w - 8), y0 = barBottom() + 8, y1 = Math.max(y0, screenH - 8 - h);
        function overlapArea(x, y) {
            var a = 0;
            for (var i = 0; i < bl.length; i++) {
                var ox = Math.min(x + w, bl[i].x + bl[i].width) - Math.max(x, bl[i].x);
                var oy = Math.min(y + h, bl[i].y + bl[i].height) - Math.max(y, bl[i].y);
                if (ox > 0 && oy > 0) a += ox * oy;
            }
            return a;
        }
        function score(x, y) { return overlapArea(x, y) * 1000 + (x - px) * (x - px) + (y - py) * (y - py); }
        var bx = Math.max(x0, Math.min(x1, px)), by = Math.max(y0, Math.min(y1, py)), best = score(bx, by);
        if (overlapArea(bx, by) > 0 || bx !== px || by !== py) {
            var xs = [], ys = [], oxs = [], oys = [];
            for (var gx = x0; gx <= x1 && xs.length < 100000; gx += 24) xs.push(gx);
            for (var gy = y0; gy <= y1 && ys.length < 100000; gy += 24) ys.push(gy);
            for (var bi = 0; bi < bl.length; bi++) {
                var bxv = [], byv = [], br = bl[bi];
                for (var xi = 0; xi < xs.length; xi++) bxv.push(Math.min(xs[xi] + w, br.x + br.width) - Math.max(xs[xi], br.x));
                for (var yi = 0; yi < ys.length; yi++) byv.push(Math.min(ys[yi] + h, br.y + br.height) - Math.max(ys[yi], br.y));
                oxs.push(bxv); oys.push(byv);
            }
            for (var xi = 0; xi < xs.length; xi++) {
                for (var yi = 0; yi < ys.length; yi++) {
                    var a = 0;
                    for (var bi = 0; bi < bl.length; bi++) {
                        var ox = oxs[bi][xi], oy = oys[bi][yi];
                        if (ox > 0 && oy > 0) a += ox * oy;
                    }
                    var x = xs[xi], y = ys[yi];
                    var sc = a * 1000 + (x - px) * (x - px) + (y - py) * (y - py);
                    if (sc < best) { best = sc; bx = x; by = y; }
                }
            }
        }
        return { x: bx, y: by, score: best };
    }
    function referenceBlocked(screenName, screenW, screenH) {
        var cells = gridCells(screenW, screenH), wr = widgetRects(screenName), dr = dockRect(screenName, screenW, screenH);
        var blocked = [];
        for (var j = 0; j < cells.length; j++) blocked.push(!isCellFree(cells[j], wr, dr, {}));
        return { cells: cells, blocked: blocked };
    }
    function computeLayout(screenName, screenW, screenH) {
        var g = referenceBlocked(screenName, screenW, screenH), cells = g.cells, occupied = g.blocked.slice(), result = ({});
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
        var g = referenceBlocked(screenName, screenW, screenH), cells = g.cells, occupied = g.blocked.slice();
        var taken = ({});
        for (var key in layout) {
            var p = layout[key];
            if (key !== name && p) taken[p.x + "," + p.y] = true;
        }
        for (var i = 0; i < cells.length; i++)
            if (taken[cells[i].x + "," + cells[i].y]) occupied[i] = true;
        var best = null, bestDistance = Infinity;
        for (var i = 0; i < cells.length; i++) {
            if (occupied[i]) continue;
            var c = cells[i];
            var dx = c.x - x, dy = c.y - y, dist = dx * dx + dy * dy;
            if (dist < bestDistance) { bestDistance = dist; best = c; }
        }
        return best;
    }`;

const benchRefSrc = fns(shared) + `
    function placeNear(w, h, px, py, screenName, screenW, screenH) {
        var bl = blockers(screenName, screenW, screenH);
        var x0 = 8, x1 = Math.max(8, screenW - w - 8), y0 = barBottom() + 8, y1 = Math.max(y0, screenH - 8 - h);
        function overlapArea(x, y) {
            var a = 0;
            for (var i = 0; i < bl.length; i++) {
                var ox = Math.min(x + w, bl[i].x + bl[i].width) - Math.max(x, bl[i].x);
                var oy = Math.min(y + h, bl[i].y + bl[i].height) - Math.max(y, bl[i].y);
                if (ox > 0 && oy > 0) a += ox * oy;
            }
            return a;
        }
        function score(x, y) { return overlapArea(x, y) * 1000 + (x - px) * (x - px) + (y - py) * (y - py); }
        var bx = Math.max(x0, Math.min(x1, px)), by = Math.max(y0, Math.min(y1, py)), best = score(bx, by);
        if (overlapArea(bx, by) > 0 || bx !== px || by !== py) {
            for (var x = x0; x <= x1; x += 24)
                for (var y = y0; y <= y1; y += 24) {
                    var sc = score(x, y);
                    if (sc < best) { best = sc; bx = x; by = y; }
                }
        }
        return { x: bx, y: by, score: best };
    }
    function computeLayout(screenName, screenW, screenH) {
        var cells = gridCells(screenW, screenH), result = ({}), taken = ({});
        var wr = widgetRects(screenName), dr = dockRect(screenName, screenW, screenH);
        var legacyAllowed = Quickshell.screens.length > 0 && screenName === Quickshell.screens[0].name;
        for (var i = 0; i < items.length; i++) {
            var name = items[i].name, wanted = places[positionKey(screenName, name)];
            if (!wanted && legacyAllowed) wanted = places[name];
            var best = null, bestDistance = Infinity;
            for (var j = 0; j < cells.length; j++) {
                var c = cells[j];
                if (!isCellFree(c, wr, dr, taken)) continue;
                if (!wanted) { best = c; break; }
                var wantedX = Number(wanted.x) < 0 ? screenW + Number(wanted.x) : Number(wanted.x);
                var dx = c.x - wantedX, dy = c.y - Number(wanted.y), dist = dx * dx + dy * dy;
                if (dist < bestDistance) { bestDistance = dist; best = c; if (dist === 0) break; }
            }
            result[name] = best;
            if (best) taken[best.x + "," + best.y] = true;
        }
        return result;
    }
    function nearestFreePlace(name, screenName, x, y, screenW, screenH, layout) {
        var cells = gridCells(screenW, screenH), taken = ({}), best = null, bestDistance = Infinity;
        var wr = widgetRects(screenName), dr = dockRect(screenName, screenW, screenH);
        for (var key in layout) {
            var p = layout[key];
            if (key !== name && p) taken[p.x + "," + p.y] = true;
        }
        for (var i = 0; i < cells.length; i++) {
            var c = cells[i];
            if (!isCellFree(c, wr, dr, taken)) continue;
            var dx = c.x - x, dy = c.y - y, dist = dx * dx + dy * dy;
            if (dist < bestDistance) { bestDistance = dist; best = c; }
        }
        return best;
    }`;

let seed = 0x546;
const rnd = () => ((seed = (seed * 1103515245 + 12345) >>> 0) / 4294967296);
const ri = (a, b) => a + Math.floor(rnd() * (b - a + 1));
const pick = (xs) => xs[ri(0, xs.length - 1)];
const refScript = new vm.Script(refSrc), newScript = new vm.Script(newSrc);
const ctxOf = (src, env) => { const c = vm.createContext({ Math, Number, String, Infinity, DesktopWidgets, ...env, gridMemo: {} }); vm.runInContext(src, c); return c; };
const mkCtx = (script) => { const c = vm.createContext({ Math, Number, String, Infinity, DesktopWidgets, gridMemo: {} }); script.runInContext(c); return c; };

// odd saved positions the old scan handled in its own way: garbage, infinities, overflow, fractions, exact ties
const oddX = ["abc", Infinity, -Infinity, 1e200, -1e200, 0.5, -0.25, NaN, undefined, "12.75"];
function scenario(full) {
    const iconSize = pick([48, 64, 80]);
    const cellW = Math.max(96, iconSize + 32), cellH = iconSize + 56;
    const widgets = [];
    for (let i = 0, n = full ? 4 : ri(0, 6); i < n; i++) widgets.push({ wx: ri(-100, 2500), wy: ri(-50, 1400), wsize: pick(["s", "m", "l"]), wscreen: pick(["", "DP-1", "HDMI-A-1"]) });
    const items = [];
    for (let i = 0, n = full ? 200 : ri(1, 220); i < n; i++) items.push({ name: rnd() < 0.03 ? "dup.txt" : `file${i}.txt` });
    const places = {};
    for (const it of items) {
        const r = rnd();
        if (r < 0.35) places[`DP-1::${it.name}`] = { x: ri(-2500, 2500), y: ri(0, 1400) };
        else if (r < 0.45) places[it.name] = { x: ri(0, 2500), y: ri(0, 1400) };
        else if (r < 0.55) places[`HDMI-A-1::${it.name}`] = { x: String(ri(-1900, 1900)), y: String(ri(0, 1000)) };
        // exactly between two cells / on a cell: ties and dist 0
        else if (r < 0.65) places[`DP-1::${it.name}`] = { x: 16 + cellW * ri(0, 25) + (rnd() < 0.5 ? cellW / 2 : 0), y: 42 + cellH * ri(0, 12) + (rnd() < 0.5 ? cellH / 2 : 0) };
        else if (r < 0.7) places[`DP-1::${it.name}`] = { x: pick(oddX), y: pick([ri(0, 900), NaN, Infinity, 1e200, "7"]) };
    }
    const dock = rnd() < 0.2 ? null : {
        dockEnabled: rnd() < 0.9, monitor: pick(["", "DP-1", "HDMI-A-1"]), dockPosition: pick(["bottom", "left", "right"]),
        bgHeight: ri(60, 120), bgWidth: ri(300, 1600), totalW0: ri(0, 900),
    };
    return {
        cellW, cellH, gridTop: 42, gridBottom: 24, gridSide: 16, items, places, dock,
        bar: rnd() < 0.15 ? null : { barEnabled: rnd() < 0.9, barH: pick([28, 30.5, 31.333333333333332, 24.1, 36]) },
        hub: { widgets: { model: { count: widgets.length, get: (i) => widgets[i] }, dims: (s) => (s === "s" ? [170, 170] : s === "m" ? [360, 170] : [360, 380]) } },
        Quickshell: { screens: [{ name: "DP-1" }, { name: "HDMI-A-1" }] },
    };
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const samePlace = (a, b) => Object.is(a.x, b.x) && Object.is(a.y, b.y) && Object.is(a.score, b.score);
const screens = [["DP-1", 2560, 1440], ["DP-1", 1920, 1080], ["HDMI-A-1", 1920, 1080], ["HDMI-A-1", 1706.6666666666667, 960.5], ["DP-1", 1366.4, 768], ["DP-1", 300, 200], ["DP-1", 90, 60]];
let layouts = 0, drags = 0, menus = 0;
const refCtx = mkCtx(refScript), neuCtx = mkCtx(newScript);
for (let s = 0; s < 40; s++) {
    const env = scenario(s < 3);
    Object.assign(refCtx, env, { gridMemo: {} });
    Object.assign(neuCtx, env, { gridMemo: {} });
    const ref = refCtx, neu = neuCtx;
    for (const [name, w, h] of screens) {
        const a = ref.computeLayout(name, w, h), b = neu.computeLayout(name, w, h);
        assert.ok(same(a, b), `layout differs (scenario ${s}, ${name} ${w}x${h})`);
        const keys = Object.keys(a);
        for (let k = 0; k < 8; k++) {
            const n = pick(keys), x = k < 6 ? ri(-200, w + 200) : pick([NaN, Infinity, 0.5, "40"]), y = k < 6 ? ri(-200, h + 200) : pick([NaN, -Infinity, 3.25, "42"]);
            assert.ok(same(neu.nearestFreePlace(n, name, x, y, w, h, b), ref.nearestFreePlace(n, name, x, y, w, h, a)), `drag target differs (scenario ${s}, ${name}, ${x},${y})`);
            drags++;
        }
        for (let k = 0; k < 12; k++) {
            const mw = pick([260, 199.5, 520, 3000]), mh = pick([400, 333.3, 120, 2000]);
            const px = k < 9 ? ri(-300, w + 300) + pick([0, 0.5, 0.125]) : pick([NaN, Infinity, -Infinity]);
            const py = k < 9 ? ri(-300, h + 300) + pick([0, 0.75]) : pick([NaN, 100, Infinity]);
            const p = neu.placeNear(mw, mh, px, py, name, w, h), q = ref.placeNear(mw, mh, px, py, name, w, h);
            assert.ok(samePlace(p, q), `placeNear differs (scenario ${s}, ${name} ${w}x${h}, box ${mw}x${mh} at ${px},${py}): ${JSON.stringify(p)} vs ${JSON.stringify(q)}`);
            menus++;
        }
        layouts++;
    }
}

// ── PERF-011 benchmark: a full Desktop (200 icons, 4 widgets, Dock) on 2560x1440, median of 5 samples ──
function median(xs) { const s = [...xs].sort((p, q) => p - q); return s[Math.floor(s.length / 2)]; }
function bench(fn, reps, sampleCount = 5) {
    for (let i = 0; i < reps; i++) fn();   // warm the JIT
    const samples = [];
    for (let k = 0; k < sampleCount; k++) {
        const t = performance.now();
        for (let i = 0; i < reps; i++) fn();
        samples.push((performance.now() - t) / reps);
    }
    return median(samples);
}
const benchEnv = (() => {
    seed = 0xbe9c;
    const env = scenario(true);
    env.dock = { dockEnabled: true, monitor: "", dockPosition: "bottom", bgHeight: 88, bgWidth: 900, totalW0: 600 };
    env.bar = { barEnabled: true, barH: 30 };
    for (const it of env.items) env.places[`DP-1::${it.name}`] = { x: ri(0, 2500), y: ri(0, 1400) };   // every icon placed
    return env;
})();
const benchRef = ctxOf(benchRefSrc, benchEnv), benchNew = ctxOf(newSrc, benchEnv);
assert.ok(same(benchRef.computeLayout("DP-1", 2560, 1440), benchNew.computeLayout("DP-1", 2560, 1440)));
const layoutRef = bench(() => benchRef.computeLayout("DP-1", 2560, 1440), 1, 5), layoutNew = bench(() => benchNew.computeLayout("DP-1", 2560, 1440), 50, 5);
const clicks = Array.from({ length: 16 }, () => [ri(0, 2560), ri(0, 1440)]);
// one right-click = the four placeNear() calls of positionAt()
const rightClick = (c) => () => { for (const [x, y] of clicks) for (const [dx, dy] of [[0, 0], [-260, 0], [-260, -400], [0, -400]]) c.placeNear(260, 400, x + dx, y + dy, "DP-1", 2560, 1440); };
const menuRef = bench(rightClick(benchRef), 1, 5) / clicks.length, menuNew = bench(rightClick(benchNew), 20, 5) / clicks.length;
const lx = layoutRef / layoutNew, mx = menuRef / menuNew;
console.log(`PERF-011 200 icons: computeLayout median ${layoutRef.toFixed(3)} ms -> ${layoutNew.toFixed(4)} ms (${lx.toFixed(1)}x); `
    + `right-click placement median ${menuRef.toFixed(3)} ms -> ${menuNew.toFixed(4)} ms (${mx.toFixed(1)}x)`);
assert.ok(layoutNew < 50 && menuNew < 50, `PERF-011 stalled: layout ${layoutNew.toFixed(2)} ms, placement ${menuNew.toFixed(2)} ms`);
if (STRICT_TIMING) {
    assert.ok(lx >= 5 && mx >= 5, `PERF-011 speed-up collapsed: layout ${lx.toFixed(1)}x, placement ${mx.toFixed(1)}x`);
}

// ── BUG-027: menu rows are translated as text + value, never as one joined string ──
{
    const build = extract(qml, "buildModel", "                    ");
    assert.doesNotMatch(build, /\bt:\s*[^,}]*\+\s*"/, "a menu row's text is still built by string concatenation");
    const row = (re) => { const m = build.match(re); assert.ok(m, `menu row ${re} not found`); return m[0]; };
    const useRow = row(/\{ t: "Use Stacks"[^}]*\}/), groupRow = row(/\{ t: "Group Stacks By: %1"[^}]*\}/);
    const textExpr = ctxQml.match(/text: (\(mrow\.modelData\.checked[\s\S]*?I18n\.tr\(mrow\.modelData\.t\)\))\n/);
    assert.ok(textExpr, "menu row Text binding not found");
    const de = { "Use Stacks": "Stapel verwenden", "Group Stacks By: %1": "Stapel gruppieren nach: %1", Date: "Datum", Kind: "Art" };
    const c = vm.createContext({ I18n: { tr: (t) => (de[t] !== undefined ? de[t] : t) } });
    vm.runInContext(`String.prototype.arg = function (v) { return this.replace("%1", v); };
        function render(a) { var rows = [${useRow}, ${groupRow}]; return rows.map(function (r) { var mrow = { modelData: r }; return ${textExpr[1]}; }); }`, c);
    assert.deepEqual([...c.render({ useStacks: true, stackGroupBy: "date" })], ["\u2713 Stapel verwenden", "Stapel gruppieren nach: Datum"]);
    assert.deepEqual([...c.render({ useStacks: false, stackGroupBy: "kind" })], ["Stapel verwenden", "Stapel gruppieren nach: Art"]);
}

// ── BUG-035: the date stacks move on when a file crosses its 24 h line ──
{
    const itemsLine = qml.match(/readonly property var items: (.*)/)[1];
    assert.doesNotMatch(itemsLine, /Date\.now\(\)/, "items binding still freezes Date.now()");
    let now = Date.UTC(2026, 11, 19, 12), timer = { interval: 0, running: false };
    const c = vm.createContext({
        Math, Number, Infinity, Date: { now: () => now },
        stackClock: { set interval(v) { timer.interval = v; }, restart() { timer.running = true; }, stop() { timer.running = false; } },
        rawItems: [{ name: "a.txt", mtime: (now - 23 * 3600000) / 1000 }, { name: "b.txt", mtime: (now - 2 * 86400000) / 1000 }, { name: "c.txt", mtime: (now - 30 * 86400000) / 1000 }],
        useStacks: true, stackGroupBy: "date", stackNow: 0, stackNextChange: 0,
    });
    vm.runInContext(extract(qml, "stackTick"), c);
    const cats = () => c.rawItems.map((it) => DesktopWidgets.stackCategoryFor(it, "date", c.stackNow));
    c.stackTick();
    assert.equal(c.stackNow, now);
    assert.deepEqual(cats(), ["Today", "This Week", "Earlier"]);
    assert.ok(timer.running && timer.interval === 3600000, `next tick not scheduled at a.txt's 24 h line: ${JSON.stringify(timer)}`);
    now += 30 * 60000; c.stackTick();   // a tick before any line: nothing regroups (no rebuild)
    assert.equal(c.stackNow, now - 30 * 60000);
    now += 30 * 60000; c.stackTick();   // a.txt is 24 h old now
    assert.equal(c.stackNow, now);
    assert.deepEqual(cats(), ["This Week", "This Week", "Earlier"]);
    assert.equal(timer.interval, 3600000, "capped at an hour");
    c.stackGroupBy = "kind"; c.stackTick();
    assert.ok(!timer.running && c.stackNextChange === 0, "the clock keeps ticking without date stacks");
}

const td = mkdtempSync(join(tmpdir(), "macshell-wave5-"));
try {
    // ── BUG-036: Path= in the trash fallback ──
    {
        const home = join(td, "home"), bin = join(td, "bin"), desk = join(home, "Desktop");
        mkdirSync(desk, { recursive: true }); mkdirSync(bin);
        writeFileSync(join(bin, "gio"), "#!/bin/sh\nexit 1\n"); chmodSync(join(bin, "gio"), 0o755);   // no gvfs: the manual fallback runs
        const names = ["50% off #1.txt", "new\nline.txt", "\u00fcber space.txt", "plain.txt", "a?b&c=d.txt"];
        const paths = names.map((n) => { writeFileSync(join(desk, n), n); return join(desk, n); });
        let argv = null;
        const c = vm.createContext({
            Quickshell: { execDetached: (a) => { argv = a; } }, trashHidden: {}, trashHiddenClear: { restart() {} }, clearSelection() {}, rescan: { restart() {} },
            encodeURIComponent, String,
        });
        vm.runInContext(fns(["trashInfoPath", "trashMany"]), c);
        c.trashMany(paths);
        const r = spawnSync(argv[0], argv.slice(1), { env: { HOME: home, PATH: `${bin}:${process.env.PATH}` }, encoding: "utf8" });
        assert.equal(r.status, 0, r.stderr);
        const info = join(home, ".local/share/Trash/info");
        const restored = readdirSync(info).map((f) => {
            const m = readFileSync(join(info, f), "utf8").match(/^Path=(.*)$/m);
            assert.ok(m, `no Path= in ${f}`);
            assert.match(m[1], /^(?:[A-Za-z0-9\-._~!*'()\/]|%[0-9A-F]{2})+$/, `Path= is not URI-escaped: ${JSON.stringify(m[1])}`);
            return decodeURIComponent(m[1]);
        });
        assert.deepEqual(restored.sort(), [...paths].sort(), "a Path= does not decode back to the trashed file");
        for (const p of paths) assert.ok(!existsSync(p), `${p} was not moved to the trash`);
    }

    // ── BUG-037: rename is one no-clobber mv ──
    {
        const dir = join(td, "ren");
        mkdirSync(dir);
        let argv = null;
        // the shipped shell script (it also proves that the source really moved)
        const scriptSrc = ctxQml.slice(ctxQml.indexOf("readonly property string script:") + "readonly property string script:".length,
                                       ctxQml.indexOf("function start(src, dst)"));
        const script = vm.runInNewContext(scriptSrc.split("\n").filter(l => l.trim() && !l.trim().startsWith("//"))
            .join("").replace(/;\s*$/, ""));
        const c = vm.createContext({ renameProc: { start: (src, dst) => { argv = ["sh", "-c", script, "sh", src, dst]; } },
                                     ov: { app: { dir, rescanSoon() {} } } });
        vm.runInContext(`var item = null, open = true, nameIn = { text: "" };` + extract(ctxQml, "isValidFileName", "            ") + extract(ctxQml, "commit", "            "), c);
        const rename = (from, to) => {
            argv = null; c.item = { name: from, path: join(dir, from) }; c.nameIn.text = to; c.commit();
            assert.ok(argv, "rename ran nothing");
            spawnSync(argv[0], argv.slice(1));
        };
        writeFileSync(join(dir, "a.txt"), "A"); writeFileSync(join(dir, "b.txt"), "B"); mkdirSync(join(dir, "folder"));
        rename("a.txt", "b.txt");
        assert.equal(readFileSync(join(dir, "b.txt"), "utf8"), "B", "rename overwrote an existing file");
        assert.equal(readFileSync(join(dir, "a.txt"), "utf8"), "A");
        rename("a.txt", "folder");
        assert.ok(existsSync(join(dir, "a.txt")) && statSync(join(dir, "folder")).isDirectory() && !existsSync(join(dir, "folder", "a.txt")), "rename moved the file into a same-named folder");
        rename("a.txt", "c.txt");
        assert.ok(!existsSync(join(dir, "a.txt")) && readFileSync(join(dir, "c.txt"), "utf8") === "A", "a free name was not renamed");
        assert.match(argv[2], /mv -n -T -- "\$1" "\$2"/, `rename is not a single no-clobber mv: ${JSON.stringify(argv)}`);
        assert.match(argv[2], /if \[ -e "\$1" \] \|\| \[ -L "\$1" \]; then exit 4/, "a refused rename has to be reported");
    }
} finally {
    rmSync(td, { recursive: true, force: true });
}

console.log(`ok (${layouts} layouts, ${drags} drag targets, ${menus} menu placements identical to the old scan)`);
