import QtQuick
Item {
  id: ls
  Component { id: r9lc; Loader { objectName: "r9LoaderB" } }
  Timer { interval: 200; running: true; onTriggered: r9lc.createObject(ls, { source: ["../../contrib/r9fixture/", "Shared", ".qml"].join("") }) }
}
