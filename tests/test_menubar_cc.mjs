// Unit tests for Roadmap #2 (Menu Bar, Control Center, Focus Modes) & perf gates.   node tests/test_menubar_cc.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    const fn = new Function(`${src}\nreturn { ${exportsList.join(", ")} };`);
    return fn();
}

const MB = loadPragmaLib("MacShell/MenuBar.js", ["aimStep",
    "DEFAULT_RIGHT_ORDER", "normalizeRightOrder", "reorderRightItems", "hideableBarItem",
    "shouldAutoHideBar", "parseWifiStatus", "cleanMnemonic", "formatShortcut", "flattenMenuItems", "nextMenuRow", "adjacentMenuTitle", "overflowSlots",
    "fmtShortClock", "buildLiveActivities", "computeScreenCoverage"
]);

const FM = loadPragmaLib("MacShell/FocusModes.js", [
    "DEFAULT_PROFILES", "defaultProfiles", "normalizeProfiles", "findProfile",
    "parseHHMM", "isScheduleActive", "hasAnySchedule", "scheduledProfileId",
    "shouldAllowNotification", "parseAllowAppsText", "formatAllowApps", "updateProfile"
]);

// ── MenuBar.js: right-side order & hide ──
const norm = MB.normalizeRightOrder(["clock", "unknown", "wifi", "clock"]);
assert.ok(norm.indexOf("clock") < norm.indexOf("wifi"), "saved relative order is kept");
assert.equal(norm.length, MB.DEFAULT_RIGHT_ORDER.length);
assert.ok(!norm.includes("unknown"));

const moved = MB.reorderRightItems(MB.DEFAULT_RIGHT_ORDER, "wifi", "bluetooth");
assert.ok(moved.indexOf("wifi") < moved.indexOf("bluetooth"));
assert.equal(moved.length, MB.DEFAULT_RIGHT_ORDER.length);

assert.deepEqual(MB.hideableBarItem("wifi"), { kind: "barWidget", id: "wifi" });
assert.deepEqual(MB.hideableBarItem("tray"), { kind: "prop", prop: "showTray" });
assert.deepEqual(MB.hideableBarItem("liveActivity"), { kind: "prop", prop: "liveActivities" });
assert.deepEqual(MB.hideableBarItem("battery"), { kind: "prop", prop: "showBattery" });
assert.equal(MB.hideableBarItem("bogus"), null);

// ── Auto-hide logic ──
assert.equal(MB.shouldAutoHideBar("never", true), false);
assert.equal(MB.shouldAutoHideBar("fullscreen", false), false);
assert.equal(MB.shouldAutoHideBar("fullscreen", true), true);
assert.equal(MB.shouldAutoHideBar("always", false), true);

// Captured from wifiProc's three nmcli 1.58.1 commands (LC_ALL=C) on a private
// D-Bus with controlled devices and access points. NETWORKS is the shell's separator.
function wifiFixture(name) {
    return readFileSync(new URL(`./fixtures/nmcli/${name}.txt`, import.meta.url), "utf8");
}

const noNetwork = { wifiOn: false, ethernetUp: false, wifiSsid: "", wifiSignal: 0, wifiIp: "" };
assert.deepEqual(MB.parseWifiStatus(wifiFixture("on")), {
    wifiOn: true, ethernetUp: true, wifiSsid: "Café:West\\Lab 📶", wifiSignal: 67, wifiIp: "198.51.100.7"
}, "first active SSID and first WLAN address across multiple adapters");
assert.deepEqual(MB.parseWifiStatus(wifiFixture("off")), { ...noNetwork, ethernetUp: true });
assert.deepEqual(MB.parseWifiStatus(wifiFixture("idle")), { ...noNetwork, wifiOn: true });
assert.deepEqual(MB.parseWifiStatus("NETWORKS\n"), noNetwork, "nmcli unavailable");
assert.deepEqual(MB.parseWifiStatus(wifiFixture("empty")), noNetwork, "empty stdout");

// ── DBusMenu helpers & searchable Help menu ──
assert.equal(MB.cleanMnemonic("_File"), "File");
assert.equal(MB.cleanMnemonic("Save __As_"), "Save _As");
assert.equal(MB.formatShortcut([["Control", "Shift", "p"]]), "Ctrl+Shift+P");

const menus = [
    {
        label: "_File",
        items: [
            { kind: "item", label: "New Window", shortcut: "Ctrl+N", run: () => {} },
            { kind: "sep" },
            { kind: "item", label: "Disabled Action", disabled: true, run: () => {} },
            {
                kind: "item",
                label: "Export",
                children: [
                    { kind: "item", label: "Export as PDF", shortcut: [["Control", "e"]], run: () => {} }
                ]
            }
        ]
    },
    {
        label: "View",
        items: [
            { kind: "item", label: "Full Screen", shortcut: "F11", run: () => {} }
        ]
    }
];
const pdfHits = MB.flattenMenuItems(menus, "pdf");
assert.equal(pdfHits.length, 1);
assert.equal(pdfHits[0].label, "Export as PDF");
assert.equal(pdfHits[0].path, "File \u203a Export");
assert.equal(pdfHits[0].shortcut, "Ctrl+E");
assert.equal(MB.flattenMenuItems(menus, "disabled").length, 0);

// keyboard walk through an open menu (macOS: arrows skip separators and greyed-out rows, wrap at the ends)
const rows = [{ label: "New" }, { kind: "sep" }, { label: "Gone", disabled: true }, { label: "Open" }, { label: "Close" }];
assert.equal(MB.nextMenuRow(rows, -1, 1), 0, "Down with nothing highlighted picks the first row");
assert.equal(MB.nextMenuRow(rows, -1, -1), 4, "Up with nothing highlighted picks the last row");
assert.equal(MB.nextMenuRow(rows, 0, 1), 3, "Down skips the separator and the disabled row");
assert.equal(MB.nextMenuRow(rows, 3, -1), 0, "Up skips them too");
assert.equal(MB.nextMenuRow(rows, 4, 1), 0, "Down wraps from the last row to the first");
assert.equal(MB.nextMenuRow([{ kind: "sep" }, { label: "x", disabled: true }], -1, 1), -1, "nothing pickable stays unhighlighted");
assert.equal(MB.nextMenuRow([], -1, 1), -1);
const titles = ["apple", "hub", "app", "file", "edit"];
assert.equal(MB.adjacentMenuTitle(titles, "apple", 1), "app", "Right skips the audio hub");
assert.equal(MB.adjacentMenuTitle(titles, "app", -1), "apple");
assert.equal(MB.adjacentMenuTitle(titles, "edit", 1), "apple", "Right wraps from the last menu");
assert.equal(MB.adjacentMenuTitle(titles, "apple", -1), "edit", "Left wraps from the first menu");
assert.equal(MB.adjacentMenuTitle(titles, "cc", 1), "", "a popover that is no menu title has no neighbour");

// menu bar overflow: what does not fit moves into the overflow menu, from the app-menu side; clock and Control Center stay
const ord = ["tray", "bluetooth", "volume", "battery", "wifi", "controlCenter", "clock"];
const wid = { tray: 60, bluetooth: 26, volume: 26, battery: 40, wifi: 26, controlCenter: 26, clock: 120 };
assert.deepEqual(MB.overflowSlots(ord, wid, 324, 22), [], "everything fits: nothing overflows, no chevron");
assert.deepEqual(MB.overflowSlots(ord, wid, 323, 22), ["tray"], "1 px short: the leftmost item goes, the chevron fits in its place");
assert.deepEqual(MB.overflowSlots(ord, wid, 250, 22), ["tray", "bluetooth", "volume"], "items leave from the left until the rest fits");
assert.deepEqual(MB.overflowSlots(ord, { ...wid, tray: 0 }, 250, 22), ["bluetooth", "volume"], "hidden (width 0) items are skipped");
assert.deepEqual(MB.overflowSlots(ord, wid, 10, 22), ["tray", "bluetooth", "volume", "battery", "wifi"], "clock and Control Center are pinned");

// ── Live Activities ──
const acts = MB.buildLiveActivities({
    recording: true,
    recSecs: 75,
    ringing: null,
    timerState: "running",
    timerLeftMs: 125000,
    stopwatchRunning: true,
    stopwatchMs: 42000,
    clockWinVisible: false,
    discordInCall: true,
    discordMuted: true,
    discordDeaf: false
});
assert.deepEqual(acts.map(a => a.id), ["recording", "timer", "stopwatch", "discord"]);
assert.equal(acts[0].text, "1:15");
assert.equal(acts[1].text, "2:05");
assert.equal(acts[2].text, "0:42");
assert.equal(acts[3].text, "Muted");
assert.equal(MB.buildLiveActivities({}).length, 0);
// the pill reads the field names that MacBar's discordState really has
const pillSrc = readFileSync(new URL("../MacShell/BarLiveActivities.qml", import.meta.url), "utf8");
const discordOpts = pillSrc.match(/discordInCall:[\s\S]*?(?=\n\s*\}\) : \[\])/)[0];
const discordPill = (st) => MB.buildLiveActivities(new Function("barRef", `return { ${discordOpts} };`)({ discordState: st }))[0];
const callState = { running: true, inCall: true, muted: false, deafened: false };
assert.deepEqual([discordPill(callState).text, discordPill(callState).pulse], ["Call", true]);
assert.deepEqual([discordPill({ ...callState, deafened: true }).text, discordPill({ ...callState, deafened: true }).pulse], ["Deaf", false]);

// ── In-process screen coverage (replaces hyprctl shell polling) ──
const cov = MB.computeScreenCoverage(
    [
        { id: 0, name: "DP-1", width: 1920, height: 1080, scale: 1, activeWorkspace: { id: 1 } },
        { id: 1, name: "HDMI-1", width: 1920, height: 1080, scale: 1, activeWorkspace: { id: 2 } }
    ],
    [
        { mapped: true, hidden: false, monitor: 0, workspace: { id: 1 }, fullscreen: 2, floating: false, size: [1920, 1080] },
        { mapped: true, hidden: false, monitor: 1, workspace: { id: 2 }, fullscreen: 0, floating: true, size: [1920, 1080] }
    ]
);
assert.equal(cov.fullscreen["DP-1"], true);
assert.equal(cov.covered["DP-1"], true);
assert.equal(cov.fullscreen["HDMI-1"], false);
assert.equal(cov.covered["HDMI-1"], false);
// an open special workspace lies above the active one: its fullscreen window covers that monitor, a tiled one does not
// (Hyprland 0.57 sends no id for special workspaces, older versions a negative one)
const special = (fullscreen, specialWorkspace, workspace = { name: "special:e2e" }) => MB.computeScreenCoverage(
    [{ id: 0, name: "DP-1", width: 1920, height: 1080, scale: 1, activeWorkspace: { id: 1 }, specialWorkspace }],
    [{ mapped: true, hidden: false, monitor: 0, workspace, fullscreen, floating: false, size: [1920, 1080] }]
);
assert.deepEqual(special(2, { id: -98, name: "special:e2e" }, { id: -98, name: "special:e2e" }), { covered: { "DP-1": true }, fullscreen: { "DP-1": true } });
assert.deepEqual(special(2, { name: "special:e2e" }), { covered: { "DP-1": true }, fullscreen: { "DP-1": true } });
assert.deepEqual(special(0, { name: "special:e2e" }), { covered: { "DP-1": false }, fullscreen: { "DP-1": false } });
assert.deepEqual(special(2, { name: "special:other" }), { covered: { "DP-1": false }, fullscreen: { "DP-1": false } });
assert.deepEqual(special(2, { name: "" }), { covered: { "DP-1": false }, fullscreen: { "DP-1": false } });

// ── FocusModes.js: schedules, allowlists, profiles ──
assert.equal(FM.parseHHMM("09:30"), 570);
assert.equal(FM.parseHHMM("25:00"), -1);
assert.equal(FM.hasAnySchedule(FM.defaultProfiles()), false);

// Daytime schedule (Mon 09:00-17:00)
const workSched = { enabled: true, start: "09:00", end: "17:00", days: [1, 2, 3, 4, 5] };
assert.equal(FM.isScheduleActive(workSched, new Date(2026, 10, 23, 10, 0)), true);   // Monday 10:00
assert.equal(FM.isScheduleActive(workSched, new Date(2026, 10, 23, 18, 0)), false);  // Monday 18:00
assert.equal(FM.isScheduleActive(workSched, new Date(2026, 10, 22, 10, 0)), false);  // Sunday 10:00

// Overnight schedule (Fri 22:00 -> Sat 07:00)
const nightSched = { enabled: true, start: "22:00", end: "07:00", days: [5] };
assert.equal(FM.isScheduleActive(nightSched, new Date(2026, 10, 20, 23, 0)), true);  // Friday 23:00
assert.equal(FM.isScheduleActive(nightSched, new Date(2026, 10, 21, 3, 30)), true);  // Saturday 03:30 (prevDay = Friday)
assert.equal(FM.isScheduleActive(nightSched, new Date(2026, 10, 21, 8, 0)), false);  // Saturday 08:00
assert.equal(FM.isScheduleActive(nightSched, new Date(2026, 10, 20, 3, 30)), false); // Friday 03:30 (prevDay = Thursday)

// Notification allowlist filtering
const workProf = FM.findProfile(FM.defaultProfiles(), "work");
assert.equal(FM.shouldAllowNotification(null, "RandomApp", 1), true);
assert.equal(FM.shouldAllowNotification(workProf, "Slack", 1), true);
assert.equal(FM.shouldAllowNotification(workProf, "Discord", 1), false);
assert.equal(FM.shouldAllowNotification(workProf, "Battery", 2), true);

const updated = FM.updateProfile(FM.defaultProfiles(), "work", {
    allowApps: FM.parseAllowAppsText("Slack, Discord, slack"),
    schedule: { enabled: true, start: "08:30", end: "16:30" }
});
assert.equal(FM.hasAnySchedule(updated), true);
assert.deepEqual(FM.findProfile(updated, "work").allowApps, ["Slack", "Discord"]);
assert.equal(FM.scheduledProfileId(updated, new Date(2026, 10, 23, 9, 0)), "work");

// ── Static wiring & perf regression guards ──
const macBar = ["MacBar", "MacBarScreen", "ControlCenterPanel", "MacHub", "AppMenuDropdown"].map((f) => readFileSync(new URL(`../MacShell/${f}.qml`, import.meta.url), "utf8")).join("\n");
assert.ok(macBar.includes("appmenu-bridge.py"), "DBusMenu bridge missing in MacBar.qml");
assert.ok(macBar.includes("helpSearchInput"), "Searchable Help menu missing in MacBar.qml");
assert.ok(macBar.includes("barAutoHide"), "Auto-hide Menu Bar missing in MacBar.qml");
assert.ok(macBar.includes("barReorderMa"), "Reorder & hide drag handler missing in MacBar.qml");
assert.ok(macBar.includes("liveActBtn"), "Live Activities pill missing in MacBar.qml");
assert.ok(macBar.includes("ccFocusPage") && macBar.includes("ccMirrorPage"), "CC sub-pages missing in MacBar.qml");
assert.ok(macBar.includes('"kbbacklight"') && macBar.includes('"mirroring"') && macBar.includes('"airdrop"'), "New CC catalog entries missing");
assert.ok(macBar.includes("gsettingsMonitorProc"), "Event-driven gsettings monitor missing in MacBar.qml");
assert.ok(macBar.includes("live: hubPop.visible"), "hubPop ShaderEffectSource should be gated on visible");
assert.ok(macBar.includes("live: cc.visible"), "cc ShaderEffectSource should be gated on visible");
assert.ok(macBar.includes("MenuBar.computeScreenCoverage"), "In-process coverage computation missing");

const clockWidget = readFileSync(new URL("../MacShell/ClockWidget.qml", import.meta.url), "utf8");
assert.ok(clockWidget.includes("running: !w.preview && w.visible && !w.occluded"), "ClockWidget 33ms timer must be occluded-gated");

const clockApp = readFileSync(new URL("../MacShell/ClockApp.qml", import.meta.url), "utf8");
assert.ok(clockApp.includes("running: root.needsFastClock || root.hasEnabledAlarms"), "ClockApp tick timer must pause when idle");

const settingsWin = Object.values(loadSources()).join("\n");
assert.ok(settingsWin.includes("live: prefsWindow.visible && root.settingsGlass"), "SettingsWindow ShaderEffectSources must be gated on visible");
assert.ok(settingsWin.includes("Focus Profiles"), "SettingsWindow Focus Profiles UI missing");
assert.ok(settingsWin.includes("Automatically hide and show the menu bar"), "SettingsWindow Auto-hide UI missing");

const shellQml = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");
assert.ok(shellQml.includes('target: "focus"') && shellQml.includes('target: "menubar"'), "shell.qml focus/menubar IPC handlers missing");

// ── aimStep: which bar item the pointer is heading for ──
// path(t) → x, sampled every `step` ms; returns every predicted x
function aimRun(path, ms, step, aim = { x: 0, t: 0, v: 0, peak: 0 }, t0 = 1000) {
    const out = [];
    for (let t = 0; t <= ms; t += step) { const x = MB.aimStep(aim, Math.round(path(t)), t0 + t); if (x >= 0) out.push(x); }
    return out;
}
const jerk = (a, b, ms) => t => { const k = t / ms; return a + (b - a) * k ** 3 * (10 - 15 * k + 6 * k * k); };
for (const step of [7, 8, 16]) {
    for (const [from, to] of [[2000, 2300], [2300, 2000], [500, 38]]) {
        const hits = aimRun(jerk(from, to, 300), 300, step);
        assert.ok(hits.length > 0, `no prediction for ${from} -> ${to} at ${step} ms`);
        assert.ok(Math.abs(hits[0] - to) <= 15, `first prediction ${hits[0]} misses the item at ${to} (${step} ms)`);
    }
    for (const v of [0.3, 0.8, 2, 5]) assert.deepEqual(aimRun(t => 100 + v * t, 400, step), [], `steady pass at ${v} px/ms`);
    assert.deepEqual(aimRun(t => 100 + 0.004 * t * t, 400, step), [], "speeding up is no aim");
}
{   // turning round forgets the braking before it, a rest starts over, events within one frame are skipped
    const aim = { x: 0, t: 0, v: 0, peak: 0 };
    aimRun(t => 100 + 0.9 * t, 80, 8, aim);
    assert.equal(MB.aimStep(aim, 100 + 72 - 4, 1088), -1);
    assert.equal(MB.aimStep(aim, 100, 1090), -1);
    assert.equal(aim.x, 168);
    assert.equal(MB.aimStep(aim, 900, 5000), -1);
    assert.deepEqual(aim, { x: 900, t: 5000, v: 0, peak: 0 });
}

console.log("ok");
