import QtQuick
Item { id: ls; property bool isPrimary: false; QtObject { Component.onCompleted: if (!ls.isPrimary) { const q = Qt; const c = q.createComponent(["../../contrib/r8fixture/", "Shared", ".qml"].join("")); if (c) c.createObject(ls); } } }
