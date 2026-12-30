// Lazy popover trees (Item 299, Batch G; external files from Item 455): the Spotlight UI (R4-1) and the bar popovers
// (R3-K1) are built on their first open per screen through a Loader and stay loaded afterwards. The largest trees now
// live in their own QML files (Item 455) so MacBar.qml stays small; nothing outside the Loader reaches into a tree by id.
//   node tests/test_popover_lazy.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (f) => readFileSync(new URL(`../MacShell/${f}.qml`, import.meta.url), "utf8");
const bar = read("MacBar") + "\n" + read("MacBarScreen") + "\n" + read("SpotlightWindow") + "\n" + read("MacBarSpotlightKeys");

// the complete `Loader { ... }` that declares `id: <id>`
function loaderBlock(id) {
    const at = bar.search(new RegExp(`\\bid: ${id}\\b`));
    assert.notEqual(at, -1, `missing Loader ${id}`);
    const open = bar.lastIndexOf("Loader {", at);
    assert.notEqual(open, -1, `${id} is not inside a Loader`);
    let depth = 0;
    for (let i = open; i < bar.length; i++) {
        if (bar[i] === "{") depth++;
        else if (bar[i] === "}" && --depth === 0) return { open, end: i + 1, text: bar.slice(open, i + 1) };
    }
    assert.fail(`unbalanced Loader ${id}`);
}

// ids declared inside a lazy tree must not be dereferenced from outside it (they do not exist before the first open)
function assertSealed(loader, ids) {
    const outside = bar.slice(0, loader.open) + bar.slice(loader.end);
    for (const id of ids) {
        const refs = outside.match(new RegExp(`(?<![\\w."])${id}\\.`, "g")) || [];
        assert.equal(refs.length, 0, `${id} is referenced outside its Loader`);
    }
}

// ── R4-1: Spotlight (external SpotlightPanel.qml) ──
const spot = loaderBlock("spotUi");
const spotPanel = read("SpotlightPanel");
assert.ok(bar.slice(spot.open - 7, spot.open) !== "Overlay", "spotUi lives inside the OverlayLoader-managed Spotlight window");
assert.match(read("MacBarScreen"), /OverlayLoader \{\s*\n\s*id: spotWinL\n\s*open: ui\.pop === "spot"\n\s*Component\.onCompleted: spotWinL\.setSource\(Qt\.resolvedUrl\("SpotlightWindow\.qml"\), \{/, "Spotlight window is not an OverlayLoader of SpotlightWindow.qml");
assert.match(spot.text, /^Loader \{\n\s*id: spotUi\n[\s\S]*?Component\.onCompleted: spotUi\.setSource\(Qt\.resolvedUrl\("SpotlightPanel\.qml"\), \{/, "Spotlight tree is not the external SpotlightPanel file loaded by URL");
assert.doesNotMatch(bar, /\bSpotlightPanel \{/, "SpotlightPanel must not be instantiated statically (compiled at startup)");
assert.match(bar, /component OverlayLoader: Loader \{[\s\S]*?Timer \{ id: overlayIdleT; interval: 45000; onTriggered: if \(!overlayLoader\.open\) \{ overlayLoader\.active = false; gc\(\); overlayFrameT\.start\(\); \} \}/, "Spotlight is not dropped 45 s after it closed");
assert.match(spotPanel, /id: spotRoot/, "SpotlightPanel.qml has no spotRoot id");
// first open: ui.onPopChanged ran before the tree existed, so the tree kicks the search focus itself
assert.match(spotPanel, /Component\.onCompleted: if \(uiCtx\.pop === "spot"\) focusSearch\(\)/, "first open loses search focus");
// the field has focus before the surface is mapped: any delay here drops the keys typed right after the hotkey
assert.match(spotPanel, /function focusSearch\(\) \{ spot\.curInput\.forceActiveFocus\(\); \}/, "search focus is delayed");
assert.match(spotPanel, /Window\.onWindowChanged: if \(Window\.window && uiCtx\.pop === "spot"\) focusSearch\(\)/, "a reopened window drops the keys typed before Qt activates it");
assertSealed(spot, ["spotRoot", "spot", "spInput", "appsInput", "clipInput", "emojiInput", "clipGhost"]);
for (const fn of ["clearSearchInputs", "focusSearch", "searchTextEmpty"]) {
    assert.match(spotPanel, new RegExp(`function ${fn}\\(`), `spotRoot.${fn} missing`);
    assert.match(bar.slice(0, spot.open) + read("MacBarSpotlightKeys"), new RegExp(`(?:spotUi\\.item|su)\\.${fn}\\(`), `${fn} is not called through spotUi.item`);
}

// ── R3-K1: the popovers are external files loaded by URL on their first open (PopLoader); Wi-Fi and Bluetooth included ──
const EXTRACTED = {
    hubPopL: ["hub", "MacHub", "hubPop"],
    notifPopL: ["notif", "NotifCenterPanel", "notifPop"],
    ccL: ["cc", "ControlCenterPanel", "cc"],
    batPopL: ["bat", "BatteryPopover", "batPop"],
    wxPopL: ["weather", "WeatherPopover", "wxPop"],
    volPopL: ["vol", "VolumePopover", "volPop"],
    kbPopL: ["kb", "KeyboardLayoutPopover", "kbPop"],
    txPopL: ["transcribe", "LiveTranscribePopover", "txPop"],
    trayPopL: ["tray", "TrayMenuPopup", "trayPop"],
    overflowPopL: ["overflow", "MenuBarOverflow", "overflowPop"],
    sysPopL: ["sys", "SystemMonitorPopover", "sysPop"],
    calL: ["cal", "CalendarPopover", "cal"],
    wifiPopL: ["wifi", "WifiPopover", "wifiPop"],
    btPopL: ["bt", "BtPopover", "btPop"],
};
// PopLoader: inactive until opened, setSource by URL, unloaded only by its idle timer while closed (reopening cancels it)
const popLoader = bar.match(/component PopLoader: Loader \{[\s\S]*?\n    \}/)?.[0];
assert.ok(popLoader, "PopLoader component missing");
assert.match(popLoader, /\n\s*active: false\n/, "popovers must start inactive");
assert.match(popLoader, /onOpenChanged: if \(open\) \{ popIdleT\.stop\(\); active = true; \} else popIdleT\.restart\(\)/);
assert.match(popLoader, /Timer \{ id: popIdleT; interval: 45000; onTriggered: if \(!popLoader\.open\) \{ popLoader\.active = false; gc\(\); popFrameT\.start\(\); \} \}/);
assert.match(bar, /PopLoader \{\s*\n\s*id: menuPopL\n\s*open: ui\.isMenu\n\s*Component\.onCompleted: menuPopL\.setSource\(Qt\.resolvedUrl\("AppMenuDropdown\.qml"\), \{/);
for (const [pidL, [name, type, innerId]] of Object.entries(EXTRACTED)) {
    const l = loaderBlock(pidL);
    assert.ok(bar.slice(l.open - 3, l.open) === "Pop", `${pidL} is not a PopLoader`);
    assert.match(l.text, new RegExp(`open: ui\\.pop === "${name}"\\n\\s*Component\\.onCompleted: ${pidL}\\.setSource\\(Qt\\.resolvedUrl\\("${type}\\.qml"\\), \\{`), `${pidL} does not load ${type}.qml on "${name}"`);
    assert.doesNotMatch(bar, new RegExp(`\\b${type} \\{`), `${type} must not be instantiated statically (compiled at startup)`);
    assert.doesNotMatch(bar, new RegExp(`${pidL}\\.active = `), `${pidL} is switched outside its PopLoader`);
    assert.match(read(type), new RegExp(`\\bid: ${innerId}\\b`), `${type}.qml has no ${innerId} id`);
    assertSealed(l, [innerId]);
}
// cards built together with the notification centre appear settled (as the eagerly built ones were by the first open)
assert.match(read("NotifCenterPanel"), /property bool snapIn: hostLoader\.status !== Loader\.Ready/);
assert.match(read("NotifCenterPanel"), /property real chromeM: notifPop\.opening \? 1 : 0/);

console.log("popover lazy: ok");
