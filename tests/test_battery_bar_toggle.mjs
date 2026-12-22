// Item 395: the battery status item in the menu bar can be switched off (Settings › Menu Bar or drag-down), on desktops too,
// where the energy mode badge kept it visible without a battery.   node tests/test_battery_bar_toggle.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = p => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const MB = new Function(`${read("MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "")}
return { hideableBarItem, batteryItemShown };`)();
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f) : read(`MacShell/${f}`)).join("\n");
const settings = Object.values(loadSources()).join("\n");

// on: laptop with a battery, desktop with only the energy badge; off: the toggle wins, nothing to show
assert.equal(MB.batteryItemShown(true, true, ""), true);
assert.equal(MB.batteryItemShown(true, false, "gauge"), true, "desktop in performance mode shows the badge");
assert.equal(MB.batteryItemShown(true, false, ""), false);
assert.equal(MB.batteryItemShown(false, true, "leaf"), false, "switched off hides it with a battery");
assert.equal(MB.batteryItemShown(false, false, "gauge"), false, "switched off hides the desktop badge");
// drag-down hide sets the same setting
assert.deepEqual(MB.hideableBarItem("battery"), { kind: "prop", prop: "showBattery" });

// the bar item uses the gate, and closes its popover when it goes away
const btn = /id: batBtn\n([\s\S]*?)\n\s*\/\/ notification system/.exec(bar)[1];
assert.match(btn, /readonly property bool on: MenuBar\.batteryItemShown\(barRef\.showBattery, barRef\.hasBattery, barRef\.energyBadge\)/);
assert.match(btn, /onOnChanged: if \(!on && ui\.pop === "bat"\) ui\.pop = ""/);
assert.match(btn, /visible: on\n/);
assert.match(btn, /active: on\n/, "switched off builds nothing and takes no width");

// persistence: default on, saved with the other settings, restored by reset; a saved "off" round-trips through save/apply
assert.match(bar, /property bool showBattery: true/);
const keys = new Function(`return ${/readonly property var settingKeys: (\[[\s\S]*?\])\n/.exec(bar)[1]};`)();
assert.ok(keys.includes("showBattery"), "showBattery is persisted");
assert.match(/function resetSettings\(\) \{([\s\S]*?)\n    \}/.exec(bar)[1], /showBattery = true;/);
const save = root => JSON.stringify(Object.fromEntries(keys.map(k => [k, root[k]])));
const apply = (root, o) => { for (const k of keys) if (o[k] !== undefined) root[k] = o[k]; };
const restored = { showBattery: true };
apply(restored, JSON.parse(save({ showBattery: false })));
assert.equal(restored.showBattery, false);
const legacy = { showBattery: true };
apply(legacy, { showBatteryPercent: false });
assert.equal(legacy.showBattery, true, "a settings file from before this update keeps the item on");

// Settings › Menu Bar switch reads and writes the setting
assert.match(settings, /title: I18n\.tr\("Show battery in menu bar"\)[\s\S]{0,200}checked: root\.bar \? root\.bar\.showBattery : true\n\s*onToggled: v => \{ if \(root\.bar\) root\.bar\.showBattery = v; \}/);

console.log("test_battery_bar_toggle: ok");
