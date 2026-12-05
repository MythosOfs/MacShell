import QtQuick
import QtQuick.Controls
Item {
  StackView { id: r10sv }
  property var r10p: r10sv
  Timer { interval: 200; running: true; onTriggered: r10p.replace(/x/, ["../../contrib/r10fixture/", "Shared", ".qml"].join("")) }
}
