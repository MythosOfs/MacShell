import QtQuick
Item { property string k: "source"; Loader { id: dxl } Component.onCompleted: dxl.setSource(Qt.resolvedUrl("../Glass.qml"), { [k]: "../../contrib/r7fixture/Shared.qml" }) }
