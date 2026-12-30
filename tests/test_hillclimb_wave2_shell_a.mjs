// Item 546 Hillclimb Wave 2 (shell.qml) — Part A: core bugs BUG-009/010/019/020/021 and IPC/wallpaper state machines (PERF-006/007/008).
// The real shell.qml functions are extracted and run against fakes (clock, timers, Hyprland, processes) through `with (s)`,
// so they resolve the hub's properties exactly like QML's scope does.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const shell = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");

function block(src, from) {
    const open = src.indexOf("{", from);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error("unclosed block");
}
function extractFn(name, nth = 0) {
    const marker = `function ${name}(`;
    let at = -1;
    for (let k = 0; k <= nth; k++) { at = shell.indexOf(marker, at + 1); assert.ok(at >= 0, `missing ${marker} #${k}`); }
    const pEnd = shell.indexOf(")", at + marker.length);
    const params = shell.slice(at + marker.length, pEnd).split(",").map((p) => p.trim().split(":")[0].trim()).filter(Boolean);
    return { params, body: block(shell, pEnd) };
}
// a hub function bound to the fake hub `s` (identifiers resolve to s first, like QML's scope)
function bind(s, name, extra = {}, nth = 0) {
    const { params, body } = extractFn(name, nth);
    const names = Object.keys(extra);
    const f = new Function(...params, "s", ...names, `with (s) {${body}}`);
    return (...args) => f(...params.map((_, i) => args[i]), s, ...names.map((n) => extra[n]));
}

// fake clock + timers
let now = 1_000_000;
const clock = { now: () => now };
const timers = [];
function mkTimer(onTriggered, interval = 0) {
    const t = {
        interval, running: false, due: 0, fired: 0,
        restart() { this.running = true; this.due = now + this.interval; },
        stop() { this.running = false; },
        trigger() { this.running = false; this.fired++; onTriggered.call(this); },
    };
    timers.push(t);
    return t;
}
function advance(ms) {
    const end = now + ms;
    for (;;) {
        const due = timers.filter((t) => t.running && t.due <= end).sort((a, b) => a.due - b.due)[0];
        if (!due) break;
        now = Math.max(now, due.due);
        due.trigger();
    }
    now = end;
}
globalThis.Date = new Proxy(Date, { get: (t, k) => (k === "now" ? clock.now : Reflect.get(t, k)) });

test("BUG-010: both glass holds pause on window churn only with MACSHELL_CHURNPAUSE=1", () => {
    assert.doesNotMatch(shell, /MACSHELL_CHURNPAUSE"\) !== "0"/, "no hold may default the churn pause to on");
    assert.match(shell, /readonly property bool glassHold:[^\n]*Quickshell\.env\("MACSHELL_CHURNPAUSE"\) === "1"/);
    assert.match(shell, /readonly property bool barHold:[^\n]*Quickshell\.env\("MACSHELL_CHURNPAUSE"\) === "1"/);
    const env = { MACSHELL_CHURNPAUSE: undefined };
    const holdExpr = (n) => shell.match(new RegExp(`readonly property bool ${n}: ([^\\n]*)`))[1];
    for (const n of ["glassHold", "barHold"]) {
        const f = new Function("churn", "storm", "preClose", "macBar", "Quickshell", `return ${holdExpr(n)};`);
        const Q = { env: (k) => env[k] };
        for (const v of [undefined, "", "0", "yes", "true"]) {
            env.MACSHELL_CHURNPAUSE = v;
            assert.equal(f(true, false, false, { gaming: false }, Q), false, `${n}: churn must not pause with MACSHELL_CHURNPAUSE=${v}`);
        }
        env.MACSHELL_CHURNPAUSE = "1";
        assert.equal(f(true, false, false, { gaming: false }, Q), true, `${n}: MACSHELL_CHURNPAUSE=1 brings the pause back`);
        env.MACSHELL_CHURNPAUSE = undefined;
        assert.equal(f(false, true, false, { gaming: false }, Q), true, `${n}: a capture storm always pauses`);
    }
});

test("BUG-019: closewindow clears lastActive regardless of address formatting", () => {
    const normAddr = new Function("addr", extractFn("normAddr").body);
    const second = extractFn("onRawEvent", 1);
    const run = (lastActive, name, data) => {
        const sharedHub = { normAddr, lastActive };
        new Function(...second.params, "sharedHub", second.body)({ name, data }, sharedHub);
        return sharedHub.lastActive;
    };
    assert.equal(run("55aa00", "closewindow", "55aa00"), "", "raw vs raw");
    assert.equal(run("55aa00", "closewindow", "0x55AA00"), "", "raw vs 0x / upper case");
    assert.equal(run("0x55aa00", "closewindow", "55aa00"), "", "0x vs raw");
    assert.equal(run("55aa00", "closewindow", "66bb11"), "55aa00", "another window closing keeps the focus record");
    assert.equal(run("55aa00", "monitorremovedv2", "1,DP-1,x"), "", "monitor hotplug forgets it");
});

test("BUG-020: notifications IPC dismiss only lowers the badge for an unread card", () => {
    const s = {};
    const wasUnread = bind(s, "notifWasUnread");
    const rows = (ids) => ids.map((nid) => ({ nid }));
    assert.equal(wasUnread(rows([9, 8, 7, 6]), 2, 9), true, "newest card, 2 unread");
    assert.equal(wasUnread(rows([9, 8, 7, 6]), 2, 8), true);
    assert.equal(wasUnread(rows([9, 8, 7, 6]), 2, 7), false, "already read");
    assert.equal(wasUnread(rows([9, 8, 7, 6]), 0, 9), false, "nothing unread");
    assert.equal(wasUnread(rows([9, 8]), 2, 42), false, "unknown id");
    assert.equal(wasUnread(rows(["9"]), 1, 9), true, "ids compare as strings");
    const forty = rows(Array.from({ length: 40 }, (_, i) => 100 - i));
    assert.equal(wasUnread(forty, 45, 3), true, "past the 40 summary rows while the badge reaches past them");
    assert.equal(wasUnread(forty, 40, 3), false);

    // the IpcHandler wiring: decide before deleting, decrement only then
    const handler = shell.slice(shell.indexOf('target: "notifications"'));
    const dismissBody = block(handler, handler.indexOf("function dismiss("));
    const run = (ids, unread, id) => {
        const hist = ids.slice();
        const macBar = {
            notifUnread: unread,
            notifSummaryRows: () => rows(hist.slice(0, 40)),
            notifDelete: (x) => { const i = hist.indexOf(x); if (i >= 0) hist.splice(i, 1); },
        };
        new Function("id", "macBar", "sharedHub", dismissBody)(id, macBar, { notifWasUnread: wasUnread });
        return { unread: macBar.notifUnread, hist };
    };
    assert.deepEqual(run([5, 4, 3], 1, 5), { unread: 0, hist: [4, 3] }, "unread card: badge 1 -> 0");
    assert.deepEqual(run([5, 4, 3], 1, 3), { unread: 1, hist: [5, 4] }, "read card: badge stays");
    assert.deepEqual(run([5, 4, 3], 2, 77), { unread: 2, hist: [5, 4, 3] }, "unknown id: badge stays");
});

test("BUG-021: minimize active resolves the focused window and records it like a Dock minimize", () => {
    const dispatched = [];
    const win = { address: "0xc0ffee", wayland: null, lastIpcObject: { address: "0xc0ffee", at: [10, 20], size: [300, 200], monitor: 0,
        workspace: { id: 3, name: "3" }, class: "kitty" } };
    const Hyprland = { activeToplevel: win, toplevels: { values: [win] }, monitors: { values: [] }, dispatch: (c) => dispatched.push(c) };
    const s = { lastActive: "", minimizedInfo: {}, minimizedOrder: [], pendingMinimize: {}, monData: [{ id: 0, name: "DP-1", x: 0, y: 0, width: 1920, height: 1080 }],
        minimizeFx: null, dock: null };
    for (const n of ["normAddr", "isMinimizedClient", "findToplevel", "monitorByIdOrName", "dockTargetRect", "activeWindowAddr", "minimizeWindow"])
        s[n] = bind(s, n, { Hyprland });
    s.minimizeWindow("");
    assert.match(dispatched.at(-1), /workspace = "special:minimized".*window = "address:0xc0ffee"/);
    assert.deepEqual(s.minimizedOrder, ["0xc0ffee"], "the active window got a restore record");
    assert.equal(s.minimizedInfo["0xc0ffee"].ws, 3);
    // no activeToplevel yet: the last activewindowv2 address (raw, no 0x) is used
    Hyprland.activeToplevel = null;
    s.lastActive = "C0FFEE";
    s.minimizedOrder = []; s.minimizedInfo = {};
    s.minimizeWindow("");
    assert.deepEqual(s.minimizedOrder, ["0xc0ffee"]);
    // nothing focused at all: the plain move (Hyprland's own active window), no bogus record
    s.lastActive = ""; s.minimizedOrder = []; s.minimizedInfo = {};
    s.minimizeWindow("");
    assert.equal(dispatched.at(-1), 'hl.dsp.window.move({ workspace = "special:minimized", follow = false })');
    assert.deepEqual(s.minimizedOrder, []);
});

function mkGeoHub(opts = {}) {
    const calls = { refreshMonitors: 0, refreshToplevels: 0, requestGeo: 0 };
    const mons = [{ lastIpcObject: { name: "DP-1", x: 0, y: 0, width: 1920, height: 1080, scale: 1, activeWorkspace: { id: 1 } } }];
    const wins = [{ address: "0xa1", lastIpcObject: { address: "0xa1", at: [0, 0], size: [800, 600], workspace: { id: 1 }, monitor: 0 } }];
    const Hyprland = {
        toplevels: { get values() { return wins.slice(); } },
        monitors: { get values() { return mons.slice(); } },
        refreshMonitors() { calls.refreshMonitors++; },
        refreshToplevels() { calls.refreshToplevels++; },
    };
    const s = {
        Hyprland, geoWanted: true, geoHot: false, geoWarm: false, geoLast: "", decorWantsGeo: false,
        geoSeen: { geo: { next: null, at: null, n: 0, used: 0, dirty: false }, decor: { next: null, at: null, n: 0, used: 0, dirty: false }, tag: "", seq: 0 },
        geoSettleUntil: 0, settlePass: 0, geoReqAt: 0, geoReqMon: false, monSettleMs: 700, monEventAt: 0, ipcOk: false, ipcBroken: false, ipcMiss: 0, monTick: 0,
        monData: ["keep"], glassClients: ["keep"], tlSeed() {},
        requestGeo() { calls.requestGeo++; },
    };
    s.settleSteps = JSON.parse(shell.match(/readonly property var settleSteps: (\[[^\]]*\])/)[1]);
    s.settlePlan = s.settleSteps;
    s.probeSteps = JSON.parse(shell.match(/readonly property var probeSteps: (\[[^\]]*\])/)[1]);
    Object.defineProperty(s, "geoFallback", { get() { return this.geoWanted && !this.ipcOk && (this.ipcBroken || this.ipcMiss >= 3); } });
    s.geoCool = mkTimer(function () { s.geoHot = false; s.geoWarm = true; s.geoWarmT.restart(); }, 1500);
    s.geoWarmT = mkTimer(function () { s.geoWarm = false; }, 5000);
    s.geoReqT = mkTimer(function () { s.geoFlush(); });
    s.monSettleT = mkTimer(function () { s.refreshGeo(true); }, 700);
    const settleBody = block(shell, shell.indexOf("onTriggered:", shell.indexOf("id: settleT")))
        .replace(/sharedHub\./g, "s.");
    s.settleT = mkTimer(function () { new Function("s", "self", `with (self) {${settleBody}}`)(s, this); });
    for (const n of ["refreshGeo", "geoFlush", "geoSettle", "geoSeries", "geoRead", "geoChanged", "geoPut", "geoCell", "ipcObjects", "ipcPoll"]) s[n] = bind(s, n);
    // the main IPC timer: interval expression taken from shell.qml
    const intervalExpr = shell.match(/interval: (sharedHub\.geoHot \? 16 : [^\n]*)/)[1].replace(/sharedHub\./g, "s.");
    const mainT = mkTimer(function () { s.ipcPoll(); this.interval = new Function("s", `return ${intervalExpr};`)(s); this.restart(); });
    mainT.interval = new Function("s", `return ${intervalExpr};`)(s);
    // a QML Timer whose interval binding changes while it runs restarts with the new interval
    for (const k of ["geoHot", "geoWarm"]) {
        let v = s[k];
        Object.defineProperty(s, k, {
            get() { return v; },
            set(x) {
                if (x === v) return;
                v = x;
                const iv = new Function("s", `return ${intervalExpr};`)(s);
                if (mainT.running && iv !== mainT.interval) { mainT.interval = iv; mainT.restart(); }
            },
        });
    }
    if (opts.start !== false) { mainT.restart(); s.geoSettle(); }
    return { s, calls, mons, wins, mainT };
}
const settle = (ms = 3000) => advance(ms);

test("PERF-008: refreshGeo burst throttles to one leading + one trailing refresh with monitors merged", () => {
    timers.length = 0;
    const { s, calls } = mkGeoHub({ start: false });
    now += 1000;
    for (let i = 0; i < 6; i++) { s.refreshGeo(i === 3); now += 2; }
    advance(40);
    assert.equal(calls.refreshToplevels, 2, "6 requests within 12 ms -> 2 refreshes");
    assert.equal(calls.refreshMonitors, 1, "the monitors flag rides on the trailing refresh");
    now += 100;
    s.refreshGeo(false);
    assert.equal(calls.refreshToplevels, 3, "an isolated request goes out at once");
});

test("monitor hotplug: our own monitor read waits until 700 ms after the last monitor event", () => {
    timers.length = 0;
    const { s, calls } = mkGeoHub({ start: false });
    now += 1000;
    // a flapping monitor, with the re-reads of kickGeo in between
    for (let i = 0; i < 4; i++) {
        s.monEventAt = now;
        for (let k = 0; k < 4; k++) { s.refreshGeo(true); advance(120); }
    }
    assert.equal(calls.refreshMonitors, 0, "no read while monitors still come and go");
    assert.ok(calls.refreshToplevels >= 8, "windows are read at once");
    advance(250);
    assert.equal(calls.refreshMonitors, 1, "one read once it has settled");
    advance(2000);
    assert.equal(calls.refreshMonitors, 1, "and no second one");
});

test("PERF-006: event-driven IPC rate (idle ~1 Hz, event settle <= 8, mouse drag >= 55 Hz)", () => {
    timers.length = 0;
    const { s, calls, wins } = mkGeoHub();
    settle(5000);
    const r0 = calls.refreshToplevels;
    settle(10_000);
    const idlePerS = (calls.refreshToplevels - r0) / 10;
    console.log("idle IPC refreshes per second:", idlePerS, "(was 2.5 at 400 ms)");
    assert.ok(idlePerS <= 1.1, `idle polling must be <= ~1 Hz, got ${idlePerS}`);
    assert.equal(s.geoHot, false);

    // a window event: the handler refreshes once and starts the settle reads; the layout lands in the settle window
    const r1 = calls.refreshToplevels;
    s.refreshGeo(true); s.geoSettle();
    wins[0].lastIpcObject = { ...wins[0].lastIpcObject, at: [100, 0] };
    settle(1500);
    const perEvent = calls.refreshToplevels - r1;
    console.log("IPC refreshes in the 1.5 s after one window event:", perEvent, "(was ~94 at 60 Hz)");
    assert.ok(perEvent <= 8, `an event must cost a few settle reads, got ${perEvent}`);
    assert.equal(s.geoHot, false, "an announced layout change must not switch to 60 Hz");
    assert.equal(s.glassClients[0].at[0], 100, "the settle reads published the new geometry");

    // an unannounced change (a mouse drag): 60 Hz while it lasts, then warm, then idle again
    settle(10_000);
    let r2 = 0;
    for (let i = 0; i < 40; i++) {
        if (i === 20) r2 = calls.refreshToplevels;
        wins[0].lastIpcObject = { ...wins[0].lastIpcObject, at: [200 + i * 5, 0] };
        advance(50);
    }
    assert.equal(s.geoHot, true, "a drag nobody announced switches to the fast rate");
    const dragReads = calls.refreshToplevels - r2;
    console.log("IPC reads per second during a mouse drag:", dragReads);
    assert.ok(dragReads >= 55, `the drag must be followed at ~60 Hz, got ${dragReads} reads in its 2nd second`);
    settle(1600);
    assert.equal(s.geoHot, false); assert.equal(s.geoWarm, true);
    settle(6000);
    assert.equal(s.geoWarm, false, "back to the idle safety poll");
});

test("a window moved once without an event costs a few probe reads, no hot / warm polling", () => {
    timers.length = 0;
    const { s, calls, wins } = mkGeoHub();
    settle(15_000);
    let r0 = calls.refreshToplevels;
    settle(21_000);
    const idleReads = calls.refreshToplevels - r0;
    wins[0].lastIpcObject = { ...wins[0].lastIpcObject, at: [640, 700] };
    r0 = calls.refreshToplevels;
    let wentFast = false;
    for (let i = 0; i < 210; i++) { advance(100); wentFast ||= s.geoHot || s.geoWarm; }   // the safety poll finds it (its answer lands on the next poll)
    assert.equal(s.glassClients[0].at[1], 700, "the new geometry is published");
    assert.equal(wentFast, false, "a single jump must switch neither to 60 Hz nor to the 4 Hz warm rate");
    const extra = calls.refreshToplevels - r0 - idleReads;
    console.log("extra IPC reads for one unannounced move:", extra, "(was ~114 with hot + warm)");
    assert.ok(extra <= 3, `one unannounced move must cost the 2 probe reads, got ${extra}`);
});

test("BUG-009: IPC misses keep last good geometry and hyprctl fallback takes over only after 3 misses", () => {
    timers.length = 0;
    const { s, calls, wins } = mkGeoHub({ start: false });
    s.ipcPoll();
    assert.equal(s.ipcOk, true);
    const good = s.glassClients;
    assert.equal(good.length, 1);
    const saved = wins[0].lastIpcObject;
    wins[0].lastIpcObject = null;
    s.ipcPoll();
    assert.equal(s.ipcOk, false);
    assert.equal(s.glassClients, good, "a miss must not blank the backdrops");
    assert.equal(s.geoFallback, false, "one miss is no reason to fork hyprctl");
    s.geoRead();
    assert.equal(calls.requestGeo, 0);
    s.ipcPoll(); s.ipcPoll();
    assert.equal(s.ipcMiss, 4);
    assert.equal(s.geoFallback, true, "after 3 misses in a row the fallback owns the geometry");
    s.geoRead();
    assert.equal(calls.requestGeo, 1);
    wins[0].lastIpcObject = saved;
    s.ipcPoll();
    assert.equal(s.ipcMiss, 0); assert.equal(s.ipcOk, true);
    assert.equal(s.geoFallback, false, "IPC back: the fallback stops");
    for (const id of ["geoProc", "geoProcLegacy"]) {
        const at = shell.indexOf(`id: ${id}`);
        const collector = block(shell, shell.indexOf("onStreamFinished:", at));
        assert.match(collector, /^\s*if \(sharedHub\.ipcOk[^\n]*\) return;/, `${id} must yield to the IPC path`);
    }
    assert.match(shell, /Timer \{\s*interval: sharedHub\.geoHot \? 90 : [^\n]*\n\s*repeat: true\n\s*running: sharedHub\.geoFallback/);
    assert.match(shell, /readonly property bool geoFallback: geoWanted && !ipcOk && \(ipcBroken \|\| ipcMiss >= 3\)/);
});

test("PERF-007: workspace switch runs one direct wallpaper query and only changed answers run wpProc", async () => {
    const mk = (tools, answers) => {
        const procs = [];
        const s = { wallpaperTools: tools, wpSig: "", wpStart: 0, full: 0, refreshWallpaper() { this.full++; } };
        for (let i = 0; i < 3; i++) {
            s["wpQuery" + i] = {
                step: i, command: null, _run: false,
                get running() { return this._run; },
                set running(v) { if (v && !this._run) { procs.push(this.command.join(" ")); this._run = true; queueMicrotask(() => { this._run = false; s.wpSwitchResult(this.step, answers[this.command[0]] ?? ""); }); } },
            };
        }
        for (const n of ["wpSwitchCmd", "wallpaperSwitchProbe", "wpSwitchResult"]) s[n] = bind(s, n);
        return { s, procs };
    };
    const flush = () => new Promise((r) => setImmediate(r));
    // awww answering: baseline at startup, then 1 process per switch and no wpProc while nothing changed
    {
        const ans = { awww: "DP-1: image: /w/a.png", swww: "" };
        const { s, procs } = mk(["awww", "swww"], ans);
        s.wallpaperSwitchProbe(); await flush();
        assert.equal(s.full, 0, "the startup answer is only the baseline");
        procs.length = 0;
        for (let i = 0; i < 5; i++) { s.wallpaperSwitchProbe(); await flush(); }
        assert.deepEqual(procs, Array(5).fill("awww query"), "one direct query per switch, no sh");
        assert.equal(s.full, 0);
        ans.awww = "DP-1: image: /w/b.png";
        s.wallpaperSwitchProbe(); await flush();
        assert.equal(s.full, 1, "a different answer re-runs the full probe");
    }
    // hyprpaper only (no awww/swww): one hyprctl call per switch
    {
        const ans = { hyprctl: "DP-1 = /w/hp.png" };
        const { s, procs } = mk([], ans);
        s.wallpaperSwitchProbe(); await flush();
        procs.length = 0;
        s.wallpaperSwitchProbe(); await flush();
        assert.deepEqual(procs, ["hyprctl hyprpaper listactive"]);
        ans.hyprctl = "DP-1 = /w/hp2.png";
        s.wallpaperSwitchProbe(); await flush();
        assert.equal(s.full, 1);
    }
    // awww/swww installed but hyprpaper shows the wallpaper: the walk reaches hyprctl once, then starts there
    {
        const ans = { awww: "", swww: "", hyprctl: "DP-1 = /w/hp.png" };
        const { s, procs } = mk(["awww", "swww"], ans);
        s.wallpaperSwitchProbe(); await flush(); await flush(); await flush();
        assert.deepEqual(procs, ["awww query", "swww query", "hyprctl hyprpaper listactive"]);
        procs.length = 0;
        s.wallpaperSwitchProbe(); await flush();
        assert.deepEqual(procs, ["hyprctl hyprpaper listactive"], "steady state: one process per switch");
        assert.equal(s.full, 0);
    }
    // wiring: events -> the cheap probe; watched settings files -> the full probe (wpProc's shell script is unchanged)
    assert.match(shell, /id: wpKick; interval: 250; onTriggered: sharedHub\.wallpaperSwitchProbe\(\)/);
    assert.match(shell, /id: wpFileKick; interval: 250; onTriggered: sharedHub\.refreshWallpaper\(\)/);
    assert.equal((shell.match(/onFileChanged: \{ sharedHub\.wpAttempts = 0; wpFileKick\.restart\(\); \}/g) || []).length, 2);
    assert.doesNotMatch(block(shell, shell.indexOf("function wallpaperSwitchProbe(")), /wpProc|"sh"/);
});
