// The shared System Settings controls (cards, rows, switches, sliders, buttons, fields, theme tiles, sidebar glyphs) of
// SettingsWindow.qml and its SettingsPane*.qml pages, used as SettingsControls.SCard { t: pal } etc.
// `t` is SettingsWindow's palette; it also carries the window (t.win), the Dock (t.dock) and the window frame (t.frame).
import QtQuick
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared"

QtObject {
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

    // The magnifier at the left end of a search field
    component SSearchIcon: Item {
        id: si
        required property var t
        width: 14; height: 14
        Rectangle {
            width: 9; height: 9; radius: 4.5
            color: "transparent"
            border.width: 2
            border.color: si.t.text3
        }
        Rectangle {
            x: 8; y: 9
            width: 5; height: 1.6; radius: 0.8
            color: si.t.text3
            rotation: 45
            transformOrigin: Item.Left
        }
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
        // no room for the title beside a wide control: the control moves below the text
        readonly property bool stacked: title !== "" && slot.width > 0 && width - textCol.x - slot.width - 28 < 110
        height: stacked ? textCol.height + slot.height + 28 : Math.max(40, textCol.height + 20, slot.height + 16)

        // a settings-search hit just jumped here: a soft accent wash that fades out
        Rectangle {
            anchors.fill: parent
            anchors.margins: 4              // inset so it stays inside the card's rounded corners
            radius: 8
            color: r.t.accent
            opacity: r.t.win.flashTitle !== "" && r.title === r.t.win.flashTitle ? 0.16 : 0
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
            anchors.verticalCenterOffset: r.stacked ? -(slot.height + 8) / 2 : 0
            width: Math.max(0, r.stacked ? r.width - x - 14 : r.width - x - slot.width - 28)
            spacing: 2
            Text {
                width: parent.width
                textFormat: Text.PlainText
                text: r.title
                elide: Text.ElideRight
                color: r.t.text
                font.family: r.t.dock.fontForWeight(Font.Normal, r.t.fam)
                font.pixelSize: 13
            }
            Text {
                visible: r.subtitle !== ""
                width: parent.width
                textFormat: Text.PlainText
                text: r.subtitle
                wrapMode: r.subtitleOneLine ? Text.NoWrap : Text.WordWrap
                elide: r.subtitleOneLine ? Text.ElideMiddle : Text.ElideNone
                color: r.t.text2
                font.family: r.t.dock.fontForWeight(Font.Normal, r.t.fam)
                font.pixelSize: 12
            }
        }
        Item {
            id: slot
            anchors.right: parent.right
            anchors.rightMargin: 14
            anchors.verticalCenter: parent.verticalCenter
            anchors.verticalCenterOffset: r.stacked ? (textCol.height + 8) / 2 : 0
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
        textFormat: Text.PlainText
        color: header ? t.text : t.text2
        font.family: t.dock.fontForWeight((header ? Font.DemiBold : Font.Normal), t.fam)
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
        glass: t.dock.settingsGlass
        shaderUrl: t.dock.glassShaderUrl
        glassLiquid: t.dock.glassLiquid
        glassRim: t.dock.glassRim
        glassGrain: t.dock.glassGrain
        glassTint: t.dock.glassOpacity
        borderTint: t.dock.bar ? t.dock.bar.menuBorderColor : "#8A9AB5"
        onGlassFailed: t.dock.glassState = "failed"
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
        glass: t.dock.settingsGlass
        shaderUrl: t.dock.glassShaderUrl
        glassLiquid: t.dock.glassLiquid
        glassRim: t.dock.glassRim
        glassGrain: t.dock.glassGrain
        glassTint: t.dock.glassOpacity
        borderTint: t.dock.bar ? t.dock.bar.menuBorderColor : "#8A9AB5"
        opacity: enabled ? 1 : 0.55
        onGlassFailed: t.dock.glassState = "failed"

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
            textFormat: Text.PlainText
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
        glass: t.dock.settingsGlass
        shaderUrl: t.dock.glassShaderUrl
        glassLiquid: t.dock.glassLiquid
        glassRim: t.dock.glassRim
        glassGrain: t.dock.glassGrain
        glassTint: t.dock.glassOpacity
        borderTint: t.dock.bar ? t.dock.bar.menuBorderColor : "#8A9AB5"
        onGlassFailed: t.dock.glassState = "failed"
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
            textFormat: Text.PlainText
            text: b.text
            color: b.destructive ? b.t.danger : b.t.text
            font.family: b.t.dock.fontForWeight(Font.Normal, b.t.fam)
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
        signal cancelled()
        width: 240; height: 24; radius: 6
        color: t.ctrl
        border.width: 1
        border.color: t.cardBorder
        function focusInput() { fin.forceActiveFocus(); }
        function discardInput() { fin.text = Qt.binding(function () { return f.value; }); fin.focus = false; }
        TextInput {
            id: fin
            anchors.fill: parent
            anchors.leftMargin: 8; anchors.rightMargin: 8
            verticalAlignment: TextInput.AlignVCenter
            clip: true
            selectByMouse: true
            color: f.t.text
            selectionColor: f.t.accent
            font.family: f.t.dock.fontForWeight(Font.Normal, f.t.fam)
            font.pixelSize: 12
            text: f.value
            onEditingFinished: {
                if (f.t.win.escapeCancel) { f.t.win.escapeCancel = false; fin.text = Qt.binding(function () { return f.value; }); return; }
                if (text !== f.value) f.committed(text.trim());
            }
            // Escape cancels the edit: restore the saved value before the focus loss can commit it
            Keys.onEscapePressed: ev => {
                f.t.win.escapeCancel = true;
                fin.text = Qt.binding(function () { return f.value; });
                f.cancelled();
                f.t.frame.forceActiveFocus();
                ev.accepted = true;
            }
        }
        Text {
            visible: fin.text === ""
            x: 8; width: parent.width - 16
            anchors.verticalCenter: parent.verticalCenter
            elide: Text.ElideMiddle
            textFormat: Text.PlainText
            text: f.placeholder
            color: f.t.text2
            font.family: f.t.dock.fontForWeight(Font.Normal, f.t.fam)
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
            textFormat: Text.PlainText
            text: I18n.tr(tile.label)
            color: tile.t.text
            font.family: tile.t.dock.fontForWeight(Font.Normal, tile.t.fam)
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
                    textFormat: Text.PlainText
                    text: "i"
                    color: "white"
                    font.family: Fonts.forWeight(Font.Bold, gl.fam); font.pixelSize: 10
                    font.bold: true
                }
            }
        }
    }
}
