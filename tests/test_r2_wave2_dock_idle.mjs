// Regression & behavioral tests for Item 549 R2-Wave 2 + R2-Wave 11 B2:
//   - R2-PERF-001 Option A: Dock real-time glass idle snap gating (!gw.overlap & tucked -> 0 periodic snaps, gw.overlap -> immediate wantLive)
//   - R2-PERF-001 B2 (R2-Wave 11): GlassCapture event-/motion-paced overlap capture (burst-on-change 60 fps -> idle cooldown <=0.5 Hz snap)
//   - R2-PERF-001 / R2-PERF-014: GlassCapture keepT single-tick guard, Opus keepT.restart() anti-starvation fix, deduplicated keepOk updates & zombie flatSrc FBO disabled
//   - R2-BUG-001: Deterministic click-outside dismissal (dismissWin complement layer, works with hideMode:"never" & WlrKeyboardFocus.Exclusive)
//   - R2-PERF-007: Lazy URL-loading of SettingsWindow.qml via SettingsWindowHost.qml (zero startup type reference / compile)
//   - R2-PERF-009: MacDock scheduleRebuild() Qt.callLater coalescing (burst -> 1 rebuild/frame, zero lost events)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const dockQml = ["MacDock", "DockBackdrop", "DockGlass"].map((f) => read(`MacShell/${f}.qml`)).join("\n");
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
    const scBlock = extractBlock(dockQml, "GlassCapture {\n                    id: sc");
    const glassOnExpr = /glassOn:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    const wantLiveExpr = /wantLive:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    const runningExpr = /running:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    assert.ok(glassOnExpr && wantLiveExpr && runningExpr, "GlassCapture bindings found in DockBackdrop.qml");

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

    // Resting Real-time Dock glass stays live behind overlapping windows; only fullscreen transitions are held
    const holdExpr = /hold:\s*([^\n]+)/.exec(scBlock)?.[1]?.trim();
    assert.ok(holdExpr, "GlassCapture hold binding found in MacDock.qml");
    assert.doesNotMatch(wantLiveExpr, /resting|hovered/, "resting Dock must not freeze Real-time glass updates");
    const evalFullscreen = ({ glassRT, canRun, overlap, tucked, fsHold }) => {
        const ctx = vm.createContext({
            root: { glassRT },
            ui: { tucked },
            gw: { overlap, fsHold, gone: false, closing: false },
            sc: { canRun, armed: true, wantLive: false },
            quiet: false,
            canRun,
        });
        const wantLive = vm.runInContext(`(${wantLiveExpr})`, ctx);
        const hold = vm.runInContext(`(${holdExpr})`, ctx);
        return { wantLive, hold };
    };
    assert.deepEqual(
        evalFullscreen({ glassRT: true, canRun: true, overlap: true, tucked: false, fsHold: false }),
        { wantLive: true, hold: false },
        "resting Real-time Dock glass keeps streaming behind overlapping windows",
    );
    assert.deepEqual(
        evalFullscreen({ glassRT: true, canRun: true, overlap: true, tucked: false, fsHold: true }),
        { wantLive: false, hold: true },
        "fullscreen transition hold suppresses new frames on the toggled window",
    );
    assert.match(scBlock, /want:\s*\([^\n]*!gw\.fsHold/);
    const hyprHandler = extractFn(dockQml, "handleDockHyprEvent");
    assert.match(hyprHandler, /if \(name === "fullscreen"\) \{ root\.fullscreenHold = true; fullscreenHoldT\.restart\(\); \}/,
        "raw fullscreen event arms the capture hold before foreign-toplevel state updates");

    // One-shot snaps on initial held attach and workspace return remain intact
    assert.match(scBlock, /onHeldChanged:\s*\{\s*if \(held !== null && sc\.canRun\) firstShot\.restart\(\);\s*\}/);
    assert.match(dockQml, /onGoneChanged:\s*if \(!gone && !sc\.wantLive && sc\.armed\) sc\.snap\(\)/);

    // R2-PERF-014: redundant flatSrc FBO disabled so it cannot double-render `bd` inside `flatRoot`
    const flatSrcBlock = extractBlock(dockQml, "ShaderEffectSource {\n        id: flatSrc");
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
            paceIdle: false,
            burstActive: false,
            idleSnapPending: false,
            idleSnapCount: 0,
            get streamLive() { return this.wantLive && (!this.paceIdle || this.burstActive); },
            keepOk: false,
            keepDue: false,
            keepValid: false,
            askedAt: 0,
        },
        get keepOk() { return ctx.glassCap.keepOk; },
        get wantLive() { return ctx.glassCap.wantLive; },
        get streamLive() { return ctx.glassCap.streamLive; },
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
    assert.equal(ctx.glassCap.keepOk && (ctx.glassCap.streamLive || ctx.glassCap.keepDue), false);

    // 400 ms later keepOk becomes true -> single refresh + clears stale keepDue (no extra 500 ms tick)
    now += 400;
    ctx.glassCap.keepOk = true;
    onKeepOkChanged();
    assert.equal(ctx.glassCap.keepValid, true);
    assert.equal(updates, 1);
    assert.equal(ctx.glassCap.keepDue, false, "stale keepDue cleared on keepOk refresh");

    // Stream stop (keepDue false -> true while keepT was already running at 2 Hz): restarts keepT once for clean 500 ms settle
    now = 20_000;
    ctx.keepT.running = true;
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, true);
    assert.equal(restarts, 1, "false -> true keepDue while keepT is running restarts keepT once");

    // Opus anti-starvation guard: rapid <500 ms snaps while keepDue is ALREADY true must NOT restart keepT
    now = 20_100;
    onLiveChanged();
    now = 20_300;
    onLiveChanged();
    assert.equal(restarts, 1, "rapid <500 ms snaps must not call keepT.restart() and starve keep copy");

    // First tick at +500 ms after start (only 200 ms after 20_300 snap): updates keep AND retains keepDue for late frame
    now = 20_500;
    onKeepTriggered();
    assert.equal(updates, 2, "keepT fires on schedule despite rapid snaps (no starvation)");
    assert.equal(ctx.glassCap.keepDue, true, "late snap keeps keepDue armed until its frame has landed");

    // Next tick after last snap (+485 ms after 20_300): updates keep and clears keepDue with jitter margin
    now = 20_785;
    onKeepTriggered();
    assert.equal(updates, 3);
    assert.equal(ctx.glassCap.keepDue, false, "single-shot keepDue cleared on first settled tick even with slight timer jitter");

    // Single isolated shot (keepDue false -> true, keepT starts via binding): clears on very first tick at +485 ms
    ctx.keepT.running = false;
    now = 30_000;
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, true);
    now = 30_485;
    onKeepTriggered();
    assert.equal(updates, 4);
    assert.equal(ctx.glassCap.keepDue, false, "isolated single-shot clears keepDue on first tick at +485 ms");

    // Periodic idleSnapPending skips redundant keepT wakes on snaps 1..3 when keepValid is true, refreshes on snap 4
    ctx.glassCap.keepValid = true;
    ctx.glassCap.idleSnapPending = true;
    ctx.glassCap.idleSnapCount = 1;
    now = 35_000;
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, false, "idleSnap #1 skips redundant keepT refresh when keepValid is already true");
    ctx.glassCap.idleSnapCount = 4;
    onLiveChanged();
    assert.equal(ctx.glassCap.keepDue, true, "idleSnap #4 refreshes keep copy periodically");
    ctx.glassCap.idleSnapPending = false;
}

// ── 2b. R2-Wave 11 B2: GlassCapture burst-on-change + idle cooldown & MacDock event pacing ──
{
    const initBurstMsMatch = /property int initialBurstMs:\s*(\d+)/.exec(glassCapQml);
    const burstMsMatch = /property int burstMs:\s*(\d+)/.exec(glassCapQml);
    const idleSnapMsMatch = /property int idleSnapMs:\s*(\d+)/.exec(glassCapQml);
    assert.ok(initBurstMsMatch && burstMsMatch && idleSnapMsMatch, "burst and idleSnap pacing properties declared in GlassCapture.qml");
    const initialBurstMs = Number(initBurstMsMatch[1]);
    const burstMs = Number(burstMsMatch[1]);
    const idleSnapMs = Number(idleSnapMsMatch[1]);
    assert.ok(initialBurstMs >= 150 && initialBurstMs <= 600, `initialBurstMs (${initialBurstMs}) must be within 150..600 ms`);
    assert.ok(burstMs >= 1200 && burstMs <= 1500, `burstMs (${burstMs}) must be within 1200..1500 ms`);
    assert.ok(idleSnapMs >= 2000 && idleSnapMs <= 3000, `idleSnapMs (${idleSnapMs}) must be within 2000..3000 ms (<=0.5 Hz)`);

    const streamLiveExpr = /readonly property bool streamLive:\s*([^\n]+)/.exec(glassCapQml)?.[1]?.trim();
    const idleSnapBlock = extractBlock(glassCapQml, "Timer {\n        id: idleSnapT");
    const idleIntervalExpr = /interval:\s*([\s\S]*?)\n        repeat:/.exec(idleSnapBlock)?.[1]?.trim();
    const idleRunningExpr = /running:\s*([\s\S]*?)\n        onTriggered:/.exec(idleSnapBlock)?.[1]?.trim();
    const burstBlock = extractBlock(glassCapQml, "Timer {\n        id: burstT");
    const burstTrigMatch = /onTriggered:\s*([^\n]+)/.exec(burstBlock);
    const triggerBurstSrc = extractFn(glassCapQml, "triggerBurst");
    assert.ok(streamLiveExpr && idleIntervalExpr && idleRunningExpr && burstTrigMatch, "B2 state machine declarations present in GlassCapture.qml");

    let bNow = 10_000;
    let burstRestarts = 0;
    let burstStops = 0;
    let burstInterval = initialBurstMs;
    const state = {
        paceIdle: false,
        wantLive: true,
        hold: false,
        settling: false,
        armed: true,
        burstActive: false,
        burstStartedAt: 0,
        idleSnapCount: 0,
        idleSnapMs,
        keepOk: true,
        keepDue: false,
    };
    const bCtx = vm.createContext({
        Date: { now: () => bNow },
        cap: { want: { id: "winA" } },
        burstT: {
            get interval() { return burstInterval; },
            set interval(v) { burstInterval = v; },
            restart: () => { burstRestarts++; },
            stop: () => { burstStops++; },
        },
        glassCap: state,
        initialBurstMs,
        burstMs,
        get paceIdle() { return state.paceIdle; },
        get wantLive() { return state.wantLive; },
        get hold() { return state.hold; },
        get burstActive() { return state.burstActive; },
        set burstActive(v) { state.burstActive = v; },
        get burstStartedAt() { return state.burstStartedAt; },
        set burstStartedAt(v) { state.burstStartedAt = v; },
        get idleSnapCount() { return state.idleSnapCount; },
        set idleSnapCount(v) { state.idleSnapCount = v; },
    });
    vm.runInContext(triggerBurstSrc, bCtx);
    const evalStreamLive = () => vm.runInContext(`(${streamLiveExpr})`, bCtx);
    const evalIdleSnapRunning = () => vm.runInContext(`(${idleRunningExpr})`, bCtx);
    const evalIdleSnapInterval = () => vm.runInContext(`(${idleIntervalExpr})`, bCtx);
    const fireBurstTimeout = () => vm.runInContext(`(function(){ ${burstTrigMatch[1]}; })`, bCtx)();

    // Default paceIdle === false (Backdrop.qml / test_glass_keep.py): full continuous live stream, idleSnapT off
    assert.equal(evalStreamLive(), true, "paceIdle:false preserves continuous streamLive");
    assert.equal(evalIdleSnapRunning(), false, "paceIdle:false never arms idleSnapT");

    // Dock overlap mode (paceIdle:true): first event starts 60 fps live burst immediately with initialBurstMs
    state.paceIdle = true;
    bCtx.triggerBurst();
    assert.equal(state.burstActive, true, "activity enters burstActive immediately");
    assert.equal(burstInterval, initialBurstMs, "isolated initial event uses short initialBurstMs");
    assert.equal(burstRestarts, 1);
    assert.equal(evalStreamLive(), true, "burstActive streams live immediately (0-frame freeze)");
    assert.equal(evalIdleSnapRunning(), false, "idleSnapT paused during active burst");

    // Same-ms synchronous binding cascade keeps initialBurstMs; sustained motion >=80 ms later escalates to burstMs (1.3 s)
    bCtx.triggerBurst();
    assert.equal(burstInterval, initialBurstMs, "same-ms binding cascade does not prematurely escalate to full motion burst");
    bNow += 120;
    bCtx.triggerBurst();
    assert.equal(burstInterval, burstMs, "sustained motion escalates to full 1.3 s smooth live burst");

    // Cooldown expires after burstMs -> drops live to false, arms low-rate idleSnapT, keepT stops once keepDue clears
    fireBurstTimeout();
    assert.equal(state.burstActive, false);
    assert.equal(evalStreamLive(), false, "cooldown stops 60 fps stream in static overlap-idle");
    assert.equal(evalIdleSnapRunning(), true, "static overlap-idle runs <=0.5 Hz idleSnapT");
    assert.equal(evalIdleSnapInterval(), idleSnapMs, "idle snaps come every idleSnapMs");
    state.idleSnapCount = 100;
    assert.equal(evalIdleSnapInterval(), idleSnapMs, "and do not get slower");
    assert.equal(evalIdleSnapRunning(), true, "nor stop: a still window can draw something new at any time, without an event");
    assert.equal(state.keepOk && (evalStreamLive() || state.keepDue), false, "keepT stays stopped in static overlap-idle");
    assert.equal(evalStreamLive(), false, "no live stream until the next activity");

    // Subsequent window drag / hover / focus event re-enters smooth 60 fps burst synchronously and restarts the count
    bNow += 5000;
    bCtx.triggerBurst();
    assert.equal(state.burstActive, true);
    assert.equal(state.idleSnapCount, 0, "new activity restarts the idle snap count");
    assert.equal(burstInterval, initialBurstMs);
    assert.equal(evalStreamLive(), true, "next event immediately restores 60 fps live stream");
    assert.equal(evalIdleSnapRunning(), false);
    fireBurstTimeout();
    assert.equal(evalIdleSnapRunning(), true, "after the next burst the idle snaps run again");
    bCtx.triggerBurst();

    // Hold or null want refuses burst
    state.burstActive = false;
    state.hold = true;
    bCtx.triggerBurst();
    assert.equal(state.burstActive, false, "hold blocks live burst");
    state.hold = false;
    bCtx.cap.want = null;
    bCtx.triggerBurst();
    assert.equal(state.burstActive, false, "null want blocks live burst");

    // SafeCapture binds to streamLive (not raw wantLive) and watches parent geometry for drag moves
    assert.match(glassCapQml, /SafeCapture\s*\{[\s\S]*?wantLive:\s*glassCap\.streamLive && !glassCap\.settling && !glassCap\.hold/);
    assert.match(glassCapQml, /Connections\s*\{\s*target:\s*glassCap\.parent[\s\S]*?function onXChanged\(\)\s*\{\s*glassCap\.triggerBurst\(\);\s*\}/);
    assert.match(glassCapQml, /id:\s*keepT[\s\S]*?triggeredOnStart:\s*glassCap\.streamLive[\s\S]*?running:\s*glassCap\.keepOk && \(glassCap\.streamLive \|\| glassCap\.keepDue\)/);

    // MacDock wiring: sc enables paceIdle and binds activityTick; event filter never loops on screencast/title
    const scBlock2 = extractBlock(dockQml, "GlassCapture {\n                    id: sc");
    assert.match(scBlock2, /paceIdle:\s*true/);
    assert.match(scBlock2, /activityTick:\s*root\.glassBurstTick \+ ui\.glassBurstTick/);

    // The idle shots never stop on their own, so the Dock must switch the capture off wherever its glass cannot be seen
    const wantLiveExpr = /\n\s*wantLive:\s*(root\.glassRT[\s\S]*?)\n\s*Timer \{/.exec(scBlock2)?.[1]?.trim();
    assert.ok(wantLiveExpr, "wantLive expression of the Dock capture");
    const dockWantsLive = (o = {}) => vm.runInNewContext(`(${wantLiveExpr})`, {
        root: { glassRT: o.glassRT ?? true, bar: o.noBar ? null : { screenFullscreen: o.fullscreen ?? {} } },
        ui: { tucked: o.tucked ?? false }, gw: { overlap: o.overlap ?? true, fsHold: o.fsHold ?? false },
        win: { scrName: "DP-1" }, canRun: o.canRun ?? true,
    });
    assert.equal(dockWantsLive(), true, "a window under the visible Dock is captured");
    assert.equal(dockWantsLive({ noBar: true }), true, "also without a menu bar");
    assert.equal(dockWantsLive({ fullscreen: { "DP-1": true } }), false, "nothing is captured under a fullscreen window");
    assert.equal(dockWantsLive({ fullscreen: { "DP-2": true } }), true, "fullscreen on another screen does not matter");
    assert.equal(dockWantsLive({ tucked: true }), false, "nothing for a hidden Dock");
    assert.equal(dockWantsLive({ overlap: false }), false, "nothing for a window beside the Dock");
    assert.equal(dockWantsLive({ fsHold: true }), false, "nothing during a fullscreen switch");
    assert.equal(dockWantsLive({ canRun: false }), false, "nothing while captures are on hold");

    const burstEvtSrc = extractFn(dockQml, "shouldBurstGlassForEvent");
    const evtCtx = vm.createContext({ lastBurstActiveAddr: "" });
    vm.runInContext(burstEvtSrc, evtCtx);
    const shouldBurst = evtCtx.shouldBurstGlassForEvent;
    for (const ev of ["openwindow", "closewindow", "movewindow", "movewindowv2", "workspace", "workspacev2",
                      "focusedmon", "fullscreen", "changefloatingmode", "openlayer"]) {
        assert.equal(shouldBurst(ev, ""), true, `event '${ev}' must wake Dock overlap burst`);
    }
    for (const ev of ["screencast", "screencastv2", "windowtitle", "windowtitlev2", "activewindow", "bell", ""]) {
        assert.equal(shouldBurst(ev, "kitty,spinner"), false, `event '${ev}' must NOT wake Dock overlap burst (no feedback/title loop)`);
    }
    // Opus Follow-up (1): activewindowv2 wakes ONLY on real address change, never on title-change re-emissions
    assert.equal(shouldBurst("activewindowv2", "55a1bc"), true, "focus change to new address wakes burst");
    assert.equal(shouldBurst("activewindowv2", "55a1bc"), false, "same address (title update) must NOT re-trigger burst");
    assert.equal(shouldBurst("activewindowv2", "0x55A1BC"), false, "normalized same address with 0x/upper must NOT re-trigger burst");
    assert.equal(shouldBurst("activewindowv2", "77d2ef"), true, "switching focus to another address wakes burst");
    assert.equal(shouldBurst("closewindow", "0x77D2EF"), true, "closing active window wakes burst and clears lastBurstActiveAddr");
    assert.equal(evtCtx.lastBurstActiveAddr, "", "closing active window resets lastBurstActiveAddr");
    assert.equal(shouldBurst("activewindowv2", "77d2ef"), true, "re-focusing cleared address wakes burst again");

    // PERF-021 handler signatures preserved while bd.sync() wakes ui.pokeGlass()
    assert.match(dockQml, /function onGlassClientsChanged\(\) \{ bd\.sync\(\); bd\.burst\(\); bd\.snapNear\(\); \}/);
    assert.match(dockQml, /function onMonDataChanged\(\) \{ bd\.sync\(\); bd\.snapNear\(\); \}/);
    assert.match(dockQml, /if \(bd\.lastCount >= 0\) ui\.pokeGlass\(\);/);

    // bumpGlassBurst / pokeGlass fire immediately at t=0 and coalesce rapid bursts within 150 ms
    let t = 1000;
    const bumpSrc = extractFn(dockQml, "bumpGlassBurst");
    const bDockCtx = vm.createContext({ Date: { now: () => t }, glassBurstTick: 0, lastGlassBurstMs: 0 });
    vm.runInContext(bumpSrc, bDockCtx);
    bDockCtx.bumpGlassBurst();
    assert.equal(bDockCtx.glassBurstTick, 1, "first event bumps glassBurstTick immediately");
    t = 1050;
    bDockCtx.bumpGlassBurst();
    assert.equal(bDockCtx.glassBurstTick, 1, "rapid burst within 150 ms is coalesced");
    t = 1150;
    bDockCtx.bumpGlassBurst();
    assert.equal(bDockCtx.glassBurstTick, 2, "event at +150 ms bumps again to keep burst alive");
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
    // untyped access: an `as SettingsWindowHost` cast compiles the host and SettingsWindow.qml at startup
    assert.doesNotMatch(dockCode, /\bas\s+SettingsWindowHost\b/, "MacDock.qml must not cast to SettingsWindowHost (eager compile)");
    assert.match(dockQml, /readonly property var prefsWindow:\s*\{\s*var host = root\.loaderItem\(prefsLoader\);\s*return host \? host\.window : null;\s*\}/);
    // a closed Settings window is unloaded after 45 s idle; reopening cancels the timer
    assert.match(dockQml, /onPrefsShownChanged:\s*if \(prefsShown\) prefsUnloadT\.stop\(\); else prefsUnloadT\.restart\(\)/);
    assert.match(dockQml, /Timer \{ id: prefsUnloadT; interval: 45000; onTriggered: if \(!root\.prefsShown\) prefsLoader\.active = false \}/);

    // SettingsWindowHost.qml contract
    assert.match(hostQml, /\bScope\s*\{/);
    assert.match(hostQml, /LazyLoader \{\s*id: winLoader\s*SettingsWindow \{ dock: host\.dock \}/, "SettingsWindowHost passes the required dock into SettingsWindow");
    assert.match(hostQml, /Component\.onDestruction: winLoader\.active = false/);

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
        dock: null,
        window: null,
        winLoader: {
            set active(v) {
                if (!v || hostCtx.window) return;
                createdCount++;
                assert.ok(hostCtx.dock, "SettingsWindow receives required dock property");
                hostCtx.window = fakeWin;
            },
        },
    });
    vm.runInContext(ensureSrc, hostCtx);

    const prefsLoader = { source: "", active: false, item: null };
    const dockCtx = vm.createContext({
        settingsEnabled: true,
        darkMode: true,
        appearanceMode: "dark",
        bar: { darkMode: false, appearanceMode: "light" },
        Qt: { resolvedUrl: (u) => `file:///MacShell/${u}` },
        root: { ensureUserName: () => {}, loaderItem: (ld) => ld ? ld.item : null },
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
    // QML-style `as Type` casts are not valid JS in the vm harness; strip them for the extracted function body
    const stripCasts = (src) => src.replace(/\(\s*([^()]+?)\s+as\s+[A-Za-z_][\w.]*\s*\)/g, "($1)");
    vm.runInContext(stripCasts(openPrefsSrc) + "\n" + stripCasts(togglePrefsSrc), dockCtx);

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

    // the idle prewarm only starts a hidden background build; an open during or after it uses that same window
    const calls = [];
    const winLoader = { set loading(v) { calls.push(`loading=${v}`); }, set active(v) { calls.push(`active=${v}`); } };
    const pre = vm.createContext({ dock: null, window: fakeWin, winLoader });
    vm.runInContext(ensureSrc + "\n" + extractFn(hostQml, "prewarm"), pre);
    fakeWin.visible = false;
    pre.prewarm({});
    pre.ensure({});
    assert.deepEqual(calls, ["loading=true", "active=true"]);
    assert.equal(fakeWin.visible, false, "neither shows the window by itself");

    // Quickshell builds the window of a host made in the same call only on the next turn: that open must not get lost
    const later = { host: { window: null, ensure() {} } };
    const lateCtx = vm.createContext({
        settingsEnabled: true, bar: null, prefsPending: "",
        Qt: { resolvedUrl: (u) => u, callLater: (fn) => fn() },
        root: { ensureUserName() {}, loaderItem: () => later.host, get prefsPending() { return lateCtx.prefsPending; }, openPrefs: (p) => lateCtx.openPrefs(p) },
        prefsLoader: { source: "", active: false },
        get prefsWindow() { return later.host.window; },
    });
    vm.runInContext(stripCasts(openPrefsSrc), lateCtx);
    const onWindow = /onPrefsWindowChanged: (.*)/.exec(dockQml)[1];
    lateCtx.openPrefs("dock");
    assert.equal(fakeWin.visible, false);
    wentTo = -1;
    later.host.window = fakeWin;
    vm.runInContext(onWindow, lateCtx);
    assert.equal(fakeWin.visible, true, "the open is made up for once the window exists");
    assert.equal(wentTo, 1, "on the pane that was asked for");
    fakeWin.visible = false;
    vm.runInContext(onWindow, lateCtx);
    assert.equal(fakeWin.visible, false, "a later prewarm does not open the window again");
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
