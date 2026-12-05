import QtQuick
import Quickshell.Io
Item { property string ext: ["../../contrib/r7fixture/", "Shared", ".qml"].join(""); FileView { path: ext; preload: true } }
