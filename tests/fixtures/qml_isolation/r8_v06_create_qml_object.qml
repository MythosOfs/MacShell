import QtQuick
Item { id: root; Timer { interval: 150; running: true; onTriggered: Qt.createQmlObject('import "../../contrib/r8fixture"\nShared {}', root) } }
