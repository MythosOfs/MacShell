// Item 1308: menu bar popovers and status modules avoid idle work and handle missing hardware.
// node tests/test_item1308_menubar_polish.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const mb = read("MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { shouldPollWifi } = new Function(`${mb}\nreturn { shouldPollWifi };`)();

// ── 1. Wi-Fi list: no 4 s nmcli scan while Wi-Fi is off/absent or the password prompt is open ──
assert.equal(shouldPollWifi("wifi", "", "", false), false, "off Wi-Fi never polls");
assert.equal(shouldPollWifi("wifi", "", "pw", true), false, "typing a password pauses scanning");
assert.equal(shouldPollWifi("", "", "", true), false, "closed popover never polls");
assert.equal(shouldPollWifi("cc", "bt", "", true), false, "CC on another page never polls");
assert.equal(shouldPollWifi("wifi", "", "", true), true);
assert.equal(shouldPollWifi("cc", "wifi", "", true), true);

const screenQml = read("MacShell/MacBarScreen.qml");
assert.match(screenQml, /running: MenuBar\.shouldPollWifi\(ui\.pop, ui\.ccPage, ui\.wifiPrompt, barRef\.wifiOn\)/,
    "Wi-Fi scan timer must use the Wi-Fi-off / prompt gate");
assert.match(screenQml, /if \(pop === "wifi"\) \{ barRef\.wifiError = ""; if \(barRef\.wifiOn\) barRef\.scanWifi\(\); barRef\.refreshConnections\(\); \}/,
    "opening Wi-Fi must not scan while Wi-Fi is off");

const hubQml = read("MacShell/MacBarHubBackend.qml");
const scanAt = hubQml.indexOf("function scanWifi()");
assert.notEqual(scanAt, -1);
const scanBody = hubQml.slice(hubQml.indexOf("{", scanAt) + 1, hubQml.indexOf("\n    }", scanAt));
const callScanWifi = (barCtx, wifiListProc) => new Function("barCtx", "wifiListProc", scanBody)(barCtx, wifiListProc);
{
    const barCtx = { wifiOn: false, wifiScanning: false };
    const proc = { running: false };
    callScanWifi(barCtx, proc);
    assert.equal(proc.running, false, "scanWifi must not launch nmcli while Wi-Fi is off");
    assert.equal(barCtx.wifiScanning, false);

    barCtx.wifiOn = true;
    callScanWifi(barCtx, proc);
    assert.equal(proc.running, true, "scanWifi still runs when Wi-Fi is on");
    assert.equal(barCtx.wifiScanning, true);
    barCtx.wifiScanning = false;
    callScanWifi(barCtx, proc);
    assert.equal(barCtx.wifiScanning, false, "a running scan is not restarted");
}

// ── 2. Calendar widget: only its own screen's coverage pauses date sync/midnight rollover ──
const calQml = read("MacShell/CalendarWidget.qml");
const visual = read("MacShell/WidgetVisual.qml");
const calVisual = visual.slice(visual.indexOf("id: calendarVisual"), visual.indexOf("id: clockVisual"));

const ownCoverExpr = calVisual.match(/desktopCovered:\s*([^\n]+)/)[1];
const ownDesktopCovered = (host, sname) => new Function("host", "v", `return (${ownCoverExpr});`)(host, { sname });
const occExpr = calQml.match(/readonly property bool occluded:\s*([^\n]+)/)[1];
const isOccluded = (w) => new Function("w", `with (w) { return (${occExpr}); }`)(w);
const midnightRunExpr = calQml.match(/id: midnightTimer[\s\S]*?running:\s*([^\n]+)/)[1];
const dateSyncRunExpr = calQml.match(/id: dateSyncTimer[\s\S]*?running:\s*([^\n]+)/)[1];
const runs = (expr, w) => new Function("w", `with (w) { return (${expr}); }`)(w);

const syncAt = calQml.indexOf("function syncDate(");
const syncEnd = calQml.indexOf("\n    }", syncAt);
const syncBody = calQml.slice(calQml.indexOf("{", syncAt) + 1, syncEnd);
const syncDate = new Function("w", "midnightTimer", "nowOverride", syncBody);
const occHandler = calQml.match(/onOccludedChanged:\s*([^\n]+)/)[1].trim();

const day1 = new Date(2026, 11, 19, 23, 30, 0);
const day2 = new Date(2026, 11, 20, 9, 5, 0);
const makeWidget = (desktopCovered, foreignCovered) => {
    const w = {
        visible: true,
        editing: false,
        desktopCovered,
        wallPaused: foreignCovered,       // Monitor 1 / Game Mode state, must not affect this widget
        now: day1,
        msUntilMidnight: () => 1000,
    };
    Object.defineProperty(w, "occluded", { get() { return isOccluded(this); } });
    w.w = w;
    return w;
};
const makeMidnight = () => ({ interval: 0, restarts: 0, restart() { this.restarts++; } });

{
    // (a) Calendar on Monitor 2, Monitor 1 covered: its own screen is clear, so both timers keep running over midnight.
    const host = { liveWallPaused: true, hub: { bar: { screenCovered: { "DP-1": true, "DP-2": false } } } };
    const w2 = makeWidget(ownDesktopCovered(host, "DP-2"), host.liveWallPaused);
    const mt = makeMidnight();
    assert.equal(w2.desktopCovered, false);
    assert.equal(w2.occluded, false, "another monitor's coverage must not occlude this calendar");
    assert.equal(runs(midnightRunExpr, w2), true, "midnight timer stays active on a visible Monitor 2 calendar");
    assert.equal(runs(dateSyncRunExpr, w2), true, "minute date sync stays active on a visible Monitor 2 calendar");
    syncDate(w2, mt, day2);
    assert.equal(w2.now, day2, "calendar rolls over to the next day while Monitor 1 is covered");
    assert.equal(mt.restarts, 1, "the new day re-arms the midnight timer");
}

{
    // (b) Calendar on its own covered screen: timers pause, and uncovering immediately catches up the date.
    const host = { liveWallPaused: false, hub: { bar: { screenCovered: { "DP-1": false, "DP-2": true } } } };
    const w = makeWidget(ownDesktopCovered(host, "DP-2"), host.liveWallPaused);
    const mt = makeMidnight();
    assert.equal(w.occluded, true, "own screen coverage pauses the calendar");
    assert.equal(runs(midnightRunExpr, w), false);
    assert.equal(runs(dateSyncRunExpr, w), false);
    syncDate(w, mt, day2);
    assert.equal(w.now, day2, "syncDate can still update the date without firing while paused");
    assert.equal(mt.restarts, 0, "a paused calendar does not re-arm its timer");

    // Midnight passes while covered: the stopped timers never call syncDate; state still shows day1.
    w.now = day1;
    host.hub.bar.screenCovered["DP-2"] = false;
    w.desktopCovered = ownDesktopCovered(host, "DP-2");
    assert.equal(w.occluded, false);
    assert.equal(runs(midnightRunExpr, w), true);
    assert.equal(runs(dateSyncRunExpr, w), true);
    let syncCalls = 0;
    const catchUp = () => { syncCalls++; syncDate(w, mt, day2); };
    new Function("w", "midnightTimer", "syncDate", `with (w) { ${occHandler} }`)(w, mt, catchUp);
    assert.equal(syncCalls, 1, "uncovering invokes syncDate immediately");
    assert.equal(w.now, day2, "uncovering catches up the missed day change immediately");
    assert.ok(mt.restarts >= 1, "uncovering re-arms the midnight timer");
}

assert.doesNotMatch(calVisual, /\bwallPaused\s*:/, "calendar must not inherit the first-monitor wallPaused gate");

// ── 3. Battery popover on a desktop without a battery ──
const batQml = read("MacShell/BatteryPopover.qml");
assert.match(batQml, /text: barRef\.hasBattery \? barRef\.batPct \+ " %" : I18n\.tr\("No battery"\)/,
    "no-battery desktops must not show 0 %");
assert.match(batQml, /running: batPop\.opening && barRef\.hasBattery/,
    "energy sampling must stay off when there is no battery");
assert.match(batQml, /model: barRef\.hasBattery \? batPop\.hogs : \[\]/);
assert.match(batQml, /visible: barRef\.hasBattery && batPop\.hogs\.length === 0/);
assert.match(batQml, /visible: barRef\.hasBattery; x: 2; textFormat: Text\.PlainText; text: I18n\.tr\("Apps Using Significant Energy"\)/,
    "energy list heading is hidden without a battery");

console.log("item1308 menubar polish: ok");
