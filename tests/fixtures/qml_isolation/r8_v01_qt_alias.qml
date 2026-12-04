import QtQuick
Item { Timer { interval: 150; running: true; onTriggered: { const q = Qt; var c = q.createComponent(["../../contrib/r8fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(parent); } } }
