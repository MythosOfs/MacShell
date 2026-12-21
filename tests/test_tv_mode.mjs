// TV mode / 2x bar+Dock scale switch (Item 511): scale clamps, lossless save/restore roundtrip,
// double activation, missing saved state, viewport fit for Control Center / Spotlight, and wiring.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const loadLib = (rel, names) => {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${names.join(", ")} };`)();
};
const TM = loadLib("MacShell/TvMode.js", [
    "UI_SCALE_MIN", "UI_SCALE_MAX", "WIDGET_SCALE_MIN", "POPUP_SCALE_MIN", "POPUP_SCALE_MAX",
    "TV_SCALE_MIN", "TV_SCALE_MAX", "DEFAULT_DESKTOP",
    "uiScale", "barWidgetScale", "barPopupScale", "clampTvScale", "clampTvDockIconSize",
    "fitPopupScale", "fitCenteredScale", "normalizeSaved", "enter", "exit", "toggle",
]);

// ── Scale clamps (Item 511: 2.0x bar, 2.0x widgets, 1.65x popups) ──
assert.equal(TM.UI_SCALE_MAX, 2.0);
assert.equal(TM.uiScale(false, 2.0, 0.7), 2.0);
assert.equal(TM.uiScale(false, 9.0, 1), 2.0, "uiScale upper clamp is 2.0");
assert.equal(TM.uiScale(true, 2.0, 0.8), 1.6, "auto scaling multiplies the manual factor");
assert.equal(TM.uiScale(false, 0.1, 1), 0.5, "uiScale lower clamp stays 0.5");
assert.equal(TM.barWidgetScale(28, 2.0), 2.0);
assert.equal(TM.barWidgetScale(48, 2.0), 2.0, "barWidgetScale upper clamp is 2.0");
assert.equal(TM.barWidgetScale(28, 0.1), 0.45, "barWidgetScale lower clamp stays 0.45");
assert.equal(TM.barPopupScale(28, 2.0), 1.65, "barPopupScale upper clamp is 1.65");
assert.equal(TM.barPopupScale(28, 1.0), 1.0);
assert.equal(TM.barPopupScale(18, 0.5), 0.5, "barPopupScale lower clamp stays 0.5");

const barSrc = qmlSource("MacBar.qml");
assert.match(barSrc, /readonly property real uiScale: Math\.max\(0\.5, Math\.min\(2\.0, /, "MacBar uiScale cap must be 2.0");
assert.match(barSrc, /readonly property real barWidgetScale: Math\.max\(0\.45, Math\.min\(2\.0, /, "MacBar barWidgetScale cap must be 2.0");
assert.match(barSrc, /readonly property real barPopupScale: Math\.max\(0\.5, Math\.min\(1\.65, /, "MacBar barPopupScale cap must be 1.65");
const settingsSrc = Object.values(loadSources()).join("\n");
assert.match(settingsSrc, /from: 0\.5; to: 2\.0; stepSize: 0\.05/, "menu bar UI scale slider must reach 2.0x");
assert.match(settingsSrc, /from: 1\.25; to: 2\.0; stepSize: 0\.05/, "TV scale slider must cover 1.25x..2.0x");

// ── TV scale / Dock icon clamps ──
assert.equal(TM.clampTvScale(2.0), 2.0);
assert.equal(TM.clampTvScale(5), 2.0);
assert.equal(TM.clampTvScale(0.5), 1.25);
assert.equal(TM.clampTvScale("1.5"), 1.5);
assert.equal(TM.clampTvScale(NaN), 2.0);
assert.equal(TM.clampTvDockIconSize(80), 80);
assert.equal(TM.clampTvDockIconSize(1000), 256);
assert.equal(TM.clampTvDockIconSize(1), 24);
assert.equal(TM.clampTvDockIconSize(NaN), 80);

// ── Lossless save / restore roundtrip ──
const desktop = { barHeight: 34, uiScaleAuto: true, uiScaleManual: 1.15, dockIconSize: 52 };
const on = TM.enter(null, desktop, 2.0, 80);
assert.equal(on.tvMode, true);
assert.deepEqual(on.tvModeSavedDesktop, desktop, "entering snapshots all desktop values");
assert.equal(on.uiScaleAuto, false, "TV mode uses an explicit scale instead of auto shrink");
assert.equal(on.uiScaleManual, 2.0);
assert.equal(on.dockIconSize, 80);
const off = TM.exit(on.tvModeSavedDesktop);
assert.equal(off.tvMode, false);
assert.equal(off.tvModeSavedDesktop, null);
assert.equal(off.barHeight, desktop.barHeight);
assert.equal(off.uiScaleAuto, desktop.uiScaleAuto);
assert.equal(off.uiScaleManual, desktop.uiScaleManual);
assert.equal(off.dockIconSize, desktop.dockIconSize);

// Custom TV values clamp before they reach the bar/Dock
const custom = TM.enter(null, desktop, 3.0, 300);
assert.equal(custom.uiScaleManual, 2.0);
assert.equal(custom.dockIconSize, 256);

// ── Double activation must not overwrite the saved desktop state ──
const again = TM.enter(on.tvModeSavedDesktop, { barHeight: 28, uiScaleAuto: false, uiScaleManual: 1.5, dockIconSize: 90 }, 1.5, 60);
assert.deepEqual(again.tvModeSavedDesktop, desktop, "second activation keeps the original snapshot");
assert.equal(again.uiScaleManual, undefined, "second activation does not overwrite live TV values");
assert.equal(again.dockIconSize, undefined);

// Double toggle: on then off restores the original desktop
let state = { tvMode: false, saved: null };
const desktop2 = { barHeight: 28, uiScaleAuto: true, uiScaleManual: 1.0, dockIconSize: 48 };
const p1 = TM.toggle(state.tvMode, state.saved, desktop2, 2.0, 80);
state = { tvMode: p1.tvMode, saved: p1.tvModeSavedDesktop };
assert.equal(state.tvMode, true);
const p2 = TM.toggle(state.tvMode, state.saved, desktop2, 2.0, 80);
assert.equal(p2.tvMode, false);
assert.equal(p2.barHeight, desktop2.barHeight);
assert.equal(p2.uiScaleAuto, desktop2.uiScaleAuto);
assert.equal(p2.uiScaleManual, desktop2.uiScaleManual);
assert.equal(p2.dockIconSize, desktop2.dockIconSize);

// ── Missing / corrupt tvModeSavedDesktop falls back safely ──
for (const bad of [null, undefined, {}, { barHeight: "x" }, { barHeight: 28, uiScaleAuto: true }, [], "nope"]) {
    assert.equal(TM.normalizeSaved(bad), null, `invalid saved state rejected: ${JSON.stringify(bad)}`);
    const ex = TM.exit(bad);
    assert.equal(ex.tvMode, false);
    assert.equal(ex.tvModeSavedDesktop, null);
    assert.deepEqual({ barHeight: ex.barHeight, uiScaleAuto: ex.uiScaleAuto, uiScaleManual: ex.uiScaleManual, dockIconSize: ex.dockIconSize }, TM.DEFAULT_DESKTOP);
}

// Startup already in TV mode: normalizeSaved keeps the snapshot so turning off still restores
const startupSaved = { barHeight: 30, uiScaleAuto: false, uiScaleManual: 1.2, dockIconSize: 44 };
assert.deepEqual(TM.normalizeSaved(startupSaved), startupSaved);
const startupOff = TM.exit(TM.normalizeSaved(startupSaved));
assert.equal(startupOff.barHeight, 30);
assert.equal(startupOff.uiScaleAuto, false);
assert.equal(startupOff.uiScaleManual, 1.2);
assert.equal(startupOff.dockIconSize, 44);

// ── Viewport fit: 1920x1080 at uiScale 2.0, popup layer height = barH 56 + popRoom 900 ──
{
    const layerH = 56 + 900;
    const ccScale = TM.fitPopupScale(1.65, 300, 620, 64, 1920, layerH);
    assert.ok(ccScale <= 1.65 && ccScale >= 0.5);
    assert.ok(64 + 620 * ccScale <= layerH - 8 + 1e-6, `Control Center bottom ${64 + 620 * ccScale} stays inside the popup layer`);
    assert.ok(300 * ccScale <= 1920 - 16);
    // normal compact Control Center needs no shrink beyond the 1.65 cap
    assert.equal(TM.fitPopupScale(1.65, 300, 450, 64, 1920, layerH), 1.65);
}
{
    // Full Spotlight panel is centred at 0.4 * height
    const s = TM.fitCenteredScale(1.65, 640, 520, 1080 * 0.4, 1920, 1080);
    assert.ok(s <= 1.65);
    assert.ok(1080 * 0.4 - 520 * s / 2 >= 8 - 1e-6, "top edge stays visible");
    assert.ok(1080 * 0.4 + 520 * s / 2 <= 1080 - 8 + 1e-6, "bottom edge stays visible");
    assert.ok(640 * s <= 1920 - 16);
    // non-full Spotlight (pill + result panel) grows downward from y
    const y = 1080 * 0.4 - 26;
    const s2 = TM.fitPopupScale(1.65, 640, 520, y, 1920, 1080);
    assert.ok(y + 520 * s2 <= 1080 - 8 + 1e-6, "downward-growing Spotlight stays on screen");
}

// ── Wiring: settings, Dock coordination, tile, Spotlight, IPC, i18n, viewport clamps ──
const ccp = read("MacShell/ControlCenterPanel.qml");
const spot = read("MacShell/SpotlightPanel.qml");
const dock = qmlSource("MacDock.qml");
for (const k of ["tvMode", "tvModeScale", "tvModeDockIconSize", "tvModeSavedDesktop", "tvModeOnCmd", "tvModeOffCmd"])
    assert.ok(barSrc.includes(`property`) && new RegExp(`property\\s+\\w+\\s+${k}\\s*:`).test(barSrc), `MacBar declares ${k}`);
for (const k of ["tvMode", "tvModeScale", "tvModeDockIconSize", "tvModeSavedDesktop", "tvModeOnCmd", "tvModeOffCmd"])
    assert.ok(new RegExp(`"${k}"`).test(barSrc.slice(barSrc.indexOf("readonly property var settingKeys:"), barSrc.indexOf("// Optional bar widgets"))), `${k} persisted in settingKeys`);
assert.ok(barSrc.includes("function fitPopupScale(w, h, top, cap)"), "MacBar exposes the viewport fit helper used by the panels");
assert.ok(barSrc.includes("TvMode.enter(") && barSrc.includes("TvMode.exit("), "MacBar uses the pure TvMode logic");
assert.ok(barSrc.includes("hub && hub.dock") || barSrc.includes("function tvDock"), "MacBar reaches the Dock through the hub");
assert.ok(barSrc.includes("d.iconSize = patch.dockIconSize") || barSrc.includes(".iconSize = patch.dockIconSize"), "Dock iconSize is set/restored");
assert.ok(barSrc.includes('target: "tvmode"'), "IPC target tvmode exists");
assert.ok(barSrc.includes("function toggleTvMode()"), "toggleTvMode action exists");
assert.ok(barSrc.includes("function setTvMode(on)"), "setTvMode action exists");
{
    // Item 523: a settings reset while TV mode is on used to clear the flag directly, so the off-command never ran.
    const reset = barSrc.slice(barSrc.indexOf("function resetSettings()"), barSrc.indexOf("// inherit look from macdock first"));
    const leave = reset.indexOf("setTvMode(false)");
    assert.ok(leave >= 0 && leave < reset.indexOf('tvModeOffCmd = ""'), "reset leaves TV mode through setTvMode before it clears the hook commands");
}
assert.match(barSrc, /\{ id: "tv",\s+label: I18n\.tr\("TV Mode"\),\s+glyph: "tv"/, "Control Center catalog has the TV Mode tile");
assert.ok(barSrc.includes('aliases: ["tv", "tv mode", "tv-modus", "tvmodus", "big screen"]'), "Spotlight TV mode action has English and German aliases");
assert.ok(ccp.includes('case "tv": return cTv;') && ccp.includes("id: cTv"), "Control Center renders the TV Mode tile");
assert.match(ccp, /title: I18n\.tr\("TV Mode"\)/, "tile title is translated");
assert.ok(ccp.includes('+ "\\u00d7 " + I18n.tr("Scale")') || ccp.includes("× "), "tile shows the 2× Scale subtitle");
assert.ok(ccp.includes('barCtx.tvMode ? (Math.round(barCtx.tvModeScale * 10) / 10) + "\\u00d7 " + I18n.tr("Scale") : I18n.tr("Off")') ||
          ccp.includes("I18n.tr(\"Off\")"), "tile subtitle shows Off/Aus when inactive");
assert.ok(ccp.includes("readonly property real popScale: barCtx.fitPopupScale(width, height, y, barCtx.barPopupScale)"), "Control Center clamps its scale to the viewport");
assert.ok(ccp.includes("scale: cc.popScale *"), "Control Center panel uses the clamped scale");
assert.ok(ccp.includes("readonly property real capS: cc.popScale"), "Control Center glass capture follows the clamped scale");
assert.ok(spot.includes("TvMode.fitCenteredScale") && spot.includes("TvMode.fitPopupScale"), "Spotlight clamps full and dropdown layouts to the viewport");
assert.ok(spot.includes("readonly property real spCapS: spot.uiS"), "Spotlight glass capture follows the clamped scale");
assert.ok(dock.includes("property int iconSize: 52"), "Dock keeps its persisted iconSize that TV mode saves/restores");
assert.ok(read("MacShell/Glyph.qml").includes('k === "tv"'), "Glyph has a tv icon");
assert.ok(read("MacShell/MenuBar.js").includes('{ id: "tv", def: "never" }'), "TV Mode is available as a pinned menu bar control");
assert.ok(read("shared/I18n.js").includes("de: De.strings"), "German dictionary is wired in I18n");
assert.ok(read("shared/lang/de.js").includes('"TV Mode": "TV-Modus"'), "German translates TV Mode");
assert.ok(read("shared/lang/de.js").includes('"Off": "Aus"'), "German translates Off");

console.log("test_tv_mode: ok");
