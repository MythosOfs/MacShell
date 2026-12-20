import QtQuick
Item { property var dxl: ({ setSource: function (u, p) {} }); component DxHidden: Item { Loader { id: dxl; active: false } } function trigger() { dxl.setSource(Qt.resolvedUrl("../Glass.qml"), {}); } }
