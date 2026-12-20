// macdock v2 — a macOS-style dock for Hyprland, built on Quickshell. vSuol
//
// Part of the combined macbar + macdock shell (see shell.qml). Keep this file, MacBar.qml, shell.qml and
// liquidglass.frag together in ~/.config/quickshell/MacShell/ and run:  qs -c MacShell
// Pins are saved to ~/.config/macdock/pinned.json once you use "Keep in Dock".
//
// Settings are saved to ~/.config/macdock/settings.json (right-click the dock → Dock Preferences…).
// The settings window is frameless and always opens floating + centred: the shell registers the Hyprland window rule for it
// itself (registerSettingsRule below), so nothing has to be added to the Hyprland config.
//
// Dock style (Dock Preferences → Appearance):
//   Normal Blur         – the original translucent tint; blur comes from the Hyprland layer rule below.
//   Apple Liquid Glass  – real-time refraction shader (liquidglass.frag, next to this file), loaded from the
//                         precompiled liquidglass.frag.qsb shipped beside it.
//                         The backdrop it refracts is the wallpaper + the live windows behind the Dock;
//                         set "wallpaperPath" in settings.json if the wallpaper isn't auto-detected.
//
// Hyprland (Lua) layer rule for the glass:
//   hl.layer_rule({ name = "macdock", match = { namespace = "macdock" },
//                   blur = true, ignore_alpha = 0.2, no_anim = true })

import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl
import "shared/LiquidGlass.js" as LiquidGlass
import "DockLogic.js" as DockLogic
import "SettingsSig.js" as SettingsSig
import "DisplayLayout.js" as DisplayLayout
import "shared"

Scope {
    id: root

    // shared helpers from shell.qml (window geometry poller, wallpaper lookup)
    property var hub: null
    // Glass / launch chatter behind an env gate: one console.log per glass state change, wallpaper probe or resize used to
    // spam the journal on every start. MACSHELL_DOCK_LOG=1 brings the lines back when debugging.
    readonly property bool dockLog: Quickshell.env("MACSHELL_DOCK_LOG") === "1"
    function dlog(a, b, c, d) { if (root.dockLog) console.log(a, b, c, d); }
    function marginTopOf(w) { var m = w ? w.margins : null; return m ? Number(m.top || 0) : 0; }
    function loaderItem(ld) { return ld ? ld.item : null; }
    property bool dockEnabled: true      // false = no Dock at all (settings window stays available)
    property bool settingsEnabled: true  // false = keep the System Settings window closed
    property bool desktopIcons: true     // show files, folders and .desktop shortcuts from the XDG Desktop directory
    property int desktopIconSize: 48     // Desktop icon size in logical pixels
    property var bar: hub ? hub.bar : null
    Connections {
        target: root.bar
        function onDarkModeChanged() {
            if (root.darkMode !== root.bar.darkMode) root.darkMode = root.bar.darkMode;
        }
        function onAppearanceModeChanged() {
            if (root.appearanceMode !== root.bar.appearanceMode) root.appearanceMode = root.bar.appearanceMode;
        }
    }
    property string userName: Quickshell.env("USER") || ""
    property bool userNameTried: false
    function ensureUserName() {
        if (userNameTried) return;
        userNameTried = true;
        userNameProc.running = true;
    }

    function openTerminalCommand(command) {
        var preferred = bar && bar.terminal ? bar.terminal : "kitty";
        Quickshell.execDetached(["sh", "-c",
            "for t in \"$1\" kitty foot alacritty wezterm konsole xterm; do " +
            "  [ -n \"$t\" ] && command -v \"$t\" >/dev/null 2>&1 || continue; " +
            "  exec \"$t\" -e sh -c 'eval \"$1\"; echo; printf \"Done. Press Enter to close \"; read -r _' sh \"$2\"; " +
            "done; " +
            "if command -v gnome-terminal >/dev/null 2>&1; then exec gnome-terminal -- sh -c 'eval \"$1\"; echo; printf \"Done. Press Enter to close \"; read -r _' sh \"$2\"; fi; " +
            "notify-send 'MacShell' 'No terminal emulator found for the sudo command' 2>/dev/null || true",
            "sh", preferred, command]);
    }

    // ═════ Displays: main display + resolution / refresh, with a macOS-style "keep or revert" safety net ═════
    property var displays: ({ primary: "", modes: {}, profiles: [], activeProfile: "" })   // saved in ~/.config/macshell/displays.json
    property var monList: []                                  // hyprctl monitors all (live)
    property int revertLeft: 0
    // Optional test/preview source for the monitor list (used by the headless screenshot run):
    // MACSHELL_MONITORS_MOCK=/path/to/monitors.json shows a fake arrangement without touching the real outputs.
    readonly property string monitorsMock: Quickshell.env("MACSHELL_MONITORS_MOCK") || ""
    FileView {
        id: dispFile
        path: Quickshell.env("HOME") + "/.config/macshell/displays.json"
        atomicWrites: true
        printErrors: false
        property string lastWritten: ""
        onLoaded: {
            try { root.displays = root.normalizeDisplays(JSON.parse(text())) } catch (e) {}
            lastWritten = text()
            root.applySavedModes()
        }
    }
    function normalizeDisplays(d) {
        d = d && typeof d === "object" ? d : {}
        return {
            primary: typeof d.primary === "string" ? d.primary : "",
            modes: d.modes && typeof d.modes === "object" ? d.modes : {},
            profiles: Array.isArray(d.profiles) ? d.profiles.map(function (p) { return DisplayLayout.normalizeProfile(p) }).filter(function (p) { return p !== null }) : [],
            activeProfile: typeof d.activeProfile === "string" ? d.activeProfile : ""
        }
    }
    // Diff-gated write: the file is only touched when something actually changed.
    function saveDisplays() {
        var s = JSON.stringify(root.displays, null, 2)
        if (s === dispFile.lastWritten) return
        dispFile.lastWritten = s
        dispFile.setText(s)
    }
    property bool monRefreshPending: false
    function refreshMons() { if (!monListProc.running) monListProc.running = true; else monRefreshPending = true }
    Process {
        id: monListProc
        command: root.monitorsMock !== "" ? ["cat", root.monitorsMock] : ["hyprctl", "-j", "monitors", "all"]
        stdout: StdioCollector { onStreamFinished: {
            try { root.monList = JSON.parse(text); } catch (e) {}
            if (root.savedModesPending) { root.savedModesPending = false; root.applySavedModes(true); }
            if (root.monRefreshPending) { root.monRefreshPending = false; root.refreshMons(); }
        } }
    }
    // saved entry: legacy "WxH@Hz" string or { mode, position, scale, transform, enabled, vrr }.
    // Missing fields fall back to the live monitor, then to a safe default, so rotation / disabled / VRR survive a restart.
    function normalizeModeEntry(entry, liveMon) {
        var e = typeof entry === "string" ? { mode: entry } : (entry || {});
        var enabled = e.enabled !== false;
        var mode = typeof e.mode === "string" ? e.mode : "";
        if (!/^[A-Za-z0-9.@]+$/.test(mode)) { if (enabled) return null; mode = ""; }
        var pos = typeof e.position === "string" && /^(auto|-?[0-9]+x-?[0-9]+)$/.test(e.position) ? e.position
                : (liveMon ? liveMon.x + "x" + liveMon.y : "auto");
        var sc = typeof e.scale === "number" && e.scale > 0 ? e.scale : (liveMon && liveMon.scale > 0 ? liveMon.scale : 1);
        var tr = Number.isInteger(e.transform) && e.transform >= 0 && e.transform <= 7 ? e.transform
               : (liveMon && Number.isFinite(liveMon.transform) ? liveMon.transform : 0);
        var vrr = Number.isInteger(e.vrr) && e.vrr >= 0 && e.vrr <= 2 ? e.vrr : (liveMon && liveMon.vrr ? 1 : 0);
        return { enabled: enabled, mode: mode, position: pos, scale: sc, transform: tr, vrr: vrr };
    }
    Timer { id: monRefreshSoon; interval: 700; onTriggered: root.refreshMons() }
    // Display changes are staged by stageArrangement() below; if the user does not press "Keep Changes"
    // within 15 s this timer fires and rolls the whole arrangement back on its own.
    Timer {
        id: revertTimer; interval: 1000; repeat: true
        onTriggered: { root.revertLeft--; if (root.revertLeft <= 0) root.revertDisplayChanges(); }
    }
    property bool savedModesPending: false
    function applySavedModes(retried) {
        var mm = displays.modes || {};
        // live positions/scales are needed for legacy entries: wait for the first monitor list (once)
        if (!retried && Object.keys(mm).length > 0 && monList.length === 0) { savedModesPending = true; refreshMons(); return; }
        var layout = {};
        for (var k in mm) {
            if (!/^[A-Za-z0-9._-]+$/.test(k)) continue;
            var lm = null;
            for (var i = 0; i < monList.length; i++) if (monList[i].name === k) lm = monList[i];
            var e = normalizeModeEntry(mm[k], lm);
            if (e) layout[k] = e;
        }
        if (Object.keys(layout).length > 0) applyLayout(layout);
        if (displays.primary) root.monitorPrimary = displays.primary;
        refreshMons();
    }
    property string monitorPrimary: ""
    function setPrimary(name) {
        var d = displays;
        displays = { primary: name, modes: d.modes || {}, profiles: d.profiles || [], activeProfile: d.activeProfile || "" };
        saveDisplays();
        monitorPrimary = name;
        root.monitor = name;                                         // the Dock lives on the main display
    }

    // ═════ Display arrangement + profiles: canvas draft, staged apply, 15 s revert, Work/Gaming/TV ═════
    property var pendingLayout: null          // staged monitor layout (null = nothing pending)
    property var pendingBar: null            // staged bar state { enabled, autoHide }
    property var pendingDock: null           // staged dock state { enabled, autoHide }
    function barState() { return { enabled: !!(bar && bar.barEnabled), autoHide: !!(bar && bar.barAutoHide !== "never") } }
    function dockState() { return { enabled: root.dockEnabled, autoHide: root.hideMode !== "never" } }
    function monitorLayout() {
        var out = {}, l = root.monList || [];
        for (var i = 0; i < l.length; i++) {
            var m = l[i], name = DisplayLayout.sanitizeName(m.name);
            if (!name) continue;
            out[name] = {
                enabled: !m.disabled,
                mode: DisplayLayout.currentModeOf(m),
                position: (Number(m.x) || 0) + "x" + (Number(m.y) || 0),
                scale: m.scale > 0 ? m.scale : 1,
                transform: Number(m.transform || 0) % 4,
                vrr: m.vrr ? 1 : 0
            };
        }
        return out;
    }
    function applyLayout(layout) {
        var code = DisplayLayout.buildEval(layout, Object.keys(layout || {}));
        if (code === "") return;
        Quickshell.execDetached(DisplayLayout.applyArgv(code));
        monRefreshSoon.restart();
    }
    function applyChrome(barS, dockS) {
        if (barS) {
            if (bar) { bar.barEnabled = !!barS.enabled; bar.barAutoHide = barS.autoHide ? "always" : "never"; }
        }
        if (dockS) {
            root.dockEnabled = !!dockS.enabled;
            root.hideMode = dockS.autoHide ? "smart" : "never";
        }
    }
    // Stage a whole arrangement (monitors + bar + dock) and start the keep/revert countdown.
    function stageArrangement(layout, barS, dockS, label) {
        if (pendingLayout === null) {
            pendingPrevLayout = monitorLayout();
            pendingPrevBar = barState();
            pendingPrevDock = dockState();
        }
        pendingLayout = layout;
        pendingBar = barS || barState();
        pendingDock = dockS || dockState();
        pendingLabel = label || "";
        applyLayout(layout);
        applyChrome(pendingBar, pendingDock);
        revertLeft = 15;
        revertTimer.restart();
    }
    property var pendingPrevLayout: null
    property var pendingPrevBar: null
    property var pendingPrevDock: null
    property string pendingLabel: ""
    function keepDisplayChanges() {
        revertTimer.stop();
        var d = displays, mm = {}, old = d.modes || {};
        if (pendingLayout !== null) {
            for (var k in old) mm[k] = old[k];
            for (var n in pendingLayout) {
                var e = pendingLayout[n];
                mm[n] = { mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, enabled: e.enabled, vrr: e.vrr };
            }
            displays = { primary: d.primary || "", modes: mm, profiles: d.profiles || [], activeProfile: d.activeProfile || "" };
            saveDisplays();
        }
        pendingLayout = null; pendingBar = null; pendingDock = null;
        pendingPrevLayout = null; pendingPrevBar = null; pendingPrevDock = null; pendingLabel = "";
    }
    function revertDisplayChanges() {
        revertTimer.stop();
        if (pendingPrevLayout !== null) applyLayout(pendingPrevLayout);
        if (pendingPrevBar !== null) applyChrome(pendingPrevBar);
        if (pendingPrevDock !== null) applyChrome(null, pendingPrevDock);
        pendingLayout = null; pendingBar = null; pendingDock = null;
        pendingPrevLayout = null; pendingPrevBar = null; pendingPrevDock = null; pendingLabel = "";
    }
    // Built-in templates are generated from the live monitors so they fit whatever is plugged in.
    function builtinProfiles() {
        return [
            DisplayLayout.preset("work", monList, monitorPrimary || root.monitor),
            DisplayLayout.preset("gaming", monList, monitorPrimary || root.monitor),
            DisplayLayout.preset("tv", monList, monitorPrimary || root.monitor)
        ];
    }
    function allProfiles() {
        var out = builtinProfiles(), custom = displays.profiles || [];
        for (var i = 0; i < custom.length; i++) {
            var c = DisplayLayout.normalizeProfile(custom[i]);
            if (c) out.push(c);
        }
        return out;
    }
    function findProfile(id) {
        var all = allProfiles();
        for (var i = 0; i < all.length; i++) if (all[i] && all[i].id === id) return all[i];
        return null;
    }
    function activeDisplayProfile() {
        return DisplayLayout.activeProfileId(allProfiles(), monList, barState(), dockState());
    }
    function applyDisplayProfile(id) {
        var p = findProfile(id);
        if (!p) return;
        var layout = {};
        for (var n in p.monitors) {
            var e = p.monitors[n];
            layout[n] = { enabled: e.enabled, mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, vrr: e.vrr };
        }
        stageArrangement(layout, p.bar, p.dock, p.name);
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: d.profiles || [], activeProfile: id };
        saveDisplays();
    }
    function saveCurrentAsProfile(name) {
        var clean = String(name || "").trim();
        if (!clean) return "";
        var id = "custom-" + clean.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32);
        if (id === "custom-") id = "custom-" + Date.now();
        var existing = findProfile(id);
        if (existing && existing.builtin) id += "-" + Date.now();
        var p = DisplayLayout.profileFromState(id, clean, monList, barState(), dockState());
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.upsertProfile(d.profiles || [], p), activeProfile: id };
        saveDisplays();
        return id;
    }
    function renameDisplayProfile(id, name) {
        var p = findProfile(id);
        if (!p || p.builtin) return;
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.renameProfile(d.profiles || [], id, name), activeProfile: d.activeProfile || "" };
        saveDisplays();
    }
    function deleteDisplayProfile(id) {
        var p = findProfile(id);
        if (!p || p.builtin) return;
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.removeProfile(d.profiles || [], id), activeProfile: d.activeProfile === id ? "" : (d.activeProfile || "") };
        saveDisplays();
    }
    Process {
        id: userNameProc
        command: ["sh", "-c", "n=$(getent passwd \"$USER\" | cut -d: -f5 | cut -d, -f1); printf '%s' \"${n:-$USER}\""]
        stdout: StdioCollector { onStreamFinished: if (text.trim() !== "") root.userName = text.trim() }
    }
    readonly property bool captureCut: hub ? hub.captureCut : false
    readonly property bool glassHold: hub ? hub.glassHold : false          // windows opening / closing: the glass's live captures pause, source stays attached
    readonly property bool previewHold: hub ? hub.previewHold : false
    readonly property bool captureHold: hub ? hub.captureHold : false     // windows opening / closing: the dock PREVIEW capture stops (source released 0.5 s later); the glass is not affected
    // appearance values shared by Dock and Menu Bar
    function setLookKey(k, v) {
        switch (k) {
            case "glassOpacity": root.glassOpacity = v; if (bar) bar.glassOpacity = v; break;
            case "accent": root.accent = v; if (bar) bar.accent = v; break;
            case "glassBlur": root.glassBlur = v; if (bar) bar.glassBlur = v; break;
            case "glassLiquid": root.glassLiquid = v; if (bar) bar.glassLiquid = v; break;
            case "fontFamily": root.fontFamily = v; if (bar) bar.fontFamily = v; break;
            default: return false;
        }
        return true;
    }
    function setLook(k, v) { root.setLookKey(k, v); }
    // Appearance: the Menu Bar resolves "auto" (light by day, dark by night) and keeps both windows in step
    function setAppearance(mode) {
        if (["light", "dark", "auto"].indexOf(mode) < 0) return;
        appearanceMode = mode;
        if (mode === "auto") {
            var h = new Date().getHours();
            darkMode = bar && bar.autoIsDark ? bar.autoIsDark() : (h < 7 || h >= 19);
        } else darkMode = mode === "dark";
        // Update this window first so its palette reacts immediately, then keep the Menu Bar in sync.
        if (bar && bar.setAppearance) {
            bar.setAppearance(mode);
            appearanceMode = mode;
            darkMode = bar.darkMode;
        }
    }

    // ───────────── CONFIG ───────────── Lachowski
    property string monitor: ""          // "" = every monitor, or e.g. "DP-1"
    property int iconSize: 52
    property real magnification: 1.7     // peak icon scale
    property int spacing: 6
    property int hPad: 10
    property int topPad: 8
    property int bottomPad: 9            // room under icons (running dots live here)
    property int cornerRadius: 18
    readonly property real uiS: bar ? bar.uiScale : 1      // UI scale (Settings → Menu Bar): Settings / About windows follow it
    property int margin: 6
    property bool darkMode: true
    // the dock keeps one fixed look (dark): switching the system between Light and Dark does not change its colours
    readonly property bool dockDark: true
    property string appearanceMode: "dark"      // light | dark | auto (kept in step with the Menu Bar, see setAppearance)
    property string dockStyle: "liquid"   // "blur" = Normal Blur, "liquid" = Apple Liquid Glass (the Tahoe default)
    // Liquid Glass tuning (settings.json): rim = edge highlight, grain = noise, liquid = refraction depth
    property real glassRim: 0.45
    property real glassGrain: 0.03
    property real glassLiquid: 1.0
    // The Dock's own real-time switch (Dock Preferences -> Appearance). It used to follow the Menu Bar's "Real-time glass" toggle, which is OFF by
    // default, so the Dock glass was a 15 fps, pause-while-windows-open snapshot unless that was found and switched on.
    property bool glassLive: true
    readonly property bool glassRT: glassLive
    property real glassBlur: 5            // Liquid Glass backdrop blur radius, px (settings slider)
    readonly property real dockBlurBoost: 8    // extra px of blur added on top of glassBlur for the Dock glass only
    property bool glassDebug: false       // settings.json only: draw the raw Liquid Glass backdrop texture
    property string wallpaperPath: ""    // optional override for the wallpaper the Liquid Glass refracts
    property real glassOpacity: 0.42     // 0 = fully clear; below the layerrule's ignore_alpha (0.2) the blur turns off
    // "smart"  = hide while a non-floating window is open on that monitor's workspace
    // "always" = always auto-hide, "never" = always visible and reserves space
    property string hideMode: "smart"
    property bool showTrash: true
    property string fontFamily: "Open Runde"  // bundled in assets/fonts (shell.qml loads it); falls back to the system font if missing
    readonly property string boldFontFamily: hub && hub.boldFontFamily ? hub.boldFontFamily : "Open Runde Semibold"
    // Open Runde: bold text uses its Semibold face; another selected font keeps its own family (and real bold weight)
    function fontForWeight(weight, regularFamily) { return (Number(weight) >= Font.DemiBold && regularFamily === "Open Runde") ? boldFontFamily : regularFamily; }
    onFontFamilyChanged: if (fontFamily.indexOf("Inter") === 0) fontFamily = "Open Runde"
    property bool magnificationEnabled: true
    property bool showLabels: true       // hover tooltips
    property bool showIndicators: true   // dots under running apps
    property bool showRunningApps: true   // icons for running apps that aren't pinned. might want it off for pinned-only Dock.
    onShowRunningAppsChanged: scheduleRebuild()
    property bool iconTile: true   // rounded tile with the icon's dominant color and a light edge behind each icon. could be turned off if somebody prefer the old look.
    readonly property real iconRim: 1.0   // strength of the edge light. fixed value.
    readonly property real iconEdge: 2.0   // how soft the icon edge is. fixed value.
    readonly property real iconScale: 1.0   // how big the icon is inside its cell. fixed at 1.
    readonly property string iconShape: "rounded"   // only rounded here.
    readonly property real iconCorner: 0.245   // corner radius as a fraction of the icon width. 0.245 is probably close to the usual icon corner.
    readonly property real iconPower: iconShape === "squircle" ? 5.0 : 2.0
    readonly property vector4d iconRadii: Qt.vector4d(iconCorner, iconCorner, iconCorner, iconCorner)
    property bool bounceOnLaunch: true
    property bool showThumbs: true       // open windows get a live preview cell next to the Trash
    property bool windowCapture: true    // live window capture for those previews (off: the cells show the app icon, nothing is captured). Liquid Glass is not affected
    property string minimizeEffect: "genie" // genie | fade | instant (built-in MinimizeFx)
    property real minimizeSpeed: 0.42       // Genie duration in seconds (0.2 .. 1.2)
    property bool minimizeToAppIcon: true    // macOS "Minimize windows into application icon"; off: each minimized window keeps its own tile before the Trash
    property int hideDelay: 450          // ms before the dock hides after the pointer leaves
    readonly property var accentChoices: [
        { name: "Blue",     c: "#0a84ff" }, { name: "Purple", c: "#bf5af2" },
        { name: "Pink",     c: "#ff375f" }, { name: "Red",    c: "#ff453a" },
        { name: "Orange",   c: "#ff9f0a" }, { name: "Yellow", c: "#ffd60a" },
        { name: "Green",    c: "#30d158" }, { name: "Graphite", c: "#8e8e93" }
    ]
    property color accent: "#0A84FF"     // menu highlight (macOS blue)
    // Dock icon tint: every icon is re-coloured with one colour (works with any icon pack)
    property bool iconTint: false
    property string iconTintColor: "#0a84ff"
    property real iconTintStrength: 1.0
    readonly property var tintChoices: [
        { name: "Blue",     c: "#0a84ff" }, { name: "Purple", c: "#bf5af2" }, { name: "Pink",  c: "#ff375f" },
        { name: "Red",      c: "#ff453a" }, { name: "Orange", c: "#ff9f0a" }, { name: "Yellow", c: "#ffd60a" },
        { name: "Green",    c: "#30d158" }, { name: "Teal",   c: "#40c8e0" }, { name: "Graphite", c: "#8e8e93" },
        { name: "White",    c: "#ffffff" }, { name: "Black",  c: "#1c1c1e" }
    ]
    readonly property var defaultPinned: [
        "org.gnome.Nautilus", "org.kde.dolphin", "thunar",
        "firefox", "zen", "chromium", "google-chrome",
        "kitty", "com.mitchellh.ghostty", "Alacritty", "foot",
        "code", "discord", "spotify", "steam", "obsidian"
    ]   // used until you change pins from the dock; unknown ids are skipped
    property var pinned: defaultPinned
    // ──────────────────────────────────

    // grouped like macOS System Settings (sec = sidebar section; a gap is drawn between sections)
    readonly property var settingsPanes: [
        // 1 · Connectivity
        { id: "wifi",       sec: 1, name: "Wi-Fi",           wg: "wifi",       c1: "#3D9BFF", c2: "#0A6CFF", keys: "wireless network internet ssid join" },
        { id: "bluetooth",  sec: 1, name: "Bluetooth",       wg: "bluetooth",  c1: "#3D9BFF", c2: "#0A6CFF", keys: "devices pair headphones mouse keyboard" },
        { id: "network",    sec: 1, name: "Network",         wg: "ethernet",   c1: "#3D9BFF", c2: "#0A6CFF", keys: "ethernet ip address vpn tailscale connection" },
        // 2 · System
        { id: "general",    sec: 2, name: "General",         glyph: "behavior", c1: "#8E8E93", c2: "#636366", keys: "language shell enable disable dock menu bar panel show hide off on" },
        { id: "storage",    sec: 2, name: "Storage",         wg: "disk",       c1: "#8E8E93", c2: "#636366", keys: "disk space cleanup trash cache usage breakdown" },
        { id: "sysupdate",  sec: 2, name: "Software Update", wg: "refresh",    c1: "#8E8E93", c2: "#636366", keys: "updates packages pacman apt dnf upgrade macshell" },
        { id: "datetime",   sec: 2, name: "Date & Time",     wg: "clock",      c1: "#8E8E93", c2: "#636366", keys: "timezone ntp clock 24 hour date format" },
        { id: "loginitems", sec: 2, name: "Login Items",     wg: "play",       c1: "#8E8E93", c2: "#636366", keys: "autostart startup background services xdg" },
        { id: "sharing",    sec: 2, name: "Sharing",         wg: "ethernet",   c1: "#3D9BFF", c2: "#0A6CFF", keys: "ssh samba smb screen sharing wayvnc remote iphone ipad mirroring airplay uxplay" },
        { id: "accessibility", sec: 2, name: "Accessibility", wg: "smile",     c1: "#0A84FF", c2: "#0055D4", keys: "zoom cursor size reduce motion contrast filter" },
        { id: "appearance", sec: 2, name: "Appearance",      glyph: "appearance", c1: "#3A3A3C", c2: "#1C1C1E", keys: "theme dark light auto mode accent color glass liquid apple style blur font spotlight top bar menus" },
        { id: "wallpaper",  sec: 2, name: "Wallpaper",       glyph: "wallpaper", c1: "#5AC8FA", c2: "#007AFF", keys: "wallpaper background picture image video animated live motion desktop dynamic" },
        { id: "displays",   sec: 2, name: "Displays",        wg: "sun",        c1: "#3D9BFF", c2: "#0A6CFF", keys: "brightness night shift monitor resolution refresh scale" },
        { id: "battery",    sec: 2, name: "Battery",         wg: "bolt",       c1: "#4CD964", c2: "#28A745", keys: "power energy charge profile performance game mode gaming fullscreen" },
        // 3 · Desktop
        { id: "dock",       sec: 3, name: "Desktop & Dock",  glyph: "dock",     c1: "#2C2C2E", c2: "#1C1C1E", keys: "size icon magnification zoom spacing margin distance corner radius round square edge hide auto labels indicators bounce trash monitor preview app switcher alt tab titlebar titlebars traffic lights minimize genie animation mission control expose stage manager hot corners tiling snap reveal desktop multitasking quick note" },
        { id: "menubar",    sec: 3, name: "Menu Bar",        glyph: "menubar",  c1: "#3D9BFF", c2: "#0A6CFF", keys: "panel bar height clock date seconds 24 hour battery tray search spotlight week monday style liquid bluetooth screenshots" },
        { id: "controlcenter", sec: 3, name: "Control Center", wg: "cc",       c1: "#8E8E93", c2: "#636366", keys: "modules tiles controls" },
        { id: "widgets",    sec: 3, name: "Widgets",         glyph: "widgets",  c1: "#FF9F0A", c2: "#FF7A00", keys: "desktop widgets weather clock calendar player image photo gif sysmon reminders batteries notes photos alarms stocks add remove arrange edit size temperature fahrenheit celsius city location" },
        // 4 · Notifications & Sound
        { id: "notifications", sec: 4, name: "Notifications", wg: "bell",      c1: "#FF5E57", c2: "#E8342A", keys: "alerts banners popups do not disturb screenshot" },
        { id: "sound",      sec: 4, name: "Sound",           wg: "speaker",    c1: "#FF5E7E", c2: "#E8344F", keys: "volume output input microphone speakers headphones effects ui sounds" },
        { id: "transcribe", sec: 4, name: "Transcription",   wg: "mic",        c1: "#7D7AFF", c2: "#5856D6", keys: "live transcription dictation audio call recap cohere whisper microphone summary notes locally on device" },
        { id: "focus",      sec: 4, name: "Focus",           wg: "moon",       c1: "#7D7AFF", c2: "#5856D6", keys: "do not disturb keep awake sleep" },
        // 5 · Security & Accounts
        { id: "privacy",    sec: 5, name: "Privacy & Security", wg: "lock",    c1: "#3D9BFF", c2: "#0A6CFF", keys: "permissions camera mic firewall ufw portal security" },
        { id: "lockscreen", sec: 5, name: "Lock Screen",     wg: "lock",       c1: "#3A3A3C", c2: "#1C1C1E", keys: "lock password album lyrics media clock" },
        { id: "users",      sec: 5, name: "Users & Groups",  wg: "smile",      c1: "#3D9BFF", c2: "#0A6CFF", keys: "account user name picture avatar" },
        // 6 · Input & Printers
        { id: "keyboard",   sec: 6, name: "Keyboard",        wg: "keyboard",   c1: "#A7A7AD", c2: "#7C7C82", keys: "repeat rate delay layout typing" },
        { id: "mouse",      sec: 6, name: "Mouse",           wg: "mouse",      c1: "#A7A7AD", c2: "#7C7C82", keys: "tracking speed scroll natural" },
        { id: "trackpad",   sec: 6, name: "Trackpad",        wg: "trackpad",   c1: "#A7A7AD", c2: "#7C7C82", keys: "tap click natural scroll touchpad gestures" },
        { id: "printers",   sec: 6, name: "Printers & Scanners", wg: "print",  c1: "#A7A7AD", c2: "#7C7C82", keys: "cups print queue scanner lpstat" },
        // 7 · Apps & About
        { id: "apps",       sec: 7, name: "Applications",    glyph: "apps",     c1: "#FFB340", c2: "#FF9500", keys: "pinned apps keep remove reset dock" },
        { id: "about",      sec: 7, name: "About",           glyph: "about",    c1: "#A7A7AD", c2: "#7C7C82", keys: "version reset config folder macdock macbar macshell" }
    ]

    // Create Settings on its first open via URL so QML does not compile SettingsWindow.qml at shell startup.
    LazyLoader {
        id: prefsLoader
    }
    // untyped on purpose: an `as SettingsWindowHost` cast makes QML compile the host and SettingsWindow.qml at startup
    readonly property var prefsWindow: { var host = root.loaderItem(prefsLoader); return host ? host.window : null; }
    // a closed Settings window is destroyed 45 s later so its window, GL context and textures do not stay resident
    readonly property bool prefsShown: !!prefsWindow && prefsWindow.visible
    onPrefsShownChanged: if (prefsShown) prefsUnloadT.stop(); else prefsUnloadT.restart()
    Timer { id: prefsUnloadT; interval: 45000; onTriggered: if (!root.prefsShown) prefsLoader.active = false }

    property string dockPosition: "bottom"     // "bottom" | "left" | "right"
    readonly property bool isVertical: DockLogic.isVerticalPosition(dockPosition)
    property bool showBadges: true
    property bool showRecentApps: true
    property int maxRecentApps: 3
    property var recentApps: []
    property var dockFolders: [{ path: Quickshell.env("HOME") + "/Downloads", name: "Downloads", view: "fan" }]
    property var badgeOverrides: ({})
    property var prevRunningKeys: ({})

    function setBadgeOverride(appName, count) {
        var k = String(appName || "").trim().toLowerCase();
        if (!k) return;
        var next = {};
        for (var bk in badgeOverrides) next[bk] = badgeOverrides[bk];
        var n = parseInt(count, 10) || 0;
        if (n <= 0) delete next[k]; else next[k] = n;
        badgeOverrides = next;
    }
    function addDockFolder(path, view) {
        var home = Quickshell.env("HOME") || "";
        var list = DockLogic.normalizeFolders((dockFolders || []).concat([{ path: path, view: view || "fan" }]), home);
        dockFolders = list;
        scheduleRebuild();
    }
    function removeDockFolder(path) {
        var clean = DockLogic.expandHome(path, Quickshell.env("HOME") || "");
        dockFolders = (dockFolders || []).filter(function (f) { return f.path !== clean; });
        scheduleRebuild();
    }
    function setDockFolderView(path, view) {
        var clean = DockLogic.expandHome(path, Quickshell.env("HOME") || "");
        dockFolders = (dockFolders || []).map(function (f) {
            return f.path === clean ? { path: f.path, name: f.name, view: view } : f;
        });
        scheduleRebuild();
    }
    function removeRecentApp(key) {
        var k = String(key || "").toLowerCase();
        recentApps = (recentApps || []).filter(function (x) { return x !== k; });
        scheduleRebuild();
    }

    // ── Dock Folder Stack listing (runs only when user clicks a Dock folder) ──
    property var stackFolder: null       // { path, name, view }
    property var stackItems: []
    property bool stackLoading: false
    property string stackScreen: ""
    property string stackRequestPath: ""     // the folder the current listing belongs to; stale runs are dropped
    property real stackAnchorX: 0
    property real stackAnchorY: 0
    Process {
        id: stackListProc
        property string targetPath: ""
        command: ["sh", "-c", "printf 'P:%s\\n' \"$1\"; cd \"$1\" 2>/dev/null || exit 0; find . -maxdepth 1 -mindepth 1 -printf '%T@\\t%Y\\t%f\\0' 2>/dev/null | sort -zrn | head -zn 36", "sh", targetPath]
        stdout: StdioCollector {
            onStreamFinished: {
                // the listing carries its own folder path, so a displaced run's late output can never be parsed
                // against the folder that was opened after it
                var nl = text.indexOf("\n"), p = stackListProc.targetPath, body = text;
                if (nl >= 0 && text.substring(0, 2) === "P:") { p = text.substring(2, nl); body = text.substring(nl + 1); }
                if (p !== root.stackRequestPath) return;
                root.stackItems = DockLogic.parseFolderListing(body, p);
                root.stackLoading = false;
            }
        }
    }
    function openFolderStack(folder, screenName, ax, ay) {
        if (!folder || !folder.path) return;
        if (stackFolder && stackFolder.path === folder.path && stackScreen === screenName) {
            stackFolder = null;
            return;
        }
        stackFolder = folder;
        stackScreen = screenName || "";
        stackAnchorX = ax || 0;
        stackAnchorY = ay || 0;
        stackItems = [];
        stackLoading = true;
        stackRequestPath = folder.path;
        stackListProc.running = false;
        stackListProc.targetPath = folder.path;
        stackListProc.running = true;
    }
    function closeFolderStack() { stackFolder = null; }

    function openFilesWithApp(item, paths) {
        if (!item || !Array.isArray(paths) || paths.length === 0) return;
        var ent = null;
        var rid = item.appId || item.key;
        try { ent = DesktopEntries.byId(rid); } catch (e) {}
        if (!ent && DesktopEntries.heuristicLookup) { try { ent = DesktopEntries.heuristicLookup(item.key); } catch (e2) {} }
        // the parsed argv as it is (no join + sh -c: that re-split arguments with spaces and ran shell syntax again)
        var cmd = [];
        if (ent && ent.command) for (var i = 0; i < ent.command.length; i++) cmd.push(String(ent.command[i]));
        var args = DockLogic.buildOpenFilesArgs(cmd, paths);
        if (args) Quickshell.execDetached(args);
    }
    function dropFilesOnApp(appKey, paths) {
        var it = itemMap[appKey];
        if (!it) return;
        var clean = DockLogic.normalizeLocalPaths(paths);
        if (clean.length === 0) return;
        if (it.special === "folder" && it.folderPath) {
            Quickshell.execDetached(["sh", "-c", "d=\"$1\"; shift; for f in \"$@\"; do [ \"$f\" = \"$d\" ] && continue; b=$(basename -- \"$f\"); stem=\"$b\"; ext=\"\"; case \"$b\" in *.*) stem=\"${b%.*}\"; ext=\".${b##*.}\";; esac; n=\"$b\"; i=2; while [ -e \"$d/$n\" ] || [ -L \"$d/$n\" ]; do n=\"$stem $i$ext\"; i=$((i+1)); done; mv -n -- \"$f\" \"$d/$n\"; done", "sh", it.folderPath].concat(clean));
            return;
        }
        openFilesWithApp(it, clean);
    }
    function appDropHit(screenName, sx, sy) {
        var p = trashProbes[screenName];
        return (p && typeof p.appDropHit === "function") ? p.appDropHit(sx, sy) : "";
    }
    function appDropArm(screenName, key) {
        var p = trashProbes[screenName];
        if (p) p.dropAppKey = String(key || "");
    }

    readonly property real effMag: magnificationEnabled ? magnification : 1
    // hover labels and the right-click menu scale with the Dock (52 px icons = the reference size)
    readonly property real labelK: Math.max(0.7, Math.min(2.2, iconSize / 52))
    readonly property int bgHeight: iconSize + topPad + bottomPad
    readonly property int sepWidth: 9
    readonly property real magRadius: (iconSize + spacing) * 2.6
    readonly property int menuRoom: 300
    readonly property int dockHeight: Math.ceil(margin + bgHeight + iconSize * (effMag - 1) + 72)
    readonly property int windowHeight: dockHeight + menuRoom
    readonly property string configDir: Quickshell.env("HOME") + "/.config/macdock"

    property var items: []
    property int appCount: 0
    property int sepCount: 0
    readonly property real totalW0: Math.max(0, appCount * (iconSize + spacing) + sepCount * (sepWidth + spacing) - spacing)
    property var launching: ({})
    property var knownKeys: ({})
    // the Dock's cells live in a keyed ListModel updated in place: a cell is only created when its item appears and
    // only destroyed after it has animated out — every other cell (and its live window preview) keeps running
    property var itemMap: ({})
    ListModel { id: dockModel }
    function syncModel(list) {
        var m = dockModel;
        for (var i = 0; i < list.length; i++) {
            var k = list[i].key;
            if (i < m.count && m.get(i).key === k) continue;
            var j = -1;
            for (var x = i + 1; x < m.count; x++) if (m.get(x).key === k) { j = x; break; }
            if (j >= 0) m.move(j, i, 1); else m.insert(i, { key: k });
        }
        while (m.count > list.length) m.remove(m.count - 1);
    }
    property var leaving: ({})          // key → time it started leaving
    readonly property int leaveMs: 340
    Timer { id: leaveTimer; interval: root.leaveMs + 30; onTriggered: root.scheduleRebuild() }
    property string lastSig: ""

    // ───────────── LOGIC ─────────────
    function openPrefs(pane) {
        if (!settingsEnabled) return;
        root.ensureUserName();
        if (prefsLoader.source === "") prefsLoader.source = Qt.resolvedUrl("SettingsWindowHost.qml");
        prefsLoader.active = true;
        var host = root.loaderItem(prefsLoader);
        if (host) host.ensure(root);
        if (!prefsWindow) return;
        if (bar) {
            darkMode = bar.darkMode;
            appearanceMode = bar.appearanceMode;
        }
        if (pane !== undefined && pane !== "") {
            for (var i = 0; i < prefsWindow.panes.length; i++)
                if (prefsWindow.panes[i].id === pane) { prefsWindow.go(i); break; }
        }
        prefsWindow.visible = true;
        prefsWindow.requestActivate();
    }

    function togglePrefs(pane) {
        if (prefsWindow && prefsWindow.visible) prefsWindow.visible = false;
        else openPrefs(pane);
    }

    function resetPins() {
        pinned = defaultPinned;
        store.setText(JSON.stringify(defaultPinned.slice(), null, 2));
        scheduleRebuild();
    }

    function resetSettings() {
        dockEnabled = true;
        settingsEnabled = true;
        if (bar) {
            bar.resetSettings();
            bar.uiSounds = true; bar.gamingMode = false; bar.gamingAuto = true; bar.lockArtBackground = true;
            bar.applyLockClockPreset("glass");
            bar.wallpaperAppearance = "auto"; bar.notifDnd = false; bar.nightOn = false; bar.keepAwake = false;
            bar.kbRepeatRate = 35; bar.kbRepeatDelay = 250; bar.mouseSens = 0; bar.mouseNatural = false;
            bar.tpNatural = true; bar.tpTap = true; bar.tpDwt = true; bar.tpScroll = 0.7;
        }
        if (hub && hub.widgets) { hub.widgets.tempUnit = "C"; hub.widgets.locMode = "auto"; hub.widgets.cityName = ""; hub.widgets.widgetScale = 1.0; }
        Quickshell.execDetached(["sh", "-c", "rm -f \"$HOME/.config/maclock/settings.json\""]);
        desktopIcons = true; desktopIconSize = 48;
        iconSize = 52; magnification = 1.7; magnificationEnabled = true;
        spacing = 6; margin = 6; cornerRadius = 18;
        darkMode = true; appearanceMode = "dark"; glassOpacity = 0.42; glassBlur = 5; glassLiquid = 1.0; dockStyle = "liquid"; accent = "#0a84ff"; fontFamily = "Open Runde";
        glassRim = 0.45; glassGrain = 0.03; glassDebug = false; wallpaperPath = "";
        iconTint = false; iconTintColor = "#0a84ff"; iconTintStrength = 1.0;
        hideMode = "smart"; hideDelay = 450; monitor = "";
        showTrash = true; showLabels = true; showIndicators = true; showRunningApps = true; iconTile = true; bounceOnLaunch = true; showThumbs = true; windowCapture = true; glassLive = true;
        dockPosition = "bottom"; showBadges = true; showRecentApps = true; maxRecentApps = 3; recentApps = [];
        dockFolders = [{ path: Quickshell.env("HOME") + "/Downloads", name: "Downloads", view: "fan" }];
        minimizeEffect = "genie"; minimizeSpeed = 0.42; minimizeToAppIcon = true;
        if (hub && hub.decor) { hub.decor.enabled = false; hub.decor.showTitle = true; }
    }

    // ── settings persistence (~/.config/macdock/settings.json) ──
    readonly property var settingKeys: [
        "dockEnabled", "settingsEnabled", "desktopIcons", "desktopIconSize", "iconSize", "magnification", "magnificationEnabled",
        "spacing", "margin", "cornerRadius", "darkMode", "appearanceMode", "glassOpacity", "dockStyle", "wallpaperPath",
        "glassDebug", "glassRim", "glassGrain", "glassLiquid", "glassBlur", "accent", "fontFamily", "hideMode", "hideDelay", "monitor",
        "showTrash", "showLabels", "showIndicators", "showRunningApps", "iconTile", "bounceOnLaunch", "showThumbs", "windowCapture", "glassLive",
        "iconTint", "iconTintColor", "iconTintStrength", "minimizeEffect", "minimizeSpeed", "minimizeToAppIcon",
        "dockPosition", "showBadges", "showRecentApps", "maxRecentApps", "recentApps", "dockFolders"
    ]
    readonly property string settingsSig: settingKeys.map(function (k) { return SettingsSig.value(root[k]); }).join("|")
    property bool settingsReady: false
    // Last text written (or loaded): a changed signature that serialises to the same JSON no
    // longer rewrites the whole file, so idle toggles cost no disk writes.
    property string lastSavedSettings: ""
    onSettingsSigChanged: if (settingsReady) saveTimer.restart()
    onShowTrashChanged: { scheduleRebuild(); if (showTrash) trashCheck(); }
    onShowThumbsChanged: scheduleRebuild()
    onMinimizeToAppIconChanged: scheduleRebuild()
    onWindowCaptureChanged: scheduleRebuild()
    onShowRecentAppsChanged: scheduleRebuild()

    function saveSettings() {
        var o = {};
        for (var i = 0; i < settingKeys.length; i++) {
            var k = settingKeys[i];
            o[k] = (k === "accent") ? String(root[k]) : root[k];
        }
        var s = JSON.stringify(o, null, 2);
        if (s === lastSavedSettings) return;
        lastSavedSettings = s;
        settingsStore.setText(s);
    }

    function setSettingKey(k, v) {
        switch (k) {
            case "dockEnabled": root.dockEnabled = v; break; case "settingsEnabled": root.settingsEnabled = v; break; case "desktopIcons": root.desktopIcons = v; break; case "desktopIconSize": root.desktopIconSize = v; break;
            case "iconSize": root.iconSize = v; break; case "magnification": root.magnification = v; break; case "magnificationEnabled": root.magnificationEnabled = v; break; case "spacing": root.spacing = v; break;
            case "margin": root.margin = v; break; case "cornerRadius": root.cornerRadius = v; break; case "darkMode": root.darkMode = v; break; case "appearanceMode": root.appearanceMode = v; break;
            case "glassOpacity": root.glassOpacity = v; break; case "dockStyle": root.dockStyle = v; break; case "wallpaperPath": root.wallpaperPath = v; break; case "glassDebug": root.glassDebug = v; break;
            case "glassRim": root.glassRim = v; break; case "glassGrain": root.glassGrain = v; break; case "glassLiquid": root.glassLiquid = v; break; case "glassBlur": root.glassBlur = v; break;
            case "accent": root.accent = v; break; case "fontFamily": root.fontFamily = v; break; case "hideMode": root.hideMode = v; break; case "hideDelay": root.hideDelay = v; break;
            case "monitor": root.monitor = v; break; case "showTrash": root.showTrash = v; break; case "showLabels": root.showLabels = v; break; case "showIndicators": root.showIndicators = v; break;
            case "showRunningApps": root.showRunningApps = v; break; case "iconTile": root.iconTile = v; break; case "bounceOnLaunch": root.bounceOnLaunch = v; break; case "showThumbs": root.showThumbs = v; break;
            case "windowCapture": root.windowCapture = v; break; case "glassLive": root.glassLive = v; break; case "iconTint": root.iconTint = v; break; case "iconTintColor": root.iconTintColor = v; break;
            case "iconTintStrength": root.iconTintStrength = v; break; case "minimizeEffect": root.minimizeEffect = v; break; case "minimizeSpeed": root.minimizeSpeed = v; break; case "minimizeToAppIcon": root.minimizeToAppIcon = v; break;
            case "dockPosition": root.dockPosition = v; break; case "showBadges": root.showBadges = v; break; case "showRecentApps": root.showRecentApps = v; break; case "maxRecentApps": root.maxRecentApps = v; break;
            case "recentApps": root.recentApps = v; break; case "dockFolders": root.dockFolders = v; break;
            default: return false;
        }
        return true;
    }
    function applySettings(o) {
        if (!o || typeof o !== "object") return;
        for (var i = 0; i < settingKeys.length; i++) {
            var k = settingKeys[i];
            if (o[k] === undefined) continue;
            try { root.setSettingKey(k, o[k]); } catch (err) { }
        }
        dockPosition = DockLogic.normalizePosition(dockPosition);
        dockFolders = DockLogic.normalizeFolders(dockFolders, Quickshell.env("HOME") || "");
    }

    FileView {
        id: settingsStore
        path: root.configDir + "/settings.json"
        atomicWrites: true
        printErrors: false
        onLoaded: {
            root.lastSavedSettings = text();
            try { root.applySettings(JSON.parse(text())); } catch (err) { }
            root.settingsReady = true;
            if (root.dockStyle === "liquid") root.startGlass();
        }
        onLoadFailed: root.settingsReady = true
    }
    Timer { id: saveTimer; interval: 400; onTriggered: root.saveSettings() }

    // MacShell's own windows (About This Linux, Settings, Finder, Photos ...) all have the app id "org.quickshell":
    // they show the MacShell logo and name instead of a generic icon
    readonly property string appsIconPath: decodeURIComponent(String(Qt.resolvedUrl("assets/apps-dock.svg")).replace(/^file:\/\//, ""))
    readonly property string logoPath: decodeURIComponent(String(Qt.resolvedUrl("shared/assets/macshell-logo.png")).replace(/^file:\/\//, ""))
    function isShellApp(appId) { return appId === "org.quickshell"; }

    function lookup(appId) {
        if (!appId) return null;
        var e = DesktopEntries.byId(appId);
        if (!e && DesktopEntries.heuristicLookup) e = DesktopEntries.heuristicLookup(appId);
        return e;
    }

    // the DesktopEntries lookup per appId is the expensive part of a rebuild (it runs once per toplevel and again
    // per window cell). The answer only changes when the application database reloads, which drops the cache.
    // (A Map, not an object: writing to `cache[key]` is a deny-by-default pattern in the QML isolation audit.)
    property var keyCache: new Map()
    function keyOf(appId) {
        if (!appId) return "";
        var c = keyCache.get(appId);
        if (c !== undefined) return c;
        var e = lookup(appId);
        var k = (e ? e.id : appId).toLowerCase();
        keyCache.set(appId, k);
        return k;
    }

    // stable ids so a window's preview cell isn't rebuilt on every refresh
    property var winIdList: []
    property int winIdNext: 1
    // index maps built once per rebuild (see rebuild()), so a Dock with 40 windows does not run 40 linear scans over
    // the window list (and 40 more for the minimize test) on every rebuild. Without a rebuild (`rebuildIds === null`) the plain
    // scans below still answer, so every other caller keeps working.
    property var rebuildIds: null        // Map: toplevel → stable cell id (valid during rebuild only)
    property var rebuildBorn: null       // Map: toplevel → Date.now() when its cell id was first handed out
    property var rebuildMin: null        // Map: toplevel → is on the hidden minimize workspace (valid during rebuild only)
    function winIdFor(tl) {
        if (rebuildIds) { var hit = rebuildIds.get(tl); if (hit !== undefined) return hit; }
        for (var i = 0; i < winIdList.length; i++) if (winIdList[i].tl === tl) return winIdList[i].id;
        var id = winIdNext++, born = Date.now();
        winIdList.push({ tl: tl, id: id, born: born });
        if (rebuildIds) { rebuildIds.set(tl, id); if (rebuildBorn) rebuildBorn.set(tl, born); }
        return id;
    }
    function winAge(tl) {
        if (rebuildBorn) { var b = rebuildBorn.get(tl); if (b !== undefined) return Date.now() - b; }
        for (var i = 0; i < winIdList.length; i++) if (winIdList[i].tl === tl) return Date.now() - winIdList[i].born;
        return 0;
    }
    Timer { id: youngWin; interval: 250; onTriggered: root.scheduleRebuild() }

    // ── drops onto the Trash from other surfaces (the desktop's icons) ──
    // every Dock window registers its `ui` item under its screen's name
    property var trashProbes: ({})
    function trashHit(screenName, x, y) {
        var u = trashProbes[screenName];
        return u ? u.trashHit(x, y) === true : false;
    }
    // centre of the Trash cell in screen coordinates (null when the Dock has none to show)
    function trashCenter(screenName) {
        var u = trashProbes[screenName];
        return u ? u.trashCenter() : null;
    }
    // the Trash icon hops once: something has just landed in it
    // an icon is being dragged over the Trash (on = true) or has left it again: the Trash icon lifts to say "let go to throw it away"
    function trashArm(screenName, on) {
        var u = trashProbes[screenName];
        if (u) u.trashArmed = on === true;
    }
    function trashPulse(screenName) {
        var u = trashProbes[screenName];
        if (u) u.trashKick++;
    }
    // an icon from the desktop is held near the bottom edge: slide an auto-hidden Dock up so the Trash can be reached (and back down after)
    function trashReveal(screenName, on) {
        var u = trashProbes[screenName];
        if (u) u.dragReveal(on === true);
    }

    function iconSrc(icon) {
        if (!icon) return Quickshell.iconPath("application-x-executable");
        if (icon.charAt(0) === "/") return FileUrl.fromPath(icon);
        return Quickshell.iconPath(icon, "application-x-executable");
    }
    // icon of a dock cell; the Trash switches to the "full" icon while there is something in it
    function cellIconSrc(it) {
        if (it && it.special === "trash" && trashFull) {
            var p = Quickshell.iconPath("user-trash-full", true);
            if (p !== "") return p;
        }
        return iconSrc(it ? it.icon : "");
    }

    // ── Trash state: the standard XDG trash (~/.local/share/Trash/files) is what Dolphin's trash:/ shows ──
    // inotifywait (inotify-tools) reports changes at once; without it the folder is checked every 3 s.
    property bool trashFull: false
    property bool trashReady: false           // first check done (it also creates the folder, which inotifywait needs)
    property bool trashPoll: false            // no inotifywait: poll instead
    readonly property string trashDir: {
        var x = Quickshell.env("XDG_DATA_HOME");
        return ((x && x !== "") ? x : Quickshell.env("HOME") + "/.local/share") + "/Trash/files";
    }
    property int trashCount: 0
    property bool trashCountKnown: false
    property real trashExpectAt: 0
    function trashExpect() { trashExpectAt = Date.now(); }
    function trashPulseAll() { for (var nm in trashProbes) trashPulse(nm); }
    // Empty Trash animation: the Trash icon on every screen shakes and hops once
    function trashEmptyAnimAll() { for (var nm in trashProbes) { var u = trashProbes[nm]; if (u) u.trashEmptyKick++; } }
    function trashCheck() { if (!trashCheckProc.running) trashCheckProc.running = true; }
    Process {
        id: trashCheckProc
        command: ["sh", "-c", "mkdir -p \"$1\"; n=$(ls -A \"$1\" 2>/dev/null | wc -l); if [ \"$n\" -gt 0 ]; then s=1; else s=0; fi; "
                              + "if command -v inotifywait >/dev/null 2>&1; then w=w; else w=p; fi; echo \"$s $w $n\"", "sh", root.trashDir]
        stdout: StdioCollector {
            onStreamFinished: {
                var t = text.trim().split(" ");
                root.trashFull = t[0] === "1";
                root.trashPoll = t[1] === "p";
                // something new landed in the Trash (file manager, terminal, another app): the Trash icon hops too, unless the
                // desktop has just thrown it in itself (that has its own fly-in and hops at the end of it)
                var n = Number(t[2]);
                if (!isNaN(n)) {
                    if (root.trashCountKnown && n > root.trashCount && Date.now() - root.trashExpectAt > 2500) root.trashPulseAll();
                    root.trashCount = n; root.trashCountKnown = true;
                }
                root.trashReady = true;
            }
        }
    }
    // inotifywait used to survive `qs` as an orphan (two of them per shell restart, leaking their inotify watches).
    // Run it through `setpriv --pdeathsig TERM` exactly like Desktop.qml / ScreenshotSearch.qml, so the kernel ends it the
    // moment the shell dies; `exec` keeps inotifywait the direct child, so signal(15) below still reaches it.
    readonly property string trashWatchScript: [
        'command -v inotifywait >/dev/null 2>&1 || exit 127',
        'if command -v setpriv >/dev/null 2>&1; then exec setpriv --pdeathsig TERM -- inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e delete_self -e move_self -- "$1"; fi',
        'exec inotifywait -m -q -e create -e delete -e moved_to -e moved_from -e delete_self -e move_self -- "$1"'
    ].join('\n')
    Process {
        id: trashWatch
        running: trashWatchRetry.active && trashWatchRetry.wanted
        command: ["sh", "-c", root.trashWatchScript, "sh", root.trashDir]
        stdout: SplitParser {
            onRead: data => {
                // the folder itself was deleted or renamed: inotifywait -m keeps running but watches nothing, so end it
                if (/ (DELETE|MOVE)_SELF/.test(data)) trashWatch.signal(15);
                trashDebounce.restart();
            }
        }
        // 127 = no inotifywait here: the retry's own trashCheck sets the poll fallback, so only the exit is reported
        onExited: trashWatchRetry.exited()
    }
    // the watcher ended (folder deleted, inotifywait killed): check again (recreates it, recounts), then watch again
    WatcherRetry {
        id: trashWatchRetry
        active: root.showTrash && root.trashReady && !root.trashPoll
        onTriggered: root.trashCheck()
    }
    // Empty Trash: KDE's ktrash when it exists (it also cleans trashes on other drives and keeps Dolphin's trash icon in sync),
    // otherwise the standard XDG trash folder is cleared directly. (gio is not used: without gvfs it "succeeds" without doing anything.)
    function emptyTrash() {
        Quickshell.execDetached(["sh", "-c",
            "command -v ktrash6 >/dev/null 2>&1 && ktrash6 --empty && exit 0; "
            + "command -v ktrash5 >/dev/null 2>&1 && ktrash5 --empty && exit 0; "
            + "d=\"${XDG_DATA_HOME:-$HOME/.local/share}/Trash\"; "
            + "chmod -R u+w \"$d/files\" 2>/dev/null; "
            + "find \"$d/files\" \"$d/info\" -mindepth 1 -delete 2>/dev/null; "
            + "rm -f \"$d/directorysizes\""]);
        trashAfterEmpty.restart();
        trashEmptyAnimAll();
        if (bar) bar.playSound("trash", 0.8);
    }
    // the icon turns "empty" as the hop starts (≈ 520 ms in); the real check follows and corrects it if needed
    Timer { id: trashAfterEmpty; interval: 520; onTriggered: { root.trashFull = false; root.trashCheck(); } }
    Timer { id: trashDebounce; interval: 150; onTriggered: root.trashCheck() }
    Timer { interval: 3000; repeat: true; running: root.showTrash && root.trashPoll; onTriggered: root.trashCheck() }

    // bumped (debounced) whenever windows open, close or change focus; thumbnails re-pick their window from it
    property int windowTick: 0
    Timer { id: tickDebounce; interval: 120; onTriggered: root.windowTick++ }

    // the window an unpinned app is represented by: the focused one, else the first
    function thumbWindow(key) {
        var w = windowsFor(key);
        for (var i = 0; i < w.length; i++) if (w[i].activated) return w[i];
        return w.length > 0 ? w[0] : null;
    }

    // MacShell's own windows all have the app id "org.quickshell": the Clock window counts as the Clock app
    function appOf(tl) { return (tl.appId === "org.quickshell" && tl.title === "Clock") ? "macshell-clock" : tl.appId; }
    function windowsFor(key) {
        var out = [];
        var tls = ToplevelManager.toplevels.values;
        for (var i = 0; i < tls.length; i++) {
            if (tls[i].appId && keyOf(appOf(tls[i])) === key) out.push(tls[i]);
        }
        return out;
    }

    // Optional genie minimize (see contrib/genie): when ~/.local/bin/macshell-genie exists, Dock clicks go through it, because
    // a window minimized with the genie sits on a hidden special workspace where Hyprland ignores activate().
    // Without the helper nothing changes.
    readonly property string genieHelper: Quickshell.env("HOME") + "/.local/bin/macshell-genie"
    readonly property string genieRuntime: Quickshell.env("XDG_RUNTIME_DIR") || Quickshell.env("HOME") + "/.cache"
    FileView { id: genieProbe; path: Quickshell.env("HOME") + "/.local/bin/macshell-genie"; printErrors: false }
    function genieAddr(tl) {
        var v = Hyprland.toplevels.values;
        for (var i = 0; i < v.length; i++) if (v[i].wayland === tl) return "0x" + String(v[i].address).replace(/^0x/, "");
        return "";
    }
    function genieDock(chosen, all) {
        if (!genieProbe.loaded) return false;
        var a = genieAddr(chosen);
        if (!a) return false;
        var args = [genieHelper, "dock", a];
        for (var i = 0; i < all.length; i++) { var b = genieAddr(all[i]); if (b) args.push(b); }
        Quickshell.execDetached(args);
        return true;
    }

    // a window on the hidden minimize workspace (the shell's own record first: it is set before Hyprland moves the window)
    // the minimize test itself, split out so one pass over Hyprland.toplevels can answer it for every window
    function hyprMinimized(h) {
        var o = h.lastIpcObject || {};
        if (hub && hub.hasMinimizedRecord && hub.hasMinimizedRecord(o.address || h.address)) return true;
        return !!(o.workspace && String(o.workspace.name || "") === "special:minimized");
    }
    function isMinimizedTl(tl) {
        if (rebuildMin) { var hit = rebuildMin.get(tl); if (hit !== undefined) return hit; }
        var v = Hyprland.toplevels.values;
        for (var i = 0; i < v.length; i++) {
            if (v[i].wayland !== tl) continue;
            return hyprMinimized(v[i]);
        }
        return false;
    }
    // where the genie lands: the app's icon, or (into-app-icon off) the window's own tile, or the slot one opens before the Trash
    function iconRectFor(screenName, appId, addr) {
        var p = trashProbes[screenName];
        if (!p || typeof p.iconRect !== "function") return null;
        if (!minimizeToAppIcon && addr) return p.winRect(addr) || p.slotRect() || p.iconRect(appId);
        return p.iconRect(appId);
    }
    function restoreNativeTracked(tl) {
        if (!tl || !hub || !hub.hasMinimizedRecord || !hub.restoreWindow) return false;
        var a = genieAddr(tl);
        return a !== "" && hub.hasMinimizedRecord(a) && hub.restoreWindow(a);
    }
    function restoreIfMinimized(tl) {
        if (!tl || !hub || !hub.restoreWindow) return false;
        var a = genieAddr(tl);
        return a !== "" && hub.restoreWindow(a);
    }
    function activate(item, forceNew) {
        if (item.kind === "win") {
            if (item.tl && !restoreNativeTracked(item.tl) && !genieDock(item.tl, [item.tl]) && !restoreIfMinimized(item.tl)) item.tl.activate();
            return;
        }
        if (item.special === "apps") { if (bar) bar.spotOpen("apps"); return; }
        if (item.special === "folder" && item.folderPath) {
            if (forceNew) {
                Quickshell.execDetached(["xdg-open", item.folderPath]);
            } else {
                openFolderStack({ path: item.folderPath, name: item.name, view: item.folderView || "fan" },
                                item._screenName || "", item._ax || 0, item._ay || 0);
            }
            return;
        }
        if (item.special === "trash") {
            // the file manager first (Dolphin understands trash:/ natively); xdg-open only as the last resort
            Quickshell.execDetached(["sh", "-c",
                "if command -v dolphin >/dev/null 2>&1; then exec dolphin trash:/; fi; "
                + "for fm in nautilus thunar nemo pcmanfm-qt; do if command -v $fm >/dev/null 2>&1; then exec $fm trash:///; fi; done; "
                + "exec xdg-open trash:///"]);
            return;
        }
        var wins = windowsFor(item.key);
        if (wins.length > 0 && !forceNew) {
            var idx = -1;
            for (var i = 0; i < wins.length; i++) if (wins[i].activated) idx = i;
            var chosen = wins[(idx + 1) % wins.length];
            if (!restoreNativeTracked(chosen) && !genieDock(chosen, wins) && !restoreIfMinimized(chosen)) chosen.activate();
            return;
        }
        if (item.entry || item.key) {
            var L = {};
            for (var k in launching) L[k] = launching[k];
            L[item.key] = Date.now();
            launching = L;
            // resolve the desktop entry again at click time: the one stored in the dock model can be a stale object
            // (after the app database reloads it turned into "TypeError ... execute is not a function", and Files never opened)
            var ent = null;
            var rid = item.appId || item.key;
            try { ent = DesktopEntries.byId(rid); } catch (err) { ent = null; }
            if (!ent) { try { ent = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(item.key) : null; } catch (err2) { ent = null; } }
            var ok = false;
            if (ent && typeof ent.execute === "function") { try { ent.execute(); ok = true; } catch (err3) { ok = false; } }
            if (!ok) {
                var id = rid;
                root.dlog("[macdock] launching", id, "via gtk-launch (desktop entry unavailable)");
                // The last resort used to be `exec "$1"`, which ran the app id as a command. gio launch takes a
                // real .desktop path, so look the id up in the XDG application dirs instead of executing anything blindly.
                Quickshell.execDetached(["sh", "-c",
                    'gtk-launch "$1" 2>/dev/null || gtk-launch "$1.desktop" 2>/dev/null || { '
                    + 'for d in "${XDG_DATA_HOME:-$HOME/.local/share}/applications" /usr/local/share/applications /usr/share/applications; do '
                    + 'for f in "$d/$1" "$d/$1.desktop"; do [ -f "$f" ] && exec gio launch "$f"; done; done; exit 1; }',
                    "sh", id]);
            }
            pruneTimer.restart();
        }
    }

    // Trigger Dock launch-bounce for apps started outside the Dock (e.g. Spotlight / menu)
    function notifyLaunching(appId) {
        var key = String(appId || "").replace(/\.desktop$/i, "").toLowerCase().trim();
        if (!key) return;
        var L = {};
        for (var k in launching) L[k] = launching[k];
        L[key] = Date.now();
        launching = L;
        pruneTimer.restart();
    }

    function togglePin(item) {
        var out = [], found = false;
        for (var i = 0; i < pinned.length; i++) {
            var id = String(pinned[i]).replace(/\.desktop$/, "");
            if (id.toLowerCase() === item.key) { found = true; continue; }
            out.push(pinned[i]);
        }
        if (!found && item.entry) out.push(item.entry.id);
        pinned = out;
        store.setText(JSON.stringify(out, null, 2));
        scheduleRebuild();
    }

    function reorderPinned(from, to) {
        var vis = [];
        for (var i = 0; i < items.length; i++) {
            var it = items[i];
            if (it.kind === "app" && it.pinned && (!it.special || it.special === "apps")) vis.push(it);
            else break;
        }
        if (from < 0) return;
        if (from >= vis.length) {
            // "Apps" dragged out of its default spot (after the separators / windows) into the pinned block
            var ai = items[from];
            if (!ai || ai.special !== "apps") return;
            vis.splice(Math.max(0, Math.min(to, vis.length)), 0, ai);
        } else {
            var moved = vis.splice(from, 1)[0];
            vis.splice(Math.max(0, Math.min(to, vis.length)), 0, moved);
        }

        var out = [], have = {};
        for (var v = 0; v < vis.length; v++) { out.push(vis[v].special === "apps" ? "__apps" : vis[v].entry.id); have[vis[v].key] = true; }
        for (var p = 0; p < pinned.length; p++) {
            var id = String(pinned[p]).replace(/\.desktop$/, "");
            if (!have[id.toLowerCase()]) out.push(pinned[p]);
        }
        pinned = out;
        store.setText(JSON.stringify(out, null, 2));
        scheduleRebuild();
    }

    function resetAppsSlot() {
        var out = [];
        for (var i = 0; i < pinned.length; i++) if (String(pinned[i]) !== "__apps") out.push(pinned[i]);
        pinned = out;
        store.setText(JSON.stringify(out, null, 2));
        scheduleRebuild();
    }

    function menuFor(item) {
        var m = [];
        if (item.kind === "win") {
            m.push({ kind: "item", label: I18n.tr("Show"), run: function () { activate(item, false); } });
            m.push({ kind: "item", label: I18n.tr("Close"), run: function () { var t = item.tl; if (!t) return; if (root.hub) root.hub.closeQuietly(function () { if (t) t.close(); }); else t.close(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { root.openPrefs(); } });
            return m;
        }
        if (item.special === "apps") {
            m.push({ kind: "item", label: I18n.tr("Open"), run: function () { activate(item, false); } });
            if (item.pinned) m.push({ kind: "item", label: I18n.tr("Reset Position"), run: function () { resetAppsSlot(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { root.openPrefs(); } });
            return m;
        }
        if (item.special === "folder" && item.folderPath) {
            var fp = item.folderPath, fv = item.folderView || "fan";
            m.push({ kind: "item", label: (fv === "fan" ? "\u2713  " : "") + I18n.tr("View as Fan"), run: function () { setDockFolderView(fp, "fan"); } });
            m.push({ kind: "item", label: (fv === "grid" ? "\u2713  " : "") + I18n.tr("View as Grid"), run: function () { setDockFolderView(fp, "grid"); } });
            m.push({ kind: "item", label: (fv === "list" ? "\u2713  " : "") + I18n.tr("View as List"), run: function () { setDockFolderView(fp, "list"); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Open in Files"), run: function () { Quickshell.execDetached(["xdg-open", fp]); } });
            m.push({ kind: "item", label: I18n.tr("Remove from Dock"), run: function () { removeDockFolder(fp); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { root.openPrefs("dock"); } });
            return m;
        }
        if (item.special === "trash") {
            m.push({ kind: "item", label: I18n.tr("Open"), run: function () { activate(item, false); } });
            // the Trash state is NOT frozen into the menu model — the row asks root.trashFull live, so "Empty Trash"
            // greys out and comes back while the menu stays open (see the delegate's `off` binding).
            m.push({ kind: "item", label: I18n.tr("Empty Trash"), confirm: true, liveTrash: true, run: function () { root.emptyTrash(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { root.openPrefs(); } });
            return m;
        }
        var wins = windowsFor(item.key);
        if (wins.length > 0) {
            m.push({ kind: "item", label: I18n.tr("Show All Windows"),
                     run: function () {
                         if (root.hub && root.hub.mc) root.hub.mc.openExpose(item.appId || item.key, "");
                     } });
            m.push({ kind: "sep" });
            for (var i = 0; i < wins.length && i < 8; i++) {
                (function (w) {
                    var t = w.title && w.title.length > 0 ? w.title : item.name;
                    m.push({ kind: "item", label: (w.activated ? "\u2713  " : "") + t,
                             run: function () { w.activate(); } });
                })(wins[i]);
            }
            m.push({ kind: "sep" });
        }
        if (item.entry) {
            m.push({ kind: "item", label: item.pinned ? I18n.tr("Remove from Dock") : I18n.tr("Keep in Dock"),
                     run: function () { togglePin(item); } });
            if (item.recent) {
                m.push({ kind: "item", label: I18n.tr("Remove from Recent"),
                         run: function () { removeRecentApp(item.key); } });
            }
            m.push({ kind: "item", label: wins.length > 0 ? I18n.tr("New Window") : I18n.tr("Open"),
                     run: function () { activate(item, true); } });
        }
        if (wins.length > 0) {
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Quit"), run: function () {
                var ws = windowsFor(item.key);
                var closeAll = function () { for (var j = 0; j < ws.length; j++) { try { if (ws[j]) ws[j].close(); } catch (err) { } } };
                if (root.hub) root.hub.closeQuietly(closeAll); else closeAll();
            } });
        }
        
        m.push({ kind: "sep" });
        m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { root.openPrefs(); } });

        return m;
    }

    // Coalesce startup/toplevel/settings bursts into one rebuild per frame without losing events.
    property bool rebuildQueued: false
    function scheduleRebuild() {
        if (rebuildQueued) return;
        rebuildQueued = true;
        Qt.callLater(flushRebuild);
    }
    function flushRebuild() {
        if (!rebuildQueued) return;
        rebuildQueued = false;
        rebuild();
    }

    function rebuild() {
        var tls = ToplevelManager.toplevels.values;
        var running = {};
        var runOrder = [];
        for (var i = 0; i < tls.length; i++) {
            var id = appOf(tls[i]);
            if (!id) continue;
            var k = keyOf(id);
            if (!running[k]) { running[k] = true; runOrder.push({ key: k, appId: id }); }
        }

        var L = {}, now = Date.now(), changed = false;
        for (var lk in launching) {
            if (!running[lk] && now - launching[lk] < 8000) L[lk] = launching[lk];
            else changed = true;
        }
        if (changed) launching = L;

        var list = [], seen = {};
        var appsItem = { kind: "app", key: "__apps", name: I18n.tr("Apps"), icon: Quickshell.iconPath("view-app-grid", true) !== "" ? "view-app-grid" : appsIconPath,
                         entry: null, running: false, pinned: false, special: "apps" };
        var appsPlaced = false;
        for (var p = 0; p < pinned.length; p++) {
            if (String(pinned[p]) === "__apps") {
                if (!appsPlaced) { appsItem.pinned = true; list.push(appsItem); appsPlaced = true; }
                continue;
            }
            var e = DesktopEntries.byId(String(pinned[p]).replace(/\.desktop$/, ""));
            if (!e) continue;
            var ek = e.id.toLowerCase();
            if (seen[ek]) continue;
            seen[ek] = true;
            list.push({ kind: "app", key: ek, appId: e.id, name: e.name, icon: e.icon, entry: e,
                        running: !!running[ek], pinned: true });
        }

        var extras = [];
        for (var r = 0; r < runOrder.length; r++) if (!seen[runOrder[r].key] && root.showRunningApps) extras.push(runOrder[r]);
        if (extras.length > 0 && list.length > 0) list.push({ kind: "sep", key: "sep:run" });
        for (var x = 0; x < extras.length; x++) {
            var e2 = lookup(extras[x].appId);
            var own = isShellApp(extras[x].appId);
            list.push({ kind: "app", key: extras[x].key, appId: e2 ? e2.id : extras[x].appId,
                        name: own ? "MacShell" : (e2 ? e2.name : extras[x].appId),
                        icon: own ? logoPath : (e2 ? e2.icon : extras[x].appId.toLowerCase()),
                        entry: e2, running: true, pinned: false });
        }

        // Track recently closed unpinned apps for the Recent Apps Dock section
        var closedKeys = [];
        for (var pk in prevRunningKeys) {
            if (!running[pk] && !seen[pk] && !isShellApp(pk)) closedKeys.push(pk);
        }
        prevRunningKeys = running;
        if (closedKeys.length > 0 || (recentApps && recentApps.length > 0)) {
            var nextRecent = DockLogic.updateRecentApps(recentApps, closedKeys, seen, running, maxRecentApps);
            if (JSON.stringify(nextRecent) !== JSON.stringify(recentApps)) recentApps = nextRecent;
        }
        if (showRecentApps && recentApps && recentApps.length > 0) {
            var recItems = [];
            for (var ri = 0; ri < recentApps.length; ri++) {
                var rk = recentApps[ri];
                if (seen[rk] || running[rk]) continue;
                var re = lookup(rk);
                if (!re) continue;
                recItems.push({ kind: "app", key: rk, appId: re.id, name: re.name, icon: re.icon,
                                entry: re, running: false, pinned: false, recent: true });
            }
            if (recItems.length > 0) {
                if (list.length > 0) list.push({ kind: "sep", key: "sep:recent" });
                for (var rj = 0; rj < recItems.length; rj++) list.push(recItems[rj]);
            }
        }

        // window previews: one cell per open window, in their own section next to the Trash. With "Minimize windows into
        // application icon" off, a minimized window always keeps its tile there (even with previews off)
        var winItems = [], liveWins = [];
        // index maps for this rebuild. Before, every window ran its own linear scan for its cell id, its age and the
        // minimize flag (three O(N) scans each, so O(N²) per rebuild — 40 windows meant ~4 800 comparisons spread over 3–4 rebuilds
        // per window open).
        var idsM = new Map(), bornM = new Map();
        for (var iw0 = 0; iw0 < winIdList.length; iw0++) { idsM.set(winIdList[iw0].tl, winIdList[iw0].id); bornM.set(winIdList[iw0].tl, winIdList[iw0].born); }
        rebuildIds = idsM; rebuildBorn = bornM;
        rebuildMin = null;
        if (!minimizeToAppIcon) {
            var minsM = new Map(), hv0 = Hyprland.toplevels.values;
            for (var ih0 = 0; ih0 < hv0.length; ih0++) if (hv0[ih0].wayland) minsM.set(hv0[ih0].wayland, root.hyprMinimized(hv0[ih0]));
            rebuildMin = minsM;
        }
        if (showThumbs || !minimizeToAppIcon) {
            for (var w = 0; w < tls.length; w++) {
                var tl = tls[w];
                if (!tl.appId || tl.title === "macshell Settings") continue;
                var minimized = !minimizeToAppIcon && isMinimizedTl(tl);
                if (!DockLogic.windowCellWanted({ showThumbs: showThumbs, windowCapture: windowCapture, pinned: !!seen[keyOf(appOf(tl))],
                                                  minimized: minimized, minimizeToAppIcon: minimizeToAppIcon })) continue;
                var e3 = lookup(appOf(tl));
                var wid = winIdFor(tl);
                liveWins.push(tl);
                if (winAge(tl) < 250) { if (!youngWin.running) youngWin.start(); continue; }     // no preview (= no capture) for brand-new windows
                var own3 = isShellApp(tl.appId);
                winItems.push({ kind: "win", key: "win:" + wid, tl: tl, minimized: minimized,
                                name: own3 ? (tl.title || "MacShell") : (e3 ? e3.name : tl.appId),
                                icon: own3 ? logoPath : (e3 ? e3.icon : tl.appId.toLowerCase()),
                                entry: null, running: false, pinned: false });
            }
        }
        var keep = [], liveSet = new Set();
        for (var ls = 0; ls < liveWins.length; ls++) liveSet.add(liveWins[ls]);
        for (var wi = 0; wi < winIdList.length; wi++) if (liveSet.has(winIdList[wi].tl)) keep.push(winIdList[wi]);
        winIdList = keep;
        rebuildIds = null; rebuildBorn = null; rebuildMin = null;   // the window cells are built: drop the per-rebuild indexes

        // [apps…] | [recent…] | [windows…] | Apps | [folders…] | Trash
        list.push({ kind: "sep", key: "sep:win" });
        for (var wj = 0; wj < winItems.length; wj++) list.push(winItems[wj]);
        if (winItems.length > 0) list.push({ kind: "sep", key: "sep:trash" });
        if (!appsPlaced) list.push(appsItem);
        var fList = DockLogic.normalizeFolders(dockFolders, Quickshell.env("HOME") || "");
        for (var fi = 0; fi < fList.length; fi++) {
            var ff = fList[fi];
            list.push({ kind: "app", key: "folder:" + ff.path, name: ff.name, icon: "folder",
                        entry: null, running: false, pinned: true, special: "folder",
                        folderPath: ff.path, folderView: ff.view });
        }
        if (showTrash) {
            list.push({ kind: "app", key: "__trash", name: "Trash", icon: "user-trash",
                        entry: null, running: false, pinned: true, special: "trash" });
        }

        var firstBuild = (lastSig === "");
        // closed apps / windows don't vanish: they stay for a moment as "leaving" cells that shrink and fade out —
        // the opening animation played backwards — then are dropped by leaveTimer's rebuild
        var liveKeys = {};
        for (var lq = 0; lq < list.length; lq++) if (list[lq].key) liveKeys[list[lq].key] = true;
        var LV = {};
        for (var lk2 in leaving) if (!liveKeys[lk2] && now - leaving[lk2] < leaveMs) LV[lk2] = leaving[lk2];
        if (!firstBuild) {
            var prev = items || [];
            for (var pv = 0; pv < prev.length; pv++) {
                var po = prev[pv];
                if (!po.key || liveKeys[po.key]) continue;
                if (LV[po.key] === undefined) { if (po.leaving) continue; LV[po.key] = now; }
                // put it back after the item that preceded it last time
                var at = 0;
                for (var pb = pv - 1; pb >= 0; pb--) {
                    var ix = -1;
                    for (var q = 0; q < list.length; q++) if (list[q].key === prev[pb].key) { ix = q; break; }
                    if (ix >= 0) { at = ix + 1; break; }
                }
                var cp = {};
                for (var f in po) cp[f] = po[f];
                cp.leaving = true; cp.leaveAt = LV[po.key]; cp.fresh = false;
                cp.tl = null;          // the window is gone: never capture a destroyed toplevel (that crashed the shell)
                list.splice(at, 0, cp);
            }
        }
        leaving = LV;
        var anyLeaving = false;
        for (var lk3 in LV) { anyLeaving = true; break; }
        if (anyLeaving) leaveTimer.restart();

        var nowKeys = {}, nA = 0, nS = 0, sig = [];
        for (var n = 0; n < list.length; n++) {
            var it = list[n];
            it.nA = nA; it.nS = nS;
            if (it.kind === "sep") nS++; else nA++;
            if (it.key && !it.leaving) {
                it.fresh = !firstBuild && !knownKeys[it.key];
                nowKeys[it.key] = true;
            }
            sig.push(it.kind + ":" + (it.key || "") + ":" + it.running + ":" + (it.icon || "") + (it.leaving ? ":L" : ""));
        }
        appCount = nA;
        sepCount = nS;
        knownKeys = nowKeys;

        var s = sig.join("|");
        if (s !== lastSig) {
            lastSig = s;
            var map = {};
            for (var mi = 0; mi < list.length; mi++) map[list[mi].key] = list[mi];
            itemMap = map;
            items = list;
            syncModel(list);
        }
    }

    // ═════════════ LIQUID GLASS BACKEND ═════════════
    // glassState: "idle" → "ready" | "failed". "failed" (the shader did not load) falls back to Normal Blur.
    property string glassState: "idle"
    readonly property bool liquidActive: dockStyle === "liquid" && glassState === "ready" && !(bar && bar.gaming) && !(bar && bar.reduceTransparency)
    property bool backdropLoaded: liquidActive
    property bool backdropDraining: false
    onLiquidActiveChanged: {
        if (liquidActive) { backdropUnloadT.stop(); backdropDraining = false; backdropLoaded = true; }
        else if (backdropLoaded) { backdropDraining = true; backdropUnloadT.restart(); }
    }
    Timer { id: backdropUnloadT; interval: 450; onTriggered: if (!root.liquidActive) { root.backdropLoaded = false; root.backdropDraining = false; } }
    // Settings' own glass (back / forward pill, knobs of switches and sliders): available whenever the shader is built,
    // whatever the Dock style is
    readonly property bool settingsGlass: glassState === "ready" && !(bar && bar.gaming) && !(bar && bar.reduceTransparency)
    // < > pill glass: glass on + this window's position on its monitor is known (also gates the hidden wallpaper capture)
    readonly property bool winGlassBg: settingsGlass && !!prefsWindow && prefsWindow.glassGeoOk
    // liquidglass.frag / dockglass.frag ship precompiled next to this file (scripts/check.sh keeps each .qsb in sync with its .frag)
    readonly property url glassShaderUrl: Qt.resolvedUrl("shared/liquidglass.frag.qsb")

    onDockStyleChanged: if (dockStyle === "liquid") startGlass()
    onGlassStateChanged: root.dlog("[macdock-glass] state:", glassState)
    function startGlass() {
        dockGlassState = "ready";
        if (glassState === "ready") return;
        glassState = "ready";
        hub.refreshWallpaper();
        refreshBusy();                 // monitor geometry for the window compositor
    }

    // The Dock has its own glass shader (dockglass.frag: Tahoe-style edge light, outer hairline, shadow, adaptive tint), shipped
    // precompiled the same way. It is independent of liquidglass.frag: if it fails to load, the Dock keeps using the shared shader, so
    // the Control Center, menu bar and widgets are never affected.
    property string dockGlassState: "idle"        // idle → ready | failed
    readonly property bool dockGlassNew: dockGlassState === "ready"
    readonly property url dockGlassUrl: dockGlassNew ? Qt.resolvedUrl("dockglass.frag.qsb") : glassShaderUrl

    // wallpaper the glass refracts. Sources, in order: wallpaperPath override, Noctalia's settings.toml
    // ([wallpaper.monitors.<name>] → [wallpaper.last] → [wallpaper.default]), then awww/swww/hyprpaper.
    readonly property var wallpaperMap: hub ? hub.wallpaperMap : ({})
    Binding { target: root.hub; property: "dockWantsWallpaper"; value: root.liquidActive }
    onWallpaperMapChanged: root.dlog("[macdock-glass] wallpaper sources:", JSON.stringify(wallpaperMap))
    function wallpaperFor(screenName) {
        var p = wallpaperPath !== "" ? wallpaperPath
              : (wallpaperMap["wallpaper.monitors." + screenName] || wallpaperMap["wallpaper.last"]
                 || wallpaperMap["wallpaper.default"] || "");
        if (p.indexOf("~/") === 0) p = Quickshell.env("HOME") + p.substring(1);
        return p;
    }
    function fileUrl(p) { return FileUrl.fromPath(p); }

    // live window geometry for the backdrop compositor (polled only while Liquid Glass is on)
    readonly property var glassClients: hub ? hub.glassClients : []
    Binding { target: root.hub; property: "dockWantsGeo"; value: root.liquidActive && (root.dockEnabled || (prefsWindow && prefsWindow.visible)) }
    // window captures are admitted by the shared gate in shell.qml (hub.tlFor): 0.2 s after a window appears, one every 110 ms

    // ── smart hide: which monitors have a non-floating window on their active workspace ──
    property var busyMonitors: ({})
    property var monData: []
    property bool refreshPending: false

    // Recompute from the monitor/client snapshot after each compositor event. Quickshell's Hyprland IPC already holds that
    // snapshot in-process (shell.qml refreshes it on the same events); hyprctl (two processes) only while it is incomplete.
    function refreshBusy() {
        var snap = DockLogic.hyprSnapshot(Hyprland);
        if (snap) { monData = snap.monitors; computeBusy(snap.clients); return; }
        if (monProc.running || clientProc.running) { refreshPending = true; return; }
        monProc.running = true;
    }

    // floating windows count only where they reach into a shown Dock's zone (trashProbes holds each screen's Dock surface).
    // A dead probe left over from a vanished screen is dropped here instead of throwing: a throw kept busyMonitors frozen
    // forever, so Docks stayed open over windows on some monitors.
    function computeBusy(clients) {
        var z = DockLogic.collectDockZones(trashProbes);
        if (z.dead.length > 0) trashProbes = DockLogic.dropProbes(trashProbes, null);
        busyMonitors = DockLogic.computeBusyMonitors(monData, clients, z.rects);
    }

    Process {
        id: monProc
        command: ["hyprctl", "-j", "monitors"]
        stdout: StdioCollector {
            onStreamFinished: {
                try { root.monData = JSON.parse(text); } catch (err) { root.monData = []; }
                clientProc.running = true;
            }
        }
    }
    Process {
        id: clientProc
        command: ["hyprctl", "-j", "clients"]
        stdout: StdioCollector {
            onStreamFinished: {
                try { root.computeBusy(JSON.parse(text)); } catch (err) { root.computeBusy([]); }
                if (root.refreshPending) { root.refreshPending = false; monProc.running = true; }
            }
        }
    }
    // titles and screencast announcements move nothing on screen (shell.qml filters the same events)
    function shouldRefreshDockForEvent(name) {
        return name !== "windowtitle" && name !== "windowtitlev2"
            && name !== "activewindow" && name !== "screencast" && name !== "screencastv2";
    }
    // Compositor events that wake paced overlap captures into a short 60 fps live burst.
    // Explicitly ignores screencast/screencastv2 (our own captures), windowtitle/windowtitlev2, and raw activewindow
    // (which Hyprland also emits on pure title updates); focus changes wake via activewindowv2 only on address change.
    property int glassBurstTick: 0
    property real lastGlassBurstMs: 0
    property string lastBurstActiveAddr: ""
    function shouldBurstGlassForEvent(name, data) {
        const n = String(name || "");
        if (n === "activewindowv2") {
            const addr = String(data || "").replace(/^0x/i, "").trim().toLowerCase();
            if (addr === lastBurstActiveAddr) return false;
            lastBurstActiveAddr = addr;
            return true;
        }
        if (n === "closewindow") {
            const closed = String(data || "").replace(/^0x/i, "").trim().toLowerCase();
            if (closed !== "" && closed === lastBurstActiveAddr) lastBurstActiveAddr = "";
            return true;
        }
        if (n === "monitoradded" || n === "monitoraddedv2" || n === "monitorremoved" || n === "monitorremovedv2") {
            lastBurstActiveAddr = "";
            return true;
        }
        return n === "openwindow" || n === "destroywindow"
            || n === "movewindow" || n === "movewindowv2"
            || n === "workspace" || n === "workspacev2"
            || n === "focusedmon" || n === "focusedmonv2"
            || n === "activespecial" || n === "activespecialv2"
            || n === "moveworkspace" || n === "moveworkspacev2"
            || n === "changefloatingmode" || n === "fullscreen" || n === "pin" || n === "minimize"
            || n === "openlayer" || n === "closelayer";
    }
    function bumpGlassBurst() {
        const now = Date.now();
        if (now - lastGlassBurstMs < 150) return;
        lastGlassBurstMs = now;
        glassBurstTick++;
    }
    readonly property bool hasHyprHub: !!(hub && hub.hyprRawEvent)
    property bool fullscreenHold: false
    Timer { id: fullscreenHoldT; interval: 1000; onTriggered: root.fullscreenHold = false }
    function handleDockHyprEvent(name, data) {
        if (name === "fullscreen") { root.fullscreenHold = true; fullscreenHoldT.restart(); }
        if (root.shouldBurstGlassForEvent(name, data)) root.bumpGlassBurst();
        if (!root.shouldRefreshDockForEvent(name)) return;
        // a restore leaves special:minimized only after the shell dropped its record: re-read the tiles on the move
        if (!root.minimizeToAppIcon && name.indexOf("movewindow") === 0) root.minTilesStale = true;
        busyDebounce.restart(); tickDebounce.restart();
    }
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) { root.handleDockHyprEvent(name, data); }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) {
            if (!event || event.name === "screencast" || event.name === "screencastv2") return;
            root.handleDockHyprEvent(event.name, event.data);
        }
    }
    // 120 ms after the last event: ask Hyprland for a fresh monitor/window snapshot over Quickshell's IPC socket (no process),
    // read it once the answer is in (a round trip takes ~1 ms; 40 ms leaves room on a busy desktop)
    Timer { id: busyDebounce; interval: 120; onTriggered: {
        // one shared geometry refresh when the shell offers one (it already owns the IPC round trip); otherwise the
        // two Quickshell refreshes as before.
        if (root.hub && typeof root.hub.refreshGeo === "function") { try { root.hub.refreshGeo(); } catch (err) { try { Hyprland.refreshMonitors(); Hyprland.refreshToplevels(); } catch (err2) { } } }
        else { try { Hyprland.refreshMonitors(); Hyprland.refreshToplevels(); } catch (err) { } }
        busyRead.restart();
    } }
    property bool minTilesStale: false
    Timer { id: busyRead; interval: 40; onTriggered: { root.refreshBusy(); if (root.minTilesStale) { root.minTilesStale = false; root.scheduleRebuild(); } } }

    // ── auto-hide self-heal: reconcile a swallowed pointer leave event with the real cursor position ──
    // Runs only while a Dock is held open by hover/popup state (DockLogic.dockHealWanted), so it costs nothing in idle.
    readonly property bool healWanted: {
        for (var nm in trashProbes) {
            var u = trashProbes[nm];
            if (u && DockLogic.dockHealWanted({ revealed: u.revealed, menuOpen: u.menuOpen, stackOpen: u.stackOpen,
                                                 dragging: u.dragging, tearing: u.tearing })) return true;
        }
        return false;
    }
    function healDue() {
        var now = Date.now();
        for (var nm in trashProbes) {
            var u = trashProbes[nm];
            if (!u) continue;
            if (u.menuOpen || u.stackOpen) return true;             // a stuck popup must not pin the Dock open
            if (u.revealed && !u.dragging && !u.tearing && now - u.lastHoverMs >= 700) return true;
        }
        return false;
    }
    function applyCursor(x, y) {
        for (var nm in trashProbes) {
            var u = trashProbes[nm];
            if (u && typeof u.healFromCursor === "function") u.healFromCursor(x, y);
        }
    }
    // Manual recovery (qs -c MacShell ipc call dock unstick): re-read the real cursor and reconcile every Dock right now,
    // even if the automatic heal timer is not armed. Safe to call at any time; a genuinely hovered Dock stays open.
    function unstickDocks() { cursorProc.running = true; }
    // Drop every hover/popup latch on every screen. Last-resort reset if the cursor cannot decide (e.g. it rests exactly on a
    // boundary): the next real pointer motion inside a Dock reveals it again.
    function resetDockLatches() {
        for (var nm in trashProbes) {
            var u = trashProbes[nm];
            if (!u) continue;
            u.revealed = false;
            if (u.menuOpen) u.menuItem = null;
            if (u.stackOpen) root.closeFolderStack();
        }
    }
    Process {
        id: cursorProc
        command: ["hyprctl", "cursorpos"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = DockLogic.parseCursorPos(text);
                if (p) root.applyCursor(p.x, p.y);
            }
        }
    }
    // hideMode "never" keeps the Dock visible: there is no auto-hide latch to heal and a popup must stay until clicked away.
    Timer { id: healTimer; interval: 900; repeat: true; running: root.healWanted && root.hideMode !== "never"; onTriggered: if (root.healDue()) cursorProc.running = true }

    // The Settings window has to be floating from its FIRST frame, otherwise Hyprland tiles it full size and it only jumps to
    // floating afterwards (the float dispatches below can only run once the window is mapped). A static window rule is applied
    // at map time, so the shell registers one itself (Hyprland 0.55+ Lua, `hyprctl eval`): no Hyprland config edit needed.
    // force = false keeps it idempotent (one rule per Hyprland session); a config reload drops it, so that re-registers it.
    function registerSettingsRule(force) {
        var rule = 'hl.window_rule({ name = "macshell-settings-float", match = { title = "^(macshell Settings)$" }, float = true, center = true, border_size = 0 })';
        var dockRule = 'hl.layer_rule({ name = "macshell-dock-noanim", match = { namespace = "^macdock$" }, no_anim = true })';
        var lua = force
            ? ('macshell_settings_rule = ' + rule + '; macshell_dock_rule = ' + dockRule)
            : ('macshell_settings_rule = macshell_settings_rule or ' + rule + '; macshell_dock_rule = macshell_dock_rule or ' + dockRule);
        Quickshell.execDetached(["hyprctl", "eval", lua]);
    }
    Timer { id: ruleReload; interval: 400; onTriggered: root.registerSettingsRule(true) }
    Connections {
        target: root.hasHyprHub ? root.hub : null
        function onHyprRawEvent(name, data) { if (name === "configreloaded") ruleReload.restart(); }
    }
    Connections {
        target: root.hasHyprHub ? null : Hyprland
        function onRawEvent(event) { if (event && event.name === "configreloaded") ruleReload.restart(); }
    }
    // minimized-window tiles follow the shell's minimize / restore record
    Connections {
        target: root.hub
        ignoreUnknownSignals: true
        function onMinimizedOrderChanged() { if (!root.minimizeToAppIcon) root.scheduleRebuild(); }
    }

    Component.onCompleted: {
        Quickshell.execDetached(["mkdir", "-p", configDir]);
        registerSettingsRule(false);
        scheduleRebuild();
        refreshBusy();
        trashCheck();
    }

    FileView {
        id: store
        path: root.configDir + "/pinned.json"
        atomicWrites: true
        printErrors: false
        onLoaded: {
            try {
                var a = JSON.parse(text());
                if (Array.isArray(a)) { root.pinned = a; root.scheduleRebuild(); }
            } catch (err) { }
        }
    }

    Connections {
        target: ToplevelManager.toplevels
        function onValuesChanged() { root.scheduleRebuild(); settle.restart(); tickDebounce.restart(); }
    }
    Connections {
        target: DesktopEntries.applications
        function onValuesChanged() { root.keyCache = new Map(); root.rebuild(); }
    }
    Timer { id: settle; interval: 350; onTriggered: root.scheduleRebuild() }
    Timer { id: pruneTimer; interval: 8200; onTriggered: root.scheduleRebuild() }

    // ───────────── UI ─────────────
    // Effective monitor for a pinned Dock: keeps root.monitor intact so hotplug reconnection restores the pin,
    // while falling back to the focused / first available screen if the pinned output is disconnected.
    readonly property string effectiveMonitor: {
        if (root.monitor === "") return "";
        var scs = Quickshell.screens;
        if (!scs || scs.length === 0) return "";
        for (var i = 0; i < scs.length; i++) {
            if (scs[i] && scs[i].name === root.monitor) return root.monitor;
        }
        var fm = Hyprland.focusedMonitor;
        return DockLogic.resolveDockMonitor(scs, root.monitor, fm ? fm.name : "");
    }

    Variants {
        // Only build a PanelWindow (glass backdrop + window captures) for the screens the Dock belongs on, so a
        // pool of them does not run on every monitor when root.monitor pins the Dock to one.
        model: (root.settingsReady && root.dockEnabled)
            ? DockLogic.dockScreens(Quickshell.screens, root.effectiveMonitor, "")
            : []

        PanelWindow {
            id: win
            required property var modelData
            screen: modelData
            visible: root.effectiveMonitor === "" || modelData.name === root.effectiveMonitor

            anchors {
                left: root.dockPosition === "bottom" || root.dockPosition === "left"
                right: root.dockPosition === "bottom" || root.dockPosition === "right"
                top: root.isVertical
                bottom: true
            }
            Binding { target: win; property: "margins.top"; value: (root.isVertical && root.bar && root.bar.barEnabled) ? root.bar.barH : 0 }
            readonly property bool popupOpen: ui.menuOpen || menu.visible || ui.stackOpen
            readonly property bool tuckedCollapsed: ui.tucked && !popupOpen && (root.isVertical
                ? Math.abs(dock.tuckOffX) >= dock.width + root.margin + 5
                : dock.tuckOffY >= dock.height + root.margin + 5)
            property bool tuckedSmall: false
            onTuckedCollapsedChanged: {
                if (tuckedCollapsed) tuckShrinkT.restart();
                else { tuckShrinkT.stop(); tuckedSmall = false; }
            }
            Timer { id: tuckShrinkT; interval: 350; onTriggered: if (win.tuckedCollapsed) win.tuckedSmall = true }
            // the surface grows for the popup (menu / folder stack). Closing it must NOT resize the layer
            // surface under a standing pointer: Hyprland re-picks the pointer only on the next real motion, so the resize
            // killed the icon hover (and its label) although the pointer never moved. The popup room therefore stays open
            // until the pointer has really left the Dock.
            property bool popupRoom: false
            onPopupOpenChanged: {
                if (popupOpen) { popupRoom = true; popupLeave.stop(); }
                else if (!hh.hovered) popupLeave.restart();
            }
            Timer { id: popupLeave; interval: 350; onTriggered: if (!win.popupOpen && !hh.hovered) win.popupRoom = false }
            readonly property int effDepth: (popupOpen || popupRoom) ? root.windowHeight : (tuckedSmall ? 4 : root.dockHeight)
            implicitWidth: root.isVertical ? effDepth : modelData.width
            implicitHeight: root.isVertical ? Math.max(100, modelData.height - root.marginTopOf(win)) : effDepth
            color: "transparent"

            exclusionMode: ExclusionMode.Normal
            exclusiveZone: root.hideMode === "never" ? root.bgHeight + root.margin : 0

            WlrLayershell.namespace: "macdock"
            WlrLayershell.layer: WlrLayer.Top
            // the Dock only takes the keyboard while one of its popups is open — otherwise it stays
            // WlrKeyboardFocus.None and never steals typing from a window. With a popup open the surface gets the keys, so
            // Escape (and the rest of ui's key handling) reaches it.
            WlrLayershell.keyboardFocus: (ui.menuOpen || ui.stackOpen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

            // Deterministic click-outside dismissal for the Dock context menu and folder stack
            // (works even when hideMode === "never", without conflicting with WlrKeyboardFocus.Exclusive).
            // Mapped ONLY while a popup is open (0 idle cost) over the exact complement of `win` so it
            // never overlaps `win`, never interferes with Escape/hover, and immediately closes on any outside press.
            PanelWindow {
                id: dismissWin
                screen: win.modelData
                visible: ui.menuOpen || ui.stackOpen
                anchors { left: true; right: true; top: true; bottom: true }
                Binding { target: dismissWin; property: "margins.bottom"; value: root.dockPosition === "bottom" ? win.height : 0 }
                Binding { target: dismissWin; property: "margins.left"; value: root.dockPosition === "left" ? win.width : 0 }
                Binding { target: dismissWin; property: "margins.right"; value: root.dockPosition === "right" ? win.width : 0 }
                exclusionMode: ExclusionMode.Ignore
                color: "transparent"
                WlrLayershell.namespace: "macdock-dismiss"
                WlrLayershell.layer: WlrLayer.Top
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.AllButtons
                    onPressed: {
                        ui.closeMenu();
                        if (ui.stackOpen) root.closeFolderStack();
                    }
                }
            }

            mask: Region { item: maskItem }

            // the lifted item lives in its own full-screen, click-through overlay so it can go anywhere on the screen
            // (the Dock's own surface only covers the bottom of the screen — it used to be cut off half way up)
            PanelWindow {
                id: tearWin
                screen: win.modelData
                visible: ui.tearing || tearLaunch.running || tearHome.running || ghostFade.running || oldOut.running
                anchors { left: true; right: true; top: true; bottom: true }
                exclusionMode: ExclusionMode.Ignore
                color: "transparent"
                mask: Region {}
                WlrLayershell.namespace: "macdock-drag"
                WlrLayershell.layer: WlrLayer.Overlay
                WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
                // the window where it WAS: a still copy that takes its place the instant the real window jumps to the
                // pointer, then fades and sinks away — so the old spot never just blinks empty
                Item {
                    id: oldSnap
                    property bool shown: false
                    property var oldTl: null
                    visible: shown && opacity > 0.01
                    opacity: 0
                    transformOrigin: Item.Center
                    RectangularShadow { anchors.fill: parent; radius: 10; blur: 30; offset.y: 8; color: Qt.rgba(0, 0, 0, 0.30) }
                    Rectangle { anchors.fill: parent; radius: 10; color: Qt.rgba(0.09, 0.08, 0.09, 0.88) }
                    SafeCapture {
                        id: oldSv
                        anchors.fill: parent
                        want: oldSnap.oldTl
                        wantLive: false
                        hold: true
                        healOnResize: false
                        graceMs: 250
                        layer.enabled: oldSnap.visible && oldSv.hasContent === true
                        layer.effect: MultiEffect { maskEnabled: true; maskSource: oldMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                    }
                    Item { id: oldMask; anchors.fill: parent; visible: false; layer.enabled: oldSv.layer.enabled; Rectangle { anchors.fill: parent; radius: 10; color: "black" } }
                    ParallelAnimation {
                        id: oldOut
                        NumberAnimation { target: oldSnap; property: "opacity"; from: 1; to: 0; duration: 340; easing.type: Easing.OutCubic }
                        NumberAnimation { target: oldSnap; property: "scale"; from: 1; to: 0.94; duration: 420; easing.type: Easing.OutQuint }
                        onFinished: { oldSnap.shown = false; oldSnap.oldTl = null; }
                    }
                }
                Item {
                    id: tearGhost
                    property real zoom: 1
                    property real wob: 0
                    readonly property bool isWin: ui.tearItem !== null && ui.tearItem.kind === "win"
                    // a window preview is picked up like the window itself: the higher it's pulled out of the Dock the
                    // closer it gets to the window's real size, held near its title bar (no wiggle — it's a window)
                    readonly property real liftRaw: isWin ? Math.max(0, Math.min(1, ui.tearDist() / 240)) : 0
                    property real lift: 1 - Math.pow(1 - liftRaw, 3)
                    Behavior on lift { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                    readonly property real thumbW: 170
                    readonly property real liftW: thumbW + (ui.tearW - thumbW) * lift
                    readonly property real grabFy: 0.5 + (0.035 - 0.5) * lift
                    readonly property real offY: tearWin.height - win.height   // Dock surface → screen coordinates
                    visible: opacity > 0.01
                    width: isWin ? liftW : root.iconSize * 1.12
                    height: isWin ? liftW * ui.tearH / ui.tearW : width
                    x: ui.tearX - width / 2
                    y: offY + ui.tearY - height * (isWin ? grabFy : 0.5)
                    scale: zoom
                    rotation: isWin ? 0 : wob
                    Image {
                        visible: !tearGhost.isWin
                        anchors.fill: parent
                        source: ui.tearSrc
                        sourceSize: Qt.size(256, 256)
                        smooth: true; mipmap: true
                    }
                    RectangularShadow {
                        visible: tearGhost.isWin
                        anchors.fill: parent; radius: 10
                        offset.y: 6 + 14 * tearGhost.lift; blur: 18 + 32 * tearGhost.lift; spread: 0
                        color: Qt.rgba(0, 0, 0, 0.30 + 0.15 * tearGhost.lift)
                    }
                    // translucent windows (terminals) get Hyprland's blur behind them; the lifted copy can't, so it gets a
                    // dark backing instead — otherwise it reads as a faint see-through ghost, not the window
                    Rectangle {
                        visible: tearGhost.isWin
                        anchors.fill: parent; radius: 10
                        color: Qt.rgba(0.09, 0.08, 0.09, 0.88)
                    }
                    SafeCapture {
                        id: gsv
                        visible: tearGhost.isWin && gsv.hasContent === true && gsv.held === gsv.want
                        anchors.fill: parent
                        want: (tearGhost.isWin && tearWin.visible && ui.tearItem && ui.tearItem.tl) ? ui.tearItem.tl : null
                        wantLive: tearGhost.isWin && tearWin.visible && tearGhost.visible && !root.previewHold
                        hold: root.previewHold
                        healOnResize: false
                        layer.enabled: gsv.visible
                        layer.effect: MultiEffect { maskEnabled: true; maskSource: gsvMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                    }
                    Item { id: gsvMask; anchors.fill: parent; visible: false; layer.enabled: gsv.visible; Rectangle { anchors.fill: parent; radius: 10; color: "black" } }
                    Rectangle {
                        visible: tearGhost.isWin
                        anchors.fill: parent; radius: 10; color: "transparent"
                        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.25)
                    }
                    // light wiggle while held
                    SequentialAnimation on wob {
                        running: ui.tearing
                        loops: Animation.Infinite
                        NumberAnimation { to: 2.5; duration: 90; easing.type: Easing.InOutSine }
                        NumberAnimation { to: -2.5; duration: 180; easing.type: Easing.InOutSine }
                        NumberAnimation { to: 0; duration: 90; easing.type: Easing.InOutSine }
                    }
                }
            }

            Item {
                id: ui
                anchors.fill: parent

                // the right-click menu ignored Escape because the Dock's layer had no keyboard focus and no key
                // handler at all. The surface takes focus only while a popup is open (see WlrLayershell.keyboardFocus above),
                // and this item holds the active focus then, so Escape closes the menu / the folder stack like it does on macOS.
                focus: ui.menuOpen || ui.stackOpen
                Keys.onEscapePressed: event => {
                    if (ui.menuOpen) { ui.menuItem = null; event.accepted = true; }
                    else if (ui.stackOpen) { root.closeFolderStack(); event.accepted = true; }
                }

                // Is the screen point (sx, sy) over this Dock's Trash cell? (the Dock's surface only covers the bottom of the screen,
                // so the point is turned into this surface's own coordinates first)
                property string dropAppKey: ""
                function dockItemAt(i) { return rep ? rep.itemAt(i) : null; }
                // the untucked Dock in monitor-local logical pixels, stretched to its screen edge (smart hide for floating windows);
                // null while this screen shows no Dock
                function dockZone() {
                    if (!win.visible || !win.modelData) return null;     // the screen is gone (hotplug): no zone
                    var sw = win.modelData.width, sh = win.modelData.height, w = dock.width * dock.scale, h = dock.height * dock.scale;
                    if (root.dockPosition === "left") return { x: 0, y: root.marginTopOf(win) + (sh - root.marginTopOf(win) - h) / 2, w: root.margin + w, h: h };
                    if (root.dockPosition === "right") return { x: sw - root.margin - w, y: root.marginTopOf(win) + (sh - root.marginTopOf(win) - h) / 2, w: root.margin + w, h: h };
                    return { x: (sw - w) / 2, y: sh - root.margin - h, w: w, h: root.margin + h };
                }
                function screenToUi(sx, sy) {
                    var lx = root.dockPosition === "right" ? (sx - (win.modelData.width - win.width)) : sx;
                    var ly = root.isVertical ? sy : (sy - (win.modelData.height - win.height));
                    return Qt.point(lx, ly);
                }
                function trashHit(sx, sy) {
                    if (!root.showTrash || tucked) return false;
                    var pt = screenToUi(sx, sy);
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || !c.modelData || c.modelData.special !== "trash") continue;
                        var p = c.mapToItem(ui, 0, 0), pad = 18;
                        return pt.x >= p.x - pad && pt.x <= p.x + c.width + pad && pt.y >= p.y - 44 && pt.y <= p.y + c.height + pad;
                    }
                    return false;
                }
                function appDropHit(sx, sy) {
                    if (tucked) return "";
                    var pt = screenToUi(sx, sy);
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || c.isSep || !c.modelData) continue;
                        if (c.modelData.special === "trash" || c.modelData.special === "apps" || c.modelData.kind === "win") continue;
                        var p = c.mapToItem(ui, 0, 0), pad = 10;
                        if (pt.x >= p.x - pad && pt.x <= p.x + c.width + pad && pt.y >= p.y - pad && pt.y <= p.y + c.height + pad)
                            return String(c.modelData.key || "");
                    }
                    return "";
                }
                property int trashKick: 0
                property int trashEmptyKick: 0
                property bool trashArmed: false
                function dragReveal(on) {
                    if (on) { hideTimer.stop(); revealed = true; }
                    else hideTimer.restart();
                }
                function trashCenter() {
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || !c.modelData || c.modelData.special !== "trash") continue;
                        var p = c.mapToItem(ui, c.width / 2, c.height / 2);
                        // undo screenToUi: a right-anchored dock offsets x by the panel width, vertical docks never offset y
                        var sx = root.dockPosition === "right" ? p.x + (win.modelData.width - win.width) : p.x;
                        var sy = root.isVertical ? p.y : p.y + (win.modelData.height - win.height);
                        return Qt.point(sx, sy);
                    }
                    return null;
                }
                // Replace the map (never mutate it in place): QML only re-evaluates bindings such as root.healWanted when the
                // property value changes, so an in-place edit leaves the heal timer permanently disarmed.
                Component.onCompleted: {
                    var m = {};
                    for (var k in root.trashProbes) m[k] = root.trashProbes[k];
                    m[win.modelData.name] = ui;
                    root.trashProbes = m;
                    genieRectsTimer.restart();
                }
                // By identity: on hotplug the screen (win.modelData) is already null here, and a name lookup threw and left
                // this probe behind as a dead entry.
                Component.onDestruction: root.trashProbes = DockLogic.dropProbes(root.trashProbes, ui)

                // Optional genie minimize (see contrib/genie): where each app icon sits on screen (global logical px), so the
                // genie can aim at the app's own icon on the window's monitor.
                // Only written when the helper is installed.
                FileView {
                    id: genieRectsFile
                    path: root.genieRuntime + "/macshell-dock-rects-" + String(win.modelData.name).replace(/[^a-zA-Z0-9_.-]/g, "_") + ".json"
                    printErrors: false
                    atomicWrites: true
                }
                Timer { id: genieRectsTimer; interval: 300; onTriggered: ui.genieWriteRects() }
                Connections { target: row; function onWidthChanged() { genieRectsTimer.restart(); } function onXChanged() { genieRectsTimer.restart(); } }
                Connections { target: root; function onItemsChanged() { genieRectsTimer.restart(); } }
                function iconRect(appId) {
                    var want = String(appId || "").toLowerCase();
                    var wantKey = want !== "" ? root.keyOf(appId) : "";
                    var top = win.modelData.y + win.modelData.height - win.height;
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || c.isSep || c.modelData.kind !== "app") continue;
                        var k = String(c.modelData.key || "").toLowerCase();
                        var aid = String(c.modelData.appId || "").toLowerCase();
                        if ((want !== "" && (k === want || aid === want)) || (wantKey !== "" && k === wantKey)) {
                            var icon = c.iconImg;
                            var p = icon.mapToItem(null, 0, 0);
                            return { x: Math.round(win.modelData.x + p.x), y: Math.round(top + p.y), width: Math.round(icon.width), height: Math.round(icon.height) };
                        }
                    }
                    return null;
                }
                function cellRect(c) {
                    var icon = c.iconImg;
                    var p = icon.mapToItem(null, 0, 0);
                    var top = win.modelData.y + win.modelData.height - win.height;
                    return { x: Math.round(win.modelData.x + p.x), y: Math.round(top + p.y), width: Math.round(icon.width), height: Math.round(icon.height) };
                }
                function winRect(addr) {
                    var want = String(addr || "").replace(/^0x/i, "").trim().toLowerCase();
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (c && !c.isSep && c.modelData.kind === "win" && !c.leavingCell && c.winAddr === want && c.iconImg.width > 1) return cellRect(c);
                    }
                    return null;
                }
                // a new window tile opens right before the Apps / folders / Trash group: aim half a cell left of its first icon
                function slotRect() {
                    var last = null;
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || c.isSep) continue;
                        if (c.modelData.special === "apps" || c.modelData.special === "folder" || c.modelData.special === "trash") {
                            var r = cellRect(c);
                            var step = (root.iconSize + root.spacing) / 2;
                            return root.isVertical ? { x: r.x, y: r.y - step, width: r.width, height: r.height }
                                                   : { x: r.x - step, y: r.y, width: r.width, height: r.height };
                        }
                        last = c;
                    }
                    return last ? cellRect(last) : null;
                }
                function genieWriteRects() {
                    if (!genieProbe.loaded) return;
                    var map = {};
                    var top = win.modelData.y + win.modelData.height - win.height;
                    for (var i = 0; i < rep.count; i++) {
                        var c = dockItemAt(i);
                        if (!c || c.isSep || c.modelData.kind !== "app") continue;
                        var icon = c.iconImg;
                        var p = icon.mapToItem(null, 0, 0);
                        var r = [Math.round(win.modelData.x + p.x), Math.round(top + p.y), Math.round(icon.width), Math.round(icon.height)];
                        if (c.modelData.key) map[String(c.modelData.key).toLowerCase()] = r;
                        if (c.modelData.appId) map[String(c.modelData.appId).toLowerCase()] = r;
                    }
                    genieRectsFile.setText(JSON.stringify(map));
                }

                // pointer x, followed EXACTLY (no animation). This used to ease over 55 ms, restarted on every pointer event: moving
                // the mouse quickly left the magnification a few frames behind the pointer, worse with many icons
                property real mx: 0
                property real rawMx: 0
                property real my: 0
                property real rawMy: 0
                FrameAnimation {
                    readonly property bool moveX: ui.mx !== ui.rawMx && (!ui.menuOpen || hh.point.position.y > ui.activeTop)
                    running: hh.hovered && !ui.dragging && (moveX || ui.my !== ui.rawMy)
                    onTriggered: {
                        if (moveX) ui.mx = ui.rawMx;
                        if (ui.my !== ui.rawMy) ui.my = ui.rawMy;
                    }
                }
                property bool revealed: false
                property var menuItem: null
                property var menuModel: []
                property string armed: ""            // label of a confirm-type entry that was clicked once (e.g. Empty Trash)
                property real menuTailX: -1
                function updateMenuTail() {
                    if (!menuOpen) return;
                    var w = menuW;
                    var idealX = menuCx - w / 2;
                    var clampedX = Math.max(8, Math.min(ui.width - w - 8, idealX));
                    menuTailX = Math.round(menuCx - clampedX);
                }
                onMenuItemChanged: {
                    armed = "";
                    if (menuItem === null) {
                        menuCell = null;
                        menuIconTop = -1;
                        menuTailX = -1;
                    } else {
                        updateMenuTail();
                    }
                }
                // the cell the right-click menu belongs to: while the menu is open it follows that icon (its centre and its top edge), the
                // way the hover label does, as the icons magnify and the Dock widens / narrows
                property Item menuCell: null
                property real menuIconTop: -1
                function cellIcon(c) { return c ? c.iconImg : null; }
                function syncMenu() {
                    var c = menuCell, icon = cellIcon(c);
                    if (!c || !icon) return;
                    var p = c.mapToItem(ui, c.width / 2, 0);
                    if (Math.abs(p.x - menuCx) > 0.05) menuCx = p.x;
                    var t = icon.mapToItem(ui, 0, 0).y;
                    if (Math.abs(t - menuIconTop) > 0.05) menuIconTop = t;
                    if (menuTailX < 0) updateMenuTail();
                }
                FrameAnimation { running: ui.menuOpen && ui.menuCell !== null; onTriggered: ui.syncMenu() }
                property real menuCx: 0
                // the menu is as wide as its longest entry (measured here whenever a menu is built)
                property real menuTextW: 0
                readonly property real menuW: Math.max(Math.round(168 * root.labelK), Math.min(Math.round(360 * root.labelK), Math.ceil(menuTextW) + Math.round(38 * root.labelK)))
                TextMetrics {
                    id: menuTm
                    font.pixelSize: Math.max(9, Math.round(13 * root.labelK))
                    font.family: root.fontForWeight(Font.Normal, root.fontFamily)
                }
                function measureMenu() {
                    var w = 0;
                    for (var i = 0; i < menuModel.length; i++) {
                        var e = menuModel[i];
                        if (e.kind === "sep") continue;
                        menuTm.text = I18n.tr(e.label);
                        w = Math.max(w, menuTm.advanceWidth);
                        if (e.confirm === true) { menuTm.text = I18n.tr("Click again to confirm"); w = Math.max(w, menuTm.advanceWidth); }
                    }
                    menuTextW = w;
                }
                onMenuModelChanged: {
                    measureMenu();
                    updateMenuTail();
                }
                function closeMenu() { menuItem = null; }
                readonly property bool menuOpen: menuItem !== null
                readonly property bool wantsHide: root.hideMode === "always"
                    || (root.hideMode === "smart" && root.busyMonitors[win.modelData.name] === true)
                property bool dragging: false
                property int dragIndex: -1
                property int dragTarget: -1
                property string dragKey: ""
                property bool dragTail: false          // "Apps" is being dragged out of its default spot (everything between shifts, separators included)
                property real dragPressX: 0
                property real dragDelta: 0
                property real dragShiftW: 0
                property bool justDragged: false
                // tear-off: an icon dragged up out of the Dock follows the pointer (wiggling); dropped over the desktop it
                // zooms up and fades while the app opens / comes to the front, dropped back on the Dock it flies home
                property bool tearing: false
                property var tearItem: null
                property string tearSrc: ""
                property real tearX: 0
                property real tearY: 0
                property real tearHomeX: 0
                property real tearHomeY: 0
                // window being dragged: its real size (capped) and Hyprland address
                property real tearW: 900
                property real tearH: 600
                property string tearAddr: ""
                // the real window: once its preview (pulled out of the Dock) has grown to the window's size, the real window
                // takes over under the pointer and follows it (like Super + drag) until the button is let go; a still copy
                // fades away where it used to be
                property bool following: false
                property bool oldVisible: false
                NumberAnimation {
                    id: ghostFade
                    target: tearGhost; property: "opacity"; to: 0; duration: 180; easing.type: Easing.OutCubic
                    onFinished: if (!ui.tearing) ui.tearItem = null
                }
                onTearXChanged: {
                    if (following) Qt.callLater(moveReal);
                    else if (root.isVertical && tearing && tearAddr && tearGhost.liftRaw >= 1) handoff();
                }
                onTearYChanged: {
                    if (following) Qt.callLater(moveReal);
                    else if (tearing && tearAddr && tearGhost.liftRaw >= 1) handoff();
                }
                function wsel() { return 'window = "address:' + tearAddr + '"'; }
                function realPos() {
                    return { x: Math.round(win.modelData.x + tearX - tearW / 2),
                             y: Math.round(win.modelData.y + tearGhost.offY + tearY - tearH * 0.035) };
                }
                function moveReal() {
                    if (!following || !tearAddr) return;
                    var p = realPos();
                    Hyprland.dispatch('hl.dsp.window.move({ x = ' + p.x + ', y = ' + p.y + ', "exact", ' + wsel() + ' })');
                }
                function handoff() {
                    if (following || !tearAddr) return;
                    following = true;
                    var mon = Hyprland.monitorFor(win.modelData);
                    var ws = (mon && mon.activeWorkspace) ? String(mon.activeWorkspace.name) : "";
                    var p = realPos(), sel = wsel();
                    // a workspace name with a quote (or backslash) used to break / inject the Lua eval
                    if (ws) Hyprland.dispatch('hl.dsp.window.move({ workspace = ' + JSON.stringify(ws) + ', follow = false, ' + sel + ' })');
                    Hyprland.dispatch('hl.dsp.window.fullscreen_state({ internal = 0, client = 0, ' + sel + ' })');
                    Hyprland.dispatch('hl.dsp.window.float({ action = "enable", ' + sel + ' })');
                    Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "no_anim", value = "1", ' + sel + ' })');
                    Hyprland.dispatch('hl.dsp.window.resize({ x = ' + Math.round(tearW) + ', y = ' + Math.round(tearH) + ', "exact", ' + sel + ' })');
                    Hyprland.dispatch('hl.dsp.window.move({ x = ' + p.x + ', y = ' + p.y + ', "exact", ' + sel + ' })');
                    if (tearItem && tearItem.tl) tearItem.tl.activate();
                    if (oldVisible) { oldSnap.scale = 1; oldSnap.opacity = 1; oldSnap.shown = true; oldOut.restart(); }
                    // the real window appears exactly where its preview is, the preview fades off it
                    ghostFade.restart();
                }
                function finishFollow() {
                    following = false;
                    tearing = false;
                    if (tearAddr) Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "no_anim", value = "0", ' + wsel() + ' })');
                    tearAddr = "";
                    if (!ghostFade.running) tearItem = null;
                }
                function hyprOf(tl) {
                    var v = Hyprland.toplevels.values;
                    for (var i = 0; i < v.length; i++) if (v[i].wayland === tl) return v[i];
                    return null;
                }
                function beginTear(item, src, homeX, homeY) {
                    if (dragging) { dragTarget = dragIndex; endDrag(); }
                    menuItem = null;
                    tearItem = item; tearSrc = src; tearHomeX = homeX; tearHomeY = homeY;
                    tearGhost.opacity = 1; tearGhost.zoom = 1;
                    following = false; ghostFade.stop();
                    tearAddr = "";
                    if (item.kind === "win") {
                        var h = hyprOf(item.tl), o = h ? h.lastIpcObject : null;
                        tearAddr = h ? ("0x" + h.address.replace(/^0x/, "")) : "";
                        var sw = win.modelData.width, sh = win.modelData.height;
                        var w = (o && o.size) ? o.size[0] : (gsv.implicitWidth || 900);
                        var hh = (o && o.size) ? o.size[1] : (gsv.implicitHeight || 600);
                        // a fullscreen / huge window comes off as a comfortable floating size, like macOS restoring it
                        var k = Math.min(1, (sw * 0.78) / w, (sh * 0.78) / hh);
                        tearW = Math.round(w * k); tearH = Math.round(hh * k);
                        // where it is now: if that's on screen here, a still copy will stand in for it at the hand-off
                        var mon0 = Hyprland.monitorFor(win.modelData);
                        oldSnap.shown = false; oldOut.stop(); oldSnap.oldTl = null;
                        oldVisible = !!(o && o.at && o.workspace && mon0 && mon0.activeWorkspace && o.workspace.id === mon0.activeWorkspace.id);
                        if (oldVisible) {
                            oldSnap.x = o.at[0] - win.modelData.x; oldSnap.y = o.at[1] - win.modelData.y;
                            oldSnap.width = o.size[0]; oldSnap.height = o.size[1];
                            oldSnap.oldTl = item.tl;          // one still frame (live: false)
                        }
                    } else {
                        oldSnap.shown = false; oldOut.stop(); oldSnap.oldTl = null;
                    }
                    tearing = true;
                }
                function endTear() {
                    if (!tearing) return;
                    // a window: let go wherever the pointer is — it simply stays there
                    if (tearAddr && (following || tornOut())) {
                        if (!following) handoff();
                        finishFollow();
                        justDragged = true;
                        Qt.callLater(function () { ui.justDragged = false; });
                        return;
                    }
                    tearing = false;
                    oldSnap.oldTl = null;
                    justDragged = true;
                    Qt.callLater(function () { ui.justDragged = false; });
                    if (tornOut()) {
                        tearLaunch.item = tearItem;
                        tearLaunch.restart();               // enlarge + fade, then open / focus
                    } else {
                        // back on the Dock: the preview flies home and the window fades back in where it was
                        tearHome.restart();                 // back to its place
                    }
                }

                function pinnedCount() {
                    var n = 0;
                    for (var i = 0; i < root.items.length; i++) {
                        var it = root.items[i];
                        if (it.kind === "app" && it.pinned && (!it.special || it.special === "apps")) n++;
                        else break;
                    }
                    return n;
                }
                function naturalCenter(i) {
                    var c = dockItemAt(i);
                    if (!c) return 0;
                    return root.isVertical ? row.mapToItem(ui, 0, c.y + c.height / 2).y
                                           : row.mapToItem(ui, c.x + c.width / 2, 0).x;
                }
                function tearDist() {
                    if (root.isVertical)
                        return root.dockPosition === "left"
                            ? tearX - (root.margin + root.bgHeight)
                            : (width - root.margin - root.bgHeight) - tearX;
                    return activeTop - tearY;
                }
                function tornOut() { return tearDist() > 30; }
                function beginDrag(index, key, pressX, shiftW) {
                    menuItem = null;
                    dragIndex = index;
                    dragTarget = index;
                    dragKey = key;
                    dragTail = index >= pinnedCount();
                    dragPressX = pressX;
                    dragDelta = 0;
                    dragShiftW = shiftW;
                    dragging = true;
                }
                function dragUpdate(absX) {
                    dragDelta = absX - dragPressX;
                    var center = naturalCenter(dragIndex) + dragDelta;
                    var P = pinnedCount(), t = 0;
                    for (var j = 0; j < P; j++) {
                        if (j === dragIndex) continue;
                        if (naturalCenter(j) < center) t++;
                    }
                    // from its default spot "Apps" only moves once it is dropped among the pinned icons
                    if (dragTail) { dragTarget = (t >= P) ? dragIndex : t; return; }
                    dragTarget = t;
                }
                function shiftFor(i) {
                    if (dragIndex < i && i <= dragTarget) return -dragShiftW;
                    if (dragTarget <= i && i < dragIndex) return dragShiftW;
                    return 0;
                }
                function endDrag() {
                    var from = dragIndex, to = dragTarget;
                    dragging = false;
                    dragKey = "";
                    dragIndex = -1;
                    dragTarget = -1;
                    dragTail = false;
                    dragDelta = 0;
                    justDragged = true;
                    Qt.callLater(function () { ui.justDragged = false; });
                    if (to !== from) root.reorderPinned(from, to);
                }
                function cancelDrag() {
                    dragging = false;
                    dragKey = "";
                    dragIndex = -1;
                    dragTarget = -1;
                    dragTail = false;
                    dragDelta = 0;
                }
                function cancelTear() {
                    // a cancelled tear-off must undo the `no_anim=1` the hand-off set, exactly like finishFollow(),
                    // or the window keeps its animations switched off for the rest of its life.
                    if (tearAddr && following) Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "no_anim", value = "0", ' + wsel() + ' })');
                    tearing = false;
                    following = false;
                    tearAddr = "";
                    tearItem = null;
                    tearGhost.opacity = 1;
                    tearGhost.zoom = 1;
                }

                SequentialAnimation {
                    id: tearLaunch
                    property var item: null
                    ParallelAnimation {
                        NumberAnimation { target: tearGhost; property: "zoom"; to: tearGhost.isWin ? 2.0 : 2.6; duration: 460; easing.type: Easing.OutQuint }
                        NumberAnimation { target: tearGhost; property: "opacity"; to: 0; duration: 460; easing.type: Easing.OutCubic }
                        NumberAnimation { target: tearGhost; property: "wob"; to: 0; duration: 200 }
                    }
                    ScriptAction { script: { if (tearLaunch.item) root.activate(tearLaunch.item, false); ui.tearItem = null; } }
                }
                ParallelAnimation {
                    id: tearHome
                    NumberAnimation { target: ui; property: "tearX"; to: ui.tearHomeX; duration: 420; easing.type: Easing.OutQuint }
                    NumberAnimation { target: ui; property: "tearY"; to: ui.tearHomeY; duration: 420; easing.type: Easing.OutQuint }
                    NumberAnimation { target: tearGhost; property: "wob"; to: 0; duration: 200 }
                    onFinished: { ui.tearItem = null; ui.tearAddr = ""; }
                }

                readonly property bool stackOpen: root.stackFolder !== null && (root.stackScreen === "" || root.stackScreen === win.modelData.name)
                readonly property bool tucked: wantsHide && !revealed && !menuOpen && !stackOpen && !dragging && !tearing
                readonly property bool resting: !hh.hovered && !menuOpen && !stackOpen && !dragging && !tearing
                readonly property real refLeft: (width - root.totalW0) / 2
                readonly property real refTop: (height - root.totalW0) / 2
                readonly property real activeTop: height - root.margin - root.bgHeight
                                                  - root.iconSize * (root.effMag - 1) - 12
                readonly property bool active: dragging || (hh.hovered && !tucked && (root.isVertical
                                                  ? (root.dockPosition === "left" ? hh.point.position.x < root.margin + root.bgHeight + root.iconSize * (root.effMag - 1) + 16
                                                                                  : hh.point.position.x > width - (root.margin + root.bgHeight + root.iconSize * (root.effMag - 1) + 16))
                                                  : (hh.point.position.y > activeTop || (menuOpen && hh.point.position.y > menu.y))))
                property real strength: active ? 1 : 0
                Behavior on strength { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }

                property int glassBurstTick: 0
                property int glassWindows: 0       // backdrop windows that reach the Dock glass
                property real lastUiBurstMs: 0
                function pokeGlass() {
                    var now = Date.now();
                    if (now - lastUiBurstMs < 150) return;
                    lastUiBurstMs = now;
                    glassBurstTick++;
                }
                onTuckedChanged: pokeGlass()
                onRevealedChanged: pokeGlass()
                onMenuOpenChanged: pokeGlass()
                onStackOpenChanged: pokeGlass()
                onDraggingChanged: pokeGlass()
                onTearingChanged: pokeGlass()

                property real lastHoverMs: 0
                HoverHandler {
                    id: hh
                    onPointChanged: {
                        ui.lastHoverMs = Date.now();
                        if (!hovered || ui.dragging) return;
                        ui.pokeGlass();
                        if (!ui.revealed) { hideTimer.stop(); ui.revealed = true; }     // the pointer is really inside: keep the Dock open
                        ui.rawMx = point.position.x;
                        ui.rawMy = point.position.y;
                        if (ui.strength < 0.02) { ui.mx = ui.rawMx; ui.my = ui.rawMy; }     // coming in from outside: start under the pointer
                    }
                    onHoveredChanged: {
                        ui.lastHoverMs = Date.now();
                        ui.pokeGlass();
                        if (hovered) { hideTimer.stop(); ui.revealed = true; }
                        else hideTimer.restart();
                    }
                }
                Timer { id: hideTimer; interval: root.hideDelay; onTriggered: if (!ui.dragging && !ui.tearing) ui.revealed = false }

                // Popups and drags hold the Dock open on their own. When the last one ends the hide timer is re-armed, so a
                // one-shot timer that already fired during the interaction can never leave the Dock pinned open.
                readonly property bool holdOpen: ui.dragging || ui.tearing || ui.menuOpen || ui.stackOpen
                onHoldOpenChanged: {
                    if (holdOpen) { hideTimer.stop(); return; }
                    if (hh.hovered) { hideTimer.stop(); ui.revealed = true; }
                    else hideTimer.restart();
                }

                // Called by the root cursor reconciliation with the real cursor at (cx, cy) in global layout pixels.
                // A HoverHandler that missed the leave event keeps `hovered` true forever; this drops every latch the
                // stale hover left behind (and revives the Dock if the enter event was the one that got lost).
                function healFromCursor(cx, cy) {
                    if (ui.dragging || ui.tearing) return;
                    // Only the visible bar band keeps a hover-revealed Dock open. Using the whole PanelWindow surface would let
                    // a pointer resting in the empty magnification headroom (the top edge of the expanded surface) pin the
                    // Dock open forever — the "stuck at h=184" state seen on DP-3/DP-2. An open popup still counts by its
                    // full (taller/wider) popup surface.
                    var keepOpen = DockLogic.dockHoldsOpen(win.modelData, cx, cy, {
                        position: root.dockPosition,
                        marginTop: root.marginTopOf(win),
                        margin: root.margin,
                        barW: dock.width * dock.scale,
                        barH: dock.height * dock.scale,
                        magReach: root.iconSize * (root.effMag - 1) + 12,
                        surfaceW: win.width,
                        surfaceH: win.height,
                        popupOpen: ui.menuOpen || ui.stackOpen,
                        barPad: 6
                    });
                    if (keepOpen) {
                        if (!hh.hovered) { hideTimer.stop(); ui.revealed = true; }
                        return;
                    }
                    ui.revealed = false;
                    // hideMode "never" keeps the Dock visible anyway: a popup there is only dismissed by an explicit click,
                    // never just because the pointer moved away (the heal then has nothing to fix).
                    if (root.hideMode !== "never") {
                        if (ui.menuOpen) ui.menuItem = null;
                        if (ui.stackOpen) root.closeFolderStack();
                    }
                }

                // ── Liquid Glass backdrop: wallpaper + the live windows behind the Dock, in screen coordinates ──
                // Built from per-window captures (not a screen capture) so the Dock never ends up refracting itself.
                Loader {
                    id: glassBackdrop
                    active: root.backdropLoaded
                    // opaque wrapper: translucent windows (btop in a transparent terminal, Settings...) leave alpha < 1 in the backdrop,
                    // which made the Dock's hover label / right-click menu see-through to the REAL screen (sharp, weakly blurred).
                    // The backdrop is rendered once into the wrapper over an opaque base, so the glass always gets alpha 1.
                    sourceComponent: Item {
                        id: flatRoot
                        x: root.dockPosition === "right" ? -(win.modelData.width - ui.width) : 0
                        y: root.isVertical ? 0 : -(win.modelData.height - ui.height)
                        width: win.modelData.width
                        height: win.modelData.height
                        // the glass only reads this copy through a blur of >= 8 px: half the physical resolution (0.5 × window DPR) needs a quarter of the VRAM; 0 = Qt default (logical size × DPR)
                        readonly property real ts: root.glassBlur + root.dockBlurBoost >= 8 ? 0.5 * win.devicePixelRatio : 0
                        Rectangle { x: -160; y: -160; width: parent.width + 320; height: parent.height + 320; color: "#000000" }
                        // flatSrc used to feed the 4 removed edge-mirror FBOs; keeping it live over `bd`
                        // inside `flatRoot` (the sourceItem of `bsrc`) forced a redundant full-screen FBO render and a
                        // secondary dirty/commit pass ~12 ms after every capture frame. Kept as a disabled zero-cost stub
                        // (`sourceItem: null`, `visible: false`) only because tests/test_window_management.mjs asserts its id/live.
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
                        width: win.modelData.width
                        height: win.modelData.height

                        readonly property string targetPath: root.fileUrl(root.wallpaperFor(win.modelData.name))
                        property string shownPath: ""
                        onTargetPathChanged: if (targetPath.toString() === "") shownPath = ""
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
                            preferred: Quickshell.screens.length > 0 && win.modelData.name === Quickshell.screens[0].name
                            paused: ui.tucked || (!!root.bar && (root.bar.gaming || root.bar.screenCovered[win.modelData.name] === true))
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
                                // only keep capturing windows that actually reach the Dock (+ refraction margin)
                                // real-time: EVERY visible window stays captured (also while the Dock is tucked and for windows far from the Dock), so a window
                                // dragged over the Dock or a revealed Dock never starts from the bare wallpaper
                                readonly property bool nearNow: root.glassRT || (!ui.tucked
                                    && x < dock.x + dock.width + 48 && x + width > dock.x - 48
                                    && y < dockTop + dock.height + 48
                                    && y + height > dockTop - 48)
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
                                    // window/workspace/focus/dock activity, then 0.4 Hz idle refresh while static).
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
                                    wantLive: root.glassRT && canRun && gw.overlap && !ui.tucked && !ui.resting && !gw.fsHold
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
                                if (root.monData[i].name === win.modelData.name) mon = root.monData[i];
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
                                var z = cl.floating ? 100 - Math.min(cl.focusHistoryID, 90) : 0;   // floating on top, most recently focused highest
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
                }

                // Second hider for the Liquid Glass backdrop: bsrc unloads with glassLayer when Liquid Glass turns off (Game Mode),
                // but the backdrop stays loaded 450 ms to drain its captures and was drawn as gray window placeholders.
                ShaderEffectSource {
                    sourceItem: root.loaderItem(glassBackdrop)
                    hideSource: true
                    live: false
                    width: 1; height: 1
                    opacity: 0
                }

                Item {
                    id: maskItem
                    readonly property real maskW: hh.hovered ? Math.min(ui.width, Math.ceil((dock.width + 8) / 64) * 64) : dock.width
                    readonly property real maskH: hh.hovered ? Math.min(ui.height, Math.ceil((dock.height + 8) / 64) * 64) : dock.height
                    x: (ui.menuOpen || ui.stackOpen) ? 0
                       : (root.dockPosition === "left" ? 0
                       : (root.dockPosition === "right" ? (ui.tucked ? ui.width - 3 : Math.max(0, dock.x - (hh.hovered ? root.iconSize * (root.effMag - 1) + 16 : 0)))
                       : (ui.width - maskW) / 2))
                    width: (ui.menuOpen || ui.stackOpen) ? ui.width
                           : (root.dockPosition === "left" ? (ui.tucked ? 3 : Math.min(ui.width, dock.x + dock.width + (hh.hovered ? root.iconSize * (root.effMag - 1) + 16 : 0)))
                           : (root.dockPosition === "right" ? ui.width - x : maskW))
                    y: (ui.menuOpen || ui.stackOpen) ? 0
                       : (root.isVertical ? (ui.height - maskH) / 2
                       : (ui.tucked ? ui.height - 3 : (hh.hovered ? ui.activeTop : dock.y)))
                    height: (ui.menuOpen || ui.stackOpen) ? ui.height
                            : (root.isVertical ? maskH : ui.height - y)
                }

                Item {
                    id: dock
                    width: root.isVertical ? root.bgHeight : (row.implicitWidth + root.hPad * 2)
                    height: root.isVertical ? (row.implicitHeight + root.hPad * 2) : root.bgHeight
                    scale: root.isVertical
                           ? (height > (ui.height - 24) ? Math.max(0.55, (ui.height - 24) / height) : 1.0)
                           : (width > (ui.width - 24) ? Math.max(0.55, (ui.width - 24) / width) : 1.0)
                    transformOrigin: root.dockPosition === "left" ? Item.Left : (root.dockPosition === "right" ? Item.Right : Item.Bottom)
                    property real tuckOffX: (root.dockPosition === "left" ? -1 : 1) * (ui.tucked ? width + root.margin + 6 : 0)
                    property real tuckOffY: ui.tucked ? height + root.margin + 6 : 0
                    Behavior on tuckOffX { enabled: root.isVertical; NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                    Behavior on tuckOffY { enabled: !root.isVertical; NumberAnimation { duration: 240; easing.type: Easing.OutCubic } }
                    x: root.dockPosition === "left"
                       ? (root.margin + tuckOffX)
                       : (root.dockPosition === "right"
                          ? (ui.width - root.margin - width + tuckOffX)
                          : (ui.width - width) / 2)
                    y: root.isVertical
                       ? (ui.height - height) / 2
                       : (ui.height - root.margin - height + tuckOffY)
                    onXChanged: ui.pokeGlass()
                    onYChanged: ui.pokeGlass()
                    onWidthChanged: ui.pokeGlass()
                    onHeightChanged: ui.pokeGlass()

                    // ── Apple Liquid Glass: real-time refraction of the backdrop (see liquidglass.frag) ──
                    Loader {
                        id: glassLayer
                        anchors.fill: parent
                        active: root.liquidActive          // exactly as before: runs on the shared shader until dockglass.frag is built, then swaps
                        sourceComponent: Item {
                            id: dg
                            // wallpaper's dominant colour: the edge light leans toward it (slides to the new colour when the wallpaper changes)
                            property color edgeCol: root.bar ? root.bar.menuBorderColor : "#8A9AB5"
                            Behavior on edgeCol { ColorAnimation { duration: 450; easing.type: Easing.OutCubic } }
                            // blurring at half resolution is visually identical for radii >= 8 px and costs a quarter of the GPU work
                            // the Dock gets extra blur on top of the shared Blur slider (dockBlurBoost px), so it is frosted even at the default setting
                            readonly property real eb: root.glassBlur + root.dockBlurBoost
                            readonly property real ds: eb >= 8 ? 0.5 : 1.0
                            readonly property real bn: eb * 1.5 * ds / 64.0
                            readonly property real margin: 72      // extra backdrop captured around the Dock (refraction + blur reach)
                            readonly property real padPx: root.dockGlassNew ? 30 : LiquidGlass.SHADER_PAD   // shader item padding (shadow room); dockglass.frag needs >= 30, the shared shader uses LiquidGlass.SHADER_PAD

                            // The backdrop is captured over a FIXED rectangle: the Dock at its widest (fully magnified), in 128 px steps, centred on the
                            // Dock. It used to follow dock.width, and the Dock gets wider and narrower with every pointer move while icons magnify, so
                            // 3-5 GPU textures (this capture, both blur passes, the blur's own buffers) were re-allocated on EVERY pointer move, and
                            // the more icons were pinned the bigger they were. That was the stutter / lag of the magnification. Now the textures keep
                            // their size and only the shader's offset moves.
                            readonly property real magExtra: root.iconSize * (root.effMag - 1) * (root.magRadius / (root.iconSize + root.spacing) + 1)
                            readonly property real capInner: Math.min(Math.ceil(Math.max(root.isVertical ? dock.height : dock.width, root.totalW0 + 2 * root.hPad + magExtra) / 128) * 128,
                                                                      (root.isVertical ? win.modelData.height : win.modelData.width) + 320 - 2 * (padPx + margin))
                            readonly property real capW: (root.isVertical ? dock.width : capInner) + 2 * (padPx + margin)
                            readonly property real capH: (root.isVertical ? capInner : dock.height) + 2 * (padPx + margin)
                            readonly property real capX: root.dockPosition === "left"
                                                         ? (root.margin - padPx - margin)
                                                         : (root.dockPosition === "right"
                                                            ? (win.modelData.width - root.margin - dock.width - padPx - margin)
                                                            : (ui.width - capW) / 2)
                            readonly property real capY: root.isVertical
                                                         ? (ui.height - capH) / 2
                                                         : (ui.height - root.margin - dock.height + (win.modelData.height - ui.height) - padPx - margin)
                            // The FBO chain below re-renders only while something on or behind the Dock can change: hover / magnification,
                            // a window reaching the glass, a playing live wallpaper, or the 1.5 s after any Dock / compositor event.
                            // At static idle it holds its last frame; a scheduleUpdate() takes the final one when it goes idle.
                            readonly property bool fboLive: !ui.tucked && !ui.menuOpen
                                && (ui.active || ui.strength > 0 || hh.hovered || ui.glassWindows > 0 || fboBurst.running
                                    || (root.glassLive && !!root.bar && root.bar.glassVideo !== ""))
                            onFboLiveChanged: if (!fboLive && !ui.tucked && !ui.menuOpen) { bsrc.scheduleUpdate(); bblur.scheduleUpdate(); if (bn > 1.0) bblur2.scheduleUpdate(); }
                            onBnChanged: fboBurst.restart()
                            onDsChanged: fboBurst.restart()
                            onCapXChanged: fboBurst.restart()
                            onCapYChanged: fboBurst.restart()
                            onCapWChanged: fboBurst.restart()
                            onCapHChanged: fboBurst.restart()
                            Timer { id: fboBurst; interval: 1500; running: true }
                            Connections { target: ui; function onGlassBurstTickChanged() { fboBurst.restart(); } }
                            Connections { target: root; function onGlassBurstTickChanged() { fboBurst.restart(); } }
                            Connections { target: glassBackdrop; function onLoaded() { fboBurst.restart(); } }
                            ShaderEffectSource {
                                id: bsrc
                                sourceItem: glassBackdrop.item
                                hideSource: true
                                live: dg.fboLive
                                visible: false
                                sourceRect: Qt.rect(dg.capX, dg.capY, dg.capW, dg.capH)
                                textureSize: Qt.size(Math.max(1, Math.round(dg.capW * dg.ds)), Math.max(1, Math.round(dg.capH * dg.ds)))
                            }
                            MultiEffect {
                                id: bblurFx
                                source: bsrc
                                width: bsrc.sourceRect.width * dg.ds; height: bsrc.sourceRect.height * dg.ds
                                blurEnabled: true
                                blurMax: 64
                                blur: Math.min(1.0, dg.bn)
                                autoPaddingEnabled: false
                                visible: false
                            }
                            // real Gaussian pre-blur of the backdrop (Qt MultiEffect): the glass shader refracts THIS texture,
                            // so there are no sampled copies of the background any more
                            ShaderEffectSource {
                                id: bblur
                                sourceItem: bblurFx
                                live: dg.fboLive
                                visible: false
                            }
                            MultiEffect {
                                id: bblur2Fx
                                source: bblur
                                width: bsrc.sourceRect.width * dg.ds; height: bsrc.sourceRect.height * dg.ds
                                blurEnabled: dg.bn > 1.0
                                blurMax: 64
                                blur: Math.max(0.0, Math.min(1.0, dg.bn - 1.0))
                                autoPaddingEnabled: false
                                visible: false
                            }
                            // second Gaussian pass: only active when the slider goes past a single pass's 64 px limit
                            ShaderEffectSource {
                                id: bblur2
                                // the 2nd pass is a pure copy unless the blur radius exceeds one pass: skip it then (same pixels, one GPU pass less)
                                sourceItem: dg.bn > 1.0 ? bblur2Fx : null
                                live: dg.bn > 1.0 && dg.fboLive
                                visible: false
                            }
                            ShaderEffect {
                                id: glassFx
                                x: -padPx; y: -padPx
                                width: dock.width + 2 * padPx
                                height: dock.height + 2 * padPx
                                fragmentShader: root.dockGlassNew ? Qt.resolvedUrl("dockglass.frag.qsb") : Qt.resolvedUrl("shared/liquidglass.frag.qsb")
                                onStatusChanged: {
                                    root.dlog("[macdock-glass] shader status:", status, "(0 = compiled, 1 = uncompiled, 2 = error)", log);
                                    if (status === ShaderEffect.Error) {
                                        // the Dock's own shader failed to load: drop back to the shared one; only if THAT fails too, give up on Liquid Glass
                                        if (root.dockGlassNew) root.dockGlassState = "failed";
                                        else root.glassState = "failed";
                                    }
                                }
                                property variant src: dg.bn > 1.0 ? bblur2 : bblur
                                property real padPx: parent.padPx
                                property vector2d itemSize: Qt.vector2d(width, height)
                                property vector2d glassSize: Qt.vector2d(dock.width, dock.height)
                                property vector2d srcSize: Qt.vector2d(dg.capW, dg.capH)
                                // where this item's top-left sits inside the (fixed) capture; follows the Dock as it widens / tucks
                                property vector2d srcOffset: Qt.vector2d(
                                    LiquidGlass.srcOffsetX(dock.x + (root.dockPosition === "right" ? (win.modelData.width - ui.width) : 0), dg.capX, padPx),
                                    LiquidGlass.srcOffsetY(dock.y + (root.isVertical ? 0 : (win.modelData.height - ui.height)), dg.capY, padPx))
                                property real pad: padPx
                                property real radius: root.cornerRadius
                                property real bezel: Math.min(dock.height * 0.36, 26)
                                property real thickness: 30 * root.glassLiquid
                                property real dispersion: 0.06 * root.glassLiquid
                                property real magnify: 0.08 * root.glassLiquid
                                property real rim: root.glassRim * 0.20
                                property real grain: root.glassGrain * 0.3     // quieter noise on the Dock glass
                                property real blurPx: 1.5            // tiny residual smoothing; the real blur is the MultiEffect pre-pass
                                property real tintMix: root.glassOpacity * 0.55
                                property real saturation: 1.25
                                property real dark: root.dockDark ? 1 : 0
                                property real debug: root.glassDebug ? 1 : 0
                                // Keep the Dock glass clean: no drop shadow.
                                property real shadowAmt: 0
                                property real rimTint: 0
                                property real ringW: 0
                                // dockglass.frag declares `vec4 edgeTint` (the wallpaper's dominant colour + how strongly
                                // the edge light leans toward it). Without the matching property the uniform stayed 0, so every start
                                // logged "ShaderEffect: 'edgeTint' does not have a matching property" and the edge tint was dead.
                                property vector4d edgeTint: Qt.vector4d(dg.edgeCol.r, dg.edgeCol.g, dg.edgeCol.b, root.glassRim * 0.35)
                            }
                        }
                    }

                    Rectangle {
                        visible: !root.liquidActive
                        anchors.fill: parent
                        radius: root.cornerRadius
                        color: root.dockDark ? Qt.rgba(0.10, 0.10, 0.11, root.glassOpacity)
                                             : Qt.rgba(1, 1, 1, root.glassOpacity * 0.55)
                        border.width: 0      // dark outer border removed

                        Rectangle {
                            anchors.fill: parent
                            anchors.margins: 0
                            radius: parent.radius - 0.35
                            color: "transparent"
                            border.width: 0.25
                            border.color: root.dockDark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(1, 1, 1, 0.12)
                        }
                    }

                    // same extra edge detail as the top-bar menus: faint dominant-colour edge (no dark hairline)
                    MenuBorder {
                        anchors.fill: parent      // no z: stays below the icon row, so magnified icons are drawn over the border
                        cornerR: root.cornerRadius
                        dark: root.dockDark
                        tint: root.bar ? root.bar.menuBorderColor : "#8A9AB5"
                        outline: false      // no dark hairline / shade around the dock
                    }
                    // Accessibility > Show borders: a 1 px contour around the Dock glass
                    Rectangle {
                        visible: !!root.bar && root.bar.showBorders
                        anchors.fill: parent
                        radius: root.cornerRadius
                        color: "transparent"
                        border.width: 1
                        border.color: root.dockDark ? Qt.rgba(1, 1, 1, 0.35) : Qt.rgba(0, 0, 0, 0.25)
                    }

                    // The dark hairline of the real macOS Dock: ~1.5 px wide, centred ON the edge of the glass (half outside, half inside),
                    // about 12% dark along the straight left and right sides, easing out around the corners until it is gone where the
                    // top and bottom edges start (those carry the bright line from the glass shader instead). Plain black with alpha, so it
                    // darkens whatever is behind it and follows the wallpaper. The canvas is 3 px larger than the Dock on every side so
                    // the outer half of the line can be drawn; it only repaints when the Dock's size, corner radius or mode changes.
                    // Drawn as two small end caps (left, right = mirrored) instead of one Canvas over the whole Dock. The hairline fades out
                    // within one corner radius of each end and the Dock's HEIGHT never changes, so a cap looks the same whatever the width. The old
                    // full-width Canvas repainted (a CPU raster + texture upload) on every pointer move while the Dock widened under magnification,
                    // and the wider the Dock (more pinned apps) the slower that got. The caps are painted once (again on size / radius change).
                    Repeater {
                        model: 2
                        delegate: Canvas {
                            id: cap
                            required property int index
                            readonly property real fadeW: Math.min(root.cornerRadius, root.bgHeight / 2) * 1.05
                            anchors.top: parent.top;       anchors.topMargin: -3
                            anchors.bottom: parent.bottom; anchors.bottomMargin: -3
                            width: Math.ceil(3 + fadeW) + 3
                            antialiasing: true
                            // index 0 hugs the left edge; index 1 is the same picture mirrored on the right edge
                            x: index === 0 ? -3 : parent.width + 3 - width
                            transform: Scale { origin.x: cap.width / 2; xScale: cap.index === 0 ? 1 : -1 }
                            readonly property real strength: root.dockDark ? 0.14 : 0.12
                            onStrengthChanged: requestPaint()
                            onWidthChanged: requestPaint()
                            onHeightChanged: requestPaint()
                            Connections { target: root; function onCornerRadiusChanged() { cap.requestPaint(); } }
                            onPaint: {
                                var ctx = getContext("2d");
                                ctx.reset();
                                var m = 3, H = height;
                                var h = H - 2 * m;                         // the Dock's height
                                if (h < 4) return;
                                var r = Math.max(2, Math.min(root.cornerRadius, h / 2));
                                var fade = r * 1.05;
                                // paint as if the Dock were wide: only its near end shows inside this narrow canvas
                                var w = 2 * (fade + r) + 8;
                                var g = ctx.createLinearGradient(m, 0, m + w, 0);
                                var N = 24;
                                for (var k = 0; k <= N; k++) {
                                    var u = k / N, sm = u * u * u * (u * (u * 6 - 15) + 10), al = (strength * (1 - sm)).toFixed(4);
                                    g.addColorStop(u * fade / w, "rgba(0,0,0," + al + ")");
                                    g.addColorStop(1 - u * fade / w, "rgba(0,0,0," + al + ")");
                                }
                                ctx.strokeStyle = g;
                                ctx.lineWidth = 1.6;
                                ctx.beginPath();
                                ctx.moveTo(m + r, m);
                                ctx.lineTo(m + w - r, m);
                                ctx.arc(m + w - r, m + r, r, 1.5 * Math.PI, 2 * Math.PI, false);
                                ctx.lineTo(m + w, m + h - r);
                                ctx.arc(m + w - r, m + h - r, r, 0, 0.5 * Math.PI, false);
                                ctx.lineTo(m + r, m + h);
                                ctx.arc(m + r, m + h - r, r, 0.5 * Math.PI, Math.PI, false);
                                ctx.lineTo(m, m + r);
                                ctx.arc(m + r, m + r, r, Math.PI, 1.5 * Math.PI, false);
                                ctx.closePath();
                                ctx.stroke();
                            }
                        }
                    }

                    // Natural edge: with Liquid Glass (dockglass.frag) the edge light is drawn by the shader, so this Canvas is not even created.
                    // It stays for Normal Blur and as the fallback when the Dock's own shader is unavailable (a faint line in the wallpaper colour).
                    Loader {
                        anchors.fill: parent
                        active: !(root.liquidActive && root.dockGlassNew)
                        sourceComponent: CornerBorder {
                            anchors.fill: parent
                            cornerR: root.cornerRadius
                            dark: root.dockDark
                            tint: root.bar ? root.bar.menuBorderColor : "#8A9AB5"
                            amount: 0.12
                            lineW: 0.35
                            fade: false
                        }
                    }

                    Grid {
                        id: row
                        columns: root.isVertical ? 1 : 999
                        spacing: root.spacing
                        x: root.dockPosition === "left"
                           ? root.bottomPad
                           : (root.dockPosition === "right"
                              ? (dock.width - implicitWidth - root.bottomPad)
                              : (dock.width - implicitWidth) / 2)
                        y: root.isVertical
                           ? (dock.height - implicitHeight) / 2
                           : (dock.height - implicitHeight - root.bottomPad)

                        Repeater {
                            id: rep
                            model: dockModel

                            delegate: Item {
                                id: cell
                                required property string key
                                required property int index
                                readonly property var modelData: root.itemMap[key] || ({ kind: "sep", key: key, nA: 0, nS: 0 })
                                readonly property bool isSep: modelData.kind === "sep"
                                readonly property bool canDrag: !isSep && ((modelData.pinned === true && !modelData.special) || modelData.special === "apps")
                                readonly property bool torn: ui.tearing && ui.tearItem && !isSep && ui.tearItem.key === modelData.key
                                opacity: (torn ? 0.3 : (isDragged ? 0.92 : 1)) * (leavingCell ? appear : 1)
                                Behavior on opacity { NumberAnimation { duration: 220; easing.type: Easing.OutCubic } }
                                readonly property bool isDragged: ui.dragging && modelData.key === ui.dragKey

                                // app cells always show their plain icon; only window cells show a live preview
                                // (with the app's icon as a badge), grouped next to the Trash
                                readonly property var thumbWin: (!isSep && modelData.kind === "win") ? modelData.tl : null
                                // the capture only restarts when the window itself changes — refreshed Dock data hands the cell
                                // the same window again, and re-binding it used to blank the live preview for ~2 s
                                property var heldTl: null
                                readonly property string winAddr: { if (!thumbWin) return ""; var h = ui.hyprOf(thumbWin); return h ? String(h.address || "").replace(/^0x/i, "").trim().toLowerCase() : ""; }
                                readonly property bool closingWin: winAddr !== "" && root.hub && root.hub.closingWins[winAddr] === true
                                onThumbWinChanged: if (thumbWin !== heldTl) heldTl = thumbWin
                                readonly property bool useThumb: thumbWin !== null
                                readonly property bool thumbReady: useThumb && !leavingCell && !closingWin && sv.hasContent === true && sv.held !== null && sv.held === sv.want

                                property real dx: {
                                    if (!ui.dragging) return 0;
                                    if (isSep && !ui.dragTail) return 0;
                                    if (isDragged) return ui.dragDelta;
                                    return ui.shiftFor(index);
                                }
                                Behavior on dx {
                                    enabled: !cell.isDragged
                                    NumberAnimation { duration: 160; easing.type: Easing.OutCubic }
                                }
                                transform: Translate { x: cell.dx }
                                z: isDragged ? 100 : 0

                                readonly property Item iconImg: img
                                readonly property bool leavingCell: modelData.leaving === true
                                property real appear: modelData.fresh ? 0 : 1
                                Behavior on appear { NumberAnimation { duration: cell.leavingCell ? root.leaveMs : 320; easing.type: cell.leavingCell ? Easing.InOutCubic : Easing.OutCubic } }
                                Component.onCompleted: { heldTl = thumbWin; Qt.callLater(function () { if (!cell || typeof cell.bounceStep !== "function") return; cell.appear = cell.leavingCell ? 0 : 1; cell.bounceStep(); }); }     // the delegate can be destroyed before callLater runs
                                onLeavingCellChanged: appear = leavingCell ? 0 : 1
                                enabled: !leavingCell

                                readonly property real c0: modelData.nA * (root.iconSize + root.spacing)
                                                           + modelData.nS * (root.sepWidth + root.spacing)
                                                           + (isSep ? root.sepWidth : root.iconSize) / 2
                                readonly property real s: {
                                    if (isSep) return 1;
                                    var dist = root.isVertical
                                        ? Math.abs(ui.my - ui.refTop - cell.c0)
                                        : Math.abs(ui.mx - ui.refLeft - cell.c0);
                                    var R = root.magRadius;
                                    var f = dist < R ? 0.5 * (1 + Math.cos(Math.PI * dist / R)) : 0;
                                    return 1 + (root.effMag - 1) * f * ui.strength;
                                }

                                // every icon cell owns about five offscreen buffers (the tile mask layer, the tinted fill
                                // layer, two MultiEffects and their texture sources). Their size used to follow `img.width`, i.e.
                                // cell.s — so every pointer-move frame re-allocated the buffers of every magnified icon. They are
                                // now allocated ONCE at the largest size the icon can reach (fully magnified) and the magnification
                                // only scales that texture.
                                readonly property real fboDpr: win && win.devicePixelRatio ? win.devicePixelRatio : 1
                                readonly property real fboBase: Math.ceil(root.iconSize * 0.99 * Math.max(1, root.effMag) * Math.max(1, root.iconScale)) + 2
                                readonly property real fboTile: Math.max(1, Math.ceil(cell.fboBase - 2 * Math.round(cell.fboBase * 0.0975) + 2))
                                readonly property size fboTexBase: Qt.size(Math.ceil(cell.fboBase * cell.fboDpr), Math.ceil(cell.fboBase * cell.fboDpr))
                                readonly property size fboTexTile: Qt.size(Math.ceil(cell.fboTile * cell.fboDpr), Math.ceil(cell.fboTile * cell.fboDpr))

                                width: root.isVertical ? root.iconSize : (isSep ? root.sepWidth * appear : root.iconSize * s * appear)
                                height: root.isVertical ? (isSep ? root.sepWidth * appear : root.iconSize * s * appear) : root.iconSize

                                Rectangle {
                                    visible: cell.isSep
                                    width: root.isVertical ? root.iconSize * 0.85 : 1
                                    height: root.isVertical ? 1 : root.iconSize * 0.85
                                    anchors.centerIn: parent
                                    color: root.dockDark ? Qt.rgba(1, 1, 1, 0.28) : Qt.rgba(0, 0, 0, 0.22)
                                }

                                Image {
                                    id: img
                                    visible: false
                                    property real lift: 0
                                    // Empty Trash shake: rotation (deg), pivot at the icon's bottom
                                    property real wob: 0
                                    // lifted while an icon from the desktop is held over Trash or over this app icon
                                    property real armLift: ((ui.trashArmed && cell.modelData.special === "trash")
                                                            || (ui.dropAppKey !== "" && ui.dropAppKey === cell.modelData.key)
                                                            || cellDrop.containsDrag) ? root.iconSize * 0.22 : 0
                                    Behavior on armLift { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                                    // icon art drawn at ~99%: the dock and the cells keep their size. Whole pixels only: at rest this was
                                    // 51.48 px wide and centred on a fractional x, so the GPU re-sampled the icon texture (blurry) until the
                                    // magnification made it big enough that the blur was no longer noticeable
                                    readonly property real full: Math.max(1, Math.round(root.iconSize * 0.99 * cell.s * cell.appear))
                                    width: cell.useThumb ? full : Math.max(1, Math.round(full * root.iconScale))
                                    height: width
                                    readonly property real tile: width - 2 * Math.round(width * 0.0975) + 2
                                    x: root.dockPosition === "left"
                                       ? (Math.round(lift + armLift) + Math.round((full - width) / 2))
                                       : (root.dockPosition === "right"
                                          ? (parent.width - width - Math.round(lift + armLift) - Math.round((full - width) / 2))
                                          : Math.round((parent.width - width) / 2))
                                    y: root.isVertical
                                       ? Math.round((parent.height - height) / 2)
                                       : (parent.height - height - Math.round(lift + armLift) - Math.round((full - width) / 2))
                                    source: cell.isSep ? "" : root.cellIconSrc(cell.modelData)
                                    sourceSize: Qt.size(Math.ceil(root.iconSize * root.magnification * 1.25),
                                                        Math.ceil(root.iconSize * root.magnification * 1.25))
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    mipmap: true
                                    asynchronous: true
                                }
                                MultiEffect {
                                    id: iconFx
                                    visible: !cell.isSep && !cell.thumbReady
                                    z: 1
                                        source: img
                                        // fixed render size + scale transform instead of a size that follows the
                                        // magnification (renders at the sharpest size the icon ever needs)
                                        width: cell.fboBase
                                        height: cell.fboBase
                                        scale: img.width / Math.max(1, cell.fboBase)
                                        anchors.centerIn: img
                                        rotation: img.wob
                                        shadowEnabled: false
                                        shadowColor: "black"
                                        shadowOpacity: 0.32
                                        shadowBlur: 0.55
                                        shadowVerticalOffset: 3
                                        // icon tint: desaturate, then colourise (no shader build needed)
                                        saturation: root.iconTint ? -0.75 * root.iconTintStrength : 0.0
                                        colorization: root.iconTint ? 1.0 * root.iconTintStrength : 0.0
                                        brightness: (ma.pressed ? -0.3 : 0.0) + (root.iconTint ? 0.14 * root.iconTintStrength : 0.0)
                                        contrast: root.iconTint ? 0.04 * root.iconTintStrength : 0.0
                                        colorizationColor: root.iconTintColor
                                }

                                IconClass {
                                    id: domCanvas
                                    icon: root.iconTile && !cell.isSep && !cell.thumbReady ? img : null
                                    corner: root.iconCorner
                                    power: root.iconPower
                                }
                                Rectangle {
                                    id: tileFill
                                    width: 1
                                    height: 1
                                    color: domCanvas.dom
                                    visible: false
                                }
                                MultiEffect {
                                    id: fillFx
                                    visible: false
                                    source: tileFill
                                    width: 1
                                    height: 1
                                    saturation: root.iconTint ? -0.75 * root.iconTintStrength : 0.0
                                    colorization: root.iconTint ? 1.0 * root.iconTintStrength : 0.0
                                    brightness: (ma.pressed ? -0.3 : 0.0) + (root.iconTint ? 0.14 * root.iconTintStrength : 0.0)
                                    contrast: root.iconTint ? 0.04 * root.iconTintStrength : 0.0
                                    colorizationColor: root.iconTintColor
                                    onBrightnessChanged: fillTex.scheduleUpdate()
                                }
                                ShaderEffectSource {
                                    id: fillTex
                                    readonly property bool needed: root.iconTile && !cell.isSep && !cell.thumbReady
                                    sourceItem: needed ? fillFx : null
                                    textureSize: Qt.size(1, 1)
                                    hideSource: true
                                    live: false
                                    visible: false
                                    onNeededChanged: if (needed) scheduleUpdate()
                                    onSourceItemChanged: if (sourceItem) scheduleUpdate()
                                    Connections {
                                        target: domCanvas
                                        function onDomChanged() { fillTex.scheduleUpdate() }
                                    }
                                    Connections {
                                        target: fillFx
                                        function onColorizationChanged() { fillTex.scheduleUpdate() }
                                        function onColorizationColorChanged() { fillTex.scheduleUpdate() }
                                    }
                                    Connections {
                                        target: root
                                        function onIconTintChanged() { fillTex.scheduleUpdate() }
                                        function onIconTintStrengthChanged() { fillTex.scheduleUpdate() }
                                        function onIconTintColorChanged() { fillTex.scheduleUpdate() }
                                    }
                                }
                                ShaderEffect {
                                    visible: root.iconTile && !cell.isSep && !cell.thumbReady
                                    anchors.centerIn: img
                                    width: img.tile
                                    height: width
                                    z: 0
                                    property variant source: fillTex
                                    property vector2d itemSize: Qt.vector2d(width, height)
                                    property real power: root.iconPower
                                    property real box: 1.0
                                    property real fillCorner: 0
                                    property real soft: root.iconEdge
                                    property vector4d radii: root.iconRadii
                                    fragmentShader: Qt.resolvedUrl("iconclip.frag.qsb")
                                }
                                ShaderEffect {
                                    visible: !cell.isSep && !cell.thumbReady
                                    anchors.centerIn: img
                                    width: img.tile
                                    height: width
                                    z: 2
                                    property vector2d itemSize: Qt.vector2d(width, height)
                                    property real power: root.iconPower
                                    property vector4d radii: root.iconRadii
                                    property real strength: root.iconRim
                                    property real soft: root.iconEdge
                                    fragmentShader: Qt.resolvedUrl("iconrim.frag.qsb")
                                    opacity: root.iconTile ? 1 : 0
                                }
                                ShaderEffectSource {
                                    id: iconTex
                                    readonly property bool needed: root.iconTile && !cell.isSep && !cell.thumbReady
                                    sourceItem: needed ? iconFx : null
                                    textureSize: cell.fboTexBase
                                    hideSource: root.iconTile
                                    live: needed && !ui.tucked
                                    smooth: true
                                    mipmap: true
                                    visible: false
                                }
                                ShaderEffect {
                                    visible: root.iconTile && !cell.isSep && !cell.thumbReady
                                    anchors.fill: img
                                    z: 1
                                    scale: ((domCanvas.proper || domCanvas.square) ? img.tile / img.width : 0.66 * domCanvas.fit) / norm
                                    property variant source: iconTex
                                    property vector2d itemSize: Qt.vector2d(width, height)
                                    property real power: root.iconPower
                                    property real norm: domCanvas.art >= 0.8 ? domCanvas.art : (domCanvas.proper ? 0.88 : 1.0)
                                    property real box: (domCanvas.proper || domCanvas.square) ? norm : 2.0
                                    property real soft: root.iconEdge
                                    property real fillCorner: domCanvas.proper ? 1.0 : 0.0
                                    property vector4d radii: root.iconRadii
                                    fragmentShader: Qt.resolvedUrl("iconclip.frag.qsb")
                                }
                            // ── window thumbnail (same box as the icon, so magnification just works) ──
                                Item {
                                    id: th
                                    anchors.fill: img
                                    // kept (almost) opaque while loading so the capture isn't paused by the renderer
                                    visible: cell.useThumb
                                    opacity: cell.thumbReady ? 1 : 0.01

                                    Rectangle {      // soft drop shadow
                                        x: sv.x
                                        y: sv.y + 3
                                        width: sv.width
                                        height: sv.height
                                        radius: 5
                                        color: Qt.rgba(0, 0, 0, 0.32)
                                    }
                                    SafeCapture {
                                        id: sv
                                        anchors.centerIn: parent
                                        want: ((root.hub && !root.hub.windowCapture) || cell.closingWin || cell.leavingCell) ? null : cell.heldTl
                                        graceMs: 220        // strictly shorter than leaveMs + 30 (370 ms), so held is always null before cell is destroyed
                                        hold: root.previewHold || cell.closingWin || cell.leavingCell || (!!root.hub && root.hub.churn)
                                        healOnResize: false
                                        // live only while the pointer is on the Dock (where you look at them); otherwise one fresh
                                        // frame every 4 s (see the Timer's interval below) — live previews of every window were ~8% CPU at idle
                                        wantLive: !ui.tucked && !root.previewHold && !cell.closingWin && !cell.leavingCell && hh.hovered
                                        Timer {
                                            interval: 4000; repeat: true; triggeredOnStart: true
                                            running: !sv.wantLive && !ui.tucked && !root.previewHold && !cell.closingWin && sv.armed
                                            onTriggered: sv.snap()
                                        }
                                        readonly property real ar: (implicitWidth > 0 && implicitHeight > 0)
                                                                   ? implicitWidth / implicitHeight : 4 / 3
                                        width: Math.min(th.width, th.height * ar)
                                        height: width / ar
                                    }
                                    Rectangle {      // thin frame + pressed dimming
                                        anchors.fill: sv
                                        radius: 3
                                        color: ma.pressed ? Qt.rgba(0, 0, 0, 0.3) : "transparent"
                                        border.width: 1
                                        border.color: root.dockDark ? Qt.rgba(1, 1, 1, 0.28) : Qt.rgba(0, 0, 0, 0.28)
                                    }
                                }
                                // small app icon in the corner, so you can tell which app the window belongs to
                                Image {
                                    id: badge
                                    visible: cell.thumbReady
                                    width: img.width * 0.46
                                    height: width
                                    x: img.x + img.width - width + 3
                                    y: img.y + img.height - height + 3
                                    source: img.source
                                    sourceSize: Qt.size(Math.ceil(root.iconSize * root.magnification * 0.6),
                                                        Math.ceil(root.iconSize * root.magnification * 0.6))
                                    fillMode: Image.PreserveAspectFit
                                    asynchronous: true
                                    smooth: true
                                    mipmap: true
                                }

                                Rectangle {
                                    visible: !cell.isSep && cell.modelData.running && root.showIndicators
                                    width: 4; height: 4; radius: 2
                                    color: root.dockDark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.6)
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    y: cell.height + 3
                                }

                                // ── launch bounce ──
                                // Bounces while the app launches: the icon rises, then drops onto the Dock on a 0.34 / 0.62 spring (macOS
                                // 27), whose one small rebound is the landing. Once the app is open the last landing just ends there.
                                // Nothing plays while the Dock is tucked away; Reduce Motion lands without the rebound.
                                readonly property bool wantBounce: !cell.isSep && root.bounceOnLaunch && root.launching[cell.modelData.key] !== undefined
                                function bounceStep() {
                                    if (ui.tucked) return;
                                    if (cell.wantBounce && !bounceAnim.running && !landS.running) bounceAnim.start();
                                }
                                onWantBounceChanged: bounceStep()
                                // drop from the current height: the height is |value| (the spring's swing below 0 is the rebound)
                                property bool landing: false
                                function land() {
                                    landing = true; landS.value = img.lift; landS.fling(0);
                                    if (!landS.running) { landing = false; img.lift = 0; bounceStep(); }      // Reduce Motion: no spring ran
                                }
                                function stopLand() { landing = false; landS.snap(); }
                                Spring {
                                    id: landS
                                    target: 0; response: 0.34; damping: 0.62; epsilon: 0.3
                                    animated: !(root.bar && root.bar.reduceMotion)
                                    onValueChanged: if (cell.landing) img.lift = Math.abs(value)
                                    onRunningChanged: if (!running && cell.landing) { cell.landing = false; img.lift = 0; cell.bounceStep(); }
                                }
                                Connections {
                                    target: ui
                                    function onTuckedChanged() {
                                        if (ui.tucked) {                       // dock slid away: drop the bounce, it must not poke out
                                            bounceAnim.stop(); trashHop.stop(); trashEmpty.stop(); cell.stopLand(); img.lift = 0;
                                        } else cell.bounceStep();
                                    }
                                }
                                // something was just thrown into the Trash: the icon hops once and lands on the spring
                                Connections {
                                    target: ui
                                    function onTrashKickChanged() { if (cell.modelData.special === "trash" && !ui.tucked) { cell.stopLand(); trashHop.restart(); } }
                                }
                                SequentialAnimation {
                                    id: trashHop
                                    NumberAnimation { target: img; property: "lift"; to: root.iconSize * 0.30; duration: 150; easing.type: Easing.OutCubic }
                                    ScriptAction { script: cell.land() }
                                }

                                // ── Empty Trash: a short shake and one hop ──
                                Connections {
                                    target: ui
                                    function onTrashEmptyKickChanged() { if (cell.modelData.special === "trash" && !ui.tucked) { cell.stopLand(); trashEmpty.restart(); } }
                                }
                                SequentialAnimation {
                                    id: trashEmpty
                                    NumberAnimation { target: img; property: "wob"; to: -7; duration: 70 }
                                    NumberAnimation { target: img; property: "wob"; to: 7; duration: 110 }
                                    NumberAnimation { target: img; property: "wob"; to: 0; duration: 80 }
                                    NumberAnimation { target: img; property: "lift"; to: root.iconSize * 0.34; duration: 160; easing.type: Easing.OutCubic }
                                    ScriptAction { script: cell.land() }
                                }
                                SequentialAnimation {
                                    id: bounceAnim
                                    NumberAnimation { target: img; property: "lift"; to: root.iconSize * 0.42
                                                      duration: 280; easing.type: Easing.OutCubic }
                                    ScriptAction { script: cell.land() }      // the landing goes again while still launching
                                }

                                // ── hover label ──
                                // macOS Tahoe style: a heavily blurred Liquid Glass bubble with a pointer tail, light / dark with the system
                                // appearance, sized from the Dock (see DockGlassPanel.qml). It is only built while it is shown.
                                // The label is a whole glass bubble (3 canvases, a masked blur capture, a shadow). It used to be built for EVERY icon the
                                // pointer crossed, so a fast sweep over many pinned apps built and tore down a bubble per icon (a hitch each): that was the
                                // "laggy when the mouse moves a bit fast, worse with many apps". It now appears once the pointer rests on an icon for a moment.
                                property bool hoverSettled: false
                                Timer { id: tipDwell; interval: 90; running: ma.containsMouse && !cell.isSep; onTriggered: cell.hoverSettled = true }
                                Connections { target: ma; function onContainsMouseChanged() { if (!ma.containsMouse) cell.hoverSettled = false; } }
                                readonly property bool tipOn: root.showLabels && !cell.isSep && cell.hoverSettled && ma.containsMouse && !ma.pressed && !ui.menuOpen && !ui.dragging
                                Loader {
                                    id: tip
                                    z: 10
                                    opacity: cell.tipOn ? 1 : 0
                                    Behavior on opacity { NumberAnimation { duration: 120 } }
                                    active: cell.tipOn || opacity > 0
                                    x: root.dockPosition === "left"
                                       ? (img.x + img.width + Math.round(10 * root.labelK))
                                       : (root.dockPosition === "right"
                                          ? (img.x - width - Math.round(10 * root.labelK))
                                          : (parent.width - width) / 2)
                                    y: root.isVertical
                                       ? (img.y + (img.height - height) / 2)
                                       : (cell.height - img.height - img.lift - height - Math.round(9 * root.labelK))
                                    sourceComponent: DockGlassPanel {
                                        id: lp
                                        readonly property string title: cell.isSep ? "" : ((cell.modelData.kind === "win" && cell.modelData.tl && cell.modelData.tl.title) ? cell.modelData.tl.title : cell.modelData.name)
                                        // a window cell names its window and, underneath, the app it belongs to
                                        readonly property string sub: (!cell.isSep && cell.modelData.kind === "win" && cell.modelData.name && cell.modelData.name !== title) ? cell.modelData.name : ""
                                        readonly property real fs: Math.max(9, Math.round(13 * k))
                                        backdrop: glassBackdrop.item
                                        live: root.liquidActive && glassBackdrop.item !== null
                                        dark: root.darkMode
                                        k: root.labelK
                                        radius: Math.min(11.7 * k, bodyH / 2)
                                        tailW: 21 * k
                                        tailH: 5.8 * k
                                        tailTipR: 2.4 * k
                                        bodyH: sub !== "" ? 32 * k : 26 * k
                                        width: Math.ceil(Math.max(tt.width, st.visible ? st.width : 0)) + 2 * Math.round(12 * k)

                                        Text {
                                            id: tt
                                            text: lp.title
                                            width: Math.min(implicitWidth, Math.round(320 * lp.k))
                                            elide: Text.ElideRight
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            anchors.verticalCenter: parent.top
                                            anchors.verticalCenterOffset: lp.sub !== "" ? 9.2 * lp.k : lp.bodyH / 2 + 0.5 * lp.k
                                            color: lp.dark ? Qt.rgba(1, 1, 1, 0.92) : Qt.rgba(0, 0, 0, 0.86)
                                            font.pixelSize: lp.fs
                                            font.family: root.fontForWeight(Font.Normal, root.fontFamily)
                                        }
                                        Text {
                                            id: st
                                            visible: lp.sub !== ""
                                            text: lp.sub
                                            width: Math.min(implicitWidth, Math.round(320 * lp.k))
                                            elide: Text.ElideRight
                                            anchors.horizontalCenter: parent.horizontalCenter
                                            anchors.verticalCenter: parent.top
                                            anchors.verticalCenterOffset: 22.4 * lp.k
                                            color: lp.dark ? Qt.rgba(1, 1, 1, 0.60) : Qt.rgba(0, 0, 0, 0.58)
                                            font.pixelSize: Math.max(8, Math.round(10.2 * lp.k))
                                            font.family: root.fontForWeight(Font.Normal, root.fontFamily)
                                        }
                                    }
                                }

                                // ── red macOS notification badge counter ──
                                readonly property int badgeCount: root.showBadges
                                    ? DockLogic.badgeCountFor(cell.modelData, root.bar ? root.bar.notifAppCounts : null, root.badgeOverrides)
                                    : 0
                                Rectangle {
                                    id: badgePill
                                    visible: cell.badgeCount > 0 && !cell.isSep
                                    z: 6
                                    height: Math.max(16, Math.round(img.width * 0.34))
                                    width: Math.max(height, badgeTxt.implicitWidth + 9)
                                    radius: height / 2
                                    x: img.x + img.width - width * 0.72
                                    y: img.y - height * 0.18
                                    color: "#FF3B30"
                                    border.width: 1
                                    border.color: Qt.rgba(1, 1, 1, 0.35)
                                    Text {
                                        id: badgeTxt
                                        anchors.centerIn: parent
                                        text: DockLogic.formatBadgeText(cell.badgeCount)
                                        color: "#FFFFFF"
                                        font.family: root.fontForWeight(Font.Bold, root.fontFamily)
                                        font.pixelSize: Math.max(9, Math.round(badgePill.height * 0.62))
                                        font.weight: Font.Bold
                                    }
                                }

                                // External drag & drop from file managers onto any Dock app / folder / Trash
                                DropArea {
                                    id: cellDrop
                                    anchors.fill: img
                                    enabled: !cell.isSep && cell.modelData.kind !== "win" && cell.modelData.special !== "apps"
                                    onDropped: drop => {
                                        if (!drop.hasUrls || drop.urls.length === 0) return;
                                        var paths = [];
                                        for (var ui2 = 0; ui2 < drop.urls.length; ui2++) paths.push(String(drop.urls[ui2]));
                                        if (cell.modelData.special === "trash") {
                                            if (root.hub && root.hub.desktop && root.hub.desktop.trashMany) {
                                                var trashPaths = DockLogic.normalizeLocalPaths(paths);
                                                if (trashPaths.length > 0) root.hub.desktop.trashMany(trashPaths);
                                            }
                                        } else {
                                            root.dropFilesOnApp(cell.modelData.key, paths);
                                        }
                                        drop.accept();
                                    }
                                }

                                MouseArea {
                                    id: ma
                                    visible: !cell.isSep
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    anchors.bottom: parent.bottom
                                    anchors.bottomMargin: -root.bottomPad
                                    width: cell.width
                                    height: img.height + root.bottomPad
                                    hoverEnabled: true
                                    acceptedButtons: Qt.LeftButton | Qt.MiddleButton | Qt.RightButton
                                    property real pressX: 0

                                    property real pressY: 0
                                    onPressed: mouse => {
                                        if (mouse.button === Qt.LeftButton) {
                                            var pp = ma.mapToItem(ui, mouse.x, mouse.y);
                                            pressX = pp.x; pressY = pp.y;
                                        }
                                    }
                                    onPositionChanged: mouse => {
                                        if (!(pressedButtons & Qt.LeftButton) || cell.isSep) return;
                                        var ap = ma.mapToItem(ui, mouse.x, mouse.y);
                                        // pulled away from the Dock along its normal → tear the icon off (any app icon, pinned or running)
                                        if (ui.tearing) { ui.tearX = ap.x; ui.tearY = ap.y; return; }
                                        var pull = root.isVertical
                                            ? (root.dockPosition === "left" ? ap.x - pressX : pressX - ap.x)
                                            : (pressY - ap.y);
                                        if (pull > 56 && (cell.modelData.kind === "app" || cell.modelData.kind === "win") && !cell.modelData.special) {
                                            var home = img.mapToItem(ui, img.width / 2, img.height / 2);
                                            ui.tearX = ap.x; ui.tearY = ap.y;
                                            ui.beginTear(cell.modelData, root.cellIconSrc(cell.modelData), home.x, home.y);
                                            return;
                                        }
                                        if (!cell.canDrag) return;
                                        var ax = root.isVertical ? ap.y : ap.x;
                                        var pressAxis = root.isVertical ? pressY : pressX;
                                        if (!ui.dragging) {
                                            if (Math.abs(ax - pressAxis) < 8) return;
                                            ui.beginDrag(cell.index, cell.modelData.key, pressAxis, (root.isVertical ? cell.height : cell.width) + root.spacing);
                                        }
                                        if (cell.isDragged) ui.dragUpdate(ax);
                                    }
                                    onReleased: mouse => {
                                        if (ui.tearing) { ui.endTear(); return; }
                                        if (ui.dragging && cell.isDragged) ui.endDrag();
                                    }
                                    onCanceled: {
                                        if (ui.tearing) ui.cancelTear();
                                        if (ui.dragging) ui.cancelDrag();
                                    }
                                    onClicked: mouse => {
                                        if (ui.justDragged) return;
                                        if (mouse.button === Qt.RightButton) {
                                            ui.menuCx = cell.mapToItem(ui, cell.width / 2, 0).x;
                                            ui.menuModel = root.menuFor(cell.modelData);
                                            ui.menuCell = cell;
                                            ui.menuItem = cell.modelData;
                                            ui.syncMenu();
                                        } else if ((mouse.modifiers & Qt.ShiftModifier) !== 0 && cell.modelData.kind === "app" && !cell.modelData.special
                                                   && root.windowsFor(cell.modelData.key).length > 0 && root.hub && root.hub.mc) {
                                            root.hub.mc.openExpose(cell.modelData.appId || cell.modelData.key, win.modelData.name);
                                        } else {
                                            if (cell.modelData.special === "folder") {
                                                var fp = cell.mapToItem(ui, cell.width / 2, 0);
                                                var copy = Object.assign({}, cell.modelData, { _screenName: win.modelData.name, _ax: fp.x, _ay: fp.y });
                                                root.activate(copy, mouse.button === Qt.MiddleButton);
                                            } else {
                                                root.activate(cell.modelData, mouse.button === Qt.MiddleButton);
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    z: 50
                    visible: ui.menuOpen || ui.stackOpen
                    enabled: ui.menuOpen || ui.stackOpen
                    acceptedButtons: Qt.AllButtons
                    onPressed: { ui.menuItem = null; root.closeFolderStack(); }
                }

                // ── Dock Folder Stack Popover (Fan / Grid / List) ──
                Loader {
                    id: stackPopLoader
                    z: 58
                    active: ui.stackOpen
                    sourceComponent: Item {
                        id: stackPop
                        readonly property var folder: root.stackFolder
                        readonly property string viewMode: folder ? (folder.view || "fan") : "fan"
                        readonly property bool isFan: viewMode === "fan"
                        readonly property bool isGrid: viewMode === "grid"
                        width: isFan ? 300 : (isGrid ? 356 : 272)
                        height: isFan ? Math.min(440, Math.max(120, Math.min(8, root.stackItems.length) * 56 + 62))
                                      : (isGrid ? Math.min(360, stackGridCol.implicitHeight + 24)
                                                : Math.min(340, stackListCol.implicitHeight + 24))
                        x: root.dockPosition === "left"
                           ? (dock.x + dock.width + 12)
                           : (root.dockPosition === "right"
                              ? Math.max(8, dock.x - width - 12)
                              : Math.max(8, Math.min(ui.width - width - 8, root.stackAnchorX - width / 2)))
                        y: root.isVertical
                           ? Math.max(12, Math.min(ui.height - height - 12, root.stackAnchorY - height / 2))
                           : Math.max(8, dock.y - height - 12)

                        // Fan view: curved macOS arc of up to 8 files
                        Item {
                            visible: stackPop.isFan
                            anchors.fill: parent
                            Repeater {
                                model: stackPop.isFan ? root.stackItems.slice(0, 8) : []
                                delegate: Item {
                                    id: fanItem
                                    required property var modelData
                                    required property int index
                                    readonly property var tf: DockLogic.fanItemTransform(index, Math.min(8, root.stackItems.length))
                                    width: stackPop.width - 12
                                    height: 46
                                    x: stackPop.width - 60 + tf.offsetX - (width - 54)
                                    y: stackPop.height + tf.offsetY
                                    rotation: tf.rotation
                                    transformOrigin: Item.Right

                                    Rectangle {
                                        anchors.right: fanIconBox.left; anchors.rightMargin: 10
                                        anchors.verticalCenter: parent.verticalCenter
                                        height: 24; radius: 12
                                        width: Math.min(200, fanLbl.implicitWidth + 18)
                                        color: fanMa.containsMouse ? root.accent : Qt.rgba(0.10, 0.10, 0.12, 0.84)
                                        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.18)
                                        Text {
                                            id: fanLbl
                                            anchors.centerIn: parent
                                            width: Math.min(implicitWidth, parent.width - 14)
                                            elide: Text.ElideRight
                                            text: fanItem.modelData.name
                                            color: "#FFFFFF"
                                            font.family: root.fontForWeight(Font.Medium, root.fontFamily)
                                            font.pixelSize: 12
                                        }
                                    }
                                    Rectangle {
                                        id: fanIconBox
                                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                        width: 44; height: 44; radius: 10
                                        color: root.darkMode ? Qt.rgba(0.18, 0.18, 0.22, 0.94) : Qt.rgba(0.96, 0.96, 0.98, 0.96)
                                        border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.22)
                                        Image {
                                            anchors.centerIn: parent; width: 32; height: 32
                                            source: fanItem.modelData.isImage ? FileUrl.fromPath(fanItem.modelData.path)
                                                    : (fanItem.modelData.isDir ? Quickshell.iconPath("folder", true) : Quickshell.iconPath("text-x-generic", true))
                                            sourceSize: Qt.size(64, 64); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                        }
                                    }
                                    MouseArea {
                                        id: fanMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            Quickshell.execDetached(["xdg-open", fanItem.modelData.path]);
                                            root.closeFolderStack();
                                        }
                                    }
                                }
                            }
                            Rectangle {
                                anchors.right: parent.right; anchors.rightMargin: 12
                                anchors.top: parent.top; anchors.topMargin: 4
                                height: 24; radius: 12; width: fanOpenTxt.implicitWidth + 18
                                color: fanOpenMa.containsMouse ? root.accent : Qt.rgba(0.10, 0.10, 0.12, 0.84)
                                border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.2)
                                Text {
                                    id: fanOpenTxt; anchors.centerIn: parent
                                    text: (stackPop.folder ? stackPop.folder.name : "") + " \u2197"
                                    color: "#FFFFFF"; font.family: root.fontForWeight(Font.DemiBold, root.fontFamily); font.pixelSize: 12
                                }
                                MouseArea {
                                    id: fanOpenMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: { if (stackPop.folder) Quickshell.execDetached(["xdg-open", stackPop.folder.path]); root.closeFolderStack(); }
                                }
                            }
                        }

                        // Grid & List views inside Liquid Glass container
                        Rectangle {
                            visible: !stackPop.isFan
                            anchors.fill: parent; radius: 18
                            color: root.darkMode ? Qt.rgba(0.12, 0.12, 0.14, 0.92) : Qt.rgba(0.96, 0.96, 0.98, 0.94)
                            border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                            clip: true

                            // Grid view
                            Column {
                                id: stackGridCol
                                visible: stackPop.isGrid
                                x: 12; y: 12; width: parent.width - 24; spacing: 8
                                Row {
                                    width: parent.width; spacing: 8
                                    Text {
                                        text: stackPop.folder ? stackPop.folder.name : ""
                                        color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                        font.family: root.fontForWeight(Font.DemiBold, root.fontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Item { width: 1; height: 1 }
                                    Text {
                                        text: I18n.tr("Open in Files \u2197")
                                        color: root.accent; font.family: root.fontForWeight(Font.Medium, root.fontFamily); font.pixelSize: 12
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (stackPop.folder) Quickshell.execDetached(["xdg-open", stackPop.folder.path]); root.closeFolderStack(); } }
                                    }
                                }
                                Flickable {
                                    width: parent.width; height: Math.min(280, sgGrid.implicitHeight)
                                    contentHeight: sgGrid.implicitHeight; clip: true
                                    Grid {
                                        id: sgGrid; columns: 4; spacing: 8; width: parent.width
                                        Repeater {
                                            model: stackPop.isGrid ? root.stackItems.slice(0, 24) : []
                                            delegate: Rectangle {
                                                id: sgCell; required property var modelData
                                                width: Math.floor((sgGrid.width - 24) / 4); height: 76; radius: 10
                                                color: sgMa.containsMouse ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.25) : "transparent"
                                                Image {
                                                    anchors.horizontalCenter: parent.horizontalCenter; y: 8; width: 38; height: 38
                                                    source: sgCell.modelData.isImage ? FileUrl.fromPath(sgCell.modelData.path)
                                                            : (sgCell.modelData.isDir ? Quickshell.iconPath("folder", true) : Quickshell.iconPath("text-x-generic", true))
                                                    sourceSize: Qt.size(76, 76); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                                }
                                                Text {
                                                    x: 4; y: 50; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                                    text: sgCell.modelData.name
                                                    color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                                    font.family: root.fontForWeight(Font.Normal, root.fontFamily); font.pixelSize: 10
                                                }
                                                MouseArea {
                                                    id: sgMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                    onClicked: { Quickshell.execDetached(["xdg-open", sgCell.modelData.path]); root.closeFolderStack(); }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // List view
                            Column {
                                id: stackListCol
                                visible: !stackPop.isFan && !stackPop.isGrid
                                x: 10; y: 10; width: parent.width - 20; spacing: 4
                                Row {
                                    width: parent.width; spacing: 8
                                    Text {
                                        text: stackPop.folder ? stackPop.folder.name : ""
                                        color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                        font.family: root.fontForWeight(Font.DemiBold, root.fontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        text: I18n.tr("Open \u2197")
                                        color: root.accent; font.family: root.fontForWeight(Font.Medium, root.fontFamily); font.pixelSize: 12
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (stackPop.folder) Quickshell.execDetached(["xdg-open", stackPop.folder.path]); root.closeFolderStack(); } }
                                    }
                                }
                                Flickable {
                                    width: parent.width; height: Math.min(280, slCol.implicitHeight)
                                    contentHeight: slCol.implicitHeight; clip: true
                                    Column {
                                        id: slCol; width: parent.width; spacing: 2
                                        Repeater {
                                            model: (!stackPop.isFan && !stackPop.isGrid) ? root.stackItems : []
                                            delegate: Rectangle {
                                                id: slRow; required property var modelData
                                                width: slCol.width; height: 28; radius: 7
                                                color: slMa.containsMouse ? root.accent : "transparent"
                                                Image {
                                                    x: 8; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16
                                                    source: slRow.modelData.isDir ? Quickshell.iconPath("folder", "application-x-executable") : Quickshell.iconPath("text-x-generic", "application-x-executable")
                                                    sourceSize: Qt.size(32, 32); fillMode: Image.PreserveAspectFit
                                                }
                                                Text {
                                                    x: 30; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 38; elide: Text.ElideRight
                                                    text: slRow.modelData.name
                                                    color: slMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                                    font.family: root.fontForWeight(Font.Normal, root.fontFamily); font.pixelSize: 12
                                                }
                                                MouseArea {
                                                    id: slMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                    onClicked: { Quickshell.execDetached(["xdg-open", slRow.modelData.path]); root.closeFolderStack(); }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── right-click menu ──
                // Same Tahoe Liquid Glass bubble as the hover label: blurred, light / dark, pointer tail towards the icon, scaled with the
                // Dock. Rows are 22 pt with capsule highlights, as in macOS 26.
                DockGlassPanel {
                    id: menu
                    shadow: false
                    z: 60
                    visible: opacity > 0
                    opacity: ui.menuOpen ? 1 : 0
                    scale: ui.menuOpen ? 1 : 0.96
                    transformOrigin: Item.Bottom
                    Behavior on opacity { NumberAnimation { duration: 110 } }
                    Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }

                    backdrop: glassBackdrop.item
                    live: menu.visible && root.liquidActive && glassBackdrop.item !== null
                    frozen: ui.menuOpen      // the menu's glass stops updating while it is open
                    dark: root.darkMode
                    k: root.labelK
                    radius: 16 * k
                    tailW: 24 * k
                    tailH: 9 * k
                    tailTipR: 3.6 * k
                    readonly property real pad: Math.round(5 * k)

                    width: ui.menuW
                    bodyH: menuCol.height + 2 * pad
                    x: root.dockPosition === "left"
                       ? (dock.x + dock.width + 12)
                       : (root.dockPosition === "right"
                          ? Math.max(8, dock.x - width - 12)
                          : Math.max(8, Math.min(ui.width - width - 8, ui.menuCx - width / 2)))
                    y: root.isVertical
                       ? Math.max(12, Math.min(ui.height - height - 12, (ui.menuCell ? ui.menuCell.mapToItem(ui, 0, ui.menuCell.height / 2).y : ui.height / 2) - height / 2))
                       : (ui.menuIconTop >= 0 ? ui.menuIconTop - Math.round(10 * k) - height
                                              : ui.height - root.margin - root.bgHeight - root.iconSize * (root.effMag - 1) - Math.round(10 * k) - height)
                    // The tail points at the icon the menu belongs to. Its position along the bubble is locked when the menu opens:
                    // re-evaluating tailX while the menu follows its icon during magnification changed shapeKey on every frame,
                    // repainting all of the bubble's canvases (blurred shadow included) on the CPU and causing severe magnification lag.
                    tailX: ui.menuTailX >= 0 ? ui.menuTailX : width / 2

                    Column {
                        id: menuCol
                        x: menu.pad
                        y: menu.pad
                        width: menu.width - 2 * menu.pad

                        Repeater {
                            model: ui.menuModel

                            delegate: Item {
                                id: mi
                                required property var modelData
                                readonly property bool isSep: modelData.kind === "sep"
                                readonly property bool off: !isSep && (modelData.disabled === true
                                                                       || (modelData.liveTrash === true && !root.trashFull))
                                readonly property bool armedNow: !isSep && modelData.confirm === true && ui.armed === modelData.label
                                width: menuCol.width
                                height: isSep ? Math.round(11 * menu.k) : Math.round(22 * menu.k)

                                Rectangle {
                                    visible: mi.isSep
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width
                                    height: 1
                                    color: menu.dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
                                }
                                Rectangle {
                                    visible: !mi.isSep && !mi.off && mia.containsMouse
                                    anchors.fill: parent
                                    radius: Math.round(8 * menu.k)          // softly rounded selection
                                    color: mi.armedNow ? "#FF453A" : root.accent
                                }
                                Text {
                                    visible: !mi.isSep
                                    x: Math.round(11 * menu.k)
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: parent.width - 2 * Math.round(11 * menu.k)
                                    elide: Text.ElideRight
                                    text: mi.isSep ? "" : (mi.armedNow ? I18n.tr("Click again to confirm") : I18n.tr(mi.modelData.label))
                                    color: (!mi.isSep && !mi.off && mia.containsMouse) ? "white"
                                         : (mi.off ? (menu.dark ? Qt.rgba(1, 1, 1, 0.30) : Qt.rgba(0, 0, 0, 0.28))
                                                   : (menu.dark ? Qt.rgba(1, 1, 1, 0.92) : Qt.rgba(0, 0, 0, 0.86)))
                                    font.pixelSize: Math.max(9, Math.round(13 * menu.k))
                                    font.family: root.fontForWeight(Font.Normal, root.fontFamily)
                                }
                                MouseArea {
                                    id: mia
                                    anchors.fill: parent
                                    enabled: !mi.isSep && !mi.off
                                    hoverEnabled: true
                                    onContainsMouseChanged: if (!containsMouse && ui.armed === mi.modelData.label) ui.armed = ""
                                    onClicked: {
                                        if (mi.modelData.confirm === true && ui.armed !== mi.modelData.label) { ui.armed = mi.modelData.label; return; }
                                        var run = mi.modelData.run;
                                        ui.menuItem = null;
                                        if (run) run();
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
