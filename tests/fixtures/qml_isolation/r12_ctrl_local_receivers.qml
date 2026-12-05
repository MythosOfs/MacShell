import QtQuick
import QtQuick.Controls
Item {
    id: root
    Component { id: pageOne; Item {} }
    StackView { id: stack; anchors.fill: parent; initialItem: pageOne }
    Item { id: canvas; property var shape: ({ pts: [] }) }
    property var queue: []
    property string cover: Qt.resolvedUrl("../Glass.qml").toString().replace("file://", "")
    function add(list, name) { if (list.indexOf(name) < 0) list.push(name); }
    function collect(u, flag) {
        var ms = [];
        if (flag) { ms.push(u); }
        var tags = [1];
        tags.push(parseInt(u) * 60);
        var map = {};
        map[u] = [];
        map[u].push(u);
        queue.push(u);
        canvas.shape.pts.push(u);
        return String(u).replace(/÷/g, "/");
    }
    function back() { if (StackView.view.depth > 1) StackView.view.pop(); }
}
