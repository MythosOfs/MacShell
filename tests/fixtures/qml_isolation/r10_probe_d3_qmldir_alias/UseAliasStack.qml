import QtQuick
Item {
  AliasStack { id: r10as }
  Timer { interval: 200; running: true; onTriggered: { var s = r10as; s.push(["../../../contrib/r10fixture/", "Shared", ".qml"].join("")); } }
}
