// Regression tests for Hillclimb Wave 18: WindowMgmt, MissionControl, and WindowDecor
// Covers BUG-011, BUG-040, BUG-041, BUG-111, BUG-119, BUG-155, BUG-156, BUG-157, BUG-170..173, and PERF-008.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const wmJsSrc = read("MacShell/WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const batchSplitSrc = read("MacShell/shared/BatchSplit.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const wmQml = read("MacShell/WindowMgmt.qml");
const mcQml = read("MacShell/MissionControl.qml");
const decorQml = read("MacShell/WindowDecor.qml");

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
    assert.ok(start >= 0, `Could not find '{' after: ${anchor}`);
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

// ── 1. BUG-011: fresh geometry snapshot for tileWindow / arrangePair / revealDesktop ──
{
    const freshGeoProcBody = extractBlockContaining(wmQml, "id: freshGeoProc");
    const onStreamBody = extractBlockAfter(freshGeoProcBody, "onStreamFinished:");
    const onRunBody = extractBlockAfter(freshGeoProcBody, "onRunningChanged:");
    const flushSpec = extractFn(wmQml, "flushFreshGeo");
    const withSpec = extractFn(wmQml, "withFreshGeo");
    const fcfSpec = extractFn(wmQml, "focusedClientFrom");
    const tileSpec = extractFn(wmQml, "tileWindow");
    const applyTileSpec = extractFn(wmQml, "applyTileWindow");
    const applyResSpec = extractFn(wmQml, "applyRestoreTiledWindow");
    const arrSpec = extractFn(wmQml, "arrangePair");
    const applyArrSpec = extractFn(wmQml, "applyArrangePair");
    const revSpec = extractFn(wmQml, "revealDesktop");
    const applyRevSpec = extractFn(wmQml, "applyRevealDesktop");
    const resDeskSpec = extractFn(wmQml, "restoreDesktop");

    const staleMon = { id: 1, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1, reserved: [0, 28, 0, 0], activeWorkspace: { id: 1 } };
    const staleClients = [
        { address: "0xaa", class: "kitty", mapped: true, hidden: false, floating: true, monitor: 1, workspace: { id: 1, name: "1" }, at: [10, 40], size: [400, 300], focusHistoryID: 0 },
    ];
    const freshClients = [
        { address: "0xaa", class: "kitty", mapped: true, hidden: false, floating: true, monitor: 1, workspace: { id: 1, name: "1" }, at: [500, 300], size: [900, 600], focusHistoryID: 0 },
        { address: "0xbb", class: "firefox", mapped: true, hidden: false, floating: false, monitor: 1, workspace: { id: 1, name: "1" }, at: [10, 40], size: [800, 700], focusHistoryID: 1 },
    ];
    const dispatched = [];
    const root = {
        pendingGeoCbs: [],
        freshGeoAgain: false,
        freshGeoGot: false,
        preTileRects: {},
        desktopRevealed: false,
        revealedScreen: "",
        revealedRecords: [],
        revealedAt: 0,
        revealGen: 0,
        bar: null,
        liveMonitors: () => [staleMon],
        liveClients: () => staleClients,
        usableOptsFor: () => ({ topInset: 28, bottomInset: 0, leftInset: 0, rightInset: 0, gap: 8, titleBarOffset: 0 }),
    };
    let procStarts = 0;
    const freshGeoProc = {
        running: false,
        trigger(text) {
            this.running = true;
            onRunning(true);
            onStream(text);
            this.running = false;
            onRunning(false);
        },
        failStart() {
            this.running = true;
            onRunning(true);
            this.running = false;
            onRunning(false);
        },
    };
    const Hyprland = { dispatch: (cmd) => dispatched.push(cmd) };
    const makeCtx = () => ({
        root, freshGeoProc, BatchSplit, WM, Hyprland, Date, Math, Array, Object, String, Number,
        get pendingGeoCbs() { return root.pendingGeoCbs; },
        set pendingGeoCbs(v) { root.pendingGeoCbs = v; },
        get freshGeoAgain() { return root.freshGeoAgain; },
        set freshGeoAgain(v) { root.freshGeoAgain = v; },
        get freshGeoGot() { return root.freshGeoGot; },
        set freshGeoGot(v) { root.freshGeoGot = v; },
        get preTileRects() { return root.preTileRects; },
        set preTileRects(v) { root.preTileRects = v; },
        get desktopRevealed() { return root.desktopRevealed; },
        set desktopRevealed(v) { root.desktopRevealed = v; },
        get revealedScreen() { return root.revealedScreen; },
        set revealedScreen(v) { root.revealedScreen = v; },
        get revealedRecords() { return root.revealedRecords; },
        set revealedRecords(v) { root.revealedRecords = v; },
        get revealedAt() { return root.revealedAt; },
        set revealedAt(v) { root.revealedAt = v; },
        get revealGen() { return root.revealGen; },
        set revealGen(v) { root.revealGen = v; },
        get bar() { return root.bar; },
        liveMonitors: () => root.liveMonitors(),
        liveClients: () => root.liveClients(),
        usableOptsFor: (m) => root.usableOptsFor(m),
        focusedClientFrom: (...a) => root.focusedClientFrom(...a),
        applyTileWindow: (...a) => root.applyTileWindow(...a),
        applyRestoreTiledWindow: (...a) => root.applyRestoreTiledWindow(...a),
        applyArrangePair: (...a) => root.applyArrangePair(...a),
        applyRevealDesktop: (...a) => root.applyRevealDesktop(...a),
        arrangePair: (...a) => root.arrangePair(...a),
        restoreTiledWindow: (...a) => root.restoreTiledWindow(...a),
        withFreshGeo: (...a) => root.withFreshGeo(...a),
        flushFreshGeo: (...a) => root.flushFreshGeo(...a),
    });
    const ctx = makeCtx();
    const bind = (spec) => (...args) => {
        const fn = new Function("ctx", ...spec.params, `with (ctx) { ${spec.body} }`);
        return fn(ctx, ...args);
    };
    const onStream = (text) => new Function("ctx", "text", `with (ctx) { ${onStreamBody} }`)(ctx, text);
    const onRunning = (running) => new Function("ctx", "running", `with (ctx) { ${onRunBody} }`)(ctx, running);

    root.flushFreshGeo = bind(flushSpec);
    root.withFreshGeo = (cb) => {
        procStarts++;
        return bind(withSpec)(cb);
    };
    root.focusedClientFrom = bind(fcfSpec);
    root.tileWindow = bind(tileSpec);
    root.applyTileWindow = bind(applyTileSpec);
    root.applyRestoreTiledWindow = bind(applyResSpec);
    root.arrangePair = bind(arrSpec);
    root.applyArrangePair = bind(applyArrSpec);
    root.revealDesktop = bind(revSpec);
    root.applyRevealDesktop = bind(applyRevSpec);
    root.restoreDesktop = bind(resDeskSpec);
    root.restoreTiledWindow = (a) => root.applyRestoreTiledWindow(a, freshClients);

    // Tiling saves the fresh rect, not stale lastIpcObject
    root.tileWindow("left", "");
    assert.deepEqual(plain(root.preTileRects), {}, "must not save stale preTileRect before fresh batch arrives");
    freshGeoProc.trigger(JSON.stringify([staleMon]) + "\n" + JSON.stringify(freshClients));
    assert.deepEqual(plain(root.preTileRects["0xaa"]), { floating: true, x: 500, y: 300, w: 900, h: 600 });
    assert.ok(dispatched.some((c) => c.includes('resize') && c.includes('address:0xaa')));

    // Restore returns to the fresh saved rect
    dispatched.length = 0;
    root.restoreTiledWindow("0xaa");
    assert.ok(dispatched.some((c) => c.includes("x = 900, y = 600") && c.includes("resize")));
    assert.ok(dispatched.some((c) => c.includes("x = 500, y = 300") && c.includes("move")));

    // arrangePair uses ONE fresh batch for both windows
    dispatched.length = 0;
    const beforeStarts = procStarts;
    root.arrangePair("left-right");
    assert.equal(procStarts - beforeStarts, 1, "arrangePair issues exactly one fresh geo read");
    freshGeoProc.trigger(JSON.stringify([staleMon]) + "\n" + JSON.stringify(freshClients));
    assert.ok(root.preTileRects["0xaa"] && root.preTileRects["0xbb"], "both windows saved from fresh snapshot");

    // restoreDesktop cancels an in-flight revealDesktop read
    dispatched.length = 0;
    root.revealDesktop("DP-1");
    root.restoreDesktop();
    freshGeoProc.trigger(JSON.stringify([staleMon]) + "\n" + JSON.stringify(freshClients));
    assert.equal(root.desktopRevealed, false, "canceled reveal must not activate after restore");
    assert.equal(dispatched.length, 0);

    // Failed Process start still drains pendingGeoCbs via fallback without getting stuck
    let fallbackSeen = false;
    root.withFreshGeo((ms, cs) => {
        fallbackSeen = ms.length === 1 && cs.length === 1;
    });
    freshGeoProc.failStart();
    assert.equal(fallbackSeen, true, "failed freshGeoProc start must fall back cleanly");
    assert.equal(root.pendingGeoCbs.length, 0);
}

// ── 2. BUG-040: MissionControl geoQ stays aligned across failed starts ──
{
    const runProcTest = (procId, gotKey, seqKey) => {
        const procBody = extractBlockContaining(mcQml, `id: ${procId}`);
        const onStreamBody = extractBlockAfter(procBody, "onStreamFinished:");
        const onRunBody = extractBlockAfter(procBody, "onRunningChanged:");
        const root = {
            evSeq: 0,
            geoSeq: 0,
            geoQ: [],
            geo: null,
            geoText: "",
            geoAgain: false,
            geoBatchBroken: false,
            [gotKey]: false,
            [seqKey]: -1,
            geoRunning: () => false,
            geoFinish() { if (!this.geoRunning() && this.geoAgain) { this.geoAgain = false; } },
            geoRead() { this.geoBatchBroken = true; },
        };
        const onStream = new Function("root", "BatchSplit", "JSON", "Array", "text", onStreamBody);
        const onRun = new Function("root", "running", onRunBody);

        // Run 1 fails before onStreamFinished (evSeq = 5)
        root.evSeq = 5;
        root.geoQ.push(5);
        onRun(root, true);
        onRun(root, false);
        assert.deepEqual(root.geoQ, [], `${procId}: failed start must drain geoQ`);
        assert.equal(root.geoSeq, 0, `${procId}: failed start must not advance geoSeq`);

        // Run 2 succeeds (evSeq = 9) -> must get 9, not stale 5
        root.evSeq = 9;
        root.geoQ.push(9);
        onRun(root, true);
        const payload = procId === "geoProc"
            ? JSON.stringify([{ id: 1 }]) + "\n" + JSON.stringify([])
            : JSON.stringify({ m: [{ id: 1 }], c: [] });
        onStream(root, BatchSplit, JSON, Array, payload);
        onRun(root, false);
        assert.deepEqual(root.geoQ, [], `${procId}: normal run must drain geoQ exactly once`);
        assert.equal(root.geoSeq, 9, `${procId}: normal run must record its own evSeq`);
    };
    runProcTest("geoProc", "geoProcGot", "geoProcSeq");
    runProcTest("geoProcLegacy", "geoLegacyGot", "geoLegacySeq");
}

// ── 3. BUG-041 + R3-PERF-007: merged Hyprland handler routed via shell.qml hub with 1x standalone fallback ──
{
    assert.match(wmQml, /readonly property bool hasHyprHub:\s*!!\(hub && hub\.hyprRawEvent\)/);
    const hubMatches = wmQml.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? root\.hub : null\b/g) || [];
    assert.equal(hubMatches.length, 1, `Expected 1 hub Connections block in WindowMgmt.qml, got ${hubMatches.length}`);
    const fallbackMatches = wmQml.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? null : Hyprland\b/g) || [];
    assert.equal(fallbackMatches.length, 1, `Expected 1 Hyprland fallback Connections block in WindowMgmt.qml, got ${fallbackMatches.length}`);
    const fallbackBlock = extractBlockAfter(wmQml, "target: root.hasHyprHub ? null : Hyprland");
    assert.match(fallbackBlock, /screencast/);
    assert.match(fallbackBlock, /screencastv2/);
    assert.match(fallbackBlock, /root\.handleHyprEvent\(/);
    const handler = extractFn(wmQml, "handleHyprEvent");
    assert.match(handler.body, /closewindow/);
    assert.match(handler.body, /monitorremoved/);
    assert.match(handler.body, /openwindow/);
    assert.match(handler.body, /stageSyncSoon\.restart\(\)/);
}

// ── 4. BUG-111: nextFreeWorkspaceId accounts for all monitors & MissionControl binds created space to its monitor ──
{
    const monBSpaces = [{ id: 2, name: "2", active: true, windows: [] }];
    assert.equal(WM.nextFreeWorkspaceId(monBSpaces), 1, "backward compat without usedWorkspaceIds");
    assert.equal(WM.nextFreeWorkspaceId(monBSpaces, [1, 2]), 3, "must skip monitor A's workspace 1");
    assert.equal(WM.nextFreeWorkspaceId(monBSpaces, [1, 2, 4]), 3, "must pick lowest globally free gap");

    // Simulate MissionControl.createWorkspace on monitor B (DP-2)
    const cwSpec = extractFn(mcQml, "createWorkspace");
    const root = {
        extraSpaces: [],
        extraSpaceMon: {},
        allWorkspaceIds: () => [1, 2],
    };
    const createWorkspace = new Function(
        "WM", "Object", "root", ...cwSpec.params,
        cwSpec.body
            .replace(/\bextraSpaces\b/g, "root.extraSpaces")
            .replace(/\bextraSpaceMon\b/g, "root.extraSpaceMon")
            .replace(/\ballWorkspaceIds\b/g, "root.allWorkspaceIds"),
    );
    const nid = createWorkspace(WM, Object, root, monBSpaces, "DP-2");
    assert.equal(nid, 3);
    assert.deepEqual(root.extraSpaces, [3]);
    assert.equal(root.extraSpaceMon[3], "DP-2");
    assert.match(mcQml, /createWorkspace\(mcWin\.spaces,\s*mcWin\.scrName\)/);
    assert.match(mcQml, /moveWindowToWorkspace\(addr,\s*newId,\s*mcWin\.scrName\)/);
    assert.match(mcQml, /hl\.dsp\.workspace\.move\(\{\s*workspace = "' \+ wsId \+ '",\s*monitor = '/);
}

// ── 5. BUG-119: startup recovery of stranded special:desktop-peek windows ──
{
    assert.match(wmQml, /Component\.onCompleted:\s*recoverDesktopPeek\(\)/);
    const recSpec = extractFn(wmQml, "applyRecoverDesktopPeek");
    const dispatched = [];
    const applyRecover = new Function("WM", "Hyprland", "Array", "String", ...recSpec.params, recSpec.body);
    const mons = [
        { id: 1, name: "DP-1", activeWorkspace: { id: 2 } },
        { id: 2, name: "DP-2", activeWorkspace: { id: 5 } },
    ];
    const clients = [
        { address: "0x11", monitor: 1, workspace: { id: -95, name: "special:desktop-peek" } },
        { address: "0x22", monitor: 2, workspace: { id: -95, name: "special:desktop-peek" } },
        { address: "0x33", monitor: 99, workspace: { id: -95, name: "special:desktop-peek" } },
        { address: "0x44", monitor: 1, workspace: { id: -98, name: "special:minimized" } },
        { address: "0x55", monitor: 1, workspace: { id: 2, name: "2" } },
    ];
    const moved = applyRecover(WM, { dispatch: (c) => dispatched.push(c) }, Array, String, mons, clients);
    assert.equal(moved, 3);
    assert.deepEqual(dispatched, [
        'hl.dsp.window.move({ workspace = "2", follow = false, window = "address:0x11" })',
        'hl.dsp.window.move({ workspace = "5", follow = false, window = "address:0x22" })',
        'hl.dsp.window.move({ workspace = "2", follow = false, window = "address:0x33" })',
    ]);
}

// ── 6. BUG-155: MissionControl digit keys only pick workspaces present on mcWin.spaces ──
{
    const digitBranchMatch = mcQml.match(/event\.key >= Qt\.Key_1 && event\.key <= Qt\.Key_9\)\s*\{([\s\S]*?)\}\s*else if \(root\.mode === "mission" && event\.key === Qt\.Key_A\)/);
    assert.ok(digitBranchMatch, "digit key branch not found");
    const picked = [];
    const root = {
        showAllSpaces: true,
        selectedIdx: 3,
        pickWs: (name, ws) => picked.push([name, ws]),
    };
    const mcWin = { modelData: { name: "DP-2" }, scrName: "DP-2", spaces: [{ id: 2 }, { id: 4 }] };
    const runKey = new Function("Qt", "root", "mcWin", "event", digitBranchMatch[1]);

    const ev1 = { key: 49, accepted: false }; // '1' not on DP-2
    runKey({ Key_0: 48 }, root, mcWin, ev1);
    assert.deepEqual(picked, [], "digit 1 must be ignored when ws 1 is not on this monitor");
    assert.equal(ev1.accepted, true);

    const ev4 = { key: 52, accepted: false }; // '4' exists on DP-2
    runKey({ Key_0: 48 }, root, mcWin, ev4);
    assert.deepEqual(picked, [["DP-2", 4]]);
    assert.equal(root.showAllSpaces, false);
    assert.equal(root.selectedIdx, 0);
}

// ── 7. BUG-156: Stage Manager filters parked special:stage windows by origin monitor ──
{
    const clients = [
        { address: "0x10", class: "kitty", title: "A active", mapped: true, hidden: false, monitor: 1, workspace: { id: 1, name: "1" }, focusHistoryID: 0 },
        { address: "0x20", class: "firefox", title: "A parked", mapped: true, hidden: false, monitor: 1, workspace: { id: -97, name: "special:stage" }, focusHistoryID: 1 },
        { address: "0x30", class: "code", title: "B parked", mapped: true, hidden: false, monitor: 2, workspace: { id: -97, name: "special:stage" }, focusHistoryID: 2 },
        { address: "0x40", class: "ghostty", title: "B active", mapped: true, hidden: false, monitor: 2, workspace: { id: 2, name: "2" }, focusHistoryID: 0 },
        // Explicit origin overrides c.monitor
        { address: "0x50", class: "obsidian", title: "Origin B", mapped: true, hidden: false, monitor: 1, workspace: { id: -97, name: "special:stage" }, focusHistoryID: 3 },
    ];
    const origins = {
        "0x20": { ws: 1, mon: 1 },
        "0x30": { ws: 2, mon: 2 },
        "0x50": { ws: 2, mon: 2 },
    };
    const stA = WM.buildStages(clients, 1, 1, {}, origins);
    const stB = WM.buildStages(clients, 2, 2, {}, origins);
    assert.deepEqual(plain(stA.inactive).map((s) => s.appClass), ["firefox"]);
    assert.deepEqual(plain(stB.inactive).map((s) => s.appClass), ["code", "obsidian"]);
    // Fallback without origins uses c.monitor
    const stAFallback = WM.buildStages(clients, 1, 1, {});
    assert.deepEqual(plain(stAFallback.inactive).map((s) => s.appClass), ["firefox", "obsidian"]);
    assert.match(wmQml, /WM\.buildStages\(cs,\s*m\.id,\s*wsId,\s*stageGroupOverrides,\s*stageParkedOrigin\)/);
}

// ── 8. BUG-157: Quick Note atomic, finished write & flush on close / destruction ──
{
    const saveSpec = extractFn(wmQml, "saveQuickNoteNow");
    const flushSpec = extractFn(wmQml, "flushQuickNote");
    const written = [];
    const saveQuickNoteNow = new Function("quickNoteFile", "root", saveSpec.body);
    const flushQuickNote = new Function("quickNoteSaveT", "saveQuickNoteNow", flushSpec.body);

    // the text goes to the FileView as it is (no argv, no shell); test_item741_qml.mjs covers what ends up on disk
    const file = { setText: (t) => written.push(t) };
    saveQuickNoteNow(file, { quickNoteLoaded: true, quickNoteText: "hello %s atomic" });
    assert.deepEqual(written, ["hello %s atomic"]);
    saveQuickNoteNow(file, { quickNoteLoaded: false, quickNoteText: "" });
    assert.equal(written.length, 1, "a note that was not read yet must not be written over");
    const noteView = wmQml.slice(wmQml.indexOf("id: quickNoteFile"), wmQml.indexOf("id: oldNoteFile"));
    assert.match(noteView, /path: root\.home \+ "\/\.config\/macshell\/quick-note\.md"/);
    assert.match(noteView, /atomicWrites: true/);
    assert.match(noteView, /blockWrites: true/);
    assert.match(noteView, /\["chmod", "600", quickNoteFile\.path\]/);

    let stops = 0, saves = 0;
    flushQuickNote({ running: false, stop: () => stops++ }, () => saves++);
    assert.equal(stops, 0);
    assert.equal(saves, 0);
    flushQuickNote({ running: true, stop: () => stops++ }, () => saves++);
    assert.equal(stops, 1);
    assert.equal(saves, 1);
    assert.match(wmQml, /onQuickNoteOpenChanged:\s*if \(!quickNoteOpen\)\s*\{\s*flushQuickNote\(\);/);
    assert.match(wmQml, /Component\.onDestruction:\s*\{\s*flushQuickNote\(\);/);
}

// ── 9. BUG-170, BUG-171, BUG-172, BUG-173: WindowDecor occlusion, outline, drag cleanup, prop restore ──
{
    const recomputeSpec = extractFn(decorQml, "recompute");
    const restoreAddrSpec = extractFn(decorQml, "restoreAddrProps");
    const dispatched = [];
    const state = {
        enabled: true,
        clients: [],
        mons: [{ id: 1, name: "DP-1", x: 0, y: 0, reserved: [0, 28, 0, 0], activeWorkspace: { id: 1 } }],
        excludeClasses: ["org.quickshell", "quickshell"],
        barH: 28,
        radius: 18,
        dragAddr: "",
        dragX: 0,
        dragY: 0,
        applied: {},
        barMap: {},
        barOrder: {},
        orderKey: "",
        fullscreenOf: (c) => !!c && (c.fullscreen === true || (typeof c.fullscreen === "number" && (c.fullscreen & 2) !== 0)),
        addrOf: (c) => "0x" + String(c.address).replace(/^0x/, ""),
        sel: (a) => 'window = "address:' + a + '"',
        Hyprland: { dispatch: (cmd) => dispatched.push(cmd) },
    };
    const restoreAddrProps = new Function("s", ...restoreAddrSpec.params, `with (s) { ${restoreAddrSpec.body} }`).bind(null, state);
    state.restoreAddrProps = restoreAddrProps;
    const recompute = new Function("s", `with (s) { ${recomputeSpec.body} }`).bind(null, state);

    // BUG-170: small floating dialog (180x90) over tiled titlebar hides tiled bar
    state.clients = [
        { address: "0x1", class: "kitty", title: "Term", mapped: true, hidden: false, floating: false, monitor: 1, workspace: { id: 1, name: "1" }, at: [0, 28], size: [800, 600], focusHistoryID: 1, fullscreen: 0 },
        { address: "0x2", class: "dialog", title: "Tiny", mapped: true, hidden: false, floating: true, monitor: 1, workspace: { id: 1, name: "1" }, at: [100, 20], size: [180, 90], focusHistoryID: 0, fullscreen: 0 },
    ];
    recompute();
    assert.equal(state.barMap["0x1"].shown, false, "small floating dialog must occlude tiled titlebar");
    assert.equal(state.barMap["0x1"].outlineShown, false);

    // BUG-170: excluded floating window (org.quickshell) also occludes lower titlebar
    state.clients[1] = { address: "0x3", class: "org.quickshell", title: "Settings", mapped: true, hidden: false, floating: true, monitor: 1, workspace: { id: 1, name: "1" }, at: [100, 20], size: [400, 300], focusHistoryID: 0, fullscreen: 0 };
    recompute();
    assert.equal(state.barMap["0x1"].shown, false, "excluded floating window must occlude lower titlebar");

    // BUG-171: floating window over body only (NOT titlebar) keeps bar shown but hides outline
    state.clients[1] = { address: "0x4", class: "popup", title: "Body Popup", mapped: true, hidden: false, floating: true, monitor: 1, workspace: { id: 1, name: "1" }, at: [100, 200], size: [300, 200], focusHistoryID: 0, fullscreen: 0 };
    recompute();
    assert.equal(state.barMap["0x1"].shown, true, "titlebar stays visible when only body is overlapped");
    assert.equal(state.barMap["0x1"].outlineShown, false, "Top-layer outline must hide when body is overlapped");
    assert.equal(state.barMap["0x4"].outlineShown, true, "top floating window keeps its own outline");

    // a tiled window that is maximized (Hyprland fullscreen 1) covers the floating one behind it: only its own titlebar shows
    const tiled = state.clients[0], floating = state.clients[1];
    state.clients = [{ ...tiled, at: [10, 60], size: [1900, 1000], fullscreen: 1, focusHistoryID: 0 }, { ...floating, focusHistoryID: 1 }];
    recompute();
    assert.equal(state.barMap["0x1"].shown, true, "a maximized window keeps its titlebar over a floating one behind it");
    assert.equal(state.barMap["0x4"].shown, false, "the titlebar of a window behind a maximized one must not be drawn over it");
    state.clients = [{ ...state.clients[0] }, { ...state.clients[1], pinned: true }];
    recompute();
    assert.equal(state.barMap["0x4"].shown, true, "Hyprland draws a pinned window above a maximized one");
    state.clients = [tiled, floating];
    // an update that changes nothing about the bars keeps the map (no re-evaluation of bars and mask); a real change replaces it
    recompute();
    const kept = state.barMap;
    const elsewhere = { ...tiled, address: "0x9", title: "spinner", workspace: { id: 7, name: "7" } };
    state.clients = [{ ...tiled }, { ...floating }, elsewhere];
    recompute();
    assert.equal(state.barMap, kept, "a window on another workspace must not replace the bar map");
    state.clients = [{ ...tiled, title: "New title" }, { ...floating }];
    recompute();
    assert.equal(state.barMap["0x1"].title, "New title");
    state.clients = [tiled, floating];
    assert.equal((decorQml.match(/visible:\s*!!m && m\.outlineShown/g) || []).length, 2, "both outline rectangles bind outlineShown");

    // BUG-173: window dropping out of candidates restores Hyprland props and leaves applied
    // (when 0x1 goes fullscreen on ws 1, both 0x1 and 0x4 leave candidates while still alive)
    dispatched.length = 0;
    state.clients[0].fullscreen = 2;
    recompute();
    assert.equal(state.applied["0x1"], undefined);
    assert.equal(state.applied["0x4"], undefined);
    assert.deepEqual(dispatched, [
        'hl.dsp.window.set_prop({ prop = "border_size", value = "unset", window = "address:0x1" })',
        'hl.dsp.window.set_prop({ prop = "rounding", value = "unset", window = "address:0x1" })',
        'hl.dsp.window.set_prop({ prop = "no_anim", value = "0", window = "address:0x1" })',
        'hl.dsp.window.set_prop({ prop = "border_size", value = "unset", window = "address:0x4" })',
        'hl.dsp.window.set_prop({ prop = "rounding", value = "unset", window = "address:0x4" })',
        'hl.dsp.window.set_prop({ prop = "no_anim", value = "0", window = "address:0x4" })',
    ]);

    // Dead window removed from applied without dispatching
    state.clients = [
        { address: "0x5", class: "kitty", title: "Live", mapped: true, hidden: false, floating: false, monitor: 1, workspace: { id: 1, name: "1" }, at: [0, 28], size: [800, 600], focusHistoryID: 0, fullscreen: 0 },
    ];
    recompute();
    assert.equal(state.applied["0x5"], true);
    dispatched.length = 0;
    state.clients = [];
    recompute();
    assert.equal(state.applied["0x5"], undefined);
    assert.deepEqual(dispatched, [], "dead window must not receive set_prop dispatches");

    // BUG-172: dragMa Component.onDestruction clears dragAddr cleanly
    const dragDestruct = extractBlockContaining(decorQml, "id: dragMa");
    assert.match(dragDestruct, /Component\.onDestruction:[\s\S]*?root\.dragAddr === activeAddr[\s\S]*?root\.dragAddr = "";[\s\S]*?cancelDragSnap\(\);[\s\S]*?root\.recompute\(\);/);
}

// ── 10. PERF-008: bundle duplicate refreshes through hub.refreshGeo() ──
{
    const wmDirectRefreshes = wmQml.match(/Hyprland\.refresh(?:Monitors|Toplevels)\(\)/g) || [];
    assert.equal(wmDirectRefreshes.length, 2, "WindowMgmt only calls Hyprland.refresh* inside refreshGeo() fallback");
    const mcDirectRefreshes = mcQml.match(/Hyprland\.refresh(?:Monitors|Toplevels)\(\)/g) || [];
    assert.equal(mcDirectRefreshes.length, 2, "MissionControl only calls Hyprland.refresh* inside refreshNow() fallback");
    assert.match(wmQml, /function refreshGeo\(monitors\)\s*\{\s*if \(hub && hub\.refreshGeo\)\s*\{\s*hub\.refreshGeo\(!!monitors\);\s*return;\s*\}/);
    assert.match(mcQml, /function refreshNow\(\)\s*\{[\s\S]*?if \(hub && hub\.refreshGeo\) hub\.refreshGeo\(true\);/);
}

console.log("test_hillclimb_wave18_winmgmt.mjs: ok");
