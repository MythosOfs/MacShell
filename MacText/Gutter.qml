import QtQuick

Item {
    id: g

    property var editor: null
    property var flick: null
    property var lineStarts: []
    property int fontSize: 12
    property string fontFamily: "monospace"
    property color textColor: "transparent"
    property color bgColor: "transparent"
    property color sepColor: "transparent"
    property real padTop: 0
    property real lineHeight: 16
    property var visibleLines: []

    function refresh() {
        if (!editor || !flick || !lineStarts || lineStarts.length === 0) {
            visibleLines = [];
            return;
        }
        var total = lineStarts.length;
        var viewTop = flick.contentY - editor.y - 4;
        var viewBottom = flick.contentY + flick.height - editor.y + 4;
        var lo = 0, hi = total - 1, first = total - 1;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            var r = editor.positionToRectangle(lineStarts[mid]);
            if (r.y + r.height >= viewTop) { first = mid; hi = mid - 1; }
            else lo = mid + 1;
        }
        var out = [];
        var count = 0;
        for (var i = first; i < total && count < 200; i++) {
            var rect = editor.positionToRectangle(lineStarts[i]);
            if (rect.y > viewBottom) break;
            out.push({ n: i + 1, y: editor.y + rect.y - flick.contentY });
            count++;
        }
        visibleLines = out;
    }

    Connections {
        target: g.flick
        function onContentYChanged() { g.refresh(); }
        function onHeightChanged() { g.refresh(); }
        function onContentHeightChanged() { g.refresh(); }
    }
    Connections {
        target: g.editor
        function onTextChanged() { g.refresh(); }
        function onContentHeightChanged() { g.refresh(); }
        function onCursorRectangleChanged() { }
    }
    onLineStartsChanged: Qt.callLater(refresh)
    onFontSizeChanged: Qt.callLater(refresh)
    onFontFamilyChanged: Qt.callLater(refresh)
    onHeightChanged: Qt.callLater(refresh)
    Component.onCompleted: Qt.callLater(refresh)

    Rectangle {
        anchors.fill: parent
        color: g.bgColor
    }
    Rectangle {
        anchors.right: parent.right
        width: 1
        height: parent.height
        color: g.sepColor
    }
    Repeater {
        model: g.visibleLines
        delegate: Text {
            required property var modelData
            x: 0
            y: modelData.y
            width: g.width - 10
            horizontalAlignment: Text.AlignRight
            textFormat: Text.PlainText
            text: String(modelData.n)
            color: g.textColor
            font.family: g.fontFamily
            font.pixelSize: g.fontSize
        }
    }
}
