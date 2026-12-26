import QtQuick
import "shared/I18n.js" as I18n

                    Column {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
                        id: btCol
                        property var pp: palRef                // palette: the panel palette in the popover, ccPal in the Control Center
                        readonly property bool inControlCenter: pp !== palRef
                        property bool showBack: false       // Control Center page: show the back arrow
                        signal back()
                        width: parent ? parent.width : 296
                        spacing: 6

                        // header: title + on/off switch
                        Item {
                            width: parent.width; height: 32
                            Item {
                                visible: btCol.showBack
                                x: 0; width: 30; height: parent.height
                                Glyph { anchors.centerIn: parent; width: 12; height: 12; kind: "chevL"; color: pp.fg }
                                MouseArea { anchors.fill: parent; onClicked: btCol.back() }
                            }
                            Text {
                                x: btCol.showBack ? 30 : 6; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Bluetooth")
                                color: pp.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            PSwitch { barCtx: barRef;
                                t: pp
                                anchors.right: parent.right; anchors.rightMargin: 4
                                anchors.verticalCenter: parent.verticalCenter
                                checked: barRef.btOn
                                onToggled: barRef.toggleBt()
                            }
                        }
                        Rectangle { width: parent.width; height: 1; color: pp.sep }

                        Text {
                            visible: !barRef.btOn
                            width: parent.width; height: 56
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Bluetooth is turned off")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                        }

                        Text {
                            visible: barRef.btOn && barRef.btDevices.length === 0
                            width: parent.width; height: 56
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            textFormat: Text.PlainText
                            text: barRef.btScanning ? I18n.tr("Searching for devices\u2026") : I18n.tr("No devices found")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                        }

                        Item {
                            visible: barRef.btOn && barRef.btDevices.length > 0
                            width: parent.width; height: 22
                            Text {
                                x: 6; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Devices")
                                color: pp.fg2
                                font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                            }
                            Row {
                                anchors.right: parent.right; anchors.rightMargin: 6
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 4
                                Text {
                                    visible: barRef.btScanning
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Scanning\u2026")
                                    color: pp.fg2; font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 11
                                }
                                Text {
                                    visible: !barRef.btScanning
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Scan")
                                    color: barRef.accent; font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                    MouseArea { anchors.fill: parent; anchors.margins: -4; onClicked: barRef.scanBt() }
                                }
                            }
                        }

                        // the list
                        Flickable {
                            id: btFlick
                            visible: barRef.btOn && barRef.btDevices.length > 0
                            width: parent.width
                            height: Math.min(btList.height, 300)
                            contentWidth: width
                            contentHeight: btList.height
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds

                            Column {
                                id: btList
                                width: btFlick.width
                                Repeater {
                                    model: barRef.btDevices
                                    delegate: Item {
                                        id: devRow
                                        required property var modelData
                                        readonly property bool busy: barRef.btBusy === modelData.mac
                                        width: btList.width; height: 38
                                        // one connection change at a time: the other rows wait, visibly
                                        opacity: barRef.btBusy === "" || busy ? 1 : 0.45

                                        Rectangle {
                                            anchors.fill: parent
                                            radius: 8
                                            color: barRef.accent
                                            visible: bma.containsMouse
                                        }

                                        Glyph {
                                            visible: devRow.modelData.connected
                                            x: 9; anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "check"
                                            color: bma.containsMouse ? "white" : pp.fg
                                        }
                                        Glyph {
                                            visible: !devRow.modelData.connected
                                            x: 9; anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: devRow.modelData.icon || "bluetooth"
                                            color: bma.containsMouse ? "white" : pp.fg2
                                        }

                                        Text {
                                            x: 30
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 30 - 100
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: devRow.modelData.name || devRow.modelData.mac
                                            color: bma.containsMouse ? "white" : pp.fg
                                            font.family: barRef.fontForWeight((devRow.modelData.connected ? Font.DemiBold : Font.Normal), pp.fam); font.pixelSize: 13
                                            font.weight: (inControlCenter || devRow.modelData.connected) ? Font.DemiBold : Font.Normal
                                        }

                                        Text {
                                            visible: devRow.busy
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: devRow.modelData.connected ? I18n.tr("Disconnecting\u2026") : I18n.tr("Connecting\u2026")
                                            color: bma.containsMouse ? "white" : pp.fg2
                                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                        }

                                        Text {
                                            visible: !devRow.busy && devRow.modelData.connected && bma.containsMouse
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Disconnect")
                                            color: "white"
                                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                        }

                                        Text {
                                            visible: !devRow.busy && devRow.modelData.connected && !bma.containsMouse
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Connected")
                                            color: pp.fg2
                                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                        }

                                        Text {
                                            visible: !devRow.busy && !devRow.modelData.connected && bma.containsMouse
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Connect")
                                            color: "white"
                                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                        }

                                        Text {
                                            visible: !devRow.busy && !devRow.modelData.connected && !bma.containsMouse && devRow.modelData.paired
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Paired")
                                            color: pp.fg2
                                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                        }

                                        MouseArea {
                                            id: bma
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            enabled: barRef.btBusy === ""
                                            onClicked: barRef.connectBt(devRow.modelData.mac, devRow.modelData.connected)
                                        }
                                    }
                                }
                            }
                        }

                        Text {
                            visible: barRef.btError !== ""
                            width: parent.width
                            leftPadding: 6; rightPadding: 6
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            text: barRef.btError
                            color: pp.dark ? "#FF6961" : "#C5000F"
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                        }

                        Rectangle { width: parent.width; height: 1; color: pp.sep }
                        Item {
                            width: parent.width; height: 30
                            Rectangle {
                                anchors.fill: parent; radius: 8
                                color: barRef.accent
                                visible: bsa.containsMouse
                            }
                            Text {
                                x: 10; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Bluetooth Settings\u2026")
                                color: bsa.containsMouse ? "white" : pp.fg
                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                            }
                            MouseArea {
                                id: bsa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: { uiRef.pop = ""; barRef.openSettings("bluetooth"); }
                            }
                        }
                    }
