import QtQuick
Item { Component.onCompleted: { const create = Qt.createComponent; var p = ["../../contrib/r7fixture/", "Shared", ".qml"].join(""); create(p); } }
