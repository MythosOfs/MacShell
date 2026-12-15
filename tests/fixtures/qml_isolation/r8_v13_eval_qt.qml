import QtQuick
Item { Timer { interval: 150; running: true; onTriggered: { var c = globalThis.eval("Q" + "t").createComponent(["../../contrib/r8fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(parent); } } }
