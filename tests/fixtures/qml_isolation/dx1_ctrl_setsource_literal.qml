import QtQuick
Item { component DxLoader: Loader {} Loader { id: dxl } DxLoader { id: dxw } Component.onCompleted: { dxl.setSource(Qt.resolvedUrl("../Glass.qml")); dxw.setSource(Qt.resolvedUrl("../Glass.qml"), { width: 4, hub: dxl, h: Qt.binding(function () { return dxl.height; }) }); } }
