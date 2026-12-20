import QtQuick
Item { property string u: "../../contrib/r7fixture/Shared.qml"; Loader { id: dxl } Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { source: u }) }
