// MacShell Tab Mixer, service worker: reports the tabs that play sound to the native bridge (helium-audio-bridge.py)
// and applies the bridge's per-tab commands. Mute uses chrome.tabs.update; volume is sent to the tab's frames, where
// page-hook.js scales <video>/<audio> and WebAudio output (no tabCapture, so no "sharing this tab" indicator).
"use strict";

const HOST = "dev.macshell.helium_audio";
const MSG_VOLUME = "macshell-volume";
const MSG_GET = "macshell-get-volume";
const vols = new Map();     // tabId -> 0..99 (100 = default, not stored)
const seen = new Set();     // tabs that were audible since the browser started
const icons = new Map();    // origin -> data: URL ("" when there is none)
const injectedTabs = new Set(); // tabs where script injection was already attempted for this document
const injecting = new Map();    // tabId -> in-flight injection Promise
const sending = new Map();      // tabId -> in-flight volume-delivery loop Promise
const pendingVol = new Map();   // tabId -> latest queued volume waiting for in-flight delivery
let listed = new Set();     // tab ids in the last snapshot
let port = null, connectedAt = 0, backoff = 1000, retryTimer = null, pushTimer = null;

function clampVolume(v) {
    v = Math.round(Number(v));
    return Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 100;
}
function volumeOf(id) { return vols.has(id) ? vols.get(id) : 100; }

// a tab is listed while it plays, and afterwards only if it is muted or turned down (so dragging to 0 % or muting
// does not make the row vanish under the pointer); a tab at 100 % that went silent drops out
function shouldList(tab) {
    if (tab.audible) return true;
    return seen.has(tab.id) && (!!(tab.mutedInfo && tab.mutedInfo.muted) || volumeOf(tab.id) < 100);
}
function domainOf(url) {
    try { return new URL(url).hostname; } catch (e) { return ""; }
}

const ready = chrome.storage.session.get("vols").then(r => {
    for (const [k, v] of Object.entries((r && r.vols) || {})) vols.set(Number(k), clampVolume(v));
}).catch(() => {});
function saveVols() {
    chrome.storage.session.set({ vols: Object.fromEntries(vols) }).catch(() => {});
}

// the browser's own favicon cache (permission "favicon"): no network request, and the shell gets a small data: URL
async function iconFor(tab) {
    let origin;
    try {
        const u = new URL(tab.url);
        if (u.protocol !== "http:" && u.protocol !== "https:") return "";
        origin = u.origin;
    } catch (e) { return ""; }
    if (icons.has(origin)) return icons.get(origin);
    let data = "";
    try {
        const r = await fetch(chrome.runtime.getURL("/_favicon/") + "?pageUrl=" + encodeURIComponent(origin + "/") + "&size=32");
        const type = (r.headers.get("content-type") || "image/png").split(";")[0];
        const bytes = new Uint8Array(await r.arrayBuffer());
        if (r.ok && bytes.length > 0 && bytes.length < 32768 && /^image\/(png|jpeg|gif|webp|x-icon|vnd\.microsoft\.icon)$/.test(type)) {
            let bin = "";
            for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
            data = "data:" + type + ";base64," + btoa(bin);
        }
    } catch (e) { data = ""; }
    if (icons.size > 200) icons.clear();
    icons.set(origin, data);
    return data;
}

async function snapshot() {
    await ready;
    const tabs = await chrome.tabs.query({});
    for (const t of tabs) if (t.audible) seen.add(t.id);
    const shown = tabs.filter(shouldList).sort((a, b) => a.windowId - b.windowId || a.index - b.index);
    listed = new Set(shown.map(t => t.id));
    const out = [];
    for (const t of shown) {
        out.push({
            id: t.id,
            title: t.title || domainOf(t.url) || "Tab",
            domain: domainOf(t.url),
            muted: !!(t.mutedInfo && t.mutedInfo.muted),
            volume: volumeOf(t.id),
            favIconUrl: await iconFor(t),
        });
    }
    return out;
}

function post(msg) {
    if (!port) return false;
    try { port.postMessage(msg); return true; } catch (e) { return false; }
}
function schedulePush(delay) {
    if (!port || pushTimer) return;
    pushTimer = setTimeout(async () => {
        pushTimer = null;
        try { post({ type: "tabs", tabs: await snapshot() }); } catch (e) { /* tabs API went away mid-query */ }
    }, delay === undefined ? 120 : delay);
}

// ── native port with backoff: 1 s, 2 s, 4 s ... 60 s; a connection that held for 10 s resets it ──
function connect() {
    if (port || retryTimer) return;
    try {
        port = chrome.runtime.connectNative(HOST);
    } catch (e) {
        port = null;
        retry();
        return;
    }
    connectedAt = Date.now();
    port.onMessage.addListener(onHostMessage);
    port.onDisconnect.addListener(() => {
        void chrome.runtime.lastError;      // "native host has exited" / "not found" is expected here
        port = null;
        if (pushTimer) { clearTimeout(pushTimer); pushTimer = null; }
        if (Date.now() - connectedAt > 10000) backoff = 1000;
        retry();
    });
    schedulePush(0);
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
            await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["page-hook.js"], world: "MAIN" });
            await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files: ["content.js"] });
            injectedTabs.add(tabId);
            return true;
        } catch (e) {
            if (isPermanentInjectError(e)) injectedTabs.add(tabId);
            /* chrome:// pages, the web store, closed tab */
            return false;
        } finally {
            injecting.delete(tabId);
        }
    })();
    injecting.set(tabId, p);
    return p;
}

// BUG-219: serialize/coalesce per-tab volume delivery and inject at most once per tab document,
// preventing concurrent executeScript races and out-of-order volume updates on rapid slider drags.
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
                    await chrome.tabs.sendMessage(tabId, msg);
                } catch (e) {
                    const ok = await ensureInjected(tabId);
                    if (!ok) continue;
                    // Use the latest volume if newer slider steps arrived while executeScript was running.
                    const latest = pendingVol.has(tabId) ? pendingVol.get(tabId) : v;
                    pendingVol.delete(tabId);
                    try { await chrome.tabs.sendMessage(tabId, { type: MSG_VOLUME, volume: latest }); }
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
        try { await chrome.tabs.update(msg.tabId, { muted: msg.muted }); } catch (e) { /* tab is gone */ }
    }
}

chrome.tabs.onUpdated.addListener((tabId, info) => {
    if (info.status === "loading" || "url" in info) injectedTabs.delete(tabId);
    if ("audible" in info || "mutedInfo" in info) { if (info.audible) seen.add(tabId); schedulePush(); }
    else if (listed.has(tabId) && ("title" in info || "favIconUrl" in info || "url" in info)) schedulePush();
});
chrome.tabs.onRemoved.addListener(tabId => {
    seen.delete(tabId);
    injectedTabs.delete(tabId);
    injecting.delete(tabId);
    pendingVol.delete(tabId);
    if (vols.delete(tabId)) saveVols();
    if (listed.has(tabId)) schedulePush();
});
chrome.tabs.onReplaced.addListener((added, removed) => {
    injectedTabs.delete(removed);
    injecting.delete(removed);
    pendingVol.delete(removed);
    if (vols.has(removed)) { vols.set(added, vols.get(removed)); vols.delete(removed); saveVols(); }
    if (seen.delete(removed)) seen.add(added);
    schedulePush();
});
// a frame that starts playing asks once for its tab's level (page-hook.js -> content.js -> here)
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
    if (!msg || msg.type !== MSG_GET || !sender.tab) return false;
    ready.then(() => reply(volumeOf(sender.tab.id)));
    return true;
});

connect();
