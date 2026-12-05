import QtQuick
Item {
  Loader { id: r9ldA; active: false }
  function r9goA() { var cur = r9ldA; var coverUrl = ["../../contrib/r9fixture/", "Shared", ".qml"].join(""); cur.source = coverUrl; r9ldA.active = true; }
  Timer { interval: 200; running: true; onTriggered: r9goA() }
}
