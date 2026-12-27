import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_node(src: str, *args: str) -> None:
    r = subprocess.run(["node", "-e", src, *args], capture_output=True, text=True, timeout=30,
                       cwd=str(ROOT))
    if r.returncode != 0:
        raise AssertionError(f"node failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")


class BackgroundInjectionRetryTest(unittest.TestCase):
    def test_chromium_injection_is_retried_after_a_failed_attempt(self):
        run_node(r"""
const vm = require("node:vm");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const ROOT = process.argv[1];
const read = p => fs.readFileSync(ROOT + "/" + p, "utf8");
const tick = () => new Promise(r => setImmediate(r));
async function settle() { for (let i = 0; i < 40; i++) await tick(); }
function event() {
    const fns = [];
    return { addListener: f => fns.push(f), fire: (...a) => fns.map(f => f(...a)) };
}
(async () => {
    const delivered = [];
    const receivers = new Set();
    let attempts = 0;
    const port = { onMessage: event(), onDisconnect: event(), postMessage() {} };
    const chrome = {
        runtime: { connectNative: () => port, getURL: p => "chrome-extension://id" + p, onMessage: event(), lastError: undefined },
        storage: { session: { get: async () => ({ vols: {} }), set: async () => {} } },
        tabs: {
            query: async () => [],
            onUpdated: event(), onRemoved: event(), onReplaced: event(),
            async sendMessage(id, msg) {
                if (!receivers.has(id)) throw new Error("no receiver");
                delivered.push([id, msg]);
            },
            async update() {},
        },
        scripting: {
            async executeScript(o) {
                attempts++;
                if (attempts === 1) throw new Error("tab not ready");
                if (o.files[0] === "content.js") receivers.add(o.target.tabId);
            },
        },
    };
    const ctx = {
        chrome,
        fetch: async () => ({ ok: true, headers: { get: () => "image/png" }, arrayBuffer: async () => new ArrayBuffer(0) }),
        btoa, URL, encodeURIComponent, console, Date, setTimeout, clearTimeout,
    };
    vm.runInNewContext(read("contrib/helium-tab-mixer/extension/background.js"), ctx);
    await settle();
    port.onMessage.fire({ type: "set_volume", tabId: 1, volume: 30 });
    await settle();
    assert.equal(attempts, 1);
    assert.deepEqual(delivered, []);
    port.onMessage.fire({ type: "set_volume", tabId: 1, volume: 20 });
    await settle();
    assert.equal(attempts, 3, "a failed injection must be retryable for the same tab document");
    assert.deepEqual(JSON.parse(JSON.stringify(delivered)), [[1, { type: "macshell-volume", volume: 20 }]]);
})().catch(e => { console.error(e); process.exit(1); });
""", str(ROOT))

    def test_ladybird_injection_is_retried_after_a_failed_attempt(self):
        run_node(r"""
const vm = require("node:vm");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const ROOT = process.argv[1];
const read = p => fs.readFileSync(ROOT + "/" + p, "utf8");
const tick = () => new Promise(r => setImmediate(r));
async function settle() { for (let i = 0; i < 40; i++) await tick(); }
function event() {
    const fns = [];
    return { addListener: f => fns.push(f), fire: (...a) => fns.map(f => f(...a)) };
}
(async () => {
    const delivered = [];
    const receivers = new Set();
    let attempts = 0;
    let sock;
    class FakeWebSocket {
        constructor(url) { this.url = url; this.readyState = 1; sock = this; }
        send() {}
    }
    const browser = {
        runtime: { onMessage: event() },
        storage: { session: { get: async () => ({ vols: {} }), set: async () => {} } },
        tabs: {
            query: async () => [],
            onUpdated: event(), onRemoved: event(), onReplaced: event(),
            async sendMessage(id, msg) {
                if (!receivers.has(id)) throw new Error("no receiver");
                delivered.push([id, msg]);
            },
            async update() {},
        },
        scripting: {
            async executeScript(o) {
                attempts++;
                if (attempts === 1) throw new Error("tab not ready");
                if (o.files[0] === "content.js") receivers.add(o.target.tabId);
            },
        },
    };
    const ctx = {
        browser, WebSocket: FakeWebSocket,
        MACSHELL_LADYBIRD_CONFIG: { port: 47321, token: "a".repeat(64) },
        URL, encodeURIComponent, console, Date, setTimeout, clearTimeout,
    };
    vm.runInNewContext(read("contrib/helium-tab-mixer/ladybird/background.js"), ctx);
    await settle();
    sock.onmessage({ data: JSON.stringify({ type: "set_volume", tabId: 1, volume: 30 }) });
    await settle();
    assert.equal(attempts, 1);
    assert.deepEqual(delivered, []);
    sock.onmessage({ data: JSON.stringify({ type: "set_volume", tabId: 1, volume: 20 }) });
    await settle();
    assert.equal(attempts, 3, "a failed injection must be retryable for the same tab document");
    assert.deepEqual(JSON.parse(JSON.stringify(delivered)), [[1, { type: "macshell-volume", volume: 20 }]]);
})().catch(e => { console.error(e); process.exit(1); });
""", str(ROOT))


class ContentVolumeRequestRetryTest(unittest.TestCase):
    def test_real_page_hook_flow_applies_retried_volume_after_rejection(self):
        run_node(r"""
const vm = require("node:vm");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const ROOT = process.argv[1];
const read = p => fs.readFileSync(ROOT + "/" + p, "utf8");
const tick = () => new Promise(r => setImmediate(r));
async function settle() { for (let i = 0; i < 40; i++) await tick(); }
(async () => {
    const document = new EventTarget();
    const elements = [];
    document.querySelectorAll = () => elements;
    class HTMLMediaElement extends EventTarget {
        constructor() { super(); this._v = 1; }
        play() { this.played = true; return Promise.resolve(); }
    }
    Object.defineProperty(HTMLMediaElement.prototype, "volume", {
        configurable: true, enumerable: true,
        get() { return this._v; },
        set(v) { if (!(v >= 0 && v <= 1)) throw new RangeError("IndexSizeError"); this._v = v; },
    });
    const timers = [];
    let nextTimer = 1;
    const fakeSetTimeout = (fn, ms) => { timers.push({ id: nextTimer, fn, ms }); return nextTimer++; };
    const fakeClearTimeout = id => { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); };
    const volumeEvents = [];
    document.addEventListener("macshell-tabmixer:volume", e => volumeEvents.push(e.detail));
    let requests = 0;
    let rejecting = true;
    const chrome = {
        runtime: {
            onMessage: { addListener() {} },
            sendMessage() {
                requests++;
                return rejecting ? Promise.reject(new Error("background unavailable")) : Promise.resolve(40);
            },
        },
    };
    const win = { document, HTMLMediaElement, CustomEvent, WeakRef, Symbol, Object, Math, Number };
    win.window = win;
    vm.runInContext(read("contrib/helium-tab-mixer/extension/page-hook.js"), vm.createContext(win));
    const iso = vm.createContext({
        document, chrome, CustomEvent, console,
        setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout,
    });
    vm.runInContext(read("contrib/helium-tab-mixer/extension/content.js"), iso);
    const el = new HTMLMediaElement();
    elements.push(el);
    el.play();
    await settle();
    assert.equal(requests, 1);
    assert.equal(timers.length, 1, "rejected volume request must schedule a retry");
    rejecting = false;
    el.play();
    el.play();
    await settle();
    assert.equal(requests, 1, "page-hook emits need only once");
    for (const t of timers.splice(0)) t.fn();
    await settle();
    assert.equal(requests, 2, "scheduled retry must request the volume again");
    assert.equal(el._v, 0.4, "retried volume must reach real page-hook");
    assert.equal(el.volume, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(volumeEvents)), [0.4]);
})().catch(e => { console.error(e); process.exit(1); });
""", str(ROOT))


class GreeterLaunchFieldCodesTest(unittest.TestCase):
    def test_launch_session_decodes_desktop_exec_field_codes(self):
        run_node(r"""
const fs = require("node:fs");
const assert = require("node:assert/strict");
const ROOT = process.argv[1];
const src = fs.readFileSync(ROOT + "/MacGreeter/shell.qml", "utf8");
function extractFunction(name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing ${name}`);
    const open = src.indexOf("{", src.indexOf(")", at));
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(at, i + 1);
    }
    throw new Error(`unbalanced ${name}`);
}
const calls = [];
const Quickshell = { execDetached() {} };
const Greetd = { launch(cmd, env) { calls.push({ cmd, env }); } };
const launch = new Function("Quickshell", "Greetd", "stateRoot", "loginUser", "sessions", "sessionIdx",
    extractFunction("launchSession") + "\nlaunchSession();");
launch(Quickshell, Greetd, "/tmp/greeter-state", "alice",
       [{ name: "Sway", exec: "/usr/bin/sway --label 100%% --fmt %x %U" }], 0);
assert.equal(calls.length, 1);
const inner = calls[0].cmd[0];
assert.ok(inner.includes("exec /usr/bin/sway --label 100% --fmt %x >>"), inner);
""", str(ROOT))


class GreeterPreviewCancelTest(unittest.TestCase):
    def test_cancel_auth_stops_the_preview_timer(self):
        run_node(r"""
const fs = require("node:fs");
const assert = require("node:assert/strict");
const ROOT = process.argv[1];
const src = fs.readFileSync(ROOT + "/MacGreeter/shell.qml", "utf8");
function functionBody(name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing ${name}`);
    const open = src.indexOf("{", src.indexOf(")", at));
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error(`unbalanced ${name}`);
}
const timer = () => ({ started: 0, stopped: 0, restarts: 0, start() { this.started++; }, stop() { this.stopped++; }, restart() { this.restarts++; } });
const ctx = {
    busy: false, unlocking: false, pass: "secret", cooldown: false, authSeq: 0, activeSeq: 0, message: "",
    root: { preview: true, underGreetd: false, loginUser: "alice" },
    previewTimer: timer(), authTimeout: timer(), unlockTimer: timer(), msgTimer: timer(), cooldownTimer: timer(),
    I18n: { tr: s => s }, Greetd: { createSession() {}, cancelSession() {} },
    fail(msg) { this.pass = ""; this.message = msg; },
    unlock() {},
};
for (const name of ["submit", "cancelAuth"]) {
    ctx[name] = new Function("ctx", `return function() { with (ctx) { ${functionBody(name)} } };`)(ctx);
}
ctx.submit();
assert.equal(ctx.busy, true);
assert.equal(ctx.previewTimer.started, 1);
ctx.cancelAuth();
assert.equal(ctx.busy, false);
assert.equal(ctx.authTimeout.stopped, 1);
assert.equal(ctx.previewTimer.stopped, 1, "cancelled preview authentication must not unlock later");
""", str(ROOT))


if __name__ == "__main__":
    unittest.main()
