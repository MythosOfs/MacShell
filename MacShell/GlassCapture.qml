// GlassCapture — a SafeCapture for the glass backdrops (bar menus, Control Center, Dock) that never lets the wallpaper show where a
// window is.
//
// Why: when Hyprland re-lays out tiled windows (an app opens, one closes, a resize) it fails the running capture of every window that
// moved. Quickshell then drops the picture (`hasContent` false) until SafeCapture has rebuilt the capture and the first new frame
// arrives. During that gap the window was missing from the glass backdrop, and the glass showed the bare wallpaper (the glitch on the
// Control Center, every bar menu and the Dock).
//
// How (on by default, see `keep` below): a ShaderEffectSource copy of the capture refreshes only while the capture HAS a picture. When the
// picture goes away the last good frame stays on screen under the capture until the new capture has a frame.
//
// Same interface as SafeCapture (want, wantLive, graceMs, armed, held, hasContent, snap(), heal(), nudge(), kick()).
import QtQuick
import Quickshell

Item {
    id: glassCap

    // The tiling-safe behaviour below (pause while a window is re-tiled, crossfade, no-wallpaper surface, kept last frame) is ON by default
    // and costs next to nothing: the kept-frame copy only runs while glass is on screen (`glassOn`), twice a second for a stream and only after
    // a new frame for a single-shot capture (see keepT).
    // MACSHELL_GLASSFX=0 (environment) switches all of it off (the plain capture); MACSHELL_KEEP=0 only the last-frame layer.
    property bool glassOn: true        // the owner sets it false while no glass is drawn (nothing to keep warm then)
    readonly property bool fx: Quickshell.env("MACSHELL_GLASSFX") !== "0"

    property alias want: cap.want
    property bool wantLive: false
    property bool hold: false
    // Windows are being laid out again right now: a frame asked for at this moment comes back with the wrong size and Hyprland fails the
    // whole capture. The stream asks for nothing until it is over; a single shot is taken, a new capture attached then.
    property bool retiling: false
    property bool snapAfterRetile: false
    onRetilingChanged: if (!retiling && snapAfterRetile) { snapAfterRetile = false; snap(); }
    // Event-/motion-paced live capture for always-on surfaces (the Dock).
    // When `paceIdle` is true, `wantLive: true` streams at full 60 fps immediately on any window/dock activity
    // (short `initialBurstMs` for isolated one-shot jumps, escalating to `burstMs` 1.3 s smooth cooldown on
    // sustained motion like drag/resize/hover sweep), then drops `cap.wantLive` to false while keeping the
    // capture source attached and refreshing via one single-shot settle snap `idleSnapMs` 2.5 s later (the backoff
    // to `idleSnapMaxMs` only matters with a higher `idleSnapLimit`). After `idleSnapLimit` snaps it stays quiet until
    // the next activity: every snap wakes several threads (~60-90 wakeups); three settle snaps and a 200 ms first burst
    // added ~9 wakeups/s to the first 40 s of a static overlap.
    property bool paceIdle: false
    property int initialBurstMs: 150
    property int startDelayMs: 50
    property bool startPending: false
    property int burstMs: 1300
    property int idleSnapMs: 2500
    property int idleSnapMaxMs: 10000
    property int idleSnapLimit: 1
    property int activityTick: 0
    property bool burstActive: false
    property real burstStartedAt: 0
    property int idleSnapCount: 0
    property bool idleSnapPending: false
    readonly property bool streamLive: wantLive && (!paceIdle || burstActive)
    property alias graceMs: cap.graceMs
    // `settling`: the window's SIZE is changing right now (a tiled window being re-laid out, a resize). Hyprland fails the capture frame that
    // is in flight when the size changes, and Quickshell then destroys the whole capture; the glass lost the window until it was rebuilt.
    // So while the size is moving no new frame is requested (the last good frame stays on screen, see `keep`), and the moment it has been
    // still for settleMs the stream simply carries on from a capture that is still alive. Position-only changes (dragging) never pause.
    property int settleMs: 120
    // not bound to settleT.running: that is still true inside settleT.onTriggered, where the refresh is asked for
    property bool settling: false
    readonly property bool armed: cap.armed && !settling && !hold
    readonly property bool hasContent: cap.hasContent === true && cap.held !== null && cap.held === cap.want
    readonly property var held: cap.held
    readonly property bool dead: cap.dead
    readonly property int tries: cap.tries
    readonly property bool reviving: cap.reviving
    readonly property bool keeping: keep.on && keepValid && !(hasContent && !fading)     // the kept frame is what is on screen

    signal snapped()
    function snap() {
        if (settling || hold) return;
        if (retiling) snapAfterRetile = true;
        else { cap.snap(); if (cap.armed) snapped(); }
    }
    function heal() { if (!hold) cap.heal(); }
    function nudge() { if (!settling && !hold) cap.nudge(); }
    function kick() { if (!settling && !hold) cap.kick(); }
    function triggerBurst() {
        if (!paceIdle || !wantLive || hold || cap.want === null) return;
        // attached but no picture yet: Quickshell requests the first frame of a new capture itself, and that frame already shows
        // where the window is. Streaming on top of it (the Dock created the capture because a window just reached it) was ~10
        // frames of capture + glass redraw for a window that sits still.
        if (cap.held && cap.hasContent !== true) return;
        const now = Date.now();
        idleSnapCount = 0;
        if (!burstActive) {
            startPending = true;    // before burstActive: the stream binding must never see the burst without the delay
            burstActive = true;
            burstStartedAt = now;
            burstT.interval = Math.max(100, initialBurstMs);
        } else if (now - burstStartedAt >= 50) {
            burstT.interval = Math.max(100, burstMs);
        }
        burstT.restart();
    }
    function poke() { triggerBurst(); }

    onPaceIdleChanged: {
        if (paceIdle) {
            if (wantLive && !hold && cap.want !== null) triggerBurst();
            else { burstActive = false; burstStartedAt = 0; idleSnapCount = 0; burstT.stop(); }
        } else {
            burstActive = false;
            burstStartedAt = 0;
            idleSnapCount = 0;
            burstT.stop();
        }
    }
    onWantLiveChanged: {
        if (wantLive && paceIdle) triggerBurst();
        else if (!wantLive) { burstActive = false; burstStartedAt = 0; idleSnapCount = 0; burstT.stop(); }
    }
    onHoldChanged: {
        if (hold) { burstActive = false; burstStartedAt = 0; burstT.stop(); }
        else if (wantLive && paceIdle) triggerBurst();
    }
    onActivityTickChanged: triggerBurst()
    onXChanged: triggerBurst()
    onYChanged: triggerBurst()
    onZChanged: triggerBurst()
    Connections {
        target: glassCap.parent
        enabled: glassCap.paceIdle && glassCap.wantLive
        function onXChanged() { glassCap.triggerBurst(); }
        function onYChanged() { glassCap.triggerBurst(); }
        function onZChanged() { glassCap.triggerBurst(); }
    }
    // The activity that starts a burst is often a window closing (and with it others). Hyprland has destroyed such a window before
    // its `closed` event reaches us; a frame requested for it then ends in "wl_display#1: error 0: invalid object" and the shell
    // dies. So the stream starts a moment after the activity, when the closed windows are known to be gone.
    Timer { running: glassCap.startPending; interval: glassCap.startDelayMs; onTriggered: glassCap.startPending = false }
    Timer {
        id: burstT
        interval: Math.max(100, glassCap.initialBurstMs)
        onTriggered: { glassCap.burstActive = false; glassCap.burstStartedAt = 0; }
    }
    Timer {
        id: idleSnapT
        interval: Math.min(Math.max(500, glassCap.idleSnapMaxMs),
                           Math.max(500, glassCap.idleSnapMs) * Math.pow(2, Math.min(2, glassCap.idleSnapCount)))
        repeat: true
        running: glassCap.paceIdle && glassCap.wantLive && !glassCap.burstActive
                 && glassCap.armed && !glassCap.hold && !glassCap.settling
                 && glassCap.idleSnapCount < glassCap.idleSnapLimit
        onTriggered: {
            if (glassCap.armed && !glassCap.streamLive) {
                glassCap.idleSnapCount++;
                glassCap.idleSnapPending = true;
                cap.snap();
                glassCap.idleSnapPending = false;
            }
        }
    }

    property real lastW: 0
    property real lastH: 0
    function sizeMoved() {
        var first = lastW <= 0 || lastH <= 0;          // the first real size is not a change
        var changed = Math.abs(width - lastW) >= 1 || Math.abs(height - lastH) >= 1;
        if (width > 0 && height > 0) { lastW = width; lastH = height; }
        if (!first && changed && cap.want !== null) {
            if (paceIdle && wantLive) triggerBurst();
            if (fx) {
                if (!settling && keep.on && glassCap.hasContent && !fading) keep.scheduleUpdate();     // the last good frame, before it is stretched
                settling = true;
                settleT.restart();
            }
        }
    }
    onWidthChanged: sizeMoved()
    onHeightChanged: sizeMoved()
    onGlassOnChanged: {
        if (!glassOn) keepValid = false;
        else if (paceIdle && wantLive) triggerBurst();
    }
    Timer {
        id: settleT
        interval: glassCap.settleMs
        // still again: whatever went wrong while it moved gets a fresh start (a capture that did die is rebuilt now, not on the watchdog)
        onTriggered: {
            glassCap.settling = false;
            if (glassCap.hold) return;
            cap.heal();
            if (glassCap.paceIdle && glassCap.wantLive) glassCap.triggerBurst();
            if (cap.hasContent !== true) cap.kick();
            else if (!glassCap.streamLive && cap.armed) cap.snap();
        }
    }

    // ── smoothness: crossfade instead of a hard swap ──
    // Every time the picture changes under the glass in one jump (a capture that was rebuilt, a window that finished re-tiling and now has a
    // crisp frame instead of the stretched old one) the new frame fades in over the frozen old one. The capture is never hidden: it keeps
    // 2 % opacity at the least, so Quickshell keeps drawing (and consuming) its frames exactly as before.
    // Where a window has NEVER had a picture yet (a window that just opened, or one that was never handed a capture) the glass must not
    // show the bare wallpaper: a plain window-coloured surface sits there until the first real frame has faded in. After that the kept
    // last frame (`keep`) covers every gap, so the placeholder never shows again for that window.
    property color placeholder: "#1e1e20"
    property bool keepValid: false
    property var lastWant: null
    function updKeep() {
        if (glassCap.hasContent && !fading && !settling && glassOn) {
            keepValid = true;
            if (keep.on) keep.scheduleUpdate();
        }
    }
    Rectangle {
        anchors.fill: parent
        z: -2
        color: glassCap.placeholder
        visible: glassCap.fx && !glassCap.keepValid && !(glassCap.hasContent && !glassCap.fading)
    }
    property int fadeMs: 100
    property real fadeIn: 1
    readonly property bool fading: fadeIn < 0.999
    // The Dock redraws its whole glass chain on every fade step, so the first picture of a window that just reached it replaces
    // the placeholder at once; a picture that comes back after a loss still fades in.
    readonly property real freshFade: paceIdle ? 1 : 0.02
    function beginFade() { fadeAnim.stop(); fadeIn = 0.02; fadeAnim.start(); }
    NumberAnimation { id: fadeAnim; target: glassCap; property: "fadeIn"; from: 0.02; to: 1; duration: glassCap.fadeMs; easing.type: Easing.OutCubic }
    // a picture that is gone for only a blink (the capture failed and came straight back) does not restart the fade
    Timer { id: lostT; interval: 50; onTriggered: { fadeAnim.stop(); glassCap.fadeIn = 0.02; } }
    Connections {
        target: cap
        function onWantChanged() {
            if (cap.want === null) {
                glassCap.keepValid = false;
                glassCap.burstActive = false;
                glassCap.burstStartedAt = 0;
                glassCap.idleSnapCount = 0;
                burstT.stop();
                lostT.stop();
            } else {
                if (cap.want !== glassCap.lastWant) {
                    glassCap.lastWant = cap.want;
                    glassCap.keepValid = false;
                    // this window starts at the current size, so already its first resize counts as one
                    glassCap.lastW = glassCap.width;
                    glassCap.lastH = glassCap.height;
                    lostT.stop();
                    if (glassCap.fx) { fadeAnim.stop(); glassCap.fadeIn = glassCap.freshFade; }
                }
                if (glassCap.paceIdle && glassCap.wantLive) glassCap.triggerBurst();
            }
        }
        function onHeldChanged() {
            if (cap.held !== null && glassCap.paceIdle && glassCap.wantLive) glassCap.triggerBurst();
        }
        function onHasContentChanged() {
            // the first picture of a new capture was taken after the window got there: it is the settled frame, no settle snap
            // needed (motion from here on starts a burst, and the settle snap after it, as usual)
            if (glassCap.hasContent && glassCap.paceIdle && !glassCap.burstActive) glassCap.idleSnapCount = glassCap.idleSnapLimit;
            if (!glassCap.fx) return;
            if (glassCap.hasContent) {
                lostT.stop();
                if (glassCap.fadeIn < 0.999 && !fadeAnim.running) fadeAnim.start();
            } else {
                lostT.restart();
            }
        }
        function onImplicitWidthChanged() { if (glassCap.hasContent && glassCap.keepOk) glassCap.updKeep(); }
        function onImplicitHeightChanged() { if (glassCap.hasContent && glassCap.keepOk) glassCap.updKeep(); }
        // `live` dropping is the end of a frame request: a single shot (snap(), also the one after a resize) or a stream that stopped.
        // That frame lands a moment later, so the kept copy is due once more (see keepT).
        // Only restart a running keepT on the false -> true transition of keepDue
        // (e.g. a live stream stopping) so rapid <500 ms snaps cannot starve the keep copy indefinitely.
        function onLiveChanged() {
            if (!cap.live) {
                if (glassCap.idleSnapPending && glassCap.keepValid && (glassCap.idleSnapCount % 4) !== 0) return;
                const wasDue = glassCap.keepDue;
                glassCap.askedAt = Date.now();
                glassCap.keepDue = true;
                if (!wasDue && !glassCap.streamLive && keepT.running) keepT.restart();
            }
        }
    }
    Component.onCompleted: {
        if (fx) fadeIn = freshFade;
        if (paceIdle && wantLive && !hold && cap.want !== null) triggerBurst();
    }

    // The kept copy follows the capture at most 0.5 s behind. An active stream (`streamLive`) changes on any frame, so its copy is refreshed twice a second.
    // A single-shot or idle-paced capture only changes when a frame was asked for: its copy is refreshed once after the request, when that
    // frame has landed, and then rests (each refresh redraws the whole glass chain, for nothing while the picture stands still). Each time the
    // copy may refresh again (glass back on, picture back, fade / resize over, visible again) it is refreshed once via onKeepOkChanged.
    readonly property bool keepOk: keep.on && glassCap.glassOn && glassCap.hasContent && !glassCap.fading && !glassCap.settling && cap.want !== null && glassCap.visible
    property bool keepDue: false        // single shot: a frame was asked for that the copy has not taken yet
    property real askedAt: 0
    onKeepOkChanged: {
        if (keepOk) {
            keepValid = true;
            if (!streamLive) {
                keep.scheduleUpdate();
                // If the single-shot frame was already requested long enough ago, this refresh already captured it.
                if (keepDue && Date.now() - askedAt >= 250) keepDue = false;
            }
        }
    }
    Timer {
        id: keepT
        interval: 500; repeat: true; triggeredOnStart: glassCap.streamLive
        running: glassCap.keepOk && (glassCap.streamLive || glassCap.keepDue)
        onTriggered: {
            keep.scheduleUpdate();
            // Clear keepDue on the first tick after the single-shot request (~500 ms with jitter margin)
            // instead of firing a second redundant tick at 1000 ms.
            if (!glassCap.streamLive && Date.now() - glassCap.askedAt >= interval - 30) glassCap.keepDue = false;
        }
    }

    SafeCapture {
        id: cap
        anchors.fill: parent
        wantLive: glassCap.streamLive && !glassCap.settling && !glassCap.hold && !glassCap.startPending && !glassCap.retiling
        hold: glassCap.settling || glassCap.hold
        retiling: glassCap.retiling
        opacity: (cap.held !== null && cap.held === cap.want) ? glassCap.fadeIn : 0.02
    }

    // The last good frame of the window, drawn UNDER the live capture. It refreshes only while the capture has a picture; when the picture
    // goes away (Hyprland ended the capture while a tiled window was re-laid out) it keeps the last frame, and shows it until the new
    // capture has one. It is a plain sibling of the capture (the capture is still drawn normally: no hideSource, nothing is frozen), and
    // it is faded out (not hidden: a hidden source frees its texture) while the capture has a picture, so translucent windows (a terminal
    // with background opacity) are not blended twice.
    // ON by default (this is the fix for the glass flashing to the bare wallpaper when a tiled window opens / re-tiles while a menu or the
    // Control Center is open). An earlier version of this idea (capture hidden, drawn only through the source) crashed the shell on Hyprland
    // ("wl_display#1: error 0: invalid object NN"); this one never hides the capture and never touches its source, it only copies what the
    // capture draws. MACSHELL_KEEP=0 (environment) switches it off again if it ever misbehaves.
    ShaderEffectSource {
        id: keep
        readonly property bool on: glassCap.fx ? Quickshell.env("MACSHELL_KEEP") !== "0" : Quickshell.env("MACSHELL_KEEP") === "1"
        anchors.fill: parent
        z: -1
        sourceItem: (on && glassCap.glassOn) ? cap : null
        textureSize: Qt.size(Math.max(1, Math.round(glassCap.width * 0.5)), Math.max(1, Math.round(glassCap.height * 0.5)))
        hideSource: false
        visible: on && glassCap.keepValid && glassCap.glassOn
        // NOT live: copying every window's capture into a second texture on every frame doubled the GPU work of the glass (the lag when a
        // menu / Control Center opens over several windows). The copy is refreshed by keepT (a stream twice a second, a single shot after its
        // new frame), and right before the window is resized or a fade ends (when it matters), so after a loss the kept frame is at most half a
        // second old.
        live: false
        opacity: (glassCap.hasContent && !glassCap.fading) ? 0.001 : 1
        recursive: false
    }
}
