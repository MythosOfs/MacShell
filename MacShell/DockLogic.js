.pragma library

function normalizePosition(pos) {
    var p = String(pos || "bottom").toLowerCase();
    return (p === "left" || p === "right") ? p : "bottom";
}

// The window classes (lower case) a launched desktop entry is expected to open with. A Steam shortcut's window is
// "steam_app_<id>", never the entry's own id or StartupWMClass.
function launchClasses(entry) {
    var cmd = entry && entry.command ? Array.prototype.slice.call(entry.command) : [];
    for (var i = 0; i < cmd.length; i++) {
        var m = /^steam:\/\/rungameid\/(\d+)/.exec(String(cmd[i]));
        if (!m && cmd[i] === "-applaunch") m = /^(\d+)$/.exec(String(cmd[i + 1]));
        if (m) return ["steam_app_" + m[1]];
    }
    var c = String((entry && entry.startupClass) || "").toLowerCase();
    return c ? [c] : [];
}

function isVerticalPosition(pos) {
    var p = normalizePosition(pos);
    return p === "left" || p === "right";
}

function expandHome(path, home) {
    var s = String(path || "").trim();
    if (!s) return "";
    if (s === "~") return home || "";
    if (s.indexOf("~/") === 0) return (home || "") + s.substring(1);
    return s;
}

function folderBaseName(path) {
    var clean = String(path || "").replace(/\/+$/, "");
    if (!clean) return "/";
    var ix = clean.lastIndexOf("/");
    return ix >= 0 ? clean.substring(ix + 1) : clean;
}

function normalizeFolders(raw, home) {
    if (!Array.isArray(raw)) return [];
    var out = [], seen = {};
    for (var i = 0; i < raw.length; i++) {
        var r = raw[i];
        var p = typeof r === "string" ? r : (r && typeof r.path === "string" ? r.path : "");
        p = expandHome(p, home);
        if (!p || seen[p]) continue;
        seen[p] = true;
        var view = (r && typeof r.view === "string" && ["fan", "grid", "list"].indexOf(r.view) >= 0) ? r.view : "fan";
        var label = (r && typeof r.name === "string" && r.name.trim()) ? r.name.trim() : folderBaseName(p);
        out.push({ path: p, name: label, view: view });
    }
    return out;
}

function updateRecentApps(prevRecent, closedKeys, pinnedSet, runningSet, maxCount) {
    var parsed = parseInt(maxCount, 10);
    var limit = Math.max(0, Math.min(10, isFinite(parsed) ? parsed : 3));
    var out = [], seen = {};
    var add = function (k) {
        var key = String(k || "").trim().toLowerCase();
        if (!key || key.indexOf("__") === 0 || seen[key]) return;
        if (pinnedSet && pinnedSet[key]) return;
        if (runningSet && runningSet[key]) return;
        seen[key] = true;
        out.push(key);
    };
    if (Array.isArray(closedKeys)) {
        for (var i = 0; i < closedKeys.length; i++) add(closedKeys[i]);
    }
    if (Array.isArray(prevRecent)) {
        for (var j = 0; j < prevRecent.length; j++) add(prevRecent[j]);
    }
    return out.slice(0, limit);
}

function badgeNameMatch(candidate, key) {
    if (candidate === key) return true;
    // only whole-word prefixes/continuations count, never substrings ("obs" in Obsidian, "mail" in
    // "Thunderbird Mail"), and a partial name must be at least 4 characters long.
    if (candidate.length < 4 || key.length < 4) return false;
    var sep = /[^a-z0-9\u00c0-\u024f]/;
    if (key.indexOf(candidate) === 0 && (key.length === candidate.length || sep.test(key.charAt(candidate.length)))) return true;
    if (candidate.indexOf(key) === 0 && (candidate.length === key.length || sep.test(candidate.charAt(key.length)))) return true;
    return false;
}

function badgeCountFor(item, notifCounts, overrides) {
    if (!item || item.kind !== "app" || item.special) return 0;
    var candidates = [];
    if (item.key) candidates.push(String(item.key).toLowerCase());
    if (item.appId) candidates.push(String(item.appId).toLowerCase());
    if (item.name) candidates.push(String(item.name).toLowerCase());
    var maxExact = 0, maxPartial = 0;
    function checkMap(map) {
        if (!map || typeof map !== "object") return;
        for (var k in map) {
            var val = parseInt(map[k], 10) || 0;
            if (val <= 0) continue;
            var lk = String(k).toLowerCase().trim();
            if (!lk) continue;
            for (var i = 0; i < candidates.length; i++) {
                var c = candidates[i];
                if (!c) continue;
                if (c === lk) {
                    if (val > maxExact) maxExact = val;
                    break;
                }
                if (badgeNameMatch(c, lk)) {
                    if (val > maxPartial) maxPartial = val;
                }
            }
        }
    }
    checkMap(overrides);
    checkMap(notifCounts);
    return maxExact > 0 ? maxExact : maxPartial;
}

function formatBadgeText(count) {
    var n = parseInt(count, 10) || 0;
    if (n <= 0) return "";
    return n > 99 ? "99+" : String(n);
}

function fanItemTransform(index, total) {
    var i = Math.max(0, index);
    var n = Math.max(1, total);
    var t = n > 1 ? i / (n - 1) : 0;
    return {
        offsetX: Math.round(-Math.pow(t, 1.35) * 26),
        offsetY: Math.round(-(i + 1) * 56),
        rotation: -(1.5 + t * 11.5)
    };
}

function normalizeLocalPaths(paths) {
    var cleanPaths = [];
    if (Array.isArray(paths)) {
        for (var i = 0; i < paths.length; i++) {
            var p = String(paths[i] || "").trim();
            if (p.indexOf("file://") === 0) {
                p = p.substring(7);
                if (p.indexOf("localhost/") === 0) p = p.substring(9);
                try { p = decodeURIComponent(p); } catch (e) {}
            }
            if (p) cleanPaths.push(p);
        }
    }
    return cleanPaths;
}

// command: the entry's Exec as an argv (Quickshell's DesktopEntry.command, quoting already resolved). It runs as it is,
// never through a shell: a file field code (%f %F %u %U) is replaced by the paths, other field codes are dropped, and
// without a file code the paths are appended.
// %F/%U take the whole list in one invocation. %f/%u are single-file codes: one invocation per path.
// buildOpenFilesInvocations returns every invocation (the Dock runs them all); buildOpenFilesArgs stays backward
// compatible: a flat string[], the first invocation only.
function buildOneOpenInvocation(command, paths, singlePath) {
    var out = [], placed = false;
    if (Array.isArray(command)) {
        for (var j = 0; j < command.length; j++) {
            var a = String(command[j]);
            if (a === "%f" || a === "%u") {
                out.push(singlePath);
                placed = true;
            } else if (a === "%F" || a === "%U") {
                if (!placed) out = out.concat(paths);
                placed = true;
            } else if (!/^%[dDnNickvm]$/.test(a)) {
                out.push(a);
            }
        }
    }
    if (out.length === 0) return ["xdg-open", paths[0]];
    return placed ? out : out.concat(paths);
}

function buildOpenFilesInvocations(command, paths) {
    var cleanPaths = normalizeLocalPaths(paths);
    if (cleanPaths.length === 0) return [];
    var single = false;
    if (Array.isArray(command)) {
        for (var i = 0; i < command.length; i++) {
            var a = String(command[i]);
            if (a === "%f" || a === "%u") { single = true; break; }
        }
    }
    if (!single) return [buildOneOpenInvocation(command, cleanPaths, "")];
    var plan = [];
    for (var p = 0; p < cleanPaths.length; p++) {
        plan.push(buildOneOpenInvocation(command, [cleanPaths[p]], cleanPaths[p]));
    }
    return plan;
}

function buildOpenFilesArgs(command, paths) {
    var cleanPaths = normalizeLocalPaths(paths);
    if (cleanPaths.length === 0) return null;
    var plan = buildOpenFilesInvocations(command, cleanPaths);
    if (plan.length === 0) return null;
    return plan[0];
}

function parseFolderListing(stdoutText, folderPath) {
    var raw = String(stdoutText || "");
    var out = [], lines = raw.indexOf("\u0000") >= 0 ? raw.split("\u0000") : raw.split("\n");
    var base = String(folderPath || "").replace(/\/+$/, "");
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i];
        if (!line) continue;
        var parts = line.split("\t");
        if (parts.length < 3) continue;
        var mtime = Number(parts[0]) || 0;
        var kind = parts[1]; // "d" or "f"
        var name = parts.slice(2).join("\t");
        if (!name || name.charAt(0) === ".") continue;
        var ext = "";
        var dot = name.lastIndexOf(".");
        if (kind !== "d" && dot > 0) ext = name.substring(dot + 1).toLowerCase();
        var isImg = ["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg"].indexOf(ext) >= 0;
        out.push({
            name: name,
            path: base + "/" + name,
            isDir: kind === "d",
            isImage: isImg,
            ext: ext,
            mtime: mtime
        });
    }
    return out;
}

// Monitors + windows from Quickshell's own Hyprland IPC: lastIpcObject holds the same JSON `hyprctl -j monitors` / `clients`
// prints (as of the last refreshMonitors / refreshToplevels answer). null while that data is not usable, the same test as
// shell.qml's ipcOk (no monitor known yet, or windows listed but none answered yet): the caller then asks hyprctl instead.
// A window without an IPC object is one `hyprctl -j clients` does not list either (announced by an event, not mapped yet).
function hyprSnapshot(hypr) {
    var ms, ts, i, o, mo = [], cl = [];
    try { ms = hypr.monitors.values; ts = hypr.toplevels.values; } catch (err) { return null; }
    for (i = 0; i < ms.length; i++) { o = ms[i].lastIpcObject; if (o && o.name !== undefined) mo.push(o); }
    for (i = 0; i < ts.length; i++) { o = ts[i].lastIpcObject; if (o && o.address !== undefined) cl.push(o); }
    if (mo.length === 0 || (ts.length > 0 && cl.length === 0)) return null;
    return { monitors: mo, clients: cl };
}

// Smart hide: monitor name → true while a mapped, visible window sits on its active (or open special) workspace: a tiled one
// always, a floating one only when dockRects (optional: monitor name → {x, y, w, h}, the Dock zone in monitor-local logical
// pixels) is given and the window's rectangle (`at`/`size`, global layout pixels) reaches into that zone plus DOCK_ZONE_PAD.
var DOCK_ZONE_PAD = 8;
function floatingOverDock(cl, mon, r) {
    if (!r || !Array.isArray(cl.at) || !Array.isArray(cl.size)) return false;
    var zx = (Number(mon.x) || 0) + r.x - DOCK_ZONE_PAD, zy = (Number(mon.y) || 0) + r.y - DOCK_ZONE_PAD;
    var zw = r.w + 2 * DOCK_ZONE_PAD, zh = r.h + 2 * DOCK_ZONE_PAD;
    return cl.at[0] < zx + zw && cl.at[0] + cl.size[0] > zx && cl.at[1] < zy + zh && cl.at[1] + cl.size[1] > zy;
}
function computeBusyMonitors(monitors, clients, dockRects) {
    if (!Array.isArray(monitors)) monitors = [];
    if (!Array.isArray(clients)) clients = [];
    var busy = {};
    for (var m = 0; m < monitors.length; m++) {
        var mon = monitors[m];
        if (!mon || mon.id === undefined || !mon.name) continue;
        var ids = [mon.activeWorkspace && mon.activeWorkspace.id !== undefined ? mon.activeWorkspace.id : -999];
        if (mon.specialWorkspace && mon.specialWorkspace.id !== undefined && mon.specialWorkspace.id !== 0) ids.push(mon.specialWorkspace.id);
        var rect = dockRects ? dockRects[mon.name] : null;
        for (var c = 0; c < clients.length; c++) {
            var cl = clients[c];
            if (!cl || !cl.mapped || cl.hidden) continue;
            if (cl.floating && !floatingOverDock(cl, mon, rect)) continue;
            if (cl.monitor !== mon.id) continue;
            if (!cl.workspace || cl.workspace.id === undefined) continue;
            if (ids.indexOf(cl.workspace.id) >= 0) { busy[mon.name] = true; break; }
        }
    }
    return busy;
}

// Each screen's Dock registers its `ui` item in a name → probe map. A probe whose QML object was destroyed without being
// unregistered (a screen vanished on hotplug / output loss, so the window's modelData was already null when it tried to
// remove itself) stays in the map as an empty wrapper: its functions read as undefined and stringifying it throws.
function probeAlive(u) {
    try { return !!u && typeof u.dockZone === "function"; } catch (err) { return false; }
}
// The Dock zone of every live probe (monitor name → rect) and the names of the dead ones. One bad probe must never abort
// the rest: a single throw used to freeze smart hide's busy map for every monitor until the shell restarted.
function collectDockZones(probes) {
    var rects = {}, dead = [];
    for (var nm in probes) {
        var u = probes[nm];
        if (!probeAlive(u)) { dead.push(nm); continue; }
        try { var r = u.dockZone(); if (r) rects[nm] = r; } catch (err) { }
    }
    return { rects: rects, dead: dead };
}
// A fresh copy of the probe map without `gone` (by identity, not by screen name: the screen may already be gone) and
// without dead probes. Always a new object, so bindings over the map re-evaluate.
function dropProbes(probes, gone) {
    var m = {};
    for (var k in probes) {
        var u = probes[k];
        if ((gone && u === gone) || !probeAlive(u)) continue;
        m[k] = u;
    }
    return m;
}

// Auto-hide reconciliation. Wayland does not guarantee a pointer leave event (a popup grabs the pointer, the layer's input
// region shrinks, the pointer jumps to another monitor), and a HoverHandler that missed it stays hovered forever: the Dock
// then never tucks. The shell re-checks the REAL cursor position while something is held open, so it can heal that state.
// `hyprctl cursorpos` prints "x, y" in global layout coordinates.
function parseCursorPos(text) {
    var m = String(text || "").match(/(-?\d+)\s*,\s*(-?\d+)/);
    return m ? { x: parseInt(m[1], 10), y: parseInt(m[2], 10) } : null;
}
function pointInRect(px, py, r, pad) {
    if (!r || r.w === undefined || r.h === undefined) return false;
    var p = Number(pad) || 0;
    return px >= r.x - p && px <= r.x + r.w + p && py >= r.y - p && py <= r.y + r.h + p;
}
// The Dock surface offset inside its monitor (logical px). A bottom Dock spans the width; a vertical Dock sits below the
// menu bar margin. A right Dock also starts at mon.width - surfaceW, not at the monitor's left edge.
function dockSurfaceOffset(mon, surfaceW, surfaceH, position, marginTop) {
    var m = mon || { x: 0, y: 0, width: 0, height: 0 };
    var w = Number(surfaceW) || 0, h = Number(surfaceH) || 0;
    var top = Number(marginTop) || 0;
    var pos = normalizePosition(position);
    if (pos === "left") return { x: 0, y: top };
    if (pos === "right") return { x: (Number(m.width) || 0) - w, y: top };
    return { x: 0, y: (Number(m.height) || 0) - h };
}
// Convert a monitor-local point (desktop drags, drops, fly-to-Trash targets) into this Dock surface's local coordinates
// and back. Vertical Docks start below the bar (marginTop); a right Dock is offset horizontally by its surface width.
function monitorToSurface(mon, sx, sy, surfaceW, surfaceH, position, marginTop) {
    var o = dockSurfaceOffset(mon, surfaceW, surfaceH, position, marginTop);
    return { x: Number(sx) - o.x, y: Number(sy) - o.y };
}
function surfaceToMonitor(mon, px, py, surfaceW, surfaceH, position, marginTop) {
    var o = dockSurfaceOffset(mon, surfaceW, surfaceH, position, marginTop);
    return { x: Number(px) + o.x, y: Number(py) + o.y };
}
// The Dock surface in global layout pixels, from the monitor it is on and its current surface size. The PanelWindow is
// anchored left+right+bottom for a bottom Dock, and right+top+bottom (or left+top+bottom) for a vertical one, so the rect
// differs per position: a right Dock's left edge is mon.x + mon.width - surfaceW, not mon.x.
function dockSurfaceRect(mon, surfaceW, surfaceH, position, marginTop) {
    var m = mon || { x: 0, y: 0, width: 0, height: 0 };
    var w = Number(surfaceW) || 0, h = Number(surfaceH) || 0;
    var o = dockSurfaceOffset(m, w, h, position, marginTop);
    return { x: (Number(m.x) || 0) + o.x, y: (Number(m.y) || 0) + o.y, w: w, h: h };
}
// The visible bar band (the glass strip carrying the icons), in global layout pixels: the only area the pointer must be in
// to keep a hover-revealed Dock open. The PanelWindow surface also reserves magnification headroom above the bar; a pointer
// resting in that empty headroom (e.g. at the very top edge of the expanded surface) must NOT pin the Dock open forever.
// `reach` extends the band into the magnification zone (a magnified icon sticks out of the bar) without reaching the empty
// top of the surface: iconSize * (effMag - 1) + 12, the same margin the Dock's `activeTop` uses.
// `barW`/`barH` are the scaled bar size in logical px, `margin` is the gap between the bar and the screen edge.
function dockBarRect(mon, barW, barH, position, marginTop, margin, reach) {
    var m = mon || { x: 0, y: 0, width: 0, height: 0 };
    var w = Number(barW) || 0, h = Number(barH) || 0, gap = Number(margin) || 0;
    var top = Number(marginTop) || 0, grow = Math.max(0, Number(reach) || 0);
    var pos = normalizePosition(position);
    if (pos === "left") return { x: m.x, y: m.y + top + (m.height - top - h) / 2, w: gap + w + grow, h: h };
    if (pos === "right") return { x: m.x + m.width - gap - w - grow, y: m.y + top + (m.height - top - h) / 2, w: gap + w + grow, h: h };
    return { x: m.x + (m.width - w) / 2, y: m.y + m.height - gap - h - grow, w: w, h: gap + h + grow };
}
// Decide whether the cursor at (cx, cy), in global layout pixels, keeps one Dock open. Pure geometry, so the exact
// per-screen behaviour can be regression-tested without a compositor:
//   - a plain hover-revealed Dock is kept open by its visible bar band (+pad) and by the active magnification zone just
//     above it (a magnified icon sticks out of the bar), but never by the empty top of the layer surface;
//   - an open popup (context menu / folder stack) may reach above the bar, so while popupOpen is true the full popup
//     surface also counts.
// state: { position, marginTop, margin, barW, barH, magReach, surfaceW, surfaceH, popupOpen, barPad }
function dockHoldsOpen(mon, cx, cy, state) {
    if (!state) return false;
    var barPad = Number(state.barPad) || 0;
    var bar = dockBarRect(mon, state.barW, state.barH, state.position, state.marginTop, state.margin, state.magReach);
    if (pointInRect(cx, cy, bar, barPad)) return true;
    if (state.popupOpen) {
        var surface = dockSurfaceRect(mon, state.surfaceW, state.surfaceH, state.position, state.marginTop);
        if (pointInRect(cx, cy, surface, 0)) return true;
    }
    return false;
}
// Only reconcile while the Dock is held open by pointer/popup state and no real interaction is in progress. A tucked Dock
// is never polled, so auto-hide costs nothing in idle.
function dockHealWanted(state) {
    if (!state) return false;
    if (state.dragging || state.tearing) return false;
    return !!(state.revealed || state.menuOpen || state.stackOpen);
}

// Which open window gets its own Dock cell next to the Trash. "Show window previews" gives every window one, except that with
// live capture off a pinned app's windows skip it (the cell would only repeat the icon). With "Minimize windows into application
// icon" off a minimized window always keeps its tile, whatever the other two settings say (macOS).
function windowCellWanted(o) {
    if (o.minimized && !o.minimizeToAppIcon) return true;
    if (!o.showThumbs) return false;
    return !!o.windowCapture || !o.pinned;
}

// Resolve which monitor name a pinned Dock should render on.
// Returns "" when unpinned (show on every monitor) or when no screens exist.
// If the pinned monitor is connected, returns it; if disconnected (hotplug / input switch),
// falls back to the focused monitor (if connected) or the first available screen without
// mutating the saved pin so the Dock returns automatically when the monitor comes back.
function resolveDockMonitor(screens, pinnedMonitor, focusedName) {
    var pin = String(pinnedMonitor || "");
    if (pin === "") return "";
    if (!screens || screens.length === 0) return "";
    for (var i = 0; i < screens.length; i++) {
        if (screens[i] && screens[i].name === pin) return pin;
    }
    var fm = String(focusedName || "");
    if (fm !== "") {
        for (var j = 0; j < screens.length; j++) {
            if (screens[j] && screens[j].name === fm) return fm;
        }
    }
    for (var k = 0; k < screens.length; k++) {
        if (screens[k] && screens[k].name) return screens[k].name;
    }
    return "";
}

// The choices of "Show Dock on" with several monitors: all displays (""), then every monitor by name, plus the pinned one
// while it is disconnected. With a single monitor there is nothing to pick by name: all displays or that monitor.
function dockMonitorChoices(screens, lostPin) {
    var names = [];
    for (var i = 0; screens && i < screens.length; i++) if (screens[i] && screens[i].name) names.push(screens[i].name);
    if (lostPin) names.push(lostPin);
    return { values: [""].concat(names), labels: ["All Displays"].concat(names.length === 1 ? ["Primary Only"] : names) };
}

function dockScreens(screens, pinnedMonitor, focusedName) {
    if (!screens || screens.length === 0) return [];
    var pin = String(pinnedMonitor || "");
    if (pin === "") {
        var all = [];
        for (var a = 0; a < screens.length; a++) if (screens[a]) all.push(screens[a]);
        return all;
    }
    var target = resolveDockMonitor(screens, pin, focusedName);
    if (target === "") return [];
    for (var i = 0; i < screens.length; i++) {
        if (screens[i] && screens[i].name === target) return [screens[i]];
    }
    return [];
}
