import QtQuick
Loader { id: dxl; property var other: null; function f() { var dxl = other; dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}); } }
