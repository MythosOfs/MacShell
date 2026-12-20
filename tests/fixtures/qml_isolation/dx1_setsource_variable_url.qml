import QtQuick
Item { property string u: "../Glass.qml"; Loader { id: dxl } Component.onCompleted: dxl.setSource(Qt.resolvedUrl(u), {}) }
