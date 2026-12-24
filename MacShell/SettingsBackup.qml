import QtQuick
import Quickshell.Io

// Copies an unreadable settings.json to settings.json.corrupt-<time> before its owner (Menu Bar or Dock) may save over it.
// Without that copy the owner runs on defaults but writes nothing. Loaded only when a settings.json is unreadable.
Process {
    required property var owner              // has settingsBlocked and saveWaiting
    required property var saveTimer
    required property string path
    required property string who
    command: ["sh", "-c", "for b in \"$1\".corrupt-*; do cmp -s -- \"$b\" \"$1\" && exit 0; done; cp -p -- \"$1\" \"$1.corrupt-$(date +%Y%m%dT%H%M%S)\"", "sh", path]
    running: true
    onExited: code => {
        console.warn(who + ": settings.json is unreadable, " + (code === 0 ? "kept as settings.json.corrupt-*" : "backup failed, settings are not saved"));
        if (code !== 0) return;
        owner.settingsBlocked = false;
        if (owner.saveWaiting) saveTimer.restart();
    }
}
