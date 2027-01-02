// R2 batch 3 (Item 418): MacGreeter gs properties, LockScreen localFileUrl, WeatherWidget.showIcon,
// MacWidgets glassState recovery & light-mode darkGlass, MacDock folder drop & fullscreenOf,
// MacBar ccMaxRows & ClockApp updateAlarm.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
function lift(src, file, name, indent = "    ", env = {}) {
    const m = src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([^\\n}]*)\\}`))
        || src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n${indent}\\}`));
    assert.ok(m, `${file}.${name}() must exist`);
    const params = m[1].split(",").map((s) => s.trim()).filter(Boolean);
    return new Function(...Object.keys(env), `return function(${params.join(",")}) {${m[2]}\n}`)(...Object.values(env));
}

function loadQmlJs(relPath) {
    const src = read(relPath).replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ URL, encodeURI, decodeURIComponent });
    vm.runInContext(src, ctx, { filename: relPath });
    return ctx;
}

// ── 1. MacGreeter gs properties ──
const greeter = read("MacGreeter/shell.qml");
const gsMatch = greeter.match(/QtObject\s*\{\s*id:\s*gs([\s\S]*?)\n    \}/);
assert.ok(gsMatch, "MacGreeter/shell.qml must define QtObject { id: gs }");
const gsBody = gsMatch[1];
assert.match(gsBody, /property string aerialVideo:\s*""/, "gs.aerialVideo defined as empty string");
assert.match(gsBody, /property real aerialRate:\s*1(\.0)?/, "gs.aerialRate defined as finite real");
assert.match(gsBody, /property string canvasMode:\s*"off"/, "gs.canvasMode defined");
assert.match(gsBody, /property string canvasVideo:\s*""/, "gs.canvasVideo defined");
assert.match(gsBody, /property string canvasSource:\s*""/, "gs.canvasSource defined");

// ── 2. LockScreen localFileUrl + URL-encoded wallpaper/video/avatar ──
const lock = read("MacLock/LockScreen.qml");
const localFileUrl = lift(lock, "LockScreen", "localFileUrl", "    ", { FileUrl: loadQmlJs("shared/FileUrl.js") });
assert.equal(localFileUrl(""), "");
assert.equal(localFileUrl(undefined), "");
assert.equal(
    localFileUrl("/home/leon/My Wallpapers/50% #1?v=2.jpg"),
    "file:///home/leon/My%20Wallpapers/50%25%20%231%3Fv=2.jpg",
    "spaces, %, # and ? are URL-encoded"
);
assert.equal(
    localFileUrl("file:///already/encoded%20path.png"),
    "file:///already/encoded%20path.png",
    "already-file:// URL is not double-prefixed"
);
assert.match(lock, /source:\s*ls\.st\.wallpaper\s*\?\s*ls\.localFileUrl\(ls\.st\.wallpaper\)\s*:\s*""/, "wallpaper uses localFileUrl");
assert.match(lock, /source:\s*wallVideo\.videoSrc\s*\?\s*ls\.localFileUrl\(wallVideo\.videoSrc\)\s*:\s*""/, "wallVideo uses localFileUrl");
assert.match(lock, /source:\s*ls\.st\.avatar\s*\?\s*ls\.localFileUrl\(ls\.st\.avatar\)\s*:\s*""/, "avatar uses localFileUrl");
assert.doesNotMatch(lock, /"file:\/\/"\s*\+\s*ls\.st\.(wallpaper|avatar)/, "no raw file:// concatenation for wallpaper/avatar");

// ── 3. WeatherWidget.showIcon covers every wmo() kind + WeatherIcon.qml glyph ──
const weather = read("MacShell/WeatherWidget.qml");
const weatherIcon = read("MacShell/WeatherIcon.qml");
const widgets = read("MacShell/MacWidgets.qml");
const showIcon = lift(weather, "WeatherWidget", "showIcon");
const wmo = lift(widgets, "MacWidgets", "wmo");

const allCodes = [0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99, 999];
const seenKinds = new Set();
for (const code of allCodes) {
    for (const day of [true, false]) {
        const info = wmo(code, day);
        seenKinds.add(info.k);
        assert.equal(showIcon(info.k), true, `showIcon must be true for wmo(${code}, ${day}) -> ${info.k}`);
    }
}
for (const k of ["sun", "moon", "partly", "partlyNight", "cloud", "fog", "rain", "snow", "storm"]) {
    assert.ok(seenKinds.has(k), `wmo() must produce ${k}`);
    assert.equal(showIcon(k), true, `showIcon(${k}) must be true`);
    assert.match(weatherIcon, new RegExp(`case "${k}":`), `WeatherIcon.qml must draw ${k}`);
}
assert.equal(showIcon(""), false, "empty kind hidden");
assert.equal(showIcon("unknown"), false, "unknown kind hidden");

// ── 4. MacWidgets glassState recovery/retry + Light-Mode darkGlass ──
assert.match(widgets, /readonly property bool darkGlass:\s*\(hub && hub\.bar\)\s*\?\s*hub\.bar\.darkMode\s*:\s*true/, "darkGlass follows hub.bar.darkMode");
assert.doesNotMatch(widgets, /readonly property bool darkGlass:\s*true\b/, "darkGlass is not hardcoded true");
const darkGlassExpr = widgets.match(/readonly property bool darkGlass:\s*([^\n]+)/)[1];
const evalDarkGlass = new Function("hub", `return ${darkGlassExpr};`);
assert.equal(evalDarkGlass({ bar: { darkMode: false } }), false, "Light mode reaches widgets");
assert.equal(evalDarkGlass({ bar: { darkMode: true } }), true, "Dark mode reaches widgets");
assert.equal(evalDarkGlass(null), true, "null hub defaults to darkGlass=true");

assert.match(widgets, /property int glassRetries:\s*0/, "glassRetries counter present");
assert.match(widgets, /readonly property int glassMaxRetries:\s*3/, "glassMaxRetries bounded");
assert.match(widgets, /Timer\s*\{\s*id:\s*glassStableT/, "glassStableT settling timer present");
assert.match(widgets, /Timer\s*\{\s*id:\s*glassRetryT/, "glassRetryT timer present");
assert.match(widgets, /function retryGlass\(\)/, "retryGlass() recovery entrypoint present");
assert.match(widgets, /function startGlass\(force\)/, "startGlass supports forced retry");

// Simulate MacWidgets glassState transitions (including ShaderEffect.Error after qsb exit 0)
{
    const onStateBody = widgets.match(/onGlassStateChanged:\s*\{([\s\S]*?)\n    \}/);
    assert.ok(onStateBody, "onGlassStateChanged handler must exist");
    let glassState = "idle", glassRetries = 0;
    const glassMaxRetries = 3, ready = true, anyLiquid = true;
    const glassRetryT = { running: false, interval: 0, restart() { this.running = true; }, stop() { this.running = false; } };
    const glassStableT = { running: false, restart() { this.running = true; }, stop() { this.running = false; } };
    const onGlassStateChanged = new Function(
        "ctx",
        `with (ctx) { ${onStateBody[1]} }`
    );
    const setState = (s) => {
        glassState = s;
        onGlassStateChanged({ glassState, ready, anyLiquid, glassRetries, glassMaxRetries, glassRetryT, glassStableT });
    };
    // Repeated building -> ready -> ShaderEffect.Error (failed) must stop retrying at glassMaxRetries
    for (let attempt = 0; attempt < 3; attempt++) {
        setState("building");
        setState("ready");
        assert.equal(glassStableT.running, true, "settling timer arms on ready");
        setState("failed"); // ShaderEffect.Error before settling timer fires
        assert.equal(glassStableT.running, false, "settling timer cancelled on failed");
        assert.equal(glassRetryT.running, true, `retry #${attempt + 1} scheduled`);
        assert.equal(glassRetryT.interval, 10000 * Math.pow(3, attempt), "exponential backoff");
        glassRetries++;
        glassRetryT.stop();
    }
    setState("building");
    setState("ready");
    setState("failed");
    assert.equal(glassRetryT.running, false, "stops retrying once glassRetries === glassMaxRetries");
}

// ── 5. MacDock folder drop with file:// URLs + fullscreenOf ──
const DockLogic = loadQmlJs("MacShell/DockLogic.js");
assert.deepEqual(
    Array.from(DockLogic.normalizeLocalPaths([
        "file:///home/leon/My%20Docs/a%20%231.pdf",
        "file://localhost/tmp/test%20file.txt",
        "/plain/path/file.png",
        "   ",
        ""
    ])),
    [
        "/home/leon/My Docs/a #1.pdf",
        "/tmp/test file.txt",
        "/plain/path/file.png"
    ],
    "normalizeLocalPaths decodes file:// and file://localhost URLs and preserves plain paths"
);
const dock = qmlSource("MacDock.qml");
assert.match(
    dock,
    /function dropFilesOnApp\(appKey, paths\)\s*\{[\s\S]*?DockLogic\.normalizeLocalPaths\(paths\)[\s\S]*?mv -n -- \\"\$f\\" \\"\$d\/\$n\\"[\s\S]*?\.concat\(clean\)/,
    "dropFilesOnApp normalizes file:// URLs before mv to a collision-free name in the folder"
);

const decor = read("MacShell/WindowDecor.qml");
const fullscreenOfMatch = decor.match(/function fullscreenOf\(c\)\s*\{([^\n]+)\}/);
assert.ok(fullscreenOfMatch, "WindowDecor.fullscreenOf must exist");
const fullscreenOf = new Function("c", fullscreenOfMatch[1]);
assert.equal(fullscreenOf({ fullscreen: 0 }), false, "0 is not fullscreen");
assert.equal(fullscreenOf({ fullscreen: 1 }), false, "1 (maximized / Zoom) is NOT fullscreen");
assert.equal(fullscreenOf({ fullscreen: 2 }), true, "2 (fullscreen) is detected");
assert.equal(fullscreenOf({ fullscreen: 3 }), true, "3 (fullscreen+maximized) is detected");
assert.equal(fullscreenOf({ fullscreen: true }), true, "legacy boolean true is detected");
assert.equal(fullscreenOf({ fullscreen: false }), false, "false is not fullscreen");
assert.equal(fullscreenOf(null), false, "null is safe");

const wmgmt = read("MacShell/WindowMgmt.qml");
assert.match(wmgmt, /c\.fullscreen === true \|\| \(typeof c\.fullscreen === "number" && \(c\.fullscreen & 2\) !== 0\)/, "WindowMgmt.screenHasFullscreen checks fullscreen bit (2|3, not maximized 1)");

// ── 6. MacBar ccMaxRows & ClockApp updateAlarm ──
const bar = qmlSource("MacBar.qml");
const catalog = {
    wifi: { id: "wifi", w: 2, h: 1 },
    bluetooth: { id: "bluetooth", w: 2, h: 1 },
    airplane: { id: "airplane", w: 1, h: 1 },
    focus: { id: "focus", w: 2, h: 1 },
    nightshift: { id: "nightshift", w: 1, h: 1 },
    keepawake: { id: "keepawake", w: 1, h: 1 },
    gaming: { id: "gaming", w: 2, h: 1 },
    record: { id: "record", w: 2, h: 1 },
    nowplaying: { id: "nowplaying", w: 2, h: 2 },
    display: { id: "display", w: 4, h: 1 },
    sound: { id: "sound", w: 4, h: 1 },
    kbbacklight: { id: "kbbacklight", w: 4, h: 1 },
    mirroring: { id: "mirroring", w: 2, h: 1 },
    airdrop: { id: "airdrop", w: 1, h: 1 },
    stagemanager: { id: "stagemanager", w: 1, h: 1 },
};
const ccLayout = lift(bar, "MacBar", "ccLayout", "    ", {
    ccPos: [],
    ccDef: (id) => catalog[id] || null,
    ccCols: 4,
    ccGridStride: 4096,
    ccMaxRows: 8,
    ccCellH: 66,
    ccGap: 6,
    ccSliderGap: 10,
});

// Saved positions beyond ccMaxRows must be relocated inside 0..ccMaxRows-1
const p1 = ccLayout(["wifi", "display", "sound"], 0, ["wifi:0:9", "display:0:12", "sound:0:7"]);
assert.ok(p1.rows <= 8, `rows <= 8, got ${p1.rows}`);
assert.ok(p1.gridRows <= 8, `gridRows <= 8, got ${p1.gridRows}`);
assert.equal(p1.items.length, 3, "all 3 controls placed");
for (const it of p1.items) {
    assert.ok(it.row + it.h <= 8, `${it.id} stays within ccMaxRows (row=${it.row}, h=${it.h})`);
    assert.ok(Number.isFinite(it.y) && Number.isFinite(it.hpx), `${it.id} has finite y/hpx`);
}
// Edit mode extra rows must still respect ccMaxRows
const p2 = ccLayout(Object.keys(catalog), 2, []);
assert.ok(p2.rows <= 8, `full catalog rows <= 8, got ${p2.rows}`);
assert.ok(p2.gridRows <= 8, `full catalog edit-mode gridRows <= 8, got ${p2.gridRows}`);
for (const it of p2.items) {
    assert.ok(it.row + it.h <= 8, `${it.id} within ccMaxRows`);
    assert.ok(Number.isFinite(it.y) && Number.isFinite(it.hpx), `${it.id} finite y/hpx`);
}
// Overflow case: even if more 2x2 tiles are requested than 8 rows can hold, nothing exceeds ccMaxRows or produces NaN
const bigCatalog = {};
for (let i = 0; i < 12; i++) bigCatalog[`b${i}`] = { id: `b${i}`, w: 2, h: 2 };
const ccLayoutBig = lift(bar, "MacBar", "ccLayout", "    ", {
    ccPos: [],
    ccDef: (id) => bigCatalog[id] || null,
    ccCols: 4,
    ccGridStride: 4096,
    ccMaxRows: 8,
    ccCellH: 66,
    ccGap: 6,
    ccSliderGap: 10,
});
const p3 = ccLayoutBig(Object.keys(bigCatalog), 2, []);
assert.equal(p3.rows, 8, "overflow capped at 8 rows");
assert.equal(p3.gridRows, 8, "overflow gridRows capped at 8");
assert.equal(p3.items.length, 8, "only the 8 2x2 tiles that fit in 4x8 are placed");
for (const it of p3.items) {
    assert.ok(it.row + it.h <= 8 && Number.isFinite(it.y) && Number.isFinite(it.hpx));
}

// ClockApp updateAlarm preserves existing `on` state
const clock = read("MacShell/ClockApp.qml");
let alarmState = [
    { id: "a1", h: 7, m: 0, label: "Wake", on: false, days: [1, 2] },
    { id: "a2", h: 8, m: 30, label: "Standup", on: true, days: [] },
];
let saved = 0;
const updateAlarm = new Function("state", "save", `
    let alarms = state.alarms;
    ${clock.match(/function updateAlarm\([^)]*\)\s*\{[\s\S]*?\n    \}/)[0]}
    return function(id, h, m, label, days) {
        updateAlarm(id, h, m, label, days);
        state.alarms = alarms;
    };
`);
const stateBox = { alarms: alarmState };
const runUpdate = updateAlarm(stateBox, () => { saved++; });
runUpdate("a1", 6, 45, "Early Wake", [1, 2, 3]);
assert.equal(saved, 1);
const a1 = stateBox.alarms.find((x) => x.id === "a1");
assert.equal(a1.on, false, "editing a disabled alarm keeps it disabled");
assert.equal(a1.h, 6);
assert.equal(a1.m, 45);
assert.equal(a1.label, "Early Wake");
runUpdate("a2", 9, 0, "Late Standup", [5]);
const a2 = stateBox.alarms.find((x) => x.id === "a2");
assert.equal(a2.on, true, "editing an enabled alarm keeps it enabled");

console.log("r2 batch 3 ok");
