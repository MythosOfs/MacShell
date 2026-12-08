import QtQuick
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland

// Terminal Liquid Glass without any compositor blur (prototype).
//
// For every terminal window (kitty by default) a click-through layer surface the size of the window sits on top of it and draws
// only a narrow glass ring along the window edge (termglass.frag: SDF bezel -> Snell refraction -> dispersion -> Dock-style edge
// light). Inside the ring it is transparent, so the terminal stays untouched. What the ring refracts is the wallpaper plus live
// captures of the OTHER windows behind the terminal, built the same way as the Dock's glass backdrop (never the terminal itself).
//
// Limits (they are real): a layer surface is always above every window, so the ring is hidden
// whenever another window that is more recently focused (i.e. above) overlaps the terminal; geometry comes from Hyprland IPC, polled
// at `pollMs` only while a terminal window exists (checked on Hyprland's open/close events), so a window that is being dragged is followed with a small lag.
Scope {
    id: tg

    property bool enabled: true
    property Component wallpaperComponent: null    // draws the wallpaper (fills its parent); the glass refracts it behind all windows
    property bool dark: true
    property bool captureWindows: true             // false: the ring refracts the wallpaper only
    property string classPattern: "^kitty$"
    property int pollMs: 100
    property real ringW: 14
    property real radius: 18                      // the window's own corner radius (hyprland rounding)
    readonly property real m: 24                  // backdrop captured around the window (refraction reach)

    // address -> { x, y, w, h, mon, ws, fh, shown }; recomputed from Hyprland's window list
    property var geo: ({})
    property var addrs: []
    property string geoKey: ""
    property string othersKey: ""
    property bool hasTerm: false                   // a terminal window exists: only then the poll runs
    property var others: []                        // [{ addr, x, y, w, h, ws, fh, tl }] windows that can be behind a terminal

    function norm(a) { return String(a || "").replace(/^0x/i, "").toLowerCase(); }

    function recompute() {
        var ts = Hyprland.toplevels.values, re = new RegExp(tg.classPattern);
        var all = [], terms = [];
        for (var i = 0; i < ts.length; i++) {
            var o = ts[i].lastIpcObject;
            if (!o || !o.at || !o.size || !o.mapped || o.hidden) continue;
            var e = { addr: tg.norm(ts[i].address), x: o.at[0], y: o.at[1], w: o.size[0], h: o.size[1],
                      mon: o.monitor, ws: o.workspace ? o.workspace.id : -1, fh: o.focusHistoryID, tl: ts[i].wayland,
                      full: o.fullscreen > 0, cls: o.class };
            all.push(e);
            if (re.test(o.class || "")) terms.push(e);
        }
        var ms = Hyprland.monitors.values, byId = {};
        for (var k = 0; k < ms.length; k++) { var mo = ms[k].lastIpcObject; if (mo) byId[mo.id] = mo; }
        var g = {}, a = [];
        for (var j = 0; j < terms.length; j++) {
            var t = terms[j], mon = byId[t.mon];
            if (!mon || t.full || mon.activeWorkspace.id !== t.ws) continue;
            // covered: another window above the terminal (more recently focused) overlaps it
            var covered = false;
            for (var n = 0; n < all.length; n++) {
                var w = all[n];
                if (w.addr === t.addr || w.ws !== t.ws || w.fh >= t.fh) continue;
                if (w.x < t.x + t.w && w.x + w.w > t.x && w.y < t.y + t.h && w.y + w.h > t.y) { covered = true; break; }
            }
            g[t.addr] = { x: t.x, y: t.y, w: t.w, h: t.h, ws: t.ws, fh: t.fh, shown: !covered, monName: mon.name, mx: mon.x, my: mon.y, mw: mon.width / (mon.scale || 1), mh: mon.height / (mon.scale || 1) };
            a.push(t.addr);
        }
        var oth = [];
        for (var q = 0; q < all.length; q++) if (!re.test(all[q].cls || "")) oth.push(all[q]);
        oth.sort(function (p, r) { return r.fh - p.fh; });       // oldest focus first = lowest
        // assign only what really changed: a new array resets the Repeater / Variants and would rebuild every capture on each poll
        var gk = JSON.stringify(g), ok = JSON.stringify(oth.map(function (e) { return [e.addr, e.x, e.y, e.w, e.h, e.ws, e.fh]; }));
        if (gk !== tg.geoKey) { tg.geoKey = gk; tg.geo = g; }
        if (JSON.stringify(a) !== JSON.stringify(tg.addrs)) tg.addrs = a;
        if (ok !== tg.othersKey) { tg.othersKey = ok; tg.others = oth; }
    }

    function checkTerm() {
        var ts = Hyprland.toplevels.values, re = new RegExp(tg.classPattern), f = false;
        for (var i = 0; i < ts.length; i++) if (ts[i].wayland && re.test(ts[i].wayland.appId || "")) { f = true; break; }
        if (f !== tg.hasTerm) { tg.hasTerm = f; if (!f) { tg.geo = ({}); tg.geoKey = ""; tg.addrs = []; } }
    }
    Component.onCompleted: checkTerm()
    Timer { interval: 1500; running: true; onTriggered: tg.checkTerm() }     // the window list fills in a moment after the shell starts
    Connections { target: Hyprland.toplevels; function onValuesChanged() { Qt.callLater(tg.checkTerm); } }
    Connections {
        target: Hyprland
        function onRawEvent(ev) { if (ev.name === "openwindow" || ev.name === "closewindow") Qt.callLater(tg.checkTerm); }
    }
    Timer {
        interval: tg.pollMs
        repeat: true
        running: tg.enabled && tg.hasTerm
        onTriggered: { Hyprland.refreshToplevels(); Hyprland.refreshMonitors(); settle.restart(); }
    }
    Timer { id: settle; interval: Math.max(20, tg.pollMs / 2); onTriggered: tg.recompute() }

    Variants {
        model: tg.enabled ? tg.addrs : []
        delegate: PanelWindow {
            id: win
            required property string modelData
            readonly property var gm: tg.geo[modelData]
            readonly property bool on: !!gm && gm.shown
            screen: {
                if (!gm) return null;
                var s = Quickshell.screens;
                for (var i = 0; i < s.length; i++) if (s[i].name === gm.monName) return s[i];
                return null;
            }
            visible: on && screen !== null
            color: "transparent"
            anchors { left: true; top: true }
            margins { left: gm ? gm.x - gm.mx : 0; top: gm ? gm.y - gm.my : 0 }
            implicitWidth: gm ? gm.w : 1
            implicitHeight: gm ? gm.h : 1
            exclusionMode: ExclusionMode.Ignore
            mask: Region {}                                   // click-through
            WlrLayershell.namespace: "macterm"
            WlrLayershell.layer: WlrLayer.Top

            // the picture behind the terminal, in the terminal's coordinates (m px of margin on every side for the refraction)
            Item {
                id: bd
                x: -tg.m; y: -tg.m
                width: win.implicitWidth + 2 * tg.m; height: win.implicitHeight + 2 * tg.m
                clip: true
                Rectangle { anchors.fill: parent; color: "#000000" }
                // the wallpaper comes from the shell (it already resolves it per monitor for the Dock glass): a component that fills its parent
                Loader {
                    x: win.gm ? win.gm.mx - win.gm.x + tg.m : 0
                    y: win.gm ? win.gm.my - win.gm.y + tg.m : 0
                    width: win.gm ? win.gm.mw : 0; height: win.gm ? win.gm.mh : 0
                    sourceComponent: tg.wallpaperComponent
                }
                Repeater {
                    model: win.on && tg.captureWindows ? tg.others : []
                    delegate: GlassCapture {
                        required property var modelData
                        readonly property bool reaches: !!win.gm && modelData.ws === win.gm.ws
                            && modelData.x < win.gm.x + win.gm.w + tg.m && modelData.x + modelData.w > win.gm.x - tg.m
                            && modelData.y < win.gm.y + win.gm.h + tg.m && modelData.y + modelData.h > win.gm.y - tg.m
                        visible: reaches
                        want: reaches ? modelData.tl : null      // GlassCapture: a capture is never destroyed while a frame is in flight
                        wantLive: reaches
                        placeholder: "#00000000"
                        x: win.gm ? modelData.x - win.gm.x + tg.m : 0
                        y: win.gm ? modelData.y - win.gm.y + tg.m : 0
                        width: modelData.w; height: modelData.h
                    }
                }
            }
            ShaderEffectSource {
                id: bsrc
                sourceItem: bd
                hideSource: true
                live: win.visible
                visible: false
            }
            ShaderEffect {
                anchors.fill: parent
                visible: win.visible
                fragmentShader: "termglass.frag.qsb"
                property variant src: bsrc
                property vector2d itemSize: Qt.vector2d(width, height)
                property vector2d srcSize: Qt.vector2d(bd.width, bd.height)
                property vector2d srcOffset: Qt.vector2d(tg.m, tg.m)
                property real radius: tg.radius
                property real ringW: tg.ringW
                property real thickness: 16
                property real dispersion: 0.06
                property real tintMix: 0.22
                property real saturation: 1.15
                property real dark: tg.dark ? 1 : 0
                property real rim: 1
                property real debug: 0
            }
        }
    }
}
