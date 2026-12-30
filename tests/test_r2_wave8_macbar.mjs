// Item 549 R2-Wave 8 (MacBar.qml, MenuBar.js, LiveTranscribePopover.qml):
//   1. R2-BUG-010 (E2E-BUG-003): post-commit pointerRefocus after frameSwapped + settle, cancelled on modal re-open, no loop
//   2. R2-BUG-014 / R2-PERF-008: mergeSettings runs once at startup (deduped) + FileView write coalescing / in-flight serialization
//   3. R2-PERF-005: MacBar Hyprland rawEvent handlers attach to shell.qml's pre-filtered hub (0 screencast wakeups) with standalone fallback
//   4. R2-PERF-004: infinite animations in MacBar.qml & LiveTranscribePopover.qml strictly gated on visibility & activity
//   node --test tests/test_r2_wave8_macbar.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const barSrc = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8") + "\n" + readFileSync(new URL("../MacShell/MacBarScreen.qml", import.meta.url), "utf8") + "\n" + readFileSync(new URL("../MacShell/BarLiveActivities.qml", import.meta.url), "utf8");
const mbSrc = readFileSync(new URL("../MacShell/MenuBar.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
const txSrc = readFileSync(new URL("../MacShell/LiveTranscribePopover.qml", import.meta.url), "utf8");
const shellSrc = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");

const MB = new Function(`${mbSrc}\nreturn { POINTER_REFOCUS_DISPATCH, shouldDispatchPostCommitRefocus, settingsMergeSig, normalizeAddr, shouldDismissOnHyprEvent, isFocusReturn, normalizeRightOrder, normalizeQuickPlaylists };`)();

function blockFrom(src, from) {
    const open = src.indexOf("{", from);
    assert.ok(open >= 0, "opening brace not found");
    let depth = 0, quote = null, esc = false;
    for (let i = open; i < src.length; i++) {
        const c = src[i];
        if (quote) {
            if (esc) esc = false;
            else if (c === "\\") esc = true;
            else if (c === quote) quote = null;
            continue;
        }
        if (c === '"' || c === "'") { quote = c; continue; }
        if (c === "{") depth++;
        else if (c === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error("unclosed block");
}

function extractFn(src, name, nth = 0) {
    const marker = `function ${name}(`;
    let at = -1;
    for (let k = 0; k <= nth; k++) {
        at = src.indexOf(marker, at + 1);
        assert.ok(at >= 0, `missing ${marker} #${k}`);
    }
    const pEnd = src.indexOf(")", at + marker.length);
    const params = src.slice(at + marker.length, pEnd)
        .split(",")
        .map((p) => p.trim().split(":")[0].trim())
        .filter(Boolean);
    return { params, body: blockFrom(src, pEnd) };
}

test("R2-BUG-010: post-commit pointerRefocus fires once after frameSwapped+settle, cancels on modal re-open, never loops", () => {
    // Pure gate helper in MenuBar.js
    assert.equal(MB.shouldDispatchPostCommitRefocus(true, false, 0, 28, 28), true);
    assert.equal(MB.shouldDispatchPostCommitRefocus(false, false, 0, 28, 28), false, "not pending");
    assert.equal(MB.shouldDispatchPostCommitRefocus(true, true, 0, 28, 28), false, "modal re-opened");
    assert.equal(MB.shouldDispatchPostCommitRefocus(true, false, 1, 28, 28), false, "resize lag still active");
    assert.equal(MB.shouldDispatchPostCommitRefocus(true, false, 0, 1440, 28), false, "layerH not yet shrunk");

    // Wiring in MacBar.qml
    assert.match(barSrc, /onModalOpenChanged:\s*if \(modalOpen\) (?:\{ )?win\.cancelPointerRefocusPostCommit\(\)/);
    assert.match(barSrc, /target:\s*win\.pointerRefocusWaitingSwap \? ui\.Window\.window : null/);
    const swapFn = extractFn(barSrc, "onFrameSwapped");
    const flushFn = extractFn(barSrc, "flushPointerRefocusPostCommit");
    assert.ok(!swapFn.body.includes(".update("), "onFrameSwapped must never call update() (no render loop)");
    assert.ok(!flushFn.body.includes(".update("), "flushPointerRefocusPostCommit must never call update() (no render loop)");

    // Behavioral simulation using the real QML function bodies from MacBar.qml
    const onAfterAnimating = extractFn(barSrc, "onAfterAnimating");
    const armFn = extractFn(barSrc, "armPointerRefocusPostCommit");
    const cancelFn = extractFn(barSrc, "cancelPointerRefocusPostCommit");

    function makeHarness() {
        const dispatches = [];
        let updates = 0;
        const settleT = { running: false, starts: 0, stops: 0, restart() { this.running = true; this.starts++; }, stop() { this.running = false; this.stops++; } };
        const fallbackT = { running: false, starts: 0, stops: 0, restart() { this.running = true; this.starts++; }, stop() { this.running = false; this.stops++; } };
        const w = { height: 1440, update() { updates++; } };
        const ui = { modalOpen: false, Window: { window: w } };
        const Hyprland = { dispatch(cmd) { dispatches.push(cmd); } };
        const win = {
            layerH: 1440,
            wantH: 28,
            layerLag: 3,
            lagFrames: 3,
            pointerRefocus: true,
            pointerRefocusWaitingSwap: false,
            pointerRefocusPending: false,
        };
        const bindWin = (fnSpec) => new Function(
            ...fnSpec.params, "win", "ui", "MenuBar", "Hyprland", "pointerRefocusSettleT", "pointerRefocusFallbackT",
            `with (win) { ${fnSpec.body} }`
        );
        const runArm = bindWin(armFn);
        const runCancel = bindWin(cancelFn);
        const runFlush = bindWin(flushFn);
        const runAfter = bindWin(onAfterAnimating);
        const runSwap = bindWin(swapFn);

        win.armPointerRefocusPostCommit = () => runArm(win, ui, MB, Hyprland, settleT, fallbackT);
        win.cancelPointerRefocusPostCommit = () => runCancel(win, ui, MB, Hyprland, settleT, fallbackT);
        win.flushPointerRefocusPostCommit = () => runFlush(win, ui, MB, Hyprland, settleT, fallbackT);

        return {
            win, ui, w, settleT, fallbackT, dispatches,
            get updates() { return updates; },
            afterAnimating: () => runAfter(win, ui, MB, Hyprland, settleT, fallbackT),
            frameSwapped: () => runSwap(win, ui, MB, Hyprland, settleT, fallbackT),
        };
    }

    // Scenario A: normal shrink -> lag steps -> frameSwapped -> settle -> post-commit dispatch, no further updates
    {
        const h = makeHarness();
        h.afterAnimating(); // resizes w.height = 28, resets lagFrames = 3
        assert.equal(h.w.height, 28);
        assert.equal(h.win.layerLag, 3);
        h.afterAnimating(); // 2
        h.afterAnimating(); // 1
        assert.equal(h.win.pointerRefocusWaitingSwap, false);
        h.afterAnimating(); // 0: sets layerH = 28, arms post-commit refocus
        assert.equal(h.win.layerH, 28);
        assert.equal(h.win.pointerRefocusWaitingSwap, true);
        assert.equal(h.win.pointerRefocusPending, true);
        assert.equal(h.fallbackT.running, true);
        const dispatchesBeforeSwap = h.dispatches.length;
        const updatesBeforeSwap = h.updates;

        // Frame carrying set_size(28) swaps
        h.frameSwapped();
        assert.equal(h.win.pointerRefocusWaitingSwap, false, "Connections target disconnects immediately after one swap");
        assert.equal(h.fallbackT.running, false, "fallback timer stopped on swap");
        assert.equal(h.settleT.running, true, "1-frame settle timer started after swap");
        assert.equal(h.updates, updatesBeforeSwap, "frameSwapped must not request another frame");

        // Settle timer fires -> single post-commit dispatch
        h.win.flushPointerRefocusPostCommit();
        assert.equal(h.dispatches.length, dispatchesBeforeSwap + 1);
        assert.equal(h.dispatches.at(-1), MB.POINTER_REFOCUS_DISPATCH);
        assert.equal(h.win.pointerRefocusPending, false);
        assert.equal(h.updates, updatesBeforeSwap, "post-commit flush must not request another frame");

        // Extra swaps / late timer fires are total no-ops
        h.frameSwapped();
        h.win.flushPointerRefocusPostCommit();
        assert.equal(h.dispatches.length, dispatchesBeforeSwap + 1, "no duplicate post-commit dispatch");
    }

    // Scenario B: modal re-opens before frameSwapped -> cancelled, 0 post-commit dispatches
    {
        const h = makeHarness();
        for (let i = 0; i < 4; i++) h.afterAnimating();
        const before = h.dispatches.length;
        h.ui.modalOpen = true;
        h.win.cancelPointerRefocusPostCommit();
        assert.equal(h.win.pointerRefocusWaitingSwap, false);
        assert.equal(h.win.pointerRefocusPending, false);
        assert.equal(h.fallbackT.running, false);
        h.frameSwapped();
        h.win.flushPointerRefocusPostCommit();
        assert.equal(h.dispatches.length, before, "re-opening modal suppresses post-commit dispatch");
    }

    // Scenario C: modal re-opens during the 16 ms settle window (after frameSwapped) -> cancelled, 0 post-commit dispatches
    {
        const h = makeHarness();
        for (let i = 0; i < 4; i++) h.afterAnimating();
        const before = h.dispatches.length;
        h.frameSwapped();
        assert.equal(h.settleT.running, true);
        h.ui.modalOpen = true;
        // Even if the timer callback raced before stop, flushPointerRefocusPostCommit re-checks modalOpen
        h.win.flushPointerRefocusPostCommit();
        assert.equal(h.dispatches.length, before, "modalOpen race during settle must not dispatch");
        assert.equal(h.win.pointerRefocusPending, false);
    }

    // Scenario D: headless / no frameSwapped -> fallback timer delivers post-commit dispatch once
    {
        const h = makeHarness();
        for (let i = 0; i < 4; i++) h.afterAnimating();
        const before = h.dispatches.length;
        assert.equal(h.fallbackT.running, true);
        h.win.flushPointerRefocusPostCommit();
        assert.equal(h.dispatches.length, before + 1);
        assert.equal(h.win.pointerRefocusWaitingSwap, false);
        assert.equal(h.win.pointerRefocusPending, false);
    }
});

test("R2-BUG-014 / R2-PERF-008: mergeSettings deduplicates startup load (1x) and coalesces FileView writes", () => {
    // 1. Fingerprint helper
    assert.notEqual(MB.settingsMergeSig("", "", false), "");
    assert.notEqual(MB.settingsMergeSig("", "", true), MB.settingsMergeSig("", "", false));
    assert.equal(MB.settingsMergeSig('{"darkMode":true}', '{"barStyle":"liquid"}', false),
                 MB.settingsMergeSig('{"darkMode":true}', '{"barStyle":"liquid"}', false));

    // 2. Real mergeSettings() from MacBar.qml runs exactly once at startup and skips dock keys overridden by bar
    const mergeSpec = extractFn(barSrc, "mergeSettings");
    const appliedCalls = [];
    let glassStarts = 0, inputApplies = 0;
    const root = {
        screenshotMigrated: false, screenshotDesktop: false, screenshotDir: "",
        dockLookText: JSON.stringify({ darkMode: false, accent: "#ff0000", fontFamily: "Inter", dockStyle: "blur" }),
        dockLookDone: false,
        barSettingsText: JSON.stringify({ darkMode: true, accent: "#0a84ff", barStyle: "liquid", ccMigGame: true, ccMigRec: true, ccMigTv: true }),
        barSettingsDone: false,
        barSettingsFailed: false,
        settingsMerged: false,
        settingsMergeSig: "",
        settingsMergeCount: 0,
        settingsReady: false,
        settingKeys: ["darkMode", "accent", "barStyle", "ccMigGame", "ccMigRec", "ccMigTv"],
        ccControls: ["focus", "record", "gaming", "tv"],
        ccMigGame: false, ccMigRec: false, ccMigTv: false,
        tvMode: false, tvModeScale: 2, tvModeDockIconSize: 80, tvModeSavedDesktop: null,
        focusProfiles: [], barRightOrder: [], barItemModes: [], trayBlocked: [],
        notifDnd: false, focusActiveId: "", barStyle: "liquid",
        applySettings(o, keys) {
            appliedCalls.push({ o, keys: keys.slice() });
            for (const k of keys) if (o[k] !== undefined) root[k] = o[k];
        },
        startGlass() { glassStarts++; },
        ensureTvModeDock() {},
    };
    const TvMode = { clampTvScale: (v) => v, clampTvDockIconSize: (v) => v, normalizeSaved: (v) => v };
    const FocusModes = { normalizeProfiles: (v) => v };
    const inputApplyT = { restart() { inputApplies++; } };
    const runMerge = new Function("root", "MenuBar", "TvMode", "FocusModes", "inputApplyT", `with (root) { ${mergeSpec.body} }`);

    // Only dock loaded so far -> no merge yet
    root.dockLookDone = true;
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.equal(root.settingsMergeCount, 0);
    assert.equal(root.settingsReady, false);

    // Bar finishes loading -> merge runs exactly once
    root.barSettingsDone = true;
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.equal(root.settingsMergeCount, 1);
    assert.equal(root.settingsReady, true);
    assert.equal(glassStarts, 1);
    assert.equal(inputApplies, 1);
    // Dock look pass must skip darkMode & accent because barSettingsText already overrides them, but keep fontFamily
    assert.ok(!appliedCalls[0].keys.includes("darkMode"), "overridden darkMode not applied twice");
    assert.ok(!appliedCalls[0].keys.includes("accent"), "overridden accent not applied twice");
    assert.ok(appliedCalls[0].keys.includes("fontFamily"), "non-overridden dock look key still inherited");
    assert.equal(root.barStyle, "liquid", "dockStyle=blur did not flip barStyle when barSettings specifies liquid");

    // Duplicate onLoaded call -> 0 extra merges
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.equal(root.settingsMergeCount, 1);
    assert.equal(appliedCalls.length, 2);

    // Even if settingsMerged were cleared with identical inputs, settingsMergeSig blocks redundant merge
    root.settingsMerged = false;
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.equal(root.settingsMergeCount, 1, "identical merge signature skips duplicate merge");
    assert.equal(root.settingsMerged, true);

    // An unreadable bar settings file keeps the default Control Center layout: no migration may add or move controls
    Object.assign(root, {
        settingsMerged: false, settingsReady: false, barSettingsText: "", barSettingsFailed: true,
        ccControls: ["focus"], ccMigGame: false, ccMigRec: false, ccMigTv: false,
    });
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.equal(root.settingsReady, true);
    assert.deepEqual(root.ccControls, ["focus"]);
    assert.deepEqual([root.ccMigGame, root.ccMigRec, root.ccMigTv], [true, true, true], "no migration on a later merge either");
    assert.equal(root.screenshotMigrated, true, "fresh install marks the screenshot migration done so a Desktop opt-in persists");

    // Old default config (Desktop, no custom folder, no migration flag) moves to the new Pictures/Screenshots default once
    Object.assign(root, {
        settingsMerged: false, settingsReady: false, barSettingsFailed: false,
        barSettingsText: JSON.stringify({ screenshotDesktop: true, screenshotDir: "", ccMigGame: true, ccMigRec: true, ccMigTv: true }),
        settingKeys: ["screenshotDesktop", "screenshotDir", "screenshotMigrated", "ccMigGame", "ccMigRec", "ccMigTv"],
        ccControls: ["focus", "record", "gaming", "tv"], screenshotMigrated: false,
        screenshotDesktop: false, screenshotDir: "",
    });
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.deepEqual([root.screenshotDesktop, root.screenshotDir, root.screenshotMigrated], [false, "", true]);

    // A saved Desktop opt-in with the migration flag stays on the Desktop
    Object.assign(root, {
        settingsMerged: false, settingsReady: false,
        barSettingsText: JSON.stringify({ screenshotDesktop: true, screenshotDir: "", screenshotMigrated: true, ccMigGame: true, ccMigRec: true, ccMigTv: true }),
        screenshotMigrated: true, screenshotDesktop: false, screenshotDir: "",
    });
    runMerge(root, MB, TvMode, FocusModes, inputApplyT);
    assert.deepEqual([root.screenshotDesktop, root.screenshotDir, root.screenshotMigrated], [true, "", true]);

    // 3. FileView write coalescing + in-flight serialization
    const storeAt = barSrc.search(/id:\s*store\b/);
    assert.ok(storeAt >= 0, "MacBar.qml must declare FileView { id: store }");
    const storeBlock = blockFrom(barSrc, barSrc.lastIndexOf("FileView", storeAt));
    assert.match(storeBlock, /atomicWrites:\s*true/);
    assert.match(storeBlock, /onSaved:\s*root\.finishSettingsWrite\(\)/);
    assert.match(storeBlock, /onSaveFailed:\s*root\.finishSettingsWrite\(\)/);

    const queueSpec = extractFn(barSrc, "queueSettingsWrite");
    const flushSpec = extractFn(barSrc, "flushSettingsWrite");
    const finishSpec = extractFn(barSrc, "finishSettingsWrite");
    const saveSpec = extractFn(barSrc, "saveSettings");

    const laterQueue = [];
    const written = [];
    const guardT = { running: false, restart() { this.running = true; }, stop() { this.running = false; } };
    const Qt = { callLater(fn) { laterQueue.push(fn); } };
    const store = { setText(s) { written.push(s); } };
    const wRoot = {
        settingKeys: ["barHeight", "accent"],
        barHeight: 28,
        accent: "#0a84ff",
        lastSavedSettings: "",
        settingsBlocked: false,
        saveWaiting: false,
        storeWritePending: "",
        storeWriteScheduled: false,
        storeWriteInFlight: false,
    };
    const bindW = (spec) => new Function(...spec.params, "root", "Qt", "store", "storeWriteGuardT", `with (root) { ${spec.body} }`);
    const qFn = bindW(queueSpec);
    const fFn = bindW(flushSpec);
    const doneFn = bindW(finishSpec);
    const sFn = bindW(saveSpec);
    wRoot.queueSettingsWrite = (s) => qFn(s, wRoot, Qt, store, guardT);
    wRoot.flushSettingsWrite = () => fFn(wRoot, Qt, store, guardT);
    wRoot.finishSettingsWrite = () => doneFn(wRoot, Qt, store, guardT);
    wRoot.saveSettings = () => sFn(wRoot, Qt, store, guardT);

    // Rapid saves in the same tick coalesce into ONE Qt.callLater -> ONE store.setText with latest JSON
    wRoot.barHeight = 30;
    wRoot.saveSettings();
    wRoot.barHeight = 32;
    wRoot.saveSettings();
    assert.equal(written.length, 0, "writes wait for Qt.callLater coalescing");
    assert.equal(laterQueue.length, 1, "only one flush scheduled for burst");
    laterQueue.shift()();
    assert.equal(written.length, 1);
    assert.equal(JSON.parse(written[0]).barHeight, 32);
    assert.equal(wRoot.storeWriteInFlight, true);

    // Rapid saves arriving while the first write is still in flight MUST NOT call store.setText (no dropped op)
    wRoot.barHeight = 34;
    wRoot.saveSettings();
    wRoot.barHeight = 36;
    wRoot.saveSettings();
    assert.equal(written.length, 1, "in-flight FileView write is never interrupted/dropped");
    assert.equal(laterQueue.length, 0, "no flush scheduled while in flight");

    // Once FileView emits onSaved -> finishSettingsWrite schedules the coalesced pending write
    wRoot.finishSettingsWrite();
    assert.equal(wRoot.storeWriteInFlight, false);
    assert.equal(laterQueue.length, 1);
    laterQueue.shift()();
    assert.equal(written.length, 2);
    assert.equal(JSON.parse(written[1]).barHeight, 36, "only the latest coalesced payload is written");
    wRoot.finishSettingsWrite();
    assert.equal(laterQueue.length, 0);
    assert.equal(guardT.running, false);
});

test("R2-PERF-005: MacBar connects to shell.qml central hub (0 idle screencast wakeups) with standalone fallback", () => {
    assert.match(barSrc, /readonly property bool hasHyprHub:\s*!!\(hub && hub\.hyprRawEvent\)/);

    // Zero unconditional `target: Hyprland` Connections remain in MacBar.qml
    const uncondHypr = barSrc.match(/Connections\s*\{\s*\n\s*target:\s*Hyprland\b/g) || [];
    assert.equal(uncondHypr.length, 0, "MacBar.qml must have no unconditional target: Hyprland Connections");

    // All 4 hub consumers exist and use hub signals; all 4 fallbacks are gated on !root.hasHyprHub
    assert.match(barSrc, /target:\s*root\.hasHyprHub \? root\.hub : null\s*\n\s*function onHyprRawEvent\(name, data\) \{ root\.handleKbHyprEvent/);
    assert.match(barSrc, /target:\s*root\.hasHyprHub \? root\.hub : null\s*\n\s*function onHyprWindowEvent\(name, data\) \{ root\.handleCoverHyprEvent/);
    assert.match(barSrc, /target:\s*root\.hasHyprHub \? root\.hub : null\s*\n\s*function onHyprRawEvent\(name, data\) \{ root\.handleGameHyprEvent/);
    assert.match(barSrc, /target:\s*\(ui\.modalOpen && barRef\.hasHyprHub\) \? barRef\.hub : null\s*\n\s*function onHyprRawEvent\(name, data\) \{ ui\.handleDismissHyprEvent/);

    const fallbackConns = barSrc.match(/target:\s*(?:root\.hasHyprHub \? null : Hyprland|\(ui\.modalOpen && !barRef\.hasHyprHub\) \? Hyprland : null)/g) || [];
    assert.equal(fallbackConns.length, 4, "all 4 Hyprland listeners have standalone fallbacks gated by !hasHyprHub");

    // End-to-end simulation: shell.qml central onRawEvent -> MacBar hub consumers
    const shellRaw = extractFn(shellSrc, "onRawEvent");
    const kbSpec = extractFn(barSrc, "handleKbHyprEvent");
    const coverSpec = extractFn(barSrc, "handleCoverHyprEvent");
    const gameSpec = extractFn(barSrc, "handleGameHyprEvent");
    const dismissSpec = extractFn(barSrc, "handleDismissHyprEvent");

    let wakes = 0, coverRestarts = 0, gameRestarts = 0, kbRestarts = 0, ruleReloads = 0, activeRefreshes = 0;
    const kbSet = [];
    const root = {
        gameActiveAddr: null,
        lastWindowAddr: "",
        kbSetActive(l) { kbSet.push(l); },
        refreshKeyboardLayout() {},
        refreshActive() { activeRefreshes++; },
    };
    const ui = { modalOpen: false, pop: "", popOrigin: "0xabc" };
    const kbEventRefresh = { restart() { kbRestarts++; } };
    const barRuleReload = { restart() { ruleReloads++; } };
    const coverDelay = { restart() { coverRestarts++; } };
    const gameProbeDelay = { restart() { gameRestarts++; } };

    const handleKb = new Function(...kbSpec.params, "root", "kbEventRefresh", "barRuleReload", kbSpec.body);
    const handleCover = new Function(...coverSpec.params, "coverDelay", coverSpec.body);
    const handleGame = new Function(...gameSpec.params, "root", "MenuBar", "gameProbeDelay", gameSpec.body);
    const handleDismiss = new Function(...dismissSpec.params, "ui", "MenuBar", dismissSpec.body);

    const sharedHub = {
        churn: false, closingWins: {}, pendingMinimize: {}, minimizedInfo: {}, minimizedOrder: [],
        decorWantsGeo: false, lastActive: "", minimizeFx: null,
        normAddr: (a) => String(a || ""),
        refreshGeo() {}, geoSettle() {}, kickGeo() {}, onRawEvent() {},
        hyprRawEvent(n, d) {
            wakes++;
            handleKb(n, d, root, kbEventRefresh, barRuleReload);
            handleGame(n, d, root, MB, gameProbeDelay);
            if (ui.modalOpen) handleDismiss(n, d, ui, MB);
        },
        hyprActiveWindow() {},
        hyprWorkspaceEvent(n, d) { wakes++; handleCover(n, coverDelay); },
        hyprWindowEvent(n, d) { wakes++; handleCover(n, coverDelay); },
    };
    const noopT = { restart() {} };
    const shellDispatch = new Function(...shellRaw.params, "sharedHub", "Hyprland", "churnRelease", "closingForget",
        "decorSync", "wpKick", "geoCool", "tlDebounce", "overlayRuleReload", shellRaw.body);
    const fire = (name, data = "") => shellDispatch({ name, data }, sharedHub, {}, noopT, noopT, noopT, noopT, noopT, noopT, noopT);

    // Idle screencast/screencastv2 events wake MacBar 0 times
    fire("screencast", "1,0");
    fire("screencastv2", "1,0,DP-1");
    assert.equal(wakes, 0, "MacBar receives 0 wakeups on screencast/screencastv2");
    assert.equal(coverRestarts + gameRestarts + kbRestarts + ruleReloads, 0);

    // Real events route cleanly to each MacBar handler
    fire("activelayout", "at-translated-set-2-keyboard,German");
    assert.deepEqual(kbSet, ["German"]);
    assert.equal(kbRestarts, 1);

    fire("configreloaded", "");
    assert.equal(ruleReloads, 1);

    fire("openwindow", "0x123,1,kitty,Terminal");
    assert.equal(coverRestarts, 1);

    fire("activewindowv2", "0xdeadbeef");
    assert.equal(root.gameActiveAddr, "0xdeadbeef");
    assert.equal(root.lastWindowAddr, "0xdeadbeef");
    assert.equal(activeRefreshes, 1);
    assert.equal(gameRestarts, 1);

    // Modal dismiss only active while modalOpen, ignores focus return to popOrigin, closes on other window
    ui.modalOpen = true;
    ui.pop = "cc";
    ui.popOrigin = "0xdeadbeef";
    fire("activewindowv2", "deadbeef");
    assert.equal(ui.pop, "cc", "focus return to origin keeps modal open");
    fire("activewindowv2", "0xcafebabe");
    assert.equal(ui.pop, "", "focus to another window closes modal");
});

test("R2-PERF-004: all infinite animations in MacBar.qml and LiveTranscribePopover.qml are strictly gated on visibility & activity", () => {
    // Extract every SequentialAnimation block with loops: Animation.Infinite in both files
    for (const [label, src] of [["MacBar.qml", barSrc], ["LiveTranscribePopover.qml", txSrc]]) {
        for (const m of src.matchAll(/SequentialAnimation\s+on\s+\w+\s*\{([\s\S]*?)\n\s*\}/g)) {
            if (!m[1].includes("Animation.Infinite")) continue;
            const runLine = m[1].match(/running:\s*([^\n]+)/);
            assert.ok(runLine, `${label}: infinite animation must declare running:`);
            assert.match(runLine[1], /\.visible\b/, `${label}: infinite animation running: must check item visibility (${runLine[1]})`);
        }
    }

    // The Live Activities pills share one slow Timer: any QML animation there draws the bar at the monitor's refresh rate
    const actSrc = readFileSync(new URL("../MacShell/BarLiveActivities.qml", import.meta.url), "utf8");
    assert.doesNotMatch(actSrc, /\bBehavior\b|Animation\b|Animator\b/, "BarLiveActivities.qml must not animate");
    assert.match(actSrc, /Timer \{ interval: liveActBtn\.beatMs; repeat: true; running: liveActBtn\.beating;/);
    assert.ok(Number(actSrc.match(/property int beatMs:\s*(\d+)/)?.[1]) >= 125, "at most 8 beats a second");
    const beatingExpr = actSrc.match(/readonly property bool beating:\s*([^\n]+)/)?.[1];
    const animActiveExpr = actSrc.match(/readonly property bool animActive:\s*([^\n]+)/)?.[1];
    assert.ok(beatingExpr && animActiveExpr, "beating and animActive found");

    const evalAct = (over = {}) => {
        const st = {
            visible: true,
            activities: [{ pulse: false }, { pulse: true }],
            actPulse: true,
            win: { visible: true, barShown: true, scrName: "DP-1" },
            rightRow: { over: { liveActivity: false } },
            ui: { pop: "" },
            barRef: { reduceMotion: false, gaming: false, screenFullscreen: {} },
            ...over,
        };
        const beating = new Function("visible", "activities", "win", "rightRow", "barRef", "ui",
            `return !!(${beatingExpr});`)(st.visible, st.activities, st.win, st.rightRow, st.barRef, st.ui);
        const animActive = new Function("liveActBtn", "actPulse", `return !!(${animActiveExpr});`)({ beating }, st.actPulse);
        return { beating, animActive };
    };
    const on = { beating: true, animActive: true }, off = { beating: false, animActive: false };
    const bar = { reduceMotion: false, gaming: false, screenFullscreen: {} };

    assert.deepEqual(evalAct(), on);
    // a pill that does not pulse stays still next to one that does
    assert.deepEqual(evalAct({ actPulse: false }), { beating: true, animActive: false });
    // Idle / hidden / occluded / overflowed-closed / reduceMotion / gaming / fullscreen -> no beat
    for (const [desc, over] of [
        ["idle (no pulsing activity)", { activities: [{ pulse: false }], actPulse: false }],
        ["liveActBtn invisible", { visible: false }],
        ["window invisible", { win: { visible: false, barShown: true, scrName: "DP-1" } }],
        ["bar auto-hidden", { win: { visible: true, barShown: false, scrName: "DP-1" } }],
        ["overflowed with closed overflowPop", { rightRow: { over: { liveActivity: true } } }],
        ["reduceMotion", { barRef: { ...bar, reduceMotion: true } }],
        ["gaming mode", { barRef: { ...bar, gaming: true } }],
        ["fullscreen window on this screen", { barRef: { ...bar, screenFullscreen: { "DP-1": true } } }],
    ]) {
        assert.deepEqual(evalAct(over), off, `MacBar ${desc}: the pill must stand still`);
    }
    // Overflowed with open overflowPop, or fullscreen on another screen only -> allowed to pulse
    assert.deepEqual(evalAct({ rightRow: { over: { liveActivity: true } }, ui: { pop: "overflow" } }), on);
    assert.deepEqual(evalAct({ barRef: { ...bar, screenFullscreen: { "DP-1": false, "DP-2": true } } }), on);

    // Evaluate real LiveTranscribePopover.qml running expression
    const txRunExpr = txSrc.match(/id:\s*txBar[\s\S]*?SequentialAnimation on height \{\s*\n\s*running:\s*([^\n]+)/)?.[1];
    assert.ok(txRunExpr, "LiveTranscribePopover.qml txBar running expression found");
    const evalTx = (over = {}) => {
        const barRef = over.barRef !== undefined ? over.barRef : { reduceMotion: over.reduceMotion ?? false, gaming: over.gaming ?? false };
        const txBar = { visible: over.barVisible ?? true };
        const txPop = {
            visible: over.popVisible ?? true,
            latchOn: over.latchOn ?? true,
            recording: !!barRef && (over.recording ?? true),
        };
        return new Function("txBar", "txPop", "barRef", `return !!(${txRunExpr});`)(txBar, txPop, barRef);
    };

    assert.equal(evalTx(), true, "active open visible recording popover animates");
    assert.equal(evalTx({ recording: false }), false, "idle popover: 0 animations");
    assert.equal(evalTx({ latchOn: false }), false, "closed latch: 0 animations");
    assert.equal(evalTx({ popVisible: false }), false, "invisible popover: 0 animations");
    assert.equal(evalTx({ barVisible: false }), false, "invisible bar item: 0 animations");
    assert.equal(evalTx({ reduceMotion: true }), false, "reduceMotion: 0 animations");
    assert.equal(evalTx({ gaming: true }), false, "gaming mode: 0 animations");
    assert.equal(evalTx({ barRef: null }), false, "null barRef: safe false");
});

test("Qt6 QML compatibility: no Object.fromEntries or Process.NormalExit in modified files", () => {
    for (const [name, src] of [["MacBar.qml", barSrc], ["MenuBar.js", mbSrc], ["LiveTranscribePopover.qml", txSrc]]) {
        assert.doesNotMatch(src, /\bObject\.fromEntries\b/, `${name} must not use Object.fromEntries`);
        assert.doesNotMatch(src, /\bProcess\.NormalExit\b/, `${name} must not use Process.NormalExit`);
    }
});
