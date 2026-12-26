// Verifies all ExtraWidgets types are registered in MacWidgets and Settings, and interactive ones capture clicks.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = (rel) => readFileSync(new URL(rel, import.meta.url), "utf8");
const extraQml = read("../MacShell/ExtraWidgets.qml");
const widgetsQml = read("../MacShell/MacWidgets.qml");
const settingsQml = Object.values(loadSources()).join("\n");

const compMatch = extraQml.match(/function comp\(type\)\s*\{\s*var comps = \{([^}]+)\};\s*return Object\.prototype\.hasOwnProperty\.call\(comps, type\) \? comps\[type\] : null;/);
assert.ok(compMatch, "ExtraWidgets.comp(type) mapping must exist");
const extraTypes = [...compMatch[1].matchAll(/(\w+)\s*:/g)].map((m) => m[1]);
assert.deepEqual(
    extraTypes.slice().sort(),
    ["alarms", "batteries", "notes", "photos", "reminders", "stocks"],
);

const typeNamesMatch = widgetsQml.match(/readonly property var typeNames:\s*\(\{([\s\S]*?)\}\)/);
assert.ok(typeNamesMatch, "MacWidgets.typeNames must exist");
const typeNames = new Set([...typeNamesMatch[1].matchAll(/(\w+)\s*:/g)].map((m) => m[1]));

// the Add a Widget list reads its rows from the widgets pane's widgetTypes table
assert.ok(settingsQml.indexOf('I18n.tr("Add a Widget")') > 0, "Add a Widget section must exist in SettingsWindow.qml");
assert.match(settingsQml, /I18n\.tr\("Add a Widget"\)[\s\S]*?model: wgPane\.widgetTypes/, "Add a Widget lists wgPane.widgetTypes");
const addBlockStart = settingsQml.indexOf("readonly property var widgetTypes: [");
assert.ok(addBlockStart > 0, "wgPane.widgetTypes must exist in SettingsWindow.qml");
const addBlock = settingsQml.slice(addBlockStart, settingsQml.indexOf("function stylesOf(", addBlockStart));
const dockTypes = new Set([...addBlock.matchAll(/type:\s*"(\w+)"/g)].map((m) => m[1]));

for (const t of extraTypes) {
    assert.ok(typeNames.has(t), `MacWidgets.typeNames is missing extra widget "${t}"`);
    assert.ok(dockTypes.has(t), `MacDock Settings Add-a-Widget list is missing "${t}"`);
}

const interMatch = widgetsQml.match(/function isInteractive\(type\)\s*\{([\s\S]*?)\}/);
assert.ok(interMatch, "MacWidgets.isInteractive(type) must exist");
const isInteractive = new Function("type", interMatch[1]);
for (const t of ["player", "reminders", "gif", "notes", "photos", "alarms"]) {
    assert.equal(isInteractive(t), true, `"${t}" must be interactive`);
}
assert.equal(isInteractive("weather"), false);
assert.equal(isInteractive("stocks"), false);

console.log("ok");
