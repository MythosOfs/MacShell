import QtQuick
Item { component DxLoader: Loader {} Loader { id: dxl; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml")) } DxLoader { id: dxw; Component.onCompleted: dxw.setSource(Qt.resolvedUrl("../Glass.qml"), { width: 4, hub: dxl, h: Qt.binding(function () { return dxl.height; }) }) } }
