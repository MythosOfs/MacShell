import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    property var barCtx: null
    function openUpdateLink() { Quickshell.execDetached(["xdg-open", barCtx.updateUrl]); }

    readonly property string updateScript: decodeURIComponent(String(Qt.resolvedUrl("assets/check-update.sh")).replace(/^file:\/\//, ""))
    property bool updateAnnounce: false        // this check may open that window
    // Automatic checks are cached: opening Settings again within the TTL reuses the last answer instead of
    // running curl against GitHub every time. The manual button forces a fresh check.
    property real updateLastCheckMs: 0
    readonly property int updateCacheTtlMs: 8 * 60 * 60 * 1000
    function checkForUpdates(announce, force) {
        updateAnnounce = announce === true;
        if (updateProc.running) return;
        if (force !== true && updateLastCheckMs > 0 && (Date.now() - updateLastCheckMs) < updateCacheTtlMs) {
            if (updateAnnounce && barCtx.updateState === "available") barCtx.updateDialogOpen = true;
            return;
        }
        barCtx.updateChecking = true;
        updateProc.command = ["sh", updateScript];
        updateProc.running = true;
    }
    Process {
        id: updateProc
        stdout: StdioCollector {
            onStreamFinished: {
                barCtx.updateChecking = false;
                var o = null;
                try { o = JSON.parse(text.trim().split("\n").pop()); } catch (e) { o = null; }
                if (!o) { barCtx.updateState = "error"; return; }     // a transient/parse failure must not suppress checks for the whole TTL
                updateLastCheckMs = Date.now();
                if (o.url) barCtx.updateUrl = String(o.url);
                if (o.status === "available") {
                    barCtx.updateVersion = String(o.latest || "").replace(/^v(?=[0-9])/, "");
                    barCtx.updateState = "available";
                    if (updateAnnounce) barCtx.updateDialogOpen = true;
                } else {
                    barCtx.updateState = o.status === "uptodate" ? "uptodate" : "error";
                    barCtx.updateDialogOpen = false;
                }
            }
        }
        onExited: barCtx.updateChecking = false
    }
}
