import QtQuick
Item {
  Loader { id: r10ldC; objectName: "r10C" }
  function r10goC() { var m = {}; for (m of [r10ldC]) { m["sou" + "rce"] = ["../../contrib/r10fixture/", "Shared", ".qml"].join(""); } }
  Timer { interval: 200; running: true; onTriggered: r10goC() }
}
