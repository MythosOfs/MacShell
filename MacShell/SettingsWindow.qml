import QtQuick
import QtQuick.Effects
import QtQuick.Controls
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Pipewire
import Quickshell.Services.UPower
import Quickshell.Services.SystemTray
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "FocusModes.js" as FocusModes
import "DisplayLayout.js" as DisplayLayout
import "SystemSettingsPanes.js" as SysPanes
import "SettingsNav.js" as Nav
import "ShellAiModels.js" as AiModels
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

    // ═════════════════════════════════════════════════════════════════
    //  SETTINGS UI  —  macOS "System Settings" look
    //  (inline components; they receive the palette through `t`)
    // ═════════════════════════════════════════════════════════════════

    // Rounded, inset group box (the white/grey "card" in System Settings)
    component SCard: Rectangle {
        id: card
        required property var t
        default property alias content: col.data
        width: parent ? parent.width : 0
        height: col.implicitHeight
        radius: 12                      // macOS 27 grouped inset card
        color: t.card
        border.width: 1
        border.color: t.cardBorder
        Column { id: col; width: parent.width }
    }

    // One row inside a card: title (+ subtitle) on the left, control on the right
    component SRow: Item {
        id: r
        required property var t
        property string title: ""
        property string subtitle: ""
        property bool subtitleOneLine: false    // a path: one line, shortened in the middle instead of wrapping
        property url iconSource: ""
        readonly property bool hasIcon: String(r.iconSource || "").trim() !== ""
        default property alias control: slot.data
        width: parent ? parent.width : 0
        height: Math.max(40, textCol.height + 20, slot.height + 16)

        // a settings-search hit just jumped here: a soft accent wash that fades out
        Rectangle {
            anchors.fill: parent
            anchors.margins: 4              // inset so it stays inside the card's rounded corners
            radius: 8
            color: r.t.accent
            opacity: prefsWindow.flashTitle !== "" && r.title === prefsWindow.flashTitle ? 0.16 : 0
            Behavior on opacity { NumberAnimation { duration: 420; easing.type: Easing.OutCubic } }
        }
        // 1-px hairline between rows, inset from the text like System Settings
        Rectangle {
            visible: r.y > 0.5
            x: textCol.x
            width: parent.width - x - 14
            height: 1
            color: r.t.sep
        }
        Image {
            id: ic
            visible: r.hasIcon
            source: r.iconSource
            x: 14
            width: 28; height: 28
            anchors.verticalCenter: parent.verticalCenter
            sourceSize: Qt.size(64, 64)
            fillMode: Image.PreserveAspectFit
            asynchronous: true
            smooth: true
            mipmap: true
        }
        Column {
            id: textCol
            x: r.hasIcon ? 54 : 14
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, r.width - x - slot.width - 28)
            spacing: 2
            Text {
                width: parent.width
                text: r.title
                elide: Text.ElideRight
                color: r.t.text
                font.family: prefsWindow.dock.fontForWeight(Font.Normal, r.t.fam)
                font.pixelSize: 13
            }
            Text {
                visible: r.subtitle !== ""
                width: parent.width
                text: r.subtitle
                wrapMode: r.subtitleOneLine ? Text.NoWrap : Text.WordWrap
                elide: r.subtitleOneLine ? Text.ElideMiddle : Text.ElideNone
                color: r.t.text2
                font.family: prefsWindow.dock.fontForWeight(Font.Normal, r.t.fam)
                font.pixelSize: 12
            }
        }
        Item {
            id: slot
            anchors.right: parent.right
            anchors.rightMargin: 14
            anchors.verticalCenter: parent.verticalCenter
            width: childrenRect.width
            height: childrenRect.height
        }
    }

    // Section header / footnote text
    component SLabel: Text {
        required property var t
        property bool header: false
        width: parent ? parent.width : 0
        leftPadding: header ? 6 : 4
        topPadding: header ? 12 : 0
        bottomPadding: header ? 2 : 0
        wrapMode: Text.WordWrap
        color: header ? t.text : t.text2
        font.family: prefsWindow.dock.fontForWeight((header ? Font.DemiBold : Font.Normal), t.fam)
        font.pixelSize: header ? 13 : 12
        font.weight: header ? Font.DemiBold : Font.Normal
    }

    // macOS toggle switch: capsule knob, draggable, fluid slide, the knob turns into Liquid Glass while held (see GlassSwitch.qml)
    component SSwitch: GlassSwitch {
        required property var t
        accentColor: "#30D158"
        offColor: t.switchOff
        knobColor: t.dark ? "#DCDDDA" : "white"
        dark: t.dark
        baseColor: t.dark ? "#2B2B2D" : "#FFFFFF"
        glass: prefsWindow.dock.settingsGlass
        shaderUrl: prefsWindow.dock.glassShaderUrl
        glassLiquid: prefsWindow.dock.glassLiquid
        glassRim: prefsWindow.dock.glassRim
        glassGrain: prefsWindow.dock.glassGrain
        glassTint: prefsWindow.dock.glassOpacity
        borderTint: prefsWindow.dock.bar ? prefsWindow.dock.bar.menuBorderColor : "#8A9AB5"
        onGlassFailed: prefsWindow.dock.glassState = "failed"
    }

    // slider: identical to the Control Center sliders (thin bar, knob on hover, Liquid Glass knob while held; see GlassSlider.qml)
    component SSlider: GlassSlider {
        id: sld
        required property var t
        fg: t.text
        fillColor: t.accent
        knobColor: "white"
        knobSize: 1.2
        pressGrow: 0.8
        trackColor: t.track
        labelColor: t.text2
        fontFamily: t.fam
        dark: t.dark
        baseColor: t.dark ? "#2B2B2D" : "#FFFFFF"
        glass: prefsWindow.dock.settingsGlass
        shaderUrl: prefsWindow.dock.glassShaderUrl
        glassLiquid: prefsWindow.dock.glassLiquid
        glassRim: prefsWindow.dock.glassRim
        glassGrain: prefsWindow.dock.glassGrain
        glassTint: prefsWindow.dock.glassOpacity
        borderTint: prefsWindow.dock.bar ? prefsWindow.dock.bar.menuBorderColor : "#8A9AB5"
        opacity: enabled ? 1 : 0.55
        onGlassFailed: prefsWindow.dock.glassState = "failed"

        // "Reset to default": every settings slider can name its default (resetValue, in the slider's own from..to units).
        // The link shows under the track only while the value differs from it; clicking it sends the default through moved().
        property var resetValue: undefined
        readonly property bool canReset: resetValue !== undefined && Math.abs(value - Number(resetValue)) > Math.max(1e-6, Math.abs(to - from) * 0.004)
        height: (leftLabel !== "" || rightLabel !== "" || resetValue !== undefined) ? 40 : 22
        Text {
            id: resetLink
            visible: parent.resetValue !== undefined
            opacity: parent.canReset ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 150 } }
            x: (parent.width - width) / 2
            y: 25
            text: I18n.tr("Reset to default")
            color: parent.t.accent
            font.family: parent.t.fam
            font.pixelSize: 11
            MouseArea {
                anchors.fill: parent; anchors.margins: -5
                enabled: sld.canReset
                cursorShape: Qt.PointingHandCursor
                onClicked: sld.moved(Number(sld.resetValue))
            }
        }
    }

    // macOS segmented control: capsule track, dividers between the options, and a marker that turns into Liquid Glass while it
    // slides to the chosen option (see GlassSegmented.qml)
    component SSegmented: GlassSegmented {
        required property var t
        segWidth: 72
        dark: t.dark
        textColor: t.text
        fontFamily: t.fam
        fontSize: 12
        trackColor: t.ctrl
        pillColor: t.ctrlSel
        baseColor: t.dark ? "#2B2B2D" : "#FFFFFF"
        glass: prefsWindow.dock.settingsGlass
        shaderUrl: prefsWindow.dock.glassShaderUrl
        glassLiquid: prefsWindow.dock.glassLiquid
        glassRim: prefsWindow.dock.glassRim
        glassGrain: prefsWindow.dock.glassGrain
        glassTint: prefsWindow.dock.glassOpacity
        borderTint: prefsWindow.dock.bar ? prefsWindow.dock.bar.menuBorderColor : "#8A9AB5"
        onGlassFailed: prefsWindow.dock.glassState = "failed"
    }

    // macOS push button
    component SButton: Rectangle {
        id: b
        required property var t
        property string text: ""
        property bool destructive: false
        signal clicked()
        width: lbl.implicitWidth + 26
        height: 24
        radius: 10
        color: ma.pressed ? t.buttonPressed : t.button
        border.width: 1
        border.color: t.buttonBorder
        Text {
            id: lbl
            anchors.centerIn: parent
            text: b.text
            color: b.destructive ? b.t.danger : b.t.text
            font.family: prefsWindow.dock.fontForWeight(Font.Normal, b.t.fam)
            font.pixelSize: 13
        }
        MouseArea { id: ma; anchors.fill: parent; onClicked: b.clicked() }
    }

    // one-line text field that saves on Return / focus loss
    component SField: Rectangle {
        id: f
        required property var t
        property string value: ""
        property string placeholder: ""
        signal committed(string text)
        width: 240; height: 24; radius: 6
        color: t.ctrl
        border.width: 1
        border.color: t.cardBorder
        TextInput {
            id: fin
            anchors.fill: parent
            anchors.leftMargin: 8; anchors.rightMargin: 8
            verticalAlignment: TextInput.AlignVCenter
            clip: true
            selectByMouse: true
            color: f.t.text
            selectionColor: f.t.accent
            font.family: prefsWindow.dock.fontForWeight(Font.Normal, f.t.fam)
            font.pixelSize: 12
            text: f.value
            onEditingFinished: {
                if (prefsWindow.escapeCancel) { prefsWindow.escapeCancel = false; text = f.value; return; }
                if (text !== f.value) f.committed(text.trim());
            }
            // Escape cancels the edit: restore the saved value before the focus loss can commit it
            Keys.onEscapePressed: ev => { prefsWindow.escapeCancel = true; text = f.value; windowFrame.forceActiveFocus(); ev.accepted = true; }
        }
        Text {
            visible: fin.text === ""
            x: 8; width: parent.width - 16
            anchors.verticalCenter: parent.verticalCenter
            elide: Text.ElideMiddle
            text: f.placeholder
            color: f.t.text3
            font.family: prefsWindow.dock.fontForWeight(Font.Normal, f.t.fam)
            font.pixelSize: 12
        }
    }

    // Light / Dark appearance thumbnail
    component SThemeTile: Item {
        id: tile
        required property var t
        property bool dark: false
        property bool split: false            // Auto: left half light, right half dark
        property bool selected: false
        property string label: ""
        signal clicked()
        width: 84; height: 78
        readonly property bool leftDark: split ? false : dark
        // the little desktop picture (left half, or the whole tile)
        Item {
            width: 84; height: 56
            Rectangle { width: 84; height: 56; radius: 8; color: tile.leftDark ? "#141416" : "#D9DDE6" }
            Rectangle {   // mini window
                x: 14; y: 9
                width: 56; height: 32
                radius: 4
                color: tile.leftDark ? "#2C2C2E" : "#FFFFFF"
                Rectangle { x: 0; y: 0; width: 15; height: parent.height; radius: 4; color: tile.leftDark ? "#3A3A3C" : "#E9E9EE" }
                Rectangle { x: 20; y: 7;  width: 28; height: 3; radius: 1.5; color: tile.leftDark ? "#5A5A5E" : "#C8C8CE" }
                Rectangle { x: 20; y: 14; width: 20; height: 3; radius: 1.5; color: tile.leftDark ? "#48484A" : "#DADADF" }
                Rectangle { x: 20; y: 21; width: 24; height: 3; radius: 1.5; color: tile.leftDark ? "#48484A" : "#DADADF" }
            }
            Rectangle {   // mini dock
                x: 26; y: 46
                width: 32; height: 6
                radius: 3
                color: tile.leftDark ? Qt.rgba(1, 1, 1, 0.28) : Qt.rgba(1, 1, 1, 0.75)
            }
        }
        // Auto: the right half is the dark picture
        Item {
            visible: tile.split
            x: 42; width: 42; height: 56
            clip: true
            Item {
                x: -42; width: 84; height: 56
                Rectangle { width: 84; height: 56; radius: 8; color: true ? "#141416" : "#D9DDE6" }
                Rectangle {   // mini window
                    x: 14; y: 9
                    width: 56; height: 32
                    radius: 4
                    color: true ? "#2C2C2E" : "#FFFFFF"
                    Rectangle { x: 0; y: 0; width: 15; height: parent.height; radius: 4; color: true ? "#3A3A3C" : "#E9E9EE" }
                    Rectangle { x: 20; y: 7;  width: 28; height: 3; radius: 1.5; color: true ? "#5A5A5E" : "#C8C8CE" }
                    Rectangle { x: 20; y: 14; width: 20; height: 3; radius: 1.5; color: true ? "#48484A" : "#DADADF" }
                    Rectangle { x: 20; y: 21; width: 24; height: 3; radius: 1.5; color: true ? "#48484A" : "#DADADF" }
                }
                Rectangle {   // mini dock
                    x: 26; y: 46
                    width: 32; height: 6
                    radius: 3
                    color: true ? Qt.rgba(1, 1, 1, 0.28) : Qt.rgba(1, 1, 1, 0.75)
                }
            }
        }
        Rectangle {   // selection / outline ring
            width: 84; height: 56
            radius: 8
            color: "transparent"
            border.width: tile.selected ? 3 : 1
            border.color: tile.selected ? tile.t.accent : tile.t.sep
        }
        Text {
            y: 60
            anchors.horizontalCenter: parent.horizontalCenter
            text: I18n.tr(tile.label)
            color: tile.t.text
            font.family: prefsWindow.dock.fontForWeight(Font.Normal, tile.t.fam)
            font.pixelSize: 12
        }
        MouseArea { anchors.fill: parent; onClicked: tile.clicked() }
    }

    // Colored rounded-square sidebar icon with a tiny drawn glyph
    component SGlyph: Rectangle {
        id: gl
        property string kind: ""
        property string fam: "Open Runde"   // the selected UI font (set by the sidebar)
        property string wg: ""          // a menu-bar glyph (WGlyph.qml) instead of the hand-drawn kinds below
        property color c1: "#4FA8FF"
        property color c2: "#0A6CFF"
        width: 22; height: 22; radius: 5.5      // Apple squircle proportion (~25 %)
        gradient: Gradient {
            GradientStop { position: 0.0; color: gl.c1 }
            GradientStop { position: 1.0; color: gl.c2 }
        }
        border.width: 1
        border.color: Qt.rgba(0, 0, 0, 0.14)

        WGlyph { visible: gl.wg !== ""; anchors.centerIn: parent; width: 14; height: 14; kind: gl.wg; color: "white" }
        Item {
            anchors.centerIn: parent
            width: 16; height: 16
            scale: 0.875                // drawn on a 16-px grid, shown at 14 px inside the 22-px tile
            visible: gl.wg === ""

            // dock
            Item {
                visible: gl.kind === "dock"; anchors.fill: parent
                Rectangle { x: 1; y: 11; width: 14; height: 4; radius: 2; color: "white" }
                Rectangle { x: 2;    y: 4.5; width: 3.4; height: 3.4; radius: 1; color: "white" }
                Rectangle { x: 6.3;  y: 4.5; width: 3.4; height: 3.4; radius: 1; color: "white" }
                Rectangle { x: 10.6; y: 4.5; width: 3.4; height: 3.4; radius: 1; color: "white" }
            }
            // appearance (half-filled circle)
            Item {
                visible: gl.kind === "appearance"; anchors.fill: parent
                Rectangle {
                    x: 1.5; y: 1.5; width: 13; height: 13; radius: 6.5
                    color: "transparent"; border.width: 2; border.color: "white"
                }
                Item {
                    x: 8; y: 1.5; width: 6.5; height: 13; clip: true
                    Rectangle { x: -6.5; width: 13; height: 13; radius: 6.5; color: "white" }
                }
            }
            // behavior (two toggles)
            Item {
                visible: gl.kind === "behavior"; anchors.fill: parent
                Rectangle { x: 1; y: 2; width: 14; height: 5.5; radius: 2.75; color: "white" }
                Rectangle { x: 10.2; y: 3.2; width: 3.1; height: 3.1; radius: 1.55; color: gl.c2 }
                Rectangle {
                    x: 1; y: 9.5; width: 14; height: 5.5; radius: 2.75
                    color: "transparent"; border.width: 1; border.color: "white"
                }
                Rectangle { x: 2.7; y: 10.7; width: 3.1; height: 3.1; radius: 1.55; color: "white" }
            }
            // widgets (three tiles and an empty slot)
            Item {
                visible: gl.kind === "widgets"; anchors.fill: parent
                Rectangle { x: 1.5; y: 1.5; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 8.9; y: 1.5; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 1.5; y: 8.9; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 8.9; y: 8.9; width: 5.6; height: 5.6; radius: 1.6; color: "transparent"; border.width: 1.2; border.color: "white" }
            }
            // applications (2×2 grid)
            Item {
                visible: gl.kind === "apps"; anchors.fill: parent
                Rectangle { x: 1.5; y: 1.5; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 8.9; y: 1.5; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 1.5; y: 8.9; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
                Rectangle { x: 8.9; y: 8.9; width: 5.6; height: 5.6; radius: 1.6; color: "white" }
            }
            // menu bar
            Item {
                visible: gl.kind === "menubar"; anchors.fill: parent
                Rectangle { x: 1; y: 2; width: 14; height: 4.5; radius: 1.5; color: "white" }
                Rectangle { x: 2.5; y: 3.4; width: 4; height: 1.6; radius: 0.8; color: gl.c2 }
                Rectangle {
                    x: 1; y: 8.5; width: 14; height: 6.5; radius: 2
                    color: "transparent"; border.width: 1; border.color: "white"
                }
            }
            // wallpaper (picture with a sun and hills)
            Item {
                visible: gl.kind === "wallpaper"; anchors.fill: parent
                Rectangle {
                    x: 1; y: 2.5; width: 14; height: 11; radius: 2
                    color: "transparent"; border.width: 1.5; border.color: "white"
                }
                Rectangle { x: 9.5; y: 4.6; width: 2.8; height: 2.8; radius: 1.4; color: "white" }
                Canvas {
                    anchors.fill: parent
                    onPaint: {
                        var c = getContext("2d"); c.reset(); c.fillStyle = "white";
                        c.beginPath(); c.moveTo(2.5, 12.5); c.lineTo(6.2, 7.6); c.lineTo(9.2, 11); c.lineTo(10.8, 9.4); c.lineTo(13.5, 12.5); c.closePath(); c.fill();
                    }
                }
            }
            // about
            Item {
                visible: gl.kind === "about"; anchors.fill: parent
                Rectangle {
                    x: 1; y: 1; width: 14; height: 14; radius: 7
                    color: "transparent"; border.width: 2; border.color: "white"
                }
                Text {
                    anchors.centerIn: parent
                    text: "i"
                    color: "white"
                    font.family: Fonts.forWeight(Font.Bold, gl.fam); font.pixelSize: 10
                    font.bold: true
                }
            }
        }
    }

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
    onCurChanged: flick.contentY = 0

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

    onVisibleChanged: {
        if (visible) {
            root.registerSettingsRule(false);
            if (root.bar) { root.bar.updateDialogOpen = root.bar.updateState === "available"; updateCheckDelay.restart(); }
            if (!faceProbe.running) faceProbe.running = true;
            showNormal(); applyScaledSize(); userMoved = false; floatTries = 0; floatTimer.restart();
            if (root.glassState === "idle") root.startGlass();
            windowFrame.forceActiveFocus();
        } else {
            updateCheckDelay.stop();
            floatTimer.stop();
        }
    }
    property int floatTries: 0
    property bool userMoved: false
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
        var minW = Math.round(560 * root.uiS), minH = Math.round(380 * root.uiS);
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
        minimumWidth = Math.round(560 * root.uiS); minimumHeight = Math.round(380 * root.uiS);
        width = preferredWidth; height = preferredHeight;
    }
    Component.onCompleted: applyScaledSize()
    Connections {
        target: root
        function onUiSChanged() { prefsWindow.applyScaledSize(); if (prefsWindow.visible) { prefsWindow.userMoved = false; prefsWindow.floatTries = 0; floatTimer.restart(); } }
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
            // Apply float/props/size/center once after map (or fallback after 2 ticks), never fighting a user drag.
            var sel = 'window = "title:^(' + prefsWindow.title + ')$"';
            Hyprland.dispatch('hl.dsp.window.float({ action = "enable", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "' + Math.round(windowFrame.radius * root.uiS) + '", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.resize({ x = ' + prefsWindow.preferredWidth + ', y = ' + prefsWindow.preferredHeight + ', "exact", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.center({ ' + sel + ' })');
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
        readonly property color text2: dark ? Qt.rgba(1, 1, 1, 0.56) : Qt.rgba(0, 0, 0, 0.52)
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
        readonly property color danger: "#FF453A"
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
                    text: I18n.tr("New update ") + (root.bar ? root.bar.updateVersion : "")
                    color: pal.text
                    font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.weight: Font.DemiBold
                    font.pixelSize: 17
                }
                Text {
                    x: 20; y: 62; width: parent.width - 40
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    text: I18n.tr("A new version of MacShell is available.")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 13
                }
                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom; anchors.bottomMargin: 20
                    spacing: 10
                    SButton {
                        t: pal
                        text: I18n.tr("Update")
                        onClicked: { if (root.bar) root.bar.openUpdateLink(); }
                    }
                    SButton {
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
                        source: FileUrl.fromPath(root.wallpaperFor(prefsGlassGeo.mon))
                        // the sidebar only samples the left strip: decode into a box of twice the backdrop (both
                        // dimensions cap tall/portrait wallpapers), not the whole monitor
                        sourceSize: Qt.size(Math.max(1, Math.round(Math.min(prefsGlassGeo.mw, wp.width * 2))),
                                            Math.max(1, Math.round(Math.min(prefsGlassGeo.mh, wp.height * 2))))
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
                            source: FileUrl.fromPath(root.wallpaperFor(prefsGlassGeo.mon))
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
                    text: I18n.tr("Search")
                    color: pal.text3
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 13
                }
                Rectangle {   // clear button
                    visible: searchInput.text !== ""
                    anchors.right: parent.right
                    anchors.rightMargin: 7
                    anchors.verticalCenter: parent.verticalCenter
                    width: 14; height: 14; radius: 7
                    color: pal.text3
                    Text {
                        anchors.centerIn: parent
                        anchors.verticalCenterOffset: -0.5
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
                    Text { text: root.userName; color: prefsWindow.cur === acct.idx && prefsWindow.active ? "white" : pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                    Text { text: I18n.tr("Local Account"); color: prefsWindow.cur === acct.idx && prefsWindow.active ? Qt.rgba(1, 1, 1, 0.8) : pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11 }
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

                        SGlyph {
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
                            x: navItem.isRow ? 38 : 36
                            width: parent.width - x - 8
                            anchors.verticalCenter: parent.verticalCenter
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
                sourceComponent: ({
                    wifi: paneWifi, bluetooth: paneBt, network: paneNetwork, battery: paneBattery,
                    general: paneGeneral, storage: paneStorage, sysupdate: paneSysUpdate, datetime: paneDateTime,
                    loginitems: paneLoginItems, sharing: paneSharing, accessibility: paneAccessibility,
                    appearance: paneAppearance, controlcenter: paneCC, dock: paneDesktopDock,
                    displays: paneDisplays, menubar: paneMenuBar, wallpaper: paneWallpaper,
                    notifications: paneNotif, sound: paneSound, transcribe: paneTranscribe, focus: paneFocus, privacy: panePrivacy,
                    widgets: paneWidgets, lockscreen: paneLock, users: paneUsers, keyboard: paneKeyboard,
                    mouse: paneMouse, trackpad: paneTrackpad, printers: panePrinters,
                    apps: paneApps, about: paneAbout
                })[prefsWindow.panes[prefsWindow.cur].id]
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

    // ═════════════ PANES ═════════════

    // ── General ──
    Component {
        id: paneGeneral
        Column {
            spacing: 10

            // System Settings header: the pane icon, its name and what it covers
            SCard {
                t: pal
                Item {
                    id: genHead
                    readonly property var p: { var ps = prefsWindow.panes; for (var i = 0; i < ps.length; i++) if (ps[i].id === "general") return ps[i]; return ({}); }
                    width: parent.width
                    height: genHeadCol.height + 36
                    Column {
                        id: genHeadCol
                        y: 18
                        width: parent.width
                        spacing: 6
                        Item {
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: 52; height: 52
                            SGlyph {
                                anchors.centerIn: parent
                                scale: 52 / 22
                                fam: pal.fam
                                kind: genHead.p.glyph || ""
                                wg: genHead.p.wg || ""
                                c1: genHead.p.c1
                                c2: genHead.p.c2
                            }
                        }
                        Text {
                            width: parent.width
                            horizontalAlignment: Text.AlignHCenter
                            text: I18n.tr("General")
                            color: pal.text
                            font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                            font.pixelSize: 17
                            font.weight: Font.DemiBold
                        }
                        Text {
                            width: Math.min(parent.width - 40, 420)
                            anchors.horizontalCenter: parent.horizontalCenter
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.WordWrap
                            text: I18n.tr("Manage the language, which parts of the shell are shown, and software updates.")
                            color: pal.text2
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Language")
                    subtitle: I18n.tr("Automatic follows the system language")
                    SSegmented {
                        t: pal
                        readonly property var codes: ["auto", "en", "ru", "es"]
                        model: ["Automatic", "English", "Русский", "Español"]
                        segWidth: 0
                        labelPad: 10
                        current: codes.indexOf(root.bar ? root.bar.language : "auto")
                        onPicked: i => { if (root.bar) root.bar.language = codes[i]; }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Shell") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Dock")
                    subtitle: I18n.tr("Show the Dock at the bottom of the screen")
                    SSwitch { t: pal; checked: root.dockEnabled; onToggled: v => root.dockEnabled = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Menu Bar")
                    subtitle: I18n.tr("Show the panel at the top of the screen. Spotlight, Control Center and the calendar belong to it.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.barEnabled : true
                        onToggled: v => { if (root.bar) root.bar.barEnabled = v; }
                    }
                }
            }
            SLabel {
                t: pal
                text: I18n.tr("If you turn both off, reopen this window with:  qs -c MacShell ipc call settings open")
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Software Update")
                    subtitle: !root.bar ? ""
                              : root.bar.updateChecking ? I18n.tr("Checking for updates…")
                              : root.bar.updateState === "available" ? I18n.tr("New update ") + root.bar.updateVersion
                              : root.bar.updateState === "uptodate" ? I18n.tr("MacShell is up to date")
                              : root.bar.updateState === "error" ? I18n.tr("Couldn't check for updates")
                              : ""
                    Row {
                        spacing: 8
                        SButton {
                            t: pal
                            visible: root.bar && root.bar.updateState === "available"
                            text: I18n.tr("Update")
                            onClicked: { if (root.bar) root.bar.openUpdateLink(); }
                        }
                        SButton {
                            t: pal
                            opacity: root.bar && root.bar.updateChecking ? 0.5 : 1
                            text: I18n.tr("Check for updates")
                            onClicked: { if (root.bar && !root.bar.updateChecking) root.bar.checkForUpdates(false, true); }
                        }
                    }
                }
            }

        }
    }

    // ── Menu Bar ──
    Component {
        id: paneMenuBar
        Column {
            spacing: 10

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Menu Bar style")
                    subtitle: (root.bar && root.bar.barStyle === "liquid" && root.bar.glassState === "failed")
                              ? I18n.tr("Liquid Glass couldn't start (install qt6-shadertools)")
                              : I18n.tr("Style of the menus and popovers")
                    SSegmented {
                        t: pal
                        model: ["Normal Blur", "Apple Liquid Glass"]
                        segWidth: 128
                        current: (root.bar && root.bar.barStyle === "liquid") ? 1 : 0
                        onPicked: i => { if (root.bar) root.bar.barStyle = (i === 1 ? "liquid" : "blur"); }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Liquid Glass bar")
                    subtitle: I18n.tr("The menu bar strip itself is Liquid Glass, refracting the wallpaper and windows under it (needs Apple Liquid Glass style)")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.barGlass : true
                        onToggled: v => { if (root.bar) root.bar.barGlass = v; }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Menu Bar size")
                    subtitle: I18n.tr("Scales the bar, its widgets, the menus and the Control Center; the left and right groups stay tucked into the screen corners")
                    SSlider {
                        t: pal; from: 18; to: 48; stepSize: 1
                        value: root.bar ? root.bar.barHeight : 28
                        leftLabel: I18n.tr("Compact"); rightLabel: I18n.tr("Large")
                        resetValue: 28
                        onMoved: v => { if (root.bar) root.bar.barHeight = Math.round(v); }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Automatic scaling")
                    subtitle: I18n.tr("Shrinks the menu bar, its menus, Spotlight, Control Center and the Settings / About windows on screens smaller than 1920\u00d71080")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.uiScaleAuto : true
                        onToggled: v => { if (root.bar) root.bar.uiScaleAuto = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("UI scale")
                    subtitle: I18n.tr("Your own multiplier, applied on top of automatic scaling (") + Math.round((root.bar ? root.bar.uiScale : 1) * 100) + "%)"
                    // The scale is applied only when the knob is released: applying it while dragging resizes this very window
                    // under the pointer. While held, the knob follows the pointer through `pend` only.
                    SSlider {
                        id: scaleSlider
                        property real pend: 1
                        t: pal; from: 0.5; to: 2.0; stepSize: 0.05
                        resetValue: 1.0
                        value: pressed ? pend : (root.bar ? root.bar.uiScaleManual : 1)
                        leftLabel: I18n.tr("Smaller"); rightLabel: I18n.tr("Larger")
                        onMoved: v => {
                            var r = Math.round(v * 100) / 100;
                            if (pressed) pend = r;
                            else if (root.bar) root.bar.uiScaleManual = r;     // e.g. "Reset to default"
                        }
                        onReleased: { if (root.bar) root.bar.uiScaleManual = Math.round(pend * 100) / 100; }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("TV Mode")
                    subtitle: I18n.tr("Switches the menu bar, menus, Spotlight, Control Center and Dock to living-room size, and restores the desktop values when turned off")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.tvMode : false
                        onToggled: v => { if (root.bar) root.bar.setTvMode(v); }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("TV scale")
                    subtitle: I18n.tr("Scale applied while TV mode is on (") + Math.round((root.bar ? root.bar.tvModeScale : 2.0) * 100) + "%)"
                    SSlider {
                        id: tvScaleSlider
                        property real pend: 2.0
                        t: pal; from: 1.25; to: 2.0; stepSize: 0.05
                        resetValue: 2.0
                        value: pressed ? pend : (root.bar ? root.bar.tvModeScale : 2.0)
                        leftLabel: I18n.tr("Smaller"); rightLabel: I18n.tr("Larger")
                        onMoved: v => {
                            var r = Math.round(v * 100) / 100;
                            if (pressed) pend = r;
                            else if (root.bar) root.bar.tvModeScale = r;
                        }
                        onReleased: { if (root.bar) root.bar.tvModeScale = Math.round(pend * 100) / 100; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("TV Dock icon size")
                    subtitle: I18n.tr("Dock icon size while TV mode is on (") + (root.bar ? root.bar.tvModeDockIconSize : 80) + " px)"
                    SSlider {
                        t: pal; from: 40; to: 128; stepSize: 2
                        resetValue: 80
                        value: root.bar ? root.bar.tvModeDockIconSize : 80
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        onMoved: v => { if (root.bar) root.bar.tvModeDockIconSize = Math.round(v / 2) * 2; }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Menu Bar logo")
                    subtitle: I18n.tr("Choose the Arch mark, Apple logo, or a custom image")
                    SSegmented {
                        t: pal
                        model: ["Arch", "Apple", "Custom"]
                        segWidth: 68
                        current: !root.bar || root.bar.barLogoMode === "arch" ? 0 : (root.bar.barLogoMode === "apple" ? 1 : 2)
                        onPicked: i => {
                            if (root.bar) root.bar.barLogoMode = ["arch", "apple", "custom"][i];
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: root.bar && root.bar.barLogoMode === "custom"
                    title: I18n.tr("Custom image path")
                    subtitle: I18n.tr("Enter a local image path (PNG, SVG, or other supported format)")
                    Row {
                        spacing: 8
                        Rectangle {
                            width: 210; height: 26; radius: 6
                            color: pal.ctrl
                            border.width: 1
                            border.color: pal.cardBorder
                            TextInput {
                                id: barLogoPathInput
                                anchors.fill: parent
                                anchors.leftMargin: 8; anchors.rightMargin: 8
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                color: pal.text
                                selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                                text: root.bar ? root.bar.barCustomLogoPath : ""
                                onEditingFinished: { if (root.bar && root.bar.barCustomLogoPath !== text) root.bar.barCustomLogoPath = text; }
                                Connections {
                                    target: root.bar
                                    function onBarCustomLogoPathChanged() {
                                        if (root.bar && barLogoPathInput.text !== root.bar.barCustomLogoPath)
                                            barLogoPathInput.text = root.bar.barCustomLogoPath;
                                    }
                                }
                            }
                            Text {
                                visible: barLogoPathInput.text === ""
                                x: 8
                                anchors.verticalCenter: parent.verticalCenter
                                text: "~/Pictures/logo.png"
                                color: pal.text3
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                            }
                        }
                        SButton {
                            t: pal; text: I18n.tr("Clear")
                            onClicked: { if (root.bar) root.bar.barCustomLogoPath = ""; }
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Bar background")
                    subtitle: I18n.tr("A separate layer (macbarbg) so Hyprland can blur it. Needs: hl.layer_rule({ name = \"macbarbg\", match = { namespace = \"macbarbg\" }, blur = true, ignore_alpha = 0.05 })")
                    SSlider {
                        t: pal
                        from: 0; to: 0.6; stepSize: 0.01
                        value: root.bar ? root.bar.barBgOpacity : 0.10
                        leftLabel: I18n.tr("Hidden"); rightLabel: I18n.tr("Tinted")
                        resetValue: 0.10
                        onMoved: v => { if (root.bar) root.bar.barBgOpacity = v; }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("24-hour clock")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.use24h : false
                        onToggled: v => { if (root.bar) root.bar.use24h = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show date")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.showDate : false
                        onToggled: v => { if (root.bar) root.bar.showDate = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show seconds")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.showSeconds : false
                        onToggled: v => { if (root.bar) root.bar.showSeconds = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Clock style")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Digital"), I18n.tr("Analog")]
                        segWidth: 82
                        current: root.bar && root.bar.clockStyle === "analog" ? 1 : 0
                        onPicked: i => { if (root.bar) root.bar.clockStyle = ["digital", "analog"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Flash the time separators")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.clockFlashSep : false
                        onToggled: v => { if (root.bar) root.bar.clockFlashSep = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Announce the time")
                    subtitle: I18n.tr("Speaks the time on the hour, half hour or quarter hour with spd-say (speech-dispatcher), if installed")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Off"), I18n.tr("Hourly"), I18n.tr("Half Hour"), I18n.tr("Quarter")]
                        segWidth: 70
                        current: !root.bar ? 0 : Math.max(0, ["off", "hour", "half", "quarter"].indexOf(root.bar.clockAnnounce))
                        onPicked: i => { if (root.bar) root.bar.clockAnnounce = ["off", "hour", "half", "quarter"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Week starts on Monday")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.weekStartsMonday : false
                        onToggled: v => { if (root.bar) root.bar.weekStartsMonday = v; }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Show battery in menu bar")
                    subtitle: I18n.tr("Battery level and the energy mode badge")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.showBattery : true
                        onToggled: v => { if (root.bar) root.bar.showBattery = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Battery percentage")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.showBatteryPercent : false
                        onToggled: v => { if (root.bar) root.bar.showBatteryPercent = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show Energy Mode")
                    subtitle: I18n.tr("A badge for the power-profiles-daemon mode. When Active: only in Low Power or High Performance")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Always"), I18n.tr("When Active"), I18n.tr("Never")]
                        segWidth: 92
                        current: !root.bar ? 1 : Math.max(0, ["always", "active", "never"].indexOf(root.bar.energyModeShow))
                        onPicked: i => { if (root.bar) root.bar.energyModeShow = ["always", "active", "never"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Real-time glass")
                    subtitle: I18n.tr("Keep window captures live so popovers, Spotlight and the Dock open on current pixels. Turn off to save GPU.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.glassRealtime : true
                        onToggled: v => { if (root.bar) root.bar.glassRealtime = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Animated wallpaper in glass")
                    subtitle: I18n.tr("Play the animated wallpaper inside the Liquid Glass in real time. Off by default: the glass refracts a still frame and uses no video memory.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.liveWallGlass : false
                        onToggled: v => { if (root.bar) root.bar.liveWallGlass = v; }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Menu Bar Behavior") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Automatically hide and show the menu bar")
                    subtitle: I18n.tr("Slide the menu bar out of view and reveal it when the pointer hits the top screen edge")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Never"), I18n.tr("Full Screen"), I18n.tr("Always")]
                        segWidth: 82
                        current: !root.bar ? 0 : (root.bar.barAutoHide === "fullscreen" ? 1 : (root.bar.barAutoHide === "always" ? 2 : 0))
                        onPicked: i => { if (root.bar) root.bar.barAutoHide = ["never", "fullscreen", "always"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Global application menus (DBusMenu)")
                    subtitle: root.bar && root.bar.dbusMenuRegistrar
                              ? I18n.tr("Active: reading real app menu trees via com.canonical.AppMenu.Registrar")
                              : I18n.tr("Show real application menu trees when exported by the focused app, falling back to built-in menus")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.globalMenuEnabled : true
                        onToggled: v => { if (root.bar) root.bar.globalMenuEnabled = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Live Activities")
                    subtitle: I18n.tr("Show compact status pills in the menu bar for active timers, recordings, and voice calls")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.liveActivities : true
                        onToggled: v => { if (root.bar) root.bar.liveActivities = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Menu bar item order")
                    subtitle: I18n.tr("Hold Alt and drag status icons on the bar to reorder them, or drag down off the bar to hide")
                    SButton {
                        t: pal; text: I18n.tr("Reset Order")
                        onClicked: { if (root.bar) root.bar.barRightOrder = []; }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Menu Bar Controls") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Control Center items in the menu bar")
                    subtitle: I18n.tr("Show When Active keeps an item hidden until it is in use. In Control Center edit mode, drag a tile into the menu bar to pin it, or Alt-drag it off the bar to remove it")
                }
                Repeater {
                    model: root.bar ? root.bar.barControlRows : []
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.label
                        SSegmented {
                            t: pal
                            model: [I18n.tr("Always"), I18n.tr("When Active"), I18n.tr("Never")]
                            segWidth: 92
                            current: !root.bar ? 2 : Math.max(0, ["always", "active", "never"].indexOf(root.bar.barMode(modelData.id)))
                            onPicked: i => { if (root.bar) root.bar.setBarMode(modelData.id, ["always", "active", "never"][i]); }
                        }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Allow in the Menu Bar") }
            SCard {
                id: trayAllowCard
                t: pal
                // running status-notifier apps plus the ones already kept out, so a blocked app that quit can be re-allowed
                readonly property var apps: {
                    var out = [], seen = {}, v = omValues(SystemTray.items);
                    for (var i = 0; i < v.length; i++) {
                        var id = String(v[i].id || "");
                        if (id === "" || seen[id]) continue;
                        seen[id] = true;
                        out.push({ id: id, label: String(v[i].title || v[i].tooltipTitle || id) });
                    }
                    var b = root.bar ? root.bar.trayBlocked : [];
                    for (var j = 0; j < b.length; j++) if (!seen[b[j]]) { seen[b[j]] = true; out.push({ id: b[j], label: b[j] }); }
                    return out;
                }
                SRow {
                    t: pal
                    title: I18n.tr("Apps in the system tray")
                    subtitle: trayAllowCard.apps.length === 0 ? I18n.tr("No apps have added an item to the menu bar yet")
                                                              : I18n.tr("Turn an app off to keep its icon out of the menu bar")
                }
                Repeater {
                    model: trayAllowCard.apps
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.label
                        SSwitch {
                            t: pal
                            checked: root.bar ? root.bar.trayBlocked.indexOf(modelData.id) < 0 : true
                            onToggled: v => { if (root.bar) root.bar.setTrayAllowed(modelData.id, v); }
                        }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Top Bar Widgets") }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Apple menu")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("appleMenu") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("appleMenu", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Audio & Comms Hub")
                    subtitle: I18n.tr("Wireless earbuds, noise control, equalizer, 360\u00b0 audio, and Discord voice controls")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showAudioHub : true; onToggled: v => { if (root.bar) root.bar.showAudioHub = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Application menus")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("appMenus") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("appMenus", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Workspace switcher")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("workspaces") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("workspaces", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Weather")
                    subtitle: I18n.tr("Current conditions and temperature; click for the hourly forecast. Uses the desktop Weather widget's data and location")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("weather") : false; onToggled: v => { if (root.bar) root.bar.setBarWidget("weather", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("System Monitor")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("cpuRam") : false; onToggled: v => { if (root.bar) root.bar.setBarWidget("cpuRam", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("System tray")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showTray : true; onToggled: v => { if (root.bar) root.bar.showTray = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Collapse the system tray behind an arrow")
                    SSwitch { t: pal; checked: root.bar ? root.bar.trayCollapse : false; onToggled: v => { if (root.bar) root.bar.trayCollapse = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Volume")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("volume") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("volume", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Bluetooth")
                    subtitle: I18n.tr("Show the Bluetooth status icon, even while Bluetooth is off")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("bluetooth") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("bluetooth", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Keyboard layout")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("keyboard") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("keyboard", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Notifications")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("notifications") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("notifications", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Wi-Fi and network")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("wifi") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("wifi", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Spotlight search")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showSearch : true; onToggled: v => { if (root.bar) root.bar.showSearch = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Privacy indicators")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("privacy") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("privacy", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Control Center")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("controlCenter") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("controlCenter", v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Clock and calendar")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("clock") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("clock", v); } }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Keep clipboard history")
                    subtitle: I18n.tr("Spotlight \u2192 Clipboard (needs wl-clipboard and cliphist). Turn off to stop recording what you copy")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.clipHistory : false
                        onToggled: v => { if (root.bar) root.bar.clipHistory = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Paste after choosing")
                    subtitle: I18n.tr("Insert the chosen clipboard entry or emoji into the focused app (Shift+Return only copies)")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.clipAutoPaste : false
                        onToggled: v => { if (root.bar) root.bar.clipAutoPaste = v; }
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Spotlight") }
            SCard {
                t: pal
                readonly property var sc: root.bar ? root.bar.spotContent : null
                property bool aiCustom: false      // "Custom path…" picked in the Model pop-up (shows the path field)
                id: spotCard
                Component.onCompleted: if (spotCard.sc) spotCard.sc.loadConfig()
                SRow {
                    t: pal
                    title: I18n.tr("Note folders")
                    subtitle: I18n.tr("Spotlight searches the text of Markdown and text notes here (separate with commas)")
                    SField {
                        t: pal
                        value: spotCard.sc ? spotCard.sc.contentDirs.join(", ") : ""
                        placeholder: "~/Documents, ~/Notes"
                        onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("contentDirs", v); }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Shell AI")
                    subtitle: I18n.tr("Type ? or Ask in Spotlight. A small local model starts only for a question and unloads after 3 minutes")
                    SSwitch {
                        t: pal
                        checked: spotCard.sc ? spotCard.sc.aiEnabled : false
                        onToggled: v => { if (spotCard.sc) spotCard.sc.setConfig("aiEnabled", v); }
                    }
                }
                SRow {
                    id: modelRow
                    t: pal
                    visible: spotCard.sc ? spotCard.sc.aiEnabled : false
                    readonly property var models: (spotCard.sc ? spotCard.sc.models : []).filter(function (m) {
                        var s = (String((m && m.path) || "") + " " + String((m && m.name) || "")).toLowerCase();
                        // Chat models only: the same GGUF inventory also holds router, embedding, vision and STT files.
                        return !/(^|\/)(shell-ai-tiny|shell-ai-router|router|tiny)(\/|$)|tiny|router|orpo|\/embed\/|embed|e5-small|bge-|jina|embeddinggemma|qwen3-embedding|\/stt\/|cohere|whisper|parakeet|transcribe|\bstt\b|\/vision\/|vision|mmproj|qwen3vl|smolvlm|minicpm-v|-vl-|vl-instruct/.test(s);
                    })
                    readonly property string path: spotCard.sc ? spotCard.sc.aiModel : ""
                    readonly property int pick: AiModels.choice(models, path, spotCard.aiCustom)
                    title: I18n.tr("Model")
                    subtitleOneLine: true
                    subtitle: pick === 0 ? (models.length === 0 ? I18n.tr("No local GGUF models found")
                                                                : models.length === 1 ? I18n.tr("Auto — 1 model found")
                                                                : I18n.tr("Auto — %1 models found").arg(models.length))
                            : path !== "" ? AiModels.tilde(path) : I18n.tr("Enter the path to a GGUF file below")
                    SPopUp {
                        t: pal; width: 300; menuWidth: 400
                        model: [I18n.tr("Auto")].concat(AiModels.labels(modelRow.models), [I18n.tr("Custom path…")])
                        current: modelRow.pick
                        onPicked: i => {
                            spotCard.aiCustom = i === modelRow.models.length + 1;
                            if (!spotCard.aiCustom) spotCard.sc.setConfig("aiModel", i === 0 ? "" : modelRow.models[i - 1].path);
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: modelRow.visible && modelRow.pick === modelRow.models.length + 1
                    title: I18n.tr("Model file")
                    subtitle: I18n.tr("A GGUF file, 1.5–4B parameters")
                    SField {
                        t: pal; width: 300
                        value: AiModels.tilde(modelRow.path)
                        placeholder: "~/models/…/model.gguf"
                        onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiModel", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: spotCard.sc ? spotCard.sc.aiEnabled : false
                    title: I18n.tr("Local endpoint")
                    subtitle: I18n.tr("Optional: an OpenAI-compatible server on this computer instead of the model file")
                    SField {
                        t: pal
                        value: spotCard.sc ? spotCard.sc.aiEndpoint : ""
                        placeholder: "http://127.0.0.1:8080"
                        onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiEndpoint", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: spotCard.sc ? spotCard.sc.aiEnabled : false
                    title: I18n.tr("Screen context")
                    subtitle: I18n.tr("Type @screen to ask the vision model about the active window (Qwen3VL-2B, CPU-only)")
                    SSwitch {
                        t: pal
                        checked: spotCard.sc ? spotCard.sc.aiVisionEnabled : true
                        onToggled: v => { if (spotCard.sc) spotCard.sc.setConfig("aiVisionEnabled", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: spotCard.sc ? (spotCard.sc.aiEnabled && spotCard.sc.aiVisionEnabled) : false
                    title: I18n.tr("Vision endpoint")
                    subtitle: I18n.tr("Optional loopback endpoint with Qwen3VL instead of the local model files")
                    SField {
                        t: pal
                        value: spotCard.sc ? spotCard.sc.aiVisionEndpoint : ""
                        placeholder: "http://127.0.0.1:8081"
                        onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiVisionEndpoint", v); }
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Screenshots") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Save on Desktop")
                    subtitle: I18n.tr("New screenshots land on the Desktop as icons. Turn off to save them in the folder below")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotDesktop : true
                        onToggled: v => { if (root.bar) root.bar.screenshotDesktop = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Save to a folder")
                    subtitle: I18n.tr("Press Print to select an area. Turn off to only copy it to the clipboard")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotSave : true
                        onToggled: v => { if (root.bar) root.bar.screenshotSave = v; }
                    }
                }
                SRow {
                    t: pal
                    visible: !(root.bar ? root.bar.screenshotDesktop : true)
                    title: I18n.tr("Save location")
                    subtitle: I18n.tr("Leave empty to use ~/Pictures/Screenshots")
                    Row {
                        spacing: 8
                        Rectangle {
                            width: 200; height: 24; radius: 6
                            color: pal.ctrl
                            border.width: 1
                            border.color: pal.cardBorder
                            TextInput {
                                id: shotDirInput
                                anchors.fill: parent
                                anchors.leftMargin: 8; anchors.rightMargin: 8
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                color: pal.text
                                selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                                text: root.bar ? root.bar.screenshotDir : ""
                                onEditingFinished: { if (root.bar && root.bar.screenshotDir !== text) root.bar.screenshotDir = text; }
                                Connections {
                                    target: root.bar
                                    function onScreenshotDirChanged() {
                                        if (root.bar && shotDirInput.text !== root.bar.screenshotDir)
                                            shotDirInput.text = root.bar.screenshotDir;
                                    }
                                }
                            }
                            Text {
                                visible: shotDirInput.text === ""
                                x: 8
                                anchors.verticalCenter: parent.verticalCenter
                                text: "~/Pictures/Screenshots"
                                color: pal.text3
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                            }
                        }
                        SButton { t: pal; text: I18n.tr("Choose\u2026"); onClicked: shotPick.running = true }
                    }
                }
                SRow {
                    t: pal
                    visible: !(root.bar ? root.bar.screenshotDesktop : true)
                    title: I18n.tr("Quick folders")
                    SSegmented {
                        t: pal
                        property var dirs: ["~/Pictures/Screenshots", "~/Pictures", "~/Desktop", "~/Downloads"]
                        model: ["Screenshots", "Pictures", "Desktop", "Downloads"]
                        segWidth: 84
                        current: {
                            var d = root.bar ? root.bar.screenshotDir.replace(/\/+$/, "") : "";
                            return dirs.indexOf(d === "" ? dirs[0] : d);
                        }
                        onPicked: i => { if (root.bar) root.bar.screenshotDir = dirs[i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Copy to clipboard")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotClipboard : true
                        onToggled: v => { if (root.bar) root.bar.screenshotClipboard = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Search screenshots in Spotlight")
                    subtitle: I18n.tr("Type shot followed by a search. Saved screenshots are indexed locally.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotSearchEnabled : false
                        onToggled: v => { if (root.bar) root.bar.screenshotSearchEnabled = v; }
                    }
                }
                SRow {
                    t: pal
                    visible: root.bar ? root.bar.screenshotSearchEnabled : false
                    title: I18n.tr("Auto-rename new screenshots")
                    subtitle: I18n.tr("Add a short title to new captures when a local vision model is available. Existing filenames stay unchanged.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotAutoRename : true
                        onToggled: v => { if (root.bar) root.bar.screenshotAutoRename = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show a notification")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.screenshotNotify : true
                        onToggled: v => { if (root.bar) root.bar.screenshotNotify = v; }
                    }
                }
            }
            SLabel {
                t: pal
                text: I18n.tr("Bind the Print key:  bind = , Print, exec, qs -c MacShell ipc call screenshot region.  Choose\u2026 needs zenity, kdialog or yad; otherwise type the path. Screenshots need grim.")
            }
            Process {
                id: shotPick
                command: ["sh", "-c",
                    "if command -v zenity >/dev/null 2>&1; then zenity --file-selection --directory --title='Screenshot folder' 2>/dev/null; "
                    + "elif command -v kdialog >/dev/null 2>&1; then kdialog --getexistingdirectory \"$HOME\" 2>/dev/null; "
                    + "elif command -v yad >/dev/null 2>&1; then yad --file --directory --title='Screenshot folder' 2>/dev/null; fi"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var d = text.trim();
                        if (d !== "" && root.bar) root.bar.screenshotDir = d;
                    }
                }
            }
            SLabel {
                t: pal
                text: I18n.tr("Accent color, appearance and font are in Appearance. Commands (terminal, launcher, files, clipboard) can be edited in ~/.config/macbar/settings.json.")
            }
        }
    }

    // ── Dock ──
    Component {
        id: paneDock
        Column {
            spacing: 10

            // live preview
            Rectangle {
                id: pv
                width: parent.width
                height: 150
                radius: 10
                clip: true
                border.width: 1
                border.color: pal.cardBorder
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "#4158D0" }
                    GradientStop { position: 0.55; color: "#9B59D0" }
                    GradientStop { position: 1.0; color: "#F3805A" }
                }
                readonly property real base: root.iconSize * 0.5
                readonly property var apps: root.items.filter(function (i) {
                    return i.kind === "app" && !i.special;
                }).slice(0, 6)
                // magnification is previewed under the pointer, like the real Dock: at rest every icon sits flat in the pill
                HoverHandler { id: pvHov }

                Rectangle {
                    id: pbar
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 10 + root.margin * 0.5
                    width: prow.width + 16
                    height: pv.base + 14
                    radius: root.cornerRadius * 0.6
                    // a lighter smoke than the real Dock's: dark icons (the Settings gear) keep their edge on the bright gradient
                    color: root.dockDark ? Qt.rgba(0.24, 0.24, 0.26, root.glassOpacity)
                                         : Qt.rgba(1, 1, 1, root.glassOpacity * 0.55)
                    border.width: 1
                    border.color: root.dockDark ? Qt.rgba(1, 1, 1, 0.24) : Qt.rgba(1, 1, 1, 0.45)
                }
                Row {
                    id: prow
                    anchors.horizontalCenter: pbar.horizontalCenter
                    anchors.bottom: pbar.bottom
                    anchors.bottomMargin: 7
                    spacing: root.spacing * 0.5
                    Repeater {
                        model: pv.apps
                        delegate: Item {
                            id: pi
                            required property var modelData
                            required property int index
                            width: pv.base
                            height: pv.base
                            // distance to the pointer in icon slots; 0 = right under it
                            readonly property real d: pvHov.hovered
                                ? Math.abs(pvHov.point.position.x - (prow.x + x + width / 2)) / (width + prow.spacing) : 99
                            readonly property real f: Math.pow(Math.max(0, 1 - d / 2.5), 1.6)
                            Image {
                                id: pimg
                                anchors.fill: parent
                                visible: false
                                source: root.iconSrc(pi.modelData.icon)
                                sourceSize: Qt.size(96, 96)
                                fillMode: Image.PreserveAspectFit
                                asynchronous: true
                                smooth: true
                                mipmap: true
                            }
                            MultiEffect {
                                anchors.fill: pimg
                                source: pimg
                                saturation: root.iconTint ? -0.75 * root.iconTintStrength : 0.0
                                colorization: root.iconTint ? 1.0 * root.iconTintStrength : 0.0
                                brightness: root.iconTint ? 0.14 * root.iconTintStrength : 0.0
                                contrast: root.iconTint ? 0.04 * root.iconTintStrength : 0.0
                                colorizationColor: root.iconTintColor
                                shadowEnabled: true
                                shadowBlur: 0.35
                                shadowOpacity: 0.32
                                shadowVerticalOffset: 1
                                transformOrigin: Item.Bottom
                                scale: root.magnificationEnabled ? 1 + (root.magnification - 1) * pi.f : 1
                                Behavior on scale { NumberAnimation { duration: 120 } }
                            }
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Size")
                    SSlider {
                        t: pal
                        from: 32; to: 128; stepSize: 1
                        value: root.iconSize
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        resetValue: 52
                        onMoved: v => root.iconSize = Math.round(v)
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Magnification")
                    subtitle: I18n.tr("Enlarge icons as the pointer moves over them")
                    SSwitch {
                        t: pal
                        checked: root.magnificationEnabled
                        onToggled: v => root.magnificationEnabled = v
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Magnification amount")
                    opacity: root.magnificationEnabled ? 1 : 0.45
                    SSlider {
                        t: pal
                        enabled: root.magnificationEnabled
                        from: 1.1; to: 2.5; stepSize: 0.05
                        value: root.magnification
                        leftLabel: I18n.tr("Min"); rightLabel: I18n.tr("Max")
                        resetValue: 1.7
                        onMoved: v => root.magnification = v
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Icon Tint") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Tint Dock icons")
                    subtitle: I18n.tr("Re-colours every icon with one colour. Works with any icon pack.")
                    SSwitch { t: pal; checked: root.iconTint; onToggled: v => root.iconTint = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Colour")
                    opacity: root.iconTint ? 1 : 0.62
                    Row {
                        spacing: 6
                        Repeater {
                            model: root.tintChoices
                            delegate: Rectangle {
                                required property var modelData
                                width: 18; height: 18; radius: 9
                                color: modelData.c
                                border.width: String(root.iconTintColor).toLowerCase() === modelData.c ? 2 : 1
                                border.color: String(root.iconTintColor).toLowerCase() === modelData.c ? pal.text : pal.cardBorder
                                MouseArea { anchors.fill: parent; enabled: root.iconTint; onClicked: root.iconTintColor = parent.modelData.c }
                            }
                        }
                        Rectangle {
                            width: 74; height: 22; radius: 6
                            color: pal.ctrl
                            border.width: 1
                            border.color: pal.cardBorder
                            TextInput {
                                anchors.fill: parent
                                anchors.leftMargin: 7; anchors.rightMargin: 7
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                enabled: root.iconTint
                                maximumLength: 7
                                color: pal.text
                                selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                                text: root.iconTintColor
                                onEditingFinished: { if (/^#[0-9a-fA-F]{6}$/.test(text)) root.iconTintColor = text.toLowerCase(); else text = root.iconTintColor; }
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Strength")
                    subtitle: I18n.tr("Lower values keep some of the original icon colours")
                    opacity: root.iconTint ? 1 : 0.62
                    SSlider {
                        t: pal
                        enabled: root.iconTint
                        from: 0.1; to: 1.0; stepSize: 0.05
                        value: root.iconTintStrength
                        leftLabel: I18n.tr("Subtle"); rightLabel: I18n.tr("Full")
                        resetValue: 1.0
                        onMoved: v => root.iconTintStrength = Math.round(v * 100) / 100
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Unified icon grid")
                    subtitle: I18n.tr("Sizes every icon to the same grid")
                    SSwitch { t: pal; checked: root.iconTile; onToggled: v => root.iconTile = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Position on screen")
                    subtitle: I18n.tr("Place the Dock along the bottom, left, or right screen edge")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Left"), I18n.tr("Bottom"), I18n.tr("Right")]
                        segWidth: 74
                        current: root.dockPosition === "left" ? 0 : (root.dockPosition === "right" ? 2 : 1)
                        onPicked: i => { root.dockPosition = ["left", "bottom", "right"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Notification badges")
                    subtitle: I18n.tr("Show red unread counters on Dock app icons")
                    SSwitch { t: pal; checked: root.showBadges; onToggled: v => root.showBadges = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show recent applications in Dock")
                    subtitle: I18n.tr("Keep up to 3 recently closed apps between pinned apps and Trash")
                    SSwitch { t: pal; checked: root.showRecentApps; onToggled: v => root.showRecentApps = v }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Dock Folders & Stacks") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Quick pin folders")
                    subtitle: I18n.tr("Pin folders next to Trash with Fan, Grid, or List popovers")
                    Row {
                        spacing: 6
                        SButton { t: pal; text: "Downloads"; onClicked: root.addDockFolder("~/Downloads", "fan") }
                        SButton { t: pal; text: "Documents"; onClicked: root.addDockFolder("~/Documents", "grid") }
                        SButton { t: pal; text: "Pictures"; onClicked: root.addDockFolder("~/Pictures", "grid") }
                    }
                }
                Repeater {
                    model: root.dockFolders || []
                    delegate: SRow {
                        id: dfRow
                        required property var modelData
                        t: pal
                        title: modelData.name || modelData.path
                        subtitle: modelData.path
                        Row {
                            spacing: 6
                            SSegmented {
                                t: pal
                                model: ["Fan", "Grid", "List"]
                                segWidth: 46
                                current: dfRow.modelData.view === "grid" ? 1 : (dfRow.modelData.view === "list" ? 2 : 0)
                                onPicked: i => root.setDockFolderView(dfRow.modelData.path, ["fan", "grid", "list"][i])
                            }
                            SButton { t: pal; text: I18n.tr("Remove"); onClicked: root.removeDockFolder(dfRow.modelData.path) }
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Icon spacing")
                    SSlider {
                        t: pal
                        from: 0; to: 20; stepSize: 1
                        value: root.spacing
                        leftLabel: I18n.tr("Tight"); rightLabel: I18n.tr("Loose")
                        resetValue: 6
                        onMoved: v => root.spacing = Math.round(v)
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Distance from screen edge")
                    SSlider {
                        t: pal
                        from: 0; to: 40; stepSize: 1
                        value: root.margin
                        leftLabel: I18n.tr("Flush"); rightLabel: I18n.tr("Floating")
                        resetValue: 6
                        onMoved: v => root.margin = Math.round(v)
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Corner radius")
                    SSlider {
                        t: pal
                        from: 0; to: 32; stepSize: 1
                        value: root.cornerRadius
                        leftLabel: I18n.tr("Square"); rightLabel: I18n.tr("Round")
                        resetValue: 18
                        onMoved: v => root.cornerRadius = Math.round(v)
                    }
                }
            }
            SLabel { t: pal; text: I18n.tr("Changes apply to the Dock immediately.") }
        }
    }

    // ── Appearance ──
    Component {
        id: paneAppearance
        Column {
            spacing: 10

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Appearance")
                    subtitle: I18n.tr("Light, Dark, or Auto for everything: Dock, Menu Bar, menus, Spotlight, Settings and About. The Control Center tile and the Dark Mode menu item use this same setting.")
                    Row {
                        spacing: 14
                        SThemeTile {
                            t: pal; label: I18n.tr("Light"); dark: false
                            selected: root.appearanceMode === "light"
                            onClicked: root.setAppearance("light")
                        }
                        SThemeTile {
                            t: pal; label: I18n.tr("Dark"); dark: true
                            selected: root.appearanceMode === "dark"
                            onClicked: root.setAppearance("dark")
                        }
                        SThemeTile {
                            t: pal; label: I18n.tr("Auto"); split: true
                            selected: root.appearanceMode === "auto"
                            onClicked: root.setAppearance("auto")
                        }
                    }
                }
            }

            // macOS 27: one Liquid Glass slider for the whole shell (Menu Bar, popovers, Control Center, Spotlight, Dock,
            // dialogs, widgets), live while it is dragged
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Liquid Glass")
                    subtitle: I18n.tr("Clear shows more of what is behind the glass, Tinted makes it more opaque and easier to read")
                    SSlider {
                        t: pal
                        from: 0.2; to: 0.85; stepSize: 0.01
                        value: root.glassOpacity
                        leftLabel: I18n.tr("Clear"); rightLabel: I18n.tr("Tinted")
                        resetValue: 0.42
                        onMoved: v => root.setLook("glassOpacity", v)
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Accent color")
                    subtitle: I18n.tr("Highlights in the Dock menu and this window")
                    Row {
                        spacing: 6
                        Repeater {
                            model: root.accentChoices
                            delegate: Item {
                                id: sw
                                required property var modelData
                                readonly property bool sel: String(root.accent).toLowerCase() === modelData.c.toLowerCase()
                                width: 26; height: 26
                                Rectangle {
                                    x: 4; y: 4
                                    width: 18; height: 18; radius: 9
                                    color: sw.modelData.c
                                    border.width: 1
                                    border.color: Qt.rgba(0, 0, 0, 0.18)
                                }
                                Rectangle {         // selection ring: same centre as the dot, whole pixels only
                                    x: 0; y: 0
                                    visible: sw.sel
                                    width: 26; height: 26; radius: 13
                                    color: "transparent"
                                    border.width: 2
                                    border.color: pal.text3
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: root.setLook("accent", sw.modelData.c)
                                }
                            }
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Dock style")
                    subtitle: root.dockStyle === "liquid" && root.glassState === "failed"
                              ? I18n.tr("Liquid Glass couldn't start (install qt6-shadertools) – using Normal Blur")
                              : (root.dockStyle === "liquid" && root.glassState === "building"
                                 ? I18n.tr("Preparing the Liquid Glass shader…")
                                 : I18n.tr("Blur of the desktop, or refracting Liquid Glass"))
                    SSegmented {
                        t: pal
                        model: ["Normal Blur", "Apple Liquid Glass"]
                        segWidth: 128
                        current: root.dockStyle === "liquid" ? 1 : 0
                        onPicked: i => root.dockStyle = (i === 1 ? "liquid" : "blur")
                    }
                }
            }

            SCard {
                t: pal
                visible: root.dockStyle === "liquid"     // both rows below are Liquid Glass only: no empty card in Normal Blur
                SRow {
                    t: pal
                    visible: root.dockStyle === "liquid"
                    title: I18n.tr("Blur")
                    subtitle: I18n.tr("How strongly the glass blurs what's behind it")
                    SSlider {
                        t: pal
                        from: 0; to: 80; stepSize: 1
                        value: root.glassBlur
                        leftLabel: I18n.tr("Sharp"); rightLabel: I18n.tr("Very blurry")
                        resetValue: 5
                        onMoved: v => root.setLook("glassBlur", Math.round(v))
                    }
                }
                SRow {
                    t: pal
                    visible: root.dockStyle === "liquid"
                    title: I18n.tr("Liquid strength")
                    subtitle: I18n.tr("Refraction, magnification and colour fringing of the glass")
                    SSlider {
                        t: pal
                        from: 0.5; to: 2.5; stepSize: 0.05
                        value: root.glassLiquid
                        leftLabel: I18n.tr("Subtle"); rightLabel: I18n.tr("Very liquid")
                        resetValue: 1.0
                        onMoved: v => root.setLook("glassLiquid", v)
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Font")
                    subtitle: I18n.tr("Used for labels and menus")
                    SSegmented {
                        t: pal
                        model: ["Open Runde", "Noto Sans", "System"]
                        segWidth: 76
                        current: root.fontFamily === "Open Runde" ? 0 : (root.fontFamily === "Noto Sans" ? 1 : 2)
                        onPicked: i => root.setLook("fontFamily", ["Open Runde", "Noto Sans", "sans-serif"][i])
                    }
                }
            }
            SCard {
                t: pal
                visible: root.dockStyle === "liquid"
                SRow {
                    t: pal
                    title: I18n.tr("Real-time glass")
                    subtitle: I18n.tr("Windows behind the Dock stream live (every frame); workspace switches, new windows and wallpaper changes show through at once")
                    SSwitch { t: pal; checked: root.glassLive; onToggled: v => root.glassLive = v }
                }
            }
            SLabel { t: pal; text: root.dockStyle === "liquid"
                                   ? I18n.tr("Liquid Glass refracts the wallpaper and windows behind the Dock in real time. Corner radius also shapes the glass.")
                                   : I18n.tr("The blur behind the Dock comes from your Hyprland layer rule.") }
        }
    }

    // ── Behavior ──
    Component {
        id: paneBehavior
        Column {
            spacing: 10

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Automatically hide and show the Dock")
                    subtitle: root.hideMode === "smart" ? I18n.tr("Hides only while a tiled window needs the space")
                            : (root.hideMode === "always" ? "Always hidden until the pointer touches the screen edge"
                                                          : I18n.tr("Always visible and reserves screen space"))
                    SSegmented {
                        t: pal
                        model: ["Smart", "Always", "Never"]
                        segWidth: 64
                        current: root.hideMode === "smart" ? 0 : (root.hideMode === "always" ? 1 : 2)
                        onPicked: i => root.hideMode = ["smart", "always", "never"][i]
                    }
                }
                SRow {
                    t: pal
                    visible: root.hideMode !== "never"
                    title: I18n.tr("Hide delay")
                    SSlider {
                        t: pal
                        from: 0; to: 1500; stepSize: 50
                        value: root.hideDelay
                        leftLabel: I18n.tr("Instant"); rightLabel: "1.5 s"
                        resetValue: 450
                        onMoved: v => root.hideDelay = Math.round(v)
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Show Dock on")
                    SSegmented {
                        t: pal
                        model: ["All Displays", "Primary Only"]
                        segWidth: 96
                        current: root.monitor === "" ? 0 : 1
                        onPicked: i => {
                            if (i === 0) root.monitor = "";
                            else if (Quickshell.screens.length > 0) root.monitor = Quickshell.screens[0].name;
                        }
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Show labels")
                    subtitle: I18n.tr("Display an app's name when you hover its icon")
                    SSwitch { t: pal; checked: root.showLabels; onToggled: v => root.showLabels = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show window previews")
                    subtitle: I18n.tr("Open windows appear as live previews next to the Trash, each with its app's icon")
                    SSwitch { t: pal; checked: root.showThumbs; onToggled: v => root.showThumbs = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Live window capture")
                    subtitle: I18n.tr("Capture open windows for the previews. Turn off and the previews show the app icon instead (Liquid Glass is not affected)")
                    SSwitch { t: pal; checked: root.windowCapture; onToggled: v => root.windowCapture = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show indicators for open applications")
                    SSwitch { t: pal; checked: root.showIndicators; onToggled: v => root.showIndicators = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show open applications that are not in the Dock")
                    SSwitch { t: pal; checked: root.showRunningApps; onToggled: v => root.showRunningApps = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Animate opening applications")
                    subtitle: I18n.tr("Icons bounce while an app is launching")
                    SSwitch { t: pal; checked: root.bounceOnLaunch; onToggled: v => root.bounceOnLaunch = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show Trash in the Dock")
                    SSwitch { t: pal; checked: root.showTrash; onToggled: v => root.showTrash = v }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Windows") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("macOS window titlebars")
                    subtitle: I18n.tr("Draw traffic-light titlebars and outlines on Hyprland windows")
                    SSwitch {
                        t: pal
                        checked: root.hub && root.hub.decor ? root.hub.decor.enabled : false
                        onToggled: v => { if (root.hub && root.hub.decor) root.hub.decor.enabled = v; }
                    }
                }
                SRow {
                    t: pal
                    visible: root.hub && root.hub.decor && root.hub.decor.enabled
                    title: I18n.tr("Show window title")
                    SSwitch {
                        t: pal
                        checked: root.hub && root.hub.decor ? root.hub.decor.showTitle : true
                        onToggled: v => { if (root.hub && root.hub.decor) root.hub.decor.showTitle = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Minimize effect")
                    subtitle: I18n.tr("Animation when minimizing or restoring windows to the Dock")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Genie"), I18n.tr("Fade"), I18n.tr("Instant")]
                        segWidth: 72
                        current: Math.max(0, ["genie", "fade", "instant"].indexOf(root.minimizeEffect))
                        onPicked: i => root.minimizeEffect = ["genie", "fade", "instant"][i]
                    }
                }
                SRow {
                    t: pal
                    visible: root.minimizeEffect === "genie"
                    title: I18n.tr("Genie speed")
                    SSlider {
                        t: pal
                        from: 0.2; to: 1.2; stepSize: 0.02
                        value: root.minimizeSpeed
                        leftLabel: I18n.tr("Fast"); rightLabel: I18n.tr("Slow")
                        resetValue: 0.42
                        onMoved: v => root.minimizeSpeed = Math.round(v * 100) / 100
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Minimize windows into application icon")
                    subtitle: I18n.tr("Off: each minimized window keeps its own preview tile next to the Trash")
                    SSwitch { t: pal; checked: root.minimizeToAppIcon; onToggled: v => root.minimizeToAppIcon = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Drag windows to screen edges to tile")
                    subtitle: I18n.tr("Snap dragged titlebars to halves, quarters, or Fill Screen")
                    SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.snapToEdges : true
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.snapToEdges = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Tiled window margins")
                    SSlider {
                        t: pal
                        from: 0; to: 24; stepSize: 2
                        value: root.hub && root.hub.wm ? root.hub.wm.tileGap : 8
                        leftLabel: "0 px"; rightLabel: "24 px"
                        resetValue: 8
                        onMoved: v => { if (root.hub && root.hub.wm) root.hub.wm.tileGap = Math.round(v); }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Desktop & Stage Manager") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Click wallpaper to reveal desktop")
                    subtitle: I18n.tr("Push open windows aside when clicking empty desktop space")
                    SSegmented {
                        t: pal
                        model: [I18n.tr("Always"), I18n.tr("Stage"), I18n.tr("Off")]
                        segWidth: 74
                        current: {
                            var m = root.hub && root.hub.wm ? root.hub.wm.clickWallpaperReveal : "always";
                            return Math.max(0, ["always", "stage", "off"].indexOf(m));
                        }
                        onPicked: i => { if (root.hub && root.hub.wm) root.hub.wm.clickWallpaperReveal = ["always", "stage", "off"][i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Stage Manager")
                    subtitle: I18n.tr("Group windows into a left-edge strip of recent app stages")
                    SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.stageManager : false
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.stageManager = v; }
                    }
                }
                SRow {
                    t: pal
                    visible: root.hub && root.hub.wm && root.hub.wm.stageManager
                    title: I18n.tr("Auto-hide Stage Manager strip")
                    subtitle: I18n.tr("Slide the left strip out of the way until you approach the left edge")
                    SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.stageAutoHide : false
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.stageAutoHide = v; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Mission Control & App Expos\u00e9")
                    subtitle: I18n.tr("Overview of all windows and Spaces, or spread one app's windows")
                    Row {
                        spacing: 6
                        SButton { t: pal; text: I18n.tr("Mission Control"); onClicked: { prefsWindow.visible = false; if (root.hub && root.hub.mc) root.hub.mc.openMission(""); } }
                        SButton { t: pal; text: I18n.tr("App Expos\u00e9"); onClicked: { prefsWindow.visible = false; if (root.hub && root.hub.mc) root.hub.mc.openExpose("", ""); } }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Hot Corners") }
            SCard {
                id: hcCard
                t: pal
                readonly property var hcActs: root.hub && root.hub.wm ? root.hub.wm.hotCornerActions : []
                readonly property var hcLabels: hcActs.map(function (a) { return a.label; })
                function hcIndex(id) {
                    for (var i = 0; i < hcActs.length; i++) if (hcActs[i].id === id) return i;
                    return 0;
                }
                SRow {
                    t: pal
                    title: I18n.tr("Top Left")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerTL : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerTL = hcCard.hcActs[i].id; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Top Right")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerTR : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerTR = hcCard.hcActs[i].id; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Bottom Left")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerBL : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerBL = hcCard.hcActs[i].id; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Bottom Right")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerBR : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerBR = hcCard.hcActs[i].id; }
                    }
                }
                SRow {
                    t: pal
                    visible: root.hub && root.hub.wm && root.hub.wm.anyHotCorner
                    title: I18n.tr("Corner dwell delay")
                    SSlider {
                        t: pal
                        from: 60; to: 500; stepSize: 20
                        value: root.hub && root.hub.wm ? root.hub.wm.hotCornerDelay : 180
                        leftLabel: "60 ms"; rightLabel: "500 ms"
                        resetValue: 180
                        onMoved: v => { if (root.hub && root.hub.wm) root.hub.wm.hotCornerDelay = Math.round(v); }
                    }
                }
            }
        }
    }

    // ── Applications ──
    Component {
        id: paneApps
        Column {
            id: appsCol
            spacing: 10
            readonly property int pinCount: root.items.filter(function (i) {
                return i.kind === "app" && i.pinned && !i.special;
            }).length

            SLabel { t: pal; header: true; text: I18n.tr("Kept in Dock") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    visible: appsCol.pinCount === 0
                    title: I18n.tr("No apps are kept in the Dock")
                    subtitle: I18n.tr("Right-click a running app and choose Keep in Dock.")
                }
                Repeater {
                    model: root.items
                    delegate: SRow {
                        id: appRow
                        required property var modelData
                        t: pal
                        visible: modelData.kind === "app" && modelData.pinned === true && !modelData.special
                        title: modelData.name || ""
                        iconSource: modelData.icon ? root.iconSrc(modelData.icon) : ""
                        SButton {
                            t: pal
                            text: I18n.tr("Remove")
                            onClicked: root.togglePin(appRow.modelData)
                        }
                    }
                }
            }
            SLabel { t: pal; text: I18n.tr("Drag icons in the Dock to reorder them. Pins are saved to ~/.config/macdock/pinned.json.") }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Reset Dock Items")
                    subtitle: I18n.tr("Go back to the default set of apps")
                    SButton { t: pal; text: I18n.tr("Reset"); onClicked: root.resetPins() }
                }
            }
        }
    }

    // ── Storage ──
    Component {
        id: paneStorage
        Column {
            id: storagePaneCol
            spacing: 10
            property var info: prefsWindow.storageCache
            Component.onCompleted: {
                if (prefsWindow.storageCacheTs > 0 && (Date.now() - prefsWindow.storageCacheTs) < prefsWindow.storageCacheTtlMs) {
                    info = prefsWindow.storageCache;
                } else {
                    stProc.running = true;
                }
            }
            function rescan() {
                if (!stProc.running) stProc.running = true;
            }
            Process {
                id: stProc
                command: ["sh", "-c",
                    "df -Pk \"$HOME\" 2>/dev/null | awk 'NR==2{printf \"DF\\t%s\\t%s\\t%s\\n\",$2,$3,$4}'; " +
                    "du_cmd='du -sk'; command -v ionice >/dev/null 2>&1 && du_cmd='ionice -c3 du -sk'; " +
                    "for pair in Documents:$HOME/Documents Downloads:$HOME/Downloads Pictures:$HOME/Pictures Videos:$HOME/Videos Cache:$HOME/.cache Trash:$HOME/.local/share/Trash; do " +
                    "  n=${pair%%:*}; p=${pair#*:}; [ -d \"$p\" ] && $du_cmd \"$p\" 2>/dev/null | awk -v n=\"$n\" '{printf \"CAT\\t%s\\t%s\\n\",n,$1}'; done"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var parsed = SysPanes.parseStorageBreakdown(text);
                        prefsWindow.storageCache = parsed;
                        prefsWindow.storageCacheTs = Date.now();
                        storagePaneCol.info = parsed;
                    }
                }
            }
            Process {
                id: emptyTrashProc
                command: ["sh", "-c",
                    "command -v ktrash6 >/dev/null 2>&1 && ktrash6 --empty && exit 0; " +
                    "command -v ktrash5 >/dev/null 2>&1 && ktrash5 --empty && exit 0; " +
                    "d=\"${XDG_DATA_HOME:-$HOME/.local/share}/Trash\"; " +
                    "chmod -R u+w \"$d/files\" 2>/dev/null; " +
                    "find \"$d/files\" \"$d/info\" -mindepth 1 -delete 2>/dev/null; " +
                    "rm -f \"$d/directorysizes\""]
                onExited: {
                    if (root.trashCheck) root.trashCheck();
                    storagePaneCol.rescan();
                }
            }
            Process {
                id: clearCacheProc
                command: ["sh", "-c", "rm -rf \"$HOME/.cache/macshell/glass\" \"$HOME/.cache/macshell/canvas\""]
                onExited: storagePaneCol.rescan()
            }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Disk Usage")
                    subtitle: storagePaneCol.info.totalGb > 0
                              ? (storagePaneCol.info.usedGb.toFixed(1) + " GB " + I18n.tr("used of") + " " + storagePaneCol.info.totalGb.toFixed(1) + " GB (" + storagePaneCol.info.availGb.toFixed(1) + " GB " + I18n.tr("free") + ")")
                              : I18n.tr("Scanning disk\u2026")
                    SButton { t: pal; text: I18n.tr("Refresh"); onClicked: storagePaneCol.rescan() }
                }
                Item {
                    width: parent.width; height: 22
                    Rectangle {
                        x: 12; anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 24; height: 12; radius: 6
                        color: pal.ctrl; clip: true
                        Row {
                            anchors.fill: parent; spacing: 1
                            Repeater {
                                model: storagePaneCol.info.segments || []
                                delegate: Rectangle {
                                    required property var modelData
                                    height: parent.height
                                    width: Math.max(modelData.gb > 0.01 ? 6 : 0, (storagePaneCol.info.totalGb > 0 ? (modelData.gb / storagePaneCol.info.totalGb) : 0) * parent.width)
                                    color: modelData.color
                                }
                            }
                        }
                    }
                }
                Repeater {
                    model: storagePaneCol.info.segments || []
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.name
                        subtitle: modelData.gb.toFixed(2) + " GB"
                        Rectangle { width: 10; height: 10; radius: 5; color: modelData.color }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Empty Trash")
                    subtitle: I18n.tr("Permanently remove files from the Trash folder")
                    SButton {
                        t: pal; text: I18n.tr("Empty Trash")
                        onClicked: {
                            if (emptyTrashProc.running) return;
                            emptyTrashProc.running = true;
                            if (root.trashEmptyAnimAll) root.trashEmptyAnimAll();
                            if (root.bar && root.bar.playSound) root.bar.playSound("trash", 0.8);
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Clear MacShell Cache")
                    subtitle: I18n.tr("Remove cached thumbnails and shader proxies in ~/.cache/macshell")
                    SButton { t: pal; text: I18n.tr("Clear Cache"); onClicked: if (!clearCacheProc.running) clearCacheProc.running = true }
                }
            }
        }
    }

    // ── Privacy & Security ──
    Component {
        id: panePrivacy
        Column {
            id: privPaneCol
            spacing: 10
            property string fwStatus: "Checking\u2026"
            Component.onCompleted: fwProc.running = true
            Process {
                id: fwProc
                command: ["sh", "-c", "if command -v ufw >/dev/null 2>&1; then ufw status 2>/dev/null | head -n1; elif command -v firewall-cmd >/dev/null 2>&1; then firewall-cmd --state 2>/dev/null; else echo 'No firewall tool detected'; fi"]
                stdout: StdioCollector { onStreamFinished: privPaneCol.fwStatus = text.trim() || "Unknown" }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Firewall")
                    subtitle: privPaneCol.fwStatus
                    SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!fwProc.running) fwProc.running = true }
                }
                SRow {
                    t: pal; title: I18n.tr("Microphone access")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.mic.length > 0) ? root.bar.privacy.mic.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
                SRow {
                    t: pal; title: I18n.tr("Camera access")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.cam.length > 0) ? root.bar.privacy.cam.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
                SRow {
                    t: pal; title: I18n.tr("Screen sharing / capture")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.share.length > 0) ? root.bar.privacy.share.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
            }
        }
    }

    // ── Accessibility ──
    Component {
        id: paneAccessibility
        Column {
            id: accPaneCol
            spacing: 10
            property real zoomLevel: 1.0
            property int cursorSize: 24
            readonly property string accStateFile: (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/macshell/accessibility.json"
            function persistAcc() {
                var payload = JSON.stringify({ zoomLevel: Number(zoomLevel.toFixed(2)), cursorSize: Math.round(cursorSize) });
                Quickshell.execDetached(["sh", "-c",
                    "p=\"$1\"; mkdir -p \"$(dirname \"$p\")\" && t=$(mktemp \"${p}.XXXXXX\") && printf '%s\\n' \"$2\" > \"$t\" && mv -f \"$t\" \"$p\"",
                    "sh", accStateFile, payload]);
            }
            Component.onCompleted: accReadProc.running = true
            Process {
                id: accReadProc
                command: ["sh", "-c",
                    "z=$(hyprctl -j getoption cursor:zoom_factor 2>/dev/null); " +
                    "f=\"$1\"; s=''; [ -r \"$f\" ] && s=$(cat \"$f\" 2>/dev/null); " +
                    "printf '%s\\n---\\n%s\\n---\\n%s\\n' \"$z\" \"$s\" \"${XCURSOR_SIZE:-24}\"",
                    "sh", accPaneCol.accStateFile]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var parts = String(text || "").split("\n---\n");
                        var zRaw = (parts[0] || "").trim();
                        var sRaw = (parts[1] || "").trim();
                        var envCur = parseInt((parts[2] || "").trim(), 10);
                        var zGot = false;
                        if (zRaw) {
                            try {
                                var zo = JSON.parse(zRaw);
                                if (typeof zo.float === "number" && zo.float >= 1.0) {
                                    accPaneCol.zoomLevel = Math.max(1.0, Math.min(3.0, zo.float));
                                    zGot = true;
                                }
                            } catch (e) {}
                        }
                        if (sRaw) {
                            try {
                                var so = JSON.parse(sRaw);
                                if (!zGot && typeof so.zoomLevel === "number" && so.zoomLevel >= 1.0)
                                    accPaneCol.zoomLevel = Math.max(1.0, Math.min(3.0, so.zoomLevel));
                                if (typeof so.cursorSize === "number" && so.cursorSize >= 16)
                                    accPaneCol.cursorSize = Math.max(16, Math.min(64, Math.round(so.cursorSize)));
                            } catch (e) {}
                        } else if (!isNaN(envCur) && envCur >= 16 && envCur <= 64) {
                            accPaneCol.cursorSize = envCur;
                        }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Reduce motion")
                    subtitle: I18n.tr("Simplify Spotlight, Dock, and popover animations")
                    SSwitch { t: pal; checked: root.bar ? root.bar.reduceMotion : false; onToggled: v => { if (root.bar) root.bar.reduceMotion = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Reduce transparency")
                    subtitle: I18n.tr("Solid menu bar, menus and Control Center instead of Liquid Glass. Saves GPU memory, animations stay")
                    SSwitch { t: pal; checked: root.bar ? root.bar.reduceTransparency : false; onToggled: v => { if (root.bar) root.bar.reduceTransparency = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Show borders")
                    subtitle: I18n.tr("Outline glass buttons, popovers, Control Center tiles and the Dock")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showBorders : false; onToggled: v => { if (root.bar) root.bar.showBorders = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Increase contrast")
                    subtitle: I18n.tr("Make glass less transparent and secondary text easier to read")
                    SSwitch { t: pal; checked: root.bar ? root.bar.increaseContrast : false; onToggled: v => { if (root.bar) root.bar.increaseContrast = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Screen zoom")
                    subtitle: Math.round(accPaneCol.zoomLevel * 100) + "%"
                    SSlider {
                        t: pal; from: 1.0; to: 3.0; stepSize: 0.25; value: accPaneCol.zoomLevel; resetValue: 1.0
                        leftLabel: "100%"; rightLabel: "300%"
                        onMoved: v => {
                            accPaneCol.zoomLevel = v;
                            Quickshell.execDetached(["hyprctl", "eval", "hl.config({ cursor = { zoom_factor = " + v.toFixed(2) + " } })"]);
                            accPaneCol.persistAcc();
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Cursor size")
                    subtitle: accPaneCol.cursorSize + " px"
                    SSlider {
                        t: pal; from: 16; to: 64; stepSize: 4; value: accPaneCol.cursorSize; resetValue: 24
                        leftLabel: "16"; rightLabel: "64"
                        onMoved: v => {
                            accPaneCol.cursorSize = Math.round(v);
                            Quickshell.execDetached(["hyprctl", "setcursor", "default", String(accPaneCol.cursorSize)]);
                            accPaneCol.persistAcc();
                        }
                    }
                }
            }
        }
    }

    // ── Login Items / Autostart ──
    Component {
        id: paneLoginItems
        Column {
            id: loginPaneCol
            spacing: 10
            property var entries: []
            property var toggleQueue: []
            Component.onCompleted: liProc.running = true
            function enqueueToggle(path, hiddenVal) {
                toggleQueue = toggleQueue.concat([{ path: path, val: hiddenVal }]);
                if (!liToggleProc.running) runNextToggle();
            }
            function runNextToggle() {
                if (toggleQueue.length === 0) return;
                var job = toggleQueue[0];
                toggleQueue = toggleQueue.slice(1);
                liToggleProc.command = ["sh", "-c",
                    "f=\"$1\"; v=\"$2\"; t=$(mktemp \"${f}.XXXXXX\") || exit 1; trap 'rm -f \"$t\"' EXIT; " +
                    "awk -v val=\"$v\" 'BEGIN{in_de=0; wrote=0} " +
                    "/^\\[/{if(in_de && !wrote){print \"Hidden=\" val; wrote=1} in_de=($0==\"[Desktop Entry]\"); print; next} " +
                    "in_de && tolower($0) ~ /^hidden=/{if(!wrote){print \"Hidden=\" val; wrote=1} next} " +
                    "{print} END{if(in_de && !wrote) print \"Hidden=\" val}' \"$f\" > \"$t\" && mv -f \"$t\" \"$f\"",
                    "sh", job.path, job.val];
                liToggleProc.running = true;
            }
            Process {
                id: liToggleProc
                onExited: {
                    if (loginPaneCol.toggleQueue.length > 0) loginPaneCol.runNextToggle();
                    else if (!liProc.running) liProc.running = true;
                }
            }
            Process {
                id: liProc
                command: ["sh", "-c",
                    "for f in \"$HOME/.config/autostart\"/*.desktop; do [ -f \"$f\" ] || continue; " +
                    "n=$(awk 'BEGIN{in_de=0} /^\\[/{in_de=($0==\"[Desktop Entry]\"); next} in_de && /^Name=/{print substr($0,6); exit}' \"$f\"); " +
                    "h=$(awk 'BEGIN{in_de=0; h=0} /^\\[/{in_de=($0==\"[Desktop Entry]\"); next} in_de && tolower($0) ~ /^hidden=/{v=tolower(substr($0,8)); gsub(/[[:space:]]/,\"\",v); h=(v==\"true\")?1:0} END{print h}' \"$f\"); " +
                    "printf '%s\\t%s\\t%s\\n' \"$f\" \"$n\" \"$h\"; done"]
                stdout: StdioCollector { onStreamFinished: loginPaneCol.entries = SysPanes.parseAutostartList(text) }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("XDG Autostart Entries")
                    subtitle: loginPaneCol.entries.length + " " + I18n.tr("items in ~/.config/autostart")
                    SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!liProc.running) liProc.running = true }
                }
                Repeater {
                    model: loginPaneCol.entries
                    delegate: SRow {
                        id: liRow; required property var modelData
                        t: pal; title: modelData.name; subtitle: modelData.path
                        SSwitch {
                            t: pal; checked: liRow.modelData.enabled
                            onToggled: v => loginPaneCol.enqueueToggle(liRow.modelData.path, v ? "false" : "true")
                        }
                    }
                }
            }
        }
    }

    // ── Date & Time ──
    Component {
        id: paneDateTime
        Column {
            id: dtPaneCol
            spacing: 10
            property var td: ({ timezone: "UTC", ntp: true })
            Component.onCompleted: dtProc.running = true
            Process {
                id: dtProc
                command: ["timedatectl", "status"]
                stdout: StdioCollector { onStreamFinished: dtPaneCol.td = SysPanes.parseTimedatectl(text) }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Time zone")
                    subtitle: dtPaneCol.td.timezone
                    SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!dtProc.running) dtProc.running = true }
                }
                SRow {
                    t: pal; title: I18n.tr("Set time and date automatically (NTP)")
                    SSwitch {
                        t: pal; checked: dtPaneCol.td.ntp
                        onToggled: v => { Quickshell.execDetached(["timedatectl", "set-ntp", v ? "true" : "false"]); dtProc.running = true; }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("24-hour time")
                    SSwitch { t: pal; checked: root.bar ? root.bar.use24h : true; onToggled: v => { if (root.bar) root.bar.use24h = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Show date in menu bar")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showDate : true; onToggled: v => { if (root.bar) root.bar.showDate = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Show seconds")
                    SSwitch { t: pal; checked: root.bar ? root.bar.showSeconds : false; onToggled: v => { if (root.bar) root.bar.showSeconds = v; } }
                }
            }
        }
    }

    // ── Printers & Scanners ──
    Component {
        id: panePrinters
        Column {
            id: prPaneCol
            spacing: 10
            property var printers: []
            Component.onCompleted: prProc.running = true
            Process {
                id: prProc
                command: ["sh", "-c", "lpstat -p 2>/dev/null || true"]
                stdout: StdioCollector { onStreamFinished: prPaneCol.printers = SysPanes.parsePrinters(text) }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("CUPS Printers")
                    subtitle: prPaneCol.printers.length > 0 ? (prPaneCol.printers.length + " " + I18n.tr("configured")) : I18n.tr("No printers configured")
                    Row {
                        spacing: 6
                        SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!prProc.running) prProc.running = true }
                        SButton { t: pal; text: I18n.tr("CUPS Admin"); onClicked: Quickshell.execDetached(["xdg-open", "http://localhost:631"]) }
                    }
                }
                Repeater {
                    model: prPaneCol.printers
                    delegate: SRow {
                        required property var modelData
                        t: pal; title: modelData.name; subtitle: modelData.status
                        Item { width: 1; height: 1 }
                    }
                }
            }
        }
    }

    // ── Sharing ──
    Component {
        id: paneSharing
        Column {
            id: shPaneCol
            spacing: 10
            property bool sshOn: false
            property bool smbOn: false
            property bool vncOn: false
            property string hostName: ""
            Component.onCompleted: { shProbe.running = true; if (root.bar) { root.bar.mirrorRefresh(); root.bar.hidRefresh(); } }
            // MAC-019: never expose wayvnc on 0.0.0.0 without authentication. Start only when
            // ${XDG_CONFIG_HOME:-$HOME/.config}/wayvnc/config actively sets enable_auth=true; otherwise point
            // the user at the required config instead of starting an unauthenticated server.
            function wayvncStartCmd() {
                return "cfg=\"${XDG_CONFIG_HOME:-$HOME/.config}/wayvnc/config\"; "
                    + "if [ -f \"$cfg\" ] && grep -Eiq '^[[:space:]]*enable_auth[[:space:]]*=[[:space:]]*true[[:space:]]*$' \"$cfg\"; then "
                    + "command -v wayvnc >/dev/null 2>&1 && exec wayvnc 0.0.0.0 || notify-send 'Sharing' 'Install wayvnc for screen sharing'; "
                    + "else notify-send 'Sharing' 'Screen sharing needs authentication: set enable_auth=true, username and password in ~/.config/wayvnc/config'; fi";
            }
            Timer {
                id: vncResync
                interval: 700; repeat: false
                onTriggered: if (!shProbe.running) shProbe.running = true
            }
            Process {
                id: shProbe
                command: ["sh", "-c", "printf '%s\\t%s\\t%s\\t%s\\n' \"$(hostname 2>/dev/null)\" \"$( (systemctl is-active -q sshd 2>/dev/null || systemctl is-active -q ssh 2>/dev/null) && echo active || echo inactive)\" \"$( (systemctl is-active -q smb 2>/dev/null || systemctl is-active -q smbd 2>/dev/null) && echo active || echo inactive)\" \"$(pgrep -x wayvnc >/dev/null 2>&1 && echo active || echo inactive)\""]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var p = text.trim().split("\t");
                        shPaneCol.hostName = p[0] || "";
                        shPaneCol.sshOn = p[1] === "active";
                        shPaneCol.smbOn = p[2] === "active";
                        shPaneCol.vncOn = p[3] === "active";
                    }
                }
            }
            SCard {
                t: pal
                SRow { t: pal; title: I18n.tr("Local Hostname"); subtitle: shPaneCol.hostName || "linux"; SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!shProbe.running) shProbe.running = true } }
                SRow {
                    t: pal; title: I18n.tr("Remote Login (SSH)"); subtitle: shPaneCol.sshOn ? I18n.tr("Active") : I18n.tr("Inactive")
                    SButton { t: pal; text: shPaneCol.sshOn ? I18n.tr("Stop") : I18n.tr("Start"); onClicked: { root.openTerminalCommand("sudo systemctl " + (shPaneCol.sshOn ? "stop" : "start") + " sshd || sudo systemctl " + (shPaneCol.sshOn ? "stop" : "start") + " ssh"); } }
                }
                SRow {
                    t: pal; title: I18n.tr("File Sharing (SMB / Samba)"); subtitle: shPaneCol.smbOn ? I18n.tr("Active") : I18n.tr("Inactive")
                    SButton { t: pal; text: shPaneCol.smbOn ? I18n.tr("Stop") : I18n.tr("Start"); onClicked: { root.openTerminalCommand("sudo systemctl " + (shPaneCol.smbOn ? "stop" : "start") + " smb || sudo systemctl " + (shPaneCol.smbOn ? "stop" : "start") + " smbd"); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Screen Sharing (wayvnc)"); subtitle: shPaneCol.vncOn ? I18n.tr("Running") : I18n.tr("Off")
                    SSwitch {
                        t: pal; checked: shPaneCol.vncOn
                        onToggled: v => {
                            if (v) {
                                Quickshell.execDetached(["sh", "-c", shPaneCol.wayvncStartCmd()]);
                                shPaneCol.vncOn = false;
                                vncResync.restart();
                            } else {
                                Quickshell.execDetached(["pkill", "-x", "wayvnc"]);
                                shPaneCol.vncOn = false;
                            }
                        }
                    }
                }
            }
            // iPhone Mirroring: opt-in AirPlay receiver (uxplay); the bar owns the process, this only flips its setting
            SLabel { t: pal; header: true; text: I18n.tr("iPhone Mirroring") }
            SCard {
                t: pal
                SRow {
                    id: mirrorRow
                    readonly property string st: root.bar ? root.bar.mirrorState : ""
                    readonly property bool on: !!root.bar && root.bar.iphoneMirroring
                    t: pal; title: I18n.tr("iPhone Mirroring (AirPlay / UxPlay)")
                    subtitle: st === "missing" ? I18n.tr("uxplay is not installed \u2013 install it with: sudo pacman -S uxplay")
                              : st === "running" ? I18n.tr("Active \u2013 your iPhone or iPad can mirror to this computer")
                              : on ? I18n.tr("Starting\u2026")
                              : st === "" ? I18n.tr("Off") : I18n.tr("Available \u2013 off")
                    SSwitch {
                        t: pal
                        enabled: mirrorRow.st !== "missing"
                        opacity: enabled ? 1 : 0.4
                        checked: !!root.bar && root.bar.iphoneMirroring
                        onToggled: v => { if (root.bar) root.bar.iphoneMirroring = v; }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Device Name"); subtitle: I18n.tr("Shown on the iPhone under Screen Mirroring")
                    Rectangle {
                        width: 210; height: 26; radius: 6
                        color: pal.ctrl
                        border.width: 1
                        border.color: pal.cardBorder
                        TextInput {
                            id: mirrorName
                            anchors.fill: parent
                            anchors.leftMargin: 8; anchors.rightMargin: 8
                            verticalAlignment: TextInput.AlignVCenter
                            clip: true
                            selectByMouse: true
                            maximumLength: 63
                            color: pal.text
                            selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                            text: root.bar ? root.bar.iphoneMirroringName : ""
                            onEditingFinished: { if (root.bar && root.bar.iphoneMirroringName !== text.trim()) root.bar.iphoneMirroringName = text.trim(); }
                        }
                        Text {
                            visible: mirrorName.text === "" && !mirrorName.activeFocus
                            anchors.fill: mirrorName
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            color: pal.text2
                            font: mirrorName.font
                            text: shPaneCol.hostName || "MacShell"
                        }
                    }
                }
            }
            SLabel { t: pal; text: I18n.tr("Shows your iPhone or iPad screen and sound in a window. Needs avahi-daemon and the same network. To control it from the PC, turn on PC \u2192 iPhone Control below.") }

            // PC -> iPhone control: opt-in Bluetooth LE mouse + keyboard (assets/iphone-hid-ctl.sh); the bar owns the process
            SLabel { t: pal; header: true; text: I18n.tr("PC \u2192 iPhone Control (Bluetooth HID)") }
            SCard {
                t: pal
                SRow {
                    id: hidRow
                    readonly property string st: root.bar ? root.bar.hidState : ""
                    readonly property var info: root.bar ? root.bar.hidInfo : ({})
                    readonly property bool on: !!root.bar && root.bar.iphoneControl
                    readonly property bool connected: st === "running" && info.link === "connected"
                    // badge: [text, color]
                    readonly property var badge: !on ? (st === "unavailable" ? [I18n.tr("Not Available"), "#ff9f0a"] : [I18n.tr("Off"), pal.text2])
                        : st !== "running" ? [I18n.tr("Starting\u2026"), pal.text2]
                        : info.passkey ? [I18n.tr("Pairing"), "#0a84ff"]
                        : info.capture === "1" ? [I18n.tr("Controlling"), "#0a84ff"]
                        : connected ? [I18n.tr("Connected"), "#30d158"]
                        : [I18n.tr("Waiting for iPhone"), "#ff9f0a"]
                    t: pal; title: I18n.tr("Control iPhone with Mouse and Keyboard")
                    subtitle: st === "unavailable" && !on && root.bar ? root.bar.hidNeedText(info.need)
                              : !on ? I18n.tr("The iPhone or iPad uses this computer as a Bluetooth mouse and keyboard")
                              : info.passkey ? I18n.tr("Pairing code: ") + info.passkey + I18n.tr(" \u2013 type it on your iPhone")
                              : info.capture === "1" ? I18n.tr("Mouse and keyboard control the iPhone \u2013 Ctrl+Alt+Esc gives them back")
                              : connected ? I18n.tr("Connected \u2013 press Super+Ctrl+I or Control iPhone to take over")
                              : info.pairing === "1" ? I18n.tr("Ready to pair \u2013 open Settings \u203a Bluetooth on your iPhone")
                              : I18n.tr("Waiting for a paired iPhone to connect")
                    Row {
                        spacing: 10
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: hidBadge.implicitWidth + 14; height: 18; radius: 9
                            color: Qt.rgba(0, 0, 0, 0)
                            border.width: 1
                            border.color: hidRow.badge[1]
                            Text {
                                id: hidBadge
                                anchors.centerIn: parent
                                text: hidRow.badge[0]
                                color: hidRow.badge[1]
                                font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                            }
                        }
                        SSwitch {
                            t: pal
                            anchors.verticalCenter: parent.verticalCenter
                            enabled: hidRow.on || hidRow.st !== "unavailable"
                            opacity: enabled ? 1 : 0.4
                            checked: hidRow.on
                            onToggled: v => { if (root.bar) root.bar.iphoneControl = v; }
                        }
                    }
                }
                SRow {
                    visible: hidRow.on
                    t: pal; title: I18n.tr("Take Control"); subtitle: I18n.tr("Super+Ctrl+I \u2013 Ctrl+Alt+Esc gives mouse and keyboard back")
                    Row {
                        spacing: 8
                        SButton { t: pal; text: I18n.tr("Pair New iPhone"); enabled: hidRow.st === "running"; opacity: enabled ? 1 : 0.4; onClicked: root.bar.hidSignal("pair") }
                        SButton { t: pal; text: I18n.tr("Control iPhone"); enabled: hidRow.connected; opacity: enabled ? 1 : 0.4; onClicked: root.bar.hidSignal("capture") }
                    }
                }
                Timer {
                    interval: 2000; repeat: true
                    running: hidRow.on && prefsWindow.visible
                    onTriggered: if (root.bar) root.bar.hidRefresh()
                }
            }
            SLabel { t: pal; text: I18n.tr("Once: on the iPhone turn on Settings \u203a Accessibility \u203a Touch \u203a AssistiveTouch, then pair under Settings \u203a Bluetooth and type the code shown here. Super+Ctrl+I hands mouse and keyboard to the iPhone; Ctrl+Alt+Esc always gives them back.") }
        }
    }

    // ── System Software Update ──
    Component {
        id: paneSysUpdate
        Column {
            id: updPaneCol
            spacing: 10
            property var info: ({ count: 0, sample: [] })
            property bool checking: false
            property string checkError: ""
            property int lastExitCode: 0
            Component.onCompleted: checkNow()
            function checkNow() {
                if (!updProc.running) {
                    checkError = "";
                    lastExitCode = 0;
                    checking = true;
                    updProc.running = true;
                }
            }
            Process {
                id: updProc
                command: ["sh", "-c",
                    "if command -v checkupdates >/dev/null 2>&1; then " +
                        "out=$(checkupdates 2>&1); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then printf '%s\\n' \"$out\"; exit 0; " +
                        "elif [ \"$rc\" -eq 2 ]; then exit 0; " +
                        "else printf '%s\\n' \"$out\" >&2; exit 1; fi; " +
                    "elif command -v pacman >/dev/null 2>&1; then " +
                        "err=$(mktemp) || exit 1; out=$(pacman -Qu 2>\"$err\"); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then rm -f \"$err\"; printf '%s\\n' \"$out\"; exit 0; " +
                        "elif [ \"$rc\" -eq 1 ] && [ ! -s \"$err\" ]; then rm -f \"$err\"; exit 0; " +
                        "else cat \"$err\" >&2; rm -f \"$err\"; exit 1; fi; " +
                    "elif command -v apt >/dev/null 2>&1; then " +
                        "out=$(apt list --upgradable 2>/dev/null); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then printf '%s\\n' \"$out\" | tail -n +2; exit 0; else exit 1; fi; " +
                    "elif command -v dnf >/dev/null 2>&1; then " +
                        "out=$(dnf check-update -q 2>&1); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then exit 0; elif [ \"$rc\" -eq 100 ]; then printf '%s\\n' \"$out\"; exit 0; " +
                        "else printf '%s\\n' \"$out\" >&2; exit 1; fi; " +
                    "else echo 'No supported package manager found' >&2; exit 2; fi"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        if (updPaneCol.lastExitCode === 0) {
                            updPaneCol.info = SysPanes.parseUpdatesCount(text);
                        }
                    }
                }
                onExited: (code, status) => {
                    updPaneCol.lastExitCode = code;
                    updPaneCol.checking = false;
                    if (code === 0) {
                        updPaneCol.checkError = "";
                    } else {
                        updPaneCol.info = { count: 0, sample: [] };
                        updPaneCol.checkError = code === 2
                            ? I18n.tr("No supported package manager found")
                            : I18n.tr("Couldn't check for updates");
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("System Packages")
                    subtitle: updPaneCol.checking ? I18n.tr("Checking for updates\u2026")
                              : (updPaneCol.checkError !== "" ? updPaneCol.checkError
                              : (updPaneCol.info.count > 0 ? (updPaneCol.info.count + " " + I18n.tr("updates available")) : I18n.tr("Your system is up to date")))
                    Row {
                        spacing: 6
                        SButton { t: pal; text: I18n.tr("Check Again"); onClicked: updPaneCol.checkNow() }
                        SButton {
                            t: pal; text: I18n.tr("Update Now")
                            onClicked: root.openTerminalCommand("if command -v yay >/dev/null 2>&1; then yay -Syu; elif command -v pacman >/dev/null 2>&1; then sudo pacman -Syu; elif command -v apt >/dev/null 2>&1; then sudo apt update && sudo apt upgrade; elif command -v dnf >/dev/null 2>&1; then sudo dnf upgrade; fi")
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("MacShell Updates")
                    subtitle: I18n.tr("Check or update MacShell in About")
                    SButton { t: pal; text: I18n.tr("Open About"); onClicked: root.openPrefs("about") }
                }
            }
        }
    }

    // ── About ──

    // ═════════ macOS-style panes linked to the shell ═════════

    // ── Wi-Fi ──
    Component {
        id: paneWifi
        Column {
            id: wifiPane
            spacing: 10
            property string ethInfo: ""
            Component.onCompleted: { if (root.bar) root.bar.scanWifi(); ethProc.running = true; }
            Timer { interval: 4000; repeat: true; running: prefsWindow.visible && prefsWindow.panes[prefsWindow.cur].id === "wifi"; onTriggered: if (!ethProc.running) ethProc.running = true }
            Process {
                id: ethProc
                command: ["sh", "-c", "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION dev 2>/dev/null | awk -F: '$2==\"ethernet\"' | head -1 | while IFS=: read -r d t st c; do ip=$(ip -4 -o addr show \"$d\" 2>/dev/null | awk '{print $4}' | head -1); sp=$(cat /sys/class/net/$d/speed 2>/dev/null); printf '%s\t%s\t%s\t%s\t%s' \"$d\" \"$st\" \"$c\" \"$ip\" \"$sp\"; done"]
                stdout: StdioCollector { onStreamFinished: wifiPane.ethInfo = text.trim() }
            }
            readonly property var eth: { var f = ethInfo.split("\t"); return f.length >= 2 ? { dev: f[0], up: f[1].indexOf("connected") === 0, con: f[2] || "", ip: f[3] || "", speed: f[4] || "" } : null; }
            // Ethernet first: it's what you're actually online through when it's plugged in
            SCard {
                t: pal
                visible: wifiPane.eth !== null
                SRow {
                    t: pal; title: I18n.tr("Ethernet")
                    subtitle: !wifiPane.eth ? "" : (wifiPane.eth.up
                              ? I18n.tr("Connected") + (wifiPane.eth.ip !== "" ? " · " + wifiPane.eth.ip : "") + (parseInt(wifiPane.eth.speed) > 0 ? " · " + wifiPane.eth.speed + I18n.tr(" Mb/s") : "")
                              : I18n.tr("Cable unplugged"))
                    Row {
                        spacing: 8
                        WGlyph { width: 18; height: 18; kind: "ethernet"; color: pal.text; anchors.verticalCenter: parent.verticalCenter }
                        Rectangle { width: 10; height: 10; radius: 5; anchors.verticalCenter: parent.verticalCenter; color: wifiPane.eth && wifiPane.eth.up ? "#30D158" : pal.text3 }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Wi-Fi")
                    subtitle: !root.bar ? "" : (!root.bar.wifiOn ? I18n.tr("Off") : (root.bar.wifiSsid !== "" ? I18n.tr("Connected to ") + root.bar.wifiSsid : I18n.tr("Not connected")))
                    SSwitch { t: pal; checked: root.bar ? root.bar.wifiOn : false; onToggled: v => { if (root.bar && root.bar.wifiOn !== v) root.bar.toggleWifi(); } }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Known Networks & Other Networks"); visible: root.bar && root.bar.wifiOn }
            SCard {
                t: pal
                visible: root.bar && root.bar.wifiOn
                Repeater {
                    model: root.bar ? root.bar.wifiNets : []
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.ssid + (modelData.inUse ? "  ✓" : "")
                        subtitle: (modelData.secure ? I18n.tr("Secured") : I18n.tr("Open")) + (modelData.saved ? I18n.tr(" · Saved") : "") + " · " + modelData.signal + "%"
                        SButton {
                            t: pal
                            text: modelData.inUse ? I18n.tr("Connected") : (modelData.saved || !modelData.secure ? I18n.tr("Connect") : I18n.tr("Join…"))
                            onClicked: {
                                if (modelData.inUse) return;
                                if (modelData.saved || !modelData.secure) root.bar.connectWifi(modelData.ssid, "");
                                else { prefsWindow.visible = false; root.bar.wifiJoin ? root.bar.wifiJoin(modelData.ssid) : null; }
                            }
                        }
                    }
                }
            }
            Row {
                spacing: 8
                SButton { t: pal; text: I18n.tr("Scan Again"); onClicked: if (root.bar) root.bar.scanWifi() }
            }
        }
    }

    // ── Bluetooth ── (uses the Menu Bar's Bluetooth backend, so pairing, scanning and errors behave like the Control Center)
    Component {
        id: paneBt
        Column {
            id: btPane
            spacing: 10
            readonly property var bar: root.bar
            readonly property var allDevs: bar ? bar.btDevices : []
            readonly property var myDevs: allDevs.filter(function (d) { return d.paired || d.connected; })
            readonly property var nearby: allDevs.filter(function (d) { return !d.paired && !d.connected; })
            Component.onCompleted: { if (bar) bar.scanBt(); }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Bluetooth")
                    subtitle: root.bar && root.bar.btOn ? I18n.tr("This computer is discoverable as \"") + root.userName + "\"" : I18n.tr("Off")
                    SSwitch { t: pal; checked: root.bar ? root.bar.btOn : false; onToggled: v => { if (root.bar && root.bar.btOn !== v) root.bar.toggleBt(); } }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("My Devices"); visible: btPane.myDevs.length > 0 }
            SCard {
                t: pal
                visible: btPane.myDevs.length > 0
                Repeater {
                    model: btPane.myDevs
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.name
                        subtitle: (root.bar && root.bar.btBusy === modelData.mac ? (modelData.connected ? I18n.tr("Disconnecting\u2026") : I18n.tr("Connecting\u2026"))
                                   : (modelData.connected ? "Connected" : "Not Connected")) + (modelData.bat !== "" ? " \u00B7 " + modelData.bat + "%" : "")
                        SButton {
                            t: pal; text: modelData.connected ? I18n.tr("Disconnect") : I18n.tr("Connect")
                            enabled: !(root.bar && root.bar.btBusy !== "")
                            onClicked: { if (root.bar) root.bar.connectBt(modelData.mac, modelData.connected); }
                        }
                    }
                }
            }
            SLabel { t: pal; header: true; text: (root.bar && root.bar.btScanning) ? I18n.tr("Nearby Devices \u2014 searching\u2026") : I18n.tr("Nearby Devices"); visible: root.bar && root.bar.btOn }
            SCard {
                t: pal
                visible: root.bar && root.bar.btOn
                Repeater {
                    model: btPane.nearby
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.name
                        subtitle: root.bar && root.bar.btBusy === modelData.mac ? I18n.tr("Pairing\u2026") : I18n.tr("Not paired")
                        SButton {
                            t: pal; text: I18n.tr("Connect")
                            enabled: !(root.bar && root.bar.btBusy !== "")
                            onClicked: { if (root.bar) root.bar.connectBt(modelData.mac, false); }
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: btPane.nearby.length === 0
                    title: root.bar && root.bar.btScanning ? I18n.tr("Searching for devices\u2026") : I18n.tr("No new devices found")
                    subtitle: I18n.tr("Put the device in pairing mode, then scan again")
                    SButton { t: pal; text: I18n.tr("Scan Again"); enabled: !(root.bar && root.bar.btScanning); onClicked: { if (root.bar) root.bar.scanBt(); } }
                }
            }
            SLabel { t: pal; text: root.bar ? root.bar.btError : ""; visible: root.bar && root.bar.btError !== "" }
        }
    }

    // ── Network ──
    Component {
        id: paneNetwork
        Column {
            id: netPane
            spacing: 10
            property var devs: []
            Component.onCompleted: netProc.running = true
            Timer { interval: 4000; repeat: true; running: prefsWindow.visible && prefsWindow.panes[prefsWindow.cur].id === "network"; onTriggered: if (!netProc.running) netProc.running = true }
            Process {
                id: netProc
                command: ["sh", "-c", "nmcli -t -f DEVICE,TYPE,STATE,CONNECTION dev 2>/dev/null | grep -vE ':(loopback|wifi-p2p|bridge):' | while IFS=: read -r d t s c; do ip=$(ip -4 -o addr show \"$d\" 2>/dev/null | awk '{print $4}' | head -1); printf '%s\\t%s\\t%s\\t%s\\t%s\\n' \"$d\" \"$t\" \"$s\" \"$c\" \"$ip\"; done"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var out = [], l = text.split("\n");
                        for (var i = 0; i < l.length; i++) { var f = l[i].split("\t"); if (f.length >= 3 && f[0] !== "") out.push({ dev: f[0], type: f[1], state: f[2], con: f[3] || "", ip: f[4] || "" }); }
                        netPane.devs = out;
                    }
                }
            }
            SCard {
                t: pal
                Repeater {
                    model: netPane.devs
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        readonly property bool up: modelData.state.indexOf("connected") === 0
                        title: ({ ethernet: I18n.tr("Ethernet"), wifi: I18n.tr("Wi-Fi"), tun: modelData.dev === "tailscale0" ? I18n.tr("Tailscale") : I18n.tr("VPN") })[modelData.type] || modelData.dev
                        subtitle: (up ? I18n.tr("Connected") : I18n.tr("Not Connected")) + (modelData.con !== "" ? " · " + modelData.con : "") + (modelData.ip !== "" ? " · " + modelData.ip : "")
                        Rectangle { width: 10; height: 10; radius: 5; color: parent.up ? "#30D158" : pal.text3 }
                    }
                }
            }
        }
    }

    // ── Battery ──
    Component {
        id: paneBattery
        Column {
            id: batPane
            spacing: 10
            readonly property var dev: UPower.displayDevice
            readonly property real pct: dev ? Math.round(dev.percentage <= 1 ? dev.percentage * 100 : dev.percentage) : 0
            readonly property bool charging: dev && (dev.state === UPowerDeviceState.Charging || dev.state === UPowerDeviceState.FullyCharged)
            // read and set through power-profiles-daemon (Quickshell PowerProfiles), so the battery popover's Low Power switch and
            // this control always show the same profile
            readonly property var profiles: [PowerProfile.PowerSaver, PowerProfile.Balanced, PowerProfile.Performance]
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Battery Level")
                    subtitle: batPane.charging ? I18n.tr("Charging") : (batPane.dev && batPane.dev.timeToEmpty > 0 ? Math.floor(batPane.dev.timeToEmpty / 3600) + " h " + Math.round(batPane.dev.timeToEmpty % 3600 / 60) + I18n.tr(" min remaining") : I18n.tr("On battery"))
                    Row {
                        spacing: 8
                        Rectangle {
                            width: 120; height: 10; radius: 5; color: pal.track; anchors.verticalCenter: parent.verticalCenter
                            Rectangle { width: parent.width * batPane.pct / 100; height: parent.height; radius: 5; color: batPane.pct <= 20 && !batPane.charging ? "#FF453A" : "#30D158" }
                        }
                        Text { text: batPane.pct + "%"; color: pal.text; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Energy Mode")
                    subtitle: I18n.tr("Power profile used by the system")
                    SSegmented {
                        t: pal; model: ["Low Power", "Automatic", "High Power"]; segWidth: 84
                        current: batPane.profiles.indexOf(PowerProfiles.profile)
                        onPicked: i => { if (i === 0 && root.bar) root.bar.setLowPower(true); else PowerProfiles.profile = batPane.profiles[i]; }
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Game Mode") }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Game Mode")
                    subtitle: I18n.tr("Turns off blur, shadows, animations and Liquid Glass, pauses an animated wallpaper and uses the performance power profile. Everything comes back when it turns off.")
                    SSwitch { t: pal; checked: root.bar ? root.bar.gamingMode : false; onToggled: v => { if (root.bar) root.bar.gamingMode = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Turn on automatically for fullscreen games")
                    subtitle: root.bar && root.bar.gamingAutoActive ? I18n.tr("On now: a game is fullscreen") : I18n.tr("Steam, Sober (Roblox), Minecraft, Lutris, Heroic and Windows games")
                    SSwitch { t: pal; checked: root.bar ? root.bar.gamingAuto : true; onToggled: v => { if (root.bar) root.bar.gamingAuto = v; } }
                }
            }
        }
    }

    // ── Control Center ──
    Component {
        id: paneCC
        Column {
            spacing: 10
            SLabel { t: pal; text: I18n.tr("Choose which controls appear in Control Center. You can also drag them around and resize them with the corner knob in Control Center → Edit Controls.") }
            SCard {
                t: pal
                Repeater {
                    model: root.bar ? root.bar.ccCatalog : []
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: I18n.tr(modelData.label)
                        SSwitch {
                            t: pal
                            checked: root.bar ? root.bar.ccControls.indexOf(modelData.id) >= 0 : false
                            onToggled: v => {
                                if (!root.bar) return;
                                var cl = root.bar.ccControls.filter(function (x) { return x !== modelData.id; });
                                if (v) cl.push(modelData.id);
                                root.bar.ccControls = cl;
                            }
                        }
                    }
                }
            }
        }
    }

    // ── Desktop & Dock = Dock + Dock Behavior ──
    Component {
        id: paneDesktopDock
        Column {
            spacing: 18
            Loader { width: parent.width; sourceComponent: paneDock }
            SLabel { t: pal; header: true; text: I18n.tr("Desktop") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Desktop Icons")
                    subtitle: I18n.tr("Show files, folders, images and .desktop app shortcuts. Icons automatically avoid desktop widgets.")
                    SSwitch { t: pal; checked: root.desktopIcons; onToggled: v => root.desktopIcons = v }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Icon Size")
                    subtitle: I18n.tr("Desktop icon size (") + root.desktopIconSize + " px)"
                    SSlider {
                        t: pal; from: 32; to: 128; stepSize: 2
                        value: root.desktopIconSize
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        resetValue: 48
                        onMoved: v => root.desktopIconSize = Math.round(v / 2) * 2
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Window Switcher (Alt + Tab)") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Style")
                    subtitle: I18n.tr("Liquid Glass refracts what's behind it, Frosted blurs it, Opaque is a solid panel")
                    SSegmented {
                        t: pal
                        model: ["Liquid Glass", "Frosted", "Opaque"]
                        segWidth: 92
                        current: Math.max(0, ["glass", "frosted", "opaque"].indexOf(root.bar ? root.bar.switcherStyle : "glass"))
                        onPicked: i => { if (root.bar) root.bar.switcherStyle = ["glass", "frosted", "opaque"][i]; }
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Behavior") }
            Loader { width: parent.width; sourceComponent: paneBehavior }
        }
    }

    // ── Widgets ──
    Component {
        id: paneWidgets
        Column {
            id: wgPane
            spacing: 10
            readonly property var wdg: root.hub ? root.hub.widgets : null
            readonly property int total: (wdg && wdg.rev >= 0) ? wdg.widgetCount : 0
            readonly property bool editing: wdg ? wdg.editing : false
            // every widget type with its styles ([key, label]); the add list and the placed rows' style picker share it
            readonly property var widgetTypes: [
                { type: "weather",  name: I18n.tr("Weather"),  hint: I18n.tr("Current conditions, hourly and daily forecast"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "calendar", name: I18n.tr("Calendar"), hint: I18n.tr("Today's date and the month"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "clock",    name: I18n.tr("Clock"),    hint: I18n.tr("Analog clock face"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["light", I18n.tr("Light")], ["dark", I18n.tr("Dark")]] },
                { type: "player",   name: I18n.tr("Player"),   hint: I18n.tr("Now Playing with controls and lyrics"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["light", I18n.tr("Light")], ["dark", I18n.tr("Dark")]] },
                { type: "image",    name: I18n.tr("Image"),    hint: I18n.tr("Your own picture (you choose the file)"), styles: [["normal", I18n.tr("Photo")]] },
                { type: "gif",      name: I18n.tr("GIF"),      hint: I18n.tr("Animated GIF or WebP loop"), styles: [["normal", I18n.tr("Loop")]] },
                { type: "sysmon",    name: I18n.tr("System Monitor"), hint: I18n.tr("Live CPU, RAM, Disk, Thermal and Network"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "reminders", name: I18n.tr("Reminders"),      hint: I18n.tr("To-do list and checklist"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "batteries", name: I18n.tr("Batteries"),      hint: I18n.tr("Laptop and Bluetooth device battery levels"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "notes",     name: I18n.tr("Notes"),          hint: I18n.tr("Quick notes from ~/.config/macwidgets/notes.md"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "photos",    name: I18n.tr("Photos"),         hint: I18n.tr("Featured pictures from ~/Pictures"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "alarms",    name: I18n.tr("Alarms"),         hint: I18n.tr("Alarms, active timer and stopwatch"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
                { type: "stocks",    name: I18n.tr("Stocks"),         hint: I18n.tr("Watchlist quotes and sparklines"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] }
            ]
            function stylesOf(type) {
                for (var i = 0; i < widgetTypes.length; i++) if (widgetTypes[i].type === type) return widgetTypes[i].styles;
                return [];
            }
            function removeAll() {
                if (!wdg) return;
                var ids = [];
                for (var i = 0; i < wdg.model.count; i++) ids.push(wdg.model.get(i).wid);
                for (var k = 0; k < ids.length; k++) wdg.removeWidget(ids[k]);
            }
            function removeOne(type) {
                if (!wdg) return;
                for (var i = wdg.model.count - 1; i >= 0; i--)
                    if (wdg.model.get(i).wtype === type) { wdg.removeWidget(wdg.model.get(i).wid); return; }
            }

            // ── Layout ──
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Arrange widgets")
                    subtitle: wgPane.editing
                              ? I18n.tr("Editing is on: drag a widget to move it, drag the knob on its corner to resize it, use the \u2212 badge to remove it, then click Stop Editing.")
                              : I18n.tr("Drag a widget to move it (it snaps to the grid). Use the \u2212 badge on a widget to remove it.")
                    SButton {
                        t: pal
                        text: wgPane.editing ? I18n.tr("Stop Editing") : I18n.tr("Edit on Desktop")
                        onClicked: { if (wgPane.wdg) wgPane.wdg.editing = !wgPane.wdg.editing; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Widget size")
                    subtitle: I18n.tr("Makes every desktop widget smaller or larger (") + Math.round((wgPane.wdg ? wgPane.wdg.widgetScale : 1) * 100) + "%)"
                    SSlider {
                        t: pal
                        from: 0.6; to: 1.5; stepSize: 0.05
                        value: wgPane.wdg ? wgPane.wdg.widgetScale : 1
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        resetValue: 1.0
                        onMoved: v => { if (wgPane.wdg) wgPane.wdg.widgetScale = Math.round(v * 100) / 100; }
                    }
                }
            }

            // ── Add ──
            // One tidy block per widget: name + hint on top, then   Style · Size · Add   on one line that wraps on a narrow window.
            SLabel { t: pal; header: true; text: I18n.tr("Add a Widget") }
            SCard {
                t: pal
                Repeater {
                    model: wgPane.widgetTypes
                    delegate: Item {
                        id: addRow
                        required property var modelData
                        required property int index
                        property int styleIdx: 0
                        property int sizeIdx: 1
                        readonly property var sizeKeys: ["small", "medium", "large"]
                        readonly property int onDesktop: (wgPane.wdg && wgPane.wdg.rev >= 0) ? wgPane.wdg.count(modelData.type) : 0
                        width: parent ? parent.width : 0
                        height: 12 + head.height + 10 + ctl.height + 14

                        Rectangle { visible: addRow.index > 0; x: 14; width: parent.width - 14; height: 1; color: pal.sep }

                        // name, hint and how many are already on the desktop
                        Item {
                            id: head
                            x: 14; y: 12
                            width: parent.width - 28
                            height: Math.max(nameCol.height, badge.height)
                            Column {
                                id: nameCol
                                width: parent.width - badge.width - 12
                                spacing: 2
                                Text { width: parent.width; text: addRow.modelData.name; elide: Text.ElideRight; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                                Text { width: parent.width; text: addRow.modelData.hint; wrapMode: Text.WordWrap; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12 }
                            }
                            Row {
                                id: badge
                                anchors.right: parent.right
                                anchors.top: parent.top
                                spacing: 8
                                visible: addRow.onDesktop > 0
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: addRow.onDesktop + I18n.tr(" on desktop")
                                    color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                }
                                SButton { t: pal; text: "\u2212"; onClicked: wgPane.removeOne(addRow.modelData.type) }
                            }
                        }

                        // style · size · add
                        Flow {
                            id: ctl
                            x: 14; y: 12 + head.height + 10
                            width: parent.width - 28
                            spacing: 10
                            SSegmented {
                                t: pal
                                visible: addRow.modelData.styles.length > 1
                                model: addRow.modelData.styles.map(function (s) { return s[1]; })
                                segWidth: 88
                                current: addRow.styleIdx
                                onPicked: i => addRow.styleIdx = i
                            }
                            SSegmented {
                                t: pal
                                model: [I18n.tr("Small"), I18n.tr("Medium"), I18n.tr("Large")]
                                segWidth: 64
                                current: addRow.sizeIdx
                                onPicked: i => addRow.sizeIdx = i
                            }
                            SButton {
                                t: pal
                                text: "+ " + I18n.tr("Add")
                                onClicked: {
                                    if (!wgPane.wdg) return;
                                    var sz = addRow.sizeKeys[addRow.sizeIdx];
                                    if (addRow.modelData.type === "image") wgPane.wdg.pickImage("", sz);
                                    else if (addRow.modelData.type === "gif") wgPane.wdg.pickGif("", sz);
                                    else wgPane.wdg.addWidget(addRow.modelData.type, addRow.modelData.styles[addRow.styleIdx][0], sz);
                                }
                            }
                        }
                    }
                }
            }
            SLabel {
                t: pal
                visible: wgPane.wdg && wgPane.wdg.pickError !== ""
                text: wgPane.wdg ? wgPane.wdg.pickError : ""
                color: pal.danger
            }
            SLabel {
                t: pal
                text: I18n.tr("Image widgets open a file picker (needs zenity, kdialog or yad). To change a picture later, use Edit on Desktop and press Choose Image on the widget.")
            }

            // ── On the desktop now ──
            SLabel { t: pal; header: true; text: I18n.tr("On Your Desktop") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    visible: wgPane.total === 0
                    title: I18n.tr("No widgets yet")
                    subtitle: I18n.tr("Add one above and it appears on the desktop.")
                }
                Repeater {
                    model: wgPane.wdg ? wgPane.wdg.model : null
                    delegate: SRow {
                        id: placedRow
                        required property string wid
                        required property string wtype
                        required property string wstyle
                        required property string wsize
                        t: pal
                        title: (wgPane.wdg ? (wgPane.wdg.typeNames[wtype] || wtype) : wtype)
                        subtitle: (wgPane.wdg ? (wgPane.wdg.sizeNames[wsize] || wsize) : wsize) + "  \u00B7  " + (wgPane.wdg ? (wgPane.wdg.styleNames[wstyle] || wstyle) : wstyle)
                        readonly property var styles: wgPane.stylesOf(wtype)
                        Row {
                            spacing: 10
                            SSegmented {
                                anchors.verticalCenter: parent.verticalCenter
                                t: pal
                                visible: placedRow.styles.length > 1
                                model: placedRow.styles.map(function (s) { return s[1]; })
                                segWidth: 88
                                current: Math.max(0, placedRow.styles.findIndex(function (s) { return s[0] === placedRow.wstyle; }))
                                onPicked: i => { if (wgPane.wdg) wgPane.wdg.setStyle(placedRow.wid, placedRow.styles[i][0]); }
                            }
                            SButton { t: pal; text: I18n.tr("Remove"); onClicked: { if (wgPane.wdg) wgPane.wdg.removeWidget(placedRow.wid); } }
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: wgPane.total > 1
                    title: I18n.tr("Remove all widgets")
                    SButton { t: pal; text: I18n.tr("Remove All"); onClicked: wgPane.removeAll() }
                }
            }

            // ── Weather ──
            SLabel { t: pal; header: true; text: I18n.tr("Weather") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Temperature unit")
                    subtitle: I18n.tr("Used by the Weather widget")
                    SSegmented {
                        t: pal
                        model: ["\u00B0C", "\u00B0F"]
                        segWidth: 56
                        current: wgPane.wdg && wgPane.wdg.tempUnit === "F" ? 1 : 0
                        onPicked: i => { if (wgPane.wdg) wgPane.wdg.tempUnit = (i === 1 ? "F" : "C"); }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Location")
                    subtitle: I18n.tr("Automatic uses your IP address; or type a city name")
                    SSegmented {
                        t: pal
                        model: ["Automatic", "City"]
                        segWidth: 80
                        current: wgPane.wdg && wgPane.wdg.locMode === "city" ? 1 : 0
                        onPicked: i => { if (wgPane.wdg) wgPane.wdg.locMode = (i === 1 ? "city" : "auto"); }
                    }
                }
                SRow {
                    t: pal
                    visible: wgPane.wdg && wgPane.wdg.locMode === "city"
                    title: I18n.tr("City")
                    subtitle: I18n.tr("For example: Riyadh, Dubai, London")
                    Rectangle {
                        width: 210; height: 26; radius: 6
                        color: pal.ctrl
                        border.width: 1
                        border.color: pal.cardBorder
                        TextInput {
                            anchors.fill: parent
                            anchors.leftMargin: 8; anchors.rightMargin: 8
                            verticalAlignment: TextInput.AlignVCenter
                            clip: true
                            selectByMouse: true
                            color: pal.text
                            selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                            text: wgPane.wdg ? wgPane.wdg.cityName : ""
                            onEditingFinished: { if (wgPane.wdg) wgPane.wdg.cityName = text; }
                        }
                    }
                }
            }
        }
    }

    // ── Displays ──
    Component {
        id: paneDisplays
        Column {
            id: dispPane
            spacing: 10
            // Editable draft of the arrangement; nothing reaches Hyprland until "Apply".
            property var draft: ({})
            property bool draftReady: false
            property string selected: ""
            property var guides: []
            readonly property var selectedMonitor: {
                for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === selected) return root.monList[i];
                return root.monList.length > 0 ? root.monList[0] : null;
            }
            readonly property var selectedEntry: selectedMonitor ? entryOf(selectedMonitor.name) : ({ enabled: true, mode: "", position: "auto", scale: 1, transform: 0, vrr: 0 })

            Component.onCompleted: { root.refreshMons(); initDraft(); }
            Connections {
                target: root
                function onMonListChanged() {
                    if (!dispPane.draftReady) dispPane.initDraft();
                    else dispPane.mergeNewMonitors();
                }
            }
            function mergeNewMonitors() {
                if (root.monList.length === 0) return;
                var live = root.monitorLayout(), added = false, o = {}, occupied = [];
                for (var k in draft) {
                    o[k] = draft[k];
                    occupied.push(rectOf2(k, draft[k]));
                }
                var right = 0;
                for (var i = 0; i < occupied.length; i++) right = Math.max(right, occupied[i].x + occupied[i].w);
                for (var m = 0; m < root.monList.length; m++) {
                    var nm = root.monList[m].name;
                    if (o[nm] !== undefined) continue;
                    var entry = live[nm] || { enabled: true, mode: "", position: right + "x0", scale: 1, transform: 0, vrr: 0 };
                    var r = rectOf2(nm, entry), clash = false;
                    for (var j = 0; j < occupied.length; j++) if (DisplayLayout.rectsOverlap(r, occupied[j])) clash = true;
                    if (clash) { entry = { enabled: entry.enabled, mode: entry.mode, position: right + "x0", scale: entry.scale, transform: entry.transform, vrr: entry.vrr }; r = rectOf2(nm, entry); }
                    o[nm] = entry;
                    occupied.push(r);
                    right = Math.max(right, r.x + r.w);
                    added = true;
                }
                if (added) draft = o;
            }

            function posOf(entry) {
                var m = /^(-?\d+)x(-?\d+)$/.exec(entry && entry.position ? entry.position : "");
                return m ? { x: parseInt(m[1]), y: parseInt(m[2]) } : { x: 0, y: 0 };
            }
            function entryOf(name) {
                return draft[name] || { enabled: true, mode: "", position: "auto", scale: 1, transform: 0, vrr: 0 };
            }
            function setEntry(name, patch) {
                var o = {};
                for (var k in draft) o[k] = draft[k];
                var e = entryOf(name), merged = {};
                for (var f in e) merged[f] = e[f];
                for (var g in patch) merged[g] = patch[g];
                o[name] = merged;
                draft = o;
            }
            function rectOf(m) {
                var e = entryOf(m.name), p = posOf(e);
                var sz = DisplayLayout.logicalSize({ width: m.width, height: m.height, scale: e.scale, transform: e.transform, availableModes: m.availableModes });
                return { name: m.name, x: p.x, y: p.y, w: Math.max(1, sz.w), h: Math.max(1, sz.h) };
            }
            function allRects() {
                var out = [];
                for (var i = 0; i < root.monList.length; i++) out.push(rectOf(root.monList[i]));
                return out;
            }
            function initDraft() {
                if (root.monList.length === 0) return;
                var live = root.monitorLayout(), o = {}, occupied = [];
                // Enabled displays keep their real place; a disabled one that would stack on top of another
                // (Hyprland reports 0x0 for powered-off outputs) is laid out to the right so it stays visible.
                for (var k in live) {
                    if (live[k].enabled) { o[k] = live[k]; occupied.push(rectOf2(k, live[k])); }
                }
                var right = 0;
                for (var i = 0; i < occupied.length; i++) right = Math.max(right, occupied[i].x + occupied[i].w);
                for (var n in live) {
                    if (live[n].enabled) continue;
                    var r = rectOf2(n, live[n]), clash = false;
                    for (var j = 0; j < occupied.length; j++) if (DisplayLayout.rectsOverlap(r, occupied[j])) clash = true;
                    if (clash) { live[n].position = right + "x0"; right += r.w; }
                    o[n] = live[n];
                    occupied.push(rectOf2(n, live[n]));
                }
                draft = o;
                draftReady = true;
                if (selected === "") selected = root.monList[0].name;
            }
            function rectOf2(name, e) {
                var m = null;
                for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === name) m = root.monList[i];
                if (!m) return { name: name, x: 0, y: 0, w: 1, h: 1 };
                var p = posOf(e);
                var sz = DisplayLayout.logicalSize({ width: m.width, height: m.height, scale: e.scale, transform: e.transform, availableModes: m.availableModes });
                return { name: name, x: p.x, y: p.y, w: Math.max(1, sz.w), h: Math.max(1, sz.h) };
            }
            function draftLayout() {
                var o = {};
                for (var k in draft) {
                    var e = draft[k];
                    o[k] = { enabled: e.enabled, mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, vrr: e.vrr };
                }
                return o;
            }
            function applyDraft() { root.stageArrangement(draftLayout(), root.barState(), root.dockState(), I18n.tr("Custom layout")); }
            function nudgeSelected(dx, dy) {
                if (!selectedMonitor) return;
                var p = posOf(entryOf(selectedMonitor.name));
                setEntry(selectedMonitor.name, { position: (p.x + dx) + "x" + (p.y + dy) });
            }

            // ── monitor canvas (macOS Displays arrangement) ──
            Rectangle {
                id: canvas
                width: parent.width; height: 250; radius: 12
                color: pal.dark ? "#111113" : "#ECECF0"
                border.width: 1; border.color: pal.cardBorder
                clip: true
                readonly property var rects: dispPane.allRects()
                readonly property var view: DisplayLayout.fitTransform(rects, width, height, 22)
                property int dragIndex: -1

                // dotted grid so the empty canvas reads as a workspace
                Canvas {
                    id: dispGridCanvas
                    anchors.fill: parent
                    property bool isDark: pal.dark
                    onIsDarkChanged: requestPaint()
                    onPaint: {
                        var c = getContext("2d"); c.reset();
                        c.fillStyle = isDark ? "rgba(255,255,255,0.055)" : "rgba(0,0,0,0.07)";
                        for (var x = 14; x < width; x += 18)
                            for (var y = 14; y < height; y += 18) c.fillRect(x, y, 1.5, 1.5);
                    }
                }
                // magnetic snap guides
                Repeater {
                    model: dispPane.guides
                    delegate: Rectangle {
                        required property var modelData
                        color: root.accent; opacity: 0.85
                        x: modelData.axis === "x" ? canvas.view.ox + modelData.at * canvas.view.scale : canvas.view.ox + modelData.from * canvas.view.scale
                        y: modelData.axis === "x" ? canvas.view.oy + modelData.from * canvas.view.scale : canvas.view.oy + modelData.at * canvas.view.scale
                        width: modelData.axis === "x" ? 1 : Math.max(1, (modelData.to - modelData.from) * canvas.view.scale)
                        height: modelData.axis === "x" ? Math.max(1, (modelData.to - modelData.from) * canvas.view.scale) : 1
                    }
                }
                Repeater {
                    model: root.monList
                    delegate: Rectangle {
                        id: monBox
                        required property var modelData
                        required property int index
                        readonly property var entry: dispPane.entryOf(modelData.name)
                        readonly property var monRect: dispPane.rectOf(modelData)
                        readonly property bool isMain: modelData.name === (root.monitorPrimary || root.monitor)
                        readonly property bool isSel: dispPane.selected === modelData.name
                        property bool dragging: false
                        property real dragX: 0
                        property real dragY: 0
                        x: dragging ? dragX : canvas.view.ox + monRect.x * canvas.view.scale
                        y: dragging ? dragY : canvas.view.oy + monRect.y * canvas.view.scale
                        width: Math.max(46, monRect.w * canvas.view.scale)
                        height: Math.max(34, monRect.h * canvas.view.scale)
                        radius: 8
                        color: entry.enabled ? (isSel ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.24) : (pal.dark ? "#26262B" : "#FFFFFF")) : Qt.rgba(pal.text.r, pal.text.g, pal.text.b, 0.06)
                        border.width: isSel ? 2 : 1
                        border.color: isSel ? root.accent : (entry.enabled ? pal.cardBorder : pal.text2)
                        opacity: entry.enabled ? 1 : 0.62
                        Behavior on color { ColorAnimation { duration: 140 } }

                        Column {
                            anchors.centerIn: parent
                            spacing: 2
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: monBox.width - 12; horizontalAlignment: Text.AlignHCenter
                                elide: Text.ElideRight
                                text: (monBox.modelData.description || monBox.modelData.name).replace(/\s*\(.*\)$/, "")
                                color: pal.text; font.family: pal.fam; font.pixelSize: Math.min(12, Math.max(9, monBox.height * 0.16)); font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: monBox.monRect.w + " × " + monBox.monRect.h
                                color: pal.text2; font.family: pal.fam; font.pixelSize: 10
                            }
                        }
                        Rectangle {
                            visible: monBox.isMain
                            anchors.top: parent.top; anchors.left: parent.left; anchors.margins: 4
                            width: 32; height: 14; radius: 7
                            color: root.accent
                            Text { anchors.centerIn: parent; text: I18n.tr("Main"); color: "white"; font.family: pal.fam; font.pixelSize: 9; font.weight: Font.DemiBold }
                        }
                        Rectangle {
                            visible: !monBox.entry.enabled
                            anchors.bottom: parent.bottom; anchors.right: parent.right; anchors.margins: 4
                            width: 26; height: 14; radius: 7
                            color: Qt.rgba(pal.text.r, pal.text.g, pal.text.b, 0.16)
                            Text { anchors.centerIn: parent; text: I18n.tr("Off"); color: pal.text2; font.family: pal.fam; font.pixelSize: 9 }
                        }
                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                            property real pX: 0
                            property real pY: 0
                            property real sX: 0
                            property real sY: 0
                            onPressed: {
                                dispPane.selected = monBox.modelData.name;
                                pX = mouseX; pY = mouseY; sX = monBox.x; sY = monBox.y;
                                monBox.dragX = monBox.x; monBox.dragY = monBox.y; monBox.dragging = true;
                            }
                            onPositionChanged: mouse => {
                                if (!pressed || !monBox.dragging) return;
                                monBox.dragX = sX + mouse.x - pX;
                                monBox.dragY = sY + mouse.y - pY;
                            }
                            onReleased: {
                                if (!monBox.dragging) return;
                                var lx = (monBox.dragX - canvas.view.ox) / canvas.view.scale;
                                var ly = (monBox.dragY - canvas.view.oy) / canvas.view.scale;
                                var others = [];
                                var all = dispPane.allRects();
                                for (var i = 0; i < all.length; i++) if (all[i].name !== monBox.modelData.name) others.push(all[i]);
                                var s = DisplayLayout.snapMove({ name: monBox.modelData.name, x: lx, y: ly, w: monBox.monRect.w, h: monBox.monRect.h }, others, DisplayLayout.SNAP_THRESHOLD);
                                dispPane.setEntry(monBox.modelData.name, { position: Math.round(s.x) + "x" + Math.round(s.y) });
                                dispPane.guides = s.guides;
                                guideClear.restart();
                                monBox.dragging = false;
                            }
                        }
                    }
                }
                Timer { id: guideClear; interval: 650; onTriggered: dispPane.guides = [] }
                Text {
                    anchors.bottom: parent.bottom; anchors.right: parent.right; anchors.margins: 10
                    visible: root.monList.length === 0
                    text: I18n.tr("No displays detected")
                    color: pal.text2; font.family: pal.fam; font.pixelSize: 12
                }
            }

            // ── profile bar ──
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Display profile")
                    subtitle: I18n.tr("Switch monitors plus the Menu Bar and Dock in one go")
                    Flow {
                        width: 340
                        spacing: 6
                        Repeater {
                            model: root.allProfiles()
                            delegate: Rectangle {
                                id: chip
                                required property var modelData
                                readonly property bool active: root.activeDisplayProfile() === modelData.id
                                width: chipLabel.implicitWidth + 24; height: 26; radius: 13
                                color: active ? root.accent : pal.ctrl
                                border.width: 1; border.color: active ? root.accent : pal.cardBorder
                                Behavior on color { ColorAnimation { duration: 140 } }
                                Text {
                                    id: chipLabel
                                    anchors.centerIn: parent
                                    text: chip.modelData.name
                                    color: chip.active ? "white" : pal.text
                                    font.family: pal.fam; font.pixelSize: 12; font.weight: chip.active ? Font.DemiBold : Font.Normal
                                }
                                MouseArea {
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.applyDisplayProfile(chip.modelData.id)
                                }
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Save current layout as profile")
                    subtitle: I18n.tr("Stores monitor positions, modes, scale, rotation, bar and dock state")
                    Row {
                        spacing: 8
                        SField { id: profileName; t: pal; width: 180; placeholder: I18n.tr("Profile name"); value: "" }
                        SButton {
                            t: pal; text: I18n.tr("Save")
                            onClicked: { if (root.saveCurrentAsProfile(profileName.value) !== "") profileName.value = ""; }
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: { var id = root.activeDisplayProfile(), p = root.findProfile(id); return !!p && !p.builtin; }
                    title: I18n.tr("Selected profile")
                    subtitle: I18n.tr("Rename or delete the active custom profile")
                    Row {
                        spacing: 8
                        SField { id: renameField; t: pal; width: 180; placeholder: I18n.tr("New name"); value: "" }
                        SButton {
                            t: pal; text: I18n.tr("Rename")
                            onClicked: { var id = root.activeDisplayProfile(); if (id !== "" && renameField.value !== "") { root.renameDisplayProfile(id, renameField.value); renameField.value = ""; } }
                        }
                        SButton {
                            t: pal; text: I18n.tr("Delete"); destructive: true
                            onClicked: root.deleteDisplayProfile(root.activeDisplayProfile())
                        }
                    }
                }
            }

            // ── keep / revert sheet (macOS: "Keep these display settings?") ──
            Rectangle {
                visible: root.pendingLayout !== null
                width: parent.width; height: 64; radius: 10
                color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.22)
                border.width: 1; border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.6)
                Text {
                    x: 14; anchors.verticalCenter: parent.verticalCenter
                    width: parent.width - 220; wrapMode: Text.WordWrap
                    text: (root.pendingLabel !== "" ? root.pendingLabel + ": " : "") + I18n.tr("Keep these display settings? Reverting in ") + root.revertLeft + " s."
                    color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                }
                Row {
                    anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                    spacing: 8
                    SButton { t: pal; text: I18n.tr("Revert"); onClicked: root.revertDisplayChanges() }
                    SButton { t: pal; text: I18n.tr("Keep Changes"); onClicked: root.keepDisplayChanges() }
                }
            }

            // ── selected monitor controls ──
            SCard {
                t: pal
                visible: dispPane.selectedMonitor !== null
                SRow {
                    t: pal
                    title: dispPane.selectedMonitor ? (dispPane.selectedMonitor.description || dispPane.selectedMonitor.name).replace(/\s*\(.*\)$/, "") : ""
                    subtitle: dispPane.selectedMonitor ? (dispPane.selectedMonitor.name + " · " + dispPane.selectedEntry.mode) : ""
                    SSwitch {
                        t: pal
                        checked: dispPane.selectedEntry.enabled
                        onToggled: v => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { enabled: v }); }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Resolution")
                    SPopUp {
                        t: pal
                        readonly property var res: DisplayLayout.resolutionsOf(dispPane.selectedMonitor ? (dispPane.selectedMonitor.availableModes || []) : [])
                        model: res.map(function (r) { return r.w + " × " + r.h; })
                        current: { var p = DisplayLayout.parseMode(dispPane.selectedEntry.mode); for (var i = 0; i < res.length; i++) if (p && res[i].w === p.w && res[i].h === p.h) return i; return 0; }
                        onPicked: i => {
                            if (!dispPane.selectedMonitor || !res[i]) return;
                            var p = DisplayLayout.parseMode(dispPane.selectedEntry.mode);
                            var m = DisplayLayout.bestMode(dispPane.selectedMonitor.availableModes || [], res[i].w, res[i].h, p ? p.hz : 60);
                            if (m) dispPane.setEntry(dispPane.selectedMonitor.name, { mode: DisplayLayout.modeString(m.w, m.h, m.hz) });
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Refresh rate")
                    SPopUp {
                        t: pal
                        readonly property var parsedMode: DisplayLayout.parseMode(dispPane.selectedEntry.mode)
                        readonly property var rates: DisplayLayout.ratesFor(dispPane.selectedMonitor ? (dispPane.selectedMonitor.availableModes || []) : [], parsedMode ? parsedMode.w : 0, parsedMode ? parsedMode.h : 0)
                        model: rates.map(function (h) { return h + " Hz"; })
                        current: { var cur = parsedMode ? Math.round(parsedMode.hz) : 0, i = rates.indexOf(cur); return i < 0 ? 0 : i; }
                        onPicked: i => {
                            if (!dispPane.selectedMonitor || !parsedMode || rates[i] === undefined) return;
                            dispPane.setEntry(dispPane.selectedMonitor.name, { mode: DisplayLayout.modeString(parsedMode.w, parsedMode.h, rates[i]) });
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Scale")
                    Row {
                        spacing: 6
                        SPopUp {
                            t: pal
                            width: 130
                            readonly property var opts: DisplayLayout.SCALES
                            model: opts.map(function (s) { return s.toFixed(2); }).concat([I18n.tr("Custom…")])
                            current: { var s = dispPane.selectedEntry.scale, i = opts.indexOf(s); return i < 0 ? opts.length : i; }
                            onPicked: i => {
                                if (!dispPane.selectedMonitor) return;
                                if (i < opts.length) dispPane.setEntry(dispPane.selectedMonitor.name, { scale: opts[i] });
                                else customScale.visible = true;
                            }
                        }
                        SField {
                            id: customScale
                            t: pal; width: 70; visible: false; placeholder: "1.30"
                            onCommitted: text => {
                                var v = parseFloat(text.replace(",", "."));
                                if (isFinite(v) && v > 0 && v <= 8 && dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { scale: v });
                                visible = false;
                            }
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Rotation")
                    SSegmented {
                        t: pal; segWidth: 56
                        model: ["0°", "90°", "180°", "270°"]
                        current: DisplayLayout.TRANSFORMS.indexOf(dispPane.selectedEntry.transform)
                        onPicked: i => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { transform: DisplayLayout.TRANSFORMS[i] }); }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Variable refresh rate")
                    subtitle: I18n.tr("VRR: lets the display follow the game's frame rate")
                    SSwitch {
                        t: pal
                        checked: dispPane.selectedEntry.vrr > 0
                        onToggled: v => { if (dispPane.selectedMonitor) dispPane.setEntry(dispPane.selectedMonitor.name, { vrr: v ? 1 : 0 }); }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("HDR")
                    subtitle: dispPane.selectedMonitor && dispPane.selectedMonitor.hdr ? I18n.tr("Supported by this display") : I18n.tr("This display does not report HDR support")
                    SSwitch {
                        t: pal
                        checked: !!(dispPane.selectedMonitor && dispPane.selectedMonitor.hdr)
                        enabled: false
                    }
                }
            }

            // ── arrangement actions ──
            Row {
                spacing: 8
                SButton { t: pal; text: I18n.tr("Apply"); onClicked: dispPane.applyDraft() }
                SButton { t: pal; text: I18n.tr("Re-arrange in a row"); onClicked: {
                    var row = DisplayLayout.autoArrange(root.monList);
                    for (var k in row) if (dispPane.draft[k]) dispPane.setEntry(k, { position: row[k].x + "x" + row[k].y });
                } }
                SButton { t: pal; text: I18n.tr("Reset"); onClicked: dispPane.initDraft() }
            }

            // ── main display + chrome ──
            SCard {
                t: pal
                visible: root.monList.length > 1
                SRow {
                    t: pal; title: I18n.tr("Main display")
                    subtitle: I18n.tr("The Dock, the lock screen controls and new widgets go here")
                    SSegmented {
                        t: pal
                        model: root.monList.map(function (m) { return m.name; })
                        segWidth: 96
                        current: { var p = root.monitorPrimary || root.monitor; for (var i = 0; i < root.monList.length; i++) if (root.monList[i].name === p) return i; return -1; }
                        onPicked: i => root.setPrimary(root.monList[i].name)
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Menu Bar")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barEnabled : true; onToggled: v => { if (root.bar) root.bar.barEnabled = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Menu Bar auto-hide")
                    subtitle: I18n.tr("Hides the bar until the pointer reaches the top edge")
                    SSwitch { t: pal; checked: root.bar ? root.bar.barAutoHide !== "never" : false; onToggled: v => { if (root.bar) root.bar.barAutoHide = v ? "always" : "never"; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Dock")
                    SSwitch { t: pal; checked: root.dockEnabled; onToggled: v => root.dockEnabled = v }
                }
                SRow {
                    t: pal; title: I18n.tr("Dock auto-hide")
                    SSwitch { t: pal; checked: root.hideMode !== "never"; onToggled: v => root.hideMode = v ? "smart" : "never" }
                }
            }

            // ── brightness & night shift ──
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Brightness")
                    SSlider { t: pal; resetValue: 0.5; value: root.bar ? root.bar.brightness : 0.5; onMoved: v => { if (root.bar) root.bar.setBrightness(v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Night Shift")
                    subtitle: I18n.tr("Warmer colours to reduce blue light")
                    SSwitch { t: pal; checked: root.bar ? root.bar.nightOn : false; onToggled: v => { if (root.bar) root.bar.nightOn = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Colour Temperature"); visible: root.bar && root.bar.nightOn
                    SSlider {
                        t: pal; resetValue: 0.571; leftLabel: I18n.tr("Less Warm"); rightLabel: I18n.tr("More Warm")
                        value: root.bar ? 1 - (root.bar.nightTemp - 2500) / 3500 : 0.5
                        onMoved: v => { if (root.bar) root.bar.nightTemp = Math.round(2500 + (1 - v) * 3500); }
                    }
                }
            }
        }
    }

    // ── Notifications ──
    Component {
        id: paneNotif
        Column {
            spacing: 10
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Show notification banners")
                    subtitle: I18n.tr("Off = Do Not Disturb: notifications still go to Notification Center, without banners")
                    SSwitch { t: pal; checked: root.bar ? !root.bar.notifDnd : true; onToggled: v => { if (root.bar) root.bar.notifDnd = !v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Play sound for notifications")
                    SSwitch { t: pal; checked: root.bar ? root.bar.uiSounds : true; onToggled: v => { if (root.bar) root.bar.uiSounds = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Screenshot notifications")
                    SSwitch { t: pal; checked: root.bar ? root.bar.screenshotNotify : true; onToggled: v => { if (root.bar) root.bar.screenshotNotify = v; } }
                }
            }
            SCard {
                id: notifAiCard
                t: pal
                readonly property var na: root.bar ? root.bar.notifAi : null
                SRow {
                    t: pal
                    title: I18n.tr("Notification AI")
                    subtitle: I18n.tr("A small local model (LFM2-1.2B, CPU-only) summarizes bursts, sorts interruptions and drafts replies. Idle costs nothing")
                    SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiEnabled", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Summarize notifications")
                    subtitle: I18n.tr("One short line above the stack for 3+ unread from the same app")
                    SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.summaryOn : true
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiSummary", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Reduce Interruptions")
                    subtitle: I18n.tr("Only urgent notifications pop up; the rest wait quietly in Notification Center")
                    SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.priorityOn : false
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiPriority", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Smart replies")
                    subtitle: I18n.tr("2–3 reply suggestions in chat toasts; inline reply, or copy when the app does not support it")
                    SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.repliesOn : true
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiReplies", v); }
                    }
                }
                SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Model")
                    subtitle: notifAiCard.na && notifAiCard.na.modelReady ? I18n.tr("Local model found") : I18n.tr("No model found — put LFM2-1.2B in ~/models or set a path")
                    SField {
                        t: pal; width: 300
                        value: notifAiCard.na ? notifAiCard.na.model : ""
                        placeholder: "~/models/macshell-ai-bench/text/LFM2-1.2B-Q4_K_M.gguf"
                        onCommitted: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiModel", v); }
                    }
                }
            }
            Row {
                spacing: 8
                SButton { t: pal; text: I18n.tr("Send Test Notification"); onClicked: Quickshell.execDetached(["notify-send", "-a", I18n.tr("Settings"), I18n.tr("Test notification"), I18n.tr("Notifications are working")]) }
                SButton { t: pal; text: I18n.tr("Clear Notification Center"); onClicked: if (root.bar) root.bar.notifClearAnimated() }
            }
        }
    }

    // ── Sound ──
    Component {
        id: paneSound
        Column {
            id: sndPane
            spacing: 10
            readonly property var outs: omValues(Pipewire.nodes).filter(function (n) { return n.isSink && !n.isStream && n.audio; })
            readonly property var ins: omValues(Pipewire.nodes).filter(function (n) { return !n.isSink && !n.isStream && n.audio && (n.name || "").indexOf("monitor") < 0; })
            readonly property var src: Pipewire.defaultAudioSource
            PwObjectTracker { objects: [Pipewire.defaultAudioSink, Pipewire.defaultAudioSource] }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Play user interface sound effects")
                    SSwitch { t: pal; checked: root.bar ? root.bar.uiSounds : true; onToggled: v => { if (root.bar) root.bar.uiSounds = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Switch to Bluetooth audio when it connects")
                    SSwitch { t: pal; checked: root.bar ? root.bar.btAudioAutoSwitch : true; onToggled: v => { if (root.bar) root.bar.btAudioAutoSwitch = v; } }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Output") }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Output volume")
                    SSlider { t: pal; resetValue: 0.5; value: root.bar ? (root.bar.muted ? 0 : root.bar.volume) : 0; onMoved: v => { if (root.bar) root.bar.setVolume(v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Mute")
                    SSwitch { t: pal; checked: root.bar ? root.bar.muted : false; onToggled: v => { if (root.bar && root.bar.muted !== v) root.bar.toggleMute(); } }
                }
                Repeater {
                    model: sndPane.outs
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.description || modelData.nickname || modelData.name
                        id: devRowSink
                        readonly property bool cur: Pipewire.defaultAudioSink === modelData
                        subtitle: cur ? I18n.tr("Selected") : ""
                        SButton { t: pal; text: devRowSink.cur ? I18n.tr("In Use") : I18n.tr("Use"); onClicked: Pipewire.preferredDefaultAudioSink = devRowSink.modelData }
                    }
                }
            }
            SLabel { t: pal; header: true; text: I18n.tr("Input") }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Input volume")
                    SSlider { t: pal; resetValue: 1.0; value: sndPane.src && sndPane.src.audio ? sndPane.src.audio.volume : 0; onMoved: v => { if (sndPane.src && sndPane.src.audio) sndPane.src.audio.volume = v; } }
                }
                Repeater {
                    model: sndPane.ins
                    delegate: SRow {
                        required property var modelData
                        t: pal
                        title: modelData.description || modelData.nickname || modelData.name
                        id: devRowSource
                        readonly property bool cur: Pipewire.defaultAudioSource === modelData
                        subtitle: cur ? I18n.tr("Selected") : ""
                        SButton { t: pal; text: devRowSource.cur ? I18n.tr("In Use") : I18n.tr("Use"); onClicked: Pipewire.preferredDefaultAudioSource = devRowSource.modelData }
                    }
                }
            }
        }
    }

    // ── Transcription (local, on-device) ──
    Component {
        id: paneTranscribe
        Column {
            id: txPane
            spacing: 10
            readonly property var bar: root.bar
            function clockText(secs) {
                var total = Math.max(0, Math.floor(secs || 0));
                var m = Math.floor(total / 60), s = total % 60;
                return m + ":" + (s < 10 ? "0" : "") + s;
            }
            readonly property string status: !bar ? ""
                : bar.txState === "recording" ? I18n.tr("Recording") + "  " + clockText(bar.txSecs)
                : bar.txState === "transcribing" ? I18n.tr("Transcribing\u2026")
                : bar.txState === "summarizing" ? I18n.tr("Summarizing\u2026")
                : bar.txTranscript !== "" ? I18n.tr("Ready")
                : I18n.tr("Idle")

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Live Transcription")
                    subtitle: txPane.status + (bar && bar.txAvailable ? "" : "  \u00b7  " + I18n.tr("transcribe.cpp or the Cohere model was not found"))
                    Row {
                        spacing: 8
                        SButton {
                            t: pal
                            text: bar && bar.txState === "recording" ? I18n.tr("Stop") : I18n.tr("Record")
                            onClicked: { if (bar) bar.txToggle(); }
                        }
                        SButton {
                            t: pal
                            text: I18n.tr("Transcripts")
                            onClicked: { if (bar && bar.txDir !== "") Quickshell.execDetached(["xdg-open", bar.txDir]); }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Show in Menu Bar")
                    subtitle: I18n.tr("Compact waveform pill in Live Activities; while recording it carries the timer and a stop button")
                    SSwitch { t: pal; checked: bar ? bar.txEnabled : true; onToggled: v => { if (bar) bar.txEnabled = v; } }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Capture") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Audio Source")
                    subtitle: I18n.tr("Microphone for voice notes and dictation, System Audio for call recaps")
                    SSegmented {
                        t: pal
                        readonly property var codes: ["mic", "system"]
                        model: [I18n.tr("Microphone"), I18n.tr("System Audio")]
                        segWidth: 112
                        current: codes.indexOf(bar ? bar.txSource : "mic")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txSource = codes[i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Mode")
                    subtitle: I18n.tr("Dictation copies the transcript to the clipboard; Notes saves it and offers a summary")
                    SSegmented {
                        t: pal
                        readonly property var codes: ["dictation", "note"]
                        model: [I18n.tr("Dictation"), I18n.tr("Note + Summary")]
                        segWidth: 112
                        current: codes.indexOf(bar ? bar.txMode : "note")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txMode = codes[i]; }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Language")
                    subtitle: I18n.tr("Automatic detects German, English and Denglisch")
                    SSegmented {
                        t: pal
                        readonly property var codes: ["auto", "de", "en"]
                        model: [I18n.tr("Automatic"), "DE", "EN"]
                        segWidth: 84
                        current: codes.indexOf(bar ? bar.txLanguage : "auto")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txLanguage = codes[i]; }
                    }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Dictation") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Paste automatically")
                    subtitle: I18n.tr("Type the finished transcript into the focused window (needs wtype or ydotool)")
                    SSwitch { t: pal; checked: bar ? bar.txAutoPaste : false; onToggled: v => { if (bar) bar.txAutoPaste = v; } }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Models") }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Ultra-fast Nano model")
                    subtitle: I18n.tr("Cohere Transcribe 2.0 Nano: about 2.7\u00d7 faster and 2.5\u00d7 smaller, slightly less accurate on Denglisch")
                    SSwitch { t: pal; checked: bar ? bar.txNano : false; onToggled: v => { if (bar) bar.txNano = v; } }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Model paths")
                    subtitle: bar && bar.txModel !== "" ? bar.txModel : I18n.tr("Set MACSHELL_TRANSCRIBE_MODEL and MACSHELL_SUMMARY_MODEL")
                }
            }

            SLabel {
                t: pal
                text: I18n.tr("Everything runs locally on the CPU through transcribe.cpp and llama.cpp. No audio leaves this computer. The transcript is saved under ~/.local/share/macshell/transcripts/.")
            }
        }
    }

    // ── Focus ──
    Component {
        id: paneFocus
        Column {
            id: focusPaneCol
            spacing: 10
            property string selectedId: (root.bar && root.bar.focusActiveId !== "") ? root.bar.focusActiveId : "dnd"
            readonly property var profiles: root.bar ? root.bar.focusProfiles : FocusModes.defaultProfiles()
            readonly property var curProf: FocusModes.findProfile(profiles, selectedId) || (profiles.length > 0 ? profiles[0] : null)

            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Do Not Disturb")
                    subtitle: I18n.tr("Silences notification banners")
                    SSwitch { t: pal; checked: root.bar ? root.bar.notifDnd : false; onToggled: v => { if (root.bar) root.bar.notifDnd = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Keep Awake")
                    subtitle: I18n.tr("Stop the computer from going to sleep or locking")
                    SSwitch { t: pal; checked: root.bar ? root.bar.keepAwake : false; onToggled: v => { if (root.bar) root.bar.keepAwake = v; } }
                }
            }

            SLabel { t: pal; header: true; text: I18n.tr("Focus Profiles") }
            SCard {
                t: pal
                Repeater {
                    model: focusPaneCol.profiles
                    delegate: SRow {
                        id: fpRow
                        required property var modelData
                        readonly property bool isSel: focusPaneCol.selectedId === modelData.id
                        readonly property bool isOn: !!root.bar && root.bar.focusActiveId === modelData.id
                        t: pal
                        title: I18n.tr(modelData.name)
                        subtitle: (modelData.schedule && modelData.schedule.enabled ? (modelData.schedule.start + " \u2013 " + modelData.schedule.end + " \u00b7 ") : "")
                                  + (modelData.allowApps && modelData.allowApps.length > 0
                                     ? (I18n.tr("Allows") + ": " + modelData.allowApps.join(", "))
                                     : I18n.tr("Blocks all non-critical banners"))
                        Row {
                            spacing: 8
                            SButton {
                                t: pal
                                text: fpRow.isSel ? I18n.tr("Editing") : I18n.tr("Configure")
                                onClicked: focusPaneCol.selectedId = fpRow.modelData.id
                            }
                            SSwitch {
                                t: pal
                                checked: fpRow.isOn
                                onToggled: v => { if (root.bar) root.bar.setFocusMode(v ? fpRow.modelData.id : "", false); }
                            }
                        }
                    }
                }
            }

            SLabel {
                t: pal; header: true
                text: focusPaneCol.curProf ? (I18n.tr("Configure") + ": " + I18n.tr(focusPaneCol.curProf.name)) : ""
                visible: focusPaneCol.curProf !== null
            }
            SCard {
                t: pal
                visible: focusPaneCol.curProf !== null
                SRow {
                    t: pal
                    title: I18n.tr("Allowed apps")
                    subtitle: I18n.tr("Comma-separated app names allowed to show notification banners during this Focus")
                    Rectangle {
                        width: 220; height: 26; radius: 6
                        color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                        TextInput {
                            id: focusAllowInput
                            anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                            verticalAlignment: TextInput.AlignVCenter; clip: true; selectByMouse: true
                            color: pal.text; selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                            text: focusPaneCol.curProf ? FocusModes.formatAllowApps(focusPaneCol.curProf.allowApps) : ""
                            onEditingFinished: {
                                if (root.bar && focusPaneCol.curProf)
                                    root.bar.updateFocusProfile(focusPaneCol.curProf.id, { allowApps: FocusModes.parseAllowAppsText(text) });
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Allow critical notifications")
                    subtitle: I18n.tr("Urgent system alerts still break through")
                    SSwitch {
                        t: pal
                        checked: focusPaneCol.curProf ? focusPaneCol.curProf.allowCritical !== false : true
                        onToggled: v => {
                            if (root.bar && focusPaneCol.curProf)
                                root.bar.updateFocusProfile(focusPaneCol.curProf.id, { allowCritical: v });
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Schedule")
                    subtitle: I18n.tr("Automatically activate this Focus during the configured hours")
                    SSwitch {
                        t: pal
                        checked: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                        onToggled: v => {
                            if (root.bar && focusPaneCol.curProf)
                                root.bar.updateFocusProfile(focusPaneCol.curProf.id, { schedule: { enabled: v } });
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                    title: I18n.tr("Active hours")
                    subtitle: I18n.tr("24-hour HH:MM (overnight ranges like 22:00 to 07:00 supported)")
                    Row {
                        spacing: 6
                        Rectangle {
                            width: 68; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            TextInput {
                                id: focusStartIn
                                anchors.fill: parent; horizontalAlignment: TextInput.AlignHCenter; verticalAlignment: TextInput.AlignVCenter
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                text: focusPaneCol.curProf && focusPaneCol.curProf.schedule ? focusPaneCol.curProf.schedule.start : "22:00"
                                onEditingFinished: {
                                    if (root.bar && focusPaneCol.curProf && FocusModes.parseHHMM(text) >= 0)
                                        root.bar.updateFocusProfile(focusPaneCol.curProf.id, { schedule: { start: text.trim() } });
                                }
                            }
                        }
                        Text { anchors.verticalCenter: parent.verticalCenter; text: "\u2013"; color: pal.text2; font.pixelSize: 12 }
                        Rectangle {
                            width: 68; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            TextInput {
                                id: focusEndIn
                                anchors.fill: parent; horizontalAlignment: TextInput.AlignHCenter; verticalAlignment: TextInput.AlignVCenter
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                text: focusPaneCol.curProf && focusPaneCol.curProf.schedule ? focusPaneCol.curProf.schedule.end : "07:00"
                                onEditingFinished: {
                                    if (root.bar && focusPaneCol.curProf && FocusModes.parseHHMM(text) >= 0)
                                        root.bar.updateFocusProfile(focusPaneCol.curProf.id, { schedule: { end: text.trim() } });
                                }
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    visible: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                    title: I18n.tr("Repeat days")
                    Row {
                        spacing: 4
                        Repeater {
                            model: ["S", "M", "T", "W", "T", "F", "S"]
                            delegate: Rectangle {
                                id: fDayBtn
                                required property string modelData
                                required property int index
                                readonly property bool picked: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.days.indexOf(index) >= 0)
                                width: 24; height: 24; radius: 12
                                color: picked ? pal.accent : pal.ctrl
                                border.width: 1; border.color: picked ? pal.accent : pal.cardBorder
                                Text {
                                    anchors.centerIn: parent
                                    text: fDayBtn.modelData
                                    color: fDayBtn.picked ? "white" : pal.text2
                                    font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                                MouseArea {
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (!root.bar || !focusPaneCol.curProf) return;
                                        var ds = (focusPaneCol.curProf.schedule.days || []).slice();
                                        var ix = ds.indexOf(fDayBtn.index);
                                        if (ix >= 0) ds.splice(ix, 1); else ds.push(fDayBtn.index);
                                        ds.sort();
                                        root.bar.updateFocusProfile(focusPaneCol.curProf.id, { schedule: { days: ds } });
                                    }
                                }
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Focus wallpaper")
                    subtitle: I18n.tr("Optional image path applied while this Focus is active")
                    Row {
                        spacing: 6
                        Rectangle {
                            width: 190; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            TextInput {
                                id: focusWallIn
                                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                verticalAlignment: TextInput.AlignVCenter; clip: true; selectByMouse: true
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                text: focusPaneCol.curProf ? (focusPaneCol.curProf.wallpaper || "") : ""
                                onEditingFinished: {
                                    if (root.bar && focusPaneCol.curProf)
                                        root.bar.updateFocusProfile(focusPaneCol.curProf.id, { wallpaper: text.trim() });
                                }
                            }
                        }
                        SButton {
                            t: pal; text: I18n.tr("Clear")
                            onClicked: {
                                if (root.bar && focusPaneCol.curProf)
                                    root.bar.updateFocusProfile(focusPaneCol.curProf.id, { wallpaper: "" });
                            }
                        }
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Link with Game Mode")
                    subtitle: I18n.tr("Pause Liquid Glass effects and background polling while this Focus is active")
                    SSwitch {
                        t: pal
                        checked: !!(focusPaneCol.curProf && focusPaneCol.curProf.autoGaming)
                        onToggled: v => {
                            if (root.bar && focusPaneCol.curProf)
                                root.bar.updateFocusProfile(focusPaneCol.curProf.id, { autoGaming: v });
                        }
                    }
                }
            }
        }
    }

    // ── Lock Screen ──
    Component {
        id: paneLock
        Column {
            id: lockPane
            spacing: 10
            property string slot: "top"
            // merge mediaSlot into settings.json (keeps canvasMode etc.); atomic via mktemp + mv; jq-less fallback overwrites
            readonly property string slotCmd: "f=\"$HOME/.config/maclock/settings.json\"; mkdir -p \"${f%/*}\" && if command -v jq >/dev/null 2>&1; then t=$(mktemp \"$f.XXXXXX\") && { { jq --arg s \"$1\" '(if type==\"object\" then . else {} end) | .mediaSlot=$s' \"$f\" > \"$t\" 2>/dev/null && [ -s \"$t\" ]; } || jq -n --arg s \"$1\" '{mediaSlot:$s}' > \"$t\"; } && mv -f \"$t\" \"$f\"; else printf '{\"mediaSlot\": \"%s\"}\\n' \"$1\" > \"$f\"; fi"
            property bool syncing: false
            property string syncNotice: ""
            property string syncOutput: ""
            Component.onCompleted: slotGet.running = true
            // live clock for the previews below; ticks only while this pane is on screen
            property date clockNow: new Date()
            readonly property string clockStr: root.bar && !root.bar.use24h ? ((clockNow.getHours() % 12) || 12) + Qt.formatTime(clockNow, ":mm")
                                                                         : Qt.formatTime(clockNow, "H:mm")
            Timer { interval: 1000; repeat: true; running: lockPane.visible && prefsWindow.visible; triggeredOnStart: true; onTriggered: lockPane.clockNow = new Date() }
            Process { id: slotGet; command: ["sh", "-c", "jq -r '.mediaSlot // \"top\"' \"$HOME/.config/maclock/settings.json\" 2>/dev/null || echo top"]
                      stdout: StdioCollector { onStreamFinished: lockPane.slot = text.trim() === "bottom" ? "bottom" : "top" } }
            Process {
                id: wallpaperSyncProc
                command: ["bash", Quickshell.env("MACSHELL_INSTALL_SH") || (Quickshell.env("HOME") + "/.local/bin/macshell-install"), "--login-sync"]
                stdout: SplitParser { onRead: d => { var line = String(d).trim(); if (line) lockPane.syncOutput = line; } }
                stderr: SplitParser { onRead: d => { var line = String(d).trim(); if (line) lockPane.syncOutput = line; } }
                onExited: (code, status) => {
                    lockPane.syncing = false;
                    lockPane.syncNotice = code === 0
                        ? I18n.tr("The login screen now shows your current wallpaper and picture.")
                        : I18n.tr("Wallpaper sync failed") + (lockPane.syncOutput !== "" ? ": " + lockPane.syncOutput : ".");
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Now Playing position")
                    subtitle: I18n.tr("You can also drag it on the lock screen")
                    SSegmented {
                        t: pal; model: ["Under Clock", "Above Password"]; segWidth: 110
                        current: lockPane.slot === "bottom" ? 1 : 0
                        onPicked: i => {
                            lockPane.slot = i === 1 ? "bottom" : "top";
                            Quickshell.execDetached(["sh", "-c", lockPane.slotCmd, "sh", lockPane.slot]);
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Album background when the cover is enlarged")
                    SSwitch { t: pal; checked: root.bar ? root.bar.lockArtBackground : true; onToggled: v => { if (root.bar) root.bar.lockArtBackground = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("24-hour clock")
                    subtitle: I18n.tr("Shared with the menu bar clock")
                    SSwitch { t: pal; checked: root.bar ? root.bar.use24h : true; onToggled: v => { if (root.bar) root.bar.use24h = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Sync wallpaper and picture")
                    subtitle: I18n.tr("Copies your wallpaper, picture, name and clock look for the login screen. MacShell also does this after every login")
                    SButton {
                        t: pal
                        text: lockPane.syncing ? I18n.tr("Syncing…") : I18n.tr("Sync Now")
                        enabled: !lockPane.syncing
                        onClicked: {
                            lockPane.syncNotice = "";
                            lockPane.syncOutput = "";
                            lockPane.syncing = true;
                            wallpaperSyncProc.running = true;
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Greetd service")
                    subtitle: I18n.tr("Restarting greetd may interrupt your current session; sudo runs in a terminal")
                    SButton {
                        t: pal
                        text: I18n.tr("Restart Greetd")
                        onClicked: root.openTerminalCommand("sudo systemctl restart greetd")
                    }
                }
            }
            ProgressBar { visible: lockPane.syncing; indeterminate: true }
            SLabel { t: pal; visible: lockPane.syncNotice !== ""; text: lockPane.syncNotice }
            // ── Clock ──
            // the clock fonts, loaded straight from their files so the previews never fall back to another face
            FontLoader { id: fNunito; source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/Nunito/Nunito.ttf") }
            FontLoader { id: fSerif; source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/NotoSerifDisplay/NotoSerifDisplay.ttf") }
            SLabel { t: pal; text: I18n.tr("Clock"); font.weight: Font.DemiBold; topPadding: 6 }
            SCard {
                t: pal
                // live preview: the real clock with the settings below, on the wallpaper
                Item {
                    width: parent.width; height: 206
                    Rectangle {
                        id: ckPrev
                        anchors.fill: parent; anchors.margins: 12
                        radius: 10; clip: true
                        color: "#3E3530"
                        readonly property var b: root.bar
                        readonly property bool big: !b || b.lockClockScope !== "never"
                        readonly property real inten: b ? b.lockClockIntensity : 0.6
                        readonly property color tint: b ? b.lockClockTint : "#FFFFFF"
                        readonly property bool solid: !!b && b.lockClockMaterial === "solid"
                        readonly property string fam: b && b.lockClockFont === "serif" ? (fSerif.status === FontLoader.Ready ? fSerif.name : "Noto Serif Display")
                                                      : (b && b.lockClockFont === "inter" ? "Open Runde" : (fNunito.status === FontLoader.Ready ? fNunito.name : "Nunito"))
                        readonly property int wght: b ? b.lockClockWeight : 680
                        Image {
                            anchors.fill: parent
                            source: FileUrl.fromPath(root.wallpaperFor(prefsGlassGeo.mon))
                            sourceSize.width: 640
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                        }
                        Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.18) }
                        Column {
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: ckPrev.big ? 14 : (ckPrev.height - height) / 2
                            Behavior on y { NumberAnimation { duration: 450; easing.type: Easing.OutCubic } }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: I18n.locale().toString(lockPane.clockNow, ckPrev.b && ckPrev.b.lockClockDate === "short" ? I18n.tr("ddd MMM d") : I18n.tr("dddd, MMMM d"))
                                      + (ckPrev.big ? "" : "  " + lockPane.clockStr)
                                color: Qt.rgba(1, 1, 1, 0.92)
                                font.family: ckPrev.fam; font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: lockPane.clockStr
                                height: ckPrev.big ? implicitHeight : 0
                                opacity: ckPrev.big ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: 450; easing.type: Easing.OutCubic } }
                                font.family: Fonts.forWeight(Math.max(100, Math.min(900, ckPrev.wght)), ckPrev.fam); font.pixelSize: 104
                                font.weight: Math.max(100, Math.min(900, ckPrev.wght))
                                font.variableAxes: ({ "wght": ckPrev.wght })
                                font.letterSpacing: ckPrev.wght < 330 ? 0 : -1
                                // Solid = vibrancy (brightness slider), Glass = a clear body with a lit rim (clear → frosted)
                                color: Qt.rgba(ckPrev.tint.r, ckPrev.tint.g, ckPrev.tint.b, ckPrev.solid ? 0.5 + 0.45 * ckPrev.inten : 0.1 + 0.5 * ckPrev.inten)
                                style: ckPrev.solid ? Text.Normal : Text.Outline
                                styleColor: Qt.rgba(ckPrev.tint.r, ckPrev.tint.g, ckPrev.tint.b, 0.85)
                                Behavior on color { ColorAnimation { duration: 300 } }
                            }
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Show large clock")
                    SPopUp {
                        t: pal; width: 270
                        model: [I18n.tr("Never"), I18n.tr("On Lock Screen"), I18n.tr("On Screen Saver and Lock Screen")]
                        readonly property var ids: ["never", "lock", "both"]
                        current: Math.max(0, ids.indexOf(root.bar ? root.bar.lockClockScope : "both"))
                        onPicked: i => { if (root.bar) root.bar.lockClockScope = ids[i]; }
                    }
                }
                // preset tiles
                Item {
                    width: parent.width; height: 132
                    Row {
                        anchors.centerIn: parent
                        spacing: 10
                        Repeater {
                            model: [
                                { id: "glass",   name: "Glass",   fam: fNunito.status === FontLoader.Ready ? fNunito.name : "Nunito", w: 680, tall: false, liquid: false },
                                { id: "classic", name: "Classic", fam: fNunito.status === FontLoader.Ready ? fNunito.name : "Nunito",             w: 640, tall: false, liquid: false },
                                { id: "serif",   name: "Serif",   fam: fSerif.status === FontLoader.Ready ? fSerif.name : "Noto Serif Display", w: 560, tall: false, liquid: false },
                                { id: "liquid",  name: "Liquid",  fam: fNunito.status === FontLoader.Ready ? fNunito.name : "Nunito", w: 560, tall: false, liquid: true },
                                { id: "thin",    name: "Thin",    fam: fNunito.status === FontLoader.Ready ? fNunito.name : "Nunito",             w: 220, tall: false, liquid: true }
                            ]
                            delegate: Column {
                                id: tile
                                required property var modelData
                                readonly property bool sel: root.bar && root.bar.lockClockStyle === modelData.id
                                spacing: 6
                                Rectangle {
                                    width: 92; height: 92; radius: 14
                                    gradient: Gradient {
                                        GradientStop { position: 0; color: "#8C7A6B" }
                                        GradientStop { position: 1; color: "#3E3530" }
                                    }
                                    border.width: tile.sel ? 3 : 0; border.color: pal.accent
                                    Behavior on border.width { NumberAnimation { duration: 160 } }
                                    Text {
                                        anchors.centerIn: parent
                                        text: lockPane.clockStr
                                        font.family: Fonts.forWeight(Math.max(100, Math.min(900, tile.modelData.w)), tile.modelData.fam); font.pixelSize: tile.modelData.tall ? 40 : 30
                                        font.weight: Math.max(100, Math.min(900, tile.modelData.w))
                                        font.variableAxes: ({ "wght": tile.modelData.w })
                                        color: tile.modelData.liquid ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.78)
                                        style: tile.modelData.liquid ? Text.Outline : Text.Normal
                                        styleColor: Qt.rgba(1, 1, 1, 0.85)
                                    }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.applyLockClockPreset(tile.modelData.id) }
                                }
                                Text { anchors.horizontalCenter: parent.horizontalCenter; text: I18n.tr(tile.modelData.name); color: tile.sel ? pal.accent : pal.text; font.family: root.fontForWeight((tile.sel ? Font.DemiBold : Font.Normal), pal.fam); font.pixelSize: 12; font.weight: tile.sel ? Font.DemiBold : Font.Normal }
                            }
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Font")
                    SPopUp {
                        t: pal
                        model: ["Rounded", "Serif", "Default"]
                        readonly property var ids: ["rounded", "serif", "inter"]
                        current: Math.max(0, ids.indexOf(root.bar ? root.bar.lockClockFont : "rounded"))
                        onPicked: i => { if (root.bar) { root.bar.lockClockFont = ids[i]; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Weight")
                    SSlider {
                        t: pal; resetValue: 680; width: 220; from: 100; to: 1000; stepSize: 10
                        leftLabel: I18n.tr("Thin"); rightLabel: I18n.tr("Heavy")
                        value: root.bar ? root.bar.lockClockWeight : 680
                        onMoved: v => { if (root.bar) { root.bar.lockClockWeight = Math.round(v); root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Style")
                    subtitle: I18n.tr("Solid glows with a hint of the wallpaper; Glass is Liquid Glass that catches the light")
                    SSegmented {
                        t: pal; model: ["Solid", "Glass"]; segWidth: 80
                        current: root.bar && root.bar.lockClockMaterial === "solid" ? 0 : 1
                        onPicked: i => { if (root.bar) { root.bar.lockClockMaterial = i === 0 ? "solid" : "glass"; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SRow {
                    t: pal; title: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Brightness") : I18n.tr("Glass")
                    SSlider {
                        t: pal; resetValue: 0.6; width: 220; from: 0; to: 1
                        leftLabel: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Subtle") : I18n.tr("Clear")
                        rightLabel: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Bright") : I18n.tr("Frosted")
                        value: root.bar ? root.bar.lockClockIntensity : 0.6
                        onMoved: v => { if (root.bar) { root.bar.lockClockIntensity = v; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Color")
                    Row {
                        spacing: 8
                        Repeater {
                            model: ["#FFFFFF", "#FFE7C2", "#FFC2D6", "#D9C8FF", "#BFE3FF", "#C6F2D6", "#FFF3A8"]
                            delegate: Rectangle {
                                required property string modelData
                                readonly property bool sel: root.bar && root.bar.lockClockTint.toUpperCase() === modelData
                                width: 22; height: 22; radius: 11
                                color: modelData
                                border.width: sel ? 2.5 : 1
                                border.color: sel ? pal.accent : Qt.rgba(0, 0, 0, 0.2)
                                scale: swMa.pressed ? 0.88 : 1
                                Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutQuint } }
                                MouseArea { id: swMa; anchors.fill: parent; anchors.margins: -3; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.lockClockTint = parent.modelData }
                            }
                        }
                    }
                }
                SRow {
                    t: pal; title: I18n.tr("Date")
                    SSegmented {
                        t: pal; model: ["Friday, October 16", "Fri Oct 16"]; segWidth: 130
                        current: root.bar && root.bar.lockClockDate === "short" ? 1 : 0
                        onPicked: i => { if (root.bar) { root.bar.lockClockDate = i === 1 ? "short" : "long"; root.bar.lockClockStyle = "custom"; } }
                    }
                }
            }
            Row {
                spacing: 8
                // a 6-second look at the lock screen (no real lock) with the settings above
                SButton {
                    t: pal; text: I18n.tr("Preview")
                    onClicked: {
                        var b = root.bar;
                        var cfg = JSON.stringify({ f: b.lockClockFont, w: b.lockClockWeight, m: b.lockClockMaterial, i: b.lockClockIntensity, c: b.lockClockTint, d: b.lockClockDate, s: b.lockClockScope });
                        Quickshell.execDetached(["sh", "-c", "MACLOCK_PREVIEW=1 MACLOCK_CLOCK=\"$1\" timeout 6 qs -c MacLock >/dev/null 2>&1", "sh", cfg]);
                    }
                }
                SButton { t: pal; text: I18n.tr("Lock Screen Now"); onClicked: { prefsWindow.visible = false; Quickshell.execDetached(["sh", "-c", "pgrep -f -- \"-c [M]acLock\" >/dev/null 2>&1 || qs -c MacLock"]); } }
            }
        }
    }

    // ── Users & Groups ──
    Component {
        id: paneUsers
        Column {
            spacing: 14
            Item {
                width: parent.width; height: 120
                Item {
                    id: upic
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 84; height: 84
                    property int ver: 0
                    Item { id: upMask; anchors.fill: parent; visible: false; layer.enabled: true; Rectangle { anchors.fill: parent; radius: width / 2; color: "black" } }
                    Rectangle { anchors.fill: parent; radius: width / 2; color: pal.ctrl }
                    Text {
                        visible: !prefsWindow.faceExists
                        anchors.centerIn: parent
                        text: prefsWindow.userInitials(root.userName)
                        color: pal.text
                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                        font.pixelSize: 32
                        font.weight: Font.DemiBold
                    }
                    Loader {
                        anchors.fill: parent
                        active: prefsWindow.faceExists
                        sourceComponent: Image {
                            cache: false; fillMode: Image.PreserveAspectCrop; sourceSize: Qt.size(200, 200)
                            source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + upic.ver
                            layer.enabled: true; layer.effect: MultiEffect { maskEnabled: true; maskSource: upMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                        }
                    }
                }
                Text { anchors.top: upic.bottom; anchors.topMargin: 8; anchors.horizontalCenter: parent.horizontalCenter; text: root.userName; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 17; font.weight: Font.DemiBold }
            }
            SCard {
                t: pal
                SRow { t: pal; title: I18n.tr("Full name"); Text { text: root.userName; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SRow { t: pal; title: I18n.tr("Account name"); Text { text: Quickshell.env("USER"); color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SRow { t: pal; title: I18n.tr("Home folder"); Text { text: Quickshell.env("HOME"); color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SRow {
                    t: pal; title: I18n.tr("Picture")
                    subtitle: I18n.tr("Used on the lock screen and here")
                    SButton {
                        t: pal; text: I18n.tr("Change…")
                        onClicked: picProc.running = true
                    }
                }
            }
            Process {
                id: picProc
                command: ["sh", "-c", "f=$(zenity --file-selection --title='Choose a picture' --file-filter='Images | *.png *.jpg *.jpeg *.webp' 2>/dev/null || kdialog --getopenfilename \"$HOME/Pictures\" 'image/png image/jpeg image/webp' 2>/dev/null); [ -n \"$f\" ] || exit 0; tmp=$(mktemp \"$HOME/.face.XXXXXX\") || exit 1; trap 'rm -f \"$tmp\"' EXIT; magick \"$f\" -resize 512x512^ -gravity center -extent 512x512 \"$tmp\" && chmod 644 \"$tmp\" && mv -f \"$tmp\" \"$HOME/.face\" && echo ok"]
                stdout: StdioCollector {
                    onStreamFinished: if (text.indexOf("ok") >= 0) {
                        prefsWindow.faceExists = true;
                        prefsWindow.faceVer++;
                        upic.ver++;
                    }
                }
            }
        }
    }

    // ── Keyboard ──
    Component {
        id: paneKeyboard
        Column {
            spacing: 10
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Key repeat rate")
                    SSlider { t: pal; resetValue: 35; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: 10; to: 80; value: root.bar ? root.bar.kbRepeatRate : 35; onMoved: v => { if (root.bar) root.bar.kbRepeatRate = Math.round(v); } }
                }
                SRow {
                    t: pal; title: I18n.tr("Delay until repeat")
                    SSlider { t: pal; resetValue: 0.846; leftLabel: I18n.tr("Long"); rightLabel: I18n.tr("Short"); from: 0; to: 1; value: root.bar ? 1 - (root.bar.kbRepeatDelay - 150) / 650 : 0.6; onMoved: v => { if (root.bar) root.bar.kbRepeatDelay = Math.round(150 + (1 - v) * 650); } }
                }
            }
            SLabel { t: pal; text: I18n.tr("Layout: ") + "us" + ". Changes apply right away." }
        }
    }

    // ── Mouse ──
    Component {
        id: paneMouse
        Column {
            spacing: 10
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Tracking speed")
                    SSlider { t: pal; resetValue: 0; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: -1; to: 1; value: root.bar ? root.bar.mouseSens : 0; onMoved: v => { if (root.bar) root.bar.mouseSens = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Natural scrolling")
                    subtitle: I18n.tr("Content tracks finger movement")
                    SSwitch { t: pal; checked: root.bar ? root.bar.mouseNatural : false; onToggled: v => { if (root.bar) root.bar.mouseNatural = v; } }
                }
            }
        }
    }

    // ── Trackpad ──
    Component {
        id: paneTrackpad
        Column {
            spacing: 10
            SCard {
                t: pal
                SRow {
                    t: pal; title: I18n.tr("Tap to click")
                    SSwitch { t: pal; checked: root.bar ? root.bar.tpTap : true; onToggled: v => { if (root.bar) root.bar.tpTap = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Natural scrolling")
                    SSwitch { t: pal; checked: root.bar ? root.bar.tpNatural : true; onToggled: v => { if (root.bar) root.bar.tpNatural = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Ignore trackpad while typing")
                    SSwitch { t: pal; checked: root.bar ? root.bar.tpDwt : true; onToggled: v => { if (root.bar) root.bar.tpDwt = v; } }
                }
                SRow {
                    t: pal; title: I18n.tr("Scrolling speed")
                    SSlider { t: pal; resetValue: 0.7; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: 0.2; to: 2; value: root.bar ? root.bar.tpScroll : 0.7; onMoved: v => { if (root.bar) root.bar.tpScroll = v; } }
                }
            }
        }
    }

    // ── Wallpaper ──
    Component {
        id: paneWallpaper
        Column {
            id: wpPane
            spacing: 10
            property int filter: 0          // 0 all, 1 pictures, 2 animated, 3 favourites
            property string searchText: ""
            readonly property var files: root.bar ? root.bar.wpFiles : []
            readonly property var shown: {
                var out = [], f = files, q = searchText.trim().toLowerCase();
                for (var i = 0; i < f.length; i++) {
                    var typeMatch = filter === 0 || (filter === 1 && !f[i].video) || (filter === 2 && f[i].video) || (filter === 3 && f[i].fav);
                    var textMatch = q === "" || f[i].name.toLowerCase().indexOf(q) >= 0;
                    if (typeMatch && textMatch) out.push(f[i]);
                }
                return out;
            }
            readonly property string curVideo: root.bar ? root.bar.wallpaperVideo : ""
            readonly property string curStill: root.bar ? root.bar.wallpaperPath : root.wallpaperPath
            readonly property string curPath: curVideo !== "" ? curVideo : curStill
            readonly property string curPreview: (root.bar && curVideo !== "") ? (root.bar.wpPreviews[curVideo] || "") : ""
            function nameOf(p) { var n = p.substring(p.lastIndexOf("/") + 1); var k = n.lastIndexOf("."); return k > 0 ? n.substring(0, k) : n; }
            Component.onCompleted: if (root.bar) root.bar.wpRefresh()

            // current wallpaper, big, playing if it's animated
            SCard {
                t: pal
                Item {
                    width: parent.width
                    height: 190
                    Item {
                        id: curBox
                        x: 14; y: 14
                        width: 256; height: 160
                        Item {
                            id: curMask
                            anchors.fill: parent; visible: false
                            layer.enabled: true; layer.smooth: true
                            Rectangle { anchors.fill: parent; radius: 10; color: "black" }
                        }
                        Item {
                            anchors.fill: parent
                            layer.enabled: true; layer.smooth: true
                            layer.effect: MultiEffect { maskEnabled: true; maskSource: curMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                            Rectangle { anchors.fill: parent; color: pal.ctrl }
                            Image {
                                anchors.fill: parent
                                source: wpPane.curStill !== "" ? FileUrl.fromPath(wpPane.curStill) : ""
                                sourceSize.width: 520
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true; smooth: true
                            }
                            Loader {
                                anchors.fill: parent
                                active: wpPane.curVideo !== "" && prefsWindow.visible && wpPane.curPreview !== ""
                                sourceComponent: AnimatedImage {
                                    source: FileUrl.fromPath(wpPane.curPreview)
                                    sourceSize.width: Math.ceil(520 * Math.max(1, Screen.devicePixelRatio))
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true; cache: false; playing: true
                                }
                            }
                        }
                        Rectangle { anchors.fill: parent; radius: 10; color: "transparent"; border.width: 1; border.color: pal.cardBorder }
                    }
                    Column {
                        x: curBox.x + curBox.width + 18
                        anchors.verticalCenter: curBox.verticalCenter
                        width: parent.width - x - 14
                        spacing: 6
                        Text {
                            width: parent.width; elide: Text.ElideRight
                            text: wpPane.curPath !== "" ? wpPane.nameOf(wpPane.curPath) : I18n.tr("No wallpaper")
                            color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                        }
                        Text {
                            width: parent.width
                            text: wpPane.curVideo !== "" ? I18n.tr("Animated wallpaper") : I18n.tr("Picture")
                            color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                        }
                        Text {
                            width: parent.width; wrapMode: Text.WordWrap
                            visible: wpPane.curVideo !== ""
                            text: I18n.tr("Plays on every display and pauses behind fullscreen windows. The Liquid Glass and the lock screen use it too.")
                            color: pal.text3; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
                        }
                        Row {
                            spacing: 8
                            topPadding: 4
                            SButton { t: pal; text: I18n.tr("Open Folder"); onClicked: Quickshell.execDetached(["xdg-open", root.bar ? root.bar.wpDirEff : ""]) }
                            SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (root.bar) root.bar.wpRefresh() }
                        }
                    }
                }
            }

            SCard {
                t: pal
                visible: wpPane.curVideo !== "" || (root.bar && root.bar.liveWallGlass)
                SRow {
                    t: pal
                    title: I18n.tr("Animated wallpaper in glass")
                    subtitle: I18n.tr("Play the animated wallpaper inside the Liquid Glass in real time. Off by default: the glass refracts a still frame and uses no video memory.")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.liveWallGlass : false
                        onToggled: v => { if (root.bar) root.bar.liveWallGlass = v; }
                    }
                }
            }

            // macOS: a wallpaper that comes in light and dark versions gets an appearance picker
            SCard {
                t: pal
                visible: root.bar && root.bar.wpHasPair
                SRow {
                    t: pal
                    title: I18n.tr("Appearance")
                    subtitle: {
                        var a = root.bar ? root.bar.wallpaperAppearance : "auto";
                        return a === "auto" ? "Follows Light / Dark Mode"
                             : a === "dynamic" ? "Changes through the day: light by day, dark at night, blending at sunrise and sunset"
                             : a === "light" ? "Always the light version" : "Always the dark version";
                    }
                    SSegmented {
                        t: pal
                        model: ["Automatic", "Light", "Dark", "Dynamic"]
                        segWidth: 78
                        current: ["auto", "light", "dark", "dynamic"].indexOf(root.bar ? root.bar.wallpaperAppearance : "auto")
                        onPicked: i => { if (root.bar) root.bar.wallpaperAppearance = ["auto", "light", "dark", "dynamic"][i]; }
                    }
                }
            }

            // macOS "Show on all Spaces": off = every workspace keeps its own picture
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Show on all Spaces")
                    subtitle: root.bar && !root.bar.wallpaperAllSpaces
                        ? I18n.tr("Off: a picture you pick is for the Space in front. Click a Space to go there and pick its picture.")
                        : I18n.tr("One picture on every workspace. Turn off to give each Space its own (pictures only)")
                    SSwitch {
                        t: pal
                        checked: root.bar ? root.bar.wallpaperAllSpaces : true
                        onToggled: v => { if (root.bar) root.bar.wallpaperAllSpaces = v; }
                    }
                }
                Flow {
                    id: spaceFlow
                    visible: root.bar && !root.bar.wallpaperAllSpaces
                    width: parent.width - 28; x: 14
                    topPadding: 4; bottomPadding: 12
                    spacing: 10
                    Repeater {
                        model: root.bar && !root.bar.wallpaperAllSpaces ? root.bar.spaceIds(root.bar.wsIds, root.bar.wallpaperSpaces) : []
                        delegate: Column {
                            id: spTile
                            required property int modelData
                            readonly property string own: root.bar ? root.bar.spaceWallpaper(root.bar.wallpaperSpaces, modelData, "") : ""
                            readonly property string pic: own !== "" ? own : (root.bar ? root.bar.wpRestorePath : "")
                            readonly property bool front: root.bar && root.bar.focusedWsId === modelData
                            spacing: 4
                            Item {
                                width: 96; height: 60
                                scale: spMa.pressed ? 0.96 : 1
                                Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                                Rectangle { anchors.fill: parent; radius: 8; color: pal.ctrl }
                                Image {
                                    anchors.fill: parent; anchors.margins: 1
                                    source: FileUrl.fromPath(spTile.pic)
                                    sourceSize.width: 192
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true; smooth: true
                                    opacity: spTile.own !== "" ? 1 : 0.55
                                    layer.enabled: true
                                    layer.effect: MultiEffect { maskEnabled: true; maskSource: spMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                                }
                                Rectangle { id: spMask; anchors.fill: parent; anchors.margins: 1; radius: 7; visible: false; layer.enabled: true }
                                Rectangle {
                                    anchors.fill: parent; radius: 8; color: "transparent"
                                    border.width: spTile.front ? 2.5 : 1; border.color: spTile.front ? pal.accent : pal.cardBorder
                                    Behavior on border.width { NumberAnimation { duration: 160 } }
                                }
                                MouseArea { id: spMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.hlWorkspace(String(spTile.modelData)) }
                                // forget this Space's own picture (it shows the all-Spaces one again)
                                Rectangle {
                                    visible: spTile.own !== "" && spMa.containsMouse || spClrMa.containsMouse
                                    anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 4
                                    width: 18; height: 18; radius: 9
                                    color: spClrMa.containsMouse ? "#FF453A" : Qt.rgba(0, 0, 0, 0.6)
                                    Text { anchors.centerIn: parent; text: "×"; color: "white"; font.pixelSize: 12 }
                                    MouseArea {
                                        id: spClrMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.bar.wallpaperSpaces = root.bar.withSpaceWallpaper(root.bar.wallpaperSpaces, spTile.modelData, "");
                                            if (spTile.front) root.bar.wpShowSpace();
                                        }
                                    }
                                }
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                text: I18n.tr("Desktop") + " " + spTile.modelData
                                color: spTile.front ? pal.accent : pal.text2
                                font.family: root.fontForWeight(spTile.front ? Font.DemiBold : Font.Normal, pal.fam); font.pixelSize: 11
                                font.weight: spTile.front ? Font.DemiBold : Font.Normal
                            }
                        }
                    }
                }
            }

            Item {
                width: parent.width; height: 30
                SLabel { t: pal; header: true; width: 200; anchors.verticalCenter: parent.verticalCenter; text: I18n.tr("Wallpapers"); topPadding: 0 }
                SSegmented {
                    t: pal
                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    model: ["All", "Pictures", "Animated", "★ Favourites"]
                    segWidth: 88
                    current: wpPane.filter
                    onPicked: i => wpPane.filter = i
                }
            }

            Rectangle {
                width: parent.width
                height: 36
                radius: 10
                color: pal.ctrl
                border.width: 1
                border.color: wpSearchInput.activeFocus ? pal.accent : pal.cardBorder
                Row {
                    anchors.fill: parent
                    anchors.leftMargin: 12
                    anchors.rightMargin: 8
                    spacing: 8
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        text: "⌕"
                        color: pal.text3
                        font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 19
                    }
                    Item {
                        width: parent.width - 52
                        height: parent.height
                        TextInput {
                            id: wpSearchInput
                            anchors.fill: parent
                            verticalAlignment: TextInput.AlignVCenter
                            color: pal.text
                            selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                            clip: true
                            selectByMouse: true
                            onTextChanged: wpPane.searchText = text
                        }
                        Text {
                            anchors.fill: parent
                            verticalAlignment: Text.AlignVCenter
                            text: I18n.tr("Search wallpapers")
                            color: pal.text3
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                            visible: wpSearchInput.text === "" && !wpSearchInput.activeFocus
                            MouseArea { anchors.fill: parent; onClicked: wpSearchInput.forceActiveFocus() }
                        }
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        visible: wpSearchInput.text !== ""
                        text: "×"
                        color: pal.text2
                        font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 18
                        MouseArea {
                            anchors.fill: parent
                            anchors.margins: -6
                            onClicked: { wpSearchInput.clear(); wpSearchInput.forceActiveFocus(); }
                        }
                    }
                }
            }

            GridView {
                id: wpFlow
                width: parent.width
                cellWidth: Math.floor((width - 20) / 3)
                cellHeight: Math.round(cellWidth * 0.625) + 32
                height: Math.min(contentHeight, cellHeight * 3)
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                model: wpPane.shown
                ScrollBar.vertical: ScrollBar {
                    policy: ScrollBar.AsNeeded
                    width: 6
                    background: Rectangle {
                        color: pal.cardBorder
                        radius: 3
                        opacity: 0.45
                    }
                    contentItem: Rectangle {
                        color: pal.text3
                        radius: 3
                    }
                }
                delegate: Item {
                        id: wt
                        required property var modelData
                        width: wpFlow.cellWidth
                        height: wpFlow.cellHeight
                        readonly property bool cur: modelData.video ? wpPane.curVideo === modelData.path
                                                                    : (wpPane.curVideo === "" && wpPane.curStill === modelData.path)
                        Item {
                            id: wtBox
                            x: 5; y: 5
                            width: parent.width - 10; height: parent.height - 32
                            scale: wtMa.pressed ? 0.98 : 1
                            Item {
                                id: wtMask
                                anchors.fill: parent; visible: false
                                layer.enabled: true; layer.smooth: true
                                Rectangle { anchors.fill: parent; radius: 9; color: "black" }
                            }
                            Item {
                                anchors.fill: parent
                                layer.enabled: true; layer.smooth: true
                                layer.effect: MultiEffect { maskEnabled: true; maskSource: wtMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                                Rectangle { anchors.fill: parent; color: pal.ctrl }
                                Image {
                                    anchors.fill: parent
                                    source: FileUrl.fromPath(wt.modelData.video ? wt.modelData.thumb : wt.modelData.path)
                                    sourceSize.width: 260
                                    fillMode: Image.PreserveAspectCrop
                                    asynchronous: true; smooth: true
                                    opacity: status === Image.Ready ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 250 } }
                                }
                                Loader {
                                    anchors.fill: parent
                                    active: wt.modelData.video && wt.modelData.preview !== "" && wtMa.containsMouse
                                    sourceComponent: AnimatedImage {
                                        source: FileUrl.fromPath(wt.modelData.preview)
                                        sourceSize.width: Math.ceil(260 * Math.max(1, Screen.devicePixelRatio))
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true; cache: false; playing: true
                                    }
                                }
                                Rectangle {
                                    visible: wt.modelData.video
                                    x: 6; y: 6
                                    width: wtBadge.implicitWidth + 12; height: 18; radius: 9
                                    color: Qt.rgba(0, 0, 0, 0.5)
                                    Text {
                                        id: wtBadge
                                        anchors.centerIn: parent
                                        text: I18n.tr("\u25B6  Animated")
                                        color: "white"; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 9; font.weight: Font.DemiBold
                                    }
                                }
                            }
                            Rectangle {
                                anchors.fill: parent; anchors.margins: wt.cur ? -3 : 0
                                radius: wt.cur ? 12 : 9
                                color: "transparent"
                                border.width: wt.cur ? 2.5 : 1
                                border.color: wt.cur ? pal.accent : pal.cardBorder
                            }
                            MouseArea {
                                id: wtMa
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: if (root.bar) root.bar.wpApply(wt.modelData.path)
                            }
                                Rectangle {
                                    anchors.right: parent.right; anchors.top: parent.top
                                    anchors.margins: 7
                                    width: 26; height: 26; radius: 13
                                    visible: wt.modelData.fav || wtMa.containsMouse || wtFavMa.containsMouse
                                    color: Qt.rgba(0, 0, 0, wtFavMa.containsMouse ? 0.72 : 0.52)
                                    Text {
                                        anchors.centerIn: parent
                                        text: wt.modelData.fav ? "★" : "☆"
                                        color: wt.modelData.fav ? "#ffd60a" : "white"
                                        font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 16
                                    }
                                    MouseArea {
                                        id: wtFavMa
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onClicked: if (root.bar) root.bar.wpToggleFav(wt.modelData.path)
                                    }
                                }
                        }
                        Text {
                            anchors.bottom: parent.bottom
                            x: 5
                            width: parent.width - 10
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideMiddle
                            text: wt.modelData.name
                            color: wt.cur ? pal.text : pal.text2
                            font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
                        }
                }
            }
            SLabel {
                t: pal
                visible: wpPane.shown.length === 0
                text: wpPane.searchText.trim() !== "" ? I18n.tr("No wallpapers match “") + wpPane.searchText + "”."
                    : wpPane.filter === 2 ? "No animated wallpapers yet. Drop .mp4 / .webm videos into " + (root.bar ? root.bar.wpDirEff : "~/Pictures/Wallpapers") + "."
                                          : I18n.tr("Nothing here yet.")
            }
            SLabel { t: pal; text: I18n.tr("Tip: Ctrl+Alt+W opens the quick wallpaper picker, which shows animated wallpapers too.") }
        }
    }

    Component {
        id: paneAbout
        Column {
            id: aboutCol
            spacing: 10
            property bool armed: false
            Timer { id: disarm; interval: 3000; onTriggered: aboutCol.armed = false }

            SCard {
                t: pal
                Item {
                    width: parent.width
                    height: 176
                    Image {
                        x: (parent.width - width) / 2
                        y: 16
                        width: 84; height: 84
                        source: Qt.resolvedUrl("shared/assets/macshell-logo.png")
                        sourceSize.width: 256; sourceSize.height: 256
                        fillMode: Image.PreserveAspectFit
                        asynchronous: true
                        smooth: true; mipmap: true
                    }
                    Text {
                        y: 108
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: "macshell"
                        color: pal.text
                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                        font.pixelSize: 21
                        font.weight: Font.DemiBold
                    }
                    Text {
                        y: 138
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        text: I18n.tr("Version 0.5.3 \u2022 Hyprland \u2022 Quickshell")
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Configuration")
                    Text {
                        text: "~/.config/macdock"
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 13
                    }
                }
                SRow {
                    t: pal
                    title: I18n.tr("Open configuration folder")
                    SButton {
                        t: pal
                        text: I18n.tr("Open")
                        onClicked: Quickshell.execDetached(["xdg-open", root.configDir])
                    }
                }
            }

            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Install dependencies")
                    subtitle: I18n.tr("Installs everything MacShell uses (Quickshell, awww, mpvpaper, ffmpeg, wf-recorder, fonts, icons…) with your package manager, in a terminal")
                    SButton {
                        t: pal
                        text: I18n.tr("Install\u2026")
                        onClicked: {
                            var inst = Quickshell.env("HOME") + "/.local/share/macshell/install.sh";
                            root.openTerminalCommand("'" + inst.replace(/'/g, "'\\''") + "' --deps-only");
                        }
                    }
                }
            }
            SCard {
                t: pal
                SRow {
                    t: pal
                    title: I18n.tr("Reset MacShell")
                    subtitle: I18n.tr("Restore every setting to its default (appearance, Dock, Menu Bar, widgets, lock screen, input). Pinned apps and your widgets' layout are kept.")
                    SButton {
                        t: pal
                        destructive: true
                        text: aboutCol.armed ? I18n.tr("Click to Confirm") : I18n.tr("Reset\u2026")
                        onClicked: {
                            if (aboutCol.armed) { aboutCol.armed = false; root.resetSettings(); }
                            else { aboutCol.armed = true; disarm.restart(); }
                        }
                    }
                }
            }

            // ── Credits ──
            SLabel { t: pal; header: true; text: I18n.tr("Credits") }
            SCard {
                t: pal
                Repeater {
                    model: [
                        { img: "assets/credits/0-ss.jpg", name: "Rickky", gh: "0-ss",
                          role: "Owner — the menu bar, the Dock, the Liquid Glass the widgets and more... The one who actually knew what he was doing" },
                        { img: "assets/credits/vsoultann.png", name: "vSuol", gh: "vsoultann",
                          role: "Contributors — improved the Settings app, and most of the bugs you would find" }
                    ]
                    delegate: Item {
                        id: cr
                        required property var modelData
                        required property int index
                        width: parent.width; height: 72
                        Rectangle { visible: cr.y > 0.5; x: 14; width: parent.width - 14; height: 1; color: pal.sep }
                        Item {
                            id: crPic
                            x: 14; anchors.verticalCenter: parent.verticalCenter
                            width: 44; height: 44
                            Item { id: crMask; anchors.fill: parent; visible: false; layer.enabled: true; Rectangle { anchors.fill: parent; radius: width / 2; color: "black" } }
                            Image {
                                anchors.fill: parent
                                source: cr.index === 0 ? Qt.resolvedUrl("assets/credits/0-ss.jpg") : Qt.resolvedUrl("assets/credits/vsoultann.png")
                                sourceSize: Qt.size(96, 96)
                                fillMode: Image.PreserveAspectCrop; asynchronous: true; smooth: true; mipmap: true
                                layer.enabled: true
                                layer.effect: MultiEffect { maskEnabled: true; maskSource: crMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                            }
                            Rectangle { anchors.fill: parent; radius: width / 2; color: "transparent"; border.width: 1; border.color: pal.cardBorder }
                        }
                        Column {
                            x: 70; anchors.verticalCenter: parent.verticalCenter
                            width: parent.width - 70 - 90
                            spacing: 2
                            Text { text: cr.modelData.name; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                            Text { width: parent.width; text: I18n.tr(cr.modelData.role); wrapMode: Text.WordWrap; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11 }
                        }
                        Text {
                            anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter
                            text: "@" + cr.modelData.gh
                            color: pal.accent; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                            font.underline: crMa.containsMouse
                            MouseArea { id: crMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: Quickshell.execDetached(["xdg-open", "https://github.com/" + cr.modelData.gh]) }
                        }
                    }
                }
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                topPadding: 4
                text: I18n.tr("Designed by Rick.\nRebuilt on Linux by two people who could not afford the Mac.")
                color: pal.text3; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
            }

            // (keep scrolling…)
            Item { width: 1; height: 900 }

            // ── AppleCare+ — nobody asked. The button does nothing. ──
            SCard {
                t: pal
                Item {
                    width: parent.width; height: 214
                    Image {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 16
                        width: 36; height: 36
                        source: Qt.resolvedUrl(pal.dark ? "apple-logo-white.svg" : "apple-logo-black.svg")
                        sourceSize: Qt.size(72, 72); fillMode: Image.PreserveAspectFit; smooth: true
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 64
                        text: I18n.tr("Protect your MacShell with AppleCare+")
                        color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 17; font.weight: Font.DemiBold
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 90
                        width: parent.width - 60; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        text: I18n.tr("Unlimited repairs for accidental damage, 24/7 priority access to Apple experts, and battery service coverage. Same price as for a MacBook Pro.")
                        color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 136
                        text: I18n.tr("$279.00 for 3 years or $99.99/yr.")
                        color: pal.text; font.family: root.fontForWeight(Font.Medium, pal.fam); font.pixelSize: 13; font.weight: Font.Medium
                    }
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 166
                        width: 150; height: 32; radius: 16
                        color: careMa.pressed ? Qt.darker(pal.accent, 1.15) : pal.accent
                        scale: careMa.pressed ? 0.96 : 1
                        Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutQuint } }
                        Text { anchors.centerIn: parent; text: I18n.tr("Add AppleCare+"); color: "white"; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                        MouseArea { id: careMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor }
                    }
                }
            }
        }
    }
}
