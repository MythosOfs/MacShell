import QtQuick

// registers a tone probe on a backdrop texture with the bar while this item lives
Loader {
    id: probeLoader
    property var barRef: null
    property var tex: null
    property var probeScreen: null
    property bool usable: false
    sourceComponent: barRef ? barRef.toneProbeComp : null
    onLoaded: {
        item.tex = Qt.binding(function () { return probeLoader.tex; });
        item.screen = Qt.binding(function () { return probeLoader.probeScreen; });
        item.usable = Qt.binding(function () { return probeLoader.usable; });
        barRef.toneProbeAdd(item);
    }
    Component.onDestruction: if (item) barRef.toneProbeDrop(item);
}
