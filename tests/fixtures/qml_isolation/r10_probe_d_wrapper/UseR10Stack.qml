import QtQuick
Item {
  R10Stack { id: r10st }
  Timer { interval: 200; running: true; onTriggered: { var s = r10st; s.push(["../../../contrib/r10fixture/", "Shared", ".qml"].join("")); } }
}
