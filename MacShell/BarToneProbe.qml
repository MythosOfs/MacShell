import QtQuick

// registers a tone probe on a backdrop texture with the bar while this item lives
Loader {
    id: probeLoader
    property var barRef: null
    property var tex: null
    property var probeScreen: null
    property bool usable: false
    sourceComponent: barRef ? barRef.toneProbeComp : null
    Binding { target: probeLoader.item; property: "tex"; value: probeLoader.tex; when: probeLoader.item !== null }
    Binding { target: probeLoader.item; property: "screen"; value: probeLoader.probeScreen; when: probeLoader.item !== null }
    Binding { target: probeLoader.item; property: "usable"; value: probeLoader.usable; when: probeLoader.item !== null }
    onLoaded: barRef.toneProbeAdd(item);
    Component.onDestruction: if (item) barRef.toneProbeDrop(item);
}
