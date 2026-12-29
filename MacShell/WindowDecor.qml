// WindowDecor — a macOS window frame on every window: titlebar with the three traffic lights, centred title,
// hairline outline and rounded corners.
//
// Hyprland draws no titlebars, so MacShell draws them. One transparent layer surface per monitor holds a titlebar for each
// window on it. Only the titlebars take clicks (the surface's input mask is the union of their rectangles); everything else
// goes straight to the window underneath.
//
//   * The bar sits in the gap ABOVE the window, like hyprbars does. That needs a top gap of at least 28 px (see macshell.lua).
//     Where there is no room (a window right under the menu bar) the bar is laid over the first 28 px of the window instead.
//   * Lights: red closes, amber minimises, green goes full screen (Alt-click maximises). Hovering the group shows the glyphs;
//     lights of a window that is not focused are grey until you hover them.
//   * Drag the titlebar to move the window (a tiled window becomes floating first), double-click it to maximise / restore.
//   * Border and corners: Hyprland's own border is switched off per window and its corners are rounded to `radius`, then the
//     outline is drawn here so titlebar and window read as one rounded shape. The little wedges that rounding leaves at the
//     window's top corners are filled with the titlebar colour.
//   * MacShell's own windows (Settings, About ...) draw their own lights and are skipped, as are fullscreen windows,
//     windows hidden behind another floating window, and anything smaller than 220 x 120.
//
// Switch it on / off:   qs -c MacShell ipc call windecor toggle | on | off     (also Settings → Behavior)
// Settings are kept in ~/.config/macbar/windecor.json:  enabled, showTitle, radius, excludeClasses
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared"

Scope {
    id: root
    property var hub: null
    readonly property var dock: hub ? hub.dock : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"

    // ── settings ──
    property bool enabled: false
    property bool showTitle: true
    property int radius: 18                       // window corner radius (= the window look's rounding, install.sh WINLOOK_LUA)
    property var excludeClasses: ["org.quickshell", "quickshell"]
    readonly property int barH: 28                // macOS titlebar height
    property bool ready: false
    Component.onDestruction: if (enabled) restoreProps()

    FileView {
        id: store
        path: Quickshell.env("HOME") + "/.config/macbar/windecor.json"
        printErrors: false
        atomicWrites: true
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if (o.enabled !== undefined) root.enabled = !!o.enabled;
                if (o.showTitle !== undefined) root.showTitle = !!o.showTitle;
                if (typeof o.radius === "number") root.radius = Math.max(0, Math.min(24, Math.round(o.radius)));
                if (Array.isArray(o.excludeClasses)) root.excludeClasses = o.excludeClasses.map(String);
            } catch (err) { }
            root.ready = true;
        }
        onLoadFailed: root.ready = true
    }
    Timer {
        id: saveT; interval: 400
        onTriggered: store.setText(JSON.stringify({ enabled: root.enabled, showTitle: root.showTitle, radius: root.radius,
                                                    excludeClasses: root.excludeClasses }, null, 2))
    }
    onEnabledChanged: { if (ready) saveT.restart(); if (!enabled) restoreProps(); recompute(); }
    onShowTitleChanged: if (ready) saveT.restart()
    onExcludeClassesChanged: { if (ready) saveT.restart(); recompute(); }

    // the window positions come from the shell's geometry feed, which only runs when something asks for it
    Binding { target: root.hub; property: "decorWantsGeo"; value: root.enabled; when: root.hub !== null }

    // ── palette (macOS window chrome) ──
    readonly property color barActive: darkMode ? "#383838" : "#ECECEC"
    readonly property color barInactive: darkMode ? "#2D2D2D" : "#F5F5F5"
    readonly property color barLine: darkMode ? Qt.rgba(0, 0, 0, 0.55) : Qt.rgba(0, 0, 0, 0.13)
    // outer edge per state, the same as Hyprland's border on undecorated windows (WINLOOK active / inactive_border)
    readonly property real edgeActiveA: 0.55
    readonly property real edgeInactiveA: 0.08
    readonly property bool reduceMotion: !!(hub && hub.bar && hub.bar.reduceMotion)
    readonly property color outlineInner: darkMode ? Qt.rgba(1, 1, 1, 0.13) : Qt.rgba(1, 1, 1, 0.55)
    readonly property var lights: [
        { c: "#FF5F57", b: "#E2463F", g: "×" },
        { c: "#FEBC2E", b: "#DEA123", g: "−" },
        { c: "#28C840", b: "#1AAB29", g: "↗" }
    ]

    // ── which windows get a bar ──
    readonly property var clients: hub ? (hub.decorClients || []) : []
    readonly property var mons: hub ? (hub.monData || []) : []
    property var barMap: ({})        // address -> descriptor, rebuilt on every geometry update
    property var barOrder: ({})      // monitor name -> [address]; only replaced when the SET changes (keeps the Repeaters stable)
    property string orderKey: ""
    property var applied: ({})       // addresses whose border / rounding we have set
    property bool startupReconciled: false
    // while a titlebar is being dragged its position comes from the pointer, not from the (late) geometry feed
    property string dragAddr: ""
    property real dragX: 0
    property real dragY: 0

    // green traffic-light hover tile menu state
    property string tileMenuAddr: ""
    property string tileMenuScreen: ""
    property real tileMenuX: 0
    property real tileMenuY: 0
    readonly property bool tileMenuOpen: tileMenuAddr !== ""
    function openTileMenu(screenName, addr, sx, sy) {
        tileMenuHideT.stop();
        tileMenuScreen = screenName;
        tileMenuAddr = addr;
        tileMenuX = sx;
        tileMenuY = sy;
    }
    function scheduleCloseTileMenu() { tileMenuHideT.restart(); }
    function closeTileMenu() { tileMenuHideT.stop(); tileMenuAddr = ""; }
    Timer { id: tileMenuHideT; interval: 220; onTriggered: root.tileMenuAddr = "" }

    Timer { id: recomputeT; interval: 16; onTriggered: root.recompute() }
    function scheduleRecompute() { recomputeT.restart(); }
    onClientsChanged: { reconcileStartup(); pruneApplied(); scheduleRecompute(); }
    onMonsChanged: scheduleRecompute()
    onRadiusChanged: { if (ready) saveT.restart(); restoreProps(); recompute(); }
    Component.onCompleted: recompute()

    function fullscreenOf(c) { return !!c && (c.fullscreen === true || (typeof c.fullscreen === "number" && (c.fullscreen & 2) !== 0)); }
    function addrOf(c) { return "0x" + String(c.address).replace(/^0x/, ""); }
    function sel(addr) { return 'window = "address:' + addr + '"'; }

    function restoreAddrProps(addr) {
        Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "unset", ' + sel(addr) + ' })');
        Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "unset", ' + sel(addr) + ' })');
        Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "no_anim", value = "0", ' + sel(addr) + ' })');
    }

    function reconcileStartup() {
        if (startupReconciled || clients.length === 0) return;
        startupReconciled = true;
        for (var i = 0; i < clients.length; i++) {
            var a = addrOf(clients[i]);
            if (a === "0x" || a === "") continue;
            restoreAddrProps(a);
        }
    }

    function pruneApplied() {
        var live = [];
        for (var i = 0; i < clients.length; i++) live.push(addrOf(clients[i]));
        for (var a in applied) if (live.indexOf(a) < 0) delete applied[a];
    }

    function recompute() {
        var map = {}, order = {}, key = [], monById = {}, fsWs = {}, liveSet = {}, nextApplied = {};
        if (enabled) {
            var cs = clients, ms = mons, i, j, c, m, cand = [], occluders = [];
            for (var ak in applied) nextApplied[ak] = applied[ak];
            for (i = 0; i < ms.length; i++) monById[ms[i].id] = ms[i];
            for (i = 0; i < cs.length; i++) {
                c = cs[i];
                if (c.address !== undefined) liveSet[addrOf(c)] = true;
                if (c.mapped && !c.hidden && c.workspace && fullscreenOf(c)) fsWs[c.workspace.id] = true;
            }
            for (i = 0; i < cs.length; i++) {
                c = cs[i];
                if (!c.mapped || c.hidden || !c.at || !c.size || !c.workspace) continue;
                if (c.size[0] <= 0 || c.size[1] <= 0) continue;
                m = monById[c.monitor];
                if (!m) continue;
                var ws = c.workspace.id;
                var special = String(c.workspace.name || "").indexOf("special:") === 0;
                var shown = (m.activeWorkspace && m.activeWorkspace.id === ws) || (m.specialWorkspace && m.specialWorkspace.id !== 0 && m.specialWorkspace.id === ws);
                if (!shown || fsWs[ws]) continue;
                var fh = typeof c.focusHistoryID === "number" ? c.focusHistoryID : 99;
                var top = m.y + (m.reserved ? m.reserved[1] : 0);
                var cAddr = addrOf(c);
                var ax = c.at[0], ay = c.at[1];
                if (dragAddr !== "" && cAddr === dragAddr) { ax = dragX; ay = dragY; }
                var z = (special ? 5000 : 0) + (c.floating || c.fullscreen ? (c.pinned ? 2000 : 1000) + (500 - Math.min(fh, 499)) : 0);
                var excluded = excludeClasses.indexOf(String(c["class"] || "")) >= 0 || excludeClasses.indexOf(String(c.initialClass || "")) >= 0;
                var decorated = c.size[0] >= 220 && c.size[1] >= 120 && !excluded;
                var inset = !decorated || (ay - barH) < top;   // no room above the window: lay the bar over its first 28 px
                var entry = { c: c, addr: cAddr, m: m, inset: inset, z: z, floating: !!c.floating,
                              x: ax, y: inset ? ay : ay - barH, w: c.size[0], h: c.size[1] + (inset ? 0 : barH) };
                // every mapped floating window (including small dialogs and excluded classes) and a maximized one occlude lower bars.
                if (entry.floating || c.fullscreen) occluders.push(entry);
                if (decorated) cand.push(entry);
            }
            for (i = 0; i < cand.length; i++) {
                var a = cand[i], hidden = false, bodyOccluded = false;
                for (j = 0; j < occluders.length; j++) {
                    var b = occluders[j];
                    if (b.addr === a.addr || b.m !== a.m || b.z <= a.z) continue;
                    var ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
                    if (ox <= 2) continue;
                    // does b (with its own bar if decorated) cover the part of a that shows the titlebar?
                    var oyTitle = Math.min(a.y + barH, b.y + b.h) - Math.max(a.y, b.y);
                    if (oyTitle > 2) hidden = true;
                    // hide the Top-layer outline when a higher-z floating window overlaps the body.
                    var oyBody = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
                    if (oyBody > 2) bodyOccluded = true;
                    if (hidden && bodyOccluded) break;
                }
                var addr = a.addr;
                var title = String(a.c.title || "");
                if (title === "") title = String(a.c["class"] || "");
                map[addr] = { addr: addr, mon: a.m.name, x: a.x - a.m.x, y: a.y - a.m.y, w: a.w, h: a.h, inset: a.inset,
                              shown: !hidden, outlineShown: !hidden && !bodyOccluded, active: a.c.focusHistoryID === 0, floating: a.floating, title: title,
                              bh: barH, atX: a.x, atY: a.inset ? a.y : a.y + barH, monX: a.m.x, monY: a.m.y, winW: a.c.size[0] };
                if (!order[a.m.name]) order[a.m.name] = [];
                order[a.m.name].push(addr);
                if (!nextApplied[addr]) {
                    nextApplied[addr] = true;
                    Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel(addr) + ' })');
                    Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "' + radius + '", ' + sel(addr) + ' })');
                    // Hyprland reports where a window is GOING, then slides it there; a separate bar cannot follow a slide. No animation = no lag.
                    Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "no_anim", value = "1", ' + sel(addr) + ' })');
                }
            }
            // restore Hyprland props for windows that dropped out of candidates.
            for (var oldAddr in nextApplied) {
                if (!map[oldAddr]) {
                    if (liveSet[oldAddr]) restoreAddrProps(oldAddr);
                    delete nextApplied[oldAddr];
                }
            }
            applied = nextApplied;
            for (var k in order) { order[k].sort(); key.push(k + ":" + order[k].join(",")); }
        }
        // a title or focus change on another workspace leaves the bars as they are: keep the map, or every bar and mask re-evaluates
        if (JSON.stringify(map) !== JSON.stringify(barMap)) barMap = map;
        var ks = key.join("|");
        if (ks !== orderKey) { orderKey = ks; barOrder = order; }
    }

    // give the windows back their own border / corners (decoration switched off, or the radius changed)
    function restoreProps() {
        for (var addr in applied) restoreAddrProps(addr);
        applied = ({});
    }

    // ── window actions ──
    function focusWin(addr) { Hyprland.dispatch('hl.dsp.focus({ ' + sel(addr) + ' })'); }
    function closeWin(addr) {
        var go = function () { Hyprland.dispatch('hl.dsp.window.close({ ' + sel(addr) + ' })'); };
        if (hub && hub.closeQuietly) hub.closeQuietly(go); else go();     // live captures pause for a moment first (no frame in flight when the window goes)
    }
    function minimizeWin(addr) {
        if (hub && hub.minimizeWindow) hub.minimizeWindow(addr);
        else Hyprland.dispatch('hl.dsp.window.move({ workspace = "special:minimized", follow = false, ' + sel(addr) + ' })');
    }
    function zoomWin(addr, alt) {
        if (alt) Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle", ' + sel(addr) + ' })');
        else Hyprland.dispatch('hl.dsp.window.fullscreen_state({ internal = 2, client = 0, ' + sel(addr) + ' })');
    }
    function maximizeToggle(addr) { Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle", ' + sel(addr) + ' })'); }
    function floatWin(addr) { Hyprland.dispatch('hl.dsp.window.float({ action = "enable", ' + sel(addr) + ' })'); }
    function moveWin(addr, x, y) { Hyprland.dispatch('hl.dsp.window.move({ x = ' + Math.round(x) + ', y = ' + Math.round(y) + ', "exact", ' + sel(addr) + ' })'); }

    // one layer surface per monitor
    Variants {
        model: root.enabled ? Quickshell.screens : []
        PanelWindow {
            id: w
            required property var modelData
            screen: modelData
            // read once: a binding that runs again while an unplugged monitor's window is torn down must not touch the dead screen
            readonly property string scrName: modelData ? modelData.name : ""
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macwindecor"
            WlrLayershell.layer: WlrLayer.Top
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

            readonly property var addrs: root.barOrder[scrName] || []

            // input mask: the union of the titlebars. 24 slots; windows past that still get a bar but cannot be clicked.
            readonly property var rects: {
                var r = [], bm = root.barMap;
                for (var i = 0; i < addrs.length; i++) {
                    var d = bm[addrs[i]];
                    if (d && d.shown) r.push(d);
                }
                return r;
            }
            component Slot: Region {
                required property int idx
                required property var rects
                readonly property var d: rects[idx]
                x: d ? Math.round(d.x) : 0
                y: d ? Math.round(d.y) : 0
                width: d ? Math.round(d.w) : 0
                height: d ? d.bh : 0
            }
            mask: Region {
                Slot { idx: 0; rects: w.rects }
                Slot { idx: 1; rects: w.rects }
                Slot { idx: 2; rects: w.rects }
                Slot { idx: 3; rects: w.rects }
                Slot { idx: 4; rects: w.rects }
                Slot { idx: 5; rects: w.rects }
                Slot { idx: 6; rects: w.rects }
                Slot { idx: 7; rects: w.rects }
                Slot { idx: 8; rects: w.rects }
                Slot { idx: 9; rects: w.rects }
                Slot { idx: 10; rects: w.rects }
                Slot { idx: 11; rects: w.rects }
                Slot { idx: 12; rects: w.rects }
                Slot { idx: 13; rects: w.rects }
                Slot { idx: 14; rects: w.rects }
                Slot { idx: 15; rects: w.rects }
                Slot { idx: 16; rects: w.rects }
                Slot { idx: 17; rects: w.rects }
                Slot { idx: 18; rects: w.rects }
                Slot { idx: 19; rects: w.rects }
                Slot { idx: 20; rects: w.rects }
                Slot { idx: 21; rects: w.rects }
                Slot { idx: 22; rects: w.rects }
                Slot { idx: 23; rects: w.rects }
                Region {
                    x: tilePop.shown ? Math.round(tilePop.x) : 0
                    y: tilePop.shown ? Math.round(tilePop.y - 10) : 0
                    width: tilePop.shown ? Math.round(tilePop.width) : 0
                    height: tilePop.shown ? Math.round(tilePop.height + 10) : 0
                }
            }

            Repeater {
                model: w.addrs
                delegate: Item {
                    id: deco
                    required property string modelData
                    readonly property var m: root.barMap[modelData]
                    readonly property bool active: m ? m.active : false
                    readonly property color barColor: active ? root.barActive : root.barInactive
                    readonly property int r: root.radius
                    // focus change on a critically damped spring: gaining focus 0.20 s, losing it 0.24 s
                    Spring { id: focusS; target: deco.active ? 1 : 0; response: deco.active ? 0.20 : 0.24; animated: !root.reduceMotion }

                    visible: m !== undefined && m !== null && opacity > 0.01
                    opacity: m && m.shown ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                    x: m ? m.x : 0
                    y: m ? m.y : 0
                    width: m ? m.w : 0
                    height: m ? m.h : 0

                    // wedges the window's own rounded top corners leave next to the bar
                    Canvas {
                        id: wedges
                        visible: !!m && !m.inset && deco.r > 0
                        x: 0; y: root.barH; width: parent.width; height: deco.r
                        renderTarget: Canvas.Image
                        property color fillColor: deco.barColor
                        onFillColorChanged: requestPaint()
                        onWidthChanged: requestPaint()
                        onVisibleChanged: requestPaint()
                        Connections { target: deco; function onRChanged() { wedges.requestPaint(); } }
                        onPaint: {
                            var c = getContext("2d"), rr = deco.r, W = width;
                            c.reset();
                            if (rr <= 0 || W <= 2 * rr) return;
                            c.fillStyle = fillColor;
                            c.beginPath();                      // left: the square minus the quarter disc the window keeps
                            c.moveTo(0, 0); c.lineTo(rr, 0); c.arc(rr, rr, rr, -Math.PI / 2, Math.PI, true); c.closePath(); c.fill();
                            c.beginPath();                      // right
                            c.moveTo(W, 0); c.lineTo(W - rr, 0); c.arc(W - rr, rr, rr, -Math.PI / 2, 0, false); c.closePath(); c.fill();
                        }
                    }

                    // titlebar body: rounded top corners only (a taller rounded rectangle, clipped)
                    Item {
                        id: bar
                        x: 0; y: 0; width: parent.width; height: root.barH
                        clip: true
                        Rectangle {
                            width: parent.width; height: root.barH + deco.r + 2
                            radius: deco.r
                            color: deco.barColor
                            Behavior on color { ColorAnimation { duration: 160 } }
                        }
                        Rectangle {                                  // the line under the titlebar
                            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                            height: 1
                            color: root.barLine
                        }
                    }

                    // title, centred between the lights and the right edge
                    Text {
                        visible: root.showTitle
                        x: 80; y: 0
                        width: Math.max(0, parent.width - 160); height: root.barH
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: m ? m.title : ""
                        color: deco.active ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.85))
                                           : (root.darkMode ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.42))
                        font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                        font.weight: Font.DemiBold
                        font.pixelSize: 13
                    }

                    // drag to move, double-click to maximise
                    MouseArea {
                        id: dragMa
                        x: 0; y: 0; width: parent.width; height: root.barH
                        acceptedButtons: Qt.LeftButton
                        property real px: 0
                        property real py: 0
                        property real offX: 0
                        property real offY: 0
                        property bool moving: false
                        property string dragAddrLocal: ""
                        function surf(mouse) { return mapToItem(w.contentItem, mouse.x, mouse.y); }
                        onPressed: mouse => {
                            if (!deco.m) return;
                            var p = surf(mouse);
                            px = p.x; py = p.y;
                            dragAddrLocal = deco.m.addr;
                            offX = Math.min(p.x - (deco.m.atX - deco.m.monX), Math.max(40, deco.m.winW - 40));
                            offY = p.y - (deco.m.atY - deco.m.monY);
                            moving = false;
                            root.focusWin(deco.m.addr);
                        }
                        onPositionChanged: mouse => {
                            if (!pressed || !deco.m || dragAddrLocal === "") return;
                            var p = surf(mouse);
                            if (!moving) {
                                if (Math.abs(p.x - px) + Math.abs(p.y - py) < 5) return;
                                moving = true;
                                if (!deco.m.floating) root.floatWin(dragAddrLocal);
                            }
                            var nx = deco.m.monX + p.x - offX, ny = deco.m.monY + p.y - offY;
                            root.dragX = nx; root.dragY = ny; root.dragAddr = dragAddrLocal;
                            root.scheduleRecompute();
                            root.moveWin(dragAddrLocal, nx, ny);
                            if (root.hub && root.hub.wm && root.hub.wm.updateDragSnap)
                                root.hub.wm.updateDragSnap(w.scrName, dragAddrLocal, deco.m.monX + p.x, deco.m.monY + p.y);
                        }
                        onReleased: {
                            var wasMoving = moving;
                            var addr = dragAddrLocal !== "" ? dragAddrLocal : (deco.m ? deco.m.addr : "");
                            moving = false; root.dragAddr = "";
                            if (wasMoving && addr !== "" && root.hub && root.hub.wm && root.hub.wm.commitDragSnap)
                                root.hub.wm.commitDragSnap(addr);
                            dragAddrLocal = "";
                            root.recompute();
                        }
                        onCanceled: {
                            moving = false; root.dragAddr = ""; dragAddrLocal = "";
                            if (root.hub && root.hub.wm && root.hub.wm.cancelDragSnap) root.hub.wm.cancelDragSnap();
                            root.recompute();
                        }
                        // cross-monitor drags destroy the grabbing delegate without emitting canceled.
                        Component.onDestruction: {
                            var activeAddr = dragAddrLocal !== "" ? dragAddrLocal : (deco.m ? deco.m.addr : "");
                            if (activeAddr !== "" && root.dragAddr === activeAddr) {
                                moving = false;
                                root.dragAddr = "";
                                dragAddrLocal = "";
                                if (root.hub && root.hub.wm && root.hub.wm.cancelDragSnap) root.hub.wm.cancelDragSnap();
                                root.recompute();
                            }
                        }
                        onDoubleClicked: if (deco.m) root.maximizeToggle(deco.m.addr)
                    }

                    // the traffic lights: 12 px, 8 px apart, 13 px from the left edge, centred in the bar
                    Item {
                        id: lightsBox
                        x: 13 - 6; y: 0
                        width: 3 * 12 + 2 * 8 + 12; height: root.barH
                        HoverHandler { id: lightsHover }
                        Row {
                            x: 6; anchors.verticalCenter: parent.verticalCenter
                            spacing: 8
                            Repeater {
                                model: root.lights
                                delegate: Rectangle {
                                    id: light
                                    required property var modelData
                                    required property int index
                                    width: 12; height: 12; radius: 6
                                    readonly property bool coloured: deco.active || lightsHover.hovered
                                    color: coloured ? (lMa.pressed ? Qt.darker(modelData.c, 1.18) : modelData.c)
                                                    : (root.darkMode ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.15))
                                    border.width: 1
                                    border.color: coloured ? modelData.b : (root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.10))
                                    Behavior on color { ColorAnimation { duration: 120 } }
                                    TLGlyph {
                                        anchors.fill: parent
                                        kind: light.modelData.g
                                        opacity: lightsHover.hovered ? 1 : 0
                                        Behavior on opacity { NumberAnimation { duration: 100 } }
                                    }
                                    MouseArea {
                                        id: lMa
                                        anchors.fill: parent; anchors.margins: -3
                                        hoverEnabled: true
                                        acceptedButtons: Qt.LeftButton
                                        Timer {
                                            id: tileDwellT
                                            interval: 300
                                            onTriggered: {
                                                if (!deco.m || light.index !== 2) return;
                                                var pt = light.mapToItem(w.contentItem, 0, light.height);
                                                root.openTileMenu(w.scrName, deco.m.addr, pt.x - 16, pt.y + 8);
                                            }
                                        }
                                        onEntered: {
                                            if (light.index === 2 && deco.m) tileDwellT.restart();
                                        }
                                        onExited: {
                                            tileDwellT.stop();
                                            if (light.index === 2 && root.tileMenuOpen) root.scheduleCloseTileMenu();
                                        }
                                        onClicked: mouse => {
                                            tileDwellT.stop();
                                            root.closeTileMenu();
                                            if (!deco.m) return;
                                            var a = deco.m.addr;
                                            if (light.index === 0) root.closeWin(a);
                                            else if (light.index === 1) root.minimizeWin(a);
                                            else root.zoomWin(a, (mouse.modifiers & Qt.AltModifier) !== 0);
                                            if (root.hub && root.hub.bar && root.hub.bar.playSound) root.hub.bar.playSound("tink", 0.4);
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // outline around titlebar + window (click-through: it is outside the input mask)
                    Rectangle {
                        visible: !!m && m.outlineShown
                        anchors.fill: parent
                        radius: deco.r
                        color: "transparent"
                        border.width: 1
                        border.color: Qt.rgba(1, 1, 1, root.edgeInactiveA + (root.edgeActiveA - root.edgeInactiveA) * focusS.value)
                    }
                    Rectangle {
                        visible: !!m && m.outlineShown
                        anchors.fill: parent; anchors.margins: 1
                        radius: Math.max(0, deco.r - 1)
                        color: "transparent"
                        border.width: 1
                        border.color: root.outlineInner
                        opacity: 0.5 + 0.5 * focusS.value
                    }
                }
            }

            // macOS Sequoia/Tahoe green traffic-light hover tile menu
            Rectangle {
                id: tilePop
                readonly property bool shown: root.tileMenuOpen && root.tileMenuScreen === w.scrName
                visible: shown
                z: 200
                x: Math.max(8, Math.min(w.width - width - 8, root.tileMenuX))
                y: Math.max(32, Math.min(w.height - height - 8, root.tileMenuY))
                width: 226
                height: Math.min(w.height - 32, tileCol.implicitHeight + 18)
                radius: 12
                color: root.darkMode ? Qt.rgba(0.15, 0.15, 0.17, 0.96) : Qt.rgba(0.98, 0.98, 0.99, 0.96)
                border.width: 1
                border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.14)

                HoverHandler {
                    id: popHover
                    onHoveredChanged: {
                        if (hovered) tileMenuHideT.stop();
                        else root.scheduleCloseTileMenu();
                    }
                }

                function pick(preset) {
                    var a = root.tileMenuAddr;
                    root.closeTileMenu();
                    if (preset === "fullscreen") {
                        root.zoomWin(a, false);
                    } else if (root.hub && root.hub.wm) {
                        root.hub.wm.tileWindow(preset, a);
                    }
                }

                Column {
                    id: tileCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                    spacing: 8

                    Text {
                        textFormat: Text.PlainText
                        text: I18n.tr("Move & Resize")
                        color: root.darkMode ? Qt.rgba(1, 1, 1, 0.55) : Qt.rgba(0, 0, 0, 0.50)
                        font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                        font.weight: Font.DemiBold
                        font.pixelSize: 10
                    }

                    // Halves row (Left, Right, Top, Bottom)
                    Row {
                        spacing: 6
                        Repeater {
                            model: [
                                { id: "left",   x: 2, y: 2, w: 18, h: 22, tip: "Left" },
                                { id: "right",  x: 22, y: 2, w: 18, h: 22, tip: "Right" },
                                { id: "top",    x: 2, y: 2, w: 38, h: 10, tip: "Top" },
                                { id: "bottom", x: 2, y: 14, w: 38, h: 10, tip: "Bottom" }
                            ]
                            delegate: Rectangle {
                                required property var modelData
                                width: 46; height: 30; radius: 6
                                color: hMa.containsMouse ? (root.dock ? root.dock.accent : "#0A84FF")
                                     : (root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06))
                                Rectangle {
                                    x: 2 + modelData.x; y: 2 + modelData.y; width: modelData.w; height: modelData.h; radius: 3
                                    color: hMa.containsMouse ? "#FFFFFF" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.72) : Qt.rgba(0, 0, 0, 0.55))
                                }
                                MouseArea {
                                    id: hMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: tilePop.pick(modelData.id)
                                }
                            }
                        }
                    }

                    // Quarters row
                    Row {
                        spacing: 6
                        Repeater {
                            model: [
                                { id: "top-left",     x: 2,  y: 2,  w: 18, h: 10 },
                                { id: "top-right",    x: 22, y: 2,  w: 18, h: 10 },
                                { id: "bottom-left",  x: 2,  y: 14, w: 18, h: 10 },
                                { id: "bottom-right", x: 22, y: 14, w: 18, h: 10 }
                            ]
                            delegate: Rectangle {
                                required property var modelData
                                width: 46; height: 30; radius: 6
                                color: qMa.containsMouse ? (root.dock ? root.dock.accent : "#0A84FF")
                                     : (root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06))
                                Rectangle {
                                    x: 2 + modelData.x; y: 2 + modelData.y; width: modelData.w; height: modelData.h; radius: 3
                                    color: qMa.containsMouse ? "#FFFFFF" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.72) : Qt.rgba(0, 0, 0, 0.55))
                                }
                                MouseArea {
                                    id: qMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: tilePop.pick(modelData.id)
                                }
                            }
                        }
                    }

                    Rectangle { width: parent.width; height: 1; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10) }

                    // Quick layout action rows
                    Repeater {
                        model: [
                            { id: "fill",               label: I18n.tr("Fill") },
                            { id: "center",             label: I18n.tr("Center") },
                            { id: "arrange-left-right", label: I18n.tr("Left & Right") },
                            { id: "restore",            label: I18n.tr("Return to Previous Size") },
                            { id: "fullscreen",         label: I18n.tr("Enter Full Screen") }
                        ]
                        delegate: Rectangle {
                            required property var modelData
                            width: tileCol.width; height: 24; radius: 6
                            color: actMa.containsMouse ? (root.dock ? root.dock.accent : "#0A84FF") : "transparent"
                            Text {
                                anchors { left: parent.left; leftMargin: 8; verticalCenter: parent.verticalCenter }
                                textFormat: Text.PlainText
                                text: modelData.label
                                color: actMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#F5F5F7" : "#1D1D1F")
                                font.family: root.fam
                                font.pixelSize: 12
                            }
                            MouseArea {
                                id: actMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: tilePop.pick(modelData.id)
                            }
                        }
                    }
                }
            }
        }
    }
}
