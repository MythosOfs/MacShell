import QtQuick
Loader { id: dxl; property string dyn; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { cfg: dxl.active ? { source: dxl.dyn } : null }) }
