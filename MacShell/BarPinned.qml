// Control Center controls pinned to the menu bar, built while at least one is pinned (MacBarScreen.qml).
import QtQuick
import "shared"

Row {
    id: ccPinSlot
    property var barRef: null
    property var barBpal: null
    property var rightRow: null
    height: 28
    Repeater {
        model: barRef.barPinned
        delegate: Item {
            id: pinItem
            required property string modelData
            readonly property bool on: !!barRef.barActive[modelData]
            width: 28; height: 28
            opacity: rightRow.dragId === "ccPinned" && rightRow.dragSub === modelData && rightRow.dragHideArmed ? 0.45 : 1
            Rectangle {
                anchors.centerIn: parent
                width: parent.width - 2; height: parent.height - 6; radius: 6
                color: pinMa.containsMouse ? barBpal.hover : "transparent"
            }
            Glyph {
                visible: pinItem.modelData !== "timer"
                anchors.centerIn: parent; width: 16; height: 16
                kind: pinItem.modelData === "record" && barRef.recording ? "stoprec" : barRef.ccPinGlyph(pinItem.modelData)
                color: pinItem.modelData === "record" && pinItem.on ? "#FF453A" : (pinItem.on ? barBpal.fg : barBpal.fg2)
            }
            ClockGlyph {
                visible: pinItem.modelData === "timer"
                anchors.centerIn: parent; width: 15; height: 15
                kind: "timer"; color: pinItem.on ? barBpal.fg : barBpal.fg2
            }
            MouseArea {
                id: pinMa
                anchors.fill: parent
                hoverEnabled: true
                onClicked: rightRow.pinClick(pinItem.modelData)
            }
        }
    }
}
