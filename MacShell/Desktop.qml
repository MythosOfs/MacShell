// Desktop — the files, folders and apps sitting on your desktop, exactly as macOS shows them.
//
// Everything in the XDG Desktop directory appears here. Click to select (Ctrl / Shift-click adds, drag on empty desktop for a
// selection rectangle), drag to move one or many icons (positions live in ~/.config/macshell/desktop.json), double-click to open,
// drop one icon onto another to make a folder, drop onto a folder to move into it, right-click for the menu.
// Any folder can be linked onto the desktop (right-click → Add Folder to Desktop…), and folders can be given a colour.
//
// All pointer handling is in ONE MouseArea per screen that hit-tests the icon grid; DesktopIcon.qml only draws.
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall
import "EmojiData.js" as EmojiData
import "DesktopWidgets.js" as DesktopWidgets

Scope {
    id: root
    property var hub: null
    readonly property var dock: hub ? hub.dock : null
    readonly property var bar: hub ? hub.bar : null
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property string dangerLight: "#B3140A"     // red text on the light glass (the dark theme's reds are too pale there)
    readonly property int iconSize: dock ? Math.max(32, Math.min(128, Math.round(dock.desktopIconSize || 48))) : 48
    readonly property string home: Quickshell.env("HOME")
    function mapFromJson(text) {
        var o = null;
        try { o = JSON.parse(text); } catch (e) {}
        return o && typeof o === "object" && !Array.isArray(o) ? o : {};
    }
    property string xdgDesktop: ""
    readonly property string dir: xdgDesktop !== "" ? xdgDesktop : home + "/Desktop"
    onDirChanged: { rawItems = []; lastScanText = ""; scan(); }

    // the icons only (folder scan, watcher, folder SVGs): the right-click menu works without them
    readonly property bool enabled: dock ? dock.desktopIcons : true

    onXdgDesktopChanged: {
        root.lastScanText = "";
        if (root.deskWatchReady) root.deskWatchReady = false;
    }
    onEnabledChanged: {
        if (enabled) { if (deskWatchReady) scan(); return; }
        scanSeq++;                          // a scan still running must not bring the icons back
        scanPending = false;
        lastScanText = "";
        activeStack = null;
        rawItems = [];
    }
    property var rawItems: []               // ungrouped files on Desktop
    property bool useStacks: false          // macOS Desktop Stacks
    property string stackGroupBy: "kind"    // "kind" | "date"
    property var activeStack: null          // expanded stack object { stackName, stackItems }
    property string activeStackScreen: ""   // the monitor it was opened on
    function openStack(it, screenName) { activeStackScreen = screenName; activeStack = it; }
    readonly property var items: DesktopWidgets.buildDesktopStacks(rawItems, useStacks, stackGroupBy, stackNow)
    // the "now" that date stacks sort by (a bare Date.now() in the binding never re-evaluated): moved on only when a file
    // crosses its 24 h / 7 day line, so the stacks regroup on their own without rebuilding the layout every tick.
    // stackNextChange 0 = refresh at the next stackTick() (stacks were off or not by date).
    property real stackNow: Date.now()
    property real stackNextChange: 0
    function stackTick() {
        var now = Date.now(), next = Infinity;
        if (now >= stackNextChange) stackNow = now;
        if (!useStacks || stackGroupBy !== "date") { stackNextChange = 0; stackClock.stop(); return; }
        for (var i = 0; i < rawItems.length; i++) {
            var m = Number(rawItems[i].mtime || 0);
            if (m <= 0) continue;
            m = m < 1e12 ? m * 1000 : m;
            if (m + 86400000 > stackNow) next = Math.min(next, m + 86400000);
            else if (m + 7 * 86400000 > stackNow) next = Math.min(next, m + 7 * 86400000);
        }
        stackNextChange = next;
        if (next === Infinity) { stackClock.stop(); return; }
        // capped at an hour: the monotonic timer stands still during suspend, the wall clock does not
        stackClock.interval = Math.max(1000, Math.min(3600000, next - now + 1000));
        stackClock.restart();
    }
    Timer { id: stackClock; onTriggered: root.stackTick() }
    onUseStacksChanged: stackTick()
    onStackGroupByChanged: stackTick()
    FileView {
        id: stackFile
        path: root.home + "/.config/macshell/desktop-stacks.json"
        blockWrites: true
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.loadStacks(text())
    }
    function loadStacks(text) {
        var s = null;
        try { s = JSON.parse(text); } catch (e) {}
        useStacks = !!s && s.useStacks === true;
        stackGroupBy = s && s.groupBy === "date" ? "date" : "kind";
    }
    function setStacks(use, groupBy) {
        useStacks = use; stackGroupBy = groupBy; activeStack = null;
        stackFile.setText(JSON.stringify({ useStacks: use, groupBy: groupBy }));
    }
    property var places: ({})               // "screen::name" → { x, y }
    property bool anySheetOpen: false
    property bool desktopMenuOpen: false
    property var menuOwner: null           // the screen menu (dctx) that opened last: only one is open at a time
    property bool dragActive: false
    readonly property bool hasHyprHub: !!(hub && hub.hyprRawEvent)
    property var pendingMenu: null
    Timer {
        id: pendingMenuT
        interval: 1000
        onTriggered: if (root.pendingMenu !== null) { root.pendingMenu = null; root.desktopMenuOpen = false; }
    }
    function openMenuAt(screenName, it, mx, my) {
        pendingMenu = { screen: screenName, item: it, x: mx, y: my };
        desktopMenuOpen = true;
        pendingMenuT.restart();
    }
    function takePendingMenu(screenName) {
        if (root.pendingMenu === null || root.pendingMenu.screen !== screenName) return null;
        var pm = root.pendingMenu;
        root.pendingMenu = null;
        pendingMenuT.stop();
        return pm;
    }

    // ── selection (path → true) ──
    property var selection: ({})
    readonly property int selectionCount: Object.keys(selection).length
    function isSelected(path) { return selection[path] === true; }
    function selectOnly(path) { var m = {}; m[path] = true; selection = m; }
    function clearSelection() { if (selectionCount > 0) selection = ({}); }
    function toggleSelect(path) {
        var m = {}; for (var k in selection) m[k] = true;
        if (m[path]) delete m[path]; else m[path] = true;
        selection = m;
    }
    function selectedItems() {
        var out = [];
        for (var i = 0; i < items.length; i++) if (selection[items[i].path] === true) out.push(items[i]);
        return out;
    }
    // forget selected things that are gone after a rescan
    onItemsChanged: {
        if (selectionCount === 0) return;
        var alive = {}, m = {}, changed = false;
        for (var i = 0; i < items.length; i++) alive[items[i].path] = true;
        for (var k in selection) { if (alive[k]) m[k] = true; else changed = true; }
        if (changed) selection = m;
    }

    readonly property int cellW: Math.max(96, iconSize + 32)
    readonly property int cellH: iconSize + 56      // highlight box (icon + padding) + two label lines
    readonly property int gridTop: 42
    readonly property int gridBottom: 24
    readonly property int gridSide: 16

    // is the widgets host in edit mode? Then it must receive the pointer, not us.
    readonly property bool widgetsEditing: hub && hub.widgets ? hub.widgets.editing : false

    Process {
        // Only resolve the Desktop folder when the desktop icons are actually shown; the watchers below are gated the same way.
        running: root.enabled
        command: ["sh", "-c", "command -v xdg-user-dir >/dev/null 2>&1 && exec xdg-user-dir DESKTOP; printf '%s' \"$HOME/Desktop\""]
        stdout: StdioCollector {
            onStreamFinished: {
                var t = text.trim();
                root.xdgDesktop = t !== "" ? t : root.home + "/Desktop";
            }
        }
    }

    function positionKey(screenName, name) { return screenName + "::" + name; }
    function rectanglesOverlap(x, y, width, height, r, gap) {
        var g = gap || 0;
        return x < r.x + r.width + g && x + width + g > r.x
            && y < r.y + r.height + g && y + height + g > r.y;
    }
    function widgetRects(screenName) {
        var w = hub ? hub.widgets : null, screens = Quickshell.screens, out = [];
        if (!w || !w.model || screens.length === 0) return out;
        var primary = w.primaryScreenName || screens[0].name;
        for (var i = 0; i < w.model.count; i++) {
            var m = w.model.get(i);
            if (!DesktopWidgets.widgetMatchesScreen(m.wscreen, screenName, primary)) continue;
            var d = w.dims(m.wsize);
            out.push({ x: m.wx, y: m.wy, width: d[0], height: d[1] });
        }
        return out;
    }
    // the Dock's footprint on a screen (null when it is off or on another monitor), and the strip the top bar takes
    function dockRect(screenName, screenW, screenH) {
        var d = dock;
        if (!d || !d.dockEnabled) return null;
        var mon = d.effectiveMonitor !== undefined ? d.effectiveMonitor : d.monitor;   // a pinned Dock moves on when its monitor is unplugged
        if (mon && mon !== screenName) return null;
        var pos = d.dockPosition || "bottom";
        var dh = Math.max(76, d.bgHeight || 88);
        if (pos === "left") {
            var vhL = Math.min(screenH, Math.max(360, d.totalW0 ? d.totalW0 + 48 : 520));
            return { x: 0, y: (screenH - vhL) / 2, width: dh + 10, height: vhL };
        }
        if (pos === "right") {
            var vhR = Math.min(screenH, Math.max(360, d.totalW0 ? d.totalW0 + 48 : 520));
            return { x: screenW - dh - 10, y: (screenH - vhR) / 2, width: dh + 10, height: vhR };
        }
        var dw = Math.min(screenW, Math.max(440, d.bgWidth || 540));
        return { x: (screenW - dw) / 2, y: screenH - dh - 10, width: dw, height: dh + 10 };
    }
    function barBottom() { return (bar && bar.barEnabled) ? bar.barH : 0; }
    // the free band between the top bar and the Dock, where menus and sheets belong
    function freeBottom(screenName, screenW, screenH, x0, x1) {
        var r = dockRect(screenName, screenW, screenH);
        return (r && x0 < r.x + r.width && x1 > r.x) ? r.y : screenH;
    }
    // things a menu / sheet must not hide behind: the widgets (own window) and the Dock (own layer)
    function blockers(screenName, screenW, screenH) {
        var out = [], wr = widgetRects(screenName);
        for (var i = 0; i < wr.length; i++) out.push({ x: wr[i].x - 6, y: wr[i].y - 6, width: wr[i].width + 12, height: wr[i].height + 12 });
        var d = dockRect(screenName, screenW, screenH);
        if (d) out.push({ x: d.x - 6, y: d.y - 6, width: d.width + 12, height: d.height + 12 });
        return out;
    }
    // the free spot for a w x h box nearest to (px, py): inside the screen, under the top bar, off the widgets and the Dock
    function placeNear(w, h, px, py, screenName, screenW, screenH) {
        var bl = blockers(screenName, screenW, screenH);
        var x0 = 8, x1 = Math.max(8, screenW - w - 8), y0 = barBottom() + 8, y1 = Math.max(y0, screenH - 8 - h);
        function overlapArea(x, y) {
            var a = 0;
            for (var i = 0; i < bl.length; i++) {
                var ox = Math.min(x + w, bl[i].x + bl[i].width) - Math.max(x, bl[i].x);
                var oy = Math.min(y + h, bl[i].y + bl[i].height) - Math.max(y, bl[i].y);
                if (ox > 0 && oy > 0) a += ox * oy;
            }
            return a;
        }
        function score(x, y) { return overlapArea(x, y) * 1000 + (x - px) * (x - px) + (y - py) * (y - py); }
        var bx = Math.max(x0, Math.min(x1, px)), by = Math.max(y0, Math.min(y1, py)), best = score(bx, by);
        var xs = [], ys = [], bestK = -1, c0 = 0, r0 = 0;
        // one column of the 24 px grid, walked up and down from py; a score is never below the bare distance, so a
        // direction ends once that alone loses, and the column (and every one further out) once dx² does
        function column(c) {
            var dx = xs[c] - px;
            if (dx * dx > best) return false;
            for (var step = -1; step <= 1; step += 2)
                for (var r = step < 0 ? r0 - 1 : r0; r >= 0 && r < ys.length; r += step) {
                    var dy = ys[r] - py;
                    if (dx * dx + dy * dy > best) break;
                    var sc = score(xs[c], ys[r]), k = c * ys.length + r;
                    if (sc < best || (sc === best && k < bestK)) { best = sc; bestK = k; bx = xs[c]; by = ys[r]; }
                }
            return true;
        }
        // the same answer as scoring the whole grid front to back with a strict <: the clamped spot wins ties, then the
        // first grid point in scan order (k); with a non-finite point no grid score can beat the clamped one
        if ((overlapArea(bx, by) > 0 || bx !== px || by !== py) && isFinite(px) && isFinite(py)) {
            for (var x = x0; x <= x1; x += 24) xs.push(x);
            for (var y = y0; y <= y1; y += 24) ys.push(y);
            while (c0 < xs.length && xs[c0] < px) c0++;
            while (r0 < ys.length && ys[r0] < py) r0++;
            for (var c = c0; c < xs.length && column(c); c++) {}
            for (c = c0 - 1; c >= 0 && column(c); c--) {}
        }
        return { x: bx, y: by, score: best };
    }
    // the grid only depends on the screen and cell size (reading cellW/cellH for the key keeps them binding
    // dependencies). Mutated in place, so filling it does not notify the layout bindings.
    readonly property var gridMemo: ({ key: "", cells: [] })
    function gridCells(screenW, screenH) {
        var key = screenW + "x" + screenH + ":" + cellW + "x" + cellH;
        if (gridMemo.key === key) return gridMemo.cells;
        var cols = Math.max(0, Math.floor((screenW - 2 * gridSide) / cellW));
        var rows = Math.max(0, Math.floor((screenH - gridTop - gridBottom) / cellH));
        var left = screenW - gridSide - cols * cellW, cells = [];
        // Fill rightmost column first, top to bottom, like the familiar macOS desktop layout.
        for (var col = cols - 1; col >= 0; col--)
            for (var row = 0; row < rows; row++)
                cells.push({ x: left + col * cellW, y: gridTop + row * cellH });
        gridMemo.key = key; gridMemo.cells = cells;
        return cells;
    }
    // widgets/dock: widgetRects() and dockRect() of the screen, computed once per layout pass; taken: set of "x,y"
    // of occupied grid cells (two grid cells overlap only when they are the same cell)
    function isCellFree(cell, widgets, dockR, taken) {
        if (taken && taken[cell.x + "," + cell.y]) return false;
        for (var i = 0; i < widgets.length; i++)
            if (rectanglesOverlap(cell.x, cell.y, cellW, cellH, widgets[i], 8)) return false;
        return !(dockR && rectanglesOverlap(cell.x, cell.y, cellW, cellH, dockR, 4));
    }
    // a layout pass's view of a screen's grid: the cells (rows per column, column count) and which of them a widget
    // or the Dock covers, checked once per pass instead of once per item and cell
    function layoutGrid(screenName, screenW, screenH) {
        var cells = gridCells(screenW, screenH), wr = widgetRects(screenName), dr = dockRect(screenName, screenW, screenH);
        var rows = 0, blocked = [];
        while (rows < cells.length && cells[rows].x === cells[0].x) rows++;
        for (var j = 0; j < cells.length; j++) blocked.push(!isCellFree(cells[j], wr, dr, null));
        return { cells: cells, rows: rows, cols: rows > 0 ? cells.length / rows : 0, blocked: blocked };
    }
    // index of the free (occ[j] falsy) cell nearest to (wx, wy), -1 if none; of equally near cells the first in cell
    // order wins, exactly like a front-to-back scan. Columns and rows are walked outward from the point and a
    // direction stops once its distance alone loses, so a pass costs about the cells around the point, not the screen.
    function nearestFreeCell(g, occ, wx, wy) {
        var cells = g.cells, rows = g.rows, cols = g.cols, best = Infinity, bestJ = -1, c0 = 0, r0 = 0;
        if (cols === 0 || !isFinite(wx) || !isFinite(wy)) return -1;
        function idx(col, row) { return (cols - 1 - col) * rows + row; }   // col 0 = leftmost; cells run right to left
        function column(col) {
            var dx = cells[idx(col, 0)].x - wx;
            if (dx * dx > best) return false;
            for (var step = -1; step <= 1; step += 2)
                for (var row = step < 0 ? r0 - 1 : r0; row >= 0 && row < rows; row += step) {
                    var j = idx(col, row), dy = cells[j].y - wy, dist = dx * dx + dy * dy;
                    if (dist > best) break;
                    if (!occ[j] && (dist < best || j < bestJ)) { best = dist; bestJ = j; }
                }
            return true;
        }
        while (c0 < cols && cells[idx(c0, 0)].x < wx) c0++;
        while (r0 < rows && cells[r0].y < wy) r0++;
        for (var c = c0; c < cols && column(c); c++) {}
        for (c = c0 - 1; c >= 0 && column(c); c--) {}
        return bestJ;
    }
    function computeLayout(screenName, screenW, screenH) {
        var g = layoutGrid(screenName, screenW, screenH), occ = g.blocked.slice(), result = ({}), next = 0;
        var legacyAllowed = Quickshell.screens.length > 0 && screenName === Quickshell.screens[0].name;
        for (var i = 0; i < items.length; i++) {
            var name = items[i].name, wanted = places[positionKey(screenName, name)], j = -1;
            if (!wanted && legacyAllowed) wanted = places[name];
            if (wanted) {
                j = nearestFreeCell(g, occ, Number(wanted.x) < 0 ? screenW + Number(wanted.x) : Number(wanted.x), Number(wanted.y));
            } else {
                // cells only ever get taken during a pass, so the first free one never moves backwards
                while (next < occ.length && occ[next]) next++;
                if (next < occ.length) j = next;
            }
            result[name] = j < 0 ? null : g.cells[j];
            if (j >= 0) occ[j] = true;
        }
        return result;
    }
    function nearestFreePlace(name, screenName, x, y, screenW, screenH, layout) {
        var g = layoutGrid(screenName, screenW, screenH), occ = g.blocked.slice(), taken = ({});
        for (var key in layout) {
            var p = layout[key];
            if (key !== name && p) taken[p.x + "," + p.y] = true;
        }
        for (var i = 0; i < g.cells.length; i++) if (taken[g.cells[i].x + "," + g.cells[i].y]) occ[i] = true;
        var j = nearestFreeCell(g, occ, x, y);
        return j < 0 ? null : g.cells[j];
    }

    function pointOverWidget(x, y, screenName) {
        var rects = widgetRects(screenName);
        for (var i = 0; i < rects.length; i++)
            if (x >= rects[i].x && x <= rects[i].x + rects[i].width && y >= rects[i].y && y <= rects[i].y + rects[i].height) return true;
        return false;
    }

    // ── folder colours ──
    // path → colour name. The coloured folders come from the icon pack (folder_color_<name>); where the pack has none, SVGs written once
    // into ~/.cache/macshell/desktop-folders are the fallback.
    property var folderColors: ({})
    readonly property var folderPalette: ({
        blue:   ["#8FD0F7", "#5BB4EE", "#74C4F5", "#3C9FE4"],
        red:    ["#FF9F98", "#F2625A", "#FF8179", "#E5483F"],
        orange: ["#FFC980", "#FF9F43", "#FFB45F", "#F5821F"],
        yellow: ["#FFE88F", "#F7C948", "#FFDC66", "#EDB11A"],
        green:  ["#A8EAA3", "#5CCB6B", "#8EDF91", "#34B34A"],
        purple: ["#D5AEF7", "#A66BE0", "#C493F2", "#8E4CD1"],
        pink:   ["#FFB5D3", "#F76FA3", "#FF95C0", "#EA4B88"],
        gray:   ["#CDD1D7", "#9AA0A8", "#BABFC6", "#7E848C"]
    })
    // the dots of the menu's colour row: "none" = the normal theme folder
    readonly property var folderSwatches: [
        { name: "none", color: "#8E8E93" }, { name: "red", color: "#F2625A" }, { name: "orange", color: "#FF9F43" },
        { name: "yellow", color: "#F7C948" }, { name: "green", color: "#5CCB6B" }, { name: "blue", color: "#4DA8EC" },
        { name: "purple", color: "#A66BE0" }, { name: "pink", color: "#F76FA3" }, { name: "gray", color: "#9AA0A8" }
    ]
    readonly property string folderDir: home + "/.cache/macshell/desktop-folders"
    property bool folderIconsReady: false
    function folderSvg(c) {
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"><defs>'
            + '<linearGradient id="back" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="' + c[0] + '"/><stop offset="1" stop-color="' + c[1] + '"/></linearGradient>'
            + '<linearGradient id="front" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="' + c[2] + '"/><stop offset="1" stop-color="' + c[3] + '"/></linearGradient></defs>'
            + '<path d="M10 36c0-5 4-9 9-9h30l11 11h58c5 0 9 4 9 9v12H10z" fill="url(#back)"/>'
            + '<path d="M10 46h108c5 0 9 4 9 9v45c0 5-4 9-9 9H19c-5 0-9-4-9-9z" fill="url(#front)"/>'
            + '<path d="M10 46h108c5 0 9 4 9 9v4H10z" fill="#ffffff" opacity="0.18"/></svg>';
    }
    function folderGenCommand() {
        var cmd = ["sh", "-c", "d=\"$1\"; shift; [ -d \"$d\" ] || mkdir -p -- \"$d\"; while [ $# -ge 2 ]; do printf '%s' \"$2\" > \"$d/$1.svg\"; shift 2; done", "sh", folderDir];
        for (var n in folderPalette) { cmd.push(n); cmd.push(folderSvg(folderPalette[n])); }
        return cmd;
    }
    Process {
        // The eight folder SVGs are only written when the desktop icons are shown (and again if they are turned on later).
        running: root.enabled
        command: root.folderGenCommand()
        onExited: root.folderIconsReady = true
    }
    FileView {
        id: colorFile
        path: root.home + "/.config/macshell/desktop-colors.json"
        blockWrites: true                          // in order: the newer of two quick changes stays
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.folderColors = root.mapFromJson(text())
    }
    // ── folder glyphs (the symbol on a folder: code, music, games, ...) ──
    // The icon pack ships folder_color_<colour>_<glyph>.svg. path → glyph name, kept in ~/.config/macshell/desktop-glyphs.json.
    property var folderGlyphs: ({})
    property var glyphList: ["code", "desktop", "documents", "downloads", "games", "github", "music", "pictures", "projects", "public", "steam", "templates"]
    FileView {
        id: glyphFile
        path: root.home + "/.config/macshell/desktop-glyphs.json"
        blockWrites: true
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.folderGlyphs = root.mapFromJson(text())
    }
    function setFolderGlyph(paths, name) {
        var m = {}; for (var k in folderGlyphs) m[k] = folderGlyphs[k];
        for (var i = 0; i < paths.length; i++) { if (name === "") delete m[paths[i]]; else m[paths[i]] = name; }
        folderGlyphs = m;
        glyphFile.setText(JSON.stringify(m));
    }
    // ── folder emoji (any emoji drawn on a folder), kept in ~/.config/macshell/desktop-emojis.json ──
    property var folderEmoji: ({})
    FileView {
        id: emojiFile
        path: root.home + "/.config/macshell/desktop-emojis.json"
        blockWrites: true
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.folderEmoji = root.mapFromJson(text())
    }
    // the first emoji of a text (a pasted sentence would not fit on a folder): one symbol with its variation selector / skin tone / keycap
    // mark, a flag (two regional indicators) or a whole ZWJ sequence (family, profession, ...)
    function firstEmoji(text) {
        var t = String(text || "").replace(/[\r\n]+/g, " ").trim();
        if (t === "") return "";
        var cps = Array.from(t), e = cps[0], i = 1;
        function cpOf(c) { return c.codePointAt(0); }
        function isRI(c) { var n = cpOf(c); return n >= 0x1F1E6 && n <= 0x1F1FF; }
        if (isRI(e) && cps.length > 1 && isRI(cps[1])) { e += cps[1]; i = 2; }
        while (i < cps.length && i < 14) {
            var n = cpOf(cps[i]);
            if (n === 0xFE0F || n === 0x20E3 || (n >= 0x1F3FB && n <= 0x1F3FF)) { e += cps[i]; i++; }
            else if (n === 0x200D && i + 1 < cps.length) { e += cps[i] + cps[i + 1]; i += 2; }
            else break;
        }
        return e;
    }
    function setFolderEmoji(paths, emoji) {
        var m = {}; for (var k in folderEmoji) m[k] = folderEmoji[k];
        for (var i = 0; i < paths.length; i++) { if (emoji === "") delete m[paths[i]]; else m[paths[i]] = emoji; }
        folderEmoji = m;
        emojiFile.setText(JSON.stringify(m));
    }
    // Only the picker needs the full list. Existing folder icons resolve their saved glyph directly.
    Process {
        id: glyphScan
        property bool requested: false
        command: ["sh", "-c", "for d in \"$HOME/.local/share/icons\" \"$HOME/.icons\" /usr/share/icons /usr/local/share/icons; do [ -d \"$d\" ] && find -L \"$d\" -name 'folder_color_purple_*.svg' -printf '%f\\n' 2>/dev/null; done | sed 's/^folder_color_purple_//; s/\\.svg$//' | sort -u"]
        stdout: StdioCollector {
            onStreamFinished: {
                var l = text.split("\n").map(function (x) { return x.trim(); }).filter(function (x) { return x !== ""; });
                if (l.length > 0) root.glyphList = l;
            }
        }
    }
    // the icon for a folder colour + glyph, "" when the pack has no such file
    function glyphIcon(color, glyph) {
        if (!glyph) return "";
        return Quickshell.iconPath("folder_color_" + (color || "blue") + "_" + glyph, true);
    }
    function setFolderColor(paths, name) {
        var m = {}; for (var k in folderColors) m[k] = folderColors[k];
        for (var i = 0; i < paths.length; i++) { if (name === "none") delete m[paths[i]]; else m[paths[i]] = name; }
        folderColors = m;
        colorFile.setText(JSON.stringify(m));
    }

    // ── info for Quick Preview ──
    property var info: ({})
    // Image size from the file header (no full decode); empty for formats it does not know, then the preview falls back to Qt.
    readonly property string dimsScript: decodeURIComponent(String(Qt.resolvedUrl("assets/image-dims.py")).replace(/^file:\/\//, ""))
    function loadInfo(it) {
        info = ({});
        statProc.running = false;
        statProc.command = ["sh", "-c",
            "stat -L --printf '%s\\t%W\\t%Y\\t%A\\t%U\\n' -- \"$1\" 2>/dev/null || stat --printf '%s\\t%W\\t%Y\\t%A\\t%U\\n' -- \"$1\"; "
            + "if [ -d \"$1\" ]; then ls -A -- \"$1\" 2>/dev/null | wc -l; else { file -b --mime-type -- \"$1\" 2>/dev/null || echo; }; fi; "
            + "if [ -L \"$1\" ]; then readlink -f -- \"$1\"; else echo; fi; "
            + "if [ \"$2\" = 1 ]; then python3 -S -I \"$3\" \"$1\" 2>/dev/null; fi; true",
            "sh", it.path, it.kind === "Image" ? "1" : "0", dimsScript];
        statProc.running = true;
    }
    Process {
        id: statProc
        stdout: StdioCollector {
            onStreamFinished: {
                var l = text.split("\n"), a = (l[0] || "").split("\t");
                root.info = { size: Number(a[0]), birth: Number(a[1]), mod: Number(a[2]), perms: a[3] || "", owner: a[4] || "",
                              extra: (l[1] || "").trim(), link: (l[2] || "").trim(), dims: (l[3] || "").trim(), ready: true };
            }
        }
    }
    function fmtDate(sec) {
        if (!sec || sec <= 0 || isNaN(sec)) return "\u2014";
        return Qt.formatDateTime(new Date(sec * 1000), "ddd d MMM yyyy, HH:mm");
    }
    function kindOf(it, f) {
        if (it.isApp) return I18n.tr("Application");
        if (it.isDir) return it.isLink ? I18n.tr("Folder link") : I18n.tr("Folder");
        var m = f && f.extra ? f.extra : "";
        var e = it.name.indexOf(".") > 0 ? it.name.split(".").pop().toUpperCase() : "";
        if (it.kind === "Image") return I18n.tr("Image") + (e ? " (" + e + ")" : "");
        if (m.indexOf("text/") === 0) return I18n.tr("Text document") + (e ? " (" + e + ")" : "");
        if (m.indexOf("video/") === 0) return I18n.tr("Video") + (e ? " (" + e + ")" : "");
        if (m.indexOf("audio/") === 0) return I18n.tr("Audio") + (e ? " (" + e + ")" : "");
        if (m === "application/pdf") return "PDF " + I18n.tr("document");
        return e ? e + " " + I18n.tr("file") : I18n.tr("Document");
    }

    // ── linking a folder onto the desktop ──
    signal linkFinished(int code)
    signal pathPicked(string path)
    property bool picking: false
    function linkFolder(path) {
        linkProc.running = false;
        linkProc.command = ["sh", "-c",
            "p=\"$1\"; d=\"$2\"; case \"$p\" in '~') p=\"$HOME\";; '~/'*) p=\"$HOME/${p#'~/'}\";; esac; "
            + "[ \"$p\" != / ] && p=\"${p%/}\"; [ -e \"$p\" ] || exit 1; mkdir -p \"$d\"; "
            + "n=$(basename \"$p\"); [ \"$p\" = / ] && n=root; t=\"$d/$n\"; i=2; "
            + "while [ -e \"$t\" ] || [ -L \"$t\" ]; do t=\"$d/$n $i\"; i=$((i+1)); done; ln -s -- \"$p\" \"$t\"", "sh", path, root.dir];
        linkProc.running = true;
    }
    Process {
        id: linkProc
        onExited: code => { root.linkFinished(code); if (code === 0) rescan.restart(); }
    }
    function pickFolder() {
        if (pickProc.running) return;
        picking = true;
        pickProc.running = true;
    }
    Process {
        id: pickProc
        command: ["sh", "-c",
            "if command -v kdialog >/dev/null 2>&1; then kdialog --getexistingdirectory \"$HOME\"; "
            + "elif command -v zenity >/dev/null 2>&1; then zenity --file-selection --directory --filename=\"$HOME/\"; "
            + "elif command -v yad >/dev/null 2>&1; then yad --file --directory --filename=\"$HOME/\"; fi"]
        stdout: StdioCollector { onStreamFinished: { var t = text.trim(); if (t !== "") root.pathPicked(t); } }
        onExited: root.picking = false
    }

    // the picture for one item (also used by the menu bar's glass backdrop, so the glass shows the same icons)
    function iconSourceFor(m) {
        if (m.kind === "Image") return fileUrl(m.path);
        if (m.isDir) {
            var c = folderColors[m.path];
            var gi = glyphIcon(c, folderGlyphs[m.path]);
            if (gi !== "") return gi;
            if (c && folderPalette[c] !== undefined) {
                // the icon pack's own coloured folder first: folder_color_<name> (folder_color_green.svg, ...)
                var pk = Quickshell.iconPath("folder_color_" + c, true);
                if (pk !== "") return pk;
                // the pack has none of that colour: the built-in generated SVG
                if (folderIconsReady) return fileUrl(folderDir + "/" + c + ".svg");
            }
            return dock && dock.iconSrc ? dock.iconSrc("folder") : Quickshell.iconPath("folder");
        }
        if (m.isApp) return appIcon(m.path);
        return Quickshell.iconPath("text-x-generic", "application-x-executable");
    }
    function fileUrl(path) { return FileUrl.fromPath(path); }


    property bool scanPending: false
    property int scanSeq: 0
    function scan() {
        if (!root.enabled || root.xdgDesktop === "") return;
        if (lsProc.running) { scanPending = true; return; }
        scanPending = false;
        scanSeq++;
        lsProc.seq = scanSeq;
        lsProc.command = ["sh", "-c",
            "d=\"$1\"; [ -d \"$d\" ] || mkdir -p -- \"$d\"; cd \"$d\" && find . -mindepth 1 -maxdepth 1 ! -name '.*' -printf '%Y\\t%y\\t%T@\\t%f\\n' 2>/dev/null | LC_ALL=C sort -t\"$(printf '\\t')\" -k1,1 -k4,4f | head -200", "sh", root.dir];
        lsProc.running = true;
    }
    property string lastScanText: ""
    property bool deskPoll: false
    property bool deskWatchReady: false
    Process {
        id: lsProc
        property int seq: 0
        onExited: if (root.scanPending) { root.scanPending = false; root.scan(); }
        stdout: StdioCollector {
            onStreamFinished: {
                if (lsProc.seq !== root.scanSeq) return;
                if (text === root.lastScanText) return;
                root.lastScanText = text;
                var out = [], ls = text.split("\n");
                for (var i = 0; i < ls.length; i++) {
                    var c = ls[i].split("\t");
                    if (c.length < 4) continue;
                    var name = c.slice(3).join("\t"), isDir = c[0] === "d", isLink = c[1] === "l", isApp = /\.desktop$/i.test(name);
                    var mtime = Number(c[2]) || 0;
                    var e = name.toLowerCase().split(".").pop();
                    out.push({ name: name, path: root.dir + "/" + name, isDir: isDir, isApp: isApp, isLink: isLink, mtime: mtime,
                               kind: isDir ? "Folder" : (["png", "jpg", "jpeg", "webp", "gif", "bmp", "avif"].indexOf(e) >= 0 ? "Image" : "File") });
                }
                root.rawItems = out;
            }
        }
    }
    Process {
        id: deskWatchProbe
        running: root.enabled && root.xdgDesktop !== "" && !root.deskWatchReady && !deskWatch.running
        command: ["sh", "-c", "d=\"$1\"; [ -d \"$d\" ] || mkdir -p -- \"$d\"; command -v inotifywait >/dev/null 2>&1 && echo w || echo p", "sh", root.dir]
        stdout: StdioCollector {
            onStreamFinished: {
                root.deskPoll = text.trim() !== "w";
                root.deskWatchReady = true;
                root.scan();
            }
        }
    }
    readonly property string deskWatchScript: [
        'ev="-e create -e delete -e moved_to -e moved_from -e attrib -e delete_self -e move_self"',
        'if command -v setpriv >/dev/null 2>&1; then exec setpriv --pdeathsig TERM -- inotifywait -m -q $ev -- "$1"; fi',
        'exec inotifywait -m -q $ev -- "$1"'
    ].join('\n')
    Process {
        id: deskWatch
        running: deskWatchRetry.active && deskWatchRetry.wanted
        // exec keeps inotifywait the direct child (signal(15) below reaches it); --pdeathsig ends it with the shell
        // instead of leaving it watching an orphaned folder after qs exits
        command: ["sh", "-c", root.deskWatchScript, "sh", root.dir]
        stdout: SplitParser {
            onRead: data => {
                // the folder itself was deleted or renamed: inotifywait -m keeps running but watches nothing, so end it
                if (/ (DELETE|MOVE)_SELF/.test(data)) deskWatch.signal(15);
                rescan.restart();
            }
        }
        onExited: deskWatchRetry.exited()
    }
    // the watcher ended (folder deleted, inotifywait killed): probe again (recreates the folder and rescans), then watch again
    WatcherRetry {
        id: deskWatchRetry
        active: root.enabled && root.xdgDesktop !== "" && root.deskWatchReady && !root.deskPoll
        onTriggered: root.deskWatchReady = false
    }
    FileView {
        id: placeFile
        path: root.home + "/.config/macshell/desktop.json"
        blockWrites: true
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: root.places = root.mapFromJson(text())
    }

    function savePlaces() {
        placeFile.setText(JSON.stringify(places));
    }
    function setPlace(name, screenName, x, y) {
        var m = {}; for (var k in places) m[k] = places[k];
        m[positionKey(screenName, name)] = { x: x, y: y };
        places = m; savePlaces();
    }
    // several icons at once (a group drag): one write
    function setPlaces(screenName, byName) {
        var m = {}; for (var k in places) m[k] = places[k];
        for (var n in byName) m[positionKey(screenName, n)] = byName[n];
        places = m; savePlaces();
    }
    // a renamed icon keeps its place on every monitor, its colour, symbol and emoji; what an earlier file of the new name left is dropped
    function itemRenamed(src, dst) {
        var from = src.split("/").pop(), to = dst.split("/").pop(), m = {}, hit = false;
        for (var k in places) {
            var cut = k.indexOf("::"), prefix = cut < 0 ? "" : k.substring(0, cut + 2), name = k.substring(prefix.length);
            if (name === from || name === to) hit = true;
            if (name === from) m[prefix + to] = places[k];
            else if (name !== to) m[k] = places[k];
        }
        if (hit) { places = m; savePlaces(); }
        // a map without the item is not written: the file of one that could not be read stays as it is
        function moved(map, file) {
            if (!(src in map) && !(dst in map)) return map;
            var o = {};
            for (var p in map) if (p === src) o[dst] = map[p]; else if (p !== dst) o[p] = map[p];
            file.setText(JSON.stringify(o));
            return o;
        }
        folderColors = moved(folderColors, colorFile);
        folderGlyphs = moved(folderGlyphs, glyphFile);
        folderEmoji = moved(folderEmoji, emojiFile);
        // the icon takes its new name now, not at the rescan: under the old one it would jump to a free cell first
        rawItems = rawItems.map(function (it) {
            return it.path !== src ? it : { name: to, path: dst, isDir: it.isDir, isApp: it.isApp, isLink: it.isLink, mtime: it.mtime, kind: it.kind };
        });
    }
    readonly property string folderScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-folder.sh")).replace(/^file:\/\//, ""))
    // a .desktop on the Desktop can come from anywhere (a download, an archive): open-path.sh runs it only from a
    // trusted location or after the user confirms what it will run, never blindly
    readonly property string openPathScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-path.sh")).replace(/^file:\/\//, ""))
    function openItem(it) {
        if (it.isApp) { Quickshell.execDetached(["bash", openPathScript, it.path]); return; }
        // folders open in a graphical file manager (the system default, unless that is a terminal program); files go through the Bar's viewer / xdg-open
        if (it.isDir) { Quickshell.execDetached(["bash", folderScript, it.path]); return; }
        if (hub && hub.bar && hub.bar.openPath) { hub.bar.openPath(it.path); return; }
        Quickshell.execDetached(["xdg-open", it.path]);
    }
    // "New Folder" lands on the desktop already in rename mode (macOS does the same). The name is picked here, not in a
    // detached shell, so the rename sheet edits the folder that is being created right now.
    function newFolder(host) {
        var n = "untitled folder", i = 2;
        while (root.rawItems.some(function (x) { return x.name === n; })) n = "untitled folder " + (i++);
        Quickshell.execDetached(["mkdir", "--", root.dir + "/" + n]);
        root.rescanSoon();
        if (host && host.ctxOverlay) host.ctxOverlay.beginRename({ name: n, path: root.dir + "/" + n, isDir: true });
    }
    // dropping one icon (a stack: all its files) onto another makes a folder holding both, the way macOS does
    function combine(paths, target) {
        Quickshell.execDetached(["sh", "-c",
            "d=\"$1\"; shift; n=\"$d/New Folder\"; i=2; while [ -e \"$n\" ]; do n=\"$d/New Folder $i\"; i=$((i+1)); done; "
            + "mkdir -- \"$n\" && mv -- \"$@\" \"$n\"/", "sh", root.dir].concat(paths, [target]));
        rescan.restart();
    }
    function moveInto(srcPath, folderPath) { moveMany([srcPath], folderPath); }
    function moveMany(paths, folderPath) {
        // never overwrite a same-named file in the target folder: pick a free name (name 2.ext, name 3.ext, ...) per file
        Quickshell.execDetached(["sh", "-c", "d=\"$1\"; shift; for f in \"$@\"; do [ \"$f\" = \"$d\" ] && continue; b=$(basename -- \"$f\"); stem=\"$b\"; ext=\"\"; case \"$b\" in *.*) stem=\"${b%.*}\"; ext=\".${b##*.}\";; esac; n=\"$b\"; i=2; while [ -e \"$d/$n\" ] || [ -L \"$d/$n\" ]; do n=\"$stem $i$ext\"; i=$((i+1)); done; mv -- \"$f\" \"$d/$n\"; done", "sh", folderPath].concat(paths));
        rescan.restart();
    }
    // icons that have just been thrown away: hidden at once (the folder is only re-read a moment later)
    property var trashHidden: ({})
    Timer { id: trashHiddenClear; interval: 1800; onTriggered: root.trashHidden = ({}) }
    function isTrashHidden(it) {
        return DesktopWidgets.expandStacks([it]).every(function (f) { return trashHidden[f.path] === true; });
    }
    function trash(path) { trashMany([path]); }
    function trashInfoPath(path) { return String(path).split("/").map(encodeURIComponent).join("/"); }
    function trashMany(paths) {
        var th = {}; for (var hk in trashHidden) th[hk] = true;
        for (var hi = 0; hi < paths.length; hi++) th[paths[hi]] = true;
        trashHidden = th; trashHiddenClear.restart();
        // gio can "succeed" without moving anything (no gvfs); trust the source disappearing, and make the manual
        // fallback collide-safe and visible to file managers by writing a matching .trashinfo (#175).
        var script = [
            'files="$HOME/.local/share/Trash/files"; info="$HOME/.local/share/Trash/info"',
            '[ -d "$files" ] || mkdir -p -- "$files"; [ -d "$info" ] || mkdir -p -- "$info"',
            'while [ $# -ge 2 ]; do',
            '  f="$1"; uri="$2"; shift 2',
            '  [ -e "$f" ] || [ -L "$f" ] || continue',   // -L: a link whose target is gone
            '  if gio trash "$f" 2>/dev/null && [ ! -e "$f" ] && [ ! -L "$f" ]; then continue; fi',
            '  b=$(basename -- "$f"); stem="$b"; ext=""; case "$b" in *.*) stem="${b%.*}"; ext=".${b##*.}";; esac',
            '  n="$b"; i=2; while [ -e "$files/$n" ] || [ -e "$info/$n.trashinfo" ]; do n="$stem $i$ext"; i=$((i+1)); done',
            '  if mv -- "$f" "$files/$n" 2>/dev/null; then',
            '    printf "[Trash Info]\\nPath=%s\\nDeletionDate=%s\\n" "$uri" "$(date +%Y-%m-%dT%H:%M:%S)" > "$info/$n.trashinfo"',
            '  fi',
            'done'
        ].join("\n");
        // each path goes with its Path= value: percent-encoded per segment (the spec's URI escaping), so a %, #, newline
        // or non-ASCII name restores to the right place
        var args = [];
        for (var pi = 0; pi < paths.length; pi++) args.push(paths[pi], trashInfoPath(paths[pi]));
        Quickshell.execDetached(["sh", "-c", script, "sh"].concat(args));
        clearSelection();
        rescan.restart();
    }
    Timer { id: rescan; interval: 400; onTriggered: root.scan() }
    function rescanSoon() { rescan.restart(); }
    Timer { interval: 3000; repeat: true; running: root.enabled && root.deskPoll && root.xdgDesktop !== ""; triggeredOnStart: true; onTriggered: root.scan() }

    // On an empty desktop (no files, or the icons turned off) the full macdesktop window stays unmounted (no permanent
    // fullscreen surface/swapchain). A non-consuming Hyprland right-click bind forwards the click to Desktop's IPC handler,
    // which hit-tests windows, layers and interactive widgets before opening the overlay menu. Left clicks are not bound
    // and pass through. The bind itself first asks the compositor whether a window is under the pointer, so right-clicks in
    // a game, a fullscreen or a normal window start no process. If that check fails, Desktop's own hit test still decides.
    readonly property bool emptyBindWanted: root.items.length === 0 && !root.widgetsEditing
    readonly property string emptyBindLua: [
        'hl.bind("mouse:273", function()',
        '  local ok, over = pcall(function()',
        '    local p = hl.get_cursor_pos()',
        '    for _, w in ipairs(hl.get_windows({ mapped = true })) do',
        '      if w.workspace.visible and not w.hidden and p.x >= w.at.x and p.x < w.at.x + w.size.x and p.y >= w.at.y and p.y < w.at.y + w.size.y then return true end',
        '    end',
        '    return false',
        '  end)',
        '  if not (ok and over) then hl.exec_cmd("qs -c MacShell ipc call desktopmenu menu") end',
        'end, { non_consuming = true }); macshell_desktop_rc = true'
    ].join("\n")
    property string emptyBindSent: ""
    function syncEmptyBind(force) {
        var lua = root.emptyBindWanted
            ? ('if macshell_desktop_rc then pcall(hl.unbind, "mouse:273"); macshell_desktop_rc = nil end; ' + root.emptyBindLua)
            : 'if macshell_desktop_rc then pcall(hl.unbind, "mouse:273"); macshell_desktop_rc = nil end';
        if (!force && lua === root.emptyBindSent) return;
        root.emptyBindSent = lua;
        Quickshell.execDetached(["hyprctl", "eval", lua]);
    }
    onEmptyBindWantedChanged: root.syncEmptyBind()
    Component.onCompleted: root.syncEmptyBind()
    Component.onDestruction: Quickshell.execDetached(["hyprctl", "eval", 'if macshell_desktop_rc then pcall(hl.unbind, "mouse:273"); macshell_desktop_rc = nil end'])
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) { if (name === "configreloaded") root.syncEmptyBind(true); }
    }
    IpcHandler {
        target: "desktopmenu"
        function menu(): void { root.emptyMenuRequest(); }
    }
    function pointOverInteractiveWidget(x, y, screenName) {
        var wd = root.hub ? root.hub.widgets : null;
        var rects = wd && wd.interactiveRects ? wd.interactiveRects(screenName) : [];
        for (var i = 0; i < rects.length; i++)
            if (x >= rects[i].x && x <= rects[i].x + rects[i].width && y >= rects[i].y && y <= rects[i].y + rects[i].height) return true;
        return false;
    }
    function emptyMenuRequest() {
        if (root.items.length > 0 || root.widgetsEditing || root.desktopMenuOpen
                || root.anySheetOpen || root.dragActive || root.picking) return;
        if (emptyHitProc.running) return;
        emptyHitProc.running = true;
    }
    Process {
        id: emptyHitProc
        command: ["sh", "-c", 'hyprctl cursorpos; printf "\\n@@@\\n"; hyprctl layers -j; printf "\\n@@@\\n"; hyprctl monitors -j; printf "\\n@@@\\n"; hyprctl clients -j']
        stdout: StdioCollector { onStreamFinished: root.handleEmptyHit(text) }
    }
    // Level 0 is Background (wallpaper daemons cover the whole output there), so it never blocks; macwidgets is handled by interactiveRects.
    function layerBlocksPoint(layers, screenName, gx, gy, lx, ly) {
        if (!layers || !layers[screenName] || !layers[screenName].levels) return false;
        var lv = layers[screenName].levels;
        for (var k in lv) {
            if (String(k) === "0") continue;
            var arr = lv[k] || [];
            for (var n = 0; n < arr.length; n++) {
                var L = arr[n];
                if (!L || L.namespace === "macwidgets" || /^(awww-daemon|swww-daemon|hyprpaper|swww|macwall)/.test(String(L.namespace))) continue;
                var lx0 = Number(L.x) || 0, ly0 = Number(L.y) || 0, lw = Number(L.w) || 0, lh = Number(L.h) || 0;
                if (lw <= 0 || lh <= 0) continue;
                if ((gx >= lx0 && gx < lx0 + lw && gy >= ly0 && gy < ly0 + lh) || (lx >= lx0 && lx < lx0 + lw && ly >= ly0 && ly < ly0 + lh)) return true;
            }
        }
        return false;
    }
    function handleEmptyHit(text) {
        var parts = String(text).split("@@@");
        if (parts.length < 4) return;
        var m = /(-?\d+)\s*,\s*(-?\d+)/.exec(parts[0]);
        if (!m) return;
        var gx = Number(m[1]), gy = Number(m[2]);
        var layers, monitors, clients;
        try { layers = JSON.parse(parts[1]); monitors = JSON.parse(parts[2]); clients = JSON.parse(parts[3]); }
        catch (err) { return; }
        var screen = null, lx = 0, ly = 0, scs = Quickshell.screens;
        for (var i = 0; i < scs.length; i++) {
            var s = scs[i];
            if (gx >= s.x && gx < s.x + s.width && gy >= s.y && gy < s.y + s.height) {
                screen = s; lx = gx - s.x; ly = gy - s.y; break;
            }
        }
        if (!screen) return;
        if (root.pointOverInteractiveWidget(lx, ly, screen.name)) return;
        var mon = null;
        for (var mi = 0; mi < (monitors || []).length; mi++) if (monitors[mi] && monitors[mi].name === screen.name) { mon = monitors[mi]; break; }
        var activeIds = {};
        if (mon) {
            if (mon.activeWorkspace && mon.activeWorkspace.id !== undefined) activeIds[String(mon.activeWorkspace.id)] = true;
            if (mon.specialWorkspace && mon.specialWorkspace.id !== undefined && mon.specialWorkspace.id >= 0) activeIds[String(mon.specialWorkspace.id)] = true;
        }
        for (var ci = 0; ci < (clients || []).length; ci++) {
            var c = clients[ci];
            if (!c || c.mapped === false || c.hidden === true) continue;
            if (!c.workspace || activeIds[String(c.workspace.id)] !== true) continue;
            var at = c.at || c.position, sz = c.size;
            if (at && sz && gx >= at[0] && gx < at[0] + sz[0] && gy >= at[1] && gy < at[1] + sz[1]) return;
        }
        if (root.layerBlocksPoint(layers, screen.name, gx, gy, lx, ly)) return;
        var overWidget = root.pointOverWidget(lx, ly, screen.name);
        Qt.callLater(function () { root.openMenuAt(screen.name, overWidget ? { widget: true } : null, lx, ly); });
    }

    Variants {
        model: Quickshell.screens
        Loader {
            id: winL
            required property var modelData
            active: root.items.length > 0 || root.anySheetOpen || root.desktopMenuOpen || root.dragActive
            sourceComponent: PanelWindow {
            id: w
            property var modelData: winL.modelData
            screen: modelData
            // read once: a binding that runs again while an unplugged monitor's window is torn down must not touch the dead screen
            readonly property string scrName: modelData ? modelData.name : ""
            property int widgetRevision: root.hub && root.hub.widgets ? root.hub.widgets.rev : 0
            property real widgetScale: root.hub && root.hub.widgets ? root.hub.widgets.widgetScale : 1
            property var layoutMap: {
                var _revision = widgetRevision, _scale = widgetScale, _items = root.items.length, _places = root.places;
                // a removed monitor tears the delegate down; the binding re-evaluates with modelData already null
                if (!modelData) return ({});
                return root.computeLayout(scrName, width, height);
            }
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            Component.onCompleted: {
                var pm = root.takePendingMenu(modelData.name);
                if (pm) dctx.show(pm.item, pm.x, pm.y);
            }
            Connections {
                target: root
                function onMenuOwnerChanged() { if (root.menuOwner !== dctx) dctx.item = undefined; }
            }
            // unplugged with its menu, a sheet or a drag open: nothing else would clear the shared flags, and the desktop menu stays blocked
            Component.onDestruction: {
                if (dctx.open) root.desktopMenuOpen = false;
                if (sheetOpen) root.anySheetOpen = false;
                if (dragActive) root.dragActive = false;
                if (!Quickshell.screens.some(function (sc) { return sc && sc.name === root.activeStackScreen; })) root.activeStack = null;
            }
            WlrLayershell.namespace: "macdesktop"
            WlrLayershell.layer: WlrLayer.Bottom
            WlrLayershell.keyboardFocus: (emojiSheetL.open && !root.picking)
                                         ? WlrKeyboardFocus.Exclusive
                                         : (root.selectionCount > 0 ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None)

            // The whole screen takes the pointer (empty desktop: selection rectangle, right-click menu) EXCEPT
            //   * interactive widgets' buttons (Player, Reminders), which live in the widgets window and still have to be clickable, and
            //   * everything, while the widgets are being edited (the widgets window needs the pointer then).
            mask: Region {
                item: root.widgetsEditing ? null : iconLayer
                regions: widgetHoles.instances
            }
            // the interactive widgets' areas on this screen, cut out of the mask above
            Variants {
                id: widgetHoles
                model: {
                    var revision = w.widgetRevision, wd = root.hub ? root.hub.widgets : null;
                    if (!w.modelData) return [];     // a removed monitor is tearing this window down
                    return wd ? wd.interactiveRects(w.scrName) : [];
                }
                Region {
                    required property var modelData
                    x: modelData.x; y: modelData.y; width: modelData.width; height: modelData.height
                    intersection: Intersection.Subtract
                }
            }

            readonly property bool glassNeeded: previewSheetL.active || picSheetL.active || glyphSheetL.active || emojiSheetL.active
            // the right-click menu's window (DesktopContextOverlay.qml) while it is loaded, and whether its Rename / Add Folder sheet is open
            readonly property var ctxOverlay: ctxL.item
            readonly property bool ctxSheetOpen: !!ctxOverlay && ctxOverlay.sheetOpen
            readonly property bool sheetOpen: ctxSheetOpen || previewSheetL.open || picSheetL.open || glyphSheetL.open || emojiSheetL.open
            readonly property bool stackOpen: root.activeStack !== null && !!modelData && root.activeStackScreen === scrName
            onSheetOpenChanged: root.anySheetOpen = sheetOpen
            onDragActiveChanged: root.dragActive = dragActive
            function closeSheets() { if (ctxOverlay) ctxOverlay.closeSheets(); previewSheetL.open = false; picSheetL.open = false; glyphSheetL.open = false; emojiSheetL.open = false; }
            // puts a sheet in the middle of the band between the top bar and the Dock, off the widgets
            function placeSheet(sh) {
                var top = root.barBottom() + 8;
                var bottom = root.freeBottom(scrName, width, height, (width - sh.width) / 2, (width + sh.width) / 2) - 8;
                var p = root.placeNear(sh.width, sh.height, (width - sh.width) / 2, top + Math.max(0, (bottom - top - sh.height) / 2) - 16, scrName, width, height);
                sh.x = p.x; sh.y = p.y;
            }
            // the centre of an icon, where a sheet grows out of
            function iconCenter(it) {
                var p = it ? layoutMap[it.name] : null;
                return p ? Qt.point(p.x + root.cellW / 2, p.y + (root.iconSize + 20) / 2) : Qt.point(width / 2, height / 2);
            }

            // ── interaction state of this screen ──
            property bool dragActive: false      // icons are being dragged
            property real dragDX: 0
            property real dragDY: 0
            property string dropPath: ""         // icon the dragged ones would land on
            property bool marqueeActive: false
            property real mqX0: 0
            property real mqY0: 0
            property real mqX1: 0
            property real mqY1: 0

            // the icon under a point (the whole cell counts), or null
            function iconAt(x, y) {
                for (var i = 0; i < root.items.length; i++) {
                    var p = layoutMap[root.items[i].name];
                    if (p && x >= p.x + 4 && x <= p.x + root.cellW - 4 && y >= p.y + 2 && y <= p.y + root.cellH - 2) return root.items[i];
                }
                return null;
            }
            // icons touched by the selection rectangle
            function itemsInRect(x0, y0, x1, y1) {
                var l = Math.min(x0, x1), r = Math.max(x0, x1), t = Math.min(y0, y1), b = Math.max(y0, y1), out = [];
                for (var i = 0; i < root.items.length; i++) {
                    var p = layoutMap[root.items[i].name];
                    if (!p) continue;
                    var bx = p.x + (root.cellW - (root.iconSize + 20)) / 2, bw = root.iconSize + 20;
                    if (bx < r && bx + bw > l && p.y < b && p.y + root.cellH - 8 > t) out.push(root.items[i]);
                }
                return out;
            }
            // The icons thrown into the Trash shrink, turn a little and fly into the Trash icon one after the other, then the Trash hops.
            // the Trash icon lifts while a dragged icon is held over it
            property bool trashArmed: false
            property bool dockRevealed: false     // an auto-hidden Dock was brought up because an icon is held at the Dock edge
            property string dockAppArmedKey: ""
            function setDockReveal(on) {
                if (dockRevealed === on) return;
                dockRevealed = on;
                if (root.dock && root.dock.trashReveal) root.dock.trashReveal(scrName, on);
            }
            function updateTrashArmOff() {
                setDockReveal(false);
                if (trashArmed) { trashArmed = false; if (root.dock && root.dock.trashArm) root.dock.trashArm(scrName, false); }
                if (dockAppArmedKey !== "") { dockAppArmedKey = ""; if (root.dock && root.dock.appDropArm) root.dock.appDropArm(scrName, ""); }
            }
            function updateTrashArm(x, y) {
                var pos = (root.dock && root.dock.dockPosition) ? root.dock.dockPosition : "bottom";
                var nearEdge = (pos === "left" && x <= 28) || (pos === "right" && x >= width - 28) || (pos === "bottom" && y >= height - 28);
                if (nearEdge) setDockReveal(true);
                else if (!trashArmed && dockAppArmedKey === "") setDockReveal(false);
                var on = !!(root.dock && root.dock.trashHit && root.dock.trashHit(scrName, x, y));
                if (on !== trashArmed) {
                    trashArmed = on;
                    if (root.dock && root.dock.trashArm) root.dock.trashArm(scrName, on);
                }
                var appKey = (!on && root.dock && root.dock.appDropHit) ? root.dock.appDropHit(scrName, x, y) : "";
                if (appKey !== dockAppArmedKey) {
                    dockAppArmedKey = appKey;
                    if (root.dock && root.dock.appDropArm) root.dock.appDropArm(scrName, appKey);
                }
            }
            function flyToTrash(list, dx, dy, px, py) {
                if (root.dock && root.dock.trashExpect) root.dock.trashExpect();     // this one already animates: the Dock must not hop a second time
                var tc = root.dock && root.dock.trashCenter ? root.dock.trashCenter(scrName) : null;
                var tx = tc ? tc.x : px, ty = tc ? tc.y : py;
                for (var i = 0; i < list.length; i++) {
                    var p = layoutMap[list[i].name];
                    if (!p) continue;
                    flyComp.createObject(flyLayer, { src: root.iconSourceFor(list[i]), size: root.iconSize,
                                                     sx: p.x + dx + root.cellW / 2, sy: p.y + dy + 10 + root.iconSize / 2,
                                                     tx: tx, ty: ty, delay: Math.min(i, 8) * 55 });
                }
                pulseT.interval = 380 + Math.min(list.length - 1, 8) * 55;
                pulseT.restart();
            }
            Timer { id: pulseT; onTriggered: if (w.modelData && root.dock && root.dock.trashPulse) root.dock.trashPulse(w.scrName) }
            // drop the dragged icons: onto a folder / another icon, or snap each to the nearest free cell
            function finishDrag(px, py) {
                var moved = root.selectedItems().filter(function (it) { return !!layoutMap[it.name]; });
                var dx = dragDX, dy = dragDY;
                // decided at the moment of release, before the Dock is allowed to slide away again
                var overTrash = !!(root.dock && root.dock.trashHit && root.dock.trashHit(scrName, px, py));
                var overAppKey = (!overTrash && root.dock && root.dock.appDropHit) ? root.dock.appDropHit(scrName, px, py) : "";
                updateTrashArmOff();
                dragActive = false; dragDX = 0; dragDY = 0; dropPath = "";
                if (moved.length === 0) return;
                var paths = DesktopWidgets.expandStacks(moved).map(function (it) { return it.path; });
                // let go over the Dock's Trash: only now are the dragged icons thrown away
                if (overTrash) {
                    flyToTrash(moved, dx, dy, px, py);
                    root.trashMany(paths);
                    return;
                }
                // let go over any Dock app icon: open the dragged files with that application
                if (overAppKey !== "" && root.dock && root.dock.dropFilesOnApp) {
                    root.dock.dropFilesOnApp(overAppKey, paths);
                    return;
                }
                var target = iconAt(px, py);
                if (target && (target.isStack || root.isSelected(target.path))) target = null;
                if (target && target.isDir) { root.moveMany(paths, target.path); return; }
                if (target && moved.length === 1) { root.combine(paths, target.path); return; }

                var layout = {}, k;
                for (k in layoutMap) layout[k] = layoutMap[k];
                var start = {};
                for (var i = 0; i < moved.length; i++) { start[moved[i].name] = layout[moved[i].name]; delete layout[moved[i].name]; }
                var result = {}, any = false;
                for (var j = 0; j < moved.length; j++) {
                    var n = moved[j].name, o = start[n];
                    var f = root.nearestFreePlace(n, scrName, o.x + dx, o.y + dy, width, height, layout);
                    if (f) { layout[n] = f; result[n] = { x: f.x, y: f.y }; any = true; }
                    else layout[n] = o;
                }
                if (any) root.setPlaces(scrName, result);
            }

            Item {
                id: iconLayer
                anchors.fill: parent
                // A local monitor-sized wallpaper copy is the source for the sheets' glass.
                // It is never visible on screen: opacity 0 (a ShaderEffectSource ignores its source's own opacity, the same idiom the
                // Bar's backdrop uses). Drawn normally it was a full-screen opaque picture that covered the desktop widgets, which is
                // why they vanished on every right-click.
                Item {
                    id: desktopGlassBackdrop
                    anchors.fill: parent
                    z: -1
                    // Always "visible" (it is drawn at opacity 0, so it costs nothing on screen): the wallpaper copy stays decoded and
                    // uploaded, so opening a sheet no longer has to load a screen-sized texture in the middle of the animation.
                    visible: true
                    opacity: 0
                    Rectangle { anchors.fill: parent; color: root.darkMode ? "#242428" : "#e8e8ed" }
                    Image {
                        anchors.fill: parent
                        visible: status === Image.Ready
                        asynchronous: true
                        cache: true
                        smooth: true
                        fillMode: Image.PreserveAspectCrop
                        sourceSize.width: Math.max(1, Math.round(width * 0.5 * Math.max(1, w.devicePixelRatio || 1)))
                        source: w.glassNeeded && w.modelData && root.dock && root.dock.wallpaperFor && root.dock.fileUrl
                            ? FileUrl.fromPath(GlassWall.file(root.hub, root.dock.wallpaperFor(w.scrName), sourceSize.width)) : ""
                    }
                }

                // ── the one pointer handler: select, marquee, drag, open, menu ──
                MouseArea {
                    id: ptr
                    anchors.fill: parent
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    property real px: 0
                    property real py: 0
                    property bool addMode: false          // Ctrl / Shift held at press
                    property var pressedItem: null        // icon the press landed on
                    property string collapseTo: ""        // click on one of several selected icons (no drag) → select just it
                    property var baseSel: ({})            // selection a marquee starts from
                    property bool hadSelectionAtPress: false
                    property bool moved: false
                    property bool ignoring: false         // the press landed on a widget: the desktop does nothing (no menu, no selection)

                    onPressed: mouse => {
                        root.activeStack = null;
                        ignoring = !!w.modelData && root.pointOverWidget(mouse.x, mouse.y, w.scrName);
                        if (ignoring) {
                            // on a widget the desktop does nothing, except offering its settings
                            if (mouse.button === Qt.RightButton) dctx.show({ widget: true }, mouse.x, mouse.y);
                            return;
                        }
                        px = mouse.x; py = mouse.y; moved = false; collapseTo = "";
                        hadSelectionAtPress = root.selectionCount > 0;
                        addMode = (mouse.modifiers & (Qt.ControlModifier | Qt.ShiftModifier)) !== 0;
                        pressedItem = w.iconAt(mouse.x, mouse.y);
                        if (mouse.button === Qt.RightButton) {
                            if (pressedItem) { if (!root.isSelected(pressedItem.path)) root.selectOnly(pressedItem.path); }
                            else root.clearSelection();
                            dctx.show(pressedItem, mouse.x, mouse.y);
                            return;
                        }
                        dctx.item = undefined;
                        if (pressedItem) {
                            if (addMode) root.toggleSelect(pressedItem.path);
                            else if (!root.isSelected(pressedItem.path)) root.selectOnly(pressedItem.path);
                            else if (root.selectionCount > 1) collapseTo = pressedItem.path;
                        } else {
                            baseSel = addMode ? root.selection : ({});
                            if (!addMode) root.clearSelection();
                        }
                    }
                    onPositionChanged: mouse => {
                        if (ignoring || !pressed || !(mouse.buttons & Qt.LeftButton)) return;
                        if (!moved && Math.abs(mouse.x - px) + Math.abs(mouse.y - py) < 6) return;
                        moved = true;
                        if (pressedItem) {
                            if (!root.isSelected(pressedItem.path)) return;   // Ctrl-click that deselected it: nothing to drag
                            w.dragActive = true;
                            w.dragDX = mouse.x - px;
                            w.dragDY = mouse.y - py;
                            var t = w.iconAt(mouse.x, mouse.y);
                            w.updateTrashArm(mouse.x, mouse.y);
                            w.dropPath = (t && !t.isStack && !root.isSelected(t.path) && (t.isDir || root.selectionCount === 1)) ? t.path : "";
                        } else {
                            w.marqueeActive = true;
                            w.mqX0 = px; w.mqY0 = py; w.mqX1 = mouse.x; w.mqY1 = mouse.y;
                            var hit = w.itemsInRect(px, py, mouse.x, mouse.y), m = {};
                            for (var k in baseSel) m[k] = true;
                            for (var i = 0; i < hit.length; i++) m[hit[i].path] = true;
                            root.selection = m;
                        }
                    }
                    onReleased: mouse => {
                        if (ignoring) return;
                        if (w.dragActive) w.finishDrag(mouse.x, mouse.y);
                        else if (!moved && collapseTo !== "") root.selectOnly(collapseTo);
                        else if (!moved && !pressedItem && mouse.button === Qt.LeftButton && !hadSelectionAtPress
                                 && !addMode && !w.sheetOpen && !dctx.open && root.hub && root.hub.wm && root.hub.wm.handleWallpaperClick && w.modelData)
                            root.hub.wm.handleWallpaperClick(w.scrName);
                        w.marqueeActive = false;
                        pressedItem = null;
                    }
                    onCanceled: { w.updateTrashArmOff(); w.dragActive = false; w.dragDX = 0; w.dragDY = 0; w.dropPath = ""; w.marqueeActive = false; pressedItem = null; }
                    onDoubleClicked: mouse => {
                        if (ignoring || mouse.button !== Qt.LeftButton || addMode) return;
                        var it = w.iconAt(mouse.x, mouse.y);
                        if (it && it.isStack) { root.openStack(it, w.scrName); return; }
                        if (it) root.openItem(it);
                    }
                }
                Item {
                    id: desktopKeyCatcher
                    focus: root.selectionCount > 0 && !w.sheetOpen
                    Keys.onSpacePressed: {
                        var sel = root.selectedItems();
                        if (sel.length > 0 && !sel[0].isStack && root.hub && root.hub.quickLook) {
                            root.hub.quickLook.togglePath(sel[0].path);
                        }
                    }
                    Keys.onEscapePressed: {
                        if (root.activeStack !== null) root.activeStack = null;
                        else root.clearSelection();
                    }
                }

                // Expanded Desktop Stack overlay
                Rectangle {
                    id: deskStackPop
                    visible: w.stackOpen
                    z: 45
                    anchors.centerIn: parent
                    width: Math.min(parent.width - 60, 420)
                    height: Math.min(parent.height - 120, Math.max(140, deskStackCol.implicitHeight + 28))
                    radius: 18
                    color: root.darkMode ? Qt.rgba(0.11, 0.11, 0.13, 0.94) : Qt.rgba(0.97, 0.97, 0.98, 0.96)
                    border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }   // a click on the panel itself must not reach the desktop, which closes it
                    Column {
                        id: deskStackCol
                        anchors.fill: parent; anchors.margins: 14; spacing: 8
                        Item {
                            width: parent.width; height: 24
                            Text {
                                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: root.activeStack ? (root.activeStack.stackName + " (" + root.activeStack.stackCount + ")") : ""
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Close"); color: root.accent; font.pixelSize: 12
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.activeStack = null }
                            }
                        }
                        Flickable {
                            width: parent.width; height: Math.min(300, dscList.implicitHeight)
                            contentHeight: dscList.implicitHeight; clip: true
                            Column {
                                id: dscList; width: parent.width; spacing: 4
                                Repeater {
                                    model: root.activeStack ? root.activeStack.stackItems : []
                                    delegate: Rectangle {
                                        id: dscRow; required property var modelData
                                        width: dscList.width; height: 32; radius: 8
                                        color: dscRowMa.containsMouse ? root.accent : "transparent"
                                        Text {
                                            x: 10; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 78; elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: dscRow.modelData.name
                                            color: dscRowMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                            font.family: Fonts.forWeight(Font.Normal, root.fam); font.pixelSize: 12
                                        }
                                        Text {
                                            anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Preview"); color: dscRowMa.containsMouse ? "#FFFFFF" : root.accent; font.pixelSize: 11
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                onClicked: { if (root.hub && root.hub.quickLook) root.hub.quickLook.openPath(dscRow.modelData.path); }
                                            }
                                        }
                                        MouseArea {
                                            id: dscRowMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; z: -1
                                            onClicked: { var p = dscRow.modelData; root.activeStack = null; root.openItem(p); }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                Repeater {
                    model: root.items
                    delegate: DesktopIcon {
                        id: icon
                        lightMode: !root.darkMode
                        required property var modelData
                        required property int index
                        readonly property var place: {
                            var p = w.layoutMap[modelData.name];
                            if (p) return p;
                            var i = index;
                            return { x: Math.max(0, w.width - root.cellW - 16 - (i % 6) * 12),
                                     y: Math.max(0, w.height - root.cellH - 96 - Math.floor(i / 6) * 12) };
                        }
                        readonly property bool moving: w.dragActive && selected
                        visible: place !== null && !root.isTrashHidden(modelData)
                        x: (place ? place.x : 0) + (moving ? w.dragDX : 0)
                        y: (place ? place.y : 0) + (moving ? w.dragDY : 0)
                        Behavior on x { enabled: !icon.moving; NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                        Behavior on y { enabled: !icon.moving; NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                        width: root.cellW; height: root.cellH
                        z: moving ? 10 : 1
                        item: modelData
                        fam: root.fam
                        iconSize: root.iconSize
                        selected: root.isSelected(modelData.path)
                        dropTarget: w.dropPath === modelData.path
                        dragging: moving
                        iconUrl: root.iconSourceFor(modelData)
                        emoji: modelData.isDir ? (root.folderEmoji[modelData.path] || "") : ""
                    }
                }

                // icons flying into the Trash
                Item { id: flyLayer; anchors.fill: parent; z: 80 }
                Component {
                    id: flyComp
                    Item {
                        id: g
                        property string src: ""
                        property real size: 48
                        property real sx: 0
                        property real sy: 0
                        property real tx: 0
                        property real ty: 0
                        property int delay: 0
                        width: size; height: size
                        x: sx - size / 2; y: sy - size / 2
                        transformOrigin: Item.Center
                        Image {
                            anchors.fill: parent
                            source: g.src
                            sourceSize: Qt.size(g.size * 2, g.size * 2)
                            fillMode: Image.PreserveAspectFit
                            asynchronous: true
                            smooth: true
                        }
                        SequentialAnimation {
                            running: true
                            PauseAnimation { duration: g.delay }
                            ParallelAnimation {
                                NumberAnimation { target: g; property: "x"; to: g.tx - g.size / 2; duration: 380; easing.type: Easing.InOutQuad }
                                // up a little first, then down into the Dock: a short arc instead of a straight line
                                SequentialAnimation {
                                    NumberAnimation { target: g; property: "y"; to: Math.min(g.sy, g.ty) - g.size * 0.35 - g.size / 2; duration: 140; easing.type: Easing.OutCubic }
                                    NumberAnimation { target: g; property: "y"; to: g.ty - g.size / 2; duration: 240; easing.type: Easing.InCubic }
                                }
                                NumberAnimation { target: g; property: "scale"; to: 0.28; duration: 380; easing.type: Easing.InCubic }
                                NumberAnimation { target: g; property: "rotation"; to: -14; duration: 380; easing.type: Easing.InOutQuad }
                                SequentialAnimation {
                                    PauseAnimation { duration: 230 }
                                    NumberAnimation { target: g; property: "opacity"; to: 0; duration: 150 }
                                }
                            }
                            ScriptAction { script: g.destroy() }
                        }
                    }
                }

                // selection rectangle
                Rectangle {
                    visible: w.marqueeActive
                    x: Math.min(w.mqX0, w.mqX1); y: Math.min(w.mqY0, w.mqY1)
                    width: Math.abs(w.mqX1 - w.mqX0); height: Math.abs(w.mqY1 - w.mqY0)
                    radius: 4
                    color: Qt.rgba(1, 1, 1, 0.12)
                    border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.45)
                    z: 5
                }

                // Right-click menu: its rows and what they do live here, the menu itself is drawn by DesktopContextOverlay.qml in a
                // window of its own on the Top layer (this window is on the Bottom layer, under every app window, so a menu drawn
                // here was cut off by any window next to the click). The Rename and Add Folder to Desktop sheets live there too.
                QtObject {
                    id: dctx
                    property var item: undefined
                    readonly property bool open: item !== undefined
                    onOpenChanged: {
                        if (open) root.menuOwner = dctx;
                        else if (root.menuOwner !== dctx) return;      // another screen's menu took over and is still open
                        root.desktopMenuOpen = open;
                    }
                    property real clickX: 0
                    property real clickY: 0
                    signal shown()          // a new right-click: the overlay places the menu for it
                    // Holding the Scope here keeps the menu's actions working: looking "root" up from inside the
                    // delegate's handler fails at runtime, which is what used to make Move to Trash do nothing.
                    readonly property var app: root
                    // The rows are fixed when the menu opens and kept until it has finished fading out. They used to be bound to `item`,
                    // so on dismiss (item → undefined) the menu turned into the empty-desktop menu for the length of its fade-out.
                    property var menuModel: []
                    function buildModel(it) {
                        var a = dctx.app, hasDir = a.selectedItems().some(function (x) { return x.isDir; });
                        if (it && it.widget) return [{ t: "Widget Settings\u2026", k: "widgets" }];
                        if (!it && !a.enabled) return [{ t: "Desktop Settings\u2026", k: "settings" }, { t: "Change Wallpaper\u2026", k: "wallpaper" }];
                        if (!it) return [{ t: "New Folder", k: "newfolder" }, { t: "Add Folder to Desktop\u2026", k: "link" },
                                         { t: "sep" },
                                         { t: "Use Stacks", k: "stacks", checked: a.useStacks },
                                         { t: "Group Stacks By: %1", arg: a.stackGroupBy === "date" ? "Date" : "Kind", k: "stackmode" },
                                         { t: "sep" }, { t: "Desktop Settings\u2026", k: "settings" }, { t: "Change Wallpaper\u2026", k: "wallpaper" }];
                        // a stack is no file: nothing to rename, copy, share or colour
                        if (a.selectedItems().some(function (x) { return x.isStack; }))
                            return [{ t: "Open", k: "open" }, { t: "sep" }, { t: "Move to Trash", k: "trash", danger: true }];
                        var m = [{ t: "Open", k: "open" }];
                        if (a.selectionCount <= 1) { m.push({ t: "Quick Preview", k: "ql" }); m.push({ t: "Rename\u2026", k: "rename" }); }
                        if (hasDir) { m.push({ t: "sep" }); m.push({ t: "colors" }); m.push({ t: "Folder Icon\u2026", k: "glyph" }); m.push({ t: "Folder Emoji\u2026", k: "emoji" }); }
                        m.push({ t: "sep" });
                        if (a.selectionCount <= 1) {
                            m.push({ t: "Share via AirDrop\u2026", k: "share" });
                            m.push({ t: "Copy Path", k: "copy" });
                        }
                        m.push({ t: "Move to Trash", k: "trash", danger: true });
                        m.push({ t: "sep" }); m.push({ t: "New Folder", k: "newfolder" });
                        return m;
                    }
                    function show(it, mx, my) {
                        menuModel = buildModel(it);
                        clickX = mx; clickY = my;
                        item = it;
                        shown();
                    }
                    function run(k) {
                        var a = dctx.app, it = dctx.item, sel = a.selectedItems();
                        if (k === "open" && it) {
                            for (var i = 0; i < sel.length; i++) {
                                if (sel[i].isStack) a.openStack(sel[i], w.scrName);
                                else a.openItem(sel[i]);
                            }
                        }
                        else if (k === "ql" && it) {
                            if (a.hub && a.hub.quickLook && !it.isStack) a.hub.quickLook.openPath(it.path);
                            else if (it.kind === "Image") picSheetL.begin(it);
                            else previewSheetL.begin(it);
                        }
                        else if (k === "stacks") a.setStacks(!a.useStacks, a.stackGroupBy);
                        else if (k === "stackmode") a.setStacks(a.useStacks, a.stackGroupBy === "kind" ? "date" : "kind");
                        else if (k === "rename" && it) w.ctxOverlay.beginRename(it);
                        else if (k === "link") w.ctxOverlay.beginLink();
                        else if (k === "settings" && a.dock) a.dock.openPrefs("dock");
                        else if (k === "widgets" && a.dock) a.dock.openPrefs("widgets");
                        else if (k === "glyph") glyphSheetL.begin(sel.filter(function (s2) { return s2.isDir; }).map(function (s2) { return s2.path; }));
                        else if (k === "emoji") emojiSheetL.begin(sel.filter(function (s2) { return s2.isDir; }));
                        else if (k.indexOf("color:") === 0) {
                            var dirs = sel.filter(function (s2) { return s2.isDir; }).map(function (s2) { return s2.path; });
                            a.setFolderColor(dirs, k.substring(6));
                        }
                        else if (k === "copy" && it) Quickshell.execDetached(["sh", "-c", "printf '%s' \"$1\" | wl-copy", "sh", it.path]);
                        else if (k === "share" && it && a.hub && a.hub.eco) a.hub.eco.shareFile(it.path);
                        else if (k === "trash" && it) {
                            w.flyToTrash(sel, 0, 0, dctx.clickX, dctx.clickY);      // the same fly-into-the-Trash as a drag and drop
                            a.trashMany(DesktopWidgets.expandStacks(sel).map(function (s) { return s.path; }));
                        }
                        else if (k === "newfolder") a.newFolder(w);
                        else if (k === "wallpaper" && a.dock) a.dock.openPrefs("wallpaper");
                        // closed last, so a sheet opened above (Rename, Add Folder) keeps the overlay window mapped
                        dctx.item = undefined;
                    }
                }
                // the overlay window: built on the first right-click, dropped 45 s after the menu and its sheets closed
                Loader {
                    id: ctxL
                    readonly property bool open: dctx.open || w.ctxSheetOpen
                    active: false
                    onOpenChanged: if (open) { ctxIdleT.stop(); active = true; } else ctxIdleT.restart()
                    Timer { id: ctxIdleT; interval: 45000; onTriggered: if (!ctxL.open) { ctxL.active = false; gc(); } }
                    Component.onCompleted: ctxL.setSource(Qt.resolvedUrl("DesktopContextOverlay.qml"), { app: root, ctx: dctx, host: w, screen: w.modelData })
                }
                // click outside a sheet closes it
                MouseArea {
                    anchors.fill: parent
                    z: 55
                    visible: w.sheetOpen
                    enabled: w.sheetOpen && !root.picking
                    acceptedButtons: Qt.AllButtons
                    onPressed: w.closeSheets()
                }

                // ───────── Quick Preview ─────────
                Loader {
                    id: previewSheetL
                    property bool open: false
                    property alias settleTimer: previewSettleT
                    property var pendingBegin: null
                    readonly property int probeCap: 4096
                    active: open || settleTimer.running
                    onOpenChanged: { if (open) settleTimer.stop(); else if (active) settleTimer.restart(); }
                    // the sheet takes the request itself, at once or as soon as it is built
                    function begin(it) {
                        settleTimer.restart();
                        pendingBegin = it;
                    }
                    Timer { id: previewSettleT; interval: 30000; onTriggered: if (!previewSheetL.open) Qt.callLater(function () { gc(); }) }
                    sourceComponent: DesktopSheet {
                    id: previewSheet
                    function takeBegin() { var v = previewSheetL.pendingBegin; if (v === null) return; previewSheetL.pendingBegin = null; previewSheet.begin(v); }
                    Component.onCompleted: takeBegin()
                    Connections { target: previewSheetL; function onPendingBeginChanged() { previewSheet.takeBegin(); } }
                    open: previewSheetL.open
                    z: 60
                    property var item: null
                    title: I18n.tr("Quick Preview")
                    backdrop: desktopGlassBackdrop
                    dark: root.darkMode
                    fam: root.fam
                    k: root.dock ? root.dock.labelK : 1
                    contentW: 400
                    // The size is fixed when the sheet opens. The rows used to arrive (and the sheet grow) AFTER it had opened, which
                    // rebuilt the whole glass (canvases, mask, blur) in the middle of the animation. Now the sheet waits for the
                    // file info (a few ms), sizes itself once, then opens.
                    property int lockedRows: 4
                    property bool pending: false
                    contentH: 96 + lockedRows * 20 + 18
                    onCloseRequested: previewSheetL.open = false
                    function begin(it) {
                        item = it;
                        pending = true;
                        pvWait.restart();
                        root.loadInfo(it);           // root.info is reset here; openNow() runs from onInfoChanged once it is filled
                    }
                    function openNow() {
                        if (!pending) return;
                        pending = false; pvWait.stop();
                        lockedRows = pvRows.length;
                        w.placeSheet(previewSheet);
                        var c = w.iconCenter(item);
                        ox = c.x - x; oy = c.y - y;
                        previewSheetL.open = true;
                    }
                    Timer { id: pvWait; interval: 400; onTriggered: previewSheet.openNow() }
                    Connections { target: root; function onInfoChanged() { if (previewSheet.pending && root.info && root.info.ready) previewSheet.openNow(); } }
                    // rows of "label / value"
                    readonly property var pvRows: {
                        var it = item, f = root.info, r = [];
                        if (!it) return r;
                        var n = Number(f.extra);
                        r.push([I18n.tr("Size"), it.isDir ? (f.ready ? n + " " + (n === 1 ? I18n.tr("item") : I18n.tr("items")) : "—") : (Units.size(f.size, Qt.locale().decimalPoint) || "\u2014")]);
                        r.push([I18n.tr("Created"), root.fmtDate(f.birth)]);
                        r.push([I18n.tr("Modified"), root.fmtDate(f.mod)]);
                        if (it.kind === "Image" && f.dims) r.push([I18n.tr("Dimensions"), f.dims.replace("x", " × ")]);
                        else if (it.kind === "Image" && probe.status === Image.Ready && Math.max(probe.implicitWidth, probe.implicitHeight) < previewSheet.probeCap) r.push([I18n.tr("Dimensions"), probe.implicitWidth + " × " + probe.implicitHeight]);
                        r.push([I18n.tr("Where"), root.dir]);
                        if (f.link) r.push([I18n.tr("Links to"), f.link]);
                        if (f.perms) r.push([I18n.tr("Permissions"), f.perms + (f.owner ? "  •  " + f.owner : "")]);
                        return r;
                    }
                    // fallback only: decodes the whole image, so it loads just when the header read (root.info.dims) found nothing.
                    // Decoded at most probeCap px a side (a huge picture no longer takes its full size in RAM); a capped decode
                    // has no exact size, so the Dimensions row is left out then.
                    readonly property int probeCap: 4096
                    Image { id: probe; visible: false; asynchronous: true; sourceSize: Qt.size(previewSheet.probeCap, previewSheet.probeCap)
                            source: previewSheet.item && previewSheet.item.kind === "Image" && root.info.ready && !root.info.dims ? FileUrl.fromPath(previewSheet.item.path) : "" }
                    Item {
                        anchors.fill: parent
                        Image {
                            id: pvIcon
                            x: Math.round(18 * previewSheet.k); y: Math.round(2 * previewSheet.k)
                            width: Math.round(76 * previewSheet.k); height: width
                            asynchronous: true; smooth: true; mipmap: true
                            fillMode: previewSheet.item && previewSheet.item.kind === "Image" ? Image.PreserveAspectCrop : Image.PreserveAspectFit
                            sourceSize: Qt.size(256, 256)
                            source: previewSheet.item ? root.iconSourceFor(previewSheet.item) : ""
                        }
                        Column {
                            x: pvIcon.x + pvIcon.width + Math.round(16 * previewSheet.k)
                            y: Math.round(8 * previewSheet.k)
                            width: previewSheet.width - x - Math.round(18 * previewSheet.k)
                            spacing: Math.round(4 * previewSheet.k)
                            Text {
                                width: parent.width
                                textFormat: Text.PlainText
                                text: previewSheet.item ? (previewSheet.item.isApp ? previewSheet.item.name.replace(/\.desktop$/i, "") : previewSheet.item.name) : ""
                                color: previewSheet.fg
                                font.family: root.fam; font.weight: Font.DemiBold; font.pixelSize: Math.max(11, Math.round(15 * previewSheet.k))
                                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideMiddle
                            }
                            Text {
                                width: parent.width
                                textFormat: Text.PlainText
                                text: previewSheet.item ? root.kindOf(previewSheet.item, root.info) : ""
                                color: previewSheet.fg2
                                font.family: root.fam; font.pixelSize: Math.max(9, Math.round(12 * previewSheet.k))
                                elide: Text.ElideRight
                            }
                        }
                        Column {
                            x: Math.round(18 * previewSheet.k)
                            y: Math.round(92 * previewSheet.k)
                            width: previewSheet.width - 2 * x
                            spacing: 0
                            Repeater {
                                model: previewSheet.pvRows
                                delegate: Item {
                                    id: pr
                                    required property var modelData
                                    width: parent.width; height: Math.round(20 * previewSheet.k)
                                    Text {
                                        width: Math.round(88 * previewSheet.k)
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: pr.modelData[0]
                                        color: previewSheet.fg2
                                        font.family: root.fam; font.pixelSize: Math.max(9, Math.round(12 * previewSheet.k))
                                    }
                                    Text {
                                        x: Math.round(92 * previewSheet.k)
                                        width: parent.width - x
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: pr.modelData[1]
                                        color: previewSheet.fg
                                        font.family: root.fam; font.pixelSize: Math.max(9, Math.round(12 * previewSheet.k))
                                        elide: Text.ElideMiddle
                                    }
                                }
                            }
                        }
                    }
                }
                }

                // ───────── Quick Preview of a picture ─────────
                // Light weight on purpose (see PictureSheet.qml): the glass sheet repaints CPU canvases whenever it changes size, which
                // is what made big pictures lag.
                Loader {
                    id: picSheetL
                    property bool open: false
                    property alias settleTimer: picSettleT
                    property var pendingBegin: null
                    active: open || settleTimer.running
                    onOpenChanged: { if (open) settleTimer.stop(); else if (active) settleTimer.restart(); }
                    // the sheet takes the request itself, at once or as soon as it is built
                    function begin(it) {
                        settleTimer.restart();
                        pendingBegin = it;
                    }
                    Timer { id: picSettleT; interval: 30000; onTriggered: if (!picSheetL.open) Qt.callLater(function () { gc(); }) }
                    sourceComponent: PictureSheet {
                    id: picSheet
                    function takeBegin() { var v = picSheetL.pendingBegin; if (v === null) return; picSheetL.pendingBegin = null; picSheet.begin(v); }
                    Component.onCompleted: takeBegin()
                    Connections { target: picSheetL; function onPendingBeginChanged() { picSheet.takeBegin(); } }
                    open: picSheetL.open
                    z: 60
                    backdrop: desktopGlassBackdrop
                    dark: root.darkMode
                    fam: root.fam
                    k: root.dock ? root.dock.labelK : 1
                    maxW: w.width * 0.30 - 2 * pad
                    maxH: w.height * 0.30 - headH - pad - Math.round(2 * k)
                    property bool pending: false
                    onCloseRequested: picSheetL.open = false
                    function begin(it) {
                        item = it;
                        var url = FileUrl.fromPath(it.path);
                        pending = true;
                        pendTimer.restart();
                        freeTimer.stop();
                        if (source === url && loaded) { openNow(); return; }
                        if (source === url && status === Image.Error) { fallback(); return; }
                        source = url;                       // opens from onPictureReady once it has been decoded
                    }
                    function openNow() {
                        pending = false; pendTimer.stop();
                        w.placeSheet(picSheet);
                        picSheetL.open = true;
                    }
                    // a picture that cannot be read (or takes far too long) falls back to the info card
                    function fallback() {
                        var it = item;
                        pending = false; pendTimer.stop();
                        if (it) previewSheetL.begin(it);
                    }
                    onPictureReady: if (pending) openNow()
                    onPictureFailed: if (pending) fallback()
                    Timer { id: pendTimer; interval: 3000; onTriggered: picSheet.fallback() }
                    // once it has closed, let go of the picture so it does not stay in memory
                    Timer { id: freeTimer; interval: 600; onTriggered: if (!picSheetL.open && !picSheet.pending) picSheet.source = "" }
                    onOpenChanged: { if (open) freeTimer.stop(); else freeTimer.restart(); }
                }
                }

                // ───────── Folder Icon (pick the symbol on a folder) ─────────
                Loader {
                    id: glyphSheetL
                    property bool open: false
                    property alias settleTimer: glyphSettleT
                    property var pendingBegin: null
                    active: open || settleTimer.running
                    onOpenChanged: { if (open) settleTimer.stop(); else if (active) settleTimer.restart(); }
                    // the sheet takes the request itself, at once or as soon as it is built
                    function begin(p) {
                        settleTimer.restart();
                        pendingBegin = p;
                    }
                    Timer { id: glyphSettleT; interval: 30000; onTriggered: if (!glyphSheetL.open) Qt.callLater(function () { gc(); }) }
                    sourceComponent: DesktopSheet {
                    id: glyphSheet
                    function takeBegin() { var v = glyphSheetL.pendingBegin; if (v === null) return; glyphSheetL.pendingBegin = null; glyphSheet.begin(v); }
                    Component.onCompleted: takeBegin()
                    Connections { target: glyphSheetL; function onPendingBeginChanged() { glyphSheet.takeBegin(); } }
                    open: glyphSheetL.open
                    z: 60
                    property var paths: []
                    readonly property int cols: 6
                    readonly property var cells: [""].concat(root.glyphList)
                    readonly property int rows: Math.ceil(cells.length / cols)
                    // the folder colour the previews are drawn in (that of the first chosen folder)
                    readonly property string tint: paths.length > 0 ? (root.folderColors[paths[0]] || "") : ""
                    title: I18n.tr("Folder Icon")
                    backdrop: desktopGlassBackdrop
                    dark: root.darkMode
                    fam: root.fam
                    k: root.dock ? root.dock.labelK : 1
                    contentW: cols * 64 + 28
                    contentH: rows * 76 + 14
                    onCloseRequested: glyphSheetL.open = false
                    onHeightChanged: if (open) w.placeSheet(glyphSheet)
                    function begin(p) {
                        if (!p || p.length === 0) return;
                        if (!glyphScan.requested) {
                            glyphScan.requested = true;
                            glyphScan.running = true;
                        }
                        paths = p;
                        w.placeSheet(glyphSheet);
                        ox = width / 2; oy = height / 2;
                        glyphSheetL.open = true;
                    }
                    function pick(g) { root.setFolderGlyph(paths, g); glyphSheetL.open = false; }
                    Grid {
                        x: Math.round(14 * glyphSheet.k); y: Math.round(4 * glyphSheet.k)
                        columns: glyphSheet.cols
                        Repeater {
                            model: glyphSheet.visible ? glyphSheet.cells : []
                            delegate: Item {
                                id: gcell
                                required property string modelData
                                width: Math.round(64 * glyphSheet.k); height: Math.round(76 * glyphSheet.k)
                                readonly property string src: modelData === "" ? "" : root.glyphIcon(glyphSheet.tint, modelData)
                                readonly property bool current: glyphSheet.paths.length > 0 && (root.folderGlyphs[glyphSheet.paths[0]] || "") === modelData
                                Rectangle {
                                    anchors.fill: parent; anchors.margins: Math.round(2 * glyphSheet.k)
                                    radius: Math.round(10 * glyphSheet.k)
                                    color: gMa.containsMouse ? (glyphSheet.dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.09)) : "transparent"
                                    border.width: gcell.current ? 2 : 0
                                    border.color: root.accent
                                }
                                Image {
                                    x: Math.round((parent.width - width) / 2); y: Math.round(8 * glyphSheet.k)
                                    width: Math.round(40 * glyphSheet.k); height: width
                                    sourceSize: Qt.size(width * 2, height * 2)
                                    asynchronous: true; cache: true; smooth: true
                                    fillMode: Image.PreserveAspectFit
                                    source: gcell.modelData !== "" ? Quickshell.iconPath(("folder_color_" + (glyphSheet.tint || "blue") + "_" + gcell.modelData).replace(/[^A-Za-z0-9_-]/g, "_"), true)
                                        : ((glyphSheet.tint !== "" && Quickshell.iconPath(("folder_color_" + glyphSheet.tint).replace(/[^A-Za-z0-9_-]/g, "_"), true) !== "") ? Quickshell.iconPath(("folder_color_" + glyphSheet.tint).replace(/[^A-Za-z0-9_-]/g, "_"), true)
                                           : Quickshell.iconPath("folder", "application-x-executable"))
                                }
                                Text {
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    y: Math.round(52 * glyphSheet.k)
                                    width: parent.width - 4; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                    text: gcell.modelData === "" ? I18n.tr("Default") : gcell.modelData.charAt(0).toUpperCase() + gcell.modelData.slice(1)
                                    color: glyphSheet.fg2
                                    font.family: root.fam; font.pixelSize: Math.max(8, Math.round(11 * glyphSheet.k))
                                }
                                MouseArea { id: gMa; anchors.fill: parent; hoverEnabled: true; onClicked: glyphSheet.pick(gcell.modelData) }
                            }
                        }
                    }
                }
                }

                // ───────── Folder Emoji (put any emoji on a folder) ─────────
                // A live preview of the folder on top, a search / paste bar, the category tabs and the full emoji set. Tapping an emoji puts it
                // on the folder at once (tap the chosen one again, or "Remove Emoji", to take it off). The sheet stays open until Done.
                Loader {
                    id: emojiSheetL
                    property bool open: false
                    property alias settleTimer: emojiSettleT
                    property var pendingBegin: null
                    active: open || settleTimer.running
                    onOpenChanged: { if (open) settleTimer.stop(); else if (active) settleTimer.restart(); }
                    // the sheet takes the request itself, at once or as soon as it is built
                    function begin(list) {
                        settleTimer.restart();
                        pendingBegin = list;
                    }
                    Timer { id: emojiSettleT; interval: 30000; onTriggered: if (!emojiSheetL.open) Qt.callLater(function () { gc(); }) }
                    sourceComponent: DesktopSheet {
                    id: emojiSheet
                    function takeBegin() { var v = emojiSheetL.pendingBegin; if (v === null) return; emojiSheetL.pendingBegin = null; emojiSheet.begin(v); }
                    Component.onCompleted: takeBegin()
                    Connections { target: emojiSheetL; function onPendingBeginChanged() { emojiSheet.takeBegin(); } }
                    open: emojiSheetL.open
                    z: 60
                    property var items: []
                    property var paths: []
                    property int cat: 0
                    property string query: ""
                    readonly property bool searching: query !== ""
                    readonly property string current: paths.length > 0 ? (root.folderEmoji[paths[0]] || "") : ""
                    readonly property var catIcons: ["😀", "👋", "🐻", "🍔", "✈️", "⚽", "💡", "🔣", "🏳️"]
                    readonly property var shown: {
                        var out = [], L = EmojiData.list, q = query.toLowerCase();
                        for (var i = 0; i < L.length; i++) {
                            if (q !== "" ? L[i][4].indexOf(q) >= 0 : L[i][3] === cat) out.push(L[i][0]);
                        }
                        return out;
                    }
                    readonly property color hoverBg: dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                    readonly property color pillBg: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                    title: I18n.tr("Folder Emoji")
                    backdrop: desktopGlassBackdrop
                    dark: root.darkMode
                    fam: root.fam
                    k: root.dock ? root.dock.labelK : 1
                    contentW: 372
                    contentH: 424
                    onCloseRequested: emojiSheetL.open = false
                    function begin(list) {
                        if (!list || list.length === 0) return;
                        items = list;
                        paths = list.map(function (it) { return it.path; });
                        cat = 0; query = ""; emojiIn.text = "";
                        w.placeSheet(emojiSheet);
                        ox = width / 2; oy = height / 2;
                        emojiSheetL.open = true;
                        Qt.callLater(function () { emojiIn.forceActiveFocus(); });
                    }
                    function apply(e) { root.setFolderEmoji(paths, e); }
                    function tap(e) { apply(current === e ? "" : e); }
                    function pasteIn() { if (!pasteProc.running) pasteProc.running = true; }
                    Process {
                        id: pasteProc
                        command: ["sh", "-c", "wl-paste -n 2>/dev/null | head -c 96"]
                        stdout: StdioCollector {
                            onStreamFinished: {
                                var e = root.firstEmoji(text);
                                if (e !== "") { emojiSheet.apply(e); emojiIn.text = ""; emojiSheet.query = ""; }
                            }
                        }
                    }

                    // ── live preview ──
                    Item {
                        id: hero
                        x: 0; y: 0; width: parent.width; height: Math.round(104 * emojiSheet.k)
                        readonly property real isz: Math.round(68 * emojiSheet.k)
                        Image {
                            id: heroImg
                            x: Math.round((parent.width - width) / 2); y: Math.round(2 * emojiSheet.k)
                            width: hero.isz; height: hero.isz
                            sourceSize: Qt.size(width * 2, height * 2)
                            asynchronous: true; cache: true; smooth: true; mipmap: true
                            fillMode: Image.PreserveAspectFit
                            source: emojiSheet.items.length > 0 ? root.iconSourceFor(emojiSheet.items[0]) : ""
                        }
                        Text {
                            visible: emojiSheet.current !== ""
                            x: heroImg.x + Math.round((heroImg.width - width) / 2)
                            y: heroImg.y + Math.round(heroImg.height * 0.30)
                            textFormat: Text.PlainText
                            text: emojiSheet.current
                            font.pixelSize: Math.round(hero.isz * 0.46)
                            renderType: Text.QtRendering
                        }
                        Text {
                            x: Math.round(24 * emojiSheet.k); y: heroImg.y + hero.isz + Math.round(6 * emojiSheet.k)
                            width: parent.width - 2 * x
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideMiddle
                            textFormat: Text.PlainText
                            text: emojiSheet.items.length > 1 ? (emojiSheet.items.length + " " + I18n.tr("folders"))
                                                              : (emojiSheet.items.length === 1 ? emojiSheet.items[0].name : "")
                            color: emojiSheet.fg2
                            font.family: root.fam; font.pixelSize: Math.max(9, Math.round(12 * emojiSheet.k))
                        }
                    }

                    // ── search / paste bar ──
                    Rectangle {
                        id: emojiBar
                        x: Math.round(16 * emojiSheet.k); y: Math.round(108 * emojiSheet.k)
                        width: emojiSheet.width - 2 * x - pasteBtn.width - Math.round(8 * emojiSheet.k)
                        height: Math.round(34 * emojiSheet.k)
                        radius: height / 2
                        color: emojiSheet.pillBg
                        border.width: emojiIn.activeFocus ? 1.5 : 0
                        border.color: root.accent
                        TextInput {
                            id: emojiIn
                            anchors.fill: parent; anchors.leftMargin: Math.round(16 * emojiSheet.k); anchors.rightMargin: Math.round(16 * emojiSheet.k)
                            verticalAlignment: TextInput.AlignVCenter
                            color: root.darkMode ? "white" : "#1d1d1f"
                            selectionColor: root.accent
                            font.family: root.fam; font.pixelSize: Math.max(10, Math.round(14 * emojiSheet.k))
                            selectByMouse: true
                            clip: true
                            // plain words search the emoji by name; an emoji typed or pasted here goes onto the folder
                            onTextEdited: {
                                var t = text;
                                if (/^[\x00-\x7f]*$/.test(t)) { emojiSheet.query = t.trim(); }
                                else {
                                    var e = root.firstEmoji(t);
                                    if (e !== "") emojiSheet.apply(e);
                                    text = ""; emojiSheet.query = "";
                                }
                            }
                            Keys.onEscapePressed: emojiSheetL.open = false
                            onAccepted: emojiSheetL.open = false
                            Text {
                                visible: emojiIn.text === ""
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Search, or paste an emoji")
                                color: emojiSheet.fg2
                                font: emojiIn.font
                            }
                        }
                    }
                    Rectangle {
                        id: pasteBtn
                        x: emojiSheet.width - width - Math.round(16 * emojiSheet.k); y: emojiBar.y
                        width: Math.round(76 * emojiSheet.k); height: emojiBar.height
                        radius: height / 2
                        color: pbMa.pressed ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.26) : Qt.rgba(0, 0, 0, 0.16))
                                            : (pbMa.containsMouse ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.12)) : emojiSheet.pillBg)
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr("Paste")
                            color: emojiSheet.fg
                            font.family: root.fam; font.weight: Font.Medium; font.pixelSize: Math.max(10, Math.round(13 * emojiSheet.k))
                        }
                        MouseArea { id: pbMa; anchors.fill: parent; hoverEnabled: true; onClicked: emojiSheet.pasteIn() }
                    }

                    // ── category tabs (replaced by a result count while searching) ──
                    Item {
                        id: tabs
                        x: Math.round(16 * emojiSheet.k); y: Math.round(150 * emojiSheet.k)
                        width: Math.round(340 * emojiSheet.k); height: Math.round(30 * emojiSheet.k)
                        Row {
                            visible: !emojiSheet.searching
                            Repeater {
                                model: emojiSheet.catIcons
                                delegate: Item {
                                    required property int index
                                    required property string modelData
                                    width: Math.round(340 * emojiSheet.k / 9); height: tabs.height
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: Math.round(32 * emojiSheet.k); height: Math.round(26 * emojiSheet.k); radius: height / 2
                                        color: emojiSheet.cat === index ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.13))
                                                                        : (tbMa.containsMouse ? emojiSheet.hoverBg : "transparent")
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        textFormat: Text.PlainText
                                        text: modelData
                                        opacity: emojiSheet.cat === index ? 1 : 0.62
                                        font.pixelSize: Math.max(10, Math.round(16 * emojiSheet.k))
                                    }
                                    MouseArea { id: tbMa; anchors.fill: parent; hoverEnabled: true; onClicked: { emojiSheet.cat = index; grid.positionViewAtBeginning(); } }
                                }
                            }
                        }
                        Text {
                            visible: emojiSheet.searching
                            anchors.verticalCenter: parent.verticalCenter
                            x: Math.round(4 * emojiSheet.k)
                            textFormat: Text.PlainText
                            text: emojiSheet.shown.length === 0 ? I18n.tr("No emoji found") : (emojiSheet.shown.length + " " + I18n.tr("results"))
                            color: emojiSheet.fg2
                            font.family: root.fam; font.pixelSize: Math.max(9, Math.round(12 * emojiSheet.k))
                        }
                    }
                    Rectangle {
                        x: Math.round(16 * emojiSheet.k); y: Math.round(184 * emojiSheet.k)
                        width: emojiSheet.width - 2 * x; height: 1
                        color: emojiSheet.dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.09)
                    }

                    // ── the emoji ──
                    GridView {
                        id: grid
                        x: Math.round(16 * emojiSheet.k); y: Math.round(190 * emojiSheet.k)
                        width: Math.round(340 * emojiSheet.k); height: Math.round(178 * emojiSheet.k)
                        clip: true
                        cellWidth: Math.round(340 * emojiSheet.k / 8); cellHeight: Math.round(38 * emojiSheet.k)
                        boundsBehavior: Flickable.StopAtBounds
                        model: emojiSheet.shown
                        delegate: Item {
                            id: ec
                            required property string modelData
                            width: grid.cellWidth; height: grid.cellHeight
                            readonly property bool chosen: emojiSheet.current === modelData
                            Rectangle {
                                anchors.fill: parent; anchors.margins: Math.round(2 * emojiSheet.k)
                                radius: Math.round(9 * emojiSheet.k)
                                color: ec.chosen ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.38) : (ecMa.containsMouse ? emojiSheet.hoverBg : "transparent")
                                border.width: ec.chosen ? 1.5 : 0
                                border.color: root.accent
                            }
                            Text {
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: ec.modelData
                                font.pixelSize: Math.max(10, Math.round(22 * emojiSheet.k))
                                renderType: Text.QtRendering
                            }
                            MouseArea { id: ecMa; anchors.fill: parent; hoverEnabled: true; onClicked: emojiSheet.tap(ec.modelData) }
                        }
                    }

                    // ── footer: remove / done ──
                    Rectangle {
                        id: removeBtn
                        readonly property bool live: emojiSheet.current !== ""
                        x: Math.round(16 * emojiSheet.k); y: Math.round(378 * emojiSheet.k)
                        width: Math.round(128 * emojiSheet.k); height: Math.round(34 * emojiSheet.k)
                        radius: height / 2
                        opacity: live ? 1 : 0.38
                        color: live && rmMa.containsMouse ? Qt.rgba(1, 0.27, 0.23, 0.26) : Qt.rgba(1, 0.27, 0.23, 0.14)
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr("Remove Emoji")
                            color: root.darkMode ? "#FF6A5F" : root.dangerLight
                            font.family: root.fam; font.weight: Font.Medium; font.pixelSize: Math.max(10, Math.round(13 * emojiSheet.k))
                        }
                        MouseArea { id: rmMa; anchors.fill: parent; hoverEnabled: true; enabled: removeBtn.live; onClicked: emojiSheet.apply("") }
                    }
                    Rectangle {
                        x: emojiSheet.width - width - Math.round(16 * emojiSheet.k); y: removeBtn.y
                        width: Math.round(92 * emojiSheet.k); height: removeBtn.height
                        radius: height / 2
                        color: dnMa.pressed ? Qt.darker(root.accent, 1.2) : root.accent
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr("Done")
                            color: "white"
                            font.family: root.fam; font.weight: Font.DemiBold; font.pixelSize: Math.max(10, Math.round(13 * emojiSheet.k))
                        }
                        MouseArea { id: dnMa; anchors.fill: parent; onClicked: emojiSheetL.open = false }
                    }
                }
                }

            }
            }
        }
    }

    // a .desktop file's icon, read out of the file itself: path → Icon= value for every .desktop on the Desktop, read
    // with one grep per changed scan. appIcon() only looks it up, so a binding never queues work.
    property var appIconNames: ({})
    function appIcon(path) {
        var name = appIconNames[path] || "";
        if (name === "") return Quickshell.iconPath("application-x-executable", true);
        // Use the Dock's icon resolver so themed and absolute Icon= values work the same way.
        if (dock && dock.iconSrc) return dock.iconSrc(name);
        return name.charAt(0) === "/" ? FileUrl.fromPath(name) : Quickshell.iconPath(name, true);
    }
    property bool iconsPending: false
    onRawItemsChanged: { readAppIcons(); stackTick(); }
    function readAppIcons() {
        if (iconProc.running) { iconsPending = true; return; }
        iconsPending = false;
        var paths = rawItems.filter(function (it) { return it.isApp && !it.isDir; }).map(function (it) { return it.path; });
        if (paths.length === 0) { appIconNames = ({}); return; }
        iconProc.paths = paths;
        iconProc.command = ["grep", "-H", "-m1", "^Icon=", "--"].concat(paths);
        iconProc.running = true;
    }
    Process {
        id: iconProc
        property var paths: []
        onExited: if (root.iconsPending) root.readAppIcons()
        stdout: StdioCollector {
            onStreamFinished: {
                // grep -H prints "<path>:Icon=<value>" in argument order, so each line belongs to the next path it
                // starts with (a file name may itself contain ':')
                var names = {}, ps = iconProc.paths, k = 0, ls = text.split("\n");
                for (var i = 0; i < ls.length; i++) {
                    while (k < ps.length && ls[i].indexOf(ps[k] + ":Icon=") !== 0) k++;
                    if (k >= ps.length) break;
                    var v = ls[i].slice(ps[k].length + 6).trim();
                    if (v !== "") names[ps[k]] = v;
                    k++;
                }
                root.appIconNames = names;
            }
        }
    }
}
