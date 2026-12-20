import QtQuick
import Quickshell

// Restarts a long-running watcher Process that ended on its own (watched folder deleted, helper killed, D-Bus restart):
// a Process with a bound `running:` never starts again by itself, because none of the binding's inputs change.
// Usage: running: retry.active && retry.wanted, onExited: retry.exited(). Waits `baseDelayMs` (5 s), doubling after
// every quick exit (gone within `quickExitMs` of the last restart) up to `maxDelayMs`, so a helper that cannot run at
// all does not respawn in a tight loop. MACSHELL_WATCHER_RETRY_MS shrinks the ladder for the headless tests; it can
// only lower it (50..5000 ms), so production always keeps 5000 -> 10000 -> ... -> 300000 ms.
Timer {
    id: retry
    property bool active: false      // the watcher's own running condition; an exit while it is false was a normal stop
    property bool wanted: true
    readonly property int baseDelayMs: {
        const ms = parseInt(Quickshell.env("MACSHELL_WATCHER_RETRY_MS"), 10);
        return ms >= 50 ? Math.min(ms, 5000) : 5000;
    }
    readonly property int quickExitMs: retry.baseDelayMs * 6
    readonly property int maxDelayMs: retry.baseDelayMs * 60
    property int backoff: retry.baseDelayMs
    property real restartedAt: 0
    function exited() {
        if (!active || !wanted) return;
        backoff = Date.now() - restartedAt < quickExitMs ? Math.min(backoff * 2, retry.maxDelayMs) : retry.baseDelayMs;
        wanted = false;
        interval = backoff;
        restart();
    }
    onTriggered: { restartedAt = Date.now(); wanted = true; }
    // switched off while waiting: drop the pending restart, so switching it back on starts the watcher at once
    onActiveChanged: if (!active && !wanted) { stop(); wanted = true; }
}
