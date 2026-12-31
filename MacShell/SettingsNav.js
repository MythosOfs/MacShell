.pragma library
// System Settings navigation: sidebar groups, live search over panes and single settings rows, back / forward history.
// Pure functions (no QML), tested by tests/test_settings_nav.mjs.

// Sidebar groups in macOS 27 order (the account card sits above them). A pane id missing here still shows, in a trailing
// group, so a new pane is never hidden.
var GROUPS = [
    ["wifi", "bluetooth", "network", "battery"],
    ["general", "accessibility", "storage", "sysupdate", "datetime", "loginitems", "sharing"],
    ["appearance", "wallpaper", "displays", "menubar", "dock", "controlcenter", "widgets", "notifications", "sound", "transcribe", "focus"],
    ["privacy", "lockscreen", "users"],
    ["keyboard", "mouse", "trackpad", "printers"],
    ["apps", "about"]
];

// [{ i: pane index, g: group number }] in sidebar order
function sidebarOrder(panes) {
    var pos = {}, out = [], rest = [], g, k, i;
    for (g = 0; g < GROUPS.length; g++)
        for (k = 0; k < GROUPS[g].length; k++) pos[GROUPS[g][k]] = { g: g, k: k };
    for (i = 0; i < panes.length; i++) {
        var p = pos[panes[i].id];
        if (p) out.push({ i: i, g: p.g, k: p.k });
        else rest.push({ i: i, g: GROUPS.length, k: i });
    }
    out.sort(function (a, b) { return a.g - b.g || a.k - b.k; });
    return out.concat(rest).map(function (e) { return { i: e.i, g: e.g }; });
}

function low(s) { return String(s || "").toLowerCase(); }

function queryWords(q) {
    return low(q).trim().split(/\s+/).filter(function (w) { return w !== ""; });
}

// Same rules as score() but on strings that are already lowercased, so the per-keystroke
// search never re-lowercases the whole settings index: every word must occur in a title or
// extra, then the best title match wins (100 exact, 80 prefix, 60 word start, 40 substring).
function scoreLC(words, titles, extras) {
    if (words.length === 0) return 0;
    for (var w = 0; w < words.length; w++) {
        var word = words[w], found = false, i;
        for (i = 0; i < titles.length && !found; i++) if (titles[i].indexOf(word) >= 0) found = true;
        for (i = 0; !found && extras && i < extras.length; i++) if (extras[i].indexOf(word) >= 0) found = true;
        if (!found) return 0;
    }
    var full = words.join(" "), best = 20;
    for (var j = 0; j < titles.length; j++) {
        var t = titles[j];
        if (t === full) return 100;
        if (t.indexOf(full) === 0) best = Math.max(best, 80);
        else if ((" " + t).indexOf(" " + full) >= 0) best = Math.max(best, 60);
        else if (t.indexOf(full) >= 0) best = Math.max(best, 40);
    }
    return best;
}

function score(q, titles, extras) {
    return scoreLC(queryWords(q), titles.map(low), (extras || []).map(low));
}

// Lowercased copy of the settings index, grouped by pane, built once per index array. The
// index is a module constant, so this is pure derived data, not an uncapped cache (one entry).
var _indexLC = null, _indexLCSrc = null;
function indexLC(index) {
    if (_indexLC && _indexLCSrc === index) return _indexLC;
    var byPane = {}, all = [];
    for (var i = 0; i < index.length; i++) {
        var e = index[i];
        var item = { p: e.p, t: e.t, s: e.s, lt: low(e.t), ls: low(e.s || ""), o: i };
        all.push(item);
        (byPane[item.p] || (byPane[item.p] = [])).push(item);
    }
    _indexLCSrc = index;
    _indexLC = { all: all, byPane: byPane };
    return _indexLC;
}

// Sidebar model for query q. tr translates an English UI string (I18n.tr).
// Empty q: every pane in sidebar order. Otherwise the panes whose name / keywords / rows match, each followed by up to
// rowsPerPane of its matching rows (best first). Entries: { k: "pane", i, g, sep } and { k: "row", i, t: English title };
// sep marks a pane that starts a new group (a hairline above it).
function sidebarModel(panes, index, q, tr, rowsPerPane) {
    var order = sidebarOrder(panes), out = [], n, lastG = -1;
    function pane(e) {
        out.push({ k: "pane", i: e.i, g: e.g, sep: lastG >= 0 && e.g !== lastG });
        lastG = e.g;
    }
    tr = tr || function (s) { return s; };
    if (String(q || "").trim() === "") {
        for (n = 0; n < order.length; n++) pane(order[n]);
        return out;
    }
    return sidebarSearch(panes, index, order, q, tr, rowsPerPane, out, pane);
}

// Search branch kept out of sidebarModel so the empty (unsearched) sidebar stays a small,
// easily optimised function.
function sidebarSearch(panes, index, order, q, tr, rowsPerPane, out, pane) {
    var words = queryWords(q), full = words.join(" "), lc = indexLC(index), cap = rowsPerPane || 4, n, r;
    for (n = 0; n < order.length; n++) {
        var p = panes[order[n].i], hits = [];
        var rows = lc.byPane[p.id] || [];
        for (r = 0; r < rows.length; r++) {
            var e = rows[r];
            var sc = scoreLC(words, [e.lt, low(tr(e.t))], e.s ? [e.ls, low(tr(e.s))] : []);
            if (sc > 0) hits.push({ t: e.t, sc: sc, o: e.o });
        }
        var paneHit = scoreLC(words, [low(p.name), low(tr(p.name))], [low(p.keys || "")]) > 0
            || (p.de || []).some(function (w) { return w === full || (full.length >= 4 && w.indexOf(full) === 0); });
        if (!paneHit && hits.length === 0) continue;
        pane(order[n]);
        hits.sort(function (a, b) { return b.sc - a.sc || a.o - b.o; });
        for (r = 0; r < hits.length && r < cap; r++) out.push({ k: "row", i: order[n].i, t: hits[r].t });
    }
    return out;
}

// ── history (browser-style back / forward) ──
// state: { cur, back: [pane indices], fwd: [pane indices] }; every function returns a new state
function go(s, i) {
    if (i === s.cur) return s;
    return { cur: i, back: s.back.concat([s.cur]), fwd: [] };
}
function back(s) {
    if (s.back.length === 0) return s;
    return { cur: s.back[s.back.length - 1], back: s.back.slice(0, -1), fwd: s.fwd.concat([s.cur]) };
}
function forward(s) {
    if (s.fwd.length === 0) return s;
    return { cur: s.fwd[s.fwd.length - 1], back: s.back.concat([s.cur]), fwd: s.fwd.slice(0, -1) };
}

// Context-sensitive Escape resolution for System Settings (open popups are closed first by Qt Popup.CloseOnEscape).
function escapeAction(st) {
    var s = st || {};
    if (s.updateDialogOpen) return "closeUpdateDialog";
    if (String(s.searchQuery || "").trim()) return "clearSearch";
    if (s.inlineEditing) return "blurInput";
    return "closeWindow";
}

// Searchable settings rows: { p: pane id, t: row title or section header, s: subtitle } (English, as in SettingsWindow.qml).
// BEGIN GENERATED INDEX (node scripts/gen-settings-index.mjs; do not edit by hand)
var INDEX = [
    {"p":"wifi","t":"Ethernet"},
    {"p":"wifi","t":"Wi-Fi"},
    {"p":"wifi","t":"Known Networks & Other Networks"},
    {"p":"bluetooth","t":"Bluetooth"},
    {"p":"bluetooth","t":"My Devices"},
    {"p":"network","t":"No network devices found","s":"Connect Ethernet, join Wi-Fi or start a VPN, then check again"},
    {"p":"network","t":"VPN exceptions for Steam games"},
    {"p":"battery","t":"Battery Level"},
    {"p":"battery","t":"Energy Mode","s":"Power profile used by the system"},
    {"p":"battery","t":"Game Mode"},
    {"p":"battery","t":"Turn on automatically for fullscreen games"},
    {"p":"general","t":"Language","s":"Automatic follows the system language"},
    {"p":"general","t":"Shell"},
    {"p":"general","t":"Dock","s":"Show the Dock at the bottom of the screen"},
    {"p":"general","t":"Menu Bar","s":"Show the panel at the top of the screen. Spotlight, Control Center and the calendar belong to it."},
    {"p":"general","t":"Software Update"},
    {"p":"storage","t":"Disk Usage"},
    {"p":"storage","t":"Empty Trash","s":"Permanently remove files from the Trash folder"},
    {"p":"storage","t":"Clear MacShell Cache","s":"Remove cached thumbnails and shader proxies in ~/.cache/macshell"},
    {"p":"sysupdate","t":"System Packages"},
    {"p":"sysupdate","t":"MacShell Updates","s":"Check or update MacShell in General"},
    {"p":"datetime","t":"Time zone"},
    {"p":"datetime","t":"Set time and date automatically (NTP)"},
    {"p":"datetime","t":"24-hour time"},
    {"p":"datetime","t":"Show date in menu bar"},
    {"p":"datetime","t":"Show seconds"},
    {"p":"loginitems","t":"Autostart Apps"},
    {"p":"sharing","t":"Local Hostname"},
    {"p":"sharing","t":"Remote Login (SSH)"},
    {"p":"sharing","t":"File Sharing (SMB / Samba)"},
    {"p":"sharing","t":"Screen Sharing (wayvnc)"},
    {"p":"sharing","t":"iPhone Mirroring"},
    {"p":"sharing","t":"iPhone Mirroring (AirPlay / UxPlay)"},
    {"p":"sharing","t":"Device Name","s":"Shown on the iPhone under Screen Mirroring"},
    {"p":"sharing","t":"PC → iPhone Control (Bluetooth HID)"},
    {"p":"sharing","t":"Control iPhone with Mouse and Keyboard"},
    {"p":"sharing","t":"Take Control","s":"Super+Ctrl+I – Ctrl+Alt+Esc gives mouse and keyboard back"},
    {"p":"accessibility","t":"Reduce motion","s":"Simplify Spotlight, Dock, and popover animations"},
    {"p":"accessibility","t":"Reduce transparency","s":"Solid menu bar, menus and Control Center instead of Liquid Glass. Saves GPU memory, animations stay"},
    {"p":"accessibility","t":"Show borders","s":"Outline glass buttons, popovers, Control Center tiles and the Dock"},
    {"p":"accessibility","t":"Increase contrast","s":"Make glass less transparent and secondary text easier to read"},
    {"p":"accessibility","t":"Screen zoom"},
    {"p":"accessibility","t":"Cursor size"},
    {"p":"appearance","t":"Appearance","s":"Light, Dark, or Auto for everything: Dock, Menu Bar, menus, Spotlight, Settings and About. The Control Center tile and the Dark Mode menu item use this same setting."},
    {"p":"appearance","t":"Liquid Glass","s":"Clear shows more of what is behind the glass, Tinted makes it more opaque and easier to read"},
    {"p":"appearance","t":"Accent color","s":"Highlights in the Dock menu and this window"},
    {"p":"appearance","t":"Dock style"},
    {"p":"appearance","t":"Blur","s":"How strongly the glass blurs what's behind it"},
    {"p":"appearance","t":"Liquid strength","s":"Refraction, magnification and colour fringing of the glass"},
    {"p":"appearance","t":"Font","s":"Used for labels and menus"},
    {"p":"appearance","t":"Real-time glass","s":"Windows behind the Dock stream live (every frame); workspace switches, new windows and wallpaper changes show through at once"},
    {"p":"dock","t":"Size"},
    {"p":"dock","t":"Magnification","s":"Enlarge icons as the pointer moves over them"},
    {"p":"dock","t":"Magnification amount"},
    {"p":"dock","t":"Icon Tint"},
    {"p":"dock","t":"Tint Dock icons","s":"Re-colours every icon with one colour. Works with any icon pack."},
    {"p":"dock","t":"Colour"},
    {"p":"dock","t":"Strength","s":"Lower values keep some of the original icon colours"},
    {"p":"dock","t":"Unified icon grid","s":"Sizes every icon to the same grid"},
    {"p":"dock","t":"Position on screen","s":"Place the Dock along the bottom, left, or right screen edge"},
    {"p":"dock","t":"Notification badges","s":"Show red unread counters on Dock app icons"},
    {"p":"dock","t":"Show recent applications in Dock","s":"Keep up to 3 recently closed apps between pinned apps and Trash"},
    {"p":"dock","t":"Dock Folders & Stacks"},
    {"p":"dock","t":"Quick pin folders","s":"Pin folders next to Trash with Fan, Grid, or List popovers"},
    {"p":"dock","t":"Icon spacing"},
    {"p":"dock","t":"Distance from screen edge"},
    {"p":"dock","t":"Corner radius"},
    {"p":"dock","t":"Desktop"},
    {"p":"dock","t":"Desktop Icons","s":"Show files, folders, images and .desktop app shortcuts. Icons automatically avoid desktop widgets."},
    {"p":"dock","t":"Icon Size"},
    {"p":"dock","t":"Window Switcher (Alt + Tab)"},
    {"p":"dock","t":"Style","s":"Liquid Glass refracts what's behind it, Frosted blurs it, Opaque is a solid panel"},
    {"p":"dock","t":"Behavior"},
    {"p":"dock","t":"Automatically hide and show the Dock"},
    {"p":"dock","t":"Hide delay"},
    {"p":"dock","t":"Show Dock on"},
    {"p":"dock","t":"Show labels","s":"Display an app's name when you hover its icon"},
    {"p":"dock","t":"Show window previews","s":"Open windows appear as live previews next to the Trash, each with its app's icon"},
    {"p":"dock","t":"Live window capture","s":"Capture open windows for the previews. Turn off and the previews show the app icon instead (Liquid Glass is not affected)"},
    {"p":"dock","t":"Show indicators for open applications"},
    {"p":"dock","t":"Show open applications that are not in the Dock"},
    {"p":"dock","t":"Animate opening applications","s":"Icons bounce while an app is launching"},
    {"p":"dock","t":"Show Trash in the Dock"},
    {"p":"dock","t":"Windows"},
    {"p":"dock","t":"macOS window titlebars","s":"Draw traffic-light titlebars and outlines on Hyprland windows"},
    {"p":"dock","t":"Show window title"},
    {"p":"dock","t":"Minimize effect","s":"Animation when minimizing or restoring windows to the Dock"},
    {"p":"dock","t":"Genie speed"},
    {"p":"dock","t":"Minimize windows into application icon","s":"Off: each minimized window keeps its own preview tile next to the Trash"},
    {"p":"dock","t":"Drag windows to screen edges to tile","s":"Snap dragged titlebars to halves, quarters, or Fill Screen"},
    {"p":"dock","t":"Tiled window margins"},
    {"p":"dock","t":"Desktop & Stage Manager"},
    {"p":"dock","t":"Click wallpaper to reveal desktop","s":"Push open windows aside when clicking empty desktop space"},
    {"p":"dock","t":"Stage Manager","s":"Group windows into a left-edge strip of recent app stages"},
    {"p":"dock","t":"Auto-hide Stage Manager strip","s":"Slide the left strip out of the way until you approach the left edge"},
    {"p":"dock","t":"Mission Control & App Exposé","s":"Overview of all windows and Spaces, or spread one app's windows"},
    {"p":"dock","t":"Hot Corners"},
    {"p":"dock","t":"Top Left"},
    {"p":"dock","t":"Top Right"},
    {"p":"dock","t":"Bottom Left"},
    {"p":"dock","t":"Bottom Right"},
    {"p":"dock","t":"Corner dwell delay"},
    {"p":"displays","t":"Display profile","s":"Switch monitors plus the Menu Bar and Dock in one go"},
    {"p":"displays","t":"Save current layout as profile","s":"Stores monitor positions, modes, scale, rotation, bar and dock state"},
    {"p":"displays","t":"Selected profile","s":"Rename or delete the active custom profile"},
    {"p":"displays","t":"Resolution"},
    {"p":"displays","t":"Refresh rate"},
    {"p":"displays","t":"Scale"},
    {"p":"displays","t":"Rotation"},
    {"p":"displays","t":"Variable refresh rate","s":"VRR: lets the display follow the game's frame rate"},
    {"p":"displays","t":"HDR"},
    {"p":"displays","t":"Main display","s":"The Dock, the lock screen controls and new widgets go here"},
    {"p":"displays","t":"Menu Bar"},
    {"p":"displays","t":"Menu Bar auto-hide","s":"Hides the bar until the pointer reaches the top edge"},
    {"p":"displays","t":"Dock"},
    {"p":"displays","t":"Dock auto-hide"},
    {"p":"displays","t":"Brightness"},
    {"p":"displays","t":"Night Shift","s":"Warmer colours to reduce blue light"},
    {"p":"displays","t":"Colour Temperature"},
    {"p":"menubar","t":"Menu Bar style"},
    {"p":"menubar","t":"Liquid Glass bar","s":"The menu bar strip itself is Liquid Glass, refracting the wallpaper and windows under it (needs Apple Liquid Glass style)"},
    {"p":"menubar","t":"Menu Bar size","s":"Scales the bar, its widgets, the menus and the Control Center; the left and right groups stay tucked into the screen corners"},
    {"p":"menubar","t":"Automatic scaling","s":"Shrinks the menu bar, its menus, Spotlight, Control Center and the Settings / About windows on screens smaller than 1920×1080"},
    {"p":"menubar","t":"UI scale"},
    {"p":"menubar","t":"TV Mode","s":"Switches the menu bar, menus, Spotlight, Control Center and Dock to living-room size, and restores the desktop values when turned off"},
    {"p":"menubar","t":"TV scale"},
    {"p":"menubar","t":"TV Dock icon size"},
    {"p":"menubar","t":"Menu Bar logo","s":"Choose the Arch mark, Apple logo, or a custom image"},
    {"p":"menubar","t":"Custom image path","s":"Enter a local image path (PNG, SVG, or other supported format)"},
    {"p":"menubar","t":"Bar background","s":"A separate layer (macbarbg) so Hyprland can blur it. Needs: hl.layer_rule({ name = \"macbarbg\", match = { namespace = \"macbarbg\" }, blur = true, ignore_alpha = 0.05 })"},
    {"p":"menubar","t":"24-hour clock"},
    {"p":"menubar","t":"Show date"},
    {"p":"menubar","t":"Show seconds"},
    {"p":"menubar","t":"Clock style"},
    {"p":"menubar","t":"Flash the time separators"},
    {"p":"menubar","t":"Announce the time","s":"Speaks the time on the hour, half hour or quarter hour with spd-say (speech-dispatcher), if installed"},
    {"p":"menubar","t":"Week starts on Monday"},
    {"p":"menubar","t":"Show battery in menu bar","s":"Battery level and the energy mode badge"},
    {"p":"menubar","t":"Battery percentage"},
    {"p":"menubar","t":"Show Energy Mode","s":"A badge for the power-profiles-daemon mode. When Active: only in Low Power or High Performance"},
    {"p":"menubar","t":"Real-time glass","s":"Keep window captures live so popovers, Spotlight and the Dock open on current pixels. Turn off to save GPU."},
    {"p":"menubar","t":"Animated wallpaper in glass","s":"Play the animated wallpaper inside the Liquid Glass in real time. Off by default: the glass refracts a still frame and uses no video memory."},
    {"p":"menubar","t":"Menu Bar Behavior"},
    {"p":"menubar","t":"Automatically hide and show the menu bar","s":"Slide the menu bar out of view and reveal it when the pointer hits the top screen edge"},
    {"p":"menubar","t":"Global application menus (DBusMenu)"},
    {"p":"menubar","t":"Live Activities","s":"Show compact status pills in the menu bar for active timers, recordings, and voice calls"},
    {"p":"menubar","t":"Now Playing island","s":"Shows the playing track with its controls in the centre of the menu bar"},
    {"p":"menubar","t":"Menu bar item order","s":"Hold Alt and drag status icons on the bar to reorder them, or drag down off the bar to hide"},
    {"p":"menubar","t":"Quick Playlists"},
    {"p":"menubar","t":"Playlist links","s":"Shown in the Now Playing island for browsers, which don't share their playlists with the system"},
    {"p":"menubar","t":"Menu Bar Controls"},
    {"p":"menubar","t":"Control Center items in the menu bar","s":"Show When Active keeps an item hidden until it is in use. In Control Center edit mode, drag a tile into the menu bar to pin it, or Alt-drag it off the bar to remove it"},
    {"p":"menubar","t":"Allow in the Menu Bar"},
    {"p":"menubar","t":"Apps in the system tray"},
    {"p":"menubar","t":"Top Bar Widgets"},
    {"p":"menubar","t":"Apple menu"},
    {"p":"menubar","t":"Audio & Comms Hub","s":"Wireless earbuds, noise control, equalizer, 360° audio, and Discord voice controls"},
    {"p":"menubar","t":"Application menus"},
    {"p":"menubar","t":"Workspace switcher"},
    {"p":"menubar","t":"Weather","s":"Current conditions and temperature; click for the hourly forecast. Uses the desktop Weather widget's data and location"},
    {"p":"menubar","t":"System Monitor"},
    {"p":"menubar","t":"System tray"},
    {"p":"menubar","t":"Collapse the system tray behind an arrow"},
    {"p":"menubar","t":"Volume"},
    {"p":"menubar","t":"Bluetooth","s":"Show the Bluetooth status icon, even while Bluetooth is off"},
    {"p":"menubar","t":"Keyboard layout"},
    {"p":"menubar","t":"Notifications"},
    {"p":"menubar","t":"Wi-Fi and network"},
    {"p":"menubar","t":"Spotlight search"},
    {"p":"menubar","t":"Privacy indicators"},
    {"p":"menubar","t":"Control Center"},
    {"p":"menubar","t":"Clock and calendar"},
    {"p":"menubar","t":"Keep clipboard history","s":"Spotlight → Clipboard (needs wl-clipboard and cliphist). Turn off to stop recording what you copy"},
    {"p":"menubar","t":"Paste after choosing","s":"Insert the chosen clipboard entry or emoji into the focused app (Shift+Return only copies)"},
    {"p":"menubar","t":"Spotlight"},
    {"p":"menubar","t":"Note folders","s":"Spotlight searches the text of Markdown and text notes here (separate with commas)"},
    {"p":"menubar","t":"Shell AI","s":"Type a normal sentence in Spotlight (e.g. “mach mal leiser”). Prefix with ? to force a question. A small local model starts only when needed and unloads after 3 minutes"},
    {"p":"menubar","t":"Model"},
    {"p":"menubar","t":"Model file","s":"A GGUF file, 1.5–4B parameters"},
    {"p":"menubar","t":"Local endpoint","s":"Optional: an OpenAI-compatible server on this computer instead of the model file"},
    {"p":"menubar","t":"Screen context","s":"Type @screen to ask the vision model about the active window (Qwen3VL-2B, CPU-only)"},
    {"p":"menubar","t":"Vision endpoint","s":"Optional loopback endpoint with Qwen3VL instead of the local model files"},
    {"p":"menubar","t":"Screenshots"},
    {"p":"menubar","t":"Save on Desktop","s":"New screenshots land on the Desktop as icons. Turn off to save them in the folder below"},
    {"p":"menubar","t":"Save to a folder","s":"Press Print to select an area. Turn off to only copy it to the clipboard"},
    {"p":"menubar","t":"Save location","s":"Leave empty to use ~/Pictures/Screenshots"},
    {"p":"menubar","t":"Quick folders"},
    {"p":"menubar","t":"Copy to clipboard"},
    {"p":"menubar","t":"Search screenshots in Spotlight","s":"Type shot followed by a search. Saved screenshots are indexed locally."},
    {"p":"menubar","t":"Auto-rename new screenshots","s":"Add a short title to new captures when a local vision model is available. Existing filenames stay unchanged."},
    {"p":"menubar","t":"Show a notification"},
    {"p":"wallpaper","t":"Animated wallpaper in glass","s":"Play the animated wallpaper inside the Liquid Glass in real time. Off by default: the glass refracts a still frame and uses no video memory."},
    {"p":"wallpaper","t":"Appearance"},
    {"p":"wallpaper","t":"Show on all Spaces"},
    {"p":"wallpaper","t":"Wallpapers"},
    {"p":"notifications","t":"Show notification banners","s":"Off = Do Not Disturb: notifications still go to Notification Center, without banners"},
    {"p":"notifications","t":"Play sound for notifications"},
    {"p":"notifications","t":"Screenshot notifications"},
    {"p":"notifications","t":"Notification AI","s":"A small local model (LFM2-1.2B, CPU-only) summarizes bursts, sorts interruptions and drafts replies. Idle costs nothing"},
    {"p":"notifications","t":"Summarize notifications","s":"One short line above the stack for 3+ unread from the same app"},
    {"p":"notifications","t":"Reduce Interruptions","s":"Only urgent notifications pop up; the rest wait quietly in Notification Center"},
    {"p":"notifications","t":"Smart replies","s":"2–3 reply suggestions in chat toasts; inline reply, or copy when the app does not support it"},
    {"p":"notifications","t":"Model"},
    {"p":"sound","t":"Play user interface sound effects"},
    {"p":"sound","t":"Switch to Bluetooth audio when it connects"},
    {"p":"sound","t":"Output"},
    {"p":"sound","t":"Output volume"},
    {"p":"sound","t":"Mute"},
    {"p":"sound","t":"Input"},
    {"p":"sound","t":"Input volume"},
    {"p":"transcribe","t":"Live Transcription"},
    {"p":"transcribe","t":"Show in Menu Bar","s":"Compact waveform pill in Live Activities; while recording it carries the timer and a stop button"},
    {"p":"transcribe","t":"Capture"},
    {"p":"transcribe","t":"Audio Source","s":"Microphone for voice notes and dictation, System Audio for call recaps"},
    {"p":"transcribe","t":"Mode","s":"Dictation copies the transcript to the clipboard; Notes saves it and offers a summary"},
    {"p":"transcribe","t":"Language","s":"Automatic detects German, English and Denglisch"},
    {"p":"transcribe","t":"Dictation"},
    {"p":"transcribe","t":"Paste automatically","s":"Type the finished transcript into the focused window (needs wtype or ydotool)"},
    {"p":"transcribe","t":"Models"},
    {"p":"transcribe","t":"Ultra-fast Nano model","s":"Cohere Transcribe 2.0 Nano: about 2.7× faster and 2.5× smaller, slightly less accurate on Denglisch"},
    {"p":"transcribe","t":"Model paths"},
    {"p":"focus","t":"Do Not Disturb","s":"Silences notification banners"},
    {"p":"focus","t":"Keep Awake","s":"Stop the computer from going to sleep or locking"},
    {"p":"focus","t":"Focus Profiles"},
    {"p":"focus","t":"Allowed apps","s":"Comma-separated app names allowed to show notification banners during this Focus"},
    {"p":"focus","t":"Allow critical notifications","s":"Urgent system alerts still break through"},
    {"p":"focus","t":"Schedule","s":"Automatically activate this Focus during the configured hours"},
    {"p":"focus","t":"Active hours","s":"24-hour HH:MM (overnight ranges like 22:00 to 07:00 supported)"},
    {"p":"focus","t":"Repeat days"},
    {"p":"focus","t":"Focus wallpaper","s":"Optional image path applied while this Focus is active"},
    {"p":"focus","t":"Link with Game Mode","s":"Pause Liquid Glass effects and background polling while this Focus is active"},
    {"p":"privacy","t":"Firewall"},
    {"p":"privacy","t":"Microphone access"},
    {"p":"privacy","t":"Camera access"},
    {"p":"privacy","t":"Screen sharing / capture"},
    {"p":"widgets","t":"Arrange widgets"},
    {"p":"widgets","t":"Widget size"},
    {"p":"widgets","t":"Add a Widget"},
    {"p":"widgets","t":"On Your Desktop"},
    {"p":"widgets","t":"No widgets yet","s":"Add one above and it appears on the desktop."},
    {"p":"widgets","t":"Remove all widgets"},
    {"p":"widgets","t":"Weather"},
    {"p":"widgets","t":"Temperature unit","s":"Used by the Weather widget"},
    {"p":"widgets","t":"Location","s":"Automatic uses your IP address; or type a city name"},
    {"p":"widgets","t":"City","s":"For example: Riyadh, Dubai, London"},
    {"p":"lockscreen","t":"Now Playing position","s":"You can also drag it on the lock screen"},
    {"p":"lockscreen","t":"Album background when the cover is enlarged"},
    {"p":"lockscreen","t":"24-hour clock","s":"Shared with the menu bar clock"},
    {"p":"lockscreen","t":"Sync wallpaper and picture","s":"Copies your wallpaper, picture, name and clock look for the login screen. MacShell also does this after every login"},
    {"p":"lockscreen","t":"Greetd service","s":"Restarting greetd may interrupt your current session; sudo runs in a terminal"},
    {"p":"lockscreen","t":"Show large clock"},
    {"p":"lockscreen","t":"Font"},
    {"p":"lockscreen","t":"Weight"},
    {"p":"lockscreen","t":"Style","s":"Solid glows with a hint of the wallpaper; Glass is Liquid Glass that catches the light"},
    {"p":"lockscreen","t":"Color"},
    {"p":"lockscreen","t":"Date"},
    {"p":"users","t":"Full name"},
    {"p":"users","t":"Account name"},
    {"p":"users","t":"Home folder"},
    {"p":"users","t":"Picture","s":"Used on the lock screen and here"},
    {"p":"keyboard","t":"Key repeat rate"},
    {"p":"keyboard","t":"Delay until repeat"},
    {"p":"mouse","t":"Tracking speed"},
    {"p":"mouse","t":"Natural scrolling","s":"Content tracks finger movement"},
    {"p":"trackpad","t":"Tap to click"},
    {"p":"trackpad","t":"Natural scrolling"},
    {"p":"trackpad","t":"Ignore trackpad while typing"},
    {"p":"trackpad","t":"Scrolling speed"},
    {"p":"printers","t":"CUPS Printers"},
    {"p":"apps","t":"Kept in Dock"},
    {"p":"apps","t":"No apps are kept in the Dock","s":"Right-click a running app and choose Keep in Dock."},
    {"p":"apps","t":"Reset Dock Items","s":"Go back to the default set of apps"},
    {"p":"about","t":"Configuration"},
    {"p":"about","t":"Open configuration folder"},
    {"p":"about","t":"Install dependencies","s":"Installs everything MacShell uses (Quickshell, awww, mpvpaper, ffmpeg, wf-recorder, fonts, icons…) with your package manager, in a terminal"},
    {"p":"about","t":"Reset MacShell","s":"Restore every setting to its default (appearance, Dock, Menu Bar, widgets, lock screen, input). Pinned apps and your widgets' layout are kept."},
    {"p":"about","t":"Credits"}
];
// END GENERATED INDEX
