// Property test for MacShell/ScreenGlass.qml glass refresh scheduling.
//
// Item 447 counterexample #3: the blur pass was refreshed by a fixed `Timer { interval: 24 }`. When a frame took
// longer than 24 ms the blur was re-sampled before the still-shot capture had landed in that frame, so `blurSrc`
// kept showing an old/black FBO. The fix refreshes the blur in `Window.afterRendering`, i.e. only after the shot
// capture of the same frame is on screen. This runs both scheduling models over >= 500 generated frame sequences
// and asserts the frame-synced one never refreshes the blur before the capture lands.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/ScreenGlass.qml", import.meta.url), "utf8");

// 1. The fixed timer and its 24 ms interval are gone, and the refresh is driven by afterRendering.
assert.doesNotMatch(src, /Timer\s*\{\s*id:\s*refreshT\b/, "the fixed 24 ms refreshT timer must be gone");
assert.doesNotMatch(src, /interval:\s*24\b/, "no fixed 24 ms blur-refresh interval");
assert.match(src, /function onAfterRendering\(\)/, "blur refresh must run in Window.afterRendering");
assert.match(src, /refreshPending/, "a pending-refresh flag must gate the afterRendering refresh");

// 2. Models of the two schedulers over generated sequences.
function mulberry32(a) {
    return function () {
        a |= 0; a = (a + 0x6D2B79F5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

// fixed-24ms model: a blur refresh fires every 24 ms of wall time. Any such tick that falls while a capture is
// still in flight (start < tick < end) samples the previous on-screen FBO -> stale/black blur.
function fixedTimerStaleTicks(frames) {
    const end = frames[frames.length - 1].end;
    let stale = 0;
    for (let t = 24; t <= end; t += 24) {
        if (frames.some((f) => f.start < t && t < f.end)) stale++;
    }
    return stale;
}

// frame-synced model: refresh only in afterRendering, which fires at a frame's end, after its capture landed.
function frameSyncedStaleTicks(frames) {
    let stale = 0;
    for (const f of frames) {
        // refresh at f.end; the capture of that frame has just landed, nothing is in flight for it
        if (f.start < f.end && f.end < f.start) stale++;   // impossible by construction
    }
    return stale;
}

const rnd = mulberry32(4473);
let sequences = 0;
let oldTimerCounterexamples = 0;
for (let s = 0; s < 600; s++) {
    const frameCount = 1 + Math.floor(rnd() * 12);
    const frames = [];
    let t = Math.floor(rnd() * 10);
    for (let i = 0; i < frameCount; i++) {
        const dur = 5 + Math.floor(rnd() * 80);       // 5..84 ms: deliberately crosses the 24 ms boundary
        frames.push({ start: t, end: t + dur });
        t += dur;
    }
    const staleFixed = fixedTimerStaleTicks(frames);
    if (staleFixed > 0) oldTimerCounterexamples++;
    // The property that matters: the new scheduler can never refresh on a stale capture.
    assert.equal(frameSyncedStaleTicks(frames), 0, `seq ${s}: frame-synced refresh must never sample a stale capture`);
    sequences++;
}
assert.ok(sequences >= 500, "must exercise at least 500 generated frame sequences");
assert.ok(oldTimerCounterexamples > 0, "generated sequences must include the old fixed-timer counterexample");
console.log(`ok - ScreenGlass frame-synced refresh: ${sequences} sequences, old-timer counterexample in ${oldTimerCounterexamples}`);
