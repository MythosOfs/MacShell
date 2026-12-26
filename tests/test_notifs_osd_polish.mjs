// Item 1319: notification delete/close bookkeeping, AI summary unread scope and hardware-key OSD force.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { hostFunction, qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const macBarRaw = read("MacShell/MacBar.qml");
const qml = qmlSource("MacBar.qml", "root.");

function spec(name) {
    const marker = `function ${name}(`;
    const sigStart = qml.indexOf(marker);
    assert.ok(sigStart >= 0, `Could not find ${marker}`);
    const paramsEnd = qml.indexOf(")", sigStart + marker.length);
    const params = qml.slice(sigStart + marker.length, paramsEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bodyStart = qml.indexOf("{", paramsEnd);
    let depth = 0;
    for (let i = bodyStart; i < qml.length; i++) {
        if (qml[i] === "{") depth++;
        else if (qml[i] === "}" && --depth === 0) return { params, body: qml.slice(bodyStart + 1, i) };
    }
    throw new Error(`Unclosed function ${name}`);
}
function fn(name, ...globals) {
    const s = spec(name);
    return globals.includes("root") ? hostFunction([...s.params, ...globals], s.body) : new Function(...s.params, ...globals, s.body);
}
function scoped(name, state) {
    const s = spec(name);
    return new Function("root", `with (root) { return function ${name}(${s.params.join(",")}) {${s.body}}; }`)(state);
}
// backend code calls its own notifDecAppCount directly; do not fake it on the root context
function backendFn(name, ...extra) {
    const s = spec(name), dec = spec("notifDecAppCount");
    const helper = `function notifDecAppCount(${dec.params.join(",")}) {${dec.body}}`;
    return new Function(...s.params, ...extra, `${helper}\n${s.body}`);
}
function makeListModel(rows) {
    return {
        rows,
        get count() { return rows.length; },
        get(i) { return rows[i]; },
        insert(i, rec) { rows.splice(i, 0, { ...rec }); },
        remove(i) { rows.splice(i, 1); },
        setProperty(i, role, val) { rows[i][role] = val; },
    };
}
const idxOf = (m, id) => m.rows.findIndex((r) => r.nid === id);
const aiSrc = read("MacShell/NotifAi.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const NotifAiLogic = vm.runInNewContext(aiSrc + "\n({ summaryTargets, targetKey, languageFor, appKey });", {});

// app counts follow only the unread prefix, not already-read history
{
    const recompute = fn("recomputeNotifAppCounts", "root", "notifHist");
    const hist = makeListModel([
        { nid: 4, app: "Chat" }, { nid: 3, app: "Mail" },
        { nid: 2, app: "Chat" }, { nid: 1, app: "Chat" },
    ]);
    const root = { notifUnread: 2, notifAppCounts: {} };
    recompute(root, hist);
    assert.deepEqual(root.notifAppCounts, { chat: 1, mail: 1 }, "read Chat cards must not count as unread app badges");
    root.notifUnread = 0;
    recompute(root, hist);
    assert.deepEqual(root.notifAppCounts, {}, "no unread notifications means no badges");
    root.notifUnread = 9;
    recompute(root, hist);
    assert.deepEqual(root.notifAppCounts, { chat: 3, mail: 1 });
    hist.setProperty(0, "badgeCounted", false);
    root.notifUnread = 2;
    recompute(root, hist);
    assert.deepEqual(root.notifAppCounts, { mail: 1 }, "a cleared badge is not resurrected by recompute");
}

// AI summaries are based on unread bursts only
{
    const refresh = fn("notifRefreshSummaries", "root", "NotifAiLogic");
    const rows = [
        { nid: 10, app: "Chat", summary: "a", body: "" },
        { nid: 9, app: "Chat", summary: "b", body: "" },
        { nid: 8, app: "Chat", summary: "c", body: "" },
        { nid: 7, app: "Chat", summary: "old", body: "" },
    ];
    const asked = [];
    const root = {
        notifUnread: 0, notifSummaries: {}, notifSummaryPending: {},
        notifSummaryRows: () => rows.slice(),
        notifAi: { aiEnabled: true, summaryOn: true, summarize(target) { asked.push(target); } },
    };
    refresh(root, NotifAiLogic);
    assert.equal(asked.length, 0, "three read Chat cards must not trigger an AI summary");
    root.notifUnread = 3;
    refresh(root, NotifAiLogic);
    assert.equal(asked.length, 1);
    assert.equal(asked[0].count, 3, "summary burst excludes the read card");
    assert.deepEqual(Array.from(asked[0].items, (i) => i.nid), [10, 9, 8]);
}

// deleting a card lowers unread and only its app badge, unless the caller handles unread itself
{
    const del = backendFn("notifDelete", "root", "notifHist");
    const hist = makeListModel([
        { nid: 5, app: "Chat", urgency: 1, actionsJson: "[]", hasReply: false, replyPlaceholder: "" },
        { nid: 4, app: "Mail", urgency: 1, actionsJson: "[]", hasReply: false, replyPlaceholder: "" },
        { nid: 3, app: "Chat", urgency: 1, actionsJson: "[]", hasReply: false, replyPlaceholder: "" },
    ]);
    const removedToasts = [], cleared = [];
    let dismissed = 0, refreshed = 0;
    const root = {
        notifUnread: 2, notifAppCounts: { chat: 1, mail: 1 },
        notifRefs: { 5: { dismiss() { dismissed++; } } },
        notifIndex: idxOf,
        notifToastRemove(id) { removedToasts.push(id); },
        notifClearReply(id) { cleared.push(id); },
        notifRefreshSummaries() { refreshed++; },
    };
    del(5, undefined, root, hist);
    assert.deepEqual(hist.rows.map((r) => r.nid), [4, 3]);
    assert.equal(root.notifUnread, 1, "deleting the newest unread card lowers unread");
    assert.deepEqual(root.notifAppCounts, { mail: 1 });
    assert.equal(dismissed, 1);
    assert.deepEqual(removedToasts, [5]);
    assert.deepEqual(cleared, [5]);
    assert.equal(root.notifRefs[5], undefined);
    assert.ok(refreshed >= 1);

    del(3, undefined, root, hist);
    assert.equal(root.notifUnread, 1, "deleting a read card leaves unread alone");
    assert.deepEqual(root.notifAppCounts, { mail: 1 });
    del(4, undefined, root, hist);
    assert.equal(root.notifUnread, 0);
    assert.deepEqual(root.notifAppCounts, {});

    const hist2 = makeListModel([{ nid: 6, app: "Chat" }, { nid: 7, app: "Mail" }]);
    const root2 = {
        notifUnread: 1, notifAppCounts: { chat: 1 }, notifRefs: {},
        notifIndex: idxOf, notifToastRemove() {}, notifClearReply() {},
        notifRefreshSummaries() {},
    };
    del(6, false, root2, hist2);
    assert.equal(root2.notifUnread, 1, "IPC dismiss owns its unread decrement");
    assert.deepEqual(root2.notifAppCounts, {}, "backend still drops the deleted app's badge count");
    assert.deepEqual(hist2.rows.map((r) => r.nid), [7]);
}

// an app withdrawing its notification (CloseRequested) removes its center card and unread count
{
    const closed = backendFn("notifHandleClosed", "root", "notifHist", "NotificationCloseReason");
    const hist = makeListModel([
        { nid: 10, app: "Chat", urgency: 1, actionsJson: "[{\"id\":\"a\",\"text\":\"A\"}]", hasReply: true, replyPlaceholder: "Reply" },
        { nid: 9, app: "Mail", urgency: 1, actionsJson: "[]", hasReply: false, replyPlaceholder: "" },
    ]);
    const forgotten = [], toasts = [], cleared = [];
    let refreshed = 0;
    const root = {
        notifUnread: 1, notifAppCounts: { chat: 1, mail: 1 },
        notifRefs: { 10: { dismiss() {} } },
        notifIndex: idxOf,
        notifToastRemove(id) { toasts.push(id); },
        notifClearReply(id) { cleared.push(id); },
        notifForget(id) { forgotten.push(id); },
        notifRefreshSummaries() { refreshed++; },
    };
    const CloseReason = { CloseRequested: 2 };
    root.notifCloseReason = CloseReason.CloseRequested;
    closed(10, root, hist, CloseReason);
    assert.deepEqual(hist.rows.map((r) => r.nid), [9], "withdrawn notification leaves Notification Center");
    assert.equal(root.notifUnread, 0);
    assert.deepEqual(root.notifAppCounts, { mail: 1 }, "only the withdrawn app's counter is reduced");
    assert.deepEqual(forgotten, [10]);
    assert.deepEqual(toasts, [10]);
    assert.deepEqual(cleared, [10]);
    assert.equal(root.notifRefs[10], undefined);
    assert.equal(root.notifCloseReason, -1);
    assert.ok(refreshed >= 1);

    const hist2 = makeListModel([
        { nid: 11, app: "Chat", urgency: 1, actionsJson: "[{\"id\":\"a\",\"text\":\"A\"}]", hasReply: true, replyPlaceholder: "Reply" },
    ]);
    const root2 = {
        notifUnread: 1, notifAppCounts: { chat: 1 }, notifRefs: { 11: {} },
        notifIndex: idxOf, notifToastRemove() {}, notifClearReply() {}, notifForget() { assert.fail("expiry keeps the card"); },
        notifRefreshSummaries() {},
    };
    root2.notifCloseReason = 1;
    closed(11, root2, hist2, CloseReason);
    assert.deepEqual(hist2.rows.map((r) => r.nid), [11], "expiry keeps the history card");
    assert.equal(hist2.get(0).hasReply, false);
    assert.equal(hist2.get(0).actionsJson, "[]");
    assert.equal(root2.notifUnread, 1);
}

// regression: a focused app's cleared badge stays cleared when another app's card is withdrawn/deleted/dismissed
{
    const clear = fn("clearNotifAppBadge", "root", "notifHist");
    const del = backendFn("notifDelete", "root", "notifHist");
    const closed = backendFn("notifHandleClosed", "root", "notifHist", "NotificationCloseReason");
    const recompute = fn("recomputeNotifAppCounts", "root", "notifHist");
    const CloseReason = { CloseRequested: 2 };
    const mkRoot = (hist, counts, unread) => {
        const root = {
            notifUnread: unread, notifAppCounts: counts, notifRefs: {},
            notifIndex: idxOf, notifToastRemove() {}, notifClearReply() {}, notifForget() {}, notifRefreshSummaries() {},
            recomputeNotifAppCounts() { recompute(root, hist); },
        };
        return root;
    };
    const rows = () => makeListModel([
        { nid: 40, app: "Mail", badgeCounted: true },
        { nid: 41, app: "Mail", badgeCounted: true },
        { nid: 42, app: "Signal", badgeCounted: true },
        { nid: 43, app: "Signal", badgeCounted: true },
    ]);

    const h1 = rows(), r1 = mkRoot(h1, { mail: 2, signal: 2 }, 4);
    clear("signal", r1, h1);
    assert.deepEqual(r1.notifAppCounts, { mail: 2 });
    assert.equal(h1.get(2).badgeCounted, false, "cleared history entries are marked uncounted");
    assert.equal(h1.get(3).badgeCounted, false);
    r1.notifCloseReason = CloseReason.CloseRequested;
    closed(41, r1, h1, CloseReason);
    assert.deepEqual(r1.notifAppCounts, { mail: 1 }, "withdrawing Mail must not resurrect Signal");
    assert.equal(r1.notifUnread, 3);

    const h2 = rows(), r2 = mkRoot(h2, { mail: 2, signal: 2 }, 4);
    clear("signal", r2, h2);
    del(40, false, r2, h2);
    r2.notifUnread = Math.max(0, r2.notifUnread - 1);
    assert.deepEqual(r2.notifAppCounts, { mail: 1 }, "IPC dismiss of Mail must not resurrect Signal");
    assert.equal(r2.notifUnread, 3);

    const h3 = rows(), r3 = mkRoot(h3, { mail: 2, signal: 2 }, 4);
    clear("signal", r3, h3);
    del(40, undefined, r3, h3);
    assert.deepEqual(r3.notifAppCounts, { mail: 1 }, "deleting a Mail card must not resurrect Signal");
    assert.equal(r3.notifUnread, 3);

    // after a cleared old Signal card, a fresh Signal notification owns the new badge
    const h4 = makeListModel([
        { nid: 50, app: "Signal", badgeCounted: false },
        { nid: 51, app: "Signal", badgeCounted: true },
    ]);
    const r4 = mkRoot(h4, { signal: 1 }, 2);
    del(50, undefined, r4, h4);
    assert.equal(r4.notifUnread, 1);
    assert.deepEqual(r4.notifAppCounts, { signal: 1 }, "removing an already-cleared card keeps the fresh Signal badge");
}

// a hardware volume/brightness key shows its OSD even inside a shell-change quiet window
{
    const state = {
        osdReady: true, osdVisible: false, osdKind: "volume", osdValue: 0, osdText: "",
        osdQuietVolUntil: 10000, osdQuietBrightUntil: 10000,
        osdTimer: { restart() {} }, playSound() {}, Date: { now: () => 1000 },
    };
    const showOsd = scoped("showOsd", state);
    showOsd("volume", 0.5);
    assert.equal(state.osdVisible, false, "shell-driven volume stays quiet");
    showOsd("volume", 0.5, "", true);
    assert.equal(state.osdVisible, true, "hardware volume forces the OSD");
    assert.equal(state.osdKind, "volume");
    state.osdVisible = false;
    showOsd("brightness", 0.7, "", true);
    assert.equal(state.osdVisible, true, "hardware brightness forces the OSD");
    assert.equal(state.osdKind, "brightness");

    const hwVolume = fn("hwVolume", "root");
    const volCalls = [];
    const hwRoot = {
        sink: { audio: { muted: true, volume: 0.5 } },
        showOsd(...args) { volCalls.push(args); },
    };
    hwVolume(0.05, hwRoot);
    assert.equal(hwRoot.sink.audio.muted, false);
    assert.equal(hwRoot.sink.audio.volume, 0.55);
    assert.deepEqual(volCalls[0].slice(0, 2), ["volume", 0.55]);
    assert.equal(volCalls[0][3], true, "volume key bypasses the quiet window");
    const hwMute = fn("hwMute", "root");
    hwMute(hwRoot);
    assert.equal(hwRoot.sink.audio.muted, true);
    assert.deepEqual(volCalls[1].slice(0, 2), ["volume", 0]);
    assert.equal(volCalls[1][3], true, "mute key bypasses the quiet window");

    const brightCalls = [];
    const brightState = {
        brightness: 0.5, brightApply: { restart() {} },
        showOsd(...args) { brightCalls.push(args); },
    };
    scoped("hwBrightness", brightState)(0.05);
    assert.equal(brightState.brightness, 0.55);
    assert.deepEqual(brightCalls[0].slice(0, 2), ["brightness", 0.55]);
    assert.equal(brightCalls[0][3], true, "brightness key bypasses the quiet window");
}

// the forwarded delete keeps the caller-owned-unread flag all the way to the backend
assert.match(macBarRaw, /function notifDelete\(id, adjustUnread\) \{ var b = root\.hubBackend\(\); return b \? b\.notifDelete\(id, adjustUnread\) : undefined; \}/);
assert.match(macBarRaw, /function notifDecAppCount\(app\) \{ var b = root\.hubBackend\(\); return b \? b\.notifDecAppCount\(app\) : undefined; \}/, "MacBar forwards the decrement helper");
assert.ok(!read("MacShell/MacBarHubBackend.qml").includes("barCtx.notifDecAppCount"), "backend must call its own decrement helper, not a missing barCtx forwarder");
assert.ok(!read("MacShell/ShellMain.qml").includes("macBar.recomputeNotifAppCounts"), "IPC dismiss must not recount other apps' badges");

console.log("test_notifs_osd_polish: ok");
