import QtQuick
Item { property var p: ({ source: "../../contrib/r7fixture/Shared.qml" }); Loader { id: dxl } Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), p) }
