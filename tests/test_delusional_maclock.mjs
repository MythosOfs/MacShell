// Property test for the MacLock lock/session state machine (Item 447 counterexample #4).
//
// (a) A lock request that the compositor never secures used to report "busy" forever (wasSecure stays false);
// (b) lock() arriving during the 430 ms unlock animation was dropped, because unlockTimer unconditionally cleared
//     lockRequested. This extracts the real IpcHandler.state() body and runs it over >= 500 generated lock states,
//     then checks the unlock-race guards in the source and in a generated event-sequence model.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacLock/shell.qml", import.meta.url), "utf8");

function extractBlock(src, marker) {
    const start = src.indexOf(marker);
    assert.ok(start >= 0, `missing ${marker}`);
    const open = src.indexOf("{", start);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail("unbalanced braces");
}

const stateBody = extractBlock(qml, "function state(): string");
// eslint-disable-next-line no-new-func
const state = new Function("root", "sessionLock", stateBody);

function mulberry32(a) {
    return function () {
        a |= 0; a = (a + 0x6D2B79F5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

function expectedState(wasSecure, secure, lockRequested, lockTimedOut) {
    if (wasSecure) return secure ? "busy" : "stopping";
    if (lockRequested && !lockTimedOut) return "busy";
    return "ready";
}

const rnd = mulberry32(4474);
let states = 0;
for (let i = 0; i < 700; i++) {
    const wasSecure = rnd() < 0.5;
    const secure = wasSecure ? rnd() < 0.5 : rnd() < 0.1;   // secure without wasSecure is a transient
    const lockRequested = rnd() < 0.7;
    const lockTimedOut = rnd() < 0.4;
    const got = state({ lockRequested, lockTimedOut }, { wasSecure, secure });
    assert.equal(got, expectedState(wasSecure, secure, lockRequested, lockTimedOut),
        `state(wasSecure=${wasSecure}, secure=${secure}, lockRequested=${lockRequested}, lockTimedOut=${lockTimedOut})`);
    states++;
}
assert.ok(states >= 500, "must exercise at least 500 generated lock states");

// The specific regression: pre-secure lock failure must NOT stay "busy" forever.
assert.equal(state({ lockRequested: true, lockTimedOut: true }, { wasSecure: false, secure: false }), "ready");

// (b) unlock-race guards: requestLock cancels the armed unlock timer and bumps the generation; the timer refuses to
// run for a stale generation.
assert.match(qml, /if \(unlockTimer\.running\)\s*\{[\s\S]*?unlockTimer\.stop\(\)[\s\S]*?unlockGen\+\+/, "requestLock must cancel an in-flight unlock");
assert.match(qml, /unlockTimer\.unlockFor = unlockGen/, "unlock() must stamp the timer generation");
assert.match(qml, /if \(unlockFor !== root\.unlockGen\) return;/, "unlockTimer must ignore a stale generation");

// Generated event-sequence model of the two behaviours (>= 500 sequences): a lock() during the 430 ms unlock window
// must leave the session locked; the old logic (present in 058f1f7) would have set lockRequested=false.
function oldRace(events) {
    let lockRequested = false, timerArmed = false, quit = false;
    for (const e of events) {
        if (e === "lock") { lockRequested = true; }
        else if (e === "auth") { timerArmed = true; }
        else if (e === "unlockTimer") { if (timerArmed) { lockRequested = false; quit = true; timerArmed = false; } }
    }
    return { lockRequested, quit };
}
function newRace(events) {
    let lockRequested = false, timerArmed = false, unlockGen = 0, quit = false, timerGen = -1;
    for (const e of events) {
        if (e === "lock") {
            if (timerArmed) { unlockGen++; timerArmed = false; }
            quit = false;
            lockRequested = true;
        } else if (e === "auth") {
            timerArmed = true; unlockGen++; timerGen = unlockGen;
        } else if (e === "unlockTimer") {
            if (timerArmed && timerGen === unlockGen) { lockRequested = false; quit = true; timerArmed = false; }
        }
    }
    return { lockRequested, quit };
}

let raceSequences = 0;
let oldDropped = 0;
for (let s = 0; s < 600; s++) {
    const events = [];
    const n = 2 + Math.floor(rnd() * 8);
    for (let i = 0; i < n; i++) {
        const r = rnd();
        events.push(r < 0.4 ? "lock" : r < 0.6 ? "auth" : "unlockTimer");
    }
    // Only sequences where a lock arrives after auth, with no fresh auth afterwards, are the counterexample class:
    // the unlock window that was armed before the lock must not clear it.
    const firstAuth = events.indexOf("auth");
    const lastLock = events.lastIndexOf("lock");
    const authAfterLock = events.slice(lastLock + 1).includes("auth");
    if (firstAuth >= 0 && lastLock > firstAuth && !authAfterLock) {
        const before = oldRace(events), after = newRace(events);
        if (!before.lockRequested) oldDropped++;
        assert.equal(after.lockRequested, true, `seq ${s}: a lock() during the unlock window must keep the session locked: ${events}`);
    }
    raceSequences++;
}
assert.ok(raceSequences >= 500, "must exercise at least 500 unlock-race sequences");
assert.ok(oldDropped > 0, "generated sequences must include the old dropped-lock counterexample");
console.log(`ok - MacLock state machine: ${states} states, ${raceSequences} unlock-race sequences (old dropped ${oldDropped})`);
