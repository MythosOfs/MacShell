// Runs the Helium Tab Mixer extension scripts in node:vm against fake chrome/DOM/WebAudio APIs.
//   node tests/test_helium_tab_mixer.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = f => readFileSync(new URL(`../contrib/helium-tab-mixer/extension/${f}`, import.meta.url), "utf8");
const plain = x => JSON.parse(JSON.stringify(x));   // objects from the vm realm fail deepStrictEqual
const tick = () => new Promise(r => setImmediate(r));
async function settle() { for (let i = 0; i < 20; i++) await tick(); }

function event() {
    const fns = [];
    return { addListener: f => fns.push(f), fire: (...a) => fns.map(f => f(...a)), fns };
}

// ── background.js ──
function background({ tabs = [], stored = {}, connectThrows = false } = {}) {
    const timers = [];
    const ports = [], sent = [], injected = [], updates = [], saved = [];
    const receivers = new Set();       // tab ids with a content script
    let now = 0;
    const port = () => {
        const p = { msgs: [], onMessage: event(), onDisconnect: event(), postMessage(m) { p.msgs.push(plain(m)); } };
        return p;
    };
    const chrome = {
        runtime: {
            connectNative(name) {
                assert.equal(name, "dev.macshell.helium_audio");
                if (connectThrows) throw new Error("no host");
                const p = port(); ports.push(p); return p;
            },
            getURL: p => "chrome-extension://id" + p,
            onMessage: event(),
            lastError: undefined,
        },
        storage: { session: { get: async () => ({ vols: stored }), set: async v => { saved.push(plain(v)); } } },
        tabs: {
            query: async () => tabs.map(t => ({ ...t })),
            onUpdated: event(), onRemoved: event(), onReplaced: event(),
            async sendMessage(id, m) { if (!receivers.has(id)) throw new Error("no receiver"); sent.push([id, plain(m)]); },
            async update(id, props) { updates.push([id, plain(props)]); },
        },
        scripting: { async executeScript(o) { injected.push(o); if (o.files[0] === "content.js") receivers.add(o.target.tabId); } },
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
    // fires due timers in order, advancing the clock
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
    return { chrome, ports, sent, injected, updates, saved, receivers, tabs, timers, advance, setNow: v => { now = v; } };
}

const tab = (id, extra) => ({ id, windowId: 1, index: id, title: "T" + id, url: `https://s${id}.example/x`, audible: false,
                              mutedInfo: { muted: false }, ...extra });

{   // connects at start, pushes the audible tabs, keeps muted / turned-down tabs that were audible
    const b = background({ tabs: [tab(2, { audible: true }), tab(1, { audible: true }), tab(3)] });
    await settle();
    assert.equal(b.ports.length, 1);
    await b.advance(0);
    const first = b.ports[0].msgs.at(-1);
    assert.equal(first.type, "tabs");
    assert.deepEqual(first.tabs.map(t => t.id), [1, 2]);                 // window/index order, silent tab 3 left out
    assert.deepEqual(Object.keys(first.tabs[0]).sort(), ["domain", "favIconUrl", "id", "muted", "title", "volume"]);
    assert.equal(first.tabs[0].domain, "s1.example");
    assert.match(first.tabs[0].favIconUrl, /^data:image\/png;base64,/);
    assert.equal(first.tabs[0].volume, 100);

    // the bridge turns tab 1 down: stored, pushed, and the tab's content script is injected once, then told
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: 1, volume: 30.6 });
    await settle(); await b.advance(0);
    assert.deepEqual(b.injected.map(o => [o.target.tabId, o.target.allFrames, o.files[0], o.world]),
                     [[1, true, "page-hook.js", "MAIN"], [1, true, "content.js", undefined]]);
    assert.deepEqual(b.sent, [[1, { type: "macshell-volume", volume: 31 }]]);
    assert.deepEqual(b.saved.at(-1), { vols: { 1: 31 } });
    assert.equal(b.ports[0].msgs.at(-1).tabs.find(t => t.id === 1).volume, 31);
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: 1, volume: 20 });
    await settle();
    assert.equal(b.injected.length, 2);                                   // receiver exists now: no second injection

    // tab 1 goes silent at 20 %: still listed; tab 2 goes silent at 100 %: drops out
    b.tabs[0].audible = false; b.tabs[1].audible = false;
    b.chrome.tabs.onUpdated.fire(1, { audible: false });
    b.chrome.tabs.onUpdated.fire(2, { audible: false });
    await b.advance(120);
    assert.deepEqual(b.ports[0].msgs.at(-1).tabs.map(t => [t.id, t.volume]), [[1, 20]]);

    // mute goes through tabs.update; bad commands are ignored
    b.ports[0].onMessage.fire({ type: "set_muted", tabId: 2, muted: true });
    b.ports[0].onMessage.fire({ type: "set_muted", tabId: 2, muted: "yes" });
    b.ports[0].onMessage.fire({ type: "set_volume", tabId: "2", volume: 5 });
    b.ports[0].onMessage.fire({ type: "eval", tabId: 2 });
    await settle();
    assert.deepEqual(b.updates, [[2, { muted: true }]]);

    // a frame that starts playing asks for its level
    let got;
    const keep = b.chrome.runtime.onMessage.fns[0]({ type: "macshell-get-volume" }, { tab: { id: 1 } }, v => { got = v; });
    assert.equal(keep, true);
    await settle();
    assert.equal(got, 20);
    assert.equal(b.chrome.runtime.onMessage.fns[0]({ type: "other" }, { tab: { id: 1 } }, () => {}), false);

    // closing the tab forgets its level
    b.chrome.tabs.onRemoved.fire(1);
    assert.deepEqual(b.saved.at(-1), { vols: {} });
    await b.advance(120);
    assert.deepEqual(b.ports[0].msgs.at(-1).tabs, []);

    // title changes of unlisted tabs do not push
    b.tabs.splice(0, 1);
    const n = b.ports[0].msgs.length;
    b.chrome.tabs.onUpdated.fire(7, { title: "x" });
    await b.advance(500);
    assert.equal(b.ports[0].msgs.length, n);
}

{   // reconnect with backoff 1 s, 2 s, 4 s ...; a connection that held for 10 s resets it
    const b = background();
    await settle();
    assert.equal(b.ports.length, 1);
    b.ports[0].onDisconnect.fire();
    await b.advance(999); assert.equal(b.ports.length, 1);
    await b.advance(1);   assert.equal(b.ports.length, 2);
    b.ports[1].onDisconnect.fire();
    await b.advance(1999); assert.equal(b.ports.length, 2);
    await b.advance(1);    assert.equal(b.ports.length, 3);
    b.ports[2].onDisconnect.fire();
    await b.advance(4000); assert.equal(b.ports.length, 4);
    await b.advance(20000);                                              // this one held
    b.ports[3].onDisconnect.fire();
    await b.advance(1000); assert.equal(b.ports.length, 5);
    for (let i = 0; i < 12; i++) { b.ports.at(-1).onDisconnect.fire(); await b.advance(60000); }
    assert.ok(b.timers.every(t => t.ms <= 60000), "backoff capped at 60 s");
    assert.equal(b.ports.length, 17);
}

{   // connectNative throwing schedules a retry instead of dying; stored levels survive a service-worker restart
    const b = background({ connectThrows: true, stored: { 4: 15 }, tabs: [tab(4, { audible: true })] });
    await settle();
    assert.equal(b.timers.length, 1);
    let got;
    b.chrome.runtime.onMessage.fns[0]({ type: "macshell-get-volume" }, { tab: { id: 4 } }, v => { got = v; });
    await settle();
    assert.equal(got, 15);
}

// ── content.js + page-hook.js in a fake page ──
function page() {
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
        disconnect(d) { const i = edges.findIndex(e => e[0] === this && (d === undefined || e[1] === d)); if (i >= 0) edges.splice(i, 1); }
    }
    class AudioDestinationNode extends AudioNode {}
    class BaseCtx { constructor() { this.destination = new AudioDestinationNode(this); this.currentTime = 3; } }
    class AudioContext extends BaseCtx {}
    class OfflineAudioContext extends BaseCtx {}
    class GainNode extends AudioNode {
        constructor(ctx, o) {
            super(ctx);
            const g = this;
            this.gain = { value: o.gain, setTargetAtTime(v, t, c) { g.gain.value = v; g.target = [v, t, c]; } };
        }
    }
    const msgs = event(), asked = [];
    const chrome = { runtime: { onMessage: msgs, sendMessage: async m => { asked.push(plain(m)); return 40; } } };
    const win = { document, HTMLMediaElement, AudioNode, AudioDestinationNode, AudioContext, OfflineAudioContext, GainNode,
                  CustomEvent, WeakRef, Symbol, Object, Math, Number };
    win.window = win;
    const main = vm.createContext(win);
    vm.runInContext(src("page-hook.js"), main);
    vm.runInContext(src("page-hook.js"), main);                         // injected twice: hooks must not stack
    const iso = vm.createContext({ document, chrome, CustomEvent });
    vm.runInContext(src("content.js"), iso);
    vm.runInContext(src("content.js"), iso);
    return { win, document, elements, edges, msgs, asked, HTMLMediaElement, AudioContext, OfflineAudioContext, GainNode, AudioNode };
}

{   // media: the page keeps seeing its own volume, the element plays at volume x tab level
    const p = page();
    const a = new p.HTMLMediaElement(); p.elements.push(a);
    a.volume = 0.5;
    assert.equal(a._v, 0.5);
    p.msgs.fns.forEach(f => f({ type: "macshell-volume", volume: 50 }));
    assert.equal(p.msgs.fns.length, 1);                                  // content.js guard
    assert.equal(a._v, 0.25);
    assert.equal(a.volume, 0.5);
    a.volume = 1;
    assert.equal(a._v, 0.5);
    assert.equal(a.volume, 1);
    assert.throws(() => { a.volume = 2; }, RangeError);                  // invalid values still throw natively
    const b = new p.HTMLMediaElement();                                  // created later, then played
    b.play();
    assert.equal(b.played, true);
    assert.equal(b._v, 0.5);
    assert.equal(b.volume, 1);
    p.msgs.fns[0]({ type: "macshell-volume", volume: 100 });
    assert.equal(a._v, 1); assert.equal(b._v, 1);
    p.msgs.fns[0]({ type: "macshell-volume", volume: "x" });             // malformed message ignored
    assert.equal(a._v, 1);
}

{   // the first playback asks the service worker once for the level (lazy), then applies it
    const p = page();
    const a = new p.HTMLMediaElement();
    a.play(); a.play();
    await settle();
    assert.deepEqual(p.asked, [{ type: "macshell-get-volume" }]);
    assert.equal(a._v, 0.4);
}

{   // a page that never plays never talks to the extension
    const p = page();
    new p.HTMLMediaElement().volume = 0.3;
    await settle();
    assert.deepEqual(p.asked, []);
}

{   // WebAudio: realtime destinations go through one gain per context, offline ones are untouched
    const p = page();
    const ctx = new p.AudioContext();
    const src1 = new p.AudioNode(ctx), src2 = new p.AudioNode(ctx);
    assert.equal(src1.connect(ctx.destination), ctx.destination);        // chaining sees the real destination
    src2.connect(ctx.destination);
    const gains = p.edges.filter(e => e[1] === ctx.destination).map(e => e[0]);
    assert.equal(gains.length, 1);
    assert.ok(gains[0] instanceof p.GainNode);
    assert.ok(p.edges.some(e => e[0] === src1 && e[1] === gains[0]));
    assert.ok(p.edges.some(e => e[0] === src2 && e[1] === gains[0]));
    p.msgs.fns[0]({ type: "macshell-volume", volume: 25 });
    assert.equal(gains[0].gain.value, 0.25);
    assert.deepEqual(gains[0].target, [0.25, 3, 0.015]);
    src1.disconnect(ctx.destination);
    assert.ok(!p.edges.some(e => e[0] === src1));
    assert.ok(p.edges.some(e => e[0] === gains[0] && e[1] === ctx.destination));
    const off = new p.OfflineAudioContext();
    new p.AudioNode(off).connect(off.destination);
    assert.ok(p.edges.some(e => e[1] === off.destination && !(e[0] instanceof p.GainNode)));
    // a context created after the level was set starts at that level
    const ctx2 = new p.AudioContext();
    new p.AudioNode(ctx2).connect(ctx2.destination);
    assert.equal(p.edges.find(e => e[1] === ctx2.destination)[0].gain.value, 0.25);
}

{   // MacBar.qml heliumParse: the shell side of the bridge protocol
    const qml = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
    const at = qml.indexOf("function heliumParse(");
    assert.notEqual(at, -1);
    let end = qml.indexOf("{", at) + 1;
    for (let depth = 1; depth > 0; end++) depth += qml[end] === "{" ? 1 : qml[end] === "}" ? -1 : 0;
    const parse = new Function(`return (${qml.slice(at, end)})`)();
    const icon = "data:image/png;base64,AAAA";
    const line = tabs => JSON.stringify({ type: "tabs", tabs });
    const r = parse(line([{ id: 3, title: "A", muted: true, volume: 40, favIconUrl: icon },
                          { id: 5, title: "B", favIconUrl: "file:///etc/passwd" }, { id: "x" }, null]), []);
    assert.deepEqual(r.ids, [3, 5]);
    assert.deepEqual(r.tabs[0], { id: 3, title: "A", domain: "", muted: true, volume: 40, favIconUrl: icon });
    assert.equal(r.tabs[1].favIconUrl, "");                               // only inline raster icons reach the Image
    assert.equal(parse(line([{ id: 5, favIconUrl: "https://x/i.png" }]), []).tabs[0].favIconUrl, "");
    const same = parse(line([{ id: 3, volume: 10 }, { id: 5 }]), r.ids);
    assert.equal(same.ids, r.ids);                                       // same tab set: the Repeater model is kept
    assert.notEqual(parse(line([{ id: 5 }, { id: 3 }]), r.ids).ids, r.ids);
    assert.equal(parse('{"type":"pong"}', []), null);
    assert.equal(parse("garbage", []), null);
}

console.log("helium tab mixer: ok");
