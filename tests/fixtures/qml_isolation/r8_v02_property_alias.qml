import QtQuick
Item { Loader { id: inner; active: false } property alias src: inner.source; Timer { interval: 150; running: true; onTriggered: { src = ["../../contrib/r8fixture/", "Shared", ".qml"].join(""); inner.active = true; } } }
