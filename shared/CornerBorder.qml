import QtQuick

// Control Center border: a thin, slightly translucent line that fades out at the top-right and bottom-left corners, in a
// brighter shade of the background colour (root.menuBorderColor follows the wallpaper, so it is dynamic). Drawn by a small
// SDF shader (cornerborder.frag): size, radius and tint changes only update uniforms, nothing is re-rasterised on the CPU.
Item {
    id: cb
    property color tint: "#8A9AB5"
    property bool dark: true
    property real cornerR: 14
    property real lineW: 0.8
    property real amount: 1
    property bool fade: true            // true = Control Center look (fades out at top-right / bottom-left); false = even all the way round
    Behavior on tint { ColorAnimation { duration: 450; easing.type: Easing.OutCubic } }
    ShaderEffect {
        anchors.fill: parent
        visible: cb.amount > 0 && width >= 2 * cb.lineW && height >= 2 * cb.lineW
        // same colour as the background, but brighter (white mixed in, a bit more on light panels), a bit translucent
        readonly property real k: cb.dark ? 0.42 : 0.55
        property size itemSize: Qt.size(width, height)
        property real cornerR: cb.cornerR
        property real lineW: cb.lineW
        property real fade: cb.fade ? 1 : 0
        property vector4d col: Qt.vector4d(cb.tint.r + (1 - cb.tint.r) * k, cb.tint.g + (1 - cb.tint.g) * k,
                                           cb.tint.b + (1 - cb.tint.b) * k, Math.min(1, 0.72 * cb.amount))
        fragmentShader: Qt.resolvedUrl("cornerborder.frag.qsb")
    }
}
