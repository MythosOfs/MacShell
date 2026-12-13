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

GlassSwitch {
    property var barCtx: null

        property var t
        accentColor: "#30D158"
        offColor: t.switchOff
        dark: t.dark
        baseColor: t.dark ? "#2B2B2D" : "#FFFFFF"
        glass: barCtx.liquidActive
        shaderUrl: barCtx.glassShaderUrl
        glassLiquid: barCtx.glassLiquid
        glassRim: barCtx.glassRim
        glassGrain: barCtx.glassGrain
        glassTint: barCtx.glassOpacity
        borderTint: barCtx.menuBorderColor
        onGlassFailed: barCtx.glassState = "failed"
    
}
