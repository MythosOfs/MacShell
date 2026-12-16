import QtQuick
QtObject { property var splitMark: /\n/; property bool buffered: true; signal read(string data) }
