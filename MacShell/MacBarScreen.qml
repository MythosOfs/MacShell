// macbar — a macOS Tahoe style menu bar for Hyprland, built on Quickshell.
//
// Part of the combined macbar + macdock shell (see shell.qml). Keep this file, MacDock.qml, shell.qml,
// liquidglass.frag and apple-logo-*.svg together in ~/.config/quickshell/MacShell/ and run:  qs -c MacShell
//
// Settings live in ~/.config/macbar/settings.json (Apple menu → System Settings…, or Control Center → Edit Controls).
// On first run, appearance (dark mode, accent, font, glass tuning, wallpaper) is inherited from macdock's settings.json.
//
// Hyprland (hyprland.conf syntax):
//   windowrule = float, title:^(macbar Settings)$
//   windowrule = center, title:^(macbar Settings)$
//   layerrule  = blur, macspot          (Spotlight is its own layer; the bar itself needs no blur rule)
//   layerrule  = noanim, macosd         (the volume / brightness popup is its own Overlay layer so it shows above fullscreen windows; optional)
//   layerrule  = ignorealpha 0.05, macspot
//   # the bar's background is its own layer ("macbarbg", under the bar): blur it with Hyprland like this
//   layerrule  = blur, macbarbg
//   layerrule  = ignorealpha 0.05, macbarbg
// Hyprland (Lua):
//   hl.layer_rule({ name = "macspot", match = { namespace = "macspot" }, blur = true, ignore_alpha = 0.05, no_anim = true })
//   hl.layer_rule({ name = "macbarbg", match = { namespace = "macbarbg" }, blur = true, ignore_alpha = 0.05, no_anim = true })
//   hl.layer_rule({ name = "macbar", match = { namespace = "macbar" }, no_anim = true })
//
// Optional tools used by the Control Center:
//   nmcli (Wi-Fi / VPN / Ethernet), pactl (audio device routing), hyprctl (keyboard layouts), pw-dump (privacy dots),
//   wf-recorder (screen recording), hyprpicker (color picker), bluetoothctl (Bluetooth), brightnessctl / ddcutil (Display brightness), hyprsunset (Night Shift),
//   systemd-inhibit (Keep Awake), grim + slurp + wl-copy + notify-send (File → Screenshot),
//   man / xdg-open (Help), wl-clipboard + cliphist (Spotlight → Clipboard, Emoji),
//   wtype (only if you set keysViaWtype: true; menu shortcuts are otherwise sent with Hyprland's sendshortcut),
//   rfkill (Airplane mode), dunstctl / makoctl / swaync-client (Focus). Missing tools just do nothing.
//
// Wi-Fi: click the Wi-Fi icon in the bar (or the Wi-Fi tile in Control Center) for a list of nearby networks (nmcli).
//
// Notifications: the bar is also a notification daemon (org.freedesktop.Notifications). Stop dunst / mako / swaync first,
// e.g. `systemctl --user disable --now dunst`, otherwise only one of them can own the D-Bus name. Popups appear top right in
// Liquid Glass; the bell in the bar opens the "Notification system" panel (history, delete, Clear All, Do Not Disturb).
// Test with: notify-send "Fitness" "Move goal achieved"
//
// Spotlight (the search icon) is built in and drawn in Liquid Glass. Bind it to a key with:
//   bind = ALT, space, exec, qs -c MacShell ipc call spotlight toggle
// Hyprland (Lua):
//   hl.bind("ALT + Space", hl.dsp.exec_cmd("qs -c MacShell ipc call spotlight toggle"))
//   Reduced motion: set "reduceMotion": true in ~/.config/macbar/settings.json to turn off Spotlight's pop / stagger / slide animations.
// Wallpapers: Ctrl+Alt+W opens the wallpaper picker (Liquid Glass). Bind it with:
//   hl.bind("CTRL + ALT + W", hl.dsp.exec_cmd("qs -c MacShell ipc call wallpapers toggle"))
//   (hyprlang:  bind = CTRL ALT, W, exec, qs -c MacShell ipc call wallpapers toggle)
// Folder: ~/Pictures/Wallpapers by default (change it inside the picker, or "wallpaperDir" in settings.json).
// Star a wallpaper to pin it to the top. Applied through Noctalia / awww / swww / hyprpaper, or your own "wallpaperCmd" ({} = image path).
// Clipboard history + Emoji live inside Spotlight (the clipboard and smiley buttons next to the search field):
//   needs wl-clipboard + cliphist (this shell starts the `wl-paste --watch cliphist store` watchers itself, unless you already run them).
//   bind = SUPER, V, exec, qs -c MacShell ipc call spotlight clipboard       # Clipboard history (replace any default SUPER+V bind)
//   bind = SUPER, period, exec, qs -c MacShell ipc call spotlight emoji      # Emoji picker
// Hyprland (Lua):
//   hl.bind("SUPER + V", hl.dsp.exec_cmd("qs -c MacShell ipc call spotlight clipboard"))
//   hl.bind("SUPER + period", hl.dsp.exec_cmd("qs -c MacShell ipc call spotlight emoji"))
//   (use the same `qs -c <name>` prefix you use for the Spotlight bind; `ipc call spotlight apps` opens the Applications panel)
// Return pastes the entry into the focused app, Shift+Return only copies it, Delete removes it from the history.
// Files runs filesCmd.
//
// Screenshots (Print key): the screen freezes and dims, drag to select an area (a size badge follows the pointer), release to capture.
// Return/Space = whole screen, Esc or right-click = cancel. Where it is saved (and clipboard / notification) is in System Settings → Menu Bar.
//   bind = , Print, exec, qs -c MacShell ipc call screenshot region
//   bind = SHIFT, Print, exec, qs -c MacShell ipc call screenshot screen
//   bind = ALT, Print, exec, qs -c MacShell ipc call screenshot window
// Hyprland (Lua):
//   hl.bind("Print", hl.dsp.exec_cmd("qs -c MacShell ipc call screenshot region"))
// Optional (no fade on the picker):  layerrule = noanim, macshot   (Lua: hl.layer_rule({ name = "macshot", match = { namespace = "macshot" }, no_anim = true }))
// Needs grim (and wl-clipboard for the clipboard copy).

import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland
import Quickshell.Services.SystemTray
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "MenuBar.js" as MenuBar
import "Spotlight.js" as Spotlight
import "OsdKinds.js" as OsdKinds
import "shared"

Scope {
    id: screenRoot
    property var barRef: null
    property var barBpal: null
    property var barPal: null
    property var barPanelPal: null
    property var barCcPal: null
    property var barClock: null
    property var barScreenshotSearch: null
    property var barWifiAfter: null
    property var barNotifHist: null
    property var barNotifToasts: null

    component BarToneProbe: Loader {
        id: probeLoader
        property var tex: null
        property var probeScreen: null
        property bool usable: false
        sourceComponent: barRef ? barRef.toneProbeComp : null
        onLoaded: {
            item.tex = Qt.binding(function () { return probeLoader.tex; });
            item.screen = Qt.binding(function () { return probeLoader.probeScreen; });
            item.usable = Qt.binding(function () { return probeLoader.usable; });
            barRef.toneProbeAdd(item);
        }
        Component.onDestruction: if (item) barRef.toneProbeDrop(item);
    }
    // The popovers and panels below load their file by URL (setSource in Component.onCompleted), so each file is compiled
    // on first use instead of at startup.
    // popover: built on its first open, dropped again 45 s after it closed (cancelled by reopening)
    component PopLoader: Loader {
        id: popLoader
        property bool open: false
        z: 10
        active: false
        onOpenChanged: if (open) { popIdleT.stop(); active = true; } else popIdleT.restart()
        Timer { id: popIdleT; interval: 45000; onTriggered: if (!popLoader.open) popLoader.active = false }
    }
    // geometry of a PopLoader's popover under the id NotificationPopups looks up (menuPop, cal, trayPop, kbPop)
    component PopGeom: QtObject {
        property var it: null
        readonly property bool visible: !!it && it.visible
        readonly property real x: it ? it.x : 0
        readonly property real y: it ? it.y : 0
        readonly property real width: it ? it.width : 0
        readonly property real height: it ? it.height : 0
    }

        Variants {
            model: (barRef && barRef.settingsReady && barRef.barLayerNeeded) ? Quickshell.screens : []

            Scope {
                id: perScreen
                required property var modelData

            // ═════════ the bar's background lives in its OWN layer (namespace "macbarbg") ═════════
            // Hyprland blurs a whole layer or none of it, and the bar window also carries the popovers, so the bar strip is a separate
            // layer just under the bar: it paints a translucent fill (Settings → Menu Bar → Bar background) and takes no input.
            // Blur it with:  layerrule = blur, macbarbg   +   layerrule = ignorealpha 0.05, macbarbg
            PanelWindow {
                id: barBgWin
                screen: perScreen.modelData
                // Always mapped. Hyprland stacks layers of the same level by the time they were mapped, so a blur layer that was only
                // shown once the opacity went above 0 got mapped AFTER the bar and ended up on top of it: its blur then covered the
                // whole bar (icons and text included). Mapped from the start (declared before the bar) it stays under it. With the
                // fill off it shrinks to 1 px and stays fully transparent, so nothing is blurred.
                visible: true
                readonly property bool fillOn: barRef.barFillOpacity > 0.001 && win.barShown
                readonly property bool separateStrut: !!(barRef.hub && barRef.hub.dock && barRef.hub.dock.isVertical)
                anchors { left: true; right: true; top: true }
                implicitHeight: fillOn ? barRef.barH : 1
                color: "transparent"
                exclusionMode: separateStrut ? ExclusionMode.Ignore : ExclusionMode.Normal
                exclusiveZone: (!separateStrut && barRef.barEnabled && !win.barAutoHidden) ? barRef.barH : 0
                mask: Region { }

                WlrLayershell.namespace: "macbarbg"
                // Top, not Bottom: on Bottom it sat under the windows, so it only ever blurred the wallpaper — over a
                // window there was nothing behind it to blur. It is declared before the bar itself, so it stacks under it.
                WlrLayershell.layer: WlrLayer.Top
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

                Rectangle {
                    anchors.fill: parent
                    color: !barBgWin.fillOn ? "transparent" : Qt.rgba(0.10, 0.10, 0.11, barRef.barFillOpacity)
                }
            }
            // Dedicated top exclusive-zone strut only while a vertical Left/Right Dock reserves an edge,
            // so `barBgWin` and `win` can use ExclusionMode.Ignore and still span 100% of the monitor width.
            PanelWindow {
                id: barStrut
                screen: perScreen.modelData
                visible: barBgWin.separateStrut && barRef.barEnabled && !win.barAutoHidden
                anchors { top: true }
                implicitWidth: 1
                implicitHeight: 1
                color: "transparent"
                exclusionMode: ExclusionMode.Normal
                exclusiveZone: (barBgWin.separateStrut && barRef.barEnabled && !win.barAutoHidden) ? barRef.barH : 0
                mask: Region { }
                WlrLayershell.namespace: "macbarstrut"
                WlrLayershell.layer: WlrLayer.Top
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
            }

            PanelWindow {
                id: win
                property var modelData: perScreen.modelData
                screen: perScreen.modelData

                readonly property bool barAutoHidden: barRef.barEnabled && MenuBar.shouldAutoHideBar(barRef.barAutoHide, barRef.screenFullscreen[perScreen.modelData.name] === true)
                property bool barEdgeHover: false
                readonly property bool barShown: barRef.barEnabled && (!barAutoHidden || barEdgeHover || ui.pop !== "" || ui.anyVisible)
                Timer {
                    id: barAutoHideT
                    interval: 380
                    onTriggered: if (!barRevealEdge.hovered && !barHover.hovered && ui.pop === "") win.barEdgeHover = false
                }

                readonly property int screenH: Math.max(barRef.barH, Math.round(win.modelData && win.modelData.height > 0 ? win.modelData.height : (barRef.barH + barRef.popRoom)))

                anchors { left: true; right: true; top: true }
                // While a menu/popover is open the layer spans the whole monitor so a click below the popup (down to the bottom
                // edge) reaches the click-away MouseArea and input mask. Closed it is exactly the bar strip again (no permanent
                // fullscreen surface/buffer). MenuBar.dismissSurfaceHeight keeps that geometry in one testable place.
                readonly property int wantH: MenuBar.dismissSurfaceHeight(screenH, barRef.barH, barRef.popRoom, ui.modalOpen, ui.toastsShown,
                    ui.tipShown ? (barRef.barH + 40) : (barFeather.visible ? (barRef.barH + 14) : barRef.barH))
                color: "transparent"
                // Hyprland sizes a layer to a new set_size with the very commit that carries it, and that commit still holds the old
                // buffer, which it stretches over the new box for a frame (the grey bar on the first toast). A commit without layer
                // state takes the buffer's own size. So the buffer changes first (the Qt window is resized, no set_size yet) and
                // set_size follows once the layer already has that size: nothing is stretched or hidden. A shrink waits two presented
                // frames; a grow sends set_size with the frame after the first big one (every older small frame is swapped by then),
                // because until set_size arrives any layer-state commit (the bar taking the keyboard) makes Hyprland re-arrange the
                // layer to the old 28 px size for a frame.
                property int layerH: barRef.barH
                implicitHeight: layerH
                property int layerLag: 0
                readonly property int lagFrames: wantH > layerH ? 1 : 3
                onWantHChanged: {
                    layerH = layerH;     // drop the start-up binding: from here layerH only follows wantH through the lag
                    cancelPointerRefocusPostCommit();
                    if (!ui.Window.window) { layerH = wantH; return; }
                    if (wantH < layerH) pointerRefocus = true;
                    else pointerRefocus = false;
                    layerLag = lagFrames;
                    ui.Window.window.update();
                }
                Connections {
                    target: win.layerLag > 0 ? ui.Window.window : null
                    // The window is resized only here, on the GUI thread right before polish and sync. Resized at any other moment the
                    // render thread can start its frame with the new buffer size but the old scene size: a 28 px buffer then shows the
                    // empty bottom of the 928 px scene, a frame without the bar.
                    // The frames are counted here too, not in frameSwapped: that one is emitted on the render thread and its QML
                    // handler would run there. When a frame is synced, every frame before it has been swapped.
                    function onAfterAnimating() {
                        var w = ui.Window.window;
                        if (win.layerLag <= 0) return;     // a late call after the last step: below 0 no resize logic would run at all
                        if (w.height !== win.wantH) { w.height = win.wantH; win.layerLag = win.lagFrames; }     // also when a configure with the old size won
                        else if (--win.layerLag === 0) {
                            var armPostCommit = win.pointerRefocus && !ui.modalOpen;
                            win.layerH = win.wantH;
                            if (win.pointerRefocus) { win.pointerRefocus = false; if (!ui.modalOpen) Hyprland.dispatch(MenuBar.POINTER_REFOCUS_DISPATCH); }
                            if (armPostCommit) win.armPointerRefocusPostCommit();
                        }
                        w.update();     // also after the last step: the frame commits the new layer size right away
                    }
                }
                // A configure with an older size can still arrive after the lag ended (Hyprland re-arranges the layers on any layer-state
                // commit, e.g. a keyboard focus change): Qt shrank the open Control Center's window to the 28 px strip and it flickered for ~200 ms
                // Any size other than wantH outside the lag is undone at once, before a frame with it is rendered
                // (Hyprland would size the layer to that 28 px buffer), and the resize steps run again.
                Connections {
                    target: win.layerLag === 0 ? ui.Window.window : null
                    function onHeightChanged() {
                        var w = ui.Window.window;
                        if (w.height === win.wantH) return;
                        win.layerLag = win.lagFrames;
                        w.height = win.wantH;
                        w.update();
                    }
                }
                // Set when the layer shrinks (a menu/popover or toast closed). Hyprland picks the surface under a resting pointer
                // only on the next pointer motion, so after the shrink the pointer still belonged to the layer and the next click at
                // the same spot was lost. Once the shrink has been committed the cursor is moved onto its own
                // position, which makes Hyprland hand the pointer to the window below.
                property bool pointerRefocus: false
                // The dispatch in onAfterAnimating runs right before w.update() commits the shrunk set_size, so Hyprland
                // can receive the IPC before the Wayland commit lands. A single follow-up dispatch waits for frameSwapped
                // (the committed frame) + a 1-frame settle, and cancels immediately if a modal re-opens or another resize
                // starts (never calls w.update(), so no render loop).
                property bool pointerRefocusWaitingSwap: false
                property bool pointerRefocusPending: false
                function armPointerRefocusPostCommit() {
                    pointerRefocusPending = true;
                    pointerRefocusWaitingSwap = true;
                    pointerRefocusSettleT.stop();
                    pointerRefocusFallbackT.restart();
                }
                function cancelPointerRefocusPostCommit() {
                    pointerRefocusWaitingSwap = false;
                    pointerRefocusPending = false;
                    pointerRefocusSettleT.stop();
                    pointerRefocusFallbackT.stop();
                }
                function flushPointerRefocusPostCommit() {
                    var ok = MenuBar.shouldDispatchPostCommitRefocus(pointerRefocusPending, ui.modalOpen, layerLag, layerH, wantH);
                    cancelPointerRefocusPostCommit();
                    if (ok) Hyprland.dispatch(MenuBar.POINTER_REFOCUS_DISPATCH);
                }
                Timer { id: pointerRefocusSettleT; interval: 16; onTriggered: win.flushPointerRefocusPostCommit() }
                Timer { id: pointerRefocusFallbackT; interval: 80; onTriggered: win.flushPointerRefocusPostCommit() }
                Connections {
                    target: win.pointerRefocusWaitingSwap ? ui.Window.window : null
                    function onFrameSwapped() {
                        if (!win.pointerRefocusWaitingSwap) return;
                        win.pointerRefocusWaitingSwap = false;
                        pointerRefocusFallbackT.stop();
                        if (!win.pointerRefocusPending || ui.modalOpen || win.layerLag > 0 || win.layerH !== win.wantH) {
                            win.cancelPointerRefocusPostCommit();
                            return;
                        }
                        pointerRefocusSettleT.restart();
                    }
                }

                exclusionMode: ExclusionMode.Ignore

                WlrLayershell.namespace: "macbar"
                WlrLayershell.layer: WlrLayer.Top
                // Exclusive only while text is typed into the bar (Wi-Fi password, Help search, notification reply) and for the moment
                // an opened menu or popover grabs the keyboard (ui.kbGrab). After that it is OnDemand: it keeps the keyboard (Esc,
                // arrows), and a click into any app, below this surface or on another monitor, takes the keyboard back.
                // Exclusive for every popover locked typing out of all apps until Esc (Review 276-P1).
                WlrLayershell.keyboardFocus: (((ui.pop === "wifi" || (ui.pop === "cc" && ui.ccPage === "wifi")) && ui.wifiPrompt !== "")
                                              || ui.pop === "help"
                                              || (barRef.notifReplyNid >= 0 && barRef.notifReplyScreen === perScreen.modelData.name && ui.pop === "notif")
                                              || (ui.kbGrab && ui.pop !== ""))
                                             ? WlrKeyboardFocus.Exclusive
                                             : ((ui.pop !== "" && ui.pop !== "spot")
                                                || (barRef.notifReplyNid >= 0 && barRef.notifReplyScreen === perScreen.modelData.name && ui.toastScreen && ui.toastsShown && !barRef.notifOpen))
                                                ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

                mask: Region { item: maskItem; Region { item: toastMask } }

                Item {
                    id: ui
                    anchors.fill: parent
                    transform: Translate { y: -barRef.barH * barRef.mcSlide }

                    property string pop: ""          // "", apple, app, file, edit, view, window, help, cc, cal
                    property string popOrigin: ""    // window focused when pop last opened (MenuBar.isFocusReturn)
                    property real menuX: 0
                    // anchors that only the dropdown menus / the tray menu write, so opening another popover (which overwrites menuX)
                    // can't move a menu that is still fading out
                    property real menuDropX: 0
                    property real trayX: 0
                    property var menuModel: []
                    property var menuSubStack: []
                    property int menuKbIdx: -1          // highlighted row of the open menu (arrow keys and hover share it)
                    // an opened menu or popover takes the keyboard with a short Exclusive grab, then stays OnDemand (see keyboardFocus).
                    // Without the grab Ctrl+F2 (no click) and the Control Center opened by click get no keys; a grab started at once
                    // instead of after the opening click kept Esc away from the Control Center (nested focus check, Review 276-P1)
                    property bool kbGrab: false
                    Timer { id: kbGrabStartT; interval: 120; onTriggered: if (ui.pop !== "" && ui.pop !== "spot") { ui.kbGrab = true; kbGrabT.restart(); } }
                    Timer { id: kbGrabT; interval: 150; onTriggered: ui.kbGrab = false }
                    onMenuModelChanged: menuKbIdx = -1
                    property string helpQuery: ""
                    // Built lazily while the Help menu is open and dropped as soon as it closes: changes of
                    // active window/title, dbusMenuTick or language rebuild it only when it is actually shown.
                    readonly property var helpPool: {
                        if (pop !== "help") return [];
                        var _menuRevision = barRef.dbusMenuTick;
                        return barRef.allMenuSearchPool();
                    }
                    readonly property var helpSearchHits: (pop === "help" && helpQuery.trim() !== "")
                                                          ? MenuBar.flattenMenuItems(helpPool, helpQuery, 14) : []
                    property string armed: ""
                    property int calYear: 2026
                    property int calMonth: 0
                    property string wifiPrompt: ""      // ssid whose password field is open in the Wi-Fi popover
                    property bool ccEdit: false         // Control Center is in "Edit Controls" mode
                    property string ccQuery: ""         // Edit Controls → "Search Controls"
                    property bool ccPinHover: false     // a control is being dragged over the menu bar (dropping pins it there)
                    onCcEditChanged: {
                        barRef.ccEditing = ccEdit;
                        if (!ccEdit) ccQuery = "";
                    }
                    property string ccPage: ""          // "" = the control grid, "wifi" = the Wi-Fi list shown inside the Control Center
                    onCcPageChanged: wifiPrompt = ""
                    property bool trayExpanded: false   // the collapsed tray is open
                    property var trayItem: null         // SystemTrayItem whose menu is open in the tray popover
                    property var trayStack: []          // submenu path (QsMenuEntry objects) inside that menu
                    property int trayKbIdx: -1          // highlighted row of the tray menu (arrow keys and hover share it)
                    property bool trayKbFirst: false    // a submenu was opened from the keyboard: highlight its first row once it is there
                    onTrayStackChanged: trayKbIdx = -1
                    onTrayItemChanged: trayKbIdx = -1
                    // hover tooltip of a tray icon (macOS 27 pill under the bar): after 600 ms over an icon; once one is shown, the
                    // neighbouring icon's appears at once (tipHideT bridges the gap between icons); a click hides it until the pointer leaves
                    property var tipItem: null          // hovered SystemTrayItem
                    property real tipX: 0               // its centre, in ui coordinates
                    property bool tipShown: false
                    property bool tipBlocked: false
                    readonly property string tipText: tipItem ? String(tipItem.tooltipTitle || tipItem.title || tipItem.id || "") : ""
                    Timer { id: tipShowT; interval: 600; onTriggered: if (ui.tipItem && ui.pop === "") ui.tipShown = true }
                    Timer { id: tipHideT; interval: 120; onTriggered: { ui.tipItem = null; ui.tipShown = false; ui.tipBlocked = false; } }
                    // Qt may deliver the next icon's enter before the previous one's leave: a leave only counts for the current item
                    function tipHover(item, inside, x) {
                        if (inside) {
                            tipHideT.stop();
                            tipItem = item; tipX = x;
                            if (!tipShown && !tipBlocked && pop === "") tipShowT.restart();
                        } else if (item === tipItem) {
                            tipShowT.stop();
                            tipHideT.restart();
                        }
                    }
                    // blocks only while the pointer is still on an icon (cleared when it leaves the tray); a popover opened from elsewhere
                    // (keyboard, IPC) must not keep the next hover from showing one
                    function tipDismiss() { tipShowT.stop(); tipShown = false; tipBlocked = tipItem !== null; }
                    property string ccKbId: ""          // Control Center control that Tab moved to ("" = none)
                    property int ccKbFire: 0            // Return / Space on it: the control with ccKbId clicks itself
                    Timer { interval: 1500; repeat: true; running: ui.pop === "vol"; onTriggered: barRef.audioTick++ }
                    // Hyprland.focusedMonitor is null for a moment on hotplug / startup: fall back to the primary screen
                    // instead of leaving every screen false (which would kill IPC toasts and popovers).
                    readonly property bool toastScreen: Quickshell.screens.length === 1
                        || (Hyprland.focusedMonitor !== null ? Hyprland.focusedMonitor.name === win.modelData.name
                            : (Quickshell.screens.length > 0 && Quickshell.screens[0].name === win.modelData.name))
                    // the Control Center IPC: the focused screen opens it
                    Connections {
                        target: barRef
                        function onCcRequest(open) {
                            if (!ui.toastScreen || !barRef.ccEnabled) return;
                            ui.pop = (open && ui.pop !== "cc") ? "cc" : "";
                        }
                        function onTxRequest() {
                            if (!ui.toastScreen || !barRef.txEnabled) return;
                            if (ui.pop === "transcribe") ui.pop = "";
                            else ui.openPop("transcribe", ui.width - 200);
                        }
                    }
                    readonly property bool toastsShown: toastScreen && barNotifToasts.count > 0
                    // notifications arriving with no panel open: measure what's behind the banners
                    onToastsShownChanged: if (toastsShown && pop === "") barRef.measureTone(win.modelData.x + ui.width - 374, win.modelData.y + barRef.barH + 8, 364, 90)

                    function openTray(item, x) {
                        if (!item || !item.hasMenu) return;
                        if (pop === "tray" && trayItem === item) { pop = ""; return; }
                        trayStack = [];
                        trayItem = item;
                        menuX = x; trayX = x;
                        pop = "tray";
                    }

                    function wifiPick(n) {
                        if (n.inUse) { barRef.disconnectWifi(); return; }
                        if (barRef.wifiBusy !== "") return;
                        if (n.secure && !n.saved) { wifiPrompt = (wifiPrompt === n.ssid) ? "" : n.ssid; return; }
                        wifiPrompt = "";
                        barRef.connectWifi(n.ssid, "");
                    }
                    function wifiSubmit(ssid, pw) {
                        if (pw === "") return;
                        wifiPrompt = "";
                        barRef.connectWifi(ssid, pw);
                    }
                    Timer {
                        interval: 4000; repeat: true
                        running: (ui.pop === "wifi" || (ui.pop === "cc" && ui.ccPage === "wifi")) && ui.wifiPrompt === ""     // paused while typing so the list doesn't rebuild under the cursor
                        onTriggered: barRef.scanWifi()
                    }
                    Timer {
                        interval: 4000; repeat: true
                        running: ui.pop === "bt" || (ui.pop === "cc" && ui.ccPage === "bt")
                        onTriggered: barRef.scanBt()
                    }

                    // Spotlight state
                    property string spMode: "home"          // home | apps | files | actions | clip | emoji (hot words: "apps ", "clip ", …)
                    property string spQuery: ""
                    property int spSel: 0
                    property var spExpanded: ({})
                    property bool clipMenu: false           // the round "..." menu of the Clipboard panel
                    property bool spCalm: false             // Spotlight was opened by the clipboard / emoji shortcut: plain fade, no springy pop
                    property bool spReqCalm: false
                    property int emCat: 0                   // emoji category tab (0 = recents)
                    property bool spHover: false            // spSel was just changed by the pointer, so lists must not scroll to it
                    readonly property int emCols: 12
                    readonly property bool spFull: spMode === "apps" || spMode === "clip" || spMode === "emoji"
                    // macOS 27 scope chips over the results (all | apps | files | settings | actions); a typed "file " prefix counts as Files
                    property string spScope: "all"
                    readonly property var spScopes: ["all", "apps", "files", "semantic", "settings", "actions"]
                    readonly property string spScopeEff: /^(file|find)\s/i.test(spQuery) ? "files"
                                                            : /^~\s/.test(spQuery) ? "semantic" : spScope
                    // category chips of the Applications panel: "" = every section
                    property string spAppCat: ""
                    // action panel (Ctrl+K / Alt+Return / right click / Tab): actions for the selected result, walked with Up/Down
                    property bool spActionOpen: false
                    property var spEmojiForActions: null    // the emoji grid row a right click asked actions for
                    property int spActionSel: 0
                    property string spActionArmed: ""      // id of a destructive action waiting for a second Return
                    readonly property var spActionItems: {
                        if (!spActionOpen) return [];
                        var it = spResults[Math.min(spSel, Math.max(0, spResults.length - 1))];
                        if (spMode === "emoji") it = spEmojiForActions;
                        return spotActionsFor(it);
                    }
                    // footer hints: what the keys do right now
                    readonly property var spFooterHints: {
                        var has = spResults.length > 0;
                        if (spActionOpen) return [
                            { k: "\u2191\u2193", l: I18n.tr("Choose") },
                            { k: "\u21b5", l: I18n.tr("Run Action") },
                            { k: "Esc", l: I18n.tr("Close Actions") }
                        ];
                        var out = [{ k: "\u21b5", l: has ? I18n.tr("Run") : I18n.tr("Search") }];
                        if (has) {
                            out.push({ k: "Ctrl+K", l: I18n.tr("Actions") });
                            if (resPreviewable) out.push({ k: "Tab", l: I18n.tr("Preview/Actions") });
                        }
                        out.push({ k: "Esc", l: spQuery !== "" ? I18n.tr("Clear") : I18n.tr("Close") });
                        return out;
                    }
                    readonly property bool resPreviewable: {
                        var it = spResults.length > 0 ? spResults[Math.min(spSel, spResults.length - 1)] : null;
                        return !!(it && (it.filePath || it.card || it.preview));
                    }
                    property var spResults: spMode === "actions" ? barRef.actionItems(spQuery)
                                            : spMode === "files" ? barRef.homeItems("file " + spQuery)
                                            : (spMode === "clip" ? barRef.clipFiltered(spQuery)
                                            : (spMode === "emoji" ? barRef.emojiItems(spQuery, emCat)
                                            : (spQuery.trim() === "" ? [] : barRef.scopedItems(spQuery, spScope))))
                    onSpQueryChanged: {
                        barRef.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope));
                        if (spMode === "home") {
                            barScreenshotSearch.request = barRef.isScreenshotQuery(spQuery) ? spQuery : "";
                            if (typeof barRef.spotContent !== "undefined" && barRef.spotContent) barRef.spotContent.maybePrewarm(spQuery);
                        }
                    }
                    onSpModeChanged: { barRef.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope)); if (spMode !== "home") barScreenshotSearch.request = ""; }
                    onSpScopeChanged: barRef.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope))

                    function spSetMode(m) {
                        spMode = m; spQuery = ""; spSel = 0; armed = ""; clipMenu = false; spScope = "all"; spAppCat = "";
                        spCloseActions();
                        var su = barRef.loaderItem(spotUi);
                        if (su) su.clearSearchInputs();
                        if (m === "clip") barRef.clipRefresh();
                        if (m === "files") barRef.loadRecents();
                        if (m === "emoji") { barRef.emojiEnsure(); emCat = barRef.emojiRecent.length > 0 ? 0 : 1; }
                        if (su) su.focusSearch();
                    }
                    // Back to the plain search pill with nothing typed, without grabbing focus (used once Spotlight has finished closing,
                    // so the next open starts from the home layout instead of collapsing the Apps / Clipboard / Emoji panel while it fades in)
                    function spResetClosed() {
                        var su = barRef.loaderItem(spotUi);
                        // the content providers forget the closed session's query too, so reopening shows no stale rows
                        if (typeof barRef.spotContent !== "undefined" && barRef.spotContent) barRef.spotContent.request("");
                        barRef.stopSpotlightSearchClients();
                        if (spMode === "home" && spQuery === "" && (su ? su.searchTextEmpty() : true) && !clipMenu && armed === "" && spScope === "all" && spAppCat === "") return;
                        spMode = "home"; spQuery = ""; spSel = 0; spExpanded = ({}); armed = ""; clipMenu = false; spScope = "all"; spAppCat = "";
                        spCloseActions();
                        if (su) su.clearSearchInputs();
                    }
                    function spEscape() {
                        if (typeof barRef.spotContent !== "undefined" && barRef.spotContent && barRef.spotContent.asking) barRef.spotContent.cancelAsk();
                        if (spActionOpen) { spCloseActions(); return; }
                        if (clipMenu) clipMenu = false;
                        else if (spQuery !== "") { var su = barRef.loaderItem(spotUi); if (su) su.clearSearchInputs(); spQuery = ""; }
                        else if (spMode !== "home") spSetMode("home");
                        else pop = "";
                    }
                    function spMove(d) {
                        var n = spResults.length;
                        if (n > 0) spSel = (Math.min(spSel, n - 1) + d + n) % n;
                        if (spActionOpen) { spActionSel = 0; spActionArmed = ""; }
                    }
                    function spActivate(i) {
                        var it = spResults[i];
                        if (!it || !it.run || it.hint) return;      // placeholder rows ("No Results", "Searching files…") keep Spotlight open
                        if (it.confirm === true && armed !== it.title) { armed = it.title; return; }
                        if (it.keepOpen !== true) pop = "";
                        it.run();
                    }

                    // ── action panel ──
                    // Platform callbacks for Spotlight.js's pure actionsFor(): the panel itself only knows labels and glyphs.
                    function spotActionsFor(it) {
                        if (!it) return [];
                        return Spotlight.actionsFor(it, {
                            copy: function (t) { barRef.copyWithFeedback(String(t)); },
                            paste: function (t) { Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(t)]); barRef.pasteSoon(); },
                            openPath: function (p) { barRef.openPath(p); },
                            revealPath: function (p) { barRef.revealPath(p); },
                            openWith: function (p) { barRef.openWithPath(p); },
                            trash: function (p) { barRef.trashPath(p); },
                            launch: function (e) { barRef.launchApp(e); },
                            launchNew: function (e) { barRef.launchAppNew(e); },
                            copyAppPath: function (e) { barRef.copyWithFeedback(barRef.desktopFileFor(e)); },
                            insertClip: function (en) { barRef.clipPick(en, undefined); },
                            copyEmoji: function (ch) { Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(ch)]); }
                        });
                    }
                    function spOpenActions() {
                        if (spResults.length === 0) return;
                        if (spMode === "emoji") spEmojiForActions = spResults[Math.min(spSel, spResults.length - 1)];
                        spActionSel = 0; spActionArmed = ""; spActionOpen = true;
                    }
                    function spCloseActions() { spActionOpen = false; spActionSel = 0; spActionArmed = ""; }
                    function spToggleActions() { if (spActionOpen) spCloseActions(); else spOpenActions(); }
                    function spMoveAction(d) {
                        var n = spActionItems.length;
                        if (n === 0) return;
                        spActionSel = (Math.max(0, Math.min(spActionSel, n - 1)) + d + n) % n;
                        spActionArmed = "";
                    }
                    function spRunAction(i) {
                        var a = spActionItems[i];
                        if (!a) return;
                        if (a.destructive === true && spActionArmed !== a.id) { spActionArmed = a.id; return; }   // second Return confirms
                        spCloseActions();
                        if (a.id !== "copy-path" && a.id !== "copy" && a.id !== "copy-value" && a.id !== "copy-all" && a.id !== "copy-title" && a.id !== "copy-sub" && a.id !== "copy-app-path") pop = "";
                        a.run();
                    }
                    function spEnter() {
                        if (spMode === "apps") {
                            var r = barRef.searchApps(spQuery);
                            if (r.length > 0) { pop = ""; barRef.launchApp(r[0]); }
                        } else if (spMode === "emoji") {
                            var em = spResults[Math.min(spSel, spResults.length - 1)];
                            if (em) { pop = ""; barRef.emojiPick(em); }
                        } else spActivate(Math.min(spSel, spResults.length - 1));
                    }
                    function spKey(ev) {
                        var k = ev.key, n = spResults.length;
                        // the action panel is modal while it is open: it takes the arrows, Return, Esc and Ctrl+K
                        if (spActionOpen) {
                            if (k === Qt.Key_Escape || ((ev.modifiers & Qt.ControlModifier) && k === Qt.Key_K)) { spCloseActions(); ev.accepted = true; }
                            else if (k === Qt.Key_Down) { spMoveAction(1); ev.accepted = true; }
                            else if (k === Qt.Key_Up) { spMoveAction(-1); ev.accepted = true; }
                            else if (k === Qt.Key_Return || k === Qt.Key_Enter) { spRunAction(spActionSel); ev.accepted = true; }
                            else if (k === Qt.Key_Tab || k === Qt.Key_Backtab) { spCloseActions(); ev.accepted = true; }
                            return;
                        }
                        if (k === Qt.Key_Escape) { spEscape(); ev.accepted = true; }
                        else if ((ev.modifiers & Qt.ControlModifier) && k === Qt.Key_K) { spOpenActions(); ev.accepted = true; }
                        else if (k === Qt.Key_Tab && !spFull && spResults.length > 0) { spOpenActions(); ev.accepted = true; }
                        else if ((ev.modifiers & Qt.AltModifier) && (k === Qt.Key_Return || k === Qt.Key_Enter)) { spOpenActions(); ev.accepted = true; }
                        // Backspace in an empty hot-word mode goes back to the plain search
                        else if (k === Qt.Key_Backspace && spMode !== "home" && spQuery === "") { spSetMode("home"); ev.accepted = true; }
                        else if ((ev.modifiers & Qt.ControlModifier) && (k === Qt.Key_Left || k === Qt.Key_Right) && spChipStep(k === Qt.Key_Right ? 1 : -1)) ev.accepted = true;
                        else if (spMode === "emoji" && (k === Qt.Key_Left || k === Qt.Key_Right || k === Qt.Key_Up || k === Qt.Key_Down)) {
                            var d = k === Qt.Key_Left ? -1 : (k === Qt.Key_Right ? 1 : (k === Qt.Key_Up ? -emCols : emCols));
                            if (n > 0) spSel = Math.max(0, Math.min(n - 1, Math.min(spSel, n - 1) + d));
                            ev.accepted = true;
                        }
                        else if (spMode === "emoji" && (k === Qt.Key_Tab || k === Qt.Key_Backtab)) {
                            if (spQuery.trim() === "") { emCat = (emCat + (k === Qt.Key_Tab ? 1 : 9)) % 10; spSel = 0; }
                            ev.accepted = true;
                        }
                        else if (k === Qt.Key_Down) { spMove(1); ev.accepted = true; }
                        else if (k === Qt.Key_Up) { spMove(-1); ev.accepted = true; }
                        else if (spMode === "clip" && k === Qt.Key_Delete) {
                            if (n > 0) barRef.clipDelete(spResults[Math.min(spSel, n - 1)]);
                            ev.accepted = true;
                        }
                        else if (k === Qt.Key_Return || k === Qt.Key_Enter) {
                            if (spMode === "clip" && (ev.modifiers & Qt.ShiftModifier) && n > 0) {
                                var it = spResults[Math.min(spSel, n - 1)];
                                pop = "";
                                barRef.clipPick(it, false);       // Shift+Return: copy only, don't paste
                            } else spEnter();
                            ev.accepted = true;
                        }
                    }
                    // Ctrl+Left/Right walks the chip row that is showing: scope chips over search results, category chips in Applications.
                    // Returns false when no chip row is visible, so the key keeps its normal meaning (word jump in the field).
                    function spChipStep(d) {
                        if (spMode === "home" && spQuery.trim() !== "") {
                            var i = spScopes.indexOf(spScopeEff), j = Math.max(0, Math.min(spScopes.length - 1, i + d));
                            var su = barRef.loaderItem(spotUi);
                            if (j !== i && su) su.setScope(spScopes[j]);
                            return true;
                        }
                        if (spMode === "apps" && spQuery.trim() === "") {
                            var cats = [""].concat(barRef.appCatNames), c = cats.indexOf(spAppCat);
                            spAppCat = cats[Math.max(0, Math.min(cats.length - 1, c + d))];
                            return true;
                        }
                        return false;
                    }
                    function spToggleSection(name) {
                        var o = {};
                        for (var k in spExpanded) o[k] = spExpanded[k];
                        o[name] = !o[name];
                        spExpanded = o;
                    }
                    // gutter for check marks when any entry of the open menu has one
                    readonly property bool menuLead: {
                        for (var i = 0; i < menuModel.length; i++) if (menuModel[i].checked !== undefined || menuModel[i].glyph !== undefined) return true;
                        return false;
                    }
                    Connections {
                        target: barRef
                        function onActiveWinChanged() { if (ui.isMenu) { ui.menuSubStack = []; ui.menuModel = barRef.menuModelFor(ui.pop); } }
                        function onDbusMenuTickChanged() {
                            if (!ui.isMenu) return;
                            var next = barRef.menuModelFor(ui.pop);
                            ui.menuSubStack = barRef.dbusMenuKeepStack ? barRef.remapMenuStack(ui.menuSubStack, ui.menuModel, next) : [];
                            ui.menuModel = next;
                        }
                    }
                    // a submenu that opens (pushed here or by AppMenuDropdown) gets its DBusMenu AboutToShow; a refresh that only
                    // re-resolves or shortens the chain sends nothing, so an app answering "needs update" every time cannot loop
                    property int menuSubSent: 0
                    onMenuSubStackChanged: {
                        menuKbIdx = -1;
                        var n = menuSubStack.length;
                        if (n > menuSubSent && String(pop).indexOf("dbus:") === 0) {
                            var parentItems = n > 1 ? menuSubStack[n - 2].items : menuModel, top = menuSubStack[n - 1];
                            for (var i = 0; i < (parentItems || []).length; i++)
                                if (parentItems[i] && parentItems[i].children === top.items) { barRef.dbusAboutToShow(parentItems[i].dbusId); break; }
                        }
                        menuSubSent = n;
                    }
                    // bounding box of all glass that is on screen right now (popovers, notification popups) + a refraction margin
                    readonly property rect glassRect: {
                        var items = [menuPopL, ccL, calL, wifiPopL, btPopL, trayPopL, overflowPopL, notifPopL, volPopL, batPopL, wxPopL, kbPopL, hubPopL, sysPopL].map(function (l) { return l.item; }).concat([toastArea]), x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, any = false;
                        for (var i = 0; i < items.length; i++) {
                            var it = items[i];
                            if (!it || (!it.visible && !(it === hubPopL.item && ui.pop === "hub") && !(it === ccL.item && ui.pop === "cc"))) continue;
                            any = true;
                            x0 = Math.min(x0, it.x); y0 = Math.min(y0, it.y); x1 = Math.max(x1, it.x + it.width); y1 = Math.max(y1, it.y + it.height);
                        }
                        return any ? Qt.rect(x0 - 64, y0 - 64, x1 - x0 + 128, y1 - y0 + 128) : Qt.rect(0, 0, 0, 0);
                    }
                    readonly property bool isMenu: barRef.isMenuPopId(pop)
                    // Every real menu/popover (not the auto-appearing toast banners) that must close on an outside click.
                    readonly property bool modalVisible: [menuPopL, ccL, calL, wifiPopL, btPopL, trayPopL, overflowPopL, notifPopL, volPopL, batPopL, wxPopL, kbPopL, hubPopL, sysPopL, txPopL].some(function (l) { return !!barRef.loaderProp(l, "visible"); })
                    readonly property bool anyVisible: modalVisible || toastArea.visible
                    readonly property bool modalOpen: (pop !== "" && pop !== "spot") || modalVisible
                    onModalOpenChanged: if (modalOpen) win.cancelPointerRefocusPostCommit()
                    onAnyVisibleChanged: barRef.popCount = Math.max(0, barRef.popCount + (anyVisible ? 1 : -1))
                    Component.onDestruction: { if (anyVisible) barRef.popCount = Math.max(0, barRef.popCount - 1); if (hubVisible) barRef.hubOpenCount = Math.max(0, barRef.hubOpenCount - 1); }
                    // only the audio hub needs the 3-s Discord/earbuds live poll; other popovers keep the 15-s background poll
                    readonly property bool hubVisible: !!barRef.loaderProp(hubPopL, "visible")
                    onHubVisibleChanged: barRef.hubOpenCount = Math.max(0, barRef.hubOpenCount + (hubVisible ? 1 : -1))
                    onPopChanged: {
                        if (pop !== "") tipDismiss();
                        if (pop !== "") popOrigin = barRef.lastWindowAddr;
                        if (pop !== "" && pop !== "spot") toneT.restart();
                        if (pop === "spot" && ui.toastScreen) spotToneT.restart();      // measured once the open animation is over (see spotToneT)
                        armed = "";
                        wifiPrompt = "";
                        menuSubStack = [];
                        if (String(pop).indexOf("dbus:") === 0) { var dm = barRef.dbusMenus[parseInt(String(pop).substring(5), 10)]; if (dm) barRef.dbusAboutToShow(dm.id); }
                        if (pop !== "help") helpQuery = "";
                        else helpFocusT.restart();
                        if (pop !== "" && pop !== "spot" && pop !== "help") { forceActiveFocus(); kbGrabStartT.restart(); }
                        if (pop !== "cc") ccEdit = false;
                        if (pop !== "cc") ccPage = "";
                        ccKbId = "";
                        // the Wi-Fi and Bluetooth shells build on the first open on this screen and stay; the other popovers are PopLoaders
                        var lazyPop = { wifi: wifiPopL, bt: btPopL }[pop];
                        if (lazyPop) lazyPop.active = true;
                        // Notification Center is a per-screen popover, but notifOpen is global: only the owning
                        // screen may open or close it, so a closing popover on screen B cannot clear screen A's state.
                        if (pop === "notif") { barRef.notifScreen = win.modelData.name; barRef.notifOpen = true; }
                        else if (barRef.notifScreen === win.modelData.name) { barRef.notifScreen = ""; barRef.notifOpen = false; }
                        if (pop === "notif" && barRef.notifOpen) barRef.notifUnread = 0;
                        if (pop === "wifi") { barRef.wifiError = ""; barRef.scanWifi(); barRef.refreshConnections(); }
                        if (pop === "bt") { barRef.btError = ""; barRef.scanBt(); }
                        if (pop === "hub") { barRef.refreshHubAll(); }
                        if (pop === "spot") {
                            barRef.spotContent.ensureConfig();
                            spMode = "home"; spQuery = ""; spSel = 0; spExpanded = ({}); clipMenu = false; spScope = "all"; spAppCat = ""; spCloseActions();
                            var su = barRef.loaderItem(spotUi);
                            if (su) su.clearSearchInputs();
                            if (su) su.focusSearch();
                        }
                    }
                    // grim + ImageMagick are started 330 ms after Spotlight opens, not at the first frame: spawning them in the middle of the pop
                    // animation (together with a compositor screen copy) made it hitch
                    Timer {
                        id: spotToneT
                        interval: 330
                        onTriggered: if (ui.pop === "spot" && ui.toastScreen) barRef.measureTone(win.modelData.x + ui.width / 2 - 320, win.modelData.y + (barRef.barH + barRef.popRoom) * 0.4 - 30, 640, 60)
                    }
                    Connections {
                        target: barRef
                        function onSpotRequestChanged() {
                            var fm = Hyprland.focusedMonitor;
                            if (!(!fm || fm.name === win.modelData.name || Quickshell.screens.length === 1)) return;
                            var want = barRef.spotWant;
                            if (ui.pop === "spot") {
                                if (want === "home" || want === ui.spMode) ui.pop = "";    // same key again closes it
                                else ui.spSetMode(want);
                            } else {
                                ui.spReqCalm = (want === "clip" || want === "emoji");
                                ui.openPop("spot", 0);
                                if (want !== "home") ui.spSetMode(want);
                            }
                        }
                    }

                    Connections {
                        target: barRef
                        function onNotifPopRequest(open) {
                            if (!ui.toastScreen) return;
                            if (open) ui.openPop("notif", bellBtn.visible ? bellBtn.mapToItem(ui, 0, 0).x : ui.width - 60); else if (ui.pop === "notif") ui.pop = "";
                        }
                        function onMenuFocusRequest() {
                            var fm = Hyprland.focusedMonitor;
                            if (fm && fm.name !== win.modelData.name && Quickshell.screens.length > 1) return;
                            if (ui.isMenu) { ui.pop = ""; return; }
                            for (var i = 0; i < menuTitleRep.count; i++) {
                                var t = barRef.repItem(menuTitleRep, i);
                                if (t.modelData.id !== "hub") { ui.openPop(t.modelData.id, t.mapToItem(ui, 0, 0).x); return; }
                            }
                        }
                        function onHubPopRequest(action) {
                            if (!ui.toastScreen) return;
                            if (action === "open") { if (ui.pop !== "hub") ui.openPop("hub", 38); }
                            else if (action === "close") { if (ui.pop === "hub") ui.pop = ""; }
                            else { ui.openPop("hub", 38); }
                        }
                    }
                    function openPop(name, x) {
                        if (pop === name) { pop = ""; return; }
                        if (name === "spot") { spCalm = spReqCalm; spReqCalm = false; }
                        menuX = x;
                        if (barRef.isMenuPopId(name)) {
                            menuDropX = x;
                            menuSubStack = [];
                            barRef.refreshActive();
                            menuModel = barRef.menuModelFor(name);
                        }
                        if (name === "cal") { var d = new Date(); calYear = d.getFullYear(); calMonth = d.getMonth(); }
                        pop = name;
                    }
                    function hoverPop(name, x) {
                        if (!isMenu || name === pop || name === "hub") return;
                        menuX = x; menuDropX = x;
                        menuSubStack = [];
                        menuModel = barRef.menuModelFor(name);
                        pop = name;
                    }
                    // keyboard for open menus and popovers: Esc closes (a submenu first), Up/Down walk the rows, Return/Space pick,
                    // Right enters a submenu or moves to the next menu title, Left goes back or to the previous title
                    Keys.onPressed: ev => popKey(ev)
                    onWifiPromptChanged: if (wifiPrompt === "" && pop !== "" && pop !== "spot" && pop !== "help") forceActiveFocus()
                    function menuStep(d) { menuKbIdx = MenuBar.nextMenuRow(barRef.loaderProp(menuPopL, "activeItems"), menuKbIdx, d); }
                    function trayEntries() { return trayOpener.children ? trayOpener.children.values : []; }
                    function trayStep(d) {
                        trayKbIdx = MenuBar.nextMenuRow(trayEntries().map(function (e) { return { kind: e.isSeparator ? "sep" : "", disabled: !e.enabled }; }), trayKbIdx, d);
                    }
                    function trayActivate(subOnly) {
                        var e = trayEntries()[trayKbIdx];
                        if (!e || e.isSeparator || !e.enabled) return;
                        if (e.hasChildren) { trayStack = trayStack.concat([e]); trayKbFirst = true; Qt.callLater(trayPickFirst); }
                        else if (!subOnly) { e.triggered(); pop = ""; }
                    }
                    function trayPickFirst() { if (trayKbFirst && trayEntries().length > 0) { trayKbFirst = false; trayStep(1); } }
                    // Tab / Shift+Tab walk the Control Center controls in reading order (row, then column)
                    function ccStep(d) {
                        var it = (barRef.ccPlan.items || []).slice().sort(function (a, b) { return a.row - b.row || a.col - b.col; });
                        if (it.length === 0) return;
                        var at = -1;
                        for (var i = 0; i < it.length; i++) if (it[i].id === ccKbId) at = i;
                        ccKbId = it[at < 0 ? (d > 0 ? 0 : it.length - 1) : ((at + d) % it.length + it.length) % it.length].id;
                    }
                    function menuActivate() {
                        var m = (barRef.loaderProp(menuPopL, "activeItems") || [])[menuKbIdx];
                        if (!m || m.kind === "sep" || m.disabled === true) return;
                        if (Array.isArray(m.children) && m.children.length > 0) {
                            menuSubStack = menuSubStack.concat([{ title: m.label, items: m.children }]);
                            menuStep(1);
                            return;
                        }
                        if (m.confirm === true && armed !== m.label) { armed = m.label; return; }
                        var run = m.run;
                        pop = "";
                        if (run) run();
                    }
                    function menuSwitch(d) {
                        var ids = [];
                        for (var i = 0; i < menuTitleRep.count; i++) ids.push(barRef.repItem(menuTitleRep, i).modelData.id);
                        var to = ids.indexOf(MenuBar.adjacentMenuTitle(ids, pop, d));
                        if (to >= 0) hoverPop(ids[to], barRef.repItem(menuTitleRep, to).mapToItem(ui, 0, 0).x);
                    }
                    function popKey(ev) {
                        var k = ev.key;
                        if (k === Qt.Key_Escape) {
                            var esc = MenuBar.popEscapeAction({
                                pop: pop,
                                ccEdit: ccEdit,
                                ccQuery: ccQuery,
                                ccPage: ccPage,
                                wifiPrompt: wifiPrompt,
                                isMenu: isMenu,
                                menuSubDepth: menuSubStack.length,
                                trayDepth: trayStack.length
                            });
                            if (esc === "closeWifiPrompt") wifiPrompt = "";
                            else if (esc === "clearCcQuery") ccQuery = "";
                            else if (esc === "exitCcEdit") { ccEdit = false; forceActiveFocus(); }
                            else if (esc === "exitCcPage") { ccPage = ""; forceActiveFocus(); }
                            else if (esc === "popMenuSub") menuSubStack = menuSubStack.slice(0, menuSubStack.length - 1);
                            else if (esc === "popTraySub") trayStack = trayStack.slice(0, trayStack.length - 1);
                            else pop = "";
                        } else if (pop === "tray") {            // status-item menu: same keys as the app menus
                            if (k === Qt.Key_Down) trayStep(1);
                            else if (k === Qt.Key_Up) trayStep(-1);
                            else if (k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) trayActivate(false);
                            else if (k === Qt.Key_Right) trayActivate(true);
                            else if (k === Qt.Key_Left && trayStack.length > 0) trayStack = trayStack.slice(0, trayStack.length - 1);
                            else return;
                        } else if (pop === "cal") {             // calendar: arrows page through the months
                            if (k === Qt.Key_Left) shiftMonth(-1);
                            else if (k === Qt.Key_Right) shiftMonth(1);
                            else return;
                        } else if (pop === "cc" && ccPage === "" && !ccEdit) {
                            if (k === Qt.Key_Tab) ccStep(1);
                            else if (k === Qt.Key_Backtab) ccStep(-1);
                            else if ((k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) && ccKbId !== "") ccKbFire++;
                            else return;
                        } else if (!isMenu || barRef.loaderProp(menuPopL, "showingHelpSearch")) return;
                        else if (k === Qt.Key_Down) menuStep(1);
                        else if (k === Qt.Key_Up) menuStep(-1);
                        else if (k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) menuActivate();
                        else if (k === Qt.Key_Right) {
                            var m = (barRef.loaderProp(menuPopL, "activeItems") || [])[menuKbIdx];
                            if (m && Array.isArray(m.children) && m.children.length > 0) menuActivate();
                            else menuSwitch(1);
                        } else if (k === Qt.Key_Left) {
                            if (menuSubStack.length > 0) menuSubStack = menuSubStack.slice(0, menuSubStack.length - 1);
                            else menuSwitch(-1);
                        } else return;
                        ev.accepted = true;
                    }
                    function calCells() {
                        var first = new Date(calYear, calMonth, 1);
                        var off = (first.getDay() - (barRef.weekStartsMonday ? 1 : 0) + 7) % 7;
                        var today = new Date(), out = [];
                        for (var i = 0; i < 42; i++) {
                            var d = new Date(calYear, calMonth, 1 - off + i);
                            out.push({ n: d.getDate(), cur: d.getMonth() === calMonth,
                                       today: d.getFullYear() === today.getFullYear() && d.getMonth() === today.getMonth() && d.getDate() === today.getDate() });
                        }
                        return out;
                    }
                    function shiftMonth(delta) {
                        var d = new Date(calYear, calMonth + delta, 1);
                        calYear = d.getFullYear(); calMonth = d.getMonth();
                    }
                    // depends on the day, not every clock tick: a new array makes the Repeater rebuild all 42 cells
                    readonly property string calDay: Qt.formatDate(barClock.date, "yyyyMMdd")
                    readonly property var calData: { void calDay; return calCells(); }

                    // ── Liquid Glass backdrop: wallpaper + live windows behind the popovers, in screen coordinates ──
                    // The backdrop (wallpaper + one capture per window) used to be built from scratch every time a popover opened,
                    // which is the "wallpaper first, windows a moment later" delay. It now stays alive, so a popover opens on
                    // ready-made, current window pixels.
                    Loader {
                        id: glassBackdrop
                        active: barRef.backdropLoaded
                        sourceComponent: backdropComp
                        onLoaded: {
                            var it = barRef.loaderItem(glassBackdrop);
                            it.primary = true;      // publishes its flattened copy as the screen's pool.texture
                            it.region = Qt.binding(function () { return ui.glassRect; });
                            it.needed = Qt.binding(function () { return ui.anyVisible || barRef.barGlass || ui.pop !== ""; });
                            it.hostShown = Qt.binding(function () { return !(barRef.screenFullscreen[win.modelData.name] === true) || ui.anyVisible || (ui.pop !== "" && ui.pop !== "spot") || ui.toastsShown; });
                            it.captureDemand = Qt.binding(function () { return barRef.glassRealtime || ui.anyVisible || (ui.pop !== "" && ui.pop !== "spot") || ui.toastsShown || ui.barCaptureWarm; });
                        }
                    }
                    // auto contrast in-process from this backdrop, only while its window captures are kept current
                    BarToneProbe {
                        tex: (glassBackdrop.item as Backdrop) ? (glassBackdrop.item as Backdrop).texture : null
                        probeScreen: win.modelData
                        usable: !!(glassBackdrop.item as Backdrop) && (glassBackdrop.item as Backdrop).captureDemand && !barRef.backdropDraining
                    }
                    // ── Layered glass, cheaply: one snapshot of the WHOLE screen (wallpaper, widgets, every window and layer) ──
                    // taken while the pointer is on the bar (before a menu opens, so the menu isn't in it). Menus and popovers
                    // refract that real picture of what's behind them. Falls back to the live backdrop when there's no fresh one
                    // (e.g. a popover opened from the keyboard).
                    SafeCapture {
                        id: screenSnap
                        x: 0; y: 0
                        width: win.modelData.width; height: win.modelData.height
                        opacity: 0                      // only ever captured by the glass, never drawn itself
                        want: barRef.liquidActive && !barRef.backdropDraining && !barRef.captureQuiet && !barRef.captureHeld && !glassBackdrop.item ? win.modelData : null     // fallback only
                        wantLive: false
                        hold: barRef.captureHeld || barRef.captureQuiet || barRef.backdropDraining
                        healOnResize: false
                        graceMs: 250
                        paintCursor: false
                        property real takenAt: 0
                        function grab() {
                            if (armed) {
                                snap();
                                takenAt = Date.now();
                                ui.snapFresh = true;
                                snapExpiryT.arm();
                            }
                        }
                        onTakenAtChanged: {
                            if (screenSnap.takenAt <= 0) snapExpiryT.stop();
                            else snapExpiryT.arm();
                        }
                    }
                    property bool snapFresh: false
                    // a moment after a popover starts opening (its rect is known), measure what's behind it
                    Timer {
                        id: toneT; interval: 20
                        onTriggered: {
                            if (ui.pop === "" || ui.pop === "spot") return;     // never measure because a popup just closed
                            var r = ui.glassRect;
                            if (r.width <= 0) return;
                            barRef.measureTone(win.modelData.x + r.x + 64, win.modelData.y + r.y + 64, r.width - 128, r.height - 128);
                        }
                    }
                    // the bar changed size: the old whole-screen snapshot shows the windows where they WERE, so drop it, take a new one if
                    // the pointer is on the bar, and re-measure what is behind the open panel
                    Connections {
                        target: barRef
                        function onBarRelayout() {
                            screenSnap.takenAt = 0;
                            ui.snapFresh = false;
                            snapExpiryT.stop();
                            if (ui.pop !== "" && ui.pop !== "spot") toneT.restart();
                            else if (barHover.hovered && ui.pop === "") screenSnap.grab();
                        }
                        function onGlassClientsChanged() { screenSnap.takenAt = 0; ui.snapFresh = false; }
                        function onMonDataChanged() { screenSnap.takenAt = 0; ui.snapFresh = false; snapExpiryT.stop(); }
                    }
                    // The live backdrop (wallpaper + desktop widgets + live window captures) is always the source, so a window dragged
                    // under an open menu keeps moving. The one-shot screen snapshot is only a fallback while the backdrop is not up.
                    readonly property Item glassSrc: barRef.loaderItem(glassBackdrop) ? barRef.loaderItem(glassBackdrop) : ((snapFresh && screenSnap.hasContent === true && screenSnap.held === screenSnap.want) ? screenSnap : null)
                    property bool barCaptureWarm: false
                    Timer { id: barCaptureWarmT; interval: 5000; onTriggered: if (!barHover.hovered) ui.barCaptureWarm = false }
                    HoverHandler {
                        id: barHover
                        onHoveredChanged: {
                            if (hovered) {
                                barAutoHideT.stop();
                                barCaptureWarmT.stop();
                                ui.barCaptureWarm = true;
                                if (win.barAutoHidden) win.barEdgeHover = true;
                                if (ui.pop === "") screenSnap.grab();
                            } else {
                                barCaptureWarmT.restart();
                                if (win.barAutoHidden) barAutoHideT.restart();
                            }
                        }
                    }
                    // refresh while the pointer rests on the bar with nothing open; a snapshot is "fresh" for 3 s
                    Timer { interval: 600; repeat: true; running: barHover.hovered && ui.pop === "" && win.barShown; onTriggered: screenSnap.grab() }
                    Timer {
                        id: snapExpiryT
                        repeat: false
                        property bool active: barRef.liquidActive && ui.snapFresh && ui.pop === ""
                        function arm() {
                            if (!active) {
                                stop();
                                return;
                            }
                            var left = 3000 - (Date.now() - screenSnap.takenAt);
                            interval = Math.max(1, left);
                            restart();
                        }
                        onActiveChanged: if (active) arm(); else stop()
                        onTriggered: ui.snapFresh = false
                    }

                    // keeps the (otherwise unseen) backdrop rendering so its window captures stay valid; draws one 1%-opaque pixel
                    ShaderEffectSource {
                        sourceItem: barRef.loaderItem(glassBackdrop)
                        hideSource: true
                        live: !!barRef.loaderProp(glassBackdrop, "needed")
                        width: 1; height: 1
                        opacity: 0.01
                        sourceRect: Qt.rect(0, 0, 1, 1)
                    }
                    Component {
                        id: backdropComp
                        // The backdrop is handed to the glass through an OPAQUE wrapper. The window captures of translucent windows (a btop
                        // terminal with background opacity, the Settings window, ...) leave the backdrop with alpha < 1 where they sit, and the
                        // glass shader passes the backdrop's alpha on, so the pane turned see-through there and showed the REAL screen behind
                        // it (sharp, and with only the compositor's weak blur) instead of the blurred backdrop. Here the backdrop is rendered
                        // once into `flat` and drawn over an opaque base, so the glass always receives alpha 1.
                        Backdrop {
                            barRef: screenRoot.barRef
                            uiRef: ui
                            winRef: win
                        }
                    }

                    Item {
                        id: maskItem
                        x: 0; y: 0
                        width: ui.width
                        height: MenuBar.dismissMaskHeight(ui.modalOpen, win.screenH, barRef.barH, win.barShown, win.barAutoHidden)
                    }
                    // Thin top-edge reveal strip when Menu Bar is auto-hidden
                    Item {
                        x: 0; y: 0
                        width: ui.width; height: 3
                        z: 25
                        visible: win.barAutoHidden && !win.barShown
                        HoverHandler {
                            id: barRevealEdge
                            onHoveredChanged: {
                                if (hovered) { barAutoHideT.stop(); win.barEdgeHover = true; }
                                else if (win.barAutoHidden) barAutoHideT.restart();
                            }
                        }
                    }

                    // Liquid Glass menu bar strip: the bar itself refracts the live backdrop (wallpaper + windows), like the popovers.
                    // Settings → Menu Bar → "Liquid Glass bar". Sits under every bar item.
                    LGlass {
                        barCtx: barRef
                        id: barGlassStrip
                        visible: barRef.barGlass && barRef.liquidActive && win.barShown
                        x: 0; y: barBg.y
                        width: ui.width
                        height: barRef.barH
                        backdrop: ui.glassSrc
                        shaderUrl: barRef.glassShaderUrl
                        liquid: barRef.liquidActive
                        dark: !barRef.barTextDark
                        bx: 0; by: 0
                        cornerR: 0
                        tint: barRef.glassOpacity * 0.6
                        thickness: 16
                        strength: 0.9 * barRef.glassLiquid
                        rim: barRef.glassRim
                        grain: barRef.glassGrain
                        blur: barRef.glassBlur
                        debug: barRef.glassDebug
                        onShaderError: barRef.glassState = "failed"
                    }

                    // Feather: when the bar is completely clear (no glass, no fill) a soft, small fade just behind it keeps the text readable.
                    Rectangle {
                        id: barFeather
                        readonly property bool wanted: win.barShown && !(barRef.barGlass && barRef.liquidActive) && barRef.barFillOpacity <= 0.001
                        visible: opacity > 0.01
                        opacity: wanted ? 1 : 0
                        Behavior on opacity { NumberAnimation { duration: 200 } }
                        x: 0; y: barBg.y
                        width: ui.width
                        height: barRef.barH + 14
                        readonly property color c: barRef.barTextDark ? Qt.rgba(1, 1, 1, 1) : Qt.rgba(0, 0, 0, 1)
                        gradient: Gradient {
                            GradientStop { position: 0.00; color: Qt.rgba(barFeather.c.r, barFeather.c.g, barFeather.c.b, 0.30) }
                            GradientStop { position: 0.35; color: Qt.rgba(barFeather.c.r, barFeather.c.g, barFeather.c.b, 0.20) }
                            GradientStop { position: 0.65; color: Qt.rgba(barFeather.c.r, barFeather.c.g, barFeather.c.b, 0.08) }
                            GradientStop { position: 0.85; color: Qt.rgba(barFeather.c.r, barFeather.c.g, barFeather.c.b, 0.02) }
                            GradientStop { position: 1.00; color: Qt.rgba(barFeather.c.r, barFeather.c.g, barFeather.c.b, 0.0) }
                        }
                    }

                    // click-away layer (under the popovers and the bar): covers the whole temporary full-height surface, so a
                    // click anywhere on the monitor below an open menu/popover closes it; inactive while everything is closed.
                    MouseArea {
                        id: clickAway
                        anchors.fill: parent
                        z: 5
                        visible: ui.modalOpen
                        enabled: ui.modalOpen
                        acceptedButtons: Qt.AllButtons
                        onPressed: ui.pop = ""
                    }
                    // Clicking/focusing a window or switching monitors/workspaces dismisses an open menu there as well (the
                    // full-height mask only exists on the monitor that owns the menu). Raw events keep this free of polling.
                    // MenuBar.shouldDismissOnHyprEvent ignores the empty activewindowv2 that Hyprland emits for the menu's own
                    // keyboard grab (it would otherwise close every menu ~120 ms after opening).
                    // Consume the pre-filtered central hub (and disconnect completely when no modal is open);
                    // fall back to Hyprland directly only when MacBar is loaded standalone without shell.qml's hub.
                    function handleDismissHyprEvent(name, data) {
                        if (!ui.modalOpen) return;
                        if (MenuBar.shouldDismissOnHyprEvent(name, data)
                            && !MenuBar.isFocusReturn(name, data, ui.popOrigin)) ui.pop = "";
                    }
                    Connections {
                        target: (ui.modalOpen && barRef.hasHyprHub) ? barRef.hub : null
                        function onHyprRawEvent(name, data) { ui.handleDismissHyprEvent(name, data); }
                    }
                    Connections {
                        target: (ui.modalOpen && !barRef.hasHyprHub) ? Hyprland : null
                        function onRawEvent(event) {
                            if (!ui.modalOpen) return;
                            if (MenuBar.shouldDismissOnHyprEvent(event ? event.name : "", event ? event.data : "")
                                && !MenuBar.isFocusReturn(event ? event.name : "", event ? event.data : "", ui.popOrigin)) ui.pop = "";
                        }
                    }

                    // ═════════ the bar itself ═════════
                    Rectangle {
                        id: barBg
                        visible: barRef.barEnabled && (win.barShown || y > -barRef.barH + 0.5)
                        z: 20
                        x: 0; y: win.barShown ? 0 : -barRef.barH
                        opacity: win.barShown ? 1 : 0
                        Behavior on y { NumberAnimation { duration: barRef.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                        Behavior on opacity { NumberAnimation { duration: barRef.reduceMotion ? 0 : 150 } }
                        width: ui.width
                        height: barRef.barH
                        color: "transparent"      // Tahoe: the bar is fully clear, no fill and no border on any side
                        MouseArea { anchors.fill: parent; onClicked: ui.pop = "" }

                        // ── left: Apple menu + app menus ──
                        Row {
                            id: leftRow
                            x: 8
                            height: 28
                            anchors.verticalCenter: parent.verticalCenter
                            transformOrigin: Item.Left
                            scale: barRef.barWidgetScale
                            Repeater {
                                id: menuTitleRep
                                model: barRef.menuTitles.filter(function (item) {
                                    return item.id === "apple" ? barRef.barWidgetEnabled("appleMenu") : (item.id === "hub" ? barRef.showAudioHub : barRef.barWidgetEnabled("appMenus"));
                                })
                                delegate: Item {
                                    id: mt
                                    required property var modelData
                                    readonly property bool open: ui.pop === modelData.id
                                    readonly property bool activeApp: modelData.id === "app"
                                    width: modelData.id === "apple" ? 30 : (modelData.id === "hub" ? 28 : tl.implicitWidth + 20)
                                    height: 28
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: parent.width - 2
                                        height: parent.height - 6
                                        radius: 6
                                        color: mt.open ? barBpal.hover : "transparent"
                                    }
                                    Glyph {
                                        visible: mt.modelData.id === "hub"
                                        anchors.centerIn: parent
                                        anchors.verticalCenterOffset: -0.4
                                        width: 19; height: 19
                                        kind: "headphones"
                                        color: barBpal.fg
                                    }
                                    Rectangle {
                                        visible: mt.modelData.id === "hub" && (barRef.discordState.inCall || barRef.earbudsState.connected)
                                        x: parent.width - 7; y: 5
                                        width: 5; height: 5; radius: 2.5
                                        color: barRef.discordState.inCall ? "#30D158" : "#0A84FF"
                                    }
                                    Glyph {
                                        visible: mt.modelData.id === "apple" && barRef.barLogoMode === "arch"
                                        anchors.centerIn: parent
                                        width: 15; height: 15
                                        kind: "arch"
                                        color: barBpal.fg
                                    }
                                    Image {
                                        visible: mt.modelData.id === "apple" && barRef.barLogoMode === "apple"
                                        anchors.centerIn: parent
                                        width: 15; height: 15
                                        source: !barRef.barTextDark ? Qt.resolvedUrl("apple-logo-white.svg") : Qt.resolvedUrl("apple-logo-black.svg")
                                        sourceSize: Qt.size(128, 160)
                                        fillMode: Image.PreserveAspectFit
                                        asynchronous: true
                                        smooth: true
                                        mipmap: true
                                    }
                                    Image {
                                        id: customBarLogo
                                        visible: mt.modelData.id === "apple" && barRef.barLogoMode === "custom" && barRef.barCustomLogoUrl !== ""
                                        anchors.centerIn: parent
                                        width: 17; height: 17
                                        source: FileUrl.fromPath(barRef.barCustomLogoUrl)
                                        sourceSize: Qt.size(64, 64)
                                        fillMode: Image.PreserveAspectFit
                                        asynchronous: true
                                        smooth: true
                                        mipmap: true
                                    }
                                    Glyph {
                                        visible: mt.modelData.id === "apple" && barRef.barLogoMode === "custom"
                                                 && (barRef.barCustomLogoUrl === "" || customBarLogo.status === Image.Error)
                                        anchors.centerIn: parent
                                        width: 15; height: 15
                                        kind: "arch"
                                        color: barBpal.fg
                                    }
                                    Text {
                                        id: tl
                                        visible: mt.modelData.id !== "apple" && mt.modelData.id !== "hub"
                                        anchors.centerIn: parent
                                        text: I18n.tr(mt.modelData.label)
                                        color: barBpal.fg
                                        font.family: mt.activeApp ? Fonts.forWeight((mt.activeApp ? Font.DemiBold : Font.Normal), barRef.boldFontFamily)
                                                                  : Fonts.forWeight((mt.activeApp ? Font.DemiBold : Font.Normal), "Open Runde")
                                        font.pixelSize: 14
                                        font.weight: mt.activeApp ? Font.DemiBold : Font.Normal
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onClicked: ui.openPop(mt.modelData.id, mt.mapToItem(ui, 0, 0).x)
                                        onEntered: ui.hoverPop(mt.modelData.id, mt.mapToItem(ui, 0, 0).x)
                                    }
                                }
                            }
                        }

                        // ── centre: workspaces (minimal, text only) ──
                        Row {
                            id: wsRow
                            visible: barRef.barWidgetEnabled("workspaces")
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.verticalCenter: parent.verticalCenter
                            height: 28
                            transformOrigin: Item.Center
                            scale: barRef.barWidgetScale
                            spacing: 0
                            readonly property var mon: Hyprland.monitorFor(perScreen.modelData)
                            readonly property int activeId: mon && mon.activeWorkspace ? mon.activeWorkspace.id : (Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : -1)
                            Repeater {
                                model: barRef.wsIds
                                delegate: Item {
                                    id: wsi
                                    required property var modelData
                                    readonly property bool cur: wsRow.activeId === modelData
                                    readonly property bool busy: barRef.wsOccupied(modelData)
                                    width: 22; height: 28
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: parent.width - 2
                                        height: parent.height - 6
                                        radius: 6
                                        color: wsi.cur ? barBpal.hover : "transparent"
                                        opacity: wsi.cur || wsMa.containsMouse ? 1 : 0
                                        Behavior on opacity { NumberAnimation { duration: 140 } }
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        text: "" + wsi.modelData
                                        color: wsi.cur ? barBpal.fg : (wsi.busy ? barBpal.fg2 : barBpal.fg3)
                                        font.family: barRef.fontForWeight((wsi.cur ? Font.DemiBold : Font.Normal), barBpal.fam)
                                        font.pixelSize: 13
                                        font.weight: wsi.cur ? Font.DemiBold : Font.Normal
                                        Behavior on color { ColorAnimation { duration: 140 } }
                                    }
                                    MouseArea {
                                        id: wsMa
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onClicked: { ui.pop = ""; barRef.hlWorkspace("" + wsi.modelData); }
                                    }
                                }
                            }
                            WheelHandler {
                                acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                                onWheel: event => barRef.hlWorkspace(event.angleDelta.y > 0 ? "e-1" : "e+1")
                            }
                        }

                        // ── right: tray, live activities, focus, status items, control center, clock (Alt/Meta+drag to reorder or pull down to hide) ──
                        Item {
                            id: rightRow
                            anchors.right: parent.right
                            anchors.rightMargin: 6
                            anchors.verticalCenter: parent.verticalCenter
                            height: 28
                            transformOrigin: Item.Right
                            scale: barRef.barWidgetScale

                            property string dragId: ""
                            property string dragSub: ""        // the pinned control under the pointer when dragId is "ccPinned"
                            property bool dragHideArmed: false
                            property real dragDx: 0
                            property real dragDy: 0

                            readonly property var slotWidths: ({
                                tray: traySlot.visible ? traySlot.width : 0,
                                liveActivity: liveActBtn.visible ? liveActBtn.width : 0,
                                focus: focusPillBtn.visible ? focusPillBtn.width : 0,
                                ccPinned: ccPinSlot.visible ? ccPinSlot.width : 0,
                                weather: wxBtn.visible ? wxBtn.width : 0,
                                bluetooth: btBtn.visible ? btBtn.width : 0,
                                volume: volBtn.visible ? volBtn.width : 0,
                                keyboard: kbBtn.visible ? kbBtn.width : 0,
                                cpuRam: sysResBtn.visible ? sysResBtn.width : 0,
                                battery: batBtn.visible ? batBtn.width : 0,
                                notifications: bellBtn.visible ? bellBtn.width : 0,
                                wifi: wifiBtn.visible ? wifiBtn.width : 0,
                                search: searchBtn.visible ? searchBtn.width : 0,
                                controlCenter: ccBtn.visible ? ccBtn.width : 0,
                                clock: clockBtn.visible ? clockBtn.width : 0
                            })
                            // macOS 27: status items that do not fit next to the app menus (notch, narrow screen, many items) move into
                            // the overflow menu under a chevron instead of overlapping the menus. Clock and Control Center always stay.
                            readonly property real avail: (barBg.width - 6 - leftRow.x - leftRow.width * leftRow.scale - 12) / scale
                            readonly property var over: {
                                var ids = MenuBar.overflowSlots(barRef.rightBarOrder, slotWidths, avail, overChev.width), m = {};
                                for (var i = 0; i < ids.length; i++) m[ids[i]] = true;
                                m._any = ids.length > 0;
                                return m;
                            }
                            // x of every item: in the bar (chevron first) or, when it overflowed, in the overflow menu (_shelf = its width)
                            readonly property var slotX: {
                                var order = barRef.rightBarOrder, pos = {}, acc = over._any ? overChev.width : 0, sacc = 0;
                                for (var i = 0; i < order.length; i++) {
                                    var sid = order[i], w = Number(slotWidths[sid] || 0);
                                    if (over[sid]) { pos[sid] = sacc; sacc += w; continue; }
                                    pos[sid] = acc;
                                    acc += w;
                                }
                                pos._total = acc;
                                pos._shelf = sacc;
                                return pos;
                            }
                            width: slotX._total || 0
                            function slotHit(px) {
                                var order = barRef.rightBarOrder;
                                for (var i = 0; i < order.length; i++) {
                                    var sid = order[i], w = Number(slotWidths[sid] || 0);
                                    if (w <= 0 || over[sid]) continue;
                                    var sx = Number(slotX[sid] || 0);
                                    if (px >= sx && px <= sx + w) return sid;
                                }
                                return "";
                            }
                            // a pinned control: switches toggle right away, the rest open their Control Center page
                            function pinClick(id) {
                                switch (id) {
                                case "airplane": barRef.toggleAirplane(); return;
                                case "nightshift": barRef.nightOn = !barRef.nightOn; return;
                                case "keepawake": barRef.keepAwake = !barRef.keepAwake; return;
                                case "gaming": barRef.toggleGaming(); return;
                                case "tv": barRef.toggleTvMode(); return;
                                case "record": barRef.toggleRecording(); return;
                                case "airdrop": barRef.toggleAirDrop(); return;
                                case "timer": if (barRef.hub && barRef.hub.clock) barRef.hub.clock.open("timers"); return;
                                case "mirroring": if (barRef.mirroringActive) { barRef.stopMirroring(); return; } ui.ccPage = "mirroring"; break;
                                default: ui.ccPage = "";
                                }
                                if (ui.pop !== "cc") ui.openPop("cc", 0);
                            }
                            function hideSlot(sid) {
                                var spec = MenuBar.hideableBarItem(sid);
                                if (!spec) return;
                                if (spec.kind === "barWidget") barRef.setBarWidget(spec.id, false);
                                else if (spec.kind === "prop") {
                                    switch (spec.prop) {
                                    case "showTray": barRef.showTray = false; break;
                                    case "liveActivities": barRef.liveActivities = false; break;
                                    case "showBattery": barRef.showBattery = false; break;
                                    case "showSearch": barRef.showSearch = false; break;
                                    }
                                }
                                else if (spec.kind === "pinned" && dragSub !== "") barRef.setBarMode(dragSub, "never");
                            }

                            // Alt/Meta + drag overlay: transparent to normal clicks, activates only when modifier is held
                            MouseArea {
                                id: barReorderMa
                                anchors.fill: parent
                                z: 50
                                property real startX: 0
                                property real startY: 0
                                cursorShape: rightRow.dragId !== "" ? Qt.ClosedHandCursor : Qt.ArrowCursor
                                onPressed: mouse => {
                                    var sid = rightRow.slotHit(mouse.x);
                                    // a pinned control can also be dragged out without a modifier while Edit Controls is open (like macOS)
                                    var editPin = ui.ccEdit && sid === "ccPinned";
                                    if ((mouse.modifiers & (Qt.AltModifier | Qt.MetaModifier)) === 0 && !editPin) {
                                        mouse.accepted = false;
                                        return;
                                    }
                                    if (!sid) { mouse.accepted = false; return; }
                                    rightRow.dragSub = sid === "ccPinned" ? ccPinSlot.idAt(mouse.x - (rightRow.slotX.ccPinned || 0)) : "";
                                    rightRow.dragId = sid;
                                    rightRow.dragHideArmed = false;
                                    rightRow.dragDx = 0;
                                    rightRow.dragDy = 0;
                                    startX = mouse.x;
                                    startY = mouse.y;
                                    mouse.accepted = true;
                                }
                                onPositionChanged: mouse => {
                                    if (rightRow.dragId === "") return;
                                    rightRow.dragDx = mouse.x - startX;
                                    rightRow.dragDy = Math.max(0, mouse.y - startY);
                                    rightRow.dragHideArmed = rightRow.dragDy > 30 && MenuBar.hideableBarItem(rightRow.dragId) !== null;
                                    if (!rightRow.dragHideArmed) {
                                        var over = rightRow.slotHit(mouse.x);
                                        if (over && over !== rightRow.dragId) {
                                            barRef.barRightOrder = MenuBar.reorderRightItems(barRef.barRightOrder, rightRow.dragId, over);
                                            startX = mouse.x;
                                            rightRow.dragDx = 0;
                                        }
                                    }
                                }
                                onReleased: {
                                    if (rightRow.dragId !== "" && rightRow.dragHideArmed) rightRow.hideSlot(rightRow.dragId);
                                    rightRow.dragId = "";
                                    rightRow.dragHideArmed = false;
                                    rightRow.dragDx = 0;
                                    rightRow.dragDy = 0;
                                }
                                onCanceled: {
                                    rightRow.dragId = "";
                                    rightRow.dragHideArmed = false;
                                    rightRow.dragDx = 0;
                                    rightRow.dragDy = 0;
                                }
                            }

                            // Visual "× Hide" badge while dragging a Menu Bar item downward off the bar (macOS Cmd+drag remove feedback)
                            Rectangle {
                                visible: rightRow.dragId !== "" && rightRow.dragHideArmed
                                z: 60
                                x: Math.max(0, Math.min(rightRow.width - width, (rightRow.slotX[rightRow.dragId] || 0) + rightRow.dragDx))
                                y: barRef.barH + 6
                                height: 20; radius: 10; width: hideBadgeT.implicitWidth + 14
                                color: "#FF453A"
                                Text {
                                    id: hideBadgeT; anchors.centerIn: parent
                                    text: "\u00d7 " + I18n.tr("Hide")
                                    color: "#FFFFFF"; font.pixelSize: 10; font.weight: Font.DemiBold
                                }
                            }

                            // Edit Controls: a control dragged over the bar shows where it will land (the pinned slot)
                            Rectangle {
                                visible: ui.ccPinHover
                                z: 60
                                x: (rightRow.slotX.ccPinned || 0) - width - 2; y: 3
                                width: 28; height: 22; radius: 6
                                color: Qt.rgba(barRef.accent.r, barRef.accent.g, barRef.accent.b, 0.28)
                                border.width: 1.5; border.color: barRef.accent
                                Text { anchors.centerIn: parent; text: "+"; color: barBpal.fg; font.pixelSize: 15; font.weight: Font.DemiBold }
                            }
                            // Accessibility "Show borders": a contour around every status item in the bar (tray icons draw their own)
                            Repeater {
                                model: barRef.showBorders ? barRef.rightBarOrder : []
                                delegate: Rectangle {
                                    required property string modelData
                                    readonly property real w: Number(rightRow.slotWidths[modelData] || 0)
                                    visible: modelData !== "tray" && w > 0 && !rightRow.over[modelData]
                                    x: (rightRow.slotX[modelData] || 0) + (rightRow.dragId === modelData ? rightRow.dragDx : 0) + 1
                                    y: 3 + (rightRow.dragId === modelData ? rightRow.dragDy : 0)
                                    width: w - 2; height: 22; radius: 6
                                    color: "transparent"
                                    border.width: 1
                                    border.color: barBpal.dark ? barRef.a11yBorderDark : barRef.a11yBorderLight
                                }
                            }

                            // overflow chevron: opens the menu with the items that did not fit
                            Item {
                                id: overChev
                                visible: rightRow.over._any
                                width: 24; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "overflow" ? barBpal.hover : "transparent"
                                }
                                Glyph { anchors.centerIn: parent; width: 16; height: 16; kind: "chevrons"; level: 1; color: barBpal.fg2 }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: { overflowPopL.ax = overChev.mapToItem(ui, 0, 0).x; ui.openPop("overflow", overflowPopL.ax); }
                                }
                            }

                            // tray + collapse arrow wrapped as one reorderable slot
                            Row {
                                id: traySlot
                                x: (rightRow.slotX.tray || 0) + (rightRow.dragId === "tray" ? rightRow.dragDx : 0)
                                parent: rightRow.over.tray ? overflowShelf : rightRow
                                y: rightRow.dragId === "tray" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "tray" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.showTray && barRef.trayAllowedCount > 0
                                height: 28
                                spacing: 0

                                Repeater {
                                    model: barRef.showTray ? SystemTray.items : null
                                    delegate: Item {
                                        id: tray
                                        required property var modelData
                                        // Settings › Menu Bar › "Allow in the Menu Bar" can keep an app out of the tray
                                        readonly property bool allowed: barRef.trayAllowed(modelData)
                                        readonly property bool shown: allowed && (ui.trayExpanded || !barRef.trayCollapse)
                                        visible: allowed
                                        width: shown ? 26 : 0; height: 28
                                        opacity: shown ? 1 : 0
                                        clip: true
                                        enabled: shown
                                        Behavior on width { NumberAnimation { duration: barRef.reduceMotion ? 0 : 220; easing.type: Easing.OutCubic } }
                                        Behavior on opacity { NumberAnimation { duration: barRef.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                                        Rectangle {
                                            anchors.centerIn: parent
                                            width: parent.width - 2
                                            height: parent.height - 6
                                            radius: 6
                                            color: (ui.pop === "tray" && ui.trayItem === tray.modelData) ? barBpal.hover : "transparent"
                                            border.width: barRef.showBorders ? 1 : 0
                                            border.color: barBpal.dark ? barRef.a11yBorderDark : barRef.a11yBorderLight
                                        }
                                        Image {
                                            anchors.centerIn: parent
                                            width: 16; height: 16
                                            source: tray.modelData.icon
                                            sourceSize: Qt.size(32, 32)
                                            fillMode: Image.PreserveAspectFit
                                            asynchronous: true
                                            smooth: true
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
                                            hoverEnabled: true
                                            onContainsMouseChanged: ui.tipHover(tray.modelData, containsMouse, tray.mapToItem(ui, tray.width / 2, 0).x)
                                            onPressed: ui.tipDismiss()
                                            onClicked: mouse => {
                                                var p = tray.mapToItem(ui, 0, 0);
                                                if (mouse.button === Qt.RightButton || (mouse.button === Qt.LeftButton && tray.modelData.onlyMenu))
                                                    ui.openTray(tray.modelData, p.x);
                                                else if (mouse.button === Qt.MiddleButton)
                                                    tray.modelData.secondaryActivate();
                                                else
                                                    tray.modelData.activate();
                                            }
                                        }
                                    }
                                }

                                // arrow that opens and closes the collapsed tray
                                Item {
                                    visible: barRef.showTray && barRef.trayCollapse && barRef.trayAllowedCount > 0
                                    width: visible ? 24 : 0
                                    height: 28
                                    Glyph {
                                        anchors.centerIn: parent
                                        width: 16; height: 16
                                        kind: "chevrons"
                                        level: ui.trayExpanded ? 1 : 0
                                        Behavior on level { NumberAnimation { duration: barRef.reduceMotion ? 0 : 260; easing.type: Easing.OutCubic } }
                                        color: barBpal.fg2
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        onClicked: ui.trayExpanded = !ui.trayExpanded
                                    }
                                }
                            }

                            // Live Activities pill (macOS Tahoe style: recording, active Clock timer / stopwatch, ringing alarm, Discord call)
                            Item {
                                id: liveActBtn
                                readonly property var clk: barRef.hub ? barRef.hub.clock : null
                                readonly property var activities: barRef.liveActivities ? MenuBar.buildLiveActivities({
                                    recording: barRef.recording || barRef.recRun,
                                    recSecs: barRef.recSecs,
                                    transcribing: barRef.txRecording,
                                    transcribeBusy: barRef.txBusy,
                                    transcribeBusyText: barRef.txState === "summarizing" ? "Summarizing\u2026" : "Transcribing\u2026",
                                    transcribeSecs: barRef.txSecs,
                                    transcribeSource: barRef.txSource,
                                    transcribeIdle: barRef.txEnabled,
                                    ringing: clk ? clk.ringing : null,
                                    timerState: clk && clk.timer ? clk.timer.state : "idle",
                                    timerLeftMs: clk && clk.timerLeft ? barRef.ticked(clk.nowMs, clk.timerLeft()) : 0,
                                    stopwatchRunning: !!(clk && clk.sw && clk.sw.running),
                                    stopwatchMs: clk && clk.swElapsed ? barRef.ticked(clk.nowMs, clk.swElapsed()) : 0,
                                    clockWinVisible: !!(clk && clk.winVisible),
                                    discordInCall: !!(barRef.discordState && barRef.discordState.inCall),
                                    discordMuted: !!(barRef.discordState && barRef.discordState.muted),
                                    discordDeaf: !!(barRef.discordState && barRef.discordState.deaf)
                                }) : []
                                ListModel { id: liveActModel }
                                onActivitiesChanged: barRef.syncLiveActs(liveActModel, activities)
                                Component.onCompleted: barRef.syncLiveActs(liveActModel, activities)
                                visible: barRef.liveActivities && activities.length > 0
                                width: visible ? (liveActRow.implicitWidth + 6) : 0
                                height: 28
                                x: (rightRow.slotX.liveActivity || 0) + (rightRow.dragId === "liveActivity" ? rightRow.dragDx : 0)
                                parent: rightRow.over.liveActivity ? overflowShelf : rightRow
                                y: rightRow.dragId === "liveActivity" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "liveActivity" && rightRow.dragHideArmed ? 0.45 : 1

                                Row {
                                    id: liveActRow
                                    anchors.centerIn: parent
                                    spacing: 4
                                    Repeater {
                                        model: liveActModel
                                        delegate: Rectangle {
                                            id: actPill
                                            required property string actKind
                                            required property string actText
                                            required property string actColor
                                            required property bool actPulse
                                            required property string actAction
                                            required property string actStop
                                            // Only animate while this pill is actually visible on screen (not hidden,
                                            // not auto-hidden, not tucked in a closed overflow shelf, not in Game Mode).
                                            readonly property bool animActive: visible && liveActBtn.visible && win.visible && win.barShown && (!rightRow.over.liveActivity || ui.pop === "overflow") && actPulse && !barRef.reduceMotion && !barRef.gaming
                                            height: 20; radius: 10
                                            width: actContent.implicitWidth + 14
                                            color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.24)
                                            border.width: 1
                                            border.color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.55)
                                            Row {
                                                id: actContent
                                                anchors.centerIn: parent
                                                spacing: 5
                                                Row {
                                                    id: actWaveRow
                                                    visible: actPill.actKind === "wave"
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    spacing: 2
                                                    Repeater {
                                                        model: [7, 12, 8]
                                                        Rectangle {
                                                            id: actWaveBar
                                                            required property int modelData
                                                            required property int index
                                                            width: 2; radius: 1
                                                            height: modelData
                                                            anchors.verticalCenter: parent.verticalCenter
                                                            color: barBpal.fg       // the pill is already tinted in actColor; bars in it would vanish
                                                            SequentialAnimation on height {
                                                                running: actWaveBar.visible && actWaveRow.visible && actPill.animActive
                                                                loops: Animation.Infinite
                                                                NumberAnimation { from: 4; to: 12; duration: 380 + index * 90 }
                                                                NumberAnimation { from: 12; to: 5; duration: 420 + index * 70 }
                                                            }
                                                        }
                                                    }
                                                }
                                                Rectangle {
                                                    id: actPulseDot
                                                    visible: actPill.actKind !== "wave"
                                                    width: 6; height: 6; radius: 3
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    color: actPill.actColor
                                                    SequentialAnimation on opacity {
                                                        running: actPulseDot.visible && actPill.animActive
                                                        loops: Animation.Infinite
                                                        NumberAnimation { from: 1.0; to: 0.35; duration: 700 }
                                                        NumberAnimation { from: 0.35; to: 1.0; duration: 700 }
                                                    }
                                                }
                                                Text {
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    text: actPill.actText
                                                    color: barBpal.fg
                                                    font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam)
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                }
                                                Rectangle {
                                                    visible: !!actPill.actStop
                                                    width: 14; height: 14; radius: 4
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    color: Qt.rgba(Qt.color(actPill.actColor).r, Qt.color(actPill.actColor).g, Qt.color(actPill.actColor).b, 0.92)
                                                    Rectangle { anchors.centerIn: parent; width: 6; height: 6; radius: 1.5; color: "#FFFFFF" }
                                                }
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: mouse => {
                                                    var a = actPill.actAction;
                                                    if (a === "stopRecording") barRef.toggleRecording();
                                                    else if (a === "transcribeOpen") ui.openPop("transcribe", actPill.mapToItem(ui, actPill.width / 2, 0).x);
                                                    else if (a === "stopRing") { if (liveActBtn.clk) liveActBtn.clk.stopRing(); }
                                                    else if (a === "timer") {
                                                        if (!liveActBtn.clk) return;
                                                        if (mouse.button === Qt.RightButton) liveActBtn.clk.open("timers");
                                                        else if (liveActBtn.clk.timer.state === "running") liveActBtn.clk.pauseTimer();
                                                        else liveActBtn.clk.resumeTimer();
                                                    } else if (a === "stopwatch") {
                                                        if (liveActBtn.clk) liveActBtn.clk.open("stopwatch");
                                                    } else if (a === "discord") {
                                                        if (mouse.button === Qt.RightButton) barRef.discordAction("toggle-mute");
                                                        else ui.openPop("hub", 38);
                                                    }
                                                }
                                            }
                                            MouseArea {
                                                visible: !!actPill.actStop
                                                width: 18; height: 18
                                                anchors.verticalCenter: parent.verticalCenter
                                                anchors.right: parent.right
                                                anchors.rightMargin: 1
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    if (actPill.actStop === "transcribeStop") barRef.txStop();
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // Active Focus mode indicator pill
                            Item {
                                id: focusPillBtn
                                readonly property var prof: barRef.activeFocusProfile
                                // Settings › Menu Bar › Focus: Show When Active (default) | Always (a plain moon while Focus is off) | Never
                                visible: barRef.barShown("focus")
                                width: visible ? (focusPillRect.width + 6) : 0
                                height: 28
                                x: (rightRow.slotX.focus || 0) + (rightRow.dragId === "focus" ? rightRow.dragDx : 0)
                                parent: rightRow.over.focus ? overflowShelf : rightRow
                                y: rightRow.dragId === "focus" ? rightRow.dragDy : 0
                                Rectangle {
                                    id: focusPillRect
                                    anchors.centerIn: parent
                                    height: 20; radius: 10
                                    width: focusPillRow.implicitWidth + 14
                                    readonly property color tintC: focusPillBtn.prof ? Qt.color(focusPillBtn.prof.color) : "#AF52DE"
                                    color: focusPillBtn.prof ? Qt.rgba(tintC.r, tintC.g, tintC.b, 0.24) : "transparent"
                                    border.width: focusPillBtn.prof ? 1 : 0
                                    border.color: Qt.rgba(tintC.r, tintC.g, tintC.b, 0.55)
                                    Row {
                                        id: focusPillRow
                                        anchors.centerIn: parent
                                        spacing: 4
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 12; height: 12
                                            kind: focusPillBtn.prof ? focusPillBtn.prof.glyph : "moon"
                                            color: barBpal.fg
                                        }
                                        Text {
                                            visible: focusPillBtn.prof !== null
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: focusPillBtn.prof ? I18n.tr(focusPillBtn.prof.name) : ""
                                            color: barBpal.fg
                                            font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam)
                                            font.pixelSize: 11
                                            font.weight: Font.DemiBold
                                        }
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: mouse => {
                                        if (mouse.button === Qt.RightButton) barRef.setFocusMode("", false);
                                        else { ui.ccPage = "focus"; ui.openPop("cc", 0); }
                                    }
                                }
                            }

                            // Control Center controls pinned to the menu bar (Settings › Menu Bar, or a tile dragged onto the bar in Edit Controls);
                            // Alt/Meta-drag one down off the bar, or drag it while Edit Controls is open, to take it out again
                            Row {
                                id: ccPinSlot
                                x: (rightRow.slotX.ccPinned || 0) + (rightRow.dragId === "ccPinned" ? rightRow.dragDx : 0)
                                parent: rightRow.over.ccPinned ? overflowShelf : rightRow
                                y: rightRow.dragId === "ccPinned" ? rightRow.dragDy : 0
                                visible: barRef.barPinned.length > 0
                                height: 28
                                function idAt(px) { var i = Math.floor(px / 28); return i >= 0 && i < barRef.barPinned.length ? barRef.barPinned[i] : ""; }
                                Repeater {
                                    model: barRef.barPinned
                                    delegate: Item {
                                        id: pinItem
                                        required property string modelData
                                        readonly property bool on: !!barRef.barActive[modelData]
                                        width: 28; height: 28
                                        opacity: rightRow.dragId === "ccPinned" && rightRow.dragSub === modelData && rightRow.dragHideArmed ? 0.45 : 1
                                        Rectangle {
                                            anchors.centerIn: parent
                                            width: parent.width - 2; height: parent.height - 6; radius: 6
                                            color: pinMa.containsMouse ? barBpal.hover : "transparent"
                                        }
                                        Glyph {
                                            visible: pinItem.modelData !== "timer"
                                            anchors.centerIn: parent; width: 16; height: 16
                                            kind: pinItem.modelData === "record" && barRef.recording ? "stoprec" : barRef.ccPinGlyph(pinItem.modelData)
                                            color: pinItem.modelData === "record" && pinItem.on ? "#FF453A" : (pinItem.on ? barBpal.fg : barBpal.fg2)
                                        }
                                        ClockGlyph {
                                            visible: pinItem.modelData === "timer"
                                            anchors.centerIn: parent; width: 15; height: 15
                                            kind: "timer"; color: pinItem.on ? barBpal.fg : barBpal.fg2
                                        }
                                        MouseArea {
                                            id: pinMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            onClicked: rightRow.pinClick(pinItem.modelData)
                                        }
                                    }
                                }
                            }
                            // Weather (opt-in): symbol + temperature from the desktop widget's data; a click opens the forecast popover
                            Item {
                                id: wxBtn
                                readonly property var wx: barRef.hub && barRef.hub.widgets ? barRef.hub.widgets : null
                                readonly property bool on: barRef.barWidgetEnabled("weather") && wx !== null && wx.wxReady
                                x: (rightRow.slotX.weather || 0) + (rightRow.dragId === "weather" ? rightRow.dragDx : 0)
                                parent: rightRow.over.weather ? overflowShelf : rightRow
                                y: rightRow.dragId === "weather" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "weather" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: on
                                width: on ? wxRow.implicitWidth + 14 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "weather" ? barBpal.hover : "transparent"
                                }
                                Row {
                                    id: wxRow
                                    anchors.centerIn: parent
                                    spacing: 4
                                    WeatherIcon { anchors.verticalCenter: parent.verticalCenter; size: 17; kind: wxBtn.wx && wxBtn.wx.wxInfo ? wxBtn.wx.wxInfo.k : "sun" }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: wxBtn.wx ? Math.round(wxBtn.wx.wxTemp) + "\u00b0" : ""
                                        color: barBpal.fg
                                        font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam); font.pixelSize: 13; font.weight: Font.DemiBold
                                        font.features: { "tnum": 1 }
                                    }
                                }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("weather", wxBtn.mapToItem(ui, 0, 0).x + wxBtn.width / 2) }
                            }
                            // Bluetooth has its own optional widget; it remains visible when the radio is off.
                            Item {
                                id: btBtn
                                x: (rightRow.slotX.bluetooth || 0) + (rightRow.dragId === "bluetooth" ? rightRow.dragDx : 0)
                                parent: rightRow.over.bluetooth ? overflowShelf : rightRow
                                y: rightRow.dragId === "bluetooth" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "bluetooth" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barShown("bluetooth")       // bar widget on/off + Always / Show When Active
                                width: barRef.barShown("bluetooth") ? 26 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "bt" ? barBpal.hover : "transparent"
                                }
                                Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: "bluetooth"; color: barRef.btOn && barRef.btConnected > 0 ? barBpal.fg : barBpal.fg2 }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("bt", btBtn.mapToItem(ui, 0, 0).x) }
                            }
                            // volume (opens a popover with just the volume slider)
                            Item {
                                id: volBtn
                                x: (rightRow.slotX.volume || 0) + (rightRow.dragId === "volume" ? rightRow.dragDx : 0)
                                parent: rightRow.over.volume ? overflowShelf : rightRow
                                y: rightRow.dragId === "volume" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "volume" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barShown("sound")       // bar widget on/off + Always / Show When Active
                                width: barRef.barShown("sound") ? 28 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "vol" ? barBpal.hover : "transparent"
                                }
                                Glyph { anchors.centerIn: parent; width: 18; height: 18; zoom: 1.1; kind: "speaker"; level: barRef.volLevel; color: barBpal.fg }
                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: ui.openPop("vol", volBtn.mapToItem(ui, 0, 0).x + volBtn.width / 2)
                                    onWheel: wheel => barRef.setVolume(barRef.volume + (wheel.angleDelta.y > 0 ? 0.03 : -0.03))
                                }
                            }
                            // keyboard layout: click = next layout, right-click = pick from a list, scroll = cycle
                            Item {
                                id: kbBtn
                                x: (rightRow.slotX.keyboard || 0) + (rightRow.dragId === "keyboard" ? rightRow.dragDx : 0)
                                parent: rightRow.over.keyboard ? overflowShelf : rightRow
                                y: rightRow.dragId === "keyboard" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "keyboard" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barWidgetEnabled("keyboard") && barRef.kbLayouts.length !== 1
                                width: barRef.barWidgetEnabled("keyboard") && barRef.kbLayouts.length !== 1 ? 34 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: (ui.pop === "kb" || kbMouse.containsMouse) ? barBpal.hover : "transparent"
                                }
                                // bold label: Open Runde only ships Regular + Semibold, so a second copy 0.4 px to the side thickens the stems
                                Item {
                                    anchors.centerIn: parent
                                    width: kbTxt.implicitWidth + 1; height: kbTxt.implicitHeight
                                    Text {
                                        x: 0.4; anchors.verticalCenter: parent.verticalCenter
                                        text: barRef.keyboardLayout
                                        color: barBpal.fg
                                        font.family: barRef.fontForWeight(Font.Bold, barBpal.fam); font.pixelSize: 12; font.weight: Font.Bold
                                    }
                                    Text {
                                        id: kbTxt
                                        x: 0; anchors.verticalCenter: parent.verticalCenter
                                        text: barRef.keyboardLayout
                                        color: barBpal.fg
                                        font.family: barRef.fontForWeight(Font.Bold, barBpal.fam); font.pixelSize: 12; font.weight: Font.Bold
                                    }
                                }
                                MouseArea {
                                    id: kbMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                                    onClicked: mouse => {
                                        if (mouse.button === Qt.RightButton) ui.openPop("kb", kbBtn.mapToItem(ui, 0, 0).x + kbBtn.width / 2);
                                        else barRef.cycleKeyboardLayout(1);
                                    }
                                    onWheel: wheel => barRef.cycleKeyboardLayout(wheel.angleDelta.y > 0 ? -1 : 1)
                                }
                            }
                            // System Monitor (CPU, RAM, GPU, Disk, Temp, Net)
                            Item {
                                id: sysResBtn
                                x: (rightRow.slotX.cpuRam || 0) + (rightRow.dragId === "cpuRam" ? rightRow.dragDx : 0)
                                parent: rightRow.over.cpuRam ? overflowShelf : rightRow
                                y: rightRow.dragId === "cpuRam" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "cpuRam" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barWidgetEnabled("cpuRam")
                                width: visible ? (sysResRow.width + 12) : 0
                                height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: (ui.pop === "sys" || sysResMouse.containsMouse) ? barBpal.hover : "transparent"
                                }
                                Row {
                                    id: sysResRow
                                    anchors.centerIn: parent
                                    spacing: 6
                                    // CPU
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showCpu
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "cpu"
                                            color: barRef.cpuUsage > 85 ? "#FF453A" : (barRef.cpuUsage > 60 ? "#FF9F0A" : barBpal.fg2)
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.cpuUsage + "%"
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                    // RAM
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showRam
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "ram"
                                            color: barRef.ramUsage > 85 ? "#FF453A" : (barRef.ramUsage > 75 ? "#FF9F0A" : barBpal.fg2)
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.ramUsage + "%"
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                    // GPU
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showGpu && barRef.hasGpu
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "gpu"
                                            color: barRef.gpuUsage > 85 ? "#FF453A" : (barRef.gpuUsage > 60 ? "#FF9F0A" : barBpal.fg2)
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.gpuUsage + "%"
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                    // Disk
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showDisk
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "disk"
                                            color: barRef.diskUsage > 90 ? "#FF453A" : (barRef.diskUsage > 75 ? "#FF9F0A" : barBpal.fg2)
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.diskUsage + "%"
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                    // Temp
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showTemp && barRef.hasTemp
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "temp"
                                            color: barRef.cpuTemp > 80 ? "#FF453A" : (barRef.cpuTemp > 68 ? "#FF9F0A" : barBpal.fg2)
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.cpuTemp + "°C"
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                    // Net
                                    Row {
                                        spacing: 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: barRef.showNet
                                        Glyph {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 14; height: 14
                                            kind: "net"
                                            color: barBpal.fg2
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: barRef.netSpeed
                                            color: barBpal.fg
                                            font.family: barBpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                        }
                                    }
                                }
                                MouseArea {
                                    id: sysResMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    cursorShape: Qt.PointingHandCursor
                                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                                    onClicked: mouse => {
                                        if (mouse.button === Qt.RightButton) {
                                            if (barRef.hub && barRef.hub.dialogs) barRef.hub.dialogs.openActivity();
                                            else Quickshell.execDetached(["sh", "-c", "set -f; flatpak run org.gnome.SystemMonitor 2>/dev/null || gnome-system-monitor 2>/dev/null || btop 2>/dev/null || htop 2>/dev/null || $1 -e btop || $1 -e htop", "sh", barRef.terminal || "kitty"]);
                                        } else {
                                            ui.openPop("sys", sysResBtn.mapToItem(ui, 0, 0).x + sysResBtn.width / 2);
                                        }
                                    }
                                }
                            }
                            // battery
                            Item {
                                id: batBtn
                                x: (rightRow.slotX.battery || 0) + (rightRow.dragId === "battery" ? rightRow.dragDx : 0)
                                parent: rightRow.over.battery ? overflowShelf : rightRow
                                y: rightRow.dragId === "battery" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "battery" && rightRow.dragHideArmed ? 0.45 : 1
                                // Battery Options → "Show Energy Mode": the badge also shows on machines without a battery
                                readonly property bool on: MenuBar.batteryItemShown(barRef.showBattery, barRef.hasBattery, barRef.energyBadge)
                                onOnChanged: if (!on && ui.pop === "bat") ui.pop = ""
                                visible: on
                                width: on ? batRow.width + 14 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 7
                                    color: ui.pop === "bat" ? barBpal.hover : "transparent"
                                }
                                Row {
                                    id: batRow
                                    anchors.centerIn: parent
                                    spacing: 5
                                    Glyph {
                                        visible: barRef.energyBadge !== ""
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 15; height: 15
                                        kind: barRef.energyBadge
                                        level: barRef.energyProfile === "performance" ? 2 : 1
                                        color: barRef.energyProfile === "power-saver" ? "#FFD60A" : (barRef.energyProfile === "performance" ? "#FF9F0A" : barBpal.fg)
                                    }
                                    Text {
                                        id: batPctText
                                        visible: barRef.showBatteryPercent && barRef.hasBattery
                                        anchors.verticalCenter: parent.verticalCenter
                                        // room for "100%" so the icons beside it do not shift as the charge changes
                                        width: Math.ceil(Math.max(implicitWidth, batPctFull.advanceWidth))
                                        horizontalAlignment: Text.AlignRight
                                        text: barRef.batPct + "%"
                                        color: barBpal.fg
                                        font.family: barRef.fontForWeight(Font.Normal, barBpal.fam); font.pixelSize: 12
                                        TextMetrics { id: batPctFull; font: batPctText.font; text: "100%" }
                                    }
                                    Item {
                                        visible: barRef.hasBattery
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 25; height: 12
                                        Rectangle {
                                            id: bbody
                                            width: 22; height: 12; radius: 3.5
                                            color: "transparent"
                                            border.width: 1
                                            border.color: barBpal.fg2
                                            Rectangle {
                                                x: 1.5; y: 1.5
                                                width: Math.max(2, (parent.width - 3) * Math.min(1, barRef.batPct / 100))
                                                height: parent.height - 3
                                                radius: 2
                                                color: barRef.charging ? "#30D158" : (barRef.batPct <= 15 ? "#FF453A" : barBpal.fg)
                                            }
                                        }
                                        Rectangle { x: 23; y: 4; width: 2; height: 4; radius: 1; color: barBpal.fg2 }
                                        Glyph {
                                            visible: barRef.charging
                                            anchors.centerIn: bbody
                                            width: 9; height: 9
                                            kind: "bolt"
                                            color: barBpal.dark ? "#111" : "#fff"
                                        }
                                    }
                                }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("bat", batBtn.mapToItem(ui, 0, 0).x + batBtn.width / 2) }
                            }
                            // notification system (bell)
                            Item {
                                id: bellBtn
                                x: (rightRow.slotX.notifications || 0) + (rightRow.dragId === "notifications" ? rightRow.dragDx : 0)
                                parent: rightRow.over.notifications ? overflowShelf : rightRow
                                y: rightRow.dragId === "notifications" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "notifications" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barWidgetEnabled("notifications")
                                width: barRef.barWidgetEnabled("notifications") ? 28 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "notif" ? barBpal.hover : "transparent"
                                }
                                Glyph { anchors.centerIn: parent; width: 16; height: 16; kind: "bell"; color: barRef.notifDnd ? barBpal.fg2 : barBpal.fg }
                                Rectangle {
                                    visible: barRef.notifUnread > 0 && !barRef.notifDnd
                                    x: parent.width / 2 + 2; y: parent.height / 2 - 8
                                    width: 7; height: 7; radius: 3.5
                                    color: "#FF453A"
                                }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("notif", bellBtn.mapToItem(ui, 0, 0).x) }
                            }
                            // wifi
                            Item {
                                id: wifiBtn
                                x: (rightRow.slotX.wifi || 0) + (rightRow.dragId === "wifi" ? rightRow.dragDx : 0)
                                parent: rightRow.over.wifi ? overflowShelf : rightRow
                                y: rightRow.dragId === "wifi" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "wifi" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barShown("wifi")       // bar widget on/off + Always / Show When Active
                                width: barRef.barShown("wifi") ? 28 : 0; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "wifi" ? barBpal.hover : "transparent"
                                }
                                Glyph { anchors.centerIn: parent; width: 18; height: 18; kind: barRef.showEthernet ? "ethernet" : "wifi"; level: barRef.wifiOn ? (barRef.wifiLevel || 1) : 3; flag: !barRef.wifiOn && !barRef.showEthernet; color: (barRef.wifiOn || barRef.showEthernet) ? barBpal.fg : barBpal.fg2 }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("wifi", wifiBtn.mapToItem(ui, 0, 0).x) }
                            }
                            // search
                            Item {
                                id: searchBtn
                                x: (rightRow.slotX.search || 0) + (rightRow.dragId === "search" ? rightRow.dragDx : 0)
                                parent: rightRow.over.search ? overflowShelf : rightRow
                                y: rightRow.dragId === "search" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "search" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.showSearch
                                width: barRef.showSearch ? 28 : 0; height: 28
                                Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: "search"; color: barBpal.fg }
                                MouseArea { anchors.fill: parent; onClicked: { if (barRef.launcher !== "") { ui.pop = ""; barRef.search(); } else ui.openPop("spot", 0); } }
                            }
                            // control center
                            Item {
                                id: ccBtn
                                x: (rightRow.slotX.controlCenter || 0) + (rightRow.dragId === "controlCenter" ? rightRow.dragDx : 0)
                                y: rightRow.dragId === "controlCenter" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "controlCenter" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.ccEnabled && barRef.barWidgetEnabled("controlCenter")
                                // the widget grows to the right while a privacy dot is showing, so the dot sits beside the icon
                                readonly property bool dotsOn: barRef.privacyAny && barRef.barWidgetEnabled("privacy")
                                width: (barRef.ccEnabled && barRef.barWidgetEnabled("controlCenter")) ? 30 + (dotsOn ? ccDots.width + 2 : 0) : 0; height: 28
                                Behavior on width { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "cc" ? barBpal.hover : "transparent"
                                }
                                Glyph { x: 7; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16; kind: "cc"; color: barBpal.fg }
                                // privacy dots like macOS: orange = microphone, green = camera, purple = screen sharing / recording
                                Row {
                                    id: ccDots
                                    visible: ccBtn.dotsOn
                                    x: 27
                                    anchors.verticalCenter: parent.verticalCenter
                                    spacing: 3
                                    Repeater {
                                        model: barRef.privacyDots
                                        delegate: Rectangle {
                                            required property string modelData
                                            width: 7; height: 7; radius: 3.5
                                            color: modelData
                                            border.width: 0.5
                                            border.color: Qt.rgba(0, 0, 0, 0.35)
                                        }
                                    }
                                }
                                MouseArea { anchors.fill: parent; onClicked: ui.openPop("cc", 0) }
                            }
                            // clock
                            Item {
                                id: clockBtn
                                x: (rightRow.slotX.clock || 0) + (rightRow.dragId === "clock" ? rightRow.dragDx : 0)
                                y: rightRow.dragId === "clock" ? rightRow.dragDy : 0
                                opacity: rightRow.dragId === "clock" && rightRow.dragHideArmed ? 0.45 : 1
                                visible: barRef.barWidgetEnabled("clock")
                                // Clock Options → Style Analog: a small dial instead of the digits, the date (if shown) stays as text beside it
                                readonly property bool analog: barRef.clockStyle === "analog"
                                readonly property string dateOnly: barRef.showDate ? I18n.locale().toString(barClock.date, "ddd d MMM") : ""
                                // Proportional digits made the clock (and every status icon left of it) shift each minute / second: the width is
                                // reserved for the same text with every digit swapped for the font's widest one, the text sits right-aligned in it.
                                readonly property real textW: analog ? (dateOnly !== "" ? Math.ceil(clockText.implicitWidth) + 6 : 0) + 17
                                                                     : Math.ceil(Math.max(clockText.implicitWidth, clockWidest.advanceWidth))
                                width: barRef.barWidgetEnabled("clock") ? textW + 16 : 0
                                height: 28
                                FontMetrics { id: clockFm; font: clockText.font }
                                TextMetrics {
                                    id: clockWidest
                                    font: clockText.font
                                    text: {
                                        var best = "0", bw = -1, f = clockFm.font;   // reading font re-picks the digit when the font changes
                                        for (var d = 0; d <= 9; d++) { var w = clockFm.advanceWidth(String(d)); if (w > bw) { bw = w; best = String(d); } }
                                        var txt = barRef.clockText;
                                        return txt.replace(/[0-9]/g, best);
                                    }
                                }
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2; height: parent.height - 6; radius: 6
                                    color: ui.pop === "cal" ? barBpal.hover : "transparent"
                                }
                                Text {
                                    id: clockText
                                    anchors.right: parent.right; anchors.rightMargin: clockBtn.analog ? 8 + 17 + 6 : 8
                                    anchors.verticalCenter: parent.verticalCenter
                                    // "Flash the time separators": the colons turn transparent every other second (rich text keeps their width)
                                    textFormat: barRef.clockFlashSep && !clockBtn.analog ? Text.StyledText : Text.PlainText
                                    text: clockBtn.analog ? clockBtn.dateOnly
                                          : (barRef.clockFlashSep ? MenuBar.clockFlashMarkup(barRef.clockText, barRef.clockSepHidden) : barRef.clockText)
                                    color: barBpal.fg
                                    font.family: Fonts.forWeight(Font.DemiBold, barRef.boldFontFamily)
                                    font.pixelSize: 14
                                    font.weight: Font.DemiBold
                                    font.letterSpacing: 0.1
                                    font.hintingPreference: Font.PreferNoHinting    // hinting snapped the x-height down and made the text look flat
                                    font.kerning: true
                                    renderType: Text.QtRendering
                                    verticalAlignment: Text.AlignVCenter
                                    anchors.verticalCenterOffset: 0.5
                                }
                                Canvas {
                                    id: clockDial
                                    visible: clockBtn.analog
                                    anchors.right: parent.right; anchors.rightMargin: 8
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 17; height: 17
                                    readonly property var dialTime: barClock.date
                                    readonly property color ink: barBpal.fg
                                    onDialTimeChanged: if (visible) requestPaint()
                                    onInkChanged: requestPaint()
                                    onVisibleChanged: if (visible) requestPaint()
                                    onPaint: {
                                        var c = getContext("2d"), r = width / 2, d = dialTime;
                                        c.reset();
                                        c.translate(r, r);
                                        c.strokeStyle = ink; c.fillStyle = ink; c.lineCap = "round";
                                        c.lineWidth = 1.3;
                                        c.beginPath(); c.arc(0, 0, r - 0.8, 0, Math.PI * 2); c.stroke();
                                        function hand(turn, len, w) {
                                            var a = turn * Math.PI * 2 - Math.PI / 2;
                                            c.lineWidth = w;
                                            c.beginPath(); c.moveTo(0, 0); c.lineTo(Math.cos(a) * len, Math.sin(a) * len); c.stroke();
                                        }
                                        hand(((d.getHours() % 12) + d.getMinutes() / 60) / 12, r * 0.48, 1.7);
                                        hand((d.getMinutes() + d.getSeconds() / 60) / 60, r * 0.72, 1.3);
                                        if (barRef.showSeconds) { c.strokeStyle = barRef.accent; hand(d.getSeconds() / 60, r * 0.78, 0.8); }
                                        c.beginPath(); c.arc(0, 0, 1.3, 0, Math.PI * 2); c.fill();
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                                    onClicked: mouse => {
                                        if (mouse.button === Qt.RightButton || !barRef.sidebarWidgets) ui.openPop("cal", 0);
                                        else ui.openPop("notif", clockBtn.mapToItem(ui, 0, 0).x);
                                    }
                                }
                            }
                        }
                    }

                    // ═════════════ LEFT-SIDE LIQUID GLASS HUB (TAHOE BENTO DASHBOARD) ═════════════
                    // Built on the exact same architecture as MacShell's Control Center (`cc`):
                    // No opaque wrapper box — every tile, capsule, pill, and slider knob is its own independent piece of Liquid Glass (`CCTile` / `CCBtn` / `CCPill` / `CCSlider`)
                    // refracting the live windows + wallpaper directly beneath it, with staggered spring entrance, `MorphText`, and `ContourGlow`.
                    PopLoader {
                        id: hubPopL
                        open: ui.pop === "hub"
                        Component.onCompleted: hubPopL.setSource(Qt.resolvedUrl("MacHub.qml"), { barCtx: barRef, uiCtx: ui, ccPalCtx: barCcPal, hostLoader: hubPopL, barHoverCtx: barHover, screenSnapCtx: screenSnap })
                    }

                    // tray hover tooltip (see ui.tipHover): a small frosted pill 6 px under the bar, centred under the icon
                    Rectangle {
                        id: trayTip
                        z: 30
                        readonly property bool on: ui.tipShown && ui.tipText !== "" && ui.pop === "" && ui.height >= barRef.barH + 34
                        visible: on || opacity > 0
                        opacity: on ? 1 : 0
                        Behavior on opacity { enabled: trayTip.on; NumberAnimation { duration: barRef.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic } }
                        width: Math.min(320, tipLabel.implicitWidth + 20)
                        height: 24; radius: 12
                        x: Math.max(6, Math.min(ui.width - width - 6, ui.tipX - width / 2))
                        y: barRef.barH + 6
                        color: barPanelPal.dark ? Qt.rgba(0.17, 0.17, 0.19, 0.88) : Qt.rgba(0.98, 0.98, 0.99, 0.88)
                        border.width: 1
                        border.color: barRef.showBorders ? (barPanelPal.dark ? barRef.a11yBorderDark : barRef.a11yBorderLight)
                                                       : (barPanelPal.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12))
                        Text {
                            id: tipLabel
                            anchors.centerIn: parent
                            width: Math.min(implicitWidth, 300)
                            elide: Text.ElideRight
                            text: ui.tipText
                            color: barPanelPal.fg
                            font.family: barRef.fontForWeight(Font.Medium, barPanelPal.fam); font.pixelSize: 12; font.weight: Font.Medium
                        }
                    }

                    // ═════════ battery popover (click the battery icon; macOS 27 Battery menu) ═════════
                    PopLoader {
                        id: batPopL
                        open: ui.pop === "bat"
                        Component.onCompleted: batPopL.setSource(Qt.resolvedUrl("BatteryPopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, batPopLoader: batPopL })
                    }

                    // ═════════ weather popover (click the Weather item; same data as the desktop widget, no fetch of its own) ═════════
                    PopLoader {
                        id: wxPopL
                        open: ui.pop === "weather"
                        Component.onCompleted: wxPopL.setSource(Qt.resolvedUrl("WeatherPopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, wxPopLoader: wxPopL })
                    }

                    PopLoader {
                        id: volPopL
                        open: ui.pop === "vol"
                        Component.onCompleted: volPopL.setSource(Qt.resolvedUrl("VolumePopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, volPopLoader: volPopL })
                    }

                    // ═════════ keyboard layout popover (right-click the layout label) ═════════
                    PopLoader {
                        id: kbPopL
                        open: ui.pop === "kb"
                        Component.onCompleted: kbPopL.setSource(Qt.resolvedUrl("KeyboardLayoutPopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal })
                    }

                    PopLoader {
                        id: txPopL
                        open: ui.pop === "transcribe"
                        Component.onCompleted: txPopL.setSource(Qt.resolvedUrl("LiveTranscribePopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal })
                    }

                    // ═════════ notification popups (top right, under the bar) ═════════
                    Item {
                        id: toastMask
                        x: toastArea.x; y: toastArea.y
                        width: ui.toastsShown ? toastArea.width : 0
                        height: ui.toastsShown ? toastArea.height : 0
                    }
                    PopGeom { id: menuPop; it: menuPopL.item }
                    PopGeom { id: cal; it: calL.item }
                    PopGeom { id: trayPop; it: trayPopL.item }
                    PopGeom { id: kbPop; it: kbPopL.item }
                    NotificationPopups {
                        id: toastArea
                        barRef: screenRoot.barRef
                        uiRef: ui
                        clockRef: barClock
                        perScreenRef: perScreen
                        batPopLoader: batPopL
                        ccLoader: ccL
                        volPopLoader: volPopL
                        wifiPopLoader: wifiPopL
                        wxPopLoader: wxPopL
                    }

                    // ═════════ notification centre (bell) r ═════════
                    PopLoader {
                        id: notifPopL
                        open: ui.pop === "notif"
                        Component.onCompleted: notifPopL.setSource(Qt.resolvedUrl("NotifCenterPanel.qml"), { barCtx: barRef, uiCtx: ui, palCtx: barPal, notifHistory: barNotifHist, sysClock: barClock, hostLoader: notifPopL, screenModel: perScreen })
                    }

                    // ═════════ dropdown menu (Apple / app / File / Edit / … + Searchable Help + DBusMenu submenus) ═════════
                    Timer { id: helpFocusT; interval: 40; onTriggered: if (ui.pop === "help") helpSearchInput.forceActiveFocus() }
                    PopLoader {
                        id: menuPopL
                        open: ui.isMenu
                        Component.onCompleted: menuPopL.setSource(Qt.resolvedUrl("AppMenuDropdown.qml"), { barRef: screenRoot.barRef, uiRef: ui, panelPalRef: barPanelPal })
                    }

                    // ═════════ system tray menu (right-click a tray icon) ═════════
                    PopLoader {
                        id: trayPopL
                        open: ui.pop === "tray"
                        Component.onCompleted: trayPopL.setSource(Qt.resolvedUrl("TrayMenuPopup.qml"), { barRef: screenRoot.barRef, uiRef: ui, panelPalRef: barPanelPal })
                    }

                    // ═════════ menu bar overflow: the status items that did not fit, in a glass strip under the chevron ═════════
                    // Glass in the bar's tone (the items keep their bar colours); radius 14 like the menus = 6 (item hover) + 8 inset.
                    PopLoader {
                        id: overflowPopL
                        property real ax: 0
                        open: ui.pop === "overflow"
                        Component.onCompleted: overflowPopL.setSource(Qt.resolvedUrl("MenuBarOverflow.qml"), { barRef: screenRoot.barRef, uiRef: ui, bpalRef: barBpal, rightRowRef: rightRow, ax: Qt.binding(function () { return overflowPopL.ax; }) })
                    }
                    // The overflowed items live here, not inside overflowPop: an item's "visible" includes its parents, and the bar
                    // sizes its slots from "visible", so a closed (invisible) popover would pull them back into the bar and loop.
                    Item {
                        id: overflowShelf
                        readonly property var pop: barRef.loaderItem(overflowPopL)
                        z: 11
                        x: pop ? pop.x + 8 * pop.scale : 0
                        y: pop ? pop.y + 6 * pop.scale : 0
                        width: rightRow.slotX._shelf; height: 28
                        scale: pop ? pop.scale / barRef.barPopupScale * rightRow.scale : 1
                        transformOrigin: Item.TopLeft
                        opacity: pop ? pop.opacity : 0
                        enabled: ui.pop === "overflow"
                    }

                    // ═════════ Wi-Fi list (shared by the top-bar popover and the Control Center page) ═════════
                    Component {
                        id: wifiContent
                        // the Control Center page sets pp / showBack and listens to back() on this wrapper
                        Loader {
                            id: wifiC
                            property var pp: barPal
                            property bool showBack: false
                            signal back()
                            Component.onCompleted: wifiC.setSource(Qt.resolvedUrl("WifiContent.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, wifiAfterRef: barWifiAfter, pp: Qt.binding(function () { return wifiC.pp; }), showBack: Qt.binding(function () { return wifiC.showBack; }) })
                            onLoaded: barRef.loaderItem(wifiC).back.connect(wifiC.back)
                        }
                    }

                    // ═════════ Wi-Fi networks ═════════
                    Loader {
                        id: wifiPopL
                        z: 10
                        // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                        // through wifiPopL.item
                        active: false
                        sourceComponent: Item {
                            id: wifiPop
                            z: 10
                            // anchor X, latched while this popover is open: ui.menuX is shared and is overwritten (e.g. 0 by the Control Center)
                            // while this one is still folding away, which used to fling its closing animation to the top-left corner
                            property real mx: 0
                            readonly property bool latchOn: ui.pop === "wifi" && wifiPopL.status === Loader.Ready
                            onLatchOnChanged: if (latchOn) mx = ui.menuX
                            // ── morph: the popover is ONE glass shape that grows out of the Wi-Fi icon (or the Control Center tile)
                            // into the full menu, while the whole thing starts out of focus and sharpens as it opens. Closing folds it
                            // back into the icon and blurs it out again.
                            readonly property real ps: barRef.barPopupScale
                            readonly property real fullW: 320
                            readonly property real fullH: barRef.loaderHeight(wifiLoad, 120) + 24
                            readonly property bool fromCC: wifiPop.mx >= ui.width - 1
                            // the rectangle it grows from (in screen px)
                            readonly property real srcW: fromCC ? 44 : 26
                            readonly property real srcH: fromCC ? 30 : 22
                            readonly property real srcX: fromCC ? ui.width - 64 : wifiPop.mx + 1
                            readonly property real srcY: fromCC ? barRef.barH + 36 : Math.max(0, (barRef.barH - 22) / 2)
                            // the rectangle it grows into
                            readonly property real dstX: Math.max(6, Math.min(ui.width - fullW * ps - 8, wifiPop.mx + 14 - fullW * ps / 2))
                            readonly property real dstY: barRef.barH + 6

                            readonly property bool opening: ui.pop === "wifi" && wifiPopL.status === Loader.Ready
                            // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
                            Spring { id: wifiPopOpenS; target: wifiPop.opening ? 1 : 0; response: wifiPop.opening ? 0.28 : 0.2; animated: !barRef.reduceMotion }
                            readonly property real openT: wifiPopOpenS.value
                            // clamped copy for things that must not overshoot
                            readonly property real t: Math.max(0, Math.min(1, openT))
                            // the size follows openT, the content fades in a little later
                            readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

                            width: (srcW + (fullW * ps - srcW) * openT) / ps
                            height: (srcH + (fullH * ps - srcH) * openT) / ps
                            x: srcX + (dstX - srcX) * openT
                            y: srcY + (dstY - srcY) * openT
                            opacity: Math.min(1, t * 4)
                            visible: openT > 0.002
                            scale: ps
                            transformOrigin: Item.TopLeft

                            // morph blur: only exists while the animation runs, so the open popover is drawn directly (crisp text)
                            readonly property real blurAmt: Math.pow(1 - t, 1.3)
                            readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                            layer.enabled: morphing
                            layer.smooth: true
                            layer.effect: MultiEffect {
                                blurEnabled: true
                                blurMax: 48
                                blur: wifiPop.blurAmt * 0.9
                                autoPaddingEnabled: true
                            }

                            PopGlassCtx { barCtx: barRef; id: wifiPopGlass; pop: wifiPop; fromCC: wifiPop.fromCC; frame: ui; source: ui.glassSrc; fullW: wifiPop.fullW; fullH: wifiPop.fullH }
                            GGlass { anchors.fill: parent; gx: wifiPopGlass.ctx; cornerR: Math.min(26, 8 + 18 * wifiPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
                            MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(26, 8 + 18 * wifiPop.t); dark: wifiPopGlass.ctx.dark; tint: wifiPopGlass.ctx.borderTint; amount: 1 }   // same border as the top-bar menus
                            MouseArea { anchors.fill: parent }          // swallow clicks on empty glass so the popover doesn't close

                            // the content keeps its full size and is revealed by the growing glass (clipped), fading in and settling
                            // up from a few px below, so nothing reflows while the shape morphs
                            Item {
                                id: wifiClip
                                anchors.fill: parent
                                anchors.margins: 1
                                clip: true
                            Loader {
                                id: wifiLoad
                                sourceComponent: wifiContent
                                x: 11; y: 11 + 10 * (1 - wifiPop.contentT)
                                width: wifiPop.fullW - 24
                                opacity: wifiPop.contentT
                            }
                            }
                        }
                    }

                    // ═════════ Bluetooth list (shared by the top-bar popover and the Control Center page) ═════════
                    Component {
                        id: btContent
                        // the Control Center page sets pp / showBack and listens to back() on this wrapper
                        Loader {
                            id: btC
                            property var pp: barPal
                            property bool showBack: false
                            signal back()
                            Component.onCompleted: btC.setSource(Qt.resolvedUrl("BluetoothContent.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, pp: Qt.binding(function () { return btC.pp; }), showBack: Qt.binding(function () { return btC.showBack; }) })
                            onLoaded: barRef.loaderItem(btC).back.connect(btC.back)
                        }
                    }

                    // ═════════ bluetooth popover ═════════
                    Loader {
                        id: btPopL
                        z: 10
                        // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                        // through btPopL.item
                        active: false
                        sourceComponent: Item {
                            id: btPop
                            z: 10
                            // anchor X, latched while this popover is open: ui.menuX is shared and is overwritten (e.g. 0 by the Control Center)
                            // while this one is still folding away, which used to fling its closing animation to the top-left corner
                            property real mx: 0
                            readonly property bool latchOn: ui.pop === "bt" && btPopL.status === Loader.Ready
                            onLatchOnChanged: if (latchOn) mx = ui.menuX
                            // same morph as the Wi-Fi popover: one glass shape grows out of the bluetooth icon, blurred, and sharpens
                            // as it opens; closing folds it back into the icon.
            readonly property real ps: barRef.barPopupScale
                            readonly property real fullW: 320
                            readonly property real fullH: barRef.loaderHeight(btLoad, 120) + 24
                            // the rectangle it grows from (the bar icon, in screen px) and the one it grows into
                            readonly property real srcW: 26
                            readonly property real srcH: 22
                            readonly property real srcX: btPop.mx + 1
                            readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
                            readonly property real dstX: Math.max(6, Math.min(ui.width - fullW * ps - 8, btPop.mx + 14 - fullW * ps / 2))
                            readonly property real dstY: barRef.barH + 6

                            readonly property bool opening: ui.pop === "bt" && btPopL.status === Loader.Ready
                            // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
                            Spring { id: btPopOpenS; target: btPop.opening ? 1 : 0; response: btPop.opening ? 0.28 : 0.2; animated: !barRef.reduceMotion }
                            readonly property real openT: btPopOpenS.value
                            readonly property real t: Math.max(0, Math.min(1, openT))
                            readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))

                            width: (srcW + (fullW * ps - srcW) * openT) / ps
                            height: (srcH + (fullH * ps - srcH) * openT) / ps
                            x: srcX + (dstX - srcX) * openT
                            y: srcY + (dstY - srcY) * openT
                            opacity: Math.min(1, t * 4)
                            visible: openT > 0.002
                            scale: ps
                            transformOrigin: Item.TopLeft

                            // morph blur: only exists while the animation runs, so the open panel is drawn directly (crisp text)
                            readonly property real blurAmt: Math.pow(1 - t, 1.3)
                            readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                            layer.enabled: morphing
                            layer.smooth: true
                            layer.effect: MultiEffect {
                                blurEnabled: true
                                blurMax: 48
                                blur: btPop.blurAmt * 0.9
                                autoPaddingEnabled: true
                            }

                            PopGlassCtx { barCtx: barRef; id: btPopGlass; pop: btPop; frame: ui; source: ui.glassSrc; fullW: btPop.fullW; fullH: btPop.fullH }
                            GGlass { anchors.fill: parent; gx: btPopGlass.ctx; cornerR: Math.min(26, 8 + 18 * btPop.t); thickness: 22; shadowAmt: 0; flatInner: 1 }
                            MenuBorder { z: 2; anchors.fill: parent; cornerR: Math.min(26, 8 + 18 * btPop.t); dark: btPopGlass.ctx.dark; tint: btPopGlass.ctx.borderTint; amount: 1 }   // same border as the top-bar menus
                            MouseArea { anchors.fill: parent }

                            // the content keeps its full size and is revealed by the growing glass (clipped)
                            Item {
                                anchors.fill: parent
                                anchors.margins: 1
                                clip: true
                                Loader {
                                    id: btLoad
                                    sourceComponent: btContent
                                    x: 11; y: 11 + 10 * (1 - btPop.contentT)
                                    width: btPop.fullW - 24
                                    opacity: btPop.contentT
                                }
                            }
                        }
                    }

                    // ═════════ System Monitor Popover (Activity Monitor style) ═════════
                    PopLoader {
                        id: sysPopL
                        open: ui.pop === "sys"
                        Component.onCompleted: sysPopL.setSource(Qt.resolvedUrl("SystemMonitorPopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, panelPalRef: barPanelPal })
                    }

                    // ═════════ calendar ═════════
                    PopLoader {
                        id: calL
                        open: ui.pop === "cal"
                        Component.onCompleted: calL.setSource(Qt.resolvedUrl("CalendarPopover.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, clockRef: barClock })
                    }

                    // ═════════ Control Center ═════════
                    // No panel behind it: every tile and every button is its own piece of Liquid Glass.
                    PopLoader {
                        id: ccL
                        asynchronous: true
                        open: ui.pop === "cc"
                        Component.onCompleted: ccL.setSource(Qt.resolvedUrl("ControlCenterPanel.qml"), { barCtx: barRef, uiCtx: ui, ccPalCtx: barCcPal, palCtx: barPal, hostLoader: ccL, wifiContentComp: wifiContent, btContentComp: btContent })
                    }
                }
            }

            // ═════════ Window switcher (ALT + TAB) lives in its OWN layer (namespace "macswitch") ═════════
            Loader {
                // created on first use and kept afterwards: this window and its glass backdrop are hidden the whole time otherwise
                active: barRef.swOpen || barRef.swEver
                sourceComponent: PanelWindow {
                id: swWin
                screen: perScreen.modelData
                readonly property var panel: barRef.loaderItem(swPanelL)
                readonly property bool shown: (barRef.swOpen && ui.toastScreen) || (!!panel && panel.opacity > 0)
                property bool countedPop: false
                function syncPopCount() {
                    if (shown && !countedPop) { countedPop = true; barRef.popCount += 1; }
                    else if (!shown && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                }
                visible: shown
                onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is open
                Component.onCompleted: syncPopCount()
                Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                anchors { left: true; right: true; top: true; bottom: true }
                color: "transparent"
                exclusionMode: ExclusionMode.Ignore

                WlrLayershell.namespace: "macswitch"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: (barRef.swOpen && ui.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

                Item {
                    id: swRoot
                    anchors.fill: parent
                    focus: true

                    // releasing ALT switches to the selected app; TAB / SHIFT+TAB / arrows cycle; ESC cancels
                    Keys.onPressed: event => {
                        if (event.key === Qt.Key_Tab || event.key === Qt.Key_Right) { barRef.swNext(1); event.accepted = true; }
                        else if (event.key === Qt.Key_Backtab || event.key === Qt.Key_Left) { barRef.swNext(-1); event.accepted = true; }
                        else if (event.key === Qt.Key_Escape) { barRef.swCancel(); event.accepted = true; }
                        else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) { barRef.swCommit(); event.accepted = true; }
                    }
                    Keys.onReleased: event => {
                        if (event.key === Qt.Key_Alt && !event.isAutoRepeat) { barRef.swCommit(); event.accepted = true; }
                    }

                    Loader {
                        id: swBackdrop
                        active: barRef.backdropLoaded
                        sourceComponent: backdropComp
                        onLoaded: { var it = barRef.loaderItem(swBackdrop); it.regionOnly = true;
                                    it.hostShown = Qt.binding(function () { return swWin.visible; });
                                    it.needed = Qt.binding(function () { return swWin.visible; });
                                    it.region = Qt.binding(function () { var p = swWin.panel; return p ? Qt.rect(p.x - 96, p.y - 96, p.width + 192, p.height + 192) : Qt.rect(0, 0, 0, 0); }); }
                    }
                    MouseArea { anchors.fill: parent; onPressed: barRef.swCommit() }      // a click anywhere switches to the selected app

                    Loader {
                        id: swPanelL
                        Component.onCompleted: swPanelL.setSource(Qt.resolvedUrl("WindowSwitcherPanel.qml"), { barRef: screenRoot.barRef, uiRef: ui, palRef: barPal, swRootRef: swRoot, swBackdropRef: swBackdrop })
                    }
                }
                }
            }

            // ═════════ Wallpaper picker (CTRL + ALT + W) lives in its OWN layer (namespace "macwall") ═════════
            Loader {
                // created on first use and kept afterwards: this window and its glass backdrop are hidden the whole time otherwise
                active: barRef.wpOpen || barRef.wpEver
                sourceComponent: PanelWindow {
                id: wpWin
                screen: perScreen.modelData
                readonly property bool shown: (barRef.wpOpen && ui.toastScreen) || wpPanel.opacity > 0
                property bool countedPop: false
                function syncPopCount() {
                    if (shown && !countedPop) { countedPop = true; barRef.popCount += 1; }
                    else if (!shown && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                }
                visible: shown
                onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is open
                Component.onCompleted: syncPopCount()
                Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                anchors { left: true; right: true; top: true; bottom: true }
                color: "transparent"
                exclusionMode: ExclusionMode.Ignore

                WlrLayershell.namespace: "macwall"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: (barRef.wpOpen && ui.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

                Item {
                    id: wpRoot
                    anchors.fill: parent
                    focus: true
                    Component.onCompleted: if (barRef.wpOpen) { wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); }
                    Keys.onEscapePressed: event => { if (barRef.wpQuery !== "") barRef.wpQuery = ""; else barRef.wpOpen = false; event.accepted = true; }
                    Connections {
                        target: barRef
                        function onWpOpenChanged() { if (barRef.wpOpen) { barRef.wpQuery = ""; wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); } }
                        function onWpQueryChanged() {
                            if (wpSearch.text !== barRef.wpQuery) wpSearch.text = barRef.wpQuery;
                            wpGrid.currentIndex = 0;
                            wpGrid.positionViewAtBeginning();
                        }
                    }

                    Loader {
                        id: wpBackdrop
                        active: barRef.backdropLoaded
                        sourceComponent: backdropComp
                        onLoaded: { var it = barRef.loaderItem(wpBackdrop); it.regionOnly = true;
                                    it.hostShown = Qt.binding(function () { return wpWin.visible; });
                                    it.needed = Qt.binding(function () { return wpWin.visible; });
                                    it.region = Qt.binding(function () { return Qt.rect(wpPanel.x - 96, wpPanel.y - 96, wpPanel.width + 192, wpPanel.height + 192); }); }
                    }
                    MouseArea { anchors.fill: parent; onPressed: barRef.wpOpen = false }      // click outside closes

                    Item {
                        id: wpPanel
                        z: 10
                        width: Math.min(980, wpRoot.width - 120)
                        height: Math.min(640, wpRoot.height - 160)
                        x: Math.round((wpRoot.width - width) / 2)
                        y: Math.round((wpRoot.height - height) / 2)
                        opacity: (barRef.wpOpen && ui.toastScreen) ? 1 : 0
                        visible: opacity > 0
                        scale: (barRef.wpOpen && ui.toastScreen) ? 1 : 0.96
                        transformOrigin: Item.Center
                        Behavior on opacity { NumberAnimation { duration: 120 } }
                        Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                        LGlass {
                            barCtx: barRef
                            anchors.fill: parent
                            backdrop: barRef.loaderItem(wpBackdrop)
                            shaderUrl: barRef.glassShaderUrl
                            liquid: barRef.liquidActive
                            dark: barRef.effDark
                            bx: wpPanel.x; by: wpPanel.y
                            cornerR: 28
                            tint: barRef.glassOpacity
                            thickness: 22
                            strength: 0.75 * barRef.glassLiquid
                            rim: barRef.glassRim
                            grain: barRef.glassGrain
                            blur: barRef.wpBlur
                            debug: barRef.glassDebug
                            onShaderError: barRef.glassState = "failed"
                            rimTint: 1
                            ringW: 1.4
                        }
                        MenuBorder {
                            z: 2
                            anchors.fill: parent
                            cornerR: 28
                            dark: barRef.effDark
                            tint: barRef.menuBorderColor
                        }

                        // ── header: title, folder path, Choose… ──
                        Item {
                            id: wpHead
                            x: 22; y: 14
                            width: parent.width - 44; height: 34
                            Text {
                                id: wpTitle
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.tr("Wallpapers")
                                color: barPal.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, barPal.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            Rectangle {
                                id: wpChoose
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                width: 84; height: 30; radius: 10
                                color: wpChooseMa.containsMouse ? barPal.btnHover : barPal.btnOff
                                Text { anchors.centerIn: parent; text: I18n.tr("Choose\u2026"); color: barPal.fg; font.family: barRef.fontForWeight(Font.Medium, barPal.fam); font.pixelSize: 12; font.weight: Font.Medium }
                                MouseArea { id: wpChooseMa; anchors.fill: parent; hoverEnabled: true; onClicked: barRef.wpPickFolder() }
                            }
                            Rectangle {
                                anchors.left: wpTitle.right; anchors.leftMargin: 18
                                anchors.right: wpChoose.left; anchors.rightMargin: 10
                                anchors.verticalCenter: parent.verticalCenter
                                height: 30; radius: 10
                                color: barPal.tile
                                border.width: 1
                                border.color: dirInput.activeFocus ? barPal.accent : barPal.tileBorder
                                TextInput {
                                    id: dirInput
                                    anchors.fill: parent
                                    anchors.leftMargin: 10; anchors.rightMargin: 10
                                    verticalAlignment: TextInput.AlignVCenter
                                    clip: true
                                    selectByMouse: true
                                    color: barPal.fg
                                    selectionColor: barPal.accent
                                    font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 12
                                    text: barRef.wpDirEff
                                    onAccepted: { barRef.wpSetDir(text); wpGrid.forceActiveFocus(); }
                                    Connections { target: barRef; function onWpDirEffChanged() { dirInput.text = barRef.wpDirEff; } }
                                }
                            }
                        }
                        // ── search + status ──
                        Rectangle {
                            id: wpSearchBox
                            x: 22; y: 54
                            width: Math.min(260, parent.width * 0.4); height: 28; radius: 10
                            color: barPal.tile
                            border.width: 1
                            border.color: wpSearch.activeFocus ? barPal.accent : barPal.tileBorder
                            Glyph { x: 9; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: "search"; color: barPal.fg2 }
                            TextInput {
                                id: wpSearch
                                anchors.fill: parent
                                anchors.leftMargin: 30; anchors.rightMargin: 26
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                color: barPal.fg
                                selectionColor: barPal.accent
                                font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 12
                                onTextChanged: if (barRef.wpQuery !== text) barRef.wpQuery = text
                                Keys.onDownPressed: wpGrid.forceActiveFocus()
                                Keys.onReturnPressed: {
                                    if (barRef.wpShown.length > 0) { barRef.wpApply(barRef.wpShown[Math.max(0, wpGrid.currentIndex)].path); barRef.wpOpen = false; }
                                }
                                Text {
                                    visible: wpSearch.text === "" && !wpSearch.activeFocus
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: I18n.tr("Search")
                                    color: barPal.fg3
                                    font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 12
                                }
                            }
                            Rectangle {
                                visible: barRef.wpQuery !== ""
                                anchors.right: parent.right; anchors.rightMargin: 6
                                anchors.verticalCenter: parent.verticalCenter
                                width: 16; height: 16; radius: 8
                                color: barPal.btnOff
                                Text { anchors.centerIn: parent; text: "\u00d7"; color: barPal.fg; font.family: Fonts.forWeight(Font.Normal, barPal.fam); font.pixelSize: 12 }
                                MouseArea { anchors.fill: parent; onClicked: { barRef.wpQuery = ""; wpGrid.forceActiveFocus(); } }
                            }
                        }
                        Text {
                            id: wpSub
                            anchors.left: wpSearchBox.right; anchors.leftMargin: 14
                            anchors.right: parent.right; anchors.rightMargin: 22
                            y: 54; height: 28
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            text: barRef.wpStatus !== "" ? barRef.wpStatus
                                  : ((barRef.wpShown.length === 1 ? I18n.tr("%1 image") : I18n.tr("%1 images")).arg(barRef.wpShown.length)
                                     + ((barRef.wallpaperFavs || []).length > 0 ? "  \u00b7  " + I18n.tr("\u2605 first") : "")
                                     + "  \u00b7  " + I18n.tr("Type to search, Enter apply, Space favourite"))
                            color: barPal.fg3
                            font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 11
                        }

                        // ── grid ──
                        GridView {
                            id: wpGrid
                            x: 16; y: 94
                            width: parent.width - 38; height: parent.height - 94 - 14
                            clip: true
                            readonly property int cols: Math.max(2, Math.floor(width / 210))
                            cellWidth: Math.floor(width / cols)
                            cellHeight: Math.round(cellWidth * 0.64)
                            model: barRef.wpShown
                            currentIndex: 0
                            keyNavigationEnabled: true
                            highlightMoveDuration: 0
                            Keys.onPressed: event => {
                                var ok = currentIndex >= 0 && currentIndex < barRef.wpShown.length;
                                if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && ok) {
                                    barRef.wpApply(barRef.wpShown[currentIndex].path); barRef.wpOpen = false; event.accepted = true;
                                } else if (event.key === Qt.Key_Space && ok) {
                                    barRef.wpToggleFav(barRef.wpShown[currentIndex].path); event.accepted = true;
                                } else if (event.key === Qt.Key_Slash || (event.text.length === 1 && event.text > " " && event.text !== "\u007f"
                                           && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)))) {
                                    // typing anywhere starts a search
                                    wpSearch.forceActiveFocus();
                                    if (event.key !== Qt.Key_Slash) barRef.wpQuery += event.text;
                                    wpSearch.cursorPosition = wpSearch.length;
                                    event.accepted = true;
                                }
                            }

                            delegate: Item {
                                id: wc
                                required property int index
                                required property var modelData
                                width: wpGrid.cellWidth; height: wpGrid.cellHeight
                                readonly property bool sel: wpGrid.currentIndex === index
                                readonly property bool cur: modelData.video ? barRef.wallpaperVideo === modelData.path
                                                                            : (barRef.wallpaperVideo === "" && barRef.wallpaperPath === modelData.path)
                                Item {
                                    id: wcBox
                                    anchors.fill: parent
                                    anchors.margins: 5
                                    Item {
                                        anchors.fill: parent
                                        // Lightweight rounded thumbnail: a single ShaderEffect samples the decoded image
                                        // and discards the corners, instead of an offscreen layer + MultiEffect mask per tile.
                                        Rectangle { anchors.fill: parent; radius: 12; color: barPal.btnOff }
                                        Image {
                                            id: wpTileImg
                                            anchors.fill: parent
                                            source: FileUrl.fromPath(wc.modelData.video ? wc.modelData.thumb : wc.modelData.path)
                                            sourceSize.width: Math.max(1, Math.round(wcBox.width * Math.max(1, Screen.devicePixelRatio)))
                                            fillMode: Image.PreserveAspectCrop
                                            asynchronous: true
                                            cache: false
                                            smooth: true
                                            // live: false only re-renders on scheduleUpdate(): trigger it when the async decode
                                            // finishes, when the delegate recycles (source swap) and when the tile is resized.
                                            onStatusChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            onSourceChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            onPaintedWidthChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            onPaintedHeightChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            onWidthChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            onHeightChanged: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                            Component.onCompleted: if (status === Image.Ready) wpTileTex.scheduleUpdate()
                                        }
                                        // Qt 6 no longer supplies a texture for an invisible Image used as a ShaderEffect
                                        // source, so the (visible) Image is rendered once into a hidden FBO. live: false keeps
                                        // it to one pass per load: cheaper than the old layer + MultiEffect mask per tile.
                                        ShaderEffectSource {
                                            id: wpTileTex
                                            sourceItem: wpTileImg
                                            hideSource: true
                                            live: false
                                            smooth: true
                                        }
                                        ShaderEffect {
                                            anchors.fill: parent
                                            property variant source: wpTileTex
                                            property vector2d itemSize: Qt.vector2d(width, height)
                                            property real radius: 12
                                            property real texAspect: width / Math.max(1, height)
                                            fragmentShader: Qt.resolvedUrl("wpclip.frag.qsb")
                                        }
                                        Rectangle {
                                            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                            height: 26
                                            topLeftRadius: 0; topRightRadius: 0; bottomLeftRadius: 12; bottomRightRadius: 12
                                            color: Qt.rgba(0, 0, 0, 0.5)
                                            opacity: (wc.sel || wcMa.containsMouse) ? 1 : 0
                                            Behavior on opacity { NumberAnimation { duration: 120 } }
                                            Text {
                                                anchors.fill: parent
                                                anchors.leftMargin: 10; anchors.rightMargin: 36
                                                verticalAlignment: Text.AlignVCenter
                                                elide: Text.ElideRight
                                                text: wc.modelData.name
                                                color: "white"
                                                font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 11
                                            }
                                        }
                                        // animated wallpaper: its looping preview plays while hovered or selected
                                        Loader {
                                            anchors.fill: parent
                                            active: wc.modelData.video && wc.modelData.preview !== "" && (wcMa.containsMouse || wc.sel) && barRef.wpOpen
                                            sourceComponent: Item {
                                                anchors.fill: parent
                                                AnimatedImage {
                                                    id: wpTilePreview
                                                    anchors.fill: parent
                                                    source: FileUrl.fromPath(wc.modelData.preview)
                                                    sourceSize.width: Math.max(1, Math.round(wcBox.width * Math.max(1, Screen.devicePixelRatio)))
                                                    fillMode: Image.PreserveAspectCrop
                                                    asynchronous: true
                                                    cache: false
                                                    playing: true
                                                }
                                                // live while the picker is on screen because the preview animates; the Loader only exists
                                                // for the one hovered/selected tile, so this is at most one FBO at a time.
                                                ShaderEffectSource {
                                                    id: wpTilePreviewTex
                                                    sourceItem: wpTilePreview
                                                    hideSource: true
                                                    live: wpWin.visible
                                                    smooth: true
                                                }
                                                ShaderEffect {
                                                    anchors.fill: parent
                                                    property variant source: wpTilePreviewTex
                                                    property vector2d itemSize: Qt.vector2d(width, height)
                                                    property real radius: 12
                                                    property real texAspect: width / Math.max(1, height)
                                                    fragmentShader: Qt.resolvedUrl("wpclip.frag.qsb")
                                                }
                                            }
                                        }
                                        Rectangle {
                                            visible: wc.modelData.video
                                            x: 8; y: 8
                                            width: wcBadge.implicitWidth + 14; height: 20; radius: 10
                                            color: Qt.rgba(0, 0, 0, 0.5)
                                            Text {
                                                id: wcBadge
                                                anchors.centerIn: parent
                                                text: I18n.tr("\u25B6  Animated")
                                                color: "white"
                                                font.family: barRef.fontForWeight(Font.DemiBold, barPal.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                                            }
                                        }
                                    }
                                    // selection / current-wallpaper ring
                                    Rectangle {
                                        anchors.fill: parent
                                        radius: 12
                                        color: "transparent"
                                        border.width: wc.sel ? 3 : (wc.cur ? 2 : 0)
                                        border.color: wc.sel ? barPal.accent : "white"
                                    }
                                    MouseArea {
                                        id: wcMa
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onPositionChanged: wpGrid.currentIndex = wc.index      // real mouse movement only, so the keyboard keeps control
                                        onClicked: { barRef.wpApply(wc.modelData.path); barRef.wpOpen = false; }
                                    }
                                    // favourite star
                                    Rectangle {
                                        anchors.right: parent.right; anchors.top: parent.top
                                        anchors.margins: 7
                                        width: 26; height: 26; radius: 13
                                        visible: wc.modelData.fav || wcMa.containsMouse || wcStarMa.containsMouse
                                        color: Qt.rgba(0, 0, 0, wcStarMa.containsMouse ? 0.62 : 0.45)
                                        Text {
                                            anchors.centerIn: parent
                                            text: wc.modelData.fav ? "\u2605" : "\u2606"
                                            color: wc.modelData.fav ? "#ffd60a" : "white"
                                            font.family: Fonts.forWeight(Font.Normal, barPal.fam); font.pixelSize: 15
                                        }
                                        MouseArea {
                                            id: wcStarMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            onClicked: barRef.wpToggleFav(wc.modelData.path)
                                        }
                                    }
                                }
                            }
                        }
                        // ── scrollbar ──
                        Item {
                            id: wpTrack
                            visible: wpGrid.contentHeight > wpGrid.height + 1
                            x: parent.width - 16; y: wpGrid.y + 2
                            width: 10; height: wpGrid.height - 4
                            readonly property real ratio: Math.min(1, wpGrid.visibleArea.heightRatio)
                            readonly property real thumbH: Math.max(32, ratio * height)
                            readonly property real maxY: Math.max(1, height - thumbH)
                            Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 4; height: parent.height; radius: 2; color: barPal.track; opacity: 0.6 }
                            MouseArea {                      // click the track to jump
                                anchors.fill: parent
                                onPressed: mouse => wpTrack.jumpTo(mouse.y - wpTrack.thumbH / 2)
                            }
                            function jumpTo(ty) {
                                var f = Math.max(0, Math.min(1, ty / wpTrack.maxY));
                                wpGrid.contentY = wpGrid.originY + f * Math.max(0, wpGrid.contentHeight - wpGrid.height);
                            }
                            Rectangle {
                                id: wpThumb
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: wpThumbMa.containsMouse || wpThumbMa.drag.active ? 7 : 5
                                height: wpTrack.thumbH
                                radius: width / 2
                                color: wpThumbMa.drag.active ? barPal.fg2 : barPal.fg3
                                Behavior on width { NumberAnimation { duration: 100 } }
                                Binding {
                                    target: wpThumb; property: "y"
                                    when: !wpThumbMa.drag.active
                                    value: (1 - wpTrack.ratio) > 0.0001 ? Math.max(0, Math.min(wpTrack.maxY, wpGrid.visibleArea.yPosition / (1 - wpTrack.ratio) * wpTrack.maxY)) : 0
                                }
                                MouseArea {
                                    id: wpThumbMa
                                    anchors.fill: parent
                                    anchors.margins: -4
                                    hoverEnabled: true
                                    drag.target: wpThumb
                                    drag.axis: Drag.YAxis
                                    drag.minimumY: 0
                                    drag.maximumY: wpTrack.maxY
                                    onPositionChanged: if (drag.active) wpTrack.jumpTo(wpThumb.y)
                                }
                            }
                        }
                        Text {
                            visible: barRef.wpShown.length === 0
                            anchors.centerIn: parent
                            width: parent.width - 80
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.WordWrap
                            text: barRef.wpQuery !== "" ? I18n.tr("No wallpapers match \u201c") + barRef.wpQuery + "\u201d"
                                  : I18n.tr("No images in ") + barRef.wpDirEff + I18n.tr("\nDrop some in, or pick another folder with Choose\u2026")
                            color: barPal.fg2
                            font.family: barRef.fontForWeight(Font.Normal, barPal.fam); font.pixelSize: 13
                        }
                    }
                }
                }
            }

            // ═════════ Volume / brightness popup lives in its OWN Overlay layer (namespace "macosd") ═════════
            // The bar is on the Top layer, which sits UNDER fullscreen windows, so an OSD drawn inside it was hidden by them. Only
            // the Overlay layer shows above a fullscreen window, and the bar itself must not go there, hence a window of its own.
            // Hyprland: `layerrule = noanim, macosd` keeps its fade clean.
            Loader {
                // created on first use and kept afterwards: this window and its glass backdrop are hidden the whole time otherwise
                active: barRef.osdVisible || barRef.osdEver
                sourceComponent: PanelWindow {
                id: osdWin
                screen: perScreen.modelData
                readonly property bool shown: ui.toastScreen && (barRef.osdVisible || levelOsd.opacity > 0)
                property bool countedPop: false
                function syncPopCount() {
                    if (shown && !countedPop) { countedPop = true; barRef.popCount += 1; }
                    else if (!shown && countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                }
                visible: shown
                onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is up
                Component.onCompleted: syncPopCount()
                Component.onDestruction: if (countedPop) { countedPop = false; barRef.popCount = Math.max(0, barRef.popCount - 1); }
                anchors { left: true; right: true; top: true; bottom: true }
                color: "transparent"
                exclusionMode: ExclusionMode.Ignore
                mask: Region { }                                       // never takes input: clicks go straight through

                WlrLayershell.namespace: "macosd"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

                Item {
                    id: osdRoot
                    anchors.fill: parent

                    Loader {
                        id: osdBackdrop
                        active: barRef.backdropLoaded
                        sourceComponent: backdropComp
                        onLoaded: { var it = barRef.loaderItem(osdBackdrop); it.regionOnly = true;
                                    it.hostShown = Qt.binding(function () { return osdWin.visible; });
                                    it.needed = Qt.binding(function () { return osdWin.visible; });
                                    it.region = Qt.binding(function () { return Qt.rect(levelOsd.x - 96, levelOsd.y - 96, levelOsd.width + 192, levelOsd.height + 192); }); }
                    }

                    Item {
                        id: levelOsd
                        z: 1000
                        // copy / caps / input / micmute: a smaller capsule sized to its label, concentric padding (glyph inset = vertical inset)
                        readonly property bool copy: !OsdKinds.isLevel(barRef.osdKind)
                        width: copy ? copyRow.implicitWidth + 2 * 16 + 4 : 256; height: copy ? 48 : 67
                        x: osdRoot.width - width - 22
                        y: barRef.barH + 14
                        visible: ui.toastScreen && opacity > 0
                        opacity: barRef.osdVisible ? 1 : 0
                        scale: barRef.osdVisible ? 1 : 0.94
                        transformOrigin: Item.TopRight
                        Behavior on opacity { NumberAnimation { duration: 160 } }
                        Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
                        LGlass {
                            barCtx: barRef
                            anchors.fill: parent
                            backdrop: barRef.loaderItem(osdBackdrop)
                            shaderUrl: barRef.glassShaderUrl
                            liquid: barRef.liquidActive
                            dark: barRef.effDark
                            bx: levelOsd.x; by: levelOsd.y
                            cornerR: height / 2
                            tint: barRef.glassOpacity
                            thickness: 22
                            strength: 0.8 * barRef.glassLiquid
                            rim: barRef.glassRim
                            grain: barRef.glassGrain
                            blur: barRef.glassBlur
                            debug: barRef.glassDebug
                            onShaderError: barRef.glassState = "failed"
                            rimTint: 1
                            ringW: 1.4
                            shadowAmt: 0        // no outer drop shadow
                            flatInner: 1        // no darker inner edge shading
                        }
                        MenuBorder {
                            z: 2
                            anchors.fill: parent
                            cornerR: height / 2
                            dark: barRef.effDark
                            tint: barRef.menuBorderColor
                            outline: false      // no dark hairline around the capsule
                        }
                        Glyph {
                            visible: !levelOsd.copy
                            x: 20; anchors.verticalCenter: parent.verticalCenter
                            width: 24; height: 24
                            kind: OsdKinds.glyph(barRef.osdKind)
                            level: barRef.osdKind !== "volume" ? 3 : (barRef.osdValue < 0.34 ? 1 : (barRef.osdValue < 0.67 ? 2 : 3))
                            color: "white"
                        }
                        // segmented level bar: bright segments are filled, the rest are dim
                        Row {
                            id: osdBar
                            visible: !levelOsd.copy
                            x: 62; anchors.verticalCenter: parent.verticalCenter
                            readonly property int n: 22
                            readonly property real segW: (levelOsd.width - 62 - 24 - (n - 1) * 3) / n
                            spacing: 3
                            Repeater {
                                model: osdBar.n
                                Rectangle {
                                    required property int index
                                    width: osdBar.segW; height: 4; radius: 2
                                    color: "white"
                                    // partial last segment fades proportionally
                                    opacity: Math.max(0.28, Math.min(1, barRef.osdValue * osdBar.n - index) * 0.95)
                                    Behavior on opacity { NumberAnimation { duration: 90 } }
                                }
                            }
                        }
                        Row {
                            id: copyRow
                            visible: levelOsd.copy
                            x: 16; anchors.verticalCenter: parent.verticalCenter
                            spacing: 9
                            Glyph {
                                visible: barRef.osdKind !== "input"
                                anchors.verticalCenter: parent.verticalCenter
                                width: 20; height: 20
                                kind: OsdKinds.glyph(barRef.osdKind) || "clipboard"
                                flag: OsdKinds.glyphFlag(barRef.osdKind, barRef.osdValue)
                                color: barPal.fg
                            }
                            // input source: the layout's code in a small rounded badge (macOS input-menu style), then its name
                            Rectangle {
                                visible: barRef.osdKind === "input"
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(26, inputCode.implicitWidth + 10); height: 20; radius: 5
                                color: "transparent"
                                border.width: 1.5; border.color: barPal.fg
                                Text {
                                    id: inputCode
                                    anchors.centerIn: parent
                                    text: barRef.keyboardLayout
                                    color: barPal.fg
                                    font.family: barRef.fontForWeight(Font.Bold, barPal.fam); font.pixelSize: 11; font.weight: Font.Bold
                                }
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.tr(OsdKinds.label(barRef.osdKind, barRef.osdValue, barRef.osdText))
                                color: barPal.fg
                                font.family: barRef.fontForWeight(Font.DemiBold, barPal.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                        }
                    }
                }
                }
            }

            // ═════════ Spotlight lives in its OWN layer (namespace "macspot") ═════════
            // Hyprland blurs a whole layer or none of it, so Spotlight has its own layer: put the blur layerrule on
            // "macspot" and leave "macbar" without blur.
            PanelWindow {
                id: spotWin
                screen: perScreen.modelData
                // Mapped only while open (or fading out) and on the Overlay layer, so it shows above fullscreen windows: changing the
                // layer of an already-mapped surface is ignored by Hyprland, so it cannot just stay mapped on Top. The glass backdrop
                // below stays loaded while open and for overlayUnloadMs after closing (bdWarm), so quick reopens find it ready; after that
                // it is unloaded, so a hidden Spotlight keeps no backdrop copy (FBO + item tree) in its window. If the layer fade
                // looks off:  layerrule = noanim, macspot
                visible: barRef.spotlightEnabled && openish
                function spotItem() { var su = barRef.loaderItem(spotUi); return su ? su.spotItem : null; }
                readonly property bool openish: ui.pop === "spot" || (spotItem() !== null && spotItem().vis > 0)
                // set on the first open: the Spotlight UI (spotUi below) is built then and kept from that point on
                property bool spotEver: false
                onOpenishChanged: { barRef.popCount += (openish ? 1 : -1); if (!openish) glassGo = false; else spotEver = true; bdLinger = true; }     // keeps the window-geometry poller running while Spotlight is open
                // The windows behind Spotlight only start STREAMING once its open animation is over: starting every window capture
                // (a compositor round trip each) in the middle of the 220 ms pop was what made toggling Spotlight stutter. Until then the
                // backdrop shows the warm single captures (refreshed 4x a second), which is not visible in a half-transparent pop.
                property bool glassGo: false
                property bool bdLinger: false
                readonly property bool bdWarm: openish || bdLinger
                Timer { interval: barRef.overlayUnloadMs; running: !spotWin.openish && spotWin.bdLinger; onTriggered: spotWin.bdLinger = false }
                Timer { interval: 420; running: spotWin.openish && !spotWin.glassGo; onTriggered: spotWin.glassGo = true }
                mask: Region { item: spotWin.openish ? spotShell : spotNoInput }
                Item { id: spotNoInput; width: 0; height: 0 }
                // Auto contrast, live: while a panel (menu, Control Center, Spotlight) is open on this screen, the area around it is
                // re-measured, so opening / closing / switching apps behind it flips it light <-> dark. Windows opening or closing
                // trigger a measurement at once; otherwise it polls.
                function panelRect() {
                    if (ui.pop === "spot") { var s = spotWin.spotItem(); return s ? Qt.rect(perScreen.modelData.x + s.x, perScreen.modelData.y + s.y, s.width, s.height) : null; }
                    var r = ui.glassRect;
                    if (r.width <= 128) return null;
                    return Qt.rect(perScreen.modelData.x + r.x + 64, perScreen.modelData.y + r.y + 64, r.width - 128, r.height - 128);
                }
                function measureLive() {
                    if (!barRef.autoContrast || ui.pop === "" || !ui.toastScreen) return;
                    var pr = panelRect();
                    if (pr) barRef.measureAround(perScreen.modelData, pr, false);
                }
                Timer { interval: 700; repeat: true; running: barRef.autoContrast && ui.pop !== "" && ui.toastScreen; onTriggered: spotWin.measureLive() }
                Timer { id: liveKick; interval: 450; onTriggered: spotWin.measureLive() }
                Connections { target: barRef; function onGlassClientsChanged() { if (ui.pop !== "") liveKick.restart(); } }
                anchors { left: true; right: true; top: true; bottom: true }
                color: "transparent"
                exclusionMode: ExclusionMode.Ignore

                WlrLayershell.namespace: "macspot"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: ui.pop === "spot" ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

                Item {
                    id: spotShell
                    anchors.fill: parent

                    Loader {
                        id: spotBackdrop
                        active: barRef.backdropLoaded && spotWin.bdWarm
                        sourceComponent: backdropComp
                        onLoaded: { var it = barRef.loaderItem(spotBackdrop); it.regionOnly = true;
                                    it.hostShown = Qt.binding(function () { return spotWin.openish && !barRef.gaming; });
                                    it.needed = Qt.binding(function () { return spotWin.openish; });
                                    it.streamOk = Qt.binding(function () { return spotWin.glassGo; });
                                    it.region = Qt.binding(function () { var s = spotWin.spotItem(); return s ? Qt.rect(s.x - 128, s.y - 128, s.width + 256, s.height + 256) : Qt.rect(0, 0, 0, 0); }); }
                    }
                    // auto contrast around Spotlight in-process from its own backdrop
                    BarToneProbe {
                        tex: (spotBackdrop.item as Backdrop) ? (spotBackdrop.item as Backdrop).texture : null
                        probeScreen: perScreen.modelData
                        usable: spotWin.openish && !barRef.backdropDraining
                    }

                    // The Spotlight UI itself is built on its first open on this screen and then kept (startup cost: R4-1). Only the
                    // window shell and the auto-contrast timers stay eager (the glass backdrop above loads with each open, see bdWarm). `ui` reaches the search
                    // fields through the handles below, which are no-ops while Spotlight was never opened (its fields are empty then).
                    Loader {
                        id: spotUi
                        anchors.fill: parent
                        active: ui.pop === "spot" || spotWin.spotEver
                        Component.onCompleted: spotUi.setSource(Qt.resolvedUrl("SpotlightPanel.qml"), { barCtx: barRef, uiCtx: ui, panelPalCtx: barPanelPal, palCtx: barPal, spotBackdropCtx: spotBackdrop, spotWinCtx: spotWin })
                    }
                }
            }
            }
        }
}
