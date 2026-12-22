// Active Focus mode indicator pill in the menu bar, built while it is shown (MacBarScreen.qml).
import QtQuick
import "shared/I18n.js" as I18n

Item {
    id: focusPillBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    readonly property var prof: barRef.activeFocusProfile
    width: focusPillRect.width + 6
    height: 28
    Rectangle {
        id: focusPillRect
        anchors.centerIn: parent
        height: 20; radius: 10
        width: focusPillRow.implicitWidth + 14
        readonly property color tintC: focusPillBtn.prof ? Qt.color(focusPillBtn.prof.color) : "#AF52DE"
        color: focusPillBtn.prof ? Qt.rgba(tintC.r, tintC.g, tintC.b, 0.24) : "transparent"
        border.width: focusPillBtn.prof ? 1 : 0
        border.color: Qt.rgba(tintC.r, tintC.g, tintC.b, 0.55)
        Row {
            id: focusPillRow
            anchors.centerIn: parent
            spacing: 4
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 12; height: 12
                kind: focusPillBtn.prof ? focusPillBtn.prof.glyph : "moon"
                color: barBpal.fg
            }
            Text {
                visible: focusPillBtn.prof !== null
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: focusPillBtn.prof ? I18n.tr(focusPillBtn.prof.name) : ""
                color: barBpal.fg
                font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam)
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }
        }
    }
    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        cursorShape: Qt.PointingHandCursor
        onClicked: mouse => {
            if (mouse.button === Qt.RightButton) barRef.setFocusMode("", false);
            else { ui.ccPage = "focus"; ui.openPop("cc", 0); }
        }
    }
}
