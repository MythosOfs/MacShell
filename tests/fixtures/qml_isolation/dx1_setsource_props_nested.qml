import QtQuick
Loader { id: dxl; property string dyn; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { cfg: { source: dxl.dyn } }) }
