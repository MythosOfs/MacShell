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

const DL = loadPragmaLib("MacShell/DockLogic.js", ["parseCursorPos", "pointInRect", "dockHealWanted", "dockSurfaceRect", "dockBarRect", "dockHoldsOpen"]);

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

// The visible bar band is smaller than the PanelWindow surface on a bottom Dock: the headroom reserved for icon
// magnification sits ABOVE the bar, so a pointer resting there must not keep the Dock open.
const monBar = { x: 0, y: 0, width: 2560, height: 1440 };
const bar = DL.dockBarRect(monBar, 800, 71, "bottom", 0, 6);
assert.deepEqual(bar, { x: 880, y: 1363, w: 800, h: 77 }, "bottom bar: centered, sitting on the screen edge");
const surface = DL.dockSurfaceRect(monBar, 2560, 184, "bottom", 0);
assert.ok(bar.y > surface.y, "bar starts below the empty magnification headroom of the surface");
assert.equal(DL.pointInRect(1200, 1256, bar, 6), false, "cursor at the top edge of the expanded surface is NOT over the bar");
assert.equal(DL.pointInRect(1200, 1370, bar, 6), true, "cursor over the bar strip keeps the Dock open");
// Vertical Dock: the bar is a strip at the given edge, vertically centred between the top margin and the bottom.
assert.deepEqual(DL.dockBarRect({ x: 0, y: 0, width: 1000, height: 800 }, 60, 500, "left", 28, 6),
    { x: 0, y: 164, w: 66, h: 500 }, "left bar: at the left edge, below the top margin");
assert.deepEqual(DL.dockBarRect({ x: 0, y: 0, width: 1000, height: 800 }, 60, 500, "right", 28, 6),
    { x: 934, y: 164, w: 66, h: 500 }, "right bar: at the right edge");
assert.deepEqual(DL.dockBarRect({ x: 0, y: 0, width: 1000, height: 800 }, 60, 500, "invalid", 0, 0),
    DL.dockBarRect({ x: 0, y: 0, width: 1000, height: 800 }, 60, 500, "bottom", 0, 0), "unknown position falls back to bottom");
assert.deepEqual(DL.dockBarRect(null, 60, 50, "bottom", 0, 0),
    { x: -30, y: -50, w: 60, h: 50 }, "missing monitor is defensive, not a crash");

// Reconciliation only runs while the Dock is held open by hover/popup state, never during a real drag/tear,
// and never while the Dock is tucked (that is the zero-idle-CPU guarantee).
assert.equal(DL.dockHealWanted({ revealed: false, menuOpen: false, stackOpen: false }), false);
assert.equal(DL.dockHealWanted({ revealed: true }), true);
assert.equal(DL.dockHealWanted({ menuOpen: true }), true);
assert.equal(DL.dockHealWanted({ stackOpen: true }), true);
assert.equal(DL.dockHealWanted({ revealed: true, dragging: true }), false);
assert.equal(DL.dockHealWanted({ revealed: true, tearing: true }), false);
assert.equal(DL.dockHealWanted(null), false);

// ── Item 506 multi-monitor edge cases: one cursor, three independent Dock surfaces ──
// Real three-monitor layout from the bug report: DP-3/DP-1/DP-2 side by side, bottom Dock 184 px surface with a
// 69 px visible bar + 6 px margin, so the bar band starts at y=1365 and the headroom spans 1256..1364.
const mons = [
    { x: 0, y: 0, width: 2560, height: 1440, name: "DP-3" },
    { x: 2560, y: 0, width: 2560, height: 1440, name: "DP-1" },
    { x: 5120, y: 0, width: 2560, height: 1440, name: "DP-2" },
];
const dockState = { position: "bottom", marginTop: 0, margin: 6, barW: 800, barH: 69, magReach: 52 * 0.7 + 12, surfaceW: 2560, surfaceH: 184, popupOpen: false, barPad: 6 };
const keep = (cx, cy, state = dockState) => mons.map((m) => DL.dockHoldsOpen(m, cx, cy, state));
assert.deepEqual(keep(1200, 1400), [true, false, false], "a cursor over DP-3's bar keeps only DP-3 open");
assert.deepEqual(keep(3820, 1400), [false, true, false], "a cursor over DP-1's bar keeps only DP-1 open");
assert.deepEqual(keep(6320, 1400), [false, false, true], "a cursor over DP-2's bar keeps only DP-2 open");
// The exact live DP-3 stuck point: the top edge of the expanded surface (empty magnification headroom).
assert.deepEqual(keep(1717, 1256), [false, false, false], "headroom at the surface top edge keeps no Dock open");
// A pointer resting on a magnified icon above the bar (Magnification 1.7 over iconSize 52, the bar top is y=1365) is
// inside the active magnification zone (reach 48.4 px + 6 px pad) and must keep the Dock open.
assert.deepEqual(keep(1200, 1330), [true, false, false], "a magnified icon above the bar keeps its Dock open");
assert.deepEqual(keep(1200, 1320), [true, false, false], "the top of the magnification zone still counts");
assert.deepEqual(keep(1200, 1300), [false, false, false], "above the magnification zone is empty headroom");
assert.equal(DL.dockBarRect(monBar, 800, 69, "bottom", 0, 6, 52 * 0.7 + 12).y, 1365 - (52 * 0.7 + 12),
    "bottom bar grows up into the magnification zone, not to the surface top");
// Crossing a monitor edge must not leave the old monitor latched: only the new one is inside its own bar.
assert.deepEqual(keep(3440, 1400), [false, true, false], "cursor at DP-1's bar start belongs to DP-1 only");
// A swallowed leave on one screen while the cursor is elsewhere: every non-cursor Dock must be droppable.
assert.deepEqual(keep(3820, 900), [false, false, false], "cursor above all bars keeps no Dock open");
// A popup legitimately reaches above the bar; while it is open the full popup surface also counts, and only for its screen.
const popupState = { ...dockState, surfaceH: 484, popupOpen: true };
assert.deepEqual(keep(1200, 1100, popupState), [true, false, false], "an open popup keeps its own Dock open above the bar");
assert.deepEqual(keep(1200, 1100), [false, false, false], "without a popup the same point must not pin the Dock");
// A shrinking/tucked surface does not change the bar test (the bar stays at the screen edge), so a stale hover heals.
const shrunkState = { ...dockState, surfaceW: 2560, surfaceH: 4 };
assert.deepEqual(keep(1200, 1400, shrunkState), [true, false, false], "tucked surface: cursor on the bar still counts");
assert.deepEqual(keep(1717, 1256, shrunkState), [false, false, false], "tucked surface: headroom point is outside");

// ── static wiring in MacDock.qml ──
const dockQml = readFileSync(new URL("../MacShell/MacDock.qml", import.meta.url), "utf8");
const occurrences = (needle) => dockQml.split(needle).length - 1;

// The heal uses the compositor's real cursor position, and its timer only runs while healWanted is true.
assert.ok(dockQml.includes('command: ["hyprctl", "cursorpos"]'), "heal must read the real cursor position");
assert.ok(dockQml.includes("running: root.healWanted"), "heal timer must be gated on healWanted (no idle poll)");
assert.ok(dockQml.includes("DockLogic.parseCursorPos(text)"), "cursor output must be parsed defensively");
assert.ok(dockQml.includes("DockLogic.dockHoldsOpen(win.modelData, cx, cy, {"),
    "heal must use the shared per-screen hold-open decision");
assert.ok(dockQml.includes("barH: dock.height * dock.scale,"), "hover heal must use the visible bar height");
assert.ok(dockQml.includes("magReach: root.iconSize * (root.effMag - 1) + 12,"),
    "hover heal must include the active magnification zone above the bar");
assert.ok(dockQml.includes("popupOpen: ui.menuOpen || ui.stackOpen,"), "popup heal must still count the full popup surface");
assert.ok(dockQml.includes("surfaceW: win.width,") && dockQml.includes("surfaceH: win.height,"),
    "popup heal must use the real popup surface size");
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

// ── Item 506: the heal timer never ran at all ──
// `trashProbes` used to be mutated in place and then re-assigned to the same object. QML does not emit a change for an
// identical var value, so `root.healWanted` was evaluated once (on the empty map) and stayed false forever: the heal timer
// was never armed, and a swallowed leave on any monitor left its Dock pinned open. Registration must replace the map.
// Registration copies the map; destruction goes through DockLogic.dropProbes, which always returns a fresh object
// (covered in test_dock_dead_probe.mjs, Item 525).
assert.equal(occurrences("for (var k in root.trashProbes) m[k] = root.trashProbes[k];"), 1,
    "registration must copy the probe map into a fresh object, never mutate it in place");
assert.equal(occurrences("Component.onDestruction: root.trashProbes = DockLogic.dropProbes(root.trashProbes, ui)"), 1,
    "destruction must publish a fresh map without this probe");
assert.ok(!/var m = root\.trashProbes;\s*m\[/.test(dockQml),
    "mutating the live probe map in place leaves the heal binding disarmed");
assert.ok(/Component\.onCompleted:[\s\S]*?root\.trashProbes = m;/.test(dockQml), "a new surface must publish a new map");

// A manual recovery path exists (safe for a running instance once the shell is restarted on this build).
const shellQml = readFileSync(new URL("../MacShell/ShellMain.qml", import.meta.url), "utf8");
assert.ok(/function unstick\(\): void \{ macDock\.unstickDocks\(\); \}/.test(shellQml),
    "ipc dock unstick must reconcile the real cursor on demand");
assert.ok(/function reset\(\): void \{ macDock\.resetDockLatches\(\); \}/.test(shellQml),
    "ipc dock reset must be able to drop every latch as a last resort");
assert.ok(dockQml.includes("function unstickDocks() { cursorProc.running = true; }"),
    "unstick must reuse the shared cursor check");
