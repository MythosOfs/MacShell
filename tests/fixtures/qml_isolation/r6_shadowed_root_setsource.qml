import QtQuick
Item { Component { id: r6Inactive; Loader { id: root; Component.onCompleted: root.setSource(["../../contrib/r7fixture/", "Shared", ".qml"].join("")) } } }
