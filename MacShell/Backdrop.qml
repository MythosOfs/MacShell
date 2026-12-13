import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Networking
import Quickshell.Bluetooth
import Quickshell.Wayland
import Quickshell.Services.SystemTray
import Quickshell.Services.UPower
import Quickshell.Services.Pipewire
import Quickshell.Services.Mpris
import Quickshell.Services.Notifications
import "BluetoothModel.js" as BluetoothModel
import "EmojiData.js" as EmojiData
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "MenuBar.js" as MenuBar
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "Spotlight.js" as Spotlight
import "DesktopWidgets.js" as DesktopWidgets
import "OsdKinds.js" as OsdKinds
import "SettingsSig.js" as SettingsSig
import "shared"

                    Item {
    property var barRef: null
    property var uiRef: null
    property var winRef: null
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
                        // the glass only reads this copy through a blur of >= 8 px: half the physical resolution (0.5 × window DPR) needs a quarter of the VRAM; 0 = Qt default (logical size × DPR)
                        readonly property real ts: barRef.glassBlur >= 8 ? 0.5 * winRef.devicePixelRatio : 0
                        x: 0; y: 0
                        width: winRef.modelData.width
                        height: winRef.modelData.height
                        Rectangle { x: -160; y: -160; width: parent.width + 320; height: parent.height + 320; color: "#000000" }
                        ShaderEffectSource {
                            id: flatSrc
                            anchors.fill: parent
                            textureSize: flatRoot.ts > 0 ? Qt.size(Math.round(width * flatRoot.ts), Math.round(height * flatRoot.ts)) : Qt.size(0, 0)
                            sourceItem: bd
                            live: bd.hostShown && flatRoot.needed
                            hideSource: false
                        }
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
                        width: winRef.modelData.width
                        height: winRef.modelData.height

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
                            source: barRef.fileUrl(barRef.wallpaperFor(winRef.modelData.name))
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
                            preferred: Quickshell.screens.length > 0 && winRef.modelData.name === Quickshell.screens[0].name
                            paused: !bd.hostShown || barRef.gaming || barRef.screenCovered[winRef.modelData.name] === true
                        }

                        // One wallpaper capture + blur for the mirrored desktop widgets on this screen.
                        Loader {
                            id: widgetGlassSource
                            active: !!(barRef.hub && barRef.hub.widgets && Quickshell.screens.length > 0
                                       && winRef.modelData.name === Quickshell.screens[0].name
                                       && barRef.hub.widgets.glassUsersOn(winRef.modelData.name) > 0)
                            sourceComponent: WidgetGlassSource {
                                screenW: winRef.modelData.width
                                screenH: winRef.modelData.height
                                wallUrl: barRef.fileUrl(barRef.wallpaperFor(winRef.modelData.name))
                                wallVideo: barRef.glassVideo
                                sharedWall: barLiveWall
                                glassBlur: barRef.hub.widgets.glassBlur
                            }
                        }

                        // the desktop widgets (they sit on the desktop layer, below every window), drawn from the same
                        // content as the real ones, so the glass shows them under the live windows
                        Repeater {
                            model: (barRef.hub && barRef.hub.widgets && Quickshell.screens.length > 0 && winRef.modelData.name === Quickshell.screens[0].name)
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
                                WidgetVisual {
                                    anchors.fill: parent
                                    host: barRef.hub.widgets
                                    sharedWall: barLiveWall
                                    glassSource: widgetGlassSource.item
                                    wtype: mw.wtype; wstyle: mw.wstyle; wsize: mw.wsize; wmode: mw.wmode; wsrc: mw.wsrc
                                    sx: mw.x; sy: mw.y
                                    sname: winRef.modelData.name; sw: winRef.modelData.width; sh: winRef.modelData.height
                                }
                            }
                        }

                        // the desktop icons (files, folders, apps), same layout as the real desktop, so the glass shows them too
                        property var deskLayout: {
                            var d = barRef.hub ? barRef.hub.desktop : null;
                            if (!d || !d.enabled || Quickshell.screens.length === 0) return ({});
                            var wd = barRef.hub.widgets;
                            var _items = d.items.length, _places = d.places, _rev = wd ? wd.rev : 0, _scale = wd ? wd.widgetScale : 1;
                            return d.computeLayout(winRef.modelData.name, bd.width, bd.height);
                        }
                        Repeater {
                            model: (barRef.hub && barRef.hub.desktop && barRef.hub.desktop.enabled) ? barRef.hub.desktop.items : null
                            delegate: DesktopIcon {
                                id: di
                                required property var modelData
                                readonly property var place: bd.deskLayout[modelData.name] || null
                                visible: place !== null
                                z: -1
                                x: place ? place.x : 0
                                y: place ? place.y : 0
                                width: barRef.hub.desktop.cellW; height: barRef.hub.desktop.cellH
                                item: modelData
                                fam: barRef.fontFamily
                                iconSize: barRef.hub.desktop.iconSize
                                source: barRef.hub.desktop.iconSourceFor(modelData)
                            }
                        }

                        ListModel { id: wm }
                        Repeater {
                            id: wrep
                            model: wm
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
                                property alias cap: sv
                                x: wx; y: wy; width: ww; height: wh; z: wz
                                // a window that left (closed, other workspace) leaves the backdrop at once (its kept frame must not linger)
                                visible: !gone
                                onGoneChanged: if (!gone && !sv.wantLive && sv.armed) sv.snap()
                                // staggered start: when many windows appear in the same instant (a workspace switch, a batch of apps) their captures
                                // begin 25 ms apart instead of all together (a burst of first-frame requests is what the compositor chokes on)
                                property bool startOk: false
                                Timer { id: startT; interval: Math.min(200, 25 * gw.index); onTriggered: gw.startOk = true }
                                Component.onCompleted: { if (gw.index <= 0) startOk = true; else startT.start(); }
                                // Hyprland announced this window's close: its capture stops requesting frames at once (the source is kept a moment, see SafeCapture)
                                readonly property bool closing: !!barRef.hub && barRef.hub.closingWins[String(addr || "").replace(/^0x/i, "").trim().toLowerCase()] === true
                                // behind the glass that is on screen right now (popover / panel + refraction margin)?
                                readonly property bool onGlass: bd.region.width > 0 && x < bd.region.x + bd.region.width && x + width > bd.region.x
                                                                && y < bd.region.y + bd.region.height && y + height > bd.region.y
                                readonly property bool overBar: barRef.barGlass && gw.y < barRef.barH
                                readonly property bool captureActive: bd.hostShown && !barRef.backdropDraining && (bd.regionOnly ? onGlass : (bd.captureDemand || overBar))
                                readonly property var tl: { if (!barRef.hub || gone || closing || !startOk || !captureActive) return null; var t = barRef.hub.tlTick; return barRef.hub.tlFor(addr); }
                                // SafeCapture: the source outlives `want` by a moment, so a capture is never destroyed with a frame in flight
                                // (that was the "closed a window right after opening it -> the shell dies" crash)
                                GlassCapture {
                                    id: sv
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
                                    // REAL-TIME: with glassRealtime every capture stays live all the time, so a popover opens on
                                    // frames that are already current and nothing is torn down / restarted when it opens (the restart
                                    // is what used to show the bare wallpaper first). Backdrops that live in a window which is
                                    // hidden right now (Spotlight, switcher, ...) stay detached until their overlay is actually shown.
                                    // While recording only the windows behind visible glass stay live (so the glass is real-time exactly where you see it,
                                    // e.g. a video behind the Control Center), every other window sits out.
                                    // Without real-time glass only windows behind an open popover stream; the glass bar alone uses the 4 Hz snaps below.
                                    wantLive: gw.captureActive && !gw.gone && !barRef.captureHeld && !barRef.backdropDraining && flatRoot.streamOk && (!sv.hush || gw.onGlass) && (barRef.glassRealtime || (flatRoot.needed && gw.onGlass))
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
                                    // or 0.7 Hz while idle so menus open on warm frames.
                                    readonly property bool busy: bd.hostShown && (flatRoot.needed || (barRef.barGlass && gw.y < barRef.barH + 40))
                                    Timer {
                                        interval: sv.hush ? 1500 : (sv.busy ? 250 : 3000); repeat: true
                                        running: gw.captureActive && !barRef.captureHeld && !barRef.backdropDraining && !sv.wantLive && sv.armed
                                                 && (!sv.hush || (bd.hostShown && flatRoot.needed))
                                        onTriggered: sv.snap()
                                    }
                                }
                            }
                        }

                        // The layout changed (a window opened / closed / was re-tiled): Hyprland fails the running captures of the windows that
                        // moved. About 0.3 / 0.6 / 0.9 s later, every capture that lost its picture is rebuilt at once (no waiting for the watchdog) and
                        // every other one takes a fresh frame, so the glass follows the windows while they slide into place.
                        property int settleN: 0
                        // off unless MACSHELL_BURST=1 is set in the environment: the extra rebuilds / frames right after a layout change are experimental
                        function burst() { if (Quickshell.env("MACSHELL_BURST") !== "1" || !bd.hostShown || !flatRoot.needed || barRef.captureHeld) return; settleN = 0; glassSettle.restart(); }
                        function rearm() {
                            if (barRef.captureHeld || barRef.backdropDraining) return;
                            for (var q = 0; q < wrep.count; q++) {
                                var it = wrep.itemAt(q);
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
                                    var it = wrep.itemAt(q), c = it ? it.cap : null;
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
                                var it = wrep.itemAt(q);
                                if (it && it.cap) it.cap.snap();
                            }
                        }
                        Connections {
                            target: barRef
                            function onBarRelayout() { bd.sync(); bd.recapture(); }
                        }
                        function sync() {
                            var mon = null, i;
                            for (i = 0; i < barRef.monData.length; i++)
                                if (barRef.monData[i].name === winRef.modelData.name) mon = barRef.monData[i];
                            if (!mon) return;
                            var ws = [mon.activeWorkspace ? mon.activeWorkspace.id : -999];
                            if (mon.specialWorkspace && mon.specialWorkspace.id !== 0) ws.push(mon.specialWorkspace.id);
                            var zoneBottom = bd.height;
                            var want = {};
                            var cs = barRef.glassClients;
                            for (var c = 0; c < cs.length; c++) {
                                var cl = cs[c];
                                if (!cl.mapped || cl.hidden || cl.monitor !== mon.id || ws.indexOf(cl.workspace.id) < 0) continue;
                                var x = cl.at[0] - mon.x, y = cl.at[1] - mon.y, w = cl.size[0], h = cl.size[1];
                                if (x + w <= 0 || x >= bd.width || y + h <= 0 || y >= zoneBottom) continue;
                                var z = cl.floating ? 100 - Math.min(cl.focusHistoryID, 90) : 0;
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
                        }
                        // a closed window first lets go of its capture (gone → captureSource null), the item itself is removed a moment later
                        Timer {
                            id: sweep
                            interval: 700
                            onTriggered: {
                                var retry = false;
                                for (var q = wm.count - 1; q >= 0; q--) {
                                    if (!wm.get(q).gone) continue;
                                    var it = wrep.itemAt(q);
                                    if (it && it.cap && it.cap.held !== null) { retry = true; continue; }
                                    wm.remove(q);
                                }
                                if (retry) restart();
                            }
                        }
                        Connections {
                            target: barRef
                            function onGlassClientsChanged() { bd.sync(); if (bd.hostShown) bd.burst(); }
                            function onMonDataChanged() { bd.sync(); }
                        }
                        Component.onCompleted: sync()
                    }
                    }
