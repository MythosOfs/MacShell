// Regression & behavioral tests for Item 549 R2-Wave 2:
//   - R2-PERF-001 Option A: Dock real-time glass idle snap gating (!gw.overlap & tucked -> 0 periodic snaps, gw.overlap -> immediate wantLive)
//   - R2-PERF-001 / R2-PERF-014: GlassCapture keepT single-tick guard & deduplicated keepOk updates + zombie flatSrc FBO disabled
//   - R2-BUG-001: Deterministic click-outside dismissal (dismissWin complement layer, works with hideMode:"never" & WlrKeyboardFocus.Exclusive)
//   - R2-PERF-007: Lazy URL-loading of SettingsWindow.qml via SettingsWindowHost.qml (zero startup type reference / compile)
//   - R2-PERF-009: MacDock scheduleRebuild() Qt.callLater coalescing (burst -> 1 rebuild/frame, zero lost events)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const dockQml = read("MacShell/MacDock.qml");
const glassCapQml = read("MacShell/GlassCapture.qml");
const hostQml = read("MacShell/SettingsWindowHost.qml");

function extractFn(src, name) {
    const m = new RegExp(`(^|\\n)[ \\t]*function\\s+${name}\\s*\\(`, "m").exec(src);
    assert.ok(m, `function ${name} not found`);
    const start = m.index + m[1].length;
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    assert.ok(i > start, `unbalanced function ${name}`);
    return src.slice(start, i + 1);
}

function extractBlock(src, header) {
    const start = src.indexOf(header);
    assert.ok(start >= 0, `block not found: ${header}`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

// ── 1. R2-PERF-001 Option A: Dock snap timer, glassOn, and wantLive truth table ──
{
    const scBlock = extractBlock(dockQml, "GlassCapture {\n                                    id: sc");
    const glassOnExpr = /glassOn:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    const wantLiveExpr = /wantLive:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    const runningExpr = /running:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    assert.ok(glassOnExpr && wantLiveExpr && runningExpr, "GlassCapture bindings found in MacDock.qml");

    const evalSc = ({ glassRT, canRun, armed, overlap, tucked }) => {
        const ctx = vm.createContext({
            root: { glassRT },
            ui: { tucked },
            gw: { overlap },
            sc: { canRun, armed, wantLive: false },
            canRun,
        });
        const glassOn = vm.runInContext(`(${glassOnExpr})`, ctx);
        const wantLive = vm.runInContext(`(${wantLiveExpr})`, ctx);
        ctx.sc.wantLive = wantLive;
        const timerRunning = vm.runInContext(`(${runningExpr})`, ctx);
        return { glassOn, wantLive, timerRunning };
    };

    // Real-time glass ON, window NOT overlapping Dock -> 0 periodic snaps, keep off
    assert.deepEqual(
        evalSc({ glassRT: true, canRun: true, armed: true, overlap: false, tucked: false }),
        { glassOn: false, wantLive: false, timerRunning: false },
        "glassRT + !overlap must not run periodic snaps or allocate keep FBO",
    );

    // Real-time glass ON, tucked + overlapping -> 0 periodic snaps, keep off
    assert.deepEqual(
        evalSc({ glassRT: true, canRun: true, armed: true, overlap: true, tucked: true }),
        { glassOn: false, wantLive: false, timerRunning: false },
        "glassRT + tucked + overlap must not run periodic 3s snaps",
    );

    // Real-time glass ON, window reaches Dock -> immediate wantLive + glassOn
    assert.deepEqual(
        evalSc({ glassRT: true, canRun: true, armed: true, overlap: true, tucked: false }),
        { glassOn: true, wantLive: true, timerRunning: false },
        "glassRT + overlap + untucked starts live streaming immediately",
    );

    // Real-time glass OFF -> 1 Hz safety net still runs while untucked
    assert.deepEqual(
        evalSc({ glassRT: false, canRun: true, armed: true, overlap: false, tucked: false }),
        { glassOn: false, wantLive: false, timerRunning: true },
        "glassRT off retains 1 Hz safety timer while untucked",
    );
    assert.deepEqual(
        evalSc({ glassRT: false, canRun: true, armed: true, overlap: true, tucked: true }),
        { glassOn: false, wantLive: false, timerRunning: false },
        "glassRT off pauses safety timer while tucked",
    );

    // One-shot snaps on initial held attach and workspace return remain intact
    assert.match(scBlock, /onHeldChanged:\s*\{\s*if \(held !== null && sc\.canRun\) firstShot\.restart\(\);\s*\}/);
    assert.match(dockQml, /onGoneChanged:\s*if \(!gone && !sc\.wantLive && sc\.armed\) sc\.snap\(\)/);

    // R2-PERF-014: redundant flatSrc FBO disabled so it cannot double-render `bd` inside `flatRoot`
    const flatSrcBlock = extractBlock(dockQml, "ShaderEffectSource {\n                            id: flatSrc");
    assert.match(flatSrcBlock, /visible:\s*false/);
    assert.match(flatSrcBlock, /sourceItem:\s*null/);
}

// ── 2. R2-PERF-001 / R2-PERF-014: GlassCapture keepT single-tick & deduplicated keepOk ──
{
    assert.doesNotMatch(glassCapQml, /\bonFadingChanged:\s*updKeep\(\)/, "fading end must not double-schedule with onKeepOkChanged");
    const keepTBlock = extractBlock(glassCapQml, "Timer {\n        id: keepT");
    const onLiveMatch = /function onLiveChanged\(\)\s*\{([\s\S]*?)\n        \}/.exec(glassCapQml);
    const onKeepOkMatch = /onKeepOkChanged:\s*\{([\s\S]*?)\n    \}/.exec(glassCapQml);
    const onTrigMatch = /onTriggered:\s*\{([\s\S]*?)\n        \}/.exec(keepTBlock);
    assert.ok(onLiveMatch && onKeepOkMatch && onTrigMatch, "GlassCapture keepT handlers found");

    let now = 10_000;
    let updates = 0;
    let restarts = 0;
    const ctx = vm.createContext({
        Date: { now: () => now },
        interval: 500,
        cap: { live: false },
        keep: { scheduleUpdate: () => { updates++; } },
        keepT: { running: false, restart: () => { restarts++; } },
        glassCap: {
            wantLive: false,
            keepOk: false,
            keepDue: false,
            keepValid: false,
            askedAt: 0,
        },
        get keepOk() { return ctx.glassCap.keepOk; },
        get wantLive() { return ctx.glassCap.wantLive; },
        get keepDue() { return ctx.glassCap.keepDue; },
        set keepDue(v) { ctx.glassCap.keepDue = v; },
        get keepValid() { return ctx.glassCap.keepValid; },
        set keepValid(v) { ctx.glassCap.keepValid = v; },
        get askedAt() { return ctx.glassCap.askedAt; },
    });
    const onLiveChanged = vm.runInContext(`(function(){ ${onLiveMatch[1]} })`, ctx);
    const onKeepOkChanged = vm.runInContext(`(function(){ ${onKeepOkMatch[1]} })`, ctx);
    const onKeepTriggered = vm.runInContext(`(function(){ ${onTrigMatch[1]} })`, ctx);

    // Single-shot snap while keepOk is false (e.g. non-overlapping window): timer does not run
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, true);
    assert.equal(ctx.glassCap.keepOk && (ctx.glassCap.wantLive || ctx.glassCap.keepDue), false);

    // 400 ms later keepOk becomes true -> single refresh + clears stale keepDue (no extra 500 ms tick)
    now += 400;
    ctx.glassCap.keepOk = true;
    onKeepOkChanged();
    assert.equal(ctx.glassCap.keepValid, true);
    assert.equal(updates, 1);
    assert.equal(ctx.glassCap.keepDue, false, "stale keepDue cleared on keepOk refresh");

    // Single-shot snap while keepOk is true: back-to-back snaps restart keepT, then a single tick at +485 ms clears keepDue
    now = 20_000;
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, true);
    ctx.keepT.running = true;
    now = 20_100;
    onLiveChanged();
    assert.equal(restarts, 1, "back-to-back single-shot restarts keepT");
    now = 20_585; // 485 ms after second snap (within 30 ms timer jitter margin)
    onKeepTriggered();
    assert.equal(updates, 2);
    assert.equal(ctx.glassCap.keepDue, false, "single-shot keepDue cleared on first tick even with slight timer jitter");
}

// ── 3. R2-BUG-001: Deterministic click-outside dismissal (dismissWin) ──
{
    const dismissBlock = extractBlock(dockQml, "PanelWindow {\n                id: dismissWin");
    assert.match(dismissBlock, /visible:\s*ui\.menuOpen \|\| ui\.stackOpen/, "unmapped when no popup is open (0 idle cost)");
    assert.match(dismissBlock, /WlrLayershell\.namespace:\s*"macdock-dismiss"/);
    assert.match(dismissBlock, /WlrLayershell\.layer:\s*WlrLayer\.Top/);
    assert.match(dismissBlock, /WlrLayershell\.keyboardFocus:\s*WlrKeyboardFocus\.None/, "must not steal Exclusive keyboard focus from win");
    assert.match(dismissBlock, /property:\s*"margins\.bottom";\s*value:\s*root\.dockPosition === "bottom" \? win\.height : 0/);
    assert.match(dismissBlock, /property:\s*"margins\.left";\s*value:\s*root\.dockPosition === "left" \? win\.width : 0/);
    assert.match(dismissBlock, /property:\s*"margins\.right";\s*value:\s*root\.dockPosition === "right" \? win\.width : 0/);
    assert.doesNotMatch(dismissBlock, /hideMode/, "click-outside dismiss must work even when hideMode === 'never'");

    const pressedMatch = /onPressed:\s*\{([\s\S]*?)\n                    \}/.exec(dismissBlock);
    assert.ok(pressedMatch, "dismissWin onPressed handler found");
    const closeMenuSrc = extractFn(dockQml, "closeMenu");

    const uiState = { menuItem: { key: "firefox" }, stackOpen: true };
    const ctx = vm.createContext({
        ui: {
            get menuItem() { return uiState.menuItem; },
            set menuItem(v) { uiState.menuItem = v; },
            get stackOpen() { return uiState.stackOpen; },
            closeMenu: () => { uiState.menuItem = null; },
        },
        root: { closeFolderStack: () => { uiState.stackOpen = false; } },
    });
    // Also verify closeMenu itself sets menuItem = null
    const cmCtx = vm.createContext({ menuItem: { key: "x" } });
    vm.runInContext(closeMenuSrc, cmCtx);
    cmCtx.closeMenu();
    assert.equal(cmCtx.menuItem, null, "ui.closeMenu() clears menuItem");

    vm.runInContext(`(function(){ ${pressedMatch[1]} })`, ctx)();
    assert.equal(uiState.menuItem, null, "outside press closes context menu immediately");
    assert.equal(uiState.stackOpen, false, "outside press closes folder stack immediately");
}

// ── 4. R2-PERF-007: Lazy URL-loading of SettingsWindow.qml via SettingsWindowHost.qml ──
{
    const dockCode = dockQml.replace(/^[ \t]*\/\/.*$/gm, "");
    assert.doesNotMatch(dockCode, /\bSettingsWindow\s*\{/, "MacDock.qml must not reference SettingsWindow type inline (eager compile)");
    const loaderBlock = extractBlock(dockQml, "LazyLoader {\n        id: prefsLoader");
    assert.doesNotMatch(loaderBlock, /source:|component:/, "prefsLoader must start without source or inline component");
    assert.match(dockQml, /readonly property var prefsWindow:\s*prefsLoader\.item \? prefsLoader\.item\.window : null/);

    // SettingsWindowHost.qml contract
    assert.match(hostQml, /\bScope\s*\{/);
    assert.match(hostQml, /winComp\.createObject\(host,\s*\{\s*dock:\s*d\s*\}\)/);
    assert.match(hostQml, /Component\.onDestruction:[\s\S]*window\.destroy\(\)/);

    // Execute openPrefs + host.ensure behavior in VM
    const openPrefsSrc = extractFn(dockQml, "openPrefs");
    const togglePrefsSrc = extractFn(dockQml, "togglePrefs");
    const ensureSrc = extractFn(hostQml, "ensure");

    let createdCount = 0;
    let wentTo = -1;
    let activated = 0;
    const fakeWin = {
        panes: [{ id: "general" }, { id: "dock" }],
        visible: false,
        go: (idx) => { wentTo = idx; },
        requestActivate: () => { activated++; },
    };
    const hostCtx = vm.createContext({
        host: null,
        dock: null,
        window: null,
        winComp: {
            createObject: (parent, props) => {
                createdCount++;
                assert.ok(props.dock, "SettingsWindow receives required dock property");
                return fakeWin;
            },
        },
    });
    hostCtx.host = hostCtx;
    vm.runInContext(ensureSrc, hostCtx);

    const prefsLoader = { source: "", active: false, item: null };
    const dockCtx = vm.createContext({
        settingsEnabled: true,
        darkMode: true,
        appearanceMode: "dark",
        bar: { darkMode: false, appearanceMode: "light" },
        Qt: { resolvedUrl: (u) => `file:///MacShell/${u}` },
        root: { ensureUserName: () => {} },
        prefsLoader,
        get prefsWindow() { return prefsLoader.item ? prefsLoader.item.window : null; },
    });
    Object.defineProperty(prefsLoader, "active", {
        get() { return this._active || false; },
        set(v) {
            this._active = v;
            if (v && this.source && !this.item) this.item = hostCtx;
        },
    });
    vm.runInContext(openPrefsSrc + "\n" + togglePrefsSrc, dockCtx);

    assert.equal(prefsLoader.source, "", "source is empty before first open");
    assert.equal(createdCount, 0, "SettingsWindow is not instantiated at startup");

    dockCtx.openPrefs("dock");
    assert.equal(prefsLoader.source, "file:///MacShell/SettingsWindowHost.qml");
    assert.equal(createdCount, 1);
    assert.equal(wentTo, 1);
    assert.equal(fakeWin.visible, true);
    assert.equal(activated, 1);

    // Toggle closes, second open reuses the existing instance
    dockCtx.togglePrefs("general");
    assert.equal(fakeWin.visible, false);
    dockCtx.togglePrefs("general");
    assert.equal(fakeWin.visible, true);
    assert.equal(wentTo, 0);
    assert.equal(createdCount, 1, "existing SettingsWindow instance is reused");
}

// ── 5. R2-PERF-009: scheduleRebuild() Qt.callLater coalescing ──
{
    const schedSrc = extractFn(dockQml, "scheduleRebuild");
    const flushSrc = extractFn(dockQml, "flushRebuild");

    let callLaterQueue = [];
    let rebuildCalls = 0;
    let reentrantScheduled = false;
    const ctx = vm.createContext({
        rebuildQueued: false,
        Qt: { callLater: (fn) => { callLaterQueue.push(fn); } },
        rebuild: () => {
            rebuildCalls++;
            if (rebuildCalls === 1 && reentrantScheduled) {
                reentrantScheduled = false;
                ctx.scheduleRebuild();
            }
        },
    });
    vm.runInContext(schedSrc + "\n" + flushSrc, ctx);

    // 56 synchronous startup bursts coalesce into 1 Qt.callLater and 1 rebuild()
    for (let i = 0; i < 56; i++) ctx.scheduleRebuild();
    assert.equal(callLaterQueue.length, 1, "56 bursts queue exactly 1 Qt.callLater");
    assert.equal(rebuildCalls, 0, "rebuild has not run synchronously during burst");

    // Re-entrant schedule during rebuild is NOT lost
    reentrantScheduled = true;
    callLaterQueue.shift()();
    assert.equal(rebuildCalls, 1, "first flush ran rebuild() once");
    assert.equal(callLaterQueue.length, 1, "re-entrant event during rebuild scheduled a follow-up");

    callLaterQueue.shift()();
    assert.equal(rebuildCalls, 2, "follow-up flush ran rebuild() once");
    assert.equal(ctx.rebuildQueued, false);

    // Wiring check: startup / toplevel / settings bursts go through scheduleRebuild()
    assert.match(dockQml, /target:\s*ToplevelManager\.toplevels\n\s*function onValuesChanged\(\)\s*\{\s*root\.scheduleRebuild\(\);/);
    assert.match(dockQml, /onShowTrashChanged:\s*\{\s*scheduleRebuild\(\);/);
    assert.match(dockQml, /onShowThumbsChanged:\s*scheduleRebuild\(\)/);
    assert.match(dockQml, /Component\.onCompleted:[\s\S]{0,200}scheduleRebuild\(\);/);
}

console.log("test_r2_wave2_dock_idle: all assertions passed");
