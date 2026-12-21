// Display-mode restore and the MacLock settings.json merge from MacDock.qml.   node tests/test_dock_settings.mjs
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, existsSync, readdirSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadSources } from "../scripts/gen-settings-index.mjs";

// MacDock.qml plus the Settings window extracted from it (slotCmd lives there now)
const qml = [readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8"), ...Object.values(loadSources())].join("\n");

// normalizeModeEntry
const fs = qml.indexOf("function normalizeModeEntry(");
const bs = qml.indexOf("{", qml.indexOf(")", fs)) + 1;
let be = bs;
for (let depth = 1; depth > 0; be++) depth += qml[be] === "{" ? 1 : qml[be] === "}" ? -1 : 0;
const normalize = new Function("entry", "liveMon", qml.slice(bs, be - 1));

const live = { name: "DP-1", x: 1920, y: 0, scale: 1.5 };
assert.deepEqual(normalize("2560x1440@144.00", live), { enabled: true, mode: "2560x1440@144.00", position: "1920x0", scale: 1.5, transform: 0, vrr: 0 });
assert.deepEqual(normalize({ mode: "3840x2160@60.00", position: "0x0", scale: 2 }, live), { enabled: true, mode: "3840x2160@60.00", position: "0x0", scale: 2, transform: 0, vrr: 0 });
assert.deepEqual(normalize("1920x1080@60.00", null), { enabled: true, mode: "1920x1080@60.00", position: "auto", scale: 1, transform: 0, vrr: 0 });
assert.equal(normalize("", live), null);
assert.equal(normalize('1920x1080"; evil', live), null);
assert.equal(normalize({ mode: "1920x1080@60.00", position: '0x0" })', scale: -1 }, null).position, "auto");
// rotation / disabled / VRR survive a restart, falling back to the live monitor when a field is missing
assert.deepEqual(normalize({ mode: "1920x1080@60.00", transform: 3, vrr: 2 }, live), { enabled: true, mode: "1920x1080@60.00", position: "1920x0", scale: 1.5, transform: 3, vrr: 2 });
assert.deepEqual(normalize({ enabled: false, position: "0x0" }, live), { enabled: false, mode: "", position: "0x0", scale: 1.5, transform: 0, vrr: 0 }, "a disabled monitor may have no mode");
assert.equal(normalize({ mode: "1920x1080@60.00", transform: 9 }, live).transform, 0, "out-of-range transform falls back");
assert.equal(normalize({ mode: "1920x1080@60.00", vrr: 5 }, live).vrr, 0, "out-of-range VRR falls back");
assert.equal(normalize({ mode: "1920x1080@60.00", transform: 2 }, { name: "DP-2", transform: 1, vrr: true }).transform, 2, "saved transform wins over live");
assert.equal(normalize({ mode: "1920x1080@60.00" }, { name: "DP-2", transform: 1, vrr: true }).vrr, 1, "live VRR used when the entry omits it");

// Property (cd60474): normalizeModeEntry never emits a mode/position/scale that could break the
// quoted hyprctl Lua string, for arbitrary hostile inputs. Old version (before cd60474) had no such
// function at all — the whole command interpolated raw strings — so this file fails to load on it.
{
    const safeMode = /^[A-Za-z0-9.@]+$/;
    const safePos = /^(auto|-?[0-9]+x-?[0-9]+)$/;
    const hostile = ['1920x1080', '3840x2160@60.00', '', 'x"; os.execute("id"); --',
        '1920x1080"; }); os.exit(); {"', '   ', '1x1@1', '@@@', 'a'.repeat(40)];
    const positions = ['0x0', '1920x0', '-5x10', 'auto', '0x0" })', 'a;b', '', 'x'.repeat(20)];
    const scales = [1, 1.5, 0, -1, 1e9, NaN, '2', null, undefined];
    let n = 0;
    for (const mode of hostile) for (const position of positions) for (const scale of scales) {
        const e = normalize({ mode, position, scale }, live);
        n++;
        if (e === null) continue;
        assert.ok(safeMode.test(e.mode), `unsafe mode ${JSON.stringify(e.mode)} from ${JSON.stringify(mode)}`);
        assert.ok(safePos.test(e.position), `unsafe position ${JSON.stringify(e.position)}`);
        assert.ok(typeof e.scale === "number" && Number.isFinite(e.scale) && e.scale > 0, `unsafe scale ${e.scale}`);
    }
    console.log(`normalizeModeEntry property: ${n} combined cases stayed safe`);
}

// maclock/settings.json merge: run the real shell command in a temp HOME
const line = qml.split("\n").find(l => l.includes("readonly property string slotCmd:"));
const cmd = new Function("return " + line.slice(line.indexOf('"', line.indexOf("slotCmd:"))))();

function run(initial, slot) {
    const home = mkdtempSync(join(tmpdir(), "dock-settings-"));
    const file = join(home, ".config/maclock/settings.json");
    if (initial !== null) {
        execFileSync("mkdir", ["-p", join(home, ".config/maclock")]);
        writeFileSync(file, initial);
    }
    execFileSync("sh", ["-c", cmd, "sh", slot], { env: { ...process.env, HOME: home } });
    const leftovers = readdirSync(join(home, ".config/maclock")).filter(f => f !== "settings.json");
    assert.deepEqual(leftovers, [], "temp file left behind");
    return JSON.parse(readFileSync(file, "utf8"));
}

assert.deepEqual(run('{"canvasMode":"spotify","mediaSlot":"top"}', "bottom"), { canvasMode: "spotify", mediaSlot: "bottom" });
assert.deepEqual(run(null, "bottom"), { mediaSlot: "bottom" });
assert.deepEqual(run("{not json", "top"), { mediaSlot: "top" });
assert.deepEqual(run("", "top"), { mediaSlot: "top" });

console.log("ok");
