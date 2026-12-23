import QtQuick
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared"
import "zoom_math.js" as ZoomMath

Item {
    id: pill

    property var pal
    property bool glassOk: true
    property string fam: "Open Runde"
    property string shaderUrl: ""
    property real zoom: 1
    property real minZoom: 0.1
    property real maxZoom: 32
    property int zoomPercent: 100
    property bool canPrev: false
    property bool canNext: false
    property bool menuOpen: false
    property var presets: ["Fit", "25 %", "50 %", "100 %", "200 %", "400 %"]

    signal prevRequested()
    signal nextRequested()
    signal zoomRequested(real z)
    signal presetRequested(string preset)
    signal menuToggled()

    implicitHeight: 44
    implicitWidth: row.implicitWidth + 20

    function fw(w) { return Fonts.forWeight(w, fam) }
    function zoomToT(z) {
        var lo = Math.log(Math.max(0.001, minZoom));
        var hi = Math.log(Math.max(0.001, maxZoom));
        if (hi <= lo) return 0;
        return Math.max(0, Math.min(1, (Math.log(Math.max(0.001, z)) - lo) / (hi - lo)));
    }
    function tToZoom(t) {
        var lo = Math.log(Math.max(0.001, minZoom));
        var hi = Math.log(Math.max(0.001, maxZoom));
        return Math.exp(lo + (hi - lo) * Math.max(0, Math.min(1, t)));
    }

    Rectangle {
        anchors.fill: glass
        radius: 14
        color: pill.pal ? pill.pal.shadow : "transparent"
        opacity: 0.28
        y: 3
        z: -1
    }

    GlassSlab {
        id: glass
        anchors.fill: parent
        baseColor: pill.pal ? pill.pal.glassBase : Qt.rgba(0.17,0.17,0.18,1)
        glass: pill.glassOk
        shaderUrl: pill.shaderUrl
        dark: pill.pal ? pill.pal.dark : true
        cornerR: 14
        thickness: 18
        strengthMul: 0.8
        rim: 0.11
        grain: 0.03
        tint: 0.42
        shadowAmt: 0.35
        onFailed: pill.glassOk = false
    }

    CornerBorder {
        anchors.fill: parent
        cornerR: 14
        dark: pill.pal ? pill.pal.dark : true
        tint: pill.pal ? pill.pal.rimTint : Qt.rgba(0.54,0.6,0.71,1)
        amount: 0.9
        lineW: 0.9
    }

    Row {
        id: row
        anchors.centerIn: parent
        spacing: 6

        component PillButton: Rectangle {
            id: pb
            property string glyph: ""
            property bool active: true
            signal clicked()
            width: 32
            height: 32
            radius: 10
            opacity: pb.active ? 1 : 0.35
            color: pma.pressed ? (pill.pal ? pill.pal.buttonPressed : Qt.rgba(1, 1, 1, 0.2))
                               : (pma.containsMouse && pb.active ? (pill.pal ? pill.pal.hover : Qt.rgba(1, 1, 1, 0.06)) : "transparent")
            Behavior on color { ColorAnimation { duration: 120 } }
            scale: pma.pressed ? 0.97 : 1.0
            Behavior on scale { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }
            Text {
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: pb.glyph
                color: pill.pal ? pill.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                font.family: pill.fw(Font.DemiBold)
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            MouseArea {
                id: pma
                anchors.fill: parent
                hoverEnabled: true
                enabled: pb.active
                cursorShape: Qt.PointingHandCursor
                onClicked: pb.clicked()
            }
        }

        PillButton {
            glyph: "‹"
            active: pill.canPrev
            onClicked: pill.prevRequested()
        }
        PillButton {
            glyph: "›"
            active: pill.canNext
            onClicked: pill.nextRequested()
        }

        Rectangle {
            width: 1
            height: 20
            color: pill.pal ? pill.pal.sep : Qt.rgba(1, 1, 1, 0.12)
            anchors.verticalCenter: parent.verticalCenter
        }

        PillButton {
            glyph: "−"
            onClicked: pill.zoomRequested(ZoomMath.clampZoom(pill.zoom / 1.25, pill.minZoom))
        }

        Item {
            id: slider
            width: 124
            height: 32
            anchors.verticalCenter: parent.verticalCenter

            Rectangle {
                id: track
                x: 8
                width: parent.width - 16
                height: 4
                radius: 2
                anchors.verticalCenter: parent.verticalCenter
                color: pill.pal ? pill.pal.track : Qt.rgba(1, 1, 1, 0.2)
            }
            Rectangle {
                x: 8
                width: Math.max(4, (parent.width - 16) * pill.zoomToT(pill.zoom))
                height: 4
                radius: 2
                anchors.verticalCenter: parent.verticalCenter
                color: pill.pal ? pill.pal.accent : Qt.rgba(0.04,0.52,1,1)
            }
            Rectangle {
                id: knob
                width: 12
                height: 12
                radius: 6
                anchors.verticalCenter: parent.verticalCenter
                x: 8 + (slider.width - 16) * pill.zoomToT(pill.zoom) - width / 2
                color: pill.pal ? pill.pal.knob : Qt.rgba(1,1,1,1)
                border.width: 1
                border.color: pill.pal ? pill.pal.knobBorder : Qt.rgba(0, 0, 0, 0.18)
            }
            MouseArea {
                id: sliderMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                function apply(mx) {
                    var t = (mx - 8) / Math.max(1, slider.width - 16);
                    pill.zoomRequested(ZoomMath.clampZoom(pill.tToZoom(t), pill.minZoom));
                }
                onPressed: mouse => apply(mouse.x)
                onPositionChanged: mouse => { if (pressed) apply(mouse.x); }
            }
        }

        PillButton {
            glyph: "+"
            onClicked: pill.zoomRequested(ZoomMath.clampZoom(pill.zoom * 1.25, pill.minZoom))
        }

        Rectangle {
            id: pctBtn
            width: pctText.implicitWidth + 20
            height: 32
            radius: 10
            color: pctMa.pressed ? (pill.pal ? pill.pal.buttonPressed : Qt.rgba(1, 1, 1, 0.2))
                                 : (pill.menuOpen || pctMa.containsMouse ? (pill.pal ? pill.pal.hover : Qt.rgba(1, 1, 1, 0.06)) : "transparent")
            Behavior on color { ColorAnimation { duration: 120 } }
            Text {
                id: pctText
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: pill.zoomPercent + " %"
                color: pill.pal ? pill.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                font.family: pill.fw(Font.DemiBold)
                font.pixelSize: 12
                font.weight: Font.DemiBold
                font.features: { "tnum": 1 }
            }
            MouseArea {
                id: pctMa
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: pill.menuToggled()
            }
        }
    }

    // preset menu above the pill
    Item {
        id: menu
        visible: pill.menuOpen
        opacity: pill.menuOpen ? 1 : 0
        x: Math.max(0, Math.min(pill.width - width, pctBtn.mapToItem(pill, 0, 0).x + pctBtn.width - width))
        y: -height - 10
        width: 132
        height: menuCol.implicitHeight + 12
        Behavior on opacity { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
        scale: pill.menuOpen ? 1.0 : 0.96
        transformOrigin: Item.BottomRight
        Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

        Rectangle {
            anchors.fill: parent
            radius: 12
            color: pill.pal ? pill.pal.shadow : "transparent"
            opacity: 0.3
            y: 3
            z: -1
        }
        GlassSlab {
            anchors.fill: parent
            baseColor: pill.pal ? pill.pal.glassBase : Qt.rgba(0.17,0.17,0.18,1)
            glass: pill.glassOk
            shaderUrl: pill.shaderUrl
            dark: pill.pal ? pill.pal.dark : true
            cornerR: 12
            thickness: 14
            strengthMul: 0.7
            rim: 0.11
            grain: 0.03
            tint: 0.42
            shadowAmt: 0.35
            onFailed: pill.glassOk = false
        }
        CornerBorder {
            anchors.fill: parent
            cornerR: 12
            dark: pill.pal ? pill.pal.dark : true
            tint: pill.pal ? pill.pal.rimTint : Qt.rgba(0.54,0.6,0.71,1)
            amount: 0.9
            lineW: 0.9
        }
        Column {
            id: menuCol
            x: 6
            y: 6
            width: parent.width - 12
            Repeater {
                model: pill.presets
                delegate: Rectangle {
                    id: mi
                    required property var modelData
                    width: menuCol.width
                    height: 28
                    radius: 8
                    color: miMa.containsMouse ? (pill.pal ? pill.pal.hover : Qt.rgba(1, 1, 1, 0.08)) : "transparent"
                    Text {
                        anchors.left: parent.left
                        anchors.leftMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: mi.modelData === "Fit" ? I18n.tr("Fit") : mi.modelData
                        color: pill.pal ? pill.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                        font.family: pill.fw(Font.Normal)
                        font.pixelSize: 12
                        font.features: { "tnum": 1 }
                    }
                    MouseArea {
                        id: miMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: pill.presetRequested(mi.modelData)
                    }
                }
            }
        }
    }
}
