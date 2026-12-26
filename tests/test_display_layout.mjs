// Display arrangement math, hyprctl command generation, display profiles and the revert guard.
// node tests/test_display_layout.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/DisplayLayout.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*$/m, "");
const ctx = vm.createContext({});
vm.runInContext(src, ctx);
const D = ctx;
const J = v => JSON.parse(JSON.stringify(v)); // vm values live in another realm

// ── geometry ──
assert.deepEqual({ ...D.logicalSize({ width: 2560, height: 1440, scale: 1 }) }, { w: 2560, h: 1440 });
assert.deepEqual({ ...D.logicalSize({ width: 3840, height: 2160, scale: 2 }) }, { w: 1920, h: 1080 });
assert.deepEqual({ ...D.logicalSize({ width: 1920, height: 1080, scale: 1, transform: 1 }) }, { w: 1080, h: 1920 }, "90° swaps axes");
assert.deepEqual({ ...D.logicalSize({ width: 1920, height: 1080, scale: 0 }) }, { w: 1920, h: 1080 }, "bad scale falls back to 1");
// a powered-off output reports 0x0: size it from the first advertised mode instead of collapsing to a dot
assert.deepEqual({ ...D.logicalSize({ width: 0, height: 0, scale: 1, availableModes: ["1920x1080@60.00Hz", "1280x720@60.00Hz"] }) }, { w: 1920, h: 1080 });
assert.equal(D.firstMode(["nonsense", "2560x1440@144.00Hz"]), "2560x1440@144.00");
assert.equal(D.firstMode([]), "");
assert.equal(D.currentModeOf({ width: 0, height: 0, availableModes: ["1920x1080@60.00Hz"] }), "1920x1080@60.00");
assert.equal(D.currentModeOf({ width: 2560, height: 1440, refreshRate: 240, availableModes: ["1920x1080@60.00Hz"] }), "2560x1440@240.00", "current mode wins over the list");

assert.equal(D.rectsOverlap({ x: 0, y: 0, w: 10, h: 10 }, { x: 10, y: 0, w: 10, h: 10 }), false, "touching is not overlapping");
assert.equal(D.rectsOverlap({ x: 0, y: 0, w: 10, h: 10 }, { x: 9, y: 0, w: 10, h: 10 }), true);

const b = D.boundsOf([{ x: -1920, y: 0, w: 1920, h: 1080 }, { x: 0, y: 0, w: 2560, h: 1440 }]);
assert.deepEqual({ minX: b.minX, minY: b.minY, maxX: b.maxX, maxY: b.maxY, w: b.w, h: b.h },
    { minX: -1920, minY: 0, maxX: 2560, maxY: 1440, w: 4480, h: 1440 });

const view = D.fitTransform([{ x: 0, y: 0, w: 1000, h: 1000 }, { x: 1000, y: 0, w: 1000, h: 1000 }], 400, 200, 10);
const p = D.toCanvas(1000, 0, view), back = D.toLogical(p.x, p.y, view);
assert.ok(Math.abs(back.x - 1000) < 1e-9 && Math.abs(back.y) < 1e-9, "canvas ↔ logical roundtrip");

// ── snapping ──
const still = [{ name: "A", x: 0, y: 0, w: 1920, h: 1080 }];
let s = D.snapMove({ name: "B", x: 1930, y: 4, w: 1920, h: 1080 }, still, 14);
assert.equal(s.x, 1920, "snaps to the right edge of A");
assert.equal(s.y, 0, "snaps to the top edge of A");
assert.ok(s.guides.some(g => g.axis === "x" && g.at === 1920));

s = D.snapMove({ name: "B", x: -1910, y: 0, w: 1920, h: 1080 }, still, 14);
assert.equal(s.x, -1920, "snaps to the left edge of A");

s = D.snapMove({ name: "B", x: 2000, y: 200, w: 800, h: 600 }, still, 14);
assert.equal(s.x, 2000, "no snap outside the threshold");
assert.equal(s.y, 200);
assert.equal(s.guides.length, 0);

// dropping almost on top of A pushes the newcomer out instead of overlapping
s = D.snapMove({ name: "B", x: 100, y: 100, w: 1920, h: 1080 }, still, 14);
const dropped = { name: "B", x: s.x, y: s.y, w: 1920, h: 1080 };
assert.equal(D.rectsOverlap(dropped, still[0]), false, "never leaves an overlap");

// autoArrange lays displays in a gap-free row
const row = D.autoArrange([{ name: "A", x: 500, y: 0, width: 1000, height: 500, scale: 1 }, { name: "B", x: 0, y: 0, width: 2000, height: 500, scale: 1 }]);
assert.deepEqual(J(row), { B: { x: 0, y: 0 }, A: { x: 2000, y: 0 } });

// ── modes ──
assert.deepEqual({ ...D.parseMode("2560x1440@239.97Hz") }, { w: 2560, h: 1440, hz: 239.97 });
assert.equal(D.parseMode("garbage"), null);
assert.equal(D.modeString(1920, 1080, 60), "1920x1080@60.00");
// every generated mode string must parse back (the refresh dropdown feeds on this)
assert.deepEqual({ ...D.parseMode(D.modeString(1920, 1080, 59.94)) }, { w: 1920, h: 1080, hz: 59.94 });
assert.deepEqual({ ...D.parseMode("1920x1080@60.00") }, { w: 1920, h: 1080, hz: 60 }, "modeString output without Hz parses");
const modes = ["1920x1080@60.00Hz", "1920x1080@144.00Hz", "2560x1440@144.00Hz", "2560x1440@144.00Hz"];
assert.deepEqual(J(D.resolutionsOf(modes).map(r => r.w + "x" + r.h)), ["2560x1440", "1920x1080"]);
assert.deepEqual(J(D.ratesFor(modes, 1920, 1080)), [144, 60]);
assert.equal(D.bestMode(modes, 1920, 1080, 120).hz, 144);
// a custom mode that the display does not advertise stays pickable; an advertised one is not listed twice
const customMode = D.pickableModes({ width: 3440, height: 1440, refreshRate: 100.001, availableModes: modes });
assert.deepEqual(J(D.resolutionsOf(customMode).map(r => r.w + "x" + r.h)), ["3440x1440", "2560x1440", "1920x1080"]);
assert.deepEqual(J(D.ratesFor(customMode, 3440, 1440)), [100]);
assert.deepEqual(J(D.pickableModes({ width: 1920, height: 1080, refreshRate: 60.004, availableModes: modes })), modes);
assert.deepEqual(J(D.pickableModes(null)), []);

// ── hyprctl eval generation (Hyprland 0.57 dropped `hyprctl keyword`/`--batch` monitor rules) ──
assert.equal(D.monitorLua("DP-1", { enabled: true, mode: "2560x1440@144.00", position: "0x0", scale: 1, transform: 0 }),
    'hl.monitor({ output = "DP-1", mode = "2560x1440@144.00", position = "0x0", scale = 1, transform = 0 })');
assert.equal(D.monitorLua("DP-2", { enabled: false }), 'hl.monitor({ output = "DP-2", disabled = true })');
// VRR is a first-class field in hl.monitor, never the old ",8,<vrr>" bitdepth slot
const vrrCall = D.monitorLua("DP-3", { enabled: true, mode: "1920x1080@60.00", position: "-1920x0", scale: 1.5, transform: 1, vrr: 2 });
assert.equal(vrrCall, 'hl.monitor({ output = "DP-3", mode = "1920x1080@60.00", position = "-1920x0", scale = 1.5, transform = 1, vrr = 2 })');
assert.ok(/vrr = 2/.test(vrrCall));
assert.ok(!/,\s*8\s*,/.test(vrrCall), "VRR must not be emitted in the bitdepth slot");
assert.match(D.monitorLua("DP-1", { enabled: true, mode: "1920x1080@60.00", vrr: 0 }), /vrr = 0/, "VRR off is still sent explicitly");
assert.equal(D.monitorLua('DP-1"; rm -rf /', { enabled: true, mode: "1920x1080@60.00" }), "", "hostile name rejected");
assert.equal(D.monitorLua("DP-1", { enabled: true, mode: '1920x1080"; os.exit()' }), "", "hostile mode rejected");
assert.equal(D.monitorLua("DP-1", { enabled: true, mode: "1920x1080@60.00", position: "0x0; evil" }),
    'hl.monitor({ output = "DP-1", mode = "1920x1080@60.00", position = "auto", scale = 1 })', "bad position falls back to auto");

const code = D.buildEval({
    "DP-1": { enabled: true, mode: "2560x1440@144.00", position: "0x0", scale: 1, transform: 0 },
    "DP-2": { enabled: false },
    "bad name": { enabled: true, mode: "1920x1080@60.00" }
}, ["DP-1", "DP-2", "bad name"]);
assert.equal(code, 'hl.monitor({ output = "DP-1", mode = "2560x1440@144.00", position = "0x0", scale = 1, transform = 0 })\nhl.monitor({ output = "DP-2", disabled = true })');
assert.deepEqual(J(D.applyArgv(code)), ["hyprctl", "eval", code]);

// property: no name/mode/position can inject Lua syntax or a shell metacharacter
for (const name of ["DP-1", 'x"; os.exit(); --', "a b", "a,b", "-", "..", "DP_2.1"]) {
    for (const mode of ["1920x1080@60.00", '1920x1080@60"; --', "", "1x1@1"]) {
        for (const position of ["0x0", "-5x10", '0x0" })', "auto", "x"]) {
            const call = D.monitorLua(name, { enabled: true, mode, position, scale: 1, transform: 0 });
            assert.ok(!/[`$;|&]/.test(call), `unsafe call ${JSON.stringify(call)}`);
            assert.ok(!/\\/.test(call), `unexpected escape ${JSON.stringify(call)}`);
            assert.equal((call.match(/"/g) || []).length % 2, 0, `unbalanced quotes ${JSON.stringify(call)}`);
            assert.ok(!/os\.exit|rm -rf/.test(call));
        }
    }
}

// ── profiles ──
const monitors = [
    { name: "DP-1", description: "AOC 24G2", x: 0, y: 0, width: 1920, height: 1080, refreshRate: 60, scale: 1, transform: 0 },
    { name: "DP-2", description: "MSI MAG 274QRF", x: 1920, y: 0, width: 2560, height: 1440, refreshRate: 240, scale: 1, transform: 0 },
    { name: "DP-3", description: "Samsung Odyssey", x: 4480, y: 0, width: 1920, height: 1080, refreshRate: 60, scale: 1, transform: 0 },
    { name: "HDMI-A-1", description: "Medion TV", x: 6400, y: 0, width: 1920, height: 1080, refreshRate: 60, scale: 1, transform: 0, disabled: true }
];

const work = D.preset("work", monitors, "DP-2");
assert.equal(work.monitors["HDMI-A-1"].enabled, false, "disabled TV stays disabled in Work");
assert.equal(work.monitors["DP-2"].enabled, true);
assert.deepEqual(J(work.bar), { enabled: true, autoHide: false });

const gaming = D.preset("gaming", monitors, "DP-2");
assert.equal(gaming.monitors["DP-2"].enabled, true);
assert.equal(gaming.monitors["DP-1"].enabled, false);
assert.deepEqual(J(gaming.dock), { enabled: true, autoHide: true });

const tv = D.preset("tv", monitors, "DP-2");
assert.equal(D.pickTv(monitors, "DP-2").name, "HDMI-A-1", "Medion TV wins the TV pick");
assert.equal(tv.monitors["HDMI-A-1"].enabled, true);
assert.equal(tv.monitors["DP-1"].enabled, false);

// normalize / diff-gated write
const custom = D.profileFromState("mine", "Desk", monitors, { enabled: true, autoHide: false }, { enabled: true, autoHide: true });
assert.deepEqual(J(D.diffProfile(custom, JSON.parse(JSON.stringify(custom)))), [], "identical profile has no diff");
const changed = JSON.parse(JSON.stringify(custom));
changed.monitors["DP-2"].scale = 2;
changed.dock.autoHide = false;
assert.deepEqual(J(D.diffProfile(custom, changed)), ["monitors.DP-2", "dock"]);

const hostile = D.normalizeProfile({ id: 'x" };', name: "n", monitors: { 'DP-1"; rm': { mode: "bad" } }, bar: { enabled: false } });
assert.equal(hostile.id, "x", "id is sanitized");
assert.deepEqual(Object.keys(hostile.monitors), [], "hostile monitor names are dropped");
assert.equal(hostile.bar.enabled, false);

let list = D.upsertProfile([], custom);
assert.equal(list.length, 1);
list = D.upsertProfile(list, { ...custom, name: "Desk 2" });
assert.equal(list.length, 1, "upsert replaces by id");
list = D.renameProfile(list, "mine", "Renamed");
assert.equal(list[0].name, "Renamed");
list = D.removeProfile(list, "mine");
assert.equal(list.length, 0);

const profiles = [D.preset("work", monitors, "DP-2"), D.preset("gaming", monitors, "DP-2")];
assert.equal(D.activeProfileId(profiles, monitors, { enabled: true, autoHide: false }, { enabled: true, autoHide: false }), "work");
assert.equal(D.activeProfileId(profiles, [{ ...monitors[1], disabled: false }, { ...monitors[0], disabled: true }, { ...monitors[2], disabled: true }, { ...monitors[3], disabled: true }],
    { enabled: true, autoHide: true }, { enabled: true, autoHide: true }), "gaming");

// ── revert guard ──
let st = D.revertBegin(D.revertState(), { monitors: { "DP-1": { mode: "1920x1080@60.00" } } }, 15);
assert.equal(st.active, true);
assert.equal(st.left, 15);
let tick
for (let i = 0; i < 14; i++) { tick = D.revertTick(st); st = tick.state; assert.equal(tick.expired, false); }
assert.equal(st.left, 1);
tick = D.revertTick(st);
assert.equal(tick.expired, true, "expires after exactly 15 ticks");
assert.equal(tick.state.active, false);
assert.deepEqual(J(tick.state.snapshot), { monitors: { "DP-1": { mode: "1920x1080@60.00" } } }, "snapshot survives expiry for rollback");

let keep = D.revertKeep(D.revertBegin(D.revertState(), { a: 1 }, 15));
assert.equal(keep.state.active, false);
assert.deepEqual(J(keep.snapshot), { a: 1 });
let cancel = D.revertCancel(D.revertBegin(D.revertState(), { a: 1 }, 15));
assert.equal(cancel.state.active, false);
assert.equal(D.revertTick(D.revertState()).expired, false, "idle ticks never expire");

console.log("ok");
