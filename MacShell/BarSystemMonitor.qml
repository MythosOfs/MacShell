// System Monitor item in the menu bar (CPU, RAM, GPU, Disk, Temp, Net), built while it is switched on (MacBarScreen.qml).
import QtQuick
import Quickshell

Item {
    id: sysResBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    // light mode: a mid orange, 3:1 on a bright and on a dark bar (the red already is)
    readonly property color warnOrange: barBpal.dark ? "#FF9F0A" : "#CC7A00"
    width: sysResRow.width + 12
    height: 28
    Rectangle {
        anchors.centerIn: parent
        width: parent.width - 2; height: parent.height - 6; radius: 6
        color: (ui.pop === "sys" || sysResMouse.containsMouse) ? barBpal.hover : "transparent"
    }
    Row {
        id: sysResRow
        anchors.centerIn: parent
        spacing: 6
        // every value switched off (or none available): keep a symbol, else the item and its popover cannot be reached
        Glyph {
            anchors.verticalCenter: parent.verticalCenter
            visible: !(barRef.showCpu || barRef.showRam || (barRef.showGpu && barRef.hasGpu) || barRef.showDisk || (barRef.showTemp && barRef.hasTemp) || barRef.showNet)
            width: 14; height: 14
            kind: "cpu"
            color: barBpal.fg2
        }
        // CPU
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showCpu
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "cpu"
                color: barRef.cpuUsage > 85 ? "#FF453A" : (barRef.cpuUsage > 60 ? sysResBtn.warnOrange : barBpal.fg2)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.cpuUsage + "%"
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
        // RAM
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showRam
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "ram"
                color: barRef.ramUsage > 85 ? "#FF453A" : (barRef.ramUsage > 75 ? sysResBtn.warnOrange : barBpal.fg2)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.ramUsage + "%"
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
        // GPU
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showGpu && barRef.hasGpu
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "gpu"
                color: barRef.gpuUsage > 85 ? "#FF453A" : (barRef.gpuUsage > 60 ? sysResBtn.warnOrange : barBpal.fg2)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.gpuUsage + "%"
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
        // Disk
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showDisk
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "disk"
                color: barRef.diskUsage > 90 ? "#FF453A" : (barRef.diskUsage > 75 ? sysResBtn.warnOrange : barBpal.fg2)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.diskUsage + "%"
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
        // Temp
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showTemp && barRef.hasTemp
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "temp"
                color: barRef.cpuTemp > 80 ? "#FF453A" : (barRef.cpuTemp > 68 ? sysResBtn.warnOrange : barBpal.fg2)
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.cpuTemp + "°C"
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
        // Net
        Row {
            spacing: 3
            anchors.verticalCenter: parent.verticalCenter
            visible: barRef.showNet
            Glyph {
                anchors.verticalCenter: parent.verticalCenter
                width: 14; height: 14
                kind: "net"
                color: barBpal.fg2
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: barRef.netSpeed
                color: barBpal.fg
                font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
            }
        }
    }
    MouseArea {
        id: sysResMouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        acceptedButtons: Qt.LeftButton | Qt.RightButton
        onClicked: mouse => {
            if (mouse.button === Qt.RightButton) {
                if (barRef.hub && barRef.hub.dialogs) barRef.hub.dialogs.openActivity();
                else Quickshell.execDetached(["sh", "-c", "set -f; flatpak run org.gnome.SystemMonitor 2>/dev/null || gnome-system-monitor 2>/dev/null || btop 2>/dev/null || htop 2>/dev/null || $1 -e btop || $1 -e htop", "sh", barRef.terminal || "kitty"]);
            } else {
                ui.openPop("sys", sysResBtn.mapToItem(ui, 0, 0).x + sysResBtn.width / 2);
            }
        }
    }
}
