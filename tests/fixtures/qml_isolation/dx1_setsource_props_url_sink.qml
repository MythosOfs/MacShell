import QtQuick
Loader { id: dxl; property string u: "../../contrib/r7fixture/Shared.qml"; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { source: u }) }
