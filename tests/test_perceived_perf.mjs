// Regression tests for Item 408 (MacShell Perceived-Performance Pack):
// 1. Optimistic UI (BT, Wi-Fi, Airplane, VPN/Connections, Audio Output/Input, Low Power) with timeout/error rollback
// 2. SettingsWindow first-open (deferred update check, async paneLoader)
// 3. MinimizeFx tight capture budget + zero-FBO pending feedback (preserving Opt-Batch A live:false gates)
// 4. CC & Spotlight first-open (strictly lazy emoji scan, deferred CC subprocesses, async ccL — no eager preload)
// 5. Spotlight search stale-while-revalidate + shorter debounce without parallel Python processes
// 6. Mission Control immediate pre-arm scrim + Dock bounce on Spotlight app launch
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const bar = ["MacBar","MacBarScreen","ControlCenterPanel","SpotlightPanel","MacHub","BatteryPopover","WeatherPopover","VolumePopover","KeyboardLayoutPopover","NotificationPopups","AppMenuDropdown","TrayMenuPopup","MenuBarOverflow","WifiContent","BluetoothContent","SystemMonitorPopover","CalendarPopover","WindowSwitcherPanel","Backdrop","LGlass","AudioRow"].map((f) => f === "MacBar" ? qmlSource("MacBar.qml", "root.") : read(`MacShell/${f}.qml`)).join("\n");
const spot = read("MacShell/SpotlightContent.qml");
const settings = read("MacShell/SettingsWindow.qml");
const minFx = read("MacShell/MinimizeFx.qml");
const mc = read("MacShell/MissionControl.qml");
const dock = qmlSource("MacDock.qml");

function extractFn(src, name) {
    const marker = `function ${name}(`;
    const sigStart = src.indexOf(marker);
    assert.ok(sigStart >= 0, `Could not find ${marker}`);
    const paramsStart = sigStart + marker.length;
    const paramsEnd = src.indexOf(")", paramsStart);
    const params = src.slice(paramsStart, paramsEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", paramsEnd);
    let depth = 0;
    for (let i = bodyStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return { params, body: src.slice(bodyStart + 1, i) };
    }
    throw new Error(`Unclosed function ${name}`);
}

// ── 1. Optimistic UI in MacBar.qml ──
{
    // Wi-Fi
    assert.match(bar, /readonly property bool wifiActual: Networking\.wifiEnabled/);
    assert.match(bar, /readonly property bool wifiOn: wifiOpt >= 0 \? \(wifiOpt === 1\) : wifiActual/);
    assert.match(bar, /id: wifiOptTimer; interval: 4000; onTriggered: \{ root\.wifiOpt = -1; if \(!wifiToggleProc\.running\) root\.settleWifiTimeout\(\); \} \}/);
    assert.match(bar, /id: wifiToggleProc[\s\S]*?onExited: \(code\) => \{ if \(code !== 0 && seq === root\.wifiOptSeq\) \{ root\.wifiOpt = -1; wifiOptTimer\.stop\(\); \} root\.settleWifi\(seq, code === 0, code\); \}/);

    // Bluetooth + Airplane
    assert.match(bar, /readonly property bool btActual: (?:Bluetooth\.defaultAdapter \? Bluetooth\.defaultAdapter\.enabled : false|adapterEnabled\(Bluetooth\))/);
    assert.match(bar, /readonly property bool btOn: btOpt >= 0 \? \(btOpt === 1\) : btActual/);
    assert.match(bar, /id: btOptTimer; interval: 5000; onTriggered: root\.btOpt = -1/);
    assert.match(bar, /id: btToggleProc[\s\S]*?onExited: \(code\) => \{ if \(code !== 0 && seq === root\.btOptSeq\) \{ root\.btOpt = -1; btOptTimer\.stop\(\); root\.btRefused\(.*\); \} root\.settleBt\(seq, code === 0, code\); \}/);
    assert.match(bar, /id: airplaneToggleProc[\s\S]*?onExited: \(code\) => \{[\s\S]*?root\.wifiOpt = -1; root\.btOpt = -1;/);

    // VPN / Ethernet connections
    assert.match(bar, /property var connPending: \[\]/);
    assert.match(bar, /id: connPendingTimer; interval: 10000/);
    assert.match(bar, /id: connToggleProc[\s\S]*?root\.refreshConnections\(\)/);
    assert.match(bar, /readonly property bool effectiveActive: pending \? pendingEntry\.target : modelData\.active/);

    // Audio output & input
    assert.match(bar, /property int pendingSinkId: -1/);
    assert.match(bar, /property int pendingSourceId: -1/);
    assert.match(bar, /id: audioOptTimer; interval: 3000/);
    assert.match(bar, /id: audioChooseProc[\s\S]*?onExited: \(code\) => \{/);
    assert.match(bar, /selected: (?:root|barRef)\.pendingSinkId >= 0 \? \((?:root|barRef)\.pendingSinkId === modelData\.id\) :/);
    assert.match(bar, /selected: (?:root|barRef)\.pendingSourceId >= 0 \? \((?:root|barRef)\.pendingSourceId === modelData\.id\) :/);

    // Low Power / Energy Mode
    assert.match(bar, /readonly property bool lowPowerActual: PowerProfiles\.profile === PowerProfile\.PowerSaver/);
    assert.match(bar, /readonly property bool lowPower: lowPowerOpt >= 0 \? \(lowPowerOpt === 1\) : lowPowerActual/);
    assert.match(bar, /id: lowPowerOptTimer; interval: 3000; onTriggered: root\.lowPowerOpt = -1/);
}

// ── 2. SettingsWindow First-Open ──
{
    assert.match(settings, /id: updateCheckDelay\s*\n\s*interval: 1500\s*\n\s*onTriggered: if \(prefsWindow\.visible && root\.bar\) root\.bar\.checkForUpdates\(true, false\)/);
    assert.doesNotMatch(settings, /onVisibleChanged:[\s\S]{0,260}checkForUpdates\(true\)/, "update check must be deferred, not synchronous in onVisibleChanged");
    assert.match(settings, /id: paneLoader[\s\S]*?active: prefsWindow\.visible\s*\n\s*asynchronous: true/);
}

// ── 3. MinimizeFx tight capture budget + zero-FBO pending feedback ──
{
    const m = minFx.match(/id: captureWait;\s*interval:\s*(\d+)/);
    assert.ok(m, "captureWait timer missing");
    assert.ok(Number(m[1]) <= 300, `captureWait interval (${m[1]} ms) should be <= 300 ms`);
    assert.match(minFx, /id: pendingFeedback[\s\S]*?readonly property bool waiting: ow\.mine && !fx\.captured && fx\.job !== null && !fx\.job\.reverse/);
    // Opt-Batch A gate preserved: live: false on both ShaderEffectSources
    assert.match(minFx, /id: capTex;[\s\S]*?live: false/);
    assert.match(minFx, /id: fadeTex;[\s\S]*?live: false/);
}

// ── 4. Control Center & Spotlight First-Open (no permanent preloading!) ──
{
    assert.match(bar, /PopLoader \{\s*\n\s*id: ccL\s*\n\s*asynchronous: true/);
    assert.match(bar, /component PopLoader: Loader \{[^}]*?\n\s*active: false\n/, "popover Loaders must start inactive");
    assert.match(bar, /onVisibleChanged: if \(visible\) Qt\.callLater\(function \(\) \{ if \(cc\.visible\) \{ barCtx\.refreshBrightness\(\); barCtx\.refreshKbBrightness\(\); barCtx\.refreshAirDrop\(\); \} \}\)/);
    assert.doesNotMatch(bar, /onSpotEverChanged:\s*root\.emojiEnsure\(\)/);
    assert.match(read("MacShell/SpotlightWindow.qml"), /Loader \{\s*id: spotUi\s*anchors\.fill: parent\s*Component\.onCompleted: spotUi\.setSource/, "Spotlight must stay lazy (no eager preload)");
    assert.match(bar, /OverlayLoader \{\s*id: spotWinL\s*open: ui\.pop === "spot"\n/, "Spotlight window must stay lazy (no eager preload)");
}

// ── 5. Spotlight Search Stale-While-Revalidate + shorter debounce ──
{
    const pDeb = spot.match(/id: debounce\s*\n\s*interval:\s*(\d+)/);
    assert.ok(pDeb && Number(pDeb[1]) <= 80, `SpotlightContent debounce (${pDeb && pDeb[1]}) should be <= 80 ms`);
    const fDeb = bar.match(/id: fileDebounce;\s*interval:\s*(\d+)/);
    assert.ok(fDeb && Number(fDeb[1]) <= 100, `MacBar fileDebounce (${fDeb && fDeb[1]}) should be <= 100 ms`);
    assert.match(bar, /command: \["python3", "-S", "-B", root\.spotlightSearchScript, "search", root\.fileSearchFor\]/);

    // Behavioral test: SpotlightContent.items() keeps stale prefix hits while next query runs, drops unrelated queries
    const itemsSpec = extractFn(spot, "items");
    const state = {
        resultsFor: "fir",
        rows: [{ kind: "bookmark", title: "Firefox Docs", sub: "Bookmark · mozilla.org", glyph: "link", run: () => {} }],
        requested: [],
    };
    const itemsFn = new Function(
        ...itemsSpec.params,
        "Qt", "sc", "I18n", "rows", "state",
        itemsSpec.body
            .replace(/\bresultsFor\b/g, "state.resultsFor")
            .replace(/\brows\b/g, "state.rows"),
    );
    const callItems = (q) => itemsFn(
        q, [],
        { callLater: (fn, arg) => fn(arg) },
        { request: (arg) => state.requested.push(arg) },
        { tr: (s) => s },
        state.rows,
        state,
    );
    assert.equal(callItems("fir").length, 1, "exact match returns hits");
    assert.equal(callItems("fire").length, 1, "extending prefix keeps stale hits (SWR)");
    assert.equal(callItems("fi").length, 1, "backspacing prefix keeps stale hits (SWR)");
    assert.equal(callItems("xyz").length, 0, "unrelated query does not show stale hits");
    assert.equal(callItems("f").length, 0, "short query (<2) returns empty");

    // Behavioral test: MacBar.updateFileSearch() keeps stale fileHits on prefix refinement, clears on unrelated/empty
    const updSpec = extractFn(bar, "updateFileSearch");
    const fState = { fileQuery: "rep", fileHits: [{ path: "/tmp/report.pdf" }], fileSearchFor: "rep", fileSearchPending: false };
    const fDebMock = { restarts: 0, stops: 0, restart() { this.restarts++; }, stop() { this.stops++; } };
    const updateFileSearch = new Function(
        ...updSpec.params,
        "fileDebounce", "s",
        updSpec.body.replace(/\b(?:root\.)?(fileQuery|fileHits|fileSearchFor|fileSearchPending)\b/g, "s.$1"),
    );
    updateFileSearch("repo", fDebMock, fState);
    assert.equal(fState.fileHits.length, 1, "prefix extension keeps stale fileHits");
    assert.equal(fState.fileSearchPending, true);
    assert.equal(fDebMock.restarts, 1);
    updateFileSearch("zzz", fDebMock, fState);
    assert.equal(fState.fileHits.length, 0, "unrelated query clears stale fileHits");
    updateFileSearch("", fDebMock, fState);
    assert.equal(fState.fileHits.length, 0);
    assert.equal(fState.fileSearchFor, "rep", "clearing query must not clobber in-flight fileSearchFor");
    assert.equal(fState.fileSearchPending, false);
    assert.equal(fDebMock.stops, 1);
    assert.match(bar, /if \(root\.fileQuery\.length === 0\) \{ root\.fileHits = \[\]; root\.fileSearchPending = false; return; \}/);
    assert.match(bar, /root\.fileSearchFor\.length > 0 && root\.fileQuery\.toLowerCase\(\)\.indexOf\(root\.fileSearchFor\.toLowerCase\(\)\) === 0/);
}

// ── 6. Mission Control pre-arm feedback & Dock bounce from Spotlight ──
{
    assert.match(mc, /id: preArmScrim[\s\S]*?readonly property bool want: root\.open && !root\.armed && !root\.captureDrain/);
    assert.match(dock, /function notifyLaunching\(appId\)/);
    assert.match(bar, /hub\.dock\.notifyLaunching\(e\.id \|\| e\.name\)/);

    // Behavioral test: MacDock.notifyLaunching normalizes .desktop suffix & case and restarts pruneTimer
    const nlSpec = extractFn(dock, "notifyLaunching"), sbSpec = extractFn(dock, "startBounce");
    const dState = { launching: {} };
    let pruned = 0;
    const own = (spec) => spec.body.replace(/\blaunching\b/g, "s.launching");
    const notifyLaunching = (appId, pruneTimer, s) => {
        const startBounce = new Function(...sbSpec.params, "pruneTimer", "s", "DockLogic", "launchWant", "launchOpen", own(sbSpec));
        new Function(...nlSpec.params, "startBounce", "lookup", own(nlSpec))(
            appId, (k, e) => startBounce(k, e, pruneTimer, s, { launchClasses: () => [] }, new Map(), () => false), () => null);
    };
    notifyLaunching("Firefox.desktop", { restart() { pruned++; } }, dState);
    assert.ok(typeof dState.launching["firefox"] === "number", "notifyLaunching must normalize key to lowercase without .desktop");
    assert.equal(pruned, 1, "notifyLaunching must restart pruneTimer");
}

console.log("perceived perf tests passed");
