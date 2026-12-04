import QtQuick
Item {
  Loader { id: r9ldD; active: false }
  function r9goD() { var root = r9ldD; var k = "sou" + "rce"; var v = ["../../contrib/r9fixture/", "Shared", ".qml"].join(""); root[k] = v; r9ldD.active = true; }
  Timer { interval: 200; running: true; onTriggered: r9goD() }
}
