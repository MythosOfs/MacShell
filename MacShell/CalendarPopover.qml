import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Networking
import Quickshell.Bluetooth
import Quickshell.Wayland
import Quickshell.Services.SystemTray
import Quickshell.Services.UPower
import Quickshell.Services.Pipewire
import Quickshell.Services.Mpris
import Quickshell.Services.Notifications
import "BluetoothModel.js" as BluetoothModel
import "EmojiData.js" as EmojiData
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "MenuBar.js" as MenuBar
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "Spotlight.js" as Spotlight
import "DesktopWidgets.js" as DesktopWidgets
import "OsdKinds.js" as OsdKinds
import "SettingsSig.js" as SettingsSig
import "shared"

                Item {
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var clockRef: null
                    id: cal
                    z: 10
                    width: 310
                    height: calCol.height + 28
                    x: Math.max(6, uiRef.width - width - 8)
                    y: barRef.barH + 6
                    opacity: uiRef.pop === "cal" ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (uiRef.pop === "cal" ? 1 : 0.96)
                    transformOrigin: Item.TopRight
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.effDark
                        bx: cal.x; by: cal.y
                        cornerR: 24
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: 0.7 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 28
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                        shadowAmt: 0
                        flatInner: 1
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 24
                        dark: barRef.effDark
                        tint: barRef.menuBorderColor
                    }
                    Column {
                        id: calCol
                        x: 16; y: 14
                        width: parent.width - 32
                        spacing: 8

                        Text {
                            text: I18n.locale().toString(clockRef.date, "dddd")
                            color: palRef.fg2
                            font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 12; font.weight: Font.DemiBold
                        }
                        Text {
                            text: I18n.locale().toString(clockRef.date, I18n.tr("d MMMM yyyy"))
                            color: palRef.fg
                            font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 22; font.weight: Font.DemiBold
                        }
                        Item { width: 1; height: 2 }
                        Item {
                            width: parent.width; height: 26
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.locale().monthName(uiRef.calMonth, Locale.LongFormat) + " " + uiRef.calYear
                                color: palRef.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Row {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 2
                                Repeater {
                                    model: [{ k: "chevL", d: -1 }, { k: "chevR", d: 1 }]
                                    delegate: Rectangle {
                                        required property var modelData
                                        width: 26; height: 26; radius: 13
                                        color: cna.containsMouse ? palRef.hover : "transparent"
                                        Glyph { anchors.centerIn: parent; width: 13; height: 13; kind: parent.modelData.k; color: palRef.fg }
                                        MouseArea { id: cna; anchors.fill: parent; hoverEnabled: true; onClicked: uiRef.shiftMonth(parent.modelData.d) }
                                    }
                                }
                            }
                        }
                        Row {
                            Repeater {
                                model: 7
                                delegate: Text {
                                    required property int index
                                    width: calCol.width / 7
                                    horizontalAlignment: Text.AlignHCenter
                                    text: I18n.locale().dayName((index + (barRef.weekStartsMonday ? 1 : 0)) % 7, Locale.ShortFormat).substring(0, 2)
                                    color: palRef.fg2
                                    font.family: barRef.fontForWeight(Font.DemiBold, palRef.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                            }
                        }
                        Grid {
                            columns: 7
                            Repeater {
                                model: uiRef.calData
                                delegate: Item {
                                    required property var modelData
                                    width: calCol.width / 7
                                    height: 32
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: 28; height: 28; radius: 14
                                        color: parent.modelData.today ? barRef.accent : "transparent"
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        text: parent.modelData.n
                                        color: parent.modelData.today ? "white" : (parent.modelData.cur ? palRef.fg : palRef.fg3)
                                        font.family: barRef.fontForWeight((parent.modelData.today ? Font.DemiBold : Font.Normal), palRef.fam)
                                        font.pixelSize: 13
                                        font.weight: parent.modelData.today ? Font.DemiBold : Font.Normal
                                    }
                                }
                            }
                        }
                    }
                }
