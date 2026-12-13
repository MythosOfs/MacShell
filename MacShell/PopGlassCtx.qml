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

Item {
    property var barCtx: null

        id: pg
        property Item pop
        property Item frame
        property var source
        property real fullW: pop.width
        property real fullH: pop.height
        property bool fromCC: false                 // opened from the Control Center: keeps the global blur setting
        readonly property real topBarBlur: 28       // opened from the top bar (volume, Wi-Fi, Bluetooth, notifications): between the old 42 and the later 16
        property alias ctx: pgc
        readonly property real m: 64
        // The popover is drawn scaled by barPopupScale around its top-left corner, but the glass shaders position every slab in the
        // popover's own UNSCALED coordinates (same situation as the Control Center). So the backdrop is described twice:
        //   capLocal  = the region in those unscaled coordinates (what the shaders map their pixels against)
        //   capScreen = where that same region really is on screen (what is captured): scaled about the popover's top-left corner
        // Mapping the scaled capture with scaled coordinates made the backdrop land displaced (window content "a bit up") at any bar size
        // other than the default.
        readonly property real capS: barCtx.barPopupScale
        readonly property rect capLocal: Qt.rect(pg.pop.x - pg.m, pg.pop.y - pg.m, pg.fullW + 2 * pg.m, pg.fullH + 2 * pg.m)
        readonly property rect capScreen: Qt.rect(pg.pop.x - pg.m * pg.capS, pg.pop.y - pg.m * pg.capS,
                                                  (pg.fullW + 2 * pg.m) * pg.capS, (pg.fullH + 2 * pg.m) * pg.capS)
        // a Gaussian blur of 8 px or more doesn't need full resolution: blurring at half size is visually identical
        // and costs a quarter of the GPU work and VRAM (same rule as the bar/dock backdrops and the widgets)
        readonly property real ds: pgc.blur * pgc.blurMul >= 8 ? 0.5 : 1.0
        ShaderEffectSource {
            id: pgSrc
            sourceItem: pg.source
            hideSource: true
            live: pg.pop.visible
            visible: false
            sourceRect: pg.capScreen
            textureSize: Qt.size(Math.max(1, Math.round(sourceRect.width * pg.ds)), Math.max(1, Math.round(sourceRect.height * pg.ds)))
        }
        MultiEffect {
            id: pgFx
            source: pgSrc
            width: pgSrc.sourceRect.width * pg.ds; height: pgSrc.sourceRect.height * pg.ds
            blurEnabled: true
            blurMax: 64
            blur: Math.min(1.0, (pgc.blur * pgc.blurMul) * pg.ds * 1.4 / 64.0)
            autoPaddingEnabled: false
            visible: false
        }
        ShaderEffectSource {
            id: pgBlur
            sourceItem: pgFx
            live: pg.pop.visible
            visible: false
        }
        GlassCtx {
            id: pgc
            showBorders: barCtx.showBorders
            contrastBoost: barCtx.increaseContrast ? 0.25 : 0
            src: pgBlur
            srcRect: pg.capLocal
            magnifyMul: 0          // popovers: no vertical lens, the backdrop stays exactly where it really is
            frame: pg.frame
            liquid: barCtx.liquidActive
            shaderUrl: barCtx.glassShaderUrl
            dark: barCtx.effDark
            intensity: barCtx.glassIntensity
            tint: barCtx.rtTint(barCtx.effDark, barCtx.glassOpacity)
            strength: barCtx.glassLiquid * 1.25      // a bit more liquid than the plain setting
            rim: barCtx.glassRim * 0.25
            rimTint: 1
            ringW: 0
            borderTint: barCtx.menuBorderColor
            borderAmount: 1
            whiteEdge: false
            grain: barCtx.glassGrain
            blur: pg.fromCC ? barCtx.glassBlur : pg.topBarBlur
            debug: barCtx.glassDebug
            onFailed: barCtx.glassState = "failed"
        }
    
}
