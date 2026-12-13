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
    property var bpalRef: null
    property var rightRowRef: null
                    id: overflowPop
                    z: 10
                    property real ax: 0
                    readonly property bool shown: uiRef.pop === "overflow"
                    width: rightRowRef.slotX._shelf * rightRowRef.scale / barRef.barPopupScale + 16      // items keep their bar size
                    height: 28 * rightRowRef.scale / barRef.barPopupScale + 12
                    x: Math.max(6, Math.min(uiRef.width - width * barRef.barPopupScale - 6, ax - 4))
                    y: barRef.barH + 3
                    opacity: shown ? 1 : 0
                    visible: opacity > 0
                    scale: barRef.barPopupScale * (shown ? 1 : 0.97)
                    transformOrigin: Item.TopLeft
                    Behavior on opacity { NumberAnimation { duration: 90 } }
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: barRef
                        anchors.fill: parent
                        backdrop: uiRef.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: bpalRef.dark
                        bx: overflowPop.x; by: overflowPop.y
                        capScale: barRef.barPopupScale
                        magnifyMul: 0
                        refreshOnResize: true
                        shadowAmt: 0
                        flatInner: 1
                        rimTint: 1
                        ringW: 0
                        cornerR: 14
                        tint: barRef.glassOpacity
                        thickness: 22
                        strength: barRef.glassLiquid * 1.25
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: 28
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                    }
                    Rectangle {
                        anchors.fill: parent
                        radius: 14
                        color: bpalRef.dark ? Qt.rgba(0, 0, 0, 0.30) : Qt.rgba(1, 1, 1, 0.40)
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 14
                        dark: bpalRef.dark
                        tint: barRef.menuBorderColor
                        amount: 1
                    }
                }
