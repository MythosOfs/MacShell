// Runs the IpcHandler state() body from MacLock/shell.qml on mock lock states.   node tests/test_maclock_ipc_state.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacLock/shell.qml", import.meta.url), "utf8");
assert.match(qml, /WlSessionLock \{\s*id: sessionLock\b/);   // "lock" would be shadowed by the IPC method of the same name
assert.doesNotMatch(qml, /id: lock\b/);
assert.match(qml, /function lock\(\): void/);

const start = qml.indexOf("{", qml.indexOf("function state(): string")) + 1;
let end = start;
for (let depth = 1; depth > 0; end++) depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
const state = new Function("root", "sessionLock", qml.slice(start, end - 1));

const run = (wasSecure, secure, lockRequested) => state({ lockRequested }, { wasSecure, secure });
assert.equal(run(false, false, false), "ready");
assert.equal(run(false, false, true), "busy");
assert.equal(run(true, true, true), "busy");
assert.equal(run(true, false, false), "stopping");

// the 430 ms unlock animation: still secure, but lock() has to get through; the retiring instance never answers "ready"
assert.equal(state({ lockRequested: true, unlockPending: true }, { wasSecure: true, secure: true }), "ready");
assert.equal(state({ lockRequested: false, retiring: true }, { wasSecure: false, secure: false }), "stopping");

const block = (marker) => {
    const from = qml.indexOf("{", qml.indexOf(")", qml.indexOf(marker)));
    let i = from + 1;
    for (let depth = 1; depth > 0; i++) depth += qml[i] === "{" ? 1 : qml[i] === "}" ? -1 : 0;
    return qml.slice(from, i);
};
function machine() {
    const timer = () => ({ running: false, start() { this.running = true; }, stop() { this.running = false; }, restart() { this.running = true; } });
    const m = { preview: false, lockRequested: false, lockTimedOut: false, unlockGen: 0, scripts: 0, pickPrimary() {},
        lockState: { unlocking: false, refreshSettings() {} }, sessionLock: { wasSecure: false, secure: false },
        unlockTimer: timer(), quitTimer: timer(), relockTimer: timer(), lockConfirmT: timer(),
        get retiring() { return this.relockTimer.running || this.quitTimer.running; },
        get unlockPending() { return this.unlockTimer.running; } };
    m.root = m;
    for (const f of ["requestLock", "relock"]) m[f] = () => new Function("m", `with (m) ${block(`function ${f}(`)}`)(m);
    m.state = () => state(m, m.sessionLock);
    return m;
}
{   // two lock requests the compositor never grants: the second one asks again, with its own time limit (a changed lockRequested restarts lockConfirmT)
    const m = machine(), asked = [];
    let requested = false;
    Object.defineProperty(m, "lockRequested", { get: () => requested, set(v) {
        if (v === requested) return;
        asked.push(requested = v);
        if (!v) m.lockTimedOut = false;     // onLockRequestedChanged
    } });
    m.requestLock();
    assert.equal(m.state(), "busy");
    m.lockTimedOut = true;
    assert.equal(m.state(), "ready");
    m.requestLock();
    assert.deepEqual(asked, [true, false, true]);
    assert.equal(m.state(), "busy");
}
{   // lock() after the unlock finished, while the process is about to quit
    const m = machine();
    m.sessionLock.wasSecure = true;
    m.quitTimer.start();
    m.requestLock();
    assert.deepEqual([m.relockTimer.running, m.quitTimer.running], [true, false]);
}

// settings.json that cannot be read is never written back
{
    const slot = (raw, readFailed = false) => {
        const written = [];
        const view = { readFailed, text: () => raw, setText: (t) => written.push(t) };
        view.readSettings = () => new Function("v", `with (v) ${block("function readSettings(")}`)(view);
        new Function("lockSettings", "mediaSlot", "v", block("function setMediaSlot(")) (view, "top", "bottom");
        return written.map((t) => JSON.parse(t));
    };
    assert.deepEqual(slot('{"canvasMode": "on", "aerial'), []);
    assert.deepEqual(slot("[1]"), []);
    assert.deepEqual(slot("", true), []);
    assert.deepEqual(slot(""), [{ mediaSlot: "bottom" }]);
    assert.deepEqual(slot('{"canvasMode": "on"}'), [{ canvasMode: "on", mediaSlot: "bottom" }]);
}
console.log("maclock ipc state: ok");
