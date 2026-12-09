import QtQuick

// Restarts a long-running watcher Process that ended on its own (watched folder deleted, helper killed, D-Bus restart):
// a Process with a bound `running:` never starts again by itself, because none of the binding's inputs change.
// Usage: running: retry.active && retry.wanted, onExited: retry.exited(). Waits 5 s, doubling after every quick exit
// (gone within 30 s of the last restart) up to 5 min, so a helper that cannot run at all does not respawn in a tight loop.
Timer {
    property bool active: false      // the watcher's own running condition; an exit while it is false was a normal stop
    property bool wanted: true
    property int backoff: 5000
    property real restartedAt: 0
    function exited() {
        if (!active || !wanted) return;
        backoff = Date.now() - restartedAt < 30000 ? Math.min(backoff * 2, 300000) : 5000;
        wanted = false;
        interval = backoff;
        restart();
    }
    onTriggered: { restartedAt = Date.now(); wanted = true; }
    // switched off while waiting: drop the pending restart, so switching it back on starts the watcher at once
    onActiveChanged: if (!active && !wanted) { stop(); wanted = true; }
}
