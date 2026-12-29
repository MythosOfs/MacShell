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
        if (!window && incubator) { incubator.forceCompletion(); take(); }
        if (!window && d) window = winComp.createObject(host, { dock: d });
        return window;
    }
    // builds the hidden window in slices between frames; ensure() finishes it at once when it is needed earlier
    property var incubator: null
    function prewarm(d) {
        if (window || incubator || !d) return;
        dock = d;
        incubator = winComp.incubateObject(host, { dock: d }, Qt.Asynchronous);
        if (!incubator) return;
        if (incubator.status === Component.Loading) incubator.onStatusChanged = function () { host.take(); };
        else take();
    }
    function take() {
        if (!incubator || incubator.status === Component.Loading) return;
        if (incubator.status === Component.Ready && !window) window = incubator.object;
        incubator = null;
    }
    Component.onDestruction: {
        if (incubator) { incubator.forceCompletion(); take(); }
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
