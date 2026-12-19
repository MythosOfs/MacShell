// Regression tests for Item 552 R4-Wave 8: WindowMgmt rotation/normAddr/freshGeo generation,
// Stage Manager override cleanup, and MissionControl warm-reopen goneAddrs reset.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const wmJsSrc = read("MacShell/WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const batchSplitSrc = read("MacShell/shared/BatchSplit.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const wmQml = read("MacShell/WindowMgmt.qml");
const mcQml = read("MacShell/MissionControl.qml");

function loadJs(src) {
    const ctx = vm.createContext({ Math, Number, String, Array, Object, Date, JSON });
    vm.runInContext(src, ctx);
    return ctx;
}
const plain = (v) => JSON.parse(JSON.stringify(v));
const WM = loadJs(wmJsSrc);
const BatchSplit = loadJs(batchSplitSrc);

function extractFn(src, name) {
    const marker = `function ${name}(`;
    const sigStart = src.indexOf(marker);
    assert.ok(sigStart >= 0, `Could not find ${marker}`);
    const paramsStart = sigStart + marker.length;
    const paramsEnd = src.indexOf(")", paramsStart);
    const params = src.slice(paramsStart, paramsEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", paramsEnd);
    let depth = 0;
    for (let i = bodyStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return { params, body: src.slice(bodyStart + 1, i) };
    }
    throw new Error(`Unclosed function ${name}`);
}

function extractBlockAfter(src, anchor, openBrace = "{") {
    const idx = src.indexOf(anchor);
    assert.ok(idx >= 0, `Could not find anchor: ${anchor}`);
    const start = src.indexOf(openBrace, idx);
    assert.ok(start >= 0, `Could not find '${openBrace}' after: ${anchor}`);
    let depth = 0;
    for (let i = start; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(start + 1, i);
    }
    throw new Error(`Unclosed block after ${anchor}`);
}

function extractBlockContaining(src, anchor) {
    const idx = src.indexOf(anchor);
    assert.ok(idx >= 0, `Could not find anchor: ${anchor}`);
    const open = src.lastIndexOf("{", idx);
    assert.ok(open >= 0, `Could not find enclosing '{' before: ${anchor}`);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error(`Unclosed block containing ${anchor}`);
}

// ── 1. R4-BUG-052: usableArea swaps logical width/height for odd monitor transforms ──
{
    const rotated = WM.usableArea(
        { width: 1920, height: 1080, transform: 1, scale: 1, reserved: [0, 30, 0, 0] },
        {},
    );
    assert.equal(rotated.width, 1080, "90° rotation must make logical width the monitor height");
    assert.equal(rotated.height, 1920 - 30, "top reserved inset must be subtracted after rotation");
    assert.equal(rotated.monW, 1080);
    assert.equal(rotated.monH, 1920);
    assert.equal(rotated.y, 30);

    for (const transform of [0, 2, 4, 6]) {
        const a = WM.usableArea({ width: 1920, height: 1080, transform, scale: 1, reserved: [0, 30, 0, 0] }, {});
        assert.deepEqual(
            { width: a.width, height: a.height, monW: a.monW, monH: a.monH },
            { width: 1920, height: 1080 - 30, monW: 1920, monH: 1080 },
            `transform ${transform} must stay unrotated`,
        );
    }
    for (const transform of [1, 3, 5, 7]) {
        const a = WM.usableArea({ width: 1920, height: 1080, transform, scale: 1, reserved: [0, 30, 0, 0] }, {});
        assert.deepEqual(
            { width: a.width, height: a.height, monW: a.monW, monH: a.monH },
            { width: 1080, height: 1920 - 30, monW: 1080, monH: 1920 },
            `transform ${transform} must swap logical width/height`,
        );
    }
    const scaled = WM.usableArea(
        { width: 3840, height: 2160, transform: 5, scale: 2, reserved: [0, 30, 0, 0] },
        {},
    );
    assert.equal(scaled.width, 1080);
    assert.equal(scaled.height, 1920 - 30);
}

// ── 2. R4-BUG-056: normAddr only accepts normalized 0x hex addresses ──
{
    assert.equal(WM.normAddr("0xZZ"), "");
    assert.equal(WM.normAddr("0x1a2B"), "0x1a2b");
    assert.equal(WM.normAddr("0x00FF"), "0x00ff");
    assert.equal(WM.normAddr("1a2B"), "0x1a2b");
    for (const invalid of ["", null, undefined, "0x", "0x12g", "0x 12", "zz", "0x1a2b extra", "  ", "0x0x12"]) {
        assert.equal(WM.normAddr(invalid), "", `normAddr(${JSON.stringify(invalid)}) must be empty`);
    }
    assert.equal(WM.normAddr("  0xAbCd  "), "0xabcd");
}

// ── 3. R4-BUG-053: withFreshGeo generation counter defers callbacks queued during an in-flight refresh ──
{
    const procBody = extractBlockContaining(wmQml, "id: freshGeoProc");
    const onStreamBody = extractBlockAfter(procBody, "onStreamFinished:");
    const onRunBody = extractBlockAfter(procBody, "onRunningChanged:");
    const flushSpec = extractFn(wmQml, "flushFreshGeo");
    const withSpec = extractFn(wmQml, "withFreshGeo");

    const root = {
        pendingGeoCbs: [],
        freshGeoGen: 0,
        freshGeoAgain: false,
        freshGeoGot: false,
        liveMonitors: () => [{ name: "fallback" }],
        liveClients: () => [{ address: "0xfallback" }],
    };
    let running = false;
    const freshGeoProc = {
        get running() { return running; },
        set running(v) {
            if (running === v) return;
            running = v;
            onRun(v);
        },
    };
    const ctx = {
        root, freshGeoProc, BatchSplit, WM,
        Math, Array, Object, String, Number, JSON,
        get pendingGeoCbs() { return root.pendingGeoCbs; },
        set pendingGeoCbs(v) { root.pendingGeoCbs = v; },
        get freshGeoGen() { return root.freshGeoGen; },
        set freshGeoGen(v) { root.freshGeoGen = v; },
        get freshGeoAgain() { return root.freshGeoAgain; },
        set freshGeoAgain(v) { root.freshGeoAgain = v; },
        get freshGeoGot() { return root.freshGeoGot; },
        set freshGeoGot(v) { root.freshGeoGot = v; },
        get freshGeoProc() { return freshGeoProc; },
        liveMonitors: () => root.liveMonitors(),
        liveClients: () => root.liveClients(),
        flushFreshGeo: (...a) => root.flushFreshGeo(...a),
        withFreshGeo: (...a) => root.withFreshGeo(...a),
    };
    const bind = (spec) => (...args) => {
        const fn = new Function("ctx", ...spec.params, `with (ctx) { ${spec.body} }`);
        return fn(ctx, ...args);
    };
    root.flushFreshGeo = bind(flushSpec);
    root.withFreshGeo = bind(withSpec);
    const onRun = (r) => new Function("ctx", "running", `with (ctx) { ${onRunBody} }`)(ctx, r);
    const onStream = (text) => new Function("ctx", "text", `with (ctx) { ${onStreamBody} }`)(ctx, text);

    const oldClients = [{ address: "0xaa", title: "old" }];
    const newClients = [{ address: "0xaa", title: "old" }, { address: "0xbb", title: "new" }];
    const payload = (clients) => JSON.stringify([{ id: 1, name: "DP-1" }]) + "\n" + JSON.stringify(clients);
    const finishRun = (clients) => {
        // onStreamFinished gets the same payload via StdioCollector text()
        onStream(payload(clients));
        freshGeoProc.running = false;
    };

    const seen = [];
    root.withFreshGeo((ms, cs) => seen.push(["first", ms.length, cs.length, cs.map((c) => c.address).join(",")]));
    assert.equal(running, true, "first request starts the process");
    assert.equal(root.freshGeoGen, 1);

    // Second request arrives while the first read is still in flight: must NOT see the snapshot of gen 1.
    root.withFreshGeo((ms, cs) => seen.push(["second", ms.length, cs.length, cs.map((c) => c.address).join(",")]));
    assert.equal(root.freshGeoAgain, true, "callback queued during refresh schedules a follow-up refresh");
    assert.equal(root.pendingGeoCbs.length, 2);

    finishRun(oldClients);
    assert.deepEqual(seen.map((s) => s[0]), ["first"], "in-flight callback must be deferred to a newer snapshot");
    assert.equal(root.freshGeoGen, 2, "follow-up refresh advances the generation");
    assert.equal(running, true, "follow-up refresh starts automatically");
    assert.equal(root.freshGeoAgain, false);

    finishRun(newClients);
    assert.deepEqual(seen.map((s) => s[0]), ["first", "second"]);
    assert.equal(seen[0][3], "0xaa");
    assert.equal(seen[1][3], "0xaa,0xbb", "second callback must receive the post-request snapshot");
    assert.equal(root.pendingGeoCbs.length, 0);
    assert.equal(running, false);
    assert.equal(root.freshGeoAgain, false);

    // Three callbacks during the same flight are all deferred and served exactly once by the next generation.
    const three = [];
    root.withFreshGeo(() => three.push(1));
    root.withFreshGeo(() => three.push(2));
    root.withFreshGeo(() => three.push(3));
    assert.equal(root.pendingGeoCbs.length, 3);
    finishRun(oldClients);
    assert.deepEqual(three, [1], "first callback is served by its own read");
    assert.equal(running, true, "remaining callbacks trigger a follow-up read");
    finishRun(newClients);
    assert.deepEqual(three, [1, 2, 3], "deferred callbacks are served in order on the newer snapshot");
    assert.equal(root.pendingGeoCbs.length, 0);
    assert.equal(running, false);
}

// ── 4. R4-BUG-054: closewindow prunes stageGroupOverrides without touching other entries ──
{
    const handlerSpec = extractFn(wmQml, "handleHyprEvent");
    const makeHandler = (root) => {
        const stageSyncSoon = { restart() {} };
        const fn = new Function(
            "root", "WM", "Date", "stageSyncSoon", ...handlerSpec.params,
            handlerSpec.body.replace(/\broot\./g, "root."),
        );
        return (en, data) => fn(root, WM, { now: () => 1000 }, stageSyncSoon, en, data);
    };
    const root = {
        preTileRects: { "0xaa": { x: 1 }, "0xbb": { x: 2 } },
        stageGroupOverrides: { "0xaa": "app:kitty", "0xbb": "app:firefox" },
        desktopRevealed: false,
        revealedAt: 0,
        desktopRevealedRestored: 0,
        stageManager: false,
    };
    const handle = makeHandler(root);
    handle("closewindow", "0xaa");
    assert.deepEqual(plain(root.stageGroupOverrides), { "0xbb": "app:firefox" });
    assert.deepEqual(plain(root.preTileRects), { "0xbb": { x: 2 } });

    // A new window reusing the closed address must not inherit the previous override.
    const reused = { address: "0xaa", class: "kitty", mapped: true, hidden: false, monitor: 1,
        workspace: { id: 1, name: "1" }, at: [0, 0], size: [400, 300], focusHistoryID: 0 };
    const stages = WM.buildStages([reused], 1, 1, root.stageGroupOverrides, {});
    assert.equal(stages.active.id, "app:kitty", "reused address must use its class group, not a stale override");
    handle("closewindow", "0xbb");
    assert.deepEqual(plain(root.stageGroupOverrides), {});

    // 300 open/override/close cycles leave the map empty.
    for (let i = 0; i < 300; i++) {
        const addr = "0x" + (1000 + i).toString(16);
        root.stageGroupOverrides[addr] = "app:firefox";
        handle("closewindow", addr);
    }
    assert.deepEqual(plain(root.stageGroupOverrides), {}, "all closed-address overrides must be pruned");
}

// ── 5. R4-BUG-055: tryWarmReopen resets goneAddrs before the refresh ──
{
    const spec = extractFn(mcQml, "tryWarmReopen");
    let sawEmpty = false;
    const root = {
        open: false,
        warmHold: true,
        goneAddrs: { "0xaa": true, "0xbb": true },
        armed: true,
        endDrainCalled: 0,
        refreshCalled: 0,
        armT: { restart() {} },
        armCap: { restart() {} },
        endDrain() { this.endDrainCalled++; },
        refreshNow() {
            this.refreshCalled++;
            sawEmpty = Object.keys(this.goneAddrs).length === 0;
        },
    };
    const tryWarmReopen = new Function("root", `with (root) { ${spec.body} }`);
    const ok = tryWarmReopen(root);
    assert.equal(ok, true);
    assert.equal(root.open, true);
    assert.deepEqual(plain(root.goneAddrs), {}, "warm reopen must clear closed-window hides");
    assert.equal(root.endDrainCalled, 1);
    assert.equal(root.refreshCalled, 1);
    assert.equal(sawEmpty, true, "goneAddrs must be cleared before refreshNow reads it");

    // Guard paths still reject when already open or the warm hold has expired.
    const notWarm = { open: false, warmHold: false, goneAddrs: { "0xaa": true } };
    assert.equal(new Function("root", `with (root) { ${spec.body} }`)(notWarm), false);
    assert.deepEqual(plain(notWarm.goneAddrs), { "0xaa": true });
    const alreadyOpen = { open: true, warmHold: true, goneAddrs: { "0xaa": true } };
    assert.equal(new Function("root", `with (root) { ${spec.body} }`)(alreadyOpen), false);
}

console.log("test_r4_wave8_windowmgmt.mjs: OK");
