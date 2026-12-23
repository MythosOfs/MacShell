// M27-P3: Tinted widgets, minimized-window tiles in the Dock, Control Center "Suggested" controls.
// Black-box: the decision functions are lifted out of the QML / DockLogic and fed inputs; the wiring is checked in the sources.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
function lift(src, file, name, indent = "    ") {
    const m = src.match(new RegExp(`function ${name}\\(([^)]*)\\) \\{([^\\n]*)\\}\\n`))            // one-liner
        || src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n${indent}\\}`));
    assert.ok(m, `${file}.${name}() must exist`);
    return new Function(...m[1].split(",").map((s) => s.trim()).filter(Boolean), m[2]);
}

// ── P3-1 Tinted widgets ──
const widgets = read("MacShell/MacWidgets.qml");
const loadStyle = lift(widgets, "MacWidgets", "loadStyle");
const isGlassStyle = lift(widgets, "MacWidgets", "isGlassStyle");
for (const t of ["weather", "calendar", "clock", "player", "sysmon", "notes", "stocks"])
    assert.equal(loadStyle(t, "tinted"), "tinted", `${t}: a saved "tinted" survives a reload`);
assert.equal(loadStyle("image", "tinted"), "normal", "image widgets have no glass");
assert.equal(loadStyle("gif", "tinted"), "normal", "gif widgets have no glass");
assert.equal(loadStyle("clock", "dark"), "dark");
assert.equal(loadStyle("weather", "dark"), "liquid", "styles a type does not offer fall back to Liquid Glass");
assert.equal(loadStyle("weather", undefined), "liquid");
assert.equal(loadStyle("weather", "normal"), "normal");
assert.equal(isGlassStyle("tinted"), true, "tinted widgets need the wallpaper behind the glass");
assert.equal(isGlassStyle("liquid"), true);
assert.equal(isGlassStyle("normal"), false);
assert.match(widgets, /tinted: "Tinted"/, "placed-widget list names the style");
assert.match(widgets, /tintAccent: hub && hub\.bar \? hub\.bar\.accent/, "the tint follows the accent colour");

const visual = read("MacShell/WidgetVisual.qml");
assert.match(visual, /Qt\.rgba\(host\.tintAccent\.r, host\.tintAccent\.g, host\.tintAccent\.b, host\.reduceTransparency \? 0\.9 : 0\.55\)/, "accent wash ~0.55, near solid with Reduce Transparency");
assert.match(visual, /baseStyle: tinted \? host\.effectiveStyle\(wtype, "liquid", host\.reduceTransparency\)/, "tinted glass follows Reduce Transparency");
assert.equal((visual.match(/tintColor: v\.tintColor/g) || []).length, 6, "every glass widget gets the wash");
assert.equal((visual.match(/darkGlass: v\.darkText/g) || []).length, 6, "white text on tinted glass");
for (const f of ["WeatherWidget", "CalendarWidget", "ClockWidget", "PlayerWidget", "CardWidget", "SystemMonitorWidget"])
    assert.match(read(`MacShell/${f}.qml`), /property color tintColor: "transparent"[\s\S]*color: w\.tintColor/, `${f} draws the tint layer`);

const settings = Object.values(loadSources()).join("\n");
const typeRows = settings.match(/\{ type: "[a-z]+",[^\n]*styles: \[[^\n]*\] \}/g) || [];
assert.equal(typeRows.length, 13, "widget type table");
for (const row of typeRows) {
    const glass = row.includes('["liquid"');
    assert.equal(row.includes('["tinted", I18n.tr("Tinted")]'), glass, `Tinted offered exactly for glass types: ${row.slice(0, 40)}`);
}
assert.match(settings, /wgPane\.wdg\.setStyle\(placedRow\.wid, placedRow\.styles\[i\]\[0\]\)/, "placed widgets can switch style");

// ── P3-2 Dock: minimized windows as tiles ──
const dlSrc = read("MacShell/DockLogic.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { windowCellWanted } = new Function(`${dlSrc}\nreturn { windowCellWanted };`)();
const base = { showThumbs: true, windowCapture: true, pinned: false, minimized: false, minimizeToAppIcon: true };
assert.equal(windowCellWanted(base), true, "previews on: every window gets a cell");
assert.equal(windowCellWanted({ ...base, showThumbs: false }), false, "previews off: no cells");
assert.equal(windowCellWanted({ ...base, windowCapture: false, pinned: true }), false, "capture off: pinned apps repeat no icon");
assert.equal(windowCellWanted({ ...base, windowCapture: false, pinned: false }), true);
assert.equal(windowCellWanted({ ...base, showThumbs: false, minimized: true }), false, "into app icon: a minimized window gets no own tile");
assert.equal(windowCellWanted({ ...base, showThumbs: false, minimized: true, minimizeToAppIcon: false }), true, "option off: a minimized window keeps its tile");
assert.equal(windowCellWanted({ ...base, windowCapture: false, pinned: true, minimized: true, minimizeToAppIcon: false }), true);

const dock = qmlSource("MacDock.qml");
assert.match(dock, /property bool minimizeToAppIcon: true/, "default keeps today's behaviour");
assert.equal((dock.match(/minimizeToAppIcon/g) || []).length >= 8, true);
assert.match(dock, /"minimizeSpeed", "minimizeToAppIcon"/, "setting is loaded");
assert.match(dock, /"minimizeToAppIcon"/, "setting is persisted via settingKeys");
assert.match(dock, /if \(!minimizeToAppIcon && addr\) return p\.winRect\(addr\) \|\| p\.slotRect\(\)/, "genie aims at the window's tile");
assert.match(read("MacShell/ShellMain.qml"), /dockTargetRect\(m, appId, norm\)[\s\S]*dockTargetRect\(m, appId, norm\)/, "minimize and restore pass the window");
assert.match(settings, /Minimize windows into application icon"[\s\S]{0,400}root\.minimizeToAppIcon = v/, "settings toggle");

// ── P3-3 Control Center "Suggested" ──
const bar = [qmlSource("MacBar.qml"), read("MacShell/ControlCenterPanel.qml")].join("\n");
const ccSuggest = lift(bar, "MacBar", "ccSuggest");
const cat = ["wifi", "bluetooth", "airplane", "focus", "nightshift", "keepawake", "gaming", "record", "mirroring", "airdrop"].map((id) => ({ id }));
assert.deepEqual(ccSuggest(cat, [], {}, {}, 4), ["wifi", "bluetooth", "airplane", "focus"], "no history: catalog order");
assert.deepEqual(ccSuggest(cat, ["wifi", "bluetooth"], {}, {}, 4), ["airplane", "focus", "nightshift", "keepawake"], "placed controls are skipped");
assert.deepEqual(ccSuggest(cat, ["wifi"], { airdrop: 5, gaming: 2, wifi: 99 }, {}, 4), ["airdrop", "gaming", "bluetooth", "airplane"], "most used first, placed never");
assert.deepEqual(ccSuggest(cat, [], { airdrop: 2 }, { mirroring: 3 }, 2), ["mirroring", "airdrop"], "active features are boosted");
assert.deepEqual(ccSuggest(cat, cat.map((c) => c.id), {}, {}, 4), [], "everything placed: no suggestions");
assert.deepEqual(ccSuggest(cat, [], { record: "3" }, {}, 1), ["record"], "saved counts may come back as strings");
assert.match(bar, /"ccMigRec", "ccUsage"/, "usage is persisted");
assert.match(bar, /readonly property var ccSuggested: ccSuggest\(ccCatalog, ccControls, ccUsage, ccBoost, 4\)/);
assert.match(bar, /barCtx\.ccControls\.indexOf\(d\.id\) < 0 && barCtx\.ccSuggested\.indexOf\(d\.id\) < 0/, "Add Controls does not repeat the suggestions");
assert.match(bar, /onClicked: barCtx\.ccAdd\(modelData\)/, "one click adds a suggestion");
assert.match(bar, /function onClicked\(\) \{ if \(!uiCtx\.ccEdit\) barCtx\.ccNoteUse\(ct\.modelData\.id\); \}/, "using a placed control counts");
assert.match(bar, /SettingsSig\.value\(root\[k\]\)/, "ccUsage changes propagate through settingsSig");
console.log("test_m27_p3: ok");
