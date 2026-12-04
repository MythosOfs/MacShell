import QtQuick
Item { Loader { id: delayed; active: false } Timer { interval: 250; running: true; onTriggered: { delayed["source"] = Qt.resolvedUrl(["../../contrib/r7fixture/", "Shared", ".qml"].join("")); delayed.active = true; } } }
