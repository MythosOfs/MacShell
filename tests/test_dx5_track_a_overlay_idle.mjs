// A window that comes to rest over the Dock: the Dock creates a GlassCapture for it, Quickshell takes the first picture
// of the new capture by itself, and that picture already shows the window where it stopped. The shipped triggerBurst()
// and the capture's onHasContentChanged handler run here against a capture mock: no live burst and no settle snap for
// that still window, while real motion afterwards still streams live and ends with one settle snap.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/GlassCapture.qml", import.meta.url), "utf8");

function block(header) {
    const start = src.indexOf(header);
    assert.ok(start >= 0, `not found: ${header}`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

const num = (name) => Number(new RegExp(`property int ${name}:\\s*(\\d+)`).exec(src)?.[1]);
const expr = (re, text) => {
    const m = re.exec(text);
    assert.ok(m, `expression not found: ${re}`);
    return m[1].trim();
};

function makeGlass() {
    const cap = { want: { id: "winA" }, held: null, hasContent: false };
    const timers = { burstRestarts: 0 };
    const g = {
        paceIdle: true, wantLive: true, hold: false, settling: false,
        burstActive: false, burstStartedAt: 0, idleSnapCount: 0,
        initialBurstMs: num("initialBurstMs"), burstMs: num("burstMs"),
        idleSnapMs: num("idleSnapMs"), idleSnapMaxMs: num("idleSnapMaxMs"), idleSnapLimit: num("idleSnapLimit"),
        fx: false,
        get hasContent() { return cap.hasContent === true && cap.held !== null && cap.held === cap.want; },
        get armed() { return this.hasContent; },
    };
    let now = 1000;
    const flips = [];
    let streams = () => false;
    const ctx = vm.createContext({
        Date: { now: () => now },
        Math,
        cap,
        glassCap: g,
        burstT: { interval: 0, restart: () => { timers.burstRestarts++; }, stop() {} },
        lostT: { stop() {}, restart() {} },
        startT: { running: false, restart() { this.running = true; flips.push(streams()); } },
    });
    for (const k of Object.keys(g)) {
        Object.defineProperty(ctx, k, { get: () => g[k], set: (v) => { g[k] = v; } });
    }
    vm.runInContext(block("function triggerBurst()"), ctx);
    // cap.wantLive as shipped, also evaluated the moment burstActive changes (a QML binding does that at once)
    const liveExpr = expr(/SafeCapture \{[\s\S]*?\n        wantLive: ([^\n]+)/, src);
    g.streamLive = false;
    Object.defineProperty(g, "streamLive", { get: () => g.wantLive && (!g.paceIdle || g.burstActive) });
    streams = () => vm.runInContext(`(${liveExpr})`, ctx);
    let burst = g.burstActive;
    Object.defineProperty(g, "burstActive", { get: () => burst, set: (v) => { burst = v; flips.push(streams()); } });
    const onHasContent = vm.runInContext(`(${block("function onHasContentChanged()")})`, ctx);
    const idleSnapBlock = block("Timer {\n        id: idleSnapT");
    const idleRunning = expr(/running:\s*([\s\S]*?)\n        onTriggered:/, idleSnapBlock);
    const burstEnd = expr(/onTriggered:\s*\{([^\n]+)\}/, block("Timer {\n        id: burstT"));
    return {
        cap, g, timers, flips, streams,
        startElapsed() { ctx.startT.running = false; },
        triggerBurst: () => ctx.triggerBurst(),
        attach() { cap.held = cap.want; },
        firstPicture() { cap.hasContent = true; onHasContent(); },
        burstTimeout: () => vm.runInContext(`(function(){ ${burstEnd} })`, ctx)(),
        idleSnapRunning: () => vm.runInContext(`(${idleRunning})`, ctx),
        advance(ms) { now += ms; },
    };
}

test("a capture created for a window at rest takes its first picture without a live burst or a settle snap", () => {
    const m = makeGlass();
    m.attach();
    // the bindings that fire when the Dock creates the capture: onCompleted, wantLive, glassOn, activityTick
    for (let i = 0; i < 4; i++) m.triggerBurst();
    assert.equal(m.g.burstActive, false, "no 60 fps burst before the first picture of a new capture");
    assert.equal(m.timers.burstRestarts, 0);
    m.firstPicture();
    assert.equal(m.g.hasContent, true);
    assert.equal(m.idleSnapRunning(), false, "the first picture is the settled frame: no settle snap follows");
});

test("motion after the first picture still streams live and ends with one settle snap", () => {
    const m = makeGlass();
    m.attach();
    m.triggerBurst();
    m.firstPicture();
    m.advance(500);
    m.triggerBurst();
    assert.equal(m.g.burstActive, true, "motion over an existing capture starts the live burst at once");
    assert.equal(m.timers.burstRestarts, 1);
    m.advance(120);
    m.triggerBurst();
    m.burstTimeout();
    assert.equal(m.g.burstActive, false);
    assert.ok(m.g.idleSnapLimit >= 1);
    assert.equal(m.idleSnapRunning(), true, "a settle snap follows the burst");
    m.g.idleSnapCount = m.g.idleSnapLimit;
    assert.equal(m.idleSnapRunning(), false, "and stops after idleSnapLimit snaps");
});

test("a picture that arrives during a burst keeps the settle snap after it", () => {
    const m = makeGlass();
    m.cap.hasContent = true;
    m.attach();
    m.triggerBurst();
    assert.equal(m.g.burstActive, true);
    m.firstPicture();
    m.burstTimeout();
    assert.equal(m.idleSnapRunning(), true, "the frame taken mid-motion is not the settled one");
});

test("activity does not request a frame at once: a window closed by that activity is already gone in Hyprland", () => {
    const m = makeGlass();
    m.cap.hasContent = true;
    m.attach();
    m.triggerBurst();
    assert.ok(m.flips.length >= 2);
    assert.ok(m.flips.every((live) => !live), "the stream is never live between the activity and the start delay");
    assert.ok(num("startDelayMs") >= 30);
    m.startElapsed();
    assert.equal(m.streams(), true);
});
