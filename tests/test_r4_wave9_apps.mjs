// R4-Wave 9 (Item 552): Apps regressions — ClockApp (R4-BUG-043/044), EcosystemApps (R4-BUG-045),
// WindowDecor (R4-BUG-046), DockLogic NUL split (R4-BUG-047), AboutApp safe launch & URL validation (R4-BUG-048).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import vm from "node:vm";

const ROOT = new URL("..", import.meta.url).pathname;
const read = (rel) => readFileSync(`${ROOT}${rel}`, "utf8");

function blockAfter(src, marker) {
    const at = src.indexOf(marker);
    assert.notEqual(at, -1, `missing ${marker}`);
    const open = src.indexOf("{", at + marker.length - 1);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error(`unbalanced block after ${marker}`);
}

function fnArgs(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    return src.slice(at + `function ${name}(`.length, src.indexOf(")", at))
        .split(",").map((s) => s.trim()).filter(Boolean);
}

function bindFn(ctx, src, name) {
    const body = blockAfter(src, `function ${name}(`);
    ctx[name] = new Function("ctx", `return function (${fnArgs(src, name).join(",")}) { with (ctx) { ${body} } };`)(ctx);
}

function loadPragmaLib(rel) {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ URL, encodeURI, decodeURIComponent, Object, Array, String, Number, Math, parseInt, RegExp });
    vm.runInContext(src, ctx, { filename: rel });
    return ctx;
}

// ── R4-BUG-043: ClockApp DST- & Suspend-safe alarm check (TZ=Europe/Berlin) ──
test("R4-BUG-043: ClockApp DST spring-forward, fall-back, suspend, overnight, missing days", () => {
    const runner = `
const assert = require("node:assert/strict");
const fs = require("node:fs");
const src = fs.readFileSync(${JSON.stringify(`${ROOT}MacShell/ClockApp.qml`)}, "utf8");
function blockAfter(s, marker) {
    const at = s.indexOf(marker);
    assert.notEqual(at, -1, "missing " + marker);
    const open = s.indexOf("{", at + marker.length - 1);
    let depth = 0;
    for (let i = open; i < s.length; i++) {
        if (s[i] === "{") depth++;
        else if (s[i] === "}" && --depth === 0) return s.slice(open + 1, i);
    }
    throw new Error("unbalanced " + marker);
}
function fnArgs(s, name) {
    const at = s.indexOf("function " + name + "(");
    return s.slice(at + ("function " + name + "(").length, s.indexOf(")", at)).split(",").map(x => x.trim()).filter(Boolean);
}
function makeCtx(alarms) {
    const rings = [];
    const ctx = {
        loaded: true, nowMs: 0, lastCheckMs: 0, lastMinute: "", firedAlarms: {},
        alarms, snoozes: [],
        timer: { state: "idle", total: 0, endAt: 0, left: 0, label: "" },
        pad: (n) => (n < 10 ? "0" : "") + n,
        fmtHM: (h, m) => String(h).padStart(2, "0") + ":" + String(m).padStart(2, "0"),
        ampm: () => "",
        fmtDur: (ms) => String(ms),
        cancelTimer() { this.timer = Object.assign({}, this.timer, { state: "idle" }); },
        ring(r) { rings.push(r); },
        save() {},
        setAlarmOn(id, on) { this.alarms = this.alarms.map(a => a.id === id ? Object.assign({}, a, { on }) : a); },
        rings,
    };
    for (const f of ["check", "nextAlarmText"]) {
        const body = blockAfter(src, "function " + f + "(");
        ctx[f] = new Function("ctx", "return function(" + fnArgs(src, f).join(",") + ") { with (ctx) { " + body + " } };")(ctx);
    }
    return ctx;
}

// 1. Spring-forward 2026-03-29 Europe/Berlin: 02:30 does not exist -> must fire EXACTLY 1x across jump
{
    const c = makeCtx([{ id: "sp", h: 2, m: 30, label: "Spring", on: true, days: [0] }]);
    c.nowMs = new Date("2026-03-29T01:59:50+01:00").getTime();
    c.check();
    assert.equal(c.rings.length, 0);
    c.nowMs = new Date("2026-03-29T03:00:10+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1, "spring-forward 02:30 must fire once across gap");
    c.nowMs = new Date("2026-03-29T03:30:10+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1, "spring-forward 02:30 must not fire a second time at 03:30");
}

// 2. Fall-back 2026-10-25 Europe/Berlin: 02:30 occurs twice -> must fire EXACTLY 1x
{
    const c = makeCtx([{ id: "fb", h: 2, m: 30, label: "Fall", on: true, days: [0] }]);
    for (const ts of [
        "2026-10-25T02:29:50+02:00",
        "2026-10-25T02:30:10+02:00",
        "2026-10-25T02:31:00+02:00",
        "2026-10-25T02:59:50+02:00",
        "2026-10-25T02:00:10+01:00",
        "2026-10-25T02:29:50+01:00",
        "2026-10-25T02:30:10+01:00",
        "2026-10-25T02:31:00+01:00",
    ]) {
        c.nowMs = new Date(ts).getTime();
        c.check();
    }
    assert.equal(c.rings.length, 1, "fall-back 02:30 must fire exactly once");
}

// 3. Suspend jump 03:00 -> 03:10 over alarm 03:05 -> must fire EXACTLY 1x
{
    const c = makeCtx([{ id: "su", h: 3, m: 5, label: "Wake", on: true, days: [] }]);
    c.nowMs = new Date("2026-06-15T03:00:00+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 0);
    c.nowMs = new Date("2026-06-15T03:10:00+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1, "suspend jump over 03:05 must fire once");
    assert.equal(c.alarms[0].on, false, "one-shot alarm disables itself after firing");
    c.nowMs = new Date("2026-06-15T03:10:15+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1);
}

// 4. Overnight suspend jump 23:55 -> 00:10 over 00:05
{
    const c = makeCtx([{ id: "ov", h: 0, m: 5, label: "Mid", on: true, days: [2] }]); // 2026-06-16 is Tuesday (2)
    c.nowMs = new Date("2026-06-15T23:55:00+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 0);
    c.nowMs = new Date("2026-06-16T00:10:00+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1, "overnight jump over 00:05 must fire once");
}

// 5. Missing alarm.days must not throw in check() or nextAlarmText()
{
    const c = makeCtx([{ id: "nd", h: 3, m: 5, label: "NoDays", on: true }]);
    c.nowMs = new Date("2026-06-15T03:00:00+02:00").getTime();
    assert.ok(c.nextAlarmText(c.alarms[0]) > c.nowMs);
    c.check();
    c.nowMs = new Date("2026-06-15T03:05:10+02:00").getTime();
    c.check();
    assert.equal(c.rings.length, 1, "alarm without days fires as one-shot without throwing");
    assert.equal(c.alarms[0].on, false);
}
`;
    const r = spawnSync(process.execPath, ["-e", runner], {
        env: { ...process.env, TZ: "Europe/Berlin" },
        encoding: "utf8",
    });
    assert.equal(r.status, 0, r.stderr || r.stdout);
});

// ── R4-BUG-044: ClockApp refreshTz retry & repeatTimer uses ringing timer ──
test("R4-BUG-044: ClockApp queues refreshTz while running and repeats ringing timer", () => {
    const src = read("MacShell/ClockApp.qml");

    // refreshTz pending retry
    const tzProc = { running: true, command: [] };
    const ctx = {
        cities: [{ name: "Berlin", tz: "Europe/Berlin" }],
        tzProc,
        tzRefreshPending: false,
    };
    bindFn(ctx, src, "refreshTz");
    ctx.refreshTz();
    assert.equal(ctx.tzRefreshPending, true, "overlapping refreshTz must mark pending instead of dropping");

    // simulate tzProc.onExited
    const tzBlock = src.slice(src.indexOf("id: tzProc"));
    const exitedBody = blockAfter(tzBlock, "onExited:");
    ctx.root = ctx;
    tzProc.running = false;
    new Function("ctx", `with (ctx) { ${exitedBody} }`)(ctx);
    assert.equal(ctx.tzRefreshPending, false);
    assert.equal(tzProc.running, true, "queued refreshTz must run when prior tzProc exits");
    assert.equal(tzProc.command.at(-1), "Europe/Berlin");

    // repeatTimer uses ringing timer's total/label instead of newly edited timer
    const started = [];
    const rctx = {
        ringing: { key: "timer", kind: "timer", label: "Pasta", timerLabel: "Pasta", total: 600000 },
        timer: { state: "idle", total: 120000, label: "Tea" },
        stopRing() { this.ringing = null; },
        startTimer(ms, lbl) { started.push([ms, lbl]); },
    };
    bindFn(rctx, src, "repeatTimer");
    rctx.repeatTimer();
    assert.deepEqual(started, [[600000, "Pasta"]], "repeatTimer must repeat the ringing timer, not the selected one");
});

// ── R4-BUG-045: EcosystemApps tmRestoreProc signal ordering & Finder tag filter folders ──
test("R4-BUG-045: EcosystemApps waits for both exited and streamFinished, preserves tagged dirs", () => {
    const src = read("MacShell/EcosystemApps.qml");
    const procBlock = src.slice(src.indexOf("id: tmRestoreProc"), src.indexOf("function tmRestoreFile("));

    function makeRestoreHarness() {
        const notices = [];
        const proc = { destPath: "/home/u/Desktop/a.restored", finalPath: "", exitedDone: false, streamDone: false, exitCode: -1 };
        const root = { tmRestoreFinal: "", tmStatusOk: false, tmStatus: "" };
        const env = {
            root,
            tmRestoreProc: proc,
            I18n: { tr: (s) => s },
            Quickshell: { execDetached(cmd) { notices.push(cmd); } },
        };
        const scope = new Proxy({}, {
            has: (_, k) => k in proc || k in env,
            get: (_, k) => (k in proc ? proc[k] : env[k]),
            set: (_, k, v) => { if (k in proc) proc[k] = v; else env[k] = v; return true; },
        });
        bindFn(scope, procBlock, "maybeFinish");
        proc.maybeFinish = scope.maybeFinish;
        const streamBody = blockAfter(procBlock, "onStreamFinished:");
        const exitBody = blockAfter(procBlock, "onExited: (code, status) => {");
        return {
            root, proc, notices,
            fireStream(text) { new Function("ctx", "text", `with (ctx) { ${streamBody} }`)(scope, text); },
            fireExit(code) { new Function("ctx", "code", "status", `with (ctx) { ${exitBody} }`)(scope, code, 0); },
        };
    }

    // Order 1: onExited BEFORE onStreamFinished
    const h1 = makeRestoreHarness();
    h1.fireExit(0);
    assert.equal(h1.root.tmStatus, "", "must not finalize before onStreamFinished");
    assert.equal(h1.notices.length, 0);
    h1.fireStream("/home/u/Desktop/a.restored-2\n");
    assert.equal(h1.root.tmStatusOk, true);
    assert.equal(h1.root.tmStatus, "Restored copy to /home/u/Desktop/a.restored-2");
    assert.equal(h1.notices.length, 1);

    // Order 2: onStreamFinished BEFORE onExited
    const h2 = makeRestoreHarness();
    h2.fireStream("/home/u/Desktop/b.restored\n");
    assert.equal(h2.root.tmStatus, "", "must not finalize before onExited");
    h2.fireExit(0);
    assert.equal(h2.root.tmStatus, "Restored copy to /home/u/Desktop/b.restored");

    // Finder tag filter must not hardcode isDir: false
    const shownIdx = src.indexOf("readonly property var shownCurItems:");
    assert.notEqual(shownIdx, -1);
    const shownBlock = src.slice(shownIdx, src.indexOf("\n            }\n", shownIdx) + 14);
    assert.doesNotMatch(shownBlock, /isDir:\s*false/, "shownCurItems must not hardcode isDir: false");
    assert.match(shownBlock, /isKnownDir\(/);

    const kctx = {
        finderTagDirs: { "/tagged/dir": true, "/tagged/file.png": false },
        finderCurItems: [{ path: "/cur/folder", isDir: true }],
        finderParentItems: [{ path: "/par/folder", isDir: true }],
    };
    bindFn(kctx, src, "isKnownDir");
    assert.equal(kctx.isKnownDir("/tagged/dir"), true);
    assert.equal(kctx.isKnownDir("/tagged/file.png"), false);
    assert.equal(kctx.isKnownDir("/cur/folder"), true);
    assert.equal(kctx.isKnownDir("/par/folder"), true);
    assert.equal(kctx.isKnownDir("/unknown"), false);
});

// ── R4-BUG-046: WindowDecor saves on every relevant property + atomicWrites ──
test("R4-BUG-046: WindowDecor saves on radius/excludeClasses/enabled/showTitle with atomicWrites", () => {
    const src = read("MacShell/WindowDecor.qml");
    const storeBlock = blockAfter(src, "FileView {");
    assert.match(storeBlock, /\batomicWrites:\s*true\b/, "WindowDecor FileView must enable atomicWrites");
    for (const sig of ["onEnabledChanged:", "onShowTitleChanged:", "onRadiusChanged:", "onExcludeClassesChanged:"]) {
        const line = src.split("\n").find((l) => l.trim().startsWith(sig));
        assert.ok(line, `missing ${sig}`);
        assert.match(line, /if \(ready\) saveT\.restart\(\)/, `${sig} must trigger debounced save`);
    }
});

// ── R4-BUG-047: DockLogic.parseFolderListing supports NUL-separated entries ──
test("R4-BUG-047: DockLogic.parseFolderListing handles NUL-separated names with newlines", () => {
    const DL = loadPragmaLib("MacShell/DockLogic.js");
    const nulItems = DL.parseFolderListing("1700.0\tf\ta\nb\u00001701.0\tf\tc\u0000", "/tmp/dir");
    assert.deepEqual(Array.from(nulItems, (x) => x.name), ["a\nb", "c"]);
    assert.deepEqual(Array.from(nulItems, (x) => x.path), ["/tmp/dir/a\nb", "/tmp/dir/c"]);

    const nlItems = DL.parseFolderListing("1700.0\tf\tphoto.png\n1600.0\td\tSub\n", "/tmp/dir");
    assert.deepEqual(Array.from(nlItems, (x) => x.name), ["photo.png", "Sub"]);
    assert.equal(nlItems[0].isImage, true);
    assert.equal(nlItems[1].isDir, true);
});

// ── R4-BUG-048: AboutApp uses argv array for terminal and validates HOME_URL ──
test("R4-BUG-048: AboutApp avoids shell injection for terminal and validates HOME_URL", () => {
    const src = read("MacShell/AboutApp.qml");
    assert.doesNotMatch(src, /Quickshell\.execDetached\(\["sh",\s*"-c",\s*cmd\]\)/, "must not launch terminal via unquoted sh -c");
    const ctx = {};
    bindFn(ctx, src, "safeHomeUrl");
    bindFn(ctx, src, "terminalLaunchArgv");

    assert.equal(ctx.safeHomeUrl("https://archlinux.org"), "https://archlinux.org");
    assert.equal(ctx.safeHomeUrl("http://example.com/info"), "http://example.com/info");
    assert.equal(ctx.safeHomeUrl(""), "https://www.kernel.org");
    assert.equal(ctx.safeHomeUrl("file:///etc/passwd"), "");
    assert.equal(ctx.safeHomeUrl("javascript:alert(1)"), "");
    assert.equal(ctx.safeHomeUrl("https://bad url"), "");

    const argv = Array.from(ctx.terminalLaunchArgv("kitty; touch /tmp/pwn"));
    assert.equal(argv[0], "kitty; touch /tmp/pwn");
    assert.equal(argv[1], "-e");
    assert.match(src, /if \(url !== ""\) Quickshell\.execDetached\(\["xdg-open", url\]\)/);
});
