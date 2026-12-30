// Regression tests for known window-capture crash (wl_display invalid object) and wrong/stale frame bugs.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const gateJs = read("../MacShell/CaptureGate.js");
const safeCapQml = read("../MacShell/SafeCapture.qml");
const glassCapQml = read("../MacShell/GlassCapture.qml");
const shellQml = read("../MacShell/ShellMain.qml");
const dockQml = ["MacDock", "DockBackdrop", "DockDragOverlay"].map((f) => read(`../MacShell/${f}.qml`)).join("\n");
const thumbQml = read("../MacShell/DockThumb.qml");
const barQml = ["MacBar", "MacBarScreen", "WindowSwitcherWindow", "WallpaperPickerWindow", "OsdWindow", "SpotlightWindow"].map((f) => f === "MacBar" ? qmlSource("MacBar.qml") : read(`../MacShell/${f}.qml`)).join("\n");
const backdropQml = read("../MacShell/Backdrop.qml");
const backdropPoolQml = read("../MacShell/BackdropPool.qml");
const minFxQml = read("../MacShell/MinimizeFx.qml");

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

// 1. No bare ScreencopyView anywhere outside SafeCapture.qml
{
    const qmlFiles = readdirSync(new URL("../MacShell", import.meta.url)).filter((f) => f.endsWith(".qml"));
    for (const file of qmlFiles) {
        if (file === "SafeCapture.qml") continue;
        const src = read(`../MacShell/${file}`);
        assert.doesNotMatch(src, /\bScreencopyView\s*\{/, `${file} must not instantiate bare ScreencopyView`);
    }
}

// 2. Destruction-order invariants: no ScreencopyView destroyed while held !== null
{
    // Dock thumbnail graceMs must be strictly shorter than leaveMs + 30 (leaveTimer)
    const leaveMatch = dockQml.match(/readonly property int leaveMs:\s*(\d+)/);
    const svBlock = thumbQml.slice(thumbQml.indexOf("id: sv"));
    const graceMatch = svBlock.match(/graceMs:\s*(\d+)/);
    assert.ok(leaveMatch && graceMatch, "Expected leaveMs and sv.graceMs in DockThumb.qml");
    const leaveMs = Number(leaveMatch[1]);
    const svGraceMs = Number(graceMatch[1]);
    assert.ok(svGraceMs < leaveMs, `Dock thumbnail graceMs (${svGraceMs}) must be < leaveMs (${leaveMs})`);
    assert.match(svBlock, /cell\.closingWin \|\| cell\.leavingCell\)\s*\?\s*null\s*:\s*cell\.heldTl/);
    assert.match(svBlock, /healOnResize:\s*false/);

    // Both MacDock and MacBar drain backdrops before unloading Loader
    assert.match(dockQml, /id:\s*glassBackdrop\s*\n\s*active:\s*root\.backdropLoaded/);
    assert.match(dockQml, /property bool backdropDraining:\s*false/);
    assert.match(barQml, /id:\s*glassBackdrop\s*\n\s*active:\s*barRef\.backdropLoaded/);
    assert.match(barQml, /id:\s*swBackdrop\s*\n\s*active:\s*barRef\.backdropLoaded/);
    assert.match(barQml, /id:\s*wpBackdrop\s*\n\s*active:\s*barRef\.backdropLoaded/);
    assert.match(barQml, /id:\s*osdBackdrop\s*\n\s*active:\s*barRef\.backdropLoaded/);
    assert.match(barQml, /id:\s*spotBackdrop\s*\n\s*active:\s*barRef\.backdropLoaded/);
    assert.match(barQml, /property bool backdropDraining:\s*false/);

    // Sweep timers in both MacDock and MacBar refuse to remove a delegate whose capture is still held
    assert.match(dockQml, /id:\s*sweep[\s\S]{0,400}it\.cap\.held !== null/);
    // MacBar's backdrops share one window list per screen (BackdropPool): its sweep waits until no view holds the capture
    assert.match(backdropPoolQml, /id:\s*sweep[\s\S]{0,400}pool\.rowHeld\(q\)/);
    assert.match(backdropQml, /function holdsCapture\(q\)[^\n]*it\.cap\.held !== null/);

    // Overlay backdrops in MacBar stay detached while hidden and only capture overlapping windows
    assert.match(barQml, /id:\s*spotBackdrop[\s\S]{0,500}spotWin\.openish && !barRef\.gaming/);
    assert.match(barQml, /id:\s*spotBackdrop[\s\S]{0,500}(?:item|it)\.regionOnly = true/);
    assert.match(barQml, /id:\s*swBackdrop[\s\S]{0,500}(?:item|it)\.regionOnly = true/);
    assert.match(barQml, /id:\s*wpBackdrop[\s\S]{0,500}(?:item|it)\.regionOnly = true/);
    assert.match(barQml, /id:\s*osdBackdrop[\s\S]{0,500}(?:item|it)\.regionOnly = true/);

    // MacBar burst() typo fixed (opt-in with === "1", not running by default via === "0")
    assert.match(backdropQml, /function burst\(\)\s*\{\s*if \(Quickshell\.env\("MACSHELL_BURST"\) !== "1"/);

    // shell.qml barHold pauses on storm always and on churn only with MACSHELL_CHURNPAUSE=1, like glassHold (Item 546 BUG-010)
    assert.match(shellQml, /readonly property bool barHold:.*storm.*churn && Quickshell\.env\("MACSHELL_CHURNPAUSE"\) === "1"/);
    assert.match(shellQml, /readonly property bool glassHold:.*churn && Quickshell\.env\("MACSHELL_CHURNPAUSE"\) === "1"/);

    // MacDock glassRT respects glassHold/storm/churn
    assert.match(dockQml, /readonly property bool quiet:\s*root\.backdropDraining \|\| root\.glassHold/);

    // MinimizeFx disables resize heal
    assert.match(minFxQml, /healOnResize:\s*false/);
}

// 3. Wrong/stale frame invariants
{
    assert.match(glassCapQml, /readonly property bool hasContent:\s*cap\.hasContent === true && cap\.held !== null && cap\.held === cap\.want/);
    assert.match(glassCapQml, /visible:\s*on && glassCap\.keepValid/);
    assert.match(glassCapQml, /function onWantChanged\(\)[\s\S]{0,300}glassCap\.keepValid = false/);
    assert.match(dockQml, /readonly property bool thumbReady:\s*useThumb && !leavingCell && !closingWin && !!sv && sv\.hasContent === true && sv\.held !== null && sv\.held === sv\.want/);
    assert.match(dockQml, /id:\s*gsv\s*\n\s*visible:\s*tearGhost\.isWin && gsv\.hasContent === true && gsv\.held === gsv\.want/);
    assert.match(barQml, /id:\s*screenSnap[\s\S]{0,600}hold:\s*barRef\.captureHeld \|\| barRef\.captureQuiet \|\| barRef\.backdropDraining/);
    assert.match(barQml, /function onGlassClientsChanged\(\)\s*\{\s*screenSnap\.takenAt = 0; ui\.snapFresh = false;\s*\}/);
}

// 4. Behavioral test: CaptureGate.js storm detection and slot spacing
{
    let now = 10_000;
    const FakeDate = { now: () => now };
    const gateBody = gateJs.replace(/^\.pragma library\s*/, "") + "\nreturn { noteFail, recentFails, isStorm, slotDelay };";
    const gate = new Function("Date", gateBody)(FakeDate);

    assert.equal(gate.isStorm(), false);
    gate.noteFail();
    gate.noteFail();
    gate.noteFail();
    assert.equal(gate.isStorm(), false, "3 failures should not trigger storm yet");
    gate.noteFail();
    assert.equal(gate.isStorm(), true, "4th failure within window must trigger storm immediately");
    assert.equal(gate.recentFails(2000), 4);

    // Storm persists for STORM_HOLD_MS (1200ms) even if no new fails arrive
    now += 1000;
    assert.equal(gate.isStorm(), true);
    now += 1500;
    assert.equal(gate.isStorm(), false, "storm must clear after window and hold expire");

    // slotDelay spaces out bursts
    const d1 = gate.slotDelay();
    const d2 = gate.slotDelay();
    const d3 = gate.slotDelay();
    assert.equal(d1, 0);
    assert.ok(d2 >= 45, `expected second slot >= 45ms, got ${d2}`);
    assert.ok(d3 >= 90, `expected third slot >= 90ms, got ${d3}`);
}

// 4b. Property (b98ef7e): storm detection reacts to failure ORDERING in time, and slotDelay never
// promises a slot earlier than the previous one. The pre-b98ef7e CaptureGate had no storm logic at
// all (only a flat fail list), so loading `isStorm` from it throws and every case below fails.
{
    const freshGate = (startMs) => {
        const clock = { t: startMs };
        const FakeDate = { now: () => clock.t };
        const body = gateJs.replace(/^\.pragma library\s*/, "")
            + "\nreturn { noteFail, recentFails, isStorm, slotDelay };";
        const g = new Function("Date", body)(FakeDate);
        return { g, advance: (ms) => { clock.t += ms; } };
    };

    // invariant: with no failures, isStorm() is false and clears after a long gap
    {
        const { g, advance } = freshGate(1_000);
        assert.equal(g.isStorm(), false);
        g.noteFail(); g.noteFail(); g.noteFail();
        assert.equal(g.isStorm(), false, "3 fails must not storm");
        advance(2000 + 1200 + 1);
        assert.equal(g.isStorm(), false, "storm must clear after window+hold");
    }

    // invariant: the 4th fail WITHIN the 2000ms window flips the storm, and only then
    {
        const { g, advance } = freshGate(5_000);
        g.noteFail(); advance(1500);
        g.noteFail(); advance(300);
        g.noteFail();
        assert.equal(g.isStorm(), false, "3 spread within window still not 4");
        g.noteFail();
        assert.equal(g.isStorm(), true, "4th within window storms");
        assert.ok(g.recentFails(2000) >= 4);
        advance(1200 + 2000 + 2);
        assert.equal(g.isStorm(), false);
    }

    // invariant: slotDelay is monotonically non-decreasing relative to the previous slot
    {
        const { g } = freshGate(100);
        const marks = [];
        for (let i = 0; i < 20; i++) marks.push(g.slotDelay());
        for (let i = 1; i < marks.length; i++)
            assert.ok(marks[i] >= marks[i - 1], `slot ${i} (${marks[i]}) earlier than slot ${i - 1} (${marks[i - 1]})`);
    }
}

// 5. Behavioral test: shell.qml tlFor / tlSeed / tlPrune normalization & closingWins guard
{
    let now = 50_000;
    const FakeDate = { now: () => now };
    const tlSeedSpec = extractFn(shellQml, "tlSeed");
    const tlForSpec = extractFn(shellQml, "tlFor");
    const tlPruneSpec = extractFn(shellQml, "tlPrune");

    const tlA = { id: "A" };
    const tlB = { id: "B" };
    const Hyprland = {
        toplevels: {
            values: [
                { address: "0xAbC123", wayland: tlA },
                { address: "def456", wayland: tlB },
            ],
        },
    };
    const tlState = { ready: {}, last: 0, next: 0 };
    const closingWins = { def456: true };
    let armedCalls = 0;
    const Qt = { callLater: (fn) => { armedCalls++; fn(); } };
    const tlArm = () => {};

    const tlSeed = new Function("Hyprland", "tlState", "closingWins", "Date", tlSeedSpec.body);
    // tlFor looks the address up in tlIndex() (rebuilt per tlTick / toplevel-list generation, Item 546 PERF-005)
    const tlIndexSpec = extractFn(shellQml, "tlIndex");
    const tlIndexFn = new Function("Hyprland", "tlState", "tlTick", "tlGen", tlIndexSpec.body);
    let tlGen = 0;
    const tlForRaw = new Function(...tlForSpec.params, "Hyprland", "tlState", "closingWins", "Date", "Qt", "tlArm", "tlIndex", tlForSpec.body);
    const tlFor = (addr, H, st, cw, D, Q, arm) => tlForRaw(addr, H, st, cw, D, Q, arm, () => tlIndexFn(H, st, 0, tlGen));
    const tlPrune = new Function("Hyprland", "tlState", tlPruneSpec.body);

    tlSeed(Hyprland, tlState, closingWins, FakeDate);
    assert.ok(tlState.ready["abc123"] >= now + 220, "new window must wait >= 220ms before admission");
    assert.equal(tlState.ready["def456"], undefined, "closing window must never be seeded");

    // Closing window returns null regardless of 0x prefix or casing
    assert.equal(tlFor("0xDEF456", Hyprland, tlState, closingWins, FakeDate, Qt, tlArm), null);
    // Young window returns null and arms timer
    assert.equal(tlFor("0xABC123", Hyprland, tlState, closingWins, FakeDate, Qt, tlArm), null);
    assert.ok(armedCalls >= 1);

    // After admission delay, tlFor returns the wayland toplevel regardless of case/prefix
    now += 250;
    assert.equal(tlFor("abc123", Hyprland, tlState, closingWins, FakeDate, Qt, tlArm), tlA);

    // Once window disappears from Hyprland.toplevels, tlPrune removes normalized key
    Hyprland.toplevels.values = [];
    tlGen++;                                   // the toplevel model's valuesChanged
    assert.equal(tlFor("abc123", Hyprland, tlState, closingWins, FakeDate, Qt, tlArm), null, "a gone window must not come from a stale index");
    tlPrune(Hyprland, tlState);
    assert.equal(tlState.ready["abc123"], undefined);
}

// 6. Behavioral test: SafeCapture.qml attach() & recover() grace/storm safety
{
    let now = 100_000;
    const FakeDate = { now: () => now };
    const attachSpec = extractFn(safeCapQml, "attach");
    const recoverSpec = extractFn(safeCapQml, "recover");

    // attach() must wait graceMs when switching held -> different want while !ended, even if hadContent === true
    let attachInterval = -1;
    let attachRestarted = false;
    const st = {
        want: { id: 2 },
        held: { id: 1 },
        hadContent: true,
        ended: false,
        graceMs: 250,
        stagger: true,
        tries: 0,
    };
    const attachT = {
        set interval(v) { attachInterval = v; },
        restart() { attachRestarted = true; },
    };
    const Gate = { slotDelay: () => 0, noteFailCalls: 0, noteFail() { this.noteFailCalls++; } };
    const attach = new Function(
        "Gate", "attachT", "s", "alive",
        attachSpec.body.replace(/\b(want|held|ended|graceMs|stagger|tries|retiling)\b/g, "s.$1"),
    );
    attach(Gate, attachT, st, () => true);
    assert.equal(attachRestarted, true, "switching active captureSource must be delayed by graceMs");
    assert.equal(attachInterval, 250);
    assert.deepEqual(st.held, { id: 1 }, "held must not be overwritten synchronously");

    // stagger false (Mission Control's cards): the first attach skips the gate's slot, a rebuild (tries > 0) waits for it
    let slots = 0;
    const busyGate = { slotDelay: () => { slots++; return 45; } };
    const fresh = { want: { id: 3 }, held: null, ended: false, graceMs: 250, stagger: false, tries: 0 };
    attach(busyGate, attachT, fresh, () => true);
    assert.deepEqual(fresh.held, { id: 3 }, "unstaggered first attach must be immediate");
    assert.equal(slots, 0);
    attachRestarted = false;
    const rebuilt = { want: { id: 3 }, held: null, ended: false, graceMs: 250, stagger: false, tries: 1 };
    attach(busyGate, attachT, rebuilt, () => true);
    assert.equal(rebuilt.held, null, "a rebuild must keep the gate's stagger");
    assert.equal(slots, 1);
    assert.equal(attachInterval, 45);
    attachRestarted = false;
    const retiled = { ...fresh, held: null, retiling: true };
    attach(busyGate, attachT, retiled, () => true);
    assert.equal(retiled.held, null, "a new capture must wait while windows are laid out again");
    assert.equal(attachRestarted, true);

    // recover() must not double-count failures when ended === true, and must wait >= graceMs when !ended or recentSnap
    const rState = {
        want: { id: 1 },
        held: { id: 1 },
        reviving: false,
        dead: false,
        hold: false,
        tries: 0,
        maxTries: 3,
        ended: true,
        lastRebuild: 0,
        lastSnapAt: now - 500,
        graceMs: 250,
    };
    let reviveAInterval = -1;
    const reviveA = { set interval(v) { reviveAInterval = v; }, restart() {} };
    const wakeT = { restart() {} };
    const recover = new Function(
        ...recoverSpec.params,
        "Gate", "Date", "log", "wakeT", "reviveA", "s", "alive",
        recoverSpec.body.replace(
            /\b(want|held|reviving|dead|hold|tries|maxTries|ended|lastRebuild|lastSnapAt|graceMs)\b/g,
            "s.$1",
        ),
    );
    recover(true, Gate, FakeDate, () => {}, wakeT, reviveA, rState, () => true);
    assert.equal(Gate.noteFailCalls, 0, "recover() must not double-count when ended === true");
    assert.equal(reviveAInterval, 125);

    // Recent snap forces long grace period even when ended === true
    rState.reviving = false;
    rState.lastSnapAt = now - 20;
    recover(true, Gate, FakeDate, () => {}, wakeT, reviveA, rState, () => true);
    assert.equal(reviveAInterval, 400, "recent snap must get long grace period");

    // !ended notes failure once and uses >= 400ms grace
    rState.reviving = false;
    rState.ended = false;
    rState.lastSnapAt = 0;
    recover(false, Gate, FakeDate, () => {}, wakeT, reviveA, rState, () => true);
    assert.equal(Gate.noteFailCalls, 1);
    assert.equal(reviveAInterval, 400);
}

// 7. Item 543: Force Quit pauses captures before SIGKILL and SafeCapture refuses a dead toplevel
{
    // MacBar.forceQuitActive: closeQuietly (capture gate) first, kill -9 only in the callback afterwards
    const spec = extractFn(barQml, "forceQuitActive");
    let calls = [];
    let pending = null;
    const hub = { closeQuietly(fn) { calls.push("gate"); pending = fn; } };
    const Quickshell = { execDetached(cmd) { calls.push(cmd.join(" ")); } };
    const forceQuitActive = new Function(...spec.params, "hub", "Quickshell", spec.body);
    forceQuitActive({ pid: 4242 }, hub, Quickshell);
    assert.deepEqual(calls, ["gate"], "forceQuitActive must pause captures before killing");
    assert.equal(typeof pending, "function");
    pending();
    assert.deepEqual(calls, ["gate", "kill -9 4242"]);
    // without a hub it still kills immediately (no lost action)
    calls = [];
    forceQuitActive({ pid: 7 }, null, Quickshell);
    assert.deepEqual(calls, ["kill -9 7"]);
}

{
    // SystemDialogs.fqForceQuit: same gate-then-kill ordering
    const dialogsQml = read("../MacShell/SystemDialogs.qml");
    const spec = extractFn(dialogsQml, "fqForceQuit");
    let calls = [];
    let pending = null;
    const root = { hub: { closeQuietly(fn) { calls.push("gate"); pending = fn; } } };
    const Quickshell = { execDetached(cmd) { calls.push(cmd.join(" ")); } };
    const clearFqArm = () => calls.push("clear");
    const closeForceQuit = () => calls.push("close");
    const fqForceQuit = new Function(
        ...spec.params,
        "root", "Quickshell", "clearFqArm", "closeForceQuit", "fqConfirmArmed", "fqArmedKey", "fqArmedPid", "fqArmedName", "fqSelected",
        spec.body,
    );
    const apps = [{ key: "discord", pid: 777, name: "discord" }];
    fqForceQuit(apps, root, Quickshell, clearFqArm, closeForceQuit, true, "discord", 777, "discord", 0);
    assert.deepEqual(calls, ["clear", "close", "gate"], "Force Quit dialog must pause captures before killing");
    pending();
    assert.deepEqual(calls, ["clear", "close", "gate", "kill -9 777"]);
}

{
    // SafeCapture.alive: a toplevel no longer in ToplevelManager is dead, a screen and a live toplevel are alive
    const spec = extractFn(safeCapQml, "alive");
    const live = { wayland: { appId: "kitty" }, address: "0x111" };
    const dead = { wayland: { appId: "discord" }, address: "0x222" };
    const screen = { name: "DP-1", width: 1920 };
    const ToplevelManager = { toplevels: { values: [live] } };
    const alive = new Function(...spec.params, "ToplevelManager", spec.body);
    assert.equal(alive(live, ToplevelManager), true);
    assert.equal(alive(dead, ToplevelManager), false, "a toplevel that vanished must not be recaptured");
    assert.equal(alive(screen, ToplevelManager), true, "whole-screen captures are not toplevels");
    assert.equal(alive(null, ToplevelManager), false);

    // attach() refuses a dead toplevel (no new capture context on a dying object)
    const attachSpec = extractFn(safeCapQml, "attach");
    let attachRestarted = false;
    const attachT = { set interval(v) {}, restart() { attachRestarted = true; } };
    const Gate = { slotDelay: () => 0 };
    const st = { want: dead, held: null, ended: false, graceMs: 250, stagger: true, tries: 0 };
    const attach = new Function(
        "Gate", "attachT", "s", "alive",
        attachSpec.body.replace(/\b(want|held|ended|graceMs|stagger|tries|retiling)\b/g, "s.$1"),
    );
    attach(Gate, attachT, st, (t) => t !== dead);
    assert.equal(st.held, null, "attach must refuse a dead toplevel");
    assert.equal(attachRestarted, false, "no attach timer for a dead toplevel");

    // recover() on a dead toplevel waits out the grace, does not count a rebuild and does not attach
    const recoverSpec = extractFn(safeCapQml, "recover");
    let reviveInterval = -1, revived = false, logged = "";
    const reviveA = { set interval(v) { reviveInterval = v; }, restart() { revived = true; } };
    const wakeT = { restart() { throw new Error("must not give up on a dead window"); } };
    const rs = {
        want: dead, held: dead, reviving: false, dead: false, hold: false, tries: 0, maxTries: 3,
        ended: true, lastRebuild: 0, lastSnapAt: 0, graceMs: 250,
    };
    const recover = new Function(
        ...recoverSpec.params,
        "Gate", "Date", "log", "wakeT", "reviveA", "s", "alive",
        recoverSpec.body.replace(
            /\b(want|held|reviving|dead|hold|tries|maxTries|ended|lastRebuild|lastSnapAt|graceMs)\b/g,
            "s.$1",
        ),
    );
    recover(true, Gate, { now: () => 100_000 }, (m) => { logged = m; }, wakeT, reviveA, rs, (t) => t !== dead);
    assert.equal(revived, true, "dead toplevel still releases after the grace period");
    assert.equal(reviveInterval, 125);
    assert.equal(rs.tries, 0, "no rebuild counted for a dead toplevel");
    assert.match(logged, /want gone/);
}

{
    // A fullscreen or unmapped window: the stream stops at once, no frame may be requested, nothing is attached or rebuilt
    const binding = (name) => {
        const m = safeCapQml.match(new RegExp(`^\\s*(?:readonly property bool )?${name}: ([^\\n]+?)(?:\\s+//[^\\n]*)?$`, "m"));
        assert.ok(m, `missing binding ${name}`);
        return (s) => new Function("s", `with (s) { return (${m[1]}); }`)(s);
    };
    assert.match(safeCapQml, /^\s*captureSource: held$/m, "the capture may only follow the gated toplevel");
    const gone = binding("gone"), live = binding("live"), armed = binding("armed");
    const win = { fullscreen: false }, full = { fullscreen: true };
    const state = (want, up = true) => {
        const s = { want, held: want, wantLive: true, pulse: false, reviving: false, dead: false, hold: false, hasContent: true, alive: () => up };
        s.gone = gone(s);
        return s;
    };
    for (const [s, ok, what] of [[state(win), true, "window"], [state(full), false, "fullscreen window"], [state(win, false), false, "unmapped window"]]) {
        assert.equal(s.gone, !ok, what);
        assert.equal(live(s), ok, `live: ${what}`);
        assert.equal(armed(s), ok, `armed: ${what}`);
    }

    const fail = () => { throw new Error("must not touch the capture of a fullscreen window"); };
    const timer = { set interval(v) { fail(); }, restart: fail };
    const Gate = { slotDelay: fail, noteFail: fail, isStorm: fail };
    const run = (name, scope) => new Function("s", `with (s) { ${extractFn(safeCapQml, name).body} }`)(scope);
    const scope = { ...state(full), Gate, attachT: timer, reviveA: timer, wakeT: timer, log() {}, stagger: true, tries: 0, hadContent: true, ended: false, recover: fail };
    run("attach", { ...scope, held: null });
    run("recover", scope);
    run("lostPicture", scope);

    // going fullscreen cancels every pending rebuild and releases the source only after the grace period
    const at = safeCapQml.indexOf("onGoneChanged: {");
    const body = safeCapQml.slice(at + 16, safeCapQml.indexOf("\n    }", at));
    const stopped = [], started = [];
    const t = (n) => ({ stop: () => stopped.push(n), restart: () => started.push(n) });
    const g = { ...state(full), reviving: true, attachT: t("attachT"), rejoinT: t("rejoinT"), reviveA: t("reviveA"), reviveB: t("reviveB"), goneT: t("goneT") };
    new Function("s", `with (s) { ${body} }`)(g);
    assert.deepEqual(stopped.sort(), ["attachT", "rejoinT", "reviveA", "reviveB"]);
    assert.deepEqual(started, ["goneT"]);
    assert.equal(g.reviving, false);
    assert.equal(g.held, full, "a frame may still be in flight");
}

console.log("ok");
