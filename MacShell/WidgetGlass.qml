// One desktop widget's Liquid Glass surface.
//
// The wallpaper capture + blur is shared per screen (WidgetGlassSource); this item only runs the
// refraction shader and maps the widget's own rectangle onto the shared texture. srcOffset is the
// widget's position in screen coordinates, so dragging / resizing changes a uniform, and
// srcSize is the shared texture's logical screen size. No widget-local FBO.

import QtQuick
import "shared/LiquidGlass.js" as LiquidGlass

Item {
    id: g

    property var widget: null
    property Item glassSource: null

    property real shadowAmt: 0
    property real flatInner: 1
    property real rimTint: 1
    property real ringW: 0

    signal failed()

    readonly property real padPx: LiquidGlass.SHADER_PAD

    function glassProp(name, fallback) { return g.glassSource ? (g.glassSource[name] !== undefined ? g.glassSource[name] : fallback) : fallback; }

    // The Loader around this item sets its size to the widget's, so the shader's margin goes on the effect itself.
    ShaderEffect {
        anchors.fill: parent
        anchors.margins: -g.padPx
        fragmentShader: Qt.resolvedUrl("shared/liquidglass.frag.qsb")
        onStatusChanged: if (status === ShaderEffect.Error) g.failed()

        property variant src: g.glassProp("texture", null)
        property vector2d itemSize: Qt.vector2d(width, height)
        property vector2d glassSize: Qt.vector2d(g.widget ? g.widget.width : 0, g.widget ? g.widget.height : 0)
        property vector2d srcSize: Qt.vector2d(g.glassProp("texW", 1), g.glassProp("texH", 1))
        property vector2d srcOffset: Qt.vector2d(g.widget ? LiquidGlass.srcOffsetX(g.widget.screenX, 0, g.padPx) : 0,
                                                 g.widget ? LiquidGlass.srcOffsetY(g.widget.screenY, 0, g.padPx) : 0)

        property real pad: g.padPx
        property real radius: g.widget ? g.widget.radiusPx : 0
        property real bezel: g.widget ? Math.min(Math.min(g.widget.width, g.widget.height) * 0.36, 26) : 0
        property real thickness: g.widget ? 30 * g.widget.glassLiquid : 0
        property real dispersion: g.widget ? 0.06 * g.widget.glassLiquid : 0
        property real magnify: g.widget ? 0.08 * g.widget.glassLiquid * Math.min(1, 90 / g.widget.height) : 0
        property real rim: g.widget ? g.widget.glassRim : 0
        property real grain: g.widget ? g.widget.glassGrain * 0.15 : 0
        property real blurPx: 1.0
        property real tintMix: g.widget ? g.widget.tint : 0
        property real saturation: 1.25
        property real dark: g.widget && g.widget.dark ? 1 : 0
        property real debug: 0
        property real shadowAmt: g.shadowAmt
        property real flatInner: g.flatInner
        property real rimTint: g.rimTint
        property real ringW: g.ringW
    }
}
