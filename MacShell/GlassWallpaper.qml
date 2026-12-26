import QtQuick
import Quickshell
import Quickshell.Io

// The wallpaper picture every glass surface reads (one instance on the shared hub, asked through GlassWall.js). The glass only
// needs half the monitor's pixels, so it gets a small copy from ~/.cache/macshell/glass-wall instead of the full photo.
// A picture without a copy is read itself, and its copy is made in the background for the next start: what is on
// screen never changes its source in between.
Scope {
    id: gw

    property var known: ({})                // picture path -> { file: its copy or "", w: the copy's width }
    property var asked: []                  // paths waiting for a lookup
    // Changed in place, so that no binding depends on it. A picture that comes back after another one is looked up again: its
    // copy may be gone, or the file edited.
    readonly property var last: ({ picture: "" })
    property int copyW: 1                   // half the widest screen so far
    property var toMake: []
    readonly property string script: decodeURIComponent(String(Qt.resolvedUrl("assets/glass-wall.sh")).replace(/^file:\/\//, ""))

    // The file for an Image that decodes `path` to `width` pixels; "" for the few milliseconds the lookup takes.
    function file(path, width) {
        if (!/^\/.*\.(jpe?g|png|webp|avif|jxl)$/i.test(path)) return path;
        if (path !== last.picture) {
            last.picture = path;
            if (asked.indexOf(path) < 0) asked.push(path);
            Qt.callLater(lookup);
        }
        var e = known[path];
        if (!e) return "";
        return e.file !== "" && width <= e.w ? e.file : path;
    }
    // the copy's path once it is known, else the picture itself
    function fileFor(path) { return known[path] && known[path].file !== "" ? known[path].file : path; }

    function lookup() {
        if (lookupProc.running) return;
        // emptied in place: the bindings that asked must not run again before the answer is there
        var paths = asked.splice(0);
        if (paths.length === 0) return;
        var w = copyW;
        for (var i = 0; i < Quickshell.screens.length; i++)
            w = Math.max(w, Math.ceil(Quickshell.screens[i].width * 0.5 * Math.max(1, Quickshell.screens[i].devicePixelRatio)));
        copyW = w;
        lookupProc.paths = paths;
        lookupProc.w = w;
        lookupProc.command = ["timeout", "5", "sh", script, "lookup", String(w)].concat(paths);
        lookupProc.running = true;
    }
    Process {
        id: lookupProc
        property var paths: []
        property int w: 0
        stdout: StdioCollector { id: found }
        onExited: {
            var files = found.text.split("\n"), next = Object.assign({}, gw.known), changed = false;
            for (var i = 0; i < paths.length; i++) {
                var e = gw.known[paths[i]];
                if (e && (e.file === "" || e.file === files[i])) continue;      // the full picture stays, once it is on screen
                changed = true;
                next[paths[i]] = { file: files[i] || "", w: w };
                if (!files[i]) { gw.toMake.push({ path: paths[i], w: w }); makeT.restart(); }
            }
            if (changed) gw.known = next;
            Qt.callLater(gw.lookup);
        }
    }

    // well after the start, one at a time
    Timer {
        id: makeT
        interval: 15000
        onTriggered: {
            if (makeProc.running || gw.toMake.length === 0) return;
            var m = gw.toMake.shift();
            makeProc.command = ["nice", "-n", "19", "timeout", "60", "sh", gw.script, "make", String(m.w), m.path];
            makeProc.running = true;
        }
    }
    Process { id: makeProc; onExited: if (gw.toMake.length > 0) makeT.restart() }
}
