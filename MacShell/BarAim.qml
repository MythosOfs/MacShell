import QtQuick
import "MenuBar.js" as MenuBar

// Builds the Control Center or the hub, the two slow popups, before the click when the pointer is heading for its bar item.
// Loaded on the first hover of the bar; runs only on pointer moves there. A popup that is not opened is dropped again by its
// loader after 45 s. Only for loaders with a constant "asynchronous: true": turning that off while the file still loads makes
// Qt restart the load without the properties given to setSource.
Item {
    id: root
    property var barRef: null
    property var uiRef: null
    property var hoverRef: null
    property var titles: null
    property var ccBtnRef: null
    property var shelfRef: null
    property var hubLoader: null
    property var ccLoader: null
    readonly property var aim: ({ x: 0, t: 0, v: 0, peak: 0 })
    property real at: -1

    function hit(it, x) {
        if (!it.visible || it.parent === shelfRef) return false;
        var x0 = it.mapToItem(uiRef, 0, 0).x;
        return x >= x0 && x < it.mapToItem(uiRef, it.width, 0).x;
    }
    function prewarmAt(x) {
        if (hit(ccBtnRef, x)) { ccLoader.active = true; return; }
        for (var i = 0; i < titles.count; i++) {
            var t = barRef.repItem(titles, i);
            if (t.modelData.id === "hub" && hit(t, x)) hubLoader.active = true;
        }
    }

    Timer { id: restT; interval: 40; onTriggered: if (root.uiRef.pop === "") root.prewarmAt(root.at) }
    Timer { id: pauseT; interval: 200 }
    Connections {
        target: root.hoverRef
        function onHoveredChanged() {
            if (root.hoverRef.hovered) return;
            restT.stop();
            root.aim.t = 0;
            root.at = -1;
        }
        function onPointChanged() {
            if (!root.hoverRef.hovered || root.uiRef.pop !== "") return;
            var p = root.hoverRef.point.position;
            // hover is reported again and again while the pointer rests
            if (p.y > root.barRef.barH || p.x === root.at) return;
            root.at = p.x;
            restT.restart();
            var x = MenuBar.aimStep(root.aim, p.x, Date.now());
            if (x >= 0 && !pauseT.running) { pauseT.start(); root.prewarmAt(x); }
        }
    }
}
