// R2 batch 3 (Item 382): Caps Lock / input source / keyboard backlight / mic mute OSDs and the Stage Manager CC tile.
// Black-box over OsdKinds.js (what each OSD kind shows), plus the wiring the e2e run (tests/e2e/r2-osds.sh) relies on.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const OK = new Function(`${read("MacShell/OsdKinds.js").replace(/^\s*\.pragma\s+library\s*/m, "")}
return { isLevel, glyph, glyphFlag, label, capsFromDevices };`)();

// kind -> capsule look
assert.deepEqual(["volume", "brightness", "kbd"].map(OK.isLevel), [true, true, true], "level kinds draw the segmented bar");
assert.deepEqual(["copy", "caps", "input", "micmute"].map(OK.isLevel), [false, false, false, false], "info kinds draw the compact capsule");
assert.deepEqual(["volume", "brightness", "kbd", "copy", "caps", "micmute", "input"].map(OK.glyph),
    ["speaker", "sun", "kblight", "clipboard", "capslock", "mic", ""]);
assert.equal(OK.label("caps", 1), "Caps Lock On");
assert.equal(OK.label("caps", 0), "Caps Lock Off");
assert.equal(OK.label("micmute", 0), "Microphone Muted");
assert.equal(OK.label("micmute", 1), "Microphone On");
assert.equal(OK.label("input", 1, "German"), "German");
assert.equal(OK.label("input", 1, undefined), "");
assert.equal(OK.label("copy", 1), "Copied to Clipboard");
assert.equal(OK.glyphFlag("micmute", 0), true, "muted mic is slashed");
assert.equal(OK.glyphFlag("micmute", 1), false);
assert.equal(OK.glyphFlag("caps", 1), true, "Caps Lock on fills the arrow");
assert.equal(OK.glyphFlag("caps", 0), false);
assert.equal(OK.glyphFlag("volume", 0), false);

// Caps Lock state from `hyprctl -j devices`
const dev = (ks) => JSON.stringify({ mice: [], keyboards: ks });
assert.equal(OK.capsFromDevices(dev([{ name: "a", main: false, capsLock: true }, { name: "b", main: true, capsLock: false }])), false, "the main keyboard wins");
assert.equal(OK.capsFromDevices(dev([{ name: "a", main: false, capsLock: false }, { name: "b", main: false, capsLock: true }])), true, "no main: any keyboard on");
assert.equal(OK.capsFromDevices(dev([{ name: "a", capsLock: false }])), false);
assert.equal(OK.capsFromDevices(dev([])), null, "no keyboards: unreadable");
assert.equal(OK.capsFromDevices(dev([{ name: "a" }])), null, "no capsLock field: unreadable");
assert.equal(OK.capsFromDevices("not json"), null);
assert.equal(OK.capsFromDevices(""), null);

// wiring: IPC entry points, Lua binds (shipped file and the installer's copy), Stage Manager tile
const bar = [qmlSource("MacBar.qml"), read("MacShell/ControlCenterPanel.qml")].join("\n");
const has = (src, re, msg) => assert.ok(re.test(src), msg || String(re));      // no 1 MB input dump on failure
for (const fn of ["capsLock(): void { root.hwCapsLock(); }", "kbdBrightnessUp(): void { root.hwKbdBrightness(0.1); }",
    "kbdBrightnessDown(): void { root.hwKbdBrightness(-0.1); }", "micMute(): void { root.hwMicMute(); }"])
    assert.ok(bar.includes(`function ${fn}`), `IpcHandler hardware.${fn.split("(")[0]}`);
has(bar, /function hwMicMute\(\) \{[\s\S]*?showOsd\("micmute"/, "mic-mute key shows the OSD");
has(bar, /function hwKbdBrightness\(d\) \{[\s\S]*?showOsd\("kbd"/, "keyboard-backlight key shows the OSD");
has(bar, /onKeyboardLayoutChanged: \{[\s\S]*?if \(!kbPrimed \|\| kbLayouts\.length < 2\) return;[\s\S]*?showOsd\("input"/,
    "a layout switch shows the OSD, the first read and single-layout setups do not");
has(bar, /\{ id: "stagemanager", label: I18n\.tr\("Stage Manager"\), glyph: "stage",\s+w: 1, h: 1, sizes: ccBtnSizes \}/);
has(bar, /case "stagemanager": return cStage;/);
assert.ok(!/ccDefault: \[[^\]]*stagemanager/.test(bar), "the tile is optional (edit catalog only)");
has(bar, /function toggleStageManager\(\) \{ if \(hub && hub\.wm\) hub\.wm\.stageManager = !hub\.wm\.stageManager; \}/);
for (const f of ["MacShell/macshell.lua", "install.sh"]) {
    const lua = read(f);
    has(lua, /hl\.bind\("Caps_Lock", hl\.dsp\.exec_cmd\(hw\("capsLock", "true"\)\), \{ locked = true, release = true, non_consuming = true, ignore_mods = true \}\)/,
        `${f}: Caps Lock bind passes the key through`);
    has(lua, /"XF86KbdBrightnessUp",\s+hw\("kbdBrightnessUp",/, `${f}: kbd backlight up goes through the shell`);
    has(lua, /"XF86KbdBrightnessDown", hw\("kbdBrightnessDown",/, `${f}: kbd backlight down goes through the shell`);
    assert.ok(!/hw\([^)]*'\*kbd_backlight\*'/.test(lua), `${f}: no single quotes inside hw()'s sh -c '...'`);
}
// no polling for the new OSDs: Caps Lock and the backlight are read once per key press
const capsBlock = bar.slice(bar.indexOf("function hwCapsLock()"), bar.indexOf("// ═════════════ KEYBOARD BRIGHTNESS"));
assert.ok(!/Timer\s*\{/.test(capsBlock), "no Caps Lock timer");
console.log("test_r2_osds: ok");
