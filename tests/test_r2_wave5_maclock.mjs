// R2-Wave 5 / R2-BUG-017: the lock screen's password dots must react to keys typed while PAM is still busy.
//
// The regression: while a slow PAM attempt runs, keystrokes are buffered in `queuedPass`, but the dot row only
// showed `pass.length`. The user saw nothing happen and retyped the whole password. The fix exposes one counter,
// `lockState.passLen = pass.length + queuedPass.length`, updated in a single atomic step by every mutator, and the
// dot row (LockScreen.qml syncDots) reads it.
//
// Deterministic CPU-only test: no display, no PAM, no quickshell. The real functions are lifted out of the QML
// sources and driven against a fake lock-state object plus a fake ListModel, with a simulated *delayed* PAM stub
// (the attempt stays "busy" between submit() and the fail()/success callback).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const shell = read("../MacLock/shell.qml");
const screen = read("../MacLock/LockScreen.qml");

// ── lift a function verbatim out of a QML file (returns "function name(...) { ... }") ──
function extractFunction(src, name) {
    const marker = `function ${name}(`;
    const at = src.indexOf(marker);
    assert.ok(at >= 0, `could not find ${marker} in the QML source`);
    assert.equal(src.indexOf(marker, at + 1), -1, `${marker} must be unique`);
    const paramsEnd = src.indexOf(")", at + marker.length);
    const bodyStart = src.indexOf("{", paramsEnd);
    assert.ok(bodyStart > paramsEnd, `no body for ${name}`);
    let depth = 0;
    for (let i = bodyStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(at, i + 1);
    }
    throw new Error(`unclosed function ${name}`);
}

// bind a lifted function to the fake lock-state object, the same way QML resolves its enclosing QtObject scope
function bind(src, name, state) {
    const fnSrc = extractFunction(src, name);
    return function (...args) {
        return new Function("state", `with (state) { return (${fnSrc}).apply(state, Array.prototype.slice.call(arguments, 1)); }`)(state, ...args);
    };
}

// ── fake lockState: passLen is a real (non-binding) property whose writes are recorded, so a "double count"
//    produced by an intermediate evaluation would be visible in the log ──
function makeState(over = {}) {
    const state = {
        engaged: false,
        unlocking: false,
        busy: false,
        cooldown: false,
        message: "",
        pass: "",
        queuedPass: "",
        submitPending: false,
        pamNotice: "",
        fails: 0,
        authSeq: 0,
        activeSeq: 0,
        responded: false,
        unlockGen: 0,
        sounds: false,
        sound() {},
        I18n: { tr: (s) => `T:${s}` },
        pam: { active: false, started: 0, aborted: 0,
            start() { this.started++; this.active = true; return true; },
            abort() { this.aborted++; this.active = false; } },
        pamTimeout: { stopped: 0, restarts: 0, stop() { this.stopped++; }, restart() { this.restarts++; } },
        cooldownTimer: { interval: 0, restarts: 0, restart() { this.restarts++; } },
        msgTimer: { restarts: 0, restart() { this.restarts++; } },
        unlockTimer: { unlockFor: -1, starts: 0, start() { this.starts++; } },
    };
    Object.assign(state, over);
    let value = 0;
    const writes = [];
    Object.defineProperty(state, "passLen", {
        get() { return value; },
        set(v) { value = v; writes.push(v); },
        enumerable: true,
        configurable: true,
    });
    state.passLenWrites = writes;
    return state;
}

// ── fake ListModel with the subset syncDots() uses, plus the delegate's 230 ms exit animation as flush() ──
function makeDotModel() {
    const rows = [];
    return {
        get count() { return rows.length; },
        get(i) { return rows[i]; },
        append(row) { rows.push({ dying: row.dying }); },
        setProperty(i, key, value) { rows[i][key] = value; },
        remove(i) { rows.splice(i, 1); },
        alive() { return rows.filter((r) => !r.dying).length; },
        dying() { return rows.filter((r) => r.dying).length; },
        // every delegate drops its dot 230 ms after `dying` flips; finish all pending exits
        flush() { for (let i = rows.length - 1; i >= 0; i--) if (rows[i].dying) rows.splice(i, 1); },
    };
}

function bindSyncDots(state, dotModel) {
    const fnSrc = extractFunction(screen, "syncDots");
    const ctx = { dotModel, ls: { st: state } };
    return () => new Function("ctx", `with (ctx) { return (${fnSrc}).call(ctx); }`)(ctx);
}

// sync the real dot-row function, let the exit animations finish, and check the visible count
function assertDots(state, sync, dots, context) {
    sync();
    const drawn = dots.alive();
    dots.flush();
    assert.equal(drawn, state.passLen, `${context}: dot row must show pass.length + queuedPass.length`);
    assert.equal(dots.count, state.passLen, `${context}: no stale/double-counted dots may stay in the model`);
}

// ── the wiring the fix depends on ──
{
    assert.match(shell, /property int passLen: 0/,
        "lockState must expose the visible password length (pass + buffered keys)");
    // a plain property, not a binding: fail() writes pass and queuedPass one after the other and a binding would
    // report the intermediate sum (double count, then a shrink animation)
    assert.doesNotMatch(shell, /property int passLen:[^\n]*(?:pass|queuedPass)\.length/,
        "passLen must not be a pass.length + queuedPass.length binding");
    // every mutator of pass/queuedPass updates the shown length
    const counter = "passLen = pass.length + queuedPass.length;";
    for (const name of ["submit", "typePass", "backspacePass", "fail", "cancelAuth", "unlock"]) {
        const body = extractFunction(shell, name);
        if (!/\b(?:pass|queuedPass)\s*(?:=)|\bqueuedPass\s*\+=/.test(body)) continue;
        assert.ok(body.includes(counter), `${name}() changes pass/queuedPass and must update passLen`);
    }
    // fail() moves queuedPass into pass: the counter update comes after both assignments (one atomic step, no flash)
    const failBody = extractFunction(shell, "fail");
    const swapAt = failBody.indexOf("pass = queuedPass;");
    const clearAt = failBody.indexOf('queuedPass = "";');
    const countAt = failBody.indexOf(counter);
    assert.ok(swapAt >= 0 && clearAt > swapAt, "fail() moves the buffered keys into pass and clears the buffer");
    assert.ok(countAt > clearAt, "fail() must update passLen only after the buffered keys moved (no in-between value)");

    // the lock screen reads the counter, never the raw pass length
    assert.doesNotMatch(screen, /ls\.st\.pass\.length/,
        "LockScreen must count ls.st.passLen, not ls.st.pass.length (the R2-BUG-017 regression)");
    assert.match(extractFunction(screen, "syncDots"), /var want = ls\.st\.passLen,/,
        "the dot row must grow/shrink to pass + buffered keys");
    assert.match(screen, /Connections \{ target: ls\.st; function onPassLenChanged\(\) \{ pwBox\.syncDots\(\); \} \}/,
        "the dot row must re-sync on passLenChanged");
    // Qt6 QML has neither of these; a fix must not depend on them
    for (const src of [shell, screen]) assert.doesNotMatch(src, /Object\.fromEntries|Process\.NormalExit/);
}

// ── the user-visible scenario with a delayed PAM stub ──
{
    const st = makeState();
    const dots = makeDotModel();
    const sync = bindSyncDots(st, dots);
    const typePass = bind(shell, "typePass", st);
    const backspacePass = bind(shell, "backspacePass", st);
    const submit = bind(shell, "submit", st);
    const fail = bind(shell, "fail", st);
    const cancelAuth = bind(shell, "cancelAuth", st);
    const unlock = bind(shell, "unlock", st);
    // inside the real QtObject these are sibling methods: resolve them on the fake state the same way
    Object.assign(st, { typePass, backspacePass, submit, fail, cancelAuth, unlock });

    sync();
    assert.equal(dots.count, 0, "an empty password shows no dots");
    assert.equal(st.passLen, 0);

    // 1. ordinary typing before submit
    typePass("a");
    typePass("b");
    assert.equal(st.passLen, 2);
    assertDots(st, sync, dots, "typing unlocks the row");
    assert.equal(st.pam.started, 0, "typing alone must not start PAM");

    // 2. Enter -> PAM starts and stays busy (the delayed stub never answers by itself)
    submit();
    assert.equal(st.busy, true, "submit() marks the attempt busy");
    assert.equal(st.pam.started, 1);
    assert.equal(st.activeSeq, st.authSeq);
    assertDots(st, sync, dots, "submitting does not change the dot count");

    // 3. THE BUG: type while PAM is busy -> the dots must grow immediately
    typePass("c");
    assert.equal(st.pass, "ab", "the in-flight password is not corrupted");
    assert.equal(st.queuedPass, "c");
    assert.equal(st.passLen, 3, "a key typed during PAM counts at once");
    sync();
    assert.equal(dots.alive(), 3, "the dot row shows the buffered key immediately (0 visual feedback was the bug)");

    typePass("d");
    typePass("e");
    assert.equal(st.passLen, 5);
    assertDots(st, sync, dots, "buffered typing keeps growing the row");

    // 4. Enter again while busy must not start a second attempt nor drop the buffer
    submit();
    assert.equal(st.pam.started, 1, "a second submit while busy is refused");
    assert.equal(st.queuedPass, "cde", "refused submit keeps the buffered keys");
    assertDots(st, sync, dots, "refused submit leaves the row untouched");

    // 5. Backspace during PAM removes exactly one buffered dot
    let before = dots.count;
    backspacePass(false);
    assert.equal(st.queuedPass, "cd");
    assert.equal(st.passLen, 4);
    sync();
    assert.equal(dots.dying(), 1, "deleting one buffered key animates exactly one dot out");
    assert.equal(dots.count, before, "the outgoing dot stays in the model until its animation ends");
    dots.flush();
    assert.equal(dots.alive(), 4, "four dots remain after the exit animation");

    // 6. Ctrl+U during PAM clears the buffered keys only (the attempt's dots stay)
    backspacePass(true);
    assert.equal(st.queuedPass, "");
    assert.equal(st.passLen, 2);
    assertDots(st, sync, dots, "clearing the buffer drops back to the attempt's dots");

    // 7. PAM answers "wrong password": the buffered keys become the next attempt, in ONE atomic step
    typePass("xy");
    assert.equal(st.passLen, 4);
    assertDots(st, sync, dots, "buffered keys before the fail callback");
    st.busy = false;                       // PamContext.onCompleted clears busy before calling fail()
    const writesBefore = st.passLenWrites.length;
    const drawsBefore = dots.count;
    fail("Incorrect password");
    assert.equal(st.pass, "xy", "keys typed during the slow attempt become the next attempt (nothing lost)");
    assert.equal(st.queuedPass, "");
    assert.equal(st.passLen, 2, "the failed attempt's dots go, the buffered ones stay");
    assert.deepEqual(st.passLenWrites.slice(writesBefore), [2],
        "passLen must move in a single step (no double count / no flash while queuedPass moves into pass)");
    sync();
    assert.ok(dots.count <= drawsBefore, "the row only shrinks here, never overshoots");
    assert.equal(dots.dying(), drawsBefore - 2, "exactly the failed attempt's dots animate out");
    dots.flush();
    assert.equal(dots.alive(), 2);
    assert.equal(st.message, "T:Incorrect password");
    assert.equal(st.cooldown, true, "a failed attempt still backs off");
    assert.equal(st.fails, 1);

    // 8. Escape during a busy attempt drops the buffer and keeps the attempt's dots
    st.cooldown = false;                   // the backoff timer expired
    st.pam.active = false;                 // the completed PAM round is no longer active
    st.cooldownTimer.interval = 0;
    submit();
    assert.equal(st.busy, true);
    typePass("z");
    assert.equal(st.passLen, 3);
    assertDots(st, sync, dots, "buffered key after the retry");
    cancelAuth();
    assert.equal(st.busy, false);
    assert.equal(st.queuedPass, "");
    assert.equal(st.passLen, 2, "cancel keeps the attempt's password, only the buffer goes");
    assert.equal(st.message, "T:Authentication cancelled");
    assert.equal(st.pam.aborted, 1);
    assertDots(st, sync, dots, "Escape during PAM");

    // 9. Clear (Ctrl+U / Escape outside an attempt) empties the row
    backspacePass(true);
    assert.equal(st.pass, "");
    assert.equal(st.passLen, 0);
    assertDots(st, sync, dots, "clearing the password empties the row");

    // 10. successful unlock resets the row to zero in one step
    typePass("secret");
    assert.equal(st.passLen, 6);
    assertDots(st, sync, dots, "six typed characters");
    submit();
    st.busy = false;                       // PamContext.onCompleted(Success)
    st.pass = "";
    const writesAtSuccess = st.passLenWrites.length;
    unlock();
    assert.equal(st.unlocking, true);
    assert.equal(st.passLen, 0);
    assert.deepEqual(st.passLenWrites.slice(writesAtSuccess), [0], "unlock sets the row to zero in one step");
    assert.equal(st.unlockTimer.starts, 1);
    assert.equal(st.unlockTimer.unlockFor, st.unlockGen);
    assertDots(st, sync, dots, "after a successful unlock");
    assert.equal(dots.count, 0, "no dot survives a successful unlock");
}

// ── Enter pressed too early (check still running, or backoff) is kept until the next attempt may start ──
{
    const make = () => {
        const st = makeState();
        for (const fn of ["submit", "typePass", "backspacePass", "fail", "cancelAuth"]) st[fn] = bind(shell, fn, st);
        return st;
    };
    const st = make();
    st.typePass("wrong");
    st.submit();
    st.submit();                           // Enter again without new keys must not retry the same password
    assert.equal(st.submitPending, false);
    st.typePass("right");
    st.submit();
    assert.equal(st.pam.started, 1, "no second PAM round while one is running");
    st.busy = false;
    st.fail("Incorrect password");
    assert.equal(st.submitPending, true, "Enter during the check survives its failure");
    st.submit();
    assert.equal(st.pam.started, 1, "the backoff still holds");
    st.cooldown = false;
    st.submit();                           // what cooldownTimer does for a pending submit
    assert.equal(st.pam.started, 2);
    assert.equal(st.pass, "right");
    assert.equal(st.submitPending, false);

    for (const edit of [(s) => s.typePass("x"), (s) => s.backspacePass(false), (s) => s.backspacePass(true)]) {
        const s = make();
        s.typePass("abc");
        s.cooldown = true;
        s.submit();
        assert.equal(s.submitPending, true);
        edit(s);
        assert.equal(s.submitPending, false, "editing the password takes the pending Enter back");
    }
    const c = make();
    c.typePass("a");
    c.submit();
    c.typePass("b");
    c.submit();
    c.cancelAuth();
    assert.equal(c.submitPending, false, "Escape takes the pending Enter back");
}

// ── the dot model itself: growing during PAM must not make existing dots blink ──
{
    const st = makeState();
    const dots = makeDotModel();
    const sync = bindSyncDots(st, dots);
    const typePass = bind(shell, "typePass", st);
    Object.assign(st, { typePass });

    typePass("one");
    sync();
    const firstThree = [];
    for (let i = 0; i < dots.count; i++) firstThree.push(dots.get(i));

    st.busy = true;                        // PAM is checking the first attempt
    typePass("two");
    sync();
    assert.equal(dots.count, 6);
    assert.equal(dots.dying(), 0, "growing the row while PAM is busy must not mark any dot as leaving");
    for (let i = 0; i < 3; i++)
        assert.equal(dots.get(i), firstThree[i], "the dots already on screen keep their identity (no re-creation)");
    assertDots(st, sync, dots, "six dots while PAM is busy");
}
