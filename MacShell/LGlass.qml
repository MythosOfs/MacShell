pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Effects
import "shared/LiquidGlass.js" as LiquidGlass

Item {
    property var barCtx: null
    // false: the backdrop is static (still wallpaper/menu bar) — scheduleUpdate() refreshes the capture
    // explicitly, so no per-frame GPU re-renders are needed. Default true keeps existing callers unchanged.
    property bool liveBackdrop: true
        id: g
        property Item backdrop: null
        property url shaderUrl: ""
        property bool liquid: false
        property bool dark: true
        property real bx: 0                 // position of this slab inside the backdrop item
        property real by: 0
        property real cornerR: 20
        property real tint: 0.4             // 0..1, from the translucency setting
        property real thickness: 30
        property real strength: 1.0         // liquid glass strength multiplier
        property real rim: 0.45
        property real rimTint: 0            // 1 = rim + border line take a brighter shade of the glass's own local colour
        property real shadowAmt: 1          // outer drop shadow (0 = none)
        property real flatInner: 0          // 1 = no darker inner edge shading (needs the rebuilt liquidglass shader)
        property real ringW: 0              // width (px) of the thin border line along the edge, 0 = none
        property real grain: 0.03
        property real blur: 5               // backdrop blur radius, px (settings slider)
        property bool halfRes: false        // the backdrop itself only has half the resolution (Backdrop.ts): blurring it any larger gains nothing
        property bool debug: false
        property real veil: 0               // >0: GGlass's readability veil over the glass (frosted white in light mode, dark in dark mode)
        // Menus that are drawn scaled by the bar size (barPopupScale, around their top-left corner) pass that scale here: the glass shaders
        // position everything in the slab's own UNSCALED coordinates, but the backdrop that is captured has to be the region that really
        // sits behind the scaled menu (same idea as capLocal / capScreen of the Control Center). 1 = the slab is not scaled.
        property real capScale: 1
        property real magnifyMul: 1         // 0 = no vertical lens (menus: the backdrop stays exactly where it really is)
        // true: when the menu bar changes size the capture is dropped, re-attached and every stage re-rendered (the Control Center's method),
        // because the capture used to stay stuck on the old rectangle
        property bool refreshOnResize: false
        signal shaderError()

        Rectangle {
            visible: !g.liquid
            anchors.fill: parent
            radius: g.cornerR
            readonly property real floor: barCtx && barCtx.reduceTransparency ? 0.9 : 0
            color: g.dark ? Qt.rgba(0.12, 0.12, 0.13, Math.max(floor, 0.30 + g.tint * 0.9)) : Qt.rgba(1, 1, 1, Math.max(floor, 0.30 + g.tint * 0.7))
            border.width: 1
            border.color: g.dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(1, 1, 1, 0.55)
        }
        Loader {
            anchors.fill: parent
            active: g.liquid && g.backdrop !== null && g.visible
            sourceComponent: Item {
                id: lg
                readonly property real m: 72     // extra backdrop captured around the slab (refraction + blur reach)
                readonly property real p: LiquidGlass.SHADER_PAD     // shader padding (drop shadow)
                // a Gaussian blur of 8 px or more doesn't need full resolution: blurring at half size is visually identical
                // and costs a quarter of the GPU work, every frame
                readonly property real ds: g.blur >= 8 || g.halfRes ? 0.5 : 1.0
                readonly property real bn: g.blur * 1.4 * ds / 64.0     // blur amount in MultiEffect units (at the reduced size)
                // Resize refresh (same method as the Control Center): after a menu-bar size change the capture is detached for a moment
                // (glassFlip), re-attached, and every stage of the glass is told to re-render.
                property bool glassFlip: false
                Timer {
                    id: lgRefresh
                    interval: 40
                    property bool flip: false
                    onTriggered: {
                        if (!flip) { bsrc.scheduleUpdate(); bblur.scheduleUpdate(); bblur2.scheduleUpdate(); }
                        else if (!lg.glassFlip) { lg.glassFlip = true; lgRefresh.restart(); }
                        else {
                            flip = false;
                            lg.glassFlip = false;
                            bsrc.scheduleUpdate(); bblur.scheduleUpdate(); bblur2.scheduleUpdate();
                        }
                    }
                }
                Connections {
                    target: barCtx
                    enabled: g.refreshOnResize
                    function onBarHeightChanged() { lg.glassFlip = false; lgRefresh.flip = true; lgRefresh.restart(); }
                    function onBarPopupScaleChanged() { lg.glassFlip = false; lgRefresh.flip = true; lgRefresh.restart(); }
                    // windows finished re-tiling after the bar changed size: the backdrop has new pixels, refresh in place
                    function onBarRelayout() { if (!lgRefresh.flip) lgRefresh.restart(); }
                }
                ShaderEffectSource {
                    id: bsrc
                    sourceItem: lg.glassFlip ? null : g.backdrop
                    hideSource: true
                    live: g.liveBackdrop
                    visible: false
                    // screen region behind the (possibly scaled) slab: scaled about the slab's top-left corner (= bx, by)
                    sourceRect: Qt.rect(g.bx - (lg.p + lg.m) * g.capScale, g.by - (lg.p + lg.m) * g.capScale,
                                        (g.width + 2 * (lg.p + lg.m)) * g.capScale, (g.height + 2 * (lg.p + lg.m)) * g.capScale)
                    // the texture keeps the UNSCALED size: the shader maps its pixels against srcSize (unscaled), the capture is stretched to fit
                    textureSize: Qt.size(Math.max(1, Math.round((g.width + 2 * (lg.p + lg.m)) * lg.ds)), Math.max(1, Math.round((g.height + 2 * (lg.p + lg.m)) * lg.ds)))
                }
                MultiEffect {
                    id: bblurFx
                    source: bsrc
                    width: (g.width + 2 * (lg.p + lg.m)) * lg.ds; height: (g.height + 2 * (lg.p + lg.m)) * lg.ds
                    blurEnabled: true
                    blurMax: 64
                    blur: Math.min(1.0, lg.bn)
                    autoPaddingEnabled: false
                    visible: false
                }
                // real Gaussian pre-blur of the backdrop (Qt MultiEffect): the glass shader refracts THIS texture,
                // so there are no sampled copies of the background any more
                ShaderEffectSource {
                    id: bblur
                    sourceItem: bblurFx
                    live: g.liveBackdrop
                    mipmap: true
                    visible: false
                }
                MultiEffect {
                    id: bblur2Fx
                    source: bblur
                    width: (g.width + 2 * (lg.p + lg.m)) * lg.ds; height: (g.height + 2 * (lg.p + lg.m)) * lg.ds
                    blurEnabled: lg.bn > 1.0
                    blurMax: 64
                    blur: Math.max(0.0, Math.min(1.0, lg.bn - 1.0))
                    autoPaddingEnabled: false
                    visible: false
                }
                // second Gaussian pass: only active when the slider goes past a single pass's 64 px limit
                ShaderEffectSource {
                    id: bblur2
                    // the 2nd pass is a pure copy unless the blur radius exceeds one pass: skip it then (same pixels, one GPU pass less)
                    sourceItem: lg.bn > 1.0 ? bblur2Fx : null
                    live: g.liveBackdrop && lg.bn > 1.0
                    mipmap: true
                    visible: false
                }
                ShaderEffect {
                    id: fx
                    x: -lg.p; y: -lg.p
                    width: g.width + 2 * lg.p
                    height: g.height + 2 * lg.p
                    fragmentShader: Qt.resolvedUrl("shared/liquidglass.frag.qsb")
                    onStatusChanged: if (status === ShaderEffect.Error) g.shaderError()
                    property variant src: lg.bn > 1.0 ? bblur2 : bblur
                    property real padPx: lg.p
                    property vector2d itemSize: Qt.vector2d(width, height)
                    property vector2d glassSize: Qt.vector2d(g.width, g.height)
                    property vector2d srcSize: Qt.vector2d(g.width + 2 * (lg.p + lg.m), g.height + 2 * (lg.p + lg.m))
                    property vector2d srcOffset: Qt.vector2d(LiquidGlass.srcOffsetX(lg.p + lg.m, 0, lg.p),
                                                             LiquidGlass.srcOffsetY(lg.p + lg.m, 0, lg.p))
                    property real pad: lg.p
                    property real radius: g.cornerR
                    property real bezel: g.cornerR === 0 ? Math.min(g.height * 0.36, 6) : Math.min(g.height * 0.36, 26)
                    property real thickness: g.thickness * g.strength * 1.6      // bar popovers: boosted to match the stronger dock glass
                    property real dispersion: 0.06 * g.strength * 1.3
                    property real magnify: 0.05 * g.strength * g.magnifyMul * 1.6
                    property real rim: g.rim
                    property real grain: g.grain * 0.2
                    property real blurPx: 1.5
                    property real tintMix: g.tint * 0.55
                    property real saturation: 1.25
                    property real dark: g.dark ? 1 : 0
                    property real debug: g.debug ? 1 : 0
                    property real shadowAmt: g.shadowAmt
                    property real flatInner: g.flatInner
                    property real rimTint: g.rimTint
                    property real ringW: g.ringW
                }
            }
        }
        Rectangle {
            visible: g.veil > 0.001; anchors.fill: parent; radius: g.cornerR
            color: g.dark ? Qt.rgba(0.08, 0.08, 0.09, Math.min(1, 0.54 * g.veil)) : Qt.rgba(0.98, 0.98, 0.99, Math.min(1, 0.40 * g.veil))
        }
    }
