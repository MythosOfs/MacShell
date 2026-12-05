import QtQuick
Item { Loader { id: l; active: false } PropertyAction { id: pa; target: l; property: "source"; value: ["../../contrib/r8fixture/", "Shared", ".qml"].join("") } Timer { interval: 150; running: true; onTriggered: { pa.start(); l.active = true; } } }
