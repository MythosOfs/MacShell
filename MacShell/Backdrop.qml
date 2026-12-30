import QtQuick
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall
import Quickshell

                    Item {
    property var barRef: null
    property var uiRef: null
    property var winRef: null
    // the screen's shared state (window list, desktop-icon layout, wallpaper decode key): see BackdropPool.qml.
    // This view only draws it into its own window (textures cannot cross windows).
    // read once: a binding that runs again while an unplugged monitor's window is torn down must not touch the dead screen
    readonly property string scrName: winRef ? winRef.scrName : ""
    readonly property real scrW: winRef ? winRef.scrW : 0
    readonly property real scrH: winRef ? winRef.scrH : 0
    property var pool: barRef && scrName !== "" ? barRef.backdropPool(scrName) : null
    property bool primary: false       // the bar's own view: publishes its flattened copy as pool.texture
    readonly property Item texture: flatSrc
    property var attachedPool: null
    // leave a pool; one that is being destroyed (its screen was unplugged) has no methods left and needs no cleanup
    function leavePool(p) {
        if (!p || typeof p.detach !== "function") return;
        p.detach(flatRoot);
        if (p.texture === flatSrc) p.texture = null;
    }
    function bindPool() {
        if (attachedPool === pool) return;
        leavePool(attachedPool);
        attachedPool = pool;
        if (pool) {
            pool.attach(flatRoot);
            if (primary) pool.texture = flatSrc;
        }
    }
    onPoolChanged: bindPool()
    onPrimaryChanged: if (primary && attachedPool) attachedPool.texture = flatSrc
    Component.onCompleted: bindPool()
    Component.onDestruction: leavePool(attachedPool)
    // does this view still hold the capture of row q of the shared model? (the pool's sweep waits for every view)
    function holdsCapture(q) { var it = bd.repItem(wrep, q); return !!(it && it.cap && it.cap.held !== null); }
            Component {
                id: capComp
                // SafeCapture: the source outlives `want` by a moment, so a capture is never destroyed with a frame in flight
                // (that was the "closed a window right after opening it -> the shell dies" crash)
                GlassCapture {
                id: sv
                property var gw: parent && parent.parent ? parent.parent : null
                anchors.fill: parent
                placeholder: barRef.darkMode ? "#1e1e20" : "#f2f2f7"
                glassOn: gw.captureActive && bd.hostShown && flatRoot.needed
                want: gw.captureActive ? gw.tl : null
                // While a screen recording / screen share runs the window captures sit out (barRef.captureQuiet). `hush` follows it
                // with a random 0.6 s spread, so dozens of captures never start or stop in the same instant (that burst, with a
                // recorder pulling frames at the same time, is what the compositor choked on).
                property bool hush: barRef.captureQuiet
                Connections {
                    target: barRef
                    function onCaptureQuietChanged() { hushT.interval = 20 + Math.random() * 600; hushT.restart(); }
                }
                Timer { id: hushT; onTriggered: sv.hush = barRef.captureQuiet }
                hold: barRef.captureHeld || barRef.backdropDraining || sv.hush || gw.gone || gw.closing
                retiling: !!barRef.hub && barRef.hub.retiling
                // REAL-TIME: with glassRealtime every capture stays live all the time, so a popover opens on
                // frames that are already current and nothing is torn down / restarted when it opens (the restart
                // is what used to show the bare wallpaper first). Backdrops that live in a window which is
                // hidden right now (Spotlight, switcher, ...) stay detached until their overlay is actually shown.
                // While recording only the windows behind visible glass stay live (so the glass is real-time exactly where you see it,
                // e.g. a video behind the Control Center), every other window sits out.
                // Without real-time glass only windows behind an open popover stream, and only while they change (bd.stripFlow);
                // otherwise, and for the glass bar alone, 4 Hz snaps are enough.
                // Real-time glass with only the bar on screen streams just the windows the bar shows, and only while they change (bd.stripFlow).
                wantLive: gw.captureActive && !gw.gone && !barRef.captureHeld && !barRef.backdropDraining && flatRoot.streamOk && (!sv.hush || gw.onGlass)
                          && (barRef.glassRealtime && flatRoot.needed ? (!flatRoot.stripOnly || (gw.onStrip && bd.stripFlow)) : (flatRoot.needed && gw.onGlass && (bd.stripFlow || !bd.stripPaced)))
                // a panel / menu just opened: every stream behind it starts afresh (a stream that died while the windows were
                // re-tiled would otherwise leave the wallpaper behind the glass), and while it stays open the windows behind it
                // are re-armed now and then, so the glass keeps following them (opening an app next to them, a resize, ...)
                Connections {
                    target: uiRef
                    function onAnyVisibleChanged() { if (uiRef.anyVisible && bd.hostShown && !barRef.captureHeld) sv.heal(); }
                }
                Timer {
                    interval: 1500; repeat: true
                    running: sv.wantLive && uiRef.anyVisible && gw.onGlass
                    onTriggered: sv.nudge()
                }
                onHeldChanged: {
                    // a brand-new capture grabs its first frame immediately instead of waiting for the timer
                    // (a short delay: asking before the capture context exists only logged "no recording context is ready")
                    if (held !== null && !wantLive && !sv.hush && !barRef.captureHeld && !barRef.backdropDraining) firstShot.restart();
                }
                Timer {
                    id: firstShot
                    interval: 90
                    onTriggered: { if (!sv.wantLive) sv.snap(); }
                }
                // single captures: hidden backdrops stay detached; visible bar backdrop refreshes at 4 Hz behind active glass
                // or 0.7 Hz while idle so menus open on warm frames. While bd paces an open panel, windows no glass shows stay at the idle
                // rate, and once the panel rests bd snaps the others together (each frame redraws the panel).
                readonly property bool busy: bd.hostShown && ((flatRoot.needed && !bd.stripPaced) || (barRef.barGlass && gw.y < barRef.barH + 40))
                Timer {
                    interval: sv.hush ? 1500 : (sv.busy && !barRef.glassRealtime ? 250 : 3000); repeat: true
                    running: gw.captureActive && !(barRef.glassRealtime && gw.onStrip) && !barRef.captureHeld && !barRef.backdropDraining && !sv.wantLive && sv.armed
                             && !(bd.stripPaced && !bd.stripFlow && (gw.paced || gw.onStrip))
                             && (!sv.hush || (bd.hostShown && flatRoot.needed))
                    onTriggered: sv.snap()
                }
                }
            }
                        id: flatRoot
                        opacity: 0
                        property alias hostShown: bd.hostShown
                        property alias region: bd.region
                        property alias regionOnly: bd.regionOnly
                        property alias captureDemand: bd.captureDemand
                        property bool streamOk: true
                        // false = nothing is drawing the glass right now (no menu open, no glass bar, no volume popup): the flattened copy below then
                        // stops re-rendering the whole screen every frame (with real-time glass every window streams, so it used to do that all day)
                        property bool needed: true
                        // true while only the glass menu bar draws (no popover, panel or toast): the flattened copy then covers just the strip the bar refracts
                        property bool stripOnly: false
                        readonly property real stripH: Math.min(height, barRef.barH + 96)
                        // does this view draw more of the backdrop than the bar's strip? (see BackdropPool.readDepth)
                        readonly property bool readsAll: hostShown && (captureDemand || !stripOnly)
                        onReadsAllChanged: if (readsAll && attachedPool) attachedPool.catchUp()
                        // the glass only reads this copy through a blur of >= 4 px: half the physical resolution (0.5 × window DPR) needs a quarter of the VRAM; 0 = Qt default (logical size × DPR)
                        readonly property real ts: barRef.glassBlur >= 4 ? 0.5 * winRef.devicePixelRatio : 0
                        x: 0; y: 0
                        width: flatRoot.scrW
                        height: flatRoot.scrH
                        // opaque base: captures of translucent windows carry alpha < 1, and the glass shader passes that alpha on (the pane would show the real screen)
                        Rectangle { x: -160; y: -160; width: parent.width + 320; height: parent.height + 320; color: "#000000" }
                        ShaderEffectSource {
                            id: flatSrc
                            x: 0; y: 0
                            width: parent.width
                            height: flatRoot.stripOnly ? flatRoot.stripH : parent.height
                            sourceRect: Qt.rect(0, 0, width, height)
                            textureSize: flatRoot.ts > 0 ? Qt.size(Math.round(width * flatRoot.ts), Math.round(height * flatRoot.ts)) : Qt.size(0, 0)
                            sourceItem: flatRoot.flatReleased ? null : bd
                            live: flatRoot.flatReleasing || (bd.hostShown && flatRoot.needed)
                            hideSource: false
                        }
                        // Nothing draws this glass and its window is hidden: after a grace the screen-sized copy above gives its
                        // texture back. Qt frees a layer only when its source goes away while the layer was last synced live, so
                        // the copy is made live first and its source is dropped only after two more frames of this window (the
                        // first may have been synced before the switch); it stays live a moment longer so the empty source is
                        // synced live too. Showing the glass again brings the source back and re-renders it.
                        readonly property bool flatIdle: !flatRoot.needed
                        property bool flatReleasing: false
                        property bool flatReleased: false
                        property int flatFrames: 0
                        onFlatIdleChanged: if (!flatIdle) { flatDrainT.stop(); flatDropT.stop(); flatReleasing = false; flatReleased = false; }
                        Timer { id: flatDrainT; interval: 5000; running: flatRoot.flatIdle && !flatRoot.flatReleasing && !flatRoot.flatReleased; onTriggered: { flatRoot.flatFrames = 0; flatRoot.flatReleasing = true; } }
                        Connections {
                            target: flatRoot.flatReleasing && !flatRoot.flatReleased ? flatSrc.Window.window : null
                            function onFrameSwapped() {
                                if (++flatRoot.flatFrames < 2) { flatSrc.update(); return; }
                                flatRoot.flatReleased = true;
                                flatDropT.restart();
                            }
                        }
                        Timer { id: flatDropT; interval: 250; onTriggered: flatRoot.flatReleasing = false }
                        // Edge padding is handled by mirrorUV() in liquidglass.frag: the shader mirror-addresses
                        // samples outside the backdrop instead of us paying for four extra edge ShaderEffectSource
                        // mirror FBOs around every screen edge.
                    Item {
                        id: bd
                        // never drawn on screen: only captured by the glass (a ShaderEffectSource ignores its source's own
                        // opacity). Without this, window captures (e.g. Spotify's player) showed through the panel mid-animation.
                        opacity: 0
                        property bool hostShown: true      // false while the window hosting this backdrop is hidden (set by its Loader)
                        property rect region: Qt.rect(0, 0, 0, 0)      // the glass that is on screen right now (set by its Loader); windows behind it stay live while recording
                        property bool regionOnly: false    // overlay backdrops (Spotlight, switcher, OSD, wallpaper picker) only capture windows overlapping `region` while visible
                        property bool captureDemand: true  // false while idle with glassRealtime off: only windows directly behind the bar stay captured until hover/popover
                        x: 0; y: 0
                        width: flatRoot.scrW
                        height: flatRoot.scrH

                        Rectangle {
                            z: -3
                            anchors.fill: parent
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: "#2f6bff" }
                                GradientStop { position: 0.5; color: "#b44cff" }
                                GradientStop { position: 1.0; color: "#ff8a3d" }
                            }
                        }
                        Image {
                            z: -2
                            anchors.fill: parent
                            visible: status === Image.Ready
                            source: FileUrl.fromPath(GlassWall.file(barRef.hub, barRef.wallpaperFor(flatRoot.scrName), sourceSize.width))
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                            sourceSize.width: flatRoot.ts > 0 ? bd.width * flatRoot.ts : bd.width
                            smooth: true
                        }
                        // animated wallpaper: plays behind the glass (menus, bar, Spotlight, switcher) only while "Animated wallpaper in glass" is on
                        // (barRef.glassVideo is "" otherwise, and then no decoder exists at all). Shared with mirrored widgets below via keepVisible.
                        LiveWall {
                            id: barLiveWall
                            z: -2
                            anchors.fill: parent
                            role: bd.regionOnly ? "bar-overlay" : "bar"
                            video: barRef.glassVideo
                            live: true
                            keepVisible: true
                            priority: 10
                            preferred: Quickshell.screens.length > 0 && flatRoot.scrName === Quickshell.screens[0].name
                            paused: !bd.hostShown || barRef.gaming || barRef.screenCovered[flatRoot.scrName] === true
                        }

                        // One wallpaper capture + blur for the mirrored desktop widgets on this screen.
                        Loader {
                            id: widgetGlassSource
                            active: !!(barRef.hub && barRef.hub.widgets && Quickshell.screens.length > 0
                                       && winRef && winRef.modelData
                                       && flatRoot.scrName === Quickshell.screens[0].name
                                       && barRef.hub.widgets.glassUsersOn(flatRoot.scrName) > 0)
                            sourceComponent: WidgetGlassSource {
                                screenW: flatRoot.scrW
                                screenH: flatRoot.scrH
                                wallUrl: FileUrl.fromPath(GlassWall.file(barRef.hub, barRef.wallpaperFor(flatRoot.scrName), screenW * 0.5))
                                wallVideo: barRef.glassVideo
                                sharedWall: barLiveWall
                                glassBlur: barRef.hub.widgets.glassBlur
                                hasGlassWidgets: !flatRoot.flatReleased
                            }
                        }

                        // the desktop widgets (they sit on the desktop layer, below every window), drawn from the same
                        // content as the real ones, so the glass shows them under the live windows
                        Repeater {
                            model: (barRef.hub && barRef.hub.widgets && Quickshell.screens.length > 0 && flatRoot.scrName === Quickshell.screens[0].name)
                                   ? barRef.hub.widgets.model : null
                            delegate: Item {
                                id: mw
                                required property string wid
                                required property string wtype
                                required property string wsrc
                                required property string wstyle
                                required property string wsize
                                required property string wmode
                                required property real wx
                                required property real wy
                                z: -1
                                x: wx; y: wy
                                width: barRef.hub.widgets.dims(wsize)[0]
                                height: barRef.hub.widgets.dims(wsize)[1]
                                // by URL, created only for a placed widget: a `WidgetVisual {}` here compiles every widget file at shell startup
                                Loader {
                                    id: wvL
                                    anchors.fill: parent
                                    Component.onCompleted: wvL.setSource(Qt.resolvedUrl("WidgetVisual.qml"), {
                                        host: Qt.binding(function () { return barRef.hub.widgets; }),
                                        sharedWall: barLiveWall,
                                        glassSource: Qt.binding(function () { return widgetGlassSource.item; }),
                                        wtype: Qt.binding(function () { return mw.wtype; }), wstyle: Qt.binding(function () { return mw.wstyle; }),
                                        wsize: Qt.binding(function () { return mw.wsize; }), wmode: Qt.binding(function () { return mw.wmode; }),
                                        wsrc: Qt.binding(function () { return mw.wsrc; }),
                                        sx: Qt.binding(function () { return mw.x; }), sy: Qt.binding(function () { return mw.y; }),
                                        sname: Qt.binding(function () { return flatRoot.scrName; }),
                                        sw: Qt.binding(function () { return flatRoot.scrW; }), sh: Qt.binding(function () { return flatRoot.scrH; })
                                    })
                                }
                            }
                        }

                        // the desktop icons (files, folders, apps), same layout as the real desktop (pool.deskLayout), so the glass shows them too
                        Repeater {
                            model: (barRef.hub && barRef.hub.desktop && barRef.hub.desktop.enabled) ? barRef.hub.desktop.items : null
                            // by URL, created only for an existing icon, so DesktopIcon.qml is not compiled at shell startup
                            delegate: Loader {
                                id: di
                                required property var modelData
                                readonly property var place: flatRoot.pool ? flatRoot.pool.deskLayout[modelData.name] || null : null
                                visible: place !== null
                                z: -1
                                x: place ? place.x : 0
                                y: place ? place.y : 0
                                width: barRef.hub.desktop.cellW; height: barRef.hub.desktop.cellH
                                Component.onCompleted: di.setSource(Qt.resolvedUrl("DesktopIcon.qml"), {
                                    item: Qt.binding(function () { return di.modelData; }),
                                    fam: Qt.binding(function () { return barRef.fontFamily; }),
                                    iconSize: Qt.binding(function () { return barRef.hub.desktop.iconSize; }),
                                    iconUrl: Qt.binding(function () { return barRef.hub.desktop.iconSourceFor(di.modelData); })
                                })
                            }
                        }

                        // one delegate per window behind the glass, over the screen's shared list (pool.model)
                        Repeater {
                            id: wrep
                            model: flatRoot.pool ? flatRoot.pool.model : null
                            delegate: Item {
                                id: gw
                                required property string addr
                                required property real wx
                                required property real wy
                                required property real ww
                                required property real wh
                                required property real wz
                                required property bool gone      // window closed: capture is released first, the item is swept shortly after
                                required property int index
                                property var cap: capL.item
                                x: wx; y: wy; width: ww; height: wh; z: wz
                                // a window that left (closed, other workspace) leaves the backdrop at once (its kept frame must not linger)
                                visible: !gone
                                onGoneChanged: if (!gone && cap && !cap.wantLive && cap.armed) cap.snap()
                                // staggered start: when many windows appear in the same instant (a workspace switch, a batch of apps) their captures
                                // begin 25 ms apart instead of all together (a burst of first-frame requests is what the compositor chokes on)
                                property bool startOk: false
                                Timer { id: startT; interval: Math.min(200, 25 * gw.index); onTriggered: gw.startOk = true }
                                Component.onCompleted: { stripCount.restart(); if (gw.index <= 0) startOk = true; else startT.start(); }
                                // Hyprland announced this window's close: its capture stops requesting frames at once (the source is kept a moment, see SafeCapture)
                                readonly property bool closing: !!barRef.hub && barRef.hub.closingWins[String(addr || "").replace(/^0x/i, "").trim().toLowerCase()] === true
                                // behind the glass that is on screen right now (popover / panel + refraction margin)?
                                readonly property bool onGlass: {
                                    var r = bd.region;      // read once: every `bd.region` in a binding is a new rect object
                                    return r.width > 0 && x < r.x + r.width && x + width > r.x && y < r.y + r.height && y + height > r.y;
                                }
                                readonly property bool overBar: barRef.barGlass && gw.y < barRef.barH
                                // seen through the bar's glass (it reads a little below the bar)
                                readonly property bool onStrip: barRef.barGlass && !gone && gw.y < barRef.barH + 40
                                readonly property bool paced: !gone && (flatRoot.stripOnly ? onStrip : onGlass)     // read by the glass that bd.stripPaced watches
                                onPacedChanged: { if (paced && !bd.regionOnly) bd.flowStrip(); stripCount.restart(); }     // a new capture brings its own first frame
                                Component.onDestruction: if (stripCount) stripCount.restart()
                                onXChanged: if (paced) bd.flowStrip()
                                onYChanged: if (paced) bd.flowStrip()
                                onWidthChanged: if (paced) bd.flowStrip()
                                onHeightChanged: if (paced) bd.flowStrip()
                                readonly property bool captureActive: bd.hostShown && !barRef.backdropDraining && (bd.regionOnly ? onGlass : (bd.captureDemand || overBar))
                                readonly property var tl: { if (!barRef.hub || gone || closing || !startOk || !captureActive) return null; var t = barRef.hub.tlTick; return barRef.hub.tlFor(addr); }
                                // The capture item is only kept while it is needed (plus a short linger for SafeCapture's grace):
                                // an idle ScreencopyView keeps its last buffer textures alive after the source is released,
                                // so dropping the item returns ~11 MB of VRAM after a popover closes.
                                property bool capLinger: false
                                onCaptureActiveChanged: { if (captureActive) { capLinger = true; capLingerT.stop(); } else if (capLinger) capLingerT.restart(); }
                                Timer { id: capLingerT; interval: 1200; onTriggered: { gw.capLinger = false; Qt.callLater(function () { if (gw.Window.window) gw.Window.window.update(); }); } }
                                Loader {
                                    id: capL
                                    anchors.fill: parent
                                    property string addr: gw.addr
                                    active: gw.captureActive || gw.capLinger
                                    sourceComponent: capComp
                                }
                            }
                        }

                        // Real-time glass, only the bar on screen: every captured frame redraws the bar, which makes Hyprland render, which
                        // completes the next capture, so a window that stands still kept the shell at 60 fps. The windows under the bar
                        // therefore stream while they move or while what the bar shows changes: the strip is measured twice a
                        // second, two seconds without a difference end the stream. From then on a frame is taken every 700 ms, every
                        // third one is measured, and the first difference starts the stream again.
                        // An open panel had the same loop with the windows behind it. It is paced alike without real-time glass: its whole region is
                        // compared, and while the stream rests a frame is taken every 250 ms and every second one is measured.
                        property int stripWindows: 0
                        property bool stripFlow: true
                        property string stripTone: ""
                        property int stripTicks: 0          // flowing: equal results in a row; asleep: frames since the last measurement
                        readonly property bool stripPaced: flatRoot.needed && hostShown && stripWindows > 0 && flatRoot.stripOnly === barRef.glassRealtime
                        Timer {
                            id: stripCount
                            interval: 0
                            onTriggered: {
                                var n = 0;
                                for (var q = 0; q < wrep.count; q++) { var it = bd.repItem(wrep, q); if (it && it.paced) n++; }
                                if (n > bd.stripWindows && !bd.regionOnly) bd.flowStrip();
                                bd.stripWindows = n;
                            }
                        }
                        function flowStrip() { stripTicks = 0; stripTone = ""; stripFlow = true; }
                        // A view that only shows the glass behind its own panel (Spotlight, switcher, ...) opens at rest: its windows were captured
                        // just before, and a stream there kept the window's render loop busy, so every typed letter waited a frame longer.
                        onStripPacedChanged: if (stripPaced) { flowStrip(); if (regionOnly) stripFlow = false; }
                        // another area is another picture, not a change behind the glass
                        property int regionN: 0
                        property int stripMoved: 0          // differences in a row
                        onRegionChanged: { regionN++; if (regionOnly) stripTone = ""; }
                        property var stripProbe: null
                        Loader {
                            active: bd.stripPaced
                            source: Qt.resolvedUrl("ToneProbe.qml")
                            onItemChanged: { bd.stripProbe = item; if (item) { bd.stripProbe.tex = flatSrc; bd.stripProbe.screen = winRef.modelData; bd.stripProbe.diffOnly = true; } }
                        }
                        Timer {
                            interval: bd.stripFlow ? 500 : (flatRoot.stripOnly ? 700 : 250); repeat: true
                            running: bd.stripPaced && !barRef.captureHeld
                            onTriggered: {
                                if (bd.stripFlow) { bd.measureStrip(); return; }
                                for (var q = 0; q < wrep.count; q++) { var it = bd.repItem(wrep, q); if (it && (it.paced || it.onStrip) && it.captureActive && it.cap) it.cap.snap(); }
                                if (++bd.stripTicks >= (flatRoot.stripOnly ? 3 : 2)) { bd.stripTicks = 0; stripSettle.restart(); }
                            }
                        }
                        Timer { id: stripSettle; interval: 100; onTriggered: bd.measureStrip() }     // the frame has landed by then
                        function paneRect() {
                            var x1 = Math.max(0, region.x), y1 = Math.max(0, region.y);
                            return Qt.rect(x1, y1, Math.min(width, region.x + region.width) - x1, Math.min(height, region.y + region.height) - y1);
                        }
                        function measureStrip() {
                            if (!stripProbe) return;
                            var measured = regionN;
                            stripProbe.measure(flatRoot.stripOnly ? Qt.rect(0, 0, width, barRef.barH + 40) : paneRect(), null, function (res) {
                                if (bd.regionOnly && bd.regionN !== measured) return;
                                var t = res ? res.v.toFixed(4) + " " + res.sd.toFixed(4) : "";
                                // at rest one difference is a window's first picture landing late; only a second one in a row is movement
                                bd.stripMoved = t !== bd.stripTone && bd.stripTone !== "" ? bd.stripMoved + 1 : 0;
                                if (t !== bd.stripTone) { if (!bd.regionOnly || bd.stripFlow || bd.stripMoved > 1) bd.flowStrip(); bd.stripTone = t; }
                                else if (bd.stripFlow && ++bd.stripTicks >= 4) { bd.stripTicks = 0; bd.stripFlow = false; }
                            });
                        }

                        // The layout changed (a window opened / closed / was re-tiled): Hyprland fails the running captures of the windows that
                        // moved. About 0.3 / 0.6 / 0.9 s later, every capture that lost its picture is rebuilt at once (no waiting for the watchdog) and
                        // every other one takes a fresh frame, so the glass follows the windows while they slide into place.
                        property int settleN: 0
                        // off unless MACSHELL_BURST=1 is set in the environment: the extra rebuilds / frames right after a layout change are experimental
                        function burst() { if (Quickshell.env("MACSHELL_BURST") !== "1" || !bd.hostShown || !flatRoot.needed || barRef.captureHeld) return; settleN = 0; glassSettle.restart(); }
                        function repItem(rep, i) { return rep ? rep.itemAt(i) : null; }
                        function rearm() {
                            if (barRef.captureHeld || barRef.backdropDraining) return;
                            for (var q = 0; q < wrep.count; q++) {
                                var it = repItem(wrep, q);
                                if (it && it.cap && !it.gone && it.captureActive) { it.cap.kick(); it.cap.snap(); }
                            }
                        }
                        Timer {
                            id: glassSettle
                            interval: 200; repeat: true
                            onTriggered: { bd.rearm(); if (++bd.settleN >= 4) stop(); }
                        }
                        // MACSHELL_CAPLOG=1: while a menu is open, twice a second, one line per window behind the glass (see GlassCapture)
                        Timer {
                            interval: 500; repeat: true
                            running: Quickshell.env("MACSHELL_CAPLOG") === "1" && uiRef.anyVisible
                            onTriggered: {
                                var out = [];
                                for (var q = 0; q < wrep.count; q++) {
                                    var it = repItem(wrep, q), c = it ? it.cap : null;
                                    if (!it || !c) continue;
                                    out.push(String(it.addr).slice(-5) + " " + Math.round(it.width) + "x" + Math.round(it.height)
                                             + " tl=" + (it.tl ? "y" : "NULL") + " held=" + (c.held ? "y" : "n") + " pic=" + (c.hasContent ? "y" : "n")
                                             + " live=" + (c.wantLive ? "y" : "n") + " settling=" + (c.settling ? "y" : "n") + " rebuild=" + (c.reviving ? "y" : "n")
                                             + " dead=" + (c.dead ? "y" : "n") + " tries=" + c.tries + " gone=" + (it.gone ? "y" : "n"));
                                }
                                console.log("[glass] " + out.length + " windows | " + out.join(" | "));
                            }
                        }
                        // take a brand-new frame of every window (after the bar changed size and the windows moved / resized)
                        function recapture() {
                            for (var q = 0; q < wrep.count; q++) {
                                var it = repItem(wrep, q);
                                if (it && it.cap) it.cap.snap();
                            }
                        }
                        // the bar changed size: the pool re-synced the window list, now take fresh frames
                        Connections {
                            target: flatRoot.pool
                            function onRelaid() { bd.recapture(); }
                        }
                        Connections {
                            target: barRef
                            function onGlassClientsChanged() { if (bd.hostShown) bd.burst(); }
                        }
                    }
                    }
