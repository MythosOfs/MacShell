import QtQuick
import "shared"

Item {
    property var barCtx: null

        id: pl
        property var t
        property var gx
        property string text: ""
        property bool strong: false
        signal clicked()
        width: plText.implicitWidth + 32; height: 28
        GGlass { anchors.fill: parent; gx: pl.gx; cornerR: 14; thickness: 14; strengthMul: 0.6; shadowAmt: 0; flatInner: 1 }
        Rectangle { anchors.fill: parent; radius: 14; visible: pl.t.dark; color: Qt.rgba(0, 0, 0, 0.5) }     // same as CCTile
        CornerBorder { z: 2; anchors.fill: parent; cornerR: 14; dark: pl.gx.dark; tint: pl.gx.borderTint; amount: pl.gx.borderAmount; lineW: 0.8 }
        Rectangle {
            anchors.fill: parent; radius: 14
            color: pla.containsMouse ? (pl.t.dark ? Qt.rgba(1, 1, 1, 0.04) : Qt.rgba(1, 1, 1, 0.09)) : Qt.rgba(1, 1, 1, 0)
        }
        Text {
            id: plText
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: pl.text
            color: pl.t.fg; font.family: barCtx.fontForWeight((pl.strong ? Font.DemiBold : Font.Normal), pl.t.fam); font.pixelSize: 12
            font.weight: pl.strong ? Font.DemiBold : Font.Normal
        }
        MouseArea { id: pla; anchors.fill: parent; hoverEnabled: true; onClicked: pl.clicked() }
    
}
