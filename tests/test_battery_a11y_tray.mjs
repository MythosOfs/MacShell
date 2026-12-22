// Battery popover energy list (MenuBar.energyHogs), Accessibility borders/contrast and the tray hover tooltip (Item 370 Batch B)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const src = read("MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { energyHogs } = new Function(`${src}\nreturn { energyHogs };`)();

// /proc/<pid>/stat line: utime and stime are fields 14 and 15 (1-based, counting pid and comm)
const stat = (pid, comm, ppid, utime, stime) =>
    `${pid} (${comm}) R ${ppid} ${pid} ${pid} 0 -1 4194304 100 0 0 0 ${utime} ${stime} 0 0 20 0 1 0 100 1000 100`;
const two = (a, b) => a.join("\n") + "\n---\n" + b.join("\n") + "\n";

// busiest first, per command name, only above the threshold, at most `max`
{
    const a = [stat(10, "stress", 1, 100, 0), stat(11, "stress", 1, 50, 0), stat(12, "firefox", 1, 500, 20),
               stat(13, "idle", 1, 7, 0), stat(14, "small", 1, 0, 0), stat(15, "x y) (z", 1, 0, 0)];
    const b = [stat(10, "stress", 1, 160, 0), stat(11, "stress", 1, 60, 5), stat(12, "firefox", 1, 520, 25),
               stat(13, "idle", 1, 7, 0), stat(14, "small", 1, 20, 0), stat(15, "x y) (z", 1, 40, 2)];
    assert.deepEqual(energyHogs(two(a, b), 20, 3), [
        { name: "stress", cpu: 75 }, { name: "x y) (z", cpu: 42 }, { name: "firefox", cpu: 25 }]);
    assert.deepEqual(energyHogs(two(a, b), 20, 1).map(h => h.name), ["stress"]);
    assert.deepEqual(energyHogs(two(a, b), 100, 3), []);
}
// kernel threads (kthreadd and its children), new processes, reused pids and garbage are ignored
{
    const a = [stat(2, "kthreadd", 0, 0, 0), stat(30, "kworker/0:1", 2, 0, 0), stat(40, "old", 1, 0, 0), "garbage", ""];
    const b = [stat(2, "kthreadd", 0, 90, 0), stat(30, "kworker/0:1", 2, 90, 0), stat(40, "new", 1, 90, 0),
               stat(41, "born", 1, 90, 0), "41 (broken"];
    assert.deepEqual(energyHogs(two(a, b), 20, 3), []);
}
assert.deepEqual(energyHogs("", 20, 3), []);
assert.deepEqual(energyHogs(stat(1, "a", 0, 0, 0), 20, 3), []);

// ── QML wiring (source invariants) ──
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => read(`MacShell/${f}`)).join("\n");
const batPopSrc = read("MacShell/BatteryPopover.qml");
const settings = Object.values(loadSources()).join("\n");
// both settings persist with the rest of the bar settings
const keys = bar.match(/settingKeys: \[([\s\S]*?)\]/);
assert.ok(keys && /"showBorders"/.test(keys[1]) && /"increaseContrast"/.test(keys[1]), "showBorders/increaseContrast not persisted");
// the battery icon opens the battery popover, not the Control Center
const batBtn = bar.slice(bar.indexOf("id: batBtn"), bar.indexOf("// notification system (bell)")) + read("MacShell/BarBattery.qml");
assert.ok(/ui\.openPop\("bat", /.test(batBtn), "missing: " + /ui\.openPop\("bat", /);
assert.ok(!/openPop\("cc"/.test(batBtn), "unexpected: " + /openPop\("cc"/);
assert.ok(/visible: barRef\.hasBattery/.test(batBtn), "missing: " + /visible: barRef\.hasBattery/);
// Low Power: one shared state through power-profiles-daemon (with optimistic UI overlay), no powerprofilesctl polling in the Settings pane
assert.ok(/readonly property bool lowPowerActual: PowerProfiles\.profile === PowerProfile\.PowerSaver/.test(bar), "missing: lowPowerActual");
assert.ok(/readonly property bool lowPower: lowPowerOpt >= 0 \? \(lowPowerOpt === 1\) : lowPowerActual/.test(bar), "missing: optimistic lowPower");
assert.ok(/onToggled: v => (?:root|barRef)\.setLowPower\(v\)/.test(batPopSrc), "missing onToggled lowPower");
assert.ok(!/powerprofilesctl/.test(settings), "unexpected: " + /powerprofilesctl/);
assert.ok(/root\.bar\.showBorders = v/.test(settings), "missing: " + /root\.bar\.showBorders = v/);
assert.ok(/root\.bar\.increaseContrast = v/.test(settings), "missing: " + /root\.bar\.increaseContrast = v/);
// energy sampling runs only while the popover is open
assert.ok(/running: batPop\.opening/.test(batPopSrc), "missing: " + /running: batPop\.opening/);
// tooltip: delayed 600 ms, never over an open popover, closing any popover dismisses it
assert.ok(/id: tipShowT; interval: 600;/.test(bar), "missing: " + /id: tipShowT; interval: 600;/);
assert.ok(/onPopChanged: \{\s*\n\s*if \(pop !== ""\) tipDismiss\(\);/.test(bar), "missing: " + /onPopChanged: \{\s*\n\s*if \(pop !== ""\) tipDismiss\(\);/);
assert.ok(/readonly property bool on: ui\.tipShown && ui\.tipText !== "" && ui\.pop === ""/.test(bar), "missing: " + /readonly property bool on: ui\.tipShown && ui\.tipText !== "" && ui\.pop === ""/);

console.log("test_battery_a11y_tray: ok");
