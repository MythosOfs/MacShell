// Monitor hotplug fallback (Dock pin, WindowMgmt monitorFor & target-screen Variants, shell.qml monitoradded/removed)
// and hierarchical Escape navigation (Control Center popKey / ccQueryIn, SettingsWindow context-sensitive Escape).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const read = p => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const loadLib = (p, names) => new Function(
    `${read(p).replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { ${names.join(", ")} };`
)();

const DockLogic = loadLib("MacShell/DockLogic.js", ["resolveDockMonitor", "dockScreens"]);
const WM = loadLib("MacShell/WindowMgmt.js", ["findMonitor", "filterScreensByName"]);
const MenuBar = loadLib("MacShell/MenuBar.js", ["popEscapeAction"]);
const SettingsNav = loadLib("MacShell/SettingsNav.js", ["escapeAction"]);

// ── 1. MacDock pinned monitor hotplug fallback & return ──
{
    const sDP1 = { name: "DP-1" };
    const sDP2 = { name: "DP-2" };
    const sHDMI = { name: "HDMI-A-1" };

    // Unpinned: show on every connected monitor
    assert.equal(DockLogic.resolveDockMonitor([sDP1, sDP2], "", "DP-1"), "");
    assert.deepEqual(DockLogic.dockScreens([sDP1, sDP2], "", "DP-1"), [sDP1, sDP2]);

    // Pinned monitor connected: stays on pinned monitor even if another monitor is focused
    assert.equal(DockLogic.resolveDockMonitor([sDP1, sDP2], "DP-1", "DP-2"), "DP-1");
    assert.deepEqual(DockLogic.dockScreens([sDP1, sDP2], "DP-1", "DP-2"), [sDP1]);

    // Pinned monitor disconnected: falls back to focused available monitor
    assert.equal(DockLogic.resolveDockMonitor([sDP2, sHDMI], "DP-1", "HDMI-A-1"), "HDMI-A-1");
    assert.deepEqual(DockLogic.dockScreens([sDP2, sHDMI], "DP-1", "HDMI-A-1"), [sHDMI]);

    // Pinned monitor disconnected and no focused monitor (transient hotplug null): falls back to first available
    assert.equal(DockLogic.resolveDockMonitor([sDP2, sHDMI], "DP-1", ""), "DP-2");
    assert.deepEqual(DockLogic.dockScreens([sDP2, sHDMI], "DP-1", ""), [sDP2]);

    // Pinned monitor reconnects: automatically returns to DP-1
    assert.equal(DockLogic.resolveDockMonitor([sDP2, sHDMI, sDP1], "DP-1", "HDMI-A-1"), "DP-1");
    assert.deepEqual(DockLogic.dockScreens([sDP2, sHDMI, sDP1], "DP-1", "HDMI-A-1"), [sDP1]);

    // Zero monitors connected: returns empty without throwing
    assert.equal(DockLogic.resolveDockMonitor([], "DP-1", "DP-1"), "");
    assert.deepEqual(DockLogic.dockScreens([], "DP-1", "DP-1"), []);
    assert.deepEqual(DockLogic.dockScreens(null, "DP-1", ""), []);
}

// ── 2. WindowMgmt monitorFor & target-screen Variants filtering ──
{
    const m0 = { id: 0, name: "DP-1", focused: false };
    const m1 = { id: 1, name: "DP-2", focused: true };

    // Explicit match by name or id
    assert.equal(WM.findMonitor([m0, m1], "DP-1"), m0);
    assert.equal(WM.findMonitor([m0, m1], 1), m1);

    // Explicit unknown/disconnected monitor returns null instead of redirecting to focused monitor
    assert.equal(WM.findMonitor([m0, m1], "HDMI-A-1"), null);
    assert.equal(WM.findMonitor([m0, m1], 99), null);

    // Omitted / empty idOrName falls back to focused, then first, then null
    assert.equal(WM.findMonitor([m0, m1], ""), m1);
    assert.equal(WM.findMonitor([m0, m1], null), m1);
    assert.equal(WM.findMonitor([m0, m1], undefined), m1);
    assert.equal(WM.findMonitor([m0], ""), m0);
    assert.equal(WM.findMonitor([], ""), null);
    assert.equal(WM.findMonitor(null, ""), null);

    // filterScreensByName filters Variants model to single target screen
    const screens = [{ name: "DP-1" }, { name: "DP-2" }, { name: "HDMI-A-1" }];
    assert.deepEqual(WM.filterScreensByName(screens, "DP-2"), [screens[1]]);
    assert.deepEqual(WM.filterScreensByName(screens, "DP-9"), []);
    assert.deepEqual(WM.filterScreensByName(screens, ""), []);
    assert.deepEqual(WM.filterScreensByName(null, "DP-1"), []);
}

// ── 3. Control Center / Menu Bar hierarchical Escape ──
{
    // CC Edit with active search query: 1) clear query -> 2) exit edit -> 3) close CC
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccEdit: true, ccQuery: "vol", ccPage: "" }), "clearCcQuery");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccEdit: true, ccQuery: "", ccPage: "" }), "exitCcEdit");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccEdit: false, ccQuery: "", ccPage: "" }), "closePop");

    // CC subpage with Wi-Fi prompt: 1) close wifiPrompt -> 2) exit subpage -> 3) close CC
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccPage: "wifi", wifiPrompt: "HomeNet" }), "closeWifiPrompt");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccPage: "wifi", wifiPrompt: "" }), "exitCcPage");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccPage: "bt" }), "exitCcPage");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccPage: "focus" }), "exitCcPage");
    assert.equal(MenuBar.popEscapeAction({ pop: "cc", ccPage: "mirroring" }), "exitCcPage");

    // Standalone Wi-Fi popover prompt
    assert.equal(MenuBar.popEscapeAction({ pop: "wifi", wifiPrompt: "Cafe" }), "closeWifiPrompt");
    assert.equal(MenuBar.popEscapeAction({ pop: "wifi", wifiPrompt: "" }), "closePop");

    // App menu & tray sub-stacks still unwind one level at a time
    assert.equal(MenuBar.popEscapeAction({ pop: "app", isMenu: true, menuSubDepth: 2 }), "popMenuSub");
    assert.equal(MenuBar.popEscapeAction({ pop: "app", isMenu: true, menuSubDepth: 0 }), "closePop");
    assert.equal(MenuBar.popEscapeAction({ pop: "tray", trayDepth: 1 }), "popTraySub");
    assert.equal(MenuBar.popEscapeAction({ pop: "tray", trayDepth: 0 }), "closePop");
}

// ── 4. SettingsWindow context-sensitive Escape ──
{
    // Priority: update dialog > search query > inline TextInput > close window
    assert.equal(SettingsNav.escapeAction({ updateDialogOpen: true, searchQuery: true, inlineEditing: true }), "closeUpdateDialog");
    assert.equal(SettingsNav.escapeAction({ updateDialogOpen: false, searchQuery: true, inlineEditing: true }), "clearSearch");
    assert.equal(SettingsNav.escapeAction({ updateDialogOpen: false, searchQuery: false, inlineEditing: true }), "blurInput");
    assert.equal(SettingsNav.escapeAction({ updateDialogOpen: false, searchQuery: false, inlineEditing: false }), "closeWindow");
    assert.equal(SettingsNav.escapeAction({}), "closeWindow");
}

// ── 5. QML wiring contracts ──
{
    const dockQml = read("MacShell/MacDock.qml");
    assert.match(dockQml, /readonly property string effectiveMonitor:/, "MacDock exposes effectiveMonitor");
    assert.match(dockQml, /DockLogic\.resolveDockMonitor\(/, "MacDock uses DockLogic.resolveDockMonitor");
    assert.match(dockQml, /DockLogic\.dockScreens\(Quickshell\.screens,\s*root\.effectiveMonitor/, "MacDock Variants uses dockScreens");

    const wmQml = read("MacShell/WindowMgmt.qml");
    assert.match(wmQml, /function monitorFor\(idOrName\)\s*\{\s*return WM\.findMonitor\(liveMonitors\(\),\s*idOrName\);/, "WindowMgmt.monitorFor delegates to WM.findMonitor");
    assert.match(wmQml, /model:\s*WM\.filterScreensByName\(Quickshell\.screens,\s*root\.snapPreviewScreen\)/, "Snap-preview Variants filters to target screen");
    assert.match(wmQml, /property string revealedScreen:\s*""/, "WindowMgmt tracks revealedScreen");
    assert.match(wmQml, /WM\.filterScreensByName\(Quickshell\.screens,\s*root\.revealedScreen\)/, "Desktop-reveal Variants filters to revealedScreen");

    const shellQml = qmlSource("ShellMain.qml");
    assert.match(shellQml, /en === "monitoradded"\s*\|\|\s*en === "monitoraddedv2"\s*\|\|\s*en === "monitorremoved"\s*\|\|\s*en === "monitorremovedv2"/, "shell.qml handles monitoradded/removed events");
    assert.match(shellQml, /sharedHub\.kickGeo\(\)/, "shell.qml triggers kickGeo on monitor hotplug");

    const barQml = ["MacBar.qml", "MacBarScreen.qml"].map((f) => qmlSource(f)).join("\n");
    const ccPanelQml = read("MacShell/ControlCenterPanel.qml");
    assert.match(barQml, /MenuBar\.popEscapeAction\(/, "MacBar.popKey delegates Escape to MenuBar.popEscapeAction");
    assert.match(ccPanelQml, /id:\s*ccQueryIn[\s\S]{0,1200}uiCtx\.ccEdit = false;\s*uiCtx\.forceActiveFocus\(\)/, "ccQueryIn Escape exits ccEdit instead of closing whole CC");

    const settingsQml = read("MacShell/SettingsWindow.qml");
    assert.doesNotMatch(settingsQml, /Shortcut\s*\{\s*sequences:\s*\[[^\]]*"Escape"/, "SettingsWindow has no global Escape Shortcut");
    assert.match(settingsQml, /Shortcut\s*\{\s*sequences:\s*\["Ctrl\+W"\]/, "SettingsWindow keeps Ctrl+W Shortcut");
    assert.match(settingsQml, /Nav\.escapeAction\(/, "SettingsWindow frame Escape delegates to Nav.escapeAction");
}

// ── Minimize target without a Dock icon on that monitor (Dock pinned elsewhere): bottom centre in logical pixels ──
{
    const shell = read("MacShell/ShellMinimizeBackend.qml").replaceAll("hubCtx.", "");
    const body = shell.slice(shell.indexOf("function dockTargetRect("), shell.indexOf("function minimizeWindow("));
    const target = new Function("dock", `${body}\nreturn dockTargetRect;`)({ iconRectFor: () => null });
    const mon = { name: "DP-2", x: 2560, y: 200, width: 1920, height: 1200, scale: 1, transform: 0 };
    assert.deepEqual(target(mon, "a", ""), { x: 3494, y: 1336, width: 52, height: 52 });
    assert.deepEqual(target({ ...mon, scale: 1.25 }, "a", ""), { x: 3302, y: 1096, width: 52, height: 52 });
    assert.deepEqual(target({ ...mon, transform: 1 }, "a", ""), { x: 3134, y: 2056, width: 52, height: 52 });
}

console.log("test_hotplug_escape.mjs: OK");
