// The Dock's Liquid Glass: the blurred backdrop refracted by dockglass.frag (or the shared shader), loaded while Liquid Glass is on
// (MacDock.qml).
import QtQuick
import QtQuick.Effects
import "shared/LiquidGlass.js" as LiquidGlass

Item {
    id: dg
    property var root: null
    property var ui: null
    property var win: null
    property var dock: null
    property var hh: null                  // the Dock's HoverHandler
    property var glassBackdrop: null       // the Loader of DockBackdrop.qml
    // wallpaper's dominant colour: the edge light leans toward it (slides to the new colour when the wallpaper changes)
    property color edgeCol: root.bar ? root.bar.menuBorderColor : "#8A9AB5"
    Behavior on edgeCol { ColorAnimation { duration: 450; easing.type: Easing.OutCubic } }
    // blurring at half resolution is visually identical for radii >= 8 px and costs a quarter of the GPU work
    // the Dock gets extra blur on top of the shared Blur slider (dockBlurBoost px), so it is frosted even at the default setting
    readonly property real eb: root.glassBlur + root.dockBlurBoost
    readonly property real ds: eb >= 8 ? 0.5 : 1.0
    readonly property real bn: eb * 1.5 * ds / 64.0
    readonly property real margin: 72      // extra backdrop captured around the Dock (refraction + blur reach)
    readonly property real padPx: root.dockGlassNew ? 30 : LiquidGlass.SHADER_PAD   // shader item padding (shadow room); dockglass.frag needs >= 30, the shared shader uses LiquidGlass.SHADER_PAD

    // The backdrop is captured over a FIXED rectangle: the Dock at its widest (fully magnified), in 128 px steps, centred on the
    // Dock. It used to follow dock.width, and the Dock gets wider and narrower with every pointer move while icons magnify, so
    // 3-5 GPU textures (this capture, both blur passes, the blur's own buffers) were re-allocated on EVERY pointer move, and
    // the more icons were pinned the bigger they were. That was the stutter / lag of the magnification. Now the textures keep
    // their size and only the shader's offset moves.
    readonly property real magExtra: root.iconSize * (root.effMag - 1) * (root.magRadius / (root.iconSize + root.spacing) + 1)
    readonly property real capInner: Math.min(Math.ceil(Math.max(root.isVertical ? dock.height : dock.width, root.totalW0 + 2 * root.hPad + magExtra) / 128) * 128,
                                              (root.isVertical ? win.modelData.height : win.modelData.width) + 320 - 2 * (padPx + margin))
    readonly property real capW: (root.isVertical ? dock.width : capInner) + 2 * (padPx + margin)
    readonly property real capH: (root.isVertical ? capInner : dock.height) + 2 * (padPx + margin)
    readonly property real capX: root.dockPosition === "left"
                                 ? (root.margin - padPx - margin)
                                 : (root.dockPosition === "right"
                                    ? (win.modelData.width - root.margin - dock.width - padPx - margin)
                                    : (ui.width - capW) / 2)
    readonly property real capY: root.isVertical
                                 ? (ui.height - capH) / 2
                                 : (ui.height - root.margin - dock.height + (win.modelData.height - ui.height) - padPx - margin)
    // The FBO chain below re-renders only while something on or behind the Dock can change: hover / magnification,
    // a window reaching the glass, a playing live wallpaper, or the 1.5 s after any Dock / compositor event.
    // At static idle it holds its last frame; a scheduleUpdate() takes the final one when it goes idle.
    readonly property bool fboLive: !ui.tucked && !ui.menuOpen
        && (ui.active || ui.strength > 0 || hh.hovered || fboBurst.running
            || ((capBurst.running || snapBurst.running) && ui.glassWindows > 0)
            || (root.glassLive && !!root.bar && root.bar.glassVideo !== ""))
    onFboLiveChanged: if (!fboLive && !ui.tucked && !ui.menuOpen) { bsrc.scheduleUpdate(); bblur.scheduleUpdate(); if (bn > 1.0) bblur2.scheduleUpdate(); }
    onBnChanged: fboBurst.restart()
    onDsChanged: fboBurst.restart()
    onCapXChanged: fboBurst.restart()
    onCapYChanged: fboBurst.restart()
    onCapWChanged: fboBurst.restart()
    onCapHChanged: fboBurst.restart()
    Timer { id: fboBurst; interval: 1500; running: true }
    // a capture burst streams 1.3 s, then one settle snap lands 2.5 s later: keep the FBO live that long, then go idle
    Timer { id: capBurst; interval: 4000 }
    // with Real-time glass off the 1 Hz snap is a single frame: hold the FBO live just long enough to take that frame
    Timer { id: snapBurst; interval: 250 }
    Connections {
        target: ui
        function onGlassBurstTickChanged() { fboBurst.restart(); capBurst.restart(); }
        function onGlassWindowsChanged() { if (ui.glassWindows > 0) capBurst.restart(); else capBurst.stop(); }
    }
    Connections { target: root; function onGlassBurstTickChanged() { fboBurst.restart(); capBurst.restart(); } }
    Connections {
        target: glassBackdrop ? glassBackdrop.item : null
        function onGlassSnapTickChanged() {
            if (ui.glassWindows > 0 && !ui.tucked && !ui.menuOpen) snapBurst.restart();
        }
    }
    Connections { target: glassBackdrop; function onLoaded() { fboBurst.restart(); } }
    ShaderEffectSource {
        id: bsrc
        sourceItem: glassBackdrop.item
        hideSource: true
        live: dg.fboLive
        visible: false
        sourceRect: Qt.rect(dg.capX, dg.capY, dg.capW, dg.capH)
        textureSize: Qt.size(Math.max(1, Math.round(dg.capW * dg.ds)), Math.max(1, Math.round(dg.capH * dg.ds)))
    }
    MultiEffect {
        id: bblurFx
        source: bsrc
        width: bsrc.sourceRect.width * dg.ds; height: bsrc.sourceRect.height * dg.ds
        blurEnabled: true
        blurMax: 64
        blur: Math.min(1.0, dg.bn)
        autoPaddingEnabled: false
        visible: false
    }
    // real Gaussian pre-blur of the backdrop (Qt MultiEffect): the glass shader refracts THIS texture,
    // so there are no sampled copies of the background any more
    ShaderEffectSource {
        id: bblur
        sourceItem: bblurFx
        live: dg.fboLive
        visible: false
    }
    MultiEffect {
        id: bblur2Fx
        source: bblur
        enabled: dg.bn > 1.0
        width: bsrc.sourceRect.width * dg.ds; height: bsrc.sourceRect.height * dg.ds
        blurEnabled: dg.bn > 1.0
        blurMax: 64
        blur: Math.max(0.0, Math.min(1.0, dg.bn - 1.0))
        autoPaddingEnabled: false
        visible: false
    }
    // second Gaussian pass: only active when the slider goes past a single pass's 64 px limit
    ShaderEffectSource {
        id: bblur2
        // the 2nd pass is a pure copy unless the blur radius exceeds one pass: skip it then (same pixels, one GPU pass less)
        sourceItem: dg.bn > 1.0 ? bblur2Fx : null
        live: dg.bn > 1.0 && dg.fboLive
        visible: false
    }
    ShaderEffect {
        id: glassFx
        x: -padPx; y: -padPx
        width: dock.width + 2 * padPx
        height: dock.height + 2 * padPx
        fragmentShader: root.dockGlassNew ? Qt.resolvedUrl("dockglass.frag.qsb") : Qt.resolvedUrl("shared/liquidglass.frag.qsb")
        onStatusChanged: {
            root.dlog("[macdock-glass] shader status:", status, "(0 = compiled, 1 = uncompiled, 2 = error)", log);
            if (status === ShaderEffect.Error) {
                // the Dock's own shader failed to load: drop back to the shared one; only if THAT fails too, give up on Liquid Glass
                if (root.dockGlassNew) root.dockGlassState = "failed";
                else root.glassState = "failed";
            }
        }
        property variant src: dg.bn > 1.0 ? bblur2 : bblur
        property real padPx: parent.padPx
        property vector2d itemSize: Qt.vector2d(width, height)
        property vector2d glassSize: Qt.vector2d(dock.width, dock.height)
        property vector2d srcSize: Qt.vector2d(dg.capW, dg.capH)
        // where this item's top-left sits inside the (fixed) capture; follows the Dock as it widens / tucks
        property vector2d srcOffset: Qt.vector2d(
            LiquidGlass.srcOffsetX(dock.x + (root.dockPosition === "right" ? (win.modelData.width - ui.width) : 0), dg.capX, padPx),
            LiquidGlass.srcOffsetY(dock.y + (root.isVertical ? 0 : (win.modelData.height - ui.height)), dg.capY, padPx))
        property real pad: padPx
        property real radius: root.cornerRadius
        property real bezel: Math.min(dock.height * 0.36, 26)
        property real thickness: 30 * root.glassLiquid
        property real dispersion: 0.06 * root.glassLiquid
        property real magnify: 0.08 * root.glassLiquid
        property real rim: root.glassRim * 0.20
        property real grain: root.glassGrain * 0.3     // quieter noise on the Dock glass
        property real blurPx: 1.5            // tiny residual smoothing; the real blur is the MultiEffect pre-pass
        property real tintMix: root.glassOpacity * 0.55
        property real saturation: 1.25
        property real dark: root.dockDark ? 1 : 0
        property real debug: root.glassDebug ? 1 : 0
        // Keep the Dock glass clean: no drop shadow.
        property real shadowAmt: 0
        property real rimTint: 0
        property real ringW: 0
        // dockglass.frag declares `vec4 edgeTint` (the wallpaper's dominant colour + how strongly
        // the edge light leans toward it). Without the matching property the uniform stayed 0, so every start
        // logged "ShaderEffect: 'edgeTint' does not have a matching property" and the edge tint was dead.
        property vector4d edgeTint: Qt.vector4d(dg.edgeCol.r, dg.edgeCol.g, dg.edgeCol.b, root.glassRim * 0.35)
    }
}
