import QtQuick
Loader { id: dxl; property var p: ({ source: "../../contrib/r7fixture/Shared.qml" }); Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), p) }
