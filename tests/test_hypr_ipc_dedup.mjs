// Dock smart hide and automatic Game Mode read Quickshell's in-process Hyprland IPC instead of spawning hyprctl.
// An event script drives one fake compositor state; after every step the new IPC path (mock Hyprland.monitors / toplevels
// with lastIpcObject, activewindowv2 address) must give the same state as the old hyprctl path (the code it replaced, below,
// fed the JSON hyprctl would print).   node tests/test_hypr_ipc_dedup.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}
const DL = loadPragmaLib("MacShell/DockLogic.js", ["hyprSnapshot", "computeBusyMonitors"]);
const MB = loadPragmaLib("MacShell/MenuBar.js", ["isFullscreenGame", "ipcActiveWindow"]);
const barSrc = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
const gameClassRe = new Function(`return ${/readonly property var gameClassRe: (.+)$/m.exec(barSrc)[1]};`)();

// ── the replaced hyprctl code, verbatim apart from taking its inputs as arguments (MacDock computeBusy, MacBar gameProbe) ──
function oldBusy(monData, clients) {
    if (!Array.isArray(clients)) clients = [];
    var busy = {};
    for (var m = 0; m < monData.length; m++) {
        var mon = monData[m];
        if (!mon || mon.id === undefined || !mon.name) continue;
        var ids = [mon.activeWorkspace && mon.activeWorkspace.id !== undefined ? mon.activeWorkspace.id : -999];
        if (mon.specialWorkspace && mon.specialWorkspace.id !== undefined && mon.specialWorkspace.id !== 0) ids.push(mon.specialWorkspace.id);
        for (var c = 0; c < clients.length; c++) {
            var cl = clients[c];
            if (!cl || cl.floating || !cl.mapped || cl.hidden) continue;
            if (cl.monitor !== mon.id) continue;
            if (!cl.workspace || cl.workspace.id === undefined) continue;
            if (ids.indexOf(cl.workspace.id) >= 0) { busy[mon.name] = true; break; }
        }
    }
    return busy;
}
function oldGame(gamingAuto, text) {
    var w = {};
    try { w = JSON.parse(text || "{}"); } catch (e) { w = {}; }
    var cls = (w["class"] || w.initialClass || "");
    return gamingAuto && (w.fullscreen > 0 || w.fullscreen === true) && gameClassRe.test(cls);
}

// ── fake compositor ──
const st = { mons: [], clients: [], active: "" };
const mon = (id, name, ws) => ({ id, name, x: id * 2560, y: 0, width: 2560, height: 1440, scale: 1,
    activeWorkspace: { id: ws, name: String(ws) }, specialWorkspace: { id: 0, name: "" } });
let next = 0x5a00;
function open(cls, ws, monitor, extra = {}) {
    const c = { address: "0x" + (next++).toString(16), mapped: true, hidden: false, at: [0, 0], size: [2500, 1380],
        workspace: { id: ws, name: String(ws) }, floating: false, monitor, class: cls, initialClass: cls, title: cls,
        pid: 1000 + next, fullscreen: 0, fullscreenClient: 0, focusHistoryID: 0, ...extra };
    st.clients.push(c);
    focus(c);
    return c;
}
function focus(c) { st.active = c ? c.address.slice(2) : ""; }   // activewindowv2 data: hex address without 0x, "" = nothing
const hyprctlJson = (o) => JSON.stringify(o);
function hyprctlActive() {
    const c = st.clients.find((x) => x.address.slice(2) === st.active);
    return c ? hyprctlJson(c) : "Invalid";
}
// what Quickshell holds after refreshMonitors / refreshToplevels: the parsed JSON per object
function mockHyprland() {
    return {
        monitors: { values: st.mons.map((m) => ({ lastIpcObject: JSON.parse(hyprctlJson(m)) })) },
        toplevels: { values: st.clients.map((c) => ({ lastIpcObject: JSON.parse(hyprctlJson(c)) })) },
    };
}

const log = [];
function check(step, gamingAuto = true) {
    const hypr = mockHyprland();
    const snap = DL.hyprSnapshot(hypr);
    assert.ok(snap, `${step}: IPC snapshot usable`);
    const want = oldBusy(JSON.parse(hyprctlJson(st.mons)), JSON.parse(hyprctlJson(st.clients)));
    assert.deepEqual(DL.computeBusyMonitors(snap.monitors, snap.clients), want, `${step}: smart hide`);
    const w = MB.ipcActiveWindow(hypr.toplevels.values, st.active);
    assert.notEqual(w, null, `${step}: IPC knows the focused window`);
    const game = gamingAuto && MB.isFullscreenGame(w, gameClassRe);
    assert.equal(game, oldGame(gamingAuto, hyprctlActive()), `${step}: game mode`);
    log.push(`${step}: busy=${Object.keys(want).sort().join(",")} game=${game}`);
}

st.mons = [mon(0, "DP-1", 1), mon(1, "DP-2", 2), mon(2, "DP-3", 3)];
check("empty desktop");
const term = open("kitty", 1, 0);
check("tiled terminal on DP-1");
term.floating = true; check("terminal floats");
term.floating = false; check("terminal tiled again");
const game = open("steam_app_42", 2, 1);
check("game opened tiled on DP-2");
game.fullscreen = 2; game.fullscreenClient = 2; check("game fullscreen");
check("game fullscreen, Game Mode Auto off", false);
focus(term); check("focus back to the terminal");
focus(game); check("focus the game again");
st.mons[1].activeWorkspace = { id: 4, name: "4" }; focus(null); check("DP-2 switches to empty workspace 4");
st.mons[1].activeWorkspace = { id: 2, name: "2" }; focus(game); check("DP-2 back on workspace 2");
st.mons[0].activeWorkspace = { id: 5, name: "5" }; focus(null); check("DP-1 switches to empty workspace 5");
const scratch = open("pavucontrol", -98, 0);
st.mons[0].specialWorkspace = { id: -98, name: "special:scratch" }; check("special workspace open over it");
st.mons[0].specialWorkspace = { id: 0, name: "" }; focus(null); check("special workspace closed");
st.mons[0].activeWorkspace = { id: 1, name: "1" }; focus(term); check("DP-1 back on workspace 1");
term.workspace = { id: 3, name: "3" }; term.monitor = 2; check("terminal moved to DP-3");
term.hidden = true; check("terminal hidden (group)");
term.hidden = false; term.mapped = false; check("terminal unmapped");
term.mapped = true; check("terminal mapped again");
const legacy = open("", 2, 1, { initialClass: "factorio", fullscreen: true }); check("game known only by initialClass, fullscreen true");
const exe = open("Setup.exe", 3, 2, { fullscreen: 2 }); check("fullscreen .exe on DP-3");
st.clients = st.clients.filter((c) => c !== exe && c !== legacy && c !== game); focus(term); check("games closed");
st.clients = st.clients.filter((c) => c !== scratch); check("scratch closed");
assert.equal(log.length, 23);

// ── when the IPC data cannot answer, the callers fall back to hyprctl (null) ──
assert.equal(DL.hyprSnapshot({ monitors: { values: [] }, toplevels: { values: [] } }), null, "no monitor known yet");
assert.equal(DL.hyprSnapshot({ monitors: { values: [{ lastIpcObject: {} }] }, toplevels: { values: [] } }), null, "monitor not answered yet");
assert.equal(DL.hyprSnapshot({ monitors: { values: [{ lastIpcObject: { name: "DP-1", id: 0 } }] },
    toplevels: { values: [{ lastIpcObject: {} }] } }), null, "windows listed, none answered yet");
assert.equal(DL.hyprSnapshot({ get monitors() { throw new Error("no IPC"); } }), null, "IPC object missing");
assert.deepEqual(DL.hyprSnapshot({ monitors: { values: [{ lastIpcObject: { name: "DP-1", id: 0 } }] },
    toplevels: { values: [{ lastIpcObject: { address: "0x1" } }, { lastIpcObject: {} }] } }).clients, [{ address: "0x1" }],
    "a window hyprctl does not list yet (announced, not mapped) is left out, as hyprctl leaves it out");
const tls = [{ lastIpcObject: { address: "0xABC", class: "cs2", fullscreen: 2 } }, { lastIpcObject: {} }];
assert.equal(MB.ipcActiveWindow(tls, null), null, "no activewindowv2 seen yet");
assert.equal(MB.ipcActiveWindow(tls, "def"), null, "focused window not answered yet");
assert.deepEqual(MB.ipcActiveWindow(tls, ""), {}, "nothing focused");
assert.equal(MB.ipcActiveWindow(tls, "abc"), tls[0].lastIpcObject, "address without 0x, other case");
assert.equal(MB.ipcActiveWindow(tls, "0xabc"), tls[0].lastIpcObject);
assert.equal(MB.isFullscreenGame({}, gameClassRe), false);
assert.equal(MB.isFullscreenGame(null, gameClassRe), false);
assert.equal(MB.isFullscreenGame({ class: "firefox", fullscreen: 2 }, gameClassRe), false);
assert.equal(MB.isFullscreenGame({ class: "cs2", fullscreen: 0 }, gameClassRe), false);
// Hyprland `fullscreen` is a bitmask (1=maximized, 2=fullscreen, 3=both): a maximized game is not fullscreen.
assert.equal(MB.isFullscreenGame({ class: "cs2", fullscreen: 1 }, gameClassRe), false, "maximized is not fullscreen");
assert.equal(MB.isFullscreenGame({ class: "cs2", fullscreen: 3 }, gameClassRe), true, "maximized+fullscreen is fullscreen");
assert.equal(MB.isFullscreenGame({ class: "cs2", fullscreen: true }, gameClassRe), true, "boolean fullscreen still counts");

console.log(`hypr IPC dedup: ${log.length} event steps identical, fallbacks ok`);
