// Hillclimb Wave 15 (Item 546): desktop widgets regression tests.
// Exercises the real QML function bodies and DesktopWidgets.js helpers for:
//   BUG-118, BUG-153, BUG-154, BUG-034, BUG-160, BUG-161, BUG-162, BUG-185, BUG-197, BUG-221, PERF-023.
//   node tests/test_hillclimb_wave15_widgets.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8");
const widgetsQml = read("MacWidgets.qml");
const extraQml = read("ExtraWidgets.qml");
const calQml = read("CalendarWidget.qml");
const glassSrcQml = read("WidgetGlassSource.qml");
const shotSearchQml = read("ScreenshotSearch.qml");
const desktopWidgetsJs = read("DesktopWidgets.js").replace(/^\s*\.pragma\s+library\s*$/m, "");

function loadDesktopWidgets() {
    const ctx = vm.createContext({ Math, Number, String, Array, Object, Date, JSON });
    vm.runInContext(desktopWidgetsJs, ctx);
    return ctx;
}
const DesktopWidgets = loadDesktopWidgets();

function block(src, needle, from = 0) {
    const at = src.indexOf(needle, from);
    assert.notEqual(at, -1, `missing: ${needle}`);
    const open = src.indexOf("{", at + needle.length);
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unbalanced block after: ${needle}`);
}

function qmlFunction(src, name) {
    const at = src.indexOf(`function ${name}(`);
    assert.notEqual(at, -1, `missing function ${name}`);
    const params = src.slice(at + `function ${name}(`.length, src.indexOf(")", at));
    return { params, body: block(src, ")", at) };
}

function bind(ctx, src, name) {
    const { params, body } = qmlFunction(src, name);
    ctx[name] = new Function("ctx", `return function (${params}) { with (ctx) ${body} };`)(ctx);
}

function listModel() {
    const rows = [];
    return {
        rows,
        get count() { return rows.length; },
        get: (i) => rows[i],
        append: (o) => rows.push({ ...o }),
        remove: (i) => rows.splice(i, 1),
        clear: () => rows.splice(0),
        setProperty: (i, k, v) => { rows[i][k] = v; },
    };
}

function makeWidgetsScope(screens) {
    let savedText = null;
    const ctx = {
        Quickshell: { screens, env: () => "" },
        DesktopWidgets,
        wmodel: listModel(),
        widgetScale: 1,
        parkedPos: -100000,
        tempUnit: "C",
        locMode: "auto",
        cityName: "",
        widgetDim: "auto",
        ready: true,
        editing: false,
        anyLiquid: false,
        legacyScreenMigrated: false,
        rev: 0,
        saves: 0,
        hub: { bar: { gaming: false, screenCovered: {} } },
        typeNames: { weather: "Weather", calendar: "Calendar", clock: "Clock", player: "Player" },
        store: { setText: (t) => { savedText = t; } },
        getSavedText: () => savedText,
        scheduleSave() { this.saves++; },
        refreshSoon() {},
    };
    ctx.root = ctx;
    for (const m of widgetsQml.matchAll(/readonly property (?:int|string) (grid\w+|primaryScreenName):\s*(.+)$/gm)) {
        const getter = new Function("ctx", `with (ctx) return (${m[2]});`);
        Object.defineProperty(ctx, m[1], { get: () => getter(ctx) });
    }
    for (const fn of [
        "dims", "spans", "screenSize", "gridInfo", "recount", "overlaps", "validSlot", "firstFreeSlot",
        "nearestFreeSlot", "normalizePositions", "loadStyle", "isGlassStyle", "applySettings", "saveSettings",
        "anyVisiblePlayerWidget", "anyVisibleWidget", "coveredOn",
    ]) bind(ctx, widgetsQml, fn);
    return ctx;
}

// ── 1. BUG-118: absent external monitor preserves coordinates across load + normalize + save, normalizes on reconnect ──
{
    const monA = { name: "DP-1", width: 1920, height: 1080 };
    const monB = { name: "DP-2", width: 3840, height: 2160 };
    const screens = [monA];
    const ctx = makeWidgetsScope(screens);

    ctx.applySettings({
        widgets: [
            { id: "wA", type: "clock", style: "liquid", size: "small", screen: "DP-1", x: 25, y: 60 },
            { id: "wB", type: "weather", style: "liquid", size: "medium", screen: "DP-2", x: 3000, y: 1200 },
        ],
    });
    const wB = ctx.wmodel.rows.find((r) => r.wid === "wB");
    assert.equal(wB.wscreen, "DP-2");
    assert.equal(wB.wx, 3000, "absent monitor widget x must not be clamped onto primary");
    assert.equal(wB.wy, 1200, "absent monitor widget y must not be clamped onto primary");

    ctx.saveSettings();
    const saved = JSON.parse(ctx.getSavedText());
    const savedB = saved.widgets.find((w) => w.id === "wB");
    assert.equal(savedB.screen, "DP-2");
    assert.equal(savedB.x, 3000, "saved x for absent monitor must stay intact");
    assert.equal(savedB.y, 1200, "saved y for absent monitor must stay intact");

    // 0 screens (e.g. DPMS off): must not clamp any widget
    screens.length = 0;
    const beforeAx = ctx.wmodel.rows.find((r) => r.wid === "wA").wx;
    ctx.normalizePositions();
    assert.equal(ctx.wmodel.rows.find((r) => r.wid === "wA").wx, beforeAx);
    assert.equal(wB.wx, 3000);

    // Reconnect both monitors: wB now normalizes onto DP-2's 3840x2160 grid (stays > 1920!)
    screens.push(monA, monB);
    ctx.normalizePositions();
    const dB = ctx.dims(wB.wsize);
    assert.ok(wB.wx > 2500 && wB.wx + dB[0] <= monB.width, `reconnected wB should snap near 3000 on DP-2, got ${wB.wx}`);
    assert.ok(wB.wy >= 56 && wB.wy + dB[1] <= monB.height, `reconnected wB y out of DP-2 bounds: ${wB.wy}`);

    // Verify MacWidgets.qml wires screensSig -> normalizePositions on hotplug
    assert.match(widgetsQml, /readonly property string screensSig:/);
    assert.match(widgetsQml, /onScreensSigChanged:\s*if\s*\(ready\)\s*\{\s*normalizePositions\(\);\s*recount\(\);\s*\}/);
}

// ── 2. BUG-153: lyrics fetch re-triggers from lrcProc.onExited when track changes mid-flight ──
{
    const lrcStart = widgetsQml.indexOf("id: lrcProc");
    const streamBody = block(widgetsQml, "onStreamFinished:", lrcStart);
    const exitedBody = block(widgetsQml, "onExited:", lrcStart);

    const laterQueue = [];
    const applied = [];
    const lrcProc = { running: false };
    const root = {
        lyricsWanted: true,
        player: { trackTitle: "Song A", trackArtist: "Artist A", trackAlbum: "", lengthSupported: true, length: 180 },
        get trackKey() { return `${this.player.trackTitle}|${this.player.trackArtist}`; },
        lyricsReqKey: "",
        lrcTitle: "", lrcArtist: "", lrcAlbum: "", lrcDur: "",
        lyricsState: "idle",
        lrcPending: false,
        lrcProc,
        Qt: { callLater: (fn) => laterQueue.push(fn) },
        applyLyrics: (t) => applied.push(t),
    };
    root.root = root;
    bind(root, widgetsQml, "fetchLyrics");

    // Start lookup for Song A
    root.fetchLyrics();
    assert.equal(lrcProc.running, true);
    assert.equal(root.lrcTitle, "Song A");

    // Track switches to Song B while lrcProc is still running
    root.player = { trackTitle: "Song B", trackArtist: "Artist B", trackAlbum: "", lengthSupported: true, length: 200 };
    root.fetchLyrics();
    assert.equal(root.lrcPending, true, "fetchLyrics during running must mark lrcPending");

    // StdioCollector finishes BEFORE Process.onExited (running is still true!)
    const streamScope = { root, text: '{"plainLyrics":"stale Song A"}' };
    new Function("s", `with (s) ${streamBody}`)(streamScope);
    assert.equal(applied.length, 0, "stale Song A lyrics must not be applied");
    assert.equal(root.lyricsState, "idle");
    assert.equal(laterQueue.length, 0, "must not callLater from onStreamFinished while process is still running");

    // Process exits -> running is now false -> onExited schedules fetchLyrics for Song B
    lrcProc.running = false;
    const exitScope = { root, Qt: root.Qt, code: 0, status: 0 };
    new Function("s", `with (s) ${exitedBody}`)(exitScope);
    assert.equal(laterQueue.length, 1, "onExited must schedule retry for changed track");
    laterQueue.shift()();
    assert.equal(lrcProc.running, true, "Song B lookup must now be running");
    assert.equal(root.lrcTitle, "Song B");
}

// ── 3. BUG-154: weather refresh() queues pending refresh while loc/geo/wx is running ──
{
    const geoStart = widgetsQml.indexOf("id: geoProc");
    const geoStream = block(widgetsQml, "onStreamFinished:", geoStart);
    const laterQueue = [];
    const locProc = { running: false };
    const geoProc = { running: false };
    const wxProc = { running: false };
    const root = {
        ready: true, wxNeeded: true, locMode: "city", cityName: "Berlin",
        wxHavePos: false, wxRefreshPending: false,
        wxLat: 0, wxLon: 0, wxPlace: "", wxLocated: true, debugLog: false,
        locProc, geoProc, wxProc,
        Qt: { callLater: (fn) => laterQueue.push(fn) },
        wxFail() {},
    };
    root.root = root;
    bind(root, widgetsQml, "refresh");
    bind(root, widgetsQml, "flushWxRefresh");

    // First refresh starts geoProc for Berlin
    root.refresh();
    assert.equal(geoProc.running, true);

    // User types Munich while geoProc is still running
    root.cityName = "Munich";
    root.refresh();
    assert.equal(root.wxRefreshPending, true);

    // Berlin geoProc stream finishes -> sees wxRefreshPending, skips stale wxProc launch
    new Function("s", `with (s) ${geoStream}`)({
        root, wxProc, JSON, Number,
        text: JSON.stringify({ results: [{ latitude: 52.52, longitude: 13.4, name: "Berlin" }] }),
    });
    assert.equal(wxProc.running, false, "must not fetch forecast for superseded city");

    // Berlin geoProc exits -> flushWxRefresh triggers fresh lookup for Munich
    geoProc.running = false;
    root.flushWxRefresh();
    assert.equal(laterQueue.length, 1);
    laterQueue.shift()();
    assert.equal(geoProc.running, true, "Munich geo lookup must start immediately after previous exits");
    assert.equal(root.wxRefreshPending, false);
    assert.match(widgetsQml, /id: locProc[\s\S]*?onExited: root\.flushWxRefresh\(\)/);
    assert.match(widgetsQml, /id: geoProc[\s\S]*?onExited: root\.flushWxRefresh\(\)/);
    assert.match(widgetsQml, /id: wxProc[\s\S]*?onExited: root\.flushWxRefresh\(\)/);
}

// ── 4. BUG-034: every console.log in MacWidgets.qml is gated behind debugLog ──
{
    assert.match(widgetsQml, /readonly property bool debugLog:\s*Quickshell\.env\("MACSHELL_DEBUG"\)\s*===\s*"1"/);
    const logLines = widgetsQml.split("\n").filter((l) => l.includes("console.log("));
    assert.ok(logLines.length > 0, "expected gated debug console.log lines");
    for (const line of logLines) {
        assert.match(line, /root\.debugLog/, `ungated console.log in MacWidgets.qml: ${line.trim()}`);
    }
}

// ── 5. BUG-160: stocks fetch merges into previous map so offline fetches do not wipe quotes ──
{
    const seed = {
        AAPL: { s: "AAPL", name: "Apple", p: 200, pc: 198, c: [199, 200] },
        NVDA: { s: "NVDA", name: "NVIDIA", p: 130, pc: 128, c: [129, 130] },
    };
    const afterOffline = DesktopWidgets.mergeStockQuotes(seed, "");
    assert.deepEqual({ ...afterOffline }, seed, "empty/offline stdout must keep previous quotes");
    assert.notEqual(afterOffline, seed, "must return a fresh object so QML bindings notify");

    const afterPartial = DesktopWidgets.mergeStockQuotes(
        seed,
        '{"s":"AAPL","name":"Apple","p":205,"pc":198,"c":[200,205]}\nnot-json\n{"s":"BTC-USD","p":0}\n'
    );
    assert.equal(afterPartial.AAPL.p, 205, "successful symbol must update");
    assert.equal(afterPartial.NVDA.p, 130, "failed symbol must retain previous quote");
    assert.equal(afterPartial["BTC-USD"], undefined, "quote with falsy price must be ignored");
    assert.match(extraQml, /DesktopWidgets\.mergeStockQuotes\(root\.stocks,\s*text\)/);
}

// ── 6. BUG-161: toggleReminder operates only on leading checkbox prefix ──
{
    assert.equal(DesktopWidgets.toggleReminderLine("- [x] Fix [ ] parser bug"), "- [ ] Fix [ ] parser bug");
    assert.equal(DesktopWidgets.toggleReminderLine("- [X] Fix [ ] parser bug"), "- [ ] Fix [ ] parser bug");
    assert.equal(DesktopWidgets.toggleReminderLine("- [ ] Fix [x] parser bug"), "- [x] Fix [x] parser bug");
    assert.equal(DesktopWidgets.toggleReminderLine("  * [x] Star [ ] item"), "  * [ ] Star [ ] item");
    assert.equal(DesktopWidgets.toggleReminderLine("Plain text [ ] unchanged"), "Plain text [ ] unchanged");

    const doc = "- [x] Done with [ ] inside\n- [ ] Open with [x] inside\n";
    assert.equal(DesktopWidgets.toggleReminderText(doc, 0), "- [ ] Done with [ ] inside\n- [ ] Open with [x] inside\n");
    assert.equal(DesktopWidgets.toggleReminderText(doc, 1), "- [x] Done with [ ] inside\n- [x] Open with [x] inside\n");
    assert.equal(DesktopWidgets.toggleReminderText(doc, -1), null);
    assert.equal(DesktopWidgets.toggleReminderText(doc, 99), null);
    assert.match(extraQml, /DesktopWidgets\.toggleReminderText\(remFile\.text\(\),\s*lineNo\)/);
}

// ── 7. BUG-162: stockProc does not rely on a running: binding broken by stockTimer ──
{
    assert.match(extraQml, /id: stockProc\s+running: false/);
    assert.match(extraQml, /id: stockTimer[\s\S]{0,140}onDue: root\.refreshStocks\(\)/);
    const wantsHandler = block(extraQml, "onWantsStocksChanged:");
    const stockProc = { running: false };
    const stockTimer = { doneAt: 1 };       // the due time of the last fetch; 0 = due now
    const ctx = { wantsStocks: false, stockProc, stockTimer };
    bind(ctx, extraQml, "refreshStocks");

    // Timer due (a new widget is due at once) -> starts
    ctx.wantsStocks = true;
    ctx.refreshStocks();
    assert.equal(stockProc.running, true);

    // Finish fetch + timer fires -> starts again
    stockProc.running = false;
    ctx.refreshStocks();
    assert.equal(stockProc.running, true);

    // Remove widget -> stops process
    ctx.wantsStocks = false;
    new Function("s", `with (s) ${wantsHandler}`)(ctx);
    assert.equal(stockProc.running, false);

    // Re-add widget -> due at once without waiting 10 min! (tests/test_item1336_widgets.py checks the real requests)
    assert.equal(stockTimer.doneAt, 0, "re-adding stocks widget must trigger immediate fetch");
}

// ── 8. BUG-185: CalendarWidget catches overnight suspend via date-compare tick + syncDate ──
{
    let restarts = 0;
    const day1 = new Date(2026, 11, 19, 23, 30, 0);
    const day1Later = new Date(2026, 11, 19, 23, 45, 0);
    const day2 = new Date(2026, 11, 20, 9, 5, 0);
    const w = {
        now: day1,
        visible: true,
        midnightTimer: { interval: 0, restart() { restarts++; } },
    };
    w.w = w;
    bind(w, calQml, "msUntilMidnight");
    bind(w, calQml, "syncDate");

    // Same day tick does not replace w.now or restart midnightTimer
    w.syncDate(day1Later);
    assert.equal(w.now, day1, "same-day tick must not mutate w.now");
    assert.equal(restarts, 0);

    // After overnight suspend, wall clock jumped to day2 -> w.now updates and midnightTimer re-arms
    w.syncDate(day2);
    assert.equal(w.now, day2, "overnight suspend must roll w.now forward to today");
    assert.equal(restarts, 1);
    assert.match(calQml, /id: dateSyncTimer[\s\S]{0,120}interval: 60000[\s\S]{0,60}repeat: true[\s\S]{0,60}running: w\.visible/);
}

// ── 9. BUG-197: WidgetGlassSource capSig includes wallVideo and streaming ──
{
    const m = glassSrcQml.match(/readonly property string capSig:\s*\[([^\]]+)\]/);
    assert.ok(m, "WidgetGlassSource capSig missing");
    assert.match(m[1], /\bwallVideo\b/, "capSig must include wallVideo");
    assert.match(m[1], /\bstreaming\b/, "capSig must include streaming");
}

// ── 10. BUG-221: ScreenshotSearch restarts running watcher immediately on folder change ──
{
    const onFolder = block(shotSearchQml, "onFolderChanged:");
    const onExited = block(shotSearchQml, "onExited:", shotSearchQml.indexOf("id: screenshotWatcher"));
    let debounceRestarts = 0, retryStops = 0, retryStarts = 0;
    const root = {
        enabled: true, paused: false, watchWanted: true, watchFallback: false, watchRestartPending: false,
        screenshotWatcher: { running: true },
        indexDebounce: { restart() { debounceRestarts++; } },
        watchRetry: { stop() { retryStops++; }, restart() { retryStarts++; } },
    };
    root.root = root;

    new Function("s", `with (s) ${onFolder}`)(root);
    assert.equal(root.watchRestartPending, true);
    assert.equal(root.watchWanted, false, "must stop running watcher to apply new folder");
    assert.equal(debounceRestarts, 1);
    assert.equal(retryStops, 1);

    // Old watcher exits -> restarts immediately without 5 s watchRetry delay
    root.screenshotWatcher.running = false;
    new Function("s", `with (s) ${onExited}`)({ root, code: 143, status: 0 });
    assert.equal(root.watchRestartPending, false);
    assert.equal(root.watchWanted, true, "watcher must immediately re-arm on new folder");
    assert.equal(retryStarts, 0, "deliberate folder restart must not wait 5 s on watchRetry");
}

// ── 11. PERF-023: MacWidgets MPRIS timer gated on visible, unoccluded Player widget ──
{
    const monA = { name: "DP-1", width: 1920, height: 1080 };
    const ctx = makeWidgetsScope([monA]);
    assert.equal(ctx.anyVisiblePlayerWidget(false), false, "no player widgets -> false");

    // Small player widget on DP-1
    ctx.wmodel.append({ wid: "p1", wtype: "player", wstyle: "dark", wsize: "small", wmode: "auto", wsrc: "", wscreen: "DP-1", wx: 21, wy: 56 });
    assert.equal(ctx.anyVisiblePlayerWidget(false), true);
    assert.equal(ctx.anyVisiblePlayerWidget(true), false, "small player cannot display lyrics (must stay 1000 ms, not 250 ms)");

    // Covered desktop -> 0 wakeups
    ctx.hub.bar.screenCovered = { "DP-1": true };
    assert.equal(ctx.anyVisiblePlayerWidget(false), false, "covered screen must stop MPRIS timer");

    // Editing lifts cover gate
    ctx.editing = true;
    assert.equal(ctx.anyVisiblePlayerWidget(false), true);
    ctx.editing = false;

    // Uncovered but Game Mode -> 0 wakeups
    ctx.hub.bar.screenCovered = { "DP-1": false };
    ctx.hub.bar.gaming = true;
    assert.equal(ctx.anyVisiblePlayerWidget(false), false, "Game Mode must stop MPRIS timer");
    ctx.hub.bar.gaming = false;

    // Medium player on disconnected monitor -> 0 wakeups
    ctx.wmodel.clear();
    ctx.wmodel.append({ wid: "p2", wtype: "player", wstyle: "dark", wsize: "medium", wmode: "auto", wsrc: "", wscreen: "DP-2", wx: 21, wy: 56 });
    assert.equal(ctx.anyVisiblePlayerWidget(false), false, "player on absent monitor must not poll");

    // Medium player on connected monitor -> wide + visible
    ctx.wmodel.setProperty(0, "wscreen", "DP-1");
    assert.equal(ctx.anyVisiblePlayerWidget(false), true);
    assert.equal(ctx.anyVisiblePlayerWidget(true), true);

    assert.match(widgetsQml, /id: mprisPosTimer[\s\S]{0,160}interval: root\.lyricsTickActive \? 250 : 1000[\s\S]{0,140}running: root\.playerPositionNeeded/);
}

console.log("test_hillclimb_wave15_widgets: ok");
