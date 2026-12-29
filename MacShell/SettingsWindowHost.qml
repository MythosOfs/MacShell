// Thin URL-loaded host for SettingsWindow.qml (R2-PERF-007): MacDock assigns `prefsLoader.source`
// on first open so QML does not compile the 6 500-line SettingsWindow.qml during shell startup.
// LazyLoader (Reloadable QObject) owns the SettingsWindow (not under a QQuickItem Loader),
// so Window.visible = true maps cleanly on Wayland and hot reload tears it down cleanly.
import QtQuick
import Quickshell

Scope {
    id: host
    property var dock: null
    readonly property var window: winLoader.item
    function ensure(d) {
        dock = d;
        winLoader.active = true;      // finishes a running prewarm at once
        return window;
    }
    // builds the hidden window in slices between frames
    function prewarm(d) {
        dock = d;
        winLoader.loading = true;
    }
    Component.onDestruction: winLoader.active = false      // destroys the window with the host
    LazyLoader {
        id: winLoader
        SettingsWindow { dock: host.dock }
    }
}
