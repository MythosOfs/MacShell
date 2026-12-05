import QtQuick
Item { Loader { id: l; active: false } Timer { interval: 150; running: true; onTriggered: { Reflect.set(l, "source", ["../../contrib/r8fixture/", "Shared", ".qml"].join("")); l.active = true; } } }
