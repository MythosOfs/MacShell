import QtQuick
import QtQuick.Effects

Item {
    id: wifiPop
    z: 10
    property var barRef: null
    property var uiRef: null
    property var hostLoader: null
    property Component contentComp: null
    // anchor X, latched while this popover is open: uiRef.menuX is shared and is overwritten (e.g. 0 by the Control Center)
    // while this one is still folding away, which used to fling its closing animation to the top-left corner
    property real mx: 0
    readonly property bool latchOn: uiRef.pop === "wifi" && hostLoader.status === Loader.Ready
    onLatchOnChanged: if (latchOn) mx = uiRef.menuX
    // ── morph: the popover is ONE glass shape that grows out of the Wi-Fi icon (or the Control Center tile)
    // into the full menu, while the whole thing starts out of focus and sharpens as it opens. Closing folds it
    // back into the icon and blurs it out again.
    readonly property real ps: barRef.barPopupScale
    readonly property real fullW: 320
    readonly property real fullH: barRef.loaderHeight(wifiLoad, 120) + 24
    readonly property bool fromCC: wifiPop.mx >= uiRef.width - 1
    // the rectangle it grows from (in screen px)
    readonly property real srcW: fromCC ? 44 : 26
    readonly property real srcH: fromCC ? 30 : 22
    readonly property real srcX: fromCC ? uiRef.width - 64 : wifiPop.mx + 1
    readonly property real srcY: fromCC ? barRef.barH + 36 : Math.max(0, (barRef.barH - 22) / 2)
    // the rectangle it grows into
    readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, wifiPop.mx + 14 - fullW * ps / 2))
    readonly property real dstY: barRef.barH + 6

    readonly property bool opening: uiRef.pop === "wifi" && hostLoader.status === Loader.Ready
    // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
    Spring { id: wifiPopOpenS; target: wifiPop.opening ? 1 : 0; response: wifiPop.opening ? 0.28 : 0.2; epsilon: wifiPop.opening ? 0.001 : 0.02; animated: !barRef.reduceMotion }
    readonly property real openT: wifiPopOpenS.value
    // clamped copy for things that must not overshoot
    readonly property real t: Math.max(0, Math.min(1, openT))
    // the size follows openT, the content fades in a little later
    readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

    width: (srcW + (fullW * ps - srcW) * openT) / ps
    height: (srcH + (fullH * ps - srcH) * openT) / ps
    x: srcX + (dstX - srcX) * openT
    y: srcY + (dstY - srcY) * openT
    opacity: Math.min(1, t * 4)
    visible: openT > 0.002
    scale: ps
    transformOrigin: Item.TopLeft

    // morph blur: only exists while the animation runs, so the open popover is drawn directly (crisp text)
    readonly property real blurAmt: Math.pow(1 - t, 1.3)
    readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
    layer.enabled: morphing
    layer.smooth: true
    layer.effect: MultiEffect {
        blurEnabled: true
        blurMax: 48
        blur: wifiPop.blurAmt * 0.9
        autoPaddingEnabled: true
    }

    PopGlassCtx { barCtx: barRef; id: wifiPopGlass; pop: wifiPop; fromCC: wifiPop.fromCC; frame: uiRef; source: uiRef.glassSrc; fullW: wifiPop.fullW; fullH: wifiPop.fullH }
    GGlass { anchors.fill: parent; gx: wifiPopGlass.ctx; cornerR: Math.min(26, 8 + 18 * wifiPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
    MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(26, 8 + 18 * wifiPop.t); dark: wifiPopGlass.ctx.dark; tint: wifiPopGlass.ctx.borderTint; amount: 1 }   // same border as the top-bar menus
    MouseArea { anchors.fill: parent }          // swallow clicks on empty glass so the popover doesn't close

    // the content keeps its full size and is revealed by the growing glass (clipped), fading in and settling
    // up from a few px below, so nothing reflows while the shape morphs
    Item {
        id: wifiClip
        anchors.fill: parent
        anchors.margins: 1
        clip: true
        Loader {
            id: wifiLoad
            sourceComponent: contentComp
            x: 11; y: 11 + 10 * (1 - wifiPop.contentT)
            width: wifiPop.fullW - 24
            opacity: wifiPop.contentT
        }
    }
}
