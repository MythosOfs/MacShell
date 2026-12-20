import QtQuick
Item { property var other: null; Loader { id: dxl } function f() { var dxl = other; dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}); } }
