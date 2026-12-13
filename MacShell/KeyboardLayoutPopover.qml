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
                    id: kbPop
                    z: 10
                    // anchor X, latched while this popover is open: uiRef.menuX is shared and is overwritten (e.g. 0 by the Control Center)
                    // while this one is still folding away, which used to fling its closing animation to the top-left corner
                    property real mx: 0
                    readonly property bool latchOn: uiRef.pop === "kb"
                    onLatchOnChanged: if (latchOn) mx = uiRef.menuX
                    width: 250
                    height: kbCol.height + 16
                    x: Math.max(6, Math.min(uiRef.width - width * barRef.barPopupScale - 8, kbPop.mx - width / 2))
                    y: barRef.barH + 6
                    opacity: uiRef.pop === "kb" ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (uiRef.pop === "kb" ? 1 : 0.96)
                    transformOrigin: Item.Top
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.effDark
                        bx: kbPop.x; by: kbPop.y
                        cornerR: 22
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: 0.55 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 42
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 22
                        dark: barRef.effDark
                        tint: barRef.menuBorderColor
                    }
                    MouseArea { anchors.fill: parent }
                    Column {
                        id: kbCol
                        x: 8; y: 8
                        width: parent.width - 16
                        Repeater {
                            model: barRef.kbLayouts
                            delegate: Item {
                                id: kr
                                required property var modelData
                                required property int index
                                width: parent.width; height: 40
                                Rectangle { anchors.fill: parent; radius: 12; color: palRef.hover; opacity: krMa.containsMouse ? 1 : 0 }
                                Text {
                                    x: 12
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 84
                                    elide: Text.ElideRight
                                    text: kr.modelData.name
                                    color: palRef.fg
                                    font.family: barRef.fontForWeight((kr.index === barRef.kbIndex ? Font.DemiBold : Font.Normal), palRef.fam); font.pixelSize: 13
                                    font.weight: kr.index === barRef.kbIndex ? Font.DemiBold : Font.Normal
                                }
                                Text {
                                    anchors.right: parent.right; anchors.rightMargin: 40
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: kr.modelData.code.toUpperCase()
                                    color: palRef.fg2
                                    font.family: barRef.fontForWeight(Font.Normal, palRef.fam); font.pixelSize: 11
                                }
                                Glyph {
                                    visible: kr.index === barRef.kbIndex
                                    anchors.right: parent.right; anchors.rightMargin: 12
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 16; height: 16
                                    kind: "check"; color: palRef.fg
                                }
                                MouseArea { id: krMa; anchors.fill: parent; hoverEnabled: true; onClicked: { barRef.switchKeyboardLayout(kr.index); uiRef.pop = ""; } }
                            }
                        }
                    }
                }
