// What the Dock's Liquid Glass refracts: wallpaper + the live windows behind the Dock, in screen coordinates, loaded while Liquid
// Glass is on (MacDock.qml).
import QtQuick
import Quickshell
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall

Item {
    id: flatRoot
    property var root: null
    property var ui: null
    property var win: null
    property var dock: null
    x: root.dockPosition === "right" ? -(win.scrW - ui.width) : 0
    y: root.isVertical ? 0 : -(win.scrH - ui.height)
    width: win.scrW
    height: win.scrH
    // the glass only reads this copy through a blur of >= 8 px: half the physical resolution (0.5 × window DPR) needs a quarter of the VRAM; 0 = Qt default (logical size × DPR)
    readonly property real ts: root.glassBlur + root.dockBlurBoost >= 8 ? 0.5 * win.devicePixelRatio : 0
    Rectangle { x: -160; y: -160; width: parent.width + 320; height: parent.height + 320; color: "#000000" }
    // Disabled on purpose: a live copy of `bd` inside `flatRoot` (the sourceItem of `bsrc`) forces a second full-screen FBO render
    // ~12 ms after every capture frame. tests/test_window_management.mjs asserts its id and live.
    ShaderEffectSource {
        id: flatSrc
        visible: false
        sourceItem: null
        live: false
        hideSource: false
    }
    // Edge padding is handled by mirrorUV() in liquidglass.frag: the shader mirror-addresses
    // samples outside the backdrop instead of four extra edge ShaderEffectSource mirror FBOs.
    Item {
        id: bd
        x: 0; y: 0
        width: win.scrW
        height: win.scrH

        readonly property string wallPath: root.wallpaperFor(win.scrName)
        readonly property string targetPath: root.fileUrl(GlassWall.file(root.hub, wallPath, wpNext.sourceSize.width))
        property string shownPath: ""
        onWallPathChanged: if (wallPath === "") shownPath = ""
        // placeholder until a wallpaper loads: deliberately colourful so a missing wallpaper is obvious
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0.0; color: "#2f6bff" }
                GradientStop { position: 0.5; color: "#b44cff" }
                GradientStop { position: 1.0; color: "#ff8a3d" }
            }
        }
        // the wallpaper that is SHOWN only switches once the new one has finished loading, so a wallpaper change never
        // flashes the placeholder gradient (or a black hole) through the glass
        Image {
            id: wpShown
            anchors.fill: parent
            visible: status === Image.Ready
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            sourceSize.width: flatRoot.ts > 0 ? bd.width * flatRoot.ts : bd.width
            smooth: true
            source: FileUrl.fromPath(bd.shownPath)
            onStatusChanged: ui.pokeGlass()     // the glass FBOs hold their last frame while idle
            onSourceChanged: ui.pokeGlass()     // a pre-decoded wallpaper can swap in without a status change
        }
        Image {
            id: wpNext
            visible: false
            width: 1; height: 1
            onStatusChanged: {
                root.dlog("[macdock-glass] wallpaper image status:", status, "(1 = ready, 2 = loading, 3 = error)", source);
                if (status === Image.Ready) bd.shownPath = source.toString();
            }
            source: bd.targetPath !== bd.shownPath ? FileUrl.fromPath(bd.targetPath) : ""
            fillMode: Image.PreserveAspectCrop
            asynchronous: true
            sourceSize.width: flatRoot.ts > 0 ? bd.width * flatRoot.ts : bd.width
        }
        // animated wallpaper: plays behind the Dock glass only while Real-time glass is on
        LiveWall {
            anchors.fill: parent
            role: "dock"
            video: root.bar ? root.bar.glassVideo : ""
            live: root.glassLive
            priority: 30
            preferred: Quickshell.screens.length > 0 && win.scrName === Quickshell.screens[0].name
            paused: ui.tucked || (!!root.bar && (root.bar.gaming || root.bar.screenCovered[win.scrName] === true))
        }

        ListModel { id: wm }
        Repeater {
            id: wrep
            model: wm
            delegate: Item {
                id: gw
                property alias cap: sc
                required property string addr
                required property real wx
                required property real wy
                required property real ww
                required property real wh
                required property real wz
                required property bool gone      // window closed / left this workspace: hidden at once, its capture is released shortly after
                x: wx; y: wy; width: ww; height: wh; z: wz
                visible: !gone                    // a window of the workspace we just left must not linger behind the Dock
                onGoneChanged: if (!gone && !sc.wantLive && sc.armed) sc.snap()
                // the closing window's own capture stops the moment Hyprland announces the close
                readonly property string addrKey: String(addr || "").replace(/^0x/i, "").trim().toLowerCase()
                readonly property bool closing: !!root.hub && root.hub.closingWins[addrKey] === true
                // fullscreen toggle: stop requesting frames before the foreign-toplevel state arrives
                readonly property bool fsHold: root.fullscreenHold
                readonly property var tl: { if (!root.hub || gone || closing || root.backdropDraining) return null; var t = root.hub.tlTick; return root.hub.tlFor(addr); }
                // does this window reach the glass (Dock + the backdrop margin the refraction / blur read from)?
                readonly property real dockTop: dock.y + bd.height - ui.height
                readonly property bool overlap: x < dock.x + dock.width + 100 && x + width > dock.x - 100
                    && y < dockTop + dock.height + 100 && y + height > dockTop - 100
                // only keep capturing windows that actually reach the Dock (+ refraction margin); off-Dock windows release their
                // capture context after nearHold so long-idle clients do not keep a capture buffer + threads alive
                readonly property bool nearNow: !ui.tucked
                    && x < dock.x + dock.width + 48 && x + width > dock.x - 48
                    && y < dockTop + dock.height + 48
                    && y + height > dockTop - 48
                // a capture is only torn down 2.5 s after the window left the dock area: creating / destroying
                // live window captures every time a window brushes past the dock is what the compositor can choke on
                property bool near: false
                onNearNowChanged: { if (nearNow) { nearHold.stop(); near = true; } else nearHold.restart(); }
                // windows reaching the glass keep its FBO chain live (their captures stream or take idle snaps)
                // countedGlass: whether this delegate is in ui.glassWindows, so the first binding pass (a change
                // signal before onCompleted) and the destruction each count it at most once
                readonly property bool reachesGlass: overlap && visible
                property bool countedGlass: false
                function syncGlassCount() {
                    if (reachesGlass && !countedGlass) { countedGlass = true; ui.glassWindows += 1; }
                    else if (!reachesGlass && countedGlass) { countedGlass = false; ui.glassWindows = Math.max(0, ui.glassWindows - 1); }
                }
                onReachesGlassChanged: syncGlassCount()
                Component.onCompleted: { near = nearNow; syncGlassCount(); }
                Component.onDestruction: if (countedGlass) { countedGlass = false; ui.glassWindows = Math.max(0, ui.glassWindows - 1); }
                Timer { id: nearHold; interval: 2500; onTriggered: gw.near = gw.nearNow }
                // SafeCapture (not a Loader + bare ScreencopyView): a capture is never destroyed while a frame is in flight.
                // `want` going null stops the stream at once but keeps the source for a moment (see SafeCapture.qml); that is
                // what used to crash the shell when a window was closed soon after it opened.
                GlassCapture {
                    id: sc
                    anchors.fill: parent
                    placeholder: (root.bar ? root.bar.darkMode : true) ? "#1e1e20" : "#f2f2f7"
                    glassOn: !ui.tucked && gw.overlap
                    want: (gw.near && !gw.gone && !gw.closing && !gw.fsHold && !root.backdropDraining) ? gw.tl : null
                    // Event-/motion-paced live bursts (1.3 s smooth 60 fps on any
                    // window/workspace/focus/dock activity, then one single shot every idleSnapMs).
                    paceIdle: true
                    activityTick: root.glassBurstTick + ui.glassBurstTick
                    // Real-time glass ON: a window that reaches the Dock STREAMS (live: every
                    // frame the compositor renders during activity bursts). Non-overlapping windows (!gw.overlap) and tucked Docks take NO
                    // periodic 1.2 s / 3 s snaps (frames are invisible in idle); one-shot initial snap on held /
                    // workspace change remains, and gw.overlap immediately starts wantLive in the same frame.
                    // Real-time glass OFF: compositor events drive bd.snapNear() with a 1 Hz safety net.
                    readonly property bool quiet: root.backdropDraining || root.glassHold || (!!root.hub && root.hub.captureQuiet)
                    readonly property bool canRun: !quiet && !ui.menuOpen && !gw.gone && !gw.closing && (root.glassRT
                        ? !(root.bar && root.bar.gaming)
                        : !ui.tucked)
                    hold: quiet || gw.gone || gw.closing || gw.fsHold
                    retiling: !!root.hub && root.hub.retiling
                    // nothing under a fullscreen window: the Dock cannot be seen there, and a Dock that never hides is not tucked
                    wantLive: root.glassRT && canRun && gw.overlap && !ui.tucked && !gw.fsHold
                        && !(!!root.bar && root.bar.screenFullscreen[win.scrName] === true)
                    Timer {
                        // With Real-time glass ON no periodic snaps for !gw.overlap
                        // or tucked+overlap; with Real-time glass OFF bd.snapNear() drives frames + 1 Hz safety net.
                        interval: root.glassRT ? (ui.tucked ? 3000 : (gw.overlap ? 33 : 1200)) : 1000
                        repeat: true
                        running: !root.glassRT && sc.canRun && !sc.wantLive && sc.armed && !ui.tucked
                        onTriggered: sc.snap()
                    }
                    onHeldChanged: { if (held !== null && sc.canRun) firstShot.restart(); }
                    Timer {
                        id: firstShot
                        interval: 60
                        onTriggered: { if (sc.armed && !sc.wantLive && sc.canRun) sc.snap(); }
                    }
                }
            }
        }

        // The layout changed (a window opened / closed / was re-tiled): Hyprland fails the running captures of the windows that moved.
        // About 0.3 / 0.6 / 0.9 s later every capture that lost its picture is rebuilt at once and the others take a fresh frame, so the Dock
        // glass follows the windows while they slide into place.
        property int settleN: 0
        // off unless MACSHELL_BURST=1 is set in the environment: the extra rebuilds / frames right after a layout change are experimental
        function burst() { if (Quickshell.env("MACSHELL_BURST") !== "1") return; settleN = 0; glassSettle.restart(); }
        function wrepItem(i) { return wrep ? wrep.itemAt(i) : null; }
        // Real-time glass off — one fresh frame for every captured window that sits near the Dock, driven by
        // the compositor's own change events (no idle 15 Hz polling).
        function snapNear() {
            if (root.glassRT) return;
            for (var q = 0; q < wrep.count; q++) {
                var it = wrepItem(q);
                if (!it || !it.cap || !it.near || !it.cap.canRun || it.cap.wantLive) continue;
                it.cap.snap();
            }
        }
        function rearm() {
            for (var q = 0; q < wrep.count; q++) {
                var it = wrepItem(q);
                if (!it || !it.cap || it.gone || !it.cap.canRun) continue;
                it.cap.kick();
                if (!it.cap.wantLive) it.cap.snap();
            }
        }
        Timer {
            id: glassSettle
            interval: 300; repeat: true
            onTriggered: { bd.rearm(); if (++bd.settleN >= 3) stop(); }
        }
        function sync() {
            var mon = null;
            for (var i = 0; i < root.monData.length; i++)
                if (root.monData[i].name === win.scrName) mon = root.monData[i];
            if (!mon) return;
            var ws = [mon.activeWorkspace ? mon.activeWorkspace.id : -999];
            if (mon.specialWorkspace && mon.specialWorkspace.id !== 0) ws.push(mon.specialWorkspace.id);
            var zoneTop = bd.height - win.height;
            var want = {};
            var cs = root.glassClients;
            for (var c = 0; c < cs.length; c++) {
                var cl = cs[c];
                if (!cl.mapped || cl.hidden || cl.monitor !== mon.id || ws.indexOf(cl.workspace.id) < 0) continue;
                var x = cl.at[0] - mon.x, y = cl.at[1] - mon.y, w = cl.size[0], h = cl.size[1];
                if (x + w <= 0 || x >= bd.width || y + h <= zoneTop || y >= bd.height) continue;
                var z = cl.floating || cl.fullscreen ? (cl.pinned ? 200 : 100) - Math.min(cl.focusHistoryID, 90) : 0;   // floating, maximized and fullscreen on top, most recently focused highest, pinned above all
                want[cl.address] = { addr: cl.address, wx: x, wy: y, ww: w, wh: h, wz: z, gone: false };
            }
            for (var j = wm.count - 1; j >= 0; j--) {
                var cur = wm.get(j), a = cur.addr;
                if (want[a] === undefined) { if (!cur.gone) { wm.setProperty(j, "gone", true); sweep.restart(); } }
                else {
                    var nw = want[a];
                    if (cur.wx !== nw.wx || cur.wy !== nw.wy || cur.ww !== nw.ww || cur.wh !== nw.wh || cur.wz !== nw.wz || cur.gone !== nw.gone)
                        wm.set(j, nw);
                    delete want[a];
                }
            }
            for (var k in want) wm.append(want[k]);
            if (bd.lastCount >= 0) ui.pokeGlass();
            bd.lastCount = wm.count;
        }
        Timer {
            id: sweep
            interval: 700
            onTriggered: {
                var retry = false;
                for (var q = wm.count - 1; q >= 0; q--) {
                    if (!wm.get(q).gone) continue;
                    var it = bd.wrepItem(q);
                    if (it && it.cap && it.cap.held !== null) { retry = true; continue; }
                    wm.remove(q);
                }
                bd.lastCount = wm.count;
                if (retry) restart();
            }
        }
        property int lastCount: -1
        Connections {
            target: root
            function onGlassClientsChanged() { bd.sync(); bd.burst(); bd.snapNear(); }
            function onMonDataChanged() { bd.sync(); bd.snapNear(); }
        }
        Component.onCompleted: sync()
    }
}
