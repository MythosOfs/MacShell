// Regression tests for Item 475: the Dock stayed pinned open (auto-hide never tucked it again).
// Root causes: a HoverHandler that missed the Wayland pointer-leave event kept `hovered` true forever,
// the one-shot hide timer was consumed while a popup/drag held the Dock open and never re-armed, and a
// right-click menu / folder stack could stay open after a click outside the Dock surface.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const DL = loadPragmaLib("MacShell/DockLogic.js", ["parseCursorPos", "pointInRect", "dockHealWanted", "dockSurfaceRect"]);

// hyprctl cursorpos output is "x, y" (sometimes with a trailing newline); anything else is unusable.
assert.deepEqual(DL.parseCursorPos("3625, 913\n"), { x: 3625, y: 913 });
assert.deepEqual(DL.parseCursorPos("-12,0"), { x: -12, y: 0 });
assert.equal(DL.parseCursorPos(""), null);
assert.equal(DL.parseCursorPos("no position"), null);

// Rect hit test in global layout pixels, inclusive edges, optional pad.
const rect = { x: 2560, y: 1256, w: 2560, h: 184 };
assert.equal(DL.pointInRect(3625, 1400, rect), true);
assert.equal(DL.pointInRect(2560, 1256, rect), true, "top-left edge is inside");
assert.equal(DL.pointInRect(5119, 1439, rect), true, "bottom-right edge is inside");
assert.equal(DL.pointInRect(2559, 1400, rect), false, "one px left is outside");
assert.equal(DL.pointInRect(3625, 1255, rect), false, "one px above is outside");
assert.equal(DL.pointInRect(3625, 1441, rect), false, "below the screen is outside");
assert.equal(DL.pointInRect(2559, 1400, rect, 4), true, "pad extends the hit box");
assert.equal(DL.pointInRect(0, 0, null), false);

// Heal rect per Dock position: bottom is anchored to the bottom edge, left to the left edge, right to the
// right edge (the bug: a right Dock used mon.x instead of mon.x + mon.width - surfaceW).
const mon = { x: 2560, y: 0, width: 2560, height: 1440 };
assert.deepEqual(DL.dockSurfaceRect(mon, 2560, 184, "bottom", 28),
    { x: 2560, y: 1256, w: 2560, h: 184 }, "bottom: full width, bottom edge");
assert.deepEqual(DL.dockSurfaceRect(mon, 69, 1440, "left", 28),
    { x: 2560, y: 28, w: 69, h: 1440 }, "left: left edge, below the bar");
assert.deepEqual(DL.dockSurfaceRect(mon, 69, 1440, "right", 28),
    { x: 2560 + 2560 - 69, y: 28, w: 69, h: 1440 }, "right: right edge, below the bar");
assert.deepEqual(DL.dockSurfaceRect(mon, 69, 484, "RIGHT", 0),
    { x: 2560 + 2560 - 69, y: 0, w: 69, h: 484 }, "case-insensitive; popup grows the surface width");
assert.deepEqual(DL.dockSurfaceRect(mon, 100, 50, "invalid", 28),
    DL.dockSurfaceRect(mon, 100, 50, "bottom", 28), "unknown position falls back to bottom");
assert.deepEqual(DL.dockSurfaceRect(null, 100, 50, "bottom"),
    { x: 0, y: -50, w: 100, h: 50 }, "missing monitor is defensive, not a crash");

// Reconciliation only runs while the Dock is held open by hover/popup state, never during a real drag/tear,
// and never while the Dock is tucked (that is the zero-idle-CPU guarantee).
assert.equal(DL.dockHealWanted({ revealed: false, menuOpen: false, stackOpen: false }), false);
assert.equal(DL.dockHealWanted({ revealed: true }), true);
assert.equal(DL.dockHealWanted({ menuOpen: true }), true);
assert.equal(DL.dockHealWanted({ stackOpen: true }), true);
assert.equal(DL.dockHealWanted({ revealed: true, dragging: true }), false);
assert.equal(DL.dockHealWanted({ revealed: true, tearing: true }), false);
assert.equal(DL.dockHealWanted(null), false);

// ── static wiring in MacDock.qml ──
const dockQml = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
const occurrences = (needle) => dockQml.split(needle).length - 1;

// The heal uses the compositor's real cursor position, and its timer only runs while healWanted is true.
assert.ok(dockQml.includes('command: ["hyprctl", "cursorpos"]'), "heal must read the real cursor position");
assert.ok(dockQml.includes("running: root.healWanted"), "heal timer must be gated on healWanted (no idle poll)");
assert.ok(dockQml.includes("DockLogic.parseCursorPos(text)"), "cursor output must be parsed defensively");
assert.ok(dockQml.includes("DockLogic.pointInRect(cx, cy, r, 0)"), "heal must compare against the real surface rect");
assert.ok(dockQml.includes("DockLogic.dockSurfaceRect(win.modelData, win.width, win.height, root.dockPosition, win.margins.top)"),
    "heal rect must follow the Dock position (bottom/left/right), never a hard-coded x");
assert.ok(dockQml.includes("DockLogic.dockHealWanted("), "heal gate must come from DockLogic");

// A stale hover is reconciled: outside the surface drops `revealed`, the context menu and the folder stack.
assert.ok(/function healFromCursor[\s\S]*?ui\.revealed = false;[\s\S]*?if \(ui\.menuOpen\) ui\.menuItem = null;[\s\S]*?if \(ui\.stackOpen\) root\.closeFolderStack\(\);/.test(dockQml),
    "healFromCursor must drop every latch left by a swallowed leave event");
assert.ok(dockQml.includes("if (ui.dragging || ui.tearing) return;"), "heal must never fight a real drag/tear");
// hideMode "never" keeps the Dock visible: the heal must not dismiss a popup just because the pointer moved away.
assert.ok(dockQml.includes('running: root.healWanted && root.hideMode !== "never"'),
    "the heal timer must not run at all when the Dock never auto-hides");
assert.ok(/if \(root\.hideMode !== "never"\) \{[\s\S]*?if \(ui\.menuOpen\) ui\.menuItem = null;[\s\S]*?if \(ui\.stackOpen\) root\.closeFolderStack\(\);/.test(dockQml),
    "popup dismissal must be gated on hideMode never");
// A hold stops the hide timer instead of letting it fire behind an open popup.
assert.ok(/onHoldOpenChanged:[\s\S]*?if \(holdOpen\) \{ hideTimer\.stop\(\); return; \}/.test(dockQml),
    "starting a hold must stop the hide timer");

// The one-shot hide timer is re-armed when the last hold (popup/drag/tear) ends.
assert.ok(dockQml.includes("readonly property bool holdOpen: ui.dragging || ui.tearing || ui.menuOpen || ui.stackOpen"));
assert.ok(/onHoldOpenChanged:[\s\S]*?if \(holdOpen\) \{ hideTimer\.stop\(\); return; \}[\s\S]*?hideTimer\.restart\(\);/.test(dockQml),
    "ending the last hold must re-arm the hide timer");
assert.ok(dockQml.includes("onTriggered: if (!ui.dragging && !ui.tearing) ui.revealed = false"),
    "the hide timer must not be consumed by a drag/tear guard without a re-arm");

// Pointer motion inside the surface always keeps the Dock open (recovers a lost enter event).
assert.ok(/onPointChanged:[\s\S]*?if \(!ui\.revealed\) \{ hideTimer\.stop\(\); ui\.revealed = true; \}/.test(dockQml),
    "a real pointer position inside the surface must reveal the Dock");

// Exactly one cursor process, at the root, shared by every screen's Dock surface.
assert.equal(occurrences('command: ["hyprctl", "cursorpos"]'), 1, "one shared cursor check, not one per screen");
