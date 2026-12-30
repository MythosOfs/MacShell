import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units

                Item {
    property var barRef: null
    property var uiRef: null
    property var panelPalRef: null
                    id: sysPop
                    z: 10
                    width: 320
                    height: sysCol.height + 26
                    property real mx: 0
                    // warning colours of the numbers (the bars keep the system colours): 4.5:1 on light and dark glass
                    readonly property color warnRed: panelPalRef.dark ? "#FF453A" : "#A8000F"
                    readonly property color warnOrange: panelPalRef.dark ? "#FF9F0A" : "#7A4100"
                    readonly property bool latchOn: !!uiRef && uiRef.pop === "sys"
                    onLatchOnChanged: if (latchOn) mx = uiRef.menuX
                    function openActivity() {
                        uiRef.pop = "";
                        if (barRef.hub && barRef.hub.dialogs) barRef.hub.dialogs.openActivity();
                        else Quickshell.execDetached(["sh", "-c",
                            "flatpak run org.gnome.SystemMonitor 2>/dev/null || gnome-system-monitor 2>/dev/null || btop 2>/dev/null || htop 2>/dev/null || \"$1\" -e btop || \"$1\" -e htop",
                            "sh", barRef.terminal || "kitty"]);
                    }
                    // menuX is the middle of the bar item; the scale shrinks around the top middle, so the clamp works on the drawn width
                    readonly property real drawnW: width * barRef.barPopupScale
                    x: Math.max(6, Math.min(uiRef.width - drawnW - 8, sysPop.mx - drawnW / 2)) - (width - drawnW) / 2
                    y: barRef.barH + 6
                    opacity: uiRef.pop === "sys" ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (uiRef.pop === "sys" ? 1 : 0.96)
                    transformOrigin: Item.Top
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.panelDarkMode
                        bx: sysPop.x; by: sysPop.y
                        cornerR: 22
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: 0.55 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 42
                        veil: 1.7 * barRef.glassIntensity      // above the other popovers: coloured numbers need a calmer ground
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 22
                        dark: barRef.panelDarkMode
                        tint: barRef.menuBorderColor
                    }

                    MouseArea { anchors.fill: parent }      // clicks inside don't close the popover

                    Column {
                        id: sysCol
                        x: 14; y: 13
                        width: parent.width - 28
                        spacing: 11

                        // Header
                        Item {
                            width: parent.width; height: 28
                            Row {
                                spacing: 8
                                anchors.verticalCenter: parent.verticalCenter
                                Glyph {
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 18; height: 18
                                    kind: "cpu"
                                    color: panelPalRef.fg
                                }
                                Column {
                                    spacing: 1
                                    anchors.verticalCenter: parent.verticalCenter
                                    Text {
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Activity Monitor")
                                        color: panelPalRef.fg
                                        font.family: panelPalRef.fam; font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Hardware Statistics")
                                        color: panelPalRef.fg2
                                        font.family: panelPalRef.fam; font.pixelSize: 10
                                    }
                                }
                            }
                            // Refresh / launch activity monitor icon button
                            Item {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                width: 24; height: 24
                                Rectangle {
                                    anchors.fill: parent; radius: 12
                                    color: actBtnMa.containsMouse ? (panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)) : "transparent"
                                }
                                Glyph {
                                    anchors.centerIn: parent
                                    width: 13; height: 13
                                    kind: "coffee"
                                    color: panelPalRef.fg2
                                }
                                MouseArea {
                                    id: actBtnMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: sysPop.openActivity()
                                }
                            }
                        }

                        Rectangle { width: parent.width; height: 1; color: panelPalRef.sep }

                        // ── CPU Card ──
                        Column {
                            width: parent.width; spacing: 5
                            Item {
                                width: parent.width; height: 16
                                Row {
                                    spacing: 5; anchors.verticalCenter: parent.verticalCenter
                                    Glyph { width: 13; height: 13; kind: "cpu"; color: panelPalRef.fg2; anchors.verticalCenter: parent.verticalCenter }
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Processor (CPU)"); color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Medium }
                                }
                                Row {
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                    Text {
                                        visible: barRef.hasTemp
                                        textFormat: Text.PlainText
                                        text: barRef.cpuTemp + "°C"
                                        color: barRef.cpuTemp > 80 ? sysPop.warnRed : (barRef.cpuTemp > 68 ? sysPop.warnOrange : panelPalRef.fg2)
                                        font.family: panelPalRef.fam; font.pixelSize: 11; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        textFormat: Text.PlainText
                                        text: barRef.cpuUsage + "%"
                                        color: barRef.cpuUsage > 85 ? sysPop.warnRed : (barRef.cpuUsage > 60 ? sysPop.warnOrange : panelPalRef.fg)
                                        font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Bold
                                    }
                                }
                            }
                            Rectangle {
                                width: parent.width; height: 6; radius: 3; color: panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Rectangle {
                                    width: Math.max(height, parent.width * Math.min(1, barRef.cpuUsage / 100)); height: parent.height; radius: 3
                                    color: barRef.cpuUsage > 85 ? "#FF453A" : (barRef.cpuUsage > 60 ? "#FF9F0A" : barRef.accent)
                                    Behavior on width { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                                }
                            }
                        }

                        // ── RAM Card ──
                        Column {
                            width: parent.width; spacing: 5
                            Item {
                                width: parent.width; height: 16
                                Row {
                                    spacing: 5; anchors.verticalCenter: parent.verticalCenter
                                    Glyph { width: 13; height: 13; kind: "ram"; color: panelPalRef.fg2; anchors.verticalCenter: parent.verticalCenter }
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Memory (RAM)"); color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Medium }
                                }
                                Row {
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                    Text {
                                        textFormat: Text.PlainText
                                        text: (barRef.ramUsedGb > 0 ? Units.decimals(barRef.ramUsedGb + " / " + barRef.ramTotalGb + " GB", Qt.locale().decimalPoint) : "")
                                        color: panelPalRef.fg2; font.family: panelPalRef.fam; font.pixelSize: 11
                                    }
                                    Text {
                                        textFormat: Text.PlainText
                                        text: barRef.ramUsage + "%"
                                        color: barRef.ramUsage > 85 ? sysPop.warnRed : (barRef.ramUsage > 75 ? sysPop.warnOrange : panelPalRef.fg)
                                        font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Bold
                                    }
                                }
                            }
                            Rectangle {
                                width: parent.width; height: 6; radius: 3; color: panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Rectangle {
                                    width: Math.max(height, parent.width * Math.min(1, barRef.ramUsage / 100)); height: parent.height; radius: 3
                                    color: barRef.ramUsage > 85 ? "#FF453A" : (barRef.ramUsage > 75 ? "#FF9F0A" : "#30D158")
                                    Behavior on width { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                                }
                            }
                        }

                        // ── GPU Card (if detected) ──
                        Column {
                            visible: barRef.hasGpu
                            width: parent.width; spacing: 5
                            Item {
                                width: parent.width; height: 16
                                Row {
                                    spacing: 5; anchors.verticalCenter: parent.verticalCenter
                                    Glyph { width: 13; height: 13; kind: "gpu"; color: panelPalRef.fg2; anchors.verticalCenter: parent.verticalCenter }
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Graphics (GPU)"); color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Medium }
                                }
                                Text {
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: barRef.gpuUsage + "%"
                                    color: barRef.gpuUsage > 85 ? sysPop.warnRed : (barRef.gpuUsage > 60 ? sysPop.warnOrange : panelPalRef.fg)
                                    font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Bold
                                }
                            }
                            Rectangle {
                                width: parent.width; height: 6; radius: 3; color: panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Rectangle {
                                    width: Math.max(height, parent.width * Math.min(1, barRef.gpuUsage / 100)); height: parent.height; radius: 3
                                    color: barRef.gpuUsage > 85 ? "#FF453A" : (barRef.gpuUsage > 60 ? "#FF9F0A" : "#BF5AF2")
                                    Behavior on width { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                                }
                            }
                        }

                        // ── Disk Storage Card ──
                        Column {
                            width: parent.width; spacing: 5
                            Item {
                                width: parent.width; height: 16
                                Row {
                                    spacing: 5; anchors.verticalCenter: parent.verticalCenter
                                    Glyph { width: 13; height: 13; kind: "disk"; color: panelPalRef.fg2; anchors.verticalCenter: parent.verticalCenter }
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Disk Storage"); color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Medium }
                                }
                                Row {
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                    Text {
                                        textFormat: Text.PlainText
                                        text: barRef.diskFreeGb > 0 ? (Units.decimals(barRef.diskFreeGb, Qt.locale().decimalPoint) + " GB " + I18n.tr("free")) : ""
                                        color: panelPalRef.fg2; font.family: panelPalRef.fam; font.pixelSize: 11
                                    }
                                    Text {
                                        textFormat: Text.PlainText
                                        text: barRef.diskUsage + "%"
                                        color: barRef.diskUsage > 90 ? sysPop.warnRed : (barRef.diskUsage > 75 ? sysPop.warnOrange : panelPalRef.fg)
                                        font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Bold
                                    }
                                }
                            }
                            Rectangle {
                                width: parent.width; height: 6; radius: 3; color: panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Rectangle {
                                    width: Math.max(height, parent.width * Math.min(1, barRef.diskUsage / 100)); height: parent.height; radius: 3
                                    color: barRef.diskUsage > 90 ? "#FF453A" : (barRef.diskUsage > 75 ? "#FF9F0A" : "#64D2FF")
                                    Behavior on width { NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                                }
                            }
                        }

                        // ── Network Throughput Card ──
                        Item {
                            width: parent.width; height: 26
                            Row {
                                spacing: 5; anchors.verticalCenter: parent.verticalCenter
                                Glyph { width: 13; height: 13; kind: "net"; color: panelPalRef.fg2; anchors.verticalCenter: parent.verticalCenter }
                                Text { textFormat: Text.PlainText; text: I18n.tr("Network Speed"); color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 12; font.weight: Font.Medium }
                            }
                            Row {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                spacing: 8
                                Text {
                                    textFormat: Text.PlainText
                                    text: "↓ " + barRef.netDownSpeed
                                    color: panelPalRef.fg; font.family: panelPalRef.fam; font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                                Text {
                                    textFormat: Text.PlainText
                                    text: "↑ " + barRef.netUpSpeed
                                    color: panelPalRef.fg2; font.family: panelPalRef.fam; font.pixelSize: 11; font.weight: Font.Medium
                                }
                            }
                        }

                        Rectangle { width: parent.width; height: 1; color: panelPalRef.sep }

                        // ── Top Bar Display Toggles ──
                        Column {
                            width: parent.width; spacing: 6
                            Text {
                                textFormat: Text.PlainText
                                text: I18n.tr("Show in Menu Bar:")
                                color: panelPalRef.fg2
                                font.family: panelPalRef.fam; font.pixelSize: 11; font.weight: Font.DemiBold
                            }
                            Flow {
                                width: parent.width; spacing: 5
                                Repeater {
                                    model: [
                                        { id: "cpu",  label: "CPU",  get: () => barRef.showCpu,  set: v => barRef.showCpu = v },
                                        { id: "ram",  label: "RAM",  get: () => barRef.showRam,  set: v => barRef.showRam = v },
                                        { id: "gpu",  label: "GPU",  get: () => barRef.showGpu,  set: v => barRef.showGpu = v },
                                        { id: "disk", label: I18n.tr("Disk"), get: () => barRef.showDisk, set: v => barRef.showDisk = v },
                                        { id: "temp", label: I18n.tr("Temp"), get: () => barRef.showTemp, set: v => barRef.showTemp = v },
                                        { id: "net",  label: I18n.tr("Net"),  get: () => barRef.showNet,  set: v => barRef.showNet = v }
                                    ]
                                    delegate: Item {
                                        id: pillItem
                                        required property var modelData
                                        width: pillTxt.implicitWidth + 14; height: 22
                                        readonly property bool active: pillItem.modelData.get()
                                        Rectangle {
                                            anchors.fill: parent; radius: 11
                                            color: pillItem.active ? barRef.accent : (pillMa.containsMouse ? (panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.10)) : (panelPalRef.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.05)))
                                            Behavior on color { ColorAnimation { duration: 150 } }
                                        }
                                        Text {
                                            id: pillTxt
                                            anchors.centerIn: parent
                                            textFormat: Text.PlainText
                                            text: pillItem.modelData.label
                                            color: pillItem.active ? "white" : panelPalRef.fg
                                            font.family: panelPalRef.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                        MouseArea {
                                            id: pillMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: pillItem.modelData.set(!pillItem.active)
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle { width: parent.width; height: 1; color: panelPalRef.sep }

                        // ── Open Full Activity Monitor Button ──
                        Item {
                            width: parent.width; height: 28
                            Rectangle {
                                anchors.fill: parent; radius: 8
                                color: barRef.accent
                                visible: oma.containsMouse
                            }
                            Text {
                                x: 8; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Open Activity Monitor\u2026")
                                color: oma.containsMouse ? "white" : panelPalRef.fg
                                font.family: panelPalRef.fam; font.pixelSize: 12
                            }
                            MouseArea {
                                id: oma
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: sysPop.openActivity()
                            }
                        }
                    }
                }
