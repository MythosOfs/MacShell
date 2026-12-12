import QtQuick

// Context for a group of glass slabs that all read ONE shared backdrop texture, so a whole panel full of
// tiles and buttons costs a single backdrop capture instead of one per slab.
QtObject {
    property var src: null                          // the ShaderEffectSource holding the backdrop
    property rect srcRect: Qt.rect(0, 0, 1, 1)      // where that texture sits, in `frame` coordinates
    property Item frame: null                       // coordinate space of srcRect (the popover layer)
    property bool liquid: false
    property url shaderUrl: ""
    property bool dark: true
    property real tint: 0.4
    property real veil: 0               // >0: a Dock-label style dark layer over the glass (0..1 strength), for dark mode
    property real lightVeil: 1.0        // light mode: strength of the frosted-white layer over the glass (0 = none)
    property real intensity: 1.0        // Liquid Glass slider (Clear 0.35 .. 1 default .. 1.6 Tinted): scales veil and lightVeil
    property real strength: 1.0
    property real blur: 5               // base backdrop blur radius, px (settings slider)
    property real blurMul: 1.0          // scales the backdrop blur radius of every slab in this context
    property real liquidMul: 1.0        // scales refraction / dispersion / magnify of every slab in this context
    property real magnifyMul: 1.0       // 0 = no vertical lens across the whole slab: what is behind lines up exactly with the real screen
    property real paneOpacity: 1.0      // <1 lets the compositor blur show through the shader pane
    property real rim: 0.45
    property real rimTint: 0            // 1 = rim + border line take a brighter shade of the glass's own local colour
    property real ringW: 0              // width (px) of the thin border line along the edge, 0 = none
    property color borderTint: "#8A9AB5"   // wallpaper's dominant colour, for the MenuBorder drawn over each slab
    property real borderAmount: 1          // strength of that MenuBorder
    property bool whiteEdge: true       // the light inner ring of the non-liquid pane (off for Spotlight: dark outline only)
    property bool menuDepth: false      // rich File-menu dark mode depth gradient + precision double edge
    property bool showBorders: false    // Accessibility "Show borders": 1 px contour around every slab
    property color a11yBorderDark: Qt.rgba(1, 1, 1, 0.35)
    property color a11yBorderLight: Qt.rgba(0, 0, 0, 0.25)
    property real contrastBoost: 0      // Accessibility "Increase contrast": added to tint (0.25 when on)
    property real grain: 0.03
    property bool debug: false
    signal failed()
}
