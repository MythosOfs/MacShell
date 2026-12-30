import QtQuick

// A tone probe on a backdrop texture, registered with the bar while this item lives. ToneProbe.qml, which does the measuring,
// is compiled with the first measurement.
Loader {
    id: probeLoader
    active: false
    source: Qt.resolvedUrl("ToneProbe.qml")
    property var barRef: null
    property var tex: null
    property var probeScreen: null
    property bool usable: false
    readonly property var screen: probeScreen
    readonly property bool ready: usable && !!tex && tex.live === true && tex.width > 0 && !!screen
    function probe() { active = true; return item; }
    function measure(rect, inner, cb) { var p = probe(); return !!p && p.measure(rect, inner, cb); }
    Binding { target: probeLoader.item; property: "tex"; value: probeLoader.tex; when: probeLoader.item !== null }
    Binding { target: probeLoader.item; property: "screen"; value: probeLoader.probeScreen; when: probeLoader.item !== null }
    Binding { target: probeLoader.item; property: "usable"; value: probeLoader.usable; when: probeLoader.item !== null }
    Component.onCompleted: barRef.toneProbeAdd(probeLoader)
    Component.onDestruction: barRef.toneProbeDrop(probeLoader)
}
