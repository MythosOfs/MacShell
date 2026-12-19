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
        hits = [];
        failed = false;
        failedFor = "";
        if (request === "") {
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
        if (enabled) {
            watchRestartPending = false;
            watchWanted = true;
            daemonEventing = false;
            daemonProbePending = true;
            if (!daemonProbe.running) daemonProbe.running = true;
            runIndex();
            refresh();
        }
        else {
            watchRestartPending = false;
            watchWanted = false;
            daemonProbePending = false;
            daemonEventing = false;
            if (daemonProbe.running) daemonProbe.running = false;
            watchRetry.stop();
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
    // AI6-Wave 8: the screenshot daemon already owns a native inotify watch (delta index pass), so the
    // external inotifywait watcher is only a fallback when no daemon eventing is available.
    property bool daemonEventing: false
    property bool daemonProbePending: false
    readonly property bool watchActive: root.enabled && !root.paused && root.watchWanted && !root.watchFallback && !root.daemonEventing && !root.daemonProbePending
    readonly property string daemonProbeScript: [
        'p="${MACSHELL_SCREENSHOT_DAEMON_SOCKET:-${MACSHELL_SCREENSHOT_SEARCH_SOCKET:-${MACSHELL_SCREENSHOT_SOCKET:-${MACSHELL_SEARCH_DAEMON_SOCKET:-}}}}"',
        'if [ -z "$p" ]; then',
        '  cache="${XDG_CACHE_HOME:-$HOME/.cache}"',
        '  p="$cache/macbar/run/screenshot-search.sock"',
        '  if [ "$(printf %s "$p" | wc -c)" -gt 100 ]; then',
        '    p="/tmp/macshell-$(id -u)/$(printf %s "$p" | sha1sum | cut -c1-10)-shot.sock"',
        '  fi',
        'fi',
        'if [ -S "$p" ]; then echo 1; else echo 0; fi'
    ].join('\n')
    function handleDaemonProbe(line) {
        root.daemonProbePending = false;
        root.daemonEventing = String(line || "").trim() === "1";
        if (root.daemonEventing) root.watchWanted = false;
    }
    Process {
        id: daemonProbe
        running: false
        command: ["sh", "-c", root.daemonProbeScript]
        stdout: SplitParser { onRead: line => root.handleDaemonProbe(line) }
        onExited: {
            if (root.daemonProbePending) {
                // probe failed: keep the inotifywait fallback path
                root.daemonProbePending = false;
                root.daemonEventing = false;
            }
        }
    }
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
        running: root.enabled && !root.paused && !root.watchActive && !root.daemonEventing && !root.daemonProbePending
        repeat: true
        triggeredOnStart: true
        onTriggered: root.runIndex()
    }
    Timer {
        interval: 300000
        running: root.enabled && !root.paused && (root.watchActive || root.daemonEventing)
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
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            root.clientReady = true;
            var pr = root.pendingRequest || root.request;
            root.pendingRequest = "";
            if (pr !== "") root.sendQuery(pr);
            return;
        }
        if (msg.id !== undefined && Number(msg.id) !== root.activeReqId) return;
        // AI2-BUG-018: latest-query-wins immediately over persistent stdin (no 180 ms double-debounce).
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
        onTriggered: if (root.request === "" && lookup.running) {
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
        command: ["python3", "-S", "-B", root.script, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.handleClientLine(line) }
        onExited: (code, status) => {
            root.clientReady = false;
            root.pendingRequest = "";
            if (!root.enabled) return;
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
