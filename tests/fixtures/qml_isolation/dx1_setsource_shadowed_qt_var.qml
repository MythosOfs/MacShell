// qmllint disable missing-property
import QtQuick
Loader { id: dxl; property string dyn; function go() { var Qt = { resolvedUrl: function (s) { return dxl.dyn; } }; dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}); } }
