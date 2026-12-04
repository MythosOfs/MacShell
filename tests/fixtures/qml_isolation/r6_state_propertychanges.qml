import QtQuick
Item { Loader { id: ldr } states: State { name: "on"; PropertyChanges { target: ldr; source: Qt.resolvedUrl(["../../contrib/r7fixture/", "Shared", ".qml"].join("")) } } }
