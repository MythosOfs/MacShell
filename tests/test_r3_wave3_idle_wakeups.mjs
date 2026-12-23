// Regression tests for Item 551 R3-Wave 3: Idle wakeups (R3-PERF-007, R3-PERF-011, R3-PERF-012)
// Covers WindowMgmt.qml, MissionControl.qml, MacHub.qml, and MacGreeter/shell.qml.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const shellSrc = read("MacShell/ShellMain.qml");
const wmSrc = read("MacShell/WindowMgmt.qml");
const mcSrc = read("MacShell/MissionControl.qml");
const hubSrc = read("MacShell/MacHub.qml");
const greeterSrc = read("MacGreeter/shell.qml");
const wmJsSrc = read("MacShell/WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, "");

const wmCtx = vm.createContext({ Math, Number, String, Array, Object, Date, JSON });
vm.runInContext(wmJsSrc, wmCtx);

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

function extractConnSlotAfter(src, anchor, slotName) {
    const idx = src.indexOf(anchor);
    assert.ok(idx >= 0, `Could not find anchor: ${anchor}`);
    const open = src.lastIndexOf("{", idx);
    assert.ok(open >= 0, `Could not find '{' before: ${anchor}`);
    let depth = 0;
    let body = "";
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) {
            body = src.slice(open + 1, i);
            break;
        }
    }
    assert.ok(body !== "", `Unclosed Connections block for ${anchor}`);
    return extractFn(body, slotName);
}

// ── Qt6 QML compatibility guard on edited files ──
for (const [name, src] of [
    ["WindowMgmt.qml", wmSrc],
    ["MissionControl.qml", mcSrc],
    ["MacHub.qml", hubSrc],
    ["MacGreeter/shell.qml", greeterSrc],
]) {
    assert.doesNotMatch(src, /Object\.fromEntries/, `${name} must not use Object.fromEntries`);
    assert.doesNotMatch(src, /Process\.NormalExit/, `${name} must not use Process.NormalExit`);
}

// ── 1. R3-PERF-007: WindowMgmt.qml hub routing + screencast filter + lazy `next` allocation ──
{
    assert.match(wmSrc, /readonly property bool hasHyprHub:\s*!!\(hub && hub\.hyprRawEvent\)/);
    assert.equal(
        (wmSrc.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? root\.hub : null\b/g) || []).length,
        1,
        "WindowMgmt must attach once to sharedHub",
    );
    assert.equal(
        (wmSrc.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? null : Hyprland\b/g) || []).length,
        1,
        "WindowMgmt must have exactly 1 standalone Hyprland fallback",
    );

    const handleSpec = extractFn(wmSrc, "handleHyprEvent");
    // `var next = {}` must live only inside the closewindow branch, never at top level of the handler
    const nextDecls = handleSpec.body.match(/var\s+next\s*=\s*\{\s*\}/g) || [];
    assert.equal(nextDecls.length, 1, "handleHyprEvent must allocate `next` in exactly one place");
    const closeBranch = extractBlockAfter(handleSpec.body, 'en === "closewindow"');
    assert.match(closeBranch, /var\s+next\s*=\s*\{\s*\}/, "`var next = {}` must be inside the closewindow branch");
    const closeIdx = handleSpec.body.indexOf('en === "closewindow"');
    const nextIdx = handleSpec.body.indexOf("var next = {}");
    assert.ok(nextIdx > closeIdx, "`next` allocation must follow the closewindow guard");

    const shellRaw = extractFn(shellSrc, "onRawEvent");
    const wmFallbackSlot = extractConnSlotAfter(wmSrc, "target: root.hasHyprHub ? null : Hyprland", "onRawEvent");
    const wmHubSlot = extractConnSlotAfter(wmSrc, "target: root.hasHyprHub ? root.hub : null", "onHyprRawEvent");

    let wmWakes = 0;
    let restored = 0;
    let stageSyncs = 0;
    let nowMs = 1000;
    const FakeDate = { now: () => nowMs };
    const initialRects = { "0xaa": { x: 1 }, "0xbb": { x: 2 } };
    const wmRoot = {
        preTileRects: initialRects,
        desktopRevealed: false,
        revealedAt: 0,
        stageManager: true,
        restoreDesktop() { restored++; this.desktopRevealed = false; },
    };
    const stageSyncSoon = { restart() { stageSyncs++; } };
    const handleHyprEvent = new Function(...handleSpec.params, "root", "WM", "Date", "stageSyncSoon", handleSpec.body);
    wmRoot.handleHyprEvent = (en, data) => {
        wmWakes++;
        handleHyprEvent(en, data, wmRoot, wmCtx, FakeDate, stageSyncSoon);
    };
    const callWmHub = new Function(...wmHubSlot.params, "root", wmHubSlot.body);
    const callWmFallback = new Function(...wmFallbackSlot.params, "root", wmFallbackSlot.body);

    const noopT = { restart() {} };
    const sharedHub = {
        churn: false, closingWins: {}, pendingMinimize: {}, minimizedInfo: {}, minimizedOrder: [],
        decorWantsGeo: false, lastActive: "", minimizeFx: null,
        normAddr: (a) => String(a || ""),
        refreshGeo() {}, geoSettle() {}, kickGeo() {}, onRawEvent() {},
        hyprRawEvent(n, d) { callWmHub(n, d, wmRoot); },
        hyprActiveWindow() {},
        hyprWorkspaceEvent() {},
        hyprWindowEvent() {},
    };
    const shellDispatch = new Function(
        ...shellRaw.params, "sharedHub", "Hyprland", "churnRelease", "closingForget",
        "decorSync", "wpKick", "geoCool", "tlDebounce", "overlayRuleReload", shellRaw.body,
    );
    const fireHub = (name, data = "") =>
        shellDispatch({ name, data }, sharedHub, {}, noopT, noopT, noopT, noopT, noopT, noopT, noopT);

    // Screencast events wake WindowMgmt 0 times through both hub and standalone fallback
    fireHub("screencast", "1,0");
    fireHub("screencastv2", "1,0,DP-1");
    callWmFallback({ name: "screencast", data: "1,0" }, wmRoot);
    callWmFallback({ name: "screencastv2", data: "1,0,DP-1" }, wmRoot);
    callWmFallback(null, wmRoot);
    assert.equal(wmWakes, 0, "WindowMgmt must receive 0 wakeups on screencast/screencastv2/null");

    // Non-closewindow event and closewindow for untracked address keep preTileRects reference intact
    fireHub("windowtitlev2", "0xaa,new title");
    assert.equal(wmRoot.preTileRects, initialRects);
    assert.equal(stageSyncs, 0);
    fireHub("closewindow", "0xcc");
    assert.equal(wmRoot.preTileRects, initialRects, "unknown closewindow must not replace preTileRects");
    assert.equal(stageSyncs, 1);

    // closewindow for tracked address removes only that address
    fireHub("closewindow", "0xaa");
    assert.notEqual(wmRoot.preTileRects, initialRects);
    assert.deepEqual(wmRoot.preTileRects, { "0xbb": { x: 2 } });

    // monitorremoved and delayed openwindow restore revealed desktop
    wmRoot.desktopRevealed = true;
    fireHub("monitorremovedv2", "1,DP-2,desc");
    assert.equal(restored, 1);

    wmRoot.desktopRevealed = true;
    wmRoot.revealedAt = 1000;
    nowMs = 1200;
    fireHub("openwindow", "0xdd,1,kitty,Terminal");
    assert.equal(restored, 1, "openwindow inside 350 ms grace period must not restore desktop");
    nowMs = 1500;
    fireHub("openwindow", "0xdd,1,kitty,Terminal");
    assert.equal(restored, 2, "openwindow after 350 ms must restore desktop");

    // Standalone fallback routes real events cleanly when hub is absent
    const beforeStandalone = stageSyncs;
    callWmFallback({ name: "workspacev2", data: "2,2" }, wmRoot);
    assert.equal(stageSyncs, beforeStandalone + 1);
}

// ── 2. R3-PERF-007: MissionControl.qml configreloaded routed via hub with screencast filter ──
{
    assert.match(mcSrc, /readonly property bool hasHyprHub:\s*!!\(hub && hub\.hyprRawEvent\)/);
    assert.equal(
        (mcSrc.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? root\.hub : null\b/g) || []).length,
        1,
        "MissionControl must attach once to sharedHub",
    );
    assert.equal(
        (mcSrc.match(/Connections\s*\{\s*target:\s*root\.hasHyprHub \? null : Hyprland\b/g) || []).length,
        1,
        "MissionControl must have exactly 1 standalone Hyprland fallback for configreloaded",
    );
    // Keep the merged listeners gated on shown && !warmHold for window events (configreloaded is always handled)
    assert.match(mcSrc, /function onHyprRawEvent\(name, data\)\s*\{\s*root\.handleConfigReloadEvent\(name\);\s*if \(root\.shown && !root\.warmHold\) root\.handleWindowEvent\(name, data\);\s*\}/);
    assert.match(mcSrc, /function onRawEvent\(event\)\s*\{\s*if \(!event \|\| event\.name === "screencast" \|\| event\.name === "screencastv2"\) return;\s*root\.handleConfigReloadEvent\(event\.name\);\s*if \(root\.shown && !root\.warmHold\) root\.handleWindowEvent\(event\.name, event\.data\);\s*\}/);

    const shellRaw = extractFn(shellSrc, "onRawEvent");
    const mcSpec = extractFn(mcSrc, "handleConfigReloadEvent");
    const mcHubSlot = extractConnSlotAfter(mcSrc, "target: root.hasHyprHub ? root.hub : null", "onHyprRawEvent");
    const mcFallbackSlot = extractConnSlotAfter(mcSrc, "target: root.hasHyprHub ? null : Hyprland", "onRawEvent");

    let mcWakes = 0;
    let ruleReloads = 0;
    const ruleReload = { restart() { ruleReloads++; } };
    const handleMc = new Function(...mcSpec.params, "ruleReload", mcSpec.body);
    const mcRoot = {
        handleConfigReloadEvent(en) {
            mcWakes++;
            handleMc(en, ruleReload);
        },
    };
    const callMcHub = new Function(...mcHubSlot.params, "root", mcHubSlot.body);
    const callMcFallback = new Function(...mcFallbackSlot.params, "root", mcFallbackSlot.body);

    const noopT = { restart() {} };
    const sharedHub = {
        churn: false, closingWins: {}, pendingMinimize: {}, minimizedInfo: {}, minimizedOrder: [],
        decorWantsGeo: false, lastActive: "", minimizeFx: null,
        normAddr: (a) => String(a || ""),
        refreshGeo() {}, geoSettle() {}, kickGeo() {}, onRawEvent() {},
        hyprRawEvent(n, d) { callMcHub(n, d, mcRoot); },
        hyprActiveWindow() {},
        hyprWorkspaceEvent() {},
        hyprWindowEvent() {},
    };
    const shellDispatch = new Function(
        ...shellRaw.params, "sharedHub", "Hyprland", "churnRelease", "closingForget",
        "decorSync", "wpKick", "geoCool", "tlDebounce", "overlayRuleReload", shellRaw.body,
    );
    const fireHub = (name, data = "") =>
        shellDispatch({ name, data }, sharedHub, {}, noopT, noopT, noopT, noopT, noopT, noopT, noopT);

    fireHub("screencast", "1,0");
    fireHub("screencastv2", "1,0,DP-1");
    callMcFallback({ name: "screencast", data: "1,0" }, mcRoot);
    callMcFallback({ name: "screencastv2", data: "1,0,DP-1" }, mcRoot);
    callMcFallback(null, mcRoot);
    assert.equal(mcWakes, 0, "MissionControl must receive 0 wakeups on screencast/screencastv2/null");
    assert.equal(ruleReloads, 0);

    fireHub("windowtitlev2", "0xaa,title");
    assert.equal(ruleReloads, 0);

    fireHub("configreloaded", "");
    assert.equal(ruleReloads, 1);

    callMcFallback({ name: "configreloaded", data: "" }, mcRoot);
    assert.equal(ruleReloads, 2);
}

// ── 3. R3-PERF-011: MacHub.qml waveTimer gated on connected earbuds ──
{
    const waveBlock = (() => {
        const idx = hubSrc.indexOf("id: waveTimer");
        assert.ok(idx >= 0, "waveTimer missing");
        const open = hubSrc.lastIndexOf("{", idx);
        let depth = 0;
        for (let i = open; i < hubSrc.length; i++) {
            if (hubSrc[i] === "{") depth++;
            else if (hubSrc[i] === "}" && --depth === 0) return hubSrc.slice(open + 1, i);
        }
        throw new Error("Unclosed waveTimer block");
    })();
    const runMatch = waveBlock.match(/running:\s*([^\n]+)/);
    assert.ok(runMatch, "waveTimer must declare a running binding");
    const evalRunning = new Function("hubPop", "barCtx", `return (${runMatch[1]});`);

    assert.equal(evalRunning({ visible: true }, { reduceMotion: false, earbudsState: { connected: true } }), true);
    assert.equal(evalRunning({ visible: true }, { reduceMotion: false, earbudsState: { connected: false } }), false);
    assert.equal(evalRunning({ visible: true }, { reduceMotion: false, earbudsState: null }), false);
    assert.equal(evalRunning({ visible: true }, null), false);
    assert.equal(evalRunning({ visible: true }, { reduceMotion: true, earbudsState: { connected: true } }), false);
    assert.equal(evalRunning({ visible: false }, { reduceMotion: false, earbudsState: { connected: true } }), false);

    // R6-WAVE4: re-opening resets the phase delta so the first frame has no clamped 100 ms jump
    assert.match(waveBlock, /onRunningChanged:\s*if\s*\(running\)\s*budsStage\.lastWaveMs\s*=\s*0/,
        "waveTimer must reset lastWaveMs when it (re)starts");
}

// ── 3b. R6-WAVE4: LockScreen pointer light has no idle 12.5 Hz wakeup ──
{
    const lockSrc = read("MacLock/LockScreen.qml");
    assert.match(lockSrc, /HoverHandler\s*\{\s*id:\s*lightHover[\s\S]{0,220}?onPointChanged:/,
        "LockScreen lightHover must update on point changes only");
    assert.doesNotMatch(lockSrc, /Timer\s*\{\s*interval:\s*80;\s*repeat:\s*true;\s*running:\s*lightHover/,
        "no periodic 80 ms lightHover timer may remain");
}

// ── 4. R3-PERF-012: MacGreeter/shell.qml updates gs.now only on minute change ──
{
    assert.doesNotMatch(greeterSrc, /onTriggered:\s*gs\.now\s*=\s*new Date\(\)/);
    assert.match(greeterSrc, /Timer\s*\{\s*interval:\s*1000;\s*running:\s*true;\s*repeat:\s*true;\s*triggeredOnStart:\s*true;\s*onTriggered:\s*gs\.refreshClock\(\)\s*\}/);

    const refreshSpec = extractFn(greeterSrc, "refreshClock");
    let clock = new Date("2026-12-19T23:59:00Z").getTime();
    const FakeDate = class extends Date {
        constructor(v) { super(v === undefined ? clock : v); }
        static now() { return clock; }
    };
    let assigns = 0;
    let curNow = null;
    const gs = {
        clockMinute: -1,
        get now() { return curNow; },
        set now(v) { assigns++; curNow = v; },
    };
    const refreshClock = new Function(
        "Date", "gs",
        `with (gs) { return function() { ${refreshSpec.body} }.call(gs); }`,
    );

    // 60 ticks in the same minute trigger only 1 reassignment
    for (let s = 0; s < 60; s++) {
        clock = new Date("2026-12-19T23:59:00Z").getTime() + s * 1000;
        refreshClock(FakeDate, gs);
    }
    assert.equal(assigns, 1, "60 ticks in the same minute must assign gs.now only once");
    assert.equal(gs.now.getUTCMinutes(), 59);
    const firstRef = gs.now;

    // Rollover across midnight (minute + hour + day change)
    clock = new Date("2026-12-20T00:00:00Z").getTime();
    refreshClock(FakeDate, gs);
    assert.equal(assigns, 2);
    assert.notEqual(gs.now, firstRef);
    assert.equal(gs.now.getUTCHours(), 0);
    assert.equal(gs.now.getUTCMinutes(), 0);
    assert.equal(gs.now.getUTCDate(), 20);

    // Simulated suspend wall-clock jump (+90 s)
    clock += 90_000;
    refreshClock(FakeDate, gs);
    assert.equal(assigns, 3);
    assert.equal(gs.now.getUTCMinutes(), 1);

    // Backward NTP drift across a minute boundary
    clock -= 120_000;
    refreshClock(FakeDate, gs);
    assert.equal(assigns, 4);
    assert.equal(gs.now.getUTCMinutes(), 59);
}

console.log("test_r3_wave3_idle_wakeups.mjs: OK");
