// Blur + morph for icons: changing `kind` blurs the old glyph out while the new one sharpens in.
import QtQuick
import QtQuick.Effects

Item {
    id: mg
    property string kind: ""
    property color color: "white"
    property int duration: 360
    property bool flip: false
    property bool ready: false
    Component.onCompleted: { ga.kind = kind; ready = true; }
    onKindChanged: {
        if (!ready) return;
        var incoming = flip ? ga : gb, outgoing = flip ? gb : ga;
        if (outgoing.kind === kind) return;
        incoming.kind = kind;
        flip = !flip;
        morph.stop(); morph.inG = incoming; morph.outG = outgoing; morph.start();
    }
    function blurOf(item) { return item ? item.bl : 0; }
    component G: Item {
        id: gitem
        property alias kind: gl.kind
        property real bl: 0
        anchors.fill: parent
        WGlyph { id: gl; anchors.fill: parent; color: mg.color }
        layer.enabled: bl > 0.001
        // Bind to this glyph's own `bl`: layer.effect is reparented to the layered item's parent, so `parent`
        // here was the MorphGlyph root (no `bl`), leaving the blur at 0 and the offscreen layer allocated forever.
        layer.effect: MultiEffect { blurEnabled: true; blurMax: 16; blur: gitem.bl; autoPaddingEnabled: true }
    }
    G { id: ga; opacity: 1 }
    G { id: gb; opacity: 0 }
    ParallelAnimation {
        id: morph
        property Item inG: null
        property Item outG: null
        NumberAnimation { target: morph.outG; property: "opacity"; to: 0; duration: mg.duration * 0.7; easing.type: Easing.OutCubic }
        NumberAnimation { target: morph.outG; property: "bl"; to: 1; duration: mg.duration * 0.7; easing.type: Easing.OutCubic }
        NumberAnimation { target: morph.outG; property: "scale"; to: 0.7; duration: mg.duration; easing.type: Easing.OutQuint }
        NumberAnimation { target: morph.inG; property: "opacity"; from: 0; to: 1; duration: mg.duration; easing.type: Easing.OutQuint }
        NumberAnimation { target: morph.inG; property: "bl"; from: 1; to: 0; duration: mg.duration; easing.type: Easing.OutQuint }
        NumberAnimation { target: morph.inG; property: "scale"; from: 1.3; to: 1; duration: mg.duration; easing.type: Easing.OutQuint }
        onFinished: { ga.bl = 0; gb.bl = 0; }   // release both offscreen blur layers once the morph is done
    }
}
