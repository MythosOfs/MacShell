import QtQuick
Item { component DxA: Item { Item { id: dxl; function setSource(u, p) {} } function go() { dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}); } } DxA { id: aInst } Loader { id: dxl; active: false } }
