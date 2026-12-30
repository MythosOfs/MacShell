// Unit tests for Roadmap #5 (Grouped Notifications, Widgets Sidebar, Multi-Monitor Widgets, Desktop Stacks, Quick Look).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const DW = loadPragmaLib("MacShell/DesktopWidgets.js", [
    "groupNotifications", "widgetMatchesScreen", "stackCategoryFor", "buildDesktopStacks"
]);

// Grouped / stacked notifications
const notifs = [
    { nid: 10, app: "Discord" },
    { nid: 9, app: "Slack" },
    { nid: 8, app: "discord" },
    { nid: 7, app: "Discord" }
];
const collapsed = DW.groupNotifications(notifs, {});
assert.equal(collapsed.visibleIds[10], true);
assert.equal(collapsed.visibleIds[9], true);
assert.equal(collapsed.visibleIds[8], undefined);
assert.equal(collapsed.extraCounts[10].total, 3);
assert.equal(collapsed.extraCounts[10].hidden, 2);

const expanded = DW.groupNotifications(notifs, { discord: true });
assert.equal(expanded.visibleIds[8], true);
assert.equal(expanded.visibleIds[7], true);
assert.equal(expanded.extraCounts[10].hidden, 0);

// The card being answered stays when a newer message of its app arrives, and is not counted as folded away
const answering = DW.groupNotifications(notifs, {}, 8);
assert.equal(answering.visibleIds[8], true);
assert.equal(answering.visibleIds[7], undefined);
assert.equal(answering.extraCounts[10].hidden, 1);

// Multi-monitor widget matching
assert.equal(DW.widgetMatchesScreen("", "DP-1", "DP-1"), true);
assert.equal(DW.widgetMatchesScreen("", "HDMI-1", "DP-1"), false);
assert.equal(DW.widgetMatchesScreen("HDMI-1", "HDMI-1", "DP-1"), true);

// Desktop Stacks (kind & date)
const now = 1_700_000_000_000;
const files = [
    { name: "a.png", path: "/d/a.png", isDir: false, mtime: now - 1000 },
    { name: "b.jpg", path: "/d/b.jpg", isDir: false, mtime: now - 2000 },
    { name: "notes.md", path: "/d/notes.md", isDir: false, mtime: now - 10 * 86400000 }
];
const byKind = DW.buildDesktopStacks(files, true, "kind", now);
assert.equal(byKind.length, 2);
const imgStack = byKind.find(x => x.isStack && x.stackName === "Images");
assert.ok(imgStack && imgStack.stackCount === 2);

const byDate = DW.buildDesktopStacks(files, true, "date", now);
const todayStack = byDate.find(x => x.isStack && x.stackName === "Today");
assert.ok(todayStack && todayStack.stackCount === 2);
assert.equal(DW.buildDesktopStacks(files, false, "kind", now).length, 3);

// Static wiring checks
const bar = ["MacBar", "MacBarScreen", "NotifCenterPanel", "SpotlightPanel"].map((f) => readFileSync(new URL(`../MacShell/${f}.qml`, import.meta.url), "utf8")).join("\n");
assert.ok(bar.includes("notifGroupState") && bar.includes("grpStackPill"), "Grouped notifications missing");
assert.ok(bar.includes("notifWidgetsStrip") && bar.includes("sidebarWidgets"), "Combined widgets sidebar missing");

const widgets = readFileSync(new URL("../MacShell/MacWidgets.qml", import.meta.url), "utf8");
assert.ok(widgets.includes("? Quickshell.screens : []") && widgets.includes("widgetMatchesScreen"), "Multi-monitor widgets missing");
{
    const fnAt = widgets.indexOf("function setImageSource(");
    assert.ok(fnAt >= 0, "MacWidgets.qml missing setImageSource");
    const open = widgets.indexOf("{", fnAt) + 1;
    let end = open;
    for (let d = 1; d > 0; end++) d += widgets[end] === "{" ? 1 : widgets[end] === "}" ? -1 : 0;
    const setImageSource = new Function("wmodel", "scheduleSave", "id", "src", widgets.slice(open, end - 1));
    const items = [{ wid: "w1", wsrc: "" }, { wid: "w2", wsrc: "/old.png" }];
    let saved = 0;
    const wmodel = {
        get count() { return items.length; },
        get(i) { return items[i]; },
        setProperty(i, k, v) { items[i][k] = v; },
    };
    setImageSource(wmodel, () => { saved++; }, "w2", "/new.png");
    assert.equal(items[0].wsrc, "");
    assert.equal(items[1].wsrc, "/new.png");
    assert.equal(saved, 1);
    assert.ok(!/\bsetSource\s*\(/.test(widgets), "MacWidgets.qml should use setImageSource, not Loader-colliding setSource");
}

const desk = readFileSync(new URL("../MacShell/Desktop.qml", import.meta.url), "utf8");
assert.ok(desk.includes("buildDesktopStacks") && desk.includes("deskStackPop"), "Desktop Stacks missing");
assert.ok(desk.includes("Keys.onSpacePressed") && desk.includes("quickLook"), "Desktop Space Quick Look missing");

// MAC-001: Notification Center is owned by the screen that opened it, so another screen's popover close cannot clear it
assert.ok(bar.includes("property string notifScreen"), "notifOpen owner screen missing");
assert.ok(/if \(pop === "notif"\) \{ barRef\.notifScreen = win\.modelData\.name; barRef\.notifOpen = true; \}/.test(bar),
    "notifOpen must be opened only by the owning screen");
assert.ok(bar.includes('else if (barRef.notifScreen === win.modelData.name) { barRef.notifScreen = ""; barRef.notifOpen = false; }'),
    "notifOpen must be closed only by the owning screen");

// MAC-002: a clipboard-row drag that vanishes mid-flight must stop the ghost (cancel + destruction)
assert.ok(/onCanceled: if \(dragged\) \{ dragged = false; clipGhost\.drop\(false\); \}/.test(bar),
    "clipboard drag MouseArea missing onCanceled ghost drop");
assert.ok(/Component\.onDestruction: if \(dragged\) clipGhost\.drop\(false\)/.test(bar),
    "clipboard drag MouseArea missing Component.onDestruction ghost drop");

const shell = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");
assert.ok(shell.includes("QuickLook") && shell.includes('target: "quicklook"'), "QuickLook shell wiring missing");

console.log("ok");
