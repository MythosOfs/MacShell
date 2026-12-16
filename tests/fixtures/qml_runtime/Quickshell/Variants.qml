import QtQuick
Item {
  property var model: []
  default property list<QtObject> items
  function rebuild() {
    var ms = model || [];
    if (ms.length > 0 && items.length > 0 && 'modelData' in items[0]) items[0].modelData = ms[0];
  }
  onModelChanged: rebuild()
  Component.onCompleted: rebuild()
}
