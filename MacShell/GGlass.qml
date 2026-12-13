import QtQuick
import "shared/LiquidGlass.js" as LiquidGlass

// One Liquid Glass slab (tile, button, pill, panel) sampling the shared backdrop of its GlassCtx
// (MacBar's Control Center / Spotlight / popovers and the standalone ScreenGlass all use this one.)
Item {
    id: gg
    property var gx: null
    property real cornerR: 22
    property real thickness: 24
    property real strengthMul: 1.0
    property real tintMul: 1.0
    property real shadowAmt: 0.5
    property real flatInner: 0          // 1 = drop the darker inner edge shading (needs the rebuilt liquidglass shader)
    readonly property real pad: LiquidGlass.SHADER_PAD
    // gx is null while the slab is being torn down (its GlassCtx parent is already gone); every binding below used
    // to dereference it anyway and Qt logged "Cannot read property 'liquid'/'frame' of null". Route all reads
    // through `g`, which falls back to an inert context instead of null.
    readonly property var g: gx ? gx : noCtx
    QtObject {
        id: noCtx
        property bool liquid: false
        property var src: null
        property var frame: null
        property url shaderUrl: ""
        property real paneOpacity: 1
        property rect srcRect: Qt.rect(0, 0, 1, 1)
        property real strength: 1
        property real liquidMul: 1
        property real magnifyMul: 1
        property real rim: 0
        property real grain: 0
        property bool dark: true
        property bool debug: false
        property real rimTint: 0
        property real ringW: 0
        property bool whiteEdge: false
        property bool showBorders: false
        property real veil: 0
        property real lightVeil: 0
        property real intensity: 1
        property real tint: 0
        property real contrastBoost: 0
        property color a11yBorderDark: Qt.rgba(1, 1, 1, 0.35)
        property color a11yBorderLight: Qt.rgba(0, 0, 0, 0.25)
        function failed() {}
    }
    // veils scaled by the Liquid Glass slider (Clear .. Tinted)
    readonly property real veil: g.veil * g.intensity
    readonly property real lightVeil: g.lightVeil * g.intensity
    readonly property real tint: Math.min(1, g.tint + g.contrastBoost)

    // position inside the popover layer, in the frame's own UNSCALED coordinates: srcOffset is consumed there, so
    // summing the raw ancestor x/y is correct. mapToItem would fold ancestor scale (barPopupScale / uiS) in.
    // Returns (0, 0) when the slab has no usable context / frame, or when the frame is not actually an ancestor
    // of this slab (the old loop silently summed coordinates up to the scene root in that case).
    function framePos() {
        var frame = gg.g.frame;
        if (!frame) return Qt.point(0, 0);
        var px = 0, py = 0, it = gg;
        while (it && it !== frame) { px += it.x; py += it.y; it = it.parent; }
        if (it !== frame) return Qt.point(0, 0);
        return Qt.point(px, py);
    }
    readonly property point fp: framePos()

    Rectangle {
        visible: !gg.g.liquid
        anchors.fill: parent
        radius: gg.cornerR
        // identical to the Dock's "Normal Blur" pane: a translucent tint over the compositor blur
        color: gg.g.dark ? Qt.rgba(0.10, 0.10, 0.11, gg.tint) : Qt.rgba(1, 1, 1, gg.tint * 0.55)
        border.width: 1
        border.color: gg.g.dark ? Qt.rgba(0, 0, 0, 0.45) : Qt.rgba(0, 0, 0, 0.12)
        Rectangle {
            anchors.fill: parent
            visible: gg.g.whiteEdge
            anchors.margins: 1
            radius: parent.radius - 1
            color: "transparent"
            border.width: 1
            border.color: gg.g.dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.45)
        }
    }
    Loader {
        anchors.fill: parent
        active: gg.g.liquid && gg.g.src !== null && gg.visible
        sourceComponent: Item {
            ShaderEffect {
                x: -gg.pad; y: -gg.pad
                width: gg.width + 2 * gg.pad
                height: gg.height + 2 * gg.pad
                // kept as gg.gx (not the null-safe gg.g) so the static URL-sink allowlist entry stays a literal
                // property access; this ShaderEffect only exists inside a Loader that already requires gx.liquid.
                fragmentShader: gg.gx.shaderUrl
                onStatusChanged: if (status === ShaderEffect.Error) gg.g.failed()
                opacity: gg.g.paneOpacity
                property variant src: gg.g.src
                property vector2d itemSize: Qt.vector2d(width, height)
                property vector2d glassSize: Qt.vector2d(gg.width, gg.height)
                property vector2d srcSize: Qt.vector2d(gg.g.srcRect.width, gg.g.srcRect.height)
                property vector2d srcOffset: Qt.vector2d(LiquidGlass.srcOffsetX(gg.fp.x, gg.g.srcRect.x, gg.pad),
                                                         LiquidGlass.srcOffsetY(gg.fp.y, gg.g.srcRect.y, gg.pad))
                property real pad: gg.pad
                property real radius: gg.cornerR
                property real bezel: Math.min(gg.height * 0.36, 26)
                property real thickness: gg.thickness * gg.g.strength * gg.strengthMul * gg.g.liquidMul * 1.6
                property real dispersion: 0.06 * gg.g.strength * gg.strengthMul * gg.g.liquidMul * 1.3
                property real magnify: 0.05 * gg.g.strength * gg.strengthMul * gg.g.liquidMul * gg.g.magnifyMul * 1.6
                property real rim: gg.g.rim
                property real grain: gg.g.grain * 0.2
                property real blurPx: 1.5
                property real tintMix: gg.tint * 0.55 * gg.tintMul
                property real saturation: 1.25
                property real dark: gg.g.dark ? 1 : 0
                property real debug: gg.g.debug ? 1 : 0
                property real shadowAmt: gg.shadowAmt
                property real flatInner: gg.flatInner
                property real rimTint: gg.g.rimTint
                property real ringW: gg.g.ringW
            }
        }
    }
    // light mode: a soft frosted-white layer (brighter at the top, like a lit pane) so dark text stays readable on any backdrop
    Rectangle {
        visible: !gg.g.dark && gg.lightVeil > 0.001
        anchors.fill: parent
        radius: gg.cornerR
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, Math.min(1, 0.40 * gg.lightVeil)) }
            GradientStop { position: 1.0; color: Qt.rgba(0.96, 0.96, 0.98, Math.min(1, 0.30 * gg.lightVeil)) }
        }
        border.width: 1
        border.color: Qt.rgba(1, 1, 1, 0.55)
    }
    // dark mode: the same deep, even dark tint the Dock's labels / right-click menu have
    Rectangle {
        visible: gg.veil > 0.001
        anchors.fill: parent
        radius: gg.cornerR
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.rgba(56 / 255, 56 / 255, 62 / 255, Math.min(1, 0.50 * gg.veil)) }
            GradientStop { position: 1.0; color: Qt.rgba(30 / 255, 30 / 255, 34 / 255, Math.min(1, 0.58 * gg.veil)) }
        }
    }
    // Accessibility "Show borders": white 35 % in dark mode, black 25 % in light mode
    Rectangle {
        visible: gg.g.showBorders
        anchors.fill: parent
        radius: gg.cornerR
        color: "transparent"
        antialiasing: true
        border.width: 1
        border.color: gg.g.dark ? gg.g.a11yBorderDark : gg.g.a11yBorderLight
    }
}
