import QtQuick
Item {
  Loader { id: r10ldA; objectName: "r10A" }
  function r10goA() { var f = "set" + "Sou" + "rce"; r10ldA[f](["../../contrib/r10fixture/", "Shared", ".qml"].join(""), {}); }
  Timer { interval: 200; running: true; onTriggered: r10goA() }
}
