import QtQuick
Loader { id: dxl; property string u: "../Glass.qml"; Component.onCompleted: dxl.setSource(Qt.resolvedUrl(u), {}) }
