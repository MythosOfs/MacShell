// Battery item in the menu bar (energy mode badge, percentage, battery), built while it is shown (MacBarScreen.qml).
import QtQuick

Item {
    id: batBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    width: batRow.width + 14; height: 28
    Rectangle {
        anchors.centerIn: parent
        width: parent.width - 2; height: parent.height - 6; radius: 7
        color: ui.pop === "bat" ? barBpal.hover : "transparent"
    }
    Row {
        id: batRow
        anchors.centerIn: parent
        spacing: 5
        Glyph {
            visible: barRef.energyBadge !== ""
            anchors.verticalCenter: parent.verticalCenter
            width: 15; height: 15
            kind: barRef.energyBadge
            level: barRef.energyProfile === "performance" ? 2 : 1
            color: barRef.energyProfile === "power-saver" ? (barBpal.dark ? "#FFD60A" : "#7A5600") : (barRef.energyProfile === "performance" ? (barBpal.dark ? "#FF9F0A" : "#8F4B00") : barBpal.fg)
        }
        Text {
            id: batPctText
            visible: barRef.showBatteryPercent && barRef.hasBattery
            anchors.verticalCenter: parent.verticalCenter
            // room for "100%" so the icons beside it do not shift as the charge changes
            width: Math.ceil(Math.max(implicitWidth, batPctFull.advanceWidth))
            horizontalAlignment: Text.AlignRight
            textFormat: Text.PlainText
            text: barRef.batPct + "%"
            color: barBpal.fg
            font.family: barRef.fontForWeight(Font.Normal, barBpal.fam); font.pixelSize: 12
            TextMetrics { id: batPctFull; font: batPctText.font; text: "100%" }
        }
        Item {
            visible: barRef.hasBattery
            anchors.verticalCenter: parent.verticalCenter
            width: 25; height: 12
            Rectangle {
                id: bbody
                width: 22; height: 12; radius: 3.5
                color: "transparent"
                border.width: 1
                border.color: barBpal.fg2
                Rectangle {
                    x: 1.5; y: 1.5
                    width: Math.max(2, (parent.width - 3) * Math.min(1, barRef.batPct / 100))
                    height: parent.height - 3
                    radius: 2
                    color: barRef.charging ? (barBpal.dark ? "#30D158" : "#1B7A33") : (barRef.batPct <= 15 ? (barBpal.dark ? "#FF453A" : "#B3001B") : barBpal.fg)
                }
            }
            Rectangle { x: 23; y: 4; width: 2; height: 4; radius: 1; color: barBpal.fg2 }
            Glyph {
                visible: barRef.charging
                anchors.centerIn: bbody
                width: 9; height: 9
                kind: "bolt"
                color: barBpal.dark ? "#111" : "#fff"
            }
        }
    }
    MouseArea { anchors.fill: parent; onClicked: ui.openPop("bat", batBtn.mapToItem(ui, 0, 0).x + batBtn.width / 2) }
}
