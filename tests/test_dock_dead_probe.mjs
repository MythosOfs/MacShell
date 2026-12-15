// Regression tests for Item 525: the Dock stayed open (h=184) on DP-1 and DP-2 while DP-3 tucked, with a window under
// every Dock. A Dock probe left behind by a vanished screen made computeBusy throw ("Property 'dockZone' of object ...
// is not a function") on every compositor event, so smart hide's busyMonitors map stayed frozen at its last good value
// for every monitor until the shell restarted. The auto-hide heal (Items 475/506) only clears hover/popup latches and
// cannot touch that map.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}
const DL = loadPragmaLib("MacShell/DockLogic.js",
    ["probeAlive", "collectDockZones", "dropProbes", "computeBusyMonitors"]);

// The live layout at 14:28 CET: three 2560x1440 monitors, one tiled window on each active workspace.
const monitors = [
    { id: 1, name: "DP-2", x: 5120, y: 0, width: 2560, height: 1440, activeWorkspace: { id: 3 }, specialWorkspace: { id: 0 } },
    { id: 0, name: "DP-1", x: 2560, y: 0, width: 2560, height: 1440, activeWorkspace: { id: 2 }, specialWorkspace: { id: 0 } },
    { id: 2, name: "DP-3", x: 0, y: 0, width: 2560, height: 1440, activeWorkspace: { id: 1 }, specialWorkspace: { id: 0 } },
];
const win = (monitor, ws, x) => ({ mapped: true, hidden: false, floating: false, monitor, workspace: { id: ws },
    at: [x + 15, 43], size: [2530, 1382] });
const clients = [win(1, 3, 5120), win(0, 2, 2560), win(2, 1, 0)];

const zone = { x: 700, y: 1256, w: 1160, h: 184 };
const live = () => ({ dockZone: () => zone });
// What a destroyed QObject looks like from JS: no functions any more, and stringifying it throws.
const dead = () => ({ get dockZone() { return undefined; }, toString() { throw new TypeError("Type error"); } });
// A live Dock whose screen is already null (hotplug): dockZone itself throws.
const screenless = () => ({ dockZone() { throw new TypeError("Cannot read property 'width' of null"); } });

// The old computeBusy loop: one dead probe aborts it before busyMonitors is assigned.
function oldCollect(probes) {
    const rects = {};
    for (const nm in probes) { const u = probes[nm]; if (u) rects[nm] = u.dockZone(); }
    return rects;
}
const poisoned = { "DP-3": live(), "DP-1": live(), "DP-2": live(), "ghost": dead() };
assert.throws(() => oldCollect(poisoned), TypeError, "reproduces the live failure: the old loop throws on a dead probe");

// probeAlive tells the two apart without throwing.
assert.equal(DL.probeAlive(live()), true);
assert.equal(DL.probeAlive(dead()), false);
assert.equal(DL.probeAlive(null), false);
assert.equal(DL.probeAlive(undefined), false);
assert.equal(DL.probeAlive({ get dockZone() { throw new TypeError("gone"); } }), false, "a throwing getter counts as dead");

// collectDockZones skips dead probes (and reports them) and survives a throwing dockZone.
const z = DL.collectDockZones({ ...poisoned, "DP-4": screenless() });
assert.deepEqual(Object.keys(z.rects).sort(), ["DP-1", "DP-2", "DP-3"]);
assert.deepEqual(z.dead, ["ghost"], "only the destroyed probe is dead; a screenless live one is merely skipped");

// With the dead probe present, every monitor with a window under its Dock is busy again, so every Dock tucks.
assert.deepEqual(DL.computeBusyMonitors(monitors, clients, z.rects), { "DP-2": true, "DP-1": true, "DP-3": true });

// After the busy map recovers it follows new state: an empty workspace on DP-1 shows its Dock again.
const emptyDp1 = monitors.map((m) => m.name === "DP-1" ? { ...m, activeWorkspace: { id: 9 } } : m);
assert.deepEqual(DL.computeBusyMonitors(emptyDp1, clients, z.rects), { "DP-2": true, "DP-3": true });

// dropProbes: removes the given probe by identity (its screen name may already be unreadable), prunes dead ones,
// keeps the rest, and always returns a new object so bindings over the map re-evaluate.
const a = live(), b = live(), ghost = dead();
const map = { "DP-1": a, "DP-2": b, "": ghost };
const without = DL.dropProbes(map, a);
assert.notEqual(without, map, "a fresh map, never the same object");
assert.deepEqual(Object.keys(without), ["DP-2"]);
assert.equal(without["DP-2"], b);
assert.deepEqual(Object.keys(DL.dropProbes(map, null)), ["DP-1", "DP-2"], "null only prunes the dead");
// A new Dock that registered under the same screen name before the old one was destroyed survives the old one's removal.
const oldDp1 = live(), newDp1 = live();
assert.equal(DL.dropProbes({ "DP-1": newDp1 }, oldDp1)["DP-1"], newDp1);

// Wiring in MacDock.qml: computeBusy goes through collectDockZones and prunes, the probe unregisters by identity.
const qml = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
const busyFn = qml.slice(qml.indexOf("function computeBusy("), qml.indexOf("function computeBusy(") + 600);
assert.match(busyFn, /DockLogic\.collectDockZones\(trashProbes\)/);
assert.match(busyFn, /trashProbes = DockLogic\.dropProbes\(trashProbes, null\)/);
assert.doesNotMatch(busyFn, /\.dockZone\(\)/, "no direct dockZone() call that one dead probe can throw from");
assert.match(qml, /Component\.onDestruction: root\.trashProbes = DockLogic\.dropProbes\(root\.trashProbes, ui\)/);
assert.doesNotMatch(qml, /delete m\[win\.modelData\.name\]/, "no name-based unregister (the screen can be null by then)");

console.log("test_dock_dead_probe: ok");
