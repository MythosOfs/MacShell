import QtQuick
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared"

Item {
    id: bar

    property var pal
    property string title: ""
    property bool fitMode: true
    property int zoomPercent: 100
    property bool glassOk: true
    property string fam: "Open Runde"
    property bool active: true
    property bool infoOpen: false
    property string shaderUrl: ""

    signal closeRequested()
    signal minimizeRequested()
    signal fullscreenRequested()
    signal fitRequested()
    signal rotateRequested()
    signal infoRequested()
    signal openRequested()

    function fw(w) { return Fonts.forWeight(w, fam) }

    Rectangle {
        id: shadow
        anchors.fill: glass
        anchors.margins: 0
        radius: 14
        color: bar.pal ? bar.pal.shadow : "transparent"
        opacity: 0.28
        y: 3
        z: -1
    }

    GlassSlab {
        id: glass
        anchors.fill: parent
        baseColor: bar.pal ? bar.pal.glassBase : Qt.rgba(0.17,0.17,0.18,1)
        glass: bar.glassOk
        shaderUrl: bar.shaderUrl
        dark: bar.pal ? bar.pal.dark : true
        cornerR: 14
        thickness: 18
        strengthMul: 0.8
        rim: 0.11
        grain: 0.03
        tint: 0.42
        shadowAmt: 0.35
        onFailed: bar.glassOk = false
    }

    CornerBorder {
        anchors.fill: parent
        cornerR: 14
        dark: bar.pal ? bar.pal.dark : true
        tint: bar.pal ? bar.pal.rimTint : Qt.rgba(0.54,0.6,0.71,1)
        amount: 0.9
        lineW: 0.9
    }

    // traffic lights
    Item {
        id: lights
        x: 14
        anchors.verticalCenter: parent.verticalCenter
        width: 58
        height: 14
        Row {
            spacing: 8
            Repeater {
                model: [
                    { c: bar.pal ? bar.pal.tlClose : Qt.rgba(1,0.37,0.34,1), g: "×", kind: "close", on: true },
                    { c: bar.pal ? bar.pal.tlMin : Qt.rgba(1,0.74,0.18,1), g: "−", kind: "min", on: true },
                    { c: bar.pal ? bar.pal.tlFull : Qt.rgba(0.16,0.78,0.25,1), g: "↗", kind: "full", on: true }
                ]
                delegate: Rectangle {
                    required property var modelData
                    width: 14
                    height: 14
                    radius: 7
                    readonly property bool lit: modelData.on && (bar.active || lightsMa.containsMouse)
                    color: lit ? modelData.c : (bar.pal ? bar.pal.tlOff : Qt.rgba(1, 1, 1, 0.2))
                    border.width: 1
                    border.color: lit ? Qt.darker(modelData.c, bar.pal && bar.pal.dark ? 1.12 : 1.22) : "transparent"
                    Behavior on color { ColorAnimation { duration: 200 } }
                    TLGlyph {
                        anchors.fill: parent
                        kind: parent.modelData.g
                        opacity: (lightsMa.containsMouse && parent.modelData.on) ? 1 : 0
                        Behavior on opacity { NumberAnimation { duration: 140 } }
                    }
                }
            }
        }
        MouseArea {
            id: lightsMa
            anchors.fill: parent
            hoverEnabled: true
            onClicked: mouse => {
                if (mouse.x < 22) bar.closeRequested();
                else if (mouse.x < 44) bar.minimizeRequested();
                else bar.fullscreenRequested();
            }
        }
    }

    Text {
        anchors.left: lights.right
        anchors.leftMargin: 12
        anchors.right: actions.left
        anchors.rightMargin: 12
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: bar.title
        color: bar.pal ? bar.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
        font.family: bar.fw(Font.DemiBold)
        font.pixelSize: 13
        font.weight: Font.DemiBold
        elide: Text.ElideMiddle
        maximumLineCount: 1
    }

    Row {
        id: actions
        anchors.right: parent.right
        anchors.rightMargin: 8
        anchors.verticalCenter: parent.verticalCenter
        spacing: 4

        component BarButton: Rectangle {
            id: btn
            property string label: ""
            property string glyph: ""
            property bool active: false
            signal clicked()
            width: label !== "" ? lbl.implicitWidth + 22 : 32
            height: 32
            radius: 10
            color: ma.pressed ? (bar.pal ? bar.pal.buttonPressed : Qt.rgba(1, 1, 1, 0.2))
                              : (btn.active ? (bar.pal ? bar.pal.buttonActive : Qt.rgba(1, 1, 1, 0.16))
                                            : (ma.containsMouse ? (bar.pal ? bar.pal.hover : Qt.rgba(1, 1, 1, 0.06)) : "transparent"))
            Behavior on color { ColorAnimation { duration: 120 } }
            scale: ma.pressed ? 0.97 : 1.0
            Behavior on scale { NumberAnimation { duration: 100; easing.type: Easing.OutCubic } }
            Text {
                id: lbl
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: btn.label !== "" ? btn.label : btn.glyph
                color: bar.pal ? bar.pal.fg : Qt.rgba(0.96,0.96,0.97,1)
                font.family: bar.fw(btn.label !== "" ? Font.DemiBold : Font.Normal)
                font.pixelSize: btn.label !== "" ? 12 : 16
                font.weight: btn.label !== "" ? Font.DemiBold : Font.Normal
                font.features: ({ "tnum": 1 })
            }
            MouseArea {
                id: ma
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: btn.clicked()
            }
        }

        BarButton {
            label: bar.fitMode ? I18n.tr("Fit") : bar.zoomPercent + " %"
            onClicked: bar.fitRequested()
        }
        BarButton {
            glyph: "↻"
            onClicked: bar.rotateRequested()
        }
        BarButton {
            glyph: "i"
            active: bar.infoOpen
            onClicked: bar.infoRequested()
        }
        BarButton {
            glyph: "⌕"
            onClicked: bar.openRequested()
        }
    }
}
