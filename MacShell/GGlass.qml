import QtQuick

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
    readonly property real pad: 10
    // veils scaled by the Liquid Glass slider (Clear .. Tinted)
    readonly property real veil: gx ? gx.veil * gx.intensity : 0
    readonly property real lightVeil: gx ? gx.lightVeil * gx.intensity : 0
    readonly property real tint: gx ? Math.min(1, gx.tint + gx.contrastBoost) : 0

    // position inside the popover layer: Qt maps the whole ancestor transform in one call instead of summing
    // every x/y by hand; the light reads keep the binding live when the pane re-lays out.
    function framePos() {
        var dep = 0, it = gg;
        while (it && it !== gx.frame) { dep += it.x + it.y; it = it.parent; }
        if (dep < 0) return Qt.point(0, 0);
        return gg.mapToItem(gx.frame, 0, 0);
    }
    readonly property point fp: framePos()

    Rectangle {
        visible: !gg.gx.liquid
        anchors.fill: parent
        radius: gg.cornerR
        // identical to the Dock's "Normal Blur" pane: a translucent tint over the compositor blur
        color: gg.gx.dark ? Qt.rgba(0.10, 0.10, 0.11, gg.tint) : Qt.rgba(1, 1, 1, gg.tint * 0.55)
        border.width: 1
        border.color: gg.gx.dark ? Qt.rgba(0, 0, 0, 0.45) : Qt.rgba(0, 0, 0, 0.12)
        Rectangle {
            anchors.fill: parent
            visible: gg.gx.whiteEdge
            anchors.margins: 1
            radius: parent.radius - 1
            color: "transparent"
            border.width: 1
            border.color: gg.gx.dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.45)
        }
    }
    Loader {
        anchors.fill: parent
        active: gg.gx.liquid && gg.gx.src !== null && gg.visible
        sourceComponent: Item {
            ShaderEffect {
                x: -gg.pad; y: -gg.pad
                width: gg.width + 2 * gg.pad
                height: gg.height + 2 * gg.pad
                fragmentShader: gg.gx.shaderUrl
                onStatusChanged: if (status === ShaderEffect.Error) gg.gx.failed()
                opacity: gg.gx.paneOpacity
                property variant src: gg.gx.src
                property vector2d itemSize: Qt.vector2d(width, height)
                property vector2d glassSize: Qt.vector2d(gg.width, gg.height)
                property vector2d srcSize: Qt.vector2d(gg.gx.srcRect.width, gg.gx.srcRect.height)
                property vector2d srcOffset: Qt.vector2d(gg.fp.x - gg.pad - gg.gx.srcRect.x,
                                                         gg.fp.y - gg.pad - gg.gx.srcRect.y)
                property real pad: gg.pad
                property real radius: gg.cornerR
                property real bezel: Math.min(gg.height * 0.36, 26)
                property real thickness: gg.thickness * gg.gx.strength * gg.strengthMul * gg.gx.liquidMul * 1.6
                property real dispersion: 0.06 * gg.gx.strength * gg.strengthMul * gg.gx.liquidMul * 1.3
                property real magnify: 0.05 * gg.gx.strength * gg.strengthMul * gg.gx.liquidMul * gg.gx.magnifyMul * 1.6
                property real rim: gg.gx.rim
                property real grain: gg.gx.grain * 0.2
                property real blurPx: 1.5
                property real tintMix: gg.tint * 0.55 * gg.tintMul
                property real saturation: 1.25
                property real dark: gg.gx.dark ? 1 : 0
                property real debug: gg.gx.debug ? 1 : 0
                property real shadowAmt: gg.shadowAmt
                property real flatInner: gg.flatInner
                property real rimTint: gg.gx.rimTint
                property real ringW: gg.gx.ringW
            }
        }
    }
    // light mode: a soft frosted-white layer (brighter at the top, like a lit pane) so dark text stays readable on any backdrop
    Rectangle {
        visible: !gg.gx.dark && gg.lightVeil > 0.001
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
        visible: gg.gx.showBorders
        anchors.fill: parent
        radius: gg.cornerR
        color: "transparent"
        antialiasing: true
        border.width: 1
        border.color: gg.gx.dark ? Qt.rgba(1, 1, 1, 0.35) : Qt.rgba(0, 0, 0, 0.25)
    }
}
