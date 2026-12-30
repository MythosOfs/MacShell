// R2 batch 2 (Item 381): recording audio options, wallpaper per Space, lock screen "Show large clock".
// Black-box: decision functions are lifted out of the QML and fed inputs; the wiring is checked in the sources.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
function lift(src, file, name, indent = "    ", env = {}) {
    const m = src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n${indent}\\}`));
    assert.ok(m, `${file}.${name}() must exist`);
    const params = m[1].split(",").map((s) => s.trim()).filter(Boolean);
    return new Function(...Object.keys(env), `return function(${params.join(",")}) {${m[2]}\n}`)(...Object.values(env));
}
const I18n = { tr: (s) => s };

// ── Capture: microphone list + Options menu ──
const cap = read("MacShell/CaptureSuite.qml");
const parseMicSources = lift(cap, "CaptureSuite", "parseMicSources");
const optionRows = lift(cap, "CaptureSuite", "optionRows", "    ", { I18n });
const pactlJson = JSON.stringify([
    { name: "zero2-eq-sink.monitor", description: "Monitor of EQ", properties: { "device.class": "monitor" } },
    { name: "alsa_input.usb-mic", description: "USB Microphone", properties: { "device.class": "sound" } },
    { name: "alsa_output.hdmi.monitor", description: "HDMI monitor", properties: {} },
    { name: "macbar_rec_mix.monitor", description: "MacShell-Recording", properties: { "device.class": "monitor" } },
]);
assert.deepEqual(parseMicSources(pactlJson), [{ name: "alsa_input.usb-mic", desc: "USB Microphone" }], "only real microphones are offered");
assert.deepEqual(parseMicSources("pactl: not json"), [], "a broken pactl answer gives an empty list");
const mics = parseMicSources(pactlJson);
const rows = optionRows(5, mics, "alsa_input.usb-mic", true);
const checked = rows.filter((r) => r.c).map((r) => r.a);
assert.deepEqual(checked, ["delay:5", "mic:alsa_input.usb-mic", "sys"], "the menu ticks the current timer, microphone and system audio");
assert.deepEqual(rows.filter((r) => r.h).map((r) => r.h), ["Timer", "Microphone", "Capture"]);
assert.ok(rows.some((r) => r.a === "mic:" && r.l === "None"), "Microphone › None");
const gone = optionRows(0, mics, "alsa_input.gone", false);
assert.ok(gone.some((r) => r.a === "mic:alsa_input.gone" && r.c && /not connected/.test(r.l)), "an unplugged picked microphone stays listed");
assert.ok(!optionRows(0, mics, "", false).some((r) => /not connected/.test(r.l || "")));
assert.doesNotMatch(cap, /recordMic\b/, "the dead recordMic flag is gone");

const bar = qmlSource("MacBar.qml");
assert.match(bar, /"recordMicSource", "recordSystemAudio"/, "audio choices persist");
assert.match(bar, /command: \["sh", recordScript, recordFile, [^\]]*recordMicSource, recordSystemAudio \? "1" : "0"\]/, "the recorder gets microphone + system audio");
assert.match(bar, /execDetached\(\["sh", recordScript, "--cleanup"\]\)/, "the PipeWire mix is removed after a recording");

// ── Wallpaper per Space ──
const spaceWallpaper = lift(bar, "MacBar", "spaceWallpaper");
const withSpaceWallpaper = lift(bar, "MacBar", "withSpaceWallpaper");
let map = {};
map = withSpaceWallpaper(map, 2, "/w/two.jpg");
map = withSpaceWallpaper(map, 3, "/w/three.jpg");
assert.equal(spaceWallpaper(map, 2, "/w/all.jpg"), "/w/two.jpg");
assert.equal(spaceWallpaper(map, 1, "/w/all.jpg"), "/w/all.jpg", "a Space without its own picture shows the all-Spaces one");
const before = map;
map = withSpaceWallpaper(map, 2, "");
assert.equal(spaceWallpaper(map, 2, "/w/all.jpg"), "/w/all.jpg", "clearing a Space falls back");
assert.equal(before["2"], "/w/two.jpg", "the map is copied, never changed in place (the settings save sees a new value)");
assert.deepEqual(Object.keys(map), ["3"], "the map holds only Spaces with their own picture (stays small)");
assert.equal(spaceWallpaper(undefined, 1, ""), "");
const spaceIds = lift(bar, "MacBar", "spaceIds");
assert.deepEqual(spaceIds([1, 3], { "2": "/w/two.jpg", "7": "/w/seven.jpg" }), [1, 2, 3, 7], "Spaces with a picture stay listed after Hyprland drops them");
assert.deepEqual(spaceIds([1], {}), [1]);
assert.match(bar, /"wallpaperAllSpaces", "wallpaperSpaces"/, "the per-Space choice persists");
assert.match(bar, /Timer \{ id: spaceWallT; interval: 120/, "workspace flicks are debounced to one fade");
assert.match(bar, /onFocusedWsIdChanged: if \(spacesActive\) spaceWallT\.restart\(\)/, "nothing runs on workspace switches with Show on all Spaces on");

// ── Lock screen: Show large clock ──
const lock = read("MacLock/LockScreen.qml");
const expr = (name) => {
    const m = lock.match(new RegExp(`readonly property (?:string|bool) ${name}: ([^\\n]+)`));
    assert.ok(m, `LockScreen.${name}`);
    return m[1];
};
const scopeOf = new Function("ckCfg", `return ${expr("ckScope")};`);
const bigClock = new Function("ckScope", "ls", `return ${expr("bigClock")};`);
assert.equal(scopeOf({}), "both", "default: Screen Saver and Lock Screen");
assert.equal(scopeOf({ s: "never" }), "never");
assert.equal(scopeOf({ s: "bogus" }), "both");
const st = (aerial, engaged) => ({ st: { aerialVideo: aerial ? "/a.mov" : "", engaged } });
assert.equal(bigClock("both", st(true, false)), true);
assert.equal(bigClock("never", st(false, true)), false);
assert.equal(bigClock("lock", st(true, false)), false, "On Lock Screen: hidden while the Aerial screen saver runs");
assert.equal(bigClock("lock", st(true, true)), true, "… and back once the lock is engaged");
assert.equal(bigClock("lock", st(false, false)), true, "no screen saver: the lock screen always shows it");
assert.match(lock, /\+ \(ls\.bigClock \? "" : "  " \+ ls\.timeStr\)/, "without the large clock the time sits in the date line");
assert.match(read("MacLock/shell.qml"), /s: \.lockClockScope\}/, "MacLock reads the scope from the settings");
assert.match(bar, /"lockClockScope"/, "the scope persists");

const sw = Object.values(loadSources()).join("\n");
assert.match(sw, /I18n\.tr\("Show large clock"\)/);
assert.match(sw, /readonly property var ids: \["never", "lock", "both"\]/, "Never | On Lock Screen | On Screen Saver and Lock Screen");
assert.match(sw, /s: b\.lockClockScope \}\);/, "Preview passes the scope to MacLock");
assert.match(sw, /running: lockPane\.visible && prefsWindow\.visible/, "the live preview clock only ticks while it is on screen");
assert.doesNotMatch(sw, /text: "9:41"/, "the style tiles show the real time");
assert.match(sw, /title: I18n\.tr\("Show on all Spaces"\)/);
console.log("r2 batch 2 ok");
