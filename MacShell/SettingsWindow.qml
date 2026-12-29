import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall
import "SettingsNav.js" as Nav
import "shared"

Window {
    id: prefsWindow
    // The Dock (MacDock.qml root) this window belongs to; everything below reads shell state through it.
    required property var dock
    readonly property var root: dock
    readonly property bool glassGeoOk: prefsGlassGeo.ok   // read by MacDock (winGlassBg)
    function omValues(m) { return m ? m.values : []; }
    function hasCursorVisible(item) { return !!(item && item.cursorVisible !== undefined); }
    function loaderFlag(ld, name) { return !!(ld && ld.item && ld.item[name]); }
    // what the SettingsPane*.qml pages read from here (they get this window as `ctx`)
    readonly property var settingsPal: pal
    readonly property string glassMon: prefsGlassGeo.mon

    title: "macshell Settings"
    // NOT bindings: a bound size gets re-applied by Qt and snaps the window back while it is being resized by hand.
    // The size is set once when the window opens and again only when the UI scale itself changes (see below).
    width: 800
    height: 880
    minimumWidth: 400
    minimumHeight: 300
    visible: false
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint

    // where this window sits on its monitor, for the glass sidebar's backdrop
    QtObject {
        id: prefsGlassGeo
        readonly property var g: {
            var cs = root.glassClients || [], ms = root.hub ? (root.hub.monData || []) : [];
            for (var i = 0; i < cs.length; i++) {
                var c = cs[i];
                if (c.title !== prefsWindow.title || !c.mapped) continue;
                for (var j = 0; j < ms.length; j++) {
                    var mm = ms[j];
                    if (mm.id !== c.monitor) continue;
                    var sc = mm.scale || 1;
                    return { x: c.at[0] - mm.x, y: c.at[1] - mm.y, mw: mm.width / sc, mh: mm.height / sc, mon: mm.name };
                }
            }
            return null;
        }
        readonly property bool ok: g !== null
        // the window content is drawn scaled by the UI scale, so these are expressed in that scaled coordinate space
        readonly property real x: ok ? g.x / root.uiS : 0
        readonly property real y: ok ? g.y / root.uiS : 0
        readonly property real mw: ok ? g.mw / root.uiS : 1
        readonly property real mh: ok ? g.mh / root.uiS : 1
        readonly property string mon: ok ? g.mon : ""
    }

    // ── navigation state ──
    property int cur: 0
    property var backStack: []
    property var fwdStack: []
    property string query: ""

    // grouped like macOS System Settings (sidebar groups and history: SettingsNav.js)
    readonly property var panes: root.settingsPanes

    // the sidebar: panes in group order; while searching only matching panes, each followed by its matching settings rows
    readonly property var navModel: Nav.sidebarModel(panes, Nav.INDEX, query, I18n.tr, 4)

    function setNav(s) { backStack = s.back; fwdStack = s.fwd; cur = s.cur; }
    function go(i) { setNav(Nav.go({ cur: cur, back: backStack, fwd: fwdStack }, i)); }
    function back() { setNav(Nav.back({ cur: cur, back: backStack, fwd: fwdStack })); }
    function forward() { setNav(Nav.forward({ cur: cur, back: backStack, fwd: fwdStack })); }
    onCurChanged: { flick.contentY = 0; Qt.callLater(scrollNavToCur); }
    onQueryChanged: Qt.callLater(scrollNavToCur)
    function scrollNavToCur() {
        var m = navModel;
        if (!m || !navFlick || navFlick.height <= 0) return;
        var y = 0, h = 0;
        for (var i = 0; i < m.length; i++) {
            var isRow = m[i].k === "row";
            var gap = m[i].sep === true || (i === 0 && acct.visible);
            if (!isRow && m[i].i === cur) { y += gap ? 13 : 0; h = 32; break; }
            y += (isRow ? 26 : 32) + (gap ? 13 : 0) + navCol.spacing;
        }
        if (!h) return;
        var top = navFlick.contentY, bottom = top + navFlick.height;
        var maxY = Math.max(0, navFlick.contentHeight - navFlick.height);
        if (y < top) navFlick.contentY = Math.max(0, y - 8);
        else if (y + h > bottom) navFlick.contentY = Math.min(maxY, y + h - navFlick.height + 8);
    }

    // ── jump to a single setting (search hit) ──
    property string jumpTitle: ""        // translated row title to scroll to once the pane is laid out
    property string flashTitle: ""       // the row that briefly lights up (SRow / SLabel)
    property bool escapeCancel: false    // Escape aborts an inline edit instead of committing it on focus loss
    function openHit(e) {
        if (e.k === "pane") { go(e.i); return; }
        go(e.i);
        jumpTitle = I18n.tr(e.t);
        jumpTimer.tries = 0;
        jumpTimer.restart();
    }
    // the best overall match of the search results: Return in the search field opens it
    function openFirstHit() {
        var m = navModel;
        if (!m || m.length === 0) return false;
        var best = null, bestScore = -1;
        for (var n = 0; n < m.length; n++) {
            var e = m[n];
            if (e.k !== "row") continue;
            var sc = Nav.score ? Nav.score(query, [e.t, I18n.tr(e.t)]) : 0;
            if (sc > bestScore) { bestScore = sc; best = e; }
        }
        if (!best) for (var p = 0; p < m.length; p++) if (m[p].k === "pane") { best = m[p]; break; }
        if (!best) return false;
        openHit(best);
        searchInput.text = "";
        return true;
    }
    function findRow(it, want) {
        if (!it || !it.visible) return null;
        if (it.title === want || (it.header === true && it.text === want)) return it;
        var ch = it.children || [];
        for (var i = 0; i < ch.length; i++) { var f = findRow(ch[i], want); if (f) return f; }
        return null;
    }
    Timer {
        id: jumpTimer
        property int tries: 0
        interval: 40
        repeat: true
        onTriggered: {
            var row = prefsWindow.findRow(paneLoader.item, prefsWindow.jumpTitle);
            if (!row) { if (++tries >= 12) { stop(); prefsWindow.jumpTitle = ""; } return; }
            stop();
            var y = row.mapToItem(paneLoader, 0, 0).y + paneLoader.y;
            flick.contentY = Math.max(0, Math.min(y - 96, flick.contentHeight - flick.height));
            prefsWindow.flashTitle = prefsWindow.jumpTitle;
            prefsWindow.jumpTitle = "";
            flashTimer.restart();
        }
    }
    Timer { id: flashTimer; interval: 1400; onTriggered: prefsWindow.flashTitle = "" }

    // System Settings keys: Cmd+F search, Cmd+[ / Cmd+] (and Alt+arrows) back / forward.
    // Suppressed while a text field is focused so typing (Ctrl+W word delete, Alt+arrow word jumps) is not stolen.
    readonly property bool textInputFocused: { var af = activeFocusItem; return hasCursorVisible(af); }
    Shortcut { sequences: ["Ctrl+F"]; enabled: !prefsWindow.textInputFocused; onActivated: { searchInput.forceActiveFocus(); searchInput.selectAll(); } }
    Shortcut { sequences: ["Ctrl+[", "Alt+Left"]; enabled: !prefsWindow.textInputFocused; onActivated: prefsWindow.back() }
    Shortcut { sequences: ["Ctrl+]", "Alt+Right"]; enabled: !prefsWindow.textInputFocused; onActivated: prefsWindow.forward() }

    Shortcut { sequences: ["Ctrl+W"]; enabled: !prefsWindow.textInputFocused; onActivated: prefsWindow.visible = false }

    // Settings always opens as a floating, centred window: the shell registers its own window rule (root.registerSettingsRule),
    // so no windowrule is needed in the Hyprland config. The dispatches below are only the fallback / re-apply.
    // Defer the network update check past the first paint so opening Settings feels instant. The check itself is
    // cached in MacBar (8 h TTL), so reopening Settings does not hit GitHub again; the manual button forces it.
    Timer {
        id: updateCheckDelay
        interval: 1500
        onTriggered: if (prefsWindow.visible && root.bar) root.bar.checkForUpdates(true, false)
    }
    // cached Storage pane breakdown so reopening within 10 min avoids re-running du
    property var storageCache: ({ totalGb: 0, usedGb: 0, availGb: 0, segments: [] })
    property real storageCacheTs: 0
    readonly property real storageCacheTtlMs: 10 * 60 * 1000
    // avatar existence check avoids Qt Image WARN when ~/.face does not exist
    property bool faceExists: false
    property int faceVer: 0
    function userInitials(name) {
        var s = String(name || Quickshell.env("USER") || "").trim();
        if (!s) return "?";
        var parts = s.split(/\s+/);
        if (parts.length >= 2 && parts[0].length > 0 && parts[parts.length - 1].length > 0)
            return String(parts[0].charAt(0) + parts[parts.length - 1].charAt(0)).toUpperCase();
        return String(s.charAt(0)).toUpperCase();
    }
    Process {
        id: faceProbe
        command: ["sh", "-c", "[ -s \"$HOME/.face\" ] && [ -r \"$HOME/.face\" ] && echo 1 || echo 0"]
        stdout: StdioCollector { onStreamFinished: prefsWindow.faceExists = text.trim() === "1" }
    }

    onActiveChanged: if (active && !activeFocusItem) windowFrame.forceActiveFocus();
    onVisibleChanged: {
        if (visible) {
            root.registerSettingsRule(false);
            if (root.bar) { root.bar.updateDialogOpen = root.bar.updateState === "available"; updateCheckDelay.restart(); }
            if (!faceProbe.running) faceProbe.running = true;
            showNormal(); applyScaledSize(); userMoved = false; floatTries = 0; focusPending = true; floatTimer.restart();
            if (root.glassState === "idle") root.startGlass();
            windowFrame.forceActiveFocus();
        } else {
            updateCheckDelay.stop();
            floatTimer.stop();
        }
    }
    property int floatTries: 0
    property bool userMoved: false
    // focus once per open: a UI-scale change restarts the float pass and must not steal focus again
    property bool focusPending: false
    readonly property int maxScreenW: {
        var fm = Hyprland.focusedMonitor;
        if (fm && fm.width > 0) return Math.round(fm.width / (fm.scale || 1));
        return Quickshell.screens.length > 0 ? Quickshell.screens[0].width : 1920;
    }
    readonly property int maxScreenH: {
        var fm = Hyprland.focusedMonitor;
        if (fm && fm.height > 0) return Math.round(fm.height / (fm.scale || 1));
        return Quickshell.screens.length > 0 ? Quickshell.screens[0].height : 1080;
    }
    readonly property int preferredWidth: Math.min(Math.round(800 * root.uiS), Math.max(560, maxScreenW - 48))
    // below this the wider rows of the pages no longer fit beside the sidebar
    readonly property int minWidthPx: Math.min(Math.round(700 * root.uiS), Math.max(560, maxScreenW - 48))
    readonly property int preferredHeight: Math.min(Math.round(880 * root.uiS), Math.max(380, maxScreenH - 130))
    // the UI scale changed while the window is open: Hyprland keeps the old floating size (and its blur / shadow region), so
    // tell it the new size again
    // ── resize that only applies when you let go ──
    // The edge handles no longer start the compositor's live resize: they remember where the drag began, and when the button is
    // released the window is resized once, to the size the drag ended at (left / top edges also move the window so the opposite
    // edge stays put).
    property var rs: null
    function rsBegin(edges, p) { userMoved = true; floatTimer.stop(); rs = { e: edges, x: p.x, y: p.y, w: width, h: height }; }
    function rsEnd(p) {
        if (!rs) return;
        var e = rs.e, dx = p.x - rs.x, dy = p.y - rs.y;
        rs = null;
        var minW = minWidthPx, minH = Math.round(380 * root.uiS);
        var nw = width, nh = height;
        if (e & Qt.RightEdge)  nw = width + dx;
        if (e & Qt.LeftEdge)   nw = width - dx;
        if (e & Qt.BottomEdge) nh = height + dy;
        if (e & Qt.TopEdge)    nh = height - dy;
        nw = Math.max(minW, Math.round(nw)); nh = Math.max(minH, Math.round(nh));
        if (Quickshell.env("MACSHELL_DEBUG") === "1")
            console.log('[macshell-settings] resize on release:', width + 'x' + height, '->', nw + 'x' + nh);
        if (nw === width && nh === height) return;
        var sel = 'window = "title:^(' + title + ')$"';
        // current position (left / top edges keep the opposite edge fixed by moving the window as well)
        var ox = null, oy = null, cs = root.glassClients || [];
        for (var i = 0; i < cs.length; i++) if (cs[i].title === title && cs[i].mapped) { ox = cs[i].at[0]; oy = cs[i].at[1]; break; }
        Hyprland.dispatch('hl.dsp.window.resize({ x = ' + nw + ', y = ' + nh + ', "exact", ' + sel + ' })');
        if (ox !== null && ((e & Qt.LeftEdge) || (e & Qt.TopEdge))) {
            var nx = (e & Qt.LeftEdge) ? ox + (width - nw) : ox;
            var ny = (e & Qt.TopEdge) ? oy + (height - nh) : oy;
            Hyprland.dispatch('hl.dsp.window.move({ x = ' + nx + ', y = ' + ny + ', ' + sel + ' })');
        }
    }

    function applyScaledSize() {
        minimumWidth = minWidthPx; minimumHeight = Math.round(380 * root.uiS);
        width = preferredWidth; height = preferredHeight;
    }
    Component.onCompleted: applyScaledSize()
    Connections {
        target: root
        function onUiSChanged() { prefsWindow.applyScaledSize(); if (prefsWindow.visible) { prefsWindow.userMoved = false; prefsWindow.floatTries = 0; floatTimer.restart(); } }
    }
    function floatNow() {
        // Apply float/props/size/center once after map (event below, or the timer after 2 ticks), never fighting a user drag.
        var sel = 'window = "title:^(' + prefsWindow.title + ')$"';
        Hyprland.dispatch('hl.dsp.window.float({ action = "enable", ' + sel + ' })');
        Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset", ' + sel + ' })');
        Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel + ' })');
        Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "' + Math.round(windowFrame.radius * root.uiS) + '", ' + sel + ' })');
        Hyprland.dispatch('hl.dsp.window.resize({ x = ' + prefsWindow.preferredWidth + ', y = ' + prefsWindow.preferredHeight + ', "exact", ' + sel + ' })');
        Hyprland.dispatch('hl.dsp.window.center({ ' + sel + ' })');
        // opened from the apple menu or the Dock over another app: focus it here, after it is mapped (once per open)
        if (prefsWindow.focusPending) {
            prefsWindow.focusPending = false;
            Hyprland.dispatch('hl.dsp.focus({ ' + sel + ' })');
        }
    }
    // Hyprland says the window is mapped: place and focus it right then; floatTimer only covers a missed event
    Connections {
        target: floatTimer.running ? root.hub : null
        ignoreUnknownSignals: true
        function onHyprWindowEvent(name, data) {
            if (name !== "openwindow" || !data.endsWith("," + prefsWindow.title)) return;
            floatTimer.stop();
            if (!prefsWindow.userMoved) prefsWindow.floatNow();
        }
    }
    Timer {
        id: floatTimer
        interval: 60
        repeat: true
        onTriggered: {
            if (!prefsWindow.visible || prefsWindow.userMoved) { stop(); return; }
            var mapped = false, cs = root.glassClients || [];
            for (var i = 0; i < cs.length; i++) {
                if (cs[i].title === prefsWindow.title && cs[i].mapped) { mapped = true; break; }
            }
            var tries = ++prefsWindow.floatTries;
            if (!mapped && tries < 2) return;
            prefsWindow.floatNow();
            stop();
        }
    }

    // ── palette ──
    QtObject {
        id: pal
        readonly property bool dark: root.darkMode
        readonly property string fam: root.fontFamily
        readonly property color accent: root.accent
        readonly property bool glass: root.liquidActive
        readonly property color content: glass ? (dark ? Qt.rgba(0.09, 0.09, 0.10, 0.58) : Qt.rgba(0.97, 0.97, 0.98, 0.62))
                                               : (dark ? "#1E1E1E" : "#F5F5F7")
        readonly property color sidebar: dark ? "#292929" : "#E9E9EC"
        // the pages are opaque (only the sidebar is translucent), so the cards are solid too
        readonly property color contentSolid: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color sidebarGlass: dark ? Qt.rgba(0.17, 0.17, 0.18, 0.55) : Qt.rgba(0.94, 0.94, 0.96, 0.60)
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color cardBorder: dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.12)
        // two-tone macOS window edge: a thin dark line outside, a soft highlight just inside it
        readonly property color edgeOuter: Qt.rgba(1, 1, 1, 0.55)      // = WINLOOK active_border rgba(ffffff8c)
        readonly property real edgeInactiveA: 0.08                       // = WINLOOK inactive_border rgba(ffffff14)
        readonly property color edgeInner: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.65)
        readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.12)
        // the sidebar column / page seam: a crisp dark hairline like System Settings (a light one beside the card's light
        // border read as a second, blurry edge)
        readonly property color divider: dark ? Qt.rgba(0, 0, 0, 0.45) : Qt.rgba(0, 0, 0, 0.10)
        readonly property color text: dark ? "#F5F5F7" : "#1D1D1F"
        readonly property color text2: dark ? Qt.rgba(1, 1, 1, 0.56) : Qt.rgba(0, 0, 0, 0.62)
        readonly property color text3: dark ? Qt.rgba(1, 1, 1, 0.32) : Qt.rgba(0, 0, 0, 0.30)
        readonly property color track: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.13)
        readonly property color switchOff: dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.14)
        readonly property color ctrl: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
        readonly property color ctrlSel: dark ? "#636366" : "#FFFFFF"
        readonly property color button: dark ? Qt.rgba(1, 1, 1, 0.13) : "#FFFFFF"
        readonly property color buttonPressed: dark ? Qt.rgba(1, 1, 1, 0.24) : "#E4E4E7"
        readonly property color buttonBorder: dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.20)
        readonly property color field: dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.06)
        readonly property color hover: dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.05)
        readonly property color selInactive: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
        function lightBorder(active, c) { return active ? Qt.darker(c, dark ? 1.12 : 1.22) : "transparent"; }
        readonly property color lightOff: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.15)
        readonly property color danger: dark ? "#FF453A" : "#CC0014"
        // status colours used as text
        readonly property color ok: dark ? "#30D158" : "#19722F"
        readonly property color warn: dark ? "#FF9F0A" : "#9A5200"
        readonly property color info: dark ? "#0A84FF" : "#0066CC"
        // what the shared controls (SettingsControls.qml) reach through `t`
        readonly property var win: prefsWindow
        readonly property var dock: root
        readonly property var frame: windowFrame
    }

    NumberAnimation { id: fadeIn; target: paneLoader; property: "opacity"; from: 0; to: 1; duration: 160 }

    // ── frame ──
    Rectangle {
        id: windowFrame
        focus: true
        // Context-sensitive Escape: open SPopUp menus close via Popup.CloseOnEscape first;
        // then modal update dialog -> search query -> inline TextInput blur -> close window.
        Keys.onEscapePressed: ev => {
            var af = prefsWindow.activeFocusItem;
            var inlineEditing = !!(af && af !== windowFrame && af !== searchInput && hasCursorVisible(af));
            var act = Nav.escapeAction({
                updateDialogOpen: !!(root.bar && root.bar.updateDialogOpen),
                searchQuery: searchInput.text !== "",
                inlineEditing: inlineEditing
            });
            if (act === "closeUpdateDialog") {
                if (root.bar) root.bar.updateDialogOpen = false;
            } else if (act === "clearSearch") {
                searchInput.text = "";
            } else if (act === "blurInput") {
                prefsWindow.escapeCancel = true;
                windowFrame.forceActiveFocus();
                Qt.callLater(function () { prefsWindow.escapeCancel = false; });
            } else {
                prefsWindow.visible = false;
            }
            ev.accepted = true;
        }
        // drawn at a scaled size: the whole window content shrinks with the UI scale, the window itself shrinks to match
        width: parent.width / root.uiS; height: parent.height / root.uiS
        scale: root.uiS; transformOrigin: Item.TopLeft
        radius: 18                  // the window look's corner radius (install.sh WINLOOK_LUA: rounding = 18)
        color: "transparent"        // the sidebar is translucent (blur of what is behind the window), the pages are opaque
        border.width: 1
        // window look per state (same as Hyprland's border for other windows): a light edge while focused, almost none
        // when not; the change rides a critically damped spring (on 0.20 s, off 0.24 s)
        Spring { id: focusS; target: prefsWindow.active ? 1 : 0; response: prefsWindow.active ? 0.20 : 0.24; animated: !(root.bar && root.bar.reduceMotion) }
        border.color: Qt.rgba(1, 1, 1, pal.edgeInactiveA + (pal.edgeOuter.a - pal.edgeInactiveA) * focusS.value)

        // inner highlight (on top of everything, never takes the mouse)
        Rectangle {
            anchors.fill: parent; anchors.margins: 1
            radius: windowFrame.radius - 1
            color: "transparent"
            border.width: 1; border.color: Qt.rgba(pal.edgeInner.r, pal.edgeInner.g, pal.edgeInner.b, pal.edgeInner.a * (0.4 + 0.6 * focusS.value))
            z: 900
        }

        // "New update x.x.x": shown by itself when Settings opens and a newer version exists. Nothing is downloaded.
        Item {
            id: updateOverlay
            anchors.fill: parent
            z: 1000
            visible: root.bar && root.bar.updateDialogOpen
            MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons }     // modal: blocks the page underneath
            Rectangle { anchors.fill: parent; radius: windowFrame.radius; color: Qt.rgba(0, 0, 0, pal.dark ? 0.45 : 0.25) }
            Rectangle {
                anchors.centerIn: parent
                width: 300; height: 176
                radius: 14
                color: pal.contentSolid
                border.width: 1; border.color: pal.buttonBorder
                Text {
                    x: 0; y: 28; width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("New update ") + (root.bar ? root.bar.updateVersion : "")
                    color: pal.text
                    font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.weight: Font.DemiBold
                    font.pixelSize: 17
                }
                Text {
                    x: 20; y: 62; width: parent.width - 40
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: I18n.tr("A new version of MacShell is available.")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 13
                }
                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom; anchors.bottomMargin: 20
                    spacing: 10
                    SettingsControls.SButton {
                        t: pal
                        text: I18n.tr("Update")
                        onClicked: { if (root.bar) root.bar.openUpdateLink(); }
                    }
                    SettingsControls.SButton {
                        t: pal
                        text: I18n.tr("Close")
                        onClicked: { if (root.bar) root.bar.updateDialogOpen = false; }
                    }
                }
            }
        }

        // Liquid Glass sidebar column. Hyprland's own window blur is far too weak to frost it (the wallpaper showed through
        // almost unfiltered), so the column draws its own backdrop: the wallpaper exactly where the window sits, blurred once
        // like Spotlight, under the same liquidglass shader as the Control Center. Static picture: nothing re-renders while
        // it is open; the Loader is gone while Settings is closed. It reaches 24 px under the opaque page area, which hides
        // its right corners. Without it (no Liquid Glass, no position yet) the old tint over Hyprland's blur stays.
        Loader {
            id: sbGlass
            x: 1; y: 1; z: -1
            width: sidebar.edge + 23; height: windowFrame.height - 2
            active: prefsWindow.visible && root.liquidActive && prefsGlassGeo.ok && root.wallpaperFor(prefsGlassGeo.mon) !== ""
            readonly property bool on: status === Loader.Ready && loaderFlag(sbGlass, "ready")
            sourceComponent: Item {
                id: sgl
                readonly property real m: 64            // backdrop margin (room for the blur and the refraction)
                readonly property bool ready: wpImg.status === Image.Ready
                opacity: ready ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                property int capStep: 0
                function recap() { capStep = 0; capTimer.restart(); }
                Timer {
                    id: capTimer
                    interval: 0
                    onTriggered: {
                        if (sgl.capStep === 0) wpSrc.scheduleUpdate();
                        else wpBlurSrc.scheduleUpdate();
                        sgl.capStep++;
                        if (sgl.capStep < 2) capTimer.restart();
                    }
                }
                readonly property string capSig: [prefsGlassGeo.x, prefsGlassGeo.y, prefsGlassGeo.mw, prefsGlassGeo.mh, prefsGlassGeo.mon, wp.width, wp.height, wpImg.source].join("|")
                onCapSigChanged: recap()
                Component.onCompleted: recap()
                Item {
                    id: wp
                    x: -sgl.m; y: -sgl.m
                    width: sgl.width + 2 * sgl.m; height: sgl.height + 2 * sgl.m
                    Rectangle { anchors.fill: parent; color: "#141418" }
                    Image {
                        id: wpImg
                        x: sgl.m - 1 - prefsGlassGeo.x
                        y: sgl.m - 1 - prefsGlassGeo.y
                        width: prefsGlassGeo.mw; height: prefsGlassGeo.mh
                        source: FileUrl.fromPath(GlassWall.file(root.hub, root.wallpaperFor(prefsGlassGeo.mon), sourceSize.width))
                        // wpSrc halves it before the blur, so half the monitor is all it can show. Same key as the Dock's and the
                        // desktop's glass wallpaper (half the monitor in device pixels, width only): Qt then shares their decoded copy
                        sourceSize.width: Math.max(1, Math.round(prefsGlassGeo.mw * root.uiS * 0.5 * Math.max(1, windowFrame.Screen.devicePixelRatio)))
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true; smooth: true
                        onStatusChanged: if (status === Image.Ready) sgl.recap()
                    }
                }
                ShaderEffectSource {
                    id: wpSrc
                    sourceItem: wp
                    hideSource: true
                    live: false
                    textureSize: Qt.size(Math.max(1, Math.round(wp.width / 2)), Math.max(1, Math.round(wp.height / 2)))
                    visible: false
                }
                MultiEffect {
                    id: wpBlur
                    source: wpSrc
                    width: wpSrc.textureSize.width; height: wpSrc.textureSize.height
                    blurEnabled: true
                    blurMax: 64                         // Spotlight's strong frost: the sidebar rows stay readable over anything
                    blur: 1.0
                    autoPaddingEnabled: false
                    visible: false
                }
                ShaderEffectSource {
                    id: wpBlurSrc
                    sourceItem: wpBlur
                    live: false
                    mipmap: true                        // liquidglass.frag samples with textureLod(): it needs mip levels
                    visible: false
                }
                GlassCtx {
                    id: gctx
                    showBorders: root.bar ? root.bar.showBorders : false
                    contrastBoost: root.bar && root.bar.increaseContrast ? 0.25 : 0
                    src: wpBlurSrc
                    frame: windowFrame
                    srcRect: Qt.rect(1 - sgl.m, 1 - sgl.m, wp.width, wp.height)
                    liquid: true
                    shaderUrl: root.glassShaderUrl
                    dark: pal.dark
                    veil: pal.dark ? 1.2 : 0              // twice Spotlight's: white rows stay >= 4.5:1 even over a bright yellow wallpaper
                    lightVeil: 1.0
                    tint: root.bar ? root.bar.glassOpacity : 0.42
                    intensity: root.bar ? Math.max(1, root.bar.glassIntensity) : 1     // text-heavy: only towards Tinted
                    strength: (root.bar ? root.bar.glassLiquid : 1) * 0.6
                    rim: (root.bar ? root.bar.glassRim : 0.45) * 0.35
                    rimTint: 1
                    ringW: 0.35
                    whiteEdge: false
                    grain: root.bar ? root.bar.glassGrain : 0.015
                    magnifyMul: 0
                    onFailed: root.glassState = "failed"
                }
                // the column: a big flat pane (barely any lens), the floating sidebar card on top is the real lens
                GGlass {
                    anchors.fill: parent
                    gx: gctx
                    cornerR: windowFrame.radius - 1
                    thickness: 18
                    strengthMul: 0.35
                    shadowAmt: 0
                    flatInner: 1
                }
                // the floating sidebar card lens: shares gctx's lifetime and sgl's fade
                GGlass {
                    visible: sidebar.floating
                    x: sidebar.x - sbGlass.x
                    y: sidebar.y - sbGlass.y
                    width: sidebar.width
                    height: sidebar.height
                    gx: gctx
                    cornerR: sidebar.radius
                    thickness: 22
                    shadowAmt: 0.18
                    flatInner: 1
                }
                Rectangle { x: sidebar.edge - 2; width: 1; height: parent.height; color: pal.divider }    // hairline to the page area
            }
        }

        // opaque page area: from the sidebar column's right edge to the window edge (rounded on the right only)
        Rectangle {
            x: sidebar.edge; y: 1
            width: parent.width - x - 1; height: parent.height - 2
            radius: windowFrame.radius - 1
            color: pal.contentSolid
            Rectangle { anchors.left: parent.left; width: 12; height: parent.height; color: parent.color }
        }

        // Native Wayland resize handles for this frameless window.
        MouseArea { x: 12; y: 0; width: parent.width - 24; height: 6; z: 1000; cursorShape: Qt.SizeVerCursor; onPressed: m => { prefsWindow.rsBegin(Qt.TopEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: 12; y: parent.height - 6; width: parent.width - 24; height: 6; z: 1000; cursorShape: Qt.SizeVerCursor; onPressed: m => { prefsWindow.rsBegin(Qt.BottomEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: 0; y: 12; width: 6; height: parent.height - 24; z: 1000; cursorShape: Qt.SizeHorCursor; onPressed: m => { prefsWindow.rsBegin(Qt.LeftEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: parent.width - 6; y: 12; width: 6; height: parent.height - 24; z: 1000; cursorShape: Qt.SizeHorCursor; onPressed: m => { prefsWindow.rsBegin(Qt.RightEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: 0; y: 0; width: 12; height: 12; z: 1001; cursorShape: Qt.SizeFDiagCursor; onPressed: m => { prefsWindow.rsBegin(Qt.TopEdge | Qt.LeftEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: parent.width - 12; y: 0; width: 12; height: 12; z: 1001; cursorShape: Qt.SizeBDiagCursor; onPressed: m => { prefsWindow.rsBegin(Qt.TopEdge | Qt.RightEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: 0; y: parent.height - 12; width: 12; height: 12; z: 1001; cursorShape: Qt.SizeBDiagCursor; onPressed: m => { prefsWindow.rsBegin(Qt.BottomEdge | Qt.LeftEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }
        MouseArea { x: parent.width - 12; y: parent.height - 12; width: 12; height: 12; z: 1001; cursorShape: Qt.SizeFDiagCursor; onPressed: m => { prefsWindow.rsBegin(Qt.BottomEdge | Qt.RightEdge, mapToItem(null, m.x, m.y)); }; preventStealing: true; onReleased: m => { prefsWindow.rsEnd(mapToItem(null, m.x, m.y)); }; }

        // drag the window by its top strip
        Item {
            z: 3        // above the page scroller (which now reaches the top), below the sidebar with the traffic lights
            width: parent.width
            height: 52
            DragHandler {
                target: null
                onActiveChanged: if (active) { prefsWindow.userMoved = true; floatTimer.stop(); prefsWindow.startSystemMove(); }
            }
        }

        // ───────── sidebar ─────────
        Rectangle {
            id: sidebar
            z: 4
            // macOS 27: the sidebar is a glass card floating inside its translucent column (set floating to false for the flat one
            // attached to the window edge). Concentric corners: card radius = window radius - inset.
            readonly property bool floating: true
            readonly property real inset: floating ? 8 : 1
            readonly property real edge: x + width + (floating ? inset : 0)     // where the opaque page area starts
            x: sidebar.inset; y: sidebar.inset
            width: sidebar.floating ? 224 : 232
            height: parent.height - 2 * sidebar.inset
            radius: windowFrame.radius - sidebar.inset
            // Liquid Glass (sbGlass): the card lens sits inside sbGlass behind the sidebar rows. Fallback: a translucent pane
            // over Hyprland's blur of what's behind the window
            color: sidebar.floating && !sbGlass.on ? (pal.dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(1, 1, 1, 0.35)) : "transparent"
            border.width: sidebar.floating ? 1 : 0
            border.color: pal.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(1, 1, 1, 0.60)
            // the column's translucent fill (behind the card), drawn as ONE layer so the rounded body and the square right edge
            // don't add up to a darker band: both shapes are opaque inside the layer, and the layer carries the translucency
            Item {
                visible: !sbGlass.on
                x: 1 - sidebar.x; y: 1 - sidebar.y
                width: sidebar.edge - 1; height: windowFrame.height - 2
                z: -1
                layer.enabled: true
                opacity: pal.sidebarGlass.a
                Rectangle { anchors.fill: parent; radius: windowFrame.radius - 1; color: Qt.rgba(pal.sidebarGlass.r, pal.sidebarGlass.g, pal.sidebarGlass.b, 1) }
                Rectangle { anchors.right: parent.right; width: 14; height: parent.height; color: Qt.rgba(pal.sidebarGlass.r, pal.sidebarGlass.g, pal.sidebarGlass.b, 1) }
                Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Qt.rgba(pal.divider.r, pal.divider.g, pal.divider.b, Math.min(1, pal.divider.a / Math.max(0.01, pal.sidebarGlass.a))) }
            }

            // Hidden Liquid Glass capture: the wallpaper exactly where the window sits, grabbed as ONE picture.
            // Nothing is drawn fullscreen — only the back / forward pill refracts this picture (via pillSrc).
            Loader {
                id: sbLd
                parent: windowFrame
                z: -60
                active: false      // the < > pill no longer refracts the wallpaper: // settingsGlass && the window's position on its monitor is known
                readonly property real pillM: 64                    // backdrop margin around the window (refraction reach)
                sourceComponent: Item {
                    id: sbg
                    readonly property real m: sbLd.pillM
                    readonly property var pillSrc: sbPillSes          // exposed for the back / forward pill (ids inside don't escape)
                    Item {
                        id: prefsBackdrop
                        parent: windowFrame
                        x: -sbg.m; y: -sbg.m
                        z: -100
                        width: windowFrame.width + 2 * sbg.m
                        height: windowFrame.height + 2 * sbg.m
                        Rectangle { anchors.fill: parent; color: "#141418" }
                        Image {
                            x: sbg.m - prefsGlassGeo.x
                            y: sbg.m - prefsGlassGeo.y
                            width: prefsGlassGeo.mw; height: prefsGlassGeo.mh
                            source: FileUrl.fromPath(GlassWall.file(root.hub, root.wallpaperFor(prefsGlassGeo.mon), sourceSize.width))
                            sourceSize.width: prefsGlassGeo.mw
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true; smooth: true
                        }
                        LiveWall {
                            x: sbg.m - prefsGlassGeo.x
                            y: sbg.m - prefsGlassGeo.y
                            width: prefsGlassGeo.mw; height: prefsGlassGeo.mh
                            role: "settings"
                            video: root.bar ? root.bar.glassVideo : ""
                            live: root.glassLive && prefsWindow.visible
                            priority: 40
                            paused: !!root.bar && root.bar.gaming
                        }
                    }
                    ShaderEffectSource {
                        id: sbPillSes
                        sourceItem: prefsBackdrop
                        hideSource: true
                        live: prefsWindow.visible && root.settingsGlass
                        mipmap: true
                        visible: false
                        textureSize: Qt.size(Math.round(prefsBackdrop.width / 2), Math.round(prefsBackdrop.height / 2))
                    }
                }
            }

            // traffic lights
            Item {
                id: lights
                x: 17; y: 14
                width: 58; height: 14
                Row {
                    scale: 0.93; transformOrigin: Item.TopLeft      // a touch smaller
                    spacing: 8
                    Repeater {
                        model: [
                            { c: "#FF5F57", g: "\u00D7", on: true },
                            { c: "#FEBC2E", g: "\u2212", on: false },     // minimize: not available (greyed out)
                            { c: "#28C840", g: "↗", on: true }
                        ]
                        delegate: Rectangle {
                            required property var modelData
                            width: 14; height: 14; radius: 7
                            color: (modelData.on && (prefsWindow.active || lightsMa.containsMouse))
                                   ? modelData.c : pal.lightOff
                            border.width: 1
                            border.color: pal.lightBorder(modelData.on && (prefsWindow.active || lightsMa.containsMouse), modelData.c)
                            Canvas {
                                anchors.fill: parent
                                visible: lightsMa.containsMouse && parent.modelData.on
                                onVisibleChanged: if (visible) requestPaint()
                                onPaint: {
                                    var ctx = getContext("2d");
                                    ctx.clearRect(0, 0, width, height);
                                    if (parent.modelData.g === "\u00D7") {
                                        ctx.strokeStyle = "rgba(0,0,0,0.58)";
                                        ctx.lineWidth = 1.1;
                                        ctx.lineCap = "round";
                                        ctx.beginPath();
                                        ctx.moveTo(4.9, 4.9); ctx.lineTo(9.1, 9.1);
                                        ctx.moveTo(9.1, 4.9); ctx.lineTo(4.9, 9.1);
                                        ctx.stroke();
                                    } else if (parent.modelData.g === "\u2212") {
                                        ctx.strokeStyle = "rgba(0,0,0,0.58)";
                                        ctx.lineWidth = 1.2;
                                        ctx.lineCap = "round";
                                        ctx.beginPath();
                                        ctx.moveTo(3.5, 7.0); ctx.lineTo(10.5, 7.0);
                                        ctx.stroke();
                                    } else if (parent.modelData.g === "↗") {
                                        ctx.fillStyle = "rgba(0,0,0,0.58)";
                                        ctx.beginPath();
                                        ctx.moveTo(6, 4); ctx.lineTo(10, 4); ctx.lineTo(10, 8);
                                        ctx.closePath();
                                        ctx.fill();
                                        ctx.beginPath();
                                        ctx.moveTo(8, 10); ctx.lineTo(4, 10); ctx.lineTo(4, 6);
                                        ctx.closePath();
                                        ctx.fill();
                                    }
                                }
                            }
                        }
                    }
                }
                MouseArea {
                    id: lightsMa
                    anchors.fill: parent
                    hoverEnabled: true
                    onClicked: mouse => {
                        if (mouse.x < 22) prefsWindow.visible = false;
                        else if (mouse.x < 44) { }      // minimize is greyed out and does nothing
                        else if (mouse.x < 58) {
                            if (prefsWindow.visibility === Window.FullScreen) prefsWindow.showNormal();
                            else prefsWindow.showFullScreen();
                        }
                    }
                }
            }

            // search field
            Rectangle {
                id: search
                x: 12; y: 50
                width: parent.width - 24
                height: 28
                radius: height / 2          // macOS 27: a capsule search field at the top of the sidebar
                color: pal.field

                Rectangle {   // focus ring
                    anchors.fill: parent
                    anchors.margins: -2
                    radius: search.radius + 2
                    color: "transparent"
                    border.width: 3
                    border.color: Qt.rgba(pal.accent.r, pal.accent.g, pal.accent.b, 0.5)
                    visible: searchInput.activeFocus
                }
                Item {   // magnifier
                    x: 9
                    anchors.verticalCenter: parent.verticalCenter
                    width: 14; height: 14
                    Rectangle {
                        width: 9; height: 9; radius: 4.5
                        color: "transparent"
                        border.width: 2
                        border.color: pal.text3
                    }
                    Rectangle {
                        x: 8; y: 9
                        width: 5; height: 1.6; radius: 0.8
                        color: pal.text3
                        rotation: 45
                        transformOrigin: Item.Left
                    }
                }
                TextInput {
                    id: searchInput
                    x: 30
                    width: parent.width - 54
                    anchors.verticalCenter: parent.verticalCenter
                    clip: true
                    selectByMouse: true
                    color: pal.text
                    selectionColor: pal.accent
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 13
                    onTextChanged: prefsWindow.query = text
                    // Return opens the first hit; Esc clears the search first (and only then closes the window)
                    Keys.onReturnPressed: prefsWindow.openFirstHit()
                    Keys.onEnterPressed: prefsWindow.openFirstHit()
                    Keys.onEscapePressed: ev => {
                        if (text !== "") { text = ""; ev.accepted = true; }
                        else ev.accepted = false;
                    }
                }
                Text {
                    x: 30
                    anchors.verticalCenter: parent.verticalCenter
                    visible: searchInput.text === ""
                    textFormat: Text.PlainText
                    text: I18n.tr("Search")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 13
                }
                Rectangle {   // clear button
                    visible: searchInput.text !== ""
                    anchors.right: parent.right
                    anchors.rightMargin: 7
                    anchors.verticalCenter: parent.verticalCenter
                    width: 14; height: 14; radius: 7
                    color: pal.text2
                    Text {
                        anchors.centerIn: parent
                        anchors.verticalCenterOffset: -0.5
                        textFormat: Text.PlainText
                        text: "\u00D7"
                        color: pal.sidebar
                        font.family: Fonts.forWeight(Font.Bold, pal.fam); font.pixelSize: 12
                        font.bold: true
                    }
                    MouseArea { anchors.fill: parent; onClicked: searchInput.text = "" }
                }
            }

            // account card (macOS: your name + picture at the top of the sidebar) → Users & Groups
            Rectangle {
                id: acct
                x: 10; y: 90; width: parent.width - 20; height: 52; radius: 14
                visible: prefsWindow.query === ""
                readonly property int idx: { for (var i = 0; i < prefsWindow.panes.length; i++) if (prefsWindow.panes[i].id === "users") return i; return 0; }
                color: prefsWindow.cur === idx ? (prefsWindow.active ? pal.accent : pal.selInactive) : (acctMa.containsMouse ? pal.hover : "transparent")
                Item {
                    id: acctPic
                    x: 6; anchors.verticalCenter: parent.verticalCenter; width: 38; height: 38
                    Item { id: acctMask; anchors.fill: parent; visible: false; layer.enabled: true; Rectangle { anchors.fill: parent; radius: width / 2; color: "black" } }
                    Rectangle { anchors.fill: parent; radius: width / 2; color: pal.ctrl }
                    Text {
                        visible: !prefsWindow.faceExists
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: prefsWindow.userInitials(root.userName)
                        color: pal.text
                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Loader {
                        anchors.fill: parent
                        active: prefsWindow.faceExists
                        sourceComponent: Image {
                            source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face"); sourceSize: Qt.size(96, 96)
                            fillMode: Image.PreserveAspectCrop; cache: false
                            layer.enabled: true; layer.effect: MultiEffect { maskEnabled: true; maskSource: acctMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                        }
                    }
                }
                Column {
                    x: 52; anchors.verticalCenter: parent.verticalCenter
                    Text { textFormat: Text.PlainText; text: root.userName; color: prefsWindow.cur === acct.idx && prefsWindow.active ? "white" : pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                    Text { textFormat: Text.PlainText; text: I18n.tr("Local Account"); color: prefsWindow.cur === acct.idx && prefsWindow.active ? Qt.rgba(1, 1, 1, 0.8) : pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11 }
                }
                MouseArea { id: acctMa; anchors.fill: parent; hoverEnabled: true; onClicked: prefsWindow.go(acct.idx) }
            }

            // pane list (scrolls; sections separated by a gap, like System Settings)
            // feather: the list dissolves at the top / bottom edge wherever more rows are hidden beyond it
            Item {
                id: navFeather
                visible: false; layer.enabled: navFlick.navOverflows
                width: navFlick.width; height: navFlick.height
                readonly property real size: 34
                readonly property real topFade: Math.max(0, Math.min(1, navFlick.contentY / 18))
                readonly property real bottomFade: Math.max(0, Math.min(1, (navFlick.contentHeight - navFlick.height - navFlick.contentY) / 18))
                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: Qt.rgba(0, 0, 0, 1 - navFeather.topFade) }
                        GradientStop { position: Math.min(0.49, navFeather.size / Math.max(1, navFeather.height)); color: "black" }
                        GradientStop { position: Math.max(0.51, 1 - navFeather.size / Math.max(1, navFeather.height)); color: "black" }
                        GradientStop { position: 1.0; color: Qt.rgba(0, 0, 0, 1 - navFeather.bottomFade) }
                    }
                }
            }
            Flickable {
                id: navFlick
                readonly property bool navOverflows: contentHeight > height + 1
                layer.enabled: navOverflows
                layer.effect: MultiEffect { maskEnabled: navFlick.navOverflows; maskSource: navFeather }
                x: 10; y: acct.visible ? 144 : 92
                width: parent.width - 20
                height: parent.height - y - 8
                contentHeight: navCol.height
                clip: true
                boundsBehavior: Flickable.StopAtBounds
            Column {
                id: navCol
                width: parent.width
                spacing: 2

                Repeater {
                    model: prefsWindow.navModel
                    delegate: Item {
                        id: navItem
                        required property var modelData
                        required property int index
                        readonly property bool isRow: modelData.k === "row"
                        // a hairline between sidebar groups (macOS 27: account card, connectivity, system, desktop, …)
                        // the first group sits under the account card, so it gets a hairline too
                        readonly property bool gap: modelData.sep === true || (index === 0 && acct.visible)
                        width: parent.width
                        height: (isRow ? 26 : 32) + (gap ? 13 : 0)
                        Rectangle {
                            visible: navItem.gap
                            x: 10; y: 6
                            width: parent.width - 20; height: 1
                            color: pal.sep
                        }
                    Rectangle {
                        id: navRow
                        readonly property var p: prefsWindow.panes[navItem.modelData.i]
                        readonly property bool sel: !navItem.isRow && prefsWindow.cur === navItem.modelData.i
                        y: navItem.gap ? 13 : 0
                        width: parent.width
                        height: navItem.isRow ? 26 : 32
                        radius: height / 2.6           // soft pill
                        color: sel ? (prefsWindow.active ? pal.accent : pal.selInactive)
                                   : (sideNavMa.containsMouse ? pal.hover : "transparent")
                        Behavior on color { ColorAnimation { duration: 120 } }

                        SettingsControls.SGlyph {
                            visible: !navItem.isRow
                            fam: pal.fam
                            x: 6
                            anchors.verticalCenter: parent.verticalCenter
                            kind: navRow.p.glyph || ""
                            wg: navRow.p.wg || ""
                            c1: navRow.p.c1
                            c2: navRow.p.c2
                        }
                        Text {
                            x: navItem.isRow ? 34 : 32
                            width: parent.width - x - 12
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: navItem.isRow ? I18n.tr(navItem.modelData.t) : I18n.tr(navRow.p.name)
                            elide: Text.ElideRight
                            color: (navRow.sel && prefsWindow.active) ? "white" : (navItem.isRow ? pal.text2 : pal.text)
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: navItem.isRow ? 12 : 13
                        }
                        MouseArea {
                            id: sideNavMa
                            anchors.fill: parent
                            hoverEnabled: true
                            onClicked: prefsWindow.openHit(navItem.modelData)
                        }
                    }
                    }
                }

                Text {
                    visible: prefsWindow.navModel.length === 0
                    width: parent.width
                    topPadding: 14
                    horizontalAlignment: Text.AlignHCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("No Results")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 12
                }
            }
            }
            // overlay scrollbar: always faintly there while rows hide below, so the list reads as scrollable at a glance
            Rectangle {
                visible: navFlick.navOverflows
                x: navFlick.x + navFlick.width + 3
                y: navFlick.y + 4 + navFlick.visibleArea.yPosition * (navFlick.height - 8)
                width: 3
                height: Math.max(24, navFlick.visibleArea.heightRatio * (navFlick.height - 8))
                radius: 1.5
                color: pal.text3
                opacity: navFlick.moving || navScrollHov.hovered ? 0.9 : (navFeather.bottomFade > 0 ? 0.45 : 0)
                Behavior on opacity { NumberAnimation { duration: 240 } }
            }
            HoverHandler { id: navScrollHov }
        }

        // Backdrop for the < > pill: the Settings window itself (page colour, the sidebar edge and the page scrolling under the
        // toolbar), grabbed as one picture. The pill refracts this, never the wallpaper.
        Item {
            id: pillBack
            parent: windowFrame
            z: -100
            readonly property real m: 64
            x: header.x + navPill.x - m; y: header.y + navPill.y - m
            width: navPill.width + 2 * m; height: navPill.height + 2 * m
            Rectangle { anchors.fill: parent; color: pal.contentSolid }
            Rectangle { x: 0; y: 0; width: Math.max(0, sidebar.edge - pillBack.x); height: parent.height; color: pal.sidebar }
            Rectangle { x: Math.max(0, sidebar.edge - pillBack.x); y: 0; width: 1; height: parent.height; color: pal.divider }
            ShaderEffectSource {
                x: flick.x - pillBack.x; y: flick.y - pillBack.y
                width: Math.max(1, parent.width - x); height: Math.max(1, parent.height - y)
                sourceItem: flick
                sourceRect: Qt.rect(0, 0, width, height)
                live: prefsWindow.visible && root.settingsGlass && !flick.moving && !flick.dragging
            }
        }
        ShaderEffectSource { id: pillSes; sourceItem: pillBack; hideSource: true; live: prefsWindow.visible && root.settingsGlass && !flick.moving && !flick.dragging; mipmap: true; visible: false }

        // ───────── toolbar ─────────
        Item {
            id: header
            z: 6
            x: sidebar.edge + 1
            width: parent.width - sidebar.edge - 2
            height: 52
            // scroll edge: the page fades out under the toolbar instead of running into the title
            Rectangle {
                width: parent.width; height: parent.height + 10
                opacity: flick.contentY > 2 ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 160 } }
                gradient: Gradient {
                    GradientStop { position: 0.0; color: pal.contentSolid }
                    GradientStop { position: 0.8; color: pal.contentSolid }
                    GradientStop { position: 1.0; color: Qt.rgba(pal.contentSolid.r, pal.contentSolid.g, pal.contentSolid.b, 0) }
                }
            }
            GlassSlab {                         // Liquid Glass pill behind the back / forward buttons
                id: navPill
                x: 8
                anchors.verticalCenter: parent.verticalCenter
                width: 76; height: 34
                cornerR: 17
                glass: root.settingsGlass
                shaderUrl: root.glassShaderUrl
                dark: pal.dark
                // refracts the Settings window itself (pillBack below), never the wallpaper
                src: pillSes
                srcSize: Qt.size(pillBack.width, pillBack.height)
                origin: Qt.point(pillBack.m, pillBack.m)
                baseColor: pal.dark ? "#3C3C40" : "#FBFBFD"
                blurPx: 6                              // more blur behind the < > pill (was 1.5)
                thickness: 14; strengthMul: 0.6        // same glass as the Control Center buttons
                liquid: root.glassLiquid
                rim: root.glassRim * 0.25
                grain: root.glassGrain
                tint: root.glassOpacity
                shadowAmt: 0; flatInner: 1
                onFailed: root.glassState = "failed"
                // Control Center border: thin, brighter shade of the wallpaper colour, fading at top-right / bottom-left
                CornerBorder {
                    z: 2; anchors.fill: parent
                    cornerR: 17; dark: pal.dark
                    tint: root.bar ? root.bar.menuBorderColor : "#8A9AB5"
                    amount: 1; lineW: 0.8
                }
            }

            // < | > : two drawn chevrons split by a hairline, inside the glass capsule
            Rectangle {
                x: navPill.x + navPill.width / 2
                anchors.verticalCenter: parent.verticalCenter
                width: 1; height: 18
                color: pal.sep
                z: 1
            }
            Row {
                x: navPill.x
                anchors.verticalCenter: parent.verticalCenter
                z: 1
                Repeater {
                    model: [ -1, 1 ]
                    delegate: Item {
                        id: navBtn
                        required property int modelData
                        readonly property bool ok: modelData < 0 ? prefsWindow.backStack.length > 0
                                                                 : prefsWindow.fwdStack.length > 0
                        width: navPill.width / 2; height: navPill.height
                        Canvas {
                            id: chev
                            anchors.centerIn: parent
                            width: 10; height: 16
                            readonly property color ink: navBtn.ok ? pal.text : pal.text3
                            onInkChanged: requestPaint()
                            opacity: navBtn.ok ? 1 : 0.6
                            scale: (navBtn.ok && navMa.pressed) ? 0.86 : 1
                            Behavior on scale { NumberAnimation { duration: 230; easing.type: Easing.OutBack; easing.overshoot: 3.2 } }
                            onPaint: {
                                var c = getContext("2d");
                                c.reset();
                                c.strokeStyle = ink;
                                c.lineWidth = 2;
                                c.lineCap = "round"; c.lineJoin = "round";
                                c.beginPath();
                                if (navBtn.modelData < 0) { c.moveTo(7.5, 2); c.lineTo(2.5, 8); c.lineTo(7.5, 14); }
                                else { c.moveTo(2.5, 2); c.lineTo(7.5, 8); c.lineTo(2.5, 14); }
                                c.stroke();
                            }
                        }
                        MouseArea {
                            id: navMa
                            anchors.fill: parent
                            hoverEnabled: true
                            enabled: navBtn.ok
                            onClicked: {
                                if (navBtn.modelData < 0) prefsWindow.back();
                                else prefsWindow.forward();
                            }
                        }
                    }
                }
            }
            Text {
                x: navPill.x + navPill.width + 14
                width: parent.width - x - 16
                elide: Text.ElideRight
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: I18n.tr(prefsWindow.panes[prefsWindow.cur].name)
                color: pal.text
                font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                font.pixelSize: 15
                font.weight: Font.DemiBold
            }
            // hairline under the toolbar once the page scrolls under it
            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width; height: 1
                color: pal.sep
                opacity: flick.contentY > 2 ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 160 } }
            }
        }

        // ───────── scrolling content ─────────
        Flickable {
            id: flick
            x: sidebar.edge + 1
            y: 1
            width: parent.width - sidebar.edge - 2
            height: parent.height - 2
            contentWidth: width
            contentHeight: paneLoader.height + 36 + 52
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick

            Loader {
                id: paneLoader
                // nothing of Settings stays built while the window is closed; asynchronous avoids freezing the open frame / pane switch
                active: prefsWindow.visible
                asynchronous: true
                x: 22
                y: 58
                width: flick.width - 44
                // each page file is compiled only when its pane is first shown; the case order is the order of the settings
                // search index (scripts/gen-settings-index.mjs)
                readonly property string pane: prefsWindow.panes[prefsWindow.cur].id
                function show() {
                    switch (pane) {
                    case "wifi": case "bluetooth": case "network": case "battery":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneConnectivity.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "general":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneGeneral.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "storage": case "sysupdate": case "datetime": case "loginitems": case "sharing": case "accessibility":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneSystem.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "appearance":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneAppearance.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "controlcenter":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneFocusNotif.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "dock":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneDock.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "displays":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneDisplays.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "menubar":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneMenuBar.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "wallpaper":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneWallpaper.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "notifications":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneFocusNotif.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "sound": case "transcribe":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneClockLock.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "focus":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneFocusNotif.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "privacy":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneSystem.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "widgets":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneWidgets.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "lockscreen":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneClockLock.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "users": case "keyboard": case "mouse": case "trackpad":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneInput.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    case "printers": case "apps": case "about":
                        paneLoader.setSource(Qt.resolvedUrl("SettingsPaneSystem.qml"), { ctx: prefsWindow, paneId: paneLoader.pane });
                        break;
                    }
                }
                onPaneChanged: show()
                Component.onCompleted: show()
                onLoaded: fadeIn.restart()
            }
        }
        // Tahoe-style scroll-under blur: what slides up under the toolbar is blurred, and the blur melts away below it
        // (FeatherBlur.qml). It re-draws the page; the page itself keeps scrolling and clicking as before.
        FeatherBlur {
            z: 1
            x: flick.x; y: flick.y; width: flick.width; height: flick.height
            target: flick
            topHold: 36                  // height of the fully blurred band
            topDepth: 22                 // short, soft fade-out
            radiusScale: 1.4
            blurMax: 32
            topAmount: Math.max(0, Math.min(1, flick.contentY / 18))
        }
        Rectangle {   // thin overlay scrollbar
            visible: flick.contentHeight > flick.height + 1
            x: windowFrame.width - 8
            y: 52 + flick.visibleArea.yPosition * (flick.height - 52)
            width: 4
            height: Math.max(28, flick.visibleArea.heightRatio * (flick.height - 52))
            radius: 2
            color: pal.text3
            opacity: flick.moving ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 300 } }
        }
    }
}
