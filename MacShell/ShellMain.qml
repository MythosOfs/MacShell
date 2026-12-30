// Loaded by shell.qml, which also sets the QSG_* environment explained here.
// Qt gives every window a texture atlas the size of the window rounded up to a power of two: 4096x2048 = 32 MiB for each full-screen
// Mission Control / Launchpad window, and Mesa keeps those buffers in the process after the window closes until its next allocation.
// 1024x512 caps an atlas at 2 MiB (enough for ~128 64px icons per window); anything larger gets its own texture of its own size.
// No depth/stencil attachments on windows and layers: about -170 MiB VRAM. The shell has no 3D and no clip on rotated items
// (the slider knob tilts a few degrees while dragged; its track overlay is cut by geometry instead of a clip, see MacBar.qml).
// macbar + macdock in ONE Quickshell process.
//
// Install (everything together in one config):
//   ~/.config/quickshell/MacShell/shell.qml       (entry point, loads this file)
//   ~/.config/quickshell/MacShell/ShellMain.qml   (this file)
//   ~/.config/quickshell/MacShell/MacBar.qml      (the menu bar)
//   ~/.config/quickshell/MacShell/MacDock.qml     (the Dock)
//   ~/.config/quickshell/MacShell/liquidglass.frag
// Run:  qs -c MacShell        (remove your separate `qs -c macdock` autostart)
//
// Settings stay where they were: ~/.config/macbar/settings.json and ~/.config/macdock/settings.json (+ pinned.json).
// Layer namespaces are unchanged ("macbar" / "macdock"), so your existing layerrule / windowrule lines keep working.
// The Spotlight IPC bind is unchanged:  qs -c MacShell ipc call spotlight toggle
//
// What is shared now (this is where the memory saving comes from):
//   * one Quickshell / Qt process instead of two,
//   * one `hyprctl` window-geometry poller for both Liquid Glass backdrops (it only runs while one of them needs it),
//   * one wallpaper lookup, and the wallpaper image is decoded once (Qt shares identical images inside a process).

import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "CaptureGate.js" as CaptureGate
import "shared/BatchSplit.js" as BatchSplit

ShellRoot {
    id: shellRoot
    // The UI font ("Open Runde") ships with MacShell: registered here, first, so every Text below can use it
    // without installing anything. (The installer also copies it to ~/.local/share/fonts.)
    FontLoader { id: uiFontLoader; source: Qt.resolvedUrl("shared/fonts/OpenRunde-Regular.otf") }
    FontLoader { id: uiBoldFontLoader; source: Qt.resolvedUrl("shared/fonts/OpenRunde-Semibold.otf") }

    Scope {
        id: sharedHub

        property var monData: []
        property var glassClients: []
        // what the window decor reads. Every geometry change lands here too; a title / focus change alone only
        // replaces this list, so the bar, dock and pools bound to glassClients are not re-evaluated per retitle.
        property var decorClients: []
        onGlassClientsChanged: decorClients = glassClients
        property var wallpaperMap: ({})
        readonly property var glassWall: glassWallpaper
        GlassWallpaper { id: glassWallpaper }
        readonly property string boldFontFamily: uiBoldFontLoader.status === FontLoader.Ready ? uiBoldFontLoader.name : "Open Runde Semibold"

        // the single settings window lives in MacDock.qml; everything else reaches it through here
        property var bar: macBar
        property var dock: macDock
        property var widgets: widgetsL.item
        property var desktop: desktopL.item
        // nothing running until the clock loads: readers see an idle clock, calls load it (see clockState)
        property var clock: clockL.item || ({
            alarms: [], timer: ({ state: "idle", total: 0, label: "" }), sw: ({ running: false }), ringing: null,
            timerActive: false, swActive: false, winVisible: false, nowMs: 0,
            timerLeft: () => 0, swElapsed: () => 0, fmtDur: () => "", fmtSw: () => "",
            open: (...a) => shellRoot.mod(clockL).open(...a),
            startTimer: (...a) => shellRoot.mod(clockL).startTimer(...a)
        })
        property var decor: decorL.item
        property var wm: wmL.item
        function addQuickNote(txt) { shellRoot.mod(wmL).appendQuickNote(txt); }
        // on-demand modules: until the first call the hub hands out a stub that loads the module and runs the call
        property var about: aboutL.item || ({
            open: (...a) => shellRoot.mod(aboutL).open(...a),
            toggle: (...a) => shellRoot.mod(aboutL).toggle(...a)
        })
        property var minimizeFx: minimizeL.item || ({
            play: (...a) => shellRoot.mod(minimizeL).play(...a)
        })
        property var mc: mcL.item || ({
            toggleMission: (...a) => shellRoot.mod(mcL).toggleMission(...a),
            openMission: (...a) => shellRoot.mod(mcL).openMission(...a),
            toggleExpose: (...a) => shellRoot.mod(mcL).toggleExpose(...a),
            openExpose: (...a) => shellRoot.mod(mcL).openExpose(...a)
        })
        property var quickLook: quickLookL.item || ({
            openPath: (...a) => shellRoot.mod(quickLookL).openPath(...a),
            togglePath: (...a) => shellRoot.mod(quickLookL).togglePath(...a)
        })
        property var capture: captureL.item || ({
            openToolbar: (...a) => shellRoot.mod(captureL).openToolbar(...a),
            toggleToolbar: (...a) => shellRoot.mod(captureL).toggleToolbar(...a),
            openMarkup: (...a) => shellRoot.mod(captureL).openMarkup(...a),
            showThumbnail: (...a) => shellRoot.mod(captureL).showThumbnail(...a)
        })
        property var dialogs: dialogsL.item || ({
            openActivity: (...a) => shellRoot.mod(dialogsL).openActivity(...a),
            toggleActivity: (...a) => shellRoot.mod(dialogsL).toggleActivity(...a),
            openForceQuit: (...a) => shellRoot.mod(dialogsL).openForceQuit(...a),
            toggleForceQuit: (...a) => shellRoot.mod(dialogsL).toggleForceQuit(...a)
        })
        property var polkit: polkitL.item || ({
            promptAction: (...a) => shellRoot.mod(polkitL).promptAction(...a)
        })
        property var eco: ecoL.item || ({
            openContinuity: (...a) => shellRoot.mod(ecoL).openContinuity(...a),
            toggleContinuity: (...a) => shellRoot.mod(ecoL).toggleContinuity(...a),
            shareFile: (...a) => shellRoot.mod(ecoL).shareFile(...a),
            openTimeMachine: (...a) => shellRoot.mod(ecoL).openTimeMachine(...a),
            toggleTimeMachine: (...a) => shellRoot.mod(ecoL).toggleTimeMachine(...a),
            openFinder: (...a) => shellRoot.mod(ecoL).openFinder(...a),
            toggleFinder: (...a) => shellRoot.mod(ecoL).toggleFinder(...a)
        })
        function openSettings(pane) { macDock.openPrefs(pane); }

        // set by MacBar / MacDock / WindowDecor / WindowMgmt (Binding elements) when they need live window geometry
        property bool barWantsGeo: false
        property bool dockWantsGeo: false
        property bool decorWantsGeo: false
        property bool wmWantsGeo: false
        property bool barWantsWallpaper: false
        property bool dockWantsWallpaper: false
        property bool widgetsWantWallpaper: false
        readonly property int moduleStage: shellRoot.moduleStage
        property var bootLayerRules: ({})
        property bool bootWallpaperPending: false
        property bool wallpaperToolsChecked: false
        function queueBootLayerRule(name, rule) {
            var next = {};
            for (var k in bootLayerRules) next[k] = bootLayerRules[k];
            next[name] = rule;
            bootLayerRules = next;
            bootLayerRuleT.restart();
        }
        Timer {
            id: bootLayerRuleT
            interval: 20
            onTriggered: {
                var rules = sharedHub.bootLayerRules, parts = [];
                sharedHub.bootLayerRules = ({});
                for (var k in rules) if (rules[k]) parts.push(k + " = " + k + " or " + rules[k]);
                if (parts.length > 0) Quickshell.execDetached(["hyprctl", "eval", parts.join("; ")]);
            }
        }
        function ensureWallpaperTools() {
            if (sharedHub.wallpaperToolsChecked || wallpaperToolCheck.running) return;
            wallpaperToolCheck.running = true;
        }
        Connections {
            target: macBar
            function onSettingsReadyChanged() {
                if (!macBar.settingsReady) return;
                if (sharedHub.bootWallpaperPending) {
                    sharedHub.bootWallpaperPending = false;
                    if (macBar.wallpaperPath === "") sharedHub.refreshWallpaper(true);
                }
                if (macBar.wallpaperPath === "" && (macDock.wallpaperPath || "") === "") sharedHub.ensureWallpaperTools();
            }
            function onWallpaperPathChanged() {
                if (macBar.settingsReady && macBar.wallpaperPath === "" && (macDock.wallpaperPath || "") === "") sharedHub.ensureWallpaperTools();
            }
        }

        // ── built-in MinimizeFx (Genie / Fade / Instant) state and helpers ──
        property var minimizedInfo: ({})
        property var minimizedOrder: []
        property var pendingMinimize: new Map()
        function normAddr(addr) {
            var s = String(addr || "").replace(/^0x/i, "").trim().toLowerCase();
            return s ? ("0x" + s) : "";
        }
        function isMinimizedClient(o) {
            return !!(o && o.workspace && String(o.workspace.name || "") === "special:minimized");
        }
        function findToplevel(addr) {
            var want = normAddr(addr);
            if (want === "") return null;
            var ts = Hyprland.toplevels.values;
            for (var i = 0; i < ts.length; i++) {
                var o = ts[i].lastIpcObject || {};
                var a = normAddr(o.address || ts[i].address);
                if (a === want) return { tl: ts[i], ipc: o, addr: a };
            }
            return null;
        }
        function monitorByIdOrName(idOrName) {
            var ms = monData && monData.length ? monData : [];
            for (var i = 0; i < ms.length; i++) {
                if (ms[i].id === idOrName || ms[i].name === idOrName) return ms[i];
            }
            var hms = Hyprland.monitors.values;
            for (var j = 0; j < hms.length; j++) {
                var m = hms[j].lastIpcObject;
                if (m && (m.id === idOrName || m.name === idOrName)) return m;
            }
            return null;
        }
        function dockTargetRect(mon, appId, addr) {
            var name = mon ? mon.name : "";
            var r = (dock && dock.iconRectFor && name !== "") ? dock.iconRectFor(name, appId, addr) : null;
            if (r && r.width > 0 && r.height > 0) return r;
            var mx = mon ? mon.x : 0, my = mon ? mon.y : 0, mw = mon ? mon.width : 1920, mh = mon ? mon.height : 1080;
            // width / height are the mode's pixels; x, y and windows are logical: turned with the output and divided by its scale
            var s = mon && mon.scale > 0 ? mon.scale : 1;
            if (mon && mon.transform % 2 === 1) { var t = mw; mw = mh; mh = t; }
            mw /= s; mh /= s;
            return { x: mx + mw / 2 - 26, y: my + mh - 64, width: 52, height: 52 };
        }
        // the focused window's address ("" when none): Hyprland's own active toplevel, else the last activewindowv2 event
        function activeWindowAddr() {
            var at = Hyprland.activeToplevel;
            var a = normAddr(at ? at.address : "");
            return a !== "" ? a : normAddr(lastActive);
        }
        function minimizeWindow(addr) {
            // "minimize active" (IPC / shortcut) passes no address: resolve the focused window first, so it gets the same
            // record as a Dock minimize and can be restored from the Dock
            if (normAddr(addr) === "") addr = activeWindowAddr();
            var hit = findToplevel(addr);
            var norm = hit ? hit.addr : normAddr(addr);
            if (!hit || !hit.ipc || !hit.ipc.at || !hit.ipc.size) {
                var sel = norm ? (', window = "address:' + norm + '"') : "";
                Hyprland.dispatch('hl.dsp.window.move({ workspace = "special:minimized", follow = false' + sel + ' })');
                return;
            }
            var o = hit.ipc;
            if (isMinimizedClient(o) || (pendingMinimize instanceof Map ? pendingMinimize.has(norm) : pendingMinimize[norm])) return;
            var m = monitorByIdOrName(o.monitor);
            var monName = m ? m.name : "";
            var winRect = { x: o.at[0], y: o.at[1], width: o.size[0], height: o.size[1] };
            var appId = String(o["class"] || (hit.tl.wayland ? hit.tl.wayland.appId : "") || "");
            var wsId = (o.workspace && o.workspace.id > 0) ? o.workspace.id : (m && m.activeWorkspace ? m.activeWorkspace.id : 1);
            var info = {};
            for (var k in minimizedInfo) info[k] = minimizedInfo[k];
            info[norm] = { ws: wsId, mon: monName, win: winRect, appId: appId };
            minimizedInfo = info;
            minimizedOrder = minimizedOrder.filter(function (x) { return x !== norm; }).concat([norm]);
            var target = dockTargetRect(m, appId, norm);
            var moveCmd = 'hl.dsp.window.move({ workspace = "special:minimized", follow = false, window = "address:' + norm + '" })';
            if (minimizeFx && monName !== "" && hit.tl.wayland) {
                var minJob = {
                    screen: monName, tl: hit.tl.wayland, win: winRect, target: target, reverse: false,
                    before: function () {
                        if (pendingMinimize.get(norm) === minJob) pendingMinimize.delete(norm);
                        Hyprland.dispatch(moveCmd);
                    },
                    after: null
                };
                pendingMinimize.set(norm, minJob);
                minimizeFx.play(minJob);
            } else {
                Hyprland.dispatch(moveCmd);
            }
        }
        function restoreWindow(addr) {
            var norm = normAddr(addr);
            if (!norm) return false;
            var pend = pendingMinimize instanceof Map ? pendingMinimize.get(norm) : pendingMinimize[norm];
            if (pend) {
                if (pendingMinimize instanceof Map) pendingMinimize.delete(norm);
                else delete pendingMinimize[norm];
                if (minimizeFx && minimizeFx.cancel && minimizeFx.cancel(pend)) {
                    var cinfo = {};
                    for (var pk in minimizedInfo) if (pk !== norm) cinfo[pk] = minimizedInfo[pk];
                    minimizedInfo = cinfo;
                    minimizedOrder = minimizedOrder.filter(function (x) { return x !== norm; });
                    Hyprland.dispatch('hl.dsp.focus({ window = "address:' + norm + '" })');
                    return true;
                }
            }
            var hit = findToplevel(norm);
            var saved = minimizedInfo[norm];
            if (!hit || !isMinimizedClient(hit.ipc)) {
                if (saved) {
                    var clean = {};
                    for (var ck in minimizedInfo) if (ck !== norm) clean[ck] = minimizedInfo[ck];
                    minimizedInfo = clean;
                    minimizedOrder = minimizedOrder.filter(function (x) { return x !== norm; });
                }
                return false;
            }
            var o = hit.ipc;
            var m = monitorByIdOrName((saved && saved.mon) ? saved.mon : o.monitor);
            var monName = m ? m.name : "";
            var destWs = (saved && saved.ws > 0) ? saved.ws : (m && m.activeWorkspace && m.activeWorkspace.id > 0 ? m.activeWorkspace.id : 1);
            var winRect = (saved && saved.win) ? saved.win : ((o && o.at && o.size) ? { x: o.at[0], y: o.at[1], width: o.size[0], height: o.size[1] } : null);
            var appId = (saved && saved.appId) ? saved.appId : String(o["class"] || "");
            var target = dockTargetRect(m, appId, norm);
            var info = {};
            for (var k in minimizedInfo) if (k !== norm) info[k] = minimizedInfo[k];
            minimizedInfo = info;
            minimizedOrder = minimizedOrder.filter(function (x) { return x !== norm; });
            var finishRestore = function () {
                Hyprland.dispatch('hl.dsp.window.move({ workspace = "' + destWs + '", follow = false, window = "address:' + norm + '" })');
                Hyprland.dispatch('hl.dsp.focus({ window = "address:' + norm + '" })');
            };
            if (minimizeFx && monName !== "" && winRect && hit.tl.wayland) {
                minimizeFx.play({
                    screen: monName, tl: hit.tl.wayland, win: winRect, target: target, reverse: true,
                    before: null,
                    after: finishRestore
                });
            } else {
                finishRestore();
            }
            return true;
        }
        // Was notification `id` unread? The unread ones are the newest `unread` entries of the history; rows = macBar.notifSummaryRows()
        // (newest first, capped at 40). An id beyond those 40 rows counts as unread only when the badge itself reaches past them.
        function notifWasUnread(rows, unread, id) {
            for (var i = 0; i < rows.length; i++) if (String(rows[i].nid) === String(id)) return i < unread;
            return rows.length >= 40 && unread > rows.length;
        }
        function hasMinimizedRecord(addr) {
            var norm = normAddr(addr);
            return norm !== "" && minimizedInfo[norm] !== undefined;
        }
        function restoreLastMinimized() {
            while (minimizedOrder.length > 0) {
                var lenBefore = minimizedOrder.length;
                var last = minimizedOrder[lenBefore - 1];
                if (restoreWindow(last)) return true;
                if (minimizedOrder.length >= lenBefore) minimizedOrder = minimizedOrder.slice(0, lenBefore - 1);
            }
            var ts = Hyprland.toplevels.values;
            for (var i = ts.length - 1; i >= 0; i--) {
                var o = ts[i].lastIpcObject;
                if (isMinimizedClient(o)) return restoreWindow(o.address || ts[i].address);
            }
            return false;
        }

        // ── screen recording / screen sharing: the window captures sit out ──
        // A recorder (wf-recorder, a screen share) and the glass's live ScreencopyViews all pull frames from Hyprland at the same
        // time. With dozens of captures running, the compositor cut the Wayland connection ("invalid object NN") and the shell
        // crashed. While something records, the glass keeps its last frames (and refreshes slowly, only while a popover is open);
        // live capture resumes 1.5 s after the recording ends, spread over 0.6 s.
        property bool captureQuiet: false
        readonly property bool wantQuiet: macBar.recording || macBar.recRun || macBar.privacy.share.length > 0
        onWantQuietChanged: { if (wantQuiet) { quietRelease.stop(); captureQuiet = true; } else quietRelease.restart(); }
        Timer { id: quietRelease; interval: 1500; onTriggered: sharedHub.captureQuiet = false }

        // ── capture hold: the Dock's window PREVIEWS (thumbnails) are not captured while windows are being opened / closed ──
        // (Liquid Glass backdrops are NOT affected: they capture exactly as in the older version, see tlFor below.)
        // Crash: opening / closing many windows quickly ended with
        //   wl_display#1: error 0: invalid object NNN
        // (WAYLAND_DEBUG showed a hyprland_toplevel_export_frame_v1 destroyed by the shell while it was still in flight, i.e. before
        // Hyprland answered ready / failed; the compositor then killed the whole Wayland connection.)
        // Two stages, so an in-flight frame is never aborted:
        //   stage 1 (captureHold): live capture stops, the current frame finishes;
        //   stage 2 (captureCut, 0.5 s later): the capture source is released. A short hold never reaches stage 2.
        // The hold starts on every openwindow / closewindow and ends 1.2 s after the last one; the previews then resume.
        // windowCapture = false (Dock Preferences, or  qs -c <config> ipc call glass captures false) switches the window previews off.
        readonly property bool windowCapture: macDock.windowCapture      // Dock Preferences -> "Live window capture" (saved in macdock/settings.json)
        property bool churn: false
        readonly property bool captureHold: churn || !windowCapture || macBar.gaming
        // Liquid Glass: only stage 1, and only while windows open / close. Live capture pauses (the glass keeps its last frame, the capture
        // source stays attached, so nothing goes blank), then resumes. Not tied to the previews switch, never cut.
        // The glass no longer pauses while windows open / close (that made it lazy when a bunch of tiled terminals were opened / closed:
        // every open or close froze the whole backdrop for 350 ms, and a series of them kept it frozen). Only a close the shell itself is about
        // to send (preClose) and gaming pause it. MACSHELL_CHURNPAUSE=1 (environment) brings the old pause back.
        readonly property bool glassHold: (churn && Quickshell.env("MACSHELL_CHURNPAUSE") === "1") || storm || preClose || macBar.gaming
        property bool captureCut: false
        // ── capture storm ──
        // Windows opening / closing / re-tiling make Hyprland fail the frames that are in flight, and every failed capture is a context that is
        // destroyed and rebuilt: the burst of those is what takes the Wayland connection down ("invalid object NN"). When several captures
        // fail within two seconds (CaptureGate.js counts them) every stream and single shot sits out until it has been quiet for 1.2 s.
        property bool storm: false
        function onCaptureFail() {
            if (CaptureGate.isStorm()) { stormEnd.restart(); if (!sharedHub.storm) sharedHub.storm = true; }
        }
        Component.onCompleted: { CaptureGate.registerFailListener(onCaptureFail); }
        Component.onDestruction: CaptureGate.unregisterFailListener(onCaptureFail)
        Timer { id: stormEnd; interval: 1200; onTriggered: sharedHub.storm = false }
        // Dock previews no longer pause as a whole while windows open / close (that froze every preview for ~1.5 s):
        // only the CLOSING window's own preview stops its live capture, the moment Hyprland announces the close
        // (before the toplevel is destroyed, so no frame is ever aborted in flight). Everything else keeps running.
        // The menu bar's glass (Control Center, menus, popovers) sits out during capture storms, intentional closes and gaming
        // so rapid open/close bursts never abort in-flight frames; window churn pauses it only with MACSHELL_CHURNPAUSE=1, like the glass above.
        readonly property bool barHold: preClose || macBar.gaming || storm || (churn && Quickshell.env("MACSHELL_CHURNPAUSE") === "1")
        readonly property bool previewHold: !windowCapture || storm || preClose || macBar.gaming
        property var closingWins: ({})
        onCaptureHoldChanged: { if (captureHold) cutDelay.restart(); else { cutDelay.stop(); captureCut = false; } }
        Timer { id: cutDelay; interval: 500; onTriggered: sharedHub.captureCut = true }
        Timer { id: closingForget; interval: 3000; onTriggered: sharedHub.closingWins = ({}) }
        // was 1.2 s: the glass froze for over a second after every window that opened or closed. Closing windows are now handled
        // where the crash really was (SafeCapture keeps a capture alive until its in-flight frame is done), so the pause can be short.
        Timer { id: churnRelease; interval: 450; onTriggered: sharedHub.churn = false }
        // Hyprland lays the tiled windows out again: the glass captures ask for no frame during the first 100 ms (GlassCapture.retiling).
        // Not extended by further events, so a series of opens / closes never freezes the glass.
        property bool retiling: false
        Timer { id: retileT; interval: 100; running: sharedHub.retiling; onTriggered: sharedHub.retiling = false }

        // ── closing on purpose: go quiet first, then close ──
        // When the person clicks Close / Quit, every live capture stops for ~150 ms BEFORE the close request is sent, so no frame is
        // in flight when the window disappears. (A window that closes by itself is covered by SafeCapture's grace period.)
        property bool preClose: false
        property var preCloseQueue: []
        Timer {
            id: preCloseT
            interval: 150
            onTriggered: {
                var q = sharedHub.preCloseQueue;
                sharedHub.preCloseQueue = [];
                for (const fn of q) { try { fn(); } catch (err) { console.log("[macshell] close:", err); } }
                // stay quiet through the close itself, then let go
                preCloseDone.restart();
            }
        }
        Timer { id: preCloseDone; interval: 250; onTriggered: if (sharedHub.preCloseQueue.length === 0) sharedHub.preClose = false }
        function closeQuietly(fn) {
            preClose = true;
            preCloseDone.stop();
            var q = preCloseQueue.slice();
            q.push(fn);
            preCloseQueue = q;
            preCloseT.restart();
        }
        // forget admission records of windows that no longer exist (the table grew by one entry per window ever opened)
        function tlPrune() {
            var ts = Hyprland.toplevels.values, live = {}, k;
            for (var i = 0; i < ts.length; i++) live[String(ts[i].address || "").replace(/^0x/i, "").trim().toLowerCase()] = true;
            for (k in tlState.ready) if (!live[k]) delete tlState.ready[k];
        }

        property int wpAttempts: 0
        // workspace / monitor events: only look whether the wallpaper changed (wallpaperSwitchProbe); settings files: full re-read
        Timer { id: wpKick; interval: 250; onTriggered: sharedHub.wallpaperSwitchProbe() }
        Timer { id: wpFileKick; interval: 250; onTriggered: sharedHub.refreshWallpaper() }
        function refreshWallpaper(force) {
            if (!macBar.settingsReady) { sharedHub.bootWallpaperPending = true; return; }
            if (force !== true && macBar.wallpaperPath !== "") return;
            if (!wpProc.running) wpProc.running = true;
        }
        FileView {
            path: (Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/noctalia/settings.toml"
            preload: false
            watchChanges: true
            printErrors: false
            onFileChanged: { sharedHub.wpAttempts = 0; wpFileKick.restart(); }
        }
        FileView {
            path: Quickshell.env("HOME") + "/.config/hypr/hyprpaper.conf"
            preload: false
            watchChanges: true
            printErrors: false
            onFileChanged: { sharedHub.wpAttempts = 0; wpFileKick.restart(); }
        }

        // A wallpaper set from outside the shell (another tool, a script) sends no event. With awww/swww installed a
        // tiny query checks just the live path instead of re-running the whole wpProc parse every 30 s. Without those
        // tools the only outside source is hyprpaper / Noctalia's settings.toml, which only the full probe reads, so
        // fall back to it then (otherwise a hyprpaper change would go unnoticed in the non-liquid idle bar).
        property bool wallpaperToolAvailable: false
        function probeLiveWallpaper() {
            if (macBar.wallpaperPath !== "") return;
            if (wallpaperToolAvailable) {
                if (!liveWallpaperProc.running) liveWallpaperProc.running = true;
            } else if (!wpProc.running) {
                wpProc.running = true;                              // hyprpaper/Noctalia fallback: full parse
            }
        }
        property var wallpaperTools: []                 // the installed ones of awww, swww, in that order
        Process {
            id: wallpaperToolCheck
            command: ["sh", "-c", "for t in awww swww; do command -v $t >/dev/null 2>&1 && echo $t; done; true"]
            stdout: StdioCollector {
                onStreamFinished: {
                    sharedHub.wallpaperTools = text.split("\n").map(function (t) { return t.trim(); }).filter(function (t) { return t !== ""; });
                    sharedHub.wallpaperToolAvailable = sharedHub.wallpaperTools.length > 0;
                    sharedHub.wallpaperToolsChecked = true;
                    sharedHub.wallpaperSwitchProbe();       // first answer: the baseline later switches compare against
                }
            }
        }

        // Workspace / monitor events (wpKick): did the wallpaper change? The full wpProc (a shell, an awk per settings file, several
        // query | sed | head pipelines: 10-15 processes) ran on every workspace switch. Now one direct query of what shows the
        // wallpaper (awww, else swww, else hyprpaper; the next one only when the one before has nothing to say) is compared with
        // the last answer, and only a different answer runs wpProc. Noctalia's settings and hyprpaper.conf are watched files.
        // The walk starts where the last answer came from, so a steady setup costs one process per switch.
        property string wpSig: ""
        property int wpStart: 0
        function wpSwitchCmd(step) {
            if (step < wallpaperTools.length) return [wallpaperTools[step], "query"];
            return step === wallpaperTools.length ? ["hyprctl", "hyprpaper", "listactive"] : null;
        }
        function wallpaperSwitchProbe() {
            var qs = [wpQuery0, wpQuery1, wpQuery2];
            for (var i = 0; i < qs.length; i++) if (qs[i].running) return;
            var st = wpSwitchCmd(wpStart) ? wpStart : 0;
            qs[st].command = wpSwitchCmd(st);
            qs[st].running = true;
        }
        function wpSwitchResult(step, text) {
            var out = String(text || "").trim(), next = wpSwitchCmd(step + 1);
            if (out === "" && next) {
                var q = [wpQuery0, wpQuery1, wpQuery2][step + 1];
                q.command = next;
                q.running = true;
                return;
            }
            wpStart = step;
            var sig = step + ":" + out;
            if (sig === wpSig) return;
            var first = wpSig === "";
            wpSig = sig;
            if (!first) refreshWallpaper();
        }
        Process { id: wpQuery0; stdout: StdioCollector { onStreamFinished: sharedHub.wpSwitchResult(0, text) } }
        Process { id: wpQuery1; stdout: StdioCollector { onStreamFinished: sharedHub.wpSwitchResult(1, text) } }
        Process { id: wpQuery2; stdout: StdioCollector { onStreamFinished: sharedHub.wpSwitchResult(2, text) } }
        Process {
            id: liveWallpaperProc
            command: ["sh", "-c",
                "p=$(awww query 2>/dev/null)\n"
                + "[ -z \"$p\" ] && p=$(swww query 2>/dev/null)\n"
                + "printf '%s' \"$p\" | { IFS= read -r l || true; l=${l#*image: }; printf '%s' \"$l\"; }\n"
            ]
            stdout: StdioCollector {
                onStreamFinished: {
                    var p = text.trim();
                    // awww/swww present but no daemon answering (hyprpaper in use): the live path cannot tell, so
                    // let the full probe (hyprpaper/Noctalia) re-read rather than leave the accent stale.
                    if (p === "") { if (!wpProc.running) wpProc.running = true; return; }
                    if (p === (sharedHub.wallpaperMap["wallpaper.live"] || "")) return;
                    var m = {};
                    for (var k in sharedHub.wallpaperMap) m[k] = sharedHub.wallpaperMap[k];
                    m["wallpaper.live"] = p;                 // same change path as wpProc: the bar re-samples the accent
                    sharedHub.wallpaperMap = m;
                }
            }
        }

        // window + monitor geometry for the Liquid Glass backdrops
        property bool geoBatchBroken: false
        function requestGeo() {
            if (geoBatchBroken) { if (!geoProcLegacy.running) geoProcLegacy.running = true; }
            else if (!geoProc.running) geoProc.running = true;
        }
        Process {
            id: geoProc
            command: ["hyprctl", "--batch", "j/monitors; j/clients"]
            stdout: StdioCollector {
                onStreamFinished: {
                    if (sharedHub.ipcOk) return;                     // the IPC path came back while this ran: it owns the geometry
                    if (text === sharedHub.geoLast) return;          // nothing moved: no JSON parse, no re-sync of every backdrop
                    var pair = BatchSplit.split(text);
                    if (!pair) { sharedHub.geoBatchBroken = true; sharedHub.requestGeo(); return; }
                    sharedHub.geoChanged();                          // an unannounced change (a drag): keep polling fast for a moment
                    sharedHub.geoLast = text;
                    sharedHub.monData = pair[0]; sharedHub.glassClients = pair[1];
                }
            }
        }
        // Older hyprctl builds / unexpected output: one shell with two queries still yields valid JSON, so geometry never goes stale.
        Process {
            id: geoProcLegacy
            command: ["sh", "-c", "printf '{\"m\":'; hyprctl -j monitors; printf ',\"c\":'; hyprctl -j clients; printf '}'"]
            stdout: StdioCollector {
                onStreamFinished: {
                    if (sharedHub.ipcOk || text === sharedHub.geoLast) return;   // (it used to count every poll as a change: 90 ms forever)
                    try {
                        var o = JSON.parse(text);
                        sharedHub.geoChanged();
                        sharedHub.geoLast = text;
                        sharedHub.monData = o.m; sharedHub.glassClients = o.c;
                    } catch (err) { }
                }
            }
        }
        // How often geometry is read (IPC path and hyprctl fallback alike):
        //   hot  (16 ms IPC / 90 ms hyprctl): a change nobody announced, i.e. a window dragged or resized with the mouse (Hyprland sends
        //        no event for that), for 1.5 s after the last such change;
        //   warm (250 ms): the 5 s after that, so the next drag is picked up quickly;
        //   idle (10 s, ipcSafetyMs): a safety poll (1 s while ipcBroken / recovering). Window / workspace events do not make it hot: j/clients already reports where a window is
        //        animating TO, so a few settle reads after the event (geoSettle) see the final layout. (Every event used to mean
        //        1.5 s of 60 Hz, ~90 refreshes, our own popovers' layer events included, and the idle poll ran at 2.5 Hz.)
        readonly property bool geoWanted: barWantsGeo || dockWantsGeo || decorWantsGeo || wmWantsGeo
        property bool geoHot: false
        property bool geoWarm: false
        property string lastActive: ""
        property string geoLast: ""
        // ipcPoll's last reading, field by field and changed in place, so a poll that finds nothing new builds no strings or lists.
        // geo / decor: a chain of cells ({ v, next }) with the last one visited and how many this poll used, see geoPut.
        // tag: the geoLast it was published as ("" = holds a change that is not published yet); geoN / decorN: fields then in use
        property var geoSeen: ({ geo: { next: null, at: null, n: 0 }, geoN: 0, decor: { next: null, at: null, n: 0 }, decorN: 0, decorDirty: false, tag: "", seq: 0 })
        Timer { id: geoCool; interval: 1500; onTriggered: { sharedHub.geoHot = false; sharedHub.geoWarm = true; geoWarmT.restart(); } }
        Timer { id: geoWarmT; interval: 5000; onTriggered: sharedHub.geoWarm = false }
        // new geometry arrived: unless it is the first read after a reset (start, kickGeo) or an event's layout landing inside its settle
        // window, it is an unannounced change. The polling goes hot only when the window keeps moving (a drag): the first change
        // the idle safety poll finds is probed with two reads (probeSteps), so a window that moved once and then sits still costs
        // those instead of 1.5 s of 60 Hz plus 5 s of 4 Hz.
        property double geoProbeUntil: 0
        function geoChanged() {
            if (geoLast === "") return;
            var t = Date.now();
            if (geoHot || t < geoProbeUntil || (geoWarm && t >= geoSettleUntil)) { geoHot = true; geoCool.restart(); }
            else if (t >= geoSettleUntil) { geoSeries(probeSteps); geoProbeUntil = geoSettleUntil; }
        }
        // After a window / workspace / layer event: read at 16, 50, 120, 250 and 500 ms, then back to the idle rate.
        property double geoSettleUntil: 0
        property int settlePass: 0
        readonly property var settleSteps: [16, 34, 70, 130, 250]
        readonly property var probeSteps: [120, 380]
        property var settlePlan: settleSteps
        function geoSettle() {
            if (!geoWanted) return;
            geoProbeUntil = 0;
            geoSettleUntil = Date.now() + 600;
            if (settleT.running && settleT.interval <= 50) return;        // a read is due within a frame or two anyway
            geoSeries(settleSteps);
        }
        function geoSeries(steps) {
            if (!geoWanted) return;
            geoSettleUntil = Date.now() + 600;
            settlePlan = steps; settlePass = 0; settleT.interval = steps[0]; settleT.restart();
        }
        Timer {
            id: settleT
            onTriggered: {
                sharedHub.geoRead();
                if (++sharedHub.settlePass < sharedHub.settlePlan.length) { interval = sharedHub.settlePlan[sharedHub.settlePass]; restart(); }
            }
        }
        // one read from whichever source owns the geometry: IPC, or hyprctl while the fallback is active
        readonly property bool geoFallback: geoWanted && !ipcOk && (ipcBroken || ipcMiss >= 3)
        onGeoFallbackChanged: geoLast = ""                                 // the two sources fingerprint differently
        function geoRead() {
            if (!ipcBroken) ipcPoll();
            if (geoFallback) requestGeo();
        }
        // One throttled way to ask Hyprland for fresh monitors / windows (events, kicks and polls all land here): the first call goes
        // out at once, further calls within 16 ms fold into one trailing refresh. A workspace switch sends 4-6 events, each used to
        // send its own refresh pair. monitors = also refresh the monitors (the windows are always refreshed).
        property double geoReqAt: 0
        property bool geoReqMon: false
        function refreshGeo(monitors) {
            if (monitors) geoReqMon = true;
            if (geoReqT.running) return;
            var wait = 16 - (Date.now() - geoReqAt);
            if (wait <= 0) geoFlush();
            else { geoReqT.interval = wait; geoReqT.restart(); }
        }
        // Quickshell reads the monitors itself on every plug and unplug, but skips the read for a new monitor while another one is under
        // way. That older answer may not list the monitor yet, so Quickshell throws it out again and the next unplug warns. Its own reads
        // can still collide like that; ours stay out of the way until monSettleMs after the last event of a flapping monitor.
        readonly property int monSettleMs: 700
        property double monEventAt: 0
        Timer { id: monSettleT; onTriggered: sharedHub.refreshGeo(true) }
        function geoFlush() {
            var left = geoReqMon ? Math.min(monSettleMs, monEventAt + monSettleMs - Date.now()) : 0, mon = geoReqMon && left <= 0;
            if (mon) monSettleT.stop();
            else if (geoReqMon) { monSettleT.interval = left; monSettleT.restart(); }
            geoReqAt = Date.now(); geoReqMon = false;
            try { if (mon) Hyprland.refreshMonitors(); Hyprland.refreshToplevels(); } catch (err) { ipcBroken = true; ipcOk = false; }
        }
        Timer { id: geoReqT; onTriggered: sharedHub.geoFlush() }
        // Relaxed one-shot refresh for WindowDecor title / focus updates without waking 60 Hz geometry polling
        Timer { id: decorSync; interval: 40; onTriggered: sharedHub.geoRead() }
        // ONE central Hyprland rawEvent dispatch for shell.qml. Future consumers attach to these hub signals instead of adding
        // another Hyprland.onRawEvent handler. Our own screencast / screencastv2 events are dropped at the very front,
        // before any state change or signal emission.
        signal hyprRawEvent(string name, string data)
        signal hyprActiveWindow(string data)
        signal hyprWorkspaceEvent(string name, string data)
        signal hyprWindowEvent(string name, string data)
        Connections {
            target: Hyprland
            function onRawEvent(event) {
                var en = event && event.name !== undefined ? String(event.name) : "";
                if (en === "screencast" || en === "screencastv2") return;     // our own previews / captures: not a change
                var edata = event && event.data !== undefined ? String(event.data) : "";
                if (en === "custom") { shellRoot.keyAction(edata); return; }
                if (sharedHub.hyprRawEvent) sharedHub.hyprRawEvent(en, edata);
                if (sharedHub.hyprActiveWindow && (en === "activewindow" || en === "activewindowv2")) sharedHub.hyprActiveWindow(edata);
                if (sharedHub.hyprWorkspaceEvent && (en === "workspace" || en === "workspacev2" || en === "focusedmon" || en === "focusedmonv2"
                    || en === "activespecial" || en === "activespecialv2" || en === "moveworkspace" || en === "moveworkspacev2")) {
                    sharedHub.hyprWorkspaceEvent(en, edata);
                }
                if (sharedHub.hyprWindowEvent && (en === "openwindow" || en === "closewindow" || en === "movewindow" || en === "movewindowv2"
                    || en === "windowtitle" || en === "windowtitlev2" || en === "fullscreen" || en === "changefloatingmode"
                    || en === "minimize" || en === "destroywindow")) {
                    sharedHub.hyprWindowEvent(en, edata);
                }
                if (sharedHub.onRawEvent) sharedHub.onRawEvent(event);        // focus bookkeeping (closewindow / monitor hotplug)
                if (en === "configreloaded") overlayRuleReload.restart();
                if (en === "openwindow" || en === "closewindow") { sharedHub.churn = true; churnRelease.restart(); }
                if (en === "openwindow" || en === "closewindow" || en === "movewindow" || en === "changefloatingmode") sharedHub.retiling = true;
                if (en === "closewindow") {
                    var cw = {}, a = String(event.data).replace(/^0x/i, "").trim().toLowerCase();
                    for (var k in sharedHub.closingWins) cw[k] = true;
                    cw[a] = true;
                    sharedHub.closingWins = cw;
                    closingForget.restart();
                    var na = sharedHub.normAddr(a);
                    if (na) {
                        var pm = sharedHub.pendingMinimize;
                        var pmJob = pm instanceof Map ? pm.get(na) : (pm ? pm[na] : null);
                        if (pmJob) {
                            if (sharedHub.minimizeFx && sharedHub.minimizeFx.cancel) sharedHub.minimizeFx.cancel(pmJob);
                            if (pm instanceof Map) pm.delete(na);
                            else delete pm[na];
                        }
                        if (sharedHub.minimizedInfo[na]) {
                            var mi = {};
                            for (var mk in sharedHub.minimizedInfo) if (mk !== na) mi[mk] = sharedHub.minimizedInfo[mk];
                            sharedHub.minimizedInfo = mi;
                            sharedHub.minimizedOrder = sharedHub.minimizedOrder.filter(function (x) { return x !== na; });
                        }
                    }
                }
                // titles changing (terminals, browsers, players do it all the time) move nothing on screen
                if (en === "windowtitle" || en === "windowtitlev2" || en === "activewindow") {
                    if (sharedHub.decorWantsGeo) {
                        sharedHub.refreshGeo(false);
                        decorSync.restart();
                    }
                    return;
                }
                // workspace switch, window moved to another workspace / monitor, fullscreen, float toggle, special workspace,
                // or monitor hotplug: refresh monitors + windows NOW so the glass (and smart hide) follow within a frame
                if (en === "workspace" || en === "workspacev2" || en === "focusedmon" || en === "focusedmonv2" || en === "activespecial" || en === "activespecialv2"
                    || en === "moveworkspace" || en === "moveworkspacev2" || en === "movewindow" || en === "movewindowv2" || en === "fullscreen"
                    || en === "changefloatingmode" || en === "openwindow" || en === "closewindow"
                    || en === "monitoradded" || en === "monitoraddedv2" || en === "monitorremoved" || en === "monitorremovedv2") {
                    if (en.indexOf("monitor") === 0) sharedHub.monEventAt = Date.now();
                    sharedHub.refreshGeo(true);
                    if (en.indexOf("workspace") >= 0 || en.indexOf("focusedmon") === 0 || en.indexOf("monitor") === 0) wpKick.restart();   // per-workspace / per-monitor wallpapers
                    if (en === "monitoradded" || en === "monitoraddedv2" || en === "monitorremoved" || en === "monitorremovedv2") sharedHub.kickGeo();
                }
                // focus only matters when it moves to ANOTHER window (titles changing re-send the same one)
                if (en === "activewindowv2") {
                    if (event.data === sharedHub.lastActive) return;
                    sharedHub.lastActive = event.data;
                    tlDebounce.restart();
                    if (sharedHub.decorWantsGeo) {
                        sharedHub.refreshGeo(false);
                        decorSync.restart();
                    }
                    return;
                }
                // everything else that moves windows (open / close, layers reserving space, ...): a few settle reads
                sharedHub.geoSettle(); tlDebounce.restart();
            }
        }
        // Focus bookkeeping half of the raw-event hub: called by the single dispatch above; kept as a method
        // with the wave-2 test's name/signature so the behavioural test can still exercise it on its own.
        function onRawEvent(event) {
            var en = event.name;
            if (en === "closewindow") {
                // lastActive holds activewindowv2's raw data (no 0x prefix): compare both sides normalized
                var a = sharedHub.normAddr(event.data);
                if (a && a === sharedHub.normAddr(sharedHub.lastActive)) sharedHub.lastActive = "";
            } else if (en === "monitoradded" || en === "monitoraddedv2" || en === "monitorremoved" || en === "monitorremovedv2") {
                sharedHub.lastActive = "";
            }
        }

        // ── window capture gate (shared by the Menu Bar and the Dock glass) ──
        // A window is only handed to a ScreencopyView 0.2 s after it appeared (shorter than the open animation, so nobody sees it),
        // and windows that appear together (opening a batch of apps, a game launcher...) are admitted ONE EVERY 110 ms instead of
        // all at once. Hyprland answers every live capture with a frame request; starting a dozen of them in the same instant
        // while a screen recorder is also pulling frames is what made the compositor drop frames and the Wayland connection
        // die ("invalid object NN"). Short-lived dialogs that close while their first frame is in flight are covered by the 0.2 s.
        property int tlTick: 0
        property var tlState: ({ ready: {}, last: 0, next: 0 })     // plain bookkeeping: mutated inside bindings WITHOUT notifying (no binding loop)
        Timer { id: tlYoung; onTriggered: { sharedHub.tlState.next = 0; sharedHub.tlTick++; } }
        Timer { id: tlDebounce; interval: 120; onTriggered: { sharedHub.tlPrune(); sharedHub.tlSeed(); sharedHub.tlTick++; } }
        function tlArm() {
            var st = tlState, d = st.next - Date.now();
            tlYoung.interval = Math.max(10, d) + 15;
            tlYoung.restart();
        }
        // Windows are admitted the moment Hyprland first lists them (not the first time their workspace becomes visible), so switching to a
        // workspace whose windows are already open captures them AT ONCE instead of after the 0.2 s "young window" delay.
        function tlSeed() {
            var ts = Hyprland.toplevels.values, st = tlState, now = Date.now();
            var next = Object.assign({}, st.ready), dirty = false;
            for (var i = 0; i < ts.length; i++) {
                var a = String(ts[i].address || "").replace(/^0x/i, "").trim().toLowerCase();
                if (!a || closingWins[a] === true) continue;
                if (next[a] === undefined) { next[a] = Math.max(now + 220, st.last + 90); st.last = next[a]; dirty = true; }
            }
            if (dirty) st.ready = next;
        }
        // normalized address (no 0x, lower case) -> toplevel, built once per tlTick / toplevel-list change. tlFor used to copy the whole
        // toplevel list into JS and re-normalize every address on EVERY call: each backdrop / preview asks for each window, so a tick
        // cost O(N^2). Reading tlTick and tlGen here keeps the callers' bindings re-evaluating on a list change, as the old scan did.
        // First match wins, like the scan. Keys carry the 0x prefix.
        property int tlGen: 0
        Connections { target: Hyprland.toplevels; function onValuesChanged() { sharedHub.tlGen++; } }
        function tlIndex() {
            var st = tlState, tick = tlTick, gen = tlGen;
            if (st.idx && st.idxTick === tick && st.idxGen === gen) return st.idx;
            var ts = Hyprland.toplevels.values, idx = {};
            for (var i = 0; i < ts.length; i++) {
                var a = String(ts[i].address || "").replace(/^0x/i, "").trim().toLowerCase();
                if (a && idx["0x" + a] === undefined) idx["0x" + a] = ts[i];     // (prefixed: no key can hit Object.prototype)
            }
            st.idx = idx; st.idxTick = tick; st.idxGen = gen;
            return idx;
        }
        function tlFor(addr) {
            var a = String(addr || "").replace(/^0x/i, "").trim().toLowerCase();
            if (!a || closingWins[a] === true) return null;
            var t = tlIndex()["0x" + a];
            if (!t) return null;
            var st = tlState, now = Date.now();
            var readyAt = st.ready[a];
            if (readyAt === undefined) {
                readyAt = Math.max(now + 220, st.last + 90);
                var nextReady = Object.assign({}, st.ready);
                nextReady[a] = readyAt;
                st.ready = nextReady;
                st.last = readyAt;
            }
            if (readyAt > now) {
                if (st.next === 0 || readyAt < st.next) { st.next = readyAt; Qt.callLater(tlArm); }
                return null;
            }
            return t.wayland;
        }
        // Fallback path (one hyprctl process per poll). Only while the fast path below is broken or has missed 3 reads in a row
        // (geoFallback), never next to it: the two used to alternate and the backdrops flapped between their answers.
        Timer {
            interval: sharedHub.geoHot ? 90 : (sharedHub.geoWarm ? 250 : 1000)
            repeat: true
            running: sharedHub.geoFallback
            triggeredOnStart: true
            onTriggered: sharedHub.requestGeo()
        }

        // Fast path: ask Hyprland over Quickshell's own IPC socket (no process spawns), so the glass follows windows every
        // ~16 ms while they open / move / resize and the backdrop is real-time. Falls back to the hyprctl poller above
        // when this Quickshell build can't provide the data.
        property bool ipcOk: false
        property bool ipcBroken: false
        property int ipcFailCount: 0
        readonly property int ipcRetryMs: Math.min(60000, 2000 * Math.pow(2, Math.min(Math.max(0, ipcFailCount - 1), 5)))
        property int monTick: 0
        property int ipcMiss: 0                 // IPC reads in a row that came back without data
        onIpcBrokenChanged: {
            if (ipcBroken) {
                ipcFailCount = Math.min(ipcFailCount + 1, 10);
                if (barWantsGeo || dockWantsGeo || decorWantsGeo || wmWantsGeo) ipcProbeT.restart();
            }
        }
        onIpcOkChanged: if (ipcOk) ipcFailCount = 0
        function ipcPoll(withMonitors) {
            var ts, ms, i, m, c, at, sz, mons = 0, wins = 0, moved = 0, retitled = 0;
            var st = geoSeen, geo = st.geo, decor = st.decor;
            geo.at = geo; geo.n = 0; decor.at = decor; decor.n = 0;
            try {
                ts = Hyprland.toplevels.values;
                ms = Hyprland.monitors.values;
                // compare the GEOMETRY only: a window retitling itself (a terminal, a browser tab, a player) is no
                // reason to wake the 60 Hz path — that kept it hot (and the main thread busy) the whole time
                for (i = 0; i < ms.length; i++) {
                    m = ms[i].lastIpcObject;
                    if (!m || m.name === undefined) continue;
                    mons++;
                    moved += geoPut(geo, m.name) + geoPut(geo, m.x) + geoPut(geo, m.y)
                           + geoPut(geo, m.width) + geoPut(geo, m.height) + geoPut(geo, m.scale)
                           + geoPut(geo, m.activeWorkspace ? m.activeWorkspace.id : 0)
                           + geoPut(geo, m.specialWorkspace ? m.specialWorkspace.name : "");
                }
                moved += geoPut(geo, "|");
                for (i = 0; i < ts.length; i++) {
                    c = ts[i].lastIpcObject;
                    if (!c || c.address === undefined) continue;
                    wins++; at = c.at; sz = c.size;
                    moved += geoPut(geo, c.address) + geoPut(geo, at ? at[0] : "") + geoPut(geo, at ? at[1] : "")
                           + geoPut(geo, sz ? sz[0] : "") + geoPut(geo, sz ? sz[1] : "")
                           + geoPut(geo, c.workspace ? c.workspace.id : 0) + geoPut(geo, c.monitor) + geoPut(geo, !!c.floating)
                           + geoPut(geo, c.fullscreen) + geoPut(geo, !!c.mapped) + geoPut(geo, !!c.hidden);
                    if (decorWantsGeo) retitled += geoPut(decor, c.address) + geoPut(decor, c.focusHistoryID) + geoPut(decor, c.title || "");
                }
                // the answer lands in lastIpcObject and is read on the next poll. Monitors only change on workspace / monitor events
                // (those refresh them right away, see onRawEvent): every 6th poll is plenty
                refreshGeo(withMonitors === true || (++monTick % 6) === 0);
            } catch (err) { st.tag = ""; ipcBroken = true; ipcOk = false; ipcRecovery = true; return; }
            if (moved > 0) st.tag = "";
            if (retitled > 0) st.decorDirty = true;
            // no answer (yet): keep the last good geometry (clearing it blanked every backdrop until the next read) and leave it to
            // the hyprctl fallback only after 3 misses in a row (geoFallback)
            if (mons === 0 || (ts.length > 0 && wins === 0)) { ipcOk = false; ipcMiss++; ipcRecovery = true; return; }
            ipcMiss = 0;
            ipcBroken = false;
            ipcOk = true;
            ipcRecovery = false;
            if (geoLast !== "" && geoLast === st.tag && geo.n === st.geoN) {
                if (decorWantsGeo && (st.decorDirty || decor.n !== st.decorN)) {
                    st.decorDirty = false; st.decorN = decor.n;
                    decorClients = ipcObjects(ts, "address");
                }
                return;
            }
            tlSeed();                             // only when the window list / layout changed: new windows always do
            geoChanged();
            st.geoN = geo.n; st.decorN = decor.n; st.decorDirty = false;
            geoLast = st.tag = "ipc" + (++st.seq);
            monData = ipcObjects(ms, "name");
            glassClients = ipcObjects(ts, "address");
        }
        // the next field of this poll: 1 if it differs from the poll before (a cell is only made for a field never seen so far)
        function geoPut(chain, v) {
            var cell = chain.at.next || geoCell(chain.at);
            chain.at = cell; chain.n++;
            if (cell.v === v) return 0;
            cell.v = v;
            return 1;
        }
        function geoCell(last) {
            last.next = { v: undefined, next: null };
            return last.next;
        }
        function ipcObjects(list, id) {
            var out = [], o;
            for (var i = 0; i < list.length; i++) { o = list[i].lastIpcObject; if (o && o[id] !== undefined) out.push(o); }
            return out;
        }
        // Re-read monitors + windows right now (the bar changed size, so every tiled window just moved) and keep re-reading for a moment
        // while Hyprland settles, even when nothing is polling at the time. Forgets the last fingerprint so the result is always applied.
        function kickGeo() {
            geoLast = ""; tlDebounce.restart();
            refreshGeo(true);
            kickPass = 0; kickT.restart();
        }
        property int kickPass: 0
        Timer {
            id: kickT; interval: 120; repeat: true
            onTriggered: {
                sharedHub.kickPass++;
                if (!sharedHub.ipcBroken) sharedHub.ipcPoll(true);
                if (sharedHub.geoFallback) sharedHub.requestGeo();      // (it forked hyprctl whenever IPC had not answered yet)
                if (sharedHub.kickPass >= 6) kickT.stop();
            }
        }
        Timer {
            // Re-probe Hyprland IPC with exponential backoff (2s -> 4s -> 8s -> 16s -> 32s -> 60s cap) after a transient error
            id: ipcProbeT
            interval: sharedHub.ipcRetryMs
            repeat: false
            running: (sharedHub.barWantsGeo || sharedHub.dockWantsGeo || sharedHub.decorWantsGeo || sharedHub.wmWantsGeo) && sharedHub.ipcBroken
            onTriggered: sharedHub.ipcBroken = false // main poll Timer (triggeredOnStart: true) immediately runs ipcPoll()
        }
        // While the Hyprland event stream is healthy the safety poll runs every 10 s (it only catches
        // changes nobody announced; events still trigger refreshGeo/geoFlush at once). During IPC failure / recovery
        // (ipcBroken or ipcRecovery after a miss) keep the fast 1 s probe so the shell recovers within a second.
        property bool ipcRecovery: false
        readonly property int ipcSafetyMs: 10000
        Timer {
            // 60 Hz while a window is dragged / resized, 4 Hz for 5 s after that, otherwise a 10 s safety check
            // (1 s while ipcBroken / recovering, see geoHot above; ipcSafetyMs keeps the idle rate in one place)
            interval: sharedHub.geoHot ? 16 : (sharedHub.geoWarm ? 250 : ((sharedHub.ipcBroken || sharedHub.ipcRecovery) ? 1000 : (sharedHub.ipcSafetyMs || 1000)))
            repeat: true
            running: (sharedHub.barWantsGeo || sharedHub.dockWantsGeo || sharedHub.decorWantsGeo || sharedHub.wmWantsGeo) && !sharedHub.ipcBroken
            triggeredOnStart: true
            onTriggered: sharedHub.ipcPoll()
            onRunningChanged: if (running) sharedHub.geoSettle()     // the first answer lands a few ms after the start read
        }

        // wallpaper the glass refracts (Noctalia settings.toml -> awww/swww/hyprpaper)
        Process {
            id: wpProc
            command: ["sh", "-c",
                ""
                + "out=\"\"\n"
                + "st=\"${XDG_STATE_HOME:-$HOME/.local/state}/noctalia\"; ns=\"${NOCTALIA_STATE_HOME:-/nonexistent}\"\n"
                + "for f in \"$ns/settings.toml\" \"$st/settings.toml\" \"$HOME/.config/noctalia/settings.toml\" \"$HOME/.config/noctalia/config.toml\"; do\n"
                + "  [ -f \"$f\" ] || continue\n"
                + "  out=\"$out$(awk '\n"
                + "    /^[ \\t]*\\[\\[/ { sec = \"\"; next }\n"
                + "    /^[ \\t]*\\[/ { sec = $0; gsub(/[\\[\\] \\t\"]/, \"\", sec); next }\n"
                + "    sec ~ /^wallpaper\\.(default|last|monitors\\..+)$/ && /^[ \\t]*path[ \\t]*=/ {\n"
                + "      v = $0; sub(/^[^=]*=[ \\t]*\"/, \"\", v); sub(/\".*$/, \"\", v); print sec \"\\t\" v\n"
                + "    }' \"$f\")\n"
                + "\"\n"
                + "done\n"
                + "have_ns=0; [ -n \"$(printf %s \"$out\" | tr -d ' \\t\\n')\" ] && have_ns=1\n"
                + "aq=\"\"; sq=\"\"; live=\"\"; p=\"\"\n"
                + "if [ \"$have_ns\" = 1 ]; then\n"
                + "  aq=$(awww query 2>/dev/null | sed -n 's/.*image: //p' | head -n1)\n"
                + "  [ -z \"$aq\" ] && sq=$(swww query 2>/dev/null | sed -n 's/.*image: //p' | head -n1)\n"
                + "  live=${aq:-$sq}\n"
                + "else\n"
                + "  sq=$(swww query 2>/dev/null | sed -n 's/.*image: //p' | head -n1)\n"
                + "  aq=$(awww query 2>/dev/null | sed -n 's/.*image: //p' | head -n1)\n"
                + "  p=${sq:-$aq}; live=${aq:-$sq}\n"
                + "  [ -z \"$p\" ] && p=$(hyprctl hyprpaper listactive 2>/dev/null | sed -n '1{ /^error:/d; s/.*= //; p; }')\n"
                + "  if [ -z \"$p\" ]; then f=\"$HOME/.config/hypr/hyprpaper.conf\"\n"
                + "    [ -f \"$f\" ] && p=$(grep -E '^[[:space:]]*(path|wallpaper)[[:space:]]*=' \"$f\" | head -n1 | sed -E 's/^[^=]*=[[:space:]]*//; s/^[^,\\/]*,//')\n"
                + "  fi\n"
                + "  p=$(printf %s \"$p\" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')\n"
                + "  [ -n \"$p\" ] && out=\"wallpaper.default$(printf '\\t')$p\"\n"
                + "fi\n"
                + "live=$(printf %s \"$live\" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')\n"
                + "if [ -n \"$live\" ]; then\n"
                + "  if [ -n \"$out\" ]; then out=$(printf '%s\\nwallpaper.live\\t%s' \"$out\" \"$live\"); else out=$(printf 'wallpaper.live\\t%s' \"$live\"); fi\n"
                + "fi\n"
                + "printf '%s' \"$out\"\n"
            ]
            stdout: StdioCollector {
                onStreamFinished: {
                    var m = {}, lines = text.split("\n");
                    for (var i = 0; i < lines.length; i++) {
                        var k = lines[i].indexOf("\t");
                        if (k <= 0) continue;
                        var key = lines[i].substring(0, k).trim(), val = lines[i].substring(k + 1).trim();
                        if (val !== "" && m[key] === undefined) m[key] = val;
                    }
                    // Only a real map change resets the retry budget: a steady non-empty map whose keys still leave
                    // wallpaperPath empty must not keep the 15 s full probe alive forever.
                    if (JSON.stringify(m) !== JSON.stringify(sharedHub.wallpaperMap)) {
                        sharedHub.wpAttempts = 0;
                        sharedHub.wallpaperMap = m;
                    }
                }
            }
        }

        Timer {
            id: wpRetryTimer
            interval: 15000
            repeat: true
            // Desktop and Mission Control also read the Dock's automatic wallpaper map.
            // Cap retries so a wallpaperless setup does not fork the full probe forever;
            // FileView watchers and wpKick still re-trigger on real changes.
            running: macBar.settingsReady && macDock.settingsReady
                && (sharedHub.barWantsWallpaper || sharedHub.dockWantsWallpaper || sharedHub.widgetsWantWallpaper)
                && (macBar.wallpaperPath === "" || macDock.wallpaperPath === "")
                && sharedHub.wpAttempts < 5
            triggeredOnStart: true
            onTriggered: { sharedHub.wpAttempts++; sharedHub.refreshWallpaper(); }
        }
    }

    // Overlays that fade themselves and stay mapped until their own fade has finished (OSD, window switcher, wallpaper
    // picker, clock alert): Hyprland's layer fade on map multiplies with the QML fade. Measured on a private stack with
    // Leon's animations: the wallpaper picker took 184-233 ms to settle instead of 101-117 ms, the OSD 215 ms instead of
    // 149-171 ms. Overlays without an animation of their own (Force Quit, Activity, Quick Look, polkit, Quick Note, capture
    // bar and thumbnail) keep Hyprland's fade, it is their only one.
    Scope {
        id: overlayNoAnim
        function register(force) {
            var rule = 'hl.layer_rule({ name = "macshell-overlay-noanim", match = { namespace = "^(macosd|macswitch|macwall|macshell-clock-alert)$" }, no_anim = true })';
            if (force) Quickshell.execDetached(["hyprctl", "eval", 'macshell_overlay_rule = ' + rule]);
            else if (sharedHub && sharedHub.queueBootLayerRule) sharedHub.queueBootLayerRule("macshell_overlay_rule", rule);
            else Quickshell.execDetached(["hyprctl", "eval", 'macshell_overlay_rule = macshell_overlay_rule or ' + rule]);
        }
        Component.onCompleted: register(false)
        Timer { id: overlayRuleReload; interval: 400; onTriggered: overlayNoAnim.register(true) }
        // configreloaded is dispatched by the central hub in sharedHub (overlayRuleReload stays here, above)
    }

    MacBar { id: macBar; hub: sharedHub }
    MacDock { id: macDock; hub: sharedHub; bar: macBar }
    // Every other module is loaded by URL, so startup compiles only the bar and the Dock. Modules with background work
    // (desktop, widgets, hot corners, window decor) load one per step after the first frame (moduleStage), the clock
    // when it has an alarm, timer or stopwatch to keep (clockState), the rest on their first call.
    // each one sets its file with setSource(Qt.resolvedUrl("<File>.qml"), { hub: sharedHub }) in Component.onCompleted
    component Module: Loader {
        active: false
    }
    // the module, loaded on first use; the Loader is synchronous, so the caller's call runs right away
    function mod(l) { l.active = true; return l.item; }
    // closing or stopping something that was never loaded must not compile it
    function loaded(l) { return l.item; }
    // Keep the desktop layer below widgets; desktop placement also reserves each widget's live footprint.
    Module { id: desktopL; Component.onCompleted: desktopL.setSource(Qt.resolvedUrl("Desktop.qml"), { hub: sharedHub }) }
    Module { id: widgetsL; Component.onCompleted: widgetsL.setSource(Qt.resolvedUrl("MacWidgets.qml"), { hub: sharedHub }) }
    // The Settings toggle governs the app; a manual components.json override wins when present.
    Module {
        id: clockL
        Component.onCompleted: clockL.setSource(Qt.resolvedUrl("ClockApp.qml"), { hub: sharedHub })
        onLoaded: { var c = shellRoot.mod(clockL); c.appEnabled = Qt.binding(function () { return c.manualOverride ? c.manualVal : macBar.clockAppEnabled; }); }
    }
    Module { id: decorL; Component.onCompleted: decorL.setSource(Qt.resolvedUrl("WindowDecor.qml"), { hub: sharedHub }) }
    Module { id: wmL; Component.onCompleted: wmL.setSource(Qt.resolvedUrl("WindowMgmt.qml"), { hub: sharedHub }) }
    Module {
        id: minimizeL
        Component.onCompleted: minimizeL.setSource(Qt.resolvedUrl("MinimizeFx.qml"), { hub: sharedHub })
        onLoaded: { var m = shellRoot.mod(minimizeL); m.effect = Qt.binding(function () { return macDock.minimizeEffect; }); m.speed = Qt.binding(function () { return macDock.minimizeSpeed; }); }
    }
    Module { id: aboutL; Component.onCompleted: aboutL.setSource(Qt.resolvedUrl("AboutApp.qml"), { hub: sharedHub }) }
    Module { id: mcL; Component.onCompleted: mcL.setSource(Qt.resolvedUrl("MissionControl.qml"), { hub: sharedHub }) }
    // Mission Control's window captures go a minute after it closes; the hub's stub loads it again on the next call
    Timer {
        id: mcIdleUnload
        interval: 60000
        running: { var m = shellRoot.loaded(mcL); return !!m && !m.shown; }
        onTriggered: { mcL.active = false; gc(); macBar.trimVram(); }
    }
    Module { id: quickLookL; Component.onCompleted: quickLookL.setSource(Qt.resolvedUrl("QuickLook.qml"), { hub: sharedHub }) }
    Module { id: captureL; Component.onCompleted: captureL.setSource(Qt.resolvedUrl("CaptureSuite.qml"), { hub: sharedHub }) }
    Module { id: dialogsL; Component.onCompleted: dialogsL.setSource(Qt.resolvedUrl("SystemDialogs.qml"), { hub: sharedHub }) }
    Module { id: writingL; Component.onCompleted: writingL.setSource(Qt.resolvedUrl("WritingTools.qml"), { hub: sharedHub }) }
    Module { id: polkitL; Component.onCompleted: polkitL.setSource(Qt.resolvedUrl("PolkitAuth.qml"), { hub: sharedHub }) }
    Module { id: ecoL; Component.onCompleted: ecoL.setSource(Qt.resolvedUrl("EcosystemApps.qml"), { hub: sharedHub }) }

    Component.onCompleted: {
        sharedHub.bar = macBar;
        sharedHub.dock = macDock;
        // read now instead of waiting for the event loop: both windows are built from the settings (about 40 ms sooner)
        macBar.loadSettingsNow();
        macDock.loadSettingsNow();
    }
    // the bar and the Dock show their first frame right after their settings load; 150 ms later the first module follows,
    // then one every 80 ms. A call that needs a module earlier loads it synchronously through mod().
    property int moduleStage: 0
    Timer {
        id: moduleStageT
        interval: shellRoot.moduleStage === 0 ? 150 : 80
        repeat: true
        running: macBar.settingsReady && macDock.settingsReady && shellRoot.moduleStage < 4
        onTriggered: { [desktopL, widgetsL, wmL, decorL][shellRoot.moduleStage++].active = true; if (shellRoot.moduleStage === 4) macDock.refreshMons(); }   // applies the saved displays
    }
    // clock.json says whether the clock has anything to keep: an enabled alarm, a running timer or stopwatch, a snooze or a ring;
    // then it loads one step after the staged modules
    property bool clockWanted: false
    Timer {
        id: clockStageT
        interval: 80
        running: shellRoot.clockWanted && shellRoot.moduleStage >= 4
        onTriggered: shellRoot.mod(clockL)
    }
    FileView {
        id: clockState
        path: Quickshell.env("HOME") + "/.config/macshell/clock.json"
        printErrors: false
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if ((o.alarms || []).some(function (a) { return a && a.on; }) || (o.timer && o.timer.state !== "idle")
                        || (o.sw && (o.sw.running || o.sw.acc > 0)) || (o.snoozes || []).length > 0 || o.ringing)
                    shellRoot.clockWanted = true;
            } catch (e) { }
        }
    }

    // The key binds in macshell.lua: hl.dsp.event("macshell <target> <function>"), the same calls as `qs ipc call` below
    // without starting a process for each key press.
    readonly property var keyActions: ({
        "settings toggle": () => macDock.togglePrefs("general"),
        "spotlight toggle": () => macBar.search(),
        "spotlight clipboard": () => macBar.spotOpen("clip"),
        "spotlight emoji": () => macBar.spotOpen("emoji"),
        "spotlight ask": () => macBar.spotOpen("ask"),
        "spotlight voice": () => macBar.spotVoice("toggle"),
        "spotlight voiceStart": () => macBar.spotVoice("start"),
        "spotlight voiceStop": () => macBar.spotVoice("stop"),
        "switcher next": () => macBar.swNext(1),
        "wallpapers toggle": () => macBar.wpToggle(),
        "writingtools toggle": () => shellRoot.mod(writingL).togglePanel(),
        "screenshot region": () => macBar.shotStart(),
        "menubar focus": () => macBar.menuFocusRequest(),
        "missioncontrol toggle": () => shellRoot.mod(mcL).toggleMission(""),
        "expose toggle": () => shellRoot.mod(mcL).toggleExpose("", ""),
        "desktop toggle": () => shellRoot.mod(wmL).toggleRevealDesktop("")
    })
    function keyAction(data) {
        var f = data.startsWith("macshell ") ? keyActions[data.slice(9)] : undefined;
        if (f) f();
    }

    // reopen settings even when both the Dock and the Menu Bar are disabled:
    //   qs -c MacShell ipc call settings open
    IpcHandler {
        target: "settings"
        function open(): void { macDock.openPrefs("general"); }
        function toggle(): void { macDock.togglePrefs("general"); }
        // qs -c MacShell ipc call settings pane wallpaper   (general, dock, menubar, appearance, wallpaper, behavior, apps, about)
        function pane(id: string): void { macDock.openPrefs(id); }
    }
    // qs -c MacShell ipc call clock open | tab alarms | stop | snooze
    IpcHandler {
        target: "clock"
        function open(): void { shellRoot.mod(clockL).open(); }
        function tab(name: string): void { shellRoot.mod(clockL).open(name); }
        function stop(): void { shellRoot.mod(clockL).stopRing(); }
        function snooze(): void { shellRoot.mod(clockL).snooze(); }
    }
    // qs -c MacShell ipc call transcribe toggle | start | stop | summary | open
    IpcHandler {
        target: "transcribe"
        function toggle(): void { macBar.txToggle(); }
        function start(): void { macBar.txStart(); }
        function stop(): void { macBar.txStop(); }
        function summary(): void { macBar.txSummarize(); }
        function open(): void { macBar.txOpen(); }
        // only the values the helper accepts: anything else is saved with the settings and makes every start fail
        function source(name: string): void { if (macBar.txState !== "recording" && (name === "mic" || name === "system")) macBar.txSource = name; }
        function mode(name: string): void { if (macBar.txState !== "recording" && (name === "note" || name === "dictation")) macBar.txMode = name; }
    }
    // qs -c MacShell ipc call about open | close | toggle      (the Apple menu's "About This Linux")
    IpcHandler {
        target: "about"
        function open(): void { shellRoot.mod(aboutL).open(); }
        function close(): void { var it = shellRoot.loaded(aboutL); if (it) it.close(); }
        function toggle(): void { shellRoot.mod(aboutL).toggle(); }
    }
    IpcHandler {
        target: "notifications"
        function open(): void { macBar.notifPopRequest(true); }
        function close(): void { macBar.notifPopRequest(false); }
        function clear(): void { macBar.notifClearAnimated(); }
        // the lock screen: a notification swiped away
        // (only an unread card lowers the badge: dismissing an already-read or unknown id left the badge one short)
        function dismiss(id: int): void {
            var wasUnread = sharedHub.notifWasUnread(macBar.notifSummaryRows(), macBar.notifUnread, id);
            macBar.notifDelete(id, false);
            if (wasUnread) macBar.notifUnread = Math.max(0, macBar.notifUnread - 1);
        }
    }
    // qs -c MacShell ipc call gaming toggle | on | off
    IpcHandler {
        target: "gaming"
        function toggle(): void { macBar.toggleGaming(); }
        function on(): void { if (macBar.gaming) macBar.gamingMode = true; else macBar.toggleGaming(); }
        function off(): void { if (macBar.gaming) macBar.toggleGaming(); }
    }
    // qs -c <config> ipc call glass captures false   (true to switch window previews back on)
    IpcHandler {
        target: "glass"
        function captures(on: bool): void { macDock.windowCapture = on; }
    }
    // qs -c MacShell ipc call hub toggle | open | close
    IpcHandler {
        target: "hub"
        function toggle(): void { macBar.hubPopRequest("toggle"); }
        function open(): void { macBar.hubPopRequest("open"); }
        function close(): void { macBar.hubPopRequest("close"); }
        function eq(open: bool): void { macBar.earbudsEqExpanded = open; }
    }
    // qs -c MacShell ipc call windecor toggle | on | off
    IpcHandler {
        target: "windecor"
        function toggle(): void { var d = shellRoot.mod(decorL); d.enabled = !d.enabled; }
        function on(): void { shellRoot.mod(decorL).enabled = true; }
        function off(): void { shellRoot.mod(decorL).enabled = false; }
    }
    // qs -c MacShell ipc call minimize active | restoreLast
    IpcHandler {
        target: "minimize"
        function active(): void { sharedHub.minimizeWindow(""); }
        function restoreLast(): void { sharedHub.restoreLastMinimized(); }
    }
    // qs -c MacShell ipc call missioncontrol toggle | open | close
    IpcHandler {
        target: "missioncontrol"
        function toggle(): void { shellRoot.mod(mcL).toggleMission(""); }
        function open(): void { shellRoot.mod(mcL).openMission(""); }
        function close(): void { var it = shellRoot.loaded(mcL); if (it) it.close(); }
    }
    // qs -c MacShell ipc call expose toggle | open | close | app <class>
    IpcHandler {
        target: "expose"
        function toggle(): void { shellRoot.mod(mcL).toggleExpose("", ""); }
        function open(): void { shellRoot.mod(mcL).openExpose("", ""); }
        function close(): void { var it = shellRoot.loaded(mcL); if (it) it.close(); }
        function app(name: string): void { shellRoot.mod(mcL).openExpose(name, ""); }
    }
    // qs -c MacShell ipc call stagemanager toggle | on | off
    IpcHandler {
        target: "stagemanager"
        function toggle(): void { var w = shellRoot.mod(wmL); w.stageManager = !w.stageManager; }
        function on(): void { shellRoot.mod(wmL).stageManager = true; }
        function off(): void { shellRoot.mod(wmL).stageManager = false; }
    }
    // qs -c MacShell ipc call tile apply <preset> | left | right | top | bottom | topLeft | topRight | bottomLeft | bottomRight | fill | center | restore | arrangeLeftRight
    IpcHandler {
        target: "tile"
        function apply(preset: string): void { shellRoot.mod(wmL).tileWindow(preset, ""); }
        function left(): void { shellRoot.mod(wmL).tileWindow("left", ""); }
        function right(): void { shellRoot.mod(wmL).tileWindow("right", ""); }
        function top(): void { shellRoot.mod(wmL).tileWindow("top", ""); }
        function bottom(): void { shellRoot.mod(wmL).tileWindow("bottom", ""); }
        function topLeft(): void { shellRoot.mod(wmL).tileWindow("top-left", ""); }
        function topRight(): void { shellRoot.mod(wmL).tileWindow("top-right", ""); }
        function bottomLeft(): void { shellRoot.mod(wmL).tileWindow("bottom-left", ""); }
        function bottomRight(): void { shellRoot.mod(wmL).tileWindow("bottom-right", ""); }
        function fill(): void { shellRoot.mod(wmL).tileWindow("fill", ""); }
        function center(): void { shellRoot.mod(wmL).tileWindow("center", ""); }
        function restore(): void { shellRoot.mod(wmL).restoreTiledWindow(""); }
        function arrangeLeftRight(): void { shellRoot.mod(wmL).arrangePair("left-right"); }
    }
    // qs -c MacShell ipc call desktop toggle | reveal | restore
    IpcHandler {
        target: "desktop"
        function toggle(): void { shellRoot.mod(wmL).toggleRevealDesktop(""); }
        function reveal(): void { shellRoot.mod(wmL).revealDesktop(""); }
        function restore(): void { shellRoot.mod(wmL).restoreDesktop(); }
    }
    // qs -c MacShell ipc call quicknote toggle | open | close
    IpcHandler {
        target: "quicknote"
        function toggle(): void { shellRoot.mod(wmL).toggleQuickNote(); }
        function open(): void { shellRoot.mod(wmL).openQuickNote(); }
        function close(): void { shellRoot.mod(wmL).closeQuickNote(); }
    }
    // qs -c MacShell ipc call focus toggle | on | off | set <id>
    IpcHandler {
        target: "focus"
        function toggle(): void { macBar.toggleDnd(); }
        function on(): void { macBar.setFocusMode("dnd", false); }
        function off(): void { macBar.setFocusMode("", false); }
        function set(id: string): void { macBar.setFocusMode(id, false); }
    }
    // qs -c MacShell ipc call menubar autohide <never|fullscreen|always> | resetOrder | focus (Ctrl+F2: menus by keyboard)
    IpcHandler {
        target: "menubar"
        function focus(): void { macBar.menuFocusRequest(); }
        function autohide(mode: string): void {
            if (["never", "fullscreen", "always"].indexOf(mode) >= 0) macBar.barAutoHide = mode;
        }
        function resetOrder(): void { macBar.barRightOrder = []; }
    }
    // qs -c MacShell ipc call dock position <bottom|left|right> | badge <app> <count> | addFolder <path> | unstick | reset
    IpcHandler {
        target: "dock"
        function position(pos: string): void {
            if (["bottom", "left", "right"].indexOf(pos) >= 0) macDock.dockPosition = pos;
        }
        function badge(app: string, count: int): void { macDock.setBadgeOverride(app, count); }
        function addFolder(path: string): void { macDock.addDockFolder(path, "fan"); }
        function unstick(): void { macDock.unstickDocks(); }
        function reset(): void { macDock.resetDockLatches(); }
    }
    // qs -c MacShell ipc call quicklook open <path> | toggle <path> | close
    IpcHandler {
        target: "quicklook"
        function open(path: string): void { shellRoot.mod(quickLookL).openPath(path); }
        function toggle(path: string): void { shellRoot.mod(quickLookL).togglePath(path); }
        function close(): void { var it = shellRoot.loaded(quickLookL); if (it) it.close(); }
    }
    // qs -c MacShell ipc call capture toolbar | markup <path> | closeMarkup | thumb <path> | dismissThumb
    IpcHandler {
        target: "capture"
        function toolbar(): void { shellRoot.mod(captureL).toggleToolbar(); }
        function markup(path: string): void { shellRoot.mod(captureL).openMarkup(path); }
        function closeMarkup(): void { var it = shellRoot.loaded(captureL); if (it) it.closeMarkup(); }
        function thumb(path: string): void { shellRoot.mod(captureL).showThumbnail(path); }
        function dismissThumb(): void { var it = shellRoot.loaded(captureL); if (it) it.dismissThumbnail(); }
    }
    // qs -c MacShell ipc call writingtools toggle | open | close | mode <id> | rerun
    IpcHandler {
        target: "writingtools"
        function toggle(): void { shellRoot.mod(writingL).togglePanel(); }
        function open(): void { shellRoot.mod(writingL).openPanel(); }
        function close(): void { var it = shellRoot.loaded(writingL); if (it) it.closePanel(); }
        function mode(id: string): void { shellRoot.mod(writingL).applyMode(id); }
        function rerun(): void { shellRoot.mod(writingL).startRewrite(); }
    }
    // qs -c MacShell ipc call forcequit toggle | open | close
    IpcHandler {
        target: "forcequit"
        function toggle(): void { shellRoot.mod(dialogsL).toggleForceQuit(); }
        function open(): void { shellRoot.mod(dialogsL).openForceQuit(); }
        function close(): void { var it = shellRoot.loaded(dialogsL); if (it) it.closeForceQuit(); }
    }
    // qs -c MacShell ipc call activity toggle | open | close
    IpcHandler {
        target: "activity"
        function toggle(): void { shellRoot.mod(dialogsL).toggleActivity(); }
        function open(): void { shellRoot.mod(dialogsL).openActivity(); }
        function close(): void { var it = shellRoot.loaded(dialogsL); if (it) it.closeActivity(); }
    }
    // qs -c MacShell ipc call polkit prompt <action-id> [msg] | close
    // Only the fixed action IDs in PolkitAuth.allowedActions are accepted; the IPC surface never takes a command line.
    IpcHandler {
        target: "polkit"
        function prompt(action: string, msg: string): void { shellRoot.mod(polkitL).promptAction(action, msg); }
        function close(): void { var it = shellRoot.loaded(polkitL); if (it) it.close(); }
    }
    // qs -c MacShell ipc call continuity toggle | open | close | share <path>
    IpcHandler {
        target: "continuity"
        function toggle(): void { shellRoot.mod(ecoL).toggleContinuity(); }
        function open(): void { shellRoot.mod(ecoL).openContinuity(); }
        function close(): void { var it = shellRoot.loaded(ecoL); if (it) it.closeContinuity(); }
        function share(path: string): void { shellRoot.mod(ecoL).shareFile(path); }
    }
    // qs -c MacShell ipc call timemachine toggle | open | close
    IpcHandler {
        target: "timemachine"
        function toggle(): void { shellRoot.mod(ecoL).toggleTimeMachine(); }
        function open(): void { shellRoot.mod(ecoL).openTimeMachine(); }
        function close(): void { var it = shellRoot.loaded(ecoL); if (it) it.closeTimeMachine(); }
    }
    // qs -c MacShell ipc call finder toggle | open <dir> | close
    IpcHandler {
        target: "finder"
        function toggle(): void { shellRoot.mod(ecoL).toggleFinder(""); }
        function open(dir: string): void { shellRoot.mod(ecoL).openFinder(dir); }
        function close(): void { var it = shellRoot.loaded(ecoL); if (it) it.closeFinder(); }
    }
}
