// Unit tests for the Ladybird/Firefox-compatible MacShell Tab Mixer extension (contrib/helium-tab-mixer/ladybird/).
//   node tests/test_tab_mixer_ladybird.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const base = new URL("../contrib/helium-tab-mixer/", import.meta.url);
const read = rel => readFileSync(new URL(rel, base), "utf8");
const plain = x => JSON.parse(JSON.stringify(x));
const tick = () => new Promise(r => setImmediate(r));
async function settle(n = 25) { for (let i = 0; i < n; i++) await tick(); }

function event() {
    const fns = [];
    return { addListener: f => fns.push(f), fire: (...a) => fns.map(f => f(...a)), fns };
}

// ── 1. Manifest compatibility (Ladybird 2026.51.1 & Firefox MV3) ──
{
    const m = JSON.parse(read("ladybird/manifest.json"));
    const helium = JSON.parse(read("extension/manifest.json"));

    assert.equal(m.manifest_version, 3);
    assert.equal(m.name, helium.name);
    assert.equal(m.version, helium.version);
    assert.equal(m.browser_specific_settings?.gecko?.id, "tab-mixer@macshell.dev");

    // No Chromium-only or unsupported Ladybird fields
    for (const forbidden of ["key", "minimum_chrome_version", "browser_action", "page_action", "applications"]) {
        assert.equal(forbidden in m, false, `unexpected manifest field: ${forbidden}`);
    }
    assert.equal("service_worker" in m.background, false, "Ladybird rejects background.service_worker");
    assert.deepEqual(m.background.scripts, ["ladybird-config.js", "background.js"]);

    // Permissions: no Chromium-only "favicon", no unimplemented "nativeMessaging"
    assert.deepEqual(m.permissions.slice().sort(), ["scripting", "storage", "tabs"]);
    assert.deepEqual(m.host_permissions, ["<all_urls>"]);

    // CSP: must drop upgrade-insecure-requests and restrict connect-src strictly to loopback
    const csp = m.content_security_policy?.extension_pages || "";
    assert.ok(csp.includes("script-src 'self'"), "CSP must allow script-src 'self'");
    assert.ok(csp.includes("object-src 'self'"), "CSP must restrict object-src 'self'");
    assert.ok(csp.includes("connect-src http://127.0.0.1:* ws://127.0.0.1:*"), "CSP must restrict connect-src to loopback");
    assert.ok(!csp.includes("upgrade-insecure-requests"), "MV3 upgrade-insecure-requests breaks ws/http 127.0.0.1 in Ladybird");

    // Content scripts stay aligned with the shared Chromium content.js + page-hook.js
    assert.deepEqual(m.content_scripts, helium.content_scripts);
}

// ── 2. ladybird/background.js against Promise-only `browser` + fake WebSocket ──
function makeLadybirdBg({
    tabs = [],
    stored = {},
    config = { port: 47321, token: "a".repeat(64) },
    withOnReplaced = true,
    injectDelayTicks = 0,
    sendDelayTicks = 0,
    failInject = () => false,
    wsThrows = false,
} = {}) {
    const timers = [];
    const sockets = [], sent = [], injected = [], updates = [], saved = [];
    const receivers = new Set();
    let now = 0;
    let fetchCalls = 0;

    async function delayTicks(n) { for (let i = 0; i < n; i++) await tick(); }

    class FakeWebSocket {
        constructor(url) {
            if (wsThrows) throw new Error("ws blocked");
            this.url = url;
            this.readyState = 0;
            this.sent = [];
            sockets.push(this);
        }
        send(data) { this.sent.push(JSON.parse(data)); }
        open() { this.readyState = 1; if (this.onopen) this.onopen(); }
        recv(obj) { if (this.onmessage) this.onmessage({ data: JSON.stringify(obj) }); }
        close() { this.readyState = 3; if (this.onclose) this.onclose(); }
    }

    const tabsApi = {
        query: async () => tabs.map(t => ({ ...t })),
        onUpdated: event(),
        onRemoved: event(),
        async sendMessage(id, m) {
            if (sendDelayTicks > 0) await delayTicks(sendDelayTicks);
            if (!receivers.has(id)) throw new Error("no receiver");
            sent.push([id, plain(m)]);
        },
        async update(id, props) { updates.push([id, plain(props)]); },
    };
    if (withOnReplaced) tabsApi.onReplaced = event();

    const browser = {
        runtime: { onMessage: event() },
        storage: { session: { get: async () => ({ vols: stored }), set: async v => { saved.push(plain(v)); } } },
        tabs: tabsApi,
        scripting: {
            async executeScript(o) {
                injected.push(plain(o));
                if (injectDelayTicks > 0) await delayTicks(injectDelayTicks);
                if (failInject(o)) throw new Error("cannot access page");
                if (o.files[0] === "content.js") receivers.add(o.target.tabId);
            },
        },
    };
    const warnings = [];
    const ctx = {
        browser,
        WebSocket: FakeWebSocket,
        MACSHELL_LADYBIRD_CONFIG: config,
        URL,
        encodeURIComponent,
        fetch: async () => { fetchCalls++; throw new Error("background must not fetch external favicons"); },
        console: { warn: (...a) => warnings.push(a.join(" ")), log() {} },
        Date: { now: () => now },
        setTimeout: (f, ms) => { const t = { f, ms, at: now + ms }; timers.push(t); return t; },
        clearTimeout: t => { const i = timers.indexOf(t); if (i >= 0) timers.splice(i, 1); },
    };
    ctx.globalThis = ctx;
    vm.runInNewContext(read("ladybird/background.js"), ctx);

    async function advance(ms) {
        const end = now + ms;
        for (;;) {
            timers.sort((a, b) => a.at - b.at);
            if (!timers.length || timers[0].at > end) break;
            const t = timers.shift();
            now = t.at;
            t.f();
            await settle();
        }
        now = end;
    }
    return {
        browser, sockets, sent, injected, updates, saved, receivers, tabs, timers, warnings,
        getFetchCalls: () => fetchCalls,
        advance,
    };
}

const PNG_DATA = "data:image/png;base64,iVBORw0KGgo=";
const tab = (id, extra) => ({
    id, windowId: 1, index: id, title: "T" + id, url: `https://s${id}.example/x`,
    audible: false, mutedInfo: { muted: false }, ...extra,
});

{   // Connects over authenticated loopback WS, syncs tabs, filters favicons with zero fetches
    const b = makeLadybirdBg({
        tabs: [
            tab(2, { audible: true, favIconUrl: "https://s2.example/favicon.ico" }),
            tab(1, { audible: true, favIconUrl: PNG_DATA }),
            tab(3, { audible: true, favIconUrl: "data:image/svg+xml;base64,PHN2Zz4=" }),
            tab(4, { audible: false }),
        ],
    });
    assert.equal(b.sockets.length, 1);
    assert.equal(b.sockets[0].url, `ws://127.0.0.1:47321/ws?token=${"a".repeat(64)}`);
    b.sockets[0].open();
    await settle();
    await b.advance(0);
    const snap = b.sockets[0].sent.at(-1);
    assert.equal(snap.type, "tabs");
    assert.deepEqual(snap.tabs.map(t => t.id), [1, 2, 3]);
    assert.equal(snap.tabs[0].favIconUrl, PNG_DATA, "inline raster data URI kept");
    assert.equal(snap.tabs[1].favIconUrl, "", "remote http/https favicon not fetched");
    assert.equal(snap.tabs[2].favIconUrl, "", "SVG data URI rejected");
    assert.equal(b.getFetchCalls(), 0, "must perform zero outbound favicon fetches");

    // Volume command injects page-hook (MAIN) and content (isolated) once, saves to storage.session, pushes update
    b.sockets[0].recv({ type: "set_volume", tabId: 1, volume: 30.6 });
    await settle();
    await b.advance(0);
    assert.deepEqual(
        b.injected.map(o => [o.target.tabId, o.target.allFrames, o.files[0], o.world]),
        [[1, true, "page-hook.js", "MAIN"], [1, true, "content.js", undefined]],
    );
    assert.deepEqual(b.sent, [[1, { type: "macshell-volume", volume: 31 }]]);
    assert.deepEqual(b.saved.at(-1), { vols: { 1: 31 } });
    assert.equal(b.sockets[0].sent.at(-1).tabs.find(t => t.id === 1).volume, 31);

    // Tab 1 goes silent below 100% -> stays listed; tab 2 goes silent at 100% -> drops out
    b.tabs[0].audible = false;
    b.tabs[1].audible = false;
    b.browser.tabs.onUpdated.fire(1, { audible: false });
    b.browser.tabs.onUpdated.fire(2, { audible: false });
    await b.advance(120);
    assert.deepEqual(b.sockets[0].sent.at(-1).tabs.map(t => t.id), [1, 3]);

    // Mute command + malformed commands ignored
    b.sockets[0].recv({ type: "set_muted", tabId: 3, muted: true });
    b.sockets[0].recv({ type: "set_muted", tabId: 3, muted: "yes" });
    b.sockets[0].recv({ type: "set_volume", tabId: "3", volume: 5 });
    b.sockets[0].recv({ type: "eval", tabId: 3 });
    await settle();
    assert.deepEqual(b.updates, [[3, { muted: true }]]);

    // content.js asks for tab level on first playback
    let got;
    const keep = b.browser.runtime.onMessage.fns[0]({ type: "macshell-get-volume" }, { tab: { id: 1 } }, v => { got = v; });
    assert.equal(keep, true);
    await settle();
    assert.equal(got, 31);

    // Removal forgets stored level
    b.browser.tabs.onRemoved.fire(1);
    assert.deepEqual(b.saved.at(-1), { vols: {} });
}

{   // Missing token refuses to connect and warns
    const b = makeLadybirdBg({ config: { port: 47321, token: "" } });
    await settle();
    assert.equal(b.sockets.length, 0);
    assert.equal(b.warnings.length, 1);
}

{   // Works cleanly when tabs.onReplaced is absent
    const b = makeLadybirdBg({ withOnReplaced: false, tabs: [tab(5, { audible: true })] });
    b.sockets[0].open();
    await settle();
    await b.advance(0);
    assert.deepEqual(b.sockets[0].sent.at(-1).tabs.map(t => t.id), [5]);
}

{   // Exponential backoff 1s -> 2s -> 4s, reset after connection holds > 10s, cap 60s
    const b = makeLadybirdBg({ wsThrows: false });
    assert.equal(b.sockets.length, 1);
    b.sockets[0].close();
    await b.advance(999); assert.equal(b.sockets.length, 1);
    await b.advance(1);   assert.equal(b.sockets.length, 2);
    b.sockets[1].close();
    await b.advance(1999); assert.equal(b.sockets.length, 2);
    await b.advance(1);    assert.equal(b.sockets.length, 3);
    b.sockets[2].open();
    await b.advance(11000);
    b.sockets[2].close();
    await b.advance(1000); assert.equal(b.sockets.length, 4);
    for (let i = 0; i < 12; i++) { b.sockets.at(-1).close(); await b.advance(60000); }
    assert.ok(b.timers.every(t => t.ms <= 60000), "backoff capped at 60 s");
}

{   // Rapid slider drag during async injection injects once and coalesces to final volume (BUG-219)
    const b = makeLadybirdBg({ tabs: [tab(9, { audible: true })], injectDelayTicks: 4 });
    b.sockets[0].open();
    await settle();
    for (const v of [90, 75, 60, 45, 30, 15]) {
        b.sockets[0].recv({ type: "set_volume", tabId: 9, volume: v });
    }
    await settle(60);
    assert.equal(b.injected.length, 2);
    assert.equal(b.sent.length, 1);
    assert.deepEqual(b.sent[0], [9, { type: "macshell-volume", volume: 15 }]);
}

{   // Shared content.js + page-hook.js work against a Promise-returning chrome global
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
    const msgs = event(), asked = [];
    const chrome = { runtime: { onMessage: msgs, sendMessage: async m => { asked.push(plain(m)); return 50; } } };
    const win = { document, HTMLMediaElement, CustomEvent, WeakRef, Symbol, Object, Math, Number };
    win.window = win;
    vm.runInContext(read("extension/page-hook.js"), vm.createContext(win));
    vm.runInContext(read("extension/content.js"), vm.createContext({ document, chrome, CustomEvent }));
    const el = new HTMLMediaElement();
    elements.push(el);
    el.play();
    await settle();
    assert.deepEqual(asked, [{ type: "macshell-get-volume" }]);
    assert.equal(el._v, 0.5);
    assert.equal(el.volume, 1);
}

console.log("tab mixer ladybird (mjs): ok");
