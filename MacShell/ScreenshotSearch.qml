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
    property string failedFor: ""
    property bool indexFailed: false
    property bool clientReady: false
    property int reqSeq: 0
    property int activeReqId: 0
    property string pendingRequest: ""
    readonly property bool indexing: indexer.running
    readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("assets/screenshot-search.py")).replace(/^file:\/\//, ""))
    // tiny gate in front of the indexer: exits before the 1100-line script is even compiled when nothing changed
    readonly property string checkScript: decodeURIComponent(String(Qt.resolvedUrl("assets/screenshot-index-check.py")).replace(/^file:\/\//, ""))

    function refresh() {
        if (enabled && request !== "") debounce.restart();
    }

    onRequestChanged: {
        failed = false;
        failedFor = "";
        if (request === "") {
            hits = [];
            pending = false;
            debounce.stop();
            if (lookup.running) clientIdleTimer.restart();
            return;
        }
        clientIdleTimer.stop();
        pending = enabled;
        refresh();
    }
    onEnabledChanged: {
        if (enabled) { watchRestartPending = false; watchWanted = true; pushRetryCount = 0; runIndex(); refresh(); armPushWatch(); }
        else {
            watchRestartPending = false;
            watchWanted = false;
            pushActive = false;
            pendingWatch = false;
            watchRetry.stop();
            pushRetry.stop();
            pushRetryCount = 0;
            debounce.stop();
            clientIdleTimer.stop();
            indexer.running = false;
            lookup.running = false;
            clientReady = false;
            pendingRequest = "";
            hits = [];
            pending = false;
            failed = false;
            failedFor = "";
            indexFailed = false;
        }
    }
    onFolderChanged: {
        if (!enabled) return;
        indexDebounce.restart();
        if (root.pushActive) root.sendWatch();
        // Changing folder updates Process.command, which does not restart a running inotifywait.
        if (screenshotWatcher.running) {
            watchRestartPending = true;
            watchRetry.stop();
            watchWanted = false;
        }
    }
    onRenameSinceMsChanged: {
        if (renameSinceMs === 0) indexer.running = false;
        if (root.pushActive) root.sendWatch();
    }

    function runIndex() { if (!indexer.running) indexer.running = true; }
    function runSafetyIndex() {
        if (root.pushActive && lookup.running && root.clientReady) {
            try {
                lookup.write('{"id":0,"op":"index","async":true}\n');
                return;
            } catch (e) {}
        }
        root.runIndex();
    }

    // The index pass used to be a 20 s timer that spawned a gate process every tick. Instead a
    // long-lived inotifywait watches the screenshot folders and only a change triggers the pass;
    // a 5 min safety net covers missed events (standby, tool updates), and the old 20 s timer is
    // only the fallback while no file watcher is available.
    property bool watchWanted: false
    property bool watchFallback: false
    property bool watchRestartPending: false
    // The daemon pushes "indexed" events over the persistent client socket, so no inotifywait
    // process and no 20 s polling timer are needed while pushActive is true.
    property bool pushActive: false
    property bool pendingWatch: false
    property int pushRetryCount: 0
    readonly property bool watchActive: root.enabled && !root.paused && root.watchWanted && !root.watchFallback
    readonly property string watchScript: [
        'cfg="${XDG_CONFIG_HOME:-$HOME/.config}/user-dirs.dirs"',
        '[ -r "$cfg" ] && . "$cfg" 2>/dev/null',
        'd="${XDG_DESKTOP_DIR:-$HOME/Desktop}"',
        'p="${XDG_PICTURES_DIR:-$HOME/Pictures}"',
        '{ [ -z "$p" ] || [ "$p" = "$HOME" ]; } && p="$HOME/Pictures"',
        'f="$1"; [ -n "$f" ] || f="$p/Screenshots"',
        'case "$f" in "~") f="$HOME";; "~/"*) f="$HOME/${f#\\~/}";; esac',
        'command -v inotifywait >/dev/null 2>&1 || exit 127',
        '[ -d "$d" ] || mkdir -p -- "$d" 2>/dev/null; [ -d "$f" ] || mkdir -p -- "$f" 2>/dev/null',
        'if command -v setpriv >/dev/null 2>&1; then exec setpriv --pdeathsig TERM -- inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e attrib -e close_write -- "$d" "$f"; fi',
        'exec inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e attrib -e close_write -- "$d" "$f"'
    ].join('\n')
    Process {
        id: screenshotWatcher
        running: root.watchActive && !root.pushActive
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
    Timer {
        id: pushRetry
        interval: 5000
        onTriggered: {
            if (root.enabled && !root.paused && !root.pushActive) root.armPushWatch();
        }
    }
    Timer { id: indexDebounce; interval: 800; onTriggered: root.runIndex() }
    Timer {
        interval: 20000
        running: root.enabled && !root.paused && !root.watchActive && !root.pushActive
        repeat: true
        triggeredOnStart: true
        onTriggered: root.runIndex()
    }
    Timer {
        interval: 300000
        running: root.enabled && !root.paused && (root.watchActive || root.pushActive)
        repeat: true
        onTriggered: root.runSafetyIndex()
    }
    Process {
        id: indexer
        command: ["python3", "-S", "-I", "-B", root.checkScript, "index", "--folder=" + root.folder,
                  "--rename-since-ms=" + root.renameSinceMs.toFixed(0)]
        onExited: (code, status) => {
            if (!root.enabled) return;
            root.indexFailed = code !== 0;
            root.refresh();
        }
    }

    function sendWatch() {
        if (!root.enabled || root.paused || !lookup.running || !root.clientReady) { root.pendingWatch = true; return; }
        root.pendingWatch = false;
        try {
            lookup.write(JSON.stringify({ id: 0, op: "watch", folder: root.folder,
                                          rename_since_ms: Number(root.renameSinceMs) || 0 }) + "\n");
        } catch (e) {
            root.pushActive = false;
            root.pendingWatch = true;
        }
    }
    // Push watch: the daemon watches the folder itself and pushes indexed events over the client socket.
    function armPushWatch() {
        if (!root.enabled || root.paused) return;
        root.pendingWatch = true;
        if (!lookup.running) { lookup.running = true; return; }
        root.sendWatch();
    }
    function sendUnwatch() {
        root.pendingWatch = false;
        if (!lookup.running || !root.clientReady) return;
        try { lookup.write('{"id":0,"op":"unwatch"}\n'); } catch (e) {}
    }
    onPausedChanged: {
        if (root.paused) {
            root.pushActive = false;
            root.sendUnwatch();
        } else if (root.enabled) {
            root.watchWanted = true;
            root.armPushWatch();
        }
    }

    function sendQuery(req) {
        if (!root.enabled || !req) return;
        var q = String(req).slice(4).trim();
        lookup.forRequest = req;
        root.activeReqId = ++root.reqSeq;
        root.pending = true;
        clientIdleTimer.stop();
        try {
            lookup.write(JSON.stringify({ id: root.activeReqId, op: "search", query: q }) + "\n");
        } catch (e) {
            root.clientReady = false;
            root.pending = false;
            root.hits = [];
            root.failed = true;
            root.failedFor = req;
            if (lookup.running) lookup.running = false;
        }
    }
    function dispatchLookup() {
        if (!root.enabled || root.request === "") return;
        clientIdleTimer.stop();
        root.pending = true;
        if (!lookup.running) {
            root.clientReady = false;
            root.pendingRequest = root.request;
            lookup.forRequest = root.request;
            lookup.running = true;
            return;
        }
        if (!root.clientReady) {
            root.pendingRequest = root.request;
            lookup.forRequest = root.request;
            return;
        }
        root.sendQuery(root.request);
    }
    function handleClientLine(line) {
        var s = String(line || "").trim();
        if (!s || !root.enabled) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) {
            root.pending = false;
            root.hits = [];
            root.failed = true;
            root.failedFor = root.request;
            return;
        }
        if (!msg || typeof msg !== "object") {
            root.pending = false;
            root.hits = [];
            root.failed = true;
            root.failedFor = root.request;
            return;
        }
        if (msg.type === "ready") {
            root.clientReady = true;
            var pr = root.pendingRequest || root.request;
            root.pendingRequest = "";
            if (pr !== "") root.sendQuery(pr);
            if (root.pendingWatch) root.sendWatch();
            return;
        }
        if (msg.type === "watch") {
            root.pendingWatch = false;
            root.pushActive = msg.ok === true;
            if (root.pushActive) { root.watchWanted = false; root.pushRetryCount = 0; pushRetry.stop(); watchRetry.stop(); }
            return;
        }
        if (msg.type === "watch_fallback") {
            // No daemon inotify: fall back to the inotifywait watcher plus the 20 s polling timer.
            root.pendingWatch = false;
            root.pushActive = false;
            root.watchWanted = root.enabled && !root.paused;
            return;
        }
        if (msg.type === "indexed") {
            root.indexFailed = msg.ok !== true;
            if (root.enabled && !root.paused && root.request !== "") debounce.restart();
            return;
        }
        if (msg.id === 0) {
            if (msg.ok === false && root.pushActive) root.runIndex();
            return;
        }
        if (msg.id !== undefined && Number(msg.id) !== root.activeReqId) return;
        // Latest-query-wins immediately over persistent stdin (no 180 ms double-debounce).
        if (lookup.forRequest !== root.request) {
            if (root.request !== "") root.sendQuery(root.request);
            return;
        }
        root.pending = false;
        if (msg.ok === true && Array.isArray(msg.result)) {
            root.hits = msg.result;
            root.failed = false;
            root.failedFor = "";
        } else {
            root.hits = [];
            root.failed = true;
            root.failedFor = root.request;
        }
    }
    Timer {
        id: clientIdleTimer
        interval: 15000
        repeat: false
        onTriggered: if (!root.pushActive && root.request === "" && lookup.running) {
            root.clientReady = false;
            root.pendingRequest = "";
            lookup.running = false;
        }
    }
    Timer {
        id: debounce
        interval: 25
        onTriggered: root.dispatchLookup()
    }
    Process {
        id: lookup
        property string forRequest: ""
        command: ["python3", "-S", "-I", "-B", root.script, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.handleClientLine(line) }
        onExited: (code, status) => {
            root.clientReady = false;
            root.pendingRequest = "";
            root.pushActive = false;
            if (!root.enabled) return;
            if (!root.paused) {
                root.watchWanted = true;
                if (root.pushRetryCount < 3) {
                    root.pushRetryCount += 1;
                    pushRetry.restart();
                }
            }
            if (root.request !== "" && forRequest !== root.request) {
                root.refresh();
                return;
            }
            if (root.pending && root.request !== "") {
                root.pending = false;
                root.hits = [];
                root.failed = true;
                root.failedFor = root.request;
            }
        }
    }
}
