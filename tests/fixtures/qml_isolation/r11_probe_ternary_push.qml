import QtQuick
import QtQuick.Controls
Item {
  property string r11u: ""
  Component { id: r11pg; Item {} }
  StackView { id: r11st }
  function go(c) { r11st.push(c ? r11pg : r11u); }
}
