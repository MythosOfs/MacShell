import QtQuick
import "shared/FileUrl.js" as FileUrl
import Quickshell
import Quickshell.Wayland
import Quickshell.Hyprland
import Quickshell.Io
import "WindowMgmt.js" as WM
import "GlassWall.js" as GlassWall
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/BatchSplit.js" as BatchSplit

Scope {
    id: root
    property var hub: null
    // True when shell.qml's central pre-filtered Hyprland event hub is attached.
    readonly property bool hasHyprHub: !!(hub && hub.hyprRawEvent)
    readonly property var dock: hub ? hub.dock : null
    readonly property var bar: hub ? hub.bar : null
    readonly property var wm: hub ? hub.wm : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"

    property bool open: false
    property string mode: "mission"            // "mission" | "expose"
    property string exposeAppKey: ""           // normalized lowercase class/appId for App Exposé
    property string exposeAppLabel: ""
    property string targetScreen: ""           // focused screen name (empty = all screens show their own)
    property bool showAllSpaces: false         // Mission Control: current space vs all spaces
    property var pickedWs: ({})                // screen name -> workspace picked in Mission Control; unpicked screens show their own active one
    property var extraSpaces: []               // user-created empty workspace IDs while Mission Control is open
    property var extraSpaceMon: ({})           // workspace ID -> monitor name that created it
    property int selectedIdx: 0
    property int snapshotTick: 0               // forces refresh when windows move between spaces

    // Arrow keys move spatially to the nearest card in that direction (macOS behaviour), not just in list order.
    // dx/dy is the direction; cards carry their laid-out x/y/width/height.
    function spatialNext(cards, cur, dx, dy) {
        if (!cards || cards.length === 0) return 0;
        cur = Math.max(0, Math.min(cur, cards.length - 1));
        var c0 = cards[cur] || {};
        var cx = Number(c0.x || 0) + Number(c0.width || 0) / 2;
        var cy = Number(c0.y || 0) + Number(c0.height || 0) / 2;
        var best = -1, bestScore = Infinity;
        for (var i = 0; i < cards.length; i++) {
            if (i === cur) continue;
            var c = cards[i] || {};
            var x = Number(c.x || 0) + Number(c.width || 0) / 2;
            var y = Number(c.y || 0) + Number(c.height || 0) / 2;
            var vx = x - cx, vy = y - cy;
            var primary = dx ? vx * dx : vy * dy;
            if (primary <= 1) continue;               // not in that direction
            var cross = dx ? Math.abs(vy) : Math.abs(vx);
            var score = primary + cross * 2;          // stay on the same row/column where possible
            if (score < bestScore) { bestScore = score; best = i; }
        }
        return best < 0 ? cur : best;
    }

    // Open/close morph: 0 = every snapshot sits on its real window, 1 = Mission Control layout. Driven by a spring (WM.springStep) so
    // SUPER+Up mid-way reverses from where it is. The overlay stays loaded while progress > 0, i.e. through the close animation.
    property real progress: 0
    property real progressVel: 0
    property bool armed: false                 // snapshots (or the wait for them) are done: start moving
    property var readyScreens: ({})
    property var closeTarget: null             // { addr, ws } the close lands on: those windows fly home, the rest fade
    property var goneAddrs: ({})               // windows closed from the overview fade out instead of flying home
    property var staleWs: ({})                 // workspace names ("*" = all) whose windows may have changed under the frozen cards: those fade at once
    // landing only on fresh geometry: every window event gets a number, dirtyWs keeps the last one per workspace it may have changed, geoSeq the
    // number current when the read behind `geo` began. A scope dirty after geoSeq is unverified (WindowMgmt.js mcEventScopes)
    property int evSeq: 0
    property int geoSeq: 0
    property var dirtyWs: ({})
    property var geoQ: []                      // event number at the start of each running read, in order
    // Capture drain: when the close flight reaches 0 the overlay stays loaded 400 ms more, see-through and with every card capture quiet
    // (tl -> null), so each SafeCapture's grace releases its source before its delegate is destroyed (a card capture destroyed with a
    // frame in flight is another way the shell gets disconnected; the Dock does the same with backdropDraining)
    property bool captureDrain: false
    Timer { id: drainT; interval: 400; onTriggered: root.captureDrain = false }
    // Warm hold: after the drain the loaded overlay (and with it the decoded wallpaper pixmaps) is kept for a
    // while, invisible and with its captures quiet, so a quick reopen does not decode the wallpaper again.
    // Costs no GPU work while held (the surface is unmapped); the decoded pixmaps stay in RAM/PSS.
    property bool warmHold: false
    readonly property int warmMs: 15000
    Timer { id: warmT; interval: root.warmMs; onTriggered: root.warmHold = false }
    // when the drain began: the delegates may only be destroyed a capture grace (SafeCapture graceMs) after it
    property real drainStartT: 0
    // Captures stay off from the drain until the next open has laid out its own cards: the kept cards of a warm hold may be more than the
    // fresh read needs, and a surplus one destroyed with its first frame in flight takes the Wayland connection down
    property bool capQuiet: false
    function wakeCaptures() { if (open && (geo !== null || armed)) capQuiet = false; }
    onGeoChanged: Qt.callLater(wakeCaptures)     // after the binding pass that lays the cards out
    function startDrain() {
        captureDrain = true;
        capQuiet = true;
        warmHold = true;
        warmT.restart();
        drainStartT = Date.now();
        drainT.restart();
        if (capLog) console.log("[mc] drain t=" + drainStartT);     // the E2E times its drain checks on this
    }
    // an open during the drain is a fresh open (unload now), not a turn from the old geometry — except that unloading
    // sooner than a capture grace (graceMs) after the drain began would destroy delegates whose sources SafeCapture has
    // not released yet: a reopen inside that window waits the rest out first (the overlay is invisible either way), then
    // opens fresh. A close cancels it — and drainT keeps running, so the overlay can never stay loaded on captureDrain.
    property var reopenAfter: null
    property string reopenKey: ""     // what waits there ("mission", "expose:<app>"): toggling the same again takes it back
    Timer { id: reopenT; onTriggered: { var f = root.reopenAfter; root.reopenAfter = null; if (f) f(); } }
    function openWithDrainGrace(key, f) {
        if (!captureDrain) return false;
        var rem = 250 - (Date.now() - drainStartT);
        if (rem <= 0) return false;
        reopenAfter = f;
        reopenKey = key;
        reopenT.interval = rem;
        reopenT.restart();
        return true;
    }
    function endDrain() { drainT.stop(); captureDrain = false; warmHold = false; warmT.stop(); }
    readonly property bool shown: open || progress > 0 || captureDrain || warmHold
    readonly property real target: open && armed ? 1 : 0
    // MACSHELL_CAPLOG=1: "[mc] ..." lines the E2E reads (t = epoch ms)
    readonly property bool capLog: Quickshell.env("MACSHELL_CAPLOG") === "1"
    property int closeSeq: 0
    property int dragResetSeq: 0
    onOpenChanged: if (!open) dragResetSeq++
    property int pendingCaps: 0                // E2E only: card captures attached without a picture yet (a frame in flight)
    onArmedChanged: { Qt.callLater(wakeCaptures); if (armed && capLog) console.log("[mc] armed"); }     // the E2E syncs its mid-flight toggles on this
    // E2E preview latency: "[mc] pics" once every screen's cards all show their window's picture, "[mc] landed" when the open morph ends
    property var picScreens: ({})
    property bool picsLogged: false
    property bool landLogged: false
    function screenPics(name, r) {
        if (!capLog || picsLogged || !open) return;
        var m = Object.assign({}, picScreens);
        m[name] = r;
        picScreens = m;
        var n = 0;
        for (var k in m) if (m[k]) n++;
        if (n >= Quickshell.screens.length) { picsLogged = true; console.log("[mc] pics t=" + Date.now()); }
    }
    FrameAnimation {
        running: root.shown && (root.progress !== root.target || root.progressVel !== 0)
        onTriggered: {
            // macOS 27 "smoother" Mission Control: opening rides a slightly softer spring (response ~0.37 s) than closing (~0.11 s, stopped at 2 % of the way: the unmapping waits for it)
            var s = WM.springStep(root.progress, root.progressVel, root.target, Math.min(0.05, Math.max(0, frameTime)), root.target > 0 ? 17 : 55, root.target > 0 ? 0 : 0.02);
            root.progressVel = s.v;
            if (!root.open && s.x <= 0 && !root.captureDrain) root.startDrain();     // before progress 0 unloads
            root.progress = s.x;
        }
    }
    // start once every screen is ready, or 300 ms after the last new snapshot (a stuck one then joins mid-flight), at the latest after 1.5 s.
    // A fixed 300 ms from the keypress could never be met: the capture gate alone staggers the contexts 45 ms apart, so every open with a
    // few windows fell back. The 300 ms count from the first snapshot: before it, the first frames are still on their way
    Timer { id: armT; interval: 300; onTriggered: root.armed = true }
    Timer { id: armCap; interval: 1500; onTriggered: root.armed = true }
    // E2E fault injection (tests/e2e): MACSHELL_E2E_LATECAP=<class> holds that window's snapshot back 2 s on the first open that shows it,
    // so the flight starts without it (armCap) and the picture lands late
    property string lateCap: Quickshell.env("MACSHELL_E2E_LATECAP") || ""
    property bool lateHit: false
    Timer { id: lateT; interval: 2000; onTriggered: if (root.lateHit) root.lateCap = "" }
    // a screen can fall back out of ready (its windows changed before the start): only what will really fly counts
    function screenReady(name, r) {
        if (armed || !open) return;
        var m = Object.assign({}, readyScreens);
        m[name] = r;
        readyScreens = m;
        // after the binding pass: `ready` can turn true on the new read before the cards are laid out from it, and arming freezes them
        Qt.callLater(armIfReady);
    }
    function armIfReady() {
        if (armed || !open) return;
        for (var i = 0; i < Quickshell.screens.length; i++) if (!readyScreens[Quickshell.screens[i].name]) return;
        armed = true;
    }
    // the screen holding the keyboard was unplugged: without a new one Esc would reach nobody
    function followScreens() {
        if (!open) return;
        var focused = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "", next = "";
        for (var i = 0; i < Quickshell.screens.length; i++) {
            var name = Quickshell.screens[i].name;
            if (name === targetScreen) { next = name; break; }
            if (next === "" || name === focused) next = name;
        }
        if (next === "") { close(); return; }
        if (targetScreen !== "") targetScreen = next;
        Qt.callLater(armIfReady);     // the one it waited for may be the one that left
    }
    Connections {
        target: Quickshell
        function onScreensChanged() { root.followScreens(); }
    }
    // the flight lands on closeTarget until it is back in the overview, also when SUPER+Up turns it round mid-way
    onProgressChanged: if (progress >= 1) { if (capLog && !landLogged) { landLogged = true; console.log("[mc] landed t=" + Date.now()); } if (closeTarget) closeTarget = null; if (Object.keys(staleWs).length) staleWs = ({}); }

    // monitors + windows read together in one hyprctl batch, on open and on every window event while shown: the morph starts from where
    // the windows are now, never from a cache another component polls on its own schedule
    property var geo: null
    property string geoText: ""
    property bool geoAgain: false
    property bool geoBatchBroken: false
    property bool geoProcGot: false
    property bool geoLegacyGot: false
    property int geoProcSeq: -1
    property int geoLegacySeq: -1
    function geoRunning() { return geoProc.running || geoProcLegacy.running; }
    function geoFinish() { if (!geoRunning() && geoAgain) { geoAgain = false; geoRead(); } }
    Process {
        id: geoProc
        command: ["hyprctl", "--batch", "j/monitors; j/clients"]
        stdout: StdioCollector {
            onStreamFinished: {
                root.geoProcGot = true;
                var s = root.geoQ.shift();
                if (s === undefined && root.geoProcSeq >= 0) { s = root.geoProcSeq; root.geoProcSeq = -1; }
                if (root.geo && text === root.geoText) {
                    if (s !== undefined) root.geoSeq = s;     // unchanged text is fresh all the same
                    return;     // unchanged: keep the cards (a new array rebuilds every card and its capture)
                }
                var pair = BatchSplit.split(text);
                if (!pair || !Array.isArray(pair[0]) || !Array.isArray(pair[1])) {
                    root.geoBatchBroken = true;
                    if (root.geoRunning()) root.geoAgain = true;
                    else root.geoRead();
                    return;
                }
                if (s !== undefined) root.geoSeq = s;
                root.geoText = text;
                root.geo = { mons: pair[0], clients: pair[1] };
            }
        }
        onRunningChanged: {
            if (running) {
                root.geoProcGot = false;
                root.geoProcSeq = root.geoQ.length > 0 ? root.geoQ[0] : root.evSeq;
            } else {
                // failed start or exit without onStreamFinished must still drain geoQ so geoSeq stays aligned.
                if (!root.geoProcGot && root.geoQ.length > 0) root.geoQ.shift();
                root.geoFinish();
            }
        }
    }
    // Older hyprctl builds / unexpected output: one shell with two queries still yields valid JSON, so geometry never goes stale.
    Process {
        id: geoProcLegacy
        command: ["sh", "-c", "printf '{\"m\":'; hyprctl -j monitors; printf ',\"c\":'; hyprctl -j clients; printf '}'"]
        stdout: StdioCollector {
            onStreamFinished: {
                root.geoLegacyGot = true;
                var s = root.geoQ.shift();
                if (s === undefined && root.geoLegacySeq >= 0) { s = root.geoLegacySeq; root.geoLegacySeq = -1; }
                if (root.geo && text === root.geoText) {
                    if (s !== undefined) root.geoSeq = s;
                    return;
                }
                try {
                    var o = JSON.parse(text);
                    if (o && Array.isArray(o.m) && Array.isArray(o.c)) {
                        if (s !== undefined) root.geoSeq = s;
                        root.geoText = text;
                        root.geo = { mons: o.m, clients: o.c };
                    }
                } catch (err) { }
            }
        }
        onRunningChanged: {
            if (running) {
                root.geoLegacyGot = false;
                root.geoLegacySeq = root.geoQ.length > 0 ? root.geoQ[0] : root.evSeq;
            } else {
                if (!root.geoLegacyGot && root.geoQ.length > 0) root.geoQ.shift();
                root.geoFinish();
            }
        }
    }
    function geoRead() {
        geoQ.push(evSeq);
        if (geoBatchBroken) geoProcLegacy.running = true;
        else geoProc.running = true;
    }
    // registered at start, like the Dock's settings rule: Hyprland's layer fade would show the real windows through the snapshots
    function registerLayerRule(force) {
        var rule = 'hl.layer_rule({ name = "macshell-mc-noanim", match = { namespace = "^macmc$" }, no_anim = true })';
        Quickshell.execDetached(["hyprctl", "eval", force ? ('macshell_mc_rule = ' + rule) : ('macshell_mc_rule = macshell_mc_rule or ' + rule)]);
    }
    Component.onCompleted: registerLayerRule(false)
    Timer { id: ruleReload; interval: 400; onTriggered: root.registerLayerRule(true) }
    // Attach to shell.qml's pre-filtered hub so screencast* events never wake MissionControl in idle.
    function handleConfigReloadEvent(en) {
        if (en === "configreloaded") ruleReload.restart();
    }
    // One sharedHub listener for both configreloaded and window events (window events only while shown/!warmHold)
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) {
            root.handleConfigReloadEvent(name);
            if (root.shown && !root.warmHold) root.handleWindowEvent(name, data);
        }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) {
            if (!event || event.name === "screencast" || event.name === "screencastv2") return;
            root.handleConfigReloadEvent(event.name);
            if (root.shown && !root.warmHold) root.handleWindowEvent(event.name, event.data);
        }
    }

    // Deferred Hyprland focus/workspace switch after closing the exclusive-focus overlay
    property var pendingAction: null
    Timer {
        id: pendingT
        interval: Number(Quickshell.env("MACSHELL_E2E_PICKMS")) || 55     // E2E: a wider window, so s4 turns round before the switch on a slow headless frame clock
        onTriggered: {
            var a = root.pendingAction;
            root.pendingAction = null;
            if (!a) return;
            if (a.restore) {
                if (root.hub && root.hub.restoreWindow) root.hub.restoreWindow(a.addr);
                return;
            }
            var lua = "";
            if (a.ws > 0 && a.mon) lua += 'hl.dispatch(hl.dsp.focus({ monitor = ' + JSON.stringify(String(a.mon)) + ' })); ';
            if (a.ws > 0) lua += 'hl.dispatch(hl.dsp.focus({ workspace = "' + a.ws + '" })); ';
            if (a.ws > 0 && a.mon) lua += 'hl.dispatch(hl.dsp.workspace.move({ workspace = "' + a.ws + '", monitor = ' + JSON.stringify(String(a.mon)) + ' })); ';
            if (a.addr && a.addr !== "") {
                lua += 'hl.dispatch(hl.dsp.focus({ window = "address:' + a.addr + '" })); ';
                lua += 'hl.dispatch(hl.dsp.window.bring_to_top())';
            }
            if (lua !== "") Quickshell.execDetached(["hyprctl", "eval", lua]);
        }
    }

    function refreshNow() {
        // bundle monitor+toplevel refreshes through hub.refreshGeo() when available.
        if (hub && hub.refreshGeo) hub.refreshGeo(true);
        else try { Hyprland.refreshMonitors(); Hyprland.refreshToplevels(); } catch (err) { }
        if (geoRunning()) geoAgain = true;
        else geoRead();
        snapshotTick++;
    }

    // while the overlay is still up (closing, or switching mode) the morph carries on from where it is
    function startOpen() {
        pendingT.stop();
        pendingAction = null;
        if (shown) return;
        armed = false;
        readyScreens = ({});
        closeTarget = null;
        goneAddrs = ({});
        staleWs = ({});
        dirtyWs = ({});
        pendingCaps = 0;
        picScreens = ({});
        picsLogged = false;
        landLogged = false;
        geo = null;
        progress = 0;
        progressVel = 0;
        armT.stop();
        armCap.restart();
        if (lateCap !== "") lateT.restart();
    }

    // A reopen inside the warm hold: the overlay is still loaded with its cards, captures and the decoded
    // wallpaper. Fly it back in instead of rebuilding (a rebuild would drop the pixmaps and decode again).
    // open is set before endDrain so the Loader never sees shown false and unloads in between.
    function tryWarmReopen() {
        if (open || !warmHold) return false;
        open = true;
        // start from the fresh read like a cold open: the kept cards and landing place are those of the last close
        armed = false;
        readyScreens = ({});
        closeTarget = null;
        goneAddrs = ({});
        staleWs = ({});
        dirtyWs = ({});
        geo = null;
        endDrain();
        armT.running = false;
        armCap.restart();
        refreshNow();
        return true;
    }

    function openMission(screenName) {
        if (openWithDrainGrace("mission", function () { openMission(screenName); })) return;
        if (mode === "mission" && tryWarmReopen()) {     // quick reopen: keep the loaded overlay, only reset what an open resets
            showAllSpaces = false; extraSpaces = []; extraSpaceMon = ({}); selectedIdx = 0; pickedWs = ({});
            var monw = resolveMonitor(screenName);
            targetScreen = monw ? monw.name : String(screenName || "");
            return;
        }
        endDrain();
        if (!open && shown && mode === "mission") {     // SUPER+Up mid-close: reverse, keep what is on screen
            if (capLog) console.log("[mc] turn " + progress.toFixed(2) + " t=" + Date.now());     // the E2E checks how far it flew
            startOpen(); open = true; return;
        }
        if (wm && wm.desktopRevealed) wm.restoreDesktop();
        startOpen();
        refreshNow();
        mode = "mission";
        exposeAppKey = "";
        exposeAppLabel = "";
        showAllSpaces = false;
        extraSpaces = [];
        extraSpaceMon = ({});
        selectedIdx = 0;
        pickedWs = ({});
        var mon = resolveMonitor(screenName);
        targetScreen = mon ? mon.name : String(screenName || "");
        open = true;
    }

    function openExpose(appIdOrClass, screenName) {
        if (openWithDrainGrace("expose:" + String(appIdOrClass || "").trim().toLowerCase(), function () { openExpose(appIdOrClass, screenName); })) return;
        if (mode === "expose" && tryWarmReopen()) {
            var keyw = String(appIdOrClass || "").trim().toLowerCase().replace(/\.desktop$/, "");
            if (keyw !== "") {
                exposeAppKey = keyw; exposeAppLabel = wm ? wm.appNameForClass(keyw) : keyw; selectedIdx = 0;
                var mone = resolveMonitor(screenName);     // may be another screen than last time, or that one is gone
                targetScreen = mone ? mone.name : String(screenName || "");
                return;
            }
        }
        endDrain();
        if (wm && wm.desktopRevealed) wm.restoreDesktop();
        startOpen();
        refreshNow();
        var key = String(appIdOrClass || "").trim().toLowerCase().replace(/\.desktop$/, "");
        if (key === "") {
            var focused = wm ? wm.focusedClient("") : null;
            if (focused) key = String(focused["class"] || focused.initialClass || "").toLowerCase();
        }
        if (key === "") {
            openMission(screenName);
            return;
        }
        mode = "expose";
        exposeAppKey = key;
        exposeAppLabel = wm ? wm.appNameForClass(key) : key;
        selectedIdx = 0;
        var mon = resolveMonitor(screenName);
        targetScreen = mon ? mon.name : String(screenName || "");
        open = true;
    }

    function close() {
        closeSeq++;
        if (capLog) console.log("[mc] close #" + closeSeq + " p=" + progress.toFixed(3) + " pending=" + pendingCaps + " t=" + Date.now());     // before open=false unloads
        reopenT.stop();
        reopenAfter = null;
        if (shown) {
            staleWs = Object.assign({}, staleWs, WM.mcStaleSince(dirtyWs, geoSeq));     // events the last read began before: unverified
            // a close before the flight ever started (progress 0, spring at rest — armed or not) would unload at once and
            // destroy delegates with attached, pictureless captures; no FrameAnimation iteration will begin the drain, so
            // it begins here
            if (!captureDrain && progress <= 0 && progressVel === 0) startDrain();
        }
        open = false;
        extraSpaces = [];
        if (shown) refreshNow();     // the flight home starts from what the windows are now (a resize sends no event)
    }

    function toggleMission(screenName) {
        if (reopenAfter ? reopenKey === "mission" : open && mode === "mission") close();
        else openMission(screenName);
    }

    function toggleExpose(appIdOrClass, screenName) {
        var key = String(appIdOrClass || "").trim().toLowerCase();
        if (reopenAfter ? reopenKey === "expose:" + key || (key === "" && reopenKey.startsWith("expose:"))
                        : open && mode === "expose" && (key === "" || key === exposeAppKey)) close();
        else openExpose(appIdOrClass, screenName);
    }

    function pickWs(screenName, wsId) {
        var m = Object.assign({}, pickedWs);
        m[screenName] = wsId;
        pickedWs = m;
    }

    function resolveMonitor(screenName) {
        // the shared monitor list is only polled while something needs window geometry; the focused monitor is event-driven
        if (!screenName && Hyprland.focusedMonitor) screenName = Hyprland.focusedMonitor.name;
        var gm = geo ? geo.mons : [];
        for (var g = 0; g < gm.length; g++) if (gm[g].name === screenName) return gm[g];
        if (wm && wm.monitorFor) return wm.monitorFor(screenName || "");
        var hms = Hyprland.monitors.values;
        for (var i = 0; i < hms.length; i++) {
            var m = hms[i].lastIpcObject;
            if (m && screenName && m.name === screenName) return m;
        }
        return null;
    }

    function wsNameOf(addr) {
        var cs = geo ? geo.clients : [], a = WM.normAddr(addr);
        for (var i = 0; i < cs.length; i++) if (WM.normAddr(cs[i].address) === a && cs[i].workspace) return String(cs[i].workspace.name || cs[i].workspace.id);
        return "";
    }

    function allClients() {
        if (geo) return geo.clients;
        var _t = snapshotTick;
        if (wm && wm.liveClients) return wm.liveClients();
        var out = [], ts = Hyprland.toplevels.values;
        for (var i = 0; i < ts.length; i++) {
            var o = ts[i].lastIpcObject;
            if (o && o.address !== undefined) out.push(o);
        }
        return out;
    }

    function wallpaperUrlFor(screenName, width) {
        if (dock && dock.wallpaperFor && dock.fileUrl) {
            var p = dock.wallpaperFor(screenName);
            return p ? dock.fileUrl(GlassWall.file(hub, p, width)) : "";
        }
        return "";
    }

    function iconFor(cls) { return wm ? wm.iconForClass(cls) : ""; }
    function appNameFor(cls) { return wm ? wm.appNameForClass(cls) : String(cls || ""); }
    // App Exposé can be opened from a desktop-entry id (Dock/Spotlight) while the windows carry a different WM class /
    // StartupWMClass (Flatpak, Snap, Nextcloud/Steam shortcuts). Match either the class itself or the same desktop entry.
    function exposeClassMatches(cls, initial) {
        var key = String(root.exposeAppKey || "").trim().toLowerCase().replace(/\.desktop$/, "");
        if (key === "") return false;
        var a = String(cls || "").toLowerCase(), b = String(initial || "").toLowerCase();
        if (a === key || b === key) return true;
        if (!root.dock || !root.dock.lookup) return false;
        var target = null;
        try { target = root.dock.lookup(key); } catch (err) { target = null; }
        if (!target) return false;
        var tid = String(target.id || "").toLowerCase().replace(/\.desktop$/, "");
        if (tid === "") return false;
        var cands = [a, b];
        for (var i = 0; i < cands.length; i++) {
            if (!cands[i]) continue;
            var hit = null;
            try { hit = root.dock.lookup(cands[i]); } catch (err2) { hit = null; }
            if (hit && String(hit.id || "").toLowerCase().replace(/\.desktop$/, "") === tid) return true;
        }
        return false;
    }

    function focusWindowAndClose(addr, wsId, minimized) {
        pendingAction = { addr: WM.normAddr(addr), ws: wsId || 0, restore: !!minimized };
        closeTarget = { addr: pendingAction.addr, ws: pendingAction.ws };
        close();
        pendingT.restart();
    }

    function switchWorkspaceAndClose(wsId, screenName) {
        if (!wsId || wsId <= 0) { close(); return; }
        var targetMon = screenName || extraSpaceMon[wsId] || "";
        pendingAction = { addr: "", ws: wsId, mon: targetMon, restore: false };
        closeTarget = { addr: "", ws: wsId };
        close();
        pendingT.restart();
    }

    function moveWindowToWorkspace(addr, wsId, targetMon) {
        var norm = WM.normAddr(addr);
        if (!norm || !wsId || wsId <= 0) return;
        Hyprland.dispatch('hl.dsp.window.move({ workspace = "' + wsId + '", follow = false, window = "address:' + norm + '" })');
        if (targetMon) {
            Hyprland.dispatch('hl.dsp.workspace.move({ workspace = "' + wsId + '", monitor = ' + JSON.stringify(String(targetMon)) + ' })');
        }
        refreshDelayed.restart();
    }

    function closeWindowFromOverview(addr) {
        var norm = WM.normAddr(addr);
        if (!norm) return;
        var g = Object.assign({}, goneAddrs);
        g[norm] = true;
        goneAddrs = g;
        var go = function () {
            Hyprland.dispatch('hl.dsp.window.close({ window = "address:' + norm + '" })');
            refreshDelayed.restart();
        };
        if (hub && hub.closeQuietly) hub.closeQuietly(go);
        else go();
    }

    // collect workspace IDs across all monitors so "+" never steals another monitor's workspace.
    function allWorkspaceIds() {
        var ids = extraSpaces.slice();
        var cs = allClients();
        for (var i = 0; i < cs.length; i++) {
            var wid = cs[i] && cs[i].workspace ? Number(cs[i].workspace.id) : 0;
            if (wid > 0) ids.push(wid);
        }
        try {
            var hws = (Hyprland.workspaces && Hyprland.workspaces.values) ? Hyprland.workspaces.values : [];
            for (var j = 0; j < hws.length; j++) {
                var hwid = hws[j] ? Number(hws[j].id) : 0;
                if (hwid > 0) ids.push(hwid);
            }
        } catch (err) { }
        var ms = geo ? geo.mons : [];
        for (var k = 0; k < ms.length; k++) {
            var mwid = ms[k] && ms[k].activeWorkspace ? Number(ms[k].activeWorkspace.id) : 0;
            if (mwid > 0) ids.push(mwid);
        }
        return ids;
    }

    function createWorkspace(spaces, screenName) {
        var m = {};
        var nextId = WM.nextFreeWorkspaceId(spaces, allWorkspaceIds());
        if (extraSpaces.indexOf(nextId) < 0) extraSpaces = extraSpaces.concat([nextId]);
        if (screenName) {
            for (var ek in extraSpaceMon) m[ek] = extraSpaceMon[ek];
            m[nextId] = screenName;
            extraSpaceMon = m;
        }
        return nextId;
    }

    // returns the workspace the removed one's windows went to (0 = nothing removed)
    function removeWorkspace(wsId, spaces) {
        if (!spaces || spaces.length <= 1) return 0;
        var fallback = spaces[0].id === wsId ? spaces[1].id : spaces[0].id;
        var cs = allClients();
        for (var i = 0; i < cs.length; i++) {
            var c = cs[i];
            if (c && c.workspace && c.workspace.id === wsId) {
                var na = WM.normAddr(c.address);
                if (na) Hyprland.dispatch('hl.dsp.window.move({ workspace = "' + fallback + '", follow = false, window = "address:' + na + '" })');
            }
        }
        extraSpaces = extraSpaces.filter(function (id) { return id !== wsId; });
        refreshDelayed.restart();
        return fallback;
    }

    Timer {
        id: refreshDelayed
        interval: 120
        onTriggered: root.refreshNow()
    }

    // The window-event body moved into a function so both the hub signal and the Hyprland fallback
    // can call it. Prefer the shell's pre-filtered hub over a second listener on Hyprland.rawEvent, so
    // Mission Control is not woken by our own `screencast` / `screencastv2` previews (the hub drops them).
    function handleWindowEvent(name, data) {
        var en = String(name === undefined || name === null ? "" : name);
        if (["openwindow", "closewindow", "movewindow", "movewindowv2", "workspace", "workspacev2", "fullscreen", "changefloatingmode",
             "moveworkspace", "moveworkspacev2", "monitoradded", "monitoraddedv2", "monitorremoved", "monitorremovedv2"].indexOf(en) < 0) return;
        var sc = WM.mcEventScopes(en, data, root.wsNameOf);
        root.evSeq++;
        if (sc.length) root.dirtyWs = WM.mcMark(root.dirtyWs, sc, root.evSeq);
        if (root.capLog) console.log("[mc] event " + en + " p=" + root.progress.toFixed(3) + " t=" + Date.now());
        if (!root.armed || (root.open && root.progress >= 1)) { refreshDelayed.restart(); return; }
        // the cards fly frozen: a window that may have changed fades its workspace's cards now, not after the re-read
        if (sc.length) root.staleWs = WM.mcMark(root.staleWs, sc, true);
        root.refreshNow();
    }

    // The whole overlay (windows, captures) exists only while Mission Control / App Exposé is shown
    Loader {
        id: overlayLoader
        active: root.shown
        onActiveChanged: if (!active && root.capLog) console.log("[mc] unload #" + root.closeSeq + " pending=" + root.pendingCaps + " t=" + Date.now())
        sourceComponent: Variants {
            model: Quickshell.screens
            PanelWindow {
                id: mcWin
                required property var modelData
                screen: modelData
                // read once: a binding that runs again while an unplugged monitor's window is torn down must not touch the dead screen
                readonly property string scrName: modelData ? modelData.name : ""
                // during the drain the surface is unmapped, not just drawn see-through: an invisible layer surface still
                // covers its output's input region, so every click in the 400 ms after a close would land on it and go
                // nowhere. Unmapping hands the clicks back to the desktop at once; the delegates it drains stay loaded.
                visible: !root.captureDrain && !root.warmHold
                anchors { top: true; bottom: true; left: true; right: true }
                exclusionMode: ExclusionMode.Ignore
                color: "transparent"
                WlrLayershell.namespace: "macmc"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: root.open && (root.targetScreen === "" || mcWin.scrName === root.targetScreen)
                                              ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

                readonly property var mon: root.resolveMonitor(mcWin.scrName)
                readonly property int activeWsId: (mon && mon.activeWorkspace && mon.activeWorkspace.id > 0) ? mon.activeWorkspace.id : 1
                readonly property int viewWsId: WM.missionWorkspace(root.pickedWs, mcWin.scrName, activeWsId)
                readonly property string wpUrl: root.wallpaperUrlFor(mcWin.scrName, wpImg.sourceSize.width)

                readonly property var spaces: {
                    var _t = root.snapshotTick, _e = root.extraSpaces, _em = root.extraSpaceMon, _c = root.hub ? root.hub.glassClients : null;
                    var myExtra = _e.filter(function (id) { return !_em[id] || _em[id] === mcWin.scrName; });
                    return WM.buildSpaces(root.allClients(), mcWin.mon, mcWin.activeWsId, myExtra);
                }

                // Windows to spread in the main overview area
                readonly property var spreadRaw: {
                    var cs = root.allClients(), out = [], m = mcWin.mon;
                    // the real place is only trusted from the fresh read, on this very output, inside its logical size
                    var monOk = !!root.geo && root.geo.mons.indexOf(m) >= 0 && m.name === mcWin.scrName && m.scale > 0;
                    var lw = monOk ? (m.transform % 2 ? m.height : m.width) / m.scale : 0, lh = monOk ? (m.transform % 2 ? m.width : m.height) / m.scale : 0;
                    var fs = {};     // workspace -> its fullscreen / maximized window: the others are hidden behind it and fade
                    for (var k = 0; k < cs.length; k++) if (cs[k] && cs[k].fullscreen > 0 && cs[k].workspace) fs[cs[k].workspace.id] = cs[k].address;
                    for (var i = 0; i < cs.length; i++) {
                        var c = cs[i];
                        if (!c || !c.mapped || c.hidden || !c.workspace) continue;
                        if (WM.isShellClass(c["class"] || c.initialClass)) continue;
                        if (WM.isSpecialWorkspace(c.workspace)) continue;
                        var cls = String(c["class"] || c.initialClass || "");
                        if (root.mode === "expose") {
                            if (!root.exposeClassMatches(cls, c.initialClass || "")) continue;
                        } else {
                            if (mcWin.mon && c.monitor !== mcWin.mon.id) continue;
                            if (!root.showAllSpaces && c.workspace.id !== mcWin.viewWsId) continue;
                        }
                        var szOk = Array.isArray(c.size) && c.size[0] > 0 && c.size[1] > 0, sz = szOk ? c.size : [1200, 800];
                        var at = Array.isArray(c.at) ? c.at : null;
                        var rx = at ? at[0] - (m ? m.x : 0) : 0, ry = at ? at[1] - (m ? m.y : 0) : 0;
                        out.push({
                            addr: WM.normAddr(c.address),
                            cls: cls,
                            title: String(c.title || cls),
                            wsId: c.workspace.id,
                            wsName: String(c.workspace.name || c.workspace.id),
                            w: sz[0],
                            h: sz[1],
                            rx: rx,     // real place on this screen (open/close morph)
                            ry: ry,
                            srcOk: monOk && !!at && szOk && !(fs[c.workspace.id] && fs[c.workspace.id] !== c.address) && rx < lw && ry < lh && rx + sz[0] > 0 && ry + sz[1] > 0,
                            monId: c.monitor,
                            focusHistoryID: typeof c.focusHistoryID === "number" ? c.focusHistoryID : 999
                        });
                    }
                    out.sort(function (a, b) { return a.focusHistoryID - b.focusHistoryID; });
                    return out;
                }

                // Minimized windows for App Exposé bottom strip
                readonly property var exposeMinimized: {
                    if (root.mode !== "expose") return [];
                    var _t = root.snapshotTick;
                    var cs = root.allClients(), out = [];
                    for (var i = 0; i < cs.length; i++) {
                        var c = cs[i];
                        if (!c || !c.workspace || String(c.workspace.name || "") !== "special:minimized") continue;
                        var cls = String(c["class"] || c.initialClass || "");
                        if (!root.exposeClassMatches(cls, c.initialClass || "")) continue;
                        out.push({
                            addr: WM.normAddr(c.address),
                            cls: cls,
                            title: String(c.title || cls)
                        });
                    }
                    return out;
                }

                readonly property real topBandH: root.mode === "mission" ? 132 : 76
                // the menu bar's strip stays open while the overlay flies: MacBar slides the real bar out (open) and back in (close) by
                // the same progress, so the bar never pops when the overlay goes
                readonly property real barHole: (root.bar && root.bar.barShownOn(mcWin.scrName) ? root.bar.barH : 0) * (1 - Math.max(0, Math.min(1, root.progress)))
                readonly property real bottomBandH: (root.mode === "expose" && exposeMinimized.length > 0) ? 116 : 36
                property var cards: []
                readonly property int selIdx: Math.max(0, Math.min(root.selectedIdx, cards.length - 1))     // the selected card may have closed
                // frozen while flying either way: a late read or the workspace switch of a picked window must not swap what is on screen.
                // Before the start only from the fresh read (or the deadline passed without one)
                Binding on cards {
                    when: root.open && (root.geo !== null || root.armed) && (!root.armed || root.progress >= 1)
                    restoreMode: Binding.RestoreNone
                    value: WM.layoutWindowCards(
                        mcWin.spreadRaw,
                        mcWin.width,
                        Math.max(120, mcWin.height - mcWin.topBandH - mcWin.bottomBandH),
                        { padX: 44, padY: 20, gapX: 24, gapY: 28, labelH: 30 }
                    )
                }

                // Workspace this screen shows once Mission Control is gone: windows on it fly home, all others fade
                // frozen while flying too: turning round after a pick keeps the endpoints, even once the workspace switch has run
                property int landingWsId: 0
                Binding on landingWsId {
                    when: !root.armed || root.progress >= 1
                    restoreMode: Binding.RestoreNone
                    value: {
                        var t = root.closeTarget;
                        if (t && t.ws > 0) for (var i = 0; i < mcWin.spaces.length; i++) if (mcWin.spaces[i].id === t.ws) return t.ws;
                        return mcWin.activeWsId;
                    }
                }
                function landsHome(c) {
                    return c.srcOk && !!mon && c.monId === mon.id && c.wsId === landingWsId && !root.goneAddrs[c.addr];
                }
                // a window that closed, moved or re-tiled since its card was laid out: its card fades instead of landing on the old place
                readonly property var liveByAddr: {
                    var o = {}, cs = root.geo ? root.geo.clients : [];
                    for (var i = 0; i < cs.length; i++) o[WM.normAddr(cs[i].address)] = cs[i];
                    return o;
                }
                readonly property var liveFs: {     // workspace id -> its fullscreen window in the read: the others are behind it now
                    var o = {}, cs = root.geo ? root.geo.clients : [];
                    for (var i = 0; i < cs.length; i++) if (cs[i].fullscreen > 0 && cs[i].workspace) o[cs[i].workspace.id] = cs[i].address;
                    return o;
                }
                function moved(c) {
                    var l = liveByAddr[c.addr];
                    return !root.geo || WM.mcMoved(c, l, mon, l && l.workspace ? liveFs[l.workspace.id] : "");
                }
                // open: start moving once every window flying out of its real place has its snapshot and the wallpaper is decoded
                property int snapTick: 0
                function repHasFlag(rep, i, name) { var it = rep ? rep.itemAt(i) : null; return !!(it && it[name]); }
                readonly property bool ready: {
                    var _t = snapTick;
                    if (!root.geo) return false;
                    if (wpUrl !== "" && wpImg.status !== Image.Ready && wpImg.status !== Image.Error) return false;
                    if (cards.length === 0 && spreadRaw.length > 0) return false;     // not laid out yet (window still 0 px wide)
                    for (var i = 0; i < cardRep.count; i++) {
                        if (!repHasFlag(cardRep, i, "snapped")) return false;
                    }
                    return cardRep.count === cards.length;
                }
                onReadyChanged: root.screenReady(mcWin.scrName, ready)
                readonly property bool pics: {
                    var _t = snapTick;
                    if (!root.capLog || !root.geo || (cards.length === 0 && spreadRaw.length > 0) || cardRep.count !== cards.length) return false;
                    for (var i = 0; i < cardRep.count; i++) {
                        if (!repHasFlag(cardRep, i, "pic")) return false;
                    }
                    return true;
                }
                onPicsChanged: root.screenPics(mcWin.scrName, pics)
                Component.onCompleted: root.screenReady(mcWin.scrName, ready)

                // Drag-and-drop window -> workspace state
                Connections {
                    target: root
                    function onDragResetSeqChanged() { mcWin.draggingCard = null; mcWin.hoverDropWs = -1; }
                }
                property var draggingCard: null
                property real dragX: 0
                property real dragY: 0
                property int hoverDropWs: -1       // >0 workspace id, -2 = "+" create new workspace

                function findDropSpace(px, py) {
                    if (root.mode !== "mission" || py > topBandH + 16) return -1;
                    for (var i = 0; i < spaceRep.count; i++) {
                        var it = spaceRep.itemAt(i);
                        if (!it || !mcWin.spaces[i]) continue;
                        var p = it.mapToItem(mcRoot, 0, 0);
                        if (px >= p.x && px <= p.x + it.width && py >= p.y && py <= p.y + it.height)
                            return mcWin.spaces[i].id;
                    }
                    var ap = addSpaceBtn.mapToItem(mcRoot, 0, 0);
                    if (px >= ap.x && px <= ap.x + addSpaceBtn.width && py >= ap.y && py <= ap.y + addSpaceBtn.height)
                        return -2;
                    return -1;
                }

                // Immediate zero-FBO visual feedback while window snapshots are being collected before `armed` flips true:
                // a subtle translucent scrim acknowledges the hotkey on frame 1 and hands off cleanly to `mcRoot` once armed.
                Rectangle {
                    id: preArmScrim
                    anchors.fill: parent
                    readonly property bool want: root.open && !root.armed && !root.captureDrain
                    color: root.darkMode ? Qt.rgba(0.04, 0.05, 0.08, 0.22) : Qt.rgba(0.08, 0.09, 0.12, 0.18)
                    opacity: want ? 1 : 0
                    visible: opacity > 0 && !root.armed && !root.captureDrain
                    Behavior on opacity { NumberAnimation { duration: 110; easing.type: Easing.OutQuad } }
                }

                Item {
                    id: mcRoot
                    anchors.fill: parent
                    focus: true
                    // until armed the overlay is see-through: the real desktop stays on screen. A screen whose snapshots
                    // missed the arm deadline crossfades instead: covering its windows with empty cards would flash
                    opacity: !root.armed || root.captureDrain ? 0 : root.readyScreens[mcWin.scrName] ? 1 : root.progress

                    Keys.onPressed: event => {
                        if (event.key === Qt.Key_Escape) { root.close(); event.accepted = true; return; }
                        var count = mcWin.cards.length;
                        if (event.key === Qt.Key_Right) {
                            if (count > 0) root.selectedIdx = root.spatialNext(mcWin.cards, root.selectedIdx, 1, 0);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Left) {
                            if (count > 0) root.selectedIdx = root.spatialNext(mcWin.cards, root.selectedIdx, -1, 0);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Down) {
                            if (count > 0) root.selectedIdx = root.spatialNext(mcWin.cards, root.selectedIdx, 0, 1);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Up) {
                            if (count > 0) root.selectedIdx = root.spatialNext(mcWin.cards, root.selectedIdx, 0, -1);
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Tab) {
                            if (count > 0) root.selectedIdx = (mcWin.selIdx + 1) % count;
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Backtab) {
                            if (count > 0) root.selectedIdx = (mcWin.selIdx - 1 + count) % count;
                            event.accepted = true;
                        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                            if (count > 0) {
                                var pick = mcWin.cards[mcWin.selIdx];
                                root.focusWindowAndClose(pick.addr, pick.wsId, false);
                            } else {
                                root.close();
                            }
                            event.accepted = true;
                        } else if (root.mode === "mission" && event.key >= Qt.Key_1 && event.key <= Qt.Key_9) {
                            var num = event.key - Qt.Key_0;
                            // only jump to a workspace ID that exists on this monitor.
                            var hasSpace = false;
                            for (var si = 0; si < mcWin.spaces.length; si++) {
                                if (mcWin.spaces[si].id === num) { hasSpace = true; break; }
                            }
                            if (hasSpace) {
                                root.pickWs(mcWin.scrName, num);
                                root.showAllSpaces = false;
                                root.selectedIdx = 0;
                            }
                            event.accepted = true;
                        } else if (root.mode === "mission" && event.key === Qt.Key_A) {
                            root.showAllSpaces = !root.showAllSpaces;
                            root.selectedIdx = 0;
                            event.accepted = true;
                        }
                    }

                    // Dimmed wallpaper backdrop, cut off above mcWin.barHole (the backdrop keeps its full size, so the crop never shifts)
                    Item {
                        id: mcBackdrop
                        y: mcWin.barHole
                        width: parent.width
                        height: parent.height - y
                        clip: true
                        Rectangle {
                            y: -parent.y
                            width: mcRoot.width; height: mcRoot.height
                            color: root.darkMode ? "#0D0E12" : "#1D1F26"
                        }
                        // full resolution: at progress 0 it has to look exactly like the desktop wallpaper it covers
                        Image {
                            id: wpImg
                            y: -parent.y
                            width: mcRoot.width; height: mcRoot.height
                            visible: mcWin.wpUrl !== ""
                            source: FileUrl.fromPath(mcWin.wpUrl)
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            mipmap: true      // same texture key as the space thumbnail (which minifies it), so both share one decode
                            // modelData.width is known before configure: parent.width starts at 0 and would trigger a second decode
                            // Same size as the Menu Bar / Dock glass wallpaper (0.5 x device pixels, MacBar.qml ts):
                            // Qt's pixmap cache is process-wide, so this reuses that already decoded pixmap instead
                            // of decoding the 24 MP JPEG again on every open. Half resolution is plenty for this
                            // transient, dimmed backdrop (and the 152 px thumbnails), and the texture is 4x smaller.
                            sourceSize.width: Math.max(1, Math.round(mcWin.modelData.width * 0.5 * (mcWin.modelData.devicePixelRatio || 1)))
                            opacity: 1 - 0.58 * root.progress
                        }
                        Rectangle {
                            y: -parent.y
                            width: mcRoot.width; height: mcRoot.height
                            opacity: root.progress
                            color: root.darkMode ? Qt.rgba(0.04, 0.05, 0.08, 0.56) : Qt.rgba(0.08, 0.09, 0.12, 0.46)
                        }
                    }

                    // Click empty background to dismiss
                    MouseArea {
                        anchors.fill: parent
                        onClicked: root.close()
                    }

                    // ── TOP BAND: Mission Control Spaces Bar OR App Exposé Header ──
                    Item {
                        id: topBand
                        anchors { top: parent.top; left: parent.left; right: parent.right }
                        height: mcWin.topBandH
                        opacity: root.progress
                        transform: Translate { y: -0.35 * mcWin.topBandH * (1 - root.progress) }

                        // Liquid Glass over the dimmed wallpaper backdrop; it reaches past the screen's top and sides,
                        // so only its straight bottom edge shows
                        ScreenGlass {
                            x: -cornerR; y: -cornerR
                            width: parent.width + 2 * cornerR; height: parent.height + cornerR
                            bar: root.bar; screen: mcWin.screen; dark: true; cornerR: 18
                            backdrop: mcBackdrop
                        }

                        // Mode A: Mission Control Spaces Bar
                        Item {
                            visible: root.mode === "mission"
                            anchors.fill: parent

                            Row {
                                id: spacesRow
                                anchors.centerIn: parent
                                spacing: 14

                                Repeater {
                                    id: spaceRep
                                    model: mcWin.spaces
                                    delegate: Item {
                                        id: spCard
                                        required property var modelData
                                        required property int index
                                        readonly property bool isSelected: !root.showAllSpaces && modelData.id === mcWin.viewWsId
                                        readonly property bool isDropTarget: mcWin.hoverDropWs === modelData.id
                                        width: 152
                                        height: 108

                                        HoverHandler { id: spHover }

                                        Rectangle {
                                            id: thumbBox
                                            anchors { top: parent.top; left: parent.left; right: parent.right }
                                            height: 84
                                            radius: 10
                                            clip: true
                                            color: Qt.rgba(0.14, 0.15, 0.20, 0.90)
                                            border.width: (spCard.isSelected || spCard.isDropTarget) ? 2 : 1
                                            border.color: spCard.isDropTarget ? "#34C759"
                                                        : (spCard.isSelected ? root.accent : Qt.rgba(1, 1, 1, spHover.hovered ? 0.42 : 0.20))

                                            Image {
                                                anchors.fill: parent
                                                visible: mcWin.wpUrl !== ""
                                                source: FileUrl.fromPath(mcWin.wpUrl)
                                                // The (up to 24 MP) wallpaper decode must not block the
                                                // UI thread while Mission Control's open animation runs.
                                                asynchronous: true
                                                fillMode: Image.PreserveAspectCrop
                                                // same url + sourceSize (+ mipmap) as the dimmed wallpaper backdrop below, so Qt
                                                // reuses its decoded pixmap instead of decoding the large JPEG a second time
                                                // for this 152x84 thumbnail (perf: that decode was ~38 % of Mission Control's
                                                // instructions). The item only references the shared pixmap, no extra memory.
                                                // Same size as the Menu Bar / Dock glass wallpaper (0.5 x device pixels, MacBar.qml ts):
                            // Qt's pixmap cache is process-wide, so this reuses that already decoded pixmap instead
                            // of decoding the 24 MP JPEG again on every open. Half resolution is plenty for this
                            // transient, dimmed backdrop (and the 152 px thumbnails), and the texture is 4x smaller.
                            sourceSize.width: Math.max(1, Math.round(mcWin.modelData.width * 0.5 * (mcWin.modelData.devicePixelRatio || 1)))
                                                mipmap: true      // minified 152 px wide from the shared full-res pixmap: needs mip levels
                                                opacity: 0.65
                                            }

                                            // Proportional mini-window layout inside each Space thumbnail
                                            Repeater {
                                                model: spCard.modelData.windows
                                                delegate: Rectangle {
                                                    required property var modelData
                                                    x: Math.round(modelData.nx * thumbBox.width)
                                                    y: Math.round(modelData.ny * thumbBox.height)
                                                    width: Math.max(10, Math.round(modelData.nw * thumbBox.width))
                                                    height: Math.max(8, Math.round(modelData.nh * thumbBox.height))
                                                    radius: 3
                                                    color: Qt.rgba(0.16, 0.18, 0.24, 0.92)
                                                    border.width: 1
                                                    border.color: Qt.rgba(1, 1, 1, 0.42)
                                                }
                                            }

                                            // Empty workspace hint
                                            Text {
                                                visible: spCard.modelData.windows.length === 0
                                                anchors.centerIn: parent
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Empty")
                                                color: Qt.rgba(1, 1, 1, 0.45)
                                                font.pixelSize: 10
                                            }

                                            MouseArea {
                                                anchors.fill: parent
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    root.showAllSpaces = false;
                                                    if (mcWin.viewWsId === spCard.modelData.id) {
                                                        root.switchWorkspaceAndClose(spCard.modelData.id, mcWin.scrName);
                                                    } else {
                                                        root.pickWs(mcWin.scrName, spCard.modelData.id);
                                                        root.selectedIdx = 0;
                                                    }
                                                }
                                                onDoubleClicked: root.switchWorkspaceAndClose(spCard.modelData.id, mcWin.scrName)
                                            }

                                            // Close workspace button (hover, when >1 space exists)
                                            Rectangle {
                                                visible: spHover.hovered && mcWin.spaces.length > 1
                                                anchors { top: parent.top; left: parent.left; margins: 4 }
                                                width: 18; height: 18; radius: 9
                                                color: rmSpMa.containsMouse ? "#FF5F57" : Qt.rgba(0, 0, 0, 0.68)
                                                border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.35)
                                                Text { anchors.centerIn: parent; text: "\u00d7"; color: "#FFFFFF"; font.pixelSize: 12 }
                                                MouseArea {
                                                    id: rmSpMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                    onClicked: {
                                                        var gone = spCard.modelData.id, fb = root.removeWorkspace(gone, mcWin.spaces);
                                                        if (fb > 0 && mcWin.viewWsId === gone) root.pickWs(mcWin.scrName, fb);
                                                    }
                                                }
                                            }
                                        }

                                        Text {
                                            anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter }
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Desktop ") + spCard.modelData.name
                                                  + (spCard.modelData.windows.length > 0 ? (" (" + spCard.modelData.windows.length + ")") : "")
                                            color: spCard.isSelected ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.72)
                                            font.family: Fonts.forWeight(spCard.isSelected ? Font.DemiBold : Font.Normal, root.fam)
                                            font.weight: spCard.isSelected ? Font.DemiBold : Font.Normal
                                            font.pixelSize: 11
                                        }
                                    }
                                }

                                // "+" Create New Space button (also accepts window drops!)
                                Item {
                                    id: addSpaceBtn
                                    width: 56
                                    height: 108
                                    readonly property bool dropHot: mcWin.hoverDropWs === -2
                                    Rectangle {
                                        anchors { top: parent.top; horizontalCenter: parent.horizontalCenter }
                                        width: 48; height: 84; radius: 10
                                        color: addSpaceBtn.dropHot ? Qt.rgba(0.20, 0.78, 0.35, 0.35)
                                             : (addSpMa.containsMouse ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.11))
                                        border.width: addSpaceBtn.dropHot ? 2 : 1
                                        border.color: addSpaceBtn.dropHot ? "#34C759" : Qt.rgba(1, 1, 1, 0.24)
                                        Text {
                                            anchors.centerIn: parent
                                            textFormat: Text.PlainText
                                            text: "+"
                                            color: "#FFFFFF"
                                            font.pixelSize: 24
                                            font.weight: Font.Light
                                        }
                                        MouseArea {
                                            id: addSpMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                var nid = root.createWorkspace(mcWin.spaces, mcWin.scrName);
                                                root.pickWs(mcWin.scrName, nid);
                                                root.showAllSpaces = false;
                                                root.selectedIdx = 0;
                                            }
                                        }
                                    }
                                    Text {
                                        anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter }
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Add")
                                        color: Qt.rgba(1, 1, 1, 0.65)
                                        font.pixelSize: 11
                                    }
                                }
                            }

                            // Top-right toggle pill: "All Spaces" vs current space
                            Rectangle {
                                anchors { right: parent.right; rightMargin: 20; verticalCenter: parent.verticalCenter }
                                width: allTxt.implicitWidth + 22
                                height: 30
                                radius: 15
                                color: root.showAllSpaces ? root.accent : (allMa.containsMouse ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.12))
                                border.width: 1
                                border.color: Qt.rgba(1, 1, 1, 0.22)
                                Text {
                                    id: allTxt
                                    anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: root.showAllSpaces ? I18n.tr("Showing All Spaces") : I18n.tr("All Spaces")
                                    color: "#FFFFFF"
                                    font.family: Fonts.forWeight(Font.Medium, root.fam)
                                    font.pixelSize: 12
                                }
                                MouseArea {
                                    id: allMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: { root.showAllSpaces = !root.showAllSpaces; root.selectedIdx = 0; }
                                }
                            }
                        }

                        // Mode B: App Exposé Header
                        Row {
                            visible: root.mode === "expose"
                            anchors.centerIn: parent
                            spacing: 12
                            Image {
                                readonly property string ico: root.iconFor(root.exposeAppKey)
                                visible: ico !== ""
                                width: 32; height: 32
                                anchors.verticalCenter: parent.verticalCenter
                                source: ico
                                sourceSize: Qt.size(64, 64)
                                asynchronous: true
                                smooth: true
                            }
                            Column {
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 2
                                Text {
                                    text: root.exposeAppLabel !== "" ? root.exposeAppLabel : I18n.tr("App Expos\u00e9")
                                    textFormat: Text.PlainText
                                    color: "#FFFFFF"
                                    font.family: Fonts.forWeight(Font.DemiBold, root.fam)
                                    font.weight: Font.DemiBold
                                    font.pixelSize: 16
                                }
                                Text {
                                    textFormat: Text.PlainText
                                    text: mcWin.spreadRaw.length + " " + (mcWin.spreadRaw.length === 1 ? I18n.tr("window") : I18n.tr("windows"))
                                          + (mcWin.exposeMinimized.length > 0 ? (" \u00b7 " + mcWin.exposeMinimized.length + " " + I18n.tr("minimized")) : "")
                                    color: Qt.rgba(1, 1, 1, 0.65)
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }

                    // ── MAIN WINDOW SPREAD AREA ──
                    Item {
                        id: spreadArea
                        anchors { top: topBand.bottom; bottom: bottomTray.top; left: parent.left; right: parent.right }

                        Text {
                            visible: mcWin.cards.length === 0
                            opacity: root.progress
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: root.mode === "expose" ? I18n.tr("No open windows for this application")
                                                         : I18n.tr("No open windows on this Desktop")
                            color: Qt.rgba(1, 1, 1, 0.55)
                            font.family: Fonts.forWeight(Font.Medium, root.fam)
                            font.pixelSize: 16
                        }

                        Repeater {
                            id: cardRep
                            // a count, not the array: a re-layout (the window getting its size, a re-read) keeps every card and its capture
                            model: mcWin.cards.length
                            delegate: Item {
                                id: wCard
                                required property int index
                                readonly property var modelData: mcWin.cards[index] || ({})
                                readonly property bool isSel: index === mcWin.selIdx
                                // selection frame and close button go the moment Mission Control closes, not with the flight home
                                readonly property bool hot: root.open && (cardHover.hovered || isSel)
                                readonly property bool isBeingDragged: mcWin.draggingCard && mcWin.draggingCard.addr === modelData.addr
                                readonly property string ico: root.iconFor(modelData.cls)
                                // A window closing (reactive on closingWins, like the Dock's and Menu Bar's capture guards): its capture must go
                                // quiet AT ONCE, before Hyprland answers a capture request for the vanishing toplevel with a never-created /
                                // zero-sized frame. The Dock (MacDock.qml) and Menu Bar (MacBar.qml) captures already guard on this; the Mission
                                // Control cards were the only capture owner that did not. (Defence in depth: the Quickshell capture fix is what
                                // actually prevents the disconnect; this keeps MacShell from asking for the bad frame in the first place.)
                                readonly property bool closing: !!root.hub && root.hub.closingWins[String(modelData.addr || "").replace(/^0x/i, "").trim().toLowerCase()] === true
                                // Mission Control captures only while it is open, so it does not follow the Dock's "Live window capture" switch
                                readonly property var tl: {
                                    if (!root.hub) return null;
                                    if (wCard.closing || root.captureDrain || root.warmHold || root.capQuiet) return null;     // quiet the capture the instant the window closes / the overlay drains
                                    var _t = root.hub.tlTick;
                                    return root.hub.tlFor(modelData.addr);
                                }

                                // Open/close morph: the snapshot keeps its window's own size and is only moved, scaled and faded (GPU transforms,
                                // nothing re-laid out or re-captured per frame). Windows that land on screen fly between their real place and the
                                // tile; the others fade from a slightly smaller tile.
                                readonly property real fit: Math.min(width / Math.max(1, modelData.w), modelData.height / Math.max(1, modelData.h))
                                readonly property real tileX: (width - modelData.w * fit) / 2
                                readonly property real tileY: (modelData.height - modelData.h * fit) / 2
                                readonly property bool home: mcWin.landsHome(modelData)
                                readonly property real fromS: home ? 1 : fit * 0.9
                                readonly property real fromX: home ? modelData.rx - x : tileX + modelData.w * (fit - fromS) / 2
                                readonly property real fromY: home ? modelData.ry - spreadArea.y - y : tileY + modelData.h * (fit - fromS) / 2
                                readonly property real p: root.progress
                                // the picture is this window's (a re-layout can hand the card another window; its capture follows with a delay)
                                readonly property bool pic: cardCap.hasContent && cardCap.held === cardCap.want
                                readonly property bool late: root.lateCap !== "" && lateT.running && modelData.cls === root.lateCap
                                onLateChanged: if (late) root.lateHit = true
                                readonly property bool snapped: !home || pic || cardCap.dead
                                // 1 = flies opaque between real place and tile. Changes mid-flight (a late snapshot, the window closed or
                                // re-tiled) crossfade with the progress fade instead of popping; becoming home (a picked workspace's window,
                                // opaque at its tile) does not
                                property real fade: pic && !mcWin.moved(modelData) ? 1 : 0
                                Behavior on fade { enabled: root.progress > 0; NumberAnimation { duration: 150 } }
                                readonly property bool stale: WM.mcIsStale(root.staleWs, modelData.wsName)     // an event its last read may not show: drop now
                                readonly property real solid: home && !stale ? fade : 0
                                readonly property bool capPending: cardCap.held !== null && cardCap.hasContent !== true
                                onCapPendingChanged: if (root.capLog) root.pendingCaps += capPending ? 1 : -1
                                Component.onDestruction: if (root.capLog && capPending) root.pendingCaps -= 1
                                onPicChanged: mcWin.snapTick++
                                onSnappedChanged: { mcWin.snapTick++; if (snapped && !root.armed) armT.restart(); }

                                x: modelData.x
                                y: modelData.y
                                // stacking while it flies: the picked window on top, then most recently focused first
                                z: !home ? 0 : (root.closeTarget && root.closeTarget.addr === modelData.addr ? 2000 : 1000 - modelData.focusHistoryID)
                                width: modelData.width
                                height: modelData.height + 30
                                opacity: isBeingDragged ? 0.35 : 1.0
                                Behavior on x { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                Behavior on y { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                Behavior on width { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                                HoverHandler { id: cardHover }

                                Item {
                                    id: previewFrame
                                    anchors { top: parent.top; left: parent.left; right: parent.right }
                                    height: wCard.modelData.height
                                    property real hotZoom: (cardHover.hovered || wCard.isSel) ? 1.025 : 1.0
                                    Behavior on hotZoom { NumberAnimation { duration: 130; easing.type: Easing.OutCubic } }
                                    scale: 1 + (hotZoom - 1) * wCard.p     // none while flying: at progress 0 the snapshot must sit exactly on its window

                                    Item {
                                        id: morph
                                        width: wCard.modelData.w
                                        height: wCard.modelData.h
                                        transformOrigin: Item.TopLeft
                                        x: wCard.fromX + (wCard.tileX - wCard.fromX) * wCard.p
                                        y: wCard.fromY + (wCard.tileY - wCard.fromY) * wCard.p
                                        scale: wCard.fromS + (wCard.fit - wCard.fromS) * wCard.p
                                        opacity: Math.max(wCard.solid, wCard.p)     // no snapshot yet: fade in, no grey slab flying

                                        Rectangle {
                                            anchors.fill: parent
                                            visible: cardCap.opacity < 1
                                            radius: 12 / Math.max(0.05, wCard.fit)
                                            color: Qt.rgba(0.12, 0.13, 0.17, 0.92)
                                        }
                                        SafeCapture {
                                            id: cardCap
                                            tag: "mc"
                                            // all at once: the windows sit still while it opens, and the slots (45 ms each, ~90 ms under load)
                                            // were most of the wait from the keypress to the last preview
                                            stagger: false
                                            anchors.fill: parent
                                            visible: hasContent
                                            // a snapshot arriving mid-flight blends over the placeholder
                                            opacity: wCard.pic ? 1 : 0
                                            Behavior on opacity { enabled: root.progress > 0; NumberAnimation { duration: 150 } }
                                            want: (wCard.late || wCard.closing) ? null : wCard.tl
                                            wantLive: cardHover.hovered && !wCard.isBeingDragged && root.progress === 1 && !wCard.closing && !root.captureDrain
                                            onHeldChanged: if (held !== null && !wantLive && !wCard.closing && !root.captureDrain && !root.warmHold) capSnap.restart()
                                            Timer { id: capSnap; interval: Math.min(300, 35 * wCard.index + 60); onTriggered: if (!wCard.closing && !root.captureDrain && !root.warmHold) cardCap.snap() }
                                        }
                                    }

                                    // tile frame on the flying snapshot's rectangle (at progress 1 exactly the tile), unscaled so its line stays crisp
                                    Rectangle {
                                        id: tileFrame
                                        x: morph.x
                                        y: morph.y
                                        width: wCard.modelData.w * morph.scale
                                        height: wCard.modelData.h * morph.scale
                                        radius: 12 * morph.scale / Math.max(0.05, wCard.fit)
                                        opacity: wCard.p
                                        color: "transparent"
                                        border.width: wCard.hot ? 2.5 : 1
                                        border.color: wCard.hot ? root.accent : Qt.rgba(1, 1, 1, 0.22)
                                    }

                                    // Fallback when live capture is off or waiting for frame
                                    Column {
                                        visible: cardCap.opacity < 1
                                        opacity: wCard.p * (1 - cardCap.opacity)
                                        anchors.centerIn: parent
                                        spacing: 8
                                        Image {
                                            visible: wCard.ico !== ""
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            width: 56; height: 56
                                            source: wCard.ico
                                            sourceSize: Qt.size(112, 112)
                                            asynchronous: true
                                            smooth: true
                                        }
                                        Text {
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            width: Math.min(implicitWidth, previewFrame.width - 24)
                                            elide: Text.ElideRight
                                            text: root.appNameFor(wCard.modelData.cls)
                                            textFormat: Text.PlainText
                                            color: Qt.rgba(1, 1, 1, 0.78)
                                            font.pixelSize: 13
                                        }
                                    }

                                    // Space badge when viewing All Spaces or App Exposé
                                    Rectangle {
                                        visible: root.showAllSpaces || root.mode === "expose"
                                        opacity: wCard.p
                                        anchors { top: parent.top; left: parent.left; margins: 8 }
                                        width: wsBadgeTxt.implicitWidth + 14; height: 20; radius: 10
                                        color: Qt.rgba(0, 0, 0, 0.65)
                                        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.25)
                                        Text {
                                            id: wsBadgeTxt
                                            anchors.centerIn: parent
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Desktop ") + wCard.modelData.wsName
                                            color: "#FFFFFF"
                                            font.pixelSize: 10
                                            font.weight: Font.DemiBold
                                        }
                                    }

                                    // Click to focus, middle-click to close, drag to Space in Mission Control
                                    MouseArea {
                                        anchors.fill: parent
                                        acceptedButtons: Qt.LeftButton | Qt.MiddleButton
                                        cursorShape: mcWin.draggingCard ? Qt.ClosedHandCursor : Qt.PointingHandCursor
                                        property real px: 0
                                        property real py: 0
                                        property bool dragged: false

                                        onPressed: mouse => {
                                            if (mouse.button === Qt.MiddleButton) {
                                                root.closeWindowFromOverview(wCard.modelData.addr);
                                                return;
                                            }
                                            var p = mapToItem(mcRoot, mouse.x, mouse.y);
                                            px = p.x; py = p.y; dragged = false;
                                            root.selectedIdx = wCard.index;
                                        }
                                        onPositionChanged: mouse => {
                                            if (!(mouse.buttons & Qt.LeftButton) || root.mode !== "mission") return;
                                            var p = mapToItem(mcRoot, mouse.x, mouse.y);
                                            if (!dragged && Math.abs(p.x - px) + Math.abs(p.y - py) > 10) {
                                                dragged = true;
                                                mcWin.draggingCard = wCard.modelData;
                                            }
                                            if (dragged) {
                                                mcWin.dragX = p.x;
                                                mcWin.dragY = p.y;
                                                mcWin.hoverDropWs = mcWin.findDropSpace(p.x, p.y);
                                            }
                                        }
                                        onReleased: mouse => {
                                            if (mouse.button !== Qt.LeftButton) return;
                                            if (dragged && mcWin.draggingCard) {
                                                var target = mcWin.hoverDropWs;
                                                var addr = mcWin.draggingCard.addr;
                                                mcWin.draggingCard = null;
                                                mcWin.hoverDropWs = -1;
                                                if (target === -2) {
                                                    var newId = root.createWorkspace(mcWin.spaces, mcWin.scrName);
                                                    root.moveWindowToWorkspace(addr, newId, mcWin.scrName);
                                                } else if (target > 0) {
                                                    root.moveWindowToWorkspace(addr, target, mcWin.scrName);
                                                }
                                                dragged = false;
                                                return;
                                            }
                                            if (contains(Qt.point(mouse.x, mouse.y))) root.focusWindowAndClose(wCard.modelData.addr, wCard.modelData.wsId, false);
                                        }
                                        onCanceled: {
                                            dragged = false;
                                            mcWin.draggingCard = null;
                                            mcWin.hoverDropWs = -1;
                                        }
                                    }

                                    // Hover close button
                                    Rectangle {
                                        visible: root.open && cardHover.hovered && !mcWin.draggingCard
                                        opacity: wCard.p
                                        anchors { top: tileFrame.top; right: tileFrame.right; margins: 8 }
                                        width: 24; height: 24; radius: 12
                                        color: clsMa.containsMouse ? "#FF5F57" : Qt.rgba(0, 0, 0, 0.65)
                                        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.35)
                                        Text { anchors.centerIn: parent; text: "\u00d7"; color: "#FFFFFF"; font.pixelSize: 14 }
                                        MouseArea {
                                            id: clsMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: root.closeWindowFromOverview(wCard.modelData.addr)
                                        }
                                    }
                                }

                                // Title pill below window preview
                                Row {
                                    opacity: Math.max(0, 2 * wCard.p - 1)
                                    anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter }
                                    height: 24
                                    spacing: 6
                                    Image {
                                        visible: wCard.ico !== ""
                                        width: 16; height: 16
                                        anchors.verticalCenter: parent.verticalCenter
                                        source: wCard.ico
                                        sourceSize: Qt.size(32, 32)
                                        asynchronous: true
                                        smooth: true
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: Math.min(implicitWidth, Math.max(60, wCard.width - 28))
                                        elide: Text.ElideRight
                                        text: wCard.modelData.title
                                        textFormat: Text.PlainText
                                        color: (cardHover.hovered || wCard.isSel) ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.84)
                                        font.family: Fonts.forWeight(Font.Medium, root.fam)
                                        font.pixelSize: 12
                                    }
                                }
                            }
                        }
                    }

                    // ── BOTTOM TRAY (Minimized windows in App Exposé, or shortcut hint in Mission Control) ──
                    Item {
                        id: bottomTray
                        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
                        height: mcWin.bottomBandH
                        opacity: root.progress

                        Row {
                            visible: root.mode === "expose" && mcWin.exposeMinimized.length > 0
                            anchors.centerIn: parent
                            spacing: 12

                            Repeater {
                                model: mcWin.exposeMinimized
                                delegate: Rectangle {
                                    required property var modelData
                                    width: 168; height: 74; radius: 10
                                    color: minMa.containsMouse ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0.12, 0.13, 0.18, 0.85)
                                    border.width: 1
                                    border.color: minMa.containsMouse ? root.accent : Qt.rgba(1, 1, 1, 0.22)

                                    Column {
                                        anchors { fill: parent; margins: 10 }
                                        spacing: 4
                                        Text {
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Minimized")
                                            color: "#FEBC2E"
                                            font.pixelSize: 10
                                            font.weight: Font.DemiBold
                                        }
                                        Text {
                                            width: parent.width
                                            elide: Text.ElideRight
                                            text: modelData.title
                                            textFormat: Text.PlainText
                                            color: "#FFFFFF"
                                            font.pixelSize: 12
                                        }
                                    }
                                    MouseArea {
                                        id: minMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: root.focusWindowAndClose(modelData.addr, 0, true)
                                    }
                                }
                            }
                        }

                        Rectangle {
                            visible: root.mode === "mission"
                            anchors.centerIn: parent
                            width: mcHint.implicitWidth + 28; height: mcHint.implicitHeight + 12; radius: height / 2
                            color: Qt.rgba(0, 0, 0, 0.32)
                            border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.10)
                            Text {
                                id: mcHint
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("Drag a window onto a Desktop above to move it \u00b7 Press Esc to close")
                                color: Qt.rgba(1, 1, 1, 0.82)
                                font.pixelSize: 11
                            }
                        }
                    }

                    // Floating drag ghost when dragging a window card onto a Space
                    Rectangle {
                        visible: mcWin.draggingCard !== null
                        z: 100
                        x: mcWin.dragX - width / 2
                        y: mcWin.dragY - height / 2
                        width: 156; height: 96; radius: 10
                        color: Qt.rgba(0.14, 0.16, 0.22, 0.92)
                        border.width: 2
                        border.color: mcWin.hoverDropWs !== -1 ? "#34C759" : root.accent
                        Row {
                            anchors.centerIn: parent
                            spacing: 6
                            Image {
                                readonly property string ico: mcWin.draggingCard ? root.iconFor(mcWin.draggingCard.cls) : ""
                                visible: ico !== ""
                                width: 22; height: 22
                                source: ico
                                sourceSize: Qt.size(44, 44)
                                asynchronous: true
                            }
                            Text {
                                width: 104
                                elide: Text.ElideRight
                                text: mcWin.draggingCard ? mcWin.draggingCard.title : ""
                                textFormat: Text.PlainText
                                color: "#FFFFFF"
                                font.pixelSize: 12
                                font.weight: Font.Medium
                            }
                        }
                    }
                }
            }
        }
    }
}
