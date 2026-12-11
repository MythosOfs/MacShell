.pragma library

var DEFAULT_RIGHT_ORDER = [
    "tray", "liveActivity", "focus", "bluetooth", "volume", "keyboard",
    "cpuRam", "battery", "notifications", "wifi", "search", "controlCenter", "clock"
];

function normalizeRightOrder(raw) {
    var out = [], seen = {}, i, id;
    if (Array.isArray(raw)) {
        for (i = 0; i < raw.length; i++) {
            id = String(raw[i] || "");
            if (DEFAULT_RIGHT_ORDER.indexOf(id) >= 0 && !seen[id]) {
                seen[id] = true;
                out.push(id);
            }
        }
    }
    for (i = 0; i < DEFAULT_RIGHT_ORDER.length; i++) {
        id = DEFAULT_RIGHT_ORDER[i];
        if (!seen[id]) out.push(id);
    }
    return out;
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
        liveActivity: { kind: "prop", prop: "liveActivities" },
        bluetooth: { kind: "barWidget", id: "bluetooth" },
        volume: { kind: "barWidget", id: "volume" },
        keyboard: { kind: "barWidget", id: "keyboard" },
        cpuRam: { kind: "barWidget", id: "cpuRam" },
        notifications: { kind: "barWidget", id: "notifications" },
        wifi: { kind: "barWidget", id: "wifi" },
        search: { kind: "prop", prop: "showSearch" },
        controlCenter: { kind: "barWidget", id: "controlCenter" },
        clock: { kind: "barWidget", id: "clock" }
    };
    return map[id] || null;
}

function shouldAutoHideBar(mode, isFullscreen) {
    if (mode === "always") return true;
    if (mode === "fullscreen") return !!isFullscreen;
    return false;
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
    var lines = text.split("\n");
    var ethernet = false, ssid = "", strength = 0, ip = "";
    var type = "", firstWifi = false, seenWifi = false, networks = false;
    for (var line of lines) {
        if (line === "NETWORKS") networks = true;
        else if (networks && line.indexOf("*:") === 0) {
            var fields = splitNm(line);
            ssid = fields[1];
            strength = parseInt(fields[2]) || 0;
            break;
        } else if (line.indexOf("GENERAL.TYPE:") === 0) {
            type = line.slice(13);
            firstWifi = type === "wifi" && !seenWifi;
            if (firstWifi) seenWifi = true;
        } else if (type === "ethernet" && line === "GENERAL.STATE:100 (connected)") ethernet = true;
        else if (firstWifi && line.indexOf("IP4.ADDRESS[1]:") === 0) ip = line.slice(15).split("/")[0];
    }
    return {
        wifiOn: lines[0] === "enabled",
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
    if (opts.ringing) {
        out.push({
            id: "ringing",
            kind: "bell",
            text: String(opts.ringing.label || (opts.ringing.kind === "timer" ? "Timer" : "Alarm")),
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
            text: opts.discordDeaf ? "Deaf" : (opts.discordMuted ? "Muted" : "Call"),
            color: (opts.discordMuted || opts.discordDeaf) ? "#FF453A" : "#30D158",
            pulse: !opts.discordMuted && !opts.discordDeaf,
            action: "discord"
        });
    }
    return out;
}

function computeScreenCoverage(monitors, clients) {
    var covered = {}, fullscreen = {};
    if (!Array.isArray(monitors) || !Array.isArray(clients)) return { covered: covered, fullscreen: fullscreen };
    for (var i = 0; i < monitors.length; i++) {
        var m = monitors[i];
        if (!m || !m.name) continue;
        var ws = m.activeWorkspace ? m.activeWorkspace.id : -999;
        var scale = m.scale || 1;
        var mw = (m.width || 0) / scale;
        var mh = (m.height || 0) / scale;
        var area = 0, full = false;
        for (var j = 0; j < clients.length; j++) {
            var c = clients[j];
            if (!c || !c.mapped || c.hidden || c.monitor !== m.id || !c.workspace || c.workspace.id !== ws) continue;
            if (c.fullscreen > 0 || c.fullscreen === true) { full = true; break; }
            if (!c.floating && c.size) area += Math.min(c.size[0], mw) * Math.min(c.size[1], mh);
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
    return (w.fullscreen > 0 || w.fullscreen === true) && classRe.test(cls);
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
