import QtQuick
Item { Component.onCompleted: { const mk = Qt.createComponent; var c = mk(["../contrib/r7fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(null); } }
