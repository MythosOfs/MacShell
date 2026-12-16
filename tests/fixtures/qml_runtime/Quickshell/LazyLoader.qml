import QtQuick
QtObject { property Component component: null; property bool active: false; property bool asynchronous: true; property var item: null; onActiveChanged: if (active && !item && component) item = component.createObject(parent) }
