import QtQuick
Item { component DxEvilL: Loader { function setSource(u, p) {} } DxEvilL { id: dxl; active: false; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}) } }
