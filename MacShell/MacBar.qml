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
import "shared/FileUrl.js" as FileUrl
import "shared/BatchSplit.js" as BatchSplit
import "MenuBar.js" as MenuBar
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "NotifAi.js" as NotifAiLogic
import "Spotlight.js" as Spotlight
import "DesktopWidgets.js" as DesktopWidgets
import "OsdKinds.js" as OsdKinds
import "SettingsSig.js" as SettingsSig
import "TvMode.js" as TvMode
import "WindowMgmt.js" as WM
import "shared"

Scope {
    id: root

    // shared helpers from shell.qml (window geometry poller, wallpaper lookup)
    property var hub: null
    // All MacBar Hyprland event consumers attach to root.hub so our own screencast/screencastv2 events never wake
    // MacBar in idle; a standalone fallback keeps Hyprland.onRawEvent working when hub is null.
    readonly property bool hasHyprHub: !!(hub && hub.hyprRawEvent)
    // true while a screen recording / screen share runs: the glass's live window captures sit out (see shell.qml: hub.captureQuiet)
    readonly property bool captureQuiet: hub ? hub.captureQuiet : recording
    // windows opening / closing: the glass's live captures pause (it keeps its last frame; the source stays attached) - see shell.qml: hub.glassHold
    readonly property bool captureHeld: hub ? hub.barHold : false
    function omValues(m) { return m ? m.values : []; }
    function loaderItem(ld) { return ld ? ld.item : null; }
    function loaderProp(ld, name) { return ld && ld.item ? ld.item[name] : undefined; }
    function loaderHeight(ld, fallback) { var it = loaderItem(ld); return it ? it.height : fallback; }
    function repItem(rep, i) { return rep ? rep.itemAt(i) : null; }
    function ticked(tick, value) { return value; }
    // PERF-002: brings a ListModel in line with MenuBar.buildLiveActivities() keyed by id: rows that stay are updated in place
    // (setProperty on changed roles only), so a running stopwatch / timer changes one Text instead of rebuilding every pill.
    function syncLiveActs(model, list) {
        var want = {}, i, j, k;
        for (i = 0; i < list.length; i++) want[String(list[i].id)] = true;
        for (i = model.count - 1; i >= 0; i--) if (!want[model.get(i).actId]) model.remove(i);
        for (i = 0; i < list.length; i++) {
            var a = list[i];
            var row = { actId: String(a.id), actKind: String(a.kind || ""), actText: String(a.text || ""), actColor: String(a.color || "#FFFFFF"),
                        actPulse: !!a.pulse, actAction: String(a.action || ""), actStop: String(a.stopAction || "") };
            var at = -1;
            for (j = i; j < model.count; j++) if (model.get(j).actId === row.actId) { at = j; break; }
            if (at < 0) { model.insert(i, row); continue; }
            if (at !== i) model.move(at, i, 1);
            var cur = model.get(i);
            for (k in row) if (cur[k] !== row[k]) model.setProperty(i, k, row[k]);
        }
    }
    function reloadFileView(fv) { fv.reload(); return fv.text(); }
    function adapterEnabled(bt) { var a = bt ? bt.defaultAdapter : null; return a ? !!a.enabled : false; }
    readonly property var pipewireNodesModel: Pipewire.nodes

    // ───────────── CONFIG (all persisted to settings.json) ─────────────
    property bool barEnabled: true           // the menu bar strip itself
    // every part of the shell can be switched off on its own (the installer's feature picker writes these too)
    property bool spotlightEnabled: true     // Spotlight (the magnifier / its keybind)
    property bool reduceMotion: false        // Spotlight pop / stagger / slide and the popover springs jump instead (settings.json: "reduceMotion": true)
    // Reduce transparency (Accessibility): no Liquid Glass shader and no backdrop captures, opaque (>= 0.85) panes instead.
    // Unlike Game Mode the animations stay. Saves the glass's VRAM / GPU work.
    property bool reduceTransparency: false
    // The non-liquid GGlass pane paints tint (dark) or tint * 0.55 (light) as its alpha: this lifts both to 0.9.
    function rtTint(dark, t) { return reduceTransparency ? (dark ? 0.9 : 0.9 / 0.55) : t; }
    // Accessibility > Display (macOS 27): a 1 px contour around glass slabs, bar buttons and the Dock; more opaque glass and
    // primary-coloured secondary text
    property bool showBorders: false
    property bool increaseContrast: false
    readonly property color a11yBorderDark: Qt.rgba(1, 1, 1, 0.35)
    readonly property color a11yBorderLight: Qt.rgba(0, 0, 0, 0.25)
    property bool ccEnabled: true            // Control Center
    property string ccStyle: "tiles"         // tiles = every control its own glass | macos = one frosted panel behind them
    property bool notificationsEnabled: true // banners + Notification Center (off = no D-Bus daemon at all, so mako/dunst can take over)
    property bool clockAppEnabled: true      // the Clock app (alarms and timers still ring while it is on)
    readonly property bool barLayerNeeded: barEnabled || spotlightEnabled || ccEnabled || notificationsEnabled
    property bool darkMode: true             // the resolved look (true = dark); follows appearanceMode
    property string appearanceMode: "dark"   // light | dark | auto (auto = light by day, dark by night)
    // Panels (top bar menus / popovers, Spotlight, Control Center, notifications) are light or dark by what is BEHIND them
    // (panelTone, measured live, see "Auto contrast" below); the Light / Dark / Auto setting is the fallback while nothing is
    // measured yet and the tie-break when the backdrop is neither clearly bright nor clearly dark.
    // Readability only ever changes the TEXT: panelDarkMode (glass tint, cards, borders) always follows the Light / Dark setting,
    // while panelTextWhite (text + glyph colour) follows the measured backdrop.
    readonly property bool panelDarkMode: darkMode
    // Light mode keeps dark text on its frosted-white glass whatever is behind it (white text on a light tint was the unreadable case);
    // the light glass gets a frosted veil instead (see GGlass), so it stays readable over dark wallpapers and windows too.
    readonly property bool panelTextWhite: darkMode
    property color accent: "#0A84FF"
    // The UI font is Open Runde (bundled in assets/fonts, loaded by shell.qml). Settings that still say Inter move over to it.
    property string fontFamily: "Open Runde"
    readonly property string boldFontFamily: hub && hub.boldFontFamily ? hub.boldFontFamily : "Open Runde Semibold"
    // Open Runde: bold text uses its Semibold face; another selected font keeps its own family (and real bold weight)
    function fontForWeight(weight, regularFamily) { return (Number(weight) >= Font.DemiBold && regularFamily === "Open Runde") ? boldFontFamily : regularFamily; }
    onFontFamilyChanged: if (fontFamily.indexOf("Inter") === 0) fontFamily = "Open Runde"
    property int barHeight: 28
    // ── UI scale (small screens / laptops) ──
    // uiScaleAuto: shrink everything automatically on screens smaller than 1920x1080 (logical pixels, i.e. after the compositor's own
    // scaling). uiScaleManual: the user's own multiplier from Settings, applied on top. barH is the bar's real height in px.
    property bool uiScaleAuto: true
    property real uiScaleManual: 1.0
    readonly property real autoUiScale: {
        var sc = Quickshell.screens;
        if (!sc || sc.length === 0) return 1;
        var s = sc[0];
        for (var i = 0; i < sc.length; i++) if (sc[i].width * sc[i].height < s.width * s.height) s = sc[i];   // the smallest screen decides
        return Math.max(0.7, Math.min(1, Math.min(s.width / 1920, s.height / 1080)));
    }
    readonly property real uiScale: Math.max(0.5, Math.min(2.0, (uiScaleAuto ? autoUiScale : 1) * uiScaleManual))
    readonly property int barH: Math.max(14, Math.round(barHeight * uiScale))
    // Mission Control: the bar slides up as the overlay opens and back down as it closes, in step with its flight (MissionControl.qml
    // leaves the bar's strip open by the same amount, mcWin.barHole)
    readonly property real mcSlide: hub && hub.mc && hub.mc.shown ? Math.max(0, Math.min(1, hub.mc.progress)) : 0
    function barShownOn(name) { return barEnabled && !MenuBar.shouldAutoHideBar(barAutoHide, screenFullscreen[name] === true); }
    // The bar changed size: tiled windows move, so everything that captures the wallpaper / apps behind the bar and its popovers
    // (window geometry, the live backdrop, the screen snapshot, the measured tone behind panels) is refreshed once Hyprland has settled.
    signal barRelayout()
    onBarHeightChanged: { if (settingsReady) barRelayoutT.restart(); }
    Timer {
        id: barRelayoutT; interval: 180
        property int pass: 0
        onTriggered: {
            if (root.hub && root.hub.kickGeo) root.hub.kickGeo();
            root.barRelayout();
            pass++;
            if (pass < 2) restart(); else pass = 0;      // a second pass ~0.5 s later, after the windows finished re-tiling
        }
    }
    property string barLogoMode: "arch"       // "arch", "apple", or "custom"
    property string barCustomLogoPath: ""     // absolute path, ~/path, or file URL for the custom menu-bar logo
    // The bar-size slider scales its widget groups while the left/right groups stay pinned to their corners.
    readonly property real barWidgetScale: Math.max(0.45, Math.min(2.0, barHeight / 28 * uiScale))
    // popovers and the Control Center scale with the same slider (smaller bar -> smaller panels, down to 70 %)
    readonly property real barPopupScale: Math.max(0.5, Math.min(1.65, (1 + (barHeight - 28) / 60) * uiScale))
    property real glassOpacity: 0.42
    // macOS 27 Liquid Glass slider (Settings > Appearance, Clear .. Tinted) is glassOpacity; this is the same setting as a factor
    // (1 at the default 0.42) for the dark / frosted veils the glass panels lay over the shader
    readonly property real glassIntensity: Math.max(0.35, Math.min(1.6, glassOpacity / 0.42))
    property string barStyle: "liquid"        // "liquid" = Apple Liquid Glass popovers, "blur" = flat translucent
    property real glassRim: 0.45
    property real glassGrain: 0.015
    property real glassLiquid: 1.0
    property real glassBlur: 5
    // ── Keyboard / Mouse / Trackpad (Settings): applied live to Hyprland with `hyprctl eval`, remembered here ──
    property int kbRepeatRate: 35
    property int kbRepeatDelay: 250
    property real mouseSens: 0
    property bool mouseNatural: false
    property bool tpNatural: true
    property bool tpTap: true
    property bool tpDwt: true
    property real tpScroll: 0.7
    readonly property string inputSig: [kbRepeatRate, kbRepeatDelay, mouseSens, mouseNatural, tpNatural, tpTap, tpDwt, tpScroll].join("|")
    onInputSigChanged: if (settingsReady) inputApplyT.restart()
    Timer { id: inputApplyT; interval: 150; onTriggered: root.applyInput() }
    function applyInput() {
        function b(v) { return v ? "true" : "false"; }
        Quickshell.execDetached(["hyprctl", "eval", "hl.config({ input = { repeat_rate = " + Math.round(kbRepeatRate) + ", repeat_delay = " + Math.round(kbRepeatDelay)
            + ", sensitivity = " + mouseSens.toFixed(2) + ", natural_scroll = " + b(mouseNatural)
            + ", touchpad = { natural_scroll = " + b(tpNatural) + ", tap_to_click = " + b(tpTap) + ", disable_while_typing = " + b(tpDwt)
            + ", scroll_factor = " + tpScroll.toFixed(2) + " } } })"]);
    }
    // ═════════ AUTO CONTRAST ═════════
    // One measuring script (assets/tone.sh) grabs the real screen (wallpaper + every window) and reports brightness + spread.
    //  • bar: the strip behind the bar → barTone (text / glyphs / glass of the bar and its buttons)
    //  • panels: the area behind the open menu / Control Center / Spotlight → panelTone. While a panel is open the area AROUND
    //    it is re-measured continuously (the panel itself is left out), so opening, closing, moving or switching apps behind it
    //    flips it between light and dark by itself.
    // The choice is made by worst-case contrast (white text on the brightest part vs dark text on the darkest part, spread
    // included), with hysteresis so it never flickers, and falls back to the system look when both read equally well.
    // ═════════ UPDATE CHECK ═════════
    // Only ASKS whether a newer MacShell exists (assets/check-update.sh: the latest release, else VERSION on the main branch of
    // github.com/0-ss/MacShell, compared with the VERSION file of this install). It never downloads or installs anything:
    // the "Update" button just opens updateUrl in the browser.
    readonly property string updateScript: decodeURIComponent(String(Qt.resolvedUrl("assets/check-update.sh")).replace(/^file:\/\//, ""))
    property string updateUrl: "https://github.com/0-ss/MacShell/releases/latest"     // ← the link the "Update" button opens
    property bool updateChecking: false
    property string updateState: ""            // "" = not checked yet | uptodate | available | error
    property string updateVersion: ""          // the new version, e.g. "1.2.0"
    property bool updateDialogOpen: false      // the "New update x.x.x" window in Settings
    property bool updateAnnounce: false        // this check may open that window
    // Automatic checks are cached: opening Settings again within the TTL reuses the last answer instead of
    // running curl against GitHub every time. The manual button forces a fresh check.
    property real updateLastCheckMs: 0
    readonly property int updateCacheTtlMs: 8 * 60 * 60 * 1000
    function checkForUpdates(announce, force) {
        updateAnnounce = announce === true;
        if (updateProc.running) return;
        if (force !== true && updateLastCheckMs > 0 && (Date.now() - updateLastCheckMs) < updateCacheTtlMs) {
            if (updateAnnounce && updateState === "available") updateDialogOpen = true;
            return;
        }
        updateChecking = true;
        updateProc.command = ["sh", updateScript];
        updateProc.running = true;
    }
    function openUpdateLink() { Quickshell.execDetached(["xdg-open", updateUrl]); }
    Process {
        id: updateProc
        stdout: StdioCollector {
            onStreamFinished: {
                root.updateChecking = false;
                var o = null;
                try { o = JSON.parse(text.trim().split("\n").pop()); } catch (e) { o = null; }
                if (!o) { root.updateState = "error"; return; }     // a transient/parse failure must not suppress checks for the whole TTL
                root.updateLastCheckMs = Date.now();
                if (o.url) root.updateUrl = String(o.url);
                if (o.status === "available") {
                    root.updateVersion = String(o.latest || "").replace(/^v(?=[0-9])/, "");
                    root.updateState = "available";
                    if (root.updateAnnounce) root.updateDialogOpen = true;
                } else {
                    root.updateState = o.status === "uptodate" ? "uptodate" : "error";
                    root.updateDialogOpen = false;
                }
            }
        }
        onExited: root.updateChecking = false
    }

    readonly property string recentScript: decodeURIComponent(String(Qt.resolvedUrl("assets/recent-files.sh")).replace(/^file:\/\//, ""))
    readonly property string openPathScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-path.sh")).replace(/^file:\/\//, ""))
    readonly property string brightScript: decodeURIComponent(String(Qt.resolvedUrl("assets/brightness.sh")).replace(/^file:\/\//, ""))
    readonly property string toneScript: decodeURIComponent(String(Qt.resolvedUrl("assets/tone.sh")).replace(/^file:\/\//, ""))
    readonly property string recordScript: decodeURIComponent(String(Qt.resolvedUrl("assets/record.sh")).replace(/^file:\/\//, ""))
    // cur: 1 = dark text now (bright backdrop), -1 = white text now, 0 = undecided; v/sd = brightness / spread 0..1
    function pickTone(cur, v, sd, fresh) {
        v = Math.max(0, Math.min(1, v)); sd = Math.max(0, Math.min(0.5, sd || 0));
        var hi = Math.min(1, v + 0.6 * sd), lo = Math.max(0, v - 0.6 * sd);
        var cw = 1.05 / (Math.pow(hi, 2.2) + 0.05);          // contrast of white text on the brightest part
        var cd = (Math.pow(lo, 2.2) + 0.05) / 0.0623;         // contrast of dark text on the darkest part
        if (!fresh && cur === 1) return cw > cd * 1.2 ? -1 : 1;
        if (!fresh && cur === -1) return cd > cw * 1.2 ? 1 : -1;
        if (Math.abs(cw - cd) < 0.08 * Math.max(cw, cd)) return darkMode ? -1 : 1;
        return cd > cw ? 1 : -1;
    }
    property var tonePending: null
    property int toneGen: 0                 // only the newest measurement may overwrite panelTone
    // Measured tone values keyed by wallpaper + region (args). Opening the same popup again reuses the
    // result instead of spawning grim + ImageMagick; cleared whenever the wallpaper or the Space in front changes (other
    // windows behind the panel), and capped at the 64 most recently used areas (BUG-022).
    property var toneCache: []
    // measure a screen rect (logical coords, in a screen scr); inner (optional) = the panel's own rect, left out of the measurement.
    function measureTone(sx, sy, sw, sh) { measureArea(null, Qt.rect(sx, sy, sw, sh), null, true); }
    function measureArea(scr, rect, inner, fresh) {
        if (!autoContrast) return;
        var x = rect.x, y = rect.y, w = rect.width, h = rect.height;
        if (scr) {                                           // clamp to the screen (grim refuses areas outside the outputs)
            var x1 = Math.max(scr.x, x), y1 = Math.max(scr.y, y), x2 = Math.min(scr.x + scr.width, x + w), y2 = Math.min(scr.y + scr.height, y + h);
            x = x1; y = y1; w = x2 - x1; h = y2 - y1;
        }
        if (w < 8 || h < 8) return;
        var args = [Number(0.1), Math.round(x), Math.round(y), Math.round(w), Math.round(h)];
        if (inner) args.push(Math.round(inner.x), Math.round(inner.y), Math.round(inner.width), Math.round(inner.height));
        var key = args.join(",");
        // Only the one-shot measurement when a panel opens is cached; the live poll while it stays open must keep
        // re-reading (windows moving behind it) and never feed the cache.
        if (fresh === true) {
            var hit = MenuBar.lruGet(toneCache, key);
            if (hit) { panelTone = pickTone(panelTone, hit.v, hit.sd, true); return; }
        }
        var req = { args: args, fresh: fresh === true, gen: ++toneGen, key: key };
        if (measureInProcess(req, inner ? Qt.rect(args[5], args[6], args[7], args[8]) : null)) return;
        if (panelToneProc.running) { tonePending = req; return; }
        runPanelTone(req);
    }
    // PERF-001: the glass backdrop already holds what is behind a panel as a texture, so the tone is read from there in-process
    // (ToneProbe below); grim + ImageMagick (tone.sh) are only the fallback while no probe on that screen has a live texture.
    property var toneProbes: []             // plain list (no bindings read it): every ToneProbe registers itself here
    property int toneForks: 0               // tone.sh runs (tests / benchmarks)
    function toneProbeAdd(p) { if (toneProbes.indexOf(p) < 0) toneProbes.push(p); }
    function toneProbeDrop(p) { var i = toneProbes.indexOf(p); if (i >= 0) toneProbes.splice(i, 1); }
    function measureInProcess(req, inner) {
        var a = req.args, cx = a[1] + a[3] / 2, cy = a[2] + a[4] / 2;
        for (var i = 0; i < toneProbes.length; i++) {
            var p = toneProbes[i], s = p ? p.screen : null;
            if (!p || !p.ready || !s || cx < s.x || cy < s.y || cx >= s.x + s.width || cy >= s.y + s.height) continue;
            // the probe works in its screen's (= the texture's) coordinates, clamped to the screen like grim would
            var x1 = Math.max(0, a[1] - s.x), y1 = Math.max(0, a[2] - s.y);
            var r = Qt.rect(x1, y1, Math.min(s.width, a[1] - s.x + a[3]) - x1, Math.min(s.height, a[2] - s.y + a[4]) - y1);
            var ir = inner ? Qt.rect(inner.x - s.x, inner.y - s.y, inner.width, inner.height) : null;
            if (!p.measure(r, ir, function (res) {
                if (req.gen !== root.toneGen) return;               // a newer area is being measured
                if (!res) {                                         // the grab failed: measure this area the old way
                    if (panelToneProc.running) root.tonePending = req; else root.runPanelTone(req);
                    return;
                }
                if (req.fresh) root.toneCache = MenuBar.lruPut(root.toneCache, { key: req.key, v: res.v, sd: res.sd }, 64);
                root.panelTone = root.pickTone(root.panelTone, res.v, res.sd, req.fresh);
            })) continue;
            tonePending = null;                                     // an older queued tone.sh run is superseded
            return true;
        }
        return false;
    }
    function runPanelTone(req) {
        panelToneProc.fresh = req.fresh;
        panelToneProc.gen = req.gen;
        panelToneProc.key = req.key;
        panelToneProc.command = ["sh", toneScript].concat(req.args.map(String));
        panelToneProc.running = true;
        toneForks++;
    }
    // the area around a panel rect (what its glass shows), for measuring while the panel is open
    function measureAround(scr, panelRect, fresh) {
        var m = 160;
        measureArea(scr, Qt.rect(panelRect.x - m, panelRect.y - m, panelRect.width + 2 * m, panelRect.height + 2 * m), panelRect, fresh);
    }
    // ToneProbe: tone.sh's measurement (brightness after a 3x3 median, spread of the raw pixels, the panel's own rect left
    // out) on a glass backdrop's flattened texture, in the window that draws it (textures cannot cross windows). It reads the
    // area at k x the grid tone.sh's grim grab has (0.1 of the logical size), box-averages that down to the grid and runs the
    // same statistics, so the result matches tone.sh. measure() returns false while the texture is not live; cb gets
    // { v, sd } or null when the grab failed.
    component ToneProbe: Item {
        id: tp
        property var tex: null                  // the backdrop's texture (Backdrop.texture: a live ShaderEffectSource)
        property var screen: null               // the screen the texture shows (x / y / width / height)
        property bool usable: true              // the owner's condition that the texture shows what is on screen now
        readonly property bool ready: usable && !!tex && tex.live === true && tex.width > 0 && !!screen
        property int runs: 0                    // measurements done in-process (tests / benchmarks)
        property var job: null
        property var next: null
        property string grabUrl: ""             // the running grab's itemgrabber: url (grabImg loads it)
        property real failUntil: 0              // a grab that failed (window not rendering) benches the probe for 10 s
        width: 1; height: 1; opacity: 0
        function measure(rect, inner, cb) {
            if (!ready || rect.width < 1 || rect.height < 1 || Date.now() < failUntil) return false;
            var req = { rect: rect, inner: inner, cb: cb };
            if (job) next = req; else start(req);
            return true;
        }
        function start(req) {
            var gw = Math.max(1, Math.round(req.rect.width * 0.1)), gh = Math.max(1, Math.round(req.rect.height * 0.1));
            var k = gw * gh * 16 <= 160000 ? 4 : gw * gh * 4 <= 160000 ? 2 : 1;
            var j = { rect: req.rect, inner: req.inner, cb: req.cb, gw: gw, gh: gh, k: k, img: "", res: null };
            job = j;
            grabSrc.sourceRect = req.rect;
            grabSrc.width = gw * k; grabSrc.height = gh * k;
            grabSrc.textureSize = Qt.size(gw * k, gh * k);
            readCv.width = gw * k; readCv.height = gh * k;
            grabSrc.scheduleUpdate();
            watchdog.restart();
            var ok = grabSrc.grabToImage(function (r) {
                if (tp.job !== j) return;
                j.res = r;                          // the url is only valid while the grab result is referenced
                j.img = String(r.url);
                tp.grabUrl = j.img;
            });
            if (!ok) finish(null);
        }
        function finish(res) {
            watchdog.stop();
            stats = null;
            var j = job, n = next;
            job = null; next = null;
            grabUrl = "";
            if (j && j.img !== "") readCv.unloadImage(j.img);
            if (res) runs++;
            else failUntil = Date.now() + 10000;
            if (n) { if (res && ready) start(n); else n.cb(null); }
            if (j) j.cb(res);
        }
        // tone.sh's numbers from RGBA pixels d (gw*k x gh*k): the luma-weighted stddev of the raw grid and the luma mean
        // after a per-channel 3x3 median (edges clamped); with `inner`, its median-filtered crop is taken out area-weighted
        // unless less than 8 % of the area would be left. A generator that yields per row: the whole run is 20-250 ms of V4
        // for Spotlight / a large menu, so step() spreads it over frames instead of blocking the GUI thread.
        function* toneStats(d, gw, gh, k, rect, inner) {
            var n = gw * gh, rw = gw * k, kk = k * k * 255, R = [], G = [], B = [], x, y;
            for (y = 0; y < gh; y++)
                for (x = 0; x < gw; x++) {
                    var sr = 0, sg = 0, sb = 0;
                    for (var yy = 0; yy < k; yy++)
                        for (var o = ((y * k + yy) * rw + x * k) * 4, oe = o + k * 4; o < oe; o += 4) {
                            sr += d[o]; sg += d[o + 1]; sb += d[o + 2];
                        }
                    R.push(sr / kk); G.push(sg / kk); B.push(sb / kk);
                    if (x === gw - 1) yield;
                }
            function dev(c) {
                var s = 0, q = 0;
                for (var t = 0; t < n; t++) { s += c[t]; q += c[t] * c[t]; }
                var m = s / n;
                return Math.sqrt(Math.max(0, q / n - m * m));
            }
            // 3x3 median with a 19-exchange sorting network (Paeth) over locals; sort() with a comparator per cell was 3x slower
            function* median(c, x0, y0, w, h) {
                var sum = 0;
                for (var py = 0; py < h; py++) {
                    var r0 = (y0 + Math.max(0, py - 1)) * gw + x0, r1 = (y0 + py) * gw + x0, r2 = (y0 + Math.min(h - 1, py + 1)) * gw + x0;
                    for (var px = 0; px < w; px++) {
                        var a = px > 0 ? px - 1 : 0, b = px < w - 1 ? px + 1 : w - 1;
                        var p0 = c[r0 + a], p1 = c[r0 + px], p2 = c[r0 + b], p3 = c[r1 + a], p4 = c[r1 + px], p5 = c[r1 + b];
                        var p6 = c[r2 + a], p7 = c[r2 + px], p8 = c[r2 + b], s;
                        if (p1 > p2) { s = p1; p1 = p2; p2 = s; } if (p4 > p5) { s = p4; p4 = p5; p5 = s; } if (p7 > p8) { s = p7; p7 = p8; p8 = s; } if (p0 > p1) { s = p0; p0 = p1; p1 = s; }
                        if (p3 > p4) { s = p3; p3 = p4; p4 = s; } if (p6 > p7) { s = p6; p6 = p7; p7 = s; } if (p1 > p2) { s = p1; p1 = p2; p2 = s; } if (p4 > p5) { s = p4; p4 = p5; p5 = s; }
                        if (p7 > p8) { s = p7; p7 = p8; p8 = s; } if (p0 > p3) { s = p0; p0 = p3; p3 = s; } if (p5 > p8) { s = p5; p5 = p8; p8 = s; } if (p4 > p7) { s = p4; p4 = p7; p7 = s; }
                        if (p3 > p6) { s = p3; p3 = p6; p6 = s; } if (p1 > p4) { s = p1; p1 = p4; p4 = s; } if (p2 > p5) { s = p2; p2 = p5; p5 = s; } if (p4 > p7) { s = p4; p4 = p7; p7 = s; }
                        if (p4 > p2) { s = p4; p4 = p2; p2 = s; } if (p6 > p4) { s = p6; p6 = p4; p4 = s; } if (p4 > p2) { s = p4; p4 = p2; p2 = s; }
                        sum += p4;
                    }
                    yield;
                }
                return sum / (w * h);
            }
            function* luma(x0, y0, w, h) {
                var r = yield* median(R, x0, y0, w, h), g = yield* median(G, x0, y0, w, h), b = yield* median(B, x0, y0, w, h);
                return 0.299 * r + 0.587 * g + 0.114 * b;
            }
            var sd = 0.299 * dev(R) + 0.587 * dev(G) + 0.114 * dev(B);
            var mo = yield* luma(0, 0, gw, gh);
            if (inner && inner.width > 0 && inner.height > 0) {
                var rx = gw / rect.width, ry = gh / rect.height;
                var cx = Math.trunc((inner.x - rect.x) * rx), cy = Math.trunc((inner.y - rect.y) * ry);
                var cw = Math.trunc(inner.width * rx), ch = Math.trunc(inner.height * ry);
                if (cx < 0) { cw += cx; cx = 0; }
                if (cy < 0) { ch += cy; cy = 0; }
                if (cx + cw > gw) cw = gw - cx;
                if (cy + ch > gh) ch = gh - cy;
                if (cw > 0 && ch > 0 && n - cw * ch >= n * 0.08)
                    mo = (mo * n - (yield* luma(cx, cy, cw, ch)) * cw * ch) / (n - cw * ch);
            }
            return { v: mo, sd: sd };
        }
        ShaderEffectSource {
            id: grabSrc
            sourceItem: tp.tex
            live: false
            hideSource: false
            width: 1; height: 1
        }
        Canvas {
            id: readCv
            width: 1; height: 1
            renderStrategy: Canvas.Immediate
            onPaint: {
                var j = tp.job;
                if (!j || j.img === "" || grabImg.status !== Image.Ready || String(grabImg.source) !== j.img) return;
                var c = getContext("2d");
                c.clearRect(0, 0, width, height);
                c.drawImage(grabImg, 0, 0, width, height);   // the grab is width x height x dpr: scale it back to the canvas
                var w = j.gw * j.k, h = j.gh * j.k;
                tp.stats = tp.toneStats(c.getImageData(0, 0, w, h).data, j.gw, j.gh, j.k, j.rect, j.inner);
            }
        }
        // the documented ItemGrabResult route: an Image shows result.url, the canvas draws that Image
        Image {
            id: grabImg
            visible: false
            cache: false
            source: tp.grabUrl
            onStatusChanged: if (status === Image.Ready) readCv.requestPaint(); else if (status === Image.Error && tp.job) tp.finish(null)
        }
        property var stats: null
        // at most ~4 ms of the computation per tick, so a frame is never held up by more than that
        function step() {
            var t0 = Date.now();
            while (stats) {
                var r = stats.next();
                if (r.done) { finish(r.value); return; }
                if (Date.now() - t0 >= 4) return;
            }
        }
        Timer { interval: 1; repeat: true; running: tp.stats !== null; onTriggered: tp.step() }
        Timer { id: watchdog; interval: 1500; onTriggered: tp.finish(null) }
    }
    Process {
        id: panelToneProc
        property bool fresh: false
        property int gen: 0
        property string key: ""
        stdout: StdioCollector {
            onStreamFinished: {
                if (panelToneProc.gen !== root.toneGen) return;      // a newer area is being measured
                var p = text.trim().split(/\s+/);
                var v = parseFloat(p[0]), sd = parseFloat(p[1]);
                if (isNaN(v)) return;
                if (panelToneProc.fresh && panelToneProc.key !== "") root.toneCache = MenuBar.lruPut(root.toneCache, { key: panelToneProc.key, v: v, sd: isNaN(sd) ? 0 : sd }, 64);
                root.panelTone = root.pickTone(root.panelTone, v, isNaN(sd) ? 0 : sd, panelToneProc.fresh);
            }
        }
        onRunningChanged: if (!running && root.tonePending) { var r = root.tonePending; root.tonePending = null; root.runPanelTone(r); }
    }
    Connections {
        target: root
        function onDarkModeChanged() { root.panelTone = 0; }
        function onAutoContrastChanged() { if (!root.autoContrast) { root.barTone = 0; root.panelTone = 0; } }
        function onWallpaperPathChanged() { root.toneCache = []; }
        function onWallpaperVideoChanged() { root.toneCache = []; }
        function onFocusedWsIdChanged() { root.toneCache = []; }
    }
    property bool lockArtBackground: true     // lock screen: blurred album art as the background while the cover is enlarged
    // lock screen clock (Settings → Lock Screen → Clock); MacLock reads these when it starts
    property string lockClockStyle: "glass"   // preset last picked: glass | classic | serif | liquid | thin | custom
    property string lockClockFont: "rounded"   // rounded | serif | inter
    property int lockClockWeight: 680
    property string lockClockMaterial: "glass"   // solid (Apple's vibrancy) | glass (Liquid Glass)
    property real lockClockIntensity: 0.6        // solid: how bright / opaque; glass: clear (0) … frosted (1)
    property string lockClockTint: "#FFFFFF"
    property string lockClockDate: "long"        // long ("Friday, October 16") | short ("Fri Oct 16")
    // macOS "Show large clock": both (screen saver and lock screen) | lock (not over the Aerial screen saver) | never (small line)
    property string lockClockScope: "both"
    readonly property var lockClockPresets: ({
        glass:   { f: "rounded",   w: 680, m: "glass", i: 0.6,  d: "long" },
        classic: { f: "rounded",   w: 600, m: "solid", i: 0.8,  d: "long" },
        serif:   { f: "serif",     w: 560, m: "solid", i: 0.85, d: "short" },
        liquid:  { f: "rounded",   w: 560, m: "glass", i: 0.12, d: "short" },
        thin:    { f: "rounded",   w: 200, m: "solid", i: 0.6,  d: "short" }
    })
    // the Condensed font is gone: saved settings that still name it move to Rounded
    onLockClockFontChanged: if (lockClockFont === "condensed") Qt.callLater(function () { lockClockFont = "rounded"; })
    // settings saved before Solid / Glass existed: move them over (presets keep their name, the rest map across)
    onLockClockMaterialChanged: Qt.callLater(function () {
        if (lockClockMaterial !== "frosted" && lockClockMaterial !== "liquid") return;
        if (lockClockPresets[lockClockStyle]) { applyLockClockPreset(lockClockStyle); return; }
        lockClockIntensity = lockClockMaterial === "liquid" ? 0.12 : 0.6;
        lockClockMaterial = "glass";
    })
    function applyLockClockPreset(name) {
        var p = lockClockPresets[name]; if (!p) return;
        lockClockFont = p.f; lockClockWeight = p.w; lockClockMaterial = p.m; lockClockIntensity = p.i; lockClockDate = p.d;
        lockClockStyle = name;
    }
    property bool uiSounds: true              // Apple-style UI sounds (volume pop, notification, screenshot, charger, lock)
    property bool btAudioAutoSwitch: true     // a Bluetooth output that connects becomes the default output
    property bool iphoneMirroring: false      // iPhone Mirroring (AirPlay receiver via uxplay), opt-in in Settings › Sharing
    property string iphoneMirroringName: ""   // AirPlay name the iPhone shows; "" = hostname
    property bool iphoneControl: false        // PC -> iPhone control (Bluetooth LE mouse + keyboard), opt-in in Settings › Sharing
    property bool gamingMode: false           // Game Mode switched on by hand
    property bool gamingAuto: true            // Game Mode turns itself on while a game is fullscreen
    property bool gamingAutoActive: false
    readonly property bool gaming: gamingMode || gamingAutoActive
    // BUG-152: turning Game Mode off while a game is auto-detected suppresses the detection for this session (it is not saved);
    // turning it on again by hand, or switching Automatic off and on, lifts it.
    property bool gamingAutoSuppressed: false
    function toggleGaming() {
        if (gaming) {
            gamingMode = false;
            if (gamingAutoActive) { gamingAutoSuppressed = true; gamingAutoActive = false; }
        } else {
            gamingAutoSuppressed = false;
            gamingMode = true;
        }
    }
    property bool ccMigGame: false            // one-time: add the Game Mode tile to an existing Control Center layout
    // ── TV mode: a one-switch jump to a living-room-sized bar, Dock and popups, with lossless restore ──
    property bool tvMode: false
    property real tvModeScale: 2.0            // 1.25..2.0 multiplier applied while TV mode is on
    property int tvModeDockIconSize: 80        // Dock icon size while TV mode is on
    property var tvModeSavedDesktop: null      // { barHeight, uiScaleAuto, uiScaleManual, dockIconSize } saved on the way in
    property string tvModeOnCmd: ""            // optional user command run after TV mode turns on (monitor / audio hooks)
    property string tvModeOffCmd: ""           // optional user command run after TV mode turns off
    property bool ccMigTv: false               // one-time: add the TV Mode tile to an existing Control Center layout
    property bool barGlass: true              // the bar strip itself is Liquid Glass (needs barStyle "liquid")
    property real barBgOpacity: 0.10          // fill of the separate "macbarbg" layer (0 = layer hidden). Must stay above the layerrule's ignore_alpha (0.05) for Hyprland to blur it
    readonly property real barFillOpacity: reduceTransparency ? Math.max(0.85, barBgOpacity) : barBgOpacity   // Reduce transparency: an opaque bar strip
    property bool glassRealtime: false        // live-capture every window all the time; off by default now that popovers refract a screen snapshot       // keep every window capture live all the time (no wallpaper-first delay when a popover opens)
    // Animated wallpaper inside the Liquid Glass (bar, Dock, widgets, Settings): OFF by default. Off = no video decoder exists at all and the
    // glass refracts a still frame of the wallpaper (the wallpaper itself still plays through mpvpaper). On = the glass plays a small
    // low-resolution copy (see glassVideo) so it stays cheap.
    property bool liveWallGlass: false
    property bool glassDebug: false
    property string wallpaperPath: ""
    property bool use24h: true
    property string language: "auto"        // "auto" = the system language, or a code with a table in lang/
    onLanguageChanged: Qt.uiLanguage = language === "auto" ? "" : language
    property bool showDate: true
    property bool showSeconds: false
    property bool showBatteryPercent: true
    property bool showBattery: true          // Settings › Menu Bar: the battery status item (level and energy mode badge)
    property bool showCpu: true
    property bool showRam: true
    property bool showGpu: true
    property bool showDisk: false
    property bool showTemp: false
    property bool showNet: false
    property bool showTray: true
    property bool trayCollapse: false   // keep the tray icons behind a double arrow until it is clicked
    property bool showSearch: true
    property bool showAudioHub: true
    property bool weekStartsMonday: false
    property string terminal: "kitty"
    property string launcher: ""              // "" = built-in Spotlight; set a command (rofi, fuzzel, ...) to use an external launcher instead
    property string filesCmd: "xdg-open \"$HOME\""
    property string clipboardCmd: "cliphist list | (fuzzel --dmenu || wofi --dmenu || rofi -dmenu) | cliphist decode | wl-copy"
    property var appUsage: ({})               // launch counts, feeds the "Suggestions" row in Spotlight
    property bool clipHistory: true           // keep a clipboard history for Spotlight → Clipboard (needs wl-clipboard + cliphist)
    property bool clipAutoPaste: true         // after picking a clipboard entry / emoji, paste it into the focused app
    property var emojiRecent: []              // recently used emoji, newest first
    property string screenshotDir: ""         // where screenshots are saved ("" = the Desktop folder, so they show up as icons)
    property bool screenshotDesktop: true     // save screenshots on the Desktop (they show up as icons); off = use screenshotDir
    property bool screenshotSave: true        // save the PNG to screenshotDir
    property bool screenshotSearchEnabled: false
    property bool screenshotAutoRename: true
    property real screenshotRenameSince: 0
    property bool screenshotClipboard: true   // also copy it to the clipboard
    property bool screenshotNotify: true      // "Screenshot saved" notification
    property int spotRequest: 0
    property string spotWant: "home"          // which Spotlight panel the next request opens: home | clip | emoji | apps
    property int nightTemp: 4000
    // Control Center: ids of the enabled controls, in order (edit with Control Center → Edit Controls)
    property var ccControls: ["wifi", "nowplaying", "bluetooth", "airplane", "focus", "record", "nightshift", "keepawake", "tv", "display", "sound"]
    // Control Center: where each control sits, "id:col:row" strings (a string list so the settings signature notices changes). Controls
    // without an entry are placed first-fit; once the user edits the layout every control gets an entry, so nothing re-flows by itself.
    property var ccPos: []
    // Control Center: the size picked for a control with the corner knob, "id:w:h" strings (cells). Controls without an entry keep their default size.
    property var ccSizes: []
    property bool ccEditing: false             // Control Center is in "Edit Controls" mode (shows the empty cells and two spare rows)
    property bool ccMigRec: false              // one-time: add the Screen Recording tile to an existing Control Center layout
    property var ccUsage: ({})                 // how often each control was used (feeds the "Suggested" row in Edit Controls)
    property bool recording: false
    property int recSecs: 0
    // ── local live transcription (assets/live-transcribe.py) ──
    property bool txEnabled: true             // show the compact Live Activities entry
    property string txSource: "mic"           // "mic" | "system" (call monitor)
    property string txMode: "note"            // "note" | "dictation"
    property string txLanguage: "auto"        // "auto" | "de" | "en"
    property bool txAutoPaste: false          // dictation: also type into the focused window
    property bool txNano: false               // use Cohere Transcribe 2.0 Nano
    property string txState: "idle"           // idle | recording | transcribing | summarizing
    property int txSecs: 0
    property string txTranscript: ""
    property string txSummary: ""
    property string txFile: ""
    property string txError: ""
    property bool txAvailable: true
    property bool txSummaryAvailable: true
    property bool txDaemonRunning: false
    property bool txPopOpen: false             // the transcription popover is showing (fed by LiveTranscribePopover)
    readonly property bool txRecording: txState === "recording"
    readonly property bool txBusy: txState === "transcribing" || txState === "summarizing"
    property string txModel: (Quickshell.env("HOME") || "") + "/models/macshell-ai-bench/stt/cohere-transcribe-2.0-Q4_K_M.gguf"
    property string txDir: (Quickshell.env("XDG_DATA_HOME") || ((Quickshell.env("HOME") || "") + "/.local/share")) + "/macshell/transcripts"
    readonly property string transcribeScript: decodeURIComponent(String(Qt.resolvedUrl("assets/live-transcribe.py")).replace(/^file:\/\//, ""))
    property string barAutoHide: "never"     // "never" | "fullscreen" | "always"
    property bool globalMenuEnabled: true    // DBusMenu / com.canonical.AppMenu.Registrar bridge
    property bool liveActivities: true       // compact Live Activities pills in the Menu Bar
    property var barRightOrder: MenuBar.DEFAULT_RIGHT_ORDER.slice()
    readonly property var rightBarOrder: MenuBar.normalizeRightOrder(barRightOrder)
    // Settings › Menu Bar rows: "id:mode" strings (always | active | never), see MenuBar.BAR_CONTROLS. Control Center controls with a
    // mode other than never sit in the bar's "ccPinned" slot; dragging a tile from Edit Controls onto the bar sets "always".
    property var barItemModes: []
    property string clockStyle: "digital"     // Clock Options: "digital" | "analog"
    property bool clockFlashSep: false        // Clock Options: blink the time separators every second
    property string clockAnnounce: "off"      // Clock Options: speak the time (spd-say): "off" | "hour" | "half" | "quarter"
    property var trayBlocked: []              // "Allow in the Menu Bar": ids of status-notifier apps kept out of the tray
    property string energyModeShow: "active"  // Battery Options: energy mode badge "always" | "active" | "never"
    function barMode(id) {
        var c = MenuBar.barControl(id);
        return MenuBar.barItemMode(barItemModes, id, !!(c && c.bar && barWidgetEnabled(c.bar)));
    }
    function setBarMode(id, mode) {
        var c = MenuBar.barControl(id);
        if (!c) return;
        if (c.bar) setBarWidget(c.bar, mode !== "never");
        barItemModes = MenuBar.setBarItemMode(barItemModes, id, mode);
    }
    // what "Show When Active" means per row (#1)
    readonly property var barActive: ({
        focus: activeFocusProfile !== null,
        mirroring: mirroringActive,
        display: nightOn || brightMode === "ddc",
        sound: muted || (sink !== null && !/\.pci-|platform-/.test(String(sink.name || ""))),   // muted or not the built-in output
        nowplaying: !!(player && player.isPlaying),
        timer: !!(hub && hub.clock && hub.clock.timer && hub.clock.timer.state === "running"),
        wifi: wifiOn && wifiSsid !== "",
        bluetooth: btOn && btConnected > 0,
        airplane: airplane,
        nightshift: nightOn,
        keepawake: keepAwake,
        gaming: gaming,
        tv: tvMode,
        record: recording || recRun,
        airdrop: airdropActive,
        kbbacklight: kbBrightness > 0
    })
    function ccPinGlyph(id) {
        for (var i = 0; i < ccCatalog.length; i++) if (ccCatalog[i].id === id) return ccCatalog[i].glyph;
        return "cc";
    }
    // Settings › Menu Bar › Controls rows, labelled like their Control Center tiles
    readonly property var barControlRows: MenuBar.BAR_CONTROLS.map(c => {
        for (var i = 0; i < ccCatalog.length; i++) if (ccCatalog[i].id === c.id) return { id: c.id, label: ccCatalog[i].label };
        return { id: c.id, label: I18n.tr("Timer") };
    })
    function barShown(id) { return MenuBar.barItemShown(barMode(id), barActive[id]); }
    readonly property var barPinned: MenuBar.pinnedControls(barItemModes, barActive)
    function trayAllowed(item) { return !item || trayBlocked.indexOf(String(item.id || "")) < 0; }
    function setTrayAllowed(id, on) {
        var next = trayBlocked.filter(x => x !== id);
        if (!on && id !== "") next.push(id);
        trayBlocked = next;
    }
    readonly property int trayAllowedCount: {
        var n = 0, v = omValues(SystemTray.items);
        for (var i = 0; i < v.length; i++) if (trayAllowed(v[i])) n++;
        return n;
    }
    readonly property string energyProfile: PowerProfiles.profile === PowerProfile.PowerSaver ? "power-saver"
        : (PowerProfiles.profile === PowerProfile.Performance ? "performance" : "balanced")
    readonly property string energyBadge: MenuBar.energyBadge(energyModeShow, energyProfile)
    property var spotlightActions: []        // user-defined custom Spotlight actions: [{ title, cmd, key }]
    property var spotlightQuicklinks: []      // user quicklinks (bang key -> site): [{ key, name, url }], defaults live in Spotlight.js
    property var spotlightSnippets: []        // text snippets for "snip <name>": [{ name, text }]
    property string focusActiveId: ""        // "" = off, or profile id from focusProfiles
    property var focusProfiles: FocusModes.defaultProfiles()
    property string focusPrevWallpaper: ""
    property bool focusAutoActive: false
    property string focusManualOverride: ""
    property var otherConnections: []
    property string keyboardLayout: "EN"      // two-letter label shown in the bar
    property var kbLayouts: []                // configured layouts of the main keyboard: [{ code, name }]
    property int kbIndex: 0                   // index of the active one
    property string kbMain: ""                // name of the main keyboard (Hyprland)
    property bool kbPrimed: false             // the first layout read is done: later changes are real switches (input OSD)
    onKeyboardLayoutChanged: {
        if (!kbPrimed || kbLayouts.length < 2) return;
        var L = kbLayouts[kbIndex];
        showOsd("input", 1, L && L.code.substring(0, 2).toUpperCase() === keyboardLayout ? L.name : keyboardLayout);
    }
    property string recordFile: ""
    property string recordMicSource: ""       // PipeWire source recorded with the screen ("" = no microphone); Capture toolbar › Options
    property bool recordSystemAudio: false    // also record what plays on the default output (its monitor source)
    property string fileQuery: ""
    property string fileSearchFor: ""
    property bool fileSearchPending: false
    property var fileHits: []
    property var recentHits: []               // Files button with nothing typed: [{ t: epoch, kind: "f"|"d", path }], newest first
    property bool recentLoading: false

    readonly property var settingKeys: ["barEnabled", "darkMode", "appearanceMode", "accent", "fontFamily", "barHeight", "uiScaleAuto", "uiScaleManual", "glassOpacity",
        "barStyle", "barGlass", "glassRim", "glassGrain", "glassLiquid", "glassBlur", "barBgOpacity", "glassRealtime", "liveWallGlass", "glassDebug", "wallpaperPath", "use24h", "language", "showDate",
        "showSeconds", "showBattery", "showBatteryPercent", "showCpu", "showRam", "showGpu", "showDisk", "showTemp", "showNet", "showTray", "trayCollapse", "showSearch", "showAudioHub",
        "spotlightEnabled", "reduceMotion", "reduceTransparency", "showBorders", "increaseContrast", "ccEnabled", "notificationsEnabled", "clockAppEnabled", "ccStyle", "barLogoMode", "barCustomLogoPath", "barWidgets", "weekStartsMonday", "terminal", "launcher",
        "filesCmd", "clipboardCmd", "appUsage", "clipHistory", "clipAutoPaste", "emojiRecent", "screenshotDir", "screenshotDesktop", "screenshotSave", "screenshotClipboard", "screenshotNotify", "screenshotSearchEnabled", "screenshotAutoRename", "screenshotRenameSince", "nightTemp", "ccControls", "ccPos", "ccSizes", "ccMigRec", "ccUsage", "ccMigTv", "wallpaperDir", "wallpaperFavs", "wallpaperCmd", "wallpaperVideo", "wpRestorePath", "uiSounds", "btAudioAutoSwitch", "iphoneMirroring", "iphoneMirroringName", "iphoneControl", "gamingMode", "gamingAuto", "ccMigGame", "tvMode", "tvModeScale", "tvModeDockIconSize", "tvModeSavedDesktop", "tvModeOnCmd", "tvModeOffCmd", "lockArtBackground",
        "lockClockStyle", "switcherStyle", "lockClockFont", "lockClockWeight", "lockClockMaterial", "lockClockIntensity", "lockClockTint", "lockClockDate", "lockClockScope", "autoContrast", "wallpaperAppearance", "wpPairLight", "wpPairDark",
        "wallpaperAllSpaces", "wallpaperSpaces", "recordMicSource", "recordSystemAudio",
        "notifDnd", "dnd", "nightOn", "keepAwake",
        "txEnabled", "txSource", "txMode", "txLanguage", "txAutoPaste", "txNano",
        "barAutoHide", "globalMenuEnabled", "liveActivities", "barRightOrder", "barItemModes", "clockStyle", "clockFlashSep", "clockAnnounce", "trayBlocked", "energyModeShow", "focusActiveId", "focusProfiles", "spotlightActions", "spotlightQuicklinks", "spotlightSnippets",
        "kbRepeatRate", "kbRepeatDelay", "mouseSens", "mouseNatural", "tpNatural", "tpTap", "tpDwt", "tpScroll"]
    // Optional bar widgets; tray and Spotlight use their existing showTray/showSearch settings.
    property var barWidgets: ["appleMenu", "appMenus", "workspaces", "volume", "keyboard", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock"]
    function barWidgetEnabled(id) { return barWidgets.indexOf(id) >= 0; }
    function resolvedBarLogoUrl() {
        var p = String(barCustomLogoPath || "").trim();
        if (p === "") return "";
        if (p.indexOf("://") >= 0) return p;
        var home = Quickshell.env("HOME") || "";
        if (p === "~") p = home;
        else if (p.indexOf("~/") === 0) p = home + p.substring(1);
        else if (p.charAt(0) !== "/") p = home + "/" + p;
        return FileUrl.fromPath(p);
    }
    readonly property string barCustomLogoUrl: resolvedBarLogoUrl()
    function setBarWidget(id, enabled) {
        var next = [];
        for (var i = 0; i < barWidgets.length; i++) if (barWidgets[i] !== id) next.push(barWidgets[i]);
        if (enabled) next.push(id);
        barWidgets = next;
    }
    readonly property var accentChoices: [
        { name: "Blue", c: "#0a84ff" }, { name: "Purple", c: "#bf5af2" }, { name: "Pink", c: "#ff375f" },
        { name: "Red", c: "#ff453a" }, { name: "Orange", c: "#ff9f0a" }, { name: "Yellow", c: "#ffd60a" },
        { name: "Green", c: "#30d158" }, { name: "Graphite", c: "#8e8e93" }
    ]

    // ═════════════ CONTROL CENTER LAYOUT ═════════════
    // The Control Center is a 4-column grid. Every control has a size in grid cells; the enabled ones are packed
    // first-fit in the order of `ccControls`, so dragging a control onto another one simply reorders the list.
    // w / h = the default size in grid cells; `sizes` = every size the corner knob can pick (the 1x1 circle, the 2x1 pill, the 2x2 big square).
    readonly property var ccBtnSizes: [[1, 1], [2, 1], [2, 2]]
    readonly property var ccCatalog: [
        { id: "wifi",       label: I18n.tr("Wi-Fi"),         glyph: "wifi",       w: 2, h: 1, sizes: ccBtnSizes },
        { id: "bluetooth",  label: I18n.tr("Bluetooth"),     glyph: "bluetooth",  w: 2, h: 1, sizes: ccBtnSizes },
        { id: "airplane",   label: I18n.tr("Airplane Mode"), glyph: "airplane",   w: 1, h: 1, sizes: ccBtnSizes },
        { id: "focus",      label: I18n.tr("Focus"),         glyph: "moon",       w: 2, h: 1, sizes: ccBtnSizes },
        { id: "nightshift", label: I18n.tr("Night Shift"),   glyph: "nightshift", w: 1, h: 1, sizes: ccBtnSizes },
        { id: "keepawake",  label: I18n.tr("Keep Awake"),    glyph: "coffee",     w: 1, h: 1, sizes: ccBtnSizes },
        { id: "gaming",     label: I18n.tr("Game Mode"),     glyph: "gamepad",    w: 2, h: 1, sizes: ccBtnSizes },
        { id: "tv",         label: I18n.tr("TV Mode"),       glyph: "tv",         w: 2, h: 1, sizes: ccBtnSizes },
        { id: "record",     label: I18n.tr("Screen Recording"), glyph: "record",  w: 2, h: 1, sizes: ccBtnSizes },
        { id: "nowplaying", label: I18n.tr("Now Playing"),   glyph: "note",       w: 2, h: 2, sizes: [[2, 2], [4, 1], [4, 2]] },
        { id: "display",    label: I18n.tr("Display"),       glyph: "sun",        w: 4, h: 1, sizes: [[4, 1]] },
        { id: "sound",      label: I18n.tr("Sound"),         glyph: "speaker",    w: 4, h: 1, sizes: [[4, 1]] },
        { id: "kbbacklight", label: I18n.tr("Keyboard Brightness"), glyph: "kblight", w: 4, h: 1, sizes: [[4, 1]] },
        { id: "mirroring",  label: I18n.tr("Screen Mirroring"), glyph: "mirror",  w: 2, h: 1, sizes: ccBtnSizes },
        { id: "airdrop",    label: I18n.tr("AirDrop"),       glyph: "airdrop",    w: 1, h: 1, sizes: ccBtnSizes },
        { id: "stagemanager", label: I18n.tr("Stage Manager"), glyph: "stage",    w: 1, h: 1, sizes: ccBtnSizes }
    ]
    readonly property var ccDefault: ["wifi", "nowplaying", "bluetooth", "airplane", "focus", "record", "nightshift", "keepawake", "tv", "display", "sound"]
    // the control's definition with the size picked for it (the default when none is saved, or when the saved one isn't allowed any more)
    function ccDef(id) {
        for (var i = 0; i < ccCatalog.length; i++) {
            var b = ccCatalog[i];
            if (b.id !== id) continue;
            var w = b.w, h = b.h;
            for (var k = 0; k < ccSizes.length; k++) {
                var pp = String(ccSizes[k]).split(":");
                if (pp.length !== 3 || pp[0] !== id) continue;
                var sw = parseInt(pp[1]), sh = parseInt(pp[2]);
                for (var j = 0; j < b.sizes.length; j++) if (b.sizes[j][0] === sw && b.sizes[j][1] === sh) { w = sw; h = sh; }
            }
            return { id: b.id, label: b.label, glyph: b.glyph, w: w, h: h, sizes: b.sizes };
        }
        return null;
    }
    // `extra`: spare empty rows below the last control (edit mode), so a control can be dragged into free space
    function ccLayout(ids, extra, posList) {
        var cols = 4, occ = {}, out = [], seen = {}, rows = 0, posOf = {};
        var pl = posList || ccPos;
        for (var pi = 0; pi < pl.length; pi++) {
            var pp = String(pl[pi]).split(":");
            if (pp.length === 3) posOf[pp[0]] = { col: parseInt(pp[1]), row: parseInt(pp[2]) };
        }
        function isFree(r, c, w, h) {
            for (var y = r; y < r + h; y++) for (var x = c; x < c + w; x++) if (occ[y * 4096 + x]) return false;
            return true;
        }
        function mark(r, c, w, h) {
            for (var y = r; y < r + h; y++) for (var x = c; x < c + w; x++) occ[y * 4096 + x] = true;
        }
        function put(d, r, c) {
            mark(r, c, d.w, d.h);
            out.push({ id: d.id, col: c, row: r, w: d.w, h: d.h });
            rows = Math.max(rows, r + d.h);
        }
        var rest = [];
        // 1st pass: controls that have a saved place keep it (nothing moves to close a gap)
        for (var i = 0; i < ids.length; i++) {
            var d = ccDef(ids[i]);
            if (!d || seen[d.id]) continue;
            seen[d.id] = true;
            var ps = posOf[d.id];
            if (ps && !isNaN(ps.col) && !isNaN(ps.row) && ps.col >= 0 && ps.row >= 0 && ps.col + d.w <= cols && ps.row + d.h <= ccMaxRows && isFree(ps.row, ps.col, d.w, d.h)) put(d, ps.row, ps.col);
            else rest.push(d);
        }
        // 2nd pass: the others (new, or never placed) go to the first free spot within ccMaxRows
        for (var j = 0; j < rest.length; j++) {
            var placed = false;
            for (var r = 0; !placed && r + rest[j].h <= ccMaxRows; r++) {
                for (var c = 0; c + rest[j].w <= cols; c++) {
                    if (isFree(r, c, rest[j].w, rest[j].h)) { put(rest[j], r, c); placed = true; break; }
                }
            }
        }
        var gridRows = Math.min(ccMaxRows, rows + Math.max(0, extra || 0));   // never more than ccMaxRows tall
        // pixel layout: tiles sit ccGap apart; the two slider tiles (Display, Sound) keep the wider ccSliderGap around them
        var sliderRow = [], ys = [];
        for (var k = 0; k < out.length; k++) {
            if (out[k].id === "display" || out[k].id === "sound" || out[k].id === "kbbacklight")
                for (var rr = out[k].row; rr < out[k].row + out[k].h; rr++) sliderRow[rr] = true;
        }
        for (var r2 = 0; r2 < gridRows; r2++)
            ys[r2] = r2 === 0 ? 0 : ys[r2 - 1] + ccCellH + ((sliderRow[r2] || sliderRow[r2 - 1]) ? ccSliderGap : ccGap);
        for (var m = 0; m < out.length; m++) {
            out[m].y = ys[out[m].row];
            out[m].hpx = ys[out[m].row + out[m].h - 1] + ccCellH - ys[out[m].row];
        }
        var free = [];
        if (extra > 0)
            for (var fr = 0; fr < gridRows; fr++)
                for (var fc = 0; fc < cols; fc++) if (!occ[fr * 4096 + fc]) free.push({ col: fc, row: fr, y: ys[fr] });
        return { items: out, rows: rows, gridRows: gridRows, ys: ys, free: free, total: gridRows > 0 ? ys[gridRows - 1] + ccCellH : 0 };
    }
    readonly property real ccCellH: 66
    readonly property int ccMaxRows: 8             // the Control Center grid is at most 8 rows tall
    readonly property real ccGap: 6
    readonly property real ccSliderGap: 10
    readonly property var ccPlan: ccLayout(ccControls, ccEditing ? 2 : 0)
    // remember where every control is now (optionally leaving one out, and/or putting one somewhere else)
    function ccFreeze(plan, skipId, moveId, mc, mr) {
        var o = [];
        for (var i = 0; i < plan.items.length; i++) {
            var it = plan.items[i];
            if (it.id === skipId) continue;
            o.push(it.id + ":" + (it.id === moveId ? mc : it.col) + ":" + (it.id === moveId ? mr : it.row));
        }
        return o;
    }
    // Edit Controls → "Suggested": the n controls not on the grid yet, most used first. A feature that is on or present right now
    // (Game Mode running, a keyboard backlight, …) gets `boost` on top; ties keep the catalog order.
    function ccSuggest(catalog, placed, usage, boost, n) {
        var c = [];
        for (var i = 0; i < catalog.length; i++) {
            var id = catalog[i].id;
            if (placed.indexOf(id) >= 0) continue;
            c.push({ id: id, i: i, score: (Number(usage[id]) || 0) + (Number(boost[id]) || 0) });
        }
        c.sort(function (a, b) { return b.score - a.score || a.i - b.i; });
        return c.slice(0, n).map(function (x) { return x.id; });
    }
    readonly property var ccBoost: ({ kbbacklight: kbBrightAvailable ? 3 : 0, mirroring: iphoneMirroring ? 3 : 0,
                                      gaming: (gamingMode || gamingAutoActive) ? 3 : 0, tv: tvMode ? 3 : 0, record: recording ? 3 : 0,
                                      keepawake: keepAwake ? 3 : 0, nightshift: nightOn ? 3 : 0,
                                      stagemanager: stageManagerOn ? 3 : 0 })
    readonly property var ccSuggested: ccSuggest(ccCatalog, ccControls, ccUsage, ccBoost, 4)
    function ccNoteUse(id) {
        var u = {};
        for (var k in ccUsage) u[k] = ccUsage[k];
        u[id] = (u[id] || 0) + 1;
        ccUsage = u;
    }
    // a feature switched on from somewhere else (menu, shortcut, auto mode) counts for its control while that control is not placed
    Connections {
        target: root
        function onNightOnChanged() { root.ccNoteOutside("nightshift", root.nightOn); }
        function onKeepAwakeChanged() { root.ccNoteOutside("keepawake", root.keepAwake); }
        function onGamingModeChanged() { root.ccNoteOutside("gaming", root.gamingMode); }
        function onTvModeChanged() { root.ccNoteOutside("tv", root.tvMode); }
        function onRecordingChanged() { root.ccNoteOutside("record", root.recording); }
        function onStageManagerOnChanged() { root.ccNoteOutside("stagemanager", root.stageManagerOn); }
    }
    readonly property bool stageManagerOn: !!(hub && hub.wm && hub.wm.stageManager)
    function toggleStageManager() { if (hub && hub.wm) hub.wm.stageManager = !hub.wm.stageManager; }
    function tvDock() { return hub && hub.dock ? hub.dock : null; }
    function setTvMode(on) {
        on = !!on;
        if (on === tvMode) return;
        var patch;
        if (on) {
            var d = tvDock();
            patch = TvMode.enter(tvModeSavedDesktop, {
                barHeight: barHeight, uiScaleAuto: uiScaleAuto, uiScaleManual: uiScaleManual,
                dockIconSize: d ? d.iconSize : 52
            }, tvModeScale, tvModeDockIconSize);
        } else {
            patch = TvMode.exit(tvModeSavedDesktop);
        }
        tvModeSavedDesktop = patch.tvModeSavedDesktop;
        if (patch.uiScaleAuto !== undefined) uiScaleAuto = patch.uiScaleAuto;
        if (patch.uiScaleManual !== undefined) uiScaleManual = patch.uiScaleManual;
        if (patch.barHeight !== undefined) barHeight = patch.barHeight;
        if (patch.dockIconSize !== undefined) { var dd = tvDock(); if (dd) dd.iconSize = patch.dockIconSize; }
        tvMode = patch.tvMode;
        var hook = on ? tvModeOnCmd : tvModeOffCmd;
        if (hook) sh(hook);
    }
    function toggleTvMode() { setTvMode(!tvMode); }
    function ensureTvModeDock() {
        if (!settingsReady || !tvMode) return;
        var d = tvDock();
        if (!d) { tvDockEnsure.restart(); return; }
        if (d.settingsReady === false) { tvDockEnsure.restart(); return; }
        if (d.iconSize !== tvModeDockIconSize) d.iconSize = tvModeDockIconSize;
    }
    Timer { id: tvDockEnsure; interval: 150; repeat: false; onTriggered: root.ensureTvModeDock() }
    onTvModeScaleChanged: if (settingsReady && tvMode) uiScaleManual = TvMode.clampTvScale(tvModeScale);
    onTvModeDockIconSizeChanged: if (settingsReady && tvMode) { var d = tvDock(); if (d) d.iconSize = TvMode.clampTvDockIconSize(tvModeDockIconSize); }
    function ccNoteOutside(id, on) { if (on && settingsReady && ccControls.indexOf(id) < 0) ccNoteUse(id); }
    function ccCanAdd(id) {
        if (ccControls.indexOf(id) >= 0) return false;
        var frozen = ccFreeze(ccLayout(ccControls, 0));
        return ccLayout(ccControls.concat([id]), 0, frozen).rows <= ccMaxRows;
    }
    function ccAdd(id) {
        if (ccControls.indexOf(id) >= 0) return;
        if (!ccCanAdd(id)) return;                      // no room left within ccMaxRows rows
        ccControls = ccControls.concat([id]);
        ccPos = ccFreeze(ccLayout(ccControls, 0));       // the new one took the first free spot; everything keeps its place
    }
    // removing a control leaves its cells empty: the others stay exactly where they are
    function ccRemove(id) {
        ccPos = ccFreeze(ccLayout(ccControls, 0), id);
        ccControls = ccControls.filter(function (x) { return x !== id; });
    }
    // the free spot nearest to where the control's top-left corner was let go (tx, ty in grid pixels), or null
    function ccSnap(id, tx, ty, cw) {
        var plan = ccPlan, d = ccDef(id);
        if (!d) return null;
        var best = null, bd = 1e18;
        for (var r = 0; r + d.h <= plan.gridRows; r++) {
            for (var c = 0; c + d.w <= 4; c++) {
                var ok = true;
                for (var i = 0; i < plan.items.length && ok; i++) {
                    var o = plan.items[i];
                    if (o.id === id) continue;
                    if (c < o.col + o.w && c + d.w > o.col && r < o.row + o.h && r + d.h > o.row) ok = false;
                }
                if (!ok) continue;
                var x = c * (cw + ccGap), y = plan.ys[r];
                var dd = (x - tx) * (x - tx) + (y - ty) * (y - ty);
                if (dd < bd) {
                    bd = dd;
                    best = { col: c, row: r, x: x, y: y, w: d.w * cw + (d.w - 1) * ccGap, h: plan.ys[r + d.h - 1] + ccCellH - y };
                }
            }
        }
        return best;
    }
    function ccMove(id, snap) {
        if (!snap) return;
        ccPos = ccFreeze(ccPlan, "", id, snap.col, snap.row);
    }
    // Resize with the corner knob: the control keeps its top-left cell and only takes a size that is free there (inside the
    // 4 columns / ccMaxRows rows, not on top of another control). `wantCols` / `wantRows` = where the pointer is, in cells; the
    // nearest allowed size wins.
    function ccFitsSize(id, w, h) {
        var plan = ccLayout(ccControls, 0), me = null;
        for (var i = 0; i < plan.items.length; i++) if (plan.items[i].id === id) me = plan.items[i];
        if (!me || me.col + w > 4 || me.row + h > ccMaxRows) return false;
        for (var j = 0; j < plan.items.length; j++) {
            var o = plan.items[j];
            if (o.id === id) continue;
            if (me.col < o.col + o.w && me.col + w > o.col && me.row < o.row + o.h && me.row + h > o.row) return false;
        }
        return true;
    }
    function ccSizeForDrag(id, wantCols, wantRows) {
        var d = ccDef(id);
        if (!d) return null;
        var best = [d.w, d.h], bd = 1e18;
        for (var i = 0; i < d.sizes.length; i++) {
            var sz = d.sizes[i];
            if (!(sz[0] === d.w && sz[1] === d.h) && !ccFitsSize(id, sz[0], sz[1])) continue;
            var dd = (sz[0] - wantCols) * (sz[0] - wantCols) + (sz[1] - wantRows) * (sz[1] - wantRows);
            if (dd < bd) { bd = dd; best = sz; }
        }
        return best;
    }
    function ccResize(id, w, h) {
        var d = ccDef(id);
        if (!d || (d.w === w && d.h === h) || !ccFitsSize(id, w, h)) return;
        var frozen = ccFreeze(ccLayout(ccControls, 0));          // everything keeps its cell; only this one changes size
        var next = [];
        for (var i = 0; i < ccSizes.length; i++) if (String(ccSizes[i]).split(":")[0] !== id) next.push(ccSizes[i]);
        next.push(id + ":" + w + ":" + h);
        ccPos = frozen;
        ccSizes = next;
    }

    readonly property string configDir: Quickshell.env("HOME") + "/.config/macbar"
    readonly property string dockConfigDir: Quickshell.env("HOME") + "/.config/macdock"
    readonly property int popRoom: 900
    // Viewport fit for panel content that is scaled by barPopupScale: the smallest screen and the popup layer's height
    // both bound the effective scale, so doubled UI (TV mode) never pushes a panel past the bottom or side edge.
    function fitPopupScale(w, h, top, cap) {
        var sc = Quickshell.screens, sw = 1920, sh = 1080;
        if (sc && sc.length > 0) {
            var s = sc[0];
            for (var i = 1; i < sc.length; i++) if (sc[i].width * sc[i].height < s.width * s.height) s = sc[i];
            if (s.width > 0 && s.height > 0) { sw = s.width; sh = s.height; }
        }
        sh = Math.min(sh, barH + popRoom);
        return TvMode.fitPopupScale(cap !== undefined ? cap : barPopupScale, w, h, top, sw, sh);
    }

    function sh(cmd) { Quickshell.execDetached(["sh", "-c", cmd]); }
    // Log out of Hyprland. 0.55+ (Lua) takes a Lua expression; UWSM sessions are stopped through uwsm so the session ends cleanly.
    // Lock Screen: starts MacLock via IPC helper; does nothing if already locked
    function lockScreen() {
        sh('sh ~/.config/quickshell/MacLock/lock-via-ipc.sh');
    }
    function sleepMachine() {
        // fail closed: never suspend with the session open (lock helper exits non-zero when the lock did not engage)
        sh('if sh ~/.config/quickshell/MacLock/lock-via-ipc.sh; then sleep 0.5; systemctl suspend; '
           + 'else notify-send -a MacShell "Sleep aborted" "The screen could not be locked."; fi');
    }
    function logOut() {
        sh('if command -v uwsm >/dev/null 2>&1 && uwsm check is-active >/dev/null 2>&1; then uwsm stop; '
           + 'else hyprctl dispatch "hl.dsp.exit()" || hyprctl dispatch exit; fi');
    }

    // ═════════════ PALETTE ═════════════
    // Auto contrast: see "AUTO CONTRAST" above. panelTone: what is behind the open panel (1 bright, -1 dark, 0 not measured).
    property bool autoContrast: true
    property int panelTone: 0
    // System look (Settings → Appearance: Light / Dark / Auto): every panel follows it, like a normal OS, the Control Center
    // included (ccDark / ccPal are now just aliases of it, no longer measured from what is behind the panel).
    readonly property bool effDark: panelDarkMode      // every panel palette (pal) follows the measured light / dark panel look
    property real dk: effDark ? 1 : 0
    Behavior on dk { NumberAnimation { duration: 360; easing.type: Easing.OutCubic } }
    function mixc(l, d) { return Qt.rgba(l.r + (d.r - l.r) * dk, l.g + (d.g - l.g) * dk, l.b + (d.b - l.b) * dk, l.a + (d.a - l.a) * dk); }
    // ── Dynamic text colour (top bar, menus / popovers, Spotlight) ──
    // The bar is clear glass over the wallpaper and the windows, so its text follows what is measured BEHIND it (barTone) and flips
    // light/dark by itself. Menus and Spotlight keep their glass tint but flip their text when the measured backdrop would make the
    // normal colour unreadable (panelTone). Colours cross-fade (ptk / btk: 1 = white text, 0 = dark text).
    property int barTone: 0                   // measured behind the bar strip: 1 bright, -1 dark, 0 not measured yet
    // The top bar is always dark: white text / glyphs and a dark shade, in Light mode too (no light bar, no measuring behind it).
    readonly property bool barTextDark: false
    property real btk: barTextDark ? 0 : 1
    Behavior on btk { NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
    function mixb(l, d) { return Qt.rgba(l.r + (d.r - l.r) * btk, l.g + (d.g - l.g) * btk, l.b + (d.b - l.b) * btk, l.a + (d.a - l.a) * btk); }
    readonly property bool panelTextDark: !panelTextWhite
    property real ptk: panelTextDark ? 0 : 1
    Behavior on ptk { NumberAnimation { duration: 320; easing.type: Easing.OutCubic } }
    function mixp(l, d) { return Qt.rgba(l.r + (d.r - l.r) * ptk, l.g + (d.g - l.g) * ptk, l.b + (d.b - l.b) * ptk, l.a + (d.a - l.a) * ptk); }
    // Control Center: light or dark with the panels (what is behind it)
    // The Control Center no longer switches between light and dark: it always keeps the same natural (dark glass) look.
    readonly property bool ccDark: true
    property real ccDk: ccDark ? 1 : 0
    Behavior on ccDk { NumberAnimation { duration: 360; easing.type: Easing.OutCubic } }
    function ccMix(l, d) { return Qt.rgba(l.r + (d.r - l.r) * ccDk, l.g + (d.g - l.g) * ccDk, l.b + (d.b - l.b) * ccDk, l.a + (d.a - l.a) * ccDk); }

    // Appearance: light / dark / auto. darkMode is the resolved look; the Dock window is kept in step.
    function autoIsDark() { var h = new Date().getHours(); return h < 7 || h >= 19; }
    function setAppearance(mode) {
        if (["light", "dark", "auto"].indexOf(mode) < 0) return;
        appearanceMode = mode;
        darkMode = mode === "auto" ? autoIsDark() : mode === "dark";
        try { if (hub && hub.dock) { hub.dock.appearanceMode = mode; hub.dock.darkMode = darkMode; } } catch (e) {}
        try { if (hub && hub.about) { hub.about.darkMode = darkMode; } } catch (e2) {}
        Quickshell.execDetached(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", darkMode ? "prefer-dark" : "prefer-light"]);
    }
    Timer {
        interval: 60000; repeat: true; triggeredOnStart: true
        running: root.appearanceMode === "auto"
        onTriggered: { var d = root.autoIsDark(); if (d !== root.darkMode) root.setAppearance("auto"); }
    }
    function applyExternalScheme(s) {
        if (root.appearanceMode !== "auto") return;
        if (s.indexOf("prefer-light") >= 0 && root.darkMode) {
            root.darkMode = false;
            try { if (hub && hub.dock) hub.dock.darkMode = false; } catch (e) {}
            try { if (hub && hub.about) hub.about.darkMode = false; } catch (e2) {}
        } else if (s.indexOf("prefer-dark") >= 0 && !root.darkMode) {
            root.darkMode = true;
            try { if (hub && hub.dock) hub.dock.darkMode = true; } catch (e) {}
            try { if (hub && hub.about) hub.about.darkMode = true; } catch (e2) {}
        }
    }
    Process {
        id: gsettingsSchemeProc
        command: ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"]
        running: root.appearanceMode === "auto"
        stdout: StdioCollector {
            onStreamFinished: root.applyExternalScheme(text.trim())
        }
    }
    Process {
        id: gsettingsMonitorProc
        command: ["gsettings", "monitor", "org.gnome.desktop.interface", "color-scheme"]
        running: gsettingsMonitorRetry.active && gsettingsMonitorRetry.wanted
        stdout: SplitParser {
            onRead: line => root.applyExternalScheme(String(line || "").trim())
        }
        onExited: gsettingsMonitorRetry.exited()
    }
    WatcherRetry { id: gsettingsMonitorRetry; active: root.appearanceMode === "auto" && !root.gaming }
    QtObject {
        id: bpal
        readonly property bool dark: !root.barTextDark
        readonly property string fam: root.fontFamily
        readonly property color accent: root.accent
        readonly property color fg: root.mixb(Qt.color("#1D1D1F"), Qt.color("#FFFFFF"))
        readonly property color fg2: root.increaseContrast ? fg : root.mixb(Qt.rgba(0, 0, 0, 0.55), Qt.rgba(1, 1, 1, 0.62))
        readonly property color fg3: root.mixb(Qt.rgba(0, 0, 0, 0.32), Qt.rgba(1, 1, 1, 0.34))
        readonly property color tile: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(1, 1, 1, 0.42)
        readonly property color tileBorder: dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.70)
        readonly property color btnOff: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.10)
        readonly property color btnHover: dark ? Qt.rgba(1, 1, 1, 0.30) : Qt.rgba(0, 0, 0, 0.16)
        readonly property color hover: root.mixb(Qt.rgba(0, 0, 0, 0.09), Qt.rgba(1, 1, 1, 0.14))
        readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
        readonly property color track: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.12)
        readonly property color content: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color cardBorder: dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.08)
        readonly property color switchOff: dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.16)
    }
    QtObject {
        id: panelPal
        readonly property bool dark: root.panelDarkMode
        readonly property string fam: root.fontFamily
        readonly property color accent: root.accent
        readonly property color fg: root.mixp(Qt.color("#1D1D1F"), Qt.color("#FFFFFF"))
        readonly property color fg2: root.increaseContrast ? fg : root.mixp(Qt.rgba(0, 0, 0, 0.55), Qt.rgba(1, 1, 1, 0.62))
        readonly property color fg3: root.mixp(Qt.rgba(0, 0, 0, 0.32), Qt.rgba(1, 1, 1, 0.34))
        readonly property color tile: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(1, 1, 1, 0.42)
        readonly property color tileBorder: dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.70)
        readonly property color btnOff: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.10)
        readonly property color btnHover: dark ? Qt.rgba(1, 1, 1, 0.30) : Qt.rgba(0, 0, 0, 0.16)
        readonly property color hover: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.09)
        readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
        readonly property color track: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.12)
        readonly property color content: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color cardBorder: dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.08)
        readonly property color switchOff: dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.16)
    }
    QtObject {
        id: pal
        readonly property bool dark: root.effDark
        readonly property string fam: root.fontFamily
        readonly property color accent: root.accent
        readonly property color fg: root.mixp(Qt.color("#1D1D1F"), Qt.color("#FFFFFF"))
        readonly property color fg2: root.increaseContrast ? fg : root.mixp(Qt.rgba(0, 0, 0, 0.55), Qt.rgba(1, 1, 1, 0.62))
        readonly property color fg3: root.mixp(Qt.rgba(0, 0, 0, 0.32), Qt.rgba(1, 1, 1, 0.34))
        readonly property color tile: root.mixc(Qt.rgba(1, 1, 1, 0.42), Qt.rgba(1, 1, 1, 0.10))
        readonly property color tileBorder: root.mixc(Qt.rgba(1, 1, 1, 0.70), Qt.rgba(1, 1, 1, 0.16))
        readonly property color btnOff: root.mixc(Qt.rgba(0, 0, 0, 0.10), Qt.rgba(1, 1, 1, 0.20))
        readonly property color btnHover: root.mixc(Qt.rgba(0, 0, 0, 0.16), Qt.rgba(1, 1, 1, 0.30))
        readonly property color hover: root.mixc(Qt.rgba(0, 0, 0, 0.09), Qt.rgba(1, 1, 1, 0.14))
        readonly property color sep: root.mixc(Qt.rgba(0, 0, 0, 0.12), Qt.rgba(1, 1, 1, 0.14))
        readonly property color track: root.mixc(Qt.rgba(0, 0, 0, 0.12), Qt.rgba(1, 1, 1, 0.20))
        readonly property color content: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color cardBorder: root.mixc(Qt.rgba(0, 0, 0, 0.08), Qt.rgba(1, 1, 1, 0.07))
        readonly property color switchOff: root.mixc(Qt.rgba(0, 0, 0, 0.16), Qt.rgba(1, 1, 1, 0.22))
    }
    QtObject {
        id: ccPal
        readonly property bool dark: root.ccDark
        // the Control Center follows the selected UI font like everything else (Open Runde by default), but ALL of its text
        // (titles, subtitles, "Now Playing", the Wi-Fi / Bluetooth pages, Edit Controls) uses the Semibold face of Open Runde.
        // Another selected font (Noto Sans, System) keeps its own family.
        readonly property string fam: root.boldFontFamily      // same as the top-bar clock: always the Semibold face
        readonly property color accent: root.accent
        readonly property color fg: root.mixp(Qt.color("#1D1D1F"), Qt.color("#FFFFFF"))
        readonly property color fg2: root.increaseContrast ? fg : root.mixp(Qt.rgba(0, 0, 0, 0.55), Qt.rgba(1, 1, 1, 0.62))
        readonly property color fg3: root.mixp(Qt.rgba(0, 0, 0, 0.32), Qt.rgba(1, 1, 1, 0.34))
        readonly property color tile: root.ccMix(Qt.rgba(1, 1, 1, 0.42), Qt.rgba(1, 1, 1, 0.10))
        readonly property color tileBorder: root.ccMix(Qt.rgba(1, 1, 1, 0.70), Qt.rgba(1, 1, 1, 0.16))
        readonly property color btnOff: root.ccMix(Qt.rgba(0, 0, 0, 0.10), Qt.rgba(1, 1, 1, 0.20))
        readonly property color btnHover: root.ccMix(Qt.rgba(0, 0, 0, 0.16), Qt.rgba(1, 1, 1, 0.30))
        readonly property color hover: root.ccMix(Qt.rgba(0, 0, 0, 0.09), Qt.rgba(1, 1, 1, 0.14))
        readonly property color sep: root.ccMix(Qt.rgba(0, 0, 0, 0.12), Qt.rgba(1, 1, 1, 0.14))
        readonly property color track: root.ccMix(Qt.rgba(0, 0, 0, 0.12), Qt.rgba(1, 1, 1, 0.20))
        readonly property color content: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color cardBorder: root.ccMix(Qt.rgba(0, 0, 0, 0.08), Qt.rgba(1, 1, 1, 0.07))
        readonly property color switchOff: root.ccMix(Qt.rgba(0, 0, 0, 0.16), Qt.rgba(1, 1, 1, 0.22))
    }

    // ═════════════ REUSABLE COMPONENTS ═════════════
    // (inline components don't see ids of this file, so everything arrives through properties / `t` = palette)

    // Hand-drawn monochrome glyphs on an 18×18 grid (no icon theme needed)

    // Liquid Glass slab (liquidglass.frag) or a flat translucent fallback
    // Spotlight chip (macOS 27 scope / category chips): 28 px glass pill, accent when active
    // horizontally scrolling row of SpChips; keeps the active chip in view when the keyboard moves it

    // Glass context for a bar popover, built the way the Control Center builds its own (blurred copy of the backdrop around the
    // popover + a GlassCtx), so the popover's background is drawn by the same GGlass / CornerBorder as the Control Center pages.

    // Control Center tile: its own Liquid Glass slab (children are laid on top of it)

    // A normal Control Center button. It has three sizes, picked with the corner knob in Edit Controls:
    //   small (1x1)  just the round icon, the whole tile turns white when it is on
    //   wide  (2x1)  icon on the left, name + state next to it
    //   big   (2x2)  icon top-left, name + state at the bottom-left (the macOS "Start Screen Saver" look)
    // hasArrow (Wi-Fi, Bluetooth): a small arrow fades in at the right edge while the pointer is over the tile; clicking it
    // opens the page (arrowClicked), clicking anywhere else toggles (clicked).

    // small glass pill button ("Edit Controls", "Done", "Reset")

    // round glyph button: Liquid Glass disc, accent-coloured glass when "on"

    // thin-line slider: icon at each end, slim rounded track between them

    // one device row of the sound popover: round icon (accent when it is the active device), name, optional second line

    // ── notification card contents (used by the popups and by the notification centre) ──

    // ── settings window pieces ──
    // same slider as the Control Center (see GlassSlider.qml)

    // ═════════════ STATE & DATA SOURCES ═════════════
    // seconds only when the clock shows them or blinks its separators (digital style)
    SystemClock { id: clock; precision: (root.showSeconds || (root.clockFlashSep && root.clockStyle !== "analog")) ? SystemClock.Seconds : SystemClock.Minutes }
    // Clock Options → "Announce the time": once per due minute, through speech-dispatcher when it is installed
    property string clockSaidAt: ""
    Connections {
        target: clock
        enabled: root.clockAnnounce !== "off"
        function onDateChanged() {
            var d = clock.date, key = d.getHours() + ":" + d.getMinutes();
            if (!MenuBar.clockAnnounceDue(root.clockAnnounce, d.getMinutes()) || key === root.clockSaidAt) return;
            root.clockSaidAt = key;
            var said = I18n.tr("It's %1").arg(Qt.formatTime(d, root.use24h ? "HH:mm" : "h:mm AP"));
            Quickshell.execDetached(["sh", "-c", "command -v spd-say >/dev/null 2>&1 && exec spd-say -- \"$1\"", "sh", said]);
        }
    }
    readonly property bool clockSepHidden: clockFlashSep && clockStyle !== "analog" && clock.date.getSeconds() % 2 === 1

    readonly property string clockText: {
        var d = clock.date;
        var tf = root.use24h ? (root.showSeconds ? "HH:mm:ss" : "HH:mm") : (root.showSeconds ? "h:mm:ss AP" : "h:mm AP");
        var t = Qt.formatDateTime(d, tf);
        return root.showDate ? I18n.locale().toString(d, "ddd d MMM") + "  " + t : t;
    }

    // active app
    function lookup(appId) {
        if (!appId) return null;
        var e = DesktopEntries.byId(appId);
        if (!e && DesktopEntries.heuristicLookup) e = DesktopEntries.heuristicLookup(appId);
        return e;
    }
    readonly property var activeTl: ToplevelManager.activeToplevel
    readonly property string activeAppId: activeTl ? (activeTl.appId || "") : ""
    readonly property string appName: {
        if (activeAppId === "") return I18n.tr("Desktop");
        // MacShell's own windows (all "org.quickshell")
        if (activeAppId === "org.quickshell") return (activeTl.title === "Clock" || activeTl.title === "App Store") ? I18n.tr(activeTl.title)
                                                     : (activeTl.title === "macshell Settings" ? I18n.tr("System Settings") : "MacShell");
        var e = lookup(activeAppId);
        return e ? e.name : activeAppId;
    }
    // Hyprland's view of the focused window (floating / fullscreen / pinned / pid ...), refreshed when a menu opens and on
    // focus changes. Read from Quickshell's Hyprland IPC (refreshToplevels over the socket, then the focused window's
    // lastIpcObject) like the Game Mode probe; hyprctl is forked only while the IPC data cannot answer (PERF-008).
    property var activeWin: null
    function refreshActive() { try { Hyprland.refreshToplevels(); } catch (err) { } awRead.restart(); }
    Timer { id: awRead; interval: 40; onTriggered: root.readActive() }
    function readActive() {
        var w = null;
        try { w = MenuBar.ipcActiveWindow(Hyprland.toplevels.values, root.gameActiveAddr); } catch (err) { w = null; }
        if (w === null) { if (!awProc.running) awProc.running = true; return; }
        root.activeWin = w.address ? w : null;
        root.queryAppMenu();
    }
    onActiveTlChanged: { refreshActive(); swTrack(); if (activeAppId) clearNotifAppBadge(activeAppId); }      // swTrack = window-switcher recent-app order
    Process {
        id: awProc
        command: ["hyprctl", "-j", "activewindow"]
        stdout: StdioCollector {
            onStreamFinished: {
                var o = null;
                try { o = JSON.parse(text); } catch (err) { o = null; }
                root.activeWin = (o && o.address) ? o : null;
                root.queryAppMenu();
            }
        }
    }
    // ═════════════ REAL GLOBAL MENU (DBusMenu / com.canonical.AppMenu.Registrar) ═════════════
    readonly property string appMenuScript: decodeURIComponent(String(Qt.resolvedUrl("assets/appmenu-bridge.py")).replace(/^file:\/\//, ""))
    property bool dbusMenuRegistrar: false
    property string dbusMenuService: ""
    property string dbusMenuPath: ""
    property int dbusMenuPid: 0
    property var dbusMenus: []
    property int dbusMenuTick: 0
    // BUG-189: the bridge announces a live change of the shown menu (LayoutUpdated / ItemsPropertiesUpdated) before the
    // refreshed "menu"; only such a refresh of the same menu keeps the open submenu chain (a focus change still resets it).
    property bool dbusMenuLiveUpdate: false
    property bool dbusMenuKeepStack: false
    Process {
        id: appMenuBridge
        command: ["python3", "-B", root.appMenuScript, "watch"]
        running: appMenuBridgeRetry.active && appMenuBridgeRetry.wanted
        stdinEnabled: true
        stdout: SplitParser {
            onRead: line => {
                var s = String(line || "").trim();
                if (!s) return;
                try {
                    var msg = JSON.parse(s);
                    if (msg.type === "ready") {
                        root.dbusMenuRegistrar = !!msg.registrar;
                        root.queryAppMenu();
                    } else if (msg.type === "changed") {
                        root.queryAppMenu();
                    } else if (msg.type === "layoutUpdated" || msg.type === "itemsUpdated") {
                        if (String(msg.service || "") === root.dbusMenuService && String(msg.path || "") === root.dbusMenuPath) root.dbusMenuLiveUpdate = true;
                    } else if (msg.type === "menu") {
                        var wantPid = root.activeWin && root.activeWin.pid ? Number(root.activeWin.pid) : 0;
                        if (wantPid === 0 || Number(msg.pid) === wantPid) {
                            root.dbusMenuKeepStack = root.dbusMenuLiveUpdate && String(msg.service || "") === root.dbusMenuService && String(msg.path || "") === root.dbusMenuPath;
                            root.dbusMenuLiveUpdate = false;
                            root.dbusMenuService = String(msg.service || "");
                            root.dbusMenuPath = String(msg.path || "");
                            root.dbusMenuPid = Number(msg.pid || 0);
                            root.dbusMenus = Array.isArray(msg.menus) ? msg.menus : [];
                            root.dbusMenuTick++;
                        }
                    }
                } catch (err) { }
            }
        }
        onRunningChanged: {
            if (!running) {
                root.dbusMenuRegistrar = false;
                root.dbusMenuService = "";
                root.dbusMenuPath = "";
                root.dbusMenus = [];
            }
        }
        onExited: appMenuBridgeRetry.exited()
    }
    WatcherRetry {
        id: appMenuBridgeRetry
        active: root.barEnabled && root.globalMenuEnabled && root.barWidgetEnabled("appMenus") && !root.gaming
    }
    function queryAppMenu() {
        if (!appMenuBridge.running || !globalMenuEnabled) {
            if (dbusMenus.length > 0) dbusMenus = [];
            return;
        }
        var pid = activeWin && activeWin.pid ? Number(activeWin.pid) : 0;
        if (pid <= 0) {
            if (dbusMenus.length > 0) dbusMenus = [];
            return;
        }
        try {
            appMenuBridge.write(JSON.stringify({ cmd: "query", pid: pid }) + "\n");
        } catch (err) { }
    }
    function activateAppMenuItem(itemId) {
        if (!appMenuBridge.running || !dbusMenuService || !dbusMenuPath) return;
        try {
            appMenuBridge.write(JSON.stringify({ cmd: "activate", service: dbusMenuService, path: dbusMenuPath, id: itemId }) + "\n");
        } catch (err) { }
    }
    // DBusMenu AboutToShow for a menu / submenu that opens (apps fill lazy submenus then; the bridge refreshes on demand)
    function dbusAboutToShow(id) {
        if (!appMenuBridge.running || !dbusMenuService || !dbusMenuPath || id === undefined || id === null || isNaN(Number(id))) return;
        try {
            appMenuBridge.write(JSON.stringify({ cmd: "aboutToShow", service: dbusMenuService, path: dbusMenuPath, id: Number(id) }) + "\n");
        } catch (err) { }
    }
    // BUG-189: the open submenu chain found again in a refreshed menu. Each level's parent entry is looked up in the old
    // level, then matched in the new one by its DBusMenu id (by label for menus without ids); a level that is gone cuts the chain.
    function remapMenuStack(stack, oldModel, newModel) {
        var out = [], oldItems = oldModel || [], newItems = newModel || [], i, j;
        for (i = 0; i < stack.length; i++) {
            var lvl = stack[i], src = null, hit = null;
            for (j = 0; j < oldItems.length && !src; j++) if (oldItems[j] && oldItems[j].children === lvl.items) src = oldItems[j];
            for (j = 0; j < newItems.length && !hit; j++) {
                var it = newItems[j];
                if (!it || !Array.isArray(it.children) || it.children.length === 0) continue;
                if (src && src.dbusId !== undefined ? it.dbusId === src.dbusId : it.label === lvl.title) hit = it;
            }
            if (!hit) break;
            out.push({ title: hit.label, items: hit.children });
            oldItems = lvl.items || [];
            newItems = hit.children;
        }
        return out;
    }
    function convertDbusItems(list) {
        var out = [];
        if (!Array.isArray(list)) return out;
        for (var i = 0; i < list.length; i++) {
            var it = list[i];
            if (!it) continue;
            if (it.kind === "sep") { out.push(msep()); continue; }
            var kids = Array.isArray(it.children) && it.children.length > 0 ? convertDbusItems(it.children) : null;
            var rec = {
                kind: "item",
                label: String(it.label || ""),
                shortcut: String(it.shortcut || ""),
                disabled: it.disabled === true,
                run: (function (id) { return function () { root.activateAppMenuItem(id); }; })(it.id)
            };
            if (it.checked !== undefined) rec.checked = !!it.checked;
            if (it.id !== undefined) rec.dbusId = Number(it.id);
            if (kids && kids.length > 0) rec.children = kids;
            out.push(rec);
        }
        return out;
    }
    readonly property var menuTitles: {
        var out = [
            { id: "apple", label: "" },
            { id: "hub", label: "" },
            { id: "app", label: appName, bold: true }
        ];
        if (globalMenuEnabled && dbusMenus && dbusMenus.length > 0) {
            var hasHelp = false;
            for (var i = 0; i < dbusMenus.length; i++) {
                var dm = dbusMenus[i];
                if (!dm || !dm.label) continue;
                var low = String(dm.label).toLowerCase();
                if (low === "help" || low === "hilfe") hasHelp = true;
                out.push({ id: "dbus:" + i, label: dm.label, isDbus: true, dbusIdx: i });
            }
            if (!hasHelp) out.push({ id: "help", label: I18n.tr("Help") });
            return out;
        }
        return out.concat([
            { id: "file", label: I18n.tr("File") },
            { id: "edit", label: I18n.tr("Edit") },
            { id: "view", label: I18n.tr("View") },
            { id: "window", label: I18n.tr("Window") },
            { id: "help", label: I18n.tr("Help") }
        ]);
    }
    // Ctrl+F2 (macOS "Move focus to the menu bar"): opens the first menu for the keyboard, pressed again it closes
    signal menuFocusRequest()
    function isMenuPopId(name) {
        if (!name) return false;
        if (String(name).indexOf("dbus:") === 0) return true;
        return ["apple", "app", "file", "edit", "view", "window", "help"].indexOf(name) >= 0;
    }
    function allMenuSearchPool() {
        var pool = [];
        if (globalMenuEnabled && dbusMenus && dbusMenus.length > 0) {
            for (var i = 0; i < dbusMenus.length; i++) {
                var dm = dbusMenus[i];
                if (!dm || !dm.label) continue;
                pool.push({ label: dm.label, items: convertDbusItems(dm.items || []) });
            }
            pool.push({ label: I18n.tr("Help"), items: menuModelFor("help") });
            return pool;
        }
        var cats = [
            { id: "app", label: appName },
            { id: "file", label: I18n.tr("File") },
            { id: "edit", label: I18n.tr("Edit") },
            { id: "view", label: I18n.tr("View") },
            { id: "window", label: I18n.tr("Window") },
            { id: "help", label: I18n.tr("Help") }
        ];
        for (var j = 0; j < cats.length; j++) {
            pool.push({ label: cats[j].label, items: menuModelFor(cats[j].id) });
        }
        return pool;
    }

    // audio
    readonly property var sink: Pipewire.defaultAudioSink
    PwObjectTracker { objects: [root.sink] }
    readonly property real volume: (sink && sink.audio) ? sink.audio.volume : 0
    readonly property bool muted: (sink && sink.audio) ? sink.audio.muted : false
    // The OSD mirrors hardware-key changes as well as changes made from this shell.
    property bool osdReady: false
    property bool osdVisible: false
    readonly property int overlayUnloadMs: 30000
    property bool osdEver: false             // the OSD window is created on use and unloaded after 30 s idle
    Timer { id: osdHideT; interval: root.overlayUnloadMs; onTriggered: if (!root.osdVisible) root.osdEver = false }
    onOsdVisibleChanged: {
        if (osdVisible) { osdHideT.stop(); osdEver = true; }
        else if (osdEver) osdHideT.restart();
    }
    property string osdKind: "volume"
    property real osdValue: 0
    property string osdText: ""              // "input": the layout's name (OsdKinds.label)
    // The OSD is for hardware keys only: changes made from this shell (Control Center, volume popover, bar scroll,
    // device switching) open a short quiet window for their kind, during which the resulting change is not shown.
    property real osdQuietVolUntil: 0
    property real osdQuietBrightUntil: 0
    function osdQuiet(kind, ms) {
        var t = Date.now() + ms;
        if (kind === "brightness") osdQuietBrightUntil = Math.max(osdQuietBrightUntil, t);
        else osdQuietVolUntil = Math.max(osdQuietVolUntil, t);
    }
    // ── UI sounds (synthesized macOS-style set in ~/.local/share/sounds/macshell, see macshell-make-sounds.py) ──
    readonly property string soundDir: Quickshell.env("HOME") + "/.local/share/sounds/macshell"
    readonly property var soundLast: new Map()
    function playSound(name, vol) {
        if (!uiSounds || gaming) return;
        var now = Date.now(), last = soundLast.get(name) || 0;
        if (now - last < 90) return;                 // a burst of volume steps → one pop per step, not a buzz
        soundLast.set(name, now);
        Quickshell.execDetached(["pw-play", "--volume=" + (vol === undefined ? 0.8 : vol), soundDir + "/" + name + ".wav"]);
    }
    onChargingChanged: if (charging && osdReady) playSound("charge")
    // kinds: volume / brightness / kbd (level bar), caps / input / micmute / copy (compact capsule), see OsdKinds.js
    function showOsd(kind, value, text) {
        if (!osdReady) return;
        if (kind === "volume" && Date.now() < osdQuietVolUntil) return;
        if (kind === "brightness" && Date.now() < osdQuietBrightUntil) return;
        if (kind === "volume") playSound("pop", 0.55 + 0.45 * Math.max(0, Math.min(1, value)));
        osdKind = kind;
        osdValue = Math.max(0, Math.min(1, value));
        osdText = text || "";
        osdVisible = true;
        osdTimer.restart();
    }
    onVolumeChanged: showOsd("volume", muted ? 0 : volume)
    onMutedChanged: showOsd("volume", muted ? 0 : volume)
    Timer { id: osdTimer; interval: 1500; onTriggered: root.osdVisible = false }
    Timer { interval: 1200; running: true; repeat: false; onTriggered: root.osdReady = true }
    function setVolume(v) { osdQuiet("volume", 600); if (sink && sink.audio) { sink.audio.muted = false; sink.audio.volume = Math.max(0, Math.min(1, v)); } }
    function toggleMute() { osdQuiet("volume", 600); if (sink && sink.audio) sink.audio.muted = !sink.audio.muted; }
    readonly property var micSource: Pipewire.defaultAudioSource
    PwObjectTracker { objects: [root.micSource] }
    readonly property bool micMuted: (micSource && micSource.audio) ? micSource.audio.muted : true
    function toggleMicMute() { if (micSource && micSource.audio) micSource.audio.muted = !micSource.audio.muted; }
    readonly property real volLevel: muted || volume <= 0.001 ? 0 : (volume < 0.34 ? 1 : (volume < 0.67 ? 2 : 3))
    readonly property real micVolume: (micSource && micSource.audio) ? micSource.audio.volume : 0
    function setMicVolume(v) { if (micSource && micSource.audio) { micSource.audio.muted = false; micSource.audio.volume = Math.max(0, Math.min(1, v)); } }

    // Device lists come straight from the PipeWire graph, so plugging in headphones / a headset updates the picker at once.
    // Every node is bound only while something reads their properties: an open popover (pickers, mixer) or the audio hub's
    // Discord call detection outside Game Mode. Bound, each stream's volume/property updates wake the shell (PERF-017).
    PwObjectTracker { objects: root.popCount > 0 || (root.showAudioHub && !root.gaming) ? omValues(Pipewire.nodes) : [] }
    // The outputs alone stay bound always: btSinkScan needs a new headset's properties also in Game Mode / without the hub.
    PwObjectTracker { objects: MenuBar.deviceSinks(omValues(Pipewire.nodes)) }
    function audioDevices(wantOutput) {
        var ns = omValues(Pipewire.nodes), out = [];
        for (var i = 0; i < ns.length; i++) {
            var n = ns[i];
            if (!n || !n.audio || n.isStream) continue;
            var isOut = n.type !== undefined ? ((n.type & PwNodeType.Sink) !== 0 && (n.type & PwNodeType.Source) === 0) : n.isSink;
            var isIn = n.type !== undefined ? ((n.type & PwNodeType.Source) !== 0 && (n.type & PwNodeType.Sink) === 0) : !n.isSink;
            if (wantOutput ? isOut : isIn) out.push(n);
        }
        out.sort(function (a, b) { return String(a.description || a.name).localeCompare(String(b.description || b.name)); });
        return out;
    }
    // Group playback streams by application: one control per app, even if it owns multiple output streams.
    // Exclude internal PipeWire graph plumbing (filter-chain, loopback, combine-stream, echo-cancel, monitor,
    // capture, and virtual/passive nodes without app identity) so only real playback apps appear in the mixer.
    property int audioTick: 0
    function isAppAudioStream(n) {
        if (!n || !n.audio || !n.isStream) return false;
        var p = n.properties || {};
        var mc = String(p["media.class"] || "");
        if (mc) {
            if (mc !== "Stream/Output/Audio") return false;
        } else {
            var playback = n.type !== undefined
                ? ((n.type & PwNodeType.AudioOutStream) === PwNodeType.AudioOutStream)
                : !n.isSink;
            if (!playback) return false;
        }
        if (p["node.link-group"]) return false;
        var grp = String(p["node.group"] || "").toLowerCase();
        if (/^(filter-chain|loopback|combine-stream|echo-cancel|raop|rtp)-/.test(grp)) return false;
        var isTrue = function (v) { return v === true || v === 1 || String(v || "").toLowerCase() === "true" || String(v || "") === "1"; };
        if (isTrue(p["stream.monitor"])) return false;
        var hasApp = !!(p["application.name"] || p["application.process.binary"] || p["application.process.id"] || p["application.id"]);
        if (!hasApp && (isTrue(p["node.virtual"]) || isTrue(p["node.passive"]))) return false;
        if (String(p["media.role"] || "").toLowerCase() === "test") return false;
        var name = String(p["application.name"] || p["node.description"] || n.description || p["application.process.binary"] || p["node.name"] || n.name || "App");
        if (name.toLowerCase() === "peak detect") return false;
        return true;
    }
    function audioAppsFromNodes(ns) {
        var groups = {}, out = [];
        for (var i = 0; i < ns.length; i++) {
            var n = ns[i];
            if (!isAppAudioStream(n)) continue;
            var p = n.properties || {};
            var name = String(p["application.name"] || p["node.description"] || n.description || p["application.process.binary"] || p["node.name"] || n.name || "App");
            var key = String(p["application.id"] || p["application.process.binary"] || name).toLowerCase();
            if (!groups[key]) groups[key] = { key: key, name: name, nodes: [], volume: 0, muted: true };
            var g = groups[key];
            g.nodes.push(n);
            g.volume += Math.max(0, Math.min(1, Number(n.audio.volume) || 0));
            g.muted = g.muted && !!n.audio.muted;
        }
        for (var k in groups) {
            var g = groups[k];
            g.volume /= Math.max(1, g.nodes.length);
            out.push(g);
        }
        out.sort(function (a, b) { return a.name.localeCompare(b.name); });
        return out;
    }
    function audioApps() {
        var tick = audioTick;
        return audioAppsFromNodes(omValues(Pipewire.nodes));
    }
    readonly property var appAudioStreams: audioApps()
    // The list of apps the sliders are built from only changes when an app appears or goes away. appAudioStreams is rebuilt on
    // every volume tick, and feeding it straight to the Repeater destroyed the slider under your finger mid-drag.
    property var appAudioKeys: []
    function syncAppKeys() {
        var k = [], l = appAudioStreams;
        for (var i = 0; i < l.length; i++) k.push(l[i].key);
        if (JSON.stringify(k) !== JSON.stringify(appAudioKeys)) appAudioKeys = k;
    }
    onAppAudioStreamsChanged: syncAppKeys()
    function appByKey(key) {
        var l = appAudioStreams;
        for (var i = 0; i < l.length; i++) if (l[i].key === key) return l[i];
        return null;
    }
    function setAppVolume(app, v) {
        if (!app || !app.nodes) return;
        osdQuiet("volume", 600);
        var value = Math.max(0, Math.min(1, v));
        for (var i = 0; i < app.nodes.length; i++) {
            var n = app.nodes[i];
            if (n && n.audio) { n.audio.muted = false; n.audio.volume = value; }
        }
    }

    // ── Helium per-tab mixer (contrib/helium-tab-mixer): the browser extension reports its audible tabs through
    // helium-audio-bridge.py on a Unix socket; the Helium app row of the sound popover folds out into one slider per tab.
    // Connected only while a popover is open and Helium plays, so an idle shell gets no socket traffic.
    readonly property string heliumAppKey: {
        var l = appAudioStreams, fallback = "";
        for (var i = 0; i < l.length; i++) {
            var id = (l[i].key + " " + l[i].name).toLowerCase();
            if (id.indexOf("helium") >= 0) return l[i].key;
            if (!fallback && id.indexOf("chromium") >= 0) fallback = l[i].key;
        }
        return fallback;
    }
    readonly property string heliumSockPath: {
        var d = Quickshell.env("XDG_RUNTIME_DIR");
        return d ? d + "/macshell-helium-audio.sock" : "";
    }
    readonly property bool heliumWanted: heliumSockPath !== "" && popCount > 0 && heliumAppKey !== ""
    property var heliumTabs: []          // [{id, title, domain, muted, volume, favIconUrl}] as the bridge sent them
    property var heliumIds: []           // the Repeater model: only changes when tabs come or go, not on every volume tick
    property bool heliumExpanded: false
    readonly property bool heliumOnline: heliumSock.connected && heliumTabs.length > 0
    // one bridge line -> {tabs, ids}; ids keeps the old array when the set of tabs did not change. null: not a tab list
    function heliumParse(line, oldIds) {
        var m;
        try { m = JSON.parse(line); } catch (e) { return null; }
        if (!m || m.type !== "tabs" || !Array.isArray(m.tabs)) return null;
        var tabs = [], ids = [];
        for (var i = 0; i < m.tabs.length; i++) {
            var t = m.tabs[i];
            if (!t || typeof t.id !== "number") continue;
            // the icon feeds an Image: inline raster data only, never a file or network URL
            var icon = typeof t.favIconUrl === "string" && /^data:image\/(png|jpeg|gif|webp|x-icon|vnd\.microsoft\.icon);base64,/.test(t.favIconUrl) ? t.favIconUrl : "";
            tabs.push({ id: t.id, title: String(t.title || ""), domain: String(t.domain || ""), muted: t.muted === true,
                        volume: Math.max(0, Math.min(100, Number(t.volume) || 0)), favIconUrl: icon });
            ids.push(t.id);
        }
        return { tabs: tabs, ids: JSON.stringify(ids) === JSON.stringify(oldIds) ? oldIds : ids };
    }
    function heliumTab(id) {
        var l = heliumTabs;
        for (var i = 0; i < l.length; i++) if (l[i].id === id) return l[i];
        return null;
    }
    function heliumSend(obj) {
        if (heliumSock.connected) { heliumSock.write(JSON.stringify(obj) + "\n"); heliumSock.flush(); }
    }
    // slider drags arrive per pointer event; the bridge gets at most one level every 60 ms (the latest one)
    property var heliumPending: null
    function heliumSetVolume(id, v) {
        if (heliumPending && heliumPending.tabId !== id) heliumFlush();
        heliumPending = { type: "set_volume", tabId: id, volume: Math.round(Math.max(0, Math.min(1, v)) * 100) };
        if (!heliumVolTimer.running) heliumVolTimer.start();
    }
    function heliumFlush() {
        if (heliumPending) heliumSend(heliumPending);
        heliumPending = null;
    }
    Timer { id: heliumVolTimer; interval: 60; onTriggered: root.heliumFlush() }
    Socket {
        id: heliumSock
        path: Quickshell.env("XDG_RUNTIME_DIR") ? Quickshell.env("XDG_RUNTIME_DIR") + "/macshell-helium-audio.sock" : ""
        parser: SplitParser {
            onRead: line => {
                var r = root.heliumParse(line, root.heliumIds);
                if (!r) return;
                root.heliumTabs = r.tabs;
                if (r.ids !== root.heliumIds) root.heliumIds = r.ids;
            }
        }
        onConnectionStateChanged: if (!connected) { root.heliumTabs = []; root.heliumIds = []; }
    }
    onHeliumWantedChanged: if (!heliumWanted) heliumSock.connected = false
    // (re)connect while wanted: the bridge only exists while the browser runs, so a missing socket is the normal case
    Timer {
        interval: 3000; repeat: true; triggeredOnStart: true
        running: root.heliumWanted && !heliumSock.connected
        onTriggered: { heliumSock.connected = false; heliumSock.connected = true; }
    }
    readonly property var audioOutputs: audioDevices(true)
    readonly property var audioInputs: audioDevices(false)
    function audioKind(n, isOut) {
        if (!isOut) return "mic";
        var p = n.properties || {}, f = String(p["device.form-factor"] || "").toLowerCase();
        var t = (String(n.description) + " " + String(n.name)).toLowerCase();
        if (f === "headphone" || f === "headset" || /headphone|headset|airpods|buds|bluez/.test(t)) return "headphones";
        if (f === "hdmi" || f === "tv" || f === "monitor" || /hdmi|displayport|display port/.test(t)) return "monitor";
        return "speaker";
    }
    // "Family 17h HD Audio Controller Analog Stereo" -> ["Family 17h HD Audio Controller", "Analog Stereo"]
    function audioSplit(d) {
        d = String(d || "");
        var m = /^(.*?)\s+((?:Analog|Digital|Pro|Stereo|Mono|Speaker|Headphones|Headset|Microphone|Line|HDMI|DisplayPort|S\/PDIF|Surround)\b.*)$/i.exec(d);
        return (m && m[1].length > 2) ? [m[1], m[2]] : [d, ""];
    }
    property int pendingSinkId: -1
    property int pendingSourceId: -1
    property int audioOptSeq: 0
    Timer { id: audioOptTimer; interval: 3000; onTriggered: { root.pendingSinkId = -1; root.pendingSourceId = -1; } }
    onSinkChanged: if (pendingSinkId >= 0 && sink && sink.id === pendingSinkId) pendingSinkId = -1
    onMicSourceChanged: if (pendingSourceId >= 0 && micSource && micSource.id === pendingSourceId) pendingSourceId = -1
    Process {
        id: audioChooseProc
        property int seq: 0
        property bool isSink: true
        onExited: (code) => {
            if (code !== 0 && seq === root.audioOptSeq) {
                if (isSink) root.pendingSinkId = -1; else root.pendingSourceId = -1;
            }
        }
    }
    function chooseAudio(n) {      // make this device the default; wpctl ships with WirePlumber, pactl is the fallback
        if (!n) return;
        osdQuiet("volume", 1500);
        var isSink = n.type !== undefined ? ((n.type & PwNodeType.Sink) !== 0) : !!n.isSink;
        var s = ++root.audioOptSeq;
        if (isSink) pendingSinkId = n.id; else pendingSourceId = n.id;
        audioOptTimer.restart();
        var cmd = ["sh", "-c", "wpctl set-default \"$1\" 2>/dev/null || pactl \"$3\" \"$2\"", "sh", String(n.id), String(n.name),
                   isSink ? "set-default-sink" : "set-default-source"];
        if (!audioChooseProc.running) {
            audioChooseProc.seq = s;
            audioChooseProc.isSink = isSink;
            audioChooseProc.command = cmd;
            audioChooseProc.running = true;
        } else {
            Quickshell.execDetached(cmd);
        }
    }

    // Bluetooth outputs by address: -1 while connected, else the time it went away. Outputs already there when the shell
    // starts are only recorded. One back within 10 s with another api.bluez5.profile is an A2DP<->HFP switch (sink
    // re-created), not a new connect; with the same profile it is a reconnect.
    // shortcut: a reconnect inside 10 s that also changes the profile does not switch; hook bluez5 devices in WirePlumber if that matters.
    property var btSinkSeen: new Map()
    property var btSinkProf: new Map()        // address -> api.bluez5.profile last seen
    property bool btSinkPrimed: false
    function btSinkScan(nodes, now) {         // -> { node: newly connected Bluetooth output or null, retry: a new one is still binding }
        if (!(btSinkSeen instanceof Map)) btSinkSeen = new Map();
        if (!(btSinkProf instanceof Map)) btSinkProf = new Map();
        var seen = btSinkSeen, profs = btSinkProf, here = new Map(), res = { node: null, retry: false };
        for (var i = 0; i < nodes.length; i++) {
            var n = nodes[i];
            if (!n || n.isStream || !n.isSink) continue;
            var p = n.properties || {}, m = /^bluez_output\.([^.]+)/.exec(n.name || "");   // the name is known before the node is bound
            var key = m ? m[1] : ((p["device.api"] === "bluez5" || p["device.bus"] === "bluetooth") ? String(p["api.bluez5.address"] || p["device.name"] || n.name) : "");
            if (!key) continue;
            here.set(key, true);
            var prof = p["api.bluez5.profile"] || "";
            if (seen.get(key) === -1) { if (n.ready) profs.set(key, prof); else res.retry = true; continue; }   // a sink swapped without a gap
            if (!n.ready) { res.retry = true; if (btSinkPrimed) continue; }   // at start only recorded, its profile follows once bound
            var profSwitch = seen.has(key) && now - seen.get(key) < 10000 && prof !== profs.get(key);
            seen.set(key, -1); profs.set(key, prof);
            if (btSinkPrimed && !profSwitch) res.node = n;
        }
        seen.forEach(function (ts, k) {
            if (ts === -1 && !here.has(k)) seen.set(k, now);
            else if (ts !== -1 && now - ts > 120000) { seen.delete(k); profs.delete(k); }   // evict long-gone outputs
        });
        if (nodes.length > 0) btSinkPrimed = true;   // an empty first poll must not swallow the next real connect
        return res;
    }
    Timer {
        id: btSinkTimer
        interval: 1500                        // let WirePlumber finish the new device's profile before grabbing it
        running: true
        onTriggered: {
            if (!Pipewire.ready) return;      // onReadyChanged restarts us
            var r = root.btSinkScan(omValues(Pipewire.nodes), Date.now());
            if (r.retry) restart();
            if (r.node && root.btAudioAutoSwitch) root.chooseAudio(r.node);
        }
    }
    Connections { target: Pipewire; function onReadyChanged() { btSinkTimer.restart(); } }
    Connections { target: root.pipewireNodesModel; function onValuesChanged() { btSinkTimer.restart(); } }

    // cpu, memory, gpu, disk, temperature and network monitor
    property int cpuUsage: 0
    property int ramUsage: 0
    property int gpuUsage: 0
    property bool hasGpu: true
    property real ramUsedGb: 0
    property real ramTotalGb: 0
    property int diskUsage: 0
    property real diskUsedGb: 0
    property real diskFreeGb: 0
    property real diskTotalGb: 0
    property int cpuTemp: 0
    property bool hasTemp: false
    property string netSpeed: "0 KB/s"
    property string netDownSpeed: "0 KB/s"
    property string netUpSpeed: "0 KB/s"
    property var _cpuPrev: ({ idle: 0, total: 0 })
    property var _gpuPrev: ({ time: 0, rc6: 0 })
    property var _netPrev: ({ time: 0, rx: 0, tx: 0 })

    // /proc and /sys are read in-process: the old shell pipeline forked about 11 processes every 2 s
    property var _sysResSrc: null
    property int _sysResTick: 0

    Timer {
        id: sysResTimer
        interval: 2000
        repeat: true
        running: root.barEnabled && root.barWidgetEnabled("cpuRam") && !root.gaming     // no CPU/RAM reads under a fullscreen game (PERF-014)
        triggeredOnStart: true
        onTriggered: {
            if (root._sysResSrc) root.readSysRes();
            else if (!sysResProbe.running) sysResProbe.running = true;
        }
    }

    function readSysRes() {
        statFile.reload(); memFile.reload(); netFile.reload();
        var out = [statFile.text().split("\n")[0]];
        var mem = memFile.text().split("\n");
        for (var i = 0; i < mem.length; i++) if (/^(MemTotal|MemAvailable):/.test(mem[i])) out.push(mem[i]);
        var t = 0, lost = false;
        for (var z = 0; z < tempFiles.count; z++) {
            var tv = parseInt(reloadFileView(tempFiles.objectAt(z)));
            if (isNaN(tv)) lost = true;
            t = Math.max(t, tv || 0);
        }
        out.push("TEMP:" + Math.trunc(t / 1000));
        var rx = 0, tx = 0, net = netFile.text().split("\n");
        for (var n = 0; n < net.length; n++) {
            if (!/:[ 0-9]+/.test(net[n]) || net[n].indexOf("lo:") >= 0) continue;
            var a = net[n].split(":")[1].trim().split(/\s+/);
            rx += parseFloat(a[0]) || 0; tx += parseFloat(a[8]) || 0;
        }
        out.push("NET:" + rx + ":" + tx);
        if (gpuFile.path !== "") {
            gpuFile.reload();
            var gv = gpuFile.text().trim();
            if (gv === "") lost = true;
            out.push(root._sysResSrc.gpu + ":" + gv);
        }
        else if (root._sysResSrc.gpu !== "NVIDIA") out.push("NONE");   // NVIDIA: nvidiaProc streams BUSY lines
        root.parseSysRes(out.join("\n"));
        // disk usage moves slowly; df still runs, but every 30 s instead of every 2 s
        if (root._sysResTick % 15 === 0 && !diskProc.running) diskProc.running = true;
        // sensors and GPUs can appear or vanish later (driver load, hotplug): look again every 60 s or after a failed read
        if ((++root._sysResTick % 30 === 0 || lost) && !sysResProbe.running) sysResProbe.running = true;
    }

    function parseSysRes(text) {
        var lines = text.trim().split("\n");
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i].trim();
            if (i === 0 && line.indexOf("cpu ") === 0) {
                var cpuParts = line.split(/\s+/).slice(1);
                var nums = [];
                for (var c = 0; c < cpuParts.length; c++) nums.push(parseFloat(cpuParts[c]) || 0);
                if (nums.length >= 4) {
                    var idle = nums[3] + (nums[4] || 0);
                    var total = 0;
                    for (var j = 0; j < nums.length; j++) total += nums[j];
                    if (root._cpuPrev.total > 0) {
                        var dTotal = total - root._cpuPrev.total;
                        var dIdle = idle - root._cpuPrev.idle;
                        if (dTotal > 0) {
                            root.cpuUsage = Math.max(0, Math.min(100, Math.round((1 - dIdle / dTotal) * 100)));
                        }
                    }
                    root._cpuPrev = { idle: idle, total: total };
                }
            } else if (line.indexOf("MemTotal:") === 0) {
                var mt = parseInt(line.split(/\s+/)[1]) || 0;
                if (mt > 0) root.ramTotalGb = parseFloat((mt / 1048576).toFixed(1));
            } else if (line.indexOf("MemAvailable:") === 0) {
                var ma = parseInt(line.split(/\s+/)[1]) || 0;
                if (root.ramTotalGb > 0) {
                    var mtKb = root.ramTotalGb * 1048576;
                    root.ramUsedGb = parseFloat(((mtKb - ma) / 1048576).toFixed(1));
                    root.ramUsage = Math.max(0, Math.min(100, Math.round((1 - ma / mtKb) * 100)));
                }
            } else if (line.indexOf("DISK:") === 0) {
                var dp = line.substring(5).split(":");
                var dTot = parseFloat(dp[0]) || 0;
                var dUsed = parseFloat(dp[1]) || 0;
                var dFree = parseFloat(dp[2]) || 0;
                if (dTot > 0) {
                    root.diskTotalGb = parseFloat((dTot / 1048576).toFixed(1));
                    root.diskUsedGb = parseFloat((dUsed / 1048576).toFixed(1));
                    root.diskFreeGb = parseFloat((dFree / 1048576).toFixed(1));
                    root.diskUsage = Math.max(0, Math.min(100, Math.round((dUsed / dTot) * 100)));
                }
            } else if (line.indexOf("TEMP:") === 0) {
                var tv = parseInt(line.substring(5)) || 0;
                if (tv > 0 && tv < 125) {
                    root.cpuTemp = tv;
                    root.hasTemp = true;
                }
            } else if (line.indexOf("NET:") === 0) {
                var np = line.substring(4).split(":");
                var rxBytes = parseFloat(np[0]) || 0;
                var txBytes = parseFloat(np[1]) || 0;
                var nowNet = Date.now();
                if (root._netPrev.time > 0 && rxBytes > 0) {
                    var dtSec = Math.max(0.1, (nowNet - root._netPrev.time) / 1000);
                    var dRx = Math.max(0, rxBytes - root._netPrev.rx) / dtSec;
                    var dTx = Math.max(0, txBytes - root._netPrev.tx) / dtSec;
                    var totSpeed = dRx + dTx;
                    var fmt = function(b) {
                        if (b >= 1048576) return (b / 1048576).toFixed(1) + " MB/s";
                        if (b >= 1024) return Math.round(b / 1024) + " KB/s";
                        return Math.round(b) + " B/s";
                    };
                    root.netDownSpeed = fmt(dRx);
                    root.netUpSpeed = fmt(dTx);
                    root.netSpeed = fmt(totSpeed);
                }
                root._netPrev = { time: nowNet, rx: rxBytes, tx: txBytes };
            } else if (line.indexOf("RC6:") === 0) {
                var rc6Val = parseInt(line.substring(4)) || 0;
                var nowGpu = Date.now();
                if (root._gpuPrev.time > 0 && rc6Val > 0) {
                    var dtMs = nowGpu - root._gpuPrev.time;
                    var dRc6 = rc6Val - root._gpuPrev.rc6;
                    if (dtMs > 0 && dRc6 >= 0) {
                        var busy = 100 - (dRc6 / dtMs) * 100;
                        root.gpuUsage = Math.max(0, Math.min(100, Math.round(busy)));
                    }
                }
                root._gpuPrev = { time: nowGpu, rc6: rc6Val };
                root.hasGpu = true;
            } else if (line.indexOf("BUSY:") === 0) {
                var bVal = parseInt(line.substring(5)) || 0;
                root.gpuUsage = Math.max(0, Math.min(100, bVal));
                root.hasGpu = true;
            }
        }
    }

    FileView { id: statFile; path: "/proc/stat"; preload: false; blockAllReads: true; printErrors: false }
    FileView { id: memFile; path: "/proc/meminfo"; preload: false; blockAllReads: true; printErrors: false }
    FileView { id: netFile; path: "/proc/net/dev"; preload: false; blockAllReads: true; printErrors: false }
    FileView {
        id: gpuFile
        path: root._sysResSrc && root._sysResSrc.gpu !== "NVIDIA" ? root._sysResSrc.gpuPath : ""
        preload: false; blockAllReads: true; printErrors: false
    }
    Instantiator {
        id: tempFiles
        model: root._sysResSrc ? root._sysResSrc.temps : []
        delegate: FileView { path: modelData; preload: false; blockAllReads: true; printErrors: false }
    }

    // lookup of readable thermal zones and the GPU load source, same order as before
    Process {
        id: sysResProbe
        command: ["sh", "-c", "for f in /sys/class/thermal/thermal_zone*/temp; do [ -n \"$(cat \"$f\" 2>/dev/null)\" ] && echo \"T:$f\"; done; for g in card1/power/rc6_residency_ms:RC6 card0/power/rc6_residency_ms:RC6 card0/device/gpu_busy_percent:BUSY card1/device/gpu_busy_percent:BUSY; do f=/sys/class/drm/${g%:*}; [ -n \"$(cat \"$f\" 2>/dev/null)\" ] && { echo \"G:${g##*:}:$f\"; exit 0; }; done; command -v nvidia-smi >/dev/null 2>&1 && echo G:NVIDIA:; true"]
        stdout: StdioCollector {
            onStreamFinished: {
                var src = { temps: [], gpu: "", gpuPath: "" };
                var lines = text.trim().split("\n");
                for (var i = 0; i < lines.length; i++) {
                    if (lines[i].indexOf("T:") === 0) src.temps.push(lines[i].substring(2));
                    else if (lines[i].indexOf("G:") === 0) {
                        var g = lines[i].substring(2);
                        src.gpu = g.substring(0, g.indexOf(":"));
                        src.gpuPath = g.substring(g.indexOf(":") + 1);
                    }
                }
                var first = !root._sysResSrc;
                if (JSON.stringify(src) !== JSON.stringify(root._sysResSrc)) root._sysResSrc = src;
                if (first) root.readSysRes();
            }
        }
    }
    Process {
        id: diskProc
        command: ["df", "-k", "/"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("\n").pop().split(/\s+/);
                root.parseSysRes("DISK:" + p[1] + ":" + p[2] + ":" + p[3]);
            }
        }
    }
    // one long-running nvidia-smi (NVML init once) instead of a new one every 2 s; --id=0 keeps the first GPU like before,
    // stdbuf -oL so each sample reaches the pipe right away
    readonly property bool nvidiaWanted: barEnabled && barWidgetEnabled("cpuRam") && !!_sysResSrc && _sysResSrc.gpu === "NVIDIA"
    onNvidiaWantedChanged: nvidiaProc.running = nvidiaWanted
    Process {
        id: nvidiaProc
        command: ["stdbuf", "-oL", "nvidia-smi", "--id=0", "--loop-ms=2000", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"]
        stdout: SplitParser { onRead: line => root.parseSysRes("BUSY:" + String(line || "").trim()) }
        onExited: if (root.nvidiaWanted) nvidiaRestart.restart()
    }
    Timer { id: nvidiaRestart; interval: 2000; onTriggered: if (root.nvidiaWanted && !nvidiaProc.running) nvidiaProc.running = true }

    // battery
    readonly property var bat: UPower.displayDevice
    readonly property bool hasBattery: bat !== null && bat !== undefined && bat.isPresent
    readonly property real batPct: {
        if (!hasBattery) return 0;
        var p = bat.percentage;
        return Math.round(p <= 1.0 ? p * 100 : p);
    }
    readonly property bool charging: hasBattery && (bat.state === UPowerDeviceState.Charging
                                                     || bat.state === UPowerDeviceState.FullyCharged)
    // Low Power Mode (battery popover and Settings > Battery share it): power-profiles-daemon's power-saver profile, read and
    // written through the daemon so both stay in sync live. Turning it off goes back to the profile used before.
    readonly property bool lowPowerActual: PowerProfiles.profile === PowerProfile.PowerSaver
    property int lowPowerOpt: -1               // optimistic state: -1 = follow daemon, 0 = off, 1 = on
    readonly property bool lowPower: lowPowerOpt >= 0 ? (lowPowerOpt === 1) : lowPowerActual
    property int lowPowerPrev: PowerProfile.Balanced
    Timer { id: lowPowerOptTimer; interval: 3000; onTriggered: root.lowPowerOpt = -1 }
    onLowPowerActualChanged: if (lowPowerOpt >= 0 && lowPowerActual === (lowPowerOpt === 1)) { lowPowerOpt = -1; lowPowerOptTimer.stop(); }
    function setLowPower(on) {
        if (on === lowPower) return;
        lowPowerOpt = on ? 1 : 0;
        lowPowerOptTimer.restart();
        if (on) {
            lowPowerPrev = PowerProfiles.profile;
            PowerProfiles.profile = PowerProfile.PowerSaver;
        } else {
            PowerProfiles.profile = lowPowerPrev === PowerProfile.Performance && PowerProfiles.hasPerformanceProfile
                ? PowerProfile.Performance : PowerProfile.Balanced;
        }
    }

    // media
    readonly property var player: {
        var ps = omValues(Mpris.players), best = null;
        for (var i = 0; i < ps.length; i++) {
            if (ps[i].isPlaying) return ps[i];
            if (!best) best = ps[i];
        }
        return best;
    }

    // ═════════════ LEFT HUB (DISCORD VOICE, EARBUDS & 360 AUDIO) ═════════════
    signal hubPopRequest(string action)
    readonly property string discordCtlScript: decodeURIComponent(String(Qt.resolvedUrl("assets/mac-discord-ctl")).replace(/^file:\/\//, ""))
    readonly property string earbudsCtlScript: decodeURIComponent(String(Qt.resolvedUrl("assets/mac-earbuds-ctl")).replace(/^file:\/\//, ""))

    // Native in-process PipeWire stream tracking for Discord / Vesktop (0 ms mute / deafen)
    property double lastDiscordActMs: 0
    readonly property var discordOutNodes: {
        var tick = audioTick, ns = omValues(Pipewire.nodes), out = [];
        var re = /vesktop|discord|equibop|legcord|webcord|armcord/i;
        for (var i = 0; i < ns.length; i++) {
            var n = ns[i];
            if (!n || !n.audio || !n.isStream) continue;
            var p = n.properties || {};
            var mc = String(p["media.class"] || "");
            var mn = String(p["media.name"] || "").toLowerCase();
            // Output streams: playback of call audio to speakers / headphones
            var isOut = mc === "Stream/Output/Audio" || mn === "playback" || (!mc && !n.isSink);
            if (!isOut || mc === "Stream/Input/Audio" || mn === "recordstream") continue;
            var idStr = String(p["application.name"] || "") + " " + String(p["application.process.binary"] || "") + " " + String(p["node.name"] || n.name || "");
            if (re.test(idStr)) {
                out.push(n);
            }
        }
        return out;
    }
    readonly property var discordInNodes: {
        var tick = audioTick, ns = omValues(Pipewire.nodes), out = [];
        var re = /vesktop|discord|equibop|legcord|webcord|armcord/i;
        for (var i = 0; i < ns.length; i++) {
            var n = ns[i];
            if (!n || !n.audio || !n.isStream) continue;
            var p = n.properties || {};
            var mc = String(p["media.class"] || "");
            var mn = String(p["media.name"] || "").toLowerCase();
            // Input streams: microphone capture into Discord
            var isIn = mc === "Stream/Input/Audio" || mn === "recordstream";
            if (!isIn || mc === "Stream/Output/Audio" || mn === "playback") continue;
            var idStr = String(p["application.name"] || "") + " " + String(p["application.process.binary"] || "") + " " + String(p["node.name"] || n.name || "");
            if (re.test(idStr)) {
                out.push(n);
            }
        }
        return out;
    }

    // Discord Voice state
    property var discordState: ({
        running: false, inCall: false, channel: "Offline",
        muted: false, deafened: false
    })
    function refreshDiscord() { if (!hubDiscordProc.running) hubDiscordProc.running = true; }
    // PERF-114: what PipeWire and the compositor already tell the shell (call streams, mute / deafen, the client window and
    // its title) is merged into discordState live. mac-discord-ctl (hyprctl + pgrep + pw-dump + wpctl) runs only on events:
    // the hub opening, the call's streams or the client window appearing / going, after an action.
    property var discordCtlState: null              // the helper's last answer (knows a client running without a window)
    readonly property var discordTl: {
        var ts = omValues(ToplevelManager.toplevels);
        for (var i = 0; i < ts.length; i++) if (ts[i] && /vesktop|discord|equibop|legcord|webcord|armcord/i.test(String(ts[i].appId || ""))) return ts[i];
        return null;
    }
    readonly property var discordLive: {
        var ins = discordInNodes, outs = discordOutNodes, i, inMuted = false, outMuted = outs.length > 0, tl = discordTl;
        for (i = 0; i < ins.length; i++) if (ins[i].audio && ins[i].audio.muted) inMuted = true;
        for (i = 0; i < outs.length; i++) if (!(outs[i].audio && outs[i].audio.muted)) outMuted = false;
        return {
            streams: ins.length + outs.length, inCall: ins.length > 0,
            muted: !!(micSource && micSource.audio && micSource.audio.muted) || inMuted,
            deafened: outs.length > 0 ? outMuted : null,
            window: tl !== null, title: tl ? String(tl.title || "") : ""
        };
    }
    // the helper's status with the live facts laid over it (same labels as mac-discord-ctl get_status)
    function discordMerge(ctl, live) {
        var next = ctl ? JSON.parse(JSON.stringify(ctl)) : {};
        if (next.deafened === undefined) next.deafened = false;
        next.running = live.window || live.streams > 0 || (!!next.running && !!ctl);
        next.inCall = live.inCall;
        next.muted = live.muted;
        if (live.deafened !== null) next.deafened = live.deafened;
        next.channel = live.inCall ? "Connected" : (next.running ? "Standby" : "Offline");
        var parts = live.title.split(" - Vesktop").join("").split("Discord |").join("").split("|")
            .map(function (p) { return p.trim(); }).filter(function (p) { return p !== ""; });
        if (parts.length > 0) next.channel = parts.slice(0, 2).join(" \u00b7 ");
        return next;
    }
    function applyDiscord() {
        if (Date.now() - lastDiscordActMs < 1500) return;      // an action's optimistic state stands until its sync
        var next = discordMerge(discordCtlState, discordLive), cur = discordState;
        for (var k in next) if (JSON.stringify(next[k]) !== JSON.stringify(cur[k])) { discordState = next; return; }
    }
    onDiscordLiveChanged: applyDiscord()
    // streams or the window coming / going is the only time the helper's view (running, volumes) can change
    readonly property string discordEventKey: {
        var k = "", i, ins = discordInNodes, outs = discordOutNodes;
        for (i = 0; i < ins.length; i++) k += "i" + ins[i].id + ",";
        for (i = 0; i < outs.length; i++) k += "o" + outs[i].id + ",";
        return k + (discordTl !== null ? "w" : "");
    }
    onDiscordEventKeyChanged: discordEvT.restart()
    Timer { id: discordEvT; interval: 400; onTriggered: if (root.barEnabled && root.showAudioHub && !root.gaming) root.refreshDiscord() }
    // a client running without a window (tray only) quits without an event: only that case is re-read while the hub shows
    readonly property bool discordNeedsPoll: hubOpenCount > 0 && !!discordState.running && discordTl === null && discordLive.streams === 0
    Process {
        id: hubDiscordProc
        command: ["python3", root.discordCtlScript, "status"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) { root.discordCtlState = o; root.applyDiscord(); }
                } catch (e) {}
            }
        }
    }
    function discordAction(subcmd, arg) {
        root.lastDiscordActMs = Date.now();
        var next = Object.assign({}, root.discordState);
        if (subcmd === "toggle-mute") {
            var targetMute = !next.muted;
            next.muted = targetMute;
            root.discordState = next;
            // Only mute/unmute the microphone source and recording input streams
            if (root.micSource && root.micSource.audio) root.micSource.audio.muted = targetMute;
            var ins = root.discordInNodes;
            for (var i = 0; i < ins.length; i++) if (ins[i] && ins[i].audio) ins[i].audio.muted = targetMute;
            Quickshell.execDetached(["python3", root.discordCtlScript, "toggle-mute", targetMute ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-deaf") {
            var targetDeaf = !next.deafened;
            next.deafened = targetDeaf;
            if (targetDeaf) next.muted = true;
            root.discordState = next;
            var outs = root.discordOutNodes;
            for (var j = 0; j < outs.length; j++) if (outs[j] && outs[j].audio) outs[j].audio.muted = targetDeaf;
            if (targetDeaf && root.micSource && root.micSource.audio) root.micSource.audio.muted = true;
            Quickshell.execDetached(["python3", root.discordCtlScript, "toggle-deaf", targetDeaf ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        var cmd = ["python3", root.discordCtlScript, subcmd];
        if (arg !== undefined) cmd.push(String(arg));
        Quickshell.execDetached(cmd);
        hubSyncT.restart();
    }

    // Earbuds & 360 Spatial Audio state (0 ms optimistic updates + async RFCOMM/PipeWire dispatch)
    property double lastEarbudsActMs: 0
    property var earbudsState: ({
        connected: false, name: "Wireless Buds", mac: "", brand: "Bluetooth Audio", driver: "samsung-buds",
        codec: "Standby", battery: { left: null, right: null, case: null },
        noiseControl: "anc", supportedModes: ["off", "ambient", "adaptive", "anc"],
        eqPreset: "Dynamic", supportedEq: ["Normal", "Bass Boost", "Soft", "Dynamic", "Clear", "Treble Boost"],
        spatial360: false, touchLock: false, lowLatency: false, devices: []
    })
    property bool earbudsEqExpanded: false
    // keeps the old supportedEq array when its content is unchanged, so the EQ list Repeater is not rebuilt on every poll
    function setEarbudsState(o) {
        var old = root.earbudsState.supportedEq;
        if (old && JSON.stringify(o.supportedEq) === JSON.stringify(old)) o.supportedEq = old;
        root.earbudsState = o;
    }
    function refreshEarbuds() { if (!hubEarbudsProc.running) hubEarbudsProc.running = true; }
    Process {
        id: hubEarbudsProc
        command: ["python3", root.earbudsCtlScript, "status"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (Date.now() - root.lastEarbudsActMs < 1500) return;
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) root.setEarbudsState(o);
                } catch (e) {}
            }
        }
    }
    function earbudsAction(subcmd, arg) {
        root.lastEarbudsActMs = Date.now();
        var next = Object.assign({}, root.earbudsState);
        if (subcmd === "set-mode") {
            next.noiseControl = String(arg);
            root.earbudsState = next;
            Quickshell.execDetached(["python3", root.earbudsCtlScript, "set-mode", String(arg)]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "set-eq") {
            next.eqPreset = String(arg);
            root.earbudsState = next;
            Quickshell.execDetached(["python3", root.earbudsCtlScript, "set-eq", String(arg)]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-touch") {
            var nextLock = !next.touchLock;
            next.touchLock = nextLock;
            root.earbudsState = next;
            Quickshell.execDetached(["python3", root.earbudsCtlScript, "toggle-touch", nextLock ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-latency") {
            var nextLat = !next.lowLatency;
            next.lowLatency = nextLat;
            root.earbudsState = next;
            Quickshell.execDetached(["python3", root.earbudsCtlScript, "toggle-latency", nextLat ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-360") {
            var next360 = !next.spatial360;
            next.spatial360 = next360;
            root.earbudsState = next;
            Quickshell.execDetached(["python3", root.earbudsCtlScript, "toggle-360", next360 ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        var cmd = ["python3", root.earbudsCtlScript, subcmd];
        if (arg !== undefined) cmd.push(String(arg));
        hubEarbudsActProc.command = cmd;
        hubEarbudsActProc.running = true;
    }
    Process {
        id: hubEarbudsActProc
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && o.name !== undefined) root.setEarbudsState(o);
                } catch (e) {}
            }
        }
    }
    Timer {
        id: hubSyncT
        interval: 1600
        onTriggered: {
            root.refreshDiscord();
            root.refreshEarbuds();
        }
    }
    function refreshHubAll() {
        refreshDiscord();
        refreshEarbuds();
    }
    // outside the popover the bar shows Discord only during a call (live activity, hub dot); a call always has PipeWire streams
    function shouldPollDiscord(popOpen, hasDiscordStreams, prevInCall) {
        return !!(popOpen || hasDiscordStreams || prevInCall);
    }
    // btAudio = connected devices that may be audio (BluetoothModel.connectedAudioCount): a BT mouse or keyboard alone does not poll
    function shouldPollEarbuds(popOpen, btOn, btAudio, prevConnected) {
        return !!(popOpen || (btOn && btAudio > 0) || prevConnected);
    }
    // PERF-114: the periodic read is left only for what has no event: the earbuds' own battery / mode (RFCOMM) while the hub
    // shows them, and a window-less Discord client. Calls, mute / deafen and Bluetooth (dis)connects arrive as events.
    Timer {
        interval: 3000
        repeat: true
        running: root.barEnabled && root.showAudioHub && !root.gaming
                 && (root.shouldPollDiscord(root.discordNeedsPoll, false, false)
                     || (root.hubOpenCount > 0 && root.shouldPollEarbuds(false, root.btOn, root.btConnectedAudio, !!root.earbudsState.connected)))
        onTriggered: {
            if (root.discordNeedsPoll) root.refreshDiscord();
            if (root.hubOpenCount > 0 && root.shouldPollEarbuds(false, root.btOn, root.btConnectedAudio, !!root.earbudsState.connected)) root.refreshEarbuds();
        }
    }
    // a Bluetooth audio device (dis)connecting is a BlueZ signal: read the earbuds once instead of polling for it
    function earbudsEvent() {
        var popOpen = root.hubOpenCount > 0;
        if (root.barEnabled && root.showAudioHub && !root.gaming
            && root.shouldPollEarbuds(popOpen, root.btOn, root.btConnectedAudio, !!root.earbudsState.connected)) earbudsEvT.restart();
    }
    onBtConnectedAudioChanged: earbudsEvent()
    onBtOnChanged: earbudsEvent()
    Timer { id: earbudsEvT; interval: 800; onTriggered: root.refreshEarbuds() }

    // wifi status comes from Quickshell's NetworkManager binding (D-Bus signals), so the bar updates on
    // changes instead of polling nmcli every 20 s. The popover's network list is still read on demand.
    readonly property var wifiDevice: {
        var ds = omValues(Networking.devices);
        for (var i = 0; i < ds.length; i++) if (ds[i].type === DeviceType.Wifi) return ds[i];
        return null;
    }
    readonly property var wifiNetwork: {
        if (!wifiDevice) return null;
        var ns = wifiDevice.networks.values || [];
        for (var i = 0; i < ns.length; i++) if (ns[i].connected) return ns[i];
        return null;
    }
    readonly property bool wifiActual: Networking.wifiEnabled
    property int wifiOpt: -1                   // optimistic state: -1 = follow NM, 0 = off, 1 = on
    property int wifiOptSeq: 0
    readonly property bool wifiOn: wifiOpt >= 0 ? (wifiOpt === 1) : wifiActual
    Timer { id: wifiOptTimer; interval: 4000; onTriggered: root.wifiOpt = -1 }
    onWifiActualChanged: if (wifiOpt >= 0 && wifiActual === (wifiOpt === 1)) { wifiOpt = -1; wifiOptTimer.stop(); }
    Process {
        id: wifiToggleProc
        property int seq: 0
        onExited: (code) => { if (code !== 0 && seq === root.wifiOptSeq) { root.wifiOpt = -1; wifiOptTimer.stop(); } }
    }
    property string wifiSsid: wifiNetwork ? String(wifiNetwork.name || "") : ""
    property int wifiSignal: wifiNetwork && wifiNetwork.signalStrength !== undefined ? Math.round(wifiNetwork.signalStrength) : 0
    property string wifiIp: wifiDevice ? String(wifiDevice.address || "") : ""
    property bool ethernetUp: {                // a wired connection is up (shown with Apple's <···> symbol when Wi-Fi isn't in use)
        var ds = omValues(Networking.devices);
        for (var i = 0; i < ds.length; i++) if (ds[i].type === DeviceType.Wired && ds[i].connected) return true;
        return false;
    }
    readonly property bool showEthernet: ethernetUp && wifiSsid === ""
    readonly property int wifiLevel: !wifiOn ? 0 : (wifiSsid === "" ? 0 : (wifiSignal > 66 ? 3 : (wifiSignal > 33 ? 2 : 1)))
    function toggleWifi() {
        var want = !root.wifiOn;
        var s = ++root.wifiOptSeq;
        ++root.airplaneOptSeq;
        root.wifiOpt = want ? 1 : 0;
        wifiOptTimer.restart();
        if (Networking.backend !== NetworkBackendType.None) {
            Networking.wifiEnabled = want;
        } else {
            var cmd = ["nmcli", "radio", "wifi", want ? "on" : "off"];
            if (!wifiToggleProc.running) {
                wifiToggleProc.seq = s;
                wifiToggleProc.command = cmd;
                wifiToggleProc.running = true;
            } else {
                Quickshell.execDetached(cmd);
            }
        }
    }

    // wifi network list (feeds the Wi-Fi popover)
    property var wifiNets: []                  // [{ ssid, signal, secure, inUse, saved }]
    property bool wifiScanning: false
    property string wifiBusy: ""               // ssid currently being joined
    property string wifiError: ""
    function sigLevel(s) { return s > 66 ? 3 : (s > 33 ? 2 : 1); }
    function nmErr(t) {
        var s = (t || "").trim().split("\n")[0].replace(/^Error:\s*/, "");
        if (/secrets were required|no secrets|password/i.test(s)) return "Incorrect password.";
        if (/no network with ssid|not found/i.test(s)) return "Network not found.";
        return s !== "" ? s : "Couldn't join the network.";
    }
    function scanWifi() {
        if (wifiListProc.running) return;
        wifiScanning = true;
        wifiListProc.running = true;
    }
    Process {
        id: wifiListProc
        command: ["sh", "-c",
            "nmcli dev wifi rescan >/dev/null 2>&1; "
            + "nmcli -t -f NAME,TYPE connection show 2>/dev/null | sed -n 's/:802-11-wireless$//p' | sed 's/^/S:/'; "
            + "nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY dev wifi list --rescan no 2>/dev/null | sed 's/^/N:/'"]
        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.split("\n"), saved = {}, best = {}, i, f;
                for (i = 0; i < lines.length; i++) {
                    if (lines[i].indexOf("S:") === 0) saved[MenuBar.splitNm(lines[i].substring(2))[0]] = true;
                }
                for (i = 0; i < lines.length; i++) {
                    if (lines[i].indexOf("N:") !== 0) continue;
                    f = MenuBar.splitNm(lines[i].substring(2));
                    if (f.length < 4 || f[1] === "") continue;
                    var ssid = f[1], sig = parseInt(f[2]) || 0, sec = f[3];
                    var n = { ssid: ssid, signal: sig, secure: (sec !== "" && sec !== "--"),
                              inUse: f[0] === "*", saved: saved[ssid] === true };
                    var o = best[ssid];
                    if (!o) best[ssid] = n;
                    else {
                        if (n.signal > o.signal) o.signal = n.signal;
                        if (n.inUse) o.inUse = true;
                    }
                }
                var arr = [];
                for (var k in best) arr.push(best[k]);
                arr.sort(function (a, b) {
                    if (a.inUse !== b.inUse) return a.inUse ? -1 : 1;
                    return b.signal - a.signal;
                });
                if (JSON.stringify(arr) !== JSON.stringify(root.wifiNets)) root.wifiNets = arr;
                root.wifiScanning = false;
            }
        }
        onExited: root.wifiScanning = false
    }
    function connectWifi(ssid, pw) {
        if (wifiConnProc.running) return;
        wifiError = "";
        wifiBusy = ssid;
        // The password travels via the environment and nmcli's stdin (--ask), never via argv where `ps` shows it.
        wifiConnProc.environment = (pw && pw !== "") ? { MACBAR_WIFI_PW: pw } : ({});
        wifiConnProc.command = ["sh", "-c", wifiConnProc.connScript, "sh", ssid];
        wifiConnProc.running = true;
    }
    Process {
        id: wifiConnProc
        readonly property string connScript: 'if [ -n "${MACBAR_WIFI_PW:-}" ]; then\n'
            + '  pw="$MACBAR_WIFI_PW"; unset MACBAR_WIFI_PW\n'
            + '  printf \'%s\\n\' "$pw" | nmcli --wait 25 --ask dev wifi connect "$1"\n'
            + 'else\n'
            + '  exec nmcli --wait 25 dev wifi connect "$1"\n'
            + 'fi'
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") root.wifiError = root.nmErr(text) }
        onExited: (code, status) => {
            wifiConnProc.environment = ({});
            root.wifiBusy = "";
            if (code !== 0 && root.wifiError === "") root.wifiError = "Couldn't join the network.";
            if (code === 0) root.wifiError = "";
            wifiAfter.restart();
        }
    }
    function disconnectWifi() {
        sh("nmcli -t -f DEVICE,TYPE dev | grep ':wifi$' | cut -d: -f1 | head -n1 | xargs -r nmcli dev disconnect");
        wifiAfter.restart();
    }
    Timer { id: wifiAfter; interval: 1200; onTriggered: { root.scanWifi(); root.refreshConnections(); } }
    function refreshConnections() { if (!connProc.running) connProc.running = true; }
    Process {
        id: connProc
        command: ["sh", "-c", "nmcli -t -f NAME,TYPE,DEVICE connection show 2>/dev/null"]
        stdout: StdioCollector {
            onStreamFinished: {
                var rows = [], lines = text.split("\n");
                for (var i = 0; i < lines.length; i++) {
                    if (!lines[i]) continue;
                    var f = MenuBar.splitNm(lines[i]);
                    if (f.length < 3) continue;
                    var type = f[1];
                    if (type !== "vpn" && type !== "wireguard" && type !== "802-3-ethernet") continue;
                    var dev = (f[2] === "--" || f[2] === "") ? "" : f[2];
                    rows.push({ name: f[0], type: type, device: dev, active: dev !== "" });
                }
                rows.sort(function (a,b) { return (b.active?1:0)-(a.active?1:0); });
                root.otherConnections = rows;
                if (!connToggleProc.running && root.connPending.length > 0) {
                    root.connPending = [];
                    connPendingTimer.stop();
                }
            }
        }
    }
    property var connPending: []               // [{ name, target }] optimistic active bool while nmcli runs
    function connPendingEntry(name) {
        for (var i = 0; i < connPending.length; i++) if (connPending[i].name === name) return connPending[i];
        return null;
    }
    Timer { id: connPendingTimer; interval: 10000; onTriggered: { root.connPending = []; root.refreshConnections(); } }
    Process {
        id: connToggleProc
        property string connName: ""
        onExited: (code) => {
            var nm = connName;
            connName = "";
            if (code !== 0 && nm !== "") {
                root.connPending = root.connPending.filter(function (x) { return x.name !== nm; });
            }
            root.refreshConnections();
        }
    }
    function toggleConnection(c) {
        if (!c || !c.name) return;
        var ent = connPendingEntry(c.name);
        var curActive = ent !== null ? ent.target : !!c.active;
        var want = !curActive;
        connPending = connPending.filter(function (x) { return x.name !== c.name; }).concat([{ name: c.name, target: want }]);
        connPendingTimer.restart();
        var args = curActive ? ["nmcli", "connection", "down", "id", c.name] : ["nmcli", "connection", "up", "id", c.name];
        if (!connToggleProc.running) {
            connToggleProc.connName = c.name;
            connToggleProc.command = args;
            connToggleProc.running = true;
        } else {
            Quickshell.execDetached(args);
            connectionRefresh.restart();
        }
    }
    Timer { id: connectionRefresh; interval: 1200; onTriggered: root.refreshConnections() }

    // ═════════════ BLUETOOTH ═════════════
    // Bluetooth status comes from Quickshell's BlueZ binding (D-Bus signals), no busctl poll.
    readonly property bool btActual: adapterEnabled(Bluetooth)
    property int btOpt: -1                     // optimistic state: -1 = follow BlueZ, 0 = off, 1 = on
    property int btOptSeq: 0
    readonly property bool btOn: btOpt >= 0 ? (btOpt === 1) : btActual
    Timer { id: btOptTimer; interval: 5000; onTriggered: root.btOpt = -1 }
    onBtActualChanged: if (btOpt >= 0 && btActual === (btOpt === 1)) { btOpt = -1; btOptTimer.stop(); }
    Process {
        id: btToggleProc
        property int seq: 0
        onExited: (code) => { if (code !== 0 && seq === root.btOptSeq) { root.btOpt = -1; btOptTimer.stop(); } }
    }
    readonly property int btConnected: BluetoothModel.connectedCount(omValues(Bluetooth.devices))
    readonly property int btConnectedAudio: BluetoothModel.connectedAudioCount(omValues(Bluetooth.devices))
    readonly property string btConnectedName: BluetoothModel.connectedName(omValues(Bluetooth.devices), I18n.tr)
    property bool btScanning: false
    readonly property var btDevices: BluetoothModel.entries(omValues(Bluetooth.devices), root.btIconFor)
    property string btBusy: ""             // mac of device currently connecting/disconnecting
    property string btError: ""

    function btIconFor(name) {
        var n = (name || "").toLowerCase();
        if (n.indexOf("headphone") >= 0 || n.indexOf("headset") >= 0 || n.indexOf("earbud") >= 0 || n.indexOf("airpod") >= 0 || n.indexOf("buds") >= 0 || n.indexOf("wh-") >= 0 || n.indexOf("wf-") >= 0) return "headphones";
        if (n.indexOf("mouse") >= 0 || n.indexOf("trackpad") >= 0 || n.indexOf("magic mouse") >= 0) return "mouse";
        if (n.indexOf("keyboard") >= 0 || n.indexOf("keychron") >= 0) return "keyboard";
        if (n.indexOf("speaker") >= 0 || n.indexOf("soundbar") >= 0 || n.indexOf("echo") >= 0 || n.indexOf("homepod") >= 0) return "speaker";
        if (n.indexOf("controller") >= 0 || n.indexOf("gamepad") >= 0 || n.indexOf("xbox") >= 0 || n.indexOf("dualshock") >= 0 || n.indexOf("dualsense") >= 0) return "gamepad";
        if (n.indexOf("phone") >= 0 || n.indexOf("iphone") >= 0 || n.indexOf("galaxy") >= 0 || n.indexOf("pixel") >= 0) return "phone";
        return "bluetooth";
    }

    // Discovery only lasts while bluetoothctl stays alive (BlueZ stops it when the client exits), so "scan on" has to
    // run for a while with --timeout instead of being fired and forgotten.
    function scanBt() {
        if (!root.btOn || btScanProc.running) return;
        root.btScanning = true;
        btScanProc.running = true;
    }
    Process {
        id: btScanProc
        command: ["sh", "-c", "bluetoothctl --timeout 10 scan on >/dev/null 2>&1 </dev/null; exit 0"]
        onExited: root.btScanning = false
    }

    function connectBt(mac, connected) {
        if (btActionProc.running || !mac) return;
        root.btError = "";
        root.btBusy = mac;
        if (connected) {
            btActionProc.command = ["sh", "-c", "timeout 20 bluetoothctl disconnect \"$1\" >/dev/null 2>&1 </dev/null; exit 0", "sh", mac];
        } else {
            // pair first when needed (with a simple agent, no PIN prompt), trust, then connect
            btActionProc.command = ["sh", "-c",
                "d=\"$1\"; "
                + "fail() { m=$(printf '%s\\n' \"$1\" | grep -iE 'fail|error|not available|timeout|rejected|canceled' | tail -n1); "
                + "[ -n \"$m\" ] || m=\"$2\"; echo \"$m\" >&2; exit 1; }; "
                + "if ! bluetoothctl info \"$d\" 2>/dev/null </dev/null | grep -qE 'Paired: yes|Bonded: yes'; then "
                + "o=$(timeout 45 bluetoothctl --agent NoInputNoOutput pair \"$d\" 2>&1 </dev/null); "
                + "printf '%s\\n' \"$o\" | grep -qi 'Pairing successful' || fail \"$o\" 'Could not pair. Put the device in pairing mode and try again.'; "
                + "fi; "
                + "bluetoothctl trust \"$d\" >/dev/null 2>&1 </dev/null; "
                + "o=$(timeout 25 bluetoothctl connect \"$d\" 2>&1 </dev/null); "
                + "printf '%s\\n' \"$o\" | grep -qi 'Connection successful' || fail \"$o\" 'Could not connect to the device.'",
                "sh", mac];
        }
        btActionProc.running = true;
        btActionWatchdog.restart();      // a stuck bluetoothctl must not block further clicks forever
    }
    Process {
        id: btActionProc
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") root.btError = text.trim(); }
        onExited: (code, status) => {
            btActionWatchdog.stop();
            root.btBusy = "";
            if (code !== 0 && root.btError === "") root.btError = "Failed to connect to device.";
        }
    }
    Timer {
        id: btActionWatchdog
        interval: 90000
        onTriggered: {
            if (!btActionProc.running) return;
            btActionProc.running = false;
            root.btBusy = "";
            if (root.btError === "") root.btError = "Bluetooth action timed out.";
        }
    }

    // power: a soft-blocked adapter (rfkill, e.g. after Airplane Mode) refuses "power on", so unblock it first
    function toggleBt() {
        var want = !root.btOn;
        var s = ++root.btOptSeq;
        ++root.airplaneOptSeq;
        root.btOpt = want ? 1 : 0;
        btOptTimer.restart();
        var cmd = ["sh", "-c",
            want ? "rfkill unblock bluetooth 2>/dev/null; sleep 0.3; bluetoothctl power on"
                 : "bluetoothctl power off"];
        if (!btToggleProc.running) {
            btToggleProc.seq = s;
            btToggleProc.command = cmd;
            btToggleProc.running = true;
        } else {
            Quickshell.execDetached(cmd);
        }
    }
    readonly property bool airplane: !wifiOn && !btOn
    property int airplaneOptSeq: 0
    Process {
        id: airplaneToggleProc
        property int seq: 0
        onExited: (code) => {
            if (code !== 0 && seq === root.airplaneOptSeq) {
                root.wifiOpt = -1; root.btOpt = -1;
                wifiOptTimer.stop(); btOptTimer.stop();
            }
        }
    }
    function toggleAirplane() {
        var turningOff = root.airplane;
        var s = ++root.airplaneOptSeq;
        ++root.wifiOptSeq;
        ++root.btOptSeq;
        root.wifiOpt = turningOff ? 1 : 0;
        root.btOpt = turningOff ? 1 : 0;
        wifiOptTimer.restart();
        btOptTimer.restart();
        var cmd = ["sh", "-c", turningOff ? "rfkill unblock all; sleep 0.5; bluetoothctl power on" : "rfkill block all"];
        if (!airplaneToggleProc.running) {
            airplaneToggleProc.seq = s;
            airplaneToggleProc.command = cmd;
            airplaneToggleProc.running = true;
        } else {
            Quickshell.execDetached(cmd);
        }
    }

    property real brightness: 0.5
    property string brightMode: "bl"      // "bl" = laptop backlight (brightnessctl), "ddc" = external monitor (ddcutil), "none"
    property real brightPending: -1       // value waiting for the running write to finish (DDC writes are slow)
    property bool brightKnown: false      // a first reading exists (DDC monitors are read ONCE: the bus is slow and a read can hitch the GPU)
    function refreshBrightness() {
        if (brightMode === "ddc" && brightKnown) return;
        // DDC reads take ~a second and fight with writes, so skip them while a write is in flight or queued
        if (brightProc.running || brightSet.running || brightApply.running || brightPending >= 0) return;
        if (brightMode === "bl" && brightDev !== "") {
            blCurFile.reload(); blMaxFile.reload();
            var p = backlightPct(parseInt(blCurFile.text()), parseInt(blMaxFile.text()));
            if (p >= 0) { if (p !== Math.round(brightness * 100)) brightness = p / 100; return; }
            brightDev = "";                                               // device gone: ask the script again
        }
        brightProc.running = true;
    }
    // laptop backlight is read in-process from sysfs once the script has named the device (no sh + brightnessctl every tick);
    // the percent is rounded like `brightnessctl -m` (float math, roundf), so the value matches the script's
    function backlightPct(cur, max) {
        if (isNaN(cur) || isNaN(max) || max <= 0 || cur < 0) return -1;
        return Math.round(Math.fround(Math.fround(Math.fround(cur) / Math.fround(max)) * 100));
    }
    property string brightDev: ""
    FileView { id: blCurFile; path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/brightness" : ""; preload: false; blockAllReads: true; printErrors: false }
    FileView { id: blMaxFile; path: root.brightDev ? "/sys/class/backlight/" + root.brightDev + "/max_brightness" : ""; preload: false; blockAllReads: true; printErrors: false }
    Timer { interval: 700; running: true; onTriggered: root.refreshBrightness() }     // the one reading at start-up
    Process {
        id: brightProc
        command: ["sh", root.brightScript, "get"]
        stdout: StdioCollector {
            onStreamFinished: {
                var f = text.trim().split(" ");
                if (f.length < 2) return;
                root.brightMode = f[0];
                root.brightKnown = true;
                root.brightDev = f[0] === "bl" && /^[A-Za-z0-9_.:-]+$/.test(f[2] || "") ? f[2] : "";
                var p = parseInt(f[1]);
                if (!isNaN(p) && f[0] !== "none" && p !== Math.round(root.brightness * 100)) root.brightness = p / 100;
            }
        }
    }
    Process {
        id: brightSet
        property int pct: 50
        command: ["sh", root.brightScript, "set", String(pct)]
        onRunningChanged: if (!running && root.brightPending >= 0) {
            pct = Math.round(root.brightPending * 100);
            root.brightPending = -1;
            running = true;
        }
    }
    Timer {
        id: brightApply
        interval: 40
        onTriggered: {
            var v = Math.max(1, Math.round(root.brightness * 100));
            if (brightSet.running) root.brightPending = v / 100;
            else { brightSet.pct = v; brightSet.running = true; }
        }
    }
    function setBrightness(v) { osdQuiet("brightness", 1800); brightness = Math.max(0.01, Math.min(1, v)); brightApply.restart(); }
    onBrightnessChanged: showOsd("brightness", brightness)
    // hardware keys: like the sliders, but the on-screen display is shown (no quiet window)
    function hwVolume(d) {
        if (!sink || !sink.audio) return;
        var v = Math.max(0, Math.min(1, Math.round((sink.audio.volume + d) * 100) / 100));
        if (d > 0) sink.audio.muted = false;
        sink.audio.volume = v;
        showOsd("volume", sink.audio.muted ? 0 : v);
    }
    function hwMute() {
        if (!sink || !sink.audio) return;
        sink.audio.muted = !sink.audio.muted;
        showOsd("volume", sink.audio.muted ? 0 : sink.audio.volume);
    }
    function hwMicMute() {
        if (!micSource || !micSource.audio) return;
        micSource.audio.muted = !micSource.audio.muted;
        showOsd("micmute", micSource.audio.muted ? 0 : 1);
    }
    function hwBrightness(d) {
        brightness = Math.max(0.01, Math.min(1, Math.round((brightness + d) * 100) / 100));
        brightApply.restart();
        showOsd("brightness", brightness);
    }
    Timer { interval: root.popCount > 0 ? 2500 : 8000; repeat: true; running: root.barEnabled && !root.gaming && root.brightMode === "bl"; onTriggered: root.refreshBrightness() }
    // Caps Lock key (IPC hardware capsLock, a non-consuming release bind in macshell.lua): read the new state once, no polling
    function hwCapsLock() { if (!capsProc.running) capsProc.running = true; }
    Process {
        id: capsProc
        command: ["hyprctl", "-j", "devices"]
        stdout: StdioCollector {
            onStreamFinished: {
                var on = OsdKinds.capsFromDevices(text);
                if (on !== null) root.showOsd("caps", on ? 1 : 0);
            }
        }
    }

    // ═════════════ KEYBOARD BRIGHTNESS (Control Center module) ═════════════
    property real kbBrightness: 0.0
    property bool kbBrightAvailable: false
    property string kbBrightDevice: ""
    function refreshKbBrightness() { if (!kbBrightProc.running) kbBrightProc.running = true; }
    // keyboard-backlight keys (IPC hardware kbdBrightnessUp/Down): the first press finds the LED device, then steps it
    property real kbPendingStep: 0
    function hwKbdBrightness(d) {
        if (!kbBrightAvailable || kbBrightDevice === "") { kbPendingStep += d; refreshKbBrightness(); return; }
        setKbBrightness(Math.round((kbBrightness + d) * 100) / 100);
        showOsd("kbd", kbBrightness);
    }
    function setKbBrightness(v) {
        kbBrightness = Math.max(0, Math.min(1, v));
        if (!kbBrightAvailable || kbBrightDevice === "") return;
        kbBrightApply.restart();
    }
    Timer {
        id: kbBrightApply
        interval: 45
        onTriggered: {
            var pct = Math.round(root.kbBrightness * 100);
            Quickshell.execDetached(["brightnessctl", "-d", root.kbBrightDevice, "set", pct + "%"]);
        }
    }
    Process {
        id: kbBrightProc
        command: ["sh", "-c",
            "dev=$(brightnessctl -l -c leds 2>/dev/null | sed -n \"s/^Device '\\([^']*kbd[^']*\\)'.*/\\1/ip\" | head -n1); " +
            "[ -z \"$dev\" ] && dev=$(brightnessctl -l -c leds 2>/dev/null | sed -n \"s/^Device '\\([^']*keyboard[^']*\\)'.*/\\1/ip\" | head -n1); " +
            "if [ -n \"$dev\" ]; then cur=$(brightnessctl -d \"$dev\" g 2>/dev/null || echo 0); max=$(brightnessctl -d \"$dev\" m 2>/dev/null || echo 1); printf '%s\\t%s\\t%s\\n' \"$dev\" \"$cur\" \"$max\"; fi"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("\t");
                if (p.length >= 3 && p[0] !== "") {
                    root.kbBrightDevice = p[0];
                    root.kbBrightAvailable = true;
                    var cur = Number(p[1]) || 0, max = Math.max(1, Number(p[2]) || 1);
                    root.kbBrightness = Math.max(0, Math.min(1, cur / max));
                    var step = root.kbPendingStep;
                    root.kbPendingStep = 0;
                    if (step !== 0) root.hwKbdBrightness(step);
                } else {
                    root.kbBrightAvailable = false;
                    root.kbBrightDevice = "";
                    root.kbPendingStep = 0;     // no backlight LED: the key does nothing, no OSD
                }
            }
        }
    }
    // No start-up probe: Control Center and the Hub refresh this the first time they become visible (see `cc` / `hubPop`).

    // ═════════════ SCREEN MIRRORING / DISPLAY CASTING (Control Center module) ═════════════
    property string mirrorSource: ""
    property string mirrorDest: ""
    readonly property bool mirroringActive: mirrorSource !== "" && mirrorDest !== ""
    // the mirrored output's mode/position/scale before mirroring, restored by stopMirroring (BUG-013; Hyprland 0.55+ Lua rules)
    property var mirrorPrevMon: null
    function mirrorMonitors(srcName, dstName) {
        if (!srcName || !dstName || srcName === dstName) return;
        if (mirrorDest !== "" && mirrorDest !== dstName) stopMirroring();
        if (mirrorDest !== dstName) {
            var ms = Hyprland.monitors.values, prev = null;
            for (var i = 0; i < ms.length; i++) if (ms[i].name === dstName) prev = ms[i].lastIpcObject || null;
            mirrorPrevMon = prev ? { width: prev.width, height: prev.height, refreshRate: prev.refreshRate, x: prev.x, y: prev.y,
                                     scale: prev.scale, transform: prev.transform } : null;
        }
        mirrorSource = srcName;
        mirrorDest = dstName;
        Quickshell.execDetached(["hyprctl", "eval", MenuBar.monitorRuleLua(dstName, null, srcName)]);
    }
    function stopMirroring() {
        if (mirrorDest !== "") {
            Quickshell.execDetached(["hyprctl", "eval", MenuBar.monitorRuleLua(mirrorDest, mirrorPrevMon, "")]);
        }
        mirrorSource = "";
        mirrorDest = "";
        mirrorPrevMon = null;
    }
    function launchCastTool(tool) {
        if (tool === "wl-mirror") {
            var fm = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "";
            Quickshell.execDetached(["sh", "-c", "command -v wl-mirror >/dev/null 2>&1 && exec wl-mirror \"$1\" || notify-send 'Screen Mirroring' 'Install wl-mirror to mirror into a window'", "sh", fm]);
        } else if (tool === "scrcpy") {
            Quickshell.execDetached(["sh", "-c", "command -v scrcpy >/dev/null 2>&1 && exec scrcpy || notify-send 'Screen Mirroring' 'Install scrcpy for phone mirroring'"]);
        } else if (tool === "cast") {
            Quickshell.execDetached(["sh", "-c", "command -v gnome-network-displays >/dev/null 2>&1 && exec gnome-network-displays || notify-send 'Screen Mirroring' 'Install gnome-network-displays for Miracast / Wi-Fi display'"]);
        }
    }

    // ═════════════ AIRDROP / NEARBY SHARE (Control Center module) ═════════════
    property string airdropTool: ""
    property bool airdropActive: false
    function refreshAirDrop() { if (!airdropProbe.running) airdropProbe.running = true; }
    Process {
        id: airdropProbe
        command: ["sh", "-c",
            "t=''; for c in localsend localsend_app kdeconnect-cli warpinator; do command -v \"$c\" >/dev/null 2>&1 && { t=\"$c\"; break; }; done; " +
            "on=0; if [ \"$t\" = localsend ] || [ \"$t\" = localsend_app ]; then { pgrep -x localsend || pgrep -x localsend_app; } >/dev/null 2>&1 && on=1; " +
            "elif [ \"$t\" = kdeconnect-cli ]; then pgrep -x kdeconnectd >/dev/null 2>&1 && on=1; " +
            "elif [ \"$t\" = warpinator ]; then pgrep -f warpinator >/dev/null 2>&1 && on=1; fi; " +
            "printf '%s\\t%s\\n' \"$t\" \"$on\""]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("\t");
                root.airdropTool = p[0] || "";
                root.airdropActive = p.length >= 2 && p[1] === "1";
            }
        }
    }
    // No start-up probe: Control Center and the Hub refresh this the first time they become visible (see `cc` / `hubPop`).
    Timer { id: airdropRecheck; interval: 2000; onTriggered: root.refreshAirDrop() }      // the daemon's real state after a toggle
    function toggleAirDrop() {
        if (airdropTool === "") {
            Quickshell.execDetached(["notify-send", "AirDrop", "Install LocalSend, KDE Connect, or Warpinator for nearby file sharing"]);
            return;
        }
        // stop only the app itself by its process name, not every process whose command line mentions it (BUG-023)
        if (airdropTool === "localsend" || airdropTool === "localsend_app") {
            if (airdropActive) {
                Quickshell.execDetached(["pkill", "-x", "localsend|localsend_app"]);
                airdropActive = false;
            } else {
                Quickshell.execDetached([airdropTool]);
                airdropActive = true;
            }
        } else if (airdropTool === "kdeconnect-cli") {
            // the switch is the KDE Connect daemon: off stops it, on starts it (D-Bus activation through kdeconnect-cli) (BUG-024)
            if (airdropActive) Quickshell.execDetached(["pkill", "-x", "kdeconnectd"]);
            else Quickshell.execDetached(["kdeconnect-cli", "--refresh"]);
            airdropActive = !airdropActive;
            airdropRecheck.restart();
        } else if (airdropTool === "warpinator") {
            if (airdropActive) { Quickshell.execDetached(["pkill", "-f", "warpinator"]); airdropActive = false; }
            else { Quickshell.execDetached(["warpinator"]); airdropActive = true; }
        }
    }

    // ═════════════ KEYBOARD LAYOUT ═════════════
    // Hyprland's event gives an immediate update; a small reconciliation poll handles dropped events and
    // keyboards whose active keymap changes without a usable activelayout payload.
    readonly property var kbNames: ({
        us: "English (US)", gb: "English (UK)", ca: "Canadian", au: "English (Australian)", ie: "Irish", in: "Indian",
        ru: "Russian", ua: "Ukrainian", by: "Belarusian", bg: "Bulgarian", rs: "Serbian", hr: "Croatian", si: "Slovenian", mk: "Macedonian",
        de: "German", at: "German (Austria)", ch: "Swiss", fr: "French", be: "Belgian", es: "Spanish", latam: "Spanish (Latin American)",
        it: "Italian", pt: "Portuguese", br: "Portuguese (Brazil)", nl: "Dutch", se: "Swedish", no: "Norwegian", dk: "Danish", fi: "Finnish",
        is: "Icelandic", pl: "Polish", cz: "Czech", sk: "Slovak", hu: "Hungarian", ro: "Romanian", gr: "Greek", tr: "Turkish",
        il: "Hebrew", ara: "Arabic", ir: "Persian", pk: "Urdu", bd: "Bangla", th: "Thai", vn: "Vietnamese", jp: "Japanese", kr: "Korean",
        cn: "Chinese", tw: "Taiwanese", mn: "Mongolian", ge: "Georgian", am: "Armenian", kz: "Kazakh", ee: "Estonian", lv: "Latvian", lt: "Lithuanian"
    })
    readonly property var kbCodeAliases: ({
        "english": "EN", "us": "US", "uk": "GB", "united kingdom": "GB",
        "swedish": "SV", "svenska": "SV", "se": "SV",
        "german": "DE", "deutsch": "DE", "de": "DE",
        "french": "FR", "français": "FR", "fr": "FR",
        "spanish": "ES", "español": "ES", "es": "ES",
        "italian": "IT", "italiano": "IT", "it": "IT",
        "portuguese": "PT", "português": "PT", "pt": "PT",
        "russian": "RU", "русский": "RU", "ru": "RU",
        "ukrainian": "UA", "українська": "UA", "ua": "UA",
        "polish": "PL", "polski": "PL", "pl": "PL",
        "dutch": "NL", "nederlands": "NL", "nl": "NL",
        "norwegian": "NO", "norsk": "NO", "no": "NO",
        "danish": "DA", "dansk": "DA", "dk": "DA",
        "finnish": "FI", "suomi": "FI", "fi": "FI",
        "japanese": "JA", "jp": "JA",
        "korean": "KO", "kr": "KO",
        "chinese": "ZH", "cn": "ZH",
        "arabic": "AR", "ara": "AR",
        "hebrew": "HE", "il": "HE",
        "turkish": "TR", "tr": "TR",
        "greek": "EL", "gr": "EL"
    })
    function refreshKeyboardLayout() { if (!kbdProc.running) kbdProc.running = true; }
    // Layout switches are already event-driven (Hyprland activelayout/configreloaded -> kbEventRefresh);
    // keep only a low-frequency 60 s reconciliation fallback for external keyboard hotplug.
    Timer {
        id: kbReconcileTimer
        interval: 60000; repeat: true
        running: root.barEnabled && !root.gaming && root.barWidgetEnabled("keyboard") && root.kbLayouts.length > 1
        onTriggered: root.refreshKeyboardLayout()
    }
    Timer { id: kbEventRefresh; interval: 120; onTriggered: root.refreshKeyboardLayout() }
    Process {
        id: kbdProc
        command: ["hyprctl", "-j", "devices"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var d = JSON.parse(text), ks = d.keyboards || [], k = null, i;
                    for (i = 0; i < ks.length; i++) if (ks[i].main) { k = ks[i]; break; }
                    if (!k && ks.length) k = ks[0];
                    if (!k) return;
                    var codes = String(k.layout || "").split(",");
                    var list = [];
                    for (i = 0; i < codes.length; i++) {
                        var c = codes[i].trim();
                        if (c !== "") list.push({ code: c, name: root.kbNames[c] || c.toUpperCase() });
                    }
                    if (list.length <= 1) {
                        for (var j = 0; j < ks.length; j++) {
                            var otherCodes = String(ks[j].layout || "").split(",");
                            if (otherCodes.length > list.length) {
                                var olist = [];
                                for (var m = 0; m < otherCodes.length; m++) {
                                    var oc = otherCodes[m].trim();
                                    if (oc !== "") olist.push({ code: oc, name: root.kbNames[oc] || oc.toUpperCase() });
                                }
                                if (olist.length > list.length) { list = olist; k = ks[j]; }
                            }
                        }
                    }
                    root.kbMain = k.name || "";
                    root.kbLayouts = list;
                    root.kbSetActive(k.active_keymap || "", k.active_layout_index);
                    root.kbPrimed = true;
                } catch (err) { }
            }
        }
    }
    function kbSetActive(name, idx) {
        var L = kbLayouts, found = -1, i;
        var n = String(name || "").toLowerCase().trim();
        if (idx !== undefined && idx !== null && idx >= 0 && idx < L.length) found = idx;
        for (i = 0; found < 0 && i < L.length; i++) {
            if (L[i].name.toLowerCase() === n || L[i].code.toLowerCase() === n) found = i;
        }
        for (i = 0; found < 0 && i < L.length; i++) {
            var firstWord = L[i].name.toLowerCase().split(" ")[0];
            if (n !== "" && (n.indexOf(firstWord) === 0 || firstWord.indexOf(n) === 0)) found = i;
        }
        if (found >= 0) {
            kbIndex = found;
            keyboardLayout = L[found].code.substring(0, 2).toUpperCase();
        } else if (n !== "") {
            var words = n.split(/[\s,()_-]+/);
            var mapped = "";
            for (var w = 0; w < words.length; w++) {
                if (root.kbCodeAliases[words[w]]) { mapped = root.kbCodeAliases[words[w]]; break; }
            }
            keyboardLayout = mapped || String(name).replace(/[^A-Za-z]/g, "").substring(0, 2).toUpperCase() || "??";
        }
    }
    function switchKeyboardLayout(i) {
        var n = kbLayouts.length;
        if (n < 2) return;
        i = ((i % n) + n) % n;
        kbIndex = i; keyboardLayout = kbLayouts[i].code.substring(0, 2).toUpperCase();    // show it right away, the event confirms it
        Quickshell.execDetached(["hyprctl", "switchxkblayout", "all", String(i)]);
        kbEventRefresh.restart();
    }
    function cycleKeyboardLayout(step) { switchKeyboardLayout(kbIndex + (step === undefined ? 1 : step)); }
    function handleKbHyprEvent(name, data) {
        if (name === "activelayout") {
            var d = String(data || ""), c = d.indexOf(",");
            if (c < 0) return;
            var lay = d.substring(c + 1).trim();
            root.kbSetActive(lay, undefined);
            kbEventRefresh.restart();
        } else if (name === "configreloaded") {
            root.refreshKeyboardLayout();
            barRuleReload.restart();
        }
    }
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) { root.handleKbHyprEvent(name, data); }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) {
            if (!event || event.name === "screencast" || event.name === "screencastv2") return;
            root.handleKbHyprEvent(event.name, event.data);
        }
    }

    // ═════════════ PRIVACY INDICATORS ═════════════
    // Computed from the live PipeWire graph: a link only counts while it is Active, so the dots appear the moment an app starts
    // using the microphone / a camera / a screen-share and vanish as soon as it stops. No polling, no pw-dump.
    PwObjectTracker { objects: omValues(Pipewire.linkGroups) }
    function computePrivacy() {
        var mic = [], cam = [], share = [], L = omValues(Pipewire.linkGroups);
        function add(list, name) { if (list.indexOf(name) < 0) list.push(name); }
        for (var i = 0; i < L.length; i++) {
            var g = L[i];
            if (!g || g.state !== PwLinkState.Active) continue;
            var s = g.source, t = g.target;
            if (!s || !t || s.type === undefined) continue;
            var tp = t.properties || {}, sp = s.properties || {};
            var who = String(tp["application.name"] || tp["node.description"] || t.description || tp["node.name"] || t.name || "An app")
                .replace(/\s+(input|output)$/i, "");
            if ((t.type & PwNodeType.AudioInStream) === PwNodeType.AudioInStream) {
                // an app is recording from a real source (a monitor of a sink is "listening to the computer", not a microphone)
                if ((s.type & PwNodeType.Sink) !== 0) continue;
                if (String(tp["media.name"]).toLowerCase() === "peak detect" || String(tp["application.id"]).indexOf("pavucontrol") >= 0) continue;
                add(mic, who);
            } else if ((t.type & PwNodeType.Video) !== 0 && (s.type & PwNodeType.Video) !== 0) {
                var isCam = sp["device.api"] !== undefined || String(sp["media.role"]) === "Camera"
                            || String(sp["node.name"]).indexOf("v4l2") === 0 || String(sp["node.name"]).indexOf("libcamera") === 0;
                add(isCam ? cam : share, who);
            }
        }
        return { mic: mic, cam: cam, share: share };
    }
    readonly property var privacy: computePrivacy()
    readonly property bool privacyAny: privacy.mic.length > 0 || privacy.cam.length > 0 || privacy.share.length > 0 || recording
    readonly property var privacyDots: {
        var a = [];
        if (privacy.mic.length > 0) a.push("#FF9F0A");
        if (privacy.cam.length > 0) a.push("#30D158");
        if (privacy.share.length > 0 || recording) a.push("#BF5AF2");
        return a;
    }
    readonly property var privacyRows: {
        var a = [];
        if (privacy.mic.length > 0) a.push({ k: "mic", glyph: "mic", c: "#FF9F0A", title: I18n.tr("Microphone"), sub: privacy.mic.join(", ") });
        if (privacy.cam.length > 0) a.push({ k: "cam", glyph: "camera", c: "#30D158", title: "Camera", sub: privacy.cam.join(", ") });
        if (privacy.share.length > 0) a.push({ k: "share", glyph: "monitor", c: "#BF5AF2", title: I18n.tr("Screen Sharing"), sub: privacy.share.join(", ") });
        if (recording) a.push({ k: "rec", glyph: "monitor", c: "#BF5AF2", title: I18n.tr("Screen Recording"), sub: I18n.tr("Recording ") + recTime() });
        return a;
    }
    // ── screen recording ──
    // A recorder and the glass's live window captures all pull frames from Hyprland; together they made it cut our Wayland
    // connection ("invalid object NN") and the shell died. So the window captures sit out while recording (hub.captureQuiet),
    // the recorder starts only after they have settled, and it can never outlive the shell: before, every crash left a
    // wf-recorder behind that kept recording (that is where the extra wf-recorder processes came from).
    property bool recRun: false                 // wf-recorder is allowed to run (it follows `recording` after a short delay)
    property real recGuardUntil: 0
    Timer { id: recStartDelay; interval: 900; onTriggered: if (root.recording) root.recRun = true }
    Process {
        id: recordProc
        // assets/record.sh: wf-recorder on the focused monitor, with the microphone / system audio picked in Capture › Options
        command: ["sh", root.recordScript, root.recordFile, Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "",
            root.recordMicSource, root.recordSystemAudio ? "1" : "0"]
        running: root.recRun
        onExited: (code, status) => {
            root.recRun = false;
            if (root.recording) root.recording = false;
            Quickshell.execDetached(["sh", root.recordScript, "--cleanup"]);      // the temporary microphone + system audio mix
            Quickshell.execDetached(["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; rm -f \"$run/macbar-recorder.pid\"; if [ -s \"$1\" ]; then w=$(grep -m1 -e 'recording without' -e 'microphone only' \"$run/macbar-recorder.log\" 2>/dev/null); notify-send -a macbar 'Screen Recording Saved' \"$1${w:+ ($w)}\"; "
                + "elif ! command -v wf-recorder >/dev/null 2>&1; then notify-send -a macbar 'Screen Recording Failed' 'wf-recorder is not installed'; "
                + "else notify-send -a macbar 'Screen Recording Failed' \"$(grep -v '^\\s*$' \"$run/macbar-recorder.log\" 2>/dev/null | tail -n 2)\"; fi", "sh", root.recordFile]);
        }
    }
    function toggleRecording() {
        if (Date.now() < recGuardUntil) return;          // a double click must not start two recorders
        recGuardUntil = Date.now() + 1500;
        if (!recording) {
            recordFile = Quickshell.env("HOME") + "/Videos/Screen-Recording-" + Qt.formatDateTime(new Date(), "yyyyMMdd-HHmmss") + ".mp4";
            recSecs = 0;
            recording = true;                            // the glass captures go quiet right away ...
            recStartDelay.restart();                     // ... and the recorder follows once they have
        } else {
            recStartDelay.stop();
            recording = false;
            if (recRun) {
                // ask the recorder to finish (SIGINT: it writes the end of the file); recRun goes false when it has exited
                Quickshell.execDetached(["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; kill -INT \"$(cat \"$run/macbar-recorder.pid\" 2>/dev/null)\" 2>/dev/null || pkill -INT -x wf-recorder"]);
                recKill.restart();
            }
        }
    }
    Timer { id: recKill; interval: 10000; onTriggered: root.recRun = false }      // it did not finish by itself: stop the process
    Timer { interval: 1000; repeat: true; running: root.recRun; onTriggered: root.recSecs++ }
    // A recorder orphaned by an earlier crash of this shell would keep recording: finish it once at start-up. Only our own
    // recorder (the pid record.sh wrote, still a wf-recorder), never another wf-recorder that happens to be re-parented (BUG-004).
    Process {
        running: true
        command: ["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; p=$(cat \"$run/macbar-recorder.pid\" 2>/dev/null); "
            + "case \"$p\" in ''|*[!0-9]*) ;; *) [ \"$(cat \"/proc/$p/comm\" 2>/dev/null)\" = wf-recorder ] && kill -INT \"$p\";; esac; sh \"$1\" --cleanup; exit 0", "sh", root.recordScript]
    }
    function recTime() {
        var m = Math.floor(recSecs / 60), r = recSecs % 60;
        return m + ":" + (r < 10 ? "0" : "") + r;
    }

    // ── local live transcription (AI2-BUG-005 / AI2-PERF-001: persistent NDJSON push client, 0 per-second forks) ──
    property bool txClientFallback: false
    property bool txClientReady: false
    property bool txClientGotLine: false
    property bool txClientStopping: false
    property bool txSubscribed: false
    property int txSubReqId: 0
    property int txClientReqSeq: 0
    // AI3-BUG-009: track all in-flight start/stop/summary commands by id ({ id: { cmd, ts } }) with 15 s stale sweep.
    property var txInflightCmds: ({})
    property double txIgnoreRecordingUntilMs: 0
    property int txClientFailCount: 0
    property var txClientQueue: []

    function txParseJson(raw) {
        var lines = String(raw || "").trim().split("\n");
        for (var i = lines.length - 1; i >= 0; i--) {
            var line = lines[i].trim();
            if (line.charAt(0) !== "{") continue;
            try { return JSON.parse(line); } catch (err) { }
        }
        return null;
    }
    function txApplyStatus(o) {
        if (!o || typeof o !== "object") return;
        if (o.state !== undefined) txState = String(o.state);
        if (o.seconds !== undefined) txSecs = Math.max(0, Number(o.seconds) || 0);
        if (o.transcript !== undefined) txTranscript = String(o.transcript || "");
        if (o.summary !== undefined) txSummary = String(o.summary || "");
        if (o.file !== undefined) txFile = String(o.file || "");
        if (o.error !== undefined) txError = String(o.error || "");
        if (o.available !== undefined) txAvailable = !!o.available;
        if (o.summaryAvailable !== undefined) txSummaryAvailable = !!o.summaryAvailable;
        if (o.model !== undefined) txModel = String(o.model || "");
        if (o.dir !== undefined) txDir = String(o.dir || "");
        if (o.running !== undefined) txDaemonRunning = !!o.running;
    }
    function txClientQueuePush(payload) {
        var q = txClientQueue.slice();
        if (payload.cmd === "status" || payload.cmd === "subscribe") {
            for (var i = 0; i < q.length; i++) {
                if (q[i] && q[i].cmd === payload.cmd) return;
            }
        }
        q.push(payload);
        txClientQueue = q;
    }
    function txClientWriteObj(payload) {
        try {
            txClientProc.write(JSON.stringify(payload) + "\n");
            return true;
        } catch (e) {
            txClientReady = false;
            txSubscribed = false;
            txSubReqId = 0;
            if (payload.cmd !== "status" && payload.cmd !== "subscribe") txClientQueuePush(payload);
            if (txClientProc.running) txClientProc.running = false;
            return false;
        }
    }
    function txClientSend(payload) {
        var req = payload;
        var id = ++txClientReqSeq;
        req.id = id;
        var nextInflight = {};
        if (req.cmd === "start" || req.cmd === "stop" || req.cmd === "summary") {
            var now = Date.now();
            var curInflight = (root.txInflightCmds && typeof root.txInflightCmds === "object") ? root.txInflightCmds : {};
            var inflightKeys = Object.keys(curInflight);
            for (var ik = 0; ik < inflightKeys.length; ik++) {
                var k = inflightKeys[ik], ent = curInflight[k];
                if (ent && (now - Number(ent.ts || 0)) < 15000) nextInflight[k] = ent;
            }
            nextInflight[String(id)] = { cmd: req.cmd, ts: now };
            root.txInflightCmds = nextInflight;
            if (req.cmd === "stop") txIgnoreRecordingUntilMs = now + 500;
            else if (req.cmd === "start") txIgnoreRecordingUntilMs = 0;
        }
        txClientIdleTimer.stop();
        txClientRestartTimer.stop();
        if (!txClientProc.running) {
            txClientStopping = false;
            txClientReady = false;
            txClientGotLine = false;
            txSubscribed = false;
            txSubReqId = 0;
            txClientQueuePush(req);
            txClientProc.running = true;
            return id;
        }
        if (!txClientReady) {
            txClientQueuePush(req);
            return id;
        }
        txClientWriteObj(req);
        return id;
    }
    function txClientEnsureSubscribed() {
        if (txSubscribed || txClientFallback) return;
        for (var i = 0; i < txClientQueue.length; i++) {
            if (txClientQueue[i] && txClientQueue[i].cmd === "subscribe") return;
        }
        txSubscribed = true;
        txSubReqId = txClientSend({ cmd: "subscribe" });
    }
    function txClientStopIdle() {
        var activeInflight = (root.txInflightCmds && typeof root.txInflightCmds === "object") ? root.txInflightCmds : {};
        var now = Date.now();
        var activeKeys = Object.keys(activeInflight);
        for (var ai = 0; ai < activeKeys.length; ai++) {
            var aEnt = activeInflight[activeKeys[ai]];
            if (aEnt && (now - Number(aEnt.ts || 0)) < 15000) return;
        }
        if (txPopOpen || txRecording || txBusy || txClientQueue.length > 0) return;
        if (txClientProc.running) {
            txClientStopping = true;
            txClientReady = false;
            txSubscribed = false;
            txSubReqId = 0;
            root.txInflightCmds = ({});
            txClientProc.running = false;
        }
    }
    function txOnPopOpenChanged() {
        if (txPopOpen) {
            txClientIdleTimer.stop();
            txClientRestartTimer.stop();
            if (txClientFallback) { txRefresh(); return; }
            txClientFailCount = 0;
            txClientSend({ cmd: "status" });
        } else if (!txRecording && !txBusy && txClientQueue.length === 0 && txClientProc.running) {
            txClientIdleTimer.restart();
        }
    }
    onTxPopOpenChanged: txOnPopOpenChanged()
    onTxStateChanged: {
        if (!txPopOpen && !txRecording && !txBusy && txClientQueue.length === 0 && txClientProc.running)
            txClientIdleTimer.restart();
    }
    function txHandleClientLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        txClientGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object") return;
        function sweepInflight(now) {
            var next = {};
            var cur = (root.txInflightCmds && typeof root.txInflightCmds === "object") ? root.txInflightCmds : {};
            var keys = Object.keys(cur);
            var changed = false;
            for (var si = 0; si < keys.length; si++) {
                var sk = keys[si], se = cur[sk];
                if (se && (now - Number(se.ts || 0)) < 15000) next[sk] = se;
                else changed = true;
            }
            if (changed || !root.txInflightCmds || typeof root.txInflightCmds !== "object") root.txInflightCmds = next;
            return next;
        }
        function hasInflightCmd(cmd) {
            var active = sweepInflight(Date.now());
            var keys = Object.keys(active);
            for (var hi = 0; hi < keys.length; hi++) {
                if (active[keys[hi]] && active[keys[hi]].cmd === cmd) return true;
            }
            return false;
        }
        var remaining = {};
        var partial = {};
        if (msg.type === "ready") {
            txClientReady = true;
            txClientFailCount = 0;
            var queued = txClientQueue;
            txClientQueue = [];
            for (var i = 0; i < queued.length; i++) {
                if (!txClientWriteObj(queued[i])) break;
            }
            return;
        }
        if (msg.type === "event") {
            txDaemonRunning = true;
            var evState = String(msg.state || "");
            var now = Date.now();
            // AI3-BUG-009: only suppress stale `recording` state events while a `stop` command is in flight
            // (or during the post-stop grace window) — never during `start`/`summary`, and never live partials.
            if (evState === "recording" && (hasInflightCmd("stop") || (txState === "transcribing" && now < txIgnoreRecordingUntilMs))) {
                if (typeof msg.transcript === "string" && msg.transcript !== "" && msg.transcript.length >= txTranscript.length)
                    txTranscript = msg.transcript;
                return;
            }
            txApplyStatus(msg);
            if (!txPopOpen && !txRecording && !txBusy && txClientQueue.length === 0) txClientIdleTimer.restart();
            return;
        }
        if (msg.type === "done") {
            var mid = Number(msg.id || 0);
            if (msg.subscribe === true || (txSubReqId !== 0 && mid === txSubReqId)) {
                txSubscribed = false;
                txSubReqId = 0;
                if (msg.ok === false) {
                    txDaemonRunning = false;
                    if (txState === "transcribing" || txState === "summarizing" || txState === "recording") {
                        txState = "idle";
                        if (txError === "") txError = String(msg.error || "Transcription daemon stopped");
                    }
                }
                return;
            }
            var inflight = sweepInflight(Date.now());
            var midKey = String(mid);
            var matched = (mid !== 0 && inflight[midKey]) ? inflight[midKey] : null;
            var finishedCmd = "";
            var inflightKeys = Object.keys(inflight);
            var hasAnyOtherInflight = false;
            var hasNewerInflight = false;
            for (var rk = 0; rk < inflightKeys.length; rk++) {
                var rKey = inflightKeys[rk];
                if (matched && rKey === midKey) continue;
                remaining[rKey] = inflight[rKey];
                hasAnyOtherInflight = true;
                if (Number(rKey) > mid) hasNewerInflight = true;
            }
            if (matched) {
                finishedCmd = String(matched.cmd || "");
                root.txInflightCmds = remaining;
            } else if (hasAnyOtherInflight) {
                return;
            }
            if (matched && hasNewerInflight) {
                var msgKeys = Object.keys(msg);
                for (var mk = 0; mk < msgKeys.length; mk++) {
                    var mKey = msgKeys[mk];
                    if (mKey !== "state") partial[mKey] = msg[mKey];
                }
                if (msg.ok === false) {
                    var pErr = String(msg.error || "");
                    if (pErr !== "" && txError === "") txError = pErr;
                } else {
                    if (msg.ok === true && msg.running !== false) txDaemonRunning = true;
                    txApplyStatus(partial);
                }
                return;
            }
            if (msg.ok === false) {
                var errStr = String(msg.error || "");
                if (errStr === "no-daemon") {
                    txDaemonRunning = false;
                    if (finishedCmd === "start" || finishedCmd === "stop" || finishedCmd === "summary") {
                        txState = "idle";
                        if (txError === "") txError = errStr;
                    } else if (txState === "transcribing" || txState === "summarizing") {
                        txState = "idle";
                    }
                } else {
                    if (errStr !== "") txError = errStr;
                    if (msg.state !== undefined) txApplyStatus(msg);
                    else if (finishedCmd !== "" || txState === "transcribing" || txState === "summarizing") txState = "idle";
                }
            } else {
                if (msg.running === false) txDaemonRunning = false;
                else if (msg.ok === true) txDaemonRunning = true;
                txApplyStatus(msg);
                if (txRecording || txBusy || (txPopOpen && txDaemonRunning)) txClientEnsureSubscribed();
            }
            if (!txPopOpen && !txRecording && !txBusy && txClientQueue.length === 0) txClientIdleTimer.restart();
        }
    }
    function txHandleClientExit(exitCode, exitStatus) {
        var wasReady = txClientReady;
        var gotLine = txClientGotLine;
        var stopping = txClientStopping;
        txClientReady = false;
        txClientGotLine = false;
        txClientStopping = false;
        txSubscribed = false;
        txSubReqId = 0;
        root.txInflightCmds = ({});
        if (stopping) { txClientQueue = []; return; }
        if (!wasReady && !gotLine && exitCode === 2) {
            txClientFallback = true;
            txClientQueue = [];
            txRefresh();
            return;
        }
        var crashed = exitCode !== 0 || exitStatus !== 0;
        if (txState === "transcribing" || txState === "summarizing") {
            txState = "idle";
            if (crashed && txError === "") txError = "Transcription process exited (" + exitCode + ")";
        }
        if (crashed || !wasReady) {
            txClientFailCount = Math.min(6, txClientFailCount + 1);
            if (txClientFailCount >= 5) {
                if (txRecording || txBusy) txState = "idle";
                if (txError === "") txError = "Transcription client failed repeatedly";
                txClientQueue = [];
                return;
            }
            if (txClientQueue.length > 0 || txRecording || txPopOpen) {
                txClientRestartTimer.interval = Math.min(10000, 500 * Math.pow(2, txClientFailCount - 1));
                txClientRestartTimer.restart();
            }
            return;
        }
        if (txClientQueue.length > 0 || txRecording || txBusy) {
            txClientRestartTimer.interval = 500;
            txClientRestartTimer.restart();
        }
    }
    Process {
        id: txClientProc
        command: ["python3", "-S", "-I", "-B", root.transcribeScript, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.txHandleClientLine(line) }
        stderr: SplitParser { onRead: line => { if (line.trim() !== "") console.log("[macshell-tx]", line.trim()); } }
        onExited: (exitCode, exitStatus) => root.txHandleClientExit(exitCode, exitStatus)
    }
    Timer {
        id: txClientRestartTimer
        interval: 500
        repeat: false
        onTriggered: {
            if (root.txClientFallback || txClientProc.running) return;
            if (root.txClientQueue.length === 0 && !root.txRecording && !root.txBusy && !root.txPopOpen) return;
            if (root.txClientQueue.length === 0) root.txClientSend({ cmd: "status" });
            else {
                root.txClientStopping = false;
                root.txClientReady = false;
                root.txClientGotLine = false;
                txClientProc.running = true;
            }
        }
    }
    Timer {
        id: txClientIdleTimer
        interval: 15000
        repeat: false
        onTriggered: root.txClientStopIdle()
    }
    // BUG-124: a start / stop / summary that arrives while the helper still runs (a status read) is queued and run when it
    // exits instead of being dropped after the UI already switched to its optimistic state.
    property var txPendingArgs: null
    function txRun(args) {
        if (txProcess.running) {
            if (args[0] !== "status") txPendingArgs = args;
            return false;
        }
        txProcess.isStatus = args[0] === "status";
        txProcess.command = ["python3", "-S", "-B", root.transcribeScript].concat(args);
        txProcess.running = true;
        return true;
    }
    // PERF-103: the status is read straight from the daemon socket (no python3 per second while recording); only when no
    // daemon answers (idle, not started yet) does the helper run, which also reports the idle status.
    function txRefresh() {
        if (txProcess.running || txPendingArgs) return;
        if ((txDaemonRunning || txRecording || txBusy) && txStatusSock.poll()) return;
        txRun(["status"]);
    }
    // One status request per poll on the daemon socket (it answers one JSON line, then closes). Self-contained so
    // tests/test_hillclimb_wave8_9_22_macbar.py can run it against a fake daemon. poll() is false when there is no socket path.
    component TxStatusClient: Socket {
        id: txc
        property bool busy: false
        property real since: 0
        signal status(var o)
        signal failed()
        function poll() {
            if (path === "") return false;
            if (busy) {
                if (Date.now() - since < 3000) return true;
                finish(false);                                          // a stuck connection: drop it, the caller falls back
                return false;
            }
            busy = true; since = Date.now();
            connected = true;
            return true;
        }
        function finish(ok) {
            if (!busy) return;
            busy = false;
            connected = false;
            if (!ok) failed();
        }
        parser: SplitParser {
            onRead: line => {
                var o = null;
                try { o = JSON.parse(line); } catch (e) { o = null; }
                if (!o || typeof o !== "object") { txc.finish(false); return; }
                o.running = true;                                       // what the CLI `status` adds when the daemon answered
                txc.status(o);
                txc.finish(true);
            }
        }
        onConnectionStateChanged: {
            if (connected) { write('{"cmd":"status"}\n'); flush(); }
            else finish(false);
        }
        onError: finish(false)
    }
    readonly property string txSockPath: {
        var o = Quickshell.env("MACSHELL_TRANSCRIBE_SOCKET"), d = Quickshell.env("XDG_RUNTIME_DIR");
        return o ? String(o) : (d ? String(d) + "/macshell/live-transcribe.sock" : "");
    }
    TxStatusClient {
        id: txStatusSock
        path: root.txSockPath
        onStatus: o => { if (!txProcess.running && !root.txPendingArgs) root.txApplyStatus(o); }
        onFailed: if (!txProcess.running && !root.txPendingArgs) root.txRun(["status"])
    }
    function txStartArgs() {
        // an unknown source / mode (hand-edited settings) falls back instead of the helper refusing to start
        var a = ["start", "--source", txSource === "system" ? "system" : "mic", "--mode", txMode === "dictation" ? "dictation" : "note", "--language", txLanguage];
        if (txMode === "dictation" && txAutoPaste) a.push("--auto-paste");
        if (txNano) a.push("--nano");
        return a;
    }
    function txStart() {
        txError = ""; txTranscript = ""; txSummary = ""; txFile = ""; txSecs = 0;
        txState = "recording";
        if (txClientFallback) { txRun(txStartArgs()); return; }
        txClientSend({
            cmd: "start",
            source: txSource === "system" ? "system" : "mic",
            mode: txMode === "dictation" ? "dictation" : "note",
            language: txLanguage,
            autoPaste: txMode === "dictation" && txAutoPaste,
            nano: txNano
        });
    }
    function txStop() {
        if (!txRecording) return;
        txState = "transcribing";
        if (txClientFallback) { txRun(["stop"]); return; }
        txClientSend({ cmd: "stop" });
    }
    function txToggle() {
        if (txRecording) txStop(); else txStart();
    }
    function txSummarize() {
        if (txTranscript === "" || txBusy || txRecording) return;
        txSummary = "";
        txState = "summarizing";
        if (txClientFallback) { txRun(["summary"]); return; }
        txClientSend({ cmd: "summary" });
    }
    function txCopy() {
        if (txTranscript === "") return;
        Quickshell.execDetached(["wl-copy", txTranscript]);
    }
    // the transcription popover is owned by the per-screen bar UI (id: ui); the IPC / shell scope asks for it here
    signal txRequest()
    function txOpen() { root.txRequest(); }
    Timer {
        id: txFallbackRecoverTimer
        interval: 150
        repeat: false
        onTriggered: {
            if (!txProcess.running && !root.txPendingArgs && (root.txState === "transcribing" || root.txState === "summarizing")) {
                root.txState = "idle";
                if (root.txError === "") root.txError = "Transcription helper exited without status";
            }
        }
    }
    Process {
        id: txProcess
        property bool isStatus: false
        stdout: StdioCollector {
            onStreamFinished: {
                var o = root.txParseJson(text);
                if (!o) return;
                txFallbackRecoverTimer.stop();
                if (txProcess.isStatus && root.txPendingArgs) return;       // older than the queued command's optimistic state
                if (o.ok === false && o.error) root.txError = String(o.error);
                root.txApplyStatus(o);
            }
        }
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") console.log("[macshell-tx]", text.trim()) }
        onExited: if (root.txPendingArgs) { var a = root.txPendingArgs; root.txPendingArgs = null; Qt.callLater(function () { root.txRun(a); }); } else if (root.txState === "transcribing" || root.txState === "summarizing") { txFallbackRecoverTimer.restart(); }
    }
    Timer {
        interval: 1000
        repeat: true
        running: root.txClientFallback && (root.txRecording || root.txBusy)
        onTriggered: root.txRefresh()
    }
    Timer { interval: 1400; running: root.txClientFallback && (root.txRecording || root.txBusy || root.txPopOpen); onTriggered: root.txRefresh() }
    function pickColor() { sh("c=$(hyprpicker -a) && [ -n \"$c\" ] && notify-send -a macbar 'Color copied' \"$c\""); }
    // ── Spotlight file search + Quick Look preview: one persistent NDJSON client, 0 forks/keystroke ──
    readonly property string spotlightSearchScript: decodeURIComponent(String(Qt.resolvedUrl("assets/spotlight-search.py")).replace(/^file:\/\//, ""))
    property bool fileSearchUseClient: true
    property bool fileSearchClientReady: false
    property bool fileSearchGotLine: false
    property bool fileSearchStopping: false
    property int fileSearchReqSeq: 0
    property int fileSearchActiveReqId: 0
    property string fileSearchPendingQuery: ""
    property int fileSearchFailCount: 0
    property string fileSearchFailedFor: ""

    onFileQueryChanged: { fileSearchFailCount = 0; fileSearchFailedFor = ""; }

    function sendFileSearchQuery(q) {
        if (!q || q.length === 0) return;
        root.fileSearchFor = q;
        root.fileSearchPending = true;
        var nextId = Math.max(Number(root.fileSearchReqSeq) || 0, Number(root.spPreviewReqSeq) || 0) + 1;
        root.fileSearchReqSeq = nextId;
        root.spPreviewReqSeq = nextId;
        root.fileSearchActiveReqId = nextId;
        spotSearchIdleTimer.restart();
        try {
            fileSearchProc.write(JSON.stringify({ id: root.fileSearchActiveReqId, op: "search", query: q }) + "\n");
        } catch (e) {
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            root.fileSearchPending = false;
            if (fileSearchProc.running) fileSearchProc.running = false;
        }
    }
    function dispatchFileSearch() {
        if (root.fileQuery.length === 0) return;
        if (root.fileSearchFailedFor === root.fileQuery && root.fileSearchFailCount >= 3) {
            root.fileSearchPending = false;
            return;
        }
        spotSearchIdleTimer.restart();
        if (!root.fileSearchUseClient) {
            if (!fileSearchFallbackProc.running) {
                root.fileSearchFor = root.fileQuery;
                root.fileSearchGotLine = false;
                root.fileSearchPending = true;
                fileSearchFallbackProc.running = true;
            }
            return;
        }
        root.fileSearchFor = root.fileQuery;
        root.fileSearchPending = true;
        if (!fileSearchProc.running) {
            root.fileSearchStopping = false;
            root.spPreviewStopping = false;
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            root.fileSearchGotLine = false;
            root.spPreviewGotLine = false;
            root.fileSearchPendingQuery = root.fileQuery;
            fileSearchProc.running = true;
            return;
        }
        if (!root.fileSearchClientReady) {
            root.fileSearchPendingQuery = root.fileQuery;
            return;
        }
        root.sendFileSearchQuery(root.fileQuery);
    }
    function applyFileSearchHits(a) {
        if (root.fileQuery.length === 0) { root.fileHits = []; root.fileSearchPending = false; return; }
        if (root.fileSearchFor === root.fileQuery) { root.fileHits = a; root.fileSearchPending = false; }
        else {
            if (root.fileSearchFor.length > 0 && root.fileQuery.toLowerCase().indexOf(root.fileSearchFor.toLowerCase()) === 0 && a.length > 0) root.fileHits = a;
            if (root.fileSearchUseClient && root.fileSearchClientReady) root.sendFileSearchQuery(root.fileQuery);
            else fileDebounce.restart();
        }
    }
    function handleFileSearchLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        root.fileSearchGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (Array.isArray(msg)) {
            root.fileSearchFailCount = 0;
            root.fileSearchFailedFor = "";
            root.applyFileSearchHits(msg);
            return;
        }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            if (root.fileSearchStopping || root.spPreviewStopping) return;
            root.fileSearchClientReady = true;
            root.spPreviewClientReady = true;
            root.fileSearchFailCount = 0;
            root.spPreviewFailCount = 0;
            var pq = root.fileSearchPendingQuery || "";
            root.fileSearchPendingQuery = "";
            if (pq.length > 0) root.sendFileSearchQuery(pq);
            var pp = root.spPreviewPendingPath || "";
            root.spPreviewPendingPath = "";
            if (pp && Spotlight.fileKindFromPath(pp, false) !== "image") root.sendSpotPreview(pp);
            return;
        }
        if (msg.op === "preview") return;
        if (msg.id !== undefined && Number(msg.id) !== Number(root.fileSearchActiveReqId)) return;
        if (msg.ok === true && Array.isArray(msg.result)) {
            root.fileSearchFailCount = 0;
            root.fileSearchFailedFor = "";
            root.applyFileSearchHits(msg.result);
        } else {
            root.fileSearchPending = false;
        }
    }
    function handleSpotlightClientLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (Array.isArray(msg)) { root.handleFileSearchLine(s); return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            root.fileSearchGotLine = true;
            root.spPreviewGotLine = true;
            root.handleFileSearchLine(s);
            return;
        }
        var id = msg.id === undefined ? -1 : Number(msg.id);
        var op = msg.op || msg.cmd || "";
        if (op === "preview" || (Number(root.spPreviewActiveReqId) > 0 && id === Number(root.spPreviewActiveReqId))) {
            root.spPreviewGotLine = true;
            root.handleSpotPreviewLine(s);
            return;
        }
        root.fileSearchGotLine = true;
        root.handleFileSearchLine(s);
    }
    Process {
        id: fileSearchProc
        command: ["python3", "-S", "-I", "-B", root.spotlightSearchScript, "client"]
        stdinEnabled: true
        stdout: SplitParser { onRead: line => root.handleSpotlightClientLine(line) }
        onExited: (exitCode, exitStatus) => {
            var wasReady = root.fileSearchClientReady || root.spPreviewClientReady;
            var gotLine = root.fileSearchGotLine || root.spPreviewGotLine;
            var stopping = root.fileSearchStopping || root.spPreviewStopping;
            var prevPath = root.spPreviewForPath || root.spPreviewPath;
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            root.fileSearchPendingQuery = "";
            root.spPreviewPendingPath = "";
            root.fileSearchGotLine = false;
            root.spPreviewGotLine = false;
            root.fileSearchStopping = false;
            root.spPreviewStopping = false;
            root.spPreviewInFlight = false;
            if (stopping) { root.fileSearchPending = false; return; }
            if (root.fileSearchUseClient && !wasReady && !gotLine && exitCode === 2) {
                root.fileSearchUseClient = false;
                root.spPreviewUseClient = false;
                root.fileSearchFailCount = 0;
                root.spPreviewFailCount = 0;
                if (root.fileQuery.length > 0) fileSearchRetryTimer.restart();
                if (root.spPreviewPath) spPreviewRetryTimer.restart();
                return;
            }
            var crashed = exitCode !== 0 || exitStatus !== 0;
            if (crashed) {
                root.fileSearchFailCount = Math.min(5, root.fileSearchFailCount + 1);
                root.fileSearchFailedFor = root.fileQuery;
                root.fileSearchPending = false;
                root.spPreviewFailCount = Math.min(5, root.spPreviewFailCount + 1);
                root.spPreviewFailedPath = prevPath;
                if (prevPath === root.spPreviewPath && !gotLine) root.spPreviewData = { ok: false, text: "" };
                if (root.fileQuery.length > 0 && root.fileSearchFailCount < 3) {
                    fileSearchRetryTimer.interval = Math.min(4000, 300 * Math.pow(2, root.fileSearchFailCount - 1));
                    fileSearchRetryTimer.restart();
                }
                if (root.spPreviewPath && root.spPreviewPath !== prevPath && root.spPreviewFailCount < 3) {
                    spPreviewRetryTimer.interval = Math.min(4000, 300 * Math.pow(2, root.spPreviewFailCount - 1));
                    spPreviewRetryTimer.restart();
                }
                return;
            }
            if (root.fileQuery.length > 0 && root.fileSearchFor !== root.fileQuery) {
                fileSearchRetryTimer.interval = 60;
                fileSearchRetryTimer.restart();
            } else if (!gotLine) {
                root.fileSearchPending = false;
            }
            if (root.spPreviewPath && root.spPreviewPath !== prevPath) {
                spPreviewRetryTimer.interval = 60;
                spPreviewRetryTimer.restart();
            }
        }
    }
    Process {
        id: fileSearchFallbackProc
        command: ["python3", "-S", "-B", root.spotlightSearchScript, "search", root.fileSearchFor]
        stdout: StdioCollector { onStreamFinished: root.applyFileSearchHits(Spotlight.parseSearchJson(text)) }
        onExited: (exitCode, exitStatus) => {
            if (root.fileQuery.length > 0 && root.fileSearchFor !== root.fileQuery) {
                fileSearchRetryTimer.interval = 60;
                fileSearchRetryTimer.restart();
            } else if (exitCode !== 0 || exitStatus !== 0) {
                root.fileSearchPending = false;
            }
        }
    }
    Timer { id: fileDebounce; interval: 25; onTriggered: root.dispatchFileSearch() }
    Timer { id: fileSearchRetryTimer; interval: 300; repeat: false; onTriggered: root.dispatchFileSearch() }
    function updateFileSearch(q) {
        q = String(q || "");
        if (q === fileQuery) return;
        var prev = fileQuery;
        fileQuery = q;
        if (q.length === 0) { fileHits = []; fileSearchPending = false; fileDebounce.stop(); return; }
        // Stale-while-revalidate: keep previous hits visible while refining/backspacing instead of flashing empty
        var ql = q.toLowerCase(), pl = prev.toLowerCase();
        if (pl === "" || (ql.indexOf(pl) !== 0 && pl.indexOf(ql) !== 0)) fileHits = [];
        fileSearchPending = true;
        fileDebounce.restart();
    }

    // On-demand Quick Look preview snippet reader for Spotlight split-view preview pane
    property string spPreviewPath: ""
    property var spPreviewData: null
    property bool spPreviewUseClient: true
    property bool spPreviewClientReady: false
    property bool spPreviewGotLine: false
    property bool spPreviewStopping: false
    property bool spPreviewInFlight: false
    property int spPreviewReqSeq: 0
    property int spPreviewActiveReqId: 0
    property string spPreviewPendingPath: ""
    property string spPreviewForPath: ""
    property int spPreviewFailCount: 0
    property string spPreviewFailedPath: ""

    function sendSpotPreview(p) {
        if (!p) return;
        root.spPreviewForPath = p;
        var nextId = Math.max(Number(root.fileSearchReqSeq) || 0, Number(root.spPreviewReqSeq) || 0) + 1;
        root.fileSearchReqSeq = nextId;
        root.spPreviewReqSeq = nextId;
        root.spPreviewActiveReqId = nextId;
        root.spPreviewInFlight = true;
        spotSearchIdleTimer.restart();
        try {
            fileSearchProc.write(JSON.stringify({ id: root.spPreviewActiveReqId, op: "preview", path: p }) + "\n");
        } catch (e) {
            root.spPreviewInFlight = false;
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            if (fileSearchProc.running) fileSearchProc.running = false;
        }
    }
    function handleSpotPreviewLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        root.spPreviewGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object" || Array.isArray(msg)) return;
        if (msg.type === "ready") {
            if (root.fileSearchStopping || root.spPreviewStopping) return;
            root.fileSearchClientReady = true;
            root.spPreviewClientReady = true;
            root.fileSearchFailCount = 0;
            root.spPreviewFailCount = 0;
            var pq = root.fileSearchPendingQuery || "";
            root.fileSearchPendingQuery = "";
            if (pq.length > 0) root.sendFileSearchQuery(pq);
            var pp = root.spPreviewPendingPath || "";
            root.spPreviewPendingPath = "";
            if (pp && Spotlight.fileKindFromPath(pp, false) !== "image") root.sendSpotPreview(pp);
            return;
        }
        if (msg.op === "search") return;
        if (msg.id !== undefined && Number(msg.id) !== Number(root.spPreviewActiveReqId)) return;
        if (!root.spPreviewUseClient) {
            root.spPreviewInFlight = false;
            if ((root.spPreviewForPath || root.spPreviewPath) === root.spPreviewPath) root.spPreviewData = msg;
            return;
        }
        root.spPreviewInFlight = false;
        root.spPreviewFailCount = 0;
        root.spPreviewFailedPath = "";
        if ((root.spPreviewForPath || root.spPreviewPath) === root.spPreviewPath) {
            root.spPreviewData = (msg.ok === true && msg.result && typeof msg.result === "object")
                ? msg.result : { ok: false, text: "" };
        } else if (root.spPreviewPath && Spotlight.fileKindFromPath(root.spPreviewPath, false) !== "image") {
            root.sendSpotPreview(root.spPreviewPath);
        }
    }
    Timer { id: spPreviewRetryTimer; interval: 300; repeat: false; onTriggered: if (root.spPreviewPath) root.requestSpotPreview(root.spPreviewPath) }
    // BUG-109: a reader that hangs (a FIFO, a stalled mount) is killed after 4 s so later selections get previews again.
    Timer {
        id: spPreviewWatchdog
        interval: 4000
        running: fileSearchProc.running && root.spPreviewInFlight
        onTriggered: {
            var p = root.spPreviewForPath || root.spPreviewPath;
            root.spPreviewInFlight = false;
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            root.spPreviewPendingPath = "";
            root.fileSearchStopping = true;
            root.spPreviewStopping = true;
            if (fileSearchProc.running) fileSearchProc.running = false;
            if (p === root.spPreviewPath) root.spPreviewData = { ok: false, text: "" };
        }
    }
    function stopSpotlightSearchClients() {
        fileDebounce.stop();
        fileSearchRetryTimer.stop();
        spPreviewRetryTimer.stop();
        spotSearchIdleTimer.stop();
        root.fileSearchPending = false;
        root.fileSearchPendingQuery = "";
        root.spPreviewPendingPath = "";
        root.spPreviewInFlight = false;
        if (fileSearchProc.running) {
            root.fileSearchStopping = true;
            root.spPreviewStopping = true;
            root.fileSearchClientReady = false;
            root.spPreviewClientReady = false;
            fileSearchProc.running = false;
        }
        if (fileSearchFallbackProc.running) fileSearchFallbackProc.running = false;
    }
    Timer {
        id: spotSearchIdleTimer
        interval: 45000
        repeat: false
        onTriggered: root.stopSpotlightSearchClients()
    }
    function requestSpotPreview(p) {
        var clean = String(p || "").trim();
        if (clean !== spPreviewPath) { spPreviewFailCount = 0; spPreviewFailedPath = ""; }
        spPreviewPath = clean;
        if (!clean) { spPreviewData = null; spPreviewPendingPath = ""; spPreviewInFlight = false; return; }
        var k = Spotlight.fileKindFromPath(clean, false);
        if (k === "image") { spPreviewData = { ok: true, kind: "image", text: "" }; spPreviewPendingPath = ""; spPreviewInFlight = false; return; }
        if (spPreviewFailedPath === clean && spPreviewFailCount >= 3) return;
        spotSearchIdleTimer.restart();
        if (!spPreviewUseClient) {
            spPreviewInFlight = false;
            spPreviewData = { ok: false, text: "" };
            return;
        }
        spPreviewForPath = clean;
        if (!fileSearchProc.running) {
            fileSearchStopping = false;
            spPreviewStopping = false;
            fileSearchClientReady = false;
            spPreviewClientReady = false;
            fileSearchGotLine = false;
            spPreviewGotLine = false;
            spPreviewPendingPath = clean;
            spPreviewInFlight = true;
            fileSearchProc.running = true;
            return;
        }
        if (!fileSearchClientReady || !spPreviewClientReady) {
            spPreviewPendingPath = clean;
            spPreviewInFlight = true;
            return;
        }
        sendSpotPreview(clean);
    }

    // On-demand live FX rates (cached in RAM once fetched) & dictionary lookup for Spotlight Knowledge Cards
    property var fxRates: null
    property bool fxRequested: false
    property real fxFetchedMs: 0
    readonly property int fxTtlMs: 6 * 60 * 60 * 1000        // successful rates are refreshed after 6 h (BUG-025 addendum)
    Process {
        id: fxProc
        command: ["sh", "-c", "curl -fsS --max-time 4 'https://open.er-api.com/v6/latest/USD' 2>/dev/null || true"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var o = JSON.parse(text);
                    if (o && o.rates && o.rates.EUR) { root.fxRates = o.rates; root.fxFetchedMs = Date.now(); }
                } catch (e) {}
            }
        }
        // a failed fetch (offline, timeout, bad answer) may be retried by the next currency query (BUG-025)
        onExited: if (!root.fxRates) root.fxRequested = false
    }
    function ensureFxRates() {
        // rates older than the TTL are fetched again; they stay in use meanwhile (and while offline, retried per query)
        if (fxRates && fxRequested && !fxProc.running && Date.now() - fxFetchedMs >= fxTtlMs) fxRequested = false;
        if ((fxRates && Date.now() - fxFetchedMs < fxTtlMs) || fxRequested || fxProc.running) return;
        fxRequested = true;
        fxProc.running = true;
    }

    property string dictQuery: ""
    property string dictUrlWord: ""
    property var dictResult: null
    property bool dictPending: false
    property string dictDoneWord: ""          // the word whose lookup finished (found or not): it is not fetched again
    Process {
        id: dictProc
        property string word: ""
        property string encodedWord: ""
        command: ["sh", "-c", "curl -g -fsS --max-time 4 \"https://api.dictionaryapi.dev/api/v2/entries/en/$1\" 2>/dev/null || true", "sh", encodedWord]
        stdout: StdioCollector {
            onStreamFinished: {
                if (dictProc.word !== root.dictQuery) return;
                root.dictResult = Spotlight.parseDictionaryJson(text, dictProc.word);
                root.dictDoneWord = dictProc.word;
                root.dictPending = false;
            }
        }
        // the query changed while curl ran (the debounce found the process busy): look up the current word now (BUG-006)
        onExited: {
            if (dictProc.word === root.dictQuery) { root.dictDoneWord = dictProc.word; root.dictPending = false; }
            else if (root.dictQuery !== "") dictDebounce.restart();
        }
    }
    Timer {
        id: dictDebounce
        interval: 320
        onTriggered: {
            if (root.dictQuery === "" || dictProc.running) return;
            dictProc.word = root.dictQuery;
            dictProc.encodedWord = root.dictUrlWord || encodeURIComponent(root.dictQuery);
            root.dictPending = true;
            dictProc.running = true;
        }
    }
    function lookupWord(w) {
        var clean = String(w || "").trim().toLowerCase();
        if (/[\/\\?#]/.test(clean)) return;
        if (clean === "." || clean === "..") return;
        if (clean === dictQuery && (dictPending || clean === dictDoneWord)) return;
        dictQuery = clean;
        dictUrlWord = encodeURIComponent(clean);
        dictResult = null;
        if (!clean) { dictPending = false; return; }
        dictPending = true;
        dictDebounce.restart();
    }
    // Spotlight app content (Helium, windows, media, notes) + opt-in Shell AI: SpotlightContent.qml
    readonly property SpotlightContent spotContent: SpotlightContent { bar: root }
    ScreenshotSearch {
        id: screenshotSearch
        enabled: root.settingsReady && root.screenshotSearchEnabled
        paused: root.gaming
        folder: root.screenshotDir
        renameSinceMs: root.screenshotAutoRename ? root.screenshotRenameSince : 0
    }
    function updateScreenshotRenameSince() {
        if (!settingsReady) return;
        if (!screenshotSearchEnabled || !screenshotAutoRename) screenshotRenameSince = 0;
        else if (screenshotRenameSince === 0) screenshotRenameSince = Date.now();
    }
    onScreenshotAutoRenameChanged: updateScreenshotRenameSince()
    onScreenshotSearchEnabledChanged: updateScreenshotRenameSince()
    // recent files / folders for the Files button (assets/recent-files.sh)
    Process {
        id: recentProc
        command: ["bash", root.recentScript, "40"]
        stdout: StdioCollector { onStreamFinished: {
            var out = [], lines = text.split("\n");
            for (var i = 0; i < lines.length; i++) {
                var f = lines[i].split("\t");
                if (f.length < 3 || f[2] === "") continue;
                out.push({ t: Number(f[0]) || 0, kind: f[1], path: f.slice(2).join("\t") });
            }
            root.recentHits = out;
            root.recentLoading = false;
        } }
        onExited: root.recentLoading = false
    }
    function loadRecents() {
        if (recentProc.running) return;
        recentLoading = true;
        recentProc.running = true;
    }
    // folders open in the file manager, AppImages are made executable and started, everything else goes to its default app
    function openPath(p) { Quickshell.execDetached(["bash", openPathScript, p]); }
    function revealPath(p) {
        var s = String(p || ""); if (s === "") return;
        var dir = s.substring(0, s.lastIndexOf("/")) || "/";
        Quickshell.execDetached(["sh", "-c", "command -v xdg-open >/dev/null && exec xdg-open \"$1\"", "sh", dir]);
    }
    function openWithPath(p) { Quickshell.execDetached(["sh", "-c", "command -v xdg-open >/dev/null && exec xdg-open \"$1\"", "sh", String(p || "")]); }
    function trashPath(p) {
        if (hub && hub.desktop && typeof hub.desktop.trash === "function") { hub.desktop.trash(String(p)); return; }
        Quickshell.execDetached(["sh", "-c", "command -v gio >/dev/null && exec gio trash \"$1\"", "sh", String(p || "")]);
    }
    function desktopFileFor(e) {
        if (!e) return "";
        var id = String(e.id || "");
        return /\//.test(id) ? id : "/usr/share/applications/" + id;
    }
    // a short OSD instead of silence: the calculator's Return, copied actions, ...
    function copyWithFeedback(text) {
        Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(text)]);
        showOsd("copy", 1);
    }
    function relTime(t) {
        var d = Math.max(0, Math.round(Date.now() / 1000 - t));
        if (d < 90) return I18n.tr("Just now");
        if (d < 3600) return Math.round(d / 60) + " " + I18n.tr("min ago");
        if (d < 86400) { var h = Math.round(d / 3600); return h + (h === 1 ? " " + I18n.tr("hour ago") : " " + I18n.tr("hours ago")); }
        if (d < 172800) return I18n.tr("Yesterday");
        if (d < 2592000) return Math.round(d / 86400) + " " + I18n.tr("days ago");
        return Qt.formatDate(new Date(t * 1000), "d MMM yyyy");
    }

    // focus / night shift / keep awake
    property bool dnd: false
    readonly property var activeFocusProfile: FocusModes.findProfile(focusProfiles, focusActiveId)
    onNotifDndChanged: {
        if (dnd !== notifDnd) dnd = notifDnd;
        if (notifDnd && focusActiveId === "") focusActiveId = "dnd";
        else if (!notifDnd && focusActiveId !== "") setFocusMode("", false);
    }
    onDndChanged: if (notifDnd !== dnd) notifDnd = dnd
    function applyFocusWallpaper(path) {
        var p = String(path || "").trim();
        if (!p) return;
        if (p.indexOf("~/") === 0) p = Quickshell.env("HOME") + p.substring(1);
        root.wallpaperVideo = "";
        root.wallpaperPath = p;
        try { if (root.hub && root.hub.dock) root.hub.dock.wallpaperPath = p; } catch (e) {}
        root.wpRun(["sh", "-c", root.awwwScript, "sh", p]);
    }
    function setFocusMode(id, isAuto) {
        var nextId = String(id || "");
        var prevProf = activeFocusProfile;
        var nextProf = nextId !== "" ? FocusModes.findProfile(focusProfiles, nextId) : null;
        if (nextId !== "" && !nextProf) nextProf = FocusModes.findProfile(focusProfiles, "dnd");
        var resolvedId = nextProf ? nextProf.id : "";
        if (!isAuto) {
            var schedNow = FocusModes.scheduledProfileId(focusProfiles, new Date());
            focusManualOverride = (resolvedId === schedNow) ? "" : (resolvedId === "" ? ("off:" + schedNow) : resolvedId);
        }
        focusAutoActive = !!isAuto && resolvedId !== "";
        if (focusActiveId !== resolvedId) focusActiveId = resolvedId;
        var on = resolvedId !== "";
        if (dnd !== on) dnd = on;
        if (notifDnd !== on) notifDnd = on;
        if (on) sh("dunstctl set-paused true 2>/dev/null || makoctl mode -a do-not-disturb 2>/dev/null || swaync-client -dn 2>/dev/null");
        else sh("dunstctl set-paused false 2>/dev/null || makoctl mode -r do-not-disturb 2>/dev/null || swaync-client -df 2>/dev/null");
        if (nextProf && nextProf.autoGaming && !gamingMode) gamingMode = true;
        else if (prevProf && prevProf.autoGaming && (!nextProf || !nextProf.autoGaming) && gamingMode) gamingMode = false;
        // Per-Focus wallpaper: apply when profile defines one, restore previous wallpaper on exit
        if (nextProf && nextProf.wallpaper) {
            if (focusPrevWallpaper === "") focusPrevWallpaper = root.wallpaperPath || root.dominantWallpaperPath || "";
            applyFocusWallpaper(nextProf.wallpaper);
        } else if (prevProf && prevProf.wallpaper && focusPrevWallpaper !== "") {
            var restore = focusPrevWallpaper;
            focusPrevWallpaper = "";
            applyFocusWallpaper(restore);
            if (spacesActive) spaceWallT.restart();      // per-Space wallpapers: the Space now in front may have changed meanwhile
        }
    }
    function toggleDnd() {
        if (focusActiveId !== "" || dnd) setFocusMode("", false);
        else setFocusMode("dnd", false);
    }
    function updateFocusProfile(id, patch) {
        focusProfiles = FocusModes.updateProfile(focusProfiles, id, patch);
    }
    function evaluateFocusSchedules() {
        var want = FocusModes.scheduledProfileId(focusProfiles, new Date());
        if (want === "") {
            focusManualOverride = "";
            if (focusAutoActive && focusActiveId !== "") setFocusMode("", true);
            return;
        }
        if (focusManualOverride === ("off:" + want)) return;
        if (focusManualOverride !== "" && focusManualOverride !== want) return;
        if (focusActiveId !== want) setFocusMode(want, true);
    }
    Timer {
        id: focusSchedTimer
        interval: 60000; repeat: true; triggeredOnStart: true
        running: root.settingsReady && FocusModes.hasAnySchedule(root.focusProfiles)
        onTriggered: root.evaluateFocusSchedules()
    }
    property bool nightOn: false
    property bool nightRestart: false
    // nightRestart stops hyprsunset; it starts again with the new temperature once the old one has exited (BUG-017: dropped
    // and set again in one go, the start came while the old process was still stopping and was lost)
    Process { id: nightProc; command: ["hyprsunset", "-t", String(root.nightTemp)]; running: root.nightOn && !root.nightRestart
              onExited: root.nightRestart = false }
    // a new command only applies to the next start: restart hyprsunset once the Colour Temperature slider settles
    onNightTempChanged: nightTempApply.restart()
    Timer {
        id: nightTempApply
        interval: 250
        onTriggered: if (nightProc.running) root.nightRestart = true
    }
    property bool keepAwake: false
    Process {
        id: awakeProc
        command: ["systemd-inhibit", "--what=idle:sleep", "--who=macbar", "--why=Keep Awake", "sleep", "infinity"]
        running: root.keepAwake
    }

    // ═════════════ MENUS ═════════════
    function mi(label, shortcut, run) { return { kind: "item", label: label, shortcut: shortcut || "", run: run }; }
    function mc(label, run) { return { kind: "item", label: label, shortcut: "", run: run, confirm: true }; }
    function msep() { return { kind: "sep" }; }
    function ico(item, g) { item.glyph = g; return item; }
    // Hyprland 0.55+ is configured and driven in Lua: `hyprctl dispatch` takes a Lua expression (the old "killactive" style strings fail).
    function hlx(expr) { Quickshell.execDetached(["hyprctl", "dispatch", expr]); }
    function disp(expr) { return function () { root.hlx(expr); }; }
    // The focused monitor's usable area in Hyprland layout (logical) coordinates: Hyprland reports the monitor
    // in physical pixels at its layout origin, so divide by scale and keep x/y (multi-monitor hosts otherwise
    // snap windows onto the monitor at 0,0). WindowMgmt.usableArea applies the scale and the reserved insets.
    function monitorSize() {
        var fm = Hyprland.focusedMonitor;
        if (fm && fm.width > 0 && fm.height > 0)
            return WM.usableArea({ x: fm.x, y: fm.y, width: fm.width, height: fm.height, scale: fm.scale, reserved: fm.reserved }, {});
        var sc = Quickshell.screens && Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
        if (sc) return WM.usableArea({ x: sc.x, y: sc.y, width: sc.width, height: sc.height, scale: sc.devicePixelRatio || 1 }, {});
        return WM.usableArea(null, {});
    }
    // Snap the focused window: left/right half, maximise (respects reserved areas) or centre.
    function snapWindow(mode) {
        if (mode === "max") { root.hlx('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" })'); return; }
        var a = root.monitorSize(), w = Math.round(a.width), h = Math.round(a.height), x = Math.round(a.x), y = Math.round(a.y);
        root.hlx('hl.dsp.window.float({ action = "enable" })');
        root.hlx('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset" })');
        // Centre keeps the current window size: only centre it, never grow it to the full monitor first.
        if (mode === "center") { root.hlx('hl.dsp.window.center()'); return; }
        if (mode === "left") w = Math.round(a.width / 2);
        else if (mode === "right") { w = Math.round(a.width / 2); x = Math.round(a.x + a.width - w); }
        root.hlx('hl.dsp.window.resize({ x = ' + w + ', y = ' + h + ', "exact" })');
        root.hlx('hl.dsp.window.move({ x = ' + x + ', y = ' + y + ', "exact" })');
    }
    // Menu shortcuts go to the focused window via Hyprland's Lua send_shortcut; wtype is the fallback.
    function buildKeyCommand(mods, k, rawAddr) {
        var kNorm = String(k);
        if (!/^[A-Za-z0-9_]+$/.test(kNorm)) return null;
        var addr = String(rawAddr || "");
        if (/^[0-9a-fA-F]+$/.test(addr)) addr = "0x" + addr;
        if (!/^0x[0-9a-fA-F]+$/.test(addr)) addr = "";
        var wtypeMap = { "ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "super": "logo", "win": "logo", "cmd": "logo" };
        var hyprMap = { "control": "CTRL", "win": "SUPER", "cmd": "SUPER" };
        var wtypeMods = [], hyprList = [];
        for (var i = 0; i < mods.length; i++) {
            var m = String(mods[i]).toLowerCase();
            if (!/^[a-z]+$/.test(m)) return null;
            wtypeMods.push(wtypeMap[m] || m);
            hyprList.push(hyprMap[m] || m.toUpperCase());
        }
        var hyprMods = hyprList.join(" ");
        var wtypeArgs = [];
        for (var a = 0; a < wtypeMods.length; a++) wtypeArgs.push("-M", wtypeMods[a]);
        wtypeArgs.push("-k", kNorm);
        for (var b = wtypeMods.length - 1; b >= 0; b--) wtypeArgs.push("-m", wtypeMods[b]);
        return {
            luaExpr: 'hl.dsp.send_shortcut({ mods = "' + hyprMods + '", key = "' + kNorm + '"' + (addr !== "" ? ', window = "address:' + addr + '"' : "") + ' })',
            legacyArg: (hyprMods !== "" ? hyprMods + ", " : "") + kNorm + ", " + (addr !== "" ? "address:" + addr : "activewindow"),
            focusLua: addr !== "" ? 'hl.dsp.focus({ window = "address:' + addr + '" })' : "",
            wtypeArgs: wtypeArgs
        };
    }
    function keys(mods, k) {
        return function () {
            var c = root.buildKeyCommand(mods, k, root.activeWin ? root.activeWin.address : "");
            if (!c) return;
            // Lua dispatch first, legacy sendshortcut next, then focus + wtype; arguments are positional so nothing is interpolated into the shell.
            Quickshell.execDetached(["sh", "-c", '[ "$(hyprctl dispatch "$1" 2>/dev/null)" = "ok" ] || [ "$(hyprctl dispatch sendshortcut "$2" 2>/dev/null)" = "ok" ] || { [ -n "$3" ] && hyprctl dispatch "$3" >/dev/null 2>&1; sleep 0.04; shift 3; command -v wtype >/dev/null 2>&1 && exec wtype "$@"; }', "sh", c.luaExpr, c.legacyArg, c.focusLua].concat(c.wtypeArgs));
        };
    }
    function mchk(label, shortcut, checked, run) { return { kind: "item", label: label, shortcut: shortcut || "", run: run, checked: checked === true }; }
    function dis(item, off) { if (off) item.disabled = true; return item; }

    // what kind of app is focused, so the menus can offer the right shortcuts
    function appKind(id) {
        var c = (id || "").toLowerCase();
        function any(list) { for (var i = 0; i < list.length; i++) if (c.indexOf(list[i]) >= 0) return true; return false; }
        if (any(["kitty", "alacritty", "foot", "wezterm", "ghostty", "konsole", "terminal", "xterm", "urxvt", "terminator", "tilix", "ptyxis"])) return "terminal";
        if (c === "zen" || any(["firefox", "chromium", "chrome", "brave", "zen-browser", "zen_browser", "vivaldi", "librewolf", "floorp", "waterfox", "opera", "epiphany", "falkon", "helium", "thorium", "microsoft-edge", "qutebrowser"])) return "browser";
        if (any(["nautilus", "dolphin", "thunar", "nemo", "pcmanfm", "caja", "krusader"])) return "files";
        if (any(["code", "codium", "cursor", "dev.zed", "kate", "gedit", "sublime", "geany", "neovide", "emacs", "jetbrains", "pycharm", "intellij", "clion", "webstorm"])) return "editor";
        return "";
    }
    function shot(region) {      // "" = whole screen, "sel" = pick an area (frozen-screen picker), otherwise "x,y WxH"
        if (region === "sel") shotStart();
        else shotFinish(region, "");
    }
    function shotWindow(aw) {
        if (!aw || !aw.at || !aw.size) return;
        var geom = Math.round(aw.at[0]) + "," + Math.round(aw.at[1]) + " " + Math.round(aw.size[0]) + "x" + Math.round(aw.size[1]);
        shotFinish(geom, "", {
            mode: "window",
            arg1: aw.address || "",
            arg2: aw["class"] || "",
            arg3: aw.title || ""
        });
    }
    function aboutActive(aw, n) {
        var l = [];
        if (aw) {
            l.push("Class: " + aw["class"]);
            l.push("PID: " + aw.pid);
            if (aw.workspace) l.push("Workspace: " + aw.workspace.name);
            if (aw.title) l.push("Title: " + aw.title);
        } else l.push("Class: " + activeAppId);
        Quickshell.execDetached(["notify-send", "-a", "macbar", "About " + n, l.join("\n")]);
    }
    function forceQuitActive(aw) {
        if (!aw || !(aw.pid > 0)) return;
        var sendKill = function () { Quickshell.execDetached(["kill", "-9", String(Math.floor(aw.pid))]); };
        // Pause every glass / preview capture first (closeQuietly: hold now, kill after 150 ms) so no capture frame is
        // still in flight when the target toplevel vanishes (Force Quit Crash, Item 543). Beim Wegbrechen des Toplevels
        // hielt SafeCapture sonst eine aktive Hyprland-Screencopy, worauf die Wayland-Verbindung mit "invalid object" starb.
        if (hub && hub.closeQuietly) hub.closeQuietly(sendKill); else sendKill();
    }
    function helpFor(id, n) {    // man page if there is one, otherwise a web search
        var c = (id || "").toLowerCase().replace(/[^a-z0-9._+-]/g, "");
        if (c === "") return;
        var q = encodeURIComponent(n + " linux help").replace(/'/g, "%27");
        // the Terminal setting is an argument, split into words but never run as shell code (BUG-028)
        Quickshell.execDetached(["sh", "-c", "set -f; if man -w \"$2\" >/dev/null 2>&1; then exec $1 -e man \"$2\"; else exec xdg-open \"https://duckduckgo.com/?q=$3\"; fi",
                                 "sh", terminal || "kitty", c, q]);
    }
    function emoji() {
        sh("for c in emote bemoji smile rofimoji wofi-emoji; do command -v $c >/dev/null 2>&1 && exec $c; done");
    }
    function quitActive() {
        var tls = ToplevelManager.toplevels.values, mine = [];
        for (var i = 0; i < tls.length; i++) if (tls[i].appId === activeAppId) mine.push(tls[i]);
        var go = function () { for (var j = 0; j < mine.length; j++) { try { if (mine[j]) mine[j].close(); } catch (err) { } } };
        if (hub && hub.closeQuietly) hub.closeQuietly(go); else go();     // live captures pause for a moment first
    }
    function launchActive() {
        var e = lookup(activeAppId);
        if (e) runEntry(e);
    }
    function search() {
        if (!spotlightEnabled && launcher === "") return;
        spotWant = "home";
        if (launcher !== "") sh(launcher);
        else spotRequest++;                       // every bar window listens and the focused screen opens Spotlight
    }
    function spotOpen(mode) { if (!spotlightEnabled) return; spotWant = mode; spotRequest++; }
    // qs -c MacShell ipc call controlcenter toggle | open | close   (works with the menu bar switched off too)
    signal ccRequest(bool open)
    IpcHandler {
        target: "controlcenter"
        function toggle(): void { root.ccRequest(true); }
        function open(): void { root.ccRequest(true); }
        function close(): void { root.ccRequest(false); }
    }
    // qs -c MacShell ipc call tvmode toggle | on | off | set true|false
    IpcHandler {
        target: "tvmode"
        function toggle(): void { root.toggleTvMode(); }
        function on(): void { root.setTvMode(true); }
        function off(): void { root.setTvMode(false); }
        function set(enabled: bool): void { root.setTvMode(enabled); }
    }
    // Laptop / keyboard hardware keys (volume, mute, brightness). The compositor must bind the keys (the installer's
    // macshell.lua does); the shell then does the work itself, so the numbers, the on-screen display and the UI sounds
    // all stay in step.   qs -c MacShell ipc call hardware volumeUp | volumeDown | mute | micMute | brightnessUp | brightnessDown
    //                     | kbdBrightnessUp | kbdBrightnessDown | capsLock (shows the Caps Lock state, does not toggle it)
    IpcHandler {
        target: "hardware"
        function volumeUp(): void { root.hwVolume(0.05); }
        function volumeDown(): void { root.hwVolume(-0.05); }
        function mute(): void { root.hwMute(); }
        function micMute(): void { root.hwMicMute(); }
        function capsLock(): void { root.hwCapsLock(); }
        function kbdBrightnessUp(): void { root.hwKbdBrightness(0.1); }
        function kbdBrightnessDown(): void { root.hwKbdBrightness(-0.1); }
        function brightnessUp(): void { root.hwBrightness(0.05); }
        function brightnessDown(): void { root.hwBrightness(-0.05); }
    }
    IpcHandler {
        target: "spotlight"
        function toggle(): void { root.search(); }
        function clipboard(): void { root.spotOpen("clip"); }
        function emoji(): void { root.spotOpen("emoji"); }
        function apps(): void { root.spotOpen("apps"); }
    }

    // ═════════════ CLIPBOARD HISTORY + EMOJI (Spotlight panels) ═════════════
    // History comes from cliphist; its `wl-paste --watch` watchers are started here (unless you already run them), and every
    // new entry also gets a timestamp in ~/.cache/macbar/clip-times so the list can say "Copied 4:11 pm".
    property string clipState: "unknown"      // unknown | ok | external | missing
    property var clipEntries: []              // newest first
    property bool clipLoading: false
    readonly property string clipDir: Quickshell.env("HOME") + "/.cache/macbar"
    // the system's default colour emoji font (asked from fontconfig); Noto Color Emoji until that answers
    property string emojiFont: "Noto Color Emoji"
    property bool emojiFontTried: false
    function ensureEmojiFont() {
        if (emojiFontTried) return;
        emojiFontTried = true;
        emojiFontProc.running = true;
    }
    Process {
        id: emojiFontProc
        command: ["sh", "-c", "fc-match -f '%{family[0]}|%{color}' emoji 2>/dev/null"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("|");
                if (p.length === 2 && p[0] !== "" && p[1].toLowerCase() === "true") root.emojiFont = p[0];
            }
        }
    }

    // Per copy: the newest id is read by the shell itself (no head/cut forks, PERF-015); the append holds the clip-times lock
    // the list refresh takes for its trim, so neither loses the other's line (BUG-026).
    readonly property string clipStoreCmd: "cliphist store; id=$(cliphist list | { IFS= read -r l; printf '%s' \"${l%%\t*}\"; }); t=\"$HOME/.cache/macbar/clip-times\"; "
        + "[ -n \"$id\" ] || exit 0; { command -v flock >/dev/null 2>&1 && flock -w 2 9; l=$(tail -n1 \"$t\" 2>/dev/null); "
        + "[ \"$id\" != \"${l%%\t*}\" ] && printf '%s\\t%s\\n' \"$id\" \"$(date +%s)\" >> \"$t\"; } 9>>\"$t.lock\""
    readonly property string clipListCmd: [
        "if ! command -v cliphist >/dev/null 2>&1; then echo '@@MISSING@@'; exit 0; fi",
        "d=\"$HOME/.cache/macbar\"; mkdir -p \"$d/clip\"; t=\"$d/clip-times\"; touch \"$t\"",
        // the temp list goes away however the script ends; the clip-times update holds the lock the store command takes (BUG-026)
        "l=$(mktemp) || exit 1; trap 'rm -f \"$l\" \"$t.tmp.$$\"' EXIT; trap 'exit 1' INT TERM HUP",
        "cliphist list 2>/dev/null | head -n 300 > \"$l\"",
        "exec 9>>\"$t.lock\"; command -v flock >/dev/null 2>&1 && flock -w 2 9",
        "awk -F'\\t' -v now=\"$(date +%s)\" 'FILENAME==ARGV[1]{s[$1]=1;next} !($1 in s){print $1\"\\t\"now}' \"$t\" \"$l\" >> \"$t\"",
        "tail -n 3000 \"$t\" > \"$t.tmp.$$\" && mv \"$t.tmp.$$\" \"$t\"",
        "exec 9>&-",
        "awk -F'\\t' '$2 ~ /^\\[\\[ binary data/ {print $1}' \"$l\" | head -n 30 | while read -r id; do [ -s \"$d/clip/$id.img\" ] || cliphist decode \"$id\" > \"$d/clip/$id.img\" 2>/dev/null; done",
        "find \"$d/clip\" -type f -mtime +3 -delete 2>/dev/null",
        "cat \"$l\"; echo '@@TIMES@@'; cat \"$t\""
    ].join("\n")

    function clipStart() {
        if (clipHistory && barEnabled && settingsReady) clipProbe.running = true;
        else { clipWatchText.running = false; clipWatchImg.running = false; }
    }
    onSettingsReadyChanged: { clipStart(); updateScreenshotRenameSince(); if (iphoneMirroring) mirrorApply(false, false); if (iphoneControl) hidApply(false); }
    onClipHistoryChanged: clipStart()
    Process {
        id: clipProbe
        command: ["sh", "-c",
            "if ! command -v wl-paste >/dev/null 2>&1 || ! command -v cliphist >/dev/null 2>&1; then echo missing; exit 0; fi; "
            + "mkdir -p \"$HOME/.cache/macbar/clip\"; "
            // look at real wl-paste processes only (`pgrep -f` also matched this very shell, so it always answered "external"
            // and the watchers below never started)
            + "ext=0; for p in $(pgrep -x wl-paste 2>/dev/null); do "
            + "if tr '\\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q cliphist; then ext=1; fi; done; "
            + "if [ $ext = 1 ]; then echo external; else echo ok; fi"]
        stdout: StdioCollector {
            onStreamFinished: {
                root.clipState = text.trim();
                if (root.clipState === "ok") { clipWatchText.running = true; clipWatchImg.running = true; }
            }
        }
    }
    // The watchers die with the shell (parent-death signal via util-linux setpriv): when qs was killed or crashed they stayed
    // behind as orphans. Without setpriv they start as before.  $0 = MIME type, $1 = store command.
    readonly property string clipWatchCmd: "command -v setpriv >/dev/null 2>&1 && exec setpriv --pdeathsig TERM -- wl-paste --type \"$0\" --watch sh -c \"$1\" sh; "
        + "exec wl-paste --type \"$0\" --watch sh -c \"$1\" sh"
    Process { id: clipWatchText; command: ["sh", "-c", root.clipWatchCmd, "text", root.clipStoreCmd] }
    Process { id: clipWatchImg; command: ["sh", "-c", root.clipWatchCmd, "image", root.clipStoreCmd] }

    // Copy confirmation for Ghostty in the glass OSD (Item 306). Ghostty's own "Copied to clipboard" is a flat libadwaita
    // toast; turn it off with `app-notifications = no-clipboard-copy` in ~/.config/ghostty/config. Every new clipboard offer
    // prints its MIME types on one line (wl-paste --watch also fires once at start, that line is skipped). A copy counts when
    // Ghostty is the active window and the offer has text but none of wl-copy's X11 atoms (Ghostty offers only
    // text/plain;charset=utf-8, text/plain and text/html), so MacShell's own wl-copy writes and screenshots stay quiet.
    readonly property string copyWatchCmd: "w='cat >/dev/null; [ \"$CLIPBOARD_STATE\" = data ] && wl-paste --list-types | tr \"\\n\" \" \"; echo'; "
        + "command -v setpriv >/dev/null 2>&1 && exec setpriv --pdeathsig TERM -- wl-paste --watch sh -c \"$w\"; "
        + "exec wl-paste --watch sh -c \"$w\""
    function copyOffered(types) {
        var t = " " + types + " ";
        if (activeAppId !== "com.mitchellh.ghostty" || t.indexOf(" text/plain") < 0 || / (TEXT|STRING|UTF8_STRING) /.test(t)) return;
        osdKind = "copy";
        osdVisible = true;
        osdTimer.restart();
    }
    Process {
        id: copyWatch
        property bool primed: false
        running: root.barEnabled && root.settingsReady
        onRunningChanged: primed = false
        command: ["sh", "-c", root.copyWatchCmd]
        stdout: SplitParser {
            onRead: line => { if (copyWatch.primed) root.copyOffered(String(line || "")); else copyWatch.primed = true; }
        }
    }

    function clipRefresh() {
        if (clipLoading) return;
        clipLoading = true;
        clipListProc.running = true;
    }
    Process {
        id: clipListProc
        command: ["sh", "-c", root.clipListCmd]
        stdout: StdioCollector {
            onStreamFinished: {
                root.clipLoading = false;
                if (text.indexOf("@@MISSING@@") === 0) { root.clipState = "missing"; root.clipEntries = []; return; }
                root.clipEntries = root.clipParse(text);
            }
        }
    }
    function clipWhen(ts) {
        if (!ts) return "";
        var d = new Date(ts * 1000), n = new Date();
        var tm = Qt.formatDateTime(d, root.use24h ? "HH:mm" : "h:mm ap");
        var today = new Date(n.getFullYear(), n.getMonth(), n.getDate()).getTime();
        var day = new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
        if (day === today) return I18n.tr("Copied %1").arg(tm);
        if (day === today - 86400000) return I18n.tr("Copied Yesterday, %1").arg(tm);
        return I18n.tr("Copied %1").arg(I18n.locale().toString(d, "d MMM") + ", " + tm);
    }
    function clipEntry(id, txt, ts) {
        var en = { id: id, text: txt, kind: "text", title: txt, label: I18n.tr("Text"), host: "", thumb: "", color: "" };
        var m = /^\[\[ binary data ([\d.]+ \w+) (\w+) (\d+x\d+) \]\]$/.exec(txt);
        if (m) {
            en.kind = "image";
            en.title = "Image " + m[3].replace("x", "\u00D7");
            en.label = "Image \u2022 " + m[2].toUpperCase() + " \u2022 " + m[1];
            en.thumb = FileUrl.fromPath(clipDir + "/clip/" + id + ".img");
        } else if (/^(https?|ftp):\/\/\S+$/i.test(txt) || /^www\.\S+\.\S+$/i.test(txt)) {
            en.kind = "url";
            en.host = txt.replace(/^[a-z]+:\/\//i, "").split(/[\/?#]/)[0];
            en.label = "URL \u2022 " + en.host;
        } else if (/^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(txt)) {
            en.kind = "color";
            en.color = txt;
            en.label = "Color";
        }
        var w = clipWhen(ts);
        en.sub = en.label + (w !== "" ? " \u2022 " + w : "");
        var low = SearchCore.clipLower(txt, en.label);
        en._text = low._text;
        en._label = low._label;
        return en;
    }
    function clipParse(out) {
        var parts = out.split("@@TIMES@@\n");
        var lines = parts[0].split("\n"), tl = (parts[1] || "").split("\n"), times = {}, res = [], i;
        for (i = 0; i < tl.length; i++) {
            var p = tl[i].split("\t");
            if (p.length >= 2) times[p[0]] = parseInt(p[1]);
        }
        for (i = 0; i < lines.length; i++) {
            var tab = lines[i].indexOf("\t");
            if (tab < 1) continue;
            var id = lines[i].substring(0, tab);
            res.push(clipEntry(id, lines[i].substring(tab + 1), times[id] || 0));
        }
        return res;
    }
    function clipRunner(en) { return function () { root.clipPick(en, undefined); }; }
    function clipFiltered(q) {
        var out = SearchCore.filterClip(clipEntries, q, 150, clipRunner);
        for (var i = 0; i < out.length; i++) out[i].clip = true;      // the action panel treats them as clipboard entries
        return out;
    }
    function clipPick(en, paste) {
        var id = parseInt(en.id);
        if (isNaN(id)) return;
        sh("cliphist decode " + id + " | wl-copy");
        if (paste === undefined ? clipAutoPaste : paste) pasteSoon();
    }
    // a clipboard entry dropped on the desktop: open it (image → viewer, URL → browser, text → editor)
    function clipOpen(en) {
        var id = parseInt(en.id);
        if (isNaN(id)) return;
        if (en.kind === "url") {
            // A copied string is not trusted: xdg-open only gets http(s)/mailto, never file:/data:/javascript:
            // or an app-registered URI handler (#379).
            var u = FileUrl.safeOpenUrl(en.text);
            if (u !== "") Quickshell.execDetached(["xdg-open", u]);
            return;
        }
        var ext = en.kind === "image" ? (/(png|jpe?g|webp|gif|bmp)/i.exec(en.label) || ["png"])[0].toLowerCase() : "txt";
        Quickshell.execDetached(["sh", "-c", 'd="${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}/macshell-clip"; mkdir -p -m 700 "$d"; f="$d/clip-$1.$2"; cliphist decode "$1" > "$f" && exec xdg-open "$f"',
                                 "sh", String(id), ext]);
    }
    function clipDelete(en) {
        if (!en) return;
        var id = parseInt(en.id);
        if (isNaN(id)) return;
        clipEntries = clipEntries.filter(function (x) { return x.id !== en.id; });
        sh("printf '%s\\t\\n' " + id + " | cliphist delete; rm -f \"$HOME/.cache/macbar/clip/" + id + ".img\"");
    }
    function clipClear() {
        clipEntries = [];
        sh("cliphist wipe; rm -f \"$HOME/.cache/macbar/clip-times\" \"$HOME/.cache/macbar/clip/\"*");
    }
    // paste into the app that had focus before Spotlight (terminals paste with Ctrl+Shift+V)
    property var pasteFn: null
    function pasteSoon() {
        pasteFn = appKind(activeAppId) === "terminal" ? keys(["ctrl", "shift"], "v") : keys(["ctrl"], "v");
        pasteTimer.restart();
    }
    Timer { id: pasteTimer; interval: 230; onTriggered: if (root.pasteFn) root.pasteFn() }

    // emoji: search by name / keyword, categories, recents
    // Data comes from the system's own Unicode files when they exist (emoji-test.txt = every emoji with its official name and
    // category, CLDR annotations = search keywords), so it always matches your installed emoji font. EmojiData.js is the fallback.
    property var emojiList: EmojiData.list
    property string emojiSource: "bundled"
    property bool emojiTried: false
    readonly property var emojiIndex: {
        var m = {}, L = root.emojiList;
        for (var i = 0; i < L.length; i++) m[L[i][0]] = L[i];
        return m;
    }
    function emojiEnsure() {
        root.ensureEmojiFont();
        if (emojiTried) return;
        emojiTried = true;
        emojiLoadProc.running = true;
    }
    // Strictly lazy: system emoji catalog is only scanned when the user actually opens the Emoji panel (spSetMode("emoji")),
    // saving both idle RAM and Spotlight first-open CPU; EmojiData.js provides instant initial entries meanwhile.
    readonly property string emojiLoadCmd: [
        "t=''; for f in /usr/share/unicode/emoji/emoji-test.txt /usr/share/unicode/ucd/emoji/emoji-test.txt /usr/share/unicode-emoji/emoji-test.txt /usr/local/share/unicode/emoji/emoji-test.txt \"$HOME/.local/share/unicode/emoji-test.txt\"; do [ -r \"$f\" ] && { t=\"$f\"; break; }; done",
        "[ -z \"$t\" ] && t=$(find /usr/share /usr/local/share -maxdepth 6 -name emoji-test.txt 2>/dev/null | head -n1)",
        "[ -z \"$t\" ] && { echo '@@NONE@@'; exit 0; }",
        "echo '@@TEST@@'; grep -E '^(# (sub)?group:|[0-9A-F])' \"$t\"",
        "echo '@@CLDR@@'",
        "for d in annotations annotationsDerived; do f=''; for b in /usr/share/unicode/cldr/common /usr/share/unicode-cldr/common /usr/share/cldr/common /usr/share/unicode/cldr; do [ -r \"$b/$d/en.xml\" ] && { f=\"$b/$d/en.xml\"; break; }; done",
        "  [ -z \"$f\" ] && f=$(find /usr/share /usr/local/share -maxdepth 7 -path \"*/$d/en.xml\" 2>/dev/null | head -n1)",
        "  [ -n \"$f\" ] && grep -h '<annotation ' \"$f\"; done; true"
    ].join("\n")
    Process {
        id: emojiLoadProc
        command: ["sh", "-c", root.emojiLoadCmd]
        stdout: StdioCollector { onStreamFinished: root.emojiLoad(text) }
    }
    function emojiLoad(out) {
        var iT = out.indexOf("@@TEST@@\n"), iC = out.indexOf("@@CLDR@@\n");
        if (iT < 0 || iC < iT) return;                                  // no emoji-test.txt on this system: keep EmojiData.js
        var testTxt = out.substring(iT + 9, iC), cldrTxt = out.substring(iC + 9), m, i;
        function unesc(x) { return x.replace(/&quot;/g, "\"").replace(/&apos;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&"); }
        var kw = {}, re = /<annotation cp="([^"]+)"( type="tts")?>([^<]*)<\/annotation>/g;
        while ((m = re.exec(cldrTxt)) !== null) {
            if (m[2]) continue;
            var key = m[1].replace(/\uFE0F/g, "");
            kw[key] = (kw[key] ? kw[key] + " | " : "") + unesc(m[3]);
        }
        var cats = { "Smileys & Emotion": 0, "People & Body": 1, "Animals & Nature": 2, "Food & Drink": 3, "Travel & Places": 4,
                     "Activities": 5, "Objects": 6, "Symbols": 7, "Flags": 8 };
        var cat = -1, list = [], lines = testTxt.split("\n");
        for (i = 0; i < lines.length; i++) {
            var ln = lines[i];
            if (ln.charAt(0) === "#") {
                m = /^# group: (.+)$/.exec(ln);
                if (m) cat = cats[m[1].trim()] !== undefined ? cats[m[1].trim()] : -1;      // "Component" (skin tones, hair) -> skipped
                continue;
            }
            if (cat < 0) continue;
            m = /^[0-9A-F ]+;\s*(\S+)\s*#\s*(\S+)\s+E\d+(?:\.\d+)?\s+(.+)$/.exec(ln);
            if (!m || m[1] !== "fully-qualified") continue;
            var name = m[3].trim();
            if (name.indexOf("skin tone") >= 0) continue;                  // tone variants would triple the grid; the base emoji is kept
            var extra = (kw[m[2].replace(/\uFE0F/g, "")] || "").replace(/ \| /g, " ");
            list.push([m[2], name, extra, cat, (name + " " + extra).toLowerCase()]);
        }
        if (list.length < 800) return;                                  // looks wrong, keep the bundled list
        root.emojiList = list;
        root.emojiSource = "system";
    }
    function emojiItems(q, cat) {
        var L = root.emojiList, out = [], i;
        q = (q || "").trim().toLowerCase();
        if (q !== "") {
            var hits = [];
            for (i = 0; i < L.length; i++) {
                var p = L[i][4].indexOf(q);
                if (p < 0) continue;
                var nm = L[i][1].toLowerCase();
                // exact name, name starts with it, exact keyword (e.g. "smile" -> grinning face), a word of the name, anything else
                hits.push([nm === q ? 0 : (nm.indexOf(q) === 0 ? 1 : ((" " + L[i][2] + " ").indexOf(" " + q + " ") >= 0 ? 2
                           : (nm.indexOf(" " + q) >= 0 ? 3 : (p === 0 ? 4 : 5)))), i]);
            }
            hits.sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
            for (i = 0; i < hits.length && i < 240; i++) out.push(L[hits[i][1]]);
            return out;
        }
        if (cat === 0) {
            for (i = 0; i < emojiRecent.length; i++) if (emojiIndex[emojiRecent[i]]) out.push(emojiIndex[emojiRecent[i]]);
            return out;
        }
        for (i = 0; i < L.length; i++) if (L[i][3] === cat - 1) out.push(L[i]);
        return out;
    }
    function emojiPick(en, paste) {
        if (!en) return;
        var r = [en[0]];
        for (var i = 0; i < emojiRecent.length && r.length < 24; i++) if (emojiRecent[i] !== en[0]) r.push(emojiRecent[i]);
        emojiRecent = r;
        Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", en[0]]);
        if (paste === undefined ? clipAutoPaste : paste) pasteSoon();
    }

    // the MacShell logo: the icon of MacShell's own windows in the Alt+Tab switcher
    readonly property string logoPath: decodeURIComponent(String(Qt.resolvedUrl("shared/assets/macshell-logo.png")).replace(/^file:\/\//, ""))
    // ── applications for Spotlight ──
    function iconSrc(name) {
        var fb = Quickshell.iconPath("application-x-executable", true);
        if (!name) return fb;
        if (name.indexOf("/") === 0) return FileUrl.fromPath(name);
        var p = Quickshell.iconPath(name, true);
        return p !== "" ? p : fb;
    }
    readonly property var appList: {
        var vals = DesktopEntries.applications.values, out = [];
        for (var i = 0; i < vals.length; i++) if (!vals[i].noDisplay) out.push(vals[i]);
        out.sort(function (a, b) { return a.name.localeCompare(b.name); });
        return out;
    }
    readonly property var appCats: [
        ["Game", "Games"], ["Office", "Productivity & Finance"], ["Finance", "Productivity & Finance"],
        ["Network", "Internet & Social"], ["WebBrowser", "Internet & Social"], ["Development", "Developer Tools"],
        ["Graphics", "Graphics & Design"], ["AudioVideo", "Music & Video"], ["Audio", "Music & Video"],
        ["Video", "Music & Video"], ["Education", "Education & Science"], ["Science", "Education & Science"],
        ["Settings", "System"], ["System", "System"], ["Utility", "Utilities"]
    ]
    readonly property var catOrder: ["Games", "Productivity & Finance", "Internet & Social", "Developer Tools",
                                     "Graphics & Design", "Music & Video", "Education & Science", "Utilities", "System"]
    function appCategory(e) {
        var c = e.categories || [];
        for (var i = 0; i < appCats.length; i++)
            for (var j = 0; j < c.length; j++)
                if (c[j] === appCats[i][0]) return appCats[i][1];
        return "Utilities";
    }
    readonly property var appSections: {
        var list = appList, usage = appUsage, i, j;
        var used = list.filter(function (e) { return (usage[e.id] || 0) > 0; });
        used.sort(function (a, b) { return (usage[b.id] || 0) - (usage[a.id] || 0); });
        var sug = used.slice(0, 10);
        for (i = 0; i < list.length && sug.length < 5; i++) {
            var dup = false;
            for (j = 0; j < sug.length; j++) if (sug[j].id === list[i].id) { dup = true; break; }
            if (!dup) sug.push(list[i]);
        }
        var map = {};
        for (i = 0; i < list.length; i++) {
            var cat = appCategory(list[i]);
            if (!map[cat]) map[cat] = [];
            map[cat].push(list[i]);
        }
        var secs = [{ name: "Suggestions", apps: sug }];
        for (i = 0; i < catOrder.length; i++) if (map[catOrder[i]]) secs.push({ name: catOrder[i], apps: map[catOrder[i]] });
        return secs;
    }
    // Lowercased names / generic names / comments / keywords, rebuilt whenever appList changes.
    readonly property var appSearchIndex: SearchCore.buildAppIndex(appList)
    function searchApps(q) {
        return SearchCore.searchApps(appSearchIndex, q, appUsage);
    }
    // category chip labels of the Applications panel (Suggestions is the home view itself, not a category)
    readonly property var appCatNames: appSections.slice(1).map(function (s) { return s.name; })
    function appSearchSection(q) {
        var r = searchApps(q);
        return r.length > 0 ? [{ name: "Top Hits", apps: r }] : [];
    }
    function launchApp(e) {
        if (!e) return;
        var u = {};
        for (var k in appUsage) u[k] = appUsage[k];
        u[e.id] = (u[e.id] || 0) + 1;
        appUsage = u;
        if (hub && hub.dock && typeof hub.dock.notifyLaunching === "function")
            hub.dock.notifyLaunching(e.id || e.name);
        runEntry(e);
    }
    // the second instance: each desktop file's Exec line again, detached from the launcher's own process
    function launchAppNew(e) {
        if (!e) return;
        var cmd = [];
        try { cmd = e.command ? Array.prototype.slice.call(e.command) : []; } catch (err) { cmd = []; }
        if (cmd.length > 0) Quickshell.execDetached(cmd);
        else launchApp(e);
    }
    // Quickshell's DesktopEntry.execute() ignores Terminal=true, so TUI apps (htop, btop, ncdu, ...) started and died at once.
    // Those entries are run inside the configured terminal instead ("$@" keeps every argument intact, no quoting issues).
    function runEntry(e) {
        if (!e) return;
        var cmd = [];
        try { cmd = e.command ? Array.prototype.slice.call(e.command) : []; } catch (err) { cmd = []; }
        if (e.runInTerminal === true && cmd.length > 0) {
            var t = (terminal || "").trim() !== "" ? terminal : "kitty";
            var wd = "";
            try { wd = e.workingDirectory || ""; } catch (err2) { wd = ""; }
            var script = (wd !== "" ? "cd \"$MS_WD\" 2>/dev/null; " : "")
                       + "if command -v " + t.split(/\s+/)[0] + " >/dev/null 2>&1; then exec " + t + " -e \"$@\"; fi; "
                       + "for tm in kitty alacritty foot wezterm ghostty konsole xterm; do command -v $tm >/dev/null 2>&1 && exec $tm -e \"$@\"; done";
            Quickshell.execDetached(["env", "MS_WD=" + wd, "sh", "-c", script, "sh"].concat(cmd));
            return;
        }
        e.execute();
    }
    function appRunner(e) { return function () { launchApp(e); }; }
    function appItems(q, limit) {
        var r = searchApps(q), out = [];
        for (var i = 0; i < r.length && i < limit; i++)
            out.push({ title: r[i].name, sub: r[i].genericName || I18n.tr("Application"), icon: iconSrc(r[i].icon),
                       glyph: "", confirm: false, appEntry: r[i], run: appRunner(r[i]) });
        return out;
    }
    function settingsItems(q, limit) {
        var s = (q || "").trim().toLowerCase();
        if (s.length < 2) return [];
        var dock = hub && hub.dock;
        if (!dock || dock.settingsEnabled === false || !dock.settingsPanes) return [];
        var panes = dock.settingsPanes, hits = [], i;
        var norm = s.replace(/-/g, "");
        if (norm.length < 2) return [];
        for (i = 0; i < panes.length; i++) {
            var p = panes[i], name = String(p.name || ""), trName = I18n.tr(name);
            var nl = name.toLowerCase(), tl = trName.toLowerCase(), kl = String(p.keys || "").toLowerCase();
            var sc = 0;
            if (nl === s || tl === s || nl.replace(/-/g, "") === norm || tl.replace(/-/g, "") === norm) sc = 100;
            else if (nl.indexOf(s) === 0 || tl.indexOf(s) === 0 || nl.replace(/-/g, "").indexOf(norm) === 0 || tl.replace(/-/g, "").indexOf(norm) === 0) sc = 80;
            else if ((" " + nl).indexOf(" " + s) >= 0 || (" " + tl).indexOf(" " + s) >= 0) sc = 65;
            else if (nl.indexOf(s) >= 0 || tl.indexOf(s) >= 0) sc = 50;
            else if ((" " + kl).indexOf(" " + s) >= 0) sc = 40;
            else if (s.length >= 3 && kl.indexOf(s) >= 0) sc = 25;
            if (sc > 0) hits.push({ p: p, label: trName, s: sc });
        }
        hits.sort(function (a, b) { return b.s - a.s; });
        var out = [], cap = limit || 3;
        for (i = 0; i < hits.length && out.length < cap; i++) {
            out.push({
                title: hits[i].label,
                sub: I18n.tr("System Settings"),
                icon: "",
                glyph: "gear",
                confirm: false,
                run: (function (id) { return function () { root.openSettings(id); }; })(hits[i].p.id)
            });
        }
        return out;
    }
    function actionItems(q, prefixOnly) {
        var all = [
            { title: I18n.tr("Toggle Dark Mode"), aliases: ["dark", "light", "theme", "appearance"], glyph: "contrast",
              run: function () { root.setAppearance(root.darkMode ? "light" : "dark"); } },
            { title: root.activeFocusProfile ? I18n.tr("Turn Off Focus") : I18n.tr("Toggle Do Not Disturb"), aliases: ["dnd", "focus"], glyph: "moon",
              run: function () { root.toggleDnd(); } },
            { title: I18n.tr("Mission Control"), aliases: ["mc", "spaces", "overview"], glyph: "layers",
              run: function () { if (hub && hub.mc) hub.mc.toggleMission(""); } },
            { title: I18n.tr("Toggle Stage Manager"), aliases: ["stage", "stagemanager"], glyph: "layers",
              run: function () { root.toggleStageManager(); } },
            { title: I18n.tr("TV Mode"), aliases: ["tv", "tv mode", "tv-modus", "tvmodus", "big screen"],
              sub: root.tvMode ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              glyph: "tv", run: function () { root.toggleTvMode(); } },
            { title: I18n.tr("Show Desktop"), aliases: ["desktop"], glyph: "folder",
              run: function () { if (hub && hub.wm) hub.wm.toggleRevealDesktop(""); } },
            { title: I18n.tr("Window Left"), aliases: ["window left", "snap left", "left half", "tile left"], glyph: "chevron",
              run: function () { root.snapWindow("left"); } },
            { title: I18n.tr("Window Right"), aliases: ["window right", "snap right", "right half", "tile right"], glyph: "chevron",
              run: function () { root.snapWindow("right"); } },
            { title: I18n.tr("Maximize Window"), aliases: ["maximize", "maximise", "zoom", "window max"], glyph: "monitor",
              run: function () { root.snapWindow("max"); } },
            { title: I18n.tr("Center Window"), aliases: ["center window", "centre window", "window center"], glyph: "layers",
              run: function () { root.snapWindow("center"); } },
            { title: I18n.tr("New Quick Note"), aliases: ["quick note", "quicknote"], glyph: "doc",
              run: function () { if (hub && hub.wm) hub.wm.openQuickNote(); } },
            { title: I18n.tr("Open Clock & Timers"), aliases: ["clock", "alarm"], glyph: "clock",
              run: function () { if (hub && hub.clock) hub.clock.open("timers"); } },
            { title: I18n.tr("Time Machine Snapshots"), aliases: ["timemachine", "time machine", "backup", "snapper"], glyph: "clock",
              run: function () { if (hub && hub.eco) hub.eco.openTimeMachine(); } },
            { title: I18n.tr("Finder Companion"), aliases: ["finder", "files"], glyph: "folder",
              run: function () { if (hub && hub.eco) hub.eco.openFinder(""); } },
            { title: I18n.tr("AirDrop & Continuity"), aliases: ["airdrop", "continuity", "phone", "scrcpy"], glyph: "airdrop",
              run: function () { if (hub && hub.eco) hub.eco.openContinuity(); } },
            { title: I18n.tr("iPhone Mirroring"), glyph: "airplay",
              aliases: ["iphone", "ipad", "airplay", "airplay mirroring", "screen mirroring", "mirroring", "uxplay"],
              sub: root.mirrorState === "missing" ? I18n.tr("uxplay not installed \u2013 open Sharing settings")
                   : root.iphoneMirroring ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              run: function () { if (root.mirrorState === "missing") openSettings("sharing"); else root.toggleIphoneMirroring(); } },
            { title: I18n.tr("iPhone Control (Bluetooth)"), glyph: "bluetooth",
              aliases: ["iphone control", "control iphone", "bluetooth mouse", "bluetooth keyboard", "assistivetouch"],
              sub: root.hidState === "unavailable" && !root.iphoneControl ? I18n.tr("Not available \u2013 open Sharing settings")
                   : root.iphoneControl ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              run: function () { if (root.hidState === "unavailable" && !root.iphoneControl) openSettings("sharing"); else root.toggleIphoneControl(); } },
            { title: I18n.tr("Capture Toolbar"), aliases: ["capture", "screenshot bar"], glyph: "search",
              run: function () { if (hub && hub.capture) hub.capture.openToolbar(); } },
            { title: I18n.tr("Activity Monitor"), aliases: ["activity", "processes", "task manager"], glyph: "cpu",
              run: function () { if (hub && hub.dialogs) hub.dialogs.openActivity(); } },
            { title: I18n.tr("Force Quit Applications"), aliases: ["force quit", "kill"], glyph: "close",
              run: function () { if (hub && hub.dialogs) hub.dialogs.openForceQuit(); } },
            { title: I18n.tr("Screenshot Selection\u2026"), aliases: ["screenshot", "capture"], glyph: "search",
              run: function () { root.shot("sel"); } },
            { title: I18n.tr("Reload Hyprland Config"), aliases: ["reload", "reload config", "hyprland reload"], glyph: "restart",
              run: function () { Quickshell.execDetached(["hyprctl", "reload"]); } },
            { title: root.recording ? I18n.tr("Stop Screen Recording") : I18n.tr("Start Screen Recording"), aliases: ["record", "recording"], glyph: "record",
              run: function () { root.toggleRecording(); } },
            { title: I18n.tr("Empty Trash"), aliases: ["trash"], glyph: "close", confirm: true,
              run: function () { if (hub && hub.dock) hub.dock.emptyTrash(); } },
            { title: I18n.tr("Lock Screen"), glyph: "lock", run: function () { root.lockScreen(); } },
            { title: I18n.tr("Sleep"), glyph: "moon", run: function () { root.sleepMachine(); } },
            { title: I18n.tr("System Settings\u2026"), aliases: ["settings", "system settings", "einstellungen"],
              glyph: "gear", run: function () { openSettings(); } },
            { title: I18n.tr("Log Out"), glyph: "logout", confirm: true, run: function () { root.logOut(); } },
            { title: I18n.tr("Restart"), glyph: "restart", confirm: true, run: function () { sh("systemctl reboot"); } },
            { title: I18n.tr("Shut Down"), glyph: "power", confirm: true, run: function () { sh("systemctl poweroff"); } }
        ];
        // a connected iPhone: hand it mouse and keyboard (Ctrl+Alt+Esc gives them back)
        if (root.iphoneControl && root.hidState === "running")
            all.push({ title: I18n.tr("Take Control of iPhone"), aliases: ["control iphone", "iphone control"], glyph: "bluetooth",
                       sub: I18n.tr("Mouse and keyboard go to the iPhone \u2013 Ctrl+Alt+Esc gives them back"),
                       run: function () { root.hidSignal("capture"); } });
        // Append user-defined custom Spotlight actions/shortcuts from settings.json
        var custom = (typeof spotlightActions !== "undefined" && Array.isArray(spotlightActions)) ? spotlightActions : [];
        for (var ci = 0; ci < custom.length; ci++) {
            var ca = custom[ci];
            if (!ca || !ca.title || !ca.cmd) continue;
            all.push({
                title: String(ca.title),
                aliases: ca.key ? [String(ca.key).toLowerCase()] : [],
                glyph: "bolt",
                run: (function (c) { return function () { root.sh(c); }; })(String(ca.cmd))
            });
        }
        var s = (q || "").trim().toLowerCase(), out = [];
        for (var i = 0; i < all.length; i++) {
            var action = all[i];
            var preferred = !!action.aliases && action.aliases.indexOf(s) >= 0;
            var match = action.title.toLowerCase().indexOf(s);
            if (!preferred && (match < 0 || (prefixOnly && match !== 0))) continue;
            var item = { title: action.title, sub: action.sub || I18n.tr("Action"), icon: "", glyph: action.glyph,
                         confirm: action.confirm === true, run: action.run, preferred: preferred };
            if (preferred) out.unshift(item);
            else out.push(item);
        }
        return out;
    }
    function windowItems(q) {
        var out=[], s=(q||"").trim().toLowerCase(); if(!s)return out;
        var ts=Hyprland.toplevels.values;
        for(var i=0;i<ts.length&&out.length<4;i++){
            var t=ts[i], o=t.lastIpcObject||{}, title=String(o.title||t.title||""), cls=String(o["class"]||t.appId||""), app=root.lookup(cls), label=title||app&&app.name||cls;
            if((label+" "+cls+" "+(app?app.name:" ")).toLowerCase().indexOf(s)<0)continue;
            var addr=String(o.address||t.address||""); if(addr!=="" && addr.indexOf("0x")!==0) addr="0x"+addr;
            (function(win,addr,workspace,cl,name,icon){out.push({title:name,sub:I18n.tr("Open Window"),icon:icon||"",glyph:"layers",run:function(){root.swPending={addr:addr,ws:workspace,cls:cl};swFocusTimer.restart();}});})(t,addr,o.workspace&&o.workspace.id>0?o.workspace.id:0,cls,label,app?root.iconSrc(app.icon):"");
        }
        return out;
    }
    function pathItem(path, isDir, subPrefix, snippet, sizeBytes) {
        var home = Quickshell.env("HOME") || "";
        var shown = (home && path.indexOf(home + "/") === 0) ? "~" + path.substring(home.length) : path;
        var kind = Spotlight.fileKindFromPath(path, isDir);
        var fileUrl = FileUrl.fromPath(path);
        var subLine = (snippet ? snippet + " \u00b7 " : "") + (subPrefix ? subPrefix + " \u00b7 " : "") + shown;
        return {
            title: path.substring(path.lastIndexOf("/") + 1) || path,
            sub: subLine,
            path: true,
            filePath: path,
            isDir: !!isDir,
            fileKind: kind,
            sizeBytes: Number(sizeBytes) || 0,
            snippet: snippet || "",
            preview: kind === "image" ? fileUrl : "",
            glyph: isDir ? "folder" : "doc",
            run: (function (p) { return function () { root.openPath(p); }; })(path)
        };
    }
    function fileItems(q) {
        var out = [];
        for (var i = 0; i < fileHits.length && out.length < 60; i++) {
            var h = fileHits[i];
            if (typeof h === "string") out.push(pathItem(h, false, "", "", 0));
            else if (h && h.path) out.push(pathItem(h.path, !!h.isDir, "", h.snippet || "", h.size || 0));
        }
        return out;
    }
    function recentItems() {
        var out = [];
        for (var i = 0; i < recentHits.length && out.length < 40; i++) out.push(pathItem(recentHits[i].path, recentHits[i].kind === "d", relTime(recentHits[i].t)));
        return out;
    }
    function isScreenshotQuery(q) { return /^shot(?:\s|$)/i.test(q); }
    function screenshotItems(q) {
        var message;
        if (!screenshotSearchEnabled) message = I18n.tr("Enable screenshot search in System Settings");
        else if (q !== screenshotSearch.request) message = I18n.tr("Searching screenshots…");
        else if (screenshotSearch.hits.length > 0) return screenshotSearch.hits.map(function (hit) {
            var item = pathItem(hit.path, false, "");
            if (hit.title) item.title = hit.title;
            if (hit.description) item.sub = hit.description;
            item.icon = FileUrl.fromPath(hit.path);
            item.preview = item.icon;           // hovering the row shows the screenshot larger (shotPeek)
            return item;
        });
        else if (screenshotSearch.failed || screenshotSearch.indexFailed) message = I18n.tr("Screenshot index unavailable");
        else if (screenshotSearch.pending) message = I18n.tr("Searching screenshots…");
        else if (screenshotSearch.indexing) message = I18n.tr("Indexing screenshots…");
        else message = I18n.tr("No matching screenshots");
        return [{title: message, sub: I18n.tr("Screenshots"), glyph: "search"}];
    }
    // Spotlight hot words: "apps " / "app ", "files " / "file ", "actions " / "action ", "clip " / "clipboard ", "emoji " / "emojis "
    // at the start of the home field switch to that mode (any case); returns { mode, rest } with the typed filter after the word, or null
    function spHotWord(text) {
        var m = /^(apps?|files?|actions?|clip(?:board)?|cb|emojis?|:(?:emoji)?)\s+/i.exec(text || "");
        if (!m) return null;
        var w = m[1].toLowerCase();
        return { mode: w.indexOf("app") === 0 ? "apps" : w.indexOf("file") === 0 ? "files" : w.indexOf("action") === 0 ? "actions"
                     : (w.indexOf("clip") === 0 || w === "cb") ? "clip" : "emoji", rest: text.slice(m[0].length) };
    }
    // Spotlight results for one scope chip. "all" (or a typed "file " prefix) is the mixed home list; the other chips list only
    // their kind, with a "No Results" row so the panel and its chips stay on screen when a scope has nothing.
    function scopedItems(q, scope) {
        if (scope === "all" || /^(file|find)\s/i.test(q || "")) return homeItems(q);
        if (scope === "semantic") {
            var sem = (typeof spotContent !== "undefined" && spotContent) ? spotContent.semanticItems("~ " + q, []) : [];
            if (sem.length > 0) return sem;
            return [{ title: I18n.tr("Searching semantically…"), sub: I18n.tr("Semantic"), glyph: "search",
                      hint: true, run: function () {} }];
        }
        var r = scope === "apps" ? appItems(q, 12) : scope === "files" ? homeItems("file " + q)
              : scope === "settings" ? settingsItems(q, 12) : actionItems(q);
        return r.length > 0 ? r : [{ title: I18n.tr("No Results"), sub: "", glyph: "search", hint: true, run: function () {} }];
    }
    // Side effects of a Spotlight home query (file search, dictionary lookup, FX rates). They run when the query changes,
    // never from the homeItems result binding: a fetch started there re-ran on every re-evaluation (an endless curl loop
    // for a word without definition, BUG-003; a file search per binding pass, BUG-015).
    function homeQueryEffects(q) {
        if (q === null || q === undefined) return;
        q = String(q);
        if (isScreenshotQuery(q) || (typeof spotContent !== "undefined" && spotContent && spotContent.isAsk(q))) return;
        if (/^(file|find)\s+/i.test(q)) {
            var fq = q.trim().toLowerCase().replace(/^(file|find)\s+/, "").trim();
            if (fq !== "") updateFileSearch(fq);
            return;
        }
        var calc = Spotlight.parseCalculator(q, fxRates);
        if (calc && calc.kind === "currency") ensureFxRates();
        var qa = Spotlight.parseQuickAction(q);
        if (qa && qa.kind === "define") lookupWord(qa.word);
    }
    function homeItems(q) {
        var out = [], s = (q || "").trim().toLowerCase();
        if (isScreenshotQuery(q)) return screenshotItems(q);
        if (typeof spotContent !== "undefined" && spotContent && spotContent.isAsk(q)) return spotContent.askItems(q);
        if (/^(file|find)\s+/i.test(q || "")) {
            var fq=s.replace(/^(file|find)\s+/,"").trim();
            if (fq === "") {
                out = recentItems();
                if (out.length === 0) out.push({title:recentLoading?I18n.tr("Loading recent files…"):I18n.tr("No recent files"),sub:I18n.tr("Files"),glyph:"folder",hint:true,run:function(){}});
                return out;
            }
            out=fileItems(fq); if(out.length===0) out.push({title:fileSearchPending?I18n.tr("Searching files…"):I18n.tr("No matching files"),sub:I18n.tr("Files"),glyph:"folder",hint:true,run:function(){}});
            return out;
        }
        if(s.length>0) out=appItems(q,4);
        // Inline calculator card (currency, units, dimensions, percent, plain math) from the one shared parser.
        // Its row carries the split-view card so the preview pane shows the result while the list keeps its width for rows.
        var calc = (typeof Spotlight !== "undefined") ? Spotlight.parseCalculator(q, typeof fxRates !== "undefined" ? fxRates : null) : null;
        if (calc) {
            out.unshift({
                title: calc.valueText,
                sub: I18n.tr("Calculator") + " \u00b7 " + calc.detail + " \u00b7 " + I18n.tr("Return copies"),
                glyph: calc.kind === "unit" || calc.kind === "currency" ? "link" : "search",
                card: calc.card,
                actionValue: calc.copy,
                run: (function (val) { return function () { root.copyWithFeedback(val); }; })(calc.copy)
            });
        }
        // Snippets: "snip signature" expands a saved text snippet; Return copies it, the action panel pastes it
        var snip = (typeof Spotlight !== "undefined") ? Spotlight.findSnippet(q, spotlightSnippets) : null;
        if (snip) {
            out.unshift({
                title: snip.name + " \u2014 " + snip.text.replace(/\s+/g, " ").substring(0, 80),
                sub: I18n.tr("Snippet") + " \u00b7 " + I18n.tr("Return copies"),
                glyph: "doc",
                snippetText: snip.text,
                card: { kind: "snippet", title: snip.name, subtitle: "Snippet", body: snip.text },
                actionValue: snip.text,
                run: (function (t) { return function () { root.copyWithFeedback(t); }; })(snip.text)
            });
        }
        // Quicklinks / bangs: "g cats" opens the search, "gh <repo>" GitHub, ... a bare key shows what it would open
        var ql = (typeof Spotlight !== "undefined") ? Spotlight.parseQuicklink(q, spotlightQuicklinks) : null;
        if (ql && (ql.ready || out.length === 0)) {
            out.unshift({
                title: ql.ready ? (I18n.tr("Search") + " " + ql.name + ": " + ql.query) : (ql.name + (ql.query === "" ? "" : ": " + ql.query)),
                sub: ql.ready ? ql.url : I18n.tr("Quicklink") + " \u00b7 " + I18n.tr("type a query after the key"),
                glyph: "globe",
                quicklink: ql,
                run: (function (u) { return function () { if (u !== "") Quickshell.execDetached(["xdg-open", u]); }; })(ql.url)
            });
        }
        // Spotlight Quick Keys & Inline Knowledge Cards (timer, note, remind, focus, define, weather, stock)
        var qa = (typeof Spotlight !== "undefined") ? Spotlight.parseQuickAction(q) : null;
        if (qa) {
            if (qa.kind === "timer") {
                var durLabel = MenuBar.fmtShortClock(qa.ms);
                out.unshift({
                    title: I18n.tr("Start Timer") + " " + durLabel + (qa.label ? (" \u2014 " + qa.label) : ""),
                    sub: I18n.tr("Quick Key \u00b7 Clock Timer"),
                    glyph: "clock",
                    run: (function (ms, lbl) { return function () { if (hub && hub.clock) hub.clock.startTimer(ms, lbl); }; })(qa.ms, qa.label)
                });
            } else if (qa.kind === "note") {
                out.unshift({
                    title: I18n.tr("Add Note") + ": " + qa.text,
                    sub: I18n.tr("Quick Key \u00b7 Quick Note"),
                    glyph: "doc",
                    run: (function (txt) {
                        return function () {
                            Quickshell.execDetached(["sh", "-c", "mkdir -p \"$HOME/.config/macbar\" && printf '\\n%s\\n' \"$1\" >> \"$HOME/.config/macbar/quicknote.txt\"", "sh", txt]);
                            if (hub && hub.wm) hub.wm.openQuickNote();
                        };
                    })(qa.text)
                });
            } else if (qa.kind === "remind") {
                out.unshift({
                    title: I18n.tr("Create Reminder") + ": " + qa.text,
                    sub: I18n.tr("Quick Key \u00b7 Reminder"),
                    glyph: "bell",
                    run: (function (txt) {
                        return function () {
                            Quickshell.execDetached(["sh", "-c", "mkdir -p \"$HOME/.config/macbar\" && printf '%s  %s\\n' \"$(date '+%Y-%m-%d %H:%M')\" \"$1\" >> \"$HOME/.config/macbar/reminders.txt\" && notify-send -a macbar 'Reminder Saved' \"$1\"", "sh", txt]);
                        };
                    })(qa.text)
                });
            } else if (qa.kind === "focus") {
                var ft = qa.target;
                if (ft === "off" || ft === "none") {
                    out.unshift({ title: I18n.tr("Turn Off Focus"), sub: I18n.tr("Focus Mode"), glyph: "moon", run: function () { root.setFocusMode("", false); } });
                } else {
                    for (var fpi = 0; fpi < focusProfiles.length; fpi++) {
                        var fp = focusProfiles[fpi];
                        if (!ft || fp.id.indexOf(ft) >= 0 || fp.name.toLowerCase().indexOf(ft) >= 0) {
                            out.unshift({
                                title: I18n.tr("Enable Focus") + ": " + I18n.tr(fp.name),
                                sub: I18n.tr("Focus Mode"),
                                glyph: fp.glyph || "moon",
                                run: (function (fid) { return function () { root.setFocusMode(fid, false); }; })(fp.id)
                            });
                        }
                    }
                }
            } else if (qa.kind === "define") {
                var dr = dictResult;
                var defBody = dr ? dr.defs.map(function (d) { return (d.pos ? ("(" + d.pos + ") ") : "") + d.text; }).join("\n\n")
                                 : (dictPending ? I18n.tr("Looking up definition\u2026") : I18n.tr("No definition found"));
                out.unshift({
                    title: dr ? (dr.word + (dr.phonetic ? "  " + dr.phonetic : "")) : (I18n.tr("Define") + " " + qa.word),
                    sub: dr && dr.defs.length > 0 ? dr.defs[0].text : I18n.tr("Dictionary"),
                    glyph: "doc",
                    card: { kind: "dictionary", title: dr ? dr.word : qa.word, subtitle: dr ? (dr.phonetic || "Dictionary") : "Dictionary", body: defBody },
                    run: (function (txt) { return function () { Quickshell.execDetached(["wl-copy", txt]); }; })(defBody)
                });
            } else if (qa.kind === "weather") {
                var wgt = hub && hub.widgets ? hub.widgets : null;
                var wTitle = (wgt && wgt.wxReady) ? (wgt.wxCity + " \u00b7 " + Math.round(wgt.wxTemp) + "\u00b0") : I18n.tr("Weather");
                var wSub = (wgt && wgt.wxReady && wgt.wxInfo) ? (wgt.wxInfo.t + " \u00b7 H:" + Math.round(wgt.wxHi) + "\u00b0 L:" + Math.round(wgt.wxLo) + "\u00b0") : I18n.tr("Current weather");
                out.unshift({
                    title: wTitle, sub: wSub, glyph: "sun",
                    card: { kind: "weather", title: wTitle, subtitle: wSub, body: (wgt && wgt.wxReady) ? ("Location: " + wgt.wxCity + "\nTemperature: " + Math.round(wgt.wxTemp) + "\u00b0\nHigh / Low: " + Math.round(wgt.wxHi) + "\u00b0 / " + Math.round(wgt.wxLo) + "\u00b0") : "Weather widget data loading\u2026" },
                    run: function () { Quickshell.execDetached(["xdg-open", "https://wttr.in"]); }
                });
            } else if (qa.kind === "stock") {
                var sym = qa.symbol;
                var ex = hub && hub.widgets && hub.widgets.extra ? hub.widgets.extra : null;
                var foundSt = null;
                if (ex && Array.isArray(ex.stocks)) {
                    for (var si = 0; si < ex.stocks.length; si++) {
                        if (String(ex.stocks[si].sym || "").toUpperCase() === sym) { foundSt = ex.stocks[si]; break; }
                    }
                }
                var stTitle = foundSt ? (sym + "  " + foundSt.price + " (" + foundSt.chg + ")") : ("$" + sym);
                var stSub = foundSt ? I18n.tr("Stock Quote") : I18n.tr("Open quote on Yahoo Finance");
                out.unshift({
                    title: stTitle, sub: stSub, glyph: "link",
                    card: { kind: "stock", title: sym, subtitle: stTitle, body: foundSt ? ("Symbol: " + sym + "\nPrice: " + foundSt.price + "\nChange: " + foundSt.chg) : ("Press Return to open " + sym + " on Yahoo Finance.") },
                    run: (function (sy) { return function () { Quickshell.execDetached(["xdg-open", "https://finance.yahoo.com/quote/" + encodeURIComponent(sy)]); }; })(sym)
                });
            }
        }
        var acts=actionItems(q,true);
        if(acts.length>0 && acts[0].preferred) out.unshift(acts.shift());
        var wins=windowItems(q); for(var j=0;j<wins.length&&out.length<6;j++)out.push(wins[j]);
        var cont=(typeof spotContent !== "undefined" && spotContent) ? spotContent.items(q, out) : []; for(var ci=0;ci<cont.length&&ci<4&&out.length<6;ci++)out.push(cont[ci]);
        var prefs=settingsItems(q,3);
        var actCap=6;
        if(prefs.length>0){
            actCap=5;
            var fitActs=Math.min(acts.length,Math.max(0,6-out.length));
            if(out.length+fitActs>5) out=out.slice(0,5-fitActs);
        }
        for(var k=0;k<acts.length&&out.length<actCap;k++)out.push(acts[k]);
        for(var p=0;p<prefs.length&&out.length<6;p++)out.push(prefs[p]);
        // macOS 27 "Search or Ask": the last row always asks the web about the query (Spotlight and Siri share one field there)
        if(s.length>0) { out=out.slice(0,7); out.push({title:I18n.tr("Ask “")+q.trim()+"”",sub:I18n.tr("Search or Ask · Web · Return to open"),glyph:"search",ask:true,run:function(){Quickshell.execDetached(["xdg-open","https://search.brave.com/search?q="+encodeURIComponent(q.trim())]);}}); }
        return out.slice(0,8);
    }

    function menuModelFor(name) {
        var m = [], i;
        if (String(name).indexOf("dbus:") === 0) {
            var dIdx = parseInt(String(name).substring(5), 10);
            if (!isNaN(dIdx) && dIdx >= 0 && dIdx < dbusMenus.length) {
                return convertDbusItems(dbusMenus[dIdx].items || []);
            }
            return [];
        }
        if (name === "apple") {
            m.push(ico(mi("About This Linux", "", function () {
                if (hub && hub.about) hub.about.open();
                else Quickshell.execDetached(["sh", "-c", "exec \"$1\" -e sh -c 'fastfetch || neofetch; echo; printf \"Press Enter \"; read -r _'", "sh", terminal]);
            }), "m_about"));
            m.push(msep());
            m.push(ico(mi("System Settings\u2026", "", function () { root.openSettings(); }), "gear"));
            m.push(ico(mi("Force Quit\u2026", "", function () { if (hub && hub.dialogs) hub.dialogs.openForceQuit(); }), "close"));
            m.push(ico(mi("Activity Monitor", "", function () { if (hub && hub.dialogs) hub.dialogs.openActivity(); }), "cpu"));
            m.push(msep());
            m.push(ico(mi("Sleep", "", function () { root.sleepMachine(); }), "moon"));
            m.push(ico(mc("Restart\u2026", function () { sh("systemctl reboot"); }), "m_restart"));
            m.push(ico(mc("Shut Down\u2026", function () { sh("systemctl poweroff"); }), "m_power"));
            m.push(msep());
            m.push(ico(mi("Lock Screen", "", function () { root.lockScreen(); }), "m_lock"));
            m.push(ico(mc("Log Out\u2026", function () { root.logOut(); }), "m_logout"));
        } else {
            var id = activeAppId.toLowerCase(), kind = appKind(id), has = activeAppId !== "";
            var aw = (has && activeWin && String(activeWin["class"]).toLowerCase() === id) ? activeWin : null;
            var term = kind === "terminal", browser = kind === "browser", files = kind === "files", editor = kind === "editor";
            var floating = aw ? aw.floating === true : false, fsMode = aw ? Number(aw.fullscreen) : 0;
            var n = appName;

            if (name === "app") {
                if (!has) {
                    m.push(mi("New Terminal", "", function () { sh(terminal); }));
                    m.push(mi("Open Home Folder", "", function () { sh(filesCmd); }));
                    m.push(msep());
                    m.push(mi("Search\u2026", "", function () { root.search(); }));
                } else {
                    m.push(mi(I18n.tr("About ") + n, "", function () { root.aboutActive(aw, n); }));
                    if (editor || files) {
                        m.push(msep());
                        m.push(mi("Preferences\u2026", "Ctrl+,", keys(["ctrl"], "comma")));
                    }
                    m.push(msep());
                    m.push(mi(I18n.tr("Hide ") + n, "", disp('hl.dsp.window.move({ workspace = "special:hidden", follow = false })')));
                    m.push(mi("Show Hidden Windows", "", disp('hl.dsp.workspace.toggle_special("hidden")')));
                    m.push(msep());
                    m.push(mi(I18n.tr("Quit ") + n, "Ctrl+Q", function () { root.quitActive(); }));
                    m.push(mc("Force Quit " + n, function () { root.forceQuitActive(aw); }));
                }
            } else if (name === "file") {
                if (!has) {
                    m.push(mi("New Terminal", "", function () { sh(terminal); }));
                    m.push(mi("New Files Window", "", function () { sh(filesCmd); }));
                } else {
                    m.push(mi("New Window", "", function () { root.launchActive(); }));
                    if (browser) {
                        var ff = /firefox|librewolf|floorp|zen|waterfox/.test(id);
                        m.push(mi("New Private Window", ff ? "Ctrl+Shift+P" : "Ctrl+Shift+N", keys(["ctrl", "shift"], ff ? "p" : "n")));
                    }
                    if (browser || files) m.push(mi("New Tab", "Ctrl+T", keys(["ctrl"], "t")));
                    if (term) m.push(mi("New Tab", "Ctrl+Shift+T", keys(["ctrl", "shift"], "t")));
                    if (browser) m.push(mi("Reopen Closed Tab", "Ctrl+Shift+T", keys(["ctrl", "shift"], "t")));
                    if (!term && !files) m.push(mi("Open\u2026", "Ctrl+O", keys(["ctrl"], "o")));
                    if (!term && !files) {
                        m.push(msep());
                        m.push(mi(browser ? "Save Page As\u2026" : "Save", "Ctrl+S", keys(["ctrl"], "s")));
                        if (!browser) m.push(mi("Save As\u2026", "Ctrl+Shift+S", keys(["ctrl", "shift"], "s")));
                        m.push(mi("Print\u2026", "Ctrl+P", keys(["ctrl"], "p")));
                    }
                    m.push(msep());
                    if (browser || files || editor) m.push(mi("Close Tab", "Ctrl+W", keys(["ctrl"], "w")));
                    if (term) m.push(mi("Close Tab", "Ctrl+Shift+W", keys(["ctrl", "shift"], "w")));
                    m.push(mi("Close Window", "", function () { var go = disp('hl.dsp.window.close()'); if (hub && hub.closeQuietly) hub.closeQuietly(go); else go(); }));
                }
                m.push(msep());
                if (aw) m.push(mi("Screenshot Window", "", function () { root.shotWindow(aw); }));
                m.push(mi("Screenshot Selection\u2026", "", function () { root.shot("sel"); }));
                m.push(mi("Screenshot Screen", "", function () { root.shot(""); }));
                m.push(mi(root.recording ? "Stop Screen Recording" : "Start Screen Recording", "", function () { root.toggleRecording(); }));
                m.push(mi("Pick Color", "", function () { root.pickColor(); }));
            } else if (name === "edit") {
                if (has && term) {
                    m.push(mi("Copy", "Ctrl+Shift+C", keys(["ctrl", "shift"], "c")));
                    m.push(mi("Paste", "Ctrl+Shift+V", keys(["ctrl", "shift"], "v")));
                } else if (has) {
                    m.push(mi("Undo", "Ctrl+Z", keys(["ctrl"], "z")));
                    m.push(mi("Redo", "Ctrl+Shift+Z", keys(["ctrl", "shift"], "z")));
                    m.push(msep());
                    m.push(mi("Cut", "Ctrl+X", keys(["ctrl"], "x")));
                    m.push(mi("Copy", "Ctrl+C", keys(["ctrl"], "c")));
                    m.push(mi("Paste", "Ctrl+V", keys(["ctrl"], "v")));
                    if (browser || editor) m.push(mi("Paste and Match Style", "Ctrl+Shift+V", keys(["ctrl", "shift"], "v")));
                    m.push(mi("Select All", "Ctrl+A", keys(["ctrl"], "a")));
                    m.push(msep());
                    m.push(mi("Find\u2026", "Ctrl+F", keys(["ctrl"], "f")));
                }
                if (has) m.push(msep());
                m.push(mi("Clipboard History\u2026", "", function () { root.spotOpen("clip"); }));
                m.push(mi("Emoji & Symbols", "", function () { root.spotOpen("emoji"); }));
            } else if (name === "view") {
                if (has) {
                    m.push(mi((fsMode & 2) !== 0 ? "Exit Full Screen" : "Enter Full Screen", "", disp('hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })')));
                    m.push(msep());
                    m.push(mchk("Floating", "", floating, disp('hl.dsp.window.float({ action = "toggle" })')));
                    m.push(dis(mchk("Pin to All Workspaces", "", aw && aw.pinned === true, disp('hl.dsp.window.pin({ action = "toggle" })')), !floating));
                    m.push(dis(mi("Center Window", "", disp('hl.dsp.window.center()')), !floating));
                    m.push(dis(mi("Toggle Split Direction", "", disp('hl.dsp.layout("togglesplit")')), floating));
                    if (!term) {
                        m.push(msep());
                        m.push(mi("Actual Size", "Ctrl+0", keys(["ctrl"], "0")));
                        m.push(mi("Zoom In", "Ctrl+=", keys(["ctrl"], "equal")));
                        m.push(mi("Zoom Out", "Ctrl+-", keys(["ctrl"], "minus")));
                    }
                    if (browser || files) {
                        m.push(msep());
                        m.push(mi("Reload", "F5", keys([], "F5")));
                        if (browser) {
                            m.push(mi("Reload Ignoring Cache", "Ctrl+Shift+R", keys(["ctrl", "shift"], "r")));
                            m.push(mi("Developer Tools", "F12", keys([], "F12")));
                        }
                    }
                    m.push(msep());
                }
                m.push(mchk("Dark Mode", "", root.darkMode, function () { root.setAppearance(root.darkMode ? "light" : "dark"); }));
            } else if (name === "window") {
                if (has) {
                    var tileAct = function (preset) {
                        return function () { if (hub && hub.wm) hub.wm.tileWindow(preset, aw ? aw.address : ""); };
                    };
                    m.push(mi("Minimize", "", function () {
                        if (hub && hub.minimizeWindow) hub.minimizeWindow(aw ? aw.address : "");
                        else disp('hl.dsp.window.move({ workspace = "special:minimized", follow = false })')();
                    }));
                    m.push(mchk("Zoom", "", (fsMode & 1) !== 0, disp('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" })')));
                    m.push(mi(floating ? "Tile Window" : "Float Window", "", disp('hl.dsp.window.float({ action = "toggle" })')));
                    m.push(msep());
                    m.push(mi("Fill", "", tileAct("fill")));
                    m.push(mi("Center", "", tileAct("center")));
                    m.push(mi("Move & Resize: Left Half", "", tileAct("left")));
                    m.push(mi("Move & Resize: Right Half", "", tileAct("right")));
                    m.push(mi("Move & Resize: Top Half", "", tileAct("top")));
                    m.push(mi("Move & Resize: Bottom Half", "", tileAct("bottom")));
                    m.push(mi("Move & Resize: Top Left Quarter", "", tileAct("top-left")));
                    m.push(mi("Move & Resize: Top Right Quarter", "", tileAct("top-right")));
                    m.push(mi("Move & Resize: Bottom Left Quarter", "", tileAct("bottom-left")));
                    m.push(mi("Move & Resize: Bottom Right Quarter", "", tileAct("bottom-right")));
                    m.push(mi("Move & Resize: Left & Right", "", tileAct("arrange-left-right")));
                    m.push(mi("Return to Previous Size", "", tileAct("restore")));
                    m.push(msep());
                    if (Quickshell.screens.length > 1) m.push(mi("Move to Next Monitor", "", disp('hl.dsp.window.move({ monitor = "+1" })')));
                    m.push(mi("Move to Next Workspace", "", disp('hl.dsp.window.move({ workspace = "+1" })')));
                    m.push(mi("Move to Previous Workspace", "", disp('hl.dsp.window.move({ workspace = "-1" })')));
                    m.push(msep());
                }
                m.push(mi("Mission Control", "", function () { if (hub && hub.mc) hub.mc.toggleMission(""); }));
                if (has) m.push(mi("App Expos\u00e9", "", function () { if (hub && hub.mc) hub.mc.toggleExpose(id, ""); }));
                m.push(mchk("Stage Manager", "", root.stageManagerOn, function () { root.toggleStageManager(); }));
                m.push(mi((hub && hub.wm && hub.wm.desktopRevealed) ? "Restore Desktop Windows" : "Show Desktop", "", function () { if (hub && hub.wm) hub.wm.toggleRevealDesktop(""); }));
                m.push(msep());
                m.push(mi("Show Hidden Windows", "", disp('hl.dsp.workspace.toggle_special("hidden")')));
                m.push(mi("Show Minimized Windows", "", disp('hl.dsp.workspace.toggle_special("minimized")')));
                var tls = ToplevelManager.toplevels.values;
                if (tls.length > 0) m.push(msep());
                for (i = 0; i < tls.length && i < 8; i++) {
                    (function (w) {
                        var t = (w.title && w.title.length > 0) ? w.title : w.appId;
                        m.push(mchk(t, "", w.activated, function () { w.activate(); }));
                    })(tls[i]);
                }
            } else if (name === "help") {
                m.push(mi("Search\u2026", "", function () { root.search(); }));
                if (has) m.push(mi(n + " Help", "", function () { root.helpFor(id, n); }));
                m.push(msep());
                m.push(mi("Hyprland Keybinds", "", function () { Quickshell.execDetached(["xdg-open", "https://github.com/0-ss/MacShell#hyprland-configuration-lua"]); }));
                m.push(mi("Reload Hyprland Config", "", function () { Quickshell.execDetached(["hyprctl", "reload"]); }));
                m.push(msep());
                m.push(mi("Hyprland Wiki", "", function () { Quickshell.execDetached(["xdg-open", "https://wiki.hypr.land"]); }));
                m.push(mi("Quickshell Documentation", "", function () { Quickshell.execDetached(["xdg-open", "https://quickshell.org/docs"]); }));
            }
        }
        return m;
    }

    // ═════════════ SCREENSHOT (Print key) ═════════════
    // Same flow as Noctalia: every output is snapshotted first (grim), the frozen frame is shown dimmed, you drag a region and
    // the final PNG is cropped from that frozen frame, so nothing that moves while you select ends up in the picture.
    property bool shotOpen: false             // the picker overlay is showing
    property bool shotBusy: false             // taking the snapshots
    property int shotId: 0
    readonly property string shotTmp: Quickshell.env("XDG_RUNTIME_DIR") || ((Quickshell.env("XDG_STATE_HOME") || (Quickshell.env("HOME") + "/.local/state")) + "/macshell")
    readonly property string shotFinishScript: [
        "d=\"$1\"; sv=\"$2\"; cl=\"$3\"; nt=\"$4\"; tmp=\"$5\"; g=\"$6\"; dk=\"$7\"; ss=\"$8\"; wm=\"$9\"; wa=\"${10}\"; wb=\"${11}\"; wc=\"${12}\"",
        "mkdir -p -m 700 -- \"$(dirname \"$tmp\")\" 2>/dev/null || true",
        "if [ \"$g\" = '@' ]; then :; elif [ -n \"$g\" ]; then grim -g \"$g\" \"$tmp\"; else grim \"$tmp\"; fi || exit 1",
        "[ -s \"$tmp\" ] || exit 1",
        "f=\"$tmp\"",
        "if [ \"$sv\" = 1 ]; then",
        "  if [ \"$dk\" = 1 ]; then d=''; else [ -z \"$d\" ] && d=\"$HOME/Pictures/Screenshots\"; fi",
        "  [ -z \"$d\" ] && d=\"$(xdg-user-dir DESKTOP 2>/dev/null)\"",
        "  { [ -z \"$d\" ] || [ \"$d\" = \"$HOME\" ]; } && d=\"$HOME/Desktop\"",
        "  case \"$d\" in '~') d=\"$HOME\";; '~/'*) d=\"$HOME/${d#'~/'}\";; esac",
        "  b=\"$d/Screenshot-$(date +%F_%H-%M-%S)\"; n=\"$b.png\"; i=2",
        "  while [ -e \"$n\" ] && [ \"$i\" -lt 100 ]; do n=\"$b-$i.png\"; i=$((i + 1)); done",
        "  stage=\"$d/.macshot-$$.png.part\"",
        "  if mkdir -p -- \"$d\"; then",
        "    if mv -f -- \"$tmp\" \"$stage\" && [ -s \"$stage\" ] && [ ! -e \"$tmp\" ]; then",
        "      f=\"$stage\"",
        "    elif [ -s \"$tmp\" ]; then",
        "      [ -e \"$stage\" ] && [ ! -s \"$stage\" ] && rm -f -- \"$stage\"",
        "      f=\"$tmp\"",
        "    elif [ -s \"$stage\" ]; then",
        "      f=\"$stage\"",
        "    fi",
        "    if [ \"$f\" = \"$stage\" ]; then",
        "      [ -n \"$ss\" ] && [ -n \"$wm\" ] && python3 -S -B \"$ss\" tag -- \"$stage\" \"$wm\" \"$wa\" \"$wb\" \"$wc\" 2>/dev/null || true",
        "      if mv -f -- \"$stage\" \"$n\" && [ -s \"$n\" ] && [ ! -e \"$stage\" ]; then",
        "        f=\"$n\"",
        "      elif [ -s \"$stage\" ]; then",
        "        f=\"$stage\"",
        "      elif [ -s \"$n\" ]; then",
        "        f=\"$n\"",
        "      fi",
        "    fi",
        "  fi",
        "fi",
        "[ -s \"$f\" ] || exit 1",
        "copied=0",
        "if [ \"$cl\" = 1 ] && wl-copy --type image/png < \"$f\"; then copied=1; fi",
        "if [ \"$sv\" != 1 ] && [ \"$copied\" = 1 ]; then",
        "  [ \"$nt\" = 1 ] && notify-send -a macbar 'Screenshot copied' 'Copied to the clipboard'",
        "  rm -f -- \"$tmp\"",
        "else",
        "  [ \"$nt\" = 1 ] && notify-send -a macbar 'Screenshot saved' \"$f\"",
        "  printf 'SAVED:%s\\n' \"$f\"",
        "fi",
        "true"
    ].join("\n")
    // One save at a time, in order: a second shot while the first is still saving waits in shotQueue instead of killing the
    // running script (which lost the first capture, BUG-002).
    property var shotQueue: []
    function shotRunNext() {
        if (shotSaveProc.running || shotQueue.length === 0) return;
        shotSaveProc.command = shotQueue.shift();
        shotSaveProc.running = true;
    }
    Process {
        id: shotSaveProc
        stdout: StdioCollector {
            onStreamFinished: {
                var m = /^SAVED:(.+)$/m.exec(text);
                if (m && m[1] && root.hub && root.hub.capture) root.hub.capture.showThumbnail(m[1].trim());
            }
        }
        onExited: Qt.callLater(root.shotRunNext)
    }
    // geom: "" = whole screen, "x,y WxH" = that area, "@" = `tmpPath` already holds the finished PNG (from the picker)
    function shotFinish(geom, tmpPath, meta) {
        playSound("shutter", 0.8);
        var tmp = tmpPath || (shotTmp + "/macshot-out-" + Date.now() + ".png");
        var save = screenshotSave || !screenshotClipboard;          // never end up with nowhere to put it
        var wm = meta && meta.mode ? String(meta.mode) : (geom === "" ? "screen" : (geom === "@" ? "" : "geom"));
        var wa = meta && meta.arg1 !== undefined ? String(meta.arg1) : (wm === "geom" ? String(geom) : "");
        var wb = meta && meta.arg2 !== undefined ? String(meta.arg2) : "";
        var wc = meta && meta.arg3 !== undefined ? String(meta.arg3) : "";
        shotQueue.push(["sh", "-c", shotFinishScript, "sh", screenshotDir, save ? "1" : "0", screenshotClipboard ? "1" : "0",
                        screenshotNotify ? "1" : "0", tmp, geom, screenshotDesktop ? "1" : "0",
                        screenshotSearch.script, wm, wa, wb, wc]);
        shotRunNext();
    }
    function shotStart() {
        if (shotOpen) { shotClose(); return; }
        if (shotBusy) return;
        var scr = Quickshell.screens, names = [];
        for (var i = 0; i < scr.length; i++) names.push(scr[i].name);
        if (names.length === 0) return;
        shotBusy = true;
        shotId++;
        shotSnap.command = ["sh", "-c",
            "d=\"$1\"; i=\"$2\"; shift 2; mkdir -p -m 700 -- \"$d\" || exit 1; for n in \"$@\"; do grim -t ppm -o \"$n\" \"$d/macshot-$i-$n.ppm\" & done; wait; "
            + "for n in \"$@\"; do [ -s \"$d/macshot-$i-$n.ppm\" ] || exit 1; done", "sh", shotTmp, String(shotId)].concat(names);
        shotSnap.running = true;
    }
    function shotClose() {
        shotOpen = false;
        Quickshell.execDetached(["sh", "-c", "rm -f \"$1\"/macshot-*.ppm", "sh", shotTmp]);
    }
    Process {
        id: shotSnap
        onExited: (code, status) => {
            root.shotBusy = false;
            if (code === 0) root.shotOpen = true;
            else root.shotClose();
        }
    }
    IpcHandler {
        target: "screenshot"
        function region(): void { root.shotStart(); }
        function area(geom: string): void { root.shotFinish(geom, ""); }
        function screen(): void { root.shotFinish("", ""); }
        function window(): void { root.shotWindow(root.activeWin); }
    }
    Variants {
        model: root.shotOpen ? Quickshell.screens : []
        PanelWindow {
            id: shw
            required property var modelData
            screen: modelData
            anchors { left: true; right: true; top: true; bottom: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore

            WlrLayershell.namespace: "macshot"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            readonly property url snap: FileUrl.fromPath(root.shotTmp + "/macshot-" + root.shotId + "-" + modelData.name + ".ppm")
            readonly property real k: frozen.implicitWidth > 0 ? frozen.implicitWidth / width : 1     // snapshot pixels per logical pixel
            property real ax: 0
            property real ay: 0
            property real px: 0
            property real py: 0
            property real selX: 0
            property real selY: 0
            property real selW: 0
            property real selH: 0
            property bool dragging: false
            property bool grabbing: false
            readonly property bool hasSel: selW > 1 && selH > 1

            function capture(x, y, w, h) {
                if (grabbing) return;
                grabbing = true;
                selX = Math.round(x); selY = Math.round(y); selW = Math.round(w); selH = Math.round(h);
                grabTimer.restart();
            }
            Timer {
                id: grabTimer
                interval: 40                         // let the cut-out settle at its final size before it is grabbed
                onTriggered: {
                    if (frozen.status === Image.Loading) { grabTimer.restart(); return; }
                    if (frozen.status !== Image.Ready || !cutLoader.item) { root.shotClose(); return; }
                    var out = root.shotTmp + "/macshot-out-" + Date.now() + ".png";
                    var kk = shw.k;
                    var meta = {
                        mode: "region",
                        arg1: shw.modelData ? (shw.modelData.name || "") : "",
                        arg2: String(Math.round(shw.selX + shw.selW / 2)),
                        arg3: String(Math.round(shw.selY + shw.selH / 2))
                    };
                    var ok = cut.grabToImage(function (res) {
                        var saved = res.saveToFile(out);
                        root.shotClose();
                        if (saved) root.shotFinish("@", out, meta);
                    }, Qt.size(Math.max(1, Math.round(shw.selW * kk)), Math.max(1, Math.round(shw.selH * kk))));
                    if (!ok) root.shotClose();
                }
            }

            Item {
                id: sroot
                anchors.fill: parent
                focus: true
                Component.onCompleted: forceActiveFocus()
                NumberAnimation on opacity { from: 0; to: 1; duration: 120 }
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Escape) { root.shotClose(); event.accepted = true; }
                    else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                        shw.capture(0, 0, shw.width, shw.height);
                        event.accepted = true;
                    }
                }

                Image {
                    id: frozen; anchors.fill: parent; source: shw.snap; fillMode: Image.Stretch; smooth: true; asynchronous: true; cache: false
                    onStatusChanged: if (status === Image.Ready && shw.grabbing) grabTimer.restart()
                }
                // Dim everything outside the selection (avoids a second full-screen Image copy of shw.snap)
                Rectangle { visible: !shw.hasSel; anchors.fill: parent; color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: 0; width: shw.width; height: Math.max(0, shw.selY); color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: shw.selY + shw.selH; width: shw.width; height: Math.max(0, shw.height - (shw.selY + shw.selH)); color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: shw.selY; width: Math.max(0, shw.selX); height: shw.selH; color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: shw.selX + shw.selW; y: shw.selY; width: Math.max(0, shw.width - (shw.selX + shw.selW)); height: shw.selH; color: "black"; opacity: 0.42 }

                // the selected area, undimmed. Only populates a crop-sized ShaderEffectSource while grabbing so grabToImage captures native pixels without a second full-screen Image decode
                Item {
                    id: cut
                    visible: shw.hasSel
                    x: shw.selX; y: shw.selY; width: shw.selW; height: shw.selH
                    clip: true
                    Loader {
                        id: cutLoader
                        active: shw.grabbing && shw.hasSel && frozen.status === Image.Ready
                        anchors.fill: parent
                        sourceComponent: ShaderEffectSource {
                            sourceItem: frozen
                            sourceRect: Qt.rect(cut.x, cut.y, cut.width, cut.height)
                            textureSize: Qt.size(Math.max(1, Math.round(cut.width * shw.k)), Math.max(1, Math.round(cut.height * shw.k)))
                            live: false
                            smooth: true
                        }
                    }
                }
                Rectangle {
                    visible: shw.hasSel && !shw.grabbing
                    x: cut.x - 1; y: cut.y - 1; width: cut.width + 2; height: cut.height + 2
                    color: "transparent"
                    border.width: 1.5
                    border.color: "white"
                }

                // size badge follows the pointer while selecting
                Rectangle {
                    visible: shw.hasSel && !shw.grabbing
                    x: Math.max(8, Math.min(shw.width - width - 8, shw.px + 14))
                    y: Math.max(8, Math.min(shw.height - height - 8, shw.py + 18))
                    width: sizeTxt.implicitWidth + 18; height: 24; radius: 12
                    color: Qt.rgba(0, 0, 0, 0.72)
                    Text {
                        id: sizeTxt
                        anchors.centerIn: parent
                        text: Math.round(shw.selW * shw.k) + " \u00D7 " + Math.round(shw.selH * shw.k)
                        color: "white"
                        font.family: root.fontForWeight(Font.Medium, root.fontFamily); font.pixelSize: 12; font.weight: Font.Medium
                    }
                }
                Rectangle {
                    visible: !shw.hasSel && !shw.grabbing
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 56
                    width: hintTxt.implicitWidth + 28; height: 32; radius: 16
                    color: Qt.rgba(0, 0, 0, 0.72)
                    Text {
                        id: hintTxt
                        anchors.centerIn: parent
                        text: I18n.tr("Drag to select an area   \u2022   Return: whole screen   \u2022   Esc: cancel")
                        color: "white"
                        font.family: root.fontForWeight(Font.Normal, root.fontFamily); font.pixelSize: 13
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    cursorShape: Qt.CrossCursor
                    onPressed: m => {
                        if (m.button === Qt.RightButton) { root.shotClose(); return; }
                        if (shw.grabbing) return;
                        shw.dragging = true;
                        shw.ax = m.x; shw.ay = m.y; shw.px = m.x; shw.py = m.y;
                        shw.selX = m.x; shw.selY = m.y; shw.selW = 0; shw.selH = 0;
                    }
                    onPositionChanged: m => {
                        shw.px = m.x; shw.py = m.y;
                        if (!shw.dragging) return;
                        var x2 = Math.max(0, Math.min(shw.width, m.x)), y2 = Math.max(0, Math.min(shw.height, m.y));
                        shw.selX = Math.min(shw.ax, x2); shw.selY = Math.min(shw.ay, y2);
                        shw.selW = Math.abs(x2 - shw.ax); shw.selH = Math.abs(y2 - shw.ay);
                    }
                    onReleased: m => {
                        if (!shw.dragging) return;
                        shw.dragging = false;
                        if (shw.selW >= 4 && shw.selH >= 4) shw.capture(shw.selX, shw.selY, shw.selW, shw.selH);
                        else { shw.selW = 0; shw.selH = 0; }
                    }
                }
            }
        }
    }

    // ═════════════ ANIMATED WALLPAPER: decode only what can be seen ═════════════
    // When windows cover a monitor's desktop (or one is fullscreen) its video pauses; it resumes as soon as the desktop
    // shows again. One check per window event (open / close / move / workspace / fullscreen), nothing in between.
    readonly property bool videoWall: wallpaperVideo !== ""
    property var wallPaused: ({})          // output → paused (video wallpaper)
    // output → its desktop is completely hidden behind windows (or one is fullscreen). Always tracked: the desktop
    // widgets stop drawing on covered screens (culling), and a video wallpaper pauses there.
    property var screenCovered: ({})
    // output → a window is FULLSCREEN there: only then do the desktop widgets stop drawing (a focused or tiled
    // window that merely covers the desktop keeps them alive)
    property var screenFullscreen: ({})
    readonly property string wallPauseScript: Quickshell.env("HOME") + "/.config/hypr-macshell/scripts/macshell-wallpause.sh"
    function applyCoverageResult(res) {
        var next = res.covered, fullMap = res.fullscreen;
        var sameF = true;
        for (var f in fullMap) if (fullMap[f] !== (root.screenFullscreen[f] === true)) sameF = false;
        for (var f2 in root.screenFullscreen) if (root.screenFullscreen[f2] === true && fullMap[f2] !== true) sameF = false;
        if (!sameF) root.screenFullscreen = fullMap;
        var same = true;
        for (var q in next) if (next[q] !== (root.screenCovered[q] === true)) same = false;
        for (var q2 in root.screenCovered) if (root.screenCovered[q2] === true && next[q2] !== true) same = false;
        if (!same) root.screenCovered = next;
        if (!root.videoWall) return;
        for (var k in next) if (next[k] !== (root.wallPaused[k] === true))
            Quickshell.execDetached([root.wallPauseScript, k, next[k] ? "pause" : "resume"]);
        root.wallPaused = next;
    }
    function refreshCoverage() {
        var ms = [], cs = [], i, o;
        if (hub && hub.monData && hub.monData.length > 0) {
            ms = hub.monData;
            cs = hub.glassClients || [];
        } else {
            try {
                var hms = Hyprland.monitors.values, hts = Hyprland.toplevels.values;
                for (i = 0; i < hms.length; i++) { o = hms[i].lastIpcObject; if (o && o.name) ms.push(o); }
                for (i = 0; i < hts.length; i++) { o = hts[i].lastIpcObject; if (o && o.address) cs.push(o); }
            } catch (err) { ms = []; }
        }
        if (ms.length > 0) {
            applyCoverageResult(MenuBar.computeScreenCoverage(ms, cs));
            return;
        }
        if (coverProbeBroken) { if (!coverProbeLegacy.running) coverProbeLegacy.running = true; }
        else if (!coverProbe.running) coverProbe.running = true;
    }
    property bool coverProbeBroken: false
    Process {
        id: coverProbe
        command: ["hyprctl", "--batch", "j/monitors; j/clients"]
        stdout: StdioCollector {
            onStreamFinished: {
                var pair = BatchSplit.split(text);
                if (!pair) { root.coverProbeBroken = true; if (!coverProbeLegacy.running) coverProbeLegacy.running = true; return; }
                root.applyCoverageResult(MenuBar.computeScreenCoverage(pair[0] || [], pair[1] || []));
            }
        }
    }
    // Older hyprctl builds / unexpected output: keep coverage correct instead of silently dropping the result.
    Process {
        id: coverProbeLegacy
        command: ["sh", "-c", "printf '{\"m\":'; hyprctl -j monitors; printf ',\"c\":'; hyprctl -j clients; printf '}'"]
        stdout: StdioCollector {
            onStreamFinished: {
                var o; try { o = JSON.parse(text); } catch (e) { return; }
                root.applyCoverageResult(MenuBar.computeScreenCoverage(o.m || [], o.c || []));
            }
        }
    }
    Timer { id: coverDelay; interval: 300; onTriggered: root.refreshCoverage() }
    Timer { interval: 1500; running: true; onTriggered: coverDelay.restart() }      // first check after start-up
    onVideoWallChanged: { wallPaused = ({}); if (videoWall) coverDelay.restart(); }
    function handleCoverHyprEvent(name) {
        if (name === "openwindow" || name === "closewindow" || name === "movewindowv2" || name === "workspacev2" || name === "fullscreen"
            || name === "changefloatingmode" || name === "focusedmonv2" || name === "activespecialv2") coverDelay.restart();
    }
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprWindowEvent(name, data) { root.handleCoverHyprEvent(name); }
        function onHyprWorkspaceEvent(name, data) { root.handleCoverHyprEvent(name); }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) {
            if (!event || event.name === "screencast" || event.name === "screencastv2") return;
            root.handleCoverHyprEvent(event.name);
        }
    }

    // ═════════════ ANIMATED WALLPAPER IN THE GLASS: one small copy, never the full video ═════════════
    // Every glass (bar, Dock, Settings, each desktop widget) runs its own decoder. Decoding the original (often 4K) video that many times is
    // what used to take gigabytes. The glass is blurred and refracted anyway, so it plays a 720 px / 30 fps copy instead (cached in
    // ~/.cache/macshell/glass, built once with ffmpeg at low priority). Until that copy exists the glass shows the still picture.
    // Without ffmpeg (or if the build fails) the original video is used, so the switch still works.
    property var glassProxy: ({})              // video path → small copy, ready
    property var glassProxyFailed: ({})        // video path → true when no copy could be made
    property string glassProxyFor: ""          // the video the build process is working on right now
    readonly property int glassProxyWidth: 720
    readonly property int glassProxyFps: 30
    readonly property string glassVideo: {
        if (!liveWallGlass || wallpaperVideo === "") return "";
        var p = glassProxy[wallpaperVideo];
        if (!p && glassProxyFailed[wallpaperVideo] === true) p = wallpaperVideo;
        if (!p) return "";
        return String(p);
    }
    function glassProxyEnsure() {
        if (!liveWallGlass || wallpaperVideo === "" || glassProxy[wallpaperVideo] || glassProxyFailed[wallpaperVideo] === true) return;
        if (glassProxyBuild.running) return;                      // onExited calls this again for whatever is current by then
        glassProxyFor = wallpaperVideo;
        glassProxyBuild.command = ["sh", "-c", [
            'v="$1"; w="$2"; f="$3"',
            'command -v ffmpeg >/dev/null 2>&1 || exit 1',
            'd="$HOME/.cache/macshell/glass"; mkdir -p "$d"',
            'k="$(printf "%s:%s:%s:%s" "$v" "$(stat -c %Y "$v" 2>/dev/null)" "$w" "$f" | md5sum | cut -c1-16)"',
            'o="$d/$k.mp4"',
            // a copy in use is refreshed and never pruned; only copies unused for 60 days go (BUG-018)
            'touch -c -- "$o" 2>/dev/null',
            'find "$d" -name "*.mp4" ! -path "$o" -mtime +60 -delete 2>/dev/null',
            'if [ ! -s "$o" ]; then',
            '  t="$d/$k.part.mp4"',
            '  nice -n 15 ffmpeg -loglevel error -y -i "$v" -an -sn -dn -vf "fps=$f,scale=\'min($w,iw)\':-2" -c:v libx264 -preset veryfast -crf 30 -pix_fmt yuv420p -g 60 -movflags +faststart -f mp4 "$t" </dev/null >/dev/null 2>&1 \\',
            '    && mv -f "$t" "$o" || { rm -f "$t"; exit 1; }',
            'fi',
            'printf "P:%s\\n" "$o"'
        ].join("\n"), "sh", glassProxyFor, String(glassProxyWidth), String(glassProxyFps)];
        glassProxyBuild.running = true;
    }
    Process {
        id: glassProxyBuild
        stdout: StdioCollector {
            onStreamFinished: {
                var m = /^P:(.+)$/m.exec(text);
                var v = root.glassProxyFor;
                if (m) { var ok = Object.assign({}, root.glassProxy); ok[v] = m[1]; root.glassProxy = ok; }
            }
        }
        onExited: (code, status) => {
            var v = root.glassProxyFor;
            if (code !== 0 && !root.glassProxy[v]) { var bad = Object.assign({}, root.glassProxyFailed); bad[v] = true; root.glassProxyFailed = bad; }
            root.glassProxyFor = "";
            root.glassProxyEnsure();
        }
    }
    onLiveWallGlassChanged: glassProxyEnsure()
    onWallpaperVideoChanged: { glassProxyEnsure(); wallPaused = ({}); if (videoWall) coverDelay.restart(); }
    Timer { interval: 2500; running: true; onTriggered: root.glassProxyEnsure() }      // the saved settings are in by now

    // ═════════════ GAME MODE ═════════════
    readonly property string gamingScript: Quickshell.env("HOME") + "/.config/hypr-macshell/scripts/macshell-gaming.sh"
    property bool gamingApplied: false
    onGamingChanged: gamingApply.restart()
    Timer {
        id: gamingApply
        interval: 150
        onTriggered: {
            if (!root.settingsReady || root.gaming === root.gamingApplied) return;
            root.gamingApplied = root.gaming;
            Quickshell.execDetached([root.gamingScript, root.gaming ? "on" : "off"]);
            if (root.uiSounds) Quickshell.execDetached(["pw-play", "--volume=0.6", root.soundDir + "/tink.wav"]);
        }
    }
    // a crash while Game Mode was on leaves Hyprland without blur/animations: put them back at start
    Timer { interval: 1500; running: true; onTriggered: { if (!root.gaming) Quickshell.execDetached([root.gamingScript, "off"]); else gamingApply.restart(); } }
    // Automatic: on while the focused window is a fullscreen game
    readonly property var gameClassRe: /^(steam_app_\d+|gamescope|org\.vinegarhq\.sober|sober|robloxplayer.*|minecraft.*|com\.mojang.*|lutris|heroic|.*\.exe|osu!?|cs2|dota2|hl2_linux|factorio|terraria.*|stardew.*)$/i
    // The focused window comes from Quickshell's Hyprland IPC (the address of the last activewindowv2 event, its fresh
    // lastIpcObject); hyprctl only until the first focus event or while that window has no IPC object.
    property var gameActiveAddr: null        // "" = nothing focused, null = no activewindowv2 seen yet
    property string lastWindowAddr: ""       // last real (non-blank) activewindowv2 address; a menu's origin (E2E-BUG-004)
    function probeGame() {
        var w = null;
        try { w = MenuBar.ipcActiveWindow(Hyprland.toplevels.values, gameActiveAddr); } catch (err) { w = null; }
        if (w === null) { if (!gameProbe.running) gameProbe.running = true; return; }
        root.gamingAutoActive = root.gamingAuto && !root.gamingAutoSuppressed && MenuBar.isFullscreenGame(w, root.gameClassRe);
    }
    Process {
        id: gameProbe
        command: ["hyprctl", "-j", "activewindow"]
        stdout: StdioCollector {
            onStreamFinished: {
                var w = {};
                try { w = JSON.parse(text || "{}"); } catch (e) { w = {}; }
                root.gamingAutoActive = root.gamingAuto && !root.gamingAutoSuppressed && MenuBar.isFullscreenGame(w, root.gameClassRe);
            }
        }
    }
    // 250 ms after the last event: refresh the window list over the IPC socket, read it once the answer is in
    Timer { id: gameProbeDelay; interval: 250; onTriggered: { try { Hyprland.refreshToplevels(); } catch (err) { } gameRead.restart(); } }
    Timer { id: gameRead; interval: 40; onTriggered: root.probeGame() }
    function handleGameHyprEvent(name, data) {
        if (name === "activewindowv2") { root.gameActiveAddr = String(data || ""); root.refreshActive(); }
        if (name === "activewindowv2" && MenuBar.normalizeAddr(data) !== "") root.lastWindowAddr = String(data);
        if (name === "fullscreen" || name === "activewindowv2" || name === "closewindow" || name === "workspacev2") gameProbeDelay.restart();
    }
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) { root.handleGameHyprEvent(name, data); }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) {
            if (!event || event.name === "screencast" || event.name === "screencastv2") return;
            root.handleGameHyprEvent(event.name, event.data);
        }
    }
    onGamingAutoChanged: { gamingAutoSuppressed = false; if (!gamingAuto) gamingAutoActive = false; else gameProbeDelay.restart(); }

    // ═════════════ IPHONE MIRRORING (AirPlay receiver, opt-in) ═════════════
    // assets/uxplay-ctl.sh owns the uxplay process (own session, pid file, lock), so it outlives a shell restart without a
    // zombie and a second start is a no-op. Nothing runs while the switch is off; the state is read once per action.
    readonly property string mirrorScript: decodeURIComponent(String(Qt.resolvedUrl("assets/uxplay-ctl.sh")).replace(/^file:\/\//, ""))
    property string mirrorState: ""           // "" not checked yet | missing (no uxplay) | stopped | running
    property bool mirrorAnnounce: false       // say how to connect once a user-started receiver is up
    property var mirrorNext: null             // the latest request made while the helper was busy
    property string mirrorOp: ""
    function mirrorRun(args) {
        if (mirrorProc.running) { mirrorNext = args; return; }
        mirrorOp = args[0];
        mirrorProc.command = ["sh", "-c", "\"$0\" \"$@\" 2>&1", mirrorScript].concat(args);
        mirrorProc.running = true;
    }
    function mirrorApply(restart, announce) {
        mirrorAnnounce = announce;
        mirrorRun(iphoneMirroring ? [restart ? "restart" : "start", iphoneMirroringName] : ["stop"]);
    }
    function mirrorRefresh() { if (!mirrorProc.running && !mirrorNext) mirrorRun(["status"]); }     // a busy helper reports the state anyway
    function toggleIphoneMirroring() { iphoneMirroring = !iphoneMirroring; }
    onIphoneMirroringChanged: if (settingsReady) mirrorApply(false, true)
    onIphoneMirroringNameChanged: if (settingsReady && iphoneMirroring) mirrorApply(true, true)
    Process {
        id: mirrorProc
        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.trim().split("\n");
                var st = lines.pop();
                var op = root.mirrorOp;
                root.mirrorState = st;
                if (op !== "start" && op !== "restart") return;
                if (st === "running") {
                    if (root.mirrorAnnounce)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Mirroring"),
                            I18n.tr("On your iPhone or iPad: Control Center › Screen Mirroring › ") + (root.iphoneMirroringName || I18n.tr("this computer"))]);
                } else if (root.iphoneMirroring) {
                    root.iphoneMirroring = false;     // the switch shows what really runs
                    Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Mirroring"), st === "missing"
                        ? I18n.tr("uxplay is not installed. Install it with: sudo pacman -S uxplay (avahi-daemon must be running)")
                        : I18n.tr("Couldn't start the AirPlay receiver. ") + lines.join(" ")]);
                }
            }
        }
        // later: the output of this run is read first
        onExited: Qt.callLater(function () { if (root.mirrorNext) { var a = root.mirrorNext; root.mirrorNext = null; root.mirrorRun(a); } })
    }

    // ═════════════ PC -> IPHONE CONTROL (Bluetooth LE HID, opt-in) ═════════════
    // assets/iphone-hid-ctl.sh owns the bridge process (own session, pid file, lock), like uxplay-ctl.sh. The bridge only
    // advertises while the switch is on; mouse and keyboard go to the iPhone only after "capture" (Settings button,
    // Super+Ctrl+I) and come back with Ctrl+Alt+Esc. hidInfo: need (first missing requirement), link, capture, pairing, passkey.
    readonly property string hidScript: decodeURIComponent(String(Qt.resolvedUrl("assets/iphone-hid-ctl.sh")).replace(/^file:\/\//, ""))
    property string hidState: ""              // "" not checked yet | unavailable | stopped | running
    property var hidInfo: ({})
    property bool hidAnnounce: false
    property var hidNext: null
    property string hidOp: ""
    function hidRun(args) {
        if (hidProc.running) { hidNext = args; return; }
        hidOp = args[0];
        hidProc.command = ["sh", "-c", "\"$0\" \"$@\" 2>&1", hidScript].concat(args);
        hidProc.running = true;
    }
    function hidApply(announce) {
        hidAnnounce = announce;
        hidRun(iphoneControl ? ["start", iphoneMirroringName] : ["stop"]);
    }
    function hidRefresh() { if (!hidProc.running && !hidNext) hidRun(["status"]); }
    function toggleIphoneControl() { iphoneControl = !iphoneControl; }
    // capture / release / pair: a signal to the running bridge (it tells the user what happened); the status follows
    function hidSignal(cmd) {
        if (iphoneControl) hidRun([cmd]);
        else Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                I18n.tr("Turn on iPhone Control in System Settings › Sharing first.")]);
    }
    // the first missing requirement, as a hint for the user
    function hidNeedText(code) {
        return ({
            "python": I18n.tr("python3 is missing \u2013 install it with: sudo pacman -S python"),
            "python-dbus": I18n.tr("python-dbus is missing \u2013 install it with: sudo pacman -S python-dbus"),
            "python-gobject": I18n.tr("python-gobject is missing \u2013 install it with: sudo pacman -S python-gobject"),
            "python-evdev": I18n.tr("python-evdev is missing \u2013 install it with: sudo pacman -S python-evdev"),
            "input": I18n.tr("No access to keyboard and mouse \u2013 run once: sudo usermod -aG input $USER, then log in again"),
            "bluez-old": I18n.tr("BlueZ is too old \u2013 version 5.56 or newer is needed"),
            "bluetoothd": I18n.tr("The Bluetooth service is not running \u2013 run: sudo systemctl enable --now bluetooth"),
            "adapter": I18n.tr("No Bluetooth adapter found"),
            "le": I18n.tr("This Bluetooth adapter has no Bluetooth LE (needed for the iPhone)"),
            "peripheral": I18n.tr("This Bluetooth adapter can't act as a mouse or keyboard (no peripheral role)"),
            "powered": I18n.tr("Bluetooth is off \u2013 turn it on first")
        })[code] || I18n.tr("Not available on this computer");
    }
    onIphoneControlChanged: if (settingsReady) hidApply(true)
    Process {
        id: hidProc
        stdout: StdioCollector {
            onStreamFinished: {
                var lines = text.trim().split("\n");
                var st = lines.pop();
                var info = {}, rest = [];
                for (var i = 0; i < lines.length; i++) {
                    var m = /^(need|link|capture|pairing|passkey)=(.*)$/.exec(lines[i]);
                    if (!m) rest.push(lines[i]);
                    else if (!(m[1] in info)) info[m[1]] = m[2];
                }
                root.hidInfo = info;
                root.hidState = st;
                if (root.hidOp !== "start") {
                    if (st !== "running" && ["capture", "release", "pair"].indexOf(root.hidOp) >= 0)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                            I18n.tr("The Bluetooth bridge is not running \u2013 turn iPhone Control off and on in System Settings › Sharing.")]);
                    return;
                }
                if (st === "running") {
                    if (root.hidAnnounce)
                        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"),
                            I18n.tr("On your iPhone: Settings › Bluetooth › ") + (root.iphoneMirroringName || I18n.tr("this computer"))
                            + I18n.tr(", then type the code shown here. Super+Ctrl+I takes control, Ctrl+Alt+Esc gives it back.")]);
                } else if (root.iphoneControl) {
                    root.iphoneControl = false;       // the switch shows what really runs
                    Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("iPhone Control"), info.need
                        ? root.hidNeedText(info.need) : I18n.tr("Couldn't start the Bluetooth bridge. ") + rest.join(" ")]);
                }
            }
        }
        onExited: Qt.callLater(function () { if (root.hidNext) { var a = root.hidNext; root.hidNext = null; root.hidRun(a); } })
    }
    // qs -c MacShell ipc call iphone control | release   (macshell.lua: Super+Ctrl+I)
    IpcHandler {
        target: "iphone"
        function control(): void { root.hidSignal("capture"); }
        function release(): void { root.hidSignal("release"); }
    }

    // ═════════════ SETTINGS PERSISTENCE ═════════════
    readonly property string settingsSig: settingKeys.map(function (k) { return SettingsSig.value(root[k]); }).join("|")
    property bool settingsReady: false
    // Last text actually written (or loaded): a changed signature that serialises to the same
    // JSON no longer rewrites the whole file, so idle toggles cost no disk writes.
    property string lastSavedSettings: ""
    onSettingsSigChanged: if (settingsReady) saveTimer.restart()
    Timer { id: saveTimer; interval: 400; onTriggered: root.saveSettings() }

    // Coalesce rapid FileView writes through Qt.callLater and serialize against an in-flight store.setText()
    // (completed by onSaved / onSaveFailed) so Quickshell's FileView never drops an active write operation
    // ("got operation finished from dropped operation").
    property string storeWritePending: ""
    property bool storeWriteScheduled: false
    property bool storeWriteInFlight: false
    function queueSettingsWrite(s) {
        storeWritePending = s;
        if (storeWriteInFlight || storeWriteScheduled) return;
        storeWriteScheduled = true;
        Qt.callLater(root.flushSettingsWrite);
    }
    function flushSettingsWrite() {
        storeWriteScheduled = false;
        if (storeWriteInFlight || storeWritePending === "") return;
        var next = storeWritePending;
        storeWritePending = "";
        storeWriteInFlight = true;
        storeWriteGuardT.restart();
        store.setText(next);
    }
    function finishSettingsWrite() {
        storeWriteGuardT.stop();
        storeWriteInFlight = false;
        if (storeWritePending !== "" && !storeWriteScheduled) {
            storeWriteScheduled = true;
            Qt.callLater(root.flushSettingsWrite);
        }
    }
    Timer { id: storeWriteGuardT; interval: 2000; onTriggered: root.finishSettingsWrite() }

    function saveSettings() {
        var o = {};
        for (var i = 0; i < settingKeys.length; i++) {
            var k = settingKeys[i];
            o[k] = (k === "accent") ? String(root[k]) : root[k];
        }
        var s = JSON.stringify(o, null, 2);
        if (s === lastSavedSettings) return;
        lastSavedSettings = s;
        if (typeof root.queueSettingsWrite === "function") root.queueSettingsWrite(s);
        else store.setText(s);
    }
    function setSettingKey(k, v) {
        switch (k) {
            case "barEnabled": root.barEnabled = v; break; case "darkMode": root.darkMode = v; break; case "appearanceMode": root.appearanceMode = v; break; case "accent": root.accent = v; break;
            case "fontFamily": root.fontFamily = v; break; case "barHeight": root.barHeight = v; break; case "uiScaleAuto": root.uiScaleAuto = v; break; case "uiScaleManual": root.uiScaleManual = v; break;
            case "glassOpacity": root.glassOpacity = v; break; case "barStyle": root.barStyle = v; break; case "barGlass": root.barGlass = v; break; case "glassRim": root.glassRim = v; break;
            case "glassGrain": root.glassGrain = v; break; case "glassLiquid": root.glassLiquid = v; break; case "glassBlur": root.glassBlur = v; break; case "barBgOpacity": root.barBgOpacity = v; break;
            case "glassRealtime": root.glassRealtime = v; break; case "liveWallGlass": root.liveWallGlass = v; break; case "glassDebug": root.glassDebug = v; break; case "wallpaperPath": root.wallpaperPath = v; break;
            case "use24h": root.use24h = v; break; case "language": root.language = v; break; case "showDate": root.showDate = v; break; case "showSeconds": root.showSeconds = v; break;
            case "showBattery": root.showBattery = v; break; case "showBatteryPercent": root.showBatteryPercent = v; break; case "showCpu": root.showCpu = v; break; case "showRam": root.showRam = v; break;
            case "showGpu": root.showGpu = v; break; case "showDisk": root.showDisk = v; break; case "showTemp": root.showTemp = v; break; case "showNet": root.showNet = v; break;
            case "showTray": root.showTray = v; break; case "trayCollapse": root.trayCollapse = v; break; case "showSearch": root.showSearch = v; break; case "showAudioHub": root.showAudioHub = v; break;
            case "spotlightEnabled": root.spotlightEnabled = v; break; case "reduceMotion": root.reduceMotion = v; break; case "reduceTransparency": root.reduceTransparency = v; break; case "showBorders": root.showBorders = v; break;
            case "increaseContrast": root.increaseContrast = v; break; case "ccEnabled": root.ccEnabled = v; break; case "notificationsEnabled": root.notificationsEnabled = v; break; case "clockAppEnabled": root.clockAppEnabled = v; break;
            case "ccStyle": root.ccStyle = v; break; case "barLogoMode": root.barLogoMode = v; break; case "barCustomLogoPath": root.barCustomLogoPath = v; break; case "barWidgets": root.barWidgets = v; break;
            case "weekStartsMonday": root.weekStartsMonday = v; break; case "terminal": root.terminal = v; break; case "launcher": root.launcher = v; break; case "filesCmd": root.filesCmd = v; break;
            case "clipboardCmd": root.clipboardCmd = v; break; case "appUsage": root.appUsage = v; break; case "clipHistory": root.clipHistory = v; break; case "clipAutoPaste": root.clipAutoPaste = v; break;
            case "emojiRecent": root.emojiRecent = v; break; case "screenshotDir": root.screenshotDir = v; break; case "screenshotDesktop": root.screenshotDesktop = v; break; case "screenshotSave": root.screenshotSave = v; break;
            case "screenshotClipboard": root.screenshotClipboard = v; break; case "screenshotNotify": root.screenshotNotify = v; break; case "screenshotSearchEnabled": root.screenshotSearchEnabled = v; break; case "screenshotAutoRename": root.screenshotAutoRename = v; break;
            case "screenshotRenameSince": root.screenshotRenameSince = v; break; case "nightTemp": root.nightTemp = v; break; case "ccControls": root.ccControls = v; break; case "ccPos": root.ccPos = v; break;
            case "ccSizes": root.ccSizes = v; break; case "ccMigRec": root.ccMigRec = v; break; case "ccUsage": root.ccUsage = v; break; case "ccMigTv": root.ccMigTv = v; break;
            case "wallpaperDir": root.wallpaperDir = v; break; case "wallpaperFavs": root.wallpaperFavs = v; break; case "wallpaperCmd": root.wallpaperCmd = v; break; case "wallpaperVideo": root.wallpaperVideo = v; break;
            case "wpRestorePath": root.wpRestorePath = v; break; case "uiSounds": root.uiSounds = v; break; case "btAudioAutoSwitch": root.btAudioAutoSwitch = v; break; case "iphoneMirroring": root.iphoneMirroring = v; break;
            case "iphoneMirroringName": root.iphoneMirroringName = v; break; case "iphoneControl": root.iphoneControl = v; break; case "gamingMode": root.gamingMode = v; break; case "gamingAuto": root.gamingAuto = v; break;
            case "ccMigGame": root.ccMigGame = v; break; case "tvMode": root.tvMode = v; break; case "tvModeScale": root.tvModeScale = v; break; case "tvModeDockIconSize": root.tvModeDockIconSize = v; break;
            case "tvModeSavedDesktop": root.tvModeSavedDesktop = v; break; case "tvModeOnCmd": root.tvModeOnCmd = v; break; case "tvModeOffCmd": root.tvModeOffCmd = v; break; case "lockArtBackground": root.lockArtBackground = v; break;
            case "lockClockStyle": root.lockClockStyle = v; break; case "switcherStyle": root.switcherStyle = v; break; case "lockClockFont": root.lockClockFont = v; break; case "lockClockWeight": root.lockClockWeight = v; break;
            case "lockClockMaterial": root.lockClockMaterial = v; break; case "lockClockIntensity": root.lockClockIntensity = v; break; case "lockClockTint": root.lockClockTint = v; break; case "lockClockDate": root.lockClockDate = v; break;
            case "lockClockScope": root.lockClockScope = v; break; case "autoContrast": root.autoContrast = v; break; case "wallpaperAppearance": root.wallpaperAppearance = v; break; case "wpPairLight": root.wpPairLight = v; break;
            case "wpPairDark": root.wpPairDark = v; break; case "wallpaperAllSpaces": root.wallpaperAllSpaces = v; break; case "wallpaperSpaces": root.wallpaperSpaces = v; break; case "recordMicSource": root.recordMicSource = v; break;
            case "recordSystemAudio": root.recordSystemAudio = v; break; case "notifDnd": root.notifDnd = v; break; case "dnd": root.dnd = v; break; case "nightOn": root.nightOn = v; break;
            case "keepAwake": root.keepAwake = v; break; case "txEnabled": root.txEnabled = v; break; case "txSource": root.txSource = v; break; case "txMode": root.txMode = v; break;
            case "txLanguage": root.txLanguage = v; break; case "txAutoPaste": root.txAutoPaste = v; break; case "txNano": root.txNano = v; break; case "barAutoHide": root.barAutoHide = v; break;
            case "globalMenuEnabled": root.globalMenuEnabled = v; break; case "liveActivities": root.liveActivities = v; break; case "barRightOrder": root.barRightOrder = v; break; case "barItemModes": root.barItemModes = v; break;
            case "clockStyle": root.clockStyle = v; break; case "clockFlashSep": root.clockFlashSep = v; break; case "clockAnnounce": root.clockAnnounce = v; break; case "trayBlocked": root.trayBlocked = v; break;
            case "energyModeShow": root.energyModeShow = v; break; case "focusActiveId": root.focusActiveId = v; break; case "focusProfiles": root.focusProfiles = v; break; case "spotlightActions": root.spotlightActions = v; break;
            case "spotlightQuicklinks": root.spotlightQuicklinks = v; break; case "spotlightSnippets": root.spotlightSnippets = v; break; case "kbRepeatRate": root.kbRepeatRate = v; break; case "kbRepeatDelay": root.kbRepeatDelay = v; break;
            case "mouseSens": root.mouseSens = v; break; case "mouseNatural": root.mouseNatural = v; break; case "tpNatural": root.tpNatural = v; break; case "tpTap": root.tpTap = v; break;
            case "tpDwt": root.tpDwt = v; break; case "tpScroll": root.tpScroll = v; break;
            default: return false;
        }
        return true;
    }
    function applySettings(o, keysToApply) {
        if (!o || typeof o !== "object") return;
        for (var i = 0; i < keysToApply.length; i++) {
            var k = keysToApply[i];
            if (o[k] === undefined) continue;
            try { root.setSettingKey(k, o[k]); } catch (err) { }
        }
    }
    function resetSettings() {
        setTvMode(false);       // leave TV mode the normal way first: its off-command (monitor / audio hook) still has to run
        barEnabled = true;
        // stop a running animated wallpaper before clearing its keys, so mpvpaper does not survive the reset
        if (wallpaperVideo !== "")
            Quickshell.execDetached(["sh", "-c", root.stopVideoScript]);
        darkMode = true; appearanceMode = "dark"; accent = "#0a84ff"; fontFamily = "Open Runde"; glassOpacity = 0.42; glassBlur = 5; barBgOpacity = 0.10; glassRealtime = false; liveWallGlass = false;
        barStyle = "liquid"; use24h = true; showDate = true; showSeconds = false; showBattery = true; showBatteryPercent = true;
        showTray = true; trayCollapse = false; showSearch = true; showAudioHub = true;
        spotlightEnabled = true; ccEnabled = true; notificationsEnabled = true; clockAppEnabled = true; ccStyle = "tiles";
        barLogoMode = "arch"; barCustomLogoPath = "";
        barAutoHide = "never"; globalMenuEnabled = true; liveActivities = true;
        barRightOrder = MenuBar.DEFAULT_RIGHT_ORDER.slice();
        barWidgets = ["appleMenu", "appMenus", "workspaces", "volume", "keyboard", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock"];
        ccControls = ccDefault.slice(); ccPos = []; ccSizes = [];
        barItemModes = []; clockStyle = "digital"; clockFlashSep = false; clockAnnounce = "off"; trayBlocked = []; energyModeShow = "active";
        uiScaleAuto = true; uiScaleManual = 1.0;
        tvMode = false; tvModeScale = 2.0; tvModeDockIconSize = 80; tvModeSavedDesktop = null; tvModeOnCmd = ""; tvModeOffCmd = "";
        btAudioAutoSwitch = true;
        // every remaining persisted key (item 24: reset must not leave old values behind)
        barHeight = 28; barGlass = true; glassRim = 0.45; glassGrain = 0.015; glassLiquid = 1.0; glassDebug = false;
        language = "auto";
        showCpu = true; showRam = true; showGpu = true; showDisk = false; showTemp = false; showNet = false;
        reduceMotion = false; reduceTransparency = false; showBorders = false; increaseContrast = false; weekStartsMonday = false;
        terminal = "kitty"; launcher = ""; filesCmd = "xdg-open \"$HOME\"";
        clipboardCmd = "cliphist list | (fuzzel --dmenu || wofi --dmenu || rofi -dmenu) | cliphist decode | wl-copy";
        appUsage = ({}); clipHistory = true; clipAutoPaste = true; emojiRecent = [];
        screenshotDir = ""; screenshotDesktop = true; screenshotSave = true; screenshotClipboard = true; screenshotNotify = true; screenshotSearchEnabled = false; screenshotAutoRename = true; screenshotRenameSince = 0;
        nightTemp = 4000; ccUsage = ({});
        wallpaperPath = ""; wallpaperDir = ""; wallpaperFavs = []; wallpaperCmd = ""; wallpaperVideo = ""; wpRestorePath = "";
        wallpaperAppearance = "auto"; wpPairLight = ""; wpPairDark = ""; wallpaperAllSpaces = true; wallpaperSpaces = ({});
        uiSounds = true; btAudioAutoSwitch = true;
        txEnabled = true; txSource = "mic"; txMode = "note"; txLanguage = "auto"; txAutoPaste = false; txNano = false;
        iphoneMirroring = false; iphoneMirroringName = ""; iphoneControl = false;
        gamingMode = false; gamingAuto = true; lockArtBackground = true;
        lockClockStyle = "glass"; switcherStyle = "glass"; lockClockFont = "rounded"; lockClockWeight = 680;
        lockClockMaterial = "glass"; lockClockIntensity = 0.6; lockClockTint = "#FFFFFF"; lockClockDate = "long"; lockClockScope = "both";
        autoContrast = true; recordMicSource = ""; recordSystemAudio = false;
        notifDnd = false; dnd = false; nightOn = false; keepAwake = false;
        focusActiveId = ""; focusProfiles = FocusModes.defaultProfiles(); spotlightActions = []; spotlightQuicklinks = []; spotlightSnippets = [];
        kbRepeatRate = 35; kbRepeatDelay = 250; mouseSens = 0; mouseNatural = false; tpNatural = true; tpTap = true; tpDwt = true; tpScroll = 0.7;
    }

    // inherit look from macdock first, then macbar's own file wins. Both files load in parallel; the merge waits for
    // both and applies them in that order, so the result is the same as the old serial chain without waiting for macdock.
    property string dockLookText: ""
    property bool dockLookDone: false
    property string barSettingsText: ""
    property bool barSettingsDone: false
    property bool barSettingsFailed: false
    property bool settingsMerged: false
    property string settingsMergeSig: ""
    property int settingsMergeCount: 0
    function mergeSettings() {
        if (settingsMerged || !dockLookDone || !barSettingsDone) return;
        var sig = MenuBar.settingsMergeSig(dockLookText, barSettingsText, barSettingsFailed);
        if (sig === settingsMergeSig) { settingsMerged = true; return; }
        settingsMergeSig = sig;
        settingsMerged = true;
        settingsMergeCount++;
        var barObj = null;
        if (!barSettingsFailed) { try { barObj = JSON.parse(barSettingsText); } catch (err) { barObj = null; } }
        try {
            var o = JSON.parse(dockLookText);
            root.applySettings(o, ["darkMode", "appearanceMode", "accent", "fontFamily", "glassOpacity", "glassRim", "glassGrain", "glassLiquid", "glassBlur", "wallpaperPath"].filter(function (k) { return !barObj || barObj[k] === undefined; }));
            if (o.dockStyle !== undefined && (!barObj || barObj.barStyle === undefined)) root.barStyle = (o.dockStyle === "liquid") ? "liquid" : "blur";
        } catch (err) { }
        if (barSettingsFailed) { root.ccMigRec = true; root.settingsReady = true; if (root.barStyle === "liquid") root.startGlass(); return; }
        try { root.applySettings(JSON.parse(barSettingsText), root.settingKeys); } catch (err) { }
        if (!root.ccMigGame) {
            root.ccMigGame = true;
            var cg = root.ccControls.slice();
            if (cg.indexOf("gaming") < 0) { var ri = cg.indexOf("record"); cg.splice(ri >= 0 ? ri + 1 : cg.length, 0, "gaming"); root.ccControls = cg; }
        }
        if (!root.ccMigRec) {
            root.ccMigRec = true;
            var cl = root.ccControls.slice();
            if (cl.indexOf("record") < 0) { var fi = cl.indexOf("focus"); cl.splice(fi >= 0 ? fi + 1 : cl.length, 0, "record"); root.ccControls = cl; }
        }
        if (!root.ccMigTv) {
            root.ccMigTv = true;
            var ct = root.ccControls.slice();
            if (ct.indexOf("tv") < 0) { var gi = ct.indexOf("gaming"); ct.splice(gi >= 0 ? gi + 1 : ct.length, 0, "tv"); root.ccControls = ct; }
        }
        root.tvMode = root.tvMode === true || root.tvMode === "true";
        root.tvModeScale = TvMode.clampTvScale(root.tvModeScale);
        root.tvModeDockIconSize = TvMode.clampTvDockIconSize(root.tvModeDockIconSize);
        root.tvModeSavedDesktop = TvMode.normalizeSaved(root.tvModeSavedDesktop);
        root.focusProfiles = FocusModes.normalizeProfiles(root.focusProfiles);
        root.barRightOrder = MenuBar.normalizeRightOrder(root.barRightOrder);
        if (!Array.isArray(root.barItemModes)) root.barItemModes = [];
        if (!Array.isArray(root.trayBlocked)) root.trayBlocked = [];
        if (root.notifDnd && root.focusActiveId === "") root.focusActiveId = "dnd";
        root.settingsReady = true;
        inputApplyT.restart();
        if (root.tvMode) root.ensureTvModeDock();
        if (root.barStyle === "liquid") root.startGlass();
    }
    FileView {
        id: dockStore
        path: root.dockConfigDir + "/settings.json"
        printErrors: false
        onLoaded: { root.dockLookText = text(); root.dockLookDone = true; root.mergeSettings(); }
        onLoadFailed: { root.dockLookDone = true; root.mergeSettings(); }
    }
    FileView {
        id: store
        path: root.configDir + "/settings.json"
        atomicWrites: true
        printErrors: false
        onLoaded: { root.barSettingsText = text(); root.lastSavedSettings = text(); root.barSettingsDone = true; root.mergeSettings(); }
        onLoadFailed: { root.barSettingsFailed = true; root.barSettingsDone = true; root.mergeSettings(); }
        onSaved: root.finishSettingsWrite()
        onSaveFailed: root.finishSettingsWrite()
    }

    // ═════════════ LIQUID GLASS BACKEND (same pipeline as macdock) ═════════════
    property string glassState: "idle"       // idle → ready | failed
    readonly property bool liquidActive: barStyle === "liquid" && glassState === "ready" && !gaming && !reduceTransparency
    property bool backdropLoaded: liquidActive
    property bool backdropDraining: false
    onLiquidActiveChanged: {
        if (liquidActive) { backdropUnloadT.stop(); backdropDraining = false; backdropLoaded = true; }
        else if (backdropLoaded) { backdropDraining = true; backdropUnloadT.restart(); }
    }
    Timer { id: backdropUnloadT; interval: 450; onTriggered: if (!root.liquidActive) { root.backdropLoaded = false; root.backdropDraining = false; } }
    // One BackdropPool per screen: the window list, desktop-icon layout and wallpaper decode that every glass backdrop of
    // that screen (bar, Spotlight, switcher, OSD, wallpaper picker) shares. Unplugging a screen drops its pool.
    Variants {
        id: backdropPools
        model: root.backdropLoaded ? Quickshell.screens : []
        BackdropPool {
            required property var modelData
            screen: modelData
            barRef: root
        }
    }
    function backdropPool(name) {
        var ps = backdropPools.instances;
        for (var i = 0; i < ps.length; i++)
            if (ps[i] && ps[i].name === name) return ps[i];
        return null;
    }
    // liquidglass.frag ships precompiled next to this file (scripts/check.sh keeps the .qsb in sync with the .frag)
    readonly property url glassShaderUrl: Qt.resolvedUrl("shared/liquidglass.frag.qsb")

    onBarStyleChanged: if (barStyle === "liquid") startGlass()
    onGlassStateChanged: console.log("[macbar-glass] state:", glassState)
    function startGlass() {
        if (glassState === "ready") return;
        glassState = "ready";
        hub.refreshWallpaper();
    }

    // wallpaper the glass refracts (override → Noctalia settings.toml → awww/swww/hyprpaper)
    readonly property var wallpaperMap: hub ? hub.wallpaperMap : ({})
    Binding { target: root.hub; property: "barWantsWallpaper"; value: root.liquidActive }
    // the menu bar Weather item keeps the desktop widget's weather data loading even without a weather widget on the desktop
    Binding { target: root.hub ? root.hub.widgets : null; property: "wxWanted"; value: root.barWidgetEnabled("weather"); when: !!(root.hub && root.hub.widgets) }
    function wallpaperFor(screenName) {
        var p = wallpaperPath !== "" ? wallpaperPath
              : (wallpaperMap["wallpaper.monitors." + screenName] || wallpaperMap["wallpaper.last"]
                 || wallpaperMap["wallpaper.default"] || "");
        if (p.indexOf("~/") === 0) p = Quickshell.env("HOME") + p.substring(1);
        return p;
    }
    function fileUrl(p) { return FileUrl.fromPath(p); }
    property color wallpaperAccent: "#8A9AB5"      // most common colour of the current wallpaper
    property string wallpaperAccentFor: ""         // image the accent above was sampled from
    // the menu border: same hue as the wallpaper's dominant colour, lifted (dark panels) or deepened (light panels)
    // so it stays readable on the glass whatever the wallpaper is
    readonly property color menuBorderColor: {
        var c = wallpaperAccent;
        var h = c.hslHue < 0 ? 0 : c.hslHue, sat = c.hslSaturation, l = c.hslLightness;
        var s2 = sat < 0.06 ? sat : Math.max(0.28, Math.min(0.75, sat));     // greys stay grey
        var l2 = panelDarkMode ? Math.max(0.66, Math.min(0.86, l * 0.5 + 0.50))
                               : Math.max(0.30, Math.min(0.52, l * 0.5 + 0.05));
        return Qt.hsla(h, s2, l2, 1);
    }
    // The wallpaper path comes from the shared probe in shell.qml (`wallpaper.live`: awww, then swww), so the bar and
    // the dock/desktop no longer query the compositor separately. The accent still prefers that live path, as before.
    readonly property string dominantWallpaperPath: {
        var live = root.wallpaperMap["wallpaper.live"] || "";
        if (live !== "") return live;
        var screens = Quickshell.screens;
        return root.wallpaperFor(screens && screens.length ? screens[0].name : "");
    }
    property bool wallpaperSampleForce: true
    onWallpaperPathChanged: { wallpaperSampleForce = true; wallpaperColorTimer.restart(); }
    onWallpaperMapChanged: { wallpaperSampleForce = true; wallpaperColorTimer.restart(); }
    onDominantWallpaperPathChanged: { wallpaperSampleForce = true; wallpaperColorTimer.restart(); }
    function sampleWallpaperColor() {
        if (wallpaperColorProc.running) { wallpaperColorTimer.restart(); return; }
        var p = root.dominantWallpaperPath;
        if (p.indexOf("file://") === 0) p = decodeURIComponent(p.substring(7));
        if (p === "") return;   // no picture yet: the path hooks and the 30-s tick restart sampling
        if (p === root.wallpaperAccentFor && !root.wallpaperSampleForce) return;   // same picture, nothing to do
        root.wallpaperSampleForce = false;
        wallpaperColorProc.samplePath = p;
        // [0] = first frame only (animated gifs); ImageMagick 7 (magick) or 6 (convert)
        wallpaperColorProc.command = ["sh", "-c",
            'f="$1"; for t in magick convert; do command -v "$t" >/dev/null 2>&1 && ' +
            '{ "$t" "${f}[0]" -alpha off -resize 64x64! -colors 8 -depth 8 -format %c histogram:info:- 2>/dev/null && exit 0; }; done; exit 0',
            "sh", p];
        wallpaperColorProc.running = true;
    }
    Timer { id: wallpaperColorTimer; interval: 500; onTriggered: root.sampleWallpaperColor() }
    // Wallpapers changed from outside the shell (another tool, a script) are noticed without re-running the whole
    // shared wpProc parse (tr/sed/head/hyprctl pipes) when awww/swww is installed: shell.qml's probeLiveWallpaper()
    // then only asks awww/swww for the live path and updates the map only when it really changed. Without awww/swww
    // (hyprpaper/Noctalia) it falls back to the full probe, so an external hyprpaper change is still picked up within
    // 30 s even in the non-liquid idle bar. Workspace/monitor events still refresh the full probe, setwallProc
    // re-probes right away for a video still, and sampleWallpaperColor() is spawn-free when the path is unchanged.
    Timer { interval: 30000; repeat: true; running: root.barEnabled && !root.gaming; onTriggered: { if (root.hub && root.hub.probeLiveWallpaper) root.hub.probeLiveWallpaper(); root.sampleWallpaperColor(); } }
    Process {
        id: wallpaperColorProc
        property string samplePath: ""
        stdout: StdioCollector {
            onStreamFinished: {
                var rows = text.split("\n"), bestCount = -1, bestColor = "";
                for (var i = 0; i < rows.length; i++) {
                    var m = rows[i].match(/^\s*(\d+):.*?(#[0-9a-f]{6})/i);
                    if (m && Number(m[1]) > bestCount) { bestCount = Number(m[1]); bestColor = m[2]; }
                }
                if (bestColor) { root.wallpaperAccent = bestColor; root.wallpaperAccentFor = wallpaperColorProc.samplePath; }
            }
        }
    }

    // live window geometry for the backdrop (polled only while a glass popover is open)
    readonly property var monData: hub ? hub.monData : []
    readonly property var glassClients: hub ? hub.glassClients : []
    property int popCount: 0
    property int hubOpenCount: 0
    onBarEnabledChanged: { if (!barEnabled) { popCount = 0; hubOpenCount = 0; } clipStart(); }
    Binding { target: root.hub; property: "barWantsGeo"; value: root.liquidActive }
    // window captures are admitted by the shared gate in shell.qml (hub.tlFor): 0.2 s after a window appears, one every 110 ms

    // macbar resizes between bar height (idle) and bar + popRoom (popovers / toasts): without no_anim,
    // Hyprland animates the layer resize and stretches the 28 px glass bar buffer across the shrinking box.
    function registerLayerRule(force) {
        var rule = 'hl.layer_rule({ name = "macshell-bar-noanim", match = { namespace = "^macbar$" }, no_anim = true })';
        Quickshell.execDetached(["hyprctl", "eval", force ? ('macshell_bar_rule = ' + rule) : ('macshell_bar_rule = macshell_bar_rule or ' + rule)]);
    }
    Timer { id: barRuleReload; interval: 400; onTriggered: root.registerLayerRule(true) }

    Component.onCompleted: {
        Networking.connectivityCheckEnabled = false;   // no periodic connectivity probe
        syncAppKeys();
        Quickshell.execDetached(["mkdir", "-p", configDir]);
        registerLayerRule(false);
        if (hub && hub.refreshWallpaper) hub.refreshWallpaper();   // one shared wallpaper probe feeds the accent colour
        wallpaperColorTimer.start();
        refreshKeyboardLayout();
        refreshConnections();
    }

    // ═════════════ SETTINGS ═════════════
    // The settings window now lives in MacDock.qml (one window for the whole shell).
    function openSettings(pane) { if (hub) hub.openSettings(pane || "menubar"); }

    // ═════════════ THE BAR ═════════════
    // ═════════════ NOTIFICATIONS ═════════════
    // Receives org.freedesktop.Notifications on D-Bus (stop dunst / mako / swaync first — only one daemon can own the name).
    // IPC: qs -c MacShell ipc call notifications open | close | clear   (opens on the focused screen)
    signal notifPopRequest(bool open)
    property bool notifDnd: false            // Do Not Disturb: still stored in the centre, but no popups
    property real notifBlur: 14              // blur of the notification glass (smooth two-pass Gaussian, same method as the Blur slider)
    property int notifUnread: 0
    property var notifAppCounts: ({})
    function recomputeNotifAppCounts() {
        var counts = {};
        for (var i = 0; i < notifHist.count; i++) {
            var r = notifHist.get(i);
            var app = String(r.app || "").trim().toLowerCase();
            if (app) counts[app] = (counts[app] || 0) + 1;
        }
        notifAppCounts = counts;
    }
    function clearNotifAppBadge(appName) {
        var key = String(appName || "").trim().toLowerCase();
        if (!key || !notifAppCounts) return;
        var next = {}, changed = false;
        for (var k in notifAppCounts) {
            if (k === key || k.indexOf(key) >= 0 || key.indexOf(k) >= 0) changed = true;
            else next[k] = notifAppCounts[k];
        }
        if (changed) notifAppCounts = next;
    }
    property bool notifGrouped: true
    property var notifExpandedApps: ({})
    property bool sidebarWidgets: true       // clicking clock opens combined Notification Center + Widgets Sidebar
    function toggleNotifGroup(appKey) {
        var next = {};
        for (var k in notifExpandedApps) next[k] = notifExpandedApps[k];
        next[appKey] = !next[appKey];
        notifExpandedApps = next;
    }
    readonly property var notifGroupState: {
        var _c = notifHist.count;
        var list = [];
        for (var i = 0; i < _c; i++) {
            var r = notifHist.get(i);
            list.push({ nid: r.nid, app: r.app });
        }
        return DesktopWidgets.groupNotifications(list, notifExpandedApps);
    }
    property int notifSeq: 0
    property int notifReplyNid: -1
    property string notifReplyScreen: ""
    property var notifRefs: ({})
    ListModel { id: notifHist }              // notification centre history, newest first
    ListModel { id: notifToasts }            // popups currently on screen, newest first

    // ── Notification AI: async summaries, Reduce Interruptions, smart replies (assets/notif-ai.py) ──
    NotifAi { id: notifAiService; barCtx: root }
    readonly property var notifAi: notifAiService
    property var notifSummaries: ({})        // appKey → { text, key }
    property var notifSummaryPending: ({})   // burst key → true while a summary request runs
    property var notifSuggestions: ({})      // nid → [short reply chips]
    property var notifTriageLevels: ({})     // nid → urgent | normal | low
    readonly property bool notifAiReady: notifAi.aiEnabled && notifAi.loaded
    function notifSummaryRows() {
        var out = [], n = Math.min(notifHist.count, 40);
        for (var i = 0; i < n; i++) {
            var r = notifHist.get(i);
            out.push({ nid: r.nid, app: r.app, summary: r.summary, body: r.body, time: r.time });
        }
        return out;
    }
    // Recompute the 1-line summaries above the stack: one per app with 3+ unread, cached by burst identity.
    function notifRefreshSummaries() {
        if (!notifAi.aiEnabled || !notifAi.summaryOn) {
            if (Object.keys(root.notifSummaries).length > 0) root.notifSummaries = ({});
            root.notifSummaryPending = ({});
            return;
        }
        var targets = NotifAiLogic.summaryTargets(root.notifSummaryRows(), NotifAiLogic.SUMMARY_MIN);
        var keep = {}, next = {}, i;
        for (i = 0; i < targets.length; i++) {
            var t = targets[i], tk = NotifAiLogic.targetKey(t);
            keep[t.key] = true;
            var cached = root.notifSummaries[t.key];
            if (cached && cached.key === tk && cached.text) { next[t.key] = cached; continue; }
            if (root.notifSummaryPending[t.key]) continue;
            (function (target, targetKey) {
                var pending = {};
                for (var pk in root.notifSummaryPending) pending[pk] = root.notifSummaryPending[pk];
                pending[target.key] = true;
                root.notifSummaryPending = pending;
                notifAi.summarize(target, NotifAiLogic.languageFor(target), function (res) {
                    var pp = {};
                    for (var rk in root.notifSummaryPending) if (rk !== target.key) pp[rk] = root.notifSummaryPending[rk];
                    root.notifSummaryPending = pp;
                    var cur = root.notifSummaries, copy = {};
                    for (var k in cur) copy[k] = cur[k];
                    if (res && res.ok && res.text) copy[target.key] = { text: String(res.text), key: targetKey };
                    else delete copy[target.key];
                    root.notifSummaries = copy;
                });
            })(t, tk);
        }
        var pruned = false, rebuilt = {};
        for (var mk in root.notifSummaries) {
            if (keep[mk]) rebuilt[mk] = root.notifSummaries[mk]; else pruned = true;
        }
        if (pruned) root.notifSummaries = rebuilt;
    }
    function notifSummaryFor(app) {
        var s = root.notifSummaries[NotifAiLogic.appKey(app)];
        return s ? s.text : "";
    }
    function notifSetTriageLevel(id, level) {
        var next = {};
        for (var k in root.notifTriageLevels) next[k] = root.notifTriageLevels[k];
        next[id] = level;
        root.notifTriageLevels = next;
    }
    function notifTriageLevel(id) { return root.notifTriageLevels[id] || ""; }
    function notifToastInsert(rec, id) {
        if (root.notifOpen) return;
        if (root.notifIndex(notifToasts, id) >= 0) return;      // already up (e.g. replaced in place)
        notifToasts.insert(0, rec);
        root.notifRequestReplies(rec, id);
    }
    // Smart Priority (AI-PERF-011 / AI-BUG-006): the banner shows at once and the async triage only takes it down again when
    // the level does not allow a banner (the notification stays in the Notification Center). Holding it for the triage cost up
    // to 12 s (cold model, or queued behind a replies / summary request); while the model is unavailable (ok=false) it stays.
    function notifPostToast(rec, n, id, focusAllows) {
        if (!focusAllows || root.notifOpen) return;
        if (rec.urgency === 2) { root.notifToastInsert(rec, id); return; }
        if (notifAi.aiEnabled && notifAi.priorityOn && String(rec.app || "").toLowerCase() !== "macshell") {
            notifAi.triage(rec, function (res) {                 // queued before the banner's replies request
                if (root.notifRefs[id] !== n) return;
                if (!res || !res.ok) return;
                var level = NotifAiLogic.normalizeLevel(res.level);
                if (!NotifAiLogic.allowsBanner(level)) root.notifToastRemove(id);   // (it forgets the id's level: set after)
                root.notifSetTriageLevel(id, level);
            });
        }
        root.notifToastInsert(rec, id);
    }
    function notifRequestReplies(rec, id) {
        if (!notifAi.aiEnabled || !notifAi.repliesOn || !rec.hasReply) return;
        notifAi.replies(rec, "", function (res) {
            var chips = (res && res.ok) ? NotifAiLogic.chips(res.replies) : [];
            var next = {};
            for (var k in root.notifSuggestions) next[k] = root.notifSuggestions[k];
            if (chips.length > 0) next[id] = chips; else delete next[id];
            root.notifSuggestions = next;
        });
    }
    function notifRepliesFor(id) { return root.notifSuggestions[id] || []; }
    function notifReplyChip(id, text) {
        var n = root.notifRefs[id];
        if (n && n.hasInlineReply) {
            root.notifSendReply(id, text, false);
            return true;
        }
        // No inline reply on org.freedesktop.Notifications: copy the answer and confirm with a short toast.
        Quickshell.execDetached(["sh", "-c", "printf '%s' \"$1\" | wl-copy", "sh", String(text || "")]);
        Quickshell.execDetached(["notify-send", "-a", "MacShell", "-i", "edit-copy", I18n.tr("Reply copied"),
            String(text || "")]);
        root.notifSuggestions = (function () {
            var next = {};
            for (var k in root.notifSuggestions) next[k] = root.notifSuggestions[k];
            delete next[id];
            return next;
        })();
        return false;
    }
    function notifForget(id) {
        var hadS = root.notifSuggestions[id] !== undefined, hadT = root.notifTriageLevels[id] !== undefined;
        if (hadS) { var a = {}; for (var k in root.notifSuggestions) if (String(k) !== String(id)) a[k] = root.notifSuggestions[k]; root.notifSuggestions = a; }
        if (hadT) { var b = {}; for (var k in root.notifTriageLevels) if (String(k) !== String(id)) b[k] = root.notifTriageLevels[k]; root.notifTriageLevels = b; }
    }
    Connections {
        target: notifAi
        function onConfigChanged() { root.notifRefreshSummaries(); }
    }

    // switched off: no daemon at all, so mako / dunst / swaync can own the D-Bus name instead
    Loader {
        active: root.notificationsEnabled
        sourceComponent: NotificationServer {
            keepOnReload: false
            bodySupported: true
            bodyMarkupSupported: false
            imageSupported: true
            actionsSupported: true
            inlineReplySupported: true
            persistenceSupported: true
            onNotification: n => root.notifReceive(n)
        }
    }
    function notifExtractActions(n) {
        var out = [], raw = (n && n.actions) ? n.actions : [];
        for (var i = 0; i < raw.length; i++) {
            var a = raw[i];
            if (!a) continue;
            var aid = String(a.identifier || ""), txt = String(a.text || "").trim();
            if (aid === "" || aid === "default" || aid === "inline-reply" || txt === "") continue;
            out.push({ id: aid, text: txt });
        }
        return out;
    }
    function notifStartReply(id, screenName) {
        root.notifReplyNid = id;
        root.notifReplyScreen = String(screenName || "");
    }
    function notifClearReply(id) {
        if (id === undefined || root.notifReplyNid === id) {
            root.notifReplyNid = -1;
            root.notifReplyScreen = "";
        }
    }
    function notifHandleClosed(id) {
        notifToastRemove(id);
        root.notifClearReply(id);
        var j = notifIndex(notifHist, id);
        if (j >= 0) {
            notifHist.setProperty(j, "actionsJson", "[]");
            notifHist.setProperty(j, "hasReply", false);
            notifHist.setProperty(j, "replyPlaceholder", "");
        }
        delete root.notifRefs[id];
        if (typeof root.notifRefreshSummaries === "function") root.notifRefreshSummaries();
    }
    function notifIndex(model, id) {
        for (var i = 0; i < model.count; i++) if (model.get(i).nid === id) return i;
        return -1;
    }
    // System notifications get the UI sound; apps (Discord, Spotify, browsers…) play their own, so they stay silent here
    readonly property var systemNotifApps: ["", "macbar", "macshell", "settings", "system", "notify-send", "networkmanager", "network",
        "power", "upower", "battery", "udiskie", "udisks", "disks", "polkit", "systemd", "screenshot", "grim", "hyprland", "bluetooth", "blueman", "updates", "pacman"]
    function isSystemNotif(n) {
        var app = (n.appName || "").toLowerCase();
        try { if (n.hints && (n.hints["sound-file"] || n.hints["sound-name"])) return false; } catch (e) {}
        return systemNotifApps.indexOf(app) >= 0;
    }
    // ── notification icon: image hint → app_icon → desktop-entry hint (Flatpak reverse-DNS id, Snap <snap>_<app>) → app
    // name → "" (NotifBody draws the bell). Theme names go through Qt's icon theme lookup as before; file paths are only
    // checked as strings and handed to the asynchronous Image, so no notification can make the UI thread read a file.
    property var notifIconCache: ({})        // app_icon / desktop-entry / app name → themed candidates (positive hits only)
    property int notifIconCacheSize: 0
    Connections { target: DesktopEntries.applications; function onValuesChanged() { root.notifIconCache = ({}); root.notifIconCacheSize = 0; } }
    // an absolute path or file: URI → a file:// URL, or "" when it is not a plain image file
    function notifIconFile(s) {
        var p = String(s || "");
        if (/^file:/.test(p)) {
            p = p.replace(/^file:(\/\/(localhost)?)?/, "");
            try { p = decodeURIComponent(p); } catch (e) { return ""; }
        }
        if (p.charAt(0) !== "/" || p.length > 1024 || /[\x00-\x1f\x7f]/.test(p)) return "";
        if (/(^|\/)\.\.?(\/|$)/.test(p) || /^\/(proc|sys|dev)(\/|$)/.test(p)) return "";
        if (!/\.(png|svgz?|jpe?g|xpm|webp|ico|bmp|gif)$/i.test(p)) return "";
        return FileUrl.fromPath(p);
    }
    // a theme icon name → image://icon/… when the theme has it, else ""
    function notifIconName(s) {
        var nm = String(s || "").trim();
        if (nm === "" || nm.length > 255 || /[\/\\?#%\x00-\x1f\x7f]/.test(nm)) return "";
        return Quickshell.iconPath(nm, true) || "";
    }
    function notifIconRef(s) {
        var v = String(s || "").trim();
        return (v.charAt(0) === "/" || /^file:/.test(v)) ? root.notifIconFile(v) : root.notifIconName(v);
    }
    // the desktop-entry hint → DesktopEntry (byId is case-insensitive and covers Flatpak ids; Snap apps often send just
    // the snap name while snapd installs <snap>_<app>.desktop)
    function notifDesktopEntry(hint) {
        var id = String(hint || "").trim().replace(/\.desktop$/i, "");
        if (id === "" || id.length > 255 || !/^[A-Za-z0-9._+-]+$/.test(id)) return null;
        var e = null;
        try { e = DesktopEntries.byId(id); } catch (err) { e = null; }
        if (!e && id.indexOf("_") < 0) { try { e = DesktopEntries.byId(id + "_" + id); } catch (err) { e = null; } }
        if (!e) { try { e = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(id) : null; } catch (err) { e = null; } }
        return e || null;
    }
    // → { icon, alt }: alt is the next candidate, shown when icon (a file that may be missing) fails to load
    function notifIconChoices(n) {
        var out = [];
        function add(v) { if (v && out.indexOf(v) < 0) out.push(v); }
        var img = String(n.image || "");
        if (img.indexOf("image://qsimage/") === 0) add(img);                   // image-data hint
        else if (img.indexOf("image://icon/") === 0) add(img.charAt(13) === "/" ? root.notifIconFile(img.substring(13)) : root.notifIconName(img.substring(13)));
        else if (/^file:/.test(img)) add(root.notifIconFile(img));
        var appIcon = String(n.appIcon || ""), desk = String(n.desktopEntry || ""), name = String(n.appName || "").trim();
        var key = appIcon + "\n" + desk + "\n" + name;
        var app = root.notifIconCache[key];
        if (app === undefined) {
            app = [];
            function addApp(v) { if (v && app.indexOf(v) < 0) app.push(v); }
            addApp(root.notifIconRef(appIcon));
            var e = root.notifDesktopEntry(desk);
            if (e) addApp(root.notifIconRef(e.icon));
            if (name !== "") {
                var e2 = null;
                try { e2 = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(name) : null; } catch (err) { e2 = null; }
                if (e2) addApp(root.notifIconRef(e2.icon));
                addApp(root.notifIconName(name.toLowerCase()));
            }
            if (app.length > 0) {
                if (root.notifIconCacheSize >= 64) { root.notifIconCache = ({}); root.notifIconCacheSize = 0; }
                var nextCache = Object.assign({}, root.notifIconCache);
                nextCache[key] = app;
                root.notifIconCache = nextCache;
                root.notifIconCacheSize++;
            }
        }
        for (var i = 0; i < app.length; i++) add(app[i]);
        return { icon: out[0] || "", alt: out[1] || "" };
    }
    // stack tag (dunst / notify-osd): a new notification with the same app + tag replaces the old card instead of adding one
    function notifStackKey(n) {
        var h = null;
        try { h = n.hints; } catch (e) { h = null; }
        if (!h) return "";
        var names = ["x-canonical-private-synchronous", "synchronous", "x-dunst-stack-tag"];
        for (var i = 0; i < names.length; i++) {
            var v = h[names[i]];
            if (v === undefined || v === null) continue;
            var tag = String(v).trim();
            if (tag !== "") return String(n.appName || "").trim().toLowerCase() + "\u001f" + tag.slice(0, 256);
        }
        return "";
    }
    // Auto-dismiss clock of a popup: { left: ms still to show, since: when it last started running, 0 = paused }.
    // Hover / an open reply pause it with the time left kept; the Timer resumes with at least 1.5 s (never more than life).
    function notifLifeTick(st, running, now) {
        if (running) return st.since > 0 ? st : { left: st.left, since: now };
        if (st.since <= 0) return st;
        return { left: Math.max(0, st.left - (now - st.since)), since: 0 };
    }
    // Clicking a notification brings its app forward. Quickshell 0.3.2 cannot hand the app an xdg-activation token (its
    // D-Bus XML lists the ActivationToken signal, but nothing emits it and QML cannot request a token), and Hyprland does
    // not let a window raise itself without one, so MacShell focuses the app's most recently used window itself.
    function notifWindowFor(tls, hint, app) {
        var keys = {};
        function key(s) { s = String(s || "").trim().toLowerCase().replace(/\.desktop$/, ""); if (s !== "") keys[s] = true; }
        key(hint); key(app);
        var e = root.notifDesktopEntry(hint) || root.lookup(String(app || "").trim());
        if (e) { key(e.id); key(e.startupClass); }
        var best = "", bestRank = Infinity;
        for (var i = 0; i < tls.length; i++) {
            var t = tls[i], o = t.lastIpcObject || {};
            var cls = String(o["class"] || (t.wayland ? t.wayland.appId : "") || "").toLowerCase();
            if (cls === "") continue;
            var hit = keys[cls] === true;
            if (!hit && e) { var we = root.lookup(cls); hit = !!we && we.id === e.id; }
            if (!hit) continue;
            var addr = String(o.address || t.address || "");
            if (/^[0-9a-fA-F]+$/.test(addr)) addr = "0x" + addr;
            if (!/^0x[0-9a-fA-F]+$/.test(addr)) continue;
            var rank = typeof o.focusHistoryID === "number" && o.focusHistoryID >= 0 ? o.focusHistoryID : 100000 + i;
            if (rank < bestRank) { bestRank = rank; best = addr; }
        }
        return best;
    }
    function notifFocusApp(id) {
        var i = notifIndex(notifHist, id), r = i >= 0 ? notifHist.get(i) : null;
        if (!r) { i = notifIndex(notifToasts, id); r = i >= 0 ? notifToasts.get(i) : null; }
        if (!r) return "";
        var addr = "";
        try { addr = root.notifWindowFor(Hyprland.toplevels.values, r.desk, r.app); } catch (e) { addr = ""; }
        if (addr !== "") root.hlx('hl.dsp.focus({ window = "address:' + addr + '" })');
        return addr;
    }
    function notifReceive(n) {
        n.tracked = true;
        var stack = root.notifStackKey(n), prev = -1;
        if (stack !== "") for (var si = 0; si < notifHist.count; si++) if (notifHist.get(si).stack === stack) { prev = si; break; }
        var id = prev >= 0 ? notifHist.get(prev).nid : ++root.notifSeq;
        var oldN = prev >= 0 ? root.notifRefs[id] : null;
        var nextRefs = Object.assign({}, root.notifRefs);
        nextRefs[id] = n;
        root.notifRefs = nextRefs;
        // the replaced notification is closed as expired (not "dismissed by the user"); its closed handler sees it is
        // no longer notifRefs[id] and leaves the card alone
        if (oldN && oldN !== n) { try { oldN.expire(); } catch (e) {} }
        var ic = root.notifIconChoices(n);
        var urg = 1;
        if (n.urgency === NotificationUrgency.Critical) urg = 2;
        else if (n.urgency === NotificationUrgency.Low) urg = 0;
        var rec = {
            nid: id, app: n.appName || "", summary: n.summary || "", body: n.body || "",
            icon: ic.icon, iconAlt: ic.alt, urgency: urg, time: Date.now(),
            // Quickshell 0.3.2 documents seconds but passes the D-Bus milliseconds through; accept both
            timeout: n.expireTimeout > 0 ? Math.round(n.expireTimeout >= 100 ? n.expireTimeout : n.expireTimeout * 1000) : 0,
            actionsJson: JSON.stringify(root.notifExtractActions(n)),
            hasReply: Boolean(n.hasInlineReply),
            replyPlaceholder: String(n.inlineReplyPlaceholder || ""),
            desk: String(n.desktopEntry || ""), stack: stack,
            gen: prev >= 0 ? (notifHist.get(prev).gen || 0) + 1 : 0      // set last: the popup restarts its clock on it
        };
        var focusAllows = root.activeFocusProfile
            ? FocusModes.shouldAllowNotification(root.activeFocusProfile, rec.app, urg)
            : (!root.notifDnd || urg === 2);
        var countUnread = !root.notifOpen;
        if (prev >= 0) {
            // replace in place: same card in the centre (moved to the top), same popup if it is still up
            countUnread = countUnread && prev >= root.notifUnread;   // an unread card stays one unread card
            for (var role in rec) notifHist.setProperty(prev, role, rec[role]);
            if (prev > 0) notifHist.move(prev, 0, 1);
            var ti = notifIndex(notifToasts, id);
            if (ti >= 0) { for (var r2 in rec) notifToasts.setProperty(ti, r2, rec[r2]); }
            else if (typeof root.notifPostToast === "function") root.notifPostToast(rec, n, id, focusAllows);
            else if (focusAllows && !root.notifOpen) notifToasts.insert(0, rec);
            if (!rec.hasReply) root.notifClearReply(id);
        } else {
            notifHist.insert(0, rec);
            while (notifHist.count > 60) {
                var old = notifHist.get(notifHist.count - 1).nid;
                notifHist.remove(notifHist.count - 1);
                root.notifClearReply(old);
                // release it from the server too (expired, not "closed by the user"), or it stays tracked until Clear All
                var oldRef = root.notifRefs[old];
                delete root.notifRefs[old];
                if (oldRef) { try { oldRef.expire(); } catch (e) {} }
            }
            if (typeof root.notifPostToast === "function") root.notifPostToast(rec, n, id, focusAllows);
            else if (focusAllows && !root.notifOpen) notifToasts.insert(0, rec);
        }
        while (notifToasts.count > 4) {
            var oldT = notifToasts.get(notifToasts.count - 1).nid;
            notifToasts.remove(notifToasts.count - 1);
            root.notifClearReply(oldT);
        }
        if (countUnread) {
            root.notifUnread++;
            var appK = String(rec.app || "").trim().toLowerCase();
            if (appK) {
                var nc = {};
                for (var ak in root.notifAppCounts) nc[ak] = root.notifAppCounts[ak];
                nc[appK] = (nc[appK] || 0) + 1;
                root.notifAppCounts = nc;
            }
        }
        try { n.closed.connect(function () { if (root.notifRefs[id] === n) root.notifHandleClosed(id); }); } catch (e) {}
        // apps that update a notification in place (progress, now playing…): push the new text into the popup and
        // the history, the popup then blur-morphs to it
        function upd(role, val) {
            if (root.notifRefs[id] !== n) return;                   // replaced by a newer notification with the same stack tag
            var i = notifIndex(notifToasts, id); if (i >= 0) notifToasts.setProperty(i, role, val);
            var j = notifIndex(notifHist, id); if (j >= 0) notifHist.setProperty(j, role, val);
        }
        try { n.summaryChanged.connect(function () { upd("summary", n.summary || ""); }); } catch (e) {}
        try { n.bodyChanged.connect(function () { upd("body", n.body || ""); }); } catch (e) {}
        try { n.actionsChanged.connect(function () { upd("actionsJson", JSON.stringify(root.notifExtractActions(n))); }); } catch (e) {}
        try { n.hasInlineReplyChanged.connect(function () {
            var hr = Boolean(n.hasInlineReply);
            upd("hasReply", hr);
            if (!hr) root.notifClearReply(id);
        }); } catch (e) {}
        try { n.inlineReplyPlaceholderChanged.connect(function () { upd("replyPlaceholder", String(n.inlineReplyPlaceholder || "")); }); } catch (e) {}
        if (typeof root.notifRefreshSummaries === "function") root.notifRefreshSummaries();
    }
    // ── lock screen: the unread notifications, privacy-safe (app name, app icon, time — never the text) ──
    // written to ~/.cache/macshell/lock-notifs.json, which MacLock watches
    onNotifUnreadChanged: lockNotifSave.restart()
    Connections { target: notifHist; function onCountChanged() { lockNotifSave.restart(); } }
    Timer { id: lockNotifSave; interval: 300; onTriggered: root.lockNotifWrite() }
    function appIconFor(app) {
        if (!app) return "";
        var e = null;
        try { e = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(app) : null; } catch (err) { e = null; }
        var nm = (e && e.icon) ? e.icon : app.toLowerCase();
        return Quickshell.iconPath(nm, true) || "";
    }
    function lockNotifWrite() {
        var out = [], n = Math.min(notifUnread, notifHist.count, 20);
        for (var i = 0; i < n; i++) {
            var r = notifHist.get(i);
            out.push({ id: r.nid, app: r.app || "Notification", icon: appIconFor(r.app), time: r.time });
        }
        lockNotifRun(JSON.stringify(out) + "\n");
    }
    // One writer at a time, through its own temp file renamed over the target: MacLock never reads half a file, two writes
    // never share a temp file or land out of order, and a burst of notifications coalesces into one more write with the
    // newest list (BUG-029, PERF-019).
    property string lockNotifPending: ""
    function lockNotifRun(text) {
        if (lockNotifProc.running) { lockNotifPending = text; return; }
        lockNotifProc.command = ["sh", "-c", "f=\"$HOME/.cache/macshell/lock-notifs.json\"; mkdir -p \"${f%/*}\" && t=$(mktemp \"$f.XXXXXX\") && { printf '%s' \"$1\" > \"$t\" && mv -f \"$t\" \"$f\" || rm -f \"$t\"; }",
            "sh", text];
        lockNotifProc.running = true;
    }
    Process {
        id: lockNotifProc
        onExited: {
            var next = root.lockNotifPending;
            if (next !== "") { root.lockNotifPending = ""; Qt.callLater(root.lockNotifRun, next); }
        }
    }

    property bool notifOpen: false
    property string notifScreen: ""          // the screen whose popover owns the open Notification Center
    function notifToastRemove(id) {
        var i = notifIndex(notifToasts, id);
        if (i >= 0) notifToasts.remove(i);
        if (!root.notifOpen) root.notifClearReply(id);
        root.notifForget(id);
    }
    function notifDelete(id) {
        notifToastRemove(id);
        var i = notifIndex(notifHist, id);
        if (i >= 0) notifHist.remove(i);
        root.notifClearReply(id);
        var n = root.notifRefs[id];
        if (n) { try { n.dismiss(); } catch (e) {} delete root.notifRefs[id]; }
        if (typeof root.notifRefreshSummaries === "function") root.notifRefreshSummaries();
    }
    // Clear All: every card in Notification Center turns to dust (staggered), then the list is emptied
    signal notifDustAll()
    property bool notifClearing: false
    property var notifMergeFrom: ({})        // nid → {x, y, w} of its popup (ui coordinates) at the moment the panel opened
    property bool notifFlying: false          // cards are flying from the popups into the panel
    onNotifMergeFromChanged: { if (Object.keys(notifMergeFrom).length > 0) { notifFlying = true; flyEnd.restart(); } }
    Timer { id: flyEnd; interval: 900; onTriggered: root.notifFlying = false }
    onNotifOpenChanged: {
        root.notifClearReply();
        if (notifOpen) notifAppCounts = ({});
        if (!notifOpen) notifMergeFrom = ({});
        if (typeof root.notifRefreshSummaries === "function") root.notifRefreshSummaries();
    }
    function notifClearAnimated() {
        if (notifHist.count === 0) return;
        notifClearing = true;
        notifDustAll();
        notifClearLater.interval = 950 + Math.min(notifHist.count, 12) * 55;
        notifClearLater.restart();
    }
    Timer { id: notifClearLater; onTriggered: { root.notifClear(); root.notifClearing = false; } }
    function notifClear() {
        notifToasts.clear();
        for (var i = 0; i < notifHist.count; i++) {
            var n = root.notifRefs[notifHist.get(i).nid];
            if (n) { try { n.dismiss(); } catch (e) {} }
        }
        notifHist.clear();
        root.notifClearReply();
        root.notifRefs = ({});
        root.notifUnread = 0;
        root.notifAppCounts = ({});
        root.notifSummaries = ({});
        root.notifSummaryPending = ({});
        root.notifSuggestions = ({});
        root.notifTriageLevels = ({});
    }
    function notifActivate(id) {
        var n = root.notifRefs[id];
        if (n) {
            try {
                for (var i = 0; i < n.actions.length; i++)
                    if (n.actions[i].identifier === "default") { n.actions[i].invoke(); break; }
            } catch (e) {}
        }
        root.notifFocusApp(id);
        notifToastRemove(id);
    }
    function notifInvokeAction(id, actionId, removeToast) {
        var n = root.notifRefs[id], invoked = false;
        if (n && n.actions) {
            try {
                for (var i = 0; i < n.actions.length; i++) {
                    if (String(n.actions[i].identifier) === String(actionId)) {
                        n.actions[i].invoke();
                        invoked = true;
                        break;
                    }
                }
            } catch (e) {}
        }
        root.notifClearReply(id);
        if (removeToast !== false && (!n || n.resident !== true)) notifToastRemove(id);
        return invoked;
    }
    function notifSendReply(id, text, removeToast) {
        var trimmed = String(text || "").trim();
        if (trimmed === "") return false;
        var n = root.notifRefs[id], sent = false;
        if (n && n.hasInlineReply && typeof n.sendInlineReply === "function") {
            try { n.sendInlineReply(trimmed); sent = true; } catch (e) {}
        }
        root.notifClearReply(id);
        if (removeToast !== false && (!n || n.resident !== true)) notifToastRemove(id);
        return sent;
    }

    // ═════════════ WALLPAPER PICKER (CTRL + ALT + W) ═════════════
    //   hl.bind("CTRL + ALT + W", hl.dsp.exec_cmd("qs -c MacShell ipc call wallpapers toggle"))
    property string wallpaperDir: ""          // "" = ~/Pictures/Wallpapers
    property var wallpaperFavs: []            // favourite image paths, shown first
    property string wallpaperVideo: ""        // animated wallpaper (video) playing right now, "" = a still picture
    property string wpRestorePath: ""         // the picture the picker set last: put back at every start (awww does not keep it after a reboot)
    property var wpThumbs: ({})               // video path → cached thumbnail
    property var wpPreviews: ({})             // video path → small looping animated WebP (no video player in the shell)
    property string wallpaperCmd: ""          // "" = auto (awww / swww / hyprpaper); or your own command, {} = the image path
    property real wpBlur: 40                  // blur of the picker glass
    property bool wpOpen: false
    property bool wpEver: false              // the wallpaper picker window is created on use and unloaded after 12 s idle
    // Wallpaper picker frees its decoded thumbnails sooner than the other overlays: 12 s is enough to reopen and
    // saves the RAM of a large grid without re-decoding on every quick toggle.
    readonly property int wpUnloadMs: 12000
    Timer { id: wpHideT; interval: root.wpUnloadMs; onTriggered: if (!root.wpOpen) root.wpEver = false }
    onWpOpenChanged: {
        if (wpOpen) { wpHideT.stop(); wpQuery = ""; wpEver = true; }
        else if (wpEver) wpHideT.restart();
    }
    property string wpStatus: ""
    property var wpDirList: []                // images found in the folder
    property var wpFavOk: ({})                // favourites that still exist on disk
    property var wpFiles: []                  // favourites first, then the rest { path, name, fav }
    property string wpQuery: ""               // search filter
    readonly property var wpShown: {          // what the grid shows (wpFiles filtered by the search)
        var q = root.wpQuery.trim().toLowerCase(), f = root.wpFiles;
        if (q === "") return f;
        var out = [];
        for (var i = 0; i < f.length; i++) if (f[i].name.toLowerCase().indexOf(q) >= 0) out.push(f[i]);
        return out;
    }
    function wpResolveDir() {
        var d = (root.wallpaperDir || "").trim();
        if (d === "") d = "~/Pictures/Wallpapers";
        if (d.indexOf("~") === 0) d = Quickshell.env("HOME") + d.substring(1);
        while (d.length > 1 && d.charAt(d.length - 1) === "/") d = d.substring(0, d.length - 1);
        return d;
    }
    readonly property string wpDirEff: { void root.wallpaperDir; return root.wpResolveDir(); }
    function wpName(path) {
        var n = path.substring(path.lastIndexOf("/") + 1);
        var k = n.lastIndexOf(".");
        return k > 0 ? n.substring(0, k) : n;
    }
    function wpRebuild() {
        var favs = root.wallpaperFavs || [], inDir = {}, seen = {}, out = [], i;
        for (i = 0; i < root.wpDirList.length; i++) inDir[root.wpDirList[i]] = true;
        for (i = 0; i < favs.length; i++) {
            if (!(inDir[favs[i]] || root.wpFavOk[favs[i]]) || seen[favs[i]]) continue;
            seen[favs[i]] = true;
            out.push({ path: favs[i], name: root.wpName(favs[i]), fav: true, video: root.wpIsVideo(favs[i]), thumb: root.wpThumbs[favs[i]] || "", preview: root.wpPreviews[favs[i]] || "" });
        }
        for (i = 0; i < root.wpDirList.length; i++) {
            var f = root.wpDirList[i];
            if (seen[f]) continue;
            out.push({ path: f, name: root.wpName(f), fav: false, video: root.wpIsVideo(f), thumb: root.wpThumbs[f] || "", preview: root.wpPreviews[f] || "" });
        }
        root.wpFiles = out;
    }
    function wpParse(text) {
        var lines = text.split("\n"), dir = [], ok = {}, th = {}, pv = {};
        for (var i = 0; i < lines.length; i++) {
            var l = lines[i];
            if (l.indexOf("A:") === 0) dir.push(l.substring(2));
            else if (l.indexOf("T:") === 0) { var k = l.indexOf("\t"); if (k > 2) th[l.substring(2, k)] = l.substring(k + 1); }
            else if (l.indexOf("P:") === 0) { var k2 = l.indexOf("\t"); if (k2 > 2) pv[l.substring(2, k2)] = l.substring(k2 + 1); }
            else if (l.indexOf("F:") === 0) ok[l.substring(2)] = true;
        }
        root.wpThumbs = th;
        root.wpPreviews = pv;
        root.wpDirList = dir;
        root.wpFavOk = ok;
        root.wpRebuild();

        // Return the file list immediately; build missing video thumbnails in a separate process.
        var videos = [];
        for (var j = 0; j < dir.length; j++) if (root.wpIsVideo(dir[j])) videos.push(dir[j]);
        if (videos.length && !wpThumbBuild.running) {
            var script = [
                'tc="$HOME/.cache/macshell/thumbs"; mkdir -p "$tc"; sw="$HOME/.config/hypr-macshell/scripts/macshell-setwall.sh"; pq=""',
                'for v do',
                '  t="$tc/$(printf "%s:%s" "$v" "$(stat -c %Y "$v" 2>/dev/null)" | md5sum | cut -c1-16).jpg"',
                '  if [ ! -s "$t" ]; then ffmpeg -loglevel error -y -ss 1 -i "$v" -frames:v 1 -vf "scale=360:-2" "$t" </dev/null >/dev/null 2>&1; fi',
                '  [ -s "$t" ] && printf "T:%s\\t%s\\n" "$v" "$t"',
                '  w="${t%.jpg}.webp"; [ -s "$w" ] || pq="$pq$v' + "\n" + '"',
                'done',
                // the still frames for the glass: at most two ffmpeg --prepare jobs at a time, not one per video at once (PERF-013)
                'if [ -n "$pq" ] && [ -x "$sw" ]; then printf "%s" "$pq" | setsid nice -n 15 xargs -d "\\n" -P 2 -n 1 "$sw" --prepare >/dev/null 2>&1 & fi'
            ].join("\n");
            wpThumbBuild.command = ["sh", "-c", script, "sh"].concat(videos);
            wpThumbBuild.running = true;
        }
    }
    function wpMergeThumbs(text) {
        var th = Object.assign({}, root.wpThumbs || {}), lines = text.split("\n");
        for (var i = 0; i < lines.length; i++) {
            if (lines[i].indexOf("T:") !== 0) continue;
            var k = lines[i].indexOf("\t");
            if (k > 2) th[lines[i].substring(2, k)] = lines[i].substring(k + 1);
        }
        root.wpThumbs = th;
        root.wpRebuild();
    }
    function wpRefresh() {
        if (wpScan.running) return;
        var script = [
            'd="$1"; mk="$2"; shift 2',
            '[ "$mk" = "1" ] && [ ! -d "$d" ] && mkdir -p "$d" 2>/dev/null',
            'if [ -d "$d" ]; then find -L "$d" -maxdepth 3 -type f 2>/dev/null | grep -iE "[.](jpe?g|png|webp|bmp|gif|mp4|webm|mkv|mov|m4v)$" | sort -V | sed "s/^/A:/"; fi',
            'for f in "$@"; do [ -f "$f" ] && echo "F:$f"; done',
            'exit 0'
        ].join("\n");
        wpScan.command = ["sh", "-c", script, "sh", root.wpDirEff, (root.wallpaperDir || "").trim() === "" ? "1" : "0"].concat(root.wallpaperFavs || []);
        wpScan.running = true;
    }
    function wpSetDir(d) {
        root.wallpaperDir = (d || "").trim();
        root.wpStatus = "";
        root.wpRefresh();
    }
    function wpToggleFav(path) {
        var f = (root.wallpaperFavs || []).slice(), i = f.indexOf(path);
        if (i >= 0) f.splice(i, 1); else f.push(path);
        root.wallpaperFavs = f;
        root.wpRebuild();
    }
    function wpIsVideo(p) { return /[.](mp4|webm|mkv|mov|m4v)$/i.test(p || ""); }
    readonly property string setwallScript: Quickshell.env("HOME") + "/.config/hypr-macshell/scripts/macshell-setwall.sh"
    // ── light / dark wallpaper pairs (macOS "Automatic / Light / Dark / Dynamic") ──
    property string wallpaperAppearance: "auto"     // auto (follows Dark Mode) | light | dark | dynamic (time of day)
    property string wpPairLight: ""
    property string wpPairDark: ""
    readonly property bool wpHasPair: wpPairLight !== "" && wpPairDark !== ""
    // "<name>-Light.ext" ↔ "<name>-Dark.ext" in the same folder (from the folder scan)
    function wpPairOf(path) {
        var m = /^(.*[-_ ])(light|dark)(\.[a-z0-9]+)$/i.exec(path || "");
        if (!m) return null;
        var other = m[2].toLowerCase() === "light" ? "Dark" : "Light", list = root.wpDirList, cand = null;
        for (var i = 0; i < list.length; i++) {
            var mm = /^(.*[-_ ])(light|dark)(\.[a-z0-9]+)$/i.exec(list[i]);
            if (mm && mm[1] === m[1] && mm[2].toLowerCase() === other.toLowerCase()) { cand = list[i]; break; }
        }
        if (!cand) return null;
        return m[2].toLowerCase() === "light" ? { light: path, dark: cand } : { light: cand, dark: path };
    }
    function hhmmToMin(t) { var m = /T(\d+):(\d+)/.exec(t || ""); return m ? parseInt(m[1]) * 60 + parseInt(m[2]) : -1; }
    // Sets a picture as the real desktop wallpaper: awww first (its daemon is started if needed), then the other daemons.
    // $1 = image path. Also stops a running animated wallpaper (mpvpaper) so it does not stay on top of the picture.
    // Clear the watched state before stopping mpvpaper; otherwise the live-wallpaper supervisor respawns it.
    readonly property string stopVideoScript: [
        'state="$HOME/.config/macshell/wallpaper-video"',
        'rm -f "$state" "$HOME/.config/macshell/wallpaper-video-play" "$HOME/.config/macshell/wallpaper-video-glass"',
        'supfile="$HOME/.cache/macshell/wallsup.pid"',
        'if [ -f "$supfile" ]; then g=$(cat "$supfile" 2>/dev/null); case "$g" in ""|*[!0-9]*) ;; *) kill -TERM -- "-$g" 2>/dev/null ;; esac; rm -f "$supfile"; fi',
        'pkill -CONT -x mpvpaper >/dev/null 2>&1',
        'pkill -TERM -x mpvpaper >/dev/null 2>&1',
        'for i in 1 2 3 4 5; do pgrep -x mpvpaper >/dev/null || break; sleep 0.1; done',
        'pkill -KILL -x mpvpaper >/dev/null 2>&1'
    ].join("\n")
    readonly property string awwwScript: [
        'p="$1"',
        root.stopVideoScript,
        'if command -v awww >/dev/null 2>&1; then',
        '  if ! awww query >/dev/null 2>&1; then',
        '    if command -v awww-daemon >/dev/null 2>&1; then setsid awww-daemon >/dev/null 2>&1 & fi',
        '    for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do awww query >/dev/null 2>&1 && break; sleep 0.3; done',
        '  fi',
        '  if awww img "$p" --transition-type fade --transition-duration 0.7; then echo "applied with: awww"; exit 0; fi',
        'fi',
        'if command -v swww >/dev/null 2>&1 && swww query >/dev/null 2>&1 && swww img "$p" --transition-type fade --transition-duration 0.7; then echo "applied with: swww"; exit 0; fi',
        'if command -v noctalia >/dev/null 2>&1 && noctalia msg wallpaper-set "$p" >/dev/null 2>&1; then echo "applied with: noctalia"; exit 0; fi',
        'if pgrep -x hyprpaper >/dev/null 2>&1; then',
        '  if hyprctl hyprpaper wallpaper ",$p" >/dev/null 2>&1 || { hyprctl hyprpaper preload "$p" >/dev/null 2>&1; hyprctl hyprpaper wallpaper ",$p" >/dev/null 2>&1; }; then echo "applied with: hyprpaper"; exit 0; fi',
        'fi',
        'if pgrep -f noctalia-shell >/dev/null 2>&1 && qs -c noctalia-shell ipc call wallpaper set "$p" "" >/dev/null 2>&1; then echo "applied with: noctalia-shell (qs ipc)"; exit 0; fi',
        'if pgrep -x swaybg >/dev/null 2>&1; then pkill -x swaybg; setsid swaybg -i "$p" -m fill >/dev/null 2>&1 & echo "applied with: swaybg"; exit 0; fi',
        'echo "no wallpaper daemon accepted the image (tried awww, swww, noctalia, hyprpaper, noctalia-shell, swaybg)" >&2',
        'notify-send "Wallpaper" "Could not set it: install awww (and start awww-daemon), or set wallpaperCmd in settings.json." 2>/dev/null',
        'exit 1'
    ].join("\n")
    property string wpAppliedPair: ""
    function wpApplyAppearance() {
        if (!wpHasPair) return;
        var mode = wallpaperAppearance === "auto" ? (darkMode ? "dark" : "light") : wallpaperAppearance;
        var rise = 390, set_ = 1110;
        try {
            var wx = root.hub && root.hub.widgets ? root.hub.widgets.weather : null;
            if (wx && wx.daily && wx.daily.sunrise) { var a = hhmmToMin(wx.daily.sunrise[0]), b2 = hhmmToMin(wx.daily.sunset[0]); if (a > 0) rise = a; if (b2 > 0) set_ = b2; }
        } catch (e) {}
        if (mode === "dynamic") { var d = new Date(), n = d.getHours() * 60 + d.getMinutes(); mode = (n >= rise && n < set_) ? "light" : "dark"; }
        var p = mode === "dark" ? wpPairDark : wpPairLight;
        if (p === "") return;
        root.wallpaperVideo = "";
        root.wallpaperPath = p;
        try { if (root.hub && root.hub.dock) root.hub.dock.wallpaperPath = p; } catch (e) {}
        if (p === root.wpAppliedPair) return;                         // already on screen
        root.wpAppliedPair = p;
        root.wpRun(["sh", "-c", root.awwwScript, "sh", p]);  // the real desktop wallpaper, through awww
    }
    onWallpaperAppearanceChanged: wpApplyAppearance()
    onDarkModeChanged: if (wallpaperAppearance === "auto") wpApplyAppearance()
    Timer { interval: 60000; repeat: true; running: root.wpHasPair && root.wallpaperAppearance === "dynamic" && !root.gaming; onTriggered: root.wpApplyAppearance() }
    // at start: scan the folder, then pick up a pair for the wallpaper already in use
    Timer { interval: 1500; running: true; onTriggered: root.wpRefresh() }
    onWpDirListChanged: {
        if (wpHasPair) return;
        var p = wpPairOf(wallpaperPath);
        if (p) { wpPairLight = p.light; wpPairDark = p.dark; wpApplyAppearance(); }
    }
    Timer { interval: 2500; running: true; onTriggered: root.wpApplyAppearance() }

    function wpApply(path) {
        var pair = wpPairOf(path);
        if (pair) { wpPairLight = pair.light; wpPairDark = pair.dark; root.wpAppliedPair = ""; wpApplyAppearance(); return; }
        wpPairLight = ""; wpPairDark = ""; root.wpAppliedPair = "";
        // animated wallpapers go through macshell-setwall.sh (mpvpaper for videos); pictures are always set with awww below
        if (root.wpIsVideo(path)) {
            root.wallpaperVideo = path;
            setwallProc.command = [root.setwallScript, path];
            setwallProc.running = true;
            return;
        }
        root.wallpaperVideo = "";
        // one wallpaper per Space: the picture belongs to the workspace in front; the all-Spaces picture stays as it is
        if (!root.wallpaperAllSpaces && root.focusedWsId > 0 && root.focusPrevWallpaper === "")
            root.wallpaperSpaces = root.withSpaceWallpaper(root.wallpaperSpaces, root.focusedWsId, path);
        else root.wpRestorePath = path;
        root.wpShow(path);
    }
    function wpShow(path) {
        root.wallpaperPath = path;                                            // the glass refracts the new image straight away
        try { if (root.hub && root.hub.dock) root.hub.dock.wallpaperPath = path; } catch (e) {}
        var cmd = (root.wallpaperCmd || "").trim();
        var script = cmd !== "" ? root.stopVideoScript + "\n" + cmd.split("{}").join('"$1"') : root.awwwScript;
        root.wpRun(["sh", "-c", script, "sh", path]);
    }

    // ── Wallpaper per Space (Settings › Wallpaper › "Show on all Spaces" off) ──
    // A picture picked while a workspace is in front belongs to that workspace; switching workspaces fades (awww, 0.7 s)
    // to its picture, workspaces without one show the all-Spaces picture (wpRestorePath). Only one picture is decoded at
    // a time: the glass follows wallpaperPath like any other change, nothing is preloaded per Space. Pictures only:
    // animated wallpapers, light/dark pairs and a Focus wallpaper stay on every Space.
    // With several monitors the focused workspace decides (awww sets one picture on every output).
    property bool wallpaperAllSpaces: true
    property var wallpaperSpaces: ({})        // workspace id → picture
    readonly property int focusedWsId: Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : 0
    readonly property bool spacesActive: !wallpaperAllSpaces && !wpHasPair && wallpaperVideo === "" && focusPrevWallpaper === ""
    function spaceWallpaper(map, id, fallback) {
        var p = map ? map[String(id)] : undefined;
        return (typeof p === "string" && p !== "") ? p : (fallback || "");
    }
    function withSpaceWallpaper(map, id, path) {
        var m = {};
        for (var k in map) if (k !== String(id)) m[k] = map[k];
        if (path) m[String(id)] = path;
        return m;
    }
    // the Spaces the Settings row lists: the open workspaces plus every one that has its own picture (Hyprland drops
    // empty workspaces, their pictures must stay reachable)
    function spaceIds(ws, map) {
        var ids = (ws || []).slice();
        for (var k in map) { var n = parseInt(k); if (n > 0 && ids.indexOf(n) < 0) ids.push(n); }
        return ids.sort(function (a, b) { return a - b; });
    }
    function wpShowSpace() {
        if (!spacesActive || focusedWsId <= 0) return;
        if (wpApplyProc.running) { spaceWallT.restart(); return; }       // a fade is still being handed to awww: the newest Space wins
        var p = spaceWallpaper(wallpaperSpaces, focusedWsId, wpRestorePath);
        if (p !== "" && p !== wallpaperPath) wpShow(p);
    }
    // quick workspace flicks only fade to where they stop
    Timer { id: spaceWallT; interval: 120; onTriggered: root.wpShowSpace() }
    onFocusedWsIdChanged: if (spacesActive) spaceWallT.restart()
    onWallpaperAllSpacesChanged: {
        if (!settingsReady) return;                                       // loading the settings is no change
        if (!wallpaperAllSpaces) {
            if (wpRestorePath === "") wpRestorePath = wallpaperPath;          // Spaces without their own picture keep today's
            spaceWallT.restart();
        } else if (!wpHasPair && wallpaperVideo === "" && focusPrevWallpaper === "" && wpRestorePath !== "" && wpRestorePath !== wallpaperPath) {
            wpShow(wpRestorePath);
        }
    }
    // Wallpaper that survives a reboot: awww / mpvpaper start empty at login, so the shell puts the last choice back.
    // A picture is skipped when awww already shows it; light/dark pairs are handled by wpApplyAppearance.
    function wpRestore() {
        if (wpHasPair) return;
        if (wallpaperVideo !== "") {
            setwallProc.command = ["sh", "-c", '[ -x "$1" ] && exec "$1" "$2"', "sh", setwallScript, wallpaperVideo];
            setwallProc.running = true;
            return;
        }
        var p = spacesActive ? spaceWallpaper(wallpaperSpaces, focusedWsId, wpRestorePath) : wpRestorePath;
        if (p === "") return;
        if (spacesActive && p !== wallpaperPath) {                       // the glass shows the Space it starts on
            wallpaperPath = p;
            try { if (root.hub && root.hub.dock) root.hub.dock.wallpaperPath = p; } catch (e) {}
        }
        var cmd = (wallpaperCmd || "").trim();
        var script = cmd !== "" ? '[ -f "$1" ] || exit 0\n' + root.stopVideoScript + "\n" + cmd.split("{}").join('"$1"')
                                : '[ -f "$1" ] || exit 0\nif command -v awww >/dev/null 2>&1 && awww query 2>/dev/null | grep -qF -- "$1"; then exit 0; fi\n' + root.awwwScript;
        root.wpRun(["sh", "-c", script, "sh", p]);
    }
    Timer { interval: 3500; running: true; onTriggered: root.wpRestore() }
    Process {
        id: setwallProc
        stdout: StdioCollector {
            onStreamFinished: {
                var l = text.trim().split("\n"), still = (l[l.length - 1] || "").trim();
                if (still === "") return;
                root.wallpaperPath = still;
                try { if (root.hub && root.hub.dock) root.hub.dock.wallpaperPath = still; } catch (e) {}
                // the video's still frame just changed: re-probe now so the accent does not wait for the 30 s tick
                root.wallpaperSampleForce = true; wallpaperColorTimer.restart();
                if (root.hub && root.hub.refreshWallpaper) root.hub.refreshWallpaper();
            }
        }
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") console.log("[wallpaper] error:", text.trim()) }
    }
    // One wallpaper apply at a time: a command that arrives while one runs waits in wpApplyPending (the newest wins) and
    // starts when that one exits. Setting command/running on a running Process dropped the new wallpaper (BUG-005).
    property var wpApplyPending: null
    function wpRun(cmd) {
        if (wpApplyProc.running) { wpApplyPending = cmd; return; }
        wpApplyProc.command = cmd;
        wpApplyProc.running = true;
    }
    Process {
        id: wpApplyProc
        onExited: {
            var next = root.wpApplyPending;
            if (next) { root.wpApplyPending = null; Qt.callLater(root.wpRun, next); return; }
            root.wallpaperSampleForce = true; wallpaperColorTimer.restart(); if (root.hub && root.hub.refreshWallpaper) root.hub.refreshWallpaper();
        }
        stdout: StdioCollector { onStreamFinished: if (text.trim() !== "") console.log("[wallpaper]", text.trim()) }
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") console.log("[wallpaper] error:", text.trim()) }
    }
    function wpToggle() {
        root.wpOpen = !root.wpOpen;
        if (root.wpOpen) root.wpRefresh();
    }
    function wpPickFolder() {
        var script = [
            'd="$1"; [ -d "$d" ] || d="$HOME"',
            'if command -v zenity >/dev/null 2>&1; then zenity --file-selection --directory --filename="$d/" --title="Wallpaper folder" 2>/dev/null',
            'elif command -v kdialog >/dev/null 2>&1; then kdialog --getexistingdirectory "$d" 2>/dev/null',
            'elif command -v yad >/dev/null 2>&1; then yad --file --directory --filename="$d/" 2>/dev/null',
            'else echo "!nopicker"; fi',
            'exit 0'
        ].join("\n");
        wpPick.command = ["sh", "-c", script, "sh", root.wpDirEff];
        root.wpOpen = false;                       // the overlay would sit on top of the dialog, so hide it meanwhile
        wpPick.running = true;
    }
    Process { id: wpScan; stdout: StdioCollector { onStreamFinished: root.wpParse(text) } }
    Process { id: wpThumbBuild; stdout: StdioCollector { onStreamFinished: root.wpMergeThumbs(text) } }
    Process {
        id: wpPick
        stdout: StdioCollector {
            onStreamFinished: {
                var r = text.trim();
                if (r === "!nopicker") root.wpStatus = I18n.tr("No folder dialog found (install zenity or kdialog) - type the path instead.");
                else if (r !== "") root.wpSetDir(r);
                root.wpOpen = true;
                root.wpRefresh();
            }
        }
    }
    onWallpaperFavsChanged: if (wpOpen) wpRebuild()
    IpcHandler {
        target: "wallpapers"
        function toggle(): void { root.wpToggle(); }
        // qs -c MacShell ipc call wallpapers appearance auto|light|dark|dynamic
        function set(path: string): void { root.wpApply(path); }
        function appearance(mode: string): void { if (["auto", "light", "dark", "dynamic"].indexOf(mode) >= 0) root.wallpaperAppearance = mode; }
        function open(): void { if (!root.wpOpen) root.wpToggle(); }
        function close(): void { root.wpOpen = false; }
    }

    // ═════════════ WORKSPACES (centre of the bar) ═════════════
    function hlWorkspace(sel) {      // Hyprland 0.55+ (Lua) workspace switch; the selector is a quoted Lua string (BUG-030)
        Quickshell.execDetached(["hyprctl", "dispatch", "hl.dsp.focus({ workspace = " + MenuBar.luaString(sel) + " })"]);
    }
    // The counter shows the workspaces Hyprland really has (0.55+ creates and destroys them on demand), nothing more.
    // Set wsMin above 0 only if you want workspaces 1..wsMin to be shown even when they do not exist.
    // Quickshell's Hyprland module keeps Hyprland.workspaces current from the workspace events itself (PERF-016: no second
    // j/workspaces request per event from here).
    property int wsMin: 0
    readonly property var wsIds: {
        var ids = [], vals = Hyprland.workspaces.values;
        for (var i = 1; i <= root.wsMin; i++) ids.push(i);
        for (var j = 0; j < vals.length; j++) {
            var id = vals[j].id;
            if (id > 0 && ids.indexOf(id) < 0) ids.push(id);
        }
        var fw = Hyprland.focusedWorkspace;
        if (fw && fw.id > 0 && ids.indexOf(fw.id) < 0) ids.push(fw.id);
        if (ids.length === 0) ids.push(1);                    // never an empty counter
        ids.sort(function (a, b) { return a - b; });
        return ids;
    }
    function wsOccupied(id) {
        var vals = Hyprland.workspaces.values;
        for (var i = 0; i < vals.length; i++) if (vals[i].id === id) return (vals[i].toplevels ? vals[i].toplevels.values.length : 0) > 0;
        return false;
    }

    // ═════════════ WINDOW SWITCHER (ALT + TAB) ═════════════
    // Hyprland binds (put these in hyprland.conf, and remove any existing ALT+TAB bind):
    //   bind   = ALT, TAB, exec, qs -c MacShell ipc call switcher next
    //   bind   = ALT SHIFT, TAB, exec, qs -c MacShell ipc call switcher prev
    //   bindrt = ALT, Alt_L, exec, qs -c MacShell ipc call switcher commit     # optional safety net: switch on ALT release
    // (use the same `qs ...` prefix you use for the Spotlight bind). Hold ALT, tap TAB to cycle, release ALT to switch.
    // Layer namespace: "macswitch" (only needed for a blur layerrule if you are NOT using the Liquid Glass style).
    property real switcherBlur: 15           // blur of the switcher glass (smooth Gaussian; less than Spotlight / notifications)
    property string switcherStyle: "glass"   // glass (Liquid Glass) | frosted | opaque — Settings → Desktop & Dock
    readonly property bool debugLog: !!Quickshell.env("MACSHELL_DEBUG")     // MACSHELL_DEBUG=1: verbose diagnostics (BUG-034)
    property bool swOpen: false
    property bool swEver: false              // the window switcher window is created on use and unloaded after 30 s idle
    Timer { id: swHideT; interval: root.overlayUnloadMs; onTriggered: if (!root.swOpen) root.swEver = false }
    onSwOpenChanged: {
        if (swOpen) { swHideT.stop(); swEver = true; }
        else if (swEver) swHideT.restart();
    }
    property var swWindows: []               // open windows, most recently focused first
    property int swIndex: 0
    property var swMru: []                   // recently focused toplevels, newest first
    function swTrack() {
        var t = root.activeTl;
        if (!t) return;
        var a = [t];
        for (var i = 0; i < root.swMru.length && a.length < 60; i++) if (root.swMru[i] !== t) a.push(root.swMru[i]);
        root.swMru = a;
    }
    function swIcon(a) {
        if (a.icon) return root.iconSrc(a.icon);
        if (!a.appId) return root.iconSrc("");
        var p = Quickshell.iconPath(a.appId, true);
        if (p === "") p = Quickshell.iconPath(a.appId.toLowerCase(), true);
        return p !== "" ? p : root.iconSrc("");
    }
    function swBuild() {
        var vals = ToplevelManager.toplevels.values, all = [];
        for (var i = 0; i < vals.length; i++) all.push(vals[i]);
        var order = [];
        if (root.activeTl && all.indexOf(root.activeTl) >= 0) order.push(root.activeTl);
        for (var m = 0; m < root.swMru.length; m++) if (all.indexOf(root.swMru[m]) >= 0 && order.indexOf(root.swMru[m]) < 0) order.push(root.swMru[m]);
        for (var j = 0; j < all.length; j++) if (order.indexOf(all[j]) < 0) order.push(all[j]);
        var windows = [];
        for (var k = 0; k < order.length; k++) {
            var t = order[k], id = t.appId || "";
            // MacShell's own windows share an app ID but use different icons.
            if (id === "org.quickshell") id = t.title === "Clock" ? "macshell-clock"
                                             : (t.title === "App Store" ? "macshell-appstore"
                                             : (t.title === "macshell Settings" ? "systemsettings" : id));
            var e = root.lookup(id);
            windows.push({ appId: id, name: e ? e.name : (id || I18n.tr("Window")),
                           icon: id === "systemsettings" ? "preferences-system" : (id === "org.quickshell" ? root.logoPath : (e ? e.icon : "")), win: t });
        }
        return windows;
    }
    function swNext(dir) {
        if (!root.swOpen) {
            var windows = root.swBuild();
            if (windows.length === 0) return;
            root.swWindows = windows;
            root.swIndex = 0;                // First Tab selects the previous window.
            root.swOpen = true;
        }
        var n = root.swWindows.length;
        root.swIndex = (root.swIndex + (dir >= 0 ? 1 : n - 1)) % n;
    }
    // The switcher layer holds EXCLUSIVE keyboard focus while open, and Hyprland can refuse to focus / switch
    // workspace while an exclusive layer is up. So: close the layer first, then dispatch a moment later.
    property var swPending: null
    // Pure: builds the Hyprland Lua focus expression from untrusted window data, "" when nothing safe to focus.
    function buildFocusLua(t) {
        var ws = Math.floor(Number(t.ws));
        var addr = String(t.addr || "");
        if (/^[0-9a-fA-F]+$/.test(addr)) addr = "0x" + addr;
        if (!/^0x[0-9a-fA-F]+$/.test(addr)) addr = "";
        // class is matched as an exact regex literal: escape RE2 metacharacters, then escape for a Lua "..." string
        var cls = String(t.cls || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
            .replace(/[\\"\x00-\x1f\x7f]/g, function (c) { return c === "\\" || c === "\"" ? "\\" + c : "\\" + ("00" + c.charCodeAt(0)).slice(-3); });
        if (addr === "" && cls === "") return "";
        var lua = "";
        if (ws > 0) lua += "hl.dispatch(hl.dsp.focus({ workspace = \"" + ws + "\" })); ";
        lua += "hl.dispatch(hl.dsp.focus({ window = \"" + (addr !== "" ? "address:" + addr : "class:^(" + cls + ")$") + "\" })); ";
        lua += "hl.dispatch(hl.dsp.window.bring_to_top())";
        return lua;
    }
    Timer {
        id: swFocusTimer
        interval: 60
        onTriggered: {
            var t = root.swPending;
            root.swPending = null;
            if (!t) return;
            if ("win" in t) {
                if (t.win && ToplevelManager.toplevels.values.indexOf(t.win) >= 0) t.win.activate();
                return;
            }
            // Hyprland 0.55+ is Lua: `hyprctl dispatch` takes a Lua expression, the old "focuswindow ..." strings fail.
            var lua = root.buildFocusLua(t);
            if (lua === "") return;
            if (root.debugLog) console.log("[switcher] hyprctl eval '" + lua + "'");
            Quickshell.execDetached(["hyprctl", "eval", lua]);
        }
    }
    function swCommit() {
        if (!root.swOpen) return;
        var target = root.swWindows[root.swIndex];
        root.swOpen = false;
        if (!target || !target.win || ToplevelManager.toplevels.values.indexOf(target.win) < 0) return;
        // Class and title can both be identical for two windows.
        var hit = Hyprland.toplevels.values.find(t => t.wayland === target.win);
        if (hit && hit.address) {
            var ws = 0;
            var addr = "" + hit.address;
            if (addr.indexOf("0x") !== 0) addr = "0x" + addr;
            var w = hit.workspace;
            if (w && w.id > 0) ws = w.id;
            else if (hit.lastIpcObject && hit.lastIpcObject.workspace && hit.lastIpcObject.workspace.id > 0) ws = hit.lastIpcObject.workspace.id;
            root.swPending = { addr: addr, ws: ws };
        } else {
            root.swPending = { win: target.win };
        }
        swFocusTimer.restart();
    }
    function swCancel() { root.swOpen = false; }
    IpcHandler {
        target: "switcher"
        function next(): void { root.swNext(1); }
        function prev(): void { root.swNext(-1); }
        function commit(): void { root.swCommit(); }
        function cancel(): void { root.swCancel(); }
    }

    Variants {
        model: (root.settingsReady && root.barLayerNeeded) ? Quickshell.screens : []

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
            readonly property bool fillOn: root.barFillOpacity > 0.001 && win.barShown
            readonly property bool separateStrut: !!(root.hub && root.hub.dock && root.hub.dock.isVertical)
            anchors { left: true; right: true; top: true }
            implicitHeight: fillOn ? root.barH : 1
            color: "transparent"
            exclusionMode: separateStrut ? ExclusionMode.Ignore : ExclusionMode.Normal
            exclusiveZone: (!separateStrut && root.barEnabled && !win.barAutoHidden) ? root.barH : 0
            mask: Region { }

            WlrLayershell.namespace: "macbarbg"
            // Top, not Bottom: on Bottom it sat under the windows, so it only ever blurred the wallpaper — over a
            // window there was nothing behind it to blur. It is declared before the bar itself, so it stacks under it.
            WlrLayershell.layer: WlrLayer.Top
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

            Rectangle {
                anchors.fill: parent
                color: !barBgWin.fillOn ? "transparent" : Qt.rgba(0.10, 0.10, 0.11, root.barFillOpacity)
            }
        }
        // Dedicated top exclusive-zone strut only while a vertical Left/Right Dock reserves an edge,
        // so `barBgWin` and `win` can use ExclusionMode.Ignore and still span 100% of the monitor width.
        PanelWindow {
            id: barStrut
            screen: perScreen.modelData
            visible: barBgWin.separateStrut && root.barEnabled && !win.barAutoHidden
            anchors { top: true }
            implicitWidth: 1
            implicitHeight: 1
            color: "transparent"
            exclusionMode: ExclusionMode.Normal
            exclusiveZone: (barBgWin.separateStrut && root.barEnabled && !win.barAutoHidden) ? root.barH : 0
            mask: Region { }
            WlrLayershell.namespace: "macbarstrut"
            WlrLayershell.layer: WlrLayer.Top
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
        }

        PanelWindow {
            id: win
            property var modelData: perScreen.modelData
            screen: perScreen.modelData

            readonly property bool barAutoHidden: root.barEnabled && MenuBar.shouldAutoHideBar(root.barAutoHide, root.screenFullscreen[perScreen.modelData.name] === true)
            property bool barEdgeHover: false
            readonly property bool barShown: root.barEnabled && (!barAutoHidden || barEdgeHover || ui.pop !== "" || ui.anyVisible)
            Timer {
                id: barAutoHideT
                interval: 380
                onTriggered: if (!barRevealEdge.hovered && !barHover.hovered && ui.pop === "") win.barEdgeHover = false
            }

            readonly property int screenH: Math.max(root.barH, Math.round(win.modelData && win.modelData.height > 0 ? win.modelData.height : (root.barH + root.popRoom)))

            anchors { left: true; right: true; top: true }
            // While a menu/popover is open the layer spans the whole monitor so a click below the popup (down to the bottom
            // edge) reaches the click-away MouseArea and input mask. Closed it is exactly the bar strip again (no permanent
            // fullscreen surface/buffer). MenuBar.dismissSurfaceHeight keeps that geometry in one testable place.
            readonly property int wantH: MenuBar.dismissSurfaceHeight(screenH, root.barH, root.popRoom, ui.modalOpen, ui.toastsShown,
                ui.tipShown ? (root.barH + 40) : (barFeather.visible ? (root.barH + 14) : root.barH))
            color: "transparent"
            // Hyprland sizes a layer to a new set_size with the very commit that carries it, and that commit still holds the old
            // buffer, which it stretches over the new box for a frame (the grey bar on the first toast). A commit without layer
            // state takes the buffer's own size. So the buffer changes first (the Qt window is resized, no set_size yet) and
            // set_size follows once the layer already has that size: nothing is stretched or hidden. A shrink waits two presented
            // frames; a grow sends set_size with the frame after the first big one (every older small frame is swapped by then),
            // because until set_size arrives any layer-state commit (the bar taking the keyboard) makes Hyprland re-arrange the
            // layer to the old 28 px size for a frame (E2E-BUG-004).
            property int layerH: root.barH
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
            // (E2E-BUG-004). Any size other than wantH outside the lag is undone at once, before a frame with it is rendered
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
            // the same spot was lost (E2E-BUG-003). Once the shrink has been committed the cursor is moved onto its own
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
                                          || (root.notifReplyNid >= 0 && root.notifReplyScreen === perScreen.modelData.name && ui.pop === "notif")
                                          || (ui.kbGrab && ui.pop !== ""))
                                         ? WlrKeyboardFocus.Exclusive
                                         : ((ui.pop !== "" && ui.pop !== "spot")
                                            || (root.notifReplyNid >= 0 && root.notifReplyScreen === perScreen.modelData.name && ui.toastScreen && ui.toastsShown && !root.notifOpen))
                                            ? WlrKeyboardFocus.OnDemand : WlrKeyboardFocus.None

            mask: Region { item: maskItem; Region { item: toastMask } }

            Item {
                id: ui
                anchors.fill: parent
                transform: Translate { y: -root.barH * root.mcSlide }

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
                    var _menuRevision = dbusMenuTick;
                    return root.allMenuSearchPool();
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
                    root.ccEditing = ccEdit;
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
                Timer { interval: 1500; repeat: true; running: ui.pop === "vol"; onTriggered: root.audioTick++ }
                // Hyprland.focusedMonitor is null for a moment on hotplug / startup: fall back to the primary screen
                // instead of leaving every screen false (which would kill IPC toasts and popovers).
                readonly property bool toastScreen: Quickshell.screens.length === 1
                    || (Hyprland.focusedMonitor !== null ? Hyprland.focusedMonitor.name === win.modelData.name
                        : (Quickshell.screens.length > 0 && Quickshell.screens[0].name === win.modelData.name))
                // the Control Center IPC: the focused screen opens it
                Connections {
                    target: root
                    function onCcRequest(open) {
                        if (!ui.toastScreen || !root.ccEnabled) return;
                        ui.pop = (open && ui.pop !== "cc") ? "cc" : "";
                    }
                    function onTxRequest() {
                        if (!ui.toastScreen || !root.txEnabled) return;
                        if (ui.pop === "transcribe") ui.pop = "";
                        else ui.openPop("transcribe", ui.width - 200);
                    }
                }
                readonly property bool toastsShown: toastScreen && notifToasts.count > 0
                // notifications arriving with no panel open: measure what's behind the banners
                onToastsShownChanged: if (toastsShown && pop === "") root.measureTone(win.modelData.x + ui.width - 374, win.modelData.y + root.barH + 8, 364, 90)

                function openTray(item, x) {
                    if (!item || !item.hasMenu) return;
                    if (pop === "tray" && trayItem === item) { pop = ""; return; }
                    trayStack = [];
                    trayItem = item;
                    menuX = x; trayX = x;
                    pop = "tray";
                }

                function wifiPick(n) {
                    if (n.inUse) { root.disconnectWifi(); return; }
                    if (root.wifiBusy !== "") return;
                    if (n.secure && !n.saved) { wifiPrompt = (wifiPrompt === n.ssid) ? "" : n.ssid; return; }
                    wifiPrompt = "";
                    root.connectWifi(n.ssid, "");
                }
                function wifiSubmit(ssid, pw) {
                    if (pw === "") return;
                    wifiPrompt = "";
                    root.connectWifi(ssid, pw);
                }
                Timer {
                    interval: 4000; repeat: true
                    running: (ui.pop === "wifi" || (ui.pop === "cc" && ui.ccPage === "wifi")) && ui.wifiPrompt === ""     // paused while typing so the list doesn't rebuild under the cursor
                    onTriggered: root.scanWifi()
                }
                Timer {
                    interval: 4000; repeat: true
                    running: ui.pop === "bt" || (ui.pop === "cc" && ui.ccPage === "bt")
                    onTriggered: root.scanBt()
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
                property var spResults: spMode === "actions" ? root.actionItems(spQuery)
                                        : spMode === "files" ? root.homeItems("file " + spQuery)
                                        : (spMode === "clip" ? root.clipFiltered(spQuery)
                                        : (spMode === "emoji" ? root.emojiItems(spQuery, emCat)
                                        : (spQuery.trim() === "" ? [] : root.scopedItems(spQuery, spScope))))
                onSpQueryChanged: {
                    root.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope));
                    if (spMode === "home") {
                        screenshotSearch.request = root.isScreenshotQuery(spQuery) ? spQuery : "";
                        if (typeof spotContent !== "undefined" && spotContent) spotContent.maybePrewarm(spQuery);
                    }
                }
                onSpModeChanged: { root.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope)); if (spMode !== "home") screenshotSearch.request = ""; }
                onSpScopeChanged: root.homeQueryEffects(MenuBar.spotHomeQuery(spMode, spQuery, spScope))

                function spSetMode(m) {
                    spMode = m; spQuery = ""; spSel = 0; armed = ""; clipMenu = false; spScope = "all"; spAppCat = "";
                    spCloseActions();
                    var su = loaderItem(spotUi);
                    if (su) su.clearSearchInputs();
                    if (m === "clip") root.clipRefresh();
                    if (m === "files") root.loadRecents();
                    if (m === "emoji") { root.emojiEnsure(); emCat = root.emojiRecent.length > 0 ? 0 : 1; }
                    if (su) su.focusSearch();
                }
                // Back to the plain search pill with nothing typed, without grabbing focus (used once Spotlight has finished closing,
                // so the next open starts from the home layout instead of collapsing the Apps / Clipboard / Emoji panel while it fades in)
                function spResetClosed() {
                    var su = loaderItem(spotUi);
                    // the content providers forget the closed session's query too, so reopening shows no stale rows
                    if (typeof spotContent !== "undefined" && spotContent) spotContent.request("");
                    root.stopSpotlightSearchClients();
                    if (spMode === "home" && spQuery === "" && (su ? su.searchTextEmpty() : true) && !clipMenu && armed === "" && spScope === "all" && spAppCat === "") return;
                    spMode = "home"; spQuery = ""; spSel = 0; spExpanded = ({}); armed = ""; clipMenu = false; spScope = "all"; spAppCat = "";
                    spCloseActions();
                    if (su) su.clearSearchInputs();
                }
                function spEscape() {
                    if (typeof spotContent !== "undefined" && spotContent && spotContent.asking) spotContent.cancelAsk();
                    if (spActionOpen) { spCloseActions(); return; }
                    if (clipMenu) clipMenu = false;
                    else if (spQuery !== "") { var su = loaderItem(spotUi); if (su) su.clearSearchInputs(); spQuery = ""; }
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
                        copy: function (t) { root.copyWithFeedback(String(t)); },
                        paste: function (t) { Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", String(t)]); root.pasteSoon(); },
                        openPath: function (p) { root.openPath(p); },
                        revealPath: function (p) { root.revealPath(p); },
                        openWith: function (p) { root.openWithPath(p); },
                        trash: function (p) { root.trashPath(p); },
                        launch: function (e) { root.launchApp(e); },
                        launchNew: function (e) { root.launchAppNew(e); },
                        copyAppPath: function (e) { root.copyWithFeedback(root.desktopFileFor(e)); },
                        insertClip: function (en) { root.clipPick(en, undefined); },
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
                        var r = root.searchApps(spQuery);
                        if (r.length > 0) { pop = ""; root.launchApp(r[0]); }
                    } else if (spMode === "emoji") {
                        var em = spResults[Math.min(spSel, spResults.length - 1)];
                        if (em) { pop = ""; root.emojiPick(em); }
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
                        if (n > 0) root.clipDelete(spResults[Math.min(spSel, n - 1)]);
                        ev.accepted = true;
                    }
                    else if (k === Qt.Key_Return || k === Qt.Key_Enter) {
                        if (spMode === "clip" && (ev.modifiers & Qt.ShiftModifier) && n > 0) {
                            var it = spResults[Math.min(spSel, n - 1)];
                            pop = "";
                            root.clipPick(it, false);       // Shift+Return: copy only, don't paste
                        } else spEnter();
                        ev.accepted = true;
                    }
                }
                // Ctrl+Left/Right walks the chip row that is showing: scope chips over search results, category chips in Applications.
                // Returns false when no chip row is visible, so the key keeps its normal meaning (word jump in the field).
                function spChipStep(d) {
                    if (spMode === "home" && spQuery.trim() !== "") {
                        var i = spScopes.indexOf(spScopeEff), j = Math.max(0, Math.min(spScopes.length - 1, i + d));
                        var su = loaderItem(spotUi);
                        if (j !== i && su) su.setScope(spScopes[j]);
                        return true;
                    }
                    if (spMode === "apps" && spQuery.trim() === "") {
                        var cats = [""].concat(root.appCatNames), c = cats.indexOf(spAppCat);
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
                    target: root
                    function onActiveWinChanged() { if (ui.isMenu) { ui.menuSubStack = []; ui.menuModel = root.menuModelFor(ui.pop); } }
                    function onDbusMenuTickChanged() {
                        if (!ui.isMenu) return;
                        var next = root.menuModelFor(ui.pop);
                        ui.menuSubStack = root.dbusMenuKeepStack ? root.remapMenuStack(ui.menuSubStack, ui.menuModel, next) : [];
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
                            if (parentItems[i] && parentItems[i].children === top.items) { root.dbusAboutToShow(parentItems[i].dbusId); break; }
                    }
                    menuSubSent = n;
                }
                // bounding box of all glass that is on screen right now (popovers, notification popups) + a refraction margin
                readonly property rect glassRect: {
                    var items = [menuPop, ccL.item, cal, wifiPopL.item, btPopL.item, trayPop, overflowPop, notifPopL.item, toastArea, volPopL.item, batPopL.item, wxPopL.item, kbPop, hubPopL.item, sysPop], x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, any = false;
                    for (var i = 0; i < items.length; i++) {
                        var it = items[i];
                        if (!it || (!it.visible && !(it === hubPopL.item && ui.pop === "hub") && !(it === ccL.item && ui.pop === "cc"))) continue;
                        any = true;
                        x0 = Math.min(x0, it.x); y0 = Math.min(y0, it.y); x1 = Math.max(x1, it.x + it.width); y1 = Math.max(y1, it.y + it.height);
                    }
                    return any ? Qt.rect(x0 - 64, y0 - 64, x1 - x0 + 128, y1 - y0 + 128) : Qt.rect(0, 0, 0, 0);
                }
                readonly property bool isMenu: root.isMenuPopId(pop)
                // Every real menu/popover (not the auto-appearing toast banners) that must close on an outside click.
                readonly property bool modalVisible: menuPop.visible || !!loaderProp(ccL, "visible") || cal.visible || !!loaderProp(wifiPopL, "visible") || !!loaderProp(btPopL, "visible") || trayPop.visible || overflowPop.visible || !!loaderProp(notifPopL, "visible") || !!loaderProp(volPopL, "visible") || !!loaderProp(batPopL, "visible") || !!loaderProp(wxPopL, "visible") || kbPop.visible || !!loaderProp(hubPopL, "visible") || sysPop.visible || txPop.visible
                readonly property bool anyVisible: modalVisible || toastArea.visible
                readonly property bool modalOpen: (pop !== "" && pop !== "spot") || modalVisible
                onModalOpenChanged: if (modalOpen) win.cancelPointerRefocusPostCommit()
                onAnyVisibleChanged: root.popCount = Math.max(0, root.popCount + (anyVisible ? 1 : -1))
                Component.onDestruction: { if (anyVisible) root.popCount = Math.max(0, root.popCount - 1); if (hubVisible) root.hubOpenCount = Math.max(0, root.hubOpenCount - 1); }
                // only the audio hub needs the 3-s Discord/earbuds live poll; other popovers keep the 15-s background poll
                readonly property bool hubVisible: !!loaderProp(hubPopL, "visible")
                onHubVisibleChanged: root.hubOpenCount = Math.max(0, root.hubOpenCount + (hubVisible ? 1 : -1))
                onPopChanged: {
                    if (pop !== "") tipDismiss();
                    if (pop !== "") popOrigin = root.lastWindowAddr;
                    if (pop !== "" && pop !== "spot") toneT.restart();
                    if (pop === "spot" && ui.toastScreen) spotToneT.restart();      // measured once the open animation is over (see spotToneT)
                    armed = "";
                    wifiPrompt = "";
                    menuSubStack = [];
                    if (String(pop).indexOf("dbus:") === 0) { var dm = root.dbusMenus[parseInt(String(pop).substring(5), 10)]; if (dm) root.dbusAboutToShow(dm.id); }
                    if (pop !== "help") helpQuery = "";
                    else helpFocusT.restart();
                    if (pop !== "" && pop !== "spot" && pop !== "help") { forceActiveFocus(); kbGrabStartT.restart(); }
                    if (pop !== "cc") ccEdit = false;
                    if (pop !== "cc") ccPage = "";
                    ccKbId = "";
                    // lazy popover trees (R3-K1): build on the first open on this screen, keep afterwards
                    var lazyPop = { hub: hubPopL, vol: volPopL, bat: batPopL, weather: wxPopL, notif: notifPopL, wifi: wifiPopL, bt: btPopL, cc: ccL }[pop];
                    if (lazyPop) lazyPop.active = true;
                    // Notification Center is a per-screen popover, but notifOpen is global: only the owning
                    // screen may open or close it, so a closing popover on screen B cannot clear screen A's state.
                    if (pop === "notif") { root.notifScreen = win.modelData.name; root.notifOpen = true; }
                    else if (root.notifScreen === win.modelData.name) { root.notifScreen = ""; root.notifOpen = false; }
                    if (pop === "notif" && root.notifOpen) root.notifUnread = 0;
                    if (pop === "wifi") { root.wifiError = ""; root.scanWifi(); root.refreshConnections(); }
                    if (pop === "bt") { root.btError = ""; root.scanBt(); }
                    if (pop === "hub") { root.refreshHubAll(); }
                    if (pop === "spot") {
                        root.spotContent.ensureConfig();
                        spMode = "home"; spQuery = ""; spSel = 0; spExpanded = ({}); clipMenu = false; spScope = "all"; spAppCat = ""; spCloseActions();
                        var su = loaderItem(spotUi);
                        if (su) su.clearSearchInputs();
                        if (su) su.focusSearch();
                    }
                }
                // grim + ImageMagick are started 330 ms after Spotlight opens, not at the first frame: spawning them in the middle of the pop
                // animation (together with a compositor screen copy) made it hitch
                Timer {
                    id: spotToneT
                    interval: 330
                    onTriggered: if (ui.pop === "spot" && ui.toastScreen) root.measureTone(win.modelData.x + ui.width / 2 - 320, win.modelData.y + (root.barH + root.popRoom) * 0.4 - 30, 640, 60)
                }
                Connections {
                    target: root
                    function onSpotRequestChanged() {
                        var fm = Hyprland.focusedMonitor;
                        if (!(!fm || fm.name === win.modelData.name || Quickshell.screens.length === 1)) return;
                        var want = root.spotWant;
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
                    target: root
                    function onNotifPopRequest(open) {
                        if (!ui.toastScreen) return;
                        if (open) ui.openPop("notif", bellBtn.visible ? bellBtn.mapToItem(ui, 0, 0).x : ui.width - 60); else if (ui.pop === "notif") ui.pop = "";
                    }
                    function onMenuFocusRequest() {
                        var fm = Hyprland.focusedMonitor;
                        if (fm && fm.name !== win.modelData.name && Quickshell.screens.length > 1) return;
                        if (ui.isMenu) { ui.pop = ""; return; }
                        for (var i = 0; i < menuTitleRep.count; i++) {
                            var t = repItem(menuTitleRep, i);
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
                    if (root.isMenuPopId(name)) {
                        menuDropX = x;
                        menuSubStack = [];
                        root.refreshActive();
                        menuModel = root.menuModelFor(name);
                    }
                    if (name === "cal") { var d = new Date(); calYear = d.getFullYear(); calMonth = d.getMonth(); }
                    pop = name;
                }
                function hoverPop(name, x) {
                    if (!isMenu || name === pop || name === "hub") return;
                    menuX = x; menuDropX = x;
                    menuSubStack = [];
                    menuModel = root.menuModelFor(name);
                    pop = name;
                }
                // keyboard for open menus and popovers: Esc closes (a submenu first), Up/Down walk the rows, Return/Space pick,
                // Right enters a submenu or moves to the next menu title, Left goes back or to the previous title
                Keys.onPressed: ev => popKey(ev)
                onWifiPromptChanged: if (wifiPrompt === "" && pop !== "" && pop !== "spot" && pop !== "help") forceActiveFocus()
                function menuStep(d) { menuKbIdx = MenuBar.nextMenuRow(menuPop.activeItems, menuKbIdx, d); }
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
                    var it = (root.ccPlan.items || []).slice().sort(function (a, b) { return a.row - b.row || a.col - b.col; });
                    if (it.length === 0) return;
                    var at = -1;
                    for (var i = 0; i < it.length; i++) if (it[i].id === ccKbId) at = i;
                    ccKbId = it[at < 0 ? (d > 0 ? 0 : it.length - 1) : ((at + d) % it.length + it.length) % it.length].id;
                }
                function menuActivate() {
                    var m = (menuPop.activeItems || [])[menuKbIdx];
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
                    for (var i = 0; i < menuTitleRep.count; i++) ids.push(repItem(menuTitleRep, i).modelData.id);
                    var to = ids.indexOf(MenuBar.adjacentMenuTitle(ids, pop, d));
                    if (to >= 0) hoverPop(ids[to], repItem(menuTitleRep, to).mapToItem(ui, 0, 0).x);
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
                    } else if (!isMenu || menuPop.showingHelpSearch) return;
                    else if (k === Qt.Key_Down) menuStep(1);
                    else if (k === Qt.Key_Up) menuStep(-1);
                    else if (k === Qt.Key_Return || k === Qt.Key_Enter || k === Qt.Key_Space) menuActivate();
                    else if (k === Qt.Key_Right) {
                        var m = (menuPop.activeItems || [])[menuKbIdx];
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
                    var off = (first.getDay() - (root.weekStartsMonday ? 1 : 0) + 7) % 7;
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
                readonly property string calDay: Qt.formatDate(clock.date, "yyyyMMdd")
                readonly property var calData: { void calDay; return calCells(); }

                // ── Liquid Glass backdrop: wallpaper + live windows behind the popovers, in screen coordinates ──
                // The backdrop (wallpaper + one capture per window) used to be built from scratch every time a popover opened,
                // which is the "wallpaper first, windows a moment later" delay. It now stays alive, so a popover opens on
                // ready-made, current window pixels.
                Loader {
                    id: glassBackdrop
                    active: root.backdropLoaded
                    sourceComponent: backdropComp
                    onLoaded: {
                        var it = loaderItem(glassBackdrop);
                        it.primary = true;      // publishes its flattened copy as the screen's pool.texture
                        it.region = Qt.binding(function () { return ui.glassRect; });
                        it.needed = Qt.binding(function () { return ui.anyVisible || root.barGlass || ui.pop !== ""; });
                        it.hostShown = Qt.binding(function () { return !(root.screenFullscreen[win.modelData.name] === true) || ui.anyVisible || (ui.pop !== "" && ui.pop !== "spot") || ui.toastsShown; });
                        it.captureDemand = Qt.binding(function () { return root.glassRealtime || ui.anyVisible || (ui.pop !== "" && ui.pop !== "spot") || ui.toastsShown || ui.barCaptureWarm; });
                    }
                }
                // auto contrast in-process from this backdrop (PERF-001), only while its window captures are kept current
                ToneProbe {
                    tex: (glassBackdrop.item as Backdrop) ? (glassBackdrop.item as Backdrop).texture : null
                    screen: win.modelData
                    usable: !!(glassBackdrop.item as Backdrop) && (glassBackdrop.item as Backdrop).captureDemand && !root.backdropDraining
                    Component.onCompleted: root.toneProbeAdd(this)
                    Component.onDestruction: root.toneProbeDrop(this)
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
                    want: root.liquidActive && !root.backdropDraining && !root.captureQuiet && !root.captureHeld && !glassBackdrop.item ? win.modelData : null     // fallback only
                    wantLive: false
                    hold: root.captureHeld || root.captureQuiet || root.backdropDraining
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
                        root.measureTone(win.modelData.x + r.x + 64, win.modelData.y + r.y + 64, r.width - 128, r.height - 128);
                    }
                }
                // the bar changed size: the old whole-screen snapshot shows the windows where they WERE, so drop it, take a new one if
                // the pointer is on the bar, and re-measure what is behind the open panel
                Connections {
                    target: root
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
                readonly property Item glassSrc: loaderItem(glassBackdrop) ? loaderItem(glassBackdrop) : ((snapFresh && screenSnap.hasContent === true && screenSnap.held === screenSnap.want) ? screenSnap : null)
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
                    property bool active: root.liquidActive && ui.snapFresh && ui.pop === ""
                    function arm() {
                        if (!active) {
                            stop();
                            return;
                        }
                        var left = 3000 - (Date.now() - screenSnap.takenAt);
                        if (left <= 0) {
                            ui.snapFresh = false;
                            stop();
                            return;
                        }
                        interval = Math.max(1, 3000 - (Date.now() - screenSnap.takenAt));
                        restart();
                    }
                    onActiveChanged: if (active) arm(); else stop()
                    onTriggered: ui.snapFresh = false
                }

                // keeps the (otherwise unseen) backdrop rendering so its window captures stay valid; draws one 1%-opaque pixel
                ShaderEffectSource {
                    sourceItem: loaderItem(glassBackdrop)
                    hideSource: true
                    live: !!loaderProp(glassBackdrop, "needed")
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
                        barRef: root
                        uiRef: ui
                        winRef: win
                    }
                }

                Item {
                    id: maskItem
                    x: 0; y: 0
                    width: ui.width
                    height: MenuBar.dismissMaskHeight(ui.modalOpen, win.screenH, root.barH, win.barShown, win.barAutoHidden)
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
                    barCtx: root
                    id: barGlassStrip
                    visible: root.barGlass && root.liquidActive && win.barShown
                    x: 0; y: barBg.y
                    width: ui.width
                    height: root.barH
                    backdrop: ui.glassSrc
                    shaderUrl: root.glassShaderUrl
                    liquid: root.liquidActive
                    dark: !root.barTextDark
                    bx: 0; by: 0
                    cornerR: 0
                    tint: root.glassOpacity * 0.6
                    thickness: 16
                    strength: 0.9 * root.glassLiquid
                    rim: root.glassRim
                    grain: root.glassGrain
                    blur: root.glassBlur
                    debug: root.glassDebug
                    onShaderError: root.glassState = "failed"
                }

                // Feather: when the bar is completely clear (no glass, no fill) a soft, small fade just behind it keeps the text readable.
                Rectangle {
                    id: barFeather
                    readonly property bool wanted: win.barShown && !(root.barGlass && root.liquidActive) && root.barFillOpacity <= 0.001
                    visible: opacity > 0.01
                    opacity: wanted ? 1 : 0
                    Behavior on opacity { NumberAnimation { duration: 200 } }
                    x: 0; y: barBg.y
                    width: ui.width
                    height: root.barH + 14
                    readonly property color c: root.barTextDark ? Qt.rgba(1, 1, 1, 1) : Qt.rgba(0, 0, 0, 1)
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
                    target: (ui.modalOpen && root.hasHyprHub) ? root.hub : null
                    function onHyprRawEvent(name, data) { ui.handleDismissHyprEvent(name, data); }
                }
                Connections {
                    target: (ui.modalOpen && !root.hasHyprHub) ? Hyprland : null
                    function onRawEvent(event) {
                        if (!ui.modalOpen) return;
                        if (MenuBar.shouldDismissOnHyprEvent(event ? event.name : "", event ? event.data : "")
                            && !MenuBar.isFocusReturn(event ? event.name : "", event ? event.data : "", ui.popOrigin)) ui.pop = "";
                    }
                }

                // ═════════ the bar itself ═════════
                Rectangle {
                    id: barBg
                    visible: root.barEnabled && (win.barShown || y > -root.barH + 0.5)
                    z: 20
                    x: 0; y: win.barShown ? 0 : -root.barH
                    opacity: win.barShown ? 1 : 0
                    Behavior on y { NumberAnimation { duration: root.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                    Behavior on opacity { NumberAnimation { duration: root.reduceMotion ? 0 : 150 } }
                    width: ui.width
                    height: root.barH
                    color: "transparent"      // Tahoe: the bar is fully clear, no fill and no border on any side
                    MouseArea { anchors.fill: parent; onClicked: ui.pop = "" }

                    // ── left: Apple menu + app menus ──
                    Row {
                        id: leftRow
                        x: 8
                        height: 28
                        anchors.verticalCenter: parent.verticalCenter
                        transformOrigin: Item.Left
                        scale: root.barWidgetScale
                        Repeater {
                            id: menuTitleRep
                            model: root.menuTitles.filter(function (item) {
                                return item.id === "apple" ? root.barWidgetEnabled("appleMenu") : (item.id === "hub" ? root.showAudioHub : root.barWidgetEnabled("appMenus"));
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
                                    color: mt.open ? bpal.hover : "transparent"
                                }
                                Glyph {
                                    visible: mt.modelData.id === "hub"
                                    anchors.centerIn: parent
                                    anchors.verticalCenterOffset: -0.4
                                    width: 19; height: 19
                                    kind: "headphones"
                                    color: bpal.fg
                                }
                                Rectangle {
                                    visible: mt.modelData.id === "hub" && (root.discordState.inCall || root.earbudsState.connected)
                                    x: parent.width - 7; y: 5
                                    width: 5; height: 5; radius: 2.5
                                    color: root.discordState.inCall ? "#30D158" : "#0A84FF"
                                }
                                Glyph {
                                    visible: mt.modelData.id === "apple" && root.barLogoMode === "arch"
                                    anchors.centerIn: parent
                                    width: 15; height: 15
                                    kind: "arch"
                                    color: bpal.fg
                                }
                                Image {
                                    visible: mt.modelData.id === "apple" && root.barLogoMode === "apple"
                                    anchors.centerIn: parent
                                    width: 15; height: 15
                                    source: !root.barTextDark ? Qt.resolvedUrl("apple-logo-white.svg") : Qt.resolvedUrl("apple-logo-black.svg")
                                    sourceSize: Qt.size(128, 160)
                                    fillMode: Image.PreserveAspectFit
                                    asynchronous: true
                                    smooth: true
                                    mipmap: true
                                }
                                Image {
                                    id: customBarLogo
                                    visible: mt.modelData.id === "apple" && root.barLogoMode === "custom" && root.barCustomLogoUrl !== ""
                                    anchors.centerIn: parent
                                    width: 17; height: 17
                                    source: root.barCustomLogoUrl
                                    sourceSize: Qt.size(64, 64)
                                    fillMode: Image.PreserveAspectFit
                                    asynchronous: true
                                    smooth: true
                                    mipmap: true
                                }
                                Glyph {
                                    visible: mt.modelData.id === "apple" && root.barLogoMode === "custom"
                                             && (root.barCustomLogoUrl === "" || customBarLogo.status === Image.Error)
                                    anchors.centerIn: parent
                                    width: 15; height: 15
                                    kind: "arch"
                                    color: bpal.fg
                                }
                                Text {
                                    id: tl
                                    visible: mt.modelData.id !== "apple" && mt.modelData.id !== "hub"
                                    anchors.centerIn: parent
                                    text: I18n.tr(mt.modelData.label)
                                    color: bpal.fg
                                    font.family: mt.activeApp ? Fonts.forWeight((mt.activeApp ? Font.DemiBold : Font.Normal), root.boldFontFamily)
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
                        visible: root.barWidgetEnabled("workspaces")
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.verticalCenter: parent.verticalCenter
                        height: 28
                        transformOrigin: Item.Center
                        scale: root.barWidgetScale
                        spacing: 0
                        readonly property var mon: Hyprland.monitorFor(perScreen.modelData)
                        readonly property int activeId: mon && mon.activeWorkspace ? mon.activeWorkspace.id : (Hyprland.focusedWorkspace ? Hyprland.focusedWorkspace.id : -1)
                        Repeater {
                            model: root.wsIds
                            delegate: Item {
                                id: wsi
                                required property var modelData
                                readonly property bool cur: wsRow.activeId === modelData
                                readonly property bool busy: root.wsOccupied(modelData)
                                width: 22; height: 28
                                Rectangle {
                                    anchors.centerIn: parent
                                    width: parent.width - 2
                                    height: parent.height - 6
                                    radius: 6
                                    color: wsi.cur ? bpal.hover : "transparent"
                                    opacity: wsi.cur || wsMa.containsMouse ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 140 } }
                                }
                                Text {
                                    anchors.centerIn: parent
                                    text: "" + wsi.modelData
                                    color: wsi.cur ? bpal.fg : (wsi.busy ? bpal.fg2 : bpal.fg3)
                                    font.family: root.fontForWeight((wsi.cur ? Font.DemiBold : Font.Normal), bpal.fam)
                                    font.pixelSize: 13
                                    font.weight: wsi.cur ? Font.DemiBold : Font.Normal
                                    Behavior on color { ColorAnimation { duration: 140 } }
                                }
                                MouseArea {
                                    id: wsMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    onClicked: { ui.pop = ""; root.hlWorkspace("" + wsi.modelData); }
                                }
                            }
                        }
                        WheelHandler {
                            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                            onWheel: event => root.hlWorkspace(event.angleDelta.y > 0 ? "e-1" : "e+1")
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
                        scale: root.barWidgetScale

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
                            var ids = MenuBar.overflowSlots(root.rightBarOrder, slotWidths, avail, overChev.width), m = {};
                            for (var i = 0; i < ids.length; i++) m[ids[i]] = true;
                            m._any = ids.length > 0;
                            return m;
                        }
                        // x of every item: in the bar (chevron first) or, when it overflowed, in the overflow menu (_shelf = its width)
                        readonly property var slotX: {
                            var order = root.rightBarOrder, pos = {}, acc = over._any ? overChev.width : 0, sacc = 0;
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
                            var order = root.rightBarOrder;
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
                            case "airplane": root.toggleAirplane(); return;
                            case "nightshift": root.nightOn = !root.nightOn; return;
                            case "keepawake": root.keepAwake = !root.keepAwake; return;
                            case "gaming": root.toggleGaming(); return;
                            case "tv": root.toggleTvMode(); return;
                            case "record": root.toggleRecording(); return;
                            case "airdrop": root.toggleAirDrop(); return;
                            case "timer": if (root.hub && root.hub.clock) root.hub.clock.open("timers"); return;
                            case "mirroring": if (root.mirroringActive) { root.stopMirroring(); return; } ui.ccPage = "mirroring"; break;
                            default: ui.ccPage = "";
                            }
                            if (ui.pop !== "cc") ui.openPop("cc", 0);
                        }
                        function hideSlot(sid) {
                            var spec = MenuBar.hideableBarItem(sid);
                            if (!spec) return;
                            if (spec.kind === "barWidget") root.setBarWidget(spec.id, false);
                            else if (spec.kind === "prop") {
                                switch (spec.prop) {
                                case "showTray": root.showTray = false; break;
                                case "liveActivities": root.liveActivities = false; break;
                                case "showBattery": root.showBattery = false; break;
                                case "showSearch": root.showSearch = false; break;
                                }
                            }
                            else if (spec.kind === "pinned" && dragSub !== "") root.setBarMode(dragSub, "never");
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
                                        root.barRightOrder = MenuBar.reorderRightItems(root.barRightOrder, rightRow.dragId, over);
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
                            y: root.barH + 6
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
                            color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.28)
                            border.width: 1.5; border.color: root.accent
                            Text { anchors.centerIn: parent; text: "+"; color: bpal.fg; font.pixelSize: 15; font.weight: Font.DemiBold }
                        }
                        // Accessibility "Show borders": a contour around every status item in the bar (tray icons draw their own)
                        Repeater {
                            model: root.showBorders ? root.rightBarOrder : []
                            delegate: Rectangle {
                                required property string modelData
                                readonly property real w: Number(rightRow.slotWidths[modelData] || 0)
                                visible: modelData !== "tray" && w > 0 && !rightRow.over[modelData]
                                x: (rightRow.slotX[modelData] || 0) + (rightRow.dragId === modelData ? rightRow.dragDx : 0) + 1
                                y: 3 + (rightRow.dragId === modelData ? rightRow.dragDy : 0)
                                width: w - 2; height: 22; radius: 6
                                color: "transparent"
                                border.width: 1
                                border.color: bpal.dark ? root.a11yBorderDark : root.a11yBorderLight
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
                                color: ui.pop === "overflow" ? bpal.hover : "transparent"
                            }
                            Glyph { anchors.centerIn: parent; width: 16; height: 16; kind: "chevrons"; level: 1; color: bpal.fg2 }
                            MouseArea {
                                anchors.fill: parent
                                onClicked: { overflowPop.ax = overChev.mapToItem(ui, 0, 0).x; ui.openPop("overflow", overflowPop.ax); }
                            }
                        }

                        // tray + collapse arrow wrapped as one reorderable slot
                        Row {
                            id: traySlot
                            x: (rightRow.slotX.tray || 0) + (rightRow.dragId === "tray" ? rightRow.dragDx : 0)
                            parent: rightRow.over.tray ? overflowShelf : rightRow
                            y: rightRow.dragId === "tray" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "tray" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.showTray && root.trayAllowedCount > 0
                            height: 28
                            spacing: 0

                            Repeater {
                                model: root.showTray ? SystemTray.items : null
                                delegate: Item {
                                    id: tray
                                    required property var modelData
                                    // Settings › Menu Bar › "Allow in the Menu Bar" can keep an app out of the tray
                                    readonly property bool allowed: root.trayAllowed(modelData)
                                    readonly property bool shown: allowed && (ui.trayExpanded || !root.trayCollapse)
                                    visible: allowed
                                    width: shown ? 26 : 0; height: 28
                                    opacity: shown ? 1 : 0
                                    clip: true
                                    enabled: shown
                                    Behavior on width { NumberAnimation { duration: root.reduceMotion ? 0 : 220; easing.type: Easing.OutCubic } }
                                    Behavior on opacity { NumberAnimation { duration: root.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: parent.width - 2
                                        height: parent.height - 6
                                        radius: 6
                                        color: (ui.pop === "tray" && ui.trayItem === tray.modelData) ? bpal.hover : "transparent"
                                        border.width: root.showBorders ? 1 : 0
                                        border.color: bpal.dark ? root.a11yBorderDark : root.a11yBorderLight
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
                                visible: root.showTray && root.trayCollapse && root.trayAllowedCount > 0
                                width: visible ? 24 : 0
                                height: 28
                                Glyph {
                                    anchors.centerIn: parent
                                    width: 16; height: 16
                                    kind: "chevrons"
                                    level: ui.trayExpanded ? 1 : 0
                                    Behavior on level { NumberAnimation { duration: root.reduceMotion ? 0 : 260; easing.type: Easing.OutCubic } }
                                    color: bpal.fg2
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
                            readonly property var clk: root.hub ? root.hub.clock : null
                            readonly property var activities: root.liveActivities ? MenuBar.buildLiveActivities({
                                recording: root.recording || root.recRun,
                                recSecs: root.recSecs,
                                transcribing: root.txRecording,
                                transcribeBusy: root.txBusy,
                                transcribeBusyText: root.txState === "summarizing" ? "Summarizing\u2026" : "Transcribing\u2026",
                                transcribeSecs: root.txSecs,
                                transcribeSource: root.txSource,
                                transcribeIdle: root.txEnabled,
                                ringing: clk ? clk.ringing : null,
                                timerState: clk && clk.timer ? clk.timer.state : "idle",
                                timerLeftMs: clk && clk.timerLeft ? ticked(clk.nowMs, clk.timerLeft()) : 0,
                                stopwatchRunning: !!(clk && clk.sw && clk.sw.running),
                                stopwatchMs: clk && clk.swElapsed ? ticked(clk.nowMs, clk.swElapsed()) : 0,
                                clockWinVisible: !!(clk && clk.winVisible),
                                discordInCall: !!(root.discordState && root.discordState.inCall),
                                discordMuted: !!(root.discordState && root.discordState.muted),
                                discordDeaf: !!(root.discordState && root.discordState.deaf)
                            }) : []
                            ListModel { id: liveActModel }
                            onActivitiesChanged: root.syncLiveActs(liveActModel, activities)
                            Component.onCompleted: root.syncLiveActs(liveActModel, activities)
                            visible: root.liveActivities && activities.length > 0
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
                                        readonly property bool animActive: visible && liveActBtn.visible && win.visible && win.barShown && (!rightRow.over.liveActivity || overflowPop.shown) && actPulse && !root.reduceMotion && !root.gaming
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
                                                        color: actPill.actColor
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
                                                color: bpal.fg
                                                font.family: root.fontForWeight(Font.DemiBold, bpal.fam)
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
                                                if (a === "stopRecording") root.toggleRecording();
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
                                                    if (mouse.button === Qt.RightButton) root.discordAction("toggle-mute");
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
                                                if (actPill.actStop === "transcribeStop") root.txStop();
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // Active Focus mode indicator pill
                        Item {
                            id: focusPillBtn
                            readonly property var prof: root.activeFocusProfile
                            // Settings › Menu Bar › Focus: Show When Active (default) | Always (a plain moon while Focus is off) | Never
                            visible: root.barShown("focus")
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
                                        color: bpal.fg
                                    }
                                    Text {
                                        visible: focusPillBtn.prof !== null
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: focusPillBtn.prof ? I18n.tr(focusPillBtn.prof.name) : ""
                                        color: bpal.fg
                                        font.family: root.fontForWeight(Font.DemiBold, bpal.fam)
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
                                    if (mouse.button === Qt.RightButton) root.setFocusMode("", false);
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
                            visible: root.barPinned.length > 0
                            height: 28
                            function idAt(px) { var i = Math.floor(px / 28); return i >= 0 && i < root.barPinned.length ? root.barPinned[i] : ""; }
                            Repeater {
                                model: root.barPinned
                                delegate: Item {
                                    id: pinItem
                                    required property string modelData
                                    readonly property bool on: !!root.barActive[modelData]
                                    width: 28; height: 28
                                    opacity: rightRow.dragId === "ccPinned" && rightRow.dragSub === modelData && rightRow.dragHideArmed ? 0.45 : 1
                                    Rectangle {
                                        anchors.centerIn: parent
                                        width: parent.width - 2; height: parent.height - 6; radius: 6
                                        color: pinMa.containsMouse ? bpal.hover : "transparent"
                                    }
                                    Glyph {
                                        visible: pinItem.modelData !== "timer"
                                        anchors.centerIn: parent; width: 16; height: 16
                                        kind: pinItem.modelData === "record" && root.recording ? "stoprec" : root.ccPinGlyph(pinItem.modelData)
                                        color: pinItem.modelData === "record" && pinItem.on ? "#FF453A" : (pinItem.on ? bpal.fg : bpal.fg2)
                                    }
                                    ClockGlyph {
                                        visible: pinItem.modelData === "timer"
                                        anchors.centerIn: parent; width: 15; height: 15
                                        kind: "timer"; color: pinItem.on ? bpal.fg : bpal.fg2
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
                            readonly property var wx: root.hub && root.hub.widgets ? root.hub.widgets : null
                            readonly property bool on: root.barWidgetEnabled("weather") && wx !== null && wx.wxReady
                            x: (rightRow.slotX.weather || 0) + (rightRow.dragId === "weather" ? rightRow.dragDx : 0)
                            parent: rightRow.over.weather ? overflowShelf : rightRow
                            y: rightRow.dragId === "weather" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "weather" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: on
                            width: on ? wxRow.implicitWidth + 14 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "weather" ? bpal.hover : "transparent"
                            }
                            Row {
                                id: wxRow
                                anchors.centerIn: parent
                                spacing: 4
                                WeatherIcon { anchors.verticalCenter: parent.verticalCenter; size: 17; kind: wxBtn.wx && wxBtn.wx.wxInfo ? wxBtn.wx.wxInfo.k : "sun" }
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: wxBtn.wx ? Math.round(wxBtn.wx.wxTemp) + "\u00b0" : ""
                                    color: bpal.fg
                                    font.family: root.fontForWeight(Font.DemiBold, bpal.fam); font.pixelSize: 13; font.weight: Font.DemiBold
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
                            visible: root.barShown("bluetooth")       // bar widget on/off + Always / Show When Active
                            width: root.barShown("bluetooth") ? 26 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "bt" ? bpal.hover : "transparent"
                            }
                            Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: "bluetooth"; color: root.btOn && root.btConnected > 0 ? bpal.fg : bpal.fg2 }
                            MouseArea { anchors.fill: parent; onClicked: ui.openPop("bt", btBtn.mapToItem(ui, 0, 0).x) }
                        }
                        // volume (opens a popover with just the volume slider)
                        Item {
                            id: volBtn
                            x: (rightRow.slotX.volume || 0) + (rightRow.dragId === "volume" ? rightRow.dragDx : 0)
                            parent: rightRow.over.volume ? overflowShelf : rightRow
                            y: rightRow.dragId === "volume" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "volume" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.barShown("sound")       // bar widget on/off + Always / Show When Active
                            width: root.barShown("sound") ? 28 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "vol" ? bpal.hover : "transparent"
                            }
                            Glyph { anchors.centerIn: parent; width: 18; height: 18; zoom: 1.1; kind: "speaker"; level: root.volLevel; color: bpal.fg }
                            MouseArea {
                                anchors.fill: parent
                                onClicked: ui.openPop("vol", volBtn.mapToItem(ui, 0, 0).x + volBtn.width / 2)
                                onWheel: wheel => root.setVolume(root.volume + (wheel.angleDelta.y > 0 ? 0.03 : -0.03))
                            }
                        }
                        // keyboard layout: click = next layout, right-click = pick from a list, scroll = cycle
                        Item {
                            id: kbBtn
                            x: (rightRow.slotX.keyboard || 0) + (rightRow.dragId === "keyboard" ? rightRow.dragDx : 0)
                            parent: rightRow.over.keyboard ? overflowShelf : rightRow
                            y: rightRow.dragId === "keyboard" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "keyboard" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.barWidgetEnabled("keyboard") && root.kbLayouts.length !== 1
                            width: root.barWidgetEnabled("keyboard") && root.kbLayouts.length !== 1 ? 34 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: (ui.pop === "kb" || kbMouse.containsMouse) ? bpal.hover : "transparent"
                            }
                            // bold label: Open Runde only ships Regular + Semibold, so a second copy 0.4 px to the side thickens the stems
                            Item {
                                anchors.centerIn: parent
                                width: kbTxt.implicitWidth + 1; height: kbTxt.implicitHeight
                                Text {
                                    x: 0.4; anchors.verticalCenter: parent.verticalCenter
                                    text: root.keyboardLayout
                                    color: bpal.fg
                                    font.family: root.fontForWeight(Font.Bold, bpal.fam); font.pixelSize: 12; font.weight: Font.Bold
                                }
                                Text {
                                    id: kbTxt
                                    x: 0; anchors.verticalCenter: parent.verticalCenter
                                    text: root.keyboardLayout
                                    color: bpal.fg
                                    font.family: root.fontForWeight(Font.Bold, bpal.fam); font.pixelSize: 12; font.weight: Font.Bold
                                }
                            }
                            MouseArea {
                                id: kbMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                onClicked: mouse => {
                                    if (mouse.button === Qt.RightButton) ui.openPop("kb", kbBtn.mapToItem(ui, 0, 0).x + kbBtn.width / 2);
                                    else root.cycleKeyboardLayout(1);
                                }
                                onWheel: wheel => root.cycleKeyboardLayout(wheel.angleDelta.y > 0 ? -1 : 1)
                            }
                        }
                        // System Monitor (CPU, RAM, GPU, Disk, Temp, Net)
                        Item {
                            id: sysResBtn
                            x: (rightRow.slotX.cpuRam || 0) + (rightRow.dragId === "cpuRam" ? rightRow.dragDx : 0)
                            parent: rightRow.over.cpuRam ? overflowShelf : rightRow
                            y: rightRow.dragId === "cpuRam" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "cpuRam" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.barWidgetEnabled("cpuRam")
                            width: visible ? (sysResRow.width + 12) : 0
                            height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: (ui.pop === "sys" || sysResMouse.containsMouse) ? bpal.hover : "transparent"
                            }
                            Row {
                                id: sysResRow
                                anchors.centerIn: parent
                                spacing: 6
                                // CPU
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showCpu
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "cpu"
                                        color: root.cpuUsage > 85 ? "#FF453A" : (root.cpuUsage > 60 ? "#FF9F0A" : bpal.fg2)
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.cpuUsage + "%"
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                    }
                                }
                                // RAM
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showRam
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "ram"
                                        color: root.ramUsage > 85 ? "#FF453A" : (root.ramUsage > 75 ? "#FF9F0A" : bpal.fg2)
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.ramUsage + "%"
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                    }
                                }
                                // GPU
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showGpu && root.hasGpu
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "gpu"
                                        color: root.gpuUsage > 85 ? "#FF453A" : (root.gpuUsage > 60 ? "#FF9F0A" : bpal.fg2)
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.gpuUsage + "%"
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                    }
                                }
                                // Disk
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showDisk
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "disk"
                                        color: root.diskUsage > 90 ? "#FF453A" : (root.diskUsage > 75 ? "#FF9F0A" : bpal.fg2)
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.diskUsage + "%"
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                    }
                                }
                                // Temp
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showTemp && root.hasTemp
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "temp"
                                        color: root.cpuTemp > 80 ? "#FF453A" : (root.cpuTemp > 68 ? "#FF9F0A" : bpal.fg2)
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.cpuTemp + "°C"
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
                                    }
                                }
                                // Net
                                Row {
                                    spacing: 3
                                    anchors.verticalCenter: parent.verticalCenter
                                    visible: root.showNet
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 14; height: 14
                                        kind: "net"
                                        color: bpal.fg2
                                    }
                                    Text {
                                        anchors.verticalCenter: parent.verticalCenter
                                        text: root.netSpeed
                                        color: bpal.fg
                                        font.family: bpal.fam; font.pixelSize: 11; font.weight: Font.Medium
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
                                        if (root.hub && root.hub.dialogs) root.hub.dialogs.openActivity();
                                        else Quickshell.execDetached(["sh", "-c", "set -f; flatpak run org.gnome.SystemMonitor 2>/dev/null || gnome-system-monitor 2>/dev/null || btop 2>/dev/null || htop 2>/dev/null || $1 -e btop || $1 -e htop", "sh", root.terminal || "kitty"]);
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
                            readonly property bool on: MenuBar.batteryItemShown(root.showBattery, root.hasBattery, root.energyBadge)
                            onOnChanged: if (!on && ui.pop === "bat") ui.pop = ""
                            visible: on
                            width: on ? batRow.width + 14 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 7
                                color: ui.pop === "bat" ? bpal.hover : "transparent"
                            }
                            Row {
                                id: batRow
                                anchors.centerIn: parent
                                spacing: 5
                                Glyph {
                                    visible: root.energyBadge !== ""
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 15; height: 15
                                    kind: root.energyBadge
                                    level: root.energyProfile === "performance" ? 2 : 1
                                    color: root.energyProfile === "power-saver" ? "#FFD60A" : (root.energyProfile === "performance" ? "#FF9F0A" : bpal.fg)
                                }
                                Text {
                                    id: batPctText
                                    visible: root.showBatteryPercent && root.hasBattery
                                    anchors.verticalCenter: parent.verticalCenter
                                    // room for "100%" so the icons beside it do not shift as the charge changes
                                    width: Math.ceil(Math.max(implicitWidth, batPctFull.advanceWidth))
                                    horizontalAlignment: Text.AlignRight
                                    text: root.batPct + "%"
                                    color: bpal.fg
                                    font.family: root.fontForWeight(Font.Normal, bpal.fam); font.pixelSize: 12
                                    TextMetrics { id: batPctFull; font: batPctText.font; text: "100%" }
                                }
                                Item {
                                    visible: root.hasBattery
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 25; height: 12
                                    Rectangle {
                                        id: bbody
                                        width: 22; height: 12; radius: 3.5
                                        color: "transparent"
                                        border.width: 1
                                        border.color: bpal.fg2
                                        Rectangle {
                                            x: 1.5; y: 1.5
                                            width: Math.max(2, (parent.width - 3) * Math.min(1, root.batPct / 100))
                                            height: parent.height - 3
                                            radius: 2
                                            color: root.charging ? "#30D158" : (root.batPct <= 15 ? "#FF453A" : bpal.fg)
                                        }
                                    }
                                    Rectangle { x: 23; y: 4; width: 2; height: 4; radius: 1; color: bpal.fg2 }
                                    Glyph {
                                        visible: root.charging
                                        anchors.centerIn: bbody
                                        width: 9; height: 9
                                        kind: "bolt"
                                        color: bpal.dark ? "#111" : "#fff"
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
                            visible: root.barWidgetEnabled("notifications")
                            width: root.barWidgetEnabled("notifications") ? 28 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "notif" ? bpal.hover : "transparent"
                            }
                            Glyph { anchors.centerIn: parent; width: 16; height: 16; kind: "bell"; color: root.notifDnd ? bpal.fg2 : bpal.fg }
                            Rectangle {
                                visible: root.notifUnread > 0 && !root.notifDnd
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
                            visible: root.barShown("wifi")       // bar widget on/off + Always / Show When Active
                            width: root.barShown("wifi") ? 28 : 0; height: 28
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "wifi" ? bpal.hover : "transparent"
                            }
                            Glyph { anchors.centerIn: parent; width: 18; height: 18; kind: root.showEthernet ? "ethernet" : "wifi"; level: root.wifiOn ? (root.wifiLevel || 1) : 3; flag: !root.wifiOn && !root.showEthernet; color: (root.wifiOn || root.showEthernet) ? bpal.fg : bpal.fg2 }
                            MouseArea { anchors.fill: parent; onClicked: ui.openPop("wifi", wifiBtn.mapToItem(ui, 0, 0).x) }
                        }
                        // search
                        Item {
                            id: searchBtn
                            x: (rightRow.slotX.search || 0) + (rightRow.dragId === "search" ? rightRow.dragDx : 0)
                            parent: rightRow.over.search ? overflowShelf : rightRow
                            y: rightRow.dragId === "search" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "search" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.showSearch
                            width: root.showSearch ? 28 : 0; height: 28
                            Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: "search"; color: bpal.fg }
                            MouseArea { anchors.fill: parent; onClicked: { if (root.launcher !== "") { ui.pop = ""; root.search(); } else ui.openPop("spot", 0); } }
                        }
                        // control center
                        Item {
                            id: ccBtn
                            x: (rightRow.slotX.controlCenter || 0) + (rightRow.dragId === "controlCenter" ? rightRow.dragDx : 0)
                            y: rightRow.dragId === "controlCenter" ? rightRow.dragDy : 0
                            opacity: rightRow.dragId === "controlCenter" && rightRow.dragHideArmed ? 0.45 : 1
                            visible: root.ccEnabled && root.barWidgetEnabled("controlCenter")
                            // the widget grows to the right while a privacy dot is showing, so the dot sits beside the icon
                            readonly property bool dotsOn: root.privacyAny && root.barWidgetEnabled("privacy")
                            width: (root.ccEnabled && root.barWidgetEnabled("controlCenter")) ? 30 + (dotsOn ? ccDots.width + 2 : 0) : 0; height: 28
                            Behavior on width { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "cc" ? bpal.hover : "transparent"
                            }
                            Glyph { x: 7; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16; kind: "cc"; color: bpal.fg }
                            // privacy dots like macOS: orange = microphone, green = camera, purple = screen sharing / recording
                            Row {
                                id: ccDots
                                visible: ccBtn.dotsOn
                                x: 27
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 3
                                Repeater {
                                    model: root.privacyDots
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
                            visible: root.barWidgetEnabled("clock")
                            // Clock Options → Style Analog: a small dial instead of the digits, the date (if shown) stays as text beside it
                            readonly property bool analog: root.clockStyle === "analog"
                            readonly property string dateOnly: root.showDate ? I18n.locale().toString(clock.date, "ddd d MMM") : ""
                            // Proportional digits made the clock (and every status icon left of it) shift each minute / second: the width is
                            // reserved for the same text with every digit swapped for the font's widest one, the text sits right-aligned in it.
                            readonly property real textW: analog ? (dateOnly !== "" ? Math.ceil(clockText.implicitWidth) + 6 : 0) + 17
                                                                 : Math.ceil(Math.max(clockText.implicitWidth, clockWidest.advanceWidth))
                            width: root.barWidgetEnabled("clock") ? textW + 16 : 0
                            height: 28
                            FontMetrics { id: clockFm; font: clockText.font }
                            TextMetrics {
                                id: clockWidest
                                font: clockText.font
                                text: {
                                    var best = "0", bw = -1, f = clockFm.font;   // reading font re-picks the digit when the font changes
                                    for (var d = 0; d <= 9; d++) { var w = clockFm.advanceWidth(String(d)); if (w > bw) { bw = w; best = String(d); } }
                                    return root.clockText.replace(/[0-9]/g, best);
                                }
                            }
                            Rectangle {
                                anchors.centerIn: parent
                                width: parent.width - 2; height: parent.height - 6; radius: 6
                                color: ui.pop === "cal" ? bpal.hover : "transparent"
                            }
                            Text {
                                id: clockText
                                anchors.right: parent.right; anchors.rightMargin: clockBtn.analog ? 8 + 17 + 6 : 8
                                anchors.verticalCenter: parent.verticalCenter
                                // "Flash the time separators": the colons turn transparent every other second (rich text keeps their width)
                                textFormat: root.clockFlashSep && !clockBtn.analog ? Text.StyledText : Text.PlainText
                                text: clockBtn.analog ? clockBtn.dateOnly
                                      : (root.clockFlashSep ? MenuBar.clockFlashMarkup(root.clockText, root.clockSepHidden) : root.clockText)
                                color: bpal.fg
                                font.family: Fonts.forWeight(Font.DemiBold, root.boldFontFamily)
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
                                readonly property var dialTime: clock.date
                                readonly property color ink: bpal.fg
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
                                    if (root.showSeconds) { c.strokeStyle = root.accent; hand(d.getSeconds() / 60, r * 0.78, 0.8); }
                                    c.beginPath(); c.arc(0, 0, 1.3, 0, Math.PI * 2); c.fill();
                                }
                            }
                            MouseArea {
                                anchors.fill: parent
                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                onClicked: mouse => {
                                    if (mouse.button === Qt.RightButton || !root.sidebarWidgets) ui.openPop("cal", 0);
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
                Loader {
                    id: hubPopL
                    z: 10
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                    // through hubPopL.item
                    active: false
                    sourceComponent: Component {
                        MacHub {
                            barCtx: root
                            uiCtx: ui
                            ccPalCtx: ccPal
                            hostLoader: hubPopL
                            barHoverCtx: barHover
                            screenSnapCtx: screenSnap
                        }
                    }
                }

                // tray hover tooltip (see ui.tipHover): a small frosted pill 6 px under the bar, centred under the icon
                Rectangle {
                    id: trayTip
                    z: 30
                    readonly property bool on: ui.tipShown && ui.tipText !== "" && ui.pop === "" && ui.height >= root.barH + 34
                    visible: on || opacity > 0
                    opacity: on ? 1 : 0
                    Behavior on opacity { enabled: trayTip.on; NumberAnimation { duration: root.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic } }
                    width: Math.min(320, tipLabel.implicitWidth + 20)
                    height: 24; radius: 12
                    x: Math.max(6, Math.min(ui.width - width - 6, ui.tipX - width / 2))
                    y: root.barH + 6
                    color: panelPal.dark ? Qt.rgba(0.17, 0.17, 0.19, 0.88) : Qt.rgba(0.98, 0.98, 0.99, 0.88)
                    border.width: 1
                    border.color: root.showBorders ? (panelPal.dark ? root.a11yBorderDark : root.a11yBorderLight)
                                                   : (panelPal.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12))
                    Text {
                        id: tipLabel
                        anchors.centerIn: parent
                        width: Math.min(implicitWidth, 300)
                        elide: Text.ElideRight
                        text: ui.tipText
                        color: panelPal.fg
                        font.family: root.fontForWeight(Font.Medium, panelPal.fam); font.pixelSize: 12; font.weight: Font.Medium
                    }
                }

                // ═════════ battery popover (click the battery icon; macOS 27 Battery menu) ═════════
                Loader {
                    id: batPopL
                    z: 10
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                    // through batPopL.item
                    active: false
                    sourceComponent: Component {
                        BatteryPopover {
                            id: batPop
                            barRef: root
                            uiRef: ui
                            palRef: pal
                            batPopLoader: batPopL
                        }
                    }
                }

                // ═════════ weather popover (click the Weather item; same data as the desktop widget, no fetch of its own) ═════════
                Loader {
                    id: wxPopL
                    z: 10
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1)
                    active: false
                    sourceComponent: Component {
                        WeatherPopover {
                            id: wxPop
                            barRef: root
                            uiRef: ui
                            palRef: pal
                            wxPopLoader: wxPopL
                        }
                    }
                }

                Loader {
                    id: volPopL
                    z: 10
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                    // through volPopL.item
                    active: false
                    sourceComponent: Component {
                        VolumePopover {
                            id: volPop
                            barRef: root
                            uiRef: ui
                            palRef: pal
                            volPopLoader: volPopL
                        }
                    }
                }

                // ═════════ keyboard layout popover (right-click the layout label) ═════════
                KeyboardLayoutPopover {
                    id: kbPop
                    barRef: root
                    uiRef: ui
                    palRef: pal
                }

                LiveTranscribePopover {
                    id: txPop
                    barRef: root
                    uiRef: ui
                    palRef: pal
                }

                // ═════════ notification popups (top right, under the bar) ═════════
                Item {
                    id: toastMask
                    x: toastArea.x; y: toastArea.y
                    width: ui.toastsShown ? toastArea.width : 0
                    height: ui.toastsShown ? toastArea.height : 0
                }
                NotificationPopups {
                    id: toastArea
                    barRef: root
                    uiRef: ui
                    clockRef: clock
                    perScreenRef: perScreen
                    batPopLoader: batPopL
                    ccLoader: ccL
                    volPopLoader: volPopL
                    wifiPopLoader: wifiPopL
                    wxPopLoader: wxPopL
                }

                // ═════════ notification centre (bell) r ═════════
                Loader {
                    id: notifPopL
                    z: 10
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                    // through notifPopL.item
                    active: false
                    sourceComponent: Component {
                        NotifCenterPanel {
                            barCtx: root
                            uiCtx: ui
                            palCtx: pal
                            notifHistory: notifHist
                            sysClock: clock
                            hostLoader: notifPopL
                            screenModel: perScreen
                        }
                    }
                }

                // ═════════ dropdown menu (Apple / app / File / Edit / … + Searchable Help + DBusMenu submenus) ═════════
                Timer { id: helpFocusT; interval: 40; onTriggered: if (ui.pop === "help") helpSearchInput.forceActiveFocus() }
                AppMenuDropdown {
                    id: menuPop
                    barRef: root
                    uiRef: ui
                    panelPalRef: panelPal
                }

                // ═════════ system tray menu (right-click a tray icon) ═════════
                TrayMenuPopup {
                    id: trayPop
                    barRef: root
                    uiRef: ui
                    panelPalRef: panelPal
                }

                // ═════════ menu bar overflow: the status items that did not fit, in a glass strip under the chevron ═════════
                // Glass in the bar's tone (the items keep their bar colours); radius 14 like the menus = 6 (item hover) + 8 inset.
                MenuBarOverflow {
                    id: overflowPop
                    barRef: root
                    uiRef: ui
                    bpalRef: bpal
                    rightRowRef: rightRow
                }
                // The overflowed items live here, not inside overflowPop: an item's "visible" includes its parents, and the bar
                // sizes its slots from "visible", so a closed (invisible) popover would pull them back into the bar and loop.
                Item {
                    id: overflowShelf
                    z: 11
                    x: overflowPop.x + 8 * overflowPop.scale
                    y: overflowPop.y + 6 * overflowPop.scale
                    width: rightRow.slotX._shelf; height: 28
                    scale: overflowPop.scale / root.barPopupScale * rightRow.scale
                    transformOrigin: Item.TopLeft
                    opacity: overflowPop.opacity
                    enabled: overflowPop.shown
                }

                // ═════════ Wi-Fi list (shared by the top-bar popover and the Control Center page) ═════════
                Component {
                    id: wifiContent
                    WifiContent {
                        barRef: root
                        uiRef: ui
                        palRef: pal
                        wifiAfterRef: wifiAfter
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
                        readonly property real ps: root.barPopupScale
                        readonly property real fullW: 320
                        readonly property real fullH: root.loaderHeight(wifiLoad, 120) + 24
                        readonly property bool fromCC: wifiPop.mx >= ui.width - 1
                        // the rectangle it grows from (in screen px)
                        readonly property real srcW: fromCC ? 44 : 26
                        readonly property real srcH: fromCC ? 30 : 22
                        readonly property real srcX: fromCC ? ui.width - 64 : wifiPop.mx + 1
                        readonly property real srcY: fromCC ? root.barH + 36 : Math.max(0, (root.barH - 22) / 2)
                        // the rectangle it grows into
                        readonly property real dstX: Math.max(6, Math.min(ui.width - fullW * ps - 8, wifiPop.mx + 14 - fullW * ps / 2))
                        readonly property real dstY: root.barH + 6

                        readonly property bool opening: ui.pop === "wifi" && wifiPopL.status === Loader.Ready
                        // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
                        Spring { id: wifiPopOpenS; target: wifiPop.opening ? 1 : 0; response: wifiPop.opening ? 0.28 : 0.2; animated: !root.reduceMotion }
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

                        PopGlassCtx { barCtx: root; id: wifiPopGlass; pop: wifiPop; fromCC: wifiPop.fromCC; frame: ui; source: ui.glassSrc; fullW: wifiPop.fullW; fullH: wifiPop.fullH }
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
                    BluetoothContent {
                        barRef: root
                        uiRef: ui
                        palRef: pal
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
        readonly property real ps: root.barPopupScale
                        readonly property real fullW: 320
                        readonly property real fullH: root.loaderHeight(btLoad, 120) + 24
                        // the rectangle it grows from (the bar icon, in screen px) and the one it grows into
                        readonly property real srcW: 26
                        readonly property real srcH: 22
                        readonly property real srcX: btPop.mx + 1
                        readonly property real srcY: Math.max(0, (root.barH - srcH) / 2)
                        readonly property real dstX: Math.max(6, Math.min(ui.width - fullW * ps - 8, btPop.mx + 14 - fullW * ps / 2))
                        readonly property real dstY: root.barH + 6

                        readonly property bool opening: ui.pop === "bt" && btPopL.status === Loader.Ready
                        // critically damped spring: macOS popovers settle without overshoot (response 0.28 s open, 0.2 s close)
                        Spring { id: btPopOpenS; target: btPop.opening ? 1 : 0; response: btPop.opening ? 0.28 : 0.2; animated: !root.reduceMotion }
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

                        PopGlassCtx { barCtx: root; id: btPopGlass; pop: btPop; frame: ui; source: ui.glassSrc; fullW: btPop.fullW; fullH: btPop.fullH }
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
                SystemMonitorPopover {
                    id: sysPop
                    barRef: root
                    uiRef: ui
                    panelPalRef: panelPal
                }

                // ═════════ calendar ═════════
                CalendarPopover {
                    id: cal
                    barRef: root
                    uiRef: ui
                    palRef: pal
                    clockRef: clock
                }

                // ═════════ Control Center ═════════
                // No panel behind it: every tile and every button is its own piece of Liquid Glass.
                Loader {
                    id: ccL
                    z: 10
                    asynchronous: true
                    // built on the first open on this screen (ui.onPopChanged), kept afterwards (R3-K1); outside code reaches it
                    // through ccL.item
                    active: false
                    sourceComponent: Component {
                        ControlCenterPanel {
                            barCtx: root
                            uiCtx: ui
                            ccPalCtx: ccPal
                            palCtx: pal
                            hostLoader: ccL
                            wifiContentComp: wifiContent
                            btContentComp: btContent
                        }
                    }
                }
            }
        }

        // ═════════ Window switcher (ALT + TAB) lives in its OWN layer (namespace "macswitch") ═════════
        Loader {
            // created on first use and kept afterwards: this window and its glass backdrop are hidden the whole time otherwise
            active: root.swOpen || root.swEver
            sourceComponent: PanelWindow {
            id: swWin
            screen: perScreen.modelData
            readonly property bool shown: (root.swOpen && ui.toastScreen) || swPanel.opacity > 0
            property bool countedPop: false
            function syncPopCount() {
                if (shown && !countedPop) { countedPop = true; root.popCount += 1; }
                else if (!shown && countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
            }
            visible: shown
            onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is open
            Component.onCompleted: syncPopCount()
            Component.onDestruction: if (countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
            anchors { left: true; right: true; top: true; bottom: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore

            WlrLayershell.namespace: "macswitch"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: (root.swOpen && ui.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

            Item {
                id: swRoot
                anchors.fill: parent
                focus: true

                // releasing ALT switches to the selected app; TAB / SHIFT+TAB / arrows cycle; ESC cancels
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Tab || event.key === Qt.Key_Right) { root.swNext(1); event.accepted = true; }
                    else if (event.key === Qt.Key_Backtab || event.key === Qt.Key_Left) { root.swNext(-1); event.accepted = true; }
                    else if (event.key === Qt.Key_Escape) { root.swCancel(); event.accepted = true; }
                    else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) { root.swCommit(); event.accepted = true; }
                }
                Keys.onReleased: event => {
                    if (event.key === Qt.Key_Alt && !event.isAutoRepeat) { root.swCommit(); event.accepted = true; }
                }

                Loader {
                    id: swBackdrop
                    active: root.backdropLoaded
                    sourceComponent: backdropComp
                    onLoaded: { var it = loaderItem(swBackdrop); it.regionOnly = true;
                                it.hostShown = Qt.binding(function () { return swWin.visible; });
                                it.needed = Qt.binding(function () { return swWin.visible; });
                                it.region = Qt.binding(function () { return Qt.rect(swPanel.x - 96, swPanel.y - 96, swPanel.width + 192, swPanel.height + 192); }); }
                }
                MouseArea { anchors.fill: parent; onPressed: root.swCommit() }      // a click anywhere switches to the selected app

                WindowSwitcherPanel {
                    id: swPanel
                    barRef: root
                    uiRef: ui
                    palRef: pal
                    swRootRef: swRoot
                    swBackdropRef: swBackdrop
                }
            }
            }
        }

        // ═════════ Wallpaper picker (CTRL + ALT + W) lives in its OWN layer (namespace "macwall") ═════════
        Loader {
            // created on first use and kept afterwards: this window and its glass backdrop are hidden the whole time otherwise
            active: root.wpOpen || root.wpEver
            sourceComponent: PanelWindow {
            id: wpWin
            screen: perScreen.modelData
            readonly property bool shown: (root.wpOpen && ui.toastScreen) || wpPanel.opacity > 0
            property bool countedPop: false
            function syncPopCount() {
                if (shown && !countedPop) { countedPop = true; root.popCount += 1; }
                else if (!shown && countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
            }
            visible: shown
            onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is open
            Component.onCompleted: syncPopCount()
            Component.onDestruction: if (countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
            anchors { left: true; right: true; top: true; bottom: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore

            WlrLayershell.namespace: "macwall"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: (root.wpOpen && ui.toastScreen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

            Item {
                id: wpRoot
                anchors.fill: parent
                focus: true
                Component.onCompleted: if (root.wpOpen) { wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); }
                Keys.onEscapePressed: event => { if (root.wpQuery !== "") root.wpQuery = ""; else root.wpOpen = false; event.accepted = true; }
                Connections {
                    target: root
                    function onWpOpenChanged() { if (root.wpOpen) { root.wpQuery = ""; wpGrid.currentIndex = 0; wpGrid.forceActiveFocus(); } }
                    function onWpQueryChanged() {
                        if (wpSearch.text !== root.wpQuery) wpSearch.text = root.wpQuery;
                        wpGrid.currentIndex = 0;
                        wpGrid.positionViewAtBeginning();
                    }
                }

                Loader {
                    id: wpBackdrop
                    active: root.backdropLoaded
                    sourceComponent: backdropComp
                    onLoaded: { var it = loaderItem(wpBackdrop); it.regionOnly = true;
                                it.hostShown = Qt.binding(function () { return wpWin.visible; });
                                it.needed = Qt.binding(function () { return wpWin.visible; });
                                it.region = Qt.binding(function () { return Qt.rect(wpPanel.x - 96, wpPanel.y - 96, wpPanel.width + 192, wpPanel.height + 192); }); }
                }
                MouseArea { anchors.fill: parent; onPressed: root.wpOpen = false }      // click outside closes

                Item {
                    id: wpPanel
                    z: 10
                    width: Math.min(980, wpRoot.width - 120)
                    height: Math.min(640, wpRoot.height - 160)
                    x: Math.round((wpRoot.width - width) / 2)
                    y: Math.round((wpRoot.height - height) / 2)
                    opacity: (root.wpOpen && ui.toastScreen) ? 1 : 0
                    visible: opacity > 0
                    scale: (root.wpOpen && ui.toastScreen) ? 1 : 0.96
                    transformOrigin: Item.Center
                    Behavior on opacity { NumberAnimation { duration: 120 } }
                    Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                    LGlass {
                        barCtx: root
                        anchors.fill: parent
                        backdrop: loaderItem(wpBackdrop)
                        shaderUrl: root.glassShaderUrl
                        liquid: root.liquidActive
                        dark: root.effDark
                        bx: wpPanel.x; by: wpPanel.y
                        cornerR: 28
                        tint: root.glassOpacity
                        thickness: 22
                        strength: 0.75 * root.glassLiquid
                        rim: root.glassRim
                        grain: root.glassGrain
                        blur: root.wpBlur
                        debug: root.glassDebug
                        onShaderError: root.glassState = "failed"
                        rimTint: 1
                        ringW: 1.4
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: 28
                        dark: root.effDark
                        tint: root.menuBorderColor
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
                            color: pal.fg
                            font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                        }
                        Rectangle {
                            id: wpChoose
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            width: 84; height: 30; radius: 10
                            color: wpChooseMa.containsMouse ? pal.btnHover : pal.btnOff
                            Text { anchors.centerIn: parent; text: I18n.tr("Choose\u2026"); color: pal.fg; font.family: root.fontForWeight(Font.Medium, pal.fam); font.pixelSize: 12; font.weight: Font.Medium }
                            MouseArea { id: wpChooseMa; anchors.fill: parent; hoverEnabled: true; onClicked: root.wpPickFolder() }
                        }
                        Rectangle {
                            anchors.left: wpTitle.right; anchors.leftMargin: 18
                            anchors.right: wpChoose.left; anchors.rightMargin: 10
                            anchors.verticalCenter: parent.verticalCenter
                            height: 30; radius: 10
                            color: pal.tile
                            border.width: 1
                            border.color: dirInput.activeFocus ? pal.accent : pal.tileBorder
                            TextInput {
                                id: dirInput
                                anchors.fill: parent
                                anchors.leftMargin: 10; anchors.rightMargin: 10
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                color: pal.fg
                                selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                text: root.wpDirEff
                                onAccepted: { root.wpSetDir(text); wpGrid.forceActiveFocus(); }
                                Connections { target: root; function onWpDirEffChanged() { dirInput.text = root.wpDirEff; } }
                            }
                        }
                    }
                    // ── search + status ──
                    Rectangle {
                        id: wpSearchBox
                        x: 22; y: 54
                        width: Math.min(260, parent.width * 0.4); height: 28; radius: 10
                        color: pal.tile
                        border.width: 1
                        border.color: wpSearch.activeFocus ? pal.accent : pal.tileBorder
                        Glyph { x: 9; anchors.verticalCenter: parent.verticalCenter; width: 13; height: 13; kind: "search"; color: pal.fg2 }
                        TextInput {
                            id: wpSearch
                            anchors.fill: parent
                            anchors.leftMargin: 30; anchors.rightMargin: 26
                            verticalAlignment: TextInput.AlignVCenter
                            clip: true
                            selectByMouse: true
                            color: pal.fg
                            selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                            onTextChanged: if (root.wpQuery !== text) root.wpQuery = text
                            Keys.onDownPressed: wpGrid.forceActiveFocus()
                            Keys.onReturnPressed: {
                                if (root.wpShown.length > 0) { root.wpApply(root.wpShown[Math.max(0, wpGrid.currentIndex)].path); root.wpOpen = false; }
                            }
                            Text {
                                visible: wpSearch.text === "" && !wpSearch.activeFocus
                                anchors.verticalCenter: parent.verticalCenter
                                text: I18n.tr("Search")
                                color: pal.fg3
                                font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                            }
                        }
                        Rectangle {
                            visible: root.wpQuery !== ""
                            anchors.right: parent.right; anchors.rightMargin: 6
                            anchors.verticalCenter: parent.verticalCenter
                            width: 16; height: 16; radius: 8
                            color: pal.btnOff
                            Text { anchors.centerIn: parent; text: "\u00d7"; color: pal.fg; font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 12 }
                            MouseArea { anchors.fill: parent; onClicked: { root.wpQuery = ""; wpGrid.forceActiveFocus(); } }
                        }
                    }
                    Text {
                        id: wpSub
                        anchors.left: wpSearchBox.right; anchors.leftMargin: 14
                        anchors.right: parent.right; anchors.rightMargin: 22
                        y: 54; height: 28
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        text: root.wpStatus !== "" ? root.wpStatus
                              : ((root.wpShown.length === 1 ? I18n.tr("%1 image") : I18n.tr("%1 images")).arg(root.wpShown.length)
                                 + ((root.wallpaperFavs || []).length > 0 ? "  \u00b7  " + I18n.tr("\u2605 first") : "")
                                 + "  \u00b7  " + I18n.tr("Type to search, Enter apply, Space favourite"))
                        color: pal.fg3
                        font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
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
                        model: root.wpShown
                        currentIndex: 0
                        keyNavigationEnabled: true
                        highlightMoveDuration: 0
                        Keys.onPressed: event => {
                            var ok = currentIndex >= 0 && currentIndex < root.wpShown.length;
                            if ((event.key === Qt.Key_Return || event.key === Qt.Key_Enter) && ok) {
                                root.wpApply(root.wpShown[currentIndex].path); root.wpOpen = false; event.accepted = true;
                            } else if (event.key === Qt.Key_Space && ok) {
                                root.wpToggleFav(root.wpShown[currentIndex].path); event.accepted = true;
                            } else if (event.key === Qt.Key_Slash || (event.text.length === 1 && event.text > " " && event.text !== "\u007f"
                                       && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)))) {
                                // typing anywhere starts a search
                                wpSearch.forceActiveFocus();
                                if (event.key !== Qt.Key_Slash) root.wpQuery += event.text;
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
                            readonly property bool cur: modelData.video ? root.wallpaperVideo === modelData.path
                                                                        : (root.wallpaperVideo === "" && root.wallpaperPath === modelData.path)
                            Item {
                                id: wcBox
                                anchors.fill: parent
                                anchors.margins: 5
                                Item {
                                    anchors.fill: parent
                                    // Lightweight rounded thumbnail: a single ShaderEffect samples the decoded image
                                    // and discards the corners, instead of an offscreen layer + MultiEffect mask per tile.
                                    Rectangle { anchors.fill: parent; radius: 12; color: pal.btnOff }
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
                                            font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
                                        }
                                    }
                                    // animated wallpaper: its looping preview plays while hovered or selected
                                    Loader {
                                        anchors.fill: parent
                                        active: wc.modelData.video && wc.modelData.preview !== "" && (wcMa.containsMouse || wc.sel) && root.wpOpen
                                        sourceComponent: Item {
                                            anchors.fill: parent
                                            AnimatedImage {
                                                id: wpTilePreview
                                                anchors.fill: parent
                                                source: root.fileUrl(wc.modelData.preview)
                                                sourceSize.width: Math.max(1, Math.round(wcBox.width * Math.max(1, Screen.devicePixelRatio)))
                                                fillMode: Image.PreserveAspectCrop
                                                asynchronous: true
                                                cache: false
                                                playing: true
                                            }
                                            // live: true because the preview animates; the Loader only exists for the
                                            // one hovered/selected tile, so this is at most one FBO at a time.
                                            ShaderEffectSource {
                                                id: wpTilePreviewTex
                                                sourceItem: wpTilePreview
                                                hideSource: true
                                                live: true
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
                                            font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                                        }
                                    }
                                }
                                // selection / current-wallpaper ring
                                Rectangle {
                                    anchors.fill: parent
                                    radius: 12
                                    color: "transparent"
                                    border.width: wc.sel ? 3 : (wc.cur ? 2 : 0)
                                    border.color: wc.sel ? pal.accent : "white"
                                }
                                MouseArea {
                                    id: wcMa
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    onPositionChanged: wpGrid.currentIndex = wc.index      // real mouse movement only, so the keyboard keeps control
                                    onClicked: { root.wpApply(wc.modelData.path); root.wpOpen = false; }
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
                                        font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 15
                                    }
                                    MouseArea {
                                        id: wcStarMa
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        onClicked: root.wpToggleFav(wc.modelData.path)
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
                        Rectangle { anchors.horizontalCenter: parent.horizontalCenter; width: 4; height: parent.height; radius: 2; color: pal.track; opacity: 0.6 }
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
                            color: wpThumbMa.drag.active ? pal.fg2 : pal.fg3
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
                        visible: root.wpShown.length === 0
                        anchors.centerIn: parent
                        width: parent.width - 80
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: root.wpQuery !== "" ? I18n.tr("No wallpapers match \u201c") + root.wpQuery + "\u201d"
                              : I18n.tr("No images in ") + root.wpDirEff + I18n.tr("\nDrop some in, or pick another folder with Choose\u2026")
                        color: pal.fg2
                        font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13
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
            active: root.osdVisible || root.osdEver
            sourceComponent: PanelWindow {
            id: osdWin
            screen: perScreen.modelData
            readonly property bool shown: ui.toastScreen && (root.osdVisible || levelOsd.opacity > 0)
            property bool countedPop: false
            function syncPopCount() {
                if (shown && !countedPop) { countedPop = true; root.popCount += 1; }
                else if (!shown && countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
            }
            visible: shown
            onShownChanged: syncPopCount()     // keeps the window-geometry poller running while it is up
            Component.onCompleted: syncPopCount()
            Component.onDestruction: if (countedPop) { countedPop = false; root.popCount = Math.max(0, root.popCount - 1); }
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
                    active: root.backdropLoaded
                    sourceComponent: backdropComp
                    onLoaded: { var it = loaderItem(osdBackdrop); it.regionOnly = true;
                                it.hostShown = Qt.binding(function () { return osdWin.visible; });
                                it.needed = Qt.binding(function () { return osdWin.visible; });
                                it.region = Qt.binding(function () { return Qt.rect(levelOsd.x - 96, levelOsd.y - 96, levelOsd.width + 192, levelOsd.height + 192); }); }
                }

                Item {
                    id: levelOsd
                    z: 1000
                    // copy / caps / input / micmute: a smaller capsule sized to its label, concentric padding (glyph inset = vertical inset)
                    readonly property bool copy: !OsdKinds.isLevel(root.osdKind)
                    width: copy ? copyRow.implicitWidth + 2 * 16 + 4 : 256; height: copy ? 48 : 67
                    x: osdRoot.width - width - 22
                    y: root.barH + 14
                    visible: ui.toastScreen && opacity > 0
                    opacity: root.osdVisible ? 1 : 0
                    scale: root.osdVisible ? 1 : 0.94
                    transformOrigin: Item.TopRight
                    Behavior on opacity { NumberAnimation { duration: 160 } }
                    Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
                    LGlass {
                        barCtx: root
                        anchors.fill: parent
                        backdrop: loaderItem(osdBackdrop)
                        shaderUrl: root.glassShaderUrl
                        liquid: root.liquidActive
                        dark: root.effDark
                        bx: levelOsd.x; by: levelOsd.y
                        cornerR: height / 2
                        tint: root.glassOpacity
                        thickness: 22
                        strength: 0.8 * root.glassLiquid
                        rim: root.glassRim
                        grain: root.glassGrain
                        blur: root.glassBlur
                        debug: root.glassDebug
                        onShaderError: root.glassState = "failed"
                        rimTint: 1
                        ringW: 1.4
                        shadowAmt: 0        // no outer drop shadow
                        flatInner: 1        // no darker inner edge shading
                    }
                    MenuBorder {
                        z: 2
                        anchors.fill: parent
                        cornerR: height / 2
                        dark: root.effDark
                        tint: root.menuBorderColor
                        outline: false      // no dark hairline around the capsule
                    }
                    Glyph {
                        visible: !levelOsd.copy
                        x: 20; anchors.verticalCenter: parent.verticalCenter
                        width: 24; height: 24
                        kind: OsdKinds.glyph(root.osdKind)
                        level: root.osdKind !== "volume" ? 3 : (root.osdValue < 0.34 ? 1 : (root.osdValue < 0.67 ? 2 : 3))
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
                                opacity: Math.max(0.28, Math.min(1, root.osdValue * osdBar.n - index) * 0.95)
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
                            visible: root.osdKind !== "input"
                            anchors.verticalCenter: parent.verticalCenter
                            width: 20; height: 20
                            kind: OsdKinds.glyph(root.osdKind) || "clipboard"
                            flag: OsdKinds.glyphFlag(root.osdKind, root.osdValue)
                            color: pal.fg
                        }
                        // input source: the layout's code in a small rounded badge (macOS input-menu style), then its name
                        Rectangle {
                            visible: root.osdKind === "input"
                            anchors.verticalCenter: parent.verticalCenter
                            width: Math.max(26, inputCode.implicitWidth + 10); height: 20; radius: 5
                            color: "transparent"
                            border.width: 1.5; border.color: pal.fg
                            Text {
                                id: inputCode
                                anchors.centerIn: parent
                                text: root.keyboardLayout
                                color: pal.fg
                                font.family: root.fontForWeight(Font.Bold, pal.fam); font.pixelSize: 11; font.weight: Font.Bold
                            }
                        }
                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            text: I18n.tr(OsdKinds.label(root.osdKind, root.osdValue, root.osdText))
                            color: pal.fg
                            font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 14; font.weight: Font.DemiBold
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
            visible: root.spotlightEnabled && openish
            function spotItem() { var su = loaderItem(spotUi); return su ? su.spotItem : null; }
            readonly property bool openish: ui.pop === "spot" || (spotItem() !== null && spotItem().vis > 0)
            // set on the first open: the Spotlight UI (spotUi below) is built then and kept from that point on
            property bool spotEver: false
            onOpenishChanged: { root.popCount += (openish ? 1 : -1); if (!openish) glassGo = false; else spotEver = true; bdLinger = true; }     // keeps the window-geometry poller running while Spotlight is open
            // The windows behind Spotlight only start STREAMING once its open animation is over: starting every window capture
            // (a compositor round trip each) in the middle of the 220 ms pop was what made toggling Spotlight stutter. Until then the
            // backdrop shows the warm single captures (refreshed 4x a second), which is not visible in a half-transparent pop.
            property bool glassGo: false
            property bool bdLinger: false
            readonly property bool bdWarm: openish || bdLinger
            Timer { interval: root.overlayUnloadMs; running: !spotWin.openish && spotWin.bdLinger; onTriggered: spotWin.bdLinger = false }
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
                if (!root.autoContrast || ui.pop === "" || !ui.toastScreen) return;
                var pr = panelRect();
                if (pr) root.measureAround(perScreen.modelData, pr, false);
            }
            Timer { interval: 700; repeat: true; running: root.autoContrast && ui.pop !== "" && ui.toastScreen; onTriggered: spotWin.measureLive() }
            Timer { id: liveKick; interval: 450; onTriggered: spotWin.measureLive() }
            Connections { target: root; function onGlassClientsChanged() { if (ui.pop !== "") liveKick.restart(); } }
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
                    active: root.backdropLoaded && spotWin.bdWarm
                    sourceComponent: backdropComp
                    onLoaded: { var it = loaderItem(spotBackdrop); it.regionOnly = true;
                                it.hostShown = Qt.binding(function () { return spotWin.openish && !root.gaming; });
                                it.needed = Qt.binding(function () { return spotWin.openish; });
                                it.streamOk = Qt.binding(function () { return spotWin.glassGo; });
                                it.region = Qt.binding(function () { var s = spotWin.spotItem(); return s ? Qt.rect(s.x - 128, s.y - 128, s.width + 256, s.height + 256) : Qt.rect(0, 0, 0, 0); }); }
                }
                // auto contrast around Spotlight in-process from its own backdrop (PERF-001)
                ToneProbe {
                    tex: (spotBackdrop.item as Backdrop) ? (spotBackdrop.item as Backdrop).texture : null
                    screen: perScreen.modelData
                    usable: spotWin.openish && !root.backdropDraining
                    Component.onCompleted: root.toneProbeAdd(this)
                    Component.onDestruction: root.toneProbeDrop(this)
                }

                // The Spotlight UI itself is built on its first open on this screen and then kept (startup cost: R4-1). Only the
                // window shell and the auto-contrast timers stay eager (the glass backdrop above loads with each open, see bdWarm). `ui` reaches the search
                // fields through the handles below, which are no-ops while Spotlight was never opened (its fields are empty then).
                Loader {
                    id: spotUi
                    anchors.fill: parent
                    active: ui.pop === "spot" || spotWin.spotEver
                    sourceComponent: Component {
                        SpotlightPanel {
                            barCtx: root
                            uiCtx: ui
                            panelPalCtx: panelPal
                            palCtx: pal
                            spotBackdropCtx: spotBackdrop
                            spotWinCtx: spotWin
                        }
                    }
                }
            }
        }
        }
    }
}
