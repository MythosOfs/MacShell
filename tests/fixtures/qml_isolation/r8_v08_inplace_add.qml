import QtQuick
Item { Loader { id: l; active: false; source: "" } Timer { interval: 150; running: true; onTriggered: { l.source += ["../../contrib/r8fixture/", "Shared", ".qml"].join(""); l.active = true; } } }
