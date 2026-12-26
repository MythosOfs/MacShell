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

// ── 2. Calendar widget: 60 s date sync and midnight timer pause while covered/paused ──
const calQml = read("MacShell/CalendarWidget.qml");
assert.match(calQml, /property bool desktopCovered: false/);
assert.match(calQml, /property bool wallPaused: false/);
assert.match(calQml, /readonly property bool occluded: \(desktopCovered \|\| wallPaused\) && !editing/);
assert.match(calQml, /id: midnightTimer[\s\S]{0,160}running: w\.visible && !w\.occluded/,
    "midnight rollover must pause while occluded");
assert.match(calQml, /id: dateSyncTimer[\s\S]{0,160}running: w\.visible && !w\.occluded/,
    "the once-a-minute date compare must pause while occluded");
assert.match(calQml, /onOccludedChanged: if \(!occluded && visible\) \{ syncDate\(\); midnightTimer\.restart\(\); \}/,
    "uncovering the calendar catches up immediately");

const syncAt = calQml.indexOf("function syncDate(");
const syncEnd = calQml.indexOf("\n    }", syncAt);
const syncBody = calQml.slice(calQml.indexOf("{", syncAt) + 1, syncEnd);
const syncDate = new Function("w", "midnightTimer", "nowOverride", syncBody);
{
    let restarts = 0;
    const day1 = new Date(2026, 11, 19, 23, 30, 0);
    const day2 = new Date(2026, 11, 20, 9, 5, 0);
    const day3 = new Date(2026, 11, 21, 8, 0, 0);
    const w = { now: day1, visible: true, occluded: true, msUntilMidnight: () => 1000 };
    const midnightTimer = { interval: 0, restart() { restarts++; } };
    syncDate(w, midnightTimer, day1);
    assert.equal(restarts, 0, "same day does not restart");
    syncDate(w, midnightTimer, day2);
    assert.equal(w.now, day2, "date still updates while occluded");
    assert.equal(restarts, 0, "occluded calendar does not restart its midnight timer");
    w.occluded = false;
    syncDate(w, midnightTimer, day3);
    assert.equal(restarts, 1, "visible calendar re-arms on a day change");
}

const visual = read("MacShell/WidgetVisual.qml");
const calVisual = visual.slice(visual.indexOf("id: calendarVisual"), visual.indexOf("id: clockVisual"));
assert.match(calVisual, /wallPaused: host\.liveWallPaused/);
assert.match(calVisual, /desktopCovered: host\.hub && host\.hub\.bar \? host\.hub\.bar\.screenCovered\[v\.sname\] === true : false/);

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
