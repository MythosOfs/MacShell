// Item 549 R2-Wave 3: safe 10 s idle IPC poll, central Hyprland rawEvent hub in shell.qml, TZ launcher default.
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";

const shell = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");
const install = readFileSync(new URL("../install.sh", import.meta.url), "utf8");

function block(src, from) {
    const open = src.indexOf("{", from);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open + 1, i);
    }
    throw new Error("unclosed block");
}
function extractFn(src, name, nth = 0) {
    const marker = `function ${name}(`;
    let at = -1;
    for (let k = 0; k <= nth; k++) { at = src.indexOf(marker, at + 1); assert.ok(at >= 0, `missing ${marker} #${k}`); }
    const pEnd = src.indexOf(")", at + marker.length);
    const params = src.slice(at + marker.length, pEnd).split(",").map((p) => p.trim().split(":")[0].trim()).filter(Boolean);
    return { params, body: block(src, pEnd) };
}

// ── 1. R2-PERF-002: idle safety poll is 10 s while healthy, fast (1 s / fallback) during recovery
{
    const safety = shell.match(/readonly property int ipcSafetyMs:\s*(\d+)/);
    assert.ok(safety, "shell.qml must define ipcSafetyMs");
    assert.ok(Number(safety[1]) >= 10000, `idle safety poll must be >= 10000 ms, got ${safety[1]}`);
    const exprLine = shell.match(/interval: (sharedHub\.geoHot \? 16 : [^\n]*)/);
    assert.ok(exprLine, "main IPC poll timer interval expression not found");
    const expr = exprLine[1].replace(/sharedHub\./g, "s.");
    const evalInterval = (over) => new Function("s", `return ${expr};`)({
        geoHot: false, geoWarm: false, ipcBroken: false, ipcRecovery: false,
        ipcSafetyMs: Number(safety[1]), ...over,
    });
    assert.ok(evalInterval({}) >= 10000, "healthy idle poll must be >= 10 s");
    assert.ok(evalInterval({ ipcBroken: true }) <= 1000, "ipcBroken must keep a fast recovery poll");
    assert.ok(evalInterval({ ipcRecovery: true }) <= 1000, "recovery after a missed read must stay fast");
    assert.equal(evalInterval({ geoHot: true }), 16, "drag path stays 60 Hz");
    assert.equal(evalInterval({ geoWarm: true }), 250, "warm path stays 4 Hz");
    // ipcPoll toggles recovery on miss / error and clears it on a good read
    const poll = extractFn(shell, "ipcPoll");
    const hubFn = (name) => { const f = extractFn(shell, name); return new Function(...f.params, f.body.replace(/\bgeoCell\(/g, "this.geoCell(")); };
    const pollOn = (Hyprland, s) => new Function(...poll.params, "Hyprland", "s", poll.body.replace(
        /\b(ipcOk|ipcBroken|ipcRecovery|ipcMiss|monTick|geoLast|geoSeen|geoPut|geoCell|ipcObjects|decorWantsGeo|monData|glassClients|decorClients|refreshGeo|geoChanged|tlSeed)\b/g, "s.$1",
    ))(undefined, Hyprland, s);
    const runPoll = (state, throwErr) => {
        const Hyprland = throwErr
            ? { get toplevels() { throw new Error("ipc down"); }, monitors: { values: [] } }
            : {
                toplevels: { values: [{ lastIpcObject: { address: "0xa1", at: [0, 0], size: [10, 10], workspace: { id: 1 }, monitor: 0 } }] },
                monitors: { values: [{ lastIpcObject: { name: "DP-1", x: 0, y: 0, width: 100, height: 100, scale: 1, activeWorkspace: { id: 1 } } }] },
            };
        const s = {
            ipcOk: false, ipcBroken: false, ipcRecovery: false, ipcMiss: 0, monTick: 0,
            geoLast: "", geoSeen: { geo: { next: null, at: null, n: 0, used: 0, dirty: false }, decor: { next: null, at: null, n: 0, used: 0, dirty: false }, tag: "", seq: 0 }, decorWantsGeo: false, monData: [], glassClients: [], decorClients: [],
            refreshGeo() {}, geoChanged() {}, tlSeed() {}, geoPut: hubFn("geoPut"), geoCell: hubFn("geoCell"), ipcObjects: hubFn("ipcObjects"), ...state,
        };
        pollOn(Hyprland, s);
        return s;
    };
    assert.equal(runPoll({}, true).ipcRecovery, true, "a broken IPC read enters fast recovery");
    assert.equal(runPoll({}, true).ipcBroken, true);
    assert.equal(runPoll({ ipcOk: true }, false).ipcRecovery, false, "a good read clears recovery");
    // the reading is compared in place: unchanged polls publish nothing, and a change seen by a poll that then failed is not lost
    {
        const win = { address: "0xa1", title: "a", at: [0, 0], size: [10, 10], workspace: { id: 1 }, monitor: 0 }, win2 = { ...win, address: "0xa2" };
        const mon = { name: "DP-1", x: 0, y: 0, width: 100, height: 100, scale: 1, activeWorkspace: { id: 1 } };
        const H = { toplevels: { values: [{ lastIpcObject: win }, { lastIpcObject: win2 }] }, monitors: { values: [{ lastIpcObject: mon }] } };
        const s = { ...runPoll({ decorWantsGeo: true }, false), geoLast: "", glassClients: [] };
        const step = () => {
            const before = [s.glassClients, s.decorClients];
            pollOn(H, s);
            return [s.glassClients !== before[0], s.decorClients !== before[1]];
        };
        assert.deepEqual(step(), [true, false], "first read");
        assert.deepEqual(s.glassClients, [win, win2]);
        assert.deepEqual(step(), [false, false], "same reading");
        win.title = "b";
        assert.deepEqual(step(), [false, true], "retitled: only the decorations hear of it");
        assert.deepEqual(step(), [false, false]);
        win.at = [5, 0];
        const mons = H.monitors.values;
        H.monitors.values = [];
        assert.deepEqual(step(), [false, false], "no monitor answer: the last good geometry stays");
        H.monitors.values = mons;
        assert.deepEqual(step(), [true, false], "the move is applied by the next good read");
        H.toplevels.values.pop();
        assert.deepEqual(step(), [true, false], "a closed window");
        assert.deepEqual(s.glassClients, [win]);
        H.toplevels.values.push({ lastIpcObject: win2 });
        assert.deepEqual(step(), [true, false], "the same window back again");
        s.geoLast = "";
        assert.deepEqual(step(), [true, false], "kickGeo forces a publish");
        s.geoLast = "text of the hyprctl fallback";
        assert.deepEqual(step(), [true, false], "after the fallback had published");
    }
    // events still trigger refreshGeo immediately (not waiting for the 10 s safety poll)
    assert.match(shell, /sharedHub\.refreshGeo\(true\);/);
    assert.match(shell, /function geoFlush\(\)[\s\S]*Hyprland\.refreshToplevels\(\)/);
}

// ── 2. R2-PERF-005: one central Hyprland.onRawEvent dispatch, screencast* dropped before any emit
{
    for (const sig of [
        /signal hyprRawEvent\(string name, string data\)/,
        /signal hyprActiveWindow\(string data\)/,
        /signal hyprWorkspaceEvent\(string name, string data\)/,
        /signal hyprWindowEvent\(string name, string data\)/,
    ]) assert.match(shell, sig, `missing hub signal ${sig}`);

    const hyprConns = shell.match(/Connections\s*\{\s*target:\s*Hyprland\s*\n\s*function onRawEvent\(event\)/g) || [];
    assert.equal(hyprConns.length, 1, "shell.qml must have exactly one Hyprland rawEvent connection (central hub)");
    assert.doesNotMatch(shell, /Connections\s*\{\s*target:\s*Hyprland\s*\n\s*function onRawEvent\(event\)\s*\{\s*if \(event\.name === "configreloaded"\)/,
        "the overlay connection must be folded into the central hub");

    const raw = extractFn(shell, "onRawEvent");
    const filterPos = raw.body.indexOf('"screencast"');
    const rawEmitPos = raw.body.indexOf("hyprRawEvent");
    assert.ok(filterPos >= 0 && rawEmitPos > filterPos, "screencast filter must run before the hub emits anything");
    assert.ok(filterPos < raw.body.indexOf("refreshGeo"), "screencast filter must run before geometry work");

    const evs = [];
    const calls = [];
    const t = (k) => ({ restart() { calls.push(k); } });
    let overlayReload = 0;
    const hub = {
        churn: false, closingWins: {}, pendingMinimize: {}, minimizedInfo: {}, minimizedOrder: [],
        decorWantsGeo: false, lastActive: "",
        normAddr(a) { const s = String(a || "").replace(/^0x/i, "").trim().toLowerCase(); return s ? "0x" + s : ""; },
        minimizeFx: null,
        refreshGeo(m) { calls.push("refreshGeo:" + (m === true ? "true" : "false")); },
        geoSettle() { calls.push("geoSettle"); },
        kickGeo() { calls.push("kickGeo"); },
        hyprRawEvent(n, d) { evs.push(["raw", n, d]); },
        hyprActiveWindow(d) { evs.push(["active", d]); },
        hyprWorkspaceEvent(n, d) { evs.push(["workspace", n, d]); },
        hyprWindowEvent(n, d) { evs.push(["window", n, d]); },
        onRawEvent(e) { calls.push("focus:" + e.name); },
    };
    const dispatch = new Function(...raw.params, "sharedHub", "Hyprland", "churnRelease", "closingForget",
        "decorSync", "wpKick", "geoCool", "tlDebounce", "overlayRuleReload",
        raw.body);
    const fire = (name, data = "") => dispatch({ name, data }, hub, {}, t("churn"), t("closingForget"),
        t("decorSync"), t("wpKick"), t("geoCool"), t("tlDebounce"), { restart() { overlayReload++; } });

    fire("screencast", "1,2");
    fire("screencastv2", "1,2");
    assert.deepEqual(evs, [], "screencast events must not be emitted through the hub");
    assert.deepEqual(calls, [], "screencast events must not wake timers or geometry");

    fire("workspacev2", "2,2");
    assert.deepEqual(evs, [["raw", "workspacev2", "2,2"], ["workspace", "workspacev2", "2,2"]]);
    assert.ok(calls.includes("refreshGeo:true"), "workspace event refreshes geometry at once");
    assert.ok(calls.includes("wpKick"));
    assert.ok(calls.includes("focus:workspacev2"));

    evs.length = 0; calls.length = 0;
    fire("openwindow", "0xabc");
    assert.deepEqual(evs, [["raw", "openwindow", "0xabc"], ["window", "openwindow", "0xabc"]]);
    assert.equal(hub.churn, true);
    assert.ok(calls.includes("refreshGeo:true"));

    evs.length = 0; calls.length = 0;
    fire("activewindow", "0xabc");
    assert.deepEqual(evs, [["raw", "activewindow", "0xabc"], ["active", "0xabc"]]);

    evs.length = 0; calls.length = 0;
    fire("configreloaded", "");
    assert.equal(overlayReload, 1, "configreloaded reaches the overlay rule reload");
    assert.deepEqual(evs, [["raw", "configreloaded", ""]]);
}

// ── 3. R2-PERF-003: TZ=:/etc/localtime default in the generated macshell-start launcher
{
    const sync = spawnSync("bash", ["-n", new URL("../install.sh", import.meta.url).pathname], { encoding: "utf8" });
    assert.equal(sync.status, 0, `bash -n install.sh failed: ${sync.stderr}`);

    const start = install.split("<<'START'\n")[1]?.split("\nSTART\n")[0];
    assert.ok(start && start.includes("#!/bin/sh"), "macshell-start heredoc not found in install.sh");
    const line = start.match(/^export TZ="\$\{TZ:-:\/etc\/localtime\}"$/m);
    assert.ok(line, 'generated macshell-start must contain export TZ="${TZ:-:/etc/localtime}"');
    assert.ok(start.indexOf(line[0]) < start.indexOf('if [ -f "$CONF/macshell/env" ]'),
        "TZ default must be set before the user's env file (user settings win)");
    // shell semantics: unset TZ gets the cached localtime zone, a user TZ is never overwritten
    const sh = (env) => spawnSync("sh", ["-c", `${line[0]}\nprintf %s "$TZ"`], { encoding: "utf8", env }).stdout;
    assert.equal(sh({ PATH: process.env.PATH }), ":/etc/localtime");
    assert.equal(sh({ PATH: process.env.PATH, TZ: "Europe/Berlin" }), "Europe/Berlin");
    const dir = mkdtempSync(join(tmpdir(), "macshell-start-tz-"));
    try {
        const f = join(dir, "macshell-start");
        writeFileSync(f, start + "\n");
        const syntax = spawnSync("sh", ["-n", f], { encoding: "utf8" });
        assert.equal(syntax.status, 0, `sh -n macshell-start failed: ${syntax.stderr}`);
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

console.log("ok");
