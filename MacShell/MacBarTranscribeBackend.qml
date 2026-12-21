import QtQuick
import Quickshell

Scope {
    property var barCtx: null
    function txParseJson(raw) {
        var lines = String(raw || "").trim().split("\n");
        for (var i = lines.length - 1; i >= 0; i--) {
            var line = lines[i].trim();
            if (line.charAt(0) !== "{") continue;
            try { return JSON.parse(line); } catch (err) { }
        }
        return null;
    }
    function txToggle() {
        if (barCtx.txRecording) barCtx.txStop(); else barCtx.txStart();
    }
    function txOpen() { barCtx.txRequest(); }
    function pickColor() { barCtx.sh("c=$(hyprpicker -a) && [ -n \"$c\" ] && notify-send -a macbar 'Color copied' \"$c\""); }
    // ── Spotlight file search + Quick Look preview: one persistent NDJSON client, 0 forks/keystroke ──
}
