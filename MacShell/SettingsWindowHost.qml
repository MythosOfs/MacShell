// Thin URL-loaded host for SettingsWindow.qml (R2-PERF-007): MacDock assigns `prefsLoader.source`
// on first open so QML does not compile the 6 500-line SettingsWindow.qml during shell startup.
// Scope (Reloadable QObject) owns the SettingsWindow directly (not under a QQuickItem Loader),
// so Window.visible = true maps cleanly on Wayland and hot reload tears it down cleanly.
import QtQuick
import Quickshell

Scope {
    id: host
    property var dock: null
    property var window: null
    function ensure(d) {
        dock = d;
        if (!window && d) window = winComp.createObject(host, { dock: d });
        return window;
    }
    Component.onDestruction: {
        if (window) {
            window.destroy();
            window = null;
        }
    }
    Component {
        id: winComp
        SettingsWindow {}
    }
}
