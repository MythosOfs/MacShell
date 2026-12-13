import QtQuick

Item {
    property var barCtx: null
    property var panelPalCtx: null

        id: chip
        property string label: ""
        property bool on: false
        signal picked()
        width: chipText.implicitWidth + 24
        height: 28
        scale: chipMa.pressed ? 0.96 : 1
        Behavior on scale { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 110; easing.type: Easing.OutCubic } }
        Rectangle {
            anchors.fill: parent; radius: 14
            color: chip.on ? barCtx.accent : (chipMa.containsMouse ? panelPalCtx.hover : (panelPalCtx.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.05)))
            Behavior on color { ColorAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }
        }
        Text {
            id: chipText
            anchors.centerIn: parent
            text: chip.label
            textFormat: Text.PlainText
            color: chip.on ? "white" : panelPalCtx.fg2
            font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam); font.pixelSize: 13; font.weight: Font.Medium
        }
        MouseArea { id: chipMa; anchors.fill: parent; anchors.margins: -3; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: chip.picked() }
    
}
