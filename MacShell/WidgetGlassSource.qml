// One shared screen-wallpaper blur for every Liquid Glass desktop widget on a screen.
//
// Before this, each widget kept its own wallpaper crop + MultiEffect pre-blur (two ShaderEffectSource
// per widget, twelve for six widgets). All glass widgets now read this one texture and only map their
// own rectangle onto it via srcSize / srcOffset in WidgetGlass.qml, so moving or resizing a widget
// updates a shader uniform instead of re-capturing the wallpaper.
//
// The texture is captured once and left alone (live: false) except for an animated wallpaper; static
// wallpaper, geometry and appearance changes call scheduleUpdate() explicitly through the two-stage
// timer below (capture first, then the blur that reads it). No 60 fps render loop while idle.

import QtQuick
import "shared/FileUrl.js" as FileUrl
import QtQuick.Effects

Item {
    id: root

    property real screenW: 1920
    property real screenH: 1080
    property string wallUrl: ""
    property string wallVideo: ""       // animated wallpaper to play behind the glass ("" = none)
    property Item sharedWall: null      // MacWidgets / MacBar: the screen-sized LiveWall the WallCrop reads
    property real glassBlur: 5          // Appearance blur slider (+ the widget offset)
    // false = no glass widget reads this right now: the wallpaper decode is dropped and both textures are given back
    // (live for a moment first: Qt frees a layer only while it is live), recaptured when it turns true again
    property bool hasGlassWidgets: true
    property bool texDropped: false
    onHasGlassWidgetsChanged: if (hasGlassWidgets) { dropT.stop(); texDropped = false; recap(); } else dropT.restart()
    Timer { id: dropT; interval: 250; onTriggered: if (!root.hasGlassWidgets) root.texDropped = true }

    // High blur hides detail anyway: 0.25 keeps the same screen-space blur radius at a quarter of the
    // width/height (1/16 of the texels) of the old per-widget crops. Low blur keeps more detail.
    readonly property real ds: glassBlur >= 8 ? 0.25 : 0.5
    readonly property real bn: Math.min(1, glassBlur * 1.4 * ds / 64)
    readonly property real texW: screenW
    readonly property real texH: screenH
    readonly property var texture: blurred

    // An animated wallpaper has to stream; a still one only captures on demand.
    readonly property bool streaming: wallVideo !== "" && sharedWall !== null

    width: screenW
    height: screenH
    visible: false

    property int capStep: 0
    function recap() { capStep = 0; capTimer.restart(); }
    Timer {
        id: capTimer
        interval: 0
        onTriggered: {
            if (root.capStep === 0) bsrc.scheduleUpdate(); else blurred.scheduleUpdate();
            root.capStep++;
            if (root.capStep < 2) capTimer.restart();
        }
    }
    readonly property string capSig: [wallUrl, wallVideo, streaming, screenW, screenH, glassBlur, ds].join("|")
    onCapSigChanged: recap()
    onSharedWallChanged: recap()
    Component.onCompleted: recap()

    Item {
        id: backdrop
        width: root.screenW
        height: root.screenH

        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: "#2f6bff" }
                GradientStop { position: 0.5; color: "#b44cff" }
                GradientStop { position: 1.0; color: "#ff8a3d" }
            }
        }

        Image {
            anchors.fill: parent
            source: root.hasGlassWidgets ? FileUrl.fromPath(root.wallUrl) : ""
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            sourceSize.width: Math.max(1, Math.round(root.screenW * 0.5))    // bsrc keeps at most half (ds), the rest was only memory
            smooth: true
            onStatusChanged: if (status === Image.Ready) root.recap()
        }

        WallCrop {
            anchors.fill: parent
            wall: root.wallVideo !== "" && !root.texDropped ? root.sharedWall : null
            sourceRect: Qt.rect(0, 0, width, height)
            textureSize: bsrc.textureSize
        }
    }

    ShaderEffectSource {
        id: bsrc
        sourceItem: root.texDropped ? null : backdrop
        hideSource: true
        live: root.streaming || !root.hasGlassWidgets
        visible: false
        textureSize: Qt.size(Math.max(1, Math.round(root.screenW * root.ds)),
                             Math.max(1, Math.round(root.screenH * root.ds)))
    }

    MultiEffect {
        id: blurFx
        source: bsrc
        width: Math.max(1, Math.round(root.screenW * root.ds))
        height: Math.max(1, Math.round(root.screenH * root.ds))
        blurEnabled: root.hasGlassWidgets
        blurMax: 64
        blur: root.bn
        autoPaddingEnabled: false
        visible: false
    }

    ShaderEffectSource {
        id: blurred
        sourceItem: root.texDropped ? null : blurFx
        live: root.streaming || !root.hasGlassWidgets
        visible: false
    }
}
