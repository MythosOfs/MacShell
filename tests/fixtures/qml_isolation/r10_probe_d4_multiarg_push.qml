import QtQuick
import QtQuick.Controls
Item {
  property string r10d: ["../../contrib/r10fixture/", "Shared", ".qml"].join("")
  StackView { id: r10sv }
  Timer { interval: 200; running: true; onTriggered: r10sv.push("../Glass.qml", r10d) }
}
