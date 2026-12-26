import QtQuick
import "shared/Fonts.js" as Fonts
import "shared"

Item {
    property var barCtx: null

        id: btn
        // NOTE: this used to be `component CCButton: CCTile`. An inline component that extends another inline component
        // of the same file is rejected by some Qt versions ("CCButton is not a type"), so it now wraps a CCTile instead.
        property var t
        property var gx
        property bool on: false
        property string onTint: ""
        signal clicked()
        readonly property bool hovered: tile.hovered
        readonly property bool whole: on && width <= 110
        readonly property color fg: whole ? Qt.rgba(0.07, 0.07, 0.09, 1) : t.fg
        readonly property color fg2: whole ? Qt.rgba(0.07, 0.07, 0.09, 0.55) : t.fg2
        scale: tile.pressed ? 0.97 : 1
        Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutBack; easing.overshoot: 2.4 } }
        CCTile { barCtx: btn.barCtx;
            id: tile
            anchors.fill: parent
            t: btn.t; gx: btn.gx
            on: btn.on; onTint: btn.onTint
            clickable: true
            radius: btn.radius
            scale: 1
            onClicked: btn.clicked()
        }
        property string kind: ""
        property real level: 3
        property string title: ""
        property string subtitle: ""
        property bool hasArrow: false
        signal arrowClicked()
        readonly property bool isSmall: width <= 110
        readonly property bool isBig: !isSmall && height > 100
        readonly property bool isWide: !isSmall && !isBig
        readonly property bool arrowOn: hasArrow && !isSmall
        readonly property bool arrowShown: arrowOn && hovered
        readonly property real radius: isBig ? 30 : 34

        CCBtn { barCtx: btn.barCtx;
            id: btnIcon
            plain: true
            t: btn.t; gx: btn.gx
            d: btn.isBig ? 44 : 36
            x: btn.isSmall ? (btn.width - width) / 2 : 10
            y: btn.isBig ? 12 : (btn.height - height) / 2
            kind: btn.kind; level: btn.level
            on: btn.on; onTint: btn.onTint
        }
        Column {
            visible: !btn.isSmall
            x: btn.isBig ? 14 : 54
            y: btn.isBig ? btn.height - height - 13 : (btn.height - height) / 2
            property real rightReserve: btn.arrowShown && btn.isWide ? 28 : 12
            Behavior on rightReserve { NumberAnimation { duration: (barCtx && barCtx.reduceMotion) ? 0 : 180; easing.type: Easing.OutCubic } }
            width: Math.max(0, btn.width - x - rightReserve)
            spacing: 1
            MorphText {
                animateWidth: false; duration: 420
                width: parent.width; elide: Text.ElideRight; maximumLineCount: 2
                text: btn.title; color: btn.fg
                font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
            }
            MorphText {
                animateWidth: false; duration: 420
                width: parent.width; elide: Text.ElideRight
                visible: btn.subtitle !== ""
                text: btn.subtitle; color: btn.fg2
                font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
            }
        }
        // the arrow: right edge of a wide tile, top-right of a big one
        Item {
            id: btnArrow
            visible: btn.arrowOn
            width: 40
            height: btn.isBig ? 44 + 24 : btn.height
            x: btn.width - width; y: 0
            opacity: btn.hovered ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
            Glyph {
                width: 14; height: 14
                x: parent.width - 8 - width
                y: btn.isBig ? 12 + (44 - height) / 2 : (parent.height - height) / 2
                kind: "chevR"
                color: btn.fg2
                scale: arrowMa.containsMouse ? 1.18 : 1
                Behavior on scale { NumberAnimation { duration: 160; easing.type: Easing.OutBack; easing.overshoot: 2.4 } }
            }
            MouseArea {
                id: arrowMa
                anchors.fill: parent
                enabled: btnArrow.opacity > 0.2
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: btn.arrowClicked()
            }
        }
    
}
