import QtQuick
import QtQuick.Controls
Item {
  StackView { id: r9sv; anchors.fill: parent }
  Timer { interval: 200; running: true; onTriggered: r9sv.push(["../../contrib/r9fixture/", "Shared", ".qml"].join("")) }
}
