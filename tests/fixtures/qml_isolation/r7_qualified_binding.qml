import QtQuick
Item { id: root; property bool armed: false; Loader { id: sourceLoader } Binding { sourceLoader.source: ["../../contrib/r7fixture/", "Shared", ".qml"].join(""); when: root.armed } Timer { interval: 170; running: true; onTriggered: root.armed = true } }
