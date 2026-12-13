import QtQuick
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
