import QtQuick
import Quickshell
import Quickshell.Io

Scope {
    property var barCtx: null
    function shotFinish(geom, tmpPath, meta) {
        barCtx.playSound("shutter", 0.8);
        var tmp = tmpPath || (barCtx.shotTmp + "/macshot-out-" + Date.now() + ".png");
        var save = barCtx.screenshotSave || !barCtx.screenshotClipboard;          // never end up with nowhere to put it
        var wm = meta && meta.mode ? String(meta.mode) : (geom === "" ? "screen" : (geom === "@" ? "" : "geom"));
        var wa = meta && meta.arg1 !== undefined ? String(meta.arg1) : (wm === "geom" ? String(geom) : "");
        var wb = meta && meta.arg2 !== undefined ? String(meta.arg2) : "";
        var wc = meta && meta.arg3 !== undefined ? String(meta.arg3) : "";
        barCtx.shotQueue = barCtx.shotQueue.concat([["sh", "-c", barCtx.shotFinishScript, "sh", barCtx.screenshotDir, save ? "1" : "0", barCtx.screenshotClipboard ? "1" : "0",
                        barCtx.screenshotNotify ? "1" : "0", tmp, geom, barCtx.screenshotDesktop ? "1" : "0",
                        barCtx.screenshotSearch.script, wm, wa, wb, wc]]);
        barCtx.shotRunNext();
    }
    function shotStart() {
        if (barCtx.shotOpen) { shotClose(); return; }
        if (barCtx.shotBusy) return;
        var scr = Quickshell.screens, names = [];
        for (var i = 0; i < scr.length; i++) names.push(scr[i].name);
        if (names.length === 0) return;
        barCtx.shotBusy = true;
        barCtx.shotId++;
        shotSnap.command = ["sh", "-c",
            "d=\"$1\"; i=\"$2\"; shift 2; mkdir -p -m 700 -- \"$d\" || exit 1; for n in \"$@\"; do grim -t ppm -o \"$n\" \"$d/macshot-$i-$n.ppm\" & done; wait; "
            + "for n in \"$@\"; do [ -s \"$d/macshot-$i-$n.ppm\" ] || exit 1; done", "sh", barCtx.shotTmp, String(barCtx.shotId)].concat(names);
        shotSnap.running = true;
    }
    function shotClose() {
        barCtx.shotOpen = false;
        Quickshell.execDetached(["sh", "-c", "rm -f \"$1\"/macshot-*.ppm", "sh", barCtx.shotTmp]);
    }
    Process {
        id: shotSnap
        onExited: (code, status) => {
            barCtx.shotBusy = false;
            if (code === 0) barCtx.shotOpen = true;
            else barCtx.shotClose();
        }
    }
}
