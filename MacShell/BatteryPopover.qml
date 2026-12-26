import QtQuick
import QtQuick.Effects
import Quickshell.Io
import Quickshell.Services.UPower
import "shared/I18n.js" as I18n
import "MenuBar.js" as MenuBar

Item {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var batPopLoader: null
                        id: batPop
                        z: 10
                        property real mx: 0
                        readonly property bool latchOn: uiRef.pop === "bat" && batPopLoader.status === Loader.Ready
                        onLatchOnChanged: if (latchOn) mx = uiRef.menuX
                        // same morph as the volume popover, growing out of the battery icon
                        readonly property real ps: barRef.barPopupScale
                        readonly property real fullW: 300
                        readonly property real fullH: batCol.height + 28
                        readonly property real srcW: 34
                        readonly property real srcH: 22
                        readonly property real srcX: batPop.mx - 17
                        readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
                        readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, batPop.mx - fullW * ps / 2))
                        readonly property real dstY: barRef.barH + 6

                        readonly property bool opening: uiRef.pop === "bat" && batPopLoader.status === Loader.Ready
                        Spring { id: batPopOpenS; target: batPop.opening ? 1 : 0; response: batPop.opening ? 0.28 : 0.2; epsilon: batPop.opening ? 0.001 : 0.02; animated: !barRef.reduceMotion }
                        readonly property real openT: batPopOpenS.value
                        readonly property real t: Math.max(0, Math.min(1, openT))
                        readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

                        width: (srcW + (fullW * ps - srcW) * openT) / ps
                        height: (srcH + (fullH * ps - srcH) * openT) / ps
                        x: srcX + (dstX - srcX) * openT
                        y: srcY + (dstY - srcY) * openT
                        opacity: Math.min(1, t * 4)
                        visible: openT > 0.002
                        scale: ps
                        transformOrigin: Item.TopLeft

                        readonly property real blurAmt: Math.pow(1 - t, 1.3)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 48
                            blur: batPop.blurAmt * 0.9
                            autoPaddingEnabled: true
                        }

                        // "Apps Using Significant Energy": CPU use over one second, sampled every 3 s only while the popover is open
                        property var hogs: []
                        property bool hogsKnown: false
                        onOpeningChanged: if (!opening) { hogsKnown = false; hogs = []; }
                        Process {
                            id: batHogProc
                            command: ["sh", "-c", "cat /proc/[0-9]*/stat 2>/dev/null; echo ---; sleep 1; cat /proc/[0-9]*/stat 2>/dev/null"]
                            stdout: StdioCollector {
                                onStreamFinished: if (batPop.opening) { batPop.hogs = MenuBar.energyHogs(text, 20, 3); batPop.hogsKnown = true; }
                            }
                        }
                        Timer {
                            interval: 3000; repeat: true; triggeredOnStart: true
                            running: batPop.opening && barRef.hasBattery
                            onTriggered: if (!batHogProc.running) batHogProc.running = true
                        }
                        function hm(sec) { var m = Math.round(sec / 60); return Math.floor(m / 60) + ":" + ("0" + m % 60).slice(-2); }
                        readonly property string statusLine: {
                            var d = barRef.bat;
                            if (!barRef.hasBattery) return "";
                            if (d.state === UPowerDeviceState.FullyCharged) return I18n.tr("Fully Charged");
                            if (d.state === UPowerDeviceState.Charging) return d.timeToFull > 0 ? hm(d.timeToFull) + " " + I18n.tr("until full") : I18n.tr("Charging");
                            return d.timeToEmpty > 0 ? hm(d.timeToEmpty) + " " + I18n.tr("remaining") : "";
                        }

                        PopGlassCtx { barCtx: barRef; id: batPopGlass; pop: batPop; frame: uiRef; source: uiRef.glassSrc; fullW: batPop.fullW; fullH: batPop.fullH }
                        GGlass { anchors.fill: parent; gx: batPopGlass.ctx; cornerR: Math.min(24, 8 + 16 * batPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
                        MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(24, 8 + 16 * batPop.t); dark: batPopGlass.ctx.dark; tint: batPopGlass.ctx.borderTint; amount: 1 }
                        MouseArea { anchors.fill: parent }      // clicks inside don't close the popover

                        Item {
                            anchors.fill: parent
                            anchors.margins: 1
                            clip: true
                        Item {
                            x: -1; y: -1 + 10 * (1 - batPop.contentT)
                            width: batPop.fullW; height: batPop.fullH
                            opacity: batPop.contentT
                        Column {
                            id: batCol
                            x: 14; y: 14
                            width: batPop.fullW - 28

                            Item {
                                width: parent.width; height: 24
                                Text { x: 2; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: I18n.tr("Battery"); color: palRef.fg; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                                Text {
                                    anchors.right: parent.right; anchors.rightMargin: 2; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: barRef.hasBattery ? barRef.batPct + " %" : I18n.tr("No battery"); color: palRef.fg2
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13; font.features: { "tnum": 1 }
                                }
                            }
                            Text {
                                x: 2; width: parent.width - 4; elide: Text.ElideRight
                                textFormat: Text.PlainText
                                text: I18n.tr("Power Source:") + " " + (UPower.onBattery ? I18n.tr("Battery") : I18n.tr("Power Adapter"))
                                color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12
                                topPadding: 2; bottomPadding: 2
                            }
                            Text {
                                visible: batPop.statusLine !== ""
                                x: 2; width: parent.width - 4; elide: Text.ElideRight
                                textFormat: Text.PlainText
                                text: batPop.statusLine
                                color: palRef.fg2; font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 12; font.features: { "tnum": 1 }
                                bottomPadding: 2
                            }
                            Item { width: 1; height: 7 }
                            Rectangle { width: parent.width; height: 1; color: palRef.sep }
                            Item { width: 1; height: 7 }

                            Text { x: 2; textFormat: Text.PlainText; text: I18n.tr("Energy Mode"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold; bottomPadding: 4 }
                            Item {
                                width: parent.width; height: 34
                                Rectangle {
                                    id: lpChip
                                    x: 0; anchors.verticalCenter: parent.verticalCenter
                                    width: 28; height: 28; radius: 8
                                    color: barRef.lowPower ? "#FFD60A" : palRef.btnOff
                                    Behavior on color { ColorAnimation { duration: barRef.reduceMotion ? 0 : 160 } }
                                    Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: "bolt"; color: barRef.lowPower ? "#1C1C1E" : palRef.fg }
                                }
                                Text {
                                    anchors.left: lpChip.right; anchors.leftMargin: 10; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Low Power"); color: palRef.fg
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
                                }
                                PSwitch { barCtx: barRef;
                                    t: palRef
                                    anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                    checked: barRef.lowPower
                                    onToggled: v => barRef.setLowPower(v)
                                }
                            }
                            Item { width: 1; height: 7; visible: barRef.hasBattery }
                            Rectangle { width: parent.width; height: 1; color: palRef.sep; visible: barRef.hasBattery }
                            Item { width: 1; height: 7; visible: barRef.hasBattery }

                            Text { visible: barRef.hasBattery; x: 2; textFormat: Text.PlainText; text: I18n.tr("Apps Using Significant Energy"); color: palRef.fg2; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold; bottomPadding: 4 }
                            Repeater {
                                model: barRef.hasBattery ? batPop.hogs : []
                                delegate: Item {
                                    required property var modelData
                                    width: batCol.width; height: 30
                                    // a letter tile, not an icon: comm is set by the process itself, so it never feeds a URL sink
                                    Rectangle {
                                        x: 2; anchors.verticalCenter: parent.verticalCenter
                                        width: 20; height: 20; radius: 5; color: palRef.btnOff
                                        Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: String(modelData.name).charAt(0).toUpperCase(); color: palRef.fg; font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 11; font.weight: Font.DemiBold }
                                    }
                                    Text {
                                        x: 32; width: parent.width - 34; anchors.verticalCenter: parent.verticalCenter
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: modelData.name; color: palRef.fg
                                        font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
                                    }
                                }
                            }
                            Text {
                                visible: barRef.hasBattery && batPop.hogs.length === 0
                                x: 2; height: 30; verticalAlignment: Text.AlignVCenter
                                textFormat: Text.PlainText
                                text: batPop.hogsKnown ? I18n.tr("No Apps Using Significant Energy") : I18n.tr("Measuring…")
                                color: batPop.hogsKnown ? palRef.fg2 : Qt.rgba(palRef.fg2.r, palRef.fg2.g, palRef.fg2.b, 0.72)
                                font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
                            }
                            Item { width: 1; height: 7 }
                            Rectangle { width: parent.width; height: 1; color: palRef.sep }
                            Item { width: 1; height: 5 }

                            Item {
                                width: parent.width; height: 30
                                Rectangle { anchors.fill: parent; anchors.leftMargin: -6; anchors.rightMargin: -6; radius: 8; color: palRef.hover; visible: batSetMa.containsMouse }
                                Text {
                                    x: 2; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Battery Settings…"); color: palRef.fg
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 13
                                }
                                MouseArea { id: batSetMa; anchors.fill: parent; hoverEnabled: true; onClicked: { uiRef.pop = ""; barRef.openSettings("battery"); } }
                            }
                        }
                        }
                        }
                    }
