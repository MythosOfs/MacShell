// MacShell Tab Mixer, Ladybird background script: reports audible tabs to ladybird-audio-bridge.py over an
// authenticated loopback WebSocket (Ladybird 2026.51.1 does not implement runtime.connectNative) and applies per-tab
// commands. Mute uses tabs.update; volume is scaled inside each frame by the shared content.js + page-hook.js.
"use strict";

const ext = typeof browser !== "undefined" ? browser : chrome;
const CFG = globalThis.MACSHELL_LADYBIRD_CONFIG || {};
const WS_PORT = Number.isInteger(CFG.port) && CFG.port > 0 && CFG.port <= 65535 ? CFG.port : 47321;
const WS_TOKEN = typeof CFG.token === "string" ? CFG.token : "";
const MSG_VOLUME = "macshell-volume";
const MSG_GET = "macshell-get-volume";
const ICON_RE = /^data:image\/(?:png|jpeg|gif|webp|x-icon|vnd\.microsoft\.icon);base64,[A-Za-z0-9+/]+={0,2}$/;
const MAX_ICON = 48 * 1024;
const vols = new Map();         // tabId -> 0..99 (100 = default, not stored)
const seen = new Set();         // tabs that were audible since the browser started
const injectedTabs = new Set(); // tabs where script injection was already attempted for this document
const injecting = new Map();    // tabId -> in-flight injection Promise
const sending = new Map();      // tabId -> in-flight volume-delivery loop Promise
const pendingVol = new Map();   // tabId -> latest queued volume waiting for in-flight delivery
let listed = new Set();         // tab ids in the last snapshot
let ws = null, connectedAt = 0, backoff = 1000, retryTimer = null, pushTimer = null;

function clampVolume(v) {
    v = Math.round(Number(v));
    return Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 100;
}
function volumeOf(id) { return vols.has(id) ? vols.get(id) : 100; }

function shouldList(tab) {
    if (tab.audible) return true;
    return seen.has(tab.id) && (!!(tab.mutedInfo && tab.mutedInfo.muted) || volumeOf(tab.id) < 100);
}
function domainOf(url) {
    try { return new URL(url).hostname; } catch (e) { return ""; }
}
// Ladybird 2026.51.1 has no /_favicon/ local cache endpoint, and our CSP keeps connect-src strictly loopback-only so
// the background page never makes outbound requests. Accept inline raster data: URIs only; MacShell draws a globe
// glyph for empty favIconUrl.
function iconFor(tab) {
    const icon = tab && typeof tab.favIconUrl === "string" ? tab.favIconUrl : "";
    return icon.length <= MAX_ICON && ICON_RE.test(icon) ? icon : "";
}

const session = ext.storage && ext.storage.session;
const ready = session
    ? session.get("vols").then(r => {
        for (const [k, v] of Object.entries((r && r.vols) || {})) vols.set(Number(k), clampVolume(v));
    }).catch(() => {})
    : Promise.resolve();

function saveVols() {
    if (session) session.set({ vols: Object.fromEntries(vols) }).catch(() => {});
}

async function snapshot() {
    await ready;
    const tabs = await ext.tabs.query({});
    for (const t of tabs) if (t.audible) seen.add(t.id);
    const shown = tabs.filter(shouldList).sort((a, b) => a.windowId - b.windowId || a.index - b.index);
    listed = new Set(shown.map(t => t.id));
    return shown.map(t => ({
        id: t.id,
        title: t.title || domainOf(t.url) || "Tab",
        domain: domainOf(t.url),
        muted: !!(t.mutedInfo && t.mutedInfo.muted),
        volume: volumeOf(t.id),
        favIconUrl: iconFor(t),
    }));
}

function sendMsg(msg) {
    if (!ws || ws.readyState !== 1) return false;
    try { ws.send(JSON.stringify(msg)); return true; } catch (e) { return false; }
}
function schedulePush(delay) {
    if (!ws || ws.readyState !== 1 || pushTimer) return;
    pushTimer = setTimeout(async () => {
        pushTimer = null;
        try { sendMsg({ type: "tabs", tabs: await snapshot() }); } catch (e) { /* tabs API went away mid-query */ }
    }, delay === undefined ? 120 : delay);
}

// ── loopback WebSocket with backoff: 1 s, 2 s, 4 s ... 60 s; a connection that held for 10 s resets it ──
function wsUrl() {
    return "ws://127.0.0.1:" + WS_PORT + "/ws?token=" + encodeURIComponent(WS_TOKEN);
}
function connect() {
    if (ws || retryTimer) return;
    if (!WS_TOKEN) {
        if (typeof console !== "undefined" && console.warn)
            console.warn("macshell-tab-mixer: missing bridge token in ladybird-config.js");
        return;
    }
    let sock;
    try {
        sock = new WebSocket(wsUrl());
    } catch (e) {
        retry();
        return;
    }
    ws = sock;
    let opened = false;
    sock.onopen = () => {
        if (ws !== sock) return;
        opened = true;
        connectedAt = Date.now();
        schedulePush(0);
    };
    sock.onmessage = ev => {
        if (ws !== sock || typeof ev.data !== "string") return;
        let msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        onHostMessage(msg);
    };
    sock.onerror = () => {
        /* onclose handles reconnect */
    };
    sock.onclose = () => {
        if (ws !== sock) return;
        ws = null;
        if (pushTimer) { clearTimeout(pushTimer); pushTimer = null; }
        if (opened && Date.now() - connectedAt > 10000) backoff = 1000;
        retry();
    };
}
function retry() {
    retryTimer = setTimeout(() => { retryTimer = null; connect(); }, backoff);
    backoff = Math.min(backoff * 2, 60000);
}

const PERMANENT_INJECT_ERROR = /(?:chrome|devtools|edge|about|view-source):\/\/|chrome-extension:\/\/|extension gallery|extensions gallery|cannot be scripted|missing host permission/i;

function isPermanentInjectError(e) {
    return PERMANENT_INJECT_ERROR.test(String((e && e.message) || e));
}

function ensureInjected(tabId) {
    if (injecting.has(tabId)) return injecting.get(tabId);
    if (injectedTabs.has(tabId)) return Promise.resolve(false);
    const p = (async () => {
        try {
            await ext.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["page-hook.js"], world: "MAIN" });
            await ext.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["content.js"] });
            injectedTabs.add(tabId);
            return true;
        } catch (e) {
            if (isPermanentInjectError(e)) injectedTabs.add(tabId);
            return false;
        } finally {
            injecting.delete(tabId);
        }
    })();
    injecting.set(tabId, p);
    return p;
}

// Same serialized/coalesced per-tab delivery as the Chromium extension (BUG-219).
function sendVolume(tabId, volume) {
    pendingVol.set(tabId, volume);
    if (sending.has(tabId)) return sending.get(tabId);
    const p = (async () => {
        try {
            while (pendingVol.has(tabId)) {
                const v = pendingVol.get(tabId);
                pendingVol.delete(tabId);
                const msg = { type: MSG_VOLUME, volume: v };
                try {
                    await ext.tabs.sendMessage(tabId, msg);
                } catch (e) {
                    const ok = await ensureInjected(tabId);
                    if (!ok) continue;
                    const latest = pendingVol.has(tabId) ? pendingVol.get(tabId) : v;
                    pendingVol.delete(tabId);
                    try { await ext.tabs.sendMessage(tabId, { type: MSG_VOLUME, volume: latest }); }
                    catch (e2) { /* tab closed or navigated during injection */ }
                }
            }
        } finally {
            sending.delete(tabId);
        }
    })();
    sending.set(tabId, p);
    return p;
}

async function onHostMessage(msg) {
    if (!msg || typeof msg !== "object" || !Number.isInteger(msg.tabId)) return;
    await ready;
    if (msg.type === "set_volume") {
        const v = clampVolume(msg.volume);
        if (v === volumeOf(msg.tabId)) return;
        if (v >= 100) vols.delete(msg.tabId); else vols.set(msg.tabId, v);
        saveVols();
        schedulePush(0);
        await sendVolume(msg.tabId, v);
    } else if (msg.type === "set_muted" && typeof msg.muted === "boolean") {
        try { await ext.tabs.update(msg.tabId, { muted: msg.muted }); } catch (e) { /* tab is gone */ }
    }
}

ext.tabs.onUpdated.addListener((tabId, info) => {
    if (info.status === "loading" || "url" in info) injectedTabs.delete(tabId);
    if ("audible" in info || "mutedInfo" in info) { if (info.audible) seen.add(tabId); schedulePush(); }
    else if (listed.has(tabId) && ("title" in info || "favIconUrl" in info || "url" in info)) schedulePush();
});
ext.tabs.onRemoved.addListener(tabId => {
    seen.delete(tabId);
    injectedTabs.delete(tabId);
    injecting.delete(tabId);
    pendingVol.delete(tabId);
    if (vols.delete(tabId)) saveVols();
    if (listed.has(tabId)) schedulePush();
});
if (ext.tabs.onReplaced && typeof ext.tabs.onReplaced.addListener === "function") {
    ext.tabs.onReplaced.addListener((added, removed) => {
        injectedTabs.delete(removed);
        injecting.delete(removed);
        pendingVol.delete(removed);
        if (vols.has(removed)) { vols.set(added, vols.get(removed)); vols.delete(removed); saveVols(); }
        if (seen.delete(removed)) seen.add(added);
        schedulePush();
    });
}
ext.runtime.onMessage.addListener((msg, sender, reply) => {
    if (!msg || msg.type !== MSG_GET || !sender.tab) return false;
    ready.then(() => reply(volumeOf(sender.tab.id)));
    return true;
});

connect();
