// Unit tests for Roadmap #3 (Dock Folders/Stacks, Left/Right positioning, Badges, Recent Apps, Drag & Drop).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const DL = loadPragmaLib("MacShell/DockLogic.js", [
    "normalizePosition", "isVerticalPosition", "expandHome", "folderBaseName",
    "normalizeFolders", "updateRecentApps", "badgeCountFor", "formatBadgeText",
    "buildOpenFilesArgs", "parseFolderListing", "computeBusyMonitors"
]);

// Position helpers
assert.equal(DL.normalizePosition("left"), "left");
assert.equal(DL.normalizePosition("RIGHT"), "right");
assert.equal(DL.normalizePosition("invalid"), "bottom");
assert.equal(DL.isVerticalPosition("left"), true);
assert.equal(DL.isVerticalPosition("right"), true);
assert.equal(DL.isVerticalPosition("bottom"), false);

// Folder stacks
const folders = DL.normalizeFolders([
    { path: "~/Downloads", view: "fan" },
    "~/Documents",
    { path: "/home/u/Downloads", view: "grid" } // duplicate after expansion
], "/home/u");
assert.equal(folders.length, 2);
assert.equal(folders[0].path, "/home/u/Downloads");
assert.equal(folders[0].name, "Downloads");
assert.equal(folders[1].path, "/home/u/Documents");

const listing = DL.parseFolderListing("1700.0\tf\tphoto.png\n1600.0\td\tSub\n1500.0\tf\t.hidden\n", "/home/u/Downloads");
assert.equal(listing.length, 2);
assert.equal(listing[0].isImage, true);
assert.equal(listing[1].isDir, true);

// Folder stack: every file goes from the Dock icon (p = 0) straight up to its place (p = 1)
const stackQml = readFileSync(new URL("../MacShell/DockStackPopover.qml", import.meta.url), "utf8");
const fanExpr = (re) => re.exec(stackQml)[1].replace(/\/\/.*/, "");
const fanRow = new Function("row", "p", `const stackPop = { originX: 268, originY: 520, fanCx: 270, fanPitch: 54, height: 472 };
    const height = 54, isHead = false, restY = ${fanExpr(/property real restY: (.*)/)};
    return { x: 0 + ${fanExpr(/\n {36}x: (.*)/)}, y: ${fanExpr(/\n {36}y: (.*)/)}, opacity: ${fanExpr(/\n {36}opacity: (.*)/)} };`);
const fanRows = [0, 1, 2, 3, 4, 5, 6, 7];
assert.deepEqual(fanRows.map((r) => fanRow(r, 1).x), fanRows.map(() => 0), "the open stack is one straight column");
assert.deepEqual(fanRows.map((r) => fanRow(r, 1).y), fanRows.map((r) => 472 - 54 * (r + 1)), "the newest file stands at the bottom, evenly spaced");
assert.deepEqual(fanRow(5, 0), { x: -2, y: 493, opacity: 0 }, "a closed stack lies invisible on the Dock icon");
assert.ok(fanRow(5, 0.5).y < fanRow(5, 0.2).y, "a file rises while the stack opens");
assert.equal(fanRow(5, 0.5).opacity, 1, "the files are solid on their way");

// Recent apps
const rec = DL.updateRecentApps(["gimp", "vlc", "code"], ["firefox", "pinnedapp"], { pinnedapp: true }, { code: true }, 3);
assert.deepEqual(rec, ["firefox", "gimp", "vlc"]);

// Notification badges
assert.equal(DL.badgeCountFor({ kind: "app", key: "discord", appId: "discord", name: "Discord" }, { discord: 5 }, {}), 5);
assert.equal(DL.badgeCountFor({ kind: "app", key: "discord", appId: "discord", name: "Discord" }, { discord: 2 }, { discord: 9 }), 9);
assert.equal(DL.badgeCountFor({ kind: "app", key: "__trash", special: "trash" }, { trash: 3 }, {}), 0);
assert.equal(DL.formatBadgeText(0), "");
assert.equal(DL.formatBadgeText(7), "7");
assert.equal(DL.formatBadgeText(120), "99+");

// Open dropped files as a plain argv (MAC-036: no join + sh -c, field codes replaced by the paths)
const args = DL.buildOpenFilesArgs(["code", "--reuse-window"], ["file:///tmp/my%20file.txt", "/tmp/b.md"]);
assert.deepEqual(args, ["code", "--reuse-window", "/tmp/my file.txt", "/tmp/b.md"]);
assert.deepEqual(DL.buildOpenFilesArgs(["wine", "C:\\Program Files\\a.exe", "%F"], ["/tmp/x y.txt"]),
    ["wine", "C:\\Program Files\\a.exe", "/tmp/x y.txt"]);
assert.deepEqual(DL.buildOpenFilesArgs(["app", "%U", "--tail", "%i"], ["/a", "/b"]), ["app", "/a", "/b", "--tail"]);
assert.deepEqual(DL.buildOpenFilesArgs(["sh", "-c", 'exec app "$@" # note', "dummy"], ["/tmp/$(x);y"]),
    ["sh", "-c", 'exec app "$@" # note', "dummy", "/tmp/$(x);y"]);
assert.deepEqual(DL.buildOpenFilesArgs(["env", "VAR=a b", "app"], ["/f"]), ["env", "VAR=a b", "app", "/f"]);
assert.deepEqual(DL.buildOpenFilesArgs([], ["/f"]), ["xdg-open", "/f"]);
assert.equal(DL.buildOpenFilesArgs(["code", "%F"], []), null);

// Static wiring & perf guards
// M27-B2a: smart hide counts floating windows that reach into the Dock zone (monitor-local rect, offset by the monitor's x/y)
{
    const mons = [
        { id: 0, name: "DP-1", x: 1920, y: 0, activeWorkspace: { id: 1 }, specialWorkspace: { id: 0 } },
        { id: 1, name: "HDMI-A-1", x: 0, y: 0, activeWorkspace: { id: 2 }, specialWorkspace: { id: -98 } }
    ];
    const rects = { "DP-1": { x: 660, y: 994, w: 600, h: 86 } };   // 1920x1080, bottom Dock 600 px wide
    const win = (o) => Object.assign({ mapped: true, hidden: false, floating: true, monitor: 0, workspace: { id: 1 } }, o);
    const overDock = win({ at: [1920 + 700, 600], size: [400, 420] });          // bottom edge at 1020 > 994 - pad
    const high = win({ at: [1920 + 700, 100], size: [400, 300] });              // ends at 400, far above the Dock
    const nearDock = win({ at: [1920 + 700, 600], size: [400, 390] });          // ends at 990: inside the 8 px pad
    const beside = win({ at: [1920 + 0, 700], size: [300, 380] });              // bottom-left corner, left of the Dock
    const tiled = win({ floating: false, at: [1920, 0], size: [1920, 900] });
    const special = win({ monitor: 1, workspace: { id: -98 }, at: [0, 0], size: [1920, 1080] });
    assert.deepEqual(DL.computeBusyMonitors(mons, [overDock], rects), { "DP-1": true }, "floating over Dock zone -> busy");
    assert.deepEqual(DL.computeBusyMonitors(mons, [nearDock], rects), { "DP-1": true }, "floating within pad -> busy");
    assert.deepEqual(DL.computeBusyMonitors(mons, [high], rects), {}, "floating far above -> not busy");
    assert.deepEqual(DL.computeBusyMonitors(mons, [beside], rects), {}, "floating beside the Dock -> not busy");
    assert.deepEqual(DL.computeBusyMonitors(mons, [win({ at: [700, 600], size: [400, 420] })], rects), {},
        "monitor offset applies (same local rect on x=0 is a different place)");
    assert.deepEqual(DL.computeBusyMonitors(mons, [win({ at: [2620, 600], size: [400, 420], mapped: false })], rects), {}, "unmapped -> ignored");
    assert.deepEqual(DL.computeBusyMonitors(mons, [win({ at: [2620, 600], size: [400, 420], workspace: { id: 5 } })], rects), {},
        "inactive workspace -> ignored");
    assert.deepEqual(DL.computeBusyMonitors(mons, [tiled], rects), { "DP-1": true }, "tiled -> busy as before");
    assert.deepEqual(DL.computeBusyMonitors(mons, [special], rects), {}, "no Dock rect for that monitor -> floating ignored");
    assert.deepEqual(DL.computeBusyMonitors(mons, [overDock, tiled, special]), { "DP-1": true }, "no dockRects -> old behaviour");
    assert.deepEqual(DL.computeBusyMonitors(mons, [overDock, special]), {}, "no dockRects -> floating ignored as before");
    assert.deepEqual(DL.computeBusyMonitors(mons, [win({ floating: false, monitor: 1, workspace: { id: -98 } })]), { "HDMI-A-1": true },
        "no dockRects -> open special workspace still counts");
}

const dockQml = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
assert.ok(dockQml.includes("dockPosition") && dockQml.includes("isVertical"), "Vertical Dock positioning missing");
assert.ok(dockQml.includes("stackPopLoader") && dockQml.includes("DockStackPopover.qml"), "Dock Folder Stacks missing");
assert.ok(dockQml.includes("badgePill") && dockQml.includes("badgeCountFor"), "Dock notification badges missing");
assert.ok(dockQml.includes("recentApps") && dockQml.includes("sep:recent"), "Recent Apps section missing");
assert.ok(dockQml.includes("DropArea") && dockQml.includes("dropFilesOnApp"), "Dock Drag & Drop missing");
assert.ok(dockQml.includes("live: menu.visible && root.liquidActive"), "Dock menu glass must be gated on menu.visible");
// MAC-005: the Dock's PanelWindow pool (glass + captures) must only build for screens the Dock is pinned to
// (resolved via effectiveMonitor so a disconnected pinned monitor falls back instead of hiding the Dock everywhere)
assert.ok(dockQml.includes('DockLogic.dockScreens(Quickshell.screens, root.effectiveMonitor, "")'),
    "Dock Variants must filter screens by root.effectiveMonitor");

// M27-B2b: the Dock follows the menu bar's reduceTransparency
assert.ok(dockQml.includes('glassState === "ready" && !(bar && bar.gaming) && !(bar && bar.reduceTransparency)'),
    "Dock glass must turn off with bar.reduceTransparency");
assert.equal(dockQml.split("!(bar && bar.reduceTransparency)").length - 1, 2, "liquidActive and settingsGlass both gated");

const deskQml = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
assert.ok(deskQml.includes("appDropHit") && deskQml.includes("dropFilesOnApp"), "Desktop -> Dock app drop wiring missing");

console.log("ok");
