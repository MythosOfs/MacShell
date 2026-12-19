// Wave 21 regression tests for contrib/helium-tab-mixer (BUG-218, BUG-219).
//   node tests/test_hillclimb_wave21_contrib.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = f => readFileSync(new URL(`../contrib/helium-tab-mixer/extension/${f}`, import.meta.url), "utf8");
const plain = x => JSON.parse(JSON.stringify(x));
const tick = () => new Promise(r => setImmediate(r));
async function settle(n = 30) { for (let i = 0; i < n; i++) await tick(); }

function event() {
    const fns = [];
    return { addListener: f => fns.push(f), fire: (...a) => fns.map(f => f(...a)), fns };
}

// ── BUG-218: page-hook.js must not double-scale media routed via WebAudio ──
function makePage() {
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

    const edges = [];
    class AudioNode {
        constructor(ctx) { this.context = ctx; }
        connect(d) { edges.push([this, d]); return d; }
        disconnect(d) {
            const i = edges.findIndex(e => e[0] === this && (d === undefined || e[1] === d));
            if (i >= 0) edges.splice(i, 1);
        }
    }
    class AudioDestinationNode extends AudioNode {}
    class MediaElementAudioSourceNode extends AudioNode {
        constructor(ctx, opts) {
            super(ctx);
            if (!opts || !(opts.mediaElement instanceof HTMLMediaElement)) throw new TypeError("bad mediaElement");
            this.mediaElement = opts.mediaElement;
        }
    }
    class BaseCtx {
        constructor() { this.destination = new AudioDestinationNode(this); this.currentTime = 1; }
    }
    class AudioContext extends BaseCtx {
        createMediaElementSource(el) {
            return new MediaElementAudioSourceNode(this, { mediaElement: el });
        }
    }
    class OfflineAudioContext extends BaseCtx {}
    class GainNode extends AudioNode {
        constructor(ctx, o) {
            super(ctx);
            const g = this;
            this.gain = { value: o.gain, setTargetAtTime(v, t, c) { g.gain.value = v; g.target = [v, t, c]; } };
        }
    }

    const msgs = event(), asked = [];
    const chrome = { runtime: { onMessage: msgs, sendMessage: async m => { asked.push(plain(m)); return 100; } } };
    const win = {
        document, HTMLMediaElement, AudioNode, AudioDestinationNode, AudioContext, OfflineAudioContext,
        GainNode, MediaElementAudioSourceNode, CustomEvent, WeakRef, Symbol, Object, Math, Number,
    };
    win.window = win;
    const main = vm.createContext(win);
    vm.runInContext(src("page-hook.js"), main);
    const iso = vm.createContext({ document, chrome, CustomEvent });
    vm.runInContext(src("content.js"), iso);
    return {
        win, document, elements, edges, msgs, asked,
        HTMLMediaElement, AudioContext, OfflineAudioContext, GainNode, AudioNode,
        MediaElementAudioSourceNode: main.MediaElementAudioSourceNode,
    };
}

{   // BUG-218 case 1: element scaled at 50% BEFORE createMediaElementSource -> must un-scale element, keep GainNode 0.5
    const p = makePage();
    const el = new p.HTMLMediaElement();
    p.elements.push(el);
    p.msgs.fns[0]({ type: "macshell-volume", volume: 50 });
    assert.equal(el._v, 0.5, "unrouted element plays at 50%");

    const ctx = new p.AudioContext();
    const srcNode = ctx.createMediaElementSource(el);
    srcNode.connect(ctx.destination);
    const masterGain = p.edges.find(e => e[1] === ctx.destination)[0];
    assert.ok(masterGain instanceof p.GainNode);
    assert.equal(el._v, 1, "routed element native volume restored to userVol (no double scaling)");
    assert.equal(el.volume, 1, "page still reads its own volume");
    assert.equal(masterGain.gain.value, 0.5, "GainNode applies the 50% tab factor");
    assert.ok(Math.abs(el._v * masterGain.gain.value - 0.5) < 1e-9, "effective volume is 50%, not 25%");

    // Page adjusts element volume while routed
    el.volume = 0.8;
    assert.equal(el.volume, 0.8);
    assert.equal(el._v, 0.8, "routed element keeps user volume natively");
    assert.ok(Math.abs(el._v * masterGain.gain.value - 0.4) < 1e-9, "effective volume is 0.8 * 0.5 = 0.4");

    // Tab volume changes while routed
    p.msgs.fns[0]({ type: "macshell-volume", volume: 30 });
    assert.equal(el._v, 0.8, "routed element stays at user volume on tab factor change");
    assert.equal(masterGain.gain.value, 0.3);
    assert.ok(Math.abs(el._v * masterGain.gain.value - 0.24) < 1e-9);
}

{   // BUG-218 case 2: createMediaElementSource called BEFORE tab factor changes + sibling unrouted element
    const p = makePage();
    const routedEl = new p.HTMLMediaElement();
    const directEl = new p.HTMLMediaElement();
    routedEl.volume = 0.6;
    directEl.volume = 0.6;
    p.elements.push(routedEl, directEl);

    const ctx = new p.AudioContext();
    ctx.createMediaElementSource(routedEl).connect(ctx.destination);
    const masterGain = p.edges.find(e => e[1] === ctx.destination)[0];

    p.msgs.fns[0]({ type: "macshell-volume", volume: 50 });
    assert.equal(routedEl._v, 0.6, "routed element is not scaled on HTMLMediaElement.volume");
    assert.equal(masterGain.gain.value, 0.5);
    assert.ok(Math.abs(routedEl._v * masterGain.gain.value - 0.3) < 1e-9);
    assert.ok(Math.abs(directEl._v - 0.3) < 1e-9, "non-routed sibling still scales via volume");
}

{   // BUG-218 case 3: new MediaElementAudioSourceNode(ctx, { mediaElement }) constructor form
    const p = makePage();
    const el = new p.HTMLMediaElement();
    p.elements.push(el);
    p.msgs.fns[0]({ type: "macshell-volume", volume: 50 });
    assert.equal(el._v, 0.5);

    const ctx = new p.AudioContext();
    const srcNode = new p.MediaElementAudioSourceNode(ctx, { mediaElement: el });
    srcNode.connect(ctx.destination);
    const masterGain = p.edges.find(e => e[1] === ctx.destination)[0];
    assert.equal(el._v, 1, "constructor-routed element un-scaled natively");
    assert.equal(masterGain.gain.value, 0.5);
    assert.ok(Math.abs(el._v * masterGain.gain.value - 0.5) < 1e-9);
}

// ── BUG-219: background.js sendVolume must inject once per tab and coalesce rapid slider steps ──
function makeBackground({ tabs = [], injectDelayTicks = 0, sendDelayTicks = 0, failInject = () => false } = {}) {
    const timers = [];
    const ports = [], sent = [], injected = [];
    const receivers = new Set();
    let now = 0;

    async function delayTicks(n) {
        for (let i = 0; i < n; i++) await tick();
    }

    const chrome = {
        runtime: {
            connectNative() {
                const p = { msgs: [], onMessage: event(), onDisconnect: event(), postMessage(m) { p.msgs.push(plain(m)); } };
                ports.push(p);
                return p;
            },
            getURL: p => "chrome-extension://id" + p,
            onMessage: event(),
            lastError: undefined,
        },
        storage: { session: { get: async () => ({ vols: {} }), set: async () => {} } },
        tabs: {
            query: async () => tabs.map(t => ({ ...t })),
            onUpdated: event(), onRemoved: event(), onReplaced: event(),
            async sendMessage(id, m) {
                if (sendDelayTicks > 0) await delayTicks(sendDelayTicks);
                if (!receivers.has(id)) throw new Error("no receiver");
                sent.push([id, plain(m)]);
            },
            async update() {},
        },
        scripting: {
            async executeScript(o) {
                injected.push(plain(o));
                if (injectDelayTicks > 0) await delayTicks(injectDelayTicks);
                if (failInject(o)) throw new Error("cannot access chrome:// URL");
                if (o.files[0] === "content.js") receivers.add(o.target.tabId);
            },
        },
    };
    const fetch = async () => ({
        ok: true, headers: { get: () => "image/png" }, arrayBuffer: async () => new Uint8Array([137, 80, 78, 71]).buffer,
    });
    const ctx = {
        chrome, fetch, btoa, URL, encodeURIComponent, console,
        Date: { now: () => now },
        setTimeout: (f, ms) => { const t = { f, ms, at: now + ms }; timers.push(t); return t; },
        clearTimeout: t => { const i = timers.indexOf(t); if (i >= 0) timers.splice(i, 1); },
    };
    vm.runInNewContext(src("background.js"), ctx);
    return { chrome, ports, sent, injected, receivers };
}

const tab = id => ({ id, windowId: 1, index: id, title: "T" + id, url: `https://s${id}.example/`, audible: true, mutedInfo: { muted: false } });

{   // BUG-219 case 1: 10 rapid slider steps while executeScript is in-flight -> inject ONCE, deliver final value 10
    const b = makeBackground({ tabs: [tab(1)], injectDelayTicks: 4 });
    await settle();
    for (const v of [90, 80, 70, 60, 50, 40, 30, 20, 15, 10]) {
        b.ports[0].onMessage.fire({ type: "set_volume", tabId: 1, volume: v });
    }
    await settle(60);
    assert.equal(b.injected.length, 2, "must inject page-hook.js and content.js only once across 10 slider steps");
    assert.deepEqual(b.injected.map(o => o.files[0]), ["page-hook.js", "content.js"]);
    assert.equal(b.sent.length, 1, "intermediate slider steps during injection coalesce into latest volume");
    assert.deepEqual(b.sent[0], [1, { type: "macshell-volume", volume: 10 }]);
}

{   // BUG-219 case 2: uninjectable tab (e.g. chrome://) is not re-injected on every slider tick, resets on navigation
    let allow = false;
    const b = makeBackground({ tabs: [tab(2)], injectDelayTicks: 2, failInject: () => !allow });
    await settle();
    for (const v of [80, 70, 60, 50, 40]) {
        b.ports[0].onMessage.fire({ type: "set_volume", tabId: 2, volume: v });
        await settle(10);
    }
    assert.equal(b.injected.length, 1, "failed injection must not retry on every slider tick for the same document");
    assert.equal(b.sent.length, 0);

    // Tab navigates to a normal HTTPS page -> injection is allowed again
    allow = true;
    b.chrome.tabs.onUpdated.fire(2, { status: "loading", url: "https://music.example/" });
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: 2, volume: 35 });
    await settle(20);
    assert.equal(b.injected.length, 3, "after navigation, injects page-hook.js + content.js once");
    assert.deepEqual(b.sent.at(-1), [2, { type: "macshell-volume", volume: 35 }]);
}

{   // BUG-219 case 3: rapid slider drag on already-injected tab with async sendMessage coalesces and preserves final order
    const b = makeBackground({ tabs: [tab(3)], sendDelayTicks: 3 });
    b.receivers.add(3);
    await settle();
    for (const v of [90, 80, 70, 60, 50, 40, 30, 20]) {
        b.ports[0].onMessage.fire({ type: "set_volume", tabId: 3, volume: v });
    }
    await settle(40);
    assert.equal(b.injected.length, 0);
    assert.ok(b.sent.length <= 2, `expected coalesced sends (<=2), got ${b.sent.length}`);
    assert.deepEqual(b.sent.at(-1), [3, { type: "macshell-volume", volume: 20 }], "final delivered volume must be 20");
}

{   // BUG-219 case 4: tabs.onRemoved clears injection state so a later tab with same id injects cleanly
    const b = makeBackground({ tabs: [tab(4)] });
    await settle();
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: 4, volume: 60 });
    await settle();
    assert.equal(b.injected.length, 2);
    b.chrome.tabs.onRemoved.fire(4);
    b.receivers.delete(4);
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: 4, volume: 45 });
    await settle();
    assert.equal(b.injected.length, 4);
    assert.deepEqual(b.sent.at(-1), [4, { type: "macshell-volume", volume: 45 }]);
}

console.log("hillclimb wave 21 contrib (mjs): ok");
