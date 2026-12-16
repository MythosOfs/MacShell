pragma Singleton
import QtQuick
QtObject { property QtObject monitors: QtObject { property var values: [] }
property QtObject workspaces: QtObject { property var values: [] }
property QtObject toplevels: QtObject { property var values: [] } property var focusedMonitor: null; property var activeWorkspace: null; property var focusedToplevel: null; property bool isHyprland: false; signal rawEvent(var e); function dispatch(req) { return ""; } function refreshMonitors() {} }
