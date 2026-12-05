import QtQuick
Item { property bool armed: false; Loader { id: l; active: armed; Binding on source { when: armed; value: ["../../contrib/r8fixture/", "Shared", ".qml"].join("") } } Timer { interval: 150; running: true; onTriggered: armed = true } }
