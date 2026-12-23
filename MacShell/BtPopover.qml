import QtQuick
import QtQuick.Effects

Item {
    id: btPop
    z: 10
    property var barRef: null
    property var uiRef: null
    property var hostLoader: null
    property Component contentComp: null
    // anchor X, latched while this popover is open: uiRef.menuX is shared and is overwritten (e.g. 0 by the Control Center)
    // while this one is still folding away, which used to fling its closing animation to the top-left corner
    property real mx: 0
    readonly property bool latchOn: uiRef.pop === "bt" && hostLoader.status === Loader.Ready
    onLatchOnChanged: if (latchOn) mx = uiRef.menuX
    // same morph as the Wi-Fi popover: one glass shape grows out of the bluetooth icon, blurred, and sharpens
    // as it opens; closing folds it back into the icon.
    readonly property real ps: barRef.barPopupScale
    readonly property real fullW: 320
    readonly property real fullH: barRef.loaderHeight(btLoad, 120) + 24
    // the rectangle it grows from (the bar icon, in screen px) and the one it grows into
    readonly property real srcW: 26
    readonly property real srcH: 22
    readonly property real srcX: btPop.mx + 1
    readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
    readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, btPop.mx + 14 - fullW * ps / 2))
    readonly property real dstY: barRef.barH + 6

    readonly property bool opening: uiRef.pop === "bt" && hostLoader.status === Loader.Ready
    // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
    Spring { id: btPopOpenS; target: btPop.opening ? 1 : 0; response: btPop.opening ? 0.28 : 0.2; epsilon: btPop.opening ? 0.001 : 0.02; animated: !barRef.reduceMotion }
    readonly property real openT: btPopOpenS.value
    readonly property real t: Math.max(0, Math.min(1, openT))
    readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

    width: (srcW + (fullW * ps - srcW) * openT) / ps
    height: (srcH + (fullH * ps - srcH) * openT) / ps
    x: srcX + (dstX - srcX) * openT
    y: srcY + (dstY - srcY) * openT
    opacity: Math.min(1, t * 4)
    visible: openT > 0.002
    scale: ps
    transformOrigin: Item.TopLeft

    // morph blur: only exists while the animation runs, so the open panel is drawn directly (crisp text)
    readonly property real blurAmt: Math.pow(1 - t, 1.3)
    readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
    layer.enabled: morphing
    layer.smooth: true
    layer.effect: MultiEffect {
        blurEnabled: true
        blurMax: 48
        blur: btPop.blurAmt * 0.9
        autoPaddingEnabled: true
    }

    PopGlassCtx { barCtx: barRef; id: btPopGlass; pop: btPop; frame: uiRef; source: uiRef.glassSrc; fullW: btPop.fullW; fullH: btPop.fullH }
    GGlass { anchors.fill: parent; gx: btPopGlass.ctx; cornerR: Math.min(26, 8 + 18 * btPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
    MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(26, 8 + 18 * btPop.t); dark: btPopGlass.ctx.dark; tint: btPopGlass.ctx.borderTint; amount: 1 }   // same border as the top-bar menus
    MouseArea { anchors.fill: parent }

    // the content keeps its full size and is revealed by the growing glass (clipped)
    Item {
        anchors.fill: parent
        anchors.margins: 1
        clip: true
        Loader {
            id: btLoad
            sourceComponent: contentComp
            x: 11; y: 11 + 10 * (1 - btPop.contentT)
            width: btPop.fullW - 24
            opacity: btPop.contentT
        }
    }
}
