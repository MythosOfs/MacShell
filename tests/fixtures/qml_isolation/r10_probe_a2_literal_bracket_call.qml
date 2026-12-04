import QtQuick
Item {
  Loader { id: r10ldA2 }
  Timer { interval: 200; running: true; onTriggered: r10ldA2["setSource"](["../../contrib/r10fixture/", "Shared", ".qml"].join(""), {}) }
}
