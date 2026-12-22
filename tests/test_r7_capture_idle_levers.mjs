import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const dockGlass = read("../MacShell/DockGlass.qml");
const dockBackdrop = read("../MacShell/DockBackdrop.qml");
const glassCapture = read("../MacShell/GlassCapture.qml");

const fboBlock = dockGlass.match(/readonly property bool fboLive:[\s\S]*?\n\s*onFboLiveChanged/);
assert.ok(fboBlock, "DockGlass.fboLive not found");
const fboExpr = fboBlock[0].slice("readonly property bool fboLive:".length).split("\n    onFboLiveChanged")[0].trim();
const evalFbo = (s) => vm.runInNewContext(`(${fboExpr})`, {
    ui: { tucked: s.tucked ?? false, menuOpen: s.menuOpen ?? false, active: s.active ?? false, strength: s.strength ?? 0, glassWindows: s.glassWindows ?? 0 },
    root: { glassRT: s.glassRT ?? false, glassLive: s.glassLive ?? false, bar: null },
    hh: { hovered: s.hovered ?? false },
    fboBurst: { running: s.fboBurst ?? false },
    capBurst: { running: s.capBurst ?? false },
    snapBurst: { running: s.snapBurst ?? false },
});

// Real-time glass off: a static overlapping window must not keep the FBO live forever (idle saving).
assert.equal(evalFbo({ glassRT: false, glassWindows: 1 }), false, "RT off idle overlap must hold the last frame");
assert.equal(evalFbo({ glassRT: false, glassWindows: 0 }), false);
assert.equal(evalFbo({ glassRT: false, glassWindows: 1, capBurst: true }), true, "capture burst keeps the FBO live");
// Each 1 Hz snap pulses the FBO live so the new frame is rendered, then returns to idle.
assert.equal(evalFbo({ glassRT: false, glassWindows: 1, snapBurst: true }), true, "an idle 1 Hz snap must make the FBO live");
assert.equal(evalFbo({ glassRT: false, glassWindows: 0, snapBurst: true }), false, "no overlapping window, no FBO pulse");
assert.equal(evalFbo({ glassRT: false, glassWindows: 1, snapBurst: true, tucked: true }), false);
assert.equal(evalFbo({ glassRT: false, glassWindows: 1, snapBurst: true, menuOpen: true }), false);
// Real-time glass on: bursts still cover streaming, no permanent live just because a window overlaps.
assert.equal(evalFbo({ glassRT: true, glassWindows: 1 }), false);
assert.equal(evalFbo({ glassRT: true, glassWindows: 1, capBurst: true }), true);
assert.equal(evalFbo({ glassRT: true, glassWindows: 1, active: true }), true);
assert.equal(evalFbo({ glassRT: false, glassWindows: 1, hovered: true }), true);

// GlassCapture emits snapped() for a real single-shot request, and not while held/retiling.
const snapFn = glassCapture.match(/function snap\(\) \{[\s\S]*?\n    \}/);
assert.ok(snapFn, "GlassCapture.snap() not found");
assert.match(glassCapture, /signal snapped\(\)/);
{
    let hits = 0, snaps = 0, state = { settling: false, hold: false, retiling: false, snapAfterRetile: false };
    const ctx = vm.createContext({
        cap: { armed: true, snap: () => { snaps++; } },
        get settling() { return state.settling; },
        get hold() { return state.hold; },
        get retiling() { return state.retiling; },
        set snapAfterRetile(v) { state.snapAfterRetile = v; },
        snapped: () => { hits++; },
    });
    const snap = vm.runInContext(`(function(){ ${snapFn[0].slice(snapFn[0].indexOf("{") + 1, -1)} })`, ctx);
    snap();
    assert.deepEqual([snaps, hits], [1, 1], "armed snap requests a frame and notifies DockGlass");
    state.hold = true;
    snap();
    assert.deepEqual([snaps, hits], [1, 1], "held capture must not request or pulse");
    state.hold = false;
    state.retiling = true;
    snap();
    assert.deepEqual([snaps, hits, state.snapAfterRetile], [1, 1, true], "retiling defers the snap");
}

// The delegate forwards each snap to DockBackdrop, and DockGlass pulses snapBurst on that tick.
assert.match(dockBackdrop, /property int glassSnapTick: 0/);
const snappedHandler = dockBackdrop.match(/id: sc[\s\S]*?onSnapped:\s*([^\n]+)/);
assert.ok(snappedHandler, "DockBackdrop sc onSnapped handler not found");
{
    const ctx = vm.createContext({ flatRoot: { glassSnapTick: 0 }, bd: {} });
    vm.runInContext(`(() => { ${snappedHandler[1]} })()`, ctx);
    assert.equal(ctx.flatRoot.glassSnapTick, 1, "a snap increments the DockBackdrop tick the DockGlass Connections listens to");
}
assert.match(dockGlass, /Timer \{ id: snapBurst; interval: 250 \}/);
const snapHandler = dockGlass.match(/function onGlassSnapTickChanged\(\) \{[\s\S]*?\n        \}/);
assert.ok(snapHandler, "DockGlass onGlassSnapTickChanged handler not found");
{
    let restarts = 0;
    const ctx = vm.createContext({
        ui: { glassWindows: 1, tucked: false, menuOpen: false },
        snapBurst: { restart: () => { restarts++; } },
    });
    const handler = vm.runInContext(`(function(){ ${snapHandler[0].slice(snapHandler[0].indexOf("{") + 1, -1)} })`, ctx);
    handler();
    assert.equal(restarts, 1, "a snap tick starts the per-snap FBO pulse");
    ctx.ui.tucked = true;
    handler();
    assert.equal(restarts, 1, "tucked Dock does not pulse");
    ctx.ui.tucked = false;
    ctx.ui.menuOpen = true;
    handler();
    assert.equal(restarts, 1, "open menu does not pulse");
    ctx.ui.menuOpen = false;
    ctx.ui.glassWindows = 0;
    handler();
    assert.equal(restarts, 1, "no overlapping window, no pulse");
}

// Leaving fboLive schedules the final FBO update (held frame after capBurst/snapBurst).
const liveHandler = dockGlass.match(/onFboLiveChanged: ([\s\S]*?)\n/);
assert.ok(liveHandler, "onFboLiveChanged not found");
{
    const calls = [];
    const ctx = vm.createContext({
        fboLive: false,
        ui: { tucked: false, menuOpen: false },
        bn: 1.5,
        bsrc: { scheduleUpdate: () => calls.push("bsrc") },
        bblur: { scheduleUpdate: () => calls.push("bblur") },
        bblur2: { scheduleUpdate: () => calls.push("bblur2") },
    });
    vm.runInContext(`(() => { ${liveHandler[1]} })()`, ctx);
    assert.deepEqual(calls, ["bsrc", "bblur", "bblur2"]);
}

// Captures remain restricted to windows near the Dock, independent of the old RT forcing.
const near = dockBackdrop.match(/readonly property bool nearNow:[\s\S]*?\n\s*\/\/ a capture is only torn down/);
assert.ok(near, "DockBackdrop.nearNow not found");
assert.doesNotMatch(near[0], /root\.glassRT \|\|/, "nearNow must not keep every off-Dock window captured");
assert.match(near[0], /!ui\.tucked/);

console.log("ok - r7 capture idle levers");
