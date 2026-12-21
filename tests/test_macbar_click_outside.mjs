// Item 542: MacBar menus/popovers close on a click anywhere below the popup (down to screen.height), while the idle
// layer/mask returns to the exact bar height (28 px) and toast banners stay non-modal.   node tests/test_macbar_click_outside.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    const fn = new Function(`${src}\nreturn { ${exportsList.join(", ")} };`);
    return fn();
}

const MB = loadPragmaLib("MacShell/MenuBar.js", ["dismissSurfaceHeight", "dismissMaskHeight", "shouldDismissOnHyprEvent"]);
const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8") + "\n" + readFileSync(new URL("../MacShell/MacBarScreen.qml", import.meta.url), "utf8");

// ── Geometry: open menus/popovers get a temporary full-monitor click-away surface + mask ──
for (const screenH of [1080, 1440, 2160]) {
    for (const barH of [28, 35, 56]) {
        const popupHeight = barH + 420;            // e.g. an Apple/App/tray menu that ends well above the screen bottom
        const openSurface = MB.dismissSurfaceHeight(screenH, barH, 900, true, false, barH);
        const openMask = MB.dismissMaskHeight(true, openSurface, barH, true, false);
        assert.equal(openSurface, screenH, `${screenH}/${barH}: open surface spans the monitor`);
        assert.equal(openMask, screenH, `${screenH}/${barH}: open mask spans the monitor`);
        // Every click below the popup, including the bottom screen edge, is inside the mask/click-catcher.
        for (let y = popupHeight + 1; y < screenH; y += 37) {
            assert.ok(y < openMask, `${screenH}/${barH}: click at y=${y} (> popup ${popupHeight}) is covered`);
        }
        assert.ok(screenH - 1 < openMask, `${screenH}/${barH}: click at the bottom edge is covered`);

        // Closing all menus restores exactly the 28 px (here barH) strip and lets clicks below it through.
        const closedSurface = MB.dismissSurfaceHeight(screenH, barH, 900, false, false, barH);
        const closedMask = MB.dismissMaskHeight(false, closedSurface, barH, true, false);
        assert.equal(closedSurface, barH, `${screenH}/${barH}: closed surface is exactly the bar strip`);
        assert.equal(closedMask, barH, `${screenH}/${barH}: closed mask is exactly the bar strip`);
        for (const y of [barH, popupHeight, screenH - 1]) {
            assert.ok(!(y < closedMask), `${screenH}/${barH}: closed state passes clicks through at y=${y}`);
        }
    }
}

// Idle with the bar auto-hidden only keeps the thin top reveal strip interactive; closed but hovering/hidden never grows.
assert.equal(MB.dismissMaskHeight(false, 1080, 28, false, true), 3);
assert.equal(MB.dismissMaskHeight(false, 1080, 28, false, false), 0);
assert.equal(MB.dismissSurfaceHeight(1080, 28, 900, false, false, 28), 28);
// A tooltip adds its own 40 px band while no menu is open, but does not turn into a fullscreen surface.
assert.equal(MB.dismissSurfaceHeight(1080, 28, 900, false, false, 68), 68);

// Toast banners are never modal: they keep a narrow surface and, crucially, the mask stays at the bar strip.
for (const screenH of [1080, 1440]) {
    const toastSurface = MB.dismissSurfaceHeight(screenH, 28, 900, false, true, 28);
    assert.ok(toastSurface <= 28 + 900, "toast surface stays in the popup band");
    assert.equal(MB.dismissMaskHeight(false, toastSurface, 28, true, false), 28, "toast must not block clicks below the bar");
}

// State transitions open -> closed -> open -> closed are pure and always reset exactly.
{
    let state = { modal: false };
    const snap = () => {
        const surface = MB.dismissSurfaceHeight(1440, 28, 900, state.modal, false, 28);
        return { surface, mask: MB.dismissMaskHeight(state.modal, surface, 28, true, false) };
    };
    assert.deepEqual(snap(), { surface: 28, mask: 28 });
    state.modal = true;
    assert.deepEqual(snap(), { surface: 1440, mask: 1440 });
    state.modal = false;
    assert.deepEqual(snap(), { surface: 28, mask: 28 });
    state.modal = true;
    assert.deepEqual(snap(), { surface: 1440, mask: 1440 });
    state.modal = false;
    assert.deepEqual(snap(), { surface: 28, mask: 28 });
}

// ── Wiring in MacBar.qml: every menu/popover feeds the same modal state, no stale collapse delay ──
assert.doesNotMatch(bar, /popExpanded|popCollapseT/, "no delayed tall-layer state may keep the surface expanded after close");
assert.match(bar, /readonly property int wantH: MenuBar\.dismissSurfaceHeight\(screenH, barRef\.barH, barRef\.popRoom, ui\.modalOpen, ui\.toastsShown,/,
    "macbar layer height must use the testable dismiss geometry");
assert.match(bar, /readonly property int screenH: Math\.max\(barRef\.barH, Math\.round\(win\.modelData && win\.modelData\.height > 0/,
    "macbar layer height must follow the per-screen monitor height");
assert.match(bar, /height: MenuBar\.dismissMaskHeight\(ui\.modalOpen, win\.screenH, barRef\.barH, win\.barShown, win\.barAutoHidden\)/,
    "input mask must reset exactly to the bar height when no menu is open");

const modalLine = bar.match(/readonly property bool modalVisible:([^\n]+)/);
assert.ok(modalLine, "ui.modalVisible must exist");
for (const popup of ["menuPop", "ccL", "cal", "wifiPopL", "btPopL", "trayPop", "overflowPop", "notifPopL",
                     "volPopL", "batPopL", "wxPopL", "kbPop", "hubPopL", "sysPop", "txPop"]) {
    assert.ok(modalLine[1].includes(popup), `modalVisible must cover ${popup}`);
}
assert.ok(!modalLine[1].includes("toastArea"), "toast banners must not become modal");
assert.match(bar, /readonly property bool anyVisible: modalVisible \|\| toastArea\.visible/);
assert.match(bar, /readonly property bool modalOpen: \(pop !== "" && pop !== "spot"\) \|\| modalVisible/);

const clickAway = bar.slice(bar.indexOf("id: clickAway") - 120, bar.indexOf("id: clickAway") + 420);
assert.match(clickAway, /anchors\.fill: parent/, "click-away area must cover the temporary full-height surface");
assert.match(clickAway, /visible: ui\.modalOpen/);
assert.match(clickAway, /enabled: ui\.modalOpen/);
assert.match(clickAway, /onPressed: ui\.pop = ""/);

const rawConn = bar.slice(bar.indexOf("function onRawEvent(event)", bar.indexOf("id: clickAway")));
assert.match(rawConn.slice(0, 420), /function onRawEvent\(event\)/);
assert.match(rawConn.slice(0, 700), /MenuBar\.shouldDismissOnHyprEvent\(event \? event\.name : "", event \? event\.data : ""\)/,
    "the rawEvent handler must ask MenuBar.shouldDismissOnHyprEvent, not match the event names itself");
assert.doesNotMatch(rawConn.slice(0, 700), /activewindowv2/,
    "the rawEvent handler must not hard-code activewindowv2 (its empty-address case is the bug)");

// ── shouldDismissOnHyprEvent: the menu's own short keyboard grab makes Hyprland emit activewindowv2 with an EMPTY
// address, and that must NOT close the menu ~120 ms after it opened. A real window address still dismisses. ──
const dismiss = MB.shouldDismissOnHyprEvent;
for (const empty of ["", "   ", "\t\n", null, undefined]) {
    assert.equal(dismiss("activewindowv2", empty), false, `activewindowv2 with ${JSON.stringify(empty)} is the grab, not a click`);
}
assert.equal(dismiss("activewindowv2", "55f0c42c0b80"), true, "a real focused window dismisses the menu");
assert.equal(dismiss("activewindowv2", " 55f0c42c0b80\n"), true, "a real address survives surrounding whitespace");
for (const name of ["focusedmonv2", "workspacev2"]) {
    assert.equal(dismiss(name, ""), true, `${name} always dismisses (also without data)`);
    assert.equal(dismiss(name, "DP-1,1"), true, `${name} always dismisses`);
}
for (const name of ["", "openwindow", "closewindow", "activelayout", "createworkspacev2", "submap", "monitoraddedv2"]) {
    assert.equal(dismiss(name, "55f0c42c0b80"), false, `${name || "(empty name)"} must not dismiss a menu`);
}
assert.equal(dismiss(undefined, "55f0c42c0b80"), false, "a missing event name must not dismiss a menu");

// ── Every single menu/popover really closes on that click-away: the handler only clears ui.pop, so each popup's own
// open latch (read from its real QML source, not a copy of the logic) must be driven by that same pop id. ──
const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const popups = [
    ["MacShell/AppMenuDropdown.qml", /opacity:\s*uiRef\.isMenu/, "apple/app/file/edit/view/window/help/dbus menus"],
    ["MacShell/ControlCenterPanel.qml", /uiCtx\.pop === "cc"/, "control center"],
    ["MacShell/CalendarPopover.qml", /uiRef\.pop === "cal"/, "calendar"],
    ["MacShell/TrayMenuPopup.qml", /uiRef\.pop === "tray"/, "tray"],
    ["MacShell/MenuBarOverflow.qml", /uiRef\.pop === "overflow"/, "overflow"],
    ["MacShell/NotifCenterPanel.qml", /uiCtx\.pop === "notif"/, "notifications"],
    ["MacShell/VolumePopover.qml", /uiRef\.pop === "vol"/, "sound"],
    ["MacShell/BatteryPopover.qml", /uiRef\.pop === "bat"/, "battery"],
    ["MacShell/WeatherPopover.qml", /uiRef\.pop === "weather"/, "weather"],
    ["MacShell/KeyboardLayoutPopover.qml", /uiRef\.pop === "kb"/, "keyboard layout"],
    ["MacShell/MacHub.qml", /uiCtx\.pop === "hub"/, "audio hub"],
    ["MacShell/SystemMonitorPopover.qml", /uiRef\.pop === "sys"/, "system monitor"],
    ["MacShell/LiveTranscribePopover.qml", /uiRef\.pop === "transcribe"/, "transcription"],
];
for (const [file, latch, label] of popups) {
    assert.match(read(file), latch, `${label} (${file}) must close when the click-away clears ui.pop`);
}
// Wi-Fi and Bluetooth popovers latch on the same ids.
assert.match(read("MacShell/WifiPopover.qml"), /uiRef\.pop === "wifi" && hostLoader\.status === Loader\.Ready/, "Wi-Fi popover must close on ui.pop = \"\"");
assert.match(read("MacShell/BtPopover.qml"), /uiRef\.pop === "bt" && hostLoader\.status === Loader\.Ready/, "Bluetooth popover must close on ui.pop = \"\"");
// A press below any of these popups is inside the full-height mask, and it only has to clear ui.pop.
for (const screenH of [1080, 1440]) {
    const surface = MB.dismissSurfaceHeight(screenH, 28, 900, true, false, 28);
    const mask = MB.dismissMaskHeight(true, surface, 28, true, false);
    const y = Math.min(screenH - 1, 28 + 420 + 1);
    assert.ok(y < mask, `${screenH}: click below the popup is inside the click-away mask`);
}

console.log("macbar click-outside: ok");
