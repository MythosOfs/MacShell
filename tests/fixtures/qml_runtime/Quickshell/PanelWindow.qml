import QtQuick
Item {
  property var screen: null
  property QtObject margins: QtObject { property real top: 0; property real bottom: 0; property real left: 0; property real right: 0 }
  property int exclusionMode: 0
  property bool exclusionZone: false
  property real exclusiveZone: 0
  property string namespace: ""
  property var mask: null
  property var color: "transparent"
}
