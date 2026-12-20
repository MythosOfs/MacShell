import QtQuick
Item { Loader { id: dxl } Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { get source() { return "../../contrib/r7fixture/Shared.qml"; } }) }
