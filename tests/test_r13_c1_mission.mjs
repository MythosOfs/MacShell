// Mission Control: unplugged target screen, monitor/workspace events, warm reopen, selection frame.
//   node --test tests/test_r13_c1_mission.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const qml = read("MissionControl.qml");
const plain = (v) => JSON.parse(JSON.stringify(v));
const WM = vm.createContext({});
vm.runInContext(read("WindowMgmt.js").replace(/^\s*\.pragma\s+library\s*/m, ""), WM);

function fn(name) {
    const at = qml.indexOf(`function ${name}(`);
    assert.ok(at >= 0, `${name} missing`);
    let i = qml.indexOf("{", qml.indexOf(")", at)) + 1;
    for (let depth = 1; depth > 0; i++) depth += qml[i] === "{" ? 1 : qml[i] === "}" ? -1 : 0;
    return qml.slice(at, i);
}
function overlay(names, over = {}) {
    const later = new Set();
    const timer = () => ({ running: false, restart() { this.running = true; }, stop() { this.running = false; } });
    const c = vm.createContext({
        WM, Quickshell: { screens: names.map((name) => ({ name })) }, Hyprland: { focusedMonitor: null },
        Qt: { callLater: (f) => later.add(f) },
        open: true, armed: false, warmHold: false, mode: "mission", targetScreen: "", readyScreens: {}, geo: { mons: [], clients: [] },
        closeTarget: null, goneAddrs: {}, staleWs: {}, dirtyWs: {}, evSeq: 0, progress: 0, capLog: false, refreshes: 0, closed: 0,
        captureDrain: false, capQuiet: false, drainStartT: 0, drainT: timer(), warmT: timer(),
        armT: timer(), armCap: timer(), refreshDelayed: timer(),
        endDrain() { c.captureDrain = false; c.warmHold = false; }, refreshNow() { c.refreshes++; }, close() { c.closed++; c.open = false; }, wsNameOf: () => "", ...over,
    });
    c.root = c;
    c.settle = () => { const l = [...later]; later.clear(); l.forEach((f) => f()); };
    vm.runInContext(["screenReady", "tryWarmReopen", "handleWindowEvent"].map(fn).join("\n"), c);
    for (const n of ["armIfReady", "followScreens", "startDrain", "wakeCaptures"]) if (qml.includes(`function ${n}(`)) vm.runInContext(fn(n), c);
    return c;
}

test("MC-A: unplugging the screen with the keyboard moves the focus to a remaining one", () => {
    assert.match(qml, /target: Quickshell\s+function onScreensChanged\(\) \{ root\.followScreens\(\); \}/);
    const c = overlay(["DP-1", "DP-2"], { targetScreen: "HDMI-1", armed: true });
    c.Hyprland.focusedMonitor = { name: "DP-2" };
    c.followScreens();
    assert.equal(c.targetScreen, "DP-2");
    c.targetScreen = "HDMI-1"; c.Hyprland.focusedMonitor = { name: "HDMI-1" };     // Hyprland's own list not updated yet
    c.followScreens();
    assert.equal(c.targetScreen, "DP-1");
    c.followScreens();
    assert.equal(c.targetScreen, "DP-1", "a present target stays");
    assert.equal(c.closed, 0);
    c.Quickshell.screens = [];
    c.followScreens();
    assert.equal(c.closed, 1, "nothing left to focus: close");
});

test("MC-B: monitor hotplug and a workspace changing monitor re-read the layout and distrust every place", () => {
    for (const en of ["monitoradded", "monitoraddedv2", "monitorremoved", "monitorremovedv2", "moveworkspace", "moveworkspacev2"]) {
        assert.deepEqual(plain(WM.mcEventScopes(en, "2,DP-1", () => "2")), ["*"], en);
        const c = overlay(["DP-1"], { armed: true, progress: 0.5 });
        c.handleWindowEvent(en, "2,DP-1");
        assert.equal(c.refreshes, 1, en);
        assert.equal(c.staleWs["*"], true, en);
    }
});

test("MC-B: only screens that exist count towards the start, and losing the last unready one starts it", () => {
    const c = overlay(["DP-1", "DP-2"]);
    c.screenReady("HDMI-1", true); c.screenReady("DP-1", true); c.settle();
    assert.equal(c.armed, false, "an unplugged screen must not stand in for DP-2");
    c.Quickshell.screens = [{ name: "DP-1" }];
    c.followScreens(); c.settle();
    assert.equal(c.armed, true);
});

test("MC-F: a warm reopen starts over from a fresh read", () => {
    const c = overlay(["DP-1"], { open: false, warmHold: true, armed: true, readyScreens: { "DP-1": true },
        closeTarget: { addr: "", ws: 2 }, staleWs: { "*": true } });
    c.armT.running = true;     // left over from an open closed before it started
    assert.equal(c.tryWarmReopen(), true);
    assert.deepEqual([c.armed, c.geo, c.closeTarget, plain(c.readyScreens), plain(c.staleWs)], [false, null, null, {}, {}]);
    assert.equal(c.armT.running, false, "a left-over timer must not start the flight before the read is in");
    assert.equal(c.armCap.running, true);
    // the read lands: `ready` may turn true a moment before the cards are laid out from it, and then false again
    c.screenReady("DP-1", true);
    assert.equal(c.armed, false, "arming inside the binding pass would freeze the previous cards");
    c.screenReady("DP-1", false); c.settle();
    assert.equal(c.armed, false);
    c.screenReady("DP-1", true); c.settle();
    assert.equal(c.armed, true);
});

test("MC-F: captures stay quiet after a drain until the cards of the fresh read are laid out", () => {
    // a card destroyed with its first frame in flight takes the Wayland connection down: fewer cards than last time must not wake the old ones
    const tl = /readonly property var tl: (\{[\s\S]*?\n {32}\})/.exec(qml);
    const c = overlay(["DP-1"], { armed: true });
    c.hub = { tlTick: 0, tlFor: () => "toplevel" }; c.wCard = { closing: false }; c.modelData = { addr: "a" };
    const capturing = () => vm.runInContext(`(() => ${tl[1]})()`, c) !== null;
    assert.equal(capturing(), true);
    c.open = false; c.startDrain();
    assert.equal(capturing(), false);
    c.wakeCaptures();
    assert.equal(c.tryWarmReopen(), true);
    assert.equal(capturing(), false, "the old cards are still there");
    c.wakeCaptures();
    assert.equal(capturing(), false, "no read yet");
    c.geo = { mons: [], clients: [] };
    assert.equal(capturing(), false, "surplus cards may still be there within the binding pass");
    c.wakeCaptures();
    assert.equal(capturing(), true);
    // without a read the deadline starts the flight with the kept cards: they need their pictures
    c.open = false; c.startDrain(); c.tryWarmReopen(); c.armed = true; c.wakeCaptures();
    assert.equal(capturing(), true);
    assert.match(qml, /onGeoChanged: Qt\.callLater\(wakeCaptures\)/);
    assert.match(qml, /onArmedChanged: \{ Qt\.callLater\(wakeCaptures\);/);
});

test("MC-C: frame, Tab and Return share one index that never leaves the cards", () => {
    const src = /readonly property int selIdx: (.+)/.exec(qml);
    assert.ok(src, "selIdx missing");
    const at = (selectedIdx, n) => vm.runInNewContext(src[1], { root: { selectedIdx }, cards: Array(n) });
    assert.deepEqual([at(3, 3), at(1, 3), at(0, 0)], [2, 1, 0]);
    assert.match(qml, /readonly property bool isSel: index === mcWin\.selIdx/);
    assert.match(qml, /var pick = mcWin\.cards\[mcWin\.selIdx\];/);
    assert.equal(qml.match(/root\.selectedIdx = \(mcWin\.selIdx [+-] 1/g)?.length, 2);
});
