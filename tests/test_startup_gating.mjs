// Startup gating (Item 297, Batch E): Desktop init follows desktopIcons, the bar settings load in parallel,
// and the keyboard-brightness / AirDrop probes hang off Control Center / Hub visibility instead of shell start.
//   node tests/test_startup_gating.mjs
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");

// first balanced { ... } block after `needle`
function block(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length);
    assert.notEqual(open, -1, `missing block after: ${needle}`);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced block after: ${needle}`);
}

// a complete QML function (declaration through its closing brace)
function qmlFunction(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    let depth = 0, seen = false;
    for (let i = at; i < src.length; i++) {
        if (src[i] === "{") { depth++; seen = true; }
        else if (src[i] === "}" && seen && --depth === 0) return src.slice(at, i + 1);
    }
    assert.fail(`unbalanced function ${name}`);
}

// the Process object that contains `needle`
function processBlock(src, needle) {
    const at = src.indexOf(needle);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const start = src.lastIndexOf("Process {", at);
    assert.notEqual(start, -1, `no Process around: ${needle}`);
    return block(src.slice(start), "Process");
}

// ── R4-6: xdg-user-dir and the 8 folder SVGs only run while the desktop icons are enabled ──
const desk = read("Desktop.qml");
for (const needle of ["xdg-user-dir", "folderGenCommand()"]) {
    const b = processBlock(desk, needle);
    assert.match(b, /running: root\.enabled/, `${needle} is not gated on desktopIcons`);
}
assert.match(desk, /onEnabledChanged: \{\s*if \(enabled\) \{ if \(deskWatchReady\) scan\(\); return; \}/, "runtime enable does not rescan");

// ── R4-8: bar settings FileView loads from its own path; the merge waits for both files, dock look first ──
const bar = [read("MacBar.qml"), read("ControlCenterPanel.qml"), read("MacHub.qml"), read("SpotlightPanel.qml")].join("\n");
assert.match(bar, /id: store\s*\n\s*path: root\.configDir \+ "\/settings\.json"/, "bar settings FileView still waits for its path");
assert.doesNotMatch(bar, /store\.path\s*=/, "serial store.path hand-off is still there");
assert.match(bar, /onLoaded: \{ root\.dockLookText = text\(\); root\.dockLookDone = true; root\.mergeSettings\(\); \}/);
assert.match(bar, /onLoadFailed: \{ root\.dockLookDone = true; root\.mergeSettings\(\); \}/);
assert.match(bar, /root\.barSettingsText = text\(\); root\.lastSavedSettings = text\(\); root\.barSettingsDone = true; root\.mergeSettings\(\);\n/);
assert.match(bar, /root\.barSettingsFailed = true; root\.barSettingsDone = true; root\.mergeSettings\(\); \}/);
const merge = block(bar, "function mergeSettings()");
assert.ok(merge.includes("if (settingsMerged || !dockLookDone || !barSettingsDone) return;"), "merge is not race-guarded");
const dockApply = merge.indexOf("root.applySettings(o, [\"darkMode\"");
const barApply = merge.indexOf("root.applySettings(JSON.parse(barSettingsText)");
assert.ok(dockApply >= 0 && barApply > dockApply, "bar settings must be applied after the dock look");

// ── R4-3: no start-up probes; Control Center and Hub refresh on visibility ──
assert.doesNotMatch(bar, /interval: 1800; running: true/);
assert.doesNotMatch(bar, /interval: 2200; running: true/);
assert.match(bar, /onVisibleChanged: if \(visible\) Qt\.callLater\(function \(\) \{ if \(cc\.visible\) \{ barCtx\.refreshBrightness\(\); barCtx\.refreshKbBrightness\(\); barCtx\.refreshAirDrop\(\); \} \}\)/);
assert.match(bar, /onVisibleChanged: if \(visible\) \{ barCtx\.refreshKbBrightness\(\); barCtx\.refreshAirDrop\(\); \}/);
for (const fn of ["refreshKbBrightness", "refreshAirDrop"]) assert.match(bar, new RegExp(`function ${fn}\\(`));

// ── R4-5: one wallpaper probe in shell.qml; the bar only consumes its live path (awww-first, as before) ──
const shell = read("ShellMain.qml");
assert.match(shell, /wallpaper\.live/);
assert.doesNotMatch(bar, /awwwQueryProc/);
const dom = block(bar, "readonly property string dominantWallpaperPath");
assert.ok(dom.includes('wallpaperMap["wallpaper.live"]'), "bar does not use the shared live path");
assert.ok(dom.indexOf('wallpaperMap["wallpaper.live"]') < dom.indexOf("wallpaperFor("), "live path must win over the override map");
const rootAt = bar.search(/\n    Component\.onCompleted: \{/);
assert.notEqual(rootAt, -1, "root Component.onCompleted missing");
const done = block(bar.slice(rootAt), "Component.onCompleted:");
assert.ok(done.indexOf("hub.refreshWallpaper") < done.indexOf("wallpaperColorTimer.start"), "shared probe must start before the accent timer");

// B1: without awww/swww there is no live path, so the bar falls back to wallpaperFor(): override wins, ~ is expanded
const makeWallpaperFor = new Function("wallpaperPath", "wallpaperMap", "Quickshell",
    `${qmlFunction(bar, "wallpaperFor")}; return wallpaperFor;`);
const fakeQs = { env: () => "/home/u" };
assert.equal(makeWallpaperFor("/wall/picked.png", { "wallpaper.default": "/old/hp.png" }, fakeQs)("DP-1"), "/wall/picked.png");
assert.equal(makeWallpaperFor("", { "wallpaper.default": "~/Pictures/wall.jpg" }, fakeQs)("DP-1"), "/home/u/Pictures/wall.jpg");
assert.equal(makeWallpaperFor("", { "wallpaper.monitors.DP-1": "/m.png", "wallpaper.default": "/d.png" }, fakeQs)("DP-1"), "/m.png");

// B2: a chosen video wallpaper re-probes the wallpaper at once instead of waiting for the 30 s tick
const setwall = bar.slice(bar.indexOf("id: wpApplyProc"), bar.indexOf("id: wpThumbBuild"));
assert.ok(setwall.includes("root.hub.refreshWallpaper"), "wpApplyProc does not refresh the wallpaper");
assert.ok(setwall.indexOf("root.wallpaperPath = still") < setwall.indexOf("root.hub.refreshWallpaper"), "refresh must follow the new path");

// Wallpaper accent: one ImageMagick run per picture, on a scaled JPEG decode
function samplerRig() {
    const root = { dominantWallpaperPath: "", wallpaperAccentFor: "", wallpaperSampleForce: true, wpApplyPending: null };
    const proc = { running: false, samplePath: "", command: null }, timer = { restart() { timer.due = true; }, due: false };
    const handler = (name) => bar.match(new RegExp(`^ {4}${name}: (.*)$`, "m"))[1];
    const bind = (body, ...params) => new Function("root", "wallpaperColorProc", "wallpaperColorTimer", "Qt", ...params, `with (root) { ${body}\n}`)
        .bind(null, root, proc, timer, { callLater() {} });
    const exited = bar.slice(bar.indexOf("onExited:", bar.indexOf("id: wpApplyProc")));
    const sample = bind(`${qmlFunction(bar, "sampleWallpaperColor")}; sampleWallpaperColor();`);
    let runs = 0;
    return {
        root, proc,
        mapChanged: bind(handler("onWallpaperMapChanged")),
        pathChanged: bind(handler("onDominantWallpaperPathChanged")),
        applied: bind(block(exited, "onExited:"), "code"),
        settle() {                       // the timer fires, ImageMagick finishes; returns the runs so far
            if (timer.due) { timer.due = false; sample(); }
            if (proc.running) { runs++; proc.running = false; root.wallpaperAccentFor = proc.samplePath; }
            return runs;
        },
    };
}
const rig = samplerRig();
rig.root.dominantWallpaperPath = "/a.jpg"; rig.pathChanged();
assert.equal(rig.settle(), 1, "a new picture is sampled");
rig.mapChanged();
assert.equal(rig.settle(), 1, "a map update with the same picture must not decode it again");
rig.applied(3);
assert.equal(rig.settle(), 1, "a restore that changed nothing must not decode the picture again");
rig.applied(0);
assert.equal(rig.settle(), 2, "an applied wallpaper is sampled even under the same path");
rig.root.dominantWallpaperPath = "/b.jpg"; rig.mapChanged(); rig.pathChanged();
assert.equal(rig.settle(), 3, "the next picture is sampled");

const tmp = mkdtempSync(join(tmpdir(), "startup-gating-"));
try {
    // the restore script says "already shown" (3) only when awww shows this very picture
    const pic = join(tmp, "wall.jpg");
    writeFileSync(pic, "");
    writeFileSync(join(tmp, "awww"), '#!/bin/sh\n[ "$1" = query ] && echo "DP-1: image: $SHOWN"\nexit 0\n', { mode: 0o755 });
    let restore = null;
    new Function("root", `with (root) { ${qmlFunction(bar, "wpRestore")}; wpRestore(); }`)({
        wpHasPair: false, focusPrevWallpaper: "", activeFocusProfile: null, wallpaperVideo: "", spacesActive: false, wpRestorePath: pic,
        wallpaperCmd: "", get root() { return this; }, awwwScript: "echo applied", wpRun: (cmd) => { restore = cmd; },
    });
    const run = (shown) => spawnSync(restore[0], restore.slice(1), { encoding: "utf8", env: { ...process.env, PATH: `${tmp}:${process.env.PATH}`, SHOWN: shown } });
    assert.deepEqual([run(pic).status, run(pic).stdout], [3, ""]);
    assert.deepEqual([run("/other.jpg").status, run("/other.jpg").stdout], [0, "applied\n"]);

    // ImageMagick refuses images wider than the limit, so only a scaled decode gives colours here
    if (spawnSync("magick", ["-version"]).status === 0) {
        const photo = join(tmp, "photo.jpg");
        assert.equal(spawnSync("magick", ["-size", "3000x2000", "xc:#205080", photo]).status, 0);
        rig.root.dominantWallpaperPath = photo; rig.pathChanged(); rig.settle();
        const out = spawnSync(rig.proc.command[0], rig.proc.command.slice(1), { encoding: "utf8", env: { ...process.env, MAGICK_WIDTH_LIMIT: "1500" } }).stdout;
        const hex = (out.match(/#([0-9a-f]{6})/i) || [])[1];
        assert.ok(hex, "a large JPEG is decoded at full size for the accent");
        [0x20, 0x50, 0x80].forEach((want, i) => assert.ok(Math.abs(parseInt(hex.slice(2 * i, 2 * i + 2), 16) - want) <= 3, `accent #${hex}`));
    }
} finally {
    rmSync(tmp, { recursive: true, force: true });
}

console.log("ok");
