import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    id: root

    property bool enabled: false
    property bool paused: false
    property string folder: ""
    property real renameSinceMs: 0
    property string request: ""
    property var hits: []
    property bool pending: false
    property bool failed: false
    property bool indexFailed: false
    readonly property bool indexing: indexer.running
    readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("assets/screenshot-search.py")).replace(/^file:\/\//, ""))
    // tiny gate in front of the indexer: exits before the 1100-line script is even compiled when nothing changed
    readonly property string checkScript: decodeURIComponent(String(Qt.resolvedUrl("assets/screenshot-index-check.py")).replace(/^file:\/\//, ""))

    function refresh() {
        if (enabled && request !== "") debounce.restart();
    }

    onRequestChanged: {
        hits = [];
        pending = enabled && request !== "";
        failed = false;
        refresh();
    }
    onEnabledChanged: {
        if (enabled) { watchRestartPending = false; watchWanted = true; runIndex(); refresh(); }
        else {
            watchRestartPending = false;
            watchWanted = false;
            watchRetry.stop();
            debounce.stop();
            indexer.running = false;
            hits = [];
            pending = false;
            failed = false;
            indexFailed = false;
        }
    }
    onFolderChanged: {
        if (!enabled) return;
        indexDebounce.restart();
        // BUG-221: changing folder updates Process.command, which does not restart a running inotifywait.
        if (screenshotWatcher.running) {
            watchRestartPending = true;
            watchRetry.stop();
            watchWanted = false;
        }
    }
    onRenameSinceMsChanged: if (renameSinceMs === 0) indexer.running = false

    function runIndex() { if (!indexer.running) indexer.running = true; }

    // The index pass used to be a 20 s timer that spawned a gate process every tick. Instead a
    // long-lived inotifywait watches the screenshot folders and only a change triggers the pass;
    // a 5 min safety net covers missed events (standby, tool updates), and the old 20 s timer is
    // only the fallback while no file watcher is available.
    property bool watchWanted: false
    property bool watchFallback: false
    property bool watchRestartPending: false
    readonly property bool watchActive: root.enabled && !root.paused && root.watchWanted && !root.watchFallback
    readonly property string watchScript: [
        'cfg="${XDG_CONFIG_HOME:-$HOME/.config}/user-dirs.dirs"',
        '[ -r "$cfg" ] && . "$cfg" 2>/dev/null',
        'd="${XDG_DESKTOP_DIR:-$HOME/Desktop}"',
        'f="$1"; [ -n "$f" ] || f="$HOME/Pictures/Screenshots"',
        'case "$f" in "~") f="$HOME";; "~/"*) f="$HOME/${f#\\~/}";; esac',
        'command -v inotifywait >/dev/null 2>&1 || exit 127',
        'mkdir -p -- "$d" "$f" 2>/dev/null',
        'if command -v setpriv >/dev/null 2>&1; then exec setpriv --pdeathsig TERM -- inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e attrib -e close_write -- "$d" "$f"; fi',
        'exec inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e attrib -e close_write -- "$d" "$f"'
    ].join('\n')
    Process {
        id: screenshotWatcher
        running: root.watchActive
        command: ["sh", "-c", root.watchScript, "sh", root.folder]
        stdout: SplitParser { onRead: indexDebounce.restart() }
        onExited: (code, status) => {
            if (root.watchRestartPending) {
                root.watchRestartPending = false;
                if (root.enabled && !root.watchFallback) root.watchWanted = true;
                return;
            }
            if (!root.enabled || root.paused) return;
            if (code === 127) { root.watchFallback = true; return; }   // no inotifywait: keep the timer
            root.watchWanted = false;
            watchRetry.restart();
        }
    }
    Timer { id: watchRetry; interval: 5000; onTriggered: root.watchWanted = true }
    Timer { id: indexDebounce; interval: 800; onTriggered: root.runIndex() }
    Timer {
        interval: 20000
        running: root.enabled && !root.paused && !root.watchActive
        repeat: true
        triggeredOnStart: true
        onTriggered: root.runIndex()
    }
    Timer {
        interval: 300000
        running: root.enabled && !root.paused && root.watchActive
        repeat: true
        onTriggered: root.runIndex()
    }
    Process {
        id: indexer
        command: ["python3", "-S", "-B", root.checkScript, "index", "--folder=" + root.folder,
                  "--rename-since-ms=" + root.renameSinceMs.toFixed(0)]
        onExited: (code, status) => {
            if (!root.enabled) return;
            root.indexFailed = code !== 0;
            root.refresh();
        }
    }

    Timer {
        id: debounce
        interval: 180
        onTriggered: {
            if (!root.enabled || root.request === "" || lookup.running) return;
            lookup.forRequest = root.request;
            root.pending = true;
            lookup.running = true;
        }
    }
    Process {
        id: lookup
        property string forRequest: ""
        command: ["python3", "-S", "-B", root.script, "search", "--", forRequest.slice(4).trim()]
        stdout: StdioCollector { id: result }
        onExited: (code, status) => {
            if (!root.enabled) return;
            if (forRequest !== root.request) {
                root.refresh();
                return;
            }
            root.pending = false;
            try {
                if (code !== 0) throw new Error("search failed");
                root.hits = JSON.parse(result.text);
                root.failed = false;
            } catch (error) {
                root.hits = [];
                root.failed = true;
            }
        }
    }
}
