// Desktop widgets (macOS Tahoe style) for macshell.
//
//   * one full-screen layer window on the first monitor, BELOW normal windows (WlrLayer.Bottom, namespace "macwidgets")
//   * click-through while you are not editing; edit mode shows free grid slots and snaps widget moves / sizes without overlap
//   * Weather data from Open-Meteo, a local-date Calendar, a live local-time Clock, and a Music player (MPRIS) widget
//   * settings + placed widgets are saved to ~/.config/macwidgets/settings.json
//
//   qs -c MacShell ipc call widgets refresh        re-fetch the weather now
//   qs -c MacShell ipc call widgets edit true      start / stop editing
//
// Hyprland: nothing is required. (No blur layerrule is needed, the Liquid Glass style blurs the wallpaper itself.)

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import Quickshell.Services.Mpris
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall
import "DesktopWidgets.js" as DesktopWidgets
import "MenuBar.js" as MenuBar

Scope {
    id: root

    property var hub: null
    readonly property var dock: hub ? hub.dock : null

    // ───────────── state ─────────────
    property bool editing: false
    property bool ready: false
    // gate diagnostic console.log output behind MACSHELL_DEBUG=1 to avoid journal spam.
    readonly property bool debugLog: Quickshell.env("MACSHELL_DEBUG") === "1"

    // saved settings
    property string tempUnit: "C"          // "C" | "F"
    property string locMode: "auto"        // "auto" (IP) | "city"
    property string cityName: ""
    property real widgetScale: 1.0         // the "Widget size" slider: scales every widget and the grid (0.6 - 1.5)
    property string widgetDim: "auto"      // "auto": widgets fade while windows are open on their desktop | "never"

    readonly property string fontFamily: dock ? dock.fontFamily : "Open Runde"
    readonly property string boldFontFamily: hub && hub.boldFontFamily ? hub.boldFontFamily : "Open Runde Semibold"
    readonly property string configDir: Quickshell.env("HOME") + "/.config/macwidgets"

    // Liquid Glass look = the Appearance sliders (Translucency / Blur / Liquid strength) of the Dock + Menu Bar
    readonly property real glassOpacity: dock ? dock.glassOpacity : 0.42
    readonly property real glassBlur: (dock ? dock.glassBlur : 5) + 11     // the Appearance blur slider, plus 11 more for widgets
    readonly property real glassLiquid: dock ? dock.glassLiquid : 1.0
    readonly property real glassRim: dock ? dock.glassRim : 0.45
    readonly property real glassGrain: dock ? dock.glassGrain : 0.03
    // follows the shell's Dark / Light setting (per-widget mode overrides like Calendar/Card still take precedence)
    readonly property bool darkGlass: (hub && hub.bar) ? hub.bar.darkMode : true
    // Control Center border colour (follows the wallpaper's dominant colour)
    readonly property color borderTint: (hub && hub.bar) ? hub.bar.menuBorderColor : "#8A9AB5"

    // placed widgets: roles wid, wtype (weather | calendar | clock | player), wstyle, wsize, wmode (calendar: auto | light | dark), wx, wy
    property alias model: wmodel
    ListModel { id: wmodel }
    readonly property int widgetCount: wmodel.count
    property bool anyLiquid: false
    property int rev: 0                    // bumped on every change to the list, so Settings bindings can re-evaluate count()

    // ───────────── System Monitor: one shared reader for every widget ─────────────
    // Each System Monitor widget used to spawn its own `python3 sysmon_reader.py --stream 3` (plus the mirrored copy
    // in the Liquid Glass backdrop). One stream now feeds them all through these properties; each widget registers
    // in `sysmonDemand` only while it is visible and not occluded, so the reader still pauses in the background.
    property int sysmonDemand: 0
    readonly property string sysmonReaderScript: decodeURIComponent(Qt.resolvedUrl("sysmon_reader.py").toString().replace(/^file:\/\//, ""))
    property int sysmonCpu: 0
    property int sysmonGpu: 0
    property int sysmonRam: 0
    property string sysmonRamUsed: "—"
    property string sysmonRamTotal: "—"
    property int sysmonDisk: 0
    property string sysmonDiskFree: "—"
    property string sysmonDiskTotal: "—"
    property int sysmonTemp: 0
    property string sysmonNet: "—"
    Process {
        id: sysmonSharedProc
        command: ["python3", "-S", "-I", "-B", root.sysmonReaderScript, "--stream", "3"]
        running: root.sysmonDemand > 0
        stdout: SplitParser {
            onRead: data => {
                var s = String(data || "").trim();
                if (s.indexOf("{") >= 0) {
                    try {
                        var o = JSON.parse(s);
                        root.sysmonCpu = o.cpu !== undefined ? o.cpu : root.sysmonCpu;
                        root.sysmonGpu = o.gpu !== undefined ? o.gpu : root.sysmonGpu;
                        root.sysmonRam = o.ram !== undefined ? o.ram : (o.ram_pct !== undefined ? o.ram_pct : root.sysmonRam);
                        root.sysmonRamUsed = o.ram_used !== undefined ? (Units.decimals(o.ram_used, Qt.locale().decimalPoint) + "G") : (o.ram_used || root.sysmonRamUsed);
                        root.sysmonRamTotal = o.ram_total !== undefined ? (Units.decimals(o.ram_total, Qt.locale().decimalPoint) + "G") : (o.ram_total || root.sysmonRamTotal);
                        root.sysmonDisk = o.disk !== undefined ? o.disk : (o.disk_pct !== undefined ? o.disk_pct : root.sysmonDisk);
                        root.sysmonDiskFree = o.disk_free !== undefined ? (Units.decimals(o.disk_free, Qt.locale().decimalPoint) + " GB") : (root.sysmonDiskFree);
                        root.sysmonDiskTotal = o.disk_total !== undefined ? (Units.decimals(o.disk_total, Qt.locale().decimalPoint) + " GB") : (o.disk_total || root.sysmonDiskTotal);
                        root.sysmonTemp = o.temp !== undefined ? o.temp : root.sysmonTemp;
                        root.sysmonNet = Units.decimals(o.net || o.net_speed || root.sysmonNet, Qt.locale().decimalPoint);
                    } catch (e) {}
                }
            }
        }
    }

    ExtraWidgets {
        id: extraWidgets
        host: root
    }
    readonly property alias extra: extraWidgets

    readonly property var styleNames: ({ liquid: "Liquid Glass", tinted: "Tinted", normal: "Normal", light: "Light", dark: "Dark" })
    readonly property var typeNames: ({
        weather: "Weather", calendar: "Calendar", clock: "Clock", player: "Player",
        image: "Image", gif: "GIF", sysmon: "System Monitor", reminders: "Reminders",
        batteries: "Batteries", notes: "Notes", photos: "Photos", alarms: "Alarms", stocks: "Stocks"
    })
    readonly property var sizeNames: ({ small: "Small", medium: "Medium", large: "Large" })
    function dims(size) {
        var b = size === "large" ? [375, 385] : (size === "medium" ? [395, 185] : [185, 185]);
        return [Math.round(b[0] * widgetScale), Math.round(b[1] * widgetScale)];
    }
    // Size of the Player's contents (art, text, buttons) relative to the original design. The card itself fills the
    // normal widget footprint, like every other widget. 1.0 = original size.
    property real playerScale: 0.8
    readonly property int gridCell: Math.round(179 * widgetScale)
    readonly property int gridGapX: Math.round(28 * widgetScale)
    readonly property int gridGapY: Math.round(23 * widgetScale)
    readonly property int gridLeft: 21
    readonly property int gridTop: 56
    readonly property int gridRight: 21
    readonly property int gridBottom: 24
    // size of the named monitor; unknown or empty names fall back to the primary screen (Quickshell.screens[0])
    function screenSize(screenName) {
        var scs = Quickshell.screens, scr = scs.length > 0 ? scs[0] : null;
        for (var i = 0; i < scs.length; i++) if (scs[i].name === screenName) { scr = scs[i]; break; }
        return [scr ? scr.width : 1920, scr ? scr.height : 1080];
    }
    function gridInfo(screenW, screenH) {
        var availW = screenW - gridLeft - gridRight;
        var availH = screenH - gridTop - gridBottom;
        var cols = Math.max(1, Math.floor((availW + gridGapX) / (gridCell + gridGapX)));
        var rows = Math.max(1, Math.floor((availH + gridGapY) / (gridCell + gridGapY)));
        var usedW = cols * gridCell + (cols - 1) * gridGapX;
        var spareW = Math.max(0, availW - usedW);
        return { cols: cols, rows: rows, left: gridLeft + Math.floor(spareW / 2), top: gridTop,
                 pitchX: gridCell + gridGapX, pitchY: gridCell + gridGapY };
    }
    function spans(size) { return size === "large" ? [2, 2] : (size === "medium" ? [2, 1] : [1, 1]); }

    // a saved style, checked against what the widget type offers (anything unknown becomes Liquid Glass)
    function loadStyle(type, style) {
        if (type === "image" || type === "gif") return "normal";
        if (style === "tinted") return "tinted";
        if (type === "clock" || type === "player") return (style === "light" || style === "dark") ? style : "liquid";
        return style === "normal" ? "normal" : "liquid";
    }
    function isGlassStyle(style) { return style === "liquid" || style === "tinted"; }
    function recount() {
        var l = false;
        for (var i = 0; i < wmodel.count; i++) if (root.isGlassStyle(wmodel.get(i).wstyle)) l = true;
        anyLiquid = l;
        rev++;
    }
    function count(type, style, size) {
        var n = 0;
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (m.wtype === type && (style === undefined || m.wstyle === style) && (size === undefined || m.wsize === size)) n++;
        }
        return n;
    }
    // only widgets on the same monitor collide (an empty screen name means the primary screen)
    function overlaps(x, y, d, skipId, screenName) {
        var on = String(screenName || "") || primaryScreenName;
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (m.wid === skipId || !DesktopWidgets.widgetMatchesScreen(m.wscreen, on, primaryScreenName)) continue;
            var md = dims(m.wsize);
            if (x < m.wx + md[0] && x + d[0] > m.wx && y < m.wy + md[1] && y + d[1] > m.wy) return true;
        }
        return false;
    }
    function validSlot(size, col, row, skipId, g, screenW, screenH, screenName) {
        var d = dims(size), p = [g.left + col * g.pitchX, g.top + row * g.pitchY];
        return p[0] >= gridLeft && p[1] >= gridTop
            && p[0] + d[0] <= screenW - gridRight && p[1] + d[1] <= screenH - gridBottom
            && !overlaps(p[0], p[1], d, skipId, screenName) ? p : null;
    }
    function firstFreeSlot(size, skipId, screenName) {
        var ss = screenSize(screenName), g = gridInfo(ss[0], ss[1]), span = spans(size);
        for (var row = 0; row <= g.rows - span[1]; row++)
            for (var col = g.cols - span[0]; col >= 0; col--) {
                var p = validSlot(size, col, row, skipId, g, ss[0], ss[1], screenName);
                if (p) return p;
            }
        return null;
    }
    function nearestFreeSlot(id, x, y, size, screenName) {
        var ss = screenSize(screenName), g = gridInfo(ss[0], ss[1]), span = spans(size);
        var best = null, bestDistance = Infinity;
        for (var row = 0; row <= g.rows - span[1]; row++)
            for (var col = 0; col <= g.cols - span[0]; col++) {
                var p = validSlot(size, col, row, id, g, ss[0], ss[1], screenName);
                if (!p) continue;
                var dx = p[0] - x, dy = p[1] - y, distance = dx * dx + dy * dy;
                if (distance < bestDistance) { best = p; bestDistance = distance; }
            }
        return best;
    }
    function gridSlots(screenW, screenH, screenName) {
        var g = gridInfo(screenW, screenH), slots = [];
        for (var row = 0; row < g.rows; row++)
            for (var col = 0; col < g.cols; col++) {
                var p = validSlot("small", col, row, "", g, screenW, screenH, screenName);
                if (p) slots.push({ x: p[0], y: p[1] });
            }
        return slots;
    }
    readonly property int parkedPos: -100000   // where normalizePositions() keeps widgets while it looks for their slots
    function normalizePositions() {
        var scs = Quickshell.screens;
        if (scs.length === 0) return;
        var present = {};
        for (var s = 0; s < scs.length; s++) present[scs[s].name] = true;
        var old = [];
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            var scr = String(m.wscreen || "").trim();
            // skip widgets assigned to an absent monitor so their saved layout survives until reconnect.
            if (scr !== "" && !present[scr]) continue;
            old.push({ id: m.wid, x: m.wx, y: m.wy, size: m.wsize, screen: m.wscreen });
            wmodel.setProperty(i, "wx", parkedPos);
            wmodel.setProperty(i, "wy", parkedPos);
        }
        for (var j = 0; j < old.length; j++) {
            var item = old[j], ss = screenSize(item.screen), p = nearestFreeSlot(item.id, item.x, item.y, item.size, item.screen);
            if (!p) p = firstFreeSlot(item.size, item.id, item.screen);
            if (!p) p = [Math.max(gridLeft, Math.min(ss[0] - gridRight - dims(item.size)[0], item.x)),
                         Math.max(gridTop, Math.min(ss[1] - gridBottom - dims(item.size)[1], item.y))];
            for (var k = 0; k < wmodel.count; k++)
                if (wmodel.get(k).wid === item.id) { wmodel.setProperty(k, "wx", p[0]); wmodel.setProperty(k, "wy", p[1]); break; }
        }
    }
    readonly property string primaryScreenName: Quickshell.screens.length > 0 ? Quickshell.screens[0].name : ""
    // normalize widgets on newly connected or resized screens without clobbering absent ones.
    readonly property string screensSig: {
        var scs = Quickshell.screens, out = [];
        for (var i = 0; i < scs.length; i++) out.push(scs[i].name + ":" + scs[i].width + "x" + scs[i].height);
        return out.join("|");
    }
    onScreensSigChanged: if (ready) { normalizePositions(); recount(); }
    function addWidget(type, style, size, src, screenName) {
        var sz = size || "small";
        var p = firstFreeSlot(sz, "", screenName);
        if (!p) return false;
        wmodel.append({ wid: "w" + Date.now().toString(36) + Math.floor(Math.random() * 1e4).toString(36),
                        wtype: type, wstyle: style, wsize: sz, wmode: "auto", wsrc: src || "",
                        wscreen: String(screenName || ""), wx: p[0], wy: p[1] });
        recount(); scheduleSave();
        return true;
    }
    // moves a widget to another monitor, snapped to the free slot nearest its position there; stays put if that monitor is full
    function setScreen(id, screenName) {
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (m.wid !== id) continue;
            var p = nearestFreeSlot(id, m.wx, m.wy, m.wsize, screenName);
            if (!p) return;
            wmodel.setProperty(i, "wscreen", String(screenName || ""));
            wmodel.setProperty(i, "wx", p[0]);
            wmodel.setProperty(i, "wy", p[1]);
            break;
        }
        recount(); scheduleSave();
    }
    function removeWidget(id) {
        for (var i = 0; i < wmodel.count; i++)
            if (wmodel.get(i).wid === id) { wmodel.remove(i); break; }
        recount(); scheduleSave();
    }
    // minus button in the Settings gallery: removes the most recently added widget of that kind
    function removeLast(type, style, size) {
        for (var i = wmodel.count - 1; i >= 0; i--) {
            var m = wmodel.get(i);
            if (m.wtype === type && m.wstyle === style && m.wsize === size) { wmodel.remove(i); break; }
        }
        recount(); scheduleSave();
    }
    function setStyle(id, style) {
        for (var i = 0; i < wmodel.count; i++)
            if (wmodel.get(i).wid === id) { wmodel.setProperty(i, "wstyle", style); break; }
        recount(); scheduleSave();
    }
    function setImageSource(id, src) {
        for (var i = 0; i < wmodel.count; i++)
            if (wmodel.get(i).wid === id) { wmodel.setProperty(i, "wsrc", src); break; }
        scheduleSave();
    }
    function setMode(id, mode) {
        var m = (mode === "light" || mode === "dark") ? mode : "auto";
        for (var i = 0; i < wmodel.count; i++)
            if (wmodel.get(i).wid === id) { wmodel.setProperty(i, "wmode", m); break; }
        scheduleSave();
    }
    // resize only onto a valid grid footprint; never let widgets overlap or sit between slots
    function setSize(id, size) {
        for (var i = 0; i < wmodel.count; i++) {
            if (wmodel.get(i).wid !== id) continue;
            var p = nearestFreeSlot(id, wmodel.get(i).wx, wmodel.get(i).wy, size, wmodel.get(i).wscreen);
            if (!p) return;
            wmodel.setProperty(i, "wsize", size);
            wmodel.setProperty(i, "wx", p[0]);
            wmodel.setProperty(i, "wy", p[1]);
            break;
        }
        recount(); scheduleSave();
    }
    // Resize with the corner knob: the widget keeps its top-left corner and only takes a size whose footprint is free
    // (on screen, no overlap). `wantCols` / `wantRows` are where the pointer is, in grid cells (1.0 = one cell wide / tall);
    // the nearest of Small (1x1), Medium (2x1) and Large (2x2) that fits wins.
    function fitsAt(x, y, size, skipId, screenName) {
        var ss = screenSize(screenName), d = dims(size);
        return x >= gridLeft && y >= gridTop
            && x + d[0] <= ss[0] - gridRight && y + d[1] <= ss[1] - gridBottom
            && !overlaps(x, y, d, skipId, screenName);
    }
    function sizeForDrag(id, x, y, wantCols, wantRows, current) {
        var best = current, bd = Infinity, names = ["small", "medium", "large"], scr = "";
        for (var j = 0; j < wmodel.count; j++) if (wmodel.get(j).wid === id) { scr = wmodel.get(j).wscreen; break; }
        for (var i = 0; i < names.length; i++) {
            var sp = spans(names[i]);
            if (names[i] !== current && !fitsAt(x, y, names[i], id, scr)) continue;
            var dd = (sp[0] - wantCols) * (sp[0] - wantCols) + (sp[1] - wantRows) * (sp[1] - wantRows);
            if (dd < bd) { bd = dd; best = names[i]; }
        }
        return best;
    }
    function setSizeInPlace(id, size) {
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (m.wid !== id) continue;
            if (m.wsize === size || !fitsAt(m.wx, m.wy, size, id, m.wscreen)) return;
            wmodel.setProperty(i, "wsize", size);
            break;
        }
        recount(); scheduleSave();
    }
    function moveWidget(id, x, y) {
        for (var i = 0; i < wmodel.count; i++)
            if (wmodel.get(i).wid === id) {
                var p = nearestFreeSlot(id, x, y, wmodel.get(i).wsize, wmodel.get(i).wscreen);
                if (!p) return;
                wmodel.setProperty(i, "wx", p[0]);
                wmodel.setProperty(i, "wy", p[1]);
                break;
            }
        recount(); scheduleSave();
    }

    // ───────────── image widgets ─────────────
    // pickImage("", size) adds a new Image widget with the chosen picture; pickImage(id) changes the picture of widget id.
    // The chosen file is copied into ~/.config/macwidgets/images so the widget keeps working if the original moves.
    property string pickTargetId: ""
    property string pickTargetSize: "small"
    property string pickError: ""
    function pickImage(id, size) {
        if (imgPick.running || gifPick.running) return;
        pickTargetId = id || "";
        pickTargetSize = size || "small";
        pickError = "";
        imgPick.running = true;
    }
    Process {
        id: imgPick
        command: ["sh", "-c",
            "f=''; "
            + "if command -v zenity >/dev/null 2>&1; then f=$(zenity --file-selection --title='Choose a picture' --file-filter='Images | *.png *.jpg *.jpeg *.webp *.gif *.bmp *.svg' 2>/dev/null); "
            + "elif command -v kdialog >/dev/null 2>&1; then f=$(kdialog --getopenfilename \"$HOME/Pictures\" 'image/png image/jpeg image/webp image/gif image/bmp image/svg+xml' 2>/dev/null); "
            + "elif command -v yad >/dev/null 2>&1; then f=$(yad --file --title='Choose a picture' 2>/dev/null); "
            + "else echo 'ERR:no file chooser (install zenity, kdialog or yad)'; exit 0; fi; "
            + "[ -n \"$f\" ] && [ -f \"$f\" ] || exit 0; "
            + "d=\"$1/images\"; mkdir -p \"$d\" || { echo 'ERR:cannot create the images folder'; exit 0; }; "
            + "n=\"$(date +%s)-$(printf '%s' \"$(basename \"$f\")\" | tr -c 'A-Za-z0-9._-' '_')\"; "
            + "cp -f \"$f\" \"$d/$n\" && echo \"OK:$d/$n\" || echo 'ERR:could not copy the picture'",
            "sh", root.configDir]
        stdout: StdioCollector {
            onStreamFinished: {
                var t = text.trim();
                if (t.indexOf("OK:") === 0) {
                    var p = t.substring(3);
                    if (root.pickTargetId === "") { if (!root.addWidget("image", "normal", root.pickTargetSize, p)) root.pickError = "No free space on the desktop for another widget."; }
                    else root.setImageSource(root.pickTargetId, p);
                } else if (t.indexOf("ERR:") === 0) {
                    root.pickError = t.substring(4);
                    if (root.debugLog) console.log("[macwidgets] image:", root.pickError);
                }
            }
        }
    }
    function pickGif(id, size) {
        if (imgPick.running || gifPick.running) return;
        pickTargetId = id || "";
        pickTargetSize = size || "small";
        pickError = "";
        gifPick.running = true;
    }
    Process {
        id: gifPick
        command: ["sh", "-c",
            "f=''; "
            + "if command -v zenity >/dev/null 2>&1; then f=$(zenity --file-selection --title='Choose a GIF animation' --file-filter='GIF / WebP Animation | *.gif *.webp' 2>/dev/null); "
            + "elif command -v kdialog >/dev/null 2>&1; then f=$(kdialog --getopenfilename \"$HOME/Pictures\" 'image/gif image/webp' 2>/dev/null); "
            + "elif command -v yad >/dev/null 2>&1; then f=$(yad --file --title='Choose a GIF' 2>/dev/null); "
            + "else echo 'ERR:no file chooser (install zenity, kdialog or yad)'; exit 0; fi; "
            + "[ -n \"$f\" ] && [ -f \"$f\" ] || exit 0; "
            + "d=\"$1/images\"; mkdir -p \"$d\" || { echo 'ERR:cannot create the images folder'; exit 0; }; "
            + "n=\"$(date +%s)-$(printf '%s' \"$(basename \"$f\")\" | tr -c 'A-Za-z0-9._-' '_')\"; "
            + "cp -f \"$f\" \"$d/$n\" && echo \"OK:$d/$n\" || echo 'ERR:could not copy the GIF'",
            "sh", root.configDir]
        stdout: StdioCollector {
            onStreamFinished: {
                var t = text.trim();
                if (t.indexOf("OK:") === 0) {
                    var p = t.substring(3);
                    if (root.pickTargetId === "") { if (!root.addWidget("gif", "normal", root.pickTargetSize, p)) root.pickError = "No free space on the desktop for another widget."; }
                    else root.setImageSource(root.pickTargetId, p);
                } else if (t.indexOf("ERR:") === 0) {
                    root.pickError = t.substring(4);
                    if (root.debugLog) console.log("[macwidgets] gif:", root.pickError);
                }
            }
        }
    }

    // ───────────── persistence ─────────────
    function scheduleSave() { if (ready) saveTimer.restart(); }
    onTempUnitChanged: { wxGen = wxGen + 1; scheduleSave(); refreshSoon(); }
    onLocModeChanged: { if (locMode !== "city") wxHavePos = false; scheduleSave(); refreshSoon(); }
    onCityNameChanged: { scheduleSave(); refreshSoon(); }
    onWidgetScaleChanged: { scheduleSave(); if (ready) rescaleTimer.restart(); }
    onWidgetDimChanged: scheduleSave()
    // after the slider settles, snap every widget onto the new grid
    Timer { id: rescaleTimer; interval: 300; onTriggered: { root.normalizePositions(); root.recount(); root.scheduleSave(); } }

    function saveSettings() {
        var list = [];
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            list.push({ id: m.wid, type: m.wtype, style: m.wstyle, size: m.wsize, mode: m.wmode || "auto", src: m.wsrc || "", screen: m.wscreen || "", x: m.wx, y: m.wy });
        }
        store.setText(JSON.stringify({ tempUnit: tempUnit, locMode: locMode, cityName: cityName, widgetScale: widgetScale, widgetDim: widgetDim, widgets: list }, null, 2));
    }
    property bool legacyScreenMigrated: false
    function applySettings(o) {
        if (!o || typeof o !== "object") return;
        if (o.tempUnit === "C" || o.tempUnit === "F") tempUnit = o.tempUnit;
        if (o.locMode === "auto" || o.locMode === "city") locMode = o.locMode;
        if (typeof o.cityName === "string") cityName = o.cityName;
        if (typeof o.widgetScale === "number" && isFinite(o.widgetScale)) widgetScale = Math.max(0.6, Math.min(1.5, o.widgetScale));
        if (o.widgetDim === "auto" || o.widgetDim === "never") widgetDim = o.widgetDim;
        if (Array.isArray(o.widgets)) {
            wmodel.clear();
            for (var i = 0; i < o.widgets.length; i++) {
                var w = o.widgets[i];
                var t = w ? (w.type || w.wtype) : "";
                if (!t || !Object.prototype.hasOwnProperty.call(root.typeNames, t)) continue;
                // a legacy empty screen follows whatever Quickshell.screens[0] is at runtime; pin it to the concrete
                // monitor once so removing the primary does not silently migrate the widget with stale coordinates
                var scr = typeof w.screen === "string" ? w.screen : "";
                if (scr === "" && primaryScreenName !== "") { scr = primaryScreenName; legacyScreenMigrated = true; }
                wmodel.append({ wid: String(w.id || ("w" + i)), wtype: t,
                                wstyle: root.loadStyle(t, w.style),
                                wsize: (w.size === "medium" || w.size === "large") ? w.size : "small",
                                wmode: (w.mode === "light" || w.mode === "dark") ? w.mode : "auto",
                                wsrc: typeof w.src === "string" ? w.src : "",
                                wscreen: scr,
                                wx: Number(w.x) || 0, wy: Number(w.y) || 0 });
            }
        }
        normalizePositions();
        recount();
    }
    Process { command: ["mkdir", "-p", root.configDir]; running: true }
    FileView {
        id: store
        path: root.configDir + "/settings.json"
        atomicWrites: true             // setText writes a unique temp file and renames it, so a crash mid-save never leaves a truncated settings.json
        printErrors: false
        // No save after loading: a file that does not parse stays as it is (plus a .bak copy) until the user changes something.
        onLoaded: {
            try { root.applySettings(JSON.parse(text())); } catch (err) {
                console.warn("[macwidgets] settings.json does not parse, keeping it (copy in settings.json.bak):", err);
                Quickshell.execDetached(["cp", "-f", "--", store.path, store.path + ".bak"]);
            }
            root.ready = true;
            // later: Quickshell drops an operation that starts inside this handler (its `saved` never arrives)
            if (root.legacyScreenMigrated) { root.legacyScreenMigrated = false; Qt.callLater(root.saveSettings); }
        }
        onLoadFailed: root.ready = true
    }
    Timer { id: saveTimer; interval: 400; onTriggered: root.saveSettings() }

    function omValues(m) { return m ? m.values : []; }

    // ───────────── music player (MPRIS) ─────────────
    // the Menu Bar's player, so that both show and control the same one; the same rule by itself while there is no bar
    readonly property var player: {
        if (hub && hub.bar) return hub.bar.player;
        return MenuBar.pickPlayer(MenuBar.mediaPlayers(omValues(Mpris.players)), null, MprisPlaybackState.Paused, { name: "" });
    }
    // gate MPRIS position polling on active playback AND at least one visible, unoccluded Player widget.
    function anyVisiblePlayerWidget(requireWide) { return anyVisibleWidget("player", requireWide); }
    // is this monitor's desktop out of sight: covered by its own windows, or Game Mode?
    function coveredOn(screenName) {
        if (!hub || !hub.bar) return false;
        return hub.bar.gaming === true || (!!hub.bar.screenCovered && hub.bar.screenCovered[screenName] === true);
    }
    function anyVisibleWidget(type, requireWide) {
        var revision = rev;
        var scs = Quickshell.screens;
        if (!ready || scs.length === 0) return false;
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (m.wtype !== type) continue;
            if (requireWide && m.wsize === "small") continue;
            for (var j = 0; j < scs.length; j++) {
                var sn = scs[j].name;
                if (!DesktopWidgets.widgetMatchesScreen(m.wscreen, sn, primaryScreenName)) continue;
                if (editing || !coveredOn(sn)) return true;
            }
        }
        return false;
    }
    readonly property bool playerPositionNeeded: player !== null && player.isPlaying && anyVisiblePlayerWidget(false)
    readonly property bool lyricsTickActive: lyricsWanted && anyVisiblePlayerWidget(true)
    onPlayerPositionNeededChanged: if (playerPositionNeeded) { try { root.player.positionChanged(); } catch (err) { } }
    // the Clock widget's label: this Mac's time zone, like "BER" for Europe/Berlin
    property string clockCity: ""
    Process {
        running: root.ready && root.count("clock") > 0
        command: ["readlink", "-f", "/etc/localtime"]
        stdout: StdioCollector { onStreamFinished: root.clockCity = DesktopWidgets.cityCode(text) }
    }
    // MPRIS does not announce the playback position; ask for it only while playing on a visible, uncovered Player widget
    Timer {
        id: mprisPosTimer
        interval: root.lyricsTickActive ? 250 : 1000    // quicker while lyrics are open on a visible wide card
        repeat: true
        running: root.playerPositionNeeded
        onTriggered: { try { root.player.positionChanged(); } catch (err) { } }
    }
    function isInteractive(type) {
        return type === "player" || type === "reminders" || type === "gif" || type === "notes" || type === "photos" || type === "alarms";
    }
    // rectangles of the interactive widgets (Player, Reminders, ...) on one monitor: they stay clickable while the rest of the
    // layer is click-through. Bindings must also read `rev`, the list model itself is not tracked.
    function interactiveRects(screenName) {
        var out = [];
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (!root.isInteractive(m.wtype) || !DesktopWidgets.widgetMatchesScreen(m.wscreen, screenName, primaryScreenName)) continue;
            if (m.wx === parkedPos) continue;       // normalizePositions() is about to place it: no area to click yet
            var d = dims(m.wsize);
            out.push({ x: m.wx, y: m.wy, width: d[0], height: d[1] });
        }
        return out;
    }

    // ───────────── lyrics (LRCLIB synced first; Genius plain-text fallback) ─────────────
    property bool lyricsWanted: false
    property var lyricsLines: []               // [{ t: seconds (-1 = not synced), text }]
    property bool lyricsSynced: false
    property string lyricsState: "idle"        // idle | loading | ok | none
    property string lyricsReqKey: ""
    property string lrcTitle: ""
    property string lrcArtist: ""
    property string lrcAlbum: ""
    property string lrcDur: ""
    readonly property string lyricsScript: decodeURIComponent(Qt.resolvedUrl("shared/lyrics_fetcher.py").toString().replace(/^file:\/\//, ""))
    readonly property string geniusScript: decodeURIComponent(Qt.resolvedUrl("shared/genius-lyrics.py").toString().replace(/^file:\/\//, ""))
    readonly property real trackLength: player && player.lengthSupported ? MenuBar.mediaLength(player.length) : 0
    readonly property string trackKey: player ? (player.trackTitle + "|" + player.trackArtist + "|" + player.trackAlbum + "|"
                                                  + Math.round(trackLength)) : ""
    onTrackKeyChanged: {
        lyricsLines = []; lyricsSynced = false; lyricsState = "idle";
        if (lyricsWanted) lyricsSoon.restart();
    }
    onLyricsWantedChanged: if (lyricsWanted && lyricsState === "idle") lyricsSoon.restart()
    Timer { id: lyricsSoon; interval: 500; onTriggered: root.fetchLyrics() }

    property bool lrcPending: false
    function fetchLyrics() {
        if (!lyricsWanted || !player || player.trackTitle === "") return;
        if (lrcProc.running) { lrcPending = true; return; }   // re-trigger from lrcProc.onExited once done
        lrcPending = false;
        lyricsReqKey = trackKey;
        lrcTitle = player.trackTitle; lrcArtist = player.trackArtist; lrcAlbum = player.trackAlbum;
        lrcDur = String(Math.round(root.trackLength));
        lyricsState = "loading";
        lrcProc.running = true;
    }
    function parseLrc(txt) {
        var out = [], lines = String(txt).split(/\r?\n/);
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i], re = /\[(\d+):(\d+(?:\.\d+)?)\]/g, times = [], m;
            while ((m = re.exec(line)) !== null) times.push(parseInt(m[1]) * 60 + parseFloat(m[2]));
            if (times.length === 0) continue;
            var text = line.replace(/\[[^\]]*\]/g, "").replace(/<[^>]*>/g, "").trim();
            for (var j = 0; j < times.length; j++) out.push({ t: times[j], text: text });
        }
        out.sort(function (a, b) { return a.t - b.t; });
        return out;
    }
    function applyLyrics(raw) {
        var o = null;
        try {
            var s = String(raw).trim();
            var b1 = s.indexOf("{"), b2 = s.lastIndexOf("}");
            if (b1 >= 0 && b2 > b1) o = JSON.parse(s.substring(b1, b2 + 1));
            else o = JSON.parse(s);
        } catch (err) { }
        if (Array.isArray(o)) {                           // search fallback: prefer a result with synced lyrics
            var pick = null;
            for (var i = 0; i < o.length; i++) {
                if (o[i].syncedLyrics || o[i].synced) { pick = o[i]; break; }
                if (!pick && (o[i].plainLyrics || o[i].plain)) pick = o[i];
            }
            o = pick;
        }
        if (!o || o.instrumental || o.error) { lyricsLines = []; lyricsSynced = false; lyricsState = "none"; return; }
        var syncedText = o.synced || o.syncedLyrics;
        if (syncedText) {
            var l = parseLrc(syncedText);
            if (l.length > 0) { lyricsLines = l; lyricsSynced = true; lyricsState = "ok"; return; }
        }
        var plainText = o.plain || o.plainLyrics;
        if (plainText) {
            var ps = String(plainText).split(/\r?\n/), pl = [];
            for (var k = 0; k < ps.length; k++) if (ps[k].trim() !== "") pl.push({ t: -1, text: ps[k].trim() });
            if (pl.length > 0) { lyricsLines = pl; lyricsSynced = false; lyricsState = "ok"; return; }
        }
        lyricsLines = []; lyricsSynced = false; lyricsState = "none";
    }
    Process {
        id: lrcProc
        command: ["sh", "-c",
            "UA='macshell-widgets (quickshell)'; "
            + "r=$(curl -fsS --max-time 8 -A \"$UA\" -G https://lrclib.net/api/get --data-urlencode \"track_name=$1\" --data-urlencode \"artist_name=$2\" "
            + "--data-urlencode \"album_name=$3\" -d \"duration=$4\" 2>/dev/null "
            + "|| curl -fsS --max-time 8 -A \"$UA\" -G https://lrclib.net/api/search --data-urlencode \"q=$2 $1\" 2>/dev/null || true); "
            + "if printf '%s' \"$r\" | jq -e 'if type == \"array\" then any(.[]; (.syncedLyrics // \"\") != \"\") else (.syncedLyrics // \"\") != \"\" end' >/dev/null 2>&1; then printf '%s' \"$r\"; exit 0; fi; "
            + "py=\"${XDG_DATA_HOME:-$HOME/.local/share}/macshell/lyrics-venv/bin/python\"; [ -x \"$py\" ] || py=python3; "
            + "sync=$(timeout 12s \"$py\" \"$5\" \"$1\" \"$2\" 2>/dev/null); "
            + "if [ -n \"$sync\" ]; then printf '%s' \"$sync\"; exit 0; fi; "
            + "g=$(python3 \"$6\" \"$2\" \"$1\" \"$HOME/.cache/macshell/lyrics\" 2>/dev/null || true); "
            + "gp=$(printf '%s' \"$g\" | jq -r '.plain // empty' 2>/dev/null); "
            + "if [ -n \"$gp\" ]; then jq -nc --arg p \"$gp\" '{plainLyrics:$p}'; "
            + "elif [ -n \"$r\" ]; then printf '%s' \"$r\"; else printf '{}'; fi",
            "sh", root.lrcTitle, root.lrcArtist, root.lrcAlbum, root.lrcDur, root.lyricsScript, root.geniusScript]
        stdout: StdioCollector {
            onStreamFinished: {
                if (root.lyricsReqKey !== root.trackKey) {            // the song changed while we were asking
                    root.lyricsState = "idle";
                    root.lrcPending = true;
                    return;
                }
                root.applyLyrics(text);
            }
        }
        onExited: (code, status) => {
            if (root.lrcPending || (root.lyricsWanted && root.lyricsReqKey !== root.trackKey)) {
                root.lrcPending = false;
                root.lyricsState = "idle";
                Qt.callLater(root.fetchLyrics);
            }
        }
    }

    // ───────────── weather data (Open-Meteo) ─────────────
    property bool wxReady: false
    property string wxCity: "—"
    property bool wxLocated: true
    property int wxTemp: 0
    property int wxHi: 0
    property int wxLo: 0
    property int wxCode: 0
    property bool wxDay: true
    property string wxError: ""
    property real wxLat: 0
    property real wxLon: 0
    property bool wxHavePos: false
    property double wxLocAt: 0             // when the automatic location was looked up (ms)
    property string wxPlace: ""
    property var wxHourly: []
    property var wxDaily: []
    // the menu bar's Weather item reads this same data (MacBar sets wxWanted), so a desktop widget is not needed and nothing fetches twice
    property bool wxWanted: false
    readonly property bool wxNeeded: count("weather") > 0 || wxWanted
    readonly property bool wxSeen: ready && (wxWanted || anyVisibleWidget("weather", false))

    function wmo(code, day) {
        switch (code) {
        case 0:  return day ? { t: "Sunny", k: "sun" } : { t: "Clear Sky", k: "moon" };
        case 1:  return day ? { t: "Mostly Sunny", k: "sun" } : { t: "Mostly Clear", k: "moon" };
        case 2:  return { t: "Partly Cloudy", k: day ? "partly" : "partlyNight" };
        case 3:  return { t: "Cloudy", k: "cloud" };
        case 45: case 48: return { t: "Foggy", k: "fog" };
        case 51: case 53: case 55: return { t: "Drizzle", k: "rain" };
        case 56: case 57: return { t: "Freezing Drizzle", k: "rain" };
        case 61: return { t: "Light Rain", k: "rain" };
        case 63: return { t: "Rain", k: "rain" };
        case 65: return { t: "Heavy Rain", k: "rain" };
        case 66: case 67: return { t: "Freezing Rain", k: "rain" };
        case 71: return { t: "Light Snow", k: "snow" };
        case 73: return { t: "Snow", k: "snow" };
        case 75: case 77: return { t: "Heavy Snow", k: "snow" };
        case 80: case 81: return { t: "Showers", k: "rain" };
        case 82: return { t: "Heavy Showers", k: "rain" };
        case 85: case 86: return { t: "Snow Showers", k: "snow" };
        case 95: case 96: case 99: return { t: "Thunderstorms", k: "storm" };
        }
        return { t: "Cloudy", k: "cloud" };
    }
    readonly property var wxInfo: wmo(wxCode, wxDay)
    function hourLabel(iso, first) {
        if (first) return "Now";
        var h = parseInt(iso.substr(11, 2));
        return (h % 12 === 0 ? 12 : h % 12) + (h < 12 ? "AM" : "PM");
    }
    function dayLabel(iso, i) {
        if (i === 0) return "Today";
        var d = new Date(parseInt(iso.substr(0, 4)), parseInt(iso.substr(5, 2)) - 1, parseInt(iso.substr(8, 2)));
        return ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getDay()];
    }

    property bool wxRefreshPending: false
    property int wxGen: 0
    property int wxReqId: 0
    property string wxReqUnit: ""
    function startWxFetch() {
        wxGen = wxGen + 1;
        wxReqId = wxGen;
        wxReqUnit = tempUnit;
        wxProc.running = true;
    }
    function wxResponseIsStale(reqId, reqUnit) {
        return wxRefreshPending || reqId !== wxGen || reqUnit !== tempUnit;
    }
    function flushWxRefresh() {
        if (!wxRefreshPending) return;
        if (locProc.running || geoProc.running || wxProc.running) return;
        wxRefreshPending = false;
        Qt.callLater(root.refresh);
    }
    function refresh() {
        if (!ready || !wxNeeded) return;
        // remember a refresh requested while a weather lookup is in flight and re-run on exit.
        if (locProc.running || geoProc.running || wxProc.running) { wxRefreshPending = true; return; }
        wxRefreshPending = false;
        if (locMode === "city" && cityName.trim() !== "") { geoProc.running = true; }
        // a known position (from this run or the cache) fetches the forecast straight away instead of another IP lookup
        else if (wxHavePos) { startWxFetch(); }
        else { locProc.running = true; }
    }
    // an automatic location is good for 6 h (laptop on the move, VPN switched); it stays in use until the new one is there
    function wxLocationStale() {
        return wxLocated && !(locMode === "city" && cityName.trim() !== "") && Math.abs(Date.now() - wxLocAt) > 6 * 3600 * 1000;
    }
    function refreshSoon() { if (ready) refreshDebounce.restart(); }
    Timer { id: refreshDebounce; interval: 700; onTriggered: root.refresh() }
    WidgetRefreshTimer { id: wxTimer; active: root.wxSeen; onDue: root.refresh() }

    // A failed lookup (no network yet right after login, a flaky DNS, an API hiccup) is retried with a growing delay
    // instead of waiting for the 15-minute timer; a success resets the delay.
    property int wxFails: 0
    function wxFail(msg) {
        wxError = msg;
        wxFails = wxFails + 1;
        wxRetry.interval = Math.min(5000 * Math.pow(2, Math.min(wxFails - 1, 5)), 120000);   // 5s, 10s, 20s ... 2min
        wxRetry.restart();
    }
    Timer {
        id: wxRetry
        interval: 5000
        onTriggered: if (root.wxSeen) root.refresh(); else wxTimer.doneAt = 0   // out of sight: try again when it is seen
    }

    // last good forecast, kept on disk so the widget shows it straight away after a restart (and while offline)
    function wxSaveCache(unit) {
        var u = (unit === "C" || unit === "F") ? unit : tempUnit;
        wxCache.setText(JSON.stringify({ city: wxCity, temp: wxTemp, hi: wxHi, lo: wxLo, code: wxCode, day: wxDay,
                                         unit: u, hourly: wxHourly, daily: wxDaily,
                                         lat: wxLat, lon: wxLon, place: wxPlace, located: wxLocated, havePos: wxHavePos, locAt: root.wxLocAt,
                                         at: Date.now() }));
    }
    FileView {
        id: wxCache
        path: root.configDir + "/weather-cache.json"
        atomicWrites: true             // same rename-into-place write as settings.json, no 0-byte weather cache after a hard kill
        printErrors: false
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if (root.wxReady || o.unit !== root.tempUnit || !Array.isArray(o.hourly) || !Array.isArray(o.daily)) return;
                root.wxCity = String(o.city); root.wxTemp = o.temp; root.wxHi = o.hi; root.wxLo = o.lo;
                root.wxCode = o.code; root.wxDay = o.day === true; root.wxHourly = o.hourly; root.wxDaily = o.daily;
                if (o.havePos === true && isFinite(o.lat) && isFinite(o.lon)) {
                    root.wxLat = Number(o.lat); root.wxLon = Number(o.lon); root.wxHavePos = true;
                    root.wxPlace = String(o.place || root.wxPlace);
                    root.wxLocated = o.located !== false;
                    root.wxLocAt = Number(o.locAt) || 0;
                }
                root.wxReady = true;
            } catch (err) { }
        }
    }

    // automatic location (IP): ipwho.is, falling back to ipapi.co
    Process {
        id: locProc
        command: ["sh", "-c",
            "o=$(curl -fsS --retry 2 --retry-all-errors --retry-delay 1 --max-time 8 https://ipwho.is/ 2>/dev/null); "
            + "case \"$o\" in *'\"latitude\"'*) printf '%s' \"$o\";; *) curl -fsS --retry 2 --retry-all-errors --retry-delay 1 --max-time 8 https://ipapi.co/json/;; esac"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (root.wxRefreshPending) return;
                try {
                    var o = JSON.parse(text);
                    if (o.latitude === undefined) throw "no position";
                    root.wxLat = Number(o.latitude); root.wxLon = Number(o.longitude);
                    root.wxPlace = o.city || o.region || o.country || "Current Location";
                    root.wxLocated = true;
                    root.wxHavePos = true;
                    root.wxLocAt = Date.now();
                    root.startWxFetch();
                } catch (err) { if (!root.wxHavePos) root.wxFail("location lookup failed"); if (root.debugLog) console.log("[macwidgets] location:", err, text.substring(0, 120)); }
            }
        }
        onExited: root.flushWxRefresh()
    }
    // a city typed in Settings
    Process {
        id: geoProc
        command: ["curl", "-fsS", "--retry", "2", "--retry-all-errors", "--retry-delay", "1", "--max-time", "8", "-G", "https://geocoding-api.open-meteo.com/v1/search",
                  "--data-urlencode", "name=" + root.cityName.trim(), "-d", "count=1", "-d", "language=en", "-d", "format=json"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (root.wxRefreshPending) return;
                try {
                    var r = JSON.parse(text).results[0];
                    root.wxLat = Number(r.latitude); root.wxLon = Number(r.longitude);
                    root.wxPlace = r.name;
                    root.wxLocated = false;
                    root.wxHavePos = true;
                    root.startWxFetch();
                } catch (err) { root.wxFail("city not found"); if (root.debugLog) console.log("[macwidgets] geocoding:", err); }
            }
        }
        onExited: root.flushWxRefresh()
    }
    Process {
        id: wxProc
        command: ["curl", "-fsS", "--retry", "2", "--retry-all-errors", "--retry-delay", "1", "--max-time", "10", "-G", "https://api.open-meteo.com/v1/forecast",
                  "-d", "latitude=" + root.wxLat, "-d", "longitude=" + root.wxLon,
                  "-d", "current=temperature_2m,weather_code,is_day",
                  "-d", "hourly=temperature_2m,weather_code,is_day",
                  "-d", "daily=temperature_2m_max,temperature_2m_min,weather_code",
                  "-d", "temperature_unit=" + (root.tempUnit === "F" ? "fahrenheit" : "celsius"),
                  "-d", "timezone=auto", "-d", "forecast_days=6"]
        stdout: StdioCollector {
            onStreamFinished: {
                var reqId = root.wxReqId;
                var reqUnit = root.wxReqUnit;
                if (root.wxResponseIsStale(reqId, reqUnit)) {
                    root.wxRefreshPending = true;
                    if (!locProc.running && !geoProc.running && !wxProc.running)
                        root.flushWxRefresh();
                    return;
                }
                try {
                    var o = JSON.parse(text);
                    root.wxTemp = Math.round(o.current.temperature_2m);
                    root.wxCode = o.current.weather_code;
                    root.wxDay = o.current.is_day === 1;
                    root.wxHi = Math.round(o.daily.temperature_2m_max[0]);
                    root.wxLo = Math.round(o.daily.temperature_2m_min[0]);
                    // next hours (starting with the current one) and the coming days
                    var hrs = [], ht = o.hourly.time, cur = String(o.current.time).substring(0, 13), start = 0, i;
                    for (i = 0; i < ht.length; i++) if (ht[i].substring(0, 13) === cur) { start = i; break; }
                    for (i = start; i < ht.length && hrs.length < 6; i++)
                        hrs.push({ h: root.hourLabel(ht[i], hrs.length === 0), t: Math.round(o.hourly.temperature_2m[i]),
                                   k: root.wmo(o.hourly.weather_code[i], o.hourly.is_day[i] === 1).k });
                    var dys = [], dt = o.daily.time;
                    for (i = 0; i < dt.length && i < 5; i++)
                        dys.push({ d: root.dayLabel(dt[i], i), lo: Math.round(o.daily.temperature_2m_min[i]),
                                   hi: Math.round(o.daily.temperature_2m_max[i]), k: root.wmo(o.daily.weather_code[i], true).k });
                    root.wxHourly = hrs; root.wxDaily = dys;
                    root.wxCity = root.wxPlace;
                    root.wxReady = true;
                    root.wxError = "";
                    root.wxFails = 0;
                    wxRetry.stop();
                    root.wxSaveCache(reqUnit);
                    if (root.wxLocationStale()) locProc.running = true;     // fetches the forecast again for the new position
                } catch (err) { if (!root.wxRefreshPending) { root.wxFail("weather lookup failed"); if (root.debugLog) console.log("[macwidgets] forecast:", err, text.substring(0, 120)); } }
            }
        }
        onExited: root.flushWxRefresh()
    }

    // ───────────── Liquid Glass backend ─────────────
    // Same shader as the Dock / Menu Bar (liquidglass.frag), compiled with qsb into ~/.config/macwidgets/.
    property string glassState: "idle"                     // idle → building → ready | failed
    property int glassRetries: 0
    readonly property int glassMaxRetries: 3
    readonly property string glassShaderSrc: decodeURIComponent(Qt.resolvedUrl("shared/liquidglass.frag").toString().replace("file://", ""))
    readonly property string glassShaderOut: configDir + "/liquidglass.frag.qsb"
    onAnyLiquidChanged: {
        if (anyLiquid) {
            if (glassState === "failed") retryGlass();
            else startGlass();
        } else {
            glassRetryT.stop();
        }
    }
    onReadyChanged: if (ready && anyLiquid) startGlass()
    onGlassStateChanged: {
        if (glassState === "ready") {
            glassRetryT.stop();
            glassStableT.restart();
        } else {
            glassStableT.stop();
            if (glassState === "failed" && ready && anyLiquid && glassRetries < glassMaxRetries) {
                glassRetryT.interval = Math.min(90000, 10000 * Math.pow(3, glassRetries));
                glassRetryT.restart();
            }
        }
    }
    function startGlass(force) {
        if (!ready || glassState === "ready" || glassState === "building") return;
        if (glassState === "failed" && !force) return;
        glassRetryT.stop();
        glassStableT.stop();
        glassState = "building";
        qsbProc.running = true;
        if (hub) hub.refreshWallpaper();
    }
    function retryGlass() {
        glassRetries = 0;
        glassStableT.stop();
        if (glassState === "failed") glassState = "idle";
        startGlass(true);
    }
    Timer {
        id: glassStableT
        interval: 5000
        repeat: false
        onTriggered: if (root.glassState === "ready") root.glassRetries = 0
    }
    Timer {
        id: glassRetryT
        repeat: false
        onTriggered: {
            if (!root.ready || !root.anyLiquid || root.glassState !== "failed") return;
            root.glassRetries++;
            root.startGlass(true);
        }
    }
    Process {
        id: qsbProc
        command: ["sh", "-c",
            "mkdir -p \"$(dirname \"$2\")\"; "
            + "if [ -f \"$2\" ] && [ ! \"$1\" -nt \"$2\" ]; then exit 0; fi; "     // only rebuild when the .qsb is missing or older than its .frag
            + "for q in qsb qsb6 qsb-qt6 /usr/lib/qt6/bin/qsb /usr/lib64/qt6/bin/qsb /usr/lib/qt/bin/qsb; do "
            + "  if command -v \"$q\" >/dev/null 2>&1; then \"$q\" --qt6 -o \"$2\" \"$1\" && exit 0; fi; "
            + "done; "
            + "[ -f \"$1.qsb\" ] && cp \"$1.qsb\" \"$2\" && exit 0; "
            + "exit 1",
            "sh", root.glassShaderSrc, root.glassShaderOut]
        stderr: StdioCollector { onStreamFinished: if (root.debugLog && text.trim() !== "") console.log("[macwidgets-glass] qsb:", text.trim()) }
        onExited: (code, status) => root.glassState = (code === 0 ? "ready" : "failed")
    }
    Binding { target: root.hub; property: "widgetsWantWallpaper"; value: root.anyLiquid && !root.reduceTransparency }

    // Reduce transparency (bar setting): Liquid Glass widgets draw their plain fallback (Clock / Player have no "normal" style)
    readonly property bool reduceTransparency: !!(hub && hub.bar && hub.bar.reduceTransparency)
    readonly property color tintAccent: hub && hub.bar ? hub.bar.accent : "#0A84FF"   // "Tinted" widgets wash their glass with it
    function effectiveStyle(type, style, reduce) {
        if (style !== "liquid" || !reduce) return style;
        return (type === "clock" || type === "player") ? "dark" : "normal";
    }

    // ───────────── auto-dim (macOS "Dim widgets: automatically") ─────────────
    // `windows` = the Hyprland toplevels on a monitor's active workspace (or their IPC objects). Any mapped, unhidden one
    // dims that monitor's widgets; edit mode, hover and widgetDim "never" lift it. Event-driven: Quickshell updates the
    // workspace's toplevel list from Hyprland's events, no polling.
    readonly property real dimOpacity: 0.45
    readonly property bool reduceMotion: !!(hub && hub.bar && hub.bar.reduceMotion)
    function shouldDim(windows, mode, editing, hovered) {
        if (mode !== "auto" || editing || hovered) return false;
        for (var i = 0; i < (windows || []).length; i++) {
            var w = windows[i], o = (w && w.lastIpcObject) ? w.lastIpcObject : w;
            if (o && o.mapped !== false && o.hidden !== true) return true;
        }
        return false;
    }
    function windowsOn(m) {
        var ws = m ? m.activeWorkspace : null;
        return (ws && ws.toplevels) ? ws.toplevels.values : [];
    }
    // every monitor that shows widgets is dimmed: the widget glass drops its live video (still wallpaper, no decoder)
    readonly property bool widgetsDimmed: {
        var revision = rev;
        if (widgetDim !== "auto" || editing || wmodel.count === 0) return false;
        var scs = Quickshell.screens;
        for (var i = 0; i < scs.length; i++) {
            var shows = false;
            for (var j = 0; j < wmodel.count && !shows; j++)
                shows = DesktopWidgets.widgetMatchesScreen(wmodel.get(j).wscreen, scs[i].name, primaryScreenName);
            if (shows && !shouldDim(windowsOn(Hyprland.monitorFor(scs[i])), widgetDim, false, false)) return false;
        }
        return true;
    }

    // animated wallpaper the widget glass plays behind itself: only while the Dock's "Real-time glass" AND "Animated wallpaper in glass" are on
    readonly property string liveWallVideo: (dock && dock.glassLive && hub && hub.bar && !widgetsDimmed) ? hub.bar.glassVideo : ""
    // wallpaper behind the widgets (same lookup as the Dock's Liquid Glass)
    readonly property var wallpaperMap: hub ? hub.wallpaperMap : ({})
    function wallpaperFor(screenName) {
        var p = (dock && dock.wallpaperPath !== "") ? dock.wallpaperPath
              : (wallpaperMap["wallpaper.monitors." + screenName] || wallpaperMap["wallpaper.last"]
                 || wallpaperMap["wallpaper.default"] || "");
        if (p.indexOf("~/") === 0) p = Quickshell.env("HOME") + p.substring(1);
        return p;
    }
    function fileUrl(p) { return FileUrl.fromPath(p); }

    // Does this screen show at least one Liquid Glass widget? One shared blur FBO per screen
    // (WidgetGlassSource) exists only while this is true.
    function glassUsersOn(screenName) {
        var n = 0, revision = root.rev;
        if (root.wallpaperFor(screenName) === "") return 0;
        for (var i = 0; i < wmodel.count; i++) {
            var m = wmodel.get(i);
            if (!DesktopWidgets.widgetMatchesScreen(m.wscreen, screenName, root.primaryScreenName)) continue;
            if (root.isGlassStyle(root.effectiveStyle(m.wtype, m.wstyle, root.reduceTransparency))) n++;
        }
        return n;
    }

    // ───────────── the desktop layer (multi-monitor) ─────────────
    Variants {
        model: (root.ready && Quickshell.screens.length > 0 && (root.widgetCount > 0 || root.editing)) ? Quickshell.screens : []

        PanelWindow {
            id: win
            required property var modelData
            screen: modelData
            // read once: a binding that runs again while an unplugged monitor's window is torn down must not touch the dead screen
            readonly property string scrName: modelData ? modelData.name : ""
            readonly property real scrW: modelData ? modelData.width : 0
            readonly property real scrH: modelData ? modelData.height : 0
            anchors { left: true; right: true; top: true; bottom: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore

            // this monitor's open windows (see shouldDim)
            readonly property var hyprMon: modelData ? Hyprland.monitorFor(modelData) : null
            readonly property var deskWindows: root.windowsOn(hyprMon)

            WlrLayershell.namespace: "macwidgets"
            WlrLayershell.layer: WlrLayer.Bottom
            WlrLayershell.keyboardFocus: (root.extra && root.extra.typing) ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

            // click-through unless editing; interactive widgets (Player, Reminders) take clicks for their buttons
            mask: Region {
                item: root.editing ? ui : null
                regions: hitRegions.instances
            }
            Variants {
                id: hitRegions
                model: { var revision = root.rev; return root.interactiveRects(win.scrName); }
                Region {
                    required property var modelData
                    x: modelData.x; y: modelData.y; width: modelData.width; height: modelData.height
                }
            }

            Item {
                id: ui
                anchors.fill: parent

                // One animated-wallpaper decoder for all glass widgets on this screen: never drawn on the desktop itself (every
                // WallCrop hides its source), each widget's WallCrop shows its piece. Plays only while some widget shows it (users),
                // with the same pause rule as before.
                LiveWall {
                    id: deskWall
                    visible: users > 0
                    width: win.scrW
                    height: win.scrH
                    role: "widgets"
                    video: root.liveWallVideo
                    live: root.liveWallVideo !== "" && users > 0
                    priority: 20
                    preferred: win.scrName === root.primaryScreenName
                    paused: root.coveredOn(win.scrName)
                }

                // One wallpaper capture + blur for every glass widget on this screen.
                Loader {
                    id: widgetGlassSource
                    active: root.glassUsersOn(win.scrName) > 0
                    sourceComponent: WidgetGlassSource {
                        screenW: win.scrW
                        screenH: win.scrH
                        wallUrl: FileUrl.fromPath(GlassWall.file(root.hub, root.wallpaperFor(win.scrName), screenW * 0.5))
                        wallVideo: root.liveWallVideo
                        sharedWall: deskWall
                        glassBlur: root.glassBlur
                    }
                }

                Rectangle {   // slight dim while editing
                    anchors.fill: parent
                    color: "black"
                    opacity: root.editing ? 0.16 : 0
                    Behavior on opacity { NumberAnimation { duration: 200 } }
                }

                Repeater {   // free Small-sized grid cells; Medium and Large snap across 2-cell footprints
                    model: {
                        var revision = root.rev;
                        return root.editing ? root.gridSlots(win.scrW, win.scrH, win.scrName) : [];
                    }
                    delegate: Rectangle {
                        required property var modelData
                        x: modelData.x
                        y: modelData.y
                        width: root.gridCell
                        height: root.gridCell
                        radius: 28
                        color: Qt.rgba(1, 1, 1, 0.018)
                        border.width: 1
                        border.color: Qt.rgba(1, 1, 1, 0.10)
                    }
                }

                Repeater {
                    model: root.model
                    delegate: Item {
                        id: ww
                        required property string wid
                        required property string wtype
                        required property string wstyle
                        required property string wsize
                        required property string wmode
                        required property string wsrc
                        required property string wscreen
                        required property real wx
                        required property real wy
                        readonly property bool onThisScreen: DesktopWidgets.widgetMatchesScreen(wscreen, win.scrName, root.primaryScreenName)
                        visible: onThisScreen
                        enabled: onThisScreen

                        property real dragDX: 0
                        property real dragDY: 0
                        x: wx + dragDX
                        // Multi-monitor move button in edit mode
                        Rectangle {
                            visible: root.editing && Quickshell.screens.length > 1 && ww.onThisScreen
                            z: 30; x: 10; y: -12
                            height: 22; radius: 11; width: monMoveTxt.implicitWidth + 14
                            color: Qt.rgba(0.12, 0.12, 0.14, 0.90)
                            border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.25)
                            Text {
                                id: monMoveTxt; anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: "\u21c4 " + win.scrName
                                color: "#FFFFFF"; font.pixelSize: 10
                            }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    var scs = Quickshell.screens, idx = 0;
                                    for (var si = 0; si < scs.length; si++) if (scs[si].name === win.scrName) { idx = si; break; }
                                    root.setScreen(ww.wid, scs[(idx + 1) % scs.length].name);
                                }
                            }
                        }
                        y: wy + dragDY
                        readonly property var baseDims: root.dims(wsize)
                        readonly property real radiusPx: 28 * root.widgetScale * (wsize === "small" ? 168 / 158 : (wsize === "medium" ? 358 / 338 : 1))
                        // while the corner knob is held the frame follows the pointer (liveW / liveH); on release it settles into the snapped size
                        property real liveW: -1
                        property real liveH: -1
                        property bool settling: false
                        width: liveW >= 0 ? liveW : baseDims[0]
                        height: liveH >= 0 ? liveH : baseDims[1]
                        Behavior on width { enabled: ww.liveW < 0 && ww.settling; NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
                        Behavior on height { enabled: ww.liveH < 0 && ww.settling; NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
                        Timer { id: settleT; interval: 200; onTriggered: ww.settling = false }

                        // auto-dim: fade while windows are open on this desktop; hovering the widget lifts it
                        HoverHandler { id: dimHover }
                        Spring {
                            id: dimS
                            target: root.shouldDim(win.deskWindows, root.widgetDim, root.editing, dimHover.hovered) ? root.dimOpacity : 1
                            response: 0.45
                            animated: !root.reduceMotion
                        }
                        opacity: dimS.value

                        Loader {
                            id: visualLoader
                            anchors.fill: parent
                            active: ww.onThisScreen
                            sourceComponent: WidgetVisual {
                                host: root
                                wtype: ww.wtype; wstyle: root.effectiveStyle(ww.wtype, ww.wstyle, root.reduceTransparency); wsize: ww.wsize; wmode: ww.wmode; wsrc: ww.wsrc
                                sx: ww.x; sy: ww.y
                                sname: win.scrName; sw: win.scrW; sh: win.scrH
                                sharedWall: deskWall
                                glassSource: widgetGlassSource.item
                            }
                        }

                        scale: dragArea.pressed ? 1.03 : 1.0
                        Behavior on scale { NumberAnimation { duration: 120; easing.type: Easing.OutCubic } }
                        z: dragArea.pressed ? 10 : 1

                        // edit mode: outline + drag + remove
                        Rectangle {
                            anchors.fill: parent
                            visible: root.editing
                            radius: ww.radiusPx
                            color: "transparent"
                            border.width: 2
                            border.color: Qt.rgba(1, 1, 1, 0.55)
                        }
                        MouseArea {
                            id: dragArea
                            anchors.fill: parent
                            enabled: root.editing
                            cursorShape: root.editing ? (pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor) : Qt.ArrowCursor
                            property real px: 0
                            property real py: 0
                            onPressed: mouse => { var p = mapToItem(ui, mouse.x, mouse.y); px = p.x; py = p.y; }
                            onPositionChanged: mouse => {
                                if (!pressed) return;
                                var p = mapToItem(ui, mouse.x, mouse.y);
                                var nx = Math.max(0, Math.min(ui.width - ww.width, ww.wx + (p.x - px)));
                                var ny = Math.max(0, Math.min(ui.height - ww.height, ww.wy + (p.y - py)));
                                ww.dragDX = nx - ww.wx;
                                ww.dragDY = ny - ww.wy;
                            }
                            onReleased: {
                                root.moveWidget(ww.wid, ww.wx + ww.dragDX, ww.wy + ww.dragDY);
                                ww.dragDX = 0; ww.dragDY = 0;
                            }
                        }
                        Rectangle {   // image or gif widget: choose another picture
                            visible: root.editing && (ww.wtype === "image" || ww.wtype === "gif")
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.bottom: parent.bottom; anchors.bottomMargin: 10
                            width: chooseText.width + 22; height: 26; radius: 13
                            color: chooseMa.pressed ? "#D8D8DC" : "#F2F2F5"
                            border.width: 1
                            border.color: Qt.rgba(0, 0, 0, 0.18)
                            Text { id: chooseText; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr(ww.wtype === "gif" ? "Choose GIF\u2026" : "Choose Image\u2026"); color: "#3A3A3C"; font.family: root.fontFamily; font.pixelSize: 12 }
                            MouseArea { id: chooseMa; anchors.fill: parent; onClicked: ww.wtype === "gif" ? root.pickGif(ww.wid, "small") : root.pickImage(ww.wid, "small") }
                        }
                        // resize knob (bottom-right corner): drag it to step through Small / Medium / Large
                        ResizeKnob {
                            id: sizeKnob
                            active: root.editing
                            ref: ui
                            cornerR: ww.radiusPx
                            sweep: 1; reach: 5                 // desktop widgets get the longer, full-corner knob
                            // pointer position when the knob was grabbed + the widget's size at that moment
                            property real p0x: 0
                            property real p0y: 0
                            property real w0: 0
                            property real h0: 0
                            property bool armed: false
                            onDragStarted: { armed = false; w0 = ww.width; h0 = ww.height; ww.settling = false; settleT.stop(); ww.liveW = w0; ww.liveH = h0; }
                            onDragMoved: (x, y) => {
                                if (!armed) { p0x = x; p0y = y; armed = true; return; }
                                var w = Math.max(0, w0 + (x - p0x)), h = Math.max(0, h0 + (y - p0y));
                                // real time: the widget's frame tracks the pointer between the Small and the Large size
                                var smallD = root.dims("small"), largeD = root.dims("large");
                                ww.liveW = Math.max(smallD[0], Math.min(largeD[0], w));
                                ww.liveH = Math.max(smallD[1], Math.min(largeD[1], h));
                                var gx = root.gridCell + root.gridGapX, gy = root.gridCell + root.gridGapY;
                                var next = root.sizeForDrag(ww.wid, ww.wx, ww.wy, (w + root.gridGapX) / gx, (h + root.gridGapY) / gy, ww.wsize);
                                if (next !== ww.wsize) root.setSizeInPlace(ww.wid, next);
                            }
                            onDragEnded: { armed = false; ww.settling = true; settleT.restart(); ww.liveW = -1; ww.liveH = -1; }
                        }
                        Rectangle {   // "−" remove badge
                            visible: root.editing
                            x: -8; y: -8
                            width: 24; height: 24; radius: 12
                            color: minusMa.pressed ? "#D8D8DC" : "#F2F2F5"
                            border.width: 1
                            border.color: Qt.rgba(0, 0, 0, 0.18)
                            Rectangle { anchors.centerIn: parent; width: 10; height: 2; radius: 1; color: "#3A3A3C" }
                            MouseArea { id: minusMa; anchors.fill: parent; onClicked: root.removeWidget(ww.wid) }
                        }
                    }
                }
            }
        }
    }

    IpcHandler {
        target: "widgets"
        function refresh() { root.refresh(); }
        function edit(on: bool) { root.editing = on; }
    }
}
