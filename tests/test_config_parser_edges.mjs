// Edge cases in display-profile/preset normalization, the Hyprland monitor-rule generator and dock/file parsers.
// node tests/test_config_parser_edges.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

function lib(file) {
    const c = vm.createContext({});
    vm.runInContext(readFileSync(new URL(`../MacShell/${file}`, import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, ""), c);
    return c;
}
const D = lib("DisplayLayout.js");
const WM = lib("WindowMgmt.js");
const DL = lib("DockLogic.js");
const plain = (v) => JSON.parse(JSON.stringify(v));

// A JSON array in "monitors" is not a monitor map: its indexes must never become outputs "0", "1".
{
    const p = D.normalizeProfile({ id: "corrupt", name: "Corrupt", monitors: ["DP-1", "DP-2"] });
    assert.deepEqual(plain(Object.keys(p.monitors)), [], "array monitors are rejected, not used as names");
    assert.equal(D.buildEval(p.monitors, ["0", "1"]), "");
}

// "preferred" is a valid monitor mode in monitorLua/keepOneActive and must survive a profile roundtrip.
{
    const p = D.normalizeProfile({ id: "auto", name: "Auto", monitors: { "DP-1": { enabled: true, mode: "preferred", position: "auto", scale: 1, transform: 0 } } });
    assert.equal(p.monitors["DP-1"].mode, "preferred");
    assert.equal(D.buildEval(p.monitors, ["DP-1"]),
        'hl.monitor({ output = "DP-1", mode = "preferred", position = "auto", scale = 1, transform = 0, vrr = 0 })');
}

// Bad VRR values must not leak `vrr = NaN` into Lua; a numeric string still works.
{
    const bad = D.monitorLua("DP-1", { enabled: true, mode: "1920x1080@60.00", vrr: "lol" });
    assert.equal(bad, 'hl.monitor({ output = "DP-1", mode = "1920x1080@60.00", position = "auto", scale = 1 })');
    assert.match(D.monitorLua("DP-1", { enabled: true, mode: "1920x1080@60.00", vrr: "2" }), /vrr = 2/);
}

// A dock margin of 0 is a real setting, not a missing one; null/unset still use the default.
{
    const base = { barEnabled: false, dockEnabled: true, hideMode: "never", bgHeight: 72, dockPosition: "bottom", tileGap: 8 };
    assert.equal(WM.usableOpts({ name: "DP-1" }, { ...base, margin: 0 }).bottomInset, 80);
    assert.equal(WM.usableOpts({ name: "DP-1" }, { ...base, margin: null }).bottomInset, 86);
    assert.equal(WM.usableOpts({ name: "DP-1" }, { ...base, margin: "bad" }).bottomInset, 86);
}

// maxRecentApps = 0 must keep zero recent apps, not fall back to the default count 3.
{
    assert.deepEqual(plain(DL.updateRecentApps(["a", "b"], ["c"], {}, {}, 0)), []);
    assert.deepEqual(plain(DL.updateRecentApps(["a", "b"], ["c"], {}, {}, "2")), ["c", "a"]);
    assert.deepEqual(plain(DL.updateRecentApps(["a", "b"], ["c"], {}, {}, undefined)), ["c", "a", "b"]);
}

console.log("ok");
