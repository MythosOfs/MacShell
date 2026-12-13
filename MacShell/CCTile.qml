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
    property var barCtx: null

        id: tile
        property var t
        property var gx
        property real radius: 34
        // the whole tile is the button: a click anywhere fires clicked(); the round icon inside only shows the on / off state
        property bool on: false
        property string onTint: ""
        property bool clickable: false
        // small icon-only tiles (the "circle buttons"): when on, the whole tile turns white. Wide tiles keep their glass
        // (only the round icon inside them turns white), so their text colours stay as they are.
        readonly property bool whole: on && width <= 110
        readonly property color fg: whole ? Qt.rgba(0.07, 0.07, 0.09, 1) : t.fg
        readonly property color fg2: whole ? Qt.rgba(0.07, 0.07, 0.09, 0.55) : t.fg2
        signal clicked()
        // true while the pointer is anywhere over the tile (a HoverHandler, so a MouseArea on top of the tile doesn't hide it)
        readonly property bool hovered: tileHover.hovered
        readonly property bool pressed: tma.pressed
        HoverHandler { id: tileHover }
        scale: (clickable && tma.pressed) ? 0.97 : 1
        Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutBack; easing.overshoot: 2.4 } }
        GGlass { anchors.fill: parent; gx: tile.gx; cornerR: tile.radius; thickness: 22; shadowAmt: 0; flatInner: 1 }
        Rectangle {     // enabled (small tiles only): the whole tile background is solid white
            anchors.fill: parent
            radius: tile.radius
            color: "white"
            opacity: tile.whole ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
        }
        Rectangle {
            anchors.fill: parent
            radius: tile.radius
            color: (tile.clickable && tma.containsMouse) ? (tile.t.dark ? Qt.rgba(1, 1, 1, 0.025) : Qt.rgba(1, 1, 1, 0.07)) : Qt.rgba(1, 1, 1, 0)
            Behavior on color { ColorAnimation { duration: 320; easing.type: Easing.OutCubic } }
        }
        // dark mode depth gradient for tiles with menuDepth matching File menu
        Rectangle {
            anchors.fill: parent
            radius: tile.radius
            visible: tile.gx.menuDepth && tile.t.dark && !tile.whole
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(56 / 255, 56 / 255, 62 / 255, 0.34) }
                GradientStop { position: 1.0; color: Qt.rgba(30 / 255, 30 / 255, 34 / 255, 0.38) }
            }
        }
        // MenuBorder for tiles with menuDepth matching File menu
        MenuBorder {
            z: 2
            anchors.fill: parent
            cornerR: tile.radius
            dark: tile.t.dark
            tint: barCtx.menuBorderColor
            amount: 1
            visible: tile.gx.menuDepth
        }
        CornerBorder {
            z: 2
            anchors.fill: parent
            cornerR: tile.radius
            dark: tile.gx.dark
            tint: tile.gx.borderTint
            amount: tile.gx.borderAmount
            lineW: 0.8
            visible: !tile.gx.menuDepth
        }
        MouseArea { id: tma; anchors.fill: parent; enabled: tile.clickable; hoverEnabled: true; onClicked: tile.clicked() }
    
}
