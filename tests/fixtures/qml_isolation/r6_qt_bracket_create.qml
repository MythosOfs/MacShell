import QtQuick
Item { Timer { interval: 100; running: true; onTriggered: { var p = ["../../contrib/r7fixture/", "Shared", ".qml"].join(""); Qt["createComponent"](p); } } }
