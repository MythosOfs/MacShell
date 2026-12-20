import QtQuick
Loader { id: dxl; property string k: "source"; Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { [k]: "../../contrib/r7fixture/Shared.qml" }) }
