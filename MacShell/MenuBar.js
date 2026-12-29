.pragma library

var DEFAULT_RIGHT_ORDER = [
    "tray", "liveActivity", "focus", "ccPinned", "weather", "bluetooth", "volume", "keyboard",
    "cpuRam", "battery", "notifications", "wifi", "search", "controlCenter", "clock"
];

// keeps the saved order; an id missing from it (one added in an update) goes in front of the next item that follows it by default,
// so a new item lands where it belongs instead of after the clock
function normalizeRightOrder(raw) {
    var out = [], seen = {}, i, j, id;
    if (Array.isArray(raw)) {
        for (i = 0; i < raw.length; i++) {
            id = String(raw[i] || "");
            if (DEFAULT_RIGHT_ORDER.indexOf(id) >= 0 && !seen[id]) {
                seen[id] = true;
                out.push(id);
            }
        }
    }
    for (i = DEFAULT_RIGHT_ORDER.length - 1; i >= 0; i--) {
        id = DEFAULT_RIGHT_ORDER[i];
        if (seen[id]) continue;
        var at = out.length;
        for (j = i + 1; j < DEFAULT_RIGHT_ORDER.length; j++) {
            var k = out.indexOf(DEFAULT_RIGHT_ORDER[j]);
            if (k >= 0) { at = k; break; }
        }
        out.splice(at, 0, id);
        seen[id] = true;
    }
    return out;
}

// Settings › Menu Bar rows: each picks "always" | "active" (Show When Active) | "never". Rows with `bar` already have a status item;
// for them the bar widget stays the on/off state (Never = widget off) and only always/active is stored. The others are Control Center
// controls pinned into the "ccPinned" slot of the bar.
var BAR_CONTROLS = [
    { id: "focus", def: "active" },
    { id: "mirroring", def: "never" },
    { id: "display", def: "never" },
    { id: "sound", def: "always", bar: "volume" },
    { id: "nowplaying", def: "never" },
    { id: "timer", def: "never" },
    { id: "wifi", def: "always", bar: "wifi" },
    { id: "bluetooth", def: "always", bar: "bluetooth" },
    { id: "airplane", def: "never" },
    { id: "nightshift", def: "never" },
    { id: "keepawake", def: "never" },
    { id: "gaming", def: "never" },
    { id: "tv", def: "never" },
    { id: "record", def: "never" },
    { id: "airdrop", def: "never" },
    { id: "kbbacklight", def: "never" }
];
var BAR_MODES = ["always", "active", "never"];

function barControl(id) {
    for (var i = 0; i < BAR_CONTROLS.length; i++) if (BAR_CONTROLS[i].id === id) return BAR_CONTROLS[i];
    return null;
}

// `modes`: saved "id:mode" strings; `barOn`: whether the row's bar widget is enabled (rows with `bar` only)
function barItemMode(modes, id, barOn) {
    var c = barControl(id);
    if (!c) return "never";
    var m = "";
    for (var i = 0; i < (modes || []).length; i++) {
        var p = String(modes[i]).split(":");
        if (p.length === 2 && p[0] === id && BAR_MODES.indexOf(p[1]) >= 0) m = p[1];
    }
    if (c.bar) return !barOn ? "never" : (m === "active" ? "active" : "always");
    return m || c.def;
}

function setBarItemMode(modes, id, mode) {
    var out = [];
    for (var i = 0; i < (modes || []).length; i++) if (String(modes[i]).split(":")[0] !== id) out.push(String(modes[i]));
    if (barControl(id) && BAR_MODES.indexOf(mode) >= 0) out.push(id + ":" + mode);
    return out;
}

function barItemShown(mode, active) {
    return mode === "always" || (mode === "active" && !!active);
}

// the pinned Control Center icons the bar shows now, in BAR_CONTROLS order; `active`: { id: bool }
function pinnedControls(modes, active) {
    var out = [];
    for (var i = 0; i < BAR_CONTROLS.length; i++) {
        var c = BAR_CONTROLS[i];
        if (c.bar || c.id === "focus") continue;
        if (barItemShown(barItemMode(modes, c.id, false), active && active[c.id])) out.push(c.id);
    }
    return out;
}

// Edit Controls → "Search Controls": case-insensitive match on the shown label or the id
function ccMatches(label, id, query) {
    var q = String(query || "").trim().toLowerCase();
    if (q === "") return true;
    return String(label || "").toLowerCase().indexOf(q) >= 0 || String(id || "").toLowerCase().indexOf(q) >= 0;
}

// Clock Options → "Flash the time separators": the clock as rich text with the colons transparent (they keep their width)
function clockFlashMarkup(text, hide) {
    var s = String(text || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    return hide ? s.replace(/:/g, "<font color=\"#00000000\">:</font>") : s;
}

// Clock Options → "Announce the time": "hour" | "half" | "quarter" | "off"
function clockAnnounceDue(mode, minute) {
    if (mode === "hour") return minute === 0;
    if (mode === "half") return minute % 30 === 0;
    if (mode === "quarter") return minute % 15 === 0;
    return false;
}

// Wi-Fi scanning: only while the list is on screen, Wi-Fi is on, and no password prompt is open.
function shouldPollWifi(pop, ccPage, prompt, wifiOn) {
    return !!wifiOn && prompt === "" && (pop === "wifi" || (pop === "cc" && ccPage === "wifi"));
}

// Battery Options → "Show Energy Mode": the badge beside the battery; profile = "power-saver" | "balanced" | "performance"
function energyBadge(show, profile) {
    var active = profile === "power-saver" || profile === "performance";
    if (!barItemShown(show, active)) return "";
    return profile === "power-saver" ? "leaf" : "gauge";
}

// the battery status item: off in Settings › Menu Bar hides it; otherwise it needs a battery or the energy mode badge
function batteryItemShown(show, hasBattery, badge) {
    return !!show && (!!hasBattery || String(badge || "") !== "");
}

function reorderRightItems(order, dragId, targetId) {
    var list = normalizeRightOrder(order);
    var from = list.indexOf(dragId);
    var to = list.indexOf(targetId);
    if (from < 0 || to < 0 || from === to) return list;
    list.splice(from, 1);
    list.splice(to, 0, dragId);
    return list;
}

function hideableBarItem(id) {
    var map = {
        tray: { kind: "prop", prop: "showTray" },
        ccPinned: { kind: "pinned" },
        weather: { kind: "barWidget", id: "weather" },
        liveActivity: { kind: "prop", prop: "liveActivities" },
        bluetooth: { kind: "barWidget", id: "bluetooth" },
        volume: { kind: "barWidget", id: "volume" },
        keyboard: { kind: "barWidget", id: "keyboard" },
        cpuRam: { kind: "barWidget", id: "cpuRam" },
        battery: { kind: "prop", prop: "showBattery" },
        notifications: { kind: "barWidget", id: "notifications" },
        wifi: { kind: "barWidget", id: "wifi" },
        search: { kind: "prop", prop: "showSearch" },
        controlCenter: { kind: "barWidget", id: "controlCenter" },
        clock: { kind: "barWidget", id: "clock" }
    };
    return Object.prototype.hasOwnProperty.call(map, id) ? map[id] : null;
}

function shouldAutoHideBar(mode, isFullscreen) {
    if (mode === "always") return true;
    if (mode === "fullscreen") return !!isFullscreen;
    return false;
}

// Click-away geometry for the macbar layer (namespace "macbar").
// `modalOpen`: a menu or popover that must close on any click on its monitor (Apple/app menus, Control Center, Sound, Wi-Fi,
// Bluetooth, battery, calendar/clock, tray/overflow, notifications, hub, ...). While one is open the layer temporarily grows
// to the full monitor height, so its click-away MouseArea and input mask cover every y down to screen.height (also below a
// short popup). As soon as all menus are closed it shrinks back to the bar strip: no permanent fullscreen surface/framebuffer.
// Notification toast banners are deliberately not modal: they stay in the narrow popup band and never block clicks below them.
function dismissSurfaceHeight(screenH, barH, popRoom, modalOpen, toastsOpen, lowerH) {
    var bh = Math.max(1, Math.round(Number(barH) || 0));
    var sh = Math.max(0, Math.round(Number(screenH) || 0));
    var full = sh > bh ? sh : Math.max(bh, bh + Math.max(0, Math.round(Number(popRoom) || 0)));
    if (modalOpen) return full;
    if (toastsOpen) return Math.min(full, bh + Math.max(0, Math.round(Number(popRoom) || 0)));
    return Math.max(bh, Math.round(Number(lowerH) || bh));
}

// Height of the interactive mask item: full surface while a menu/popover is open, otherwise exactly the visible bar strip
// (or the thin auto-hide reveal edge / nothing). The toast mask is a separate narrow region, so banners never widen this.
function dismissMaskHeight(modalOpen, surfaceH, barH, barShown, autoHidden) {
    var bh = Math.max(0, Math.round(Number(barH) || 0));
    if (modalOpen) return Math.max(bh, Math.round(Number(surfaceH) || 0));
    if (barShown) return bh;
    return autoHidden ? 3 : 0;
}

// Moves the cursor onto its own position in one compositor-side step (no read-then-warp race with a moving mouse). Hyprland
// re-picks the surface under the pointer only on motion; this is that motion, without moving the cursor.
var POINTER_REFOCUS_DISPATCH = "hl.dsp.cursor.move({ x = hl.get_cursor_pos().x, y = hl.get_cursor_pos().y })";

// The post-commit pointer refocus follow-up fires once after the shrunk layer's
// frame has been committed, and only if no modal re-opened and no resize lag is still active.
function shouldDispatchPostCommitRefocus(pending, modalOpen, layerLag, layerH, wantH) {
    return !!pending && !modalOpen && Number(layerLag) === 0 && Number(layerH) === Number(wantH);
}

// Fingerprint of the startup settings inputs so mergeSettings never repeats work
// for an identical initial load.
function settingsMergeSig(dockText, barText, barFailed) {
    return (barFailed ? "1" : "0") + "\u0000" + String(dockText || "") + "\u0000" + String(barText || "");
}

// Hyprland raw events that dismiss an open menu/popover on the monitor that owns it.
// `activewindowv2` carries the address of the newly focused window; a layer surface that only grabs the keyboard (the short
// Exclusive grab an opened menu takes, kbGrab) emits the same event with an EMPTY address. Dismissing on that would close every
// menu about 120 ms after it opened, so only a real (non-blank) window address counts. Focus/monitor/workspace switches are
// always a dismissal (a click into another output's window or a workspace change leaves the menu behind otherwise).
function shouldDismissOnHyprEvent(name, data) {
    if (name === "activewindowv2") return String(data === undefined || data === null ? "" : data).trim().length > 0;
    return name === "focusedmonv2" || name === "workspacev2";
}

// An `activewindowv2` back to the window that was focused when the menu/popover opened is the focus returning from a layer
// that just let go of the keyboard (Spotlight closing because the Control Center replaced it), not a click into a window:
// it must not close the menu that just opened. Addresses compare without a 0x prefix, case-insensitive.
function normalizeAddr(a) {
    return String(a === undefined || a === null ? "" : a).replace(/^\s*0x/i, "").trim().toLowerCase();
}
function isFocusReturn(name, data, originAddr) {
    if (name !== "activewindowv2") return false;
    var a = normalizeAddr(data);
    return a !== "" && a === normalizeAddr(originAddr);
}

// The query the Spotlight result binding hands to homeItems for this mode/query/scope (null: homeItems is not used), so the
// query-change handler can run homeItems' side effects for exactly that query. Mirrors ui.spResults and scopedItems.
function spotHomeQuery(mode, query, scope) {
    var q = String(query === undefined || query === null ? "" : query);
    if (mode === "files") return "file " + q;
    if (mode === "actions" || mode === "clip" || mode === "emoji" || q.trim() === "") return null;
    if (scope === "all" || /^(file|find)\s/i.test(q)) return q;
    if (scope === "files") return "file " + q;
    return null;
}

// Lua for `hyprctl eval` that sets a monitor rule (Hyprland 0.55+ hl.monitor). mirrorOf: mirror that output onto `output`.
// Otherwise `mon` (Hyprland's monitor JSON: width, height, refreshRate, x, y, scale, transform) is put back as it was;
// without one the output gets the preferred mode, as before mirroring was ever used.
function monitorRuleLua(output, mon, mirrorOf) {
    var parts = ["output = " + JSON.stringify(String(output || ""))];
    if (mirrorOf) {
        parts.push('mode = "preferred"', 'position = "auto"', "scale = 1", "mirror = " + JSON.stringify(String(mirrorOf)));
    } else if (mon && Number(mon.width) > 0 && Number(mon.height) > 0) {
        var hz = Number(mon.refreshRate) > 0 ? "@" + Number(mon.refreshRate).toFixed(3) : "";
        parts.push("mode = " + JSON.stringify(Math.round(mon.width) + "x" + Math.round(mon.height) + hz));
        parts.push("position = " + JSON.stringify(Math.round(Number(mon.x) || 0) + "x" + Math.round(Number(mon.y) || 0)));
        parts.push("scale = " + (Number(mon.scale) > 0 ? Number(mon.scale) : 1));
        if (Number(mon.transform) > 0) parts.push("transform = " + Math.round(Number(mon.transform)));
    } else {
        parts.push('mode = "preferred"', 'position = "auto"', "scale = 1");
    }
    return "hl.monitor({ " + parts.join(", ") + " })";
}

// A Lua string literal for any text: quote and backslash escaped, everything outside printable ASCII written as its UTF-8
// bytes in Lua's \ddd form, so no value can end the string or the expression around it.
function luaString(v) {
    var s;
    try { s = unescape(encodeURIComponent(String(v === undefined || v === null ? "" : v))); } catch (e) { s = ""; }
    var out = '"';
    for (var i = 0; i < s.length; i++) {
        var c = s.charCodeAt(i);
        if (c === 34 || c === 92) out += "\\" + s.charAt(i);
        else if (c < 32 || c >= 127) out += "\\" + ("00" + c).slice(-3);
        else out += s.charAt(i);
    }
    return out + '"';
}

// split an `nmcli -t` line on unescaped colons (and unescape \: and \\)
function splitNm(line) {
    var out = [], cur = "";
    for (var i = 0; i < line.length; i++) {
        var c = line[i];
        if (c === "\\" && i + 1 < line.length) { cur += line[i + 1]; i++; }
        else if (c === ":") { out.push(cur); cur = ""; }
        else cur += c;
    }
    out.push(cur);
    return out;
}

function parseWifiStatus(text) {
    var lines = String(text || "").split("\n");
    var ethernet = false, ssid = "", strength = 0, ip = "";
    var type = "", firstWifi = false, seenWifi = false, networks = false;
    for (var raw of lines) {
        var line = raw.trim();                 // nmcli output can carry stray whitespace / CR
        if (line === "NETWORKS") networks = true;
        else if (networks && line.indexOf("*:") === 0) {
            var fields = splitNm(line);
            ssid = fields[1];
            strength = parseInt(fields[2]) || 0;
            break;
        } else if (line.startsWith("GENERAL.TYPE:")) {
            type = line.slice(13);
            firstWifi = type === "wifi" && !seenWifi;
            if (firstWifi) seenWifi = true;
        } else if (type === "ethernet" && line.startsWith("GENERAL.STATE:100")) ethernet = true;
        else if (firstWifi && line.startsWith("IP4.ADDRESS[1]:")) ip = line.slice(15).split("/")[0];
    }
    return {
        wifiOn: String(lines[0] || "").trim() === "enabled",
        ethernetUp: ethernet,
        wifiSsid: ssid,
        wifiSignal: strength,
        wifiIp: ip
    };
}

function cleanMnemonic(label) {
    return String(label || "")
        .replace(/__/g, "\u0001")
        .replace(/_/g, "")
        .replace(/\u0001/g, "_")
        .trim();
}

function formatShortcut(shortcut) {
    if (!shortcut) return "";
    if (typeof shortcut === "string") return shortcut;
    var seq = Array.isArray(shortcut) ? shortcut : [];
    if (seq.length > 0 && Array.isArray(seq[0])) seq = seq[0];
    var parts = [];
    for (var i = 0; i < seq.length; i++) {
        var tok = String(seq[i] || "").trim();
        if (!tok) continue;
        var low = tok.toLowerCase();
        if (low === "control" || low === "ctrl") parts.push("Ctrl");
        else if (low === "shift") parts.push("Shift");
        else if (low === "alt" || low === "mod1") parts.push("Alt");
        else if (low === "super" || low === "meta" || low === "mod4") parts.push("Super");
        else parts.push(tok.length === 1 ? tok.toUpperCase() : tok);
    }
    return parts.join("+");
}

// Keyboard walk through an open menu: the next row in direction d (+1/-1) after idx (-1 = nothing highlighted yet),
// skipping separators and disabled rows and wrapping around. Returns -1 when no row can be picked.
function nextMenuRow(items, idx, d) {
    var n = Array.isArray(items) ? items.length : 0;
    var start = idx >= 0 ? idx : (d > 0 ? -1 : 0);
    for (var s = 1; s <= n; s++) {
        var m = items[((start + d * s) % n + n) % n];
        if (m && m.kind !== "sep" && m.disabled !== true) return ((start + d * s) % n + n) % n;
    }
    return -1;
}

// Menu bar overflow (notch, narrow screen, many status items): the right-side ids that do not fit into avail, taken from the
// left end of the order (next to the app menus) like macOS. The clock and Control Center always stay; once anything overflows
// the chevron that opens the overflow menu needs chevronW as well.
function overflowSlots(order, widths, avail, chevronW) {
    var total = 0, i;
    for (i = 0; i < order.length; i++) total += Number(widths[order[i]] || 0);
    if (total <= avail) return [];
    var hidden = [], need = total + chevronW - avail;
    for (i = 0; i < order.length && need > 0; i++) {
        var id = order[i], w = Number(widths[id] || 0);
        if (w <= 0 || id === "clock" || id === "controlCenter") continue;
        hidden.push(id);
        need -= w;
    }
    return hidden;
}

// Left/Right between menu titles: the neighbour of cur in direction d, wrapping, never the audio hub (it is not a menu).
function adjacentMenuTitle(ids, cur, d) {
    var n = ids.length, at = ids.indexOf(cur);
    if (at < 0) return "";
    for (var s = 1; s < n; s++) {
        var id = ids[((at + d * s) % n + n) % n];
        if (id !== "hub") return id;
    }
    return "";
}

function flattenMenuItems(menus, query, limit) {
    var q = String(query || "").trim().toLowerCase();
    var max = limit || 16;
    if (!q || !Array.isArray(menus)) return [];
    var hits = [];
    function walk(items, trail) {
        if (!Array.isArray(items)) return;
        for (var i = 0; i < items.length; i++) {
            var it = items[i];
            if (!it || it.kind === "sep" || it.type === "separator") continue;
            var lbl = cleanMnemonic(it.label || "");
            var kids = it.children;
            if (Array.isArray(kids) && kids.length > 0) {
                walk(kids, lbl ? trail.concat([lbl]) : trail);
                continue;
            }
            if (!lbl || it.disabled === true || it.enabled === false) continue;
            var low = lbl.toLowerCase();
            var pathStr = trail.join(" \u203a ");
            var hay = (low + " " + pathStr.toLowerCase());
            var idx = low.indexOf(q);
            var hidx = hay.indexOf(q);
            if (idx < 0 && hidx < 0) continue;
            var score = idx === 0 ? 3 : (idx > 0 ? 2 : 1);
            hits.push({
                label: lbl,
                path: pathStr,
                shortcut: formatShortcut(it.shortcut || ""),
                score: score,
                item: it
            });
        }
    }
    for (var m = 0; m < menus.length; m++) {
        var menu = menus[m];
        if (!menu) continue;
        var title = cleanMnemonic(menu.label || menu.title || "");
        walk(menu.items || menu.children || [], title ? [title] : []);
    }
    hits.sort(function (a, b) {
        if (b.score !== a.score) return b.score - a.score;
        return a.label.length - b.label.length;
    });
    return hits.slice(0, max);
}

function fmtShortClock(ms) {
    var total = Math.max(0, Math.ceil((ms || 0) / 1000));
    var h = Math.floor(total / 3600);
    var m = Math.floor((total % 3600) / 60);
    var s = total % 60;
    var mm = (m < 10 && h > 0 ? "0" : "") + m;
    var ss = (s < 10 ? "0" : "") + s;
    return h > 0 ? (h + ":" + mm + ":" + ss) : (mm + ":" + ss);
}

function buildLiveActivities(opts) {
    if (!opts) return [];
    var tr = opts.tr || function (t) { return t; };
    var out = [];
    if (opts.recording) {
        var rs = Math.max(0, Math.floor(opts.recSecs || 0));
        var rm = Math.floor(rs / 60), rrem = rs % 60;
        out.push({
            id: "recording",
            kind: "record",
            text: rm + ":" + (rrem < 10 ? "0" : "") + rrem,
            color: "#FF453A",
            pulse: true,
            action: "stopRecording"
        });
    }
    if (opts.transcribing) {
        out.push({
            id: "transcribe",
            kind: "wave",
            text: fmtShortClock((opts.transcribeSecs || 0) * 1000),
            color: opts.transcribeSource === "system" ? "#0A84FF" : "#FF453A",
            pulse: true,
            action: "transcribeOpen",
            stopAction: "transcribeStop"
        });
    } else if (opts.transcribeBusy) {
        out.push({
            id: "transcribe",
            kind: "wave",
            text: opts.transcribeBusyText || tr("Transcribing\u2026"),
            color: "#5E5CE6",
            pulse: true,
            action: "transcribeOpen"
        });
    } else if (opts.transcribeIdle) {
        out.push({
            id: "transcribe",
            kind: "wave",
            text: tr("Transcribe"),
            color: "#5E5CE6",
            pulse: false,
            action: "transcribeOpen"
        });
    }
    if (opts.ringing) {
        out.push({
            id: "ringing",
            kind: "bell",
            text: String(opts.ringing.label || (opts.ringing.kind === "timer" ? tr("Timer") : tr("Alarm"))),
            color: "#FF9F0A",
            pulse: true,
            action: "stopRing"
        });
    } else if (opts.timerState === "running" || opts.timerState === "paused") {
        out.push({
            id: "timer",
            kind: "clock",
            text: fmtShortClock(opts.timerLeftMs),
            color: opts.timerState === "running" ? "#FF9F0A" : "#8E8E93",
            pulse: opts.timerState === "running",
            action: "timer"
        });
    }
    if (opts.stopwatchRunning && !opts.clockWinVisible) {
        out.push({
            id: "stopwatch",
            kind: "clock",
            text: fmtShortClock(opts.stopwatchMs),
            color: "#0A84FF",
            pulse: false,
            action: "stopwatch"
        });
    }
    if (opts.discordInCall) {
        out.push({
            id: "discord",
            kind: "mic",
            text: opts.discordDeaf ? tr("Deaf") : (opts.discordMuted ? tr("Muted") : tr("Call")),
            color: (opts.discordMuted || opts.discordDeaf) ? "#FF453A" : "#30D158",
            pulse: !opts.discordMuted && !opts.discordDeaf,
            action: "discord"
        });
    }
    return out;
}

// Hyprland encodes a client's fullscreen state as a bitmask: 1 = maximized, 2 = fullscreen, 3 = both. Only bit 2 is a
// real fullscreen; `> 0` would also count a maximized window (the same bug fixed in WindowMgmt/WindowDecor).
function isFullscreenState(v) { return v === true || ((Number(v) || 0) & 2) !== 0; }

function computeScreenCoverage(monitors, clients) {
    var covered = {}, fullscreen = {};
    if (!Array.isArray(monitors) || !Array.isArray(clients)) return { covered: covered, fullscreen: fullscreen };
    for (var i = 0; i < monitors.length; i++) {
        var m = monitors[i];
        if (!m || !m.name) continue;
        var ws = m.activeWorkspace ? m.activeWorkspace.id : -999;
        var special = m.specialWorkspace ? m.specialWorkspace.name : "";     // an open one lies above ws; by name: newer Hyprland sends no id for it
        var scale = m.scale || 1;
        var mw = (m.width || 0) / scale;
        var mh = (m.height || 0) / scale;
        var area = 0, full = false;
        for (var j = 0; j < clients.length; j++) {
            var c = clients[j];
            if (!c || !c.mapped || c.hidden || c.monitor !== m.id || !c.workspace || (c.workspace.id !== ws && !(special && c.workspace.name === special))) continue;
            if (isFullscreenState(c.fullscreen)) { full = true; break; }
            if (!c.floating && c.size && c.workspace.id === ws) area += Math.min(c.size[0], mw) * Math.min(c.size[1], mh);
        }
        covered[m.name] = full || (mw > 0 && mh > 0 && area >= mw * mh * 0.86);
        fullscreen[m.name] = full;
    }
    return { covered: covered, fullscreen: fullscreen };
}

// Game Mode (automatic): the focused window is fullscreen and its class (or initial class) looks like a game.
// `w` is Hyprland's window JSON (`hyprctl -j activewindow`, or that window's lastIpcObject); {} when nothing is focused.
function isFullscreenGame(w, classRe) {
    w = w || {};
    var cls = (w["class"] || w.initialClass || "");
    return isFullscreenState(w.fullscreen) && classRe.test(cls);
}

// The focused window's JSON from Quickshell's Hyprland IPC. activeAddr is the data of the last activewindowv2 event
// ("" = nothing focused, null = none seen yet). {} when nothing is focused; null when the IPC data cannot answer
// (no focus event yet, or the window has no IPC object): the caller then asks hyprctl.
function ipcActiveWindow(toplevels, activeAddr) {
    if (activeAddr === null || activeAddr === undefined) return null;
    var want = String(activeAddr).replace(/^0x/i, "").trim().toLowerCase();
    if (want === "") return {};
    for (var i = 0; i < (toplevels || []).length; i++) {
        var o = toplevels[i] ? toplevels[i].lastIpcObject : null;
        if (o && String(o.address || "").replace(/^0x/i, "").trim().toLowerCase() === want) return o;
    }
    return null;
}

// Battery popover, "Apps Using Significant Energy": `text` is two snapshots of /proc/<pid>/stat taken 1 s apart and separated by a
// line "---". CPU time (utime + stime, in 1/100 s ticks) used in that second, summed per command name; kernel threads (pid 2 and
// its children) are skipped. Returns at most `max` names using more than `minPct` % of one core, the busiest first.
function energyHogs(text, minPct, max) {
    function snap(part) {
        var m = {}, lines = String(part || "").split("\n");
        for (var i = 0; i < lines.length; i++) {
            var l = lines[i], o = l.indexOf(" ("), c = l.lastIndexOf(") ");
            if (o < 0 || c < o) continue;
            var f = l.substring(c + 2).trim().split(/\s+/);
            if (f.length < 13) continue;
            var pid = l.substring(0, o).trim();
            if (pid === "2" || f[1] === "2") continue;
            m[pid] = { name: l.substring(o + 2, c), ticks: (parseInt(f[11], 10) || 0) + (parseInt(f[12], 10) || 0) };
        }
        return m;
    }
    var parts = String(text || "").split("\n---\n");
    if (parts.length < 2) return [];
    var a = snap(parts[0]), b = snap(parts[1]), byName = {};
    for (var pid in b) {
        if (!a[pid] || a[pid].name !== b[pid].name) continue;
        var d = b[pid].ticks - a[pid].ticks;
        if (d > 0) byName[b[pid].name] = (byName[b[pid].name] || 0) + d;
    }
    var out = [];
    for (var n in byName) if (byName[n] > minPct) out.push({ name: n, cpu: byName[n] });
    out.sort(function (x, y) { return y.cpu - x.cpu || (x.name < y.name ? -1 : 1); });
    return out.slice(0, max);
}

// Hierarchical Escape resolution for Menu Bar popovers (Control Center search/edit/subpage,
// Wi-Fi password prompt, app menu sub-stacks, tray sub-stacks, and finally closing the popover).
function popEscapeAction(st) {
    var s = st || {};
    if ((s.pop === "wifi" || (s.pop === "cc" && s.ccPage === "wifi")) && s.wifiPrompt) return "closeWifiPrompt";
    if (s.pop === "cc") {
        if (s.ccEdit && s.ccQuery) return "clearCcQuery";
        if (s.ccEdit) return "exitCcEdit";
        if (s.ccPage) return "exitCcPage";
    }
    if (s.isMenu && (s.menuSubDepth || 0) > 0) return "popMenuSub";
    if (s.pop === "tray" && (s.trayDepth || 0) > 0) return "popTraySub";
    return "closePop";
}

// Small most-recently-used cache as an array of { key, ... } entries, oldest first (the auto-contrast tone cache
// grew by one entry per popup position forever). lruGet moves a hit to the end; lruPut replaces the key's entry and drops
// the oldest entries beyond max.
function lruGet(list, key) {
    for (var i = 0; i < (list ? list.length : 0); i++) {
        if (list[i].key !== key) continue;
        var e = list[i];
        list.splice(i, 1);
        list.push(e);
        return e;
    }
    return null;
}
function lruPut(list, entry, max) {
    var out = (list || []).filter(function (e) { return e.key !== entry.key; });
    out.push(entry);
    return out.length > max ? out.slice(out.length - max) : out;
}

// The device outputs (sinks that are not streams). Their name and type are known before a node is bound, its properties
// (api.bluez5.profile, device.bus) only after. The Bluetooth auto-switch reads those of every output, so the outputs stay
// bound while the stream-heavy full node list is not (Game Mode left a new headset unbound).
function deviceSinks(nodes) {
    return (nodes || []).filter(function (n) { return n && n.isSink && !n.isStream; });
}

// ── Media island (now-playing pill) ──

// playerctld mirrors another player on the bus: listed only when it is alone
function mediaPlayers(players) {
    var own = (players || []).filter(function (p) { return p && !/\.playerctld$/.test(String(p.dbusName || "")); });
    return own.length > 0 ? own : (players || []);
}

// The player to show: the picked one until another player starts, else the first playing one, else a paused one, first of all
// the one that was shown before. pick = { name, playing }: the chosen bus name and the players that were already playing at
// that moment. last = { name }: kept up to date here.
function pickPlayer(players, pick, pausedState, last) {
    var playing = null, paused = null, chosen = null, started = false, ps = players || [];
    for (var i = 0; i < ps.length; i++) {
        var p = ps[i], name = String(p.dbusName || ""), on = !!p.isPlaying, half = p.playbackState === pausedState;
        if (on && !playing) playing = p;
        if (half && (!paused || name === last.name)) paused = p;
        if (pick && name === pick.name) { if (on || half) chosen = p; }
        else if (pick && on && pick.playing.indexOf(name) < 0) started = true;
    }
    if (pick) {
        var still = [];
        for (var j = 0; j < ps.length; j++) {
            var n = String(ps[j].dbusName || "");
            if (ps[j].isPlaying && pick.playing.indexOf(n) >= 0) still.push(n);
        }
        pick.playing = still;
    }
    if (pick && (!chosen || started)) pick.name = "";     // overtaken for good: it must not come back later
    var shown = pick && pick.name ? chosen : playing || paused || ps[0] || null;
    if (shown) last.name = String(shown.dbusName || "");
    return shown;
}
function playerPickFor(players, name) {
    return { name: name, playing: (players || []).filter(function (p) { return p.isPlaying; }).map(function (p) { return String(p.dbusName || ""); }) };
}

// Where the island and the workspaces go, in bar pixels. The island sits in the middle and the workspaces directly left of
// it. left / right = where the app menus end and the status items start; s = widget scale. w = 0: no room for the island.
function islandLayout(barW, left, right, wsW, s) {
    var gap = 10 * s, lead = left + gap + (wsW > 0 ? wsW + gap : 0), end = right - gap;
    var w = Math.min(300 * s, end - lead);
    if (w < 190 * s) return { w: 0, x: barW / 2, wsShift: 0 };
    var x = Math.round(Math.max(lead, Math.min(end - w, (barW - w) / 2)));
    return { w: w, x: x, wsShift: wsW > 0 ? Math.round(x - gap - wsW / 2 - barW / 2) : 0 };
}

// "3:07" / "1:02:09"
function mediaTime(sec) {
    var n = Math.max(0, Math.floor(Number(sec) || 0)), h = Math.floor(n / 3600), m = Math.floor(n / 60) % 60, two = function (v) { return (v < 10 ? "0" : "") + v; };
    return h > 0 ? h + ":" + two(m) + ":" + two(n % 60) : m + ":" + two(n % 60);
}
// Seconds of the track, 0 when unknown (live streams report 0 or a huge number)
function mediaLength(sec) {
    var n = Number(sec);
    return n > 0 && n < 360000 ? n : 0;
}

// Quick playlists: links for players without org.mpris.MediaPlayer2.Playlists (every browser)
var DEFAULT_QUICK_PLAYLISTS = [
    { name: "Liked Music", url: "https://music.youtube.com/playlist?list=LM" },
    { name: "Your Library", url: "https://music.youtube.com/library/playlists" }
];
// Only web addresses are ever handed to xdg-open ("" = not usable)
function webUrl(text) {
    var u = String(text || "").trim();
    if (u !== "" && u.indexOf("://") < 0) u = "https://" + u;
    return /^https?:\/\/[^\s\/]+\S*$/i.test(u) ? u : "";
}
function normalizeQuickPlaylists(list) {
    if (!Array.isArray(list)) return DEFAULT_QUICK_PLAYLISTS.slice();
    return list.map(function (e) { return { name: String(e && e.name || "").trim(), url: webUrl(e && e.url) }; })
               .filter(function (e) { return e.url !== ""; });
}

// Reply of org.mpris.MediaPlayer2.Playlists.GetPlaylists as `busctl --json=short` prints it: [{ id, name }]
function parsePlaylists(text) {
    try {
        var rows = JSON.parse(text).data[0];
        return rows.map(function (r) { return { id: String(r[0]), name: String(r[1]) }; })
                   .filter(function (r) { return /^\/[A-Za-z0-9_\/]+$/.test(r.id) && r.name !== ""; });
    } catch (e) { return []; }
}

// Where the pointer on the bar is heading: feeds one position (x px, t ms) into `aim` (one object per bar, reused, so a move
// allocates nothing) and returns the x it will come to rest at, or -1 while that is open. A hand brakes on its target; a pointer
// that crosses the bar at a steady or rising speed is only passing. aim = { x, t, v, peak }, t = 0: no position yet.
function aimStep(aim, x, t) {
    var dt = t - aim.t;
    if (aim.t > 0 && dt < 6) return -1;                 // several events per frame: the next one covers them
    if (aim.t === 0 || dt > 100) {                      // just arrived, or moving again after a rest
        aim.x = x; aim.t = t; aim.v = 0; aim.peak = 0;
        return -1;
    }
    var v = (x - aim.x) / dt;
    if (v * aim.v < 0) aim.peak = 0;                    // turned round: the braking so far was not for a target
    aim.v = v; aim.x = x; aim.t = t;
    var speed = Math.abs(v);
    aim.peak = Math.max(aim.peak, speed);
    if (aim.peak < 0.2 || speed > 0.5 || speed > aim.peak * 0.5) return -1;     // below 0.2 px/ms whole pixels look like braking
    return x + v * 30;                                  // about what is left of the way at this speed
}
