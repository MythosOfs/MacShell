// The menu bar's tray icons and their collapse arrow, built while an allowed tray item exists (MacBarScreen.qml).
import QtQuick
import Quickshell.Services.SystemTray

Row {
    id: traySlot
    property var barRef: null
    property var ui: null
    property var barBpal: null
    height: 28
    spacing: 0

    Repeater {
        model: barRef.showTray ? SystemTray.items : null
        delegate: Item {
            id: tray
            required property var modelData
            // Settings › Menu Bar › "Allow in the Menu Bar" can keep an app out of the tray
            readonly property bool allowed: barRef.trayAllowed(modelData)
            readonly property bool shown: allowed && (ui.trayExpanded || !barRef.trayCollapse)
            visible: allowed
            width: shown ? 26 : 0; height: 28
            opacity: shown ? 1 : 0
            clip: true
            enabled: shown
            Behavior on width { NumberAnimation { duration: barRef.reduceMotion ? 0 : 220; easing.type: Easing.OutCubic } }
            Behavior on opacity { NumberAnimation { duration: barRef.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
            Rectangle {
                anchors.centerIn: parent
                width: parent.width - 2
                height: parent.height - 6
                radius: 6
                color: (ui.pop === "tray" && ui.trayItem === tray.modelData) ? barBpal.hover : "transparent"
                border.width: barRef.showBorders ? 1 : 0
                border.color: barBpal.dark ? barRef.a11yBorderDark : barRef.a11yBorderLight
            }
            Image {
                id: trayImg
                anchors.centerIn: parent
                width: 16; height: 16
                source: tray.modelData.icon
                sourceSize: Qt.size(32, 32)
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                smooth: true
            }
            Glyph {
                visible: trayImg.status === Image.Error
                anchors.centerIn: parent
                width: 14; height: 14
                kind: "monitor"
                color: barBpal.fg
            }
            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
                hoverEnabled: true
                onContainsMouseChanged: ui.tipHover(tray.modelData, containsMouse, tray.mapToItem(ui, tray.width / 2, 0).x)
                onPressed: ui.tipDismiss()
                onClicked: mouse => {
                    var p = tray.mapToItem(ui, 0, 0);
                    if (mouse.button === Qt.RightButton || (mouse.button === Qt.LeftButton && tray.modelData.onlyMenu))
                        ui.openTray(tray.modelData, p.x);
                    else {
                        ui.pop = "";
                        if (mouse.button === Qt.MiddleButton) tray.modelData.secondaryActivate();
                        else tray.modelData.activate();
                    }
                }
            }
        }
    }

    // arrow that opens and closes the collapsed tray
    Item {
        visible: barRef.showTray && barRef.trayCollapse && barRef.trayAllowedCount > 0
        width: visible ? 24 : 0
        height: 28
        Glyph {
            anchors.centerIn: parent
            width: 16; height: 16
            kind: "chevrons"
            level: ui.trayExpanded ? 1 : 0
            Behavior on level { NumberAnimation { duration: barRef.reduceMotion ? 0 : 260; easing.type: Easing.OutCubic } }
            color: barBpal.fg2
        }
        MouseArea {
            anchors.fill: parent
            onClicked: ui.trayExpanded = !ui.trayExpanded
        }
    }
}
