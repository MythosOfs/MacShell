import QtQuick
import QtQuick.Controls
Item {
  property string r11u: ""
  StackView { id: r11st; Item { id: r11kid } }
  function f() {
    var out = [];
    [1].forEach(function () { var out = r11kid.parent.valueOf(); out.push(r11u); });
    return out;
  }
}
