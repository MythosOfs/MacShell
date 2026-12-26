import QtQuick
import "shared/I18n.js" as I18n

                    Column {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var wifiAfterRef: null
                        id: wifiCol
                        property var pp: palRef                // palette: the panel palette in the popover, ccPal in the Control Center
                        readonly property bool inControlCenter: pp !== palRef
                        property bool showBack: false       // Control Center page: show the back arrow
                        signal back()
                        // a scan that ends while a password is typed must not rebuild the rows: its result waits for the prompt to close
                        property var nets: []
                        Binding { target: wifiCol; property: "nets"; value: barRef.wifiNets; when: uiRef.wifiPrompt === ""; restoreMode: Binding.RestoreNone }
                        width: parent ? parent.width : 296
                        spacing: 6

                        // header: title + on/off switch
                        Item {
                            width: parent.width; height: 32
                            Item {
                                visible: wifiCol.showBack
                                x: 0; width: 30; height: parent.height
                                Glyph { anchors.centerIn: parent; width: 12; height: 12; kind: "chevL"; color: pp.fg }
                                MouseArea { anchors.fill: parent; onClicked: wifiCol.back() }
                            }
                            Text {
                                x: wifiCol.showBack ? 30 : 6; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Wi-Fi")
                                color: pp.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            PSwitch { barCtx: barRef;
                                t: pp
                                anchors.right: parent.right; anchors.rightMargin: 4
                                anchors.verticalCenter: parent.verticalCenter
                                checked: barRef.wifiOn
                                onToggled: { barRef.toggleWifi(); wifiAfterRef.restart(); }
                            }
                        }
                        Rectangle { width: parent.width; height: 1; color: pp.sep }
                        Text {
                            visible: barRef.wifiSsid !== ""
                            width: parent.width; leftPadding: 6
                            textFormat: Text.PlainText
                            text: barRef.wifiSsid + " · " + barRef.wifiSignal + "%" + (barRef.wifiIp !== "" ? " · " + barRef.wifiIp : "")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 11
                            elide: Text.ElideRight
                        }
                        Text { visible: barRef.otherConnections.length>0; width:parent.width; leftPadding:6; textFormat: Text.PlainText; text:I18n.tr("Ethernet & VPN"); color:pp.fg2; font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize:11; font.weight:Font.DemiBold }
                        Column {
                            width: parent.width
                            Repeater {
                                model: barRef.otherConnections.slice(0,5)
                                delegate: Item {
                                    required property var modelData
                                    readonly property var pendingEntry: barRef.connPendingEntry(modelData.name)
                                    readonly property bool pending: pendingEntry !== null
                                    readonly property bool effectiveActive: pending ? pendingEntry.target : modelData.active
                                    width: parent.width; height: 30
                                    Rectangle { anchors.fill:parent; radius:8; color:connMa.containsMouse?pp.hover:"transparent" }
                                    Glyph { x:8; anchors.verticalCenter:parent.verticalCenter; width:14; height:14; kind:(modelData.type==="vpn"||modelData.type==="wireguard")?"lock":((modelData.type==="802-3-ethernet"||modelData.type==="ethernet")?"ethernet":"wifi"); color: effectiveActive ? barRef.accent : pp.fg }
                                    Text {
                                        x:30; anchors.verticalCenter:parent.verticalCenter; width:parent.width-42; elide:Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: modelData.name + (pending ? (effectiveActive ? I18n.tr(" · Connecting…") : I18n.tr(" · Disconnecting…")) : (effectiveActive ? I18n.tr(" · Connected") : ""))
                                        color: pp.fg; opacity: pending ? 0.72 : 1
                                        font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize:12
                                    }
                                    MouseArea { id:connMa; anchors.fill:parent; hoverEnabled:true; onClicked:barRef.toggleConnection(modelData) }
                                }
                            }
                        }

                        Text {
                            visible: !barRef.wifiOn
                            width: parent.width; height: 56
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Wi-Fi is turned off")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                        }
                        Text {
                            visible: barRef.wifiOn && wifiCol.nets.length === 0
                            width: parent.width; height: 56
                            horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                            textFormat: Text.PlainText
                            text: barRef.wifiScanning ? I18n.tr("Searching\u2026") : I18n.tr("No networks found")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                        }
                        Text {
                            visible: barRef.wifiOn && wifiCol.nets.length > 0
                            leftPadding: 6
                            textFormat: Text.PlainText
                            text: I18n.tr("Networks")
                            color: pp.fg2
                            font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                        }

                        // the list
                        Flickable {
                            id: wifiFlick
                            visible: barRef.wifiOn && wifiCol.nets.length > 0
                            width: parent.width
                            height: Math.min(wifiList.height, 300)
                            contentWidth: width
                            contentHeight: wifiList.height
                            clip: true
                            boundsBehavior: Flickable.StopAtBounds

                            Column {
                                id: wifiList
                                width: wifiFlick.width
                                Repeater {
                                    model: wifiCol.nets
                                    delegate: Column {
                                        id: nr
                                        required property var modelData
                                        readonly property bool busy: barRef.wifiBusy === modelData.ssid
                                        readonly property bool prompting: uiRef.wifiPrompt === modelData.ssid
                                        width: wifiList.width

                                        Item {
                                            width: parent.width; height: 38
                                            Rectangle {
                                                anchors.fill: parent
                                                radius: 14
                                                color: barRef.accent
                                                visible: wma.containsMouse
                                            }
                                            Glyph {
                                                visible: nr.modelData.inUse
                                                x: 9; anchors.verticalCenter: parent.verticalCenter
                                                width: 14; height: 14
                                                kind: "check"
                                                color: wma.containsMouse ? "white" : pp.fg
                                            }
                                            Text {
                                                x: 30
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: parent.width - 30 - 96
                                                elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: nr.modelData.ssid
                                                color: wma.containsMouse ? "white" : pp.fg
                                                font.family: barRef.fontForWeight((nr.modelData.inUse ? Font.DemiBold : Font.Normal), pp.fam); font.pixelSize: 13
                                                font.weight: (inControlCenter || nr.modelData.inUse) ? Font.DemiBold : Font.Normal
                                            }
                                            Text {
                                                visible: nr.busy
                                                anchors.right: parent.right; anchors.rightMargin: 12
                                                anchors.verticalCenter: parent.verticalCenter
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Connecting\u2026")
                                                color: pp.fg2
                                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                            }
                                            Text {
                                                visible: !nr.busy && nr.modelData.inUse && wma.containsMouse
                                                anchors.right: parent.right; anchors.rightMargin: 12
                                                anchors.verticalCenter: parent.verticalCenter
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Disconnect")
                                                color: "white"
                                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                                            }
                                            Row {
                                                visible: !nr.busy && !(nr.modelData.inUse && wma.containsMouse)
                                                anchors.right: parent.right; anchors.rightMargin: 10
                                                anchors.verticalCenter: parent.verticalCenter
                                                spacing: 7
                                                Glyph {
                                                    visible: nr.modelData.secure
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    width: 13; height: 13
                                                    kind: "lock"
                                                    color: wma.containsMouse ? "white" : pp.fg2
                                                }
                                                Glyph {
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    width: 16; height: 16
                                                    kind: "wifi"; level: barRef.sigLevel(nr.modelData.signal)
                                                    color: wma.containsMouse ? "white" : pp.fg
                                                }
                                            }
                                            MouseArea {
                                                id: wma
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: !nr.busy
                                                onClicked: uiRef.wifiPick(nr.modelData)
                                            }
                                        }

                                        // password field (secured network that has no saved profile)
                                        Item {
                                            visible: nr.prompting
                                            width: parent.width; height: 42
                                            Rectangle {
                                                x: 30; y: 3
                                                width: parent.width - 30 - 4; height: 32; radius: 10
                                                color: pp.btnOff
                                            }
                                            Text {
                                                x: 42; y: 3; height: 32
                                                verticalAlignment: Text.AlignVCenter
                                                visible: pw.text === ""
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Password")
                                                color: pp.fg3
                                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                                            }
                                            TextInput {
                                                id: pw
                                                x: 42; y: 3
                                                width: parent.width - 42 - 62; height: 32
                                                verticalAlignment: TextInput.AlignVCenter
                                                clip: true
                                                echoMode: TextInput.Password
                                                color: pp.fg
                                                selectionColor: barRef.accent
                                                selectedTextColor: "white"
                                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                                                onVisibleChanged: if (visible) { text = ""; forceActiveFocus(); }
                                                Keys.onPressed: event => {
                                                    if (event.key === Qt.Key_Escape) { uiRef.wifiPrompt = ""; event.accepted = true; }
                                                    else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                                                        uiRef.wifiSubmit(nr.modelData.ssid, text); event.accepted = true;
                                                    }
                                                }
                                            }
                                            Text {
                                                anchors.right: parent.right; anchors.rightMargin: 16
                                                y: 3; height: 32
                                                verticalAlignment: Text.AlignVCenter
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Join")
                                                color: pw.text.length > 0 ? barRef.accent : pp.fg3
                                                font.family: barRef.fontForWeight(Font.DemiBold, pp.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                                MouseArea {
                                                    anchors.fill: parent; anchors.margins: -6
                                                    onClicked: uiRef.wifiSubmit(nr.modelData.ssid, pw.text)
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Text {
                            visible: barRef.wifiError !== ""
                            width: parent.width
                            leftPadding: 6; rightPadding: 6
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            text: barRef.wifiError
                            color: pp.dark ? "#FF6961" : "#C5000F"
                            font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 12
                        }

                        Rectangle { width: parent.width; height: 1; color: pp.sep }
                        Item {
                            width: parent.width; height: 30
                            Rectangle {
                                anchors.fill: parent; radius: 12
                                color: barRef.accent
                                visible: wsa.containsMouse
                            }
                            Text {
                                x: 10; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Wi-Fi Settings\u2026")
                                color: wsa.containsMouse ? "white" : pp.fg
                                font.family: barRef.fontForWeight(Font.Normal, pp.fam); font.weight: (inControlCenter ? Font.DemiBold : Font.Normal); font.pixelSize: 13
                            }
                            MouseArea {
                                id: wsa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: { uiRef.pop = ""; barRef.openSettings("wifi"); }
                            }
                        }
                    }
