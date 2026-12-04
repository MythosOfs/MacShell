import QtQuick
Item { Loader { id: ldr } function setProp(target, key, value) { target[key] = value; } Component.onCompleted: setProp(ldr, "source", ["../../contrib/r7fixture/", "Shared", ".qml"].join("")) }
