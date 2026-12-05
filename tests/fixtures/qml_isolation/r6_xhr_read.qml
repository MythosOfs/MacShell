import QtQuick
Item { Component.onCompleted: { var x = new XMLHttpRequest(); x.open("GET", ["../../contrib/r7fixture/", "Shared", ".qml"].join("")); x.send(); } }
