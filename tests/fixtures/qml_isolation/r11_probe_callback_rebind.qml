import QtQuick
import QtQuick.Controls
Item {
  property string r11u: ""
  StackView { id: r11st; Item { id: r11kid } }
  readonly property var r11b: {
    var out = [];
    [1].forEach(function () { out = r11kid.parent; });
    out.push(r11u);
    return out;
  }
}
