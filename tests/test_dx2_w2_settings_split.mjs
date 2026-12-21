// Settings split: SettingsWindow.qml is a slim shell, the shared controls live in SettingsControls.qml and every pane page
// lives in a SettingsPane<Domain>.qml file that the content Loader loads by a literal URL (so a page compiles only when shown).
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";

const dir = new URL("../MacShell/", import.meta.url);
const read = f => readFileSync(new URL(f, dir), "utf8");
const win = read("SettingsWindow.qml");
const controls = read("SettingsControls.qml");

// 1. slim shell without inline pane components or control definitions
const lines = win.split("\n").length - (win.endsWith("\n") ? 1 : 0);
assert.ok(lines <= 1800, `SettingsWindow.qml has ${lines} lines (max 1800)`);
assert.doesNotMatch(win, /Component\s*\{\s*id:\s*pane\w*/, "inline pane Component left in SettingsWindow.qml");
assert.doesNotMatch(win, /^\s*component S\w+:/m, "control definition left in SettingsWindow.qml");
assert.doesNotMatch(win, /sourceComponent:\s*\(\{/, "old pane map left in SettingsWindow.qml");

// 2. shared controls, used qualified everywhere
const CONTROLS = ["SCard", "SRow", "SLabel", "SSwitch", "SSlider", "SSegmented", "SButton", "SField", "SThemeTile", "SGlyph"];
for (const c of CONTROLS) assert.match(controls, new RegExp(`^    component ${c}: \\w+ \\{$`, "m"), `SettingsControls.qml lacks ${c}`);
assert.doesNotMatch(controls, /\bprefsWindow\b|\bwindowFrame\b/, "controls reach the window only through t");
const pageFiles = readdirSync(dir).filter(f => /^SettingsPane\w+\.qml$/.test(f));
for (const f of ["SettingsWindow.qml", ...pageFiles]) {
    const bare = new RegExp(`(?<![\\w.])(${CONTROLS.join("|")})\\s*\\{`).exec(read(f));
    assert.equal(bare, null, `${f} uses ${bare && bare[1]} without SettingsControls.`);
}

// 3. every pane of MacDock.settingsPanes reaches its page through a literal setSource
const dock = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
const ids = new Function(`return ${/readonly property var settingsPanes: (\[[\s\S]*?\n    \])/.exec(dock)[1]};`)().map(p => p.id);
assert.equal(ids.length, 31);
const sw = /function show\(\) \{\n\s*switch \(pane\) \{([\s\S]*?)\n\s*\}\n\s*\}/.exec(win);
assert.ok(sw, "pane switch missing");
const calls = [...win.matchAll(/\bsetSource\(([^\n]*)\);/g)].map(m => m[1]);
const literal = /^Qt\.resolvedUrl\("(SettingsPane\w+\.qml)"\), \{ ctx: prefsWindow, paneId: paneLoader\.pane \}$/;
for (const c of calls) assert.match(c, literal, `setSource not in the literal form: ${c}`);
assert.equal(calls.length, (sw[1].match(/setSource\(/g) || []).length, "setSource only inside the pane switch");
const fileOf = {};
let pending = [];
for (const m of sw[1].matchAll(/case "(\w+)":|resolvedUrl\("(\w+\.qml)"\)/g)) {
    if (m[1]) pending.push(m[1]);
    else { for (const p of pending) fileOf[p] = m[2]; pending = []; }
}
assert.deepEqual(Object.keys(fileOf).sort(), [...ids].sort(), "switch covers exactly the settings panes");

// 4. the 33 page components, each in its domain file, picked by paneId
const PAGES = {
    "SettingsPaneGeneral.qml": { general: "paneGeneral" },
    "SettingsPaneMenuBar.qml": { menubar: "paneMenuBar" },
    "SettingsPaneDock.qml": { dock: "paneDesktopDock", "": ["paneDock", "paneBehavior"] },
    "SettingsPaneWallpaper.qml": { wallpaper: "paneWallpaper" },
    "SettingsPaneDisplays.qml": { displays: "paneDisplays" },
    "SettingsPaneWidgets.qml": { widgets: "paneWidgets" },
    "SettingsPaneFocusNotif.qml": { focus: "paneFocus", notifications: "paneNotif", controlcenter: "paneCC" },
    "SettingsPaneAppearance.qml": { appearance: "paneAppearance" },
    "SettingsPaneConnectivity.qml": { wifi: "paneWifi", bluetooth: "paneBt", network: "paneNetwork", battery: "paneBattery" },
    "SettingsPaneSystem.qml": { apps: "paneApps", storage: "paneStorage", privacy: "panePrivacy", accessibility: "paneAccessibility",
        loginitems: "paneLoginItems", datetime: "paneDateTime", printers: "panePrinters", sharing: "paneSharing", sysupdate: "paneSysUpdate", about: "paneAbout" },
    "SettingsPaneClockLock.qml": { lockscreen: "paneLock", sound: "paneSound", transcribe: "paneTranscribe" },
    "SettingsPaneInput.qml": { users: "paneUsers", keyboard: "paneKeyboard", mouse: "paneMouse", trackpad: "paneTrackpad" },
};
assert.deepEqual(pageFiles.sort(), Object.keys(PAGES).sort(), "exactly the 12 page files");
let pageCount = 0;
for (const [file, panes] of Object.entries(PAGES)) {
    assert.ok(existsSync(new URL(file, dir)), `${file} missing`);
    const qml = read(file);
    assert.match(qml, /^\w+ \{\n    property var ctx\b[^\n]*\n    property string paneId\b/m, `${file}: root lacks ctx / paneId`);
    const own = Object.entries(panes).filter(([p]) => p !== "");
    for (const [p] of own) assert.equal(fileOf[p], file, `pane ${p} must load ${file}`);
    pageCount += own.length + (panes[""] || []).length;
    const map = /^    sourceComponent: \(\{ ([^\n]*) \}\)\[paneId\]$/m.exec(qml);
    if (own.length === 1 && !panes[""]) {
        assert.equal(map, null, `${file} is a one-page file`);
        assert.doesNotMatch(qml, /^    Component \{/m, `${file} is a one-page file`);
        continue;
    }
    assert.ok(map, `${file}: no paneId map`);
    assert.deepEqual(Object.fromEntries(map[1].split(", ").map(kv => kv.split(": "))), Object.fromEntries(own), `${file}: paneId map`);
    const comps = [...qml.matchAll(/^    Component \{\n        id: (pane\w+)$/gm)].map(m => m[1]).sort();
    assert.deepEqual(comps, [...own.map(([, c]) => c), ...(panes[""] || [])].sort(), `${file}: page components`);
}
assert.equal(pageCount, 33, "33 page components");

// 5. Dock: a disabled slider is dimmed once (SSlider's own 0.55), not again by its row
assert.match(controls, /component SSlider: GlassSlider \{[\s\S]*?\n        opacity: enabled \? 1 : 0\.55\n/, "SSlider dims itself when disabled");
const dockPage = read("SettingsPaneDock.qml");
for (const title of ["Magnification amount", "Strength"]) {
    const rows = dockPage.split("SettingsControls.SRow {\n").filter(r => r.includes(`title: I18n.tr("${title}")`));
    assert.equal(rows.length, 1, `${title} row not found`);
    const [head, slider] = rows[0].split("SettingsControls.SSlider {\n");
    assert.ok(slider, `${title} row has no slider`);
    assert.doesNotMatch(head, /^\s*opacity:/m, `${title} row dims its slider a second time`);
    assert.match(slider, /^\s*enabled: root\.\w+$/m, `${title} slider follows its toggle`);
}
// the Colour swatches (no slider) keep their own dimming
assert.match(dockPage, /title: I18n\.tr\("Colour"\)\n\s*opacity: root\.iconTint \? 1 : 0\.62/);

console.log(`ok: settings split (SettingsWindow.qml ${lines} lines, ${pageFiles.length} page files, ${pageCount} pages)`);
