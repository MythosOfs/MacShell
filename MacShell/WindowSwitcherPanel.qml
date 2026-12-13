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
    property var swRootRef: null
    property var swBackdropRef: null
                    id: swPanel
                    z: 10
                    readonly property int n: barRef.swWindows.length
                    readonly property real cw: Math.min(92, (swRootRef.width - 160) / Math.max(n, 1))
                    readonly property real ico: Math.round(cw * 0.7)
                    readonly property real pad: 14
                    readonly property real cellH: Math.round(cw * 0.8)
                    readonly property real padY: 9
                    width: n * cw + 2 * pad
                    height: padY + cellH + 25
                    x: Math.round((swRootRef.width - width) / 2)
                    y: Math.round(swRootRef.height * 0.42 - height / 2)
                    // opens with motion + blur: grows from 92 % while coming into focus; closes quicker
                    readonly property bool shown: barRef.swOpen && uiRef.toastScreen
                    opacity: shown ? 1 : 0
                    visible: opacity > 0
                    scale: shown ? 1 : 0.92
                    transformOrigin: Item.Center
                    Behavior on opacity { NumberAnimation { duration: swPanel.shown ? 220 : 160; easing.type: Easing.OutCubic } }
                    Behavior on scale { NumberAnimation { duration: swPanel.shown ? 420 : 200; easing.type: Easing.OutQuint } }
                    property real soft: shown ? 0 : 1
                    Behavior on soft { NumberAnimation { duration: swPanel.shown ? 300 : 160; easing.type: Easing.OutCubic } }
                    layer.enabled: soft > 0.01
                    layer.effect: MultiEffect { blurEnabled: true; blurMax: 32; blur: swPanel.soft * 0.8; autoPaddingEnabled: true }

                    readonly property string style: barRef.switcherStyle
                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        visible: swPanel.style !== "opaque"
                        backdrop: swBackdropRef.item
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: barRef.effDark
                        bx: swPanel.x; by: swPanel.y
                        cornerR: 26
                        shadowAmt: 0
                        // frosted: the same glass with no refraction, a heavier blur and more tint
                        tint: swPanel.style === "frosted" ? Math.max(0.5, barRef.glassOpacity) : barRef.glassOpacity
                        thickness: swPanel.style === "frosted" ? 6 : 20
                        strength: swPanel.style === "frosted" ? 0.0 : 0.75 * barRef.glassLiquid
                        rim: swPanel.style === "frosted" ? 0.15 : barRef.glassRim
                        grain: barRef.glassGrain
                        blur: swPanel.style === "frosted" ? 30 : barRef.switcherBlur
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        visible: swPanel.style !== "opaque"
                        cornerR: 26
                        dark: barRef.effDark
                        tint: barRef.menuBorderColor
                    }
                    Rectangle {
                        anchors.fill: parent
                        visible: swPanel.style === "opaque"
                        radius: 26
                        color: barRef.effDark ? "#232325" : "#F2F2F5"
                        border.width: 1; border.color: barRef.effDark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10)
                    }

                    // selection highlight (slides between apps)
                    Rectangle {
                        visible: swPanel.n > 0
                        x: swPanel.pad + barRef.swIndex * swPanel.cw
                        y: swPanel.padY
                        width: swPanel.cw; height: swPanel.cellH
                        radius: 17
                        color: barRef.darkMode ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.11)
                        border.width: 1
                        border.color: barRef.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.06)
                        Behavior on x { NumberAnimation { duration: 320; easing.type: Easing.OutQuint } }
                    }
                    Repeater {
                        model: barRef.swWindows
                        delegate: Item {
                            id: swCell
                            required property int index
                            required property var modelData
                            x: swPanel.pad + index * swPanel.cw
                            y: swPanel.padY
                            width: swPanel.cw; height: swPanel.cellH
                            Image {
                                anchors.centerIn: parent
                                width: swPanel.ico; height: swPanel.ico
                                source: barRef.swIcon(swCell.modelData)
                                sourceSize.width: 128; sourceSize.height: 128
                                fillMode: Image.PreserveAspectFit
                                smooth: true; mipmap: true
                                asynchronous: true
                            }
                            MouseArea {
                                anchors.fill: parent
                                hoverEnabled: true
                                onPositionChanged: barRef.swIndex = swCell.index      // only on real mouse movement, so TAB keeps control
                                onClicked: barRef.swCommit()
                            }
                        }
                    }
                    // name of the selected app, under its icon
                    // the name blur-morphs into the next app's while it glides under the new icon
                    // (a fixed-width box centred on the new icon: it starts moving the instant the selection changes, so the
                    //  name glides and morphs at the same time — its position never waits on the morphing text's width)
                    TextMetrics { id: swNameM; font.family: barRef.fontForWeight(Font.Medium, palRef.fam); font.pixelSize: 13; font.weight: Font.Medium; text: swName.text }
                    Item {
                        id: swNameBox
                        visible: swPanel.n > 0
                        width: swPanel.width - 20; height: swName.implicitHeight
                        readonly property real cx: swPanel.pad + barRef.swIndex * swPanel.cw + swPanel.cw / 2
                        readonly property real tw: Math.min(swNameM.advanceWidth, width)
                        // keep the whole name inside the panel
                        readonly property real cxc: Math.max(10 + tw / 2, Math.min(swPanel.width - 10 - tw / 2, cx))
                        x: cxc - width / 2
                        y: swPanel.padY + swPanel.cellH + 3
                        Behavior on x { NumberAnimation { duration: 320; easing.type: Easing.OutQuint } }
                        MorphText {
                            id: swName
                            width: parent.width
                            text: {
                                var selected = barRef.swWindows[barRef.swIndex];
                                return selected ? (selected.win && selected.win.title || selected.name) : "";
                            }
                            color: swPanel.style === "opaque" ? (barRef.effDark ? "white" : "#1D1D1F") : palRef.fg
                            font.family: barRef.fontForWeight(Font.Medium, palRef.fam); font.pixelSize: 13; font.weight: Font.Medium
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            animateWidth: false
                            duration: 320
                        }
                    }
                }
