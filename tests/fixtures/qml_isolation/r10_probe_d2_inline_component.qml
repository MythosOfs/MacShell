import QtQuick
import QtQuick.Controls
Item {
  component IStack: StackView {}
  IStack { id: r10ist }
  Timer { interval: 200; running: true; onTriggered: { var s = r10ist; s.push(["../../contrib/r10fixture/", "Shared", ".qml"].join("")); } }
}
