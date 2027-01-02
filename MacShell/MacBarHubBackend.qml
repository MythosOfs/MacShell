import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Networking
import Quickshell.Services.Pipewire
import Quickshell.Services.Notifications
import "shared/FileUrl.js" as FileUrl
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "MenuBar.js" as MenuBar
import "FocusModes.js" as FocusModes
import "TvMode.js" as TvMode
import "NotifAi.js" as NotifAiLogic

Scope {
    property var barCtx: null
    function loaderProp(ld, name) { return ld && ld.item ? ld.item[name] : undefined; }
    function loaderHeight(ld, fallback) { var it = barCtx.loaderItem(ld); return it ? it.height : fallback; }
    function repItem(rep, i) { return rep ? rep.itemAt(i) : null; }
    function ticked(tick, value) { return value; }
    // PERF-002: brings a ListModel in line with MenuBar.buildLiveActivities() keyed by id: rows that stay are updated in place
    // (setProperty on changed roles only), so a running stopwatch / timer changes one Text instead of rebuilding every pill.
    function reloadFileView(fv) { fv.reload(); return fv.text(); }
    function barShownOn(name) { return barCtx.barEnabled && !MenuBar.shouldAutoHideBar(barCtx.barAutoHide, barCtx.screenFullscreen[name] === true); }
    // The bar changed size: tiled windows move, so everything that captures the wallpaper / apps behind the bar and its popovers
    // (window geometry, the live backdrop, the screen snapshot, the measured tone behind panels) is refreshed once Hyprland has settled.
    function applyInput() {
        function b(v) { return v ? "true" : "false"; }
        Quickshell.execDetached(["hyprctl", "eval", "hl.config({ input = { repeat_rate = " + Math.round(barCtx.kbRepeatRate) + ", repeat_delay = " + Math.round(barCtx.kbRepeatDelay)
            + ", sensitivity = " + barCtx.mouseSens.toFixed(2) + ", natural_scroll = " + b(barCtx.mouseNatural)
            + ", touchpad = { natural_scroll = " + b(barCtx.tpNatural) + ", tap_to_click = " + b(barCtx.tpTap) + ", disable_while_typing = " + b(barCtx.tpDwt)
            + ", scroll_factor = " + barCtx.tpScroll.toFixed(2) + " } } })"]);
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
    function measureTone(sx, sy, sw, sh) { barCtx.measureArea(null, Qt.rect(sx, sy, sw, sh), null, true); }
    function measureAround(scr, panelRect, fresh) {
        var m = 160;
        barCtx.measureArea(scr, Qt.rect(panelRect.x - m, panelRect.y - m, panelRect.width + 2 * m, panelRect.height + 2 * m), panelRect, fresh);
    }
    function applyLockClockPreset(name) {
        var p = barCtx.lockClockPresets[name]; if (!p) return;
        barCtx.lockClockFont = p.f; barCtx.lockClockWeight = p.w; barCtx.lockClockMaterial = p.m; barCtx.lockClockIntensity = p.i; barCtx.lockClockDate = p.d;
        barCtx.lockClockStyle = name;
    }
    function barMode(id) {
        var c = MenuBar.barControl(id);
        return MenuBar.barItemMode(barCtx.barItemModes, id, !!(c && c.bar && barCtx.barWidgetEnabled(c.bar)));
    }
    function setBarMode(id, mode) {
        var c = MenuBar.barControl(id);
        if (!c) return;
        if (c.bar) setBarWidget(c.bar, mode !== "never");
        barCtx.barItemModes = MenuBar.setBarItemMode(barCtx.barItemModes, id, mode);
    }
    // what "Show When Active" means per row (#1)
    function ccPinGlyph(id) {
        for (var i = 0; i < barCtx.ccCatalog.length; i++) if (barCtx.ccCatalog[i].id === id) return barCtx.ccCatalog[i].glyph;
        return "cc";
    }
    // Settings › Menu Bar › Controls rows, labelled like their Control Center tiles
    function trayAllowed(item) { return !item || barCtx.trayBlocked.indexOf(String(item.id || "")) < 0; }
    function setTrayAllowed(id, on) {
        var next = barCtx.trayBlocked.filter(x => x !== id);
        if (!on && id !== "") next.push(id);
        barCtx.trayBlocked = next;
    }
    function resolvedBarLogoUrl() {
        var p = String(barCtx.barCustomLogoPath || "").trim();
        if (p === "") return "";
        if (p.indexOf("://") >= 0) return p;
        var home = Quickshell.env("HOME") || "";
        if (p === "~") p = home;
        else if (p.indexOf("~/") === 0) p = home + p.substring(1);
        else if (p.charAt(0) !== "/") p = home + "/" + p;
        return FileUrl.fromPath(p);
    }
    function setBarWidget(id, enabled) {
        var next = [];
        for (var i = 0; i < barCtx.barWidgets.length; i++) if (barCtx.barWidgets[i] !== id) next.push(barCtx.barWidgets[i]);
        if (enabled) next.push(id);
        barCtx.barWidgets = next;
    }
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
    function ccNoteOutside(id, on) { if (on && barCtx.settingsReady && barCtx.ccControls.indexOf(id) < 0) barCtx.ccNoteUse(id); }
    readonly property int ccCols: 4
    readonly property int ccGridStride: 4096
    function ccInternalHoles(plan) {
        var occ = {};
        for (var i = 0; i < plan.items.length; i++) {
            var it = plan.items[i];
            for (var y = it.row; y < it.row + it.h; y++)
                for (var x = it.col; x < it.col + it.w; x++) occ[y * ccGridStride + x] = true;
        }
        var holes = 0;
        for (var r = 0; r < plan.rows - 1; r++)
            for (var c = 0; c < ccCols; c++) if (!occ[r * ccGridStride + c]) holes++;
        return holes;
    }
    function ccRemove(id) {
        barCtx.ccControls = barCtx.ccControls.filter(function (x) { return x !== id; });
        var cur = barCtx.ccLayout(barCtx.ccControls, 0);
        if (ccInternalHoles(cur) === 0) { barCtx.ccPos = ccFreeze(cur); return; }
        var ids = barCtx.ccControls;
        var wide = ids.slice().sort(function (a, b) { var da = barCtx.ccDef(a), db = barCtx.ccDef(b); return db.w - da.w || db.h - da.h; });
        var tall = ids.slice().sort(function (a, b) { var da = barCtx.ccDef(a), db = barCtx.ccDef(b); return db.h - da.h || db.w - da.w; });
        var orders = [ids, wide, tall], best = null, bh = 1e9;
        for (var i = 0; i < orders.length; i++) {
            var plan = barCtx.ccLayout(orders[i], 0, []);
            var holes = ccInternalHoles(plan);
            if (holes < bh) { bh = holes; best = plan; if (!holes) break; }
        }
        barCtx.ccPos = ccFreeze(best);
    }
    // the free spot nearest to where the control's top-left corner was let go (tx, ty in grid pixels), or null
    function ccSnap(id, tx, ty, cw) {
        var plan = barCtx.ccPlan, d = barCtx.ccDef(id);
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
                var x = c * (cw + barCtx.ccGap), y = plan.ys[r];
                var dd = (x - tx) * (x - tx) + (y - ty) * (y - ty);
                if (dd < bd) {
                    bd = dd;
                    best = { col: c, row: r, x: x, y: y, w: d.w * cw + (d.w - 1) * barCtx.ccGap, h: plan.ys[r + d.h - 1] + barCtx.ccCellH - y };
                }
            }
        }
        return best;
    }
    function ccMove(id, snap) {
        if (!snap) return;
        barCtx.ccPos = ccFreeze(barCtx.ccPlan, "", id, snap.col, snap.row);
    }
    // Resize with the corner knob: the control keeps its top-left cell and only takes a size that is free there (inside the
    // 4 columns / ccMaxRows rows, not on top of another control). `wantCols` / `wantRows` = where the pointer is, in cells; the
    // nearest allowed size wins.
    function ccFitsSize(id, w, h) {
        var plan = barCtx.ccLayout(barCtx.ccControls, 0), me = null;
        for (var i = 0; i < plan.items.length; i++) if (plan.items[i].id === id) me = plan.items[i];
        if (!me || me.col + w > ccCols || me.row + h > barCtx.ccMaxRows) return false;
        for (var j = 0; j < plan.items.length; j++) {
            var o = plan.items[j];
            if (o.id === id) continue;
            if (me.col < o.col + o.w && me.col + w > o.col && me.row < o.row + o.h && me.row + h > o.row) return false;
        }
        return true;
    }
    function ccSizeForDrag(id, wantCols, wantRows) {
        var d = barCtx.ccDef(id);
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
    function autoIsDark() { var h = new Date().getHours(); return h < 7 || h >= 19; }
    function setAppearance(mode) {
        if (["light", "dark", "auto"].indexOf(mode) < 0) return;
        barCtx.appearanceMode = mode;
        barCtx.darkMode = mode === "auto" ? autoIsDark() : mode === "dark";
        try { if (barCtx.hub && barCtx.hub.dock) { barCtx.hub.dock.appearanceMode = mode; barCtx.hub.dock.darkMode = barCtx.darkMode; } } catch (e) {}
        try { if (barCtx.hub && barCtx.hub.about) { barCtx.hub.about.darkMode = barCtx.darkMode; } } catch (e2) {}
        Quickshell.execDetached(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", barCtx.darkMode ? "prefer-dark" : "prefer-light"]);
    }
    function applyExternalScheme(s) {
        if (barCtx.appearanceMode !== "auto") return;
        if (s.indexOf("prefer-light") >= 0 && barCtx.darkMode) {
            barCtx.darkMode = false;
            try { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.darkMode = false; } catch (e) {}
            try { if (barCtx.hub && barCtx.hub.about) barCtx.hub.about.darkMode = false; } catch (e2) {}
        } else if (s.indexOf("prefer-dark") >= 0 && !barCtx.darkMode) {
            barCtx.darkMode = true;
            try { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.darkMode = true; } catch (e) {}
            try { if (barCtx.hub && barCtx.hub.about) barCtx.hub.about.darkMode = true; } catch (e2) {}
        }
    }
    Process {
        id: gsettingsSchemeProc
        command: ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"]
        running: barCtx.appearanceMode === "auto"
        stdout: StdioCollector {
            onStreamFinished: barCtx.applyExternalScheme(text.trim())
        }
    }
    function osdQuiet(kind, ms) {
        var t = Date.now() + ms;
        if (kind === "brightness") barCtx.osdQuietBrightUntil = Math.max(barCtx.osdQuietBrightUntil, t);
        else barCtx.osdQuietVolUntil = Math.max(barCtx.osdQuietVolUntil, t);
    }
    // ── UI sounds (synthesized macOS-style set in ~/.local/share/sounds/macshell, see macshell-make-sounds.py) ──
    function setVolume(v) { osdQuiet("volume", 600); if (barCtx.sink && barCtx.sink.audio) { barCtx.sink.audio.muted = false; barCtx.sink.audio.volume = Math.max(0, Math.min(1, v)); } }
    function toggleMute() { osdQuiet("volume", 600); if (barCtx.sink && barCtx.sink.audio) barCtx.sink.audio.muted = !barCtx.sink.audio.muted; }
    function toggleMicMute() { if (barCtx.micSource && barCtx.micSource.audio) barCtx.micSource.audio.muted = !barCtx.micSource.audio.muted; }
    function setMicVolume(v) { if (barCtx.micSource && barCtx.micSource.audio) { barCtx.micSource.audio.muted = false; barCtx.micSource.audio.volume = Math.max(0, Math.min(1, v)); } }

    // Device lists come straight from the PipeWire graph, so plugging in headphones / a headset updates the picker at once.
    // Every node is bound only while something reads their properties: an open popover (pickers, mixer) or the audio hub's
    // Discord call detection outside Game Mode. Bound, each stream's volume/property updates wake the shell (PERF-017).
    function audioDevices(wantOutput) {
        var ns = barCtx.omValues(Pipewire.nodes), out = [];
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
    function audioApps() {
        var tick = barCtx.audioTick;
        return barCtx.audioAppsFromNodes(barCtx.omValues(Pipewire.nodes));
    }
    function syncAppKeys() {
        var k = [], l = barCtx.appAudioStreams;
        for (var i = 0; i < l.length; i++) k.push(l[i].key);
        if (JSON.stringify(k) !== JSON.stringify(barCtx.appAudioKeys)) barCtx.appAudioKeys = k;
    }
    Connections { target: barCtx; function onAppAudioStreamsChanged() { syncAppKeys(); } }
    function appByKey(key) {
        var l = barCtx.appAudioStreams;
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

    // (re)connect while wanted: the bridge only exists while the browser runs, so a missing socket is the normal case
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
    function parseSysRes(text) {
        var lines = text.trim().split("\n");
        for (var i = 0; i < lines.length; i++) {
            var line = lines[i].trim();
            if (i === 0 && line.indexOf("cpu ") === 0) {
                var cpuParts = line.split(/\s+/).slice(1, 9);
                var nums = [];
                for (var c = 0; c < cpuParts.length; c++) nums.push(parseFloat(cpuParts[c]) || 0);
                if (nums.length >= 4) {
                    var idle = nums[3] + (nums[4] || 0);
                    var total = 0;
                    for (var j = 0; j < nums.length; j++) total += nums[j];
                    if (barCtx._cpuPrev.total > 0) {
                        var dTotal = total - barCtx._cpuPrev.total;
                        var dIdle = idle - barCtx._cpuPrev.idle;
                        if (dTotal > 0) {
                            barCtx.cpuUsage = Math.max(0, Math.min(100, Math.round((1 - dIdle / dTotal) * 100)));
                        }
                    }
                    barCtx._cpuPrev = { idle: idle, total: total };
                }
            } else if (line.indexOf("MemTotal:") === 0) {
                var mt = parseInt(line.split(/\s+/)[1]) || 0;
                if (mt > 0) barCtx.ramTotalGb = parseFloat((mt / 1048576).toFixed(1));
            } else if (line.indexOf("MemAvailable:") === 0) {
                var ma = parseInt(line.split(/\s+/)[1]) || 0;
                if (barCtx.ramTotalGb > 0) {
                    var mtKb = barCtx.ramTotalGb * 1048576;
                    barCtx.ramUsedGb = parseFloat(((mtKb - ma) / 1048576).toFixed(1));
                    barCtx.ramUsage = Math.max(0, Math.min(100, Math.round((1 - ma / mtKb) * 100)));
                }
            } else if (line.indexOf("DISK:") === 0) {
                var dp = line.substring(5).split(":");
                var dTot = parseFloat(dp[0]) || 0;
                var dUsed = parseFloat(dp[1]) || 0;
                var dFree = parseFloat(dp[2]) || 0;
                if (dTot > 0) {
                    barCtx.diskTotalGb = parseFloat((dTot / 1048576).toFixed(1));
                    barCtx.diskUsedGb = parseFloat((dUsed / 1048576).toFixed(1));
                    barCtx.diskFreeGb = parseFloat((dFree / 1048576).toFixed(1));
                    barCtx.diskUsage = Math.max(0, Math.min(100, Math.round((dUsed / dTot) * 100)));
                }
            } else if (line.indexOf("TEMP:") === 0) {
                var tv = parseInt(line.substring(5)) || 0;
                if (tv > 0 && tv < 125) {
                    barCtx.cpuTemp = tv;
                    barCtx.hasTemp = true;
                } else {
                    barCtx.cpuTemp = 0;
                    barCtx.hasTemp = false;
                }
            } else if (line.indexOf("NET:") === 0) {
                var np = line.substring(4).split(":");
                var rxBytes = Math.max(0, parseFloat(np[0]) || 0);
                var txBytes = Math.max(0, parseFloat(np[1]) || 0);
                var nowNet = Date.now();
                if (barCtx._netPrev.time > 0) {
                    var dtSec = Math.max(0.1, (nowNet - barCtx._netPrev.time) / 1000);
                    var dRx = Math.max(0, rxBytes - barCtx._netPrev.rx) / dtSec;
                    var dTx = Math.max(0, txBytes - barCtx._netPrev.tx) / dtSec;
                    var totSpeed = dRx + dTx;
                    var dec = Qt.locale().decimalPoint;
                    barCtx.netDownSpeed = Units.rate(dRx, dec);
                    barCtx.netUpSpeed = Units.rate(dTx, dec);
                    barCtx.netSpeed = Units.rate(totSpeed, dec);
                }
                barCtx._netPrev = { time: nowNet, rx: rxBytes, tx: txBytes };
            } else if (line.indexOf("RC6:") === 0) {
                var rc6Val = parseInt(line.substring(4)) || 0;
                var nowGpu = Date.now();
                if (barCtx._gpuPrev.time > 0 && rc6Val > 0) {
                    var dtMs = nowGpu - barCtx._gpuPrev.time;
                    var dRc6 = rc6Val - barCtx._gpuPrev.rc6;
                    if (dtMs > 0 && dRc6 >= 0) {
                        var busy = 100 - (dRc6 / dtMs) * 100;
                        barCtx.gpuUsage = Math.max(0, Math.min(100, Math.round(busy)));
                    }
                }
                barCtx._gpuPrev = { time: nowGpu, rc6: rc6Val };
                barCtx.hasGpu = true;
            } else if (line.indexOf("BUSY:") === 0) {
                var bVal = parseInt(line.substring(5)) || 0;
                barCtx.gpuUsage = Math.max(0, Math.min(100, bVal));
                barCtx.hasGpu = true;
            }
        }
    }

    function refreshDiscord() { if (!hubDiscordProc.running) hubDiscordProc.running = true; }
    // PERF-114: what PipeWire and the compositor already tell the shell (call streams, mute / deafen, the client window and
    // its title) is merged into discordState live. mac-discord-ctl (hyprctl + pgrep + pw-dump + wpctl) runs only on events:
    // the hub opening, the call's streams or the client window appearing / going, after an action.
    Process {
        id: hubDiscordProc
        property double startedMs: 0
        command: ["python3", barCtx.discordCtlScript, "status"]
        onRunningChanged: if (running) startedMs = Date.now()
        stdout: StdioCollector {
            onStreamFinished: {
                // read before the last action was done: the old state, read again
                if (hubDiscordProc.startedMs <= barCtx.lastDiscordActMs || discordToggleProc.running) { hubSyncT.restart(); return; }
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) { barCtx.discordCtlState = o; barCtx.applyDiscord(); }
                } catch (e) {}
            }
        }
    }
    // One helper at a time, in click order: started side by side, a slow deafen could finish after the undeafen.
    Process {
        id: discordToggleProc
        property var queue: []
        onRunningChanged: {
            if (running) return;
            if (queue.length > 0) { command = queue[0]; queue = queue.slice(1); running = true; return; }
            barCtx.lastDiscordActMs = Date.now();
            hubSyncT.restart();
        }
    }
    function discordToggle(args) {
        var cmd = ["python3", barCtx.discordCtlScript].concat(args);
        if (discordToggleProc.running) discordToggleProc.queue = discordToggleProc.queue.concat([cmd]);
        else { discordToggleProc.command = cmd; discordToggleProc.running = true; }
    }
    function discordAction(subcmd, arg) {
        barCtx.lastDiscordActMs = Date.now();
        var next = Object.assign({}, barCtx.discordState);
        if (subcmd === "toggle-mute") {
            var targetMute = !next.muted;
            next.muted = targetMute;
            barCtx.discordState = next;
            // Only mute/unmute the microphone source and recording input streams
            if (barCtx.micSource && barCtx.micSource.audio) barCtx.micSource.audio.muted = targetMute;
            var ins = barCtx.discordInNodes;
            for (var i = 0; i < ins.length; i++) if (ins[i] && ins[i].audio) ins[i].audio.muted = targetMute;
            discordToggle(["toggle-mute", targetMute ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-deaf") {
            var targetDeaf = !next.deafened;
            next.deafened = targetDeaf;
            if (targetDeaf) next.muted = true;
            barCtx.discordState = next;
            // outside a call only the helper knows "deafened": its last answer must not bring the old state back
            barCtx.discordCtlState = Object.assign({}, barCtx.discordCtlState, { deafened: targetDeaf });
            var outs = barCtx.discordOutNodes;
            for (var j = 0; j < outs.length; j++) if (outs[j] && outs[j].audio) outs[j].audio.muted = targetDeaf;
            var args = ["toggle-deaf", targetDeaf ? "1" : "0"];
            if (targetDeaf && barCtx.micSource && barCtx.micSource.audio) {
                // while an earlier click is still being applied the node is not settled: the helper then uses what it applied last
                if (!discordToggleProc.running) args.push(barCtx.micSource.audio.muted ? "1" : "0");
                barCtx.micSource.audio.muted = true;
            }
            discordToggle(args);
            hubSyncT.restart();
            return;
        }
        var cmd = ["python3", barCtx.discordCtlScript, subcmd];
        if (arg !== undefined) cmd.push(String(arg));
        Quickshell.execDetached(cmd);
        hubSyncT.restart();
    }

    // Earbuds & 360 Spatial Audio state (0 ms optimistic updates + queued RFCOMM/PipeWire dispatch)
    function setEarbudsState(o) {
        var old = barCtx.earbudsState.supportedEq;
        if (old && JSON.stringify(o.supportedEq) === JSON.stringify(old)) o.supportedEq = old;
        barCtx.earbudsState = o;
    }
    function refreshEarbuds() { if (!hubEarbudsProc.running && !hubEarbudsCmdProc.running) hubEarbudsProc.running = true; }
    Process {
        id: hubEarbudsProc
        property double startedMs: 0
        command: ["python3", barCtx.earbudsCtlScript, "status"]
        onRunningChanged: if (running) startedMs = Date.now()
        stdout: StdioCollector {
            onStreamFinished: {
                // read before the last command was done: the old state, read again
                if (hubEarbudsCmdProc.running || hubEarbudsProc.startedMs <= barCtx.lastEarbudsActMs) { hubSyncT.restart(); return; }
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) setEarbudsState(o);
                } catch (e) {}
            }
        }
    }
    // One command at a time, in click order (a newer value for the same setting replaces a waiting one). The helper answers
    // { ok, <setting>: <value that holds now> }; a refused command puts the tile back to that value.
    readonly property var earbudsSettings: ({ "set-mode": "noiseControl", "set-eq": "eqPreset", "toggle-touch": "touchLock", "toggle-latency": "lowLatency", "toggle-360": "spatial360" })
    Process {
        id: hubEarbudsCmdProc
        property var queue: []
        property string setting: ""
        onRunningChanged: {
            if (running) return;
            barCtx.lastEarbudsActMs = Date.now();
            hubSyncT.restart();
            barCtx.runNext(hubEarbudsCmdProc);
        }
        stdout: StdioCollector {
            onStreamFinished: {
                var key = hubEarbudsCmdProc.setting, o = null;
                try { o = JSON.parse(text.trim()); } catch (e) {}
                if (!o || o.ok !== false || o[key] === undefined || hubEarbudsCmdProc.queue.some(function (j) { return j.key === key; })) return;
                var now = Object.assign({}, barCtx.earbudsState);
                now[key] = o[key];
                barCtx.earbudsState = now;
            }
        }
    }
    function earbudsAction(subcmd, arg) {
        var key = earbudsSettings[subcmd];
        if (key) {
            var next = Object.assign({}, barCtx.earbudsState);
            next[key] = subcmd.indexOf("toggle-") === 0 ? !next[key] : String(arg);
            barCtx.earbudsState = next;
            var value = next[key] === true ? "1" : (next[key] === false ? "0" : next[key]);
            barCtx.runLatest(hubEarbudsCmdProc, key, function () {
                hubEarbudsCmdProc.setting = key;
                hubEarbudsCmdProc.command = ["python3", barCtx.earbudsCtlScript, subcmd, value];
                hubEarbudsCmdProc.running = true;
            });
            return;
        }
        var cmd = ["python3", barCtx.earbudsCtlScript, subcmd];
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
                    if (o && typeof o === "object" && o.name !== undefined) setEarbudsState(o);
                } catch (e) {}
            }
        }
    }
    Timer {
        id: hubSyncT
        interval: 1600
        onTriggered: {
            barCtx.refreshDiscord();
            barCtx.refreshEarbuds();
        }
    }
    function refreshHubAll() {
        refreshDiscord();
        refreshEarbuds();
    }
    // outside the popover the bar shows Discord only during a call (live activity, hub dot); a call always has PipeWire streams
    function sigLevel(s) { return s > 66 ? 3 : (s > 33 ? 2 : 1); }
    function nmErr(t) {
        var s = (t || "").trim().split("\n")[0].replace(/^Error:\s*/, "");
        if (/secrets were required|no secrets|password/i.test(s)) return I18n.tr("Incorrect password.");
        if (/no network with ssid|not found/i.test(s)) return I18n.tr("Network not found.");
        return s !== "" ? s : I18n.tr("Couldn't join the network.");
    }
    function scanWifi() {
        if (!barCtx.wifiOn || wifiListProc.running) return;
        barCtx.wifiScanning = true;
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
                if (JSON.stringify(arr) !== JSON.stringify(barCtx.wifiNets)) barCtx.wifiNets = arr;
                barCtx.wifiScanning = false;
            }
        }
        onExited: barCtx.wifiScanning = false
    }
    function connPendingEntry(name) {
        for (var i = 0; i < barCtx.connPending.length; i++) if (barCtx.connPending[i].name === name) return barCtx.connPending[i];
        return null;
    }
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
    function connectBt(mac, connected) {
        if (btActionProc.running || !mac) return;
        barCtx.btError = "";
        barCtx.btBusy = mac;
        if (connected) {
            // a refused disconnect only counts while the device is not reported as disconnected (it may have left by itself)
            btActionProc.command = ["sh", "-c",
                "timeout 20 bluetoothctl disconnect \"$1\" >/dev/null 2>&1 </dev/null && exit 0; "
                + "timeout 5 bluetoothctl info \"$1\" 2>/dev/null </dev/null | grep -q 'Connected: no' && exit 0; "
                + "echo \"$2\" >&2; exit 1",
                "sh", mac, I18n.tr("Could not disconnect the device.")];
        } else {
            // pair first when needed (with a simple agent, no PIN prompt), trust, then connect
            btActionProc.command = ["sh", "-c",
                "d=\"$1\"; "
                + "fail() { m=$(printf '%s\\n' \"$1\" | grep -iE 'fail|error|not available|timeout|rejected|canceled' | tail -n1); "
                + "[ -n \"$m\" ] || m=\"$2\"; echo \"$m\" >&2; exit 1; }; "
                + "if ! bluetoothctl info \"$d\" 2>/dev/null </dev/null | grep -qE 'Paired: yes|Bonded: yes'; then "
                + "o=$(timeout 45 bluetoothctl --agent NoInputNoOutput pair \"$d\" 2>&1 </dev/null); "
                + "printf '%s\\n' \"$o\" | grep -qi 'Pairing successful' || fail \"$o\" \"$2\"; "
                + "fi; "
                + "bluetoothctl trust \"$d\" >/dev/null 2>&1 </dev/null; "
                + "o=$(timeout 25 bluetoothctl connect \"$d\" 2>&1 </dev/null); "
                + "printf '%s\\n' \"$o\" | grep -qi 'Connection successful' || fail \"$o\" \"$3\"",
                "sh", mac, I18n.tr("Could not pair. Put the device in pairing mode and try again."), I18n.tr("Could not connect to the device.")];
        }
        btActionProc.running = true;
        btActionWatchdog.restart();      // a stuck bluetoothctl must not block further clicks forever
    }
    Process {
        id: btActionProc
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") barCtx.btError = text.trim(); }
        onExited: (code, status) => {
            btActionWatchdog.stop();
            barCtx.btBusy = "";
            if (code !== 0 && barCtx.btError === "") barCtx.btError = I18n.tr("Could not connect to the device.");
        }
    }
    Timer {
        id: btActionWatchdog
        interval: 90000
        onTriggered: {
            if (!btActionProc.running) return;
            btActionProc.running = false;
            barCtx.btBusy = "";
            if (barCtx.btError === "") barCtx.btError = I18n.tr("Bluetooth did not respond in time.");
        }
    }

    // power: a soft-blocked adapter (rfkill, e.g. after Airplane Mode) refuses "power on", so unblock it first
    function hwVolume(d) {
        if (!barCtx.sink || !barCtx.sink.audio) return;
        var v = Math.max(0, Math.min(1, Math.round((barCtx.sink.audio.volume + d) * 100) / 100));
        if (d > 0) barCtx.sink.audio.muted = false;
        barCtx.sink.audio.volume = v;
        barCtx.showOsd("volume", barCtx.sink.audio.muted ? 0 : v, undefined, true);
    }
    function hwMute() {
        if (!barCtx.sink || !barCtx.sink.audio) return;
        barCtx.sink.audio.muted = !barCtx.sink.audio.muted;
        barCtx.showOsd("volume", barCtx.sink.audio.muted ? 0 : barCtx.sink.audio.volume, undefined, true);
    }
    function setKbBrightness(v) {
        barCtx.kbBrightness = Math.max(0, Math.min(1, v));
        if (!barCtx.kbBrightAvailable || barCtx.kbBrightDevice === "") return;
        kbBrightApply.restart();
    }
    Timer {
        id: kbBrightApply
        interval: 45
        onTriggered: {
            var pct = Math.round(barCtx.kbBrightness * 100);
            Quickshell.execDetached(["brightnessctl", "-d", barCtx.kbBrightDevice, "set", pct + "%"]);
        }
    }
    function launchCastTool(tool) {
        if (tool === "wl-mirror") {
            var fm = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "";
            Quickshell.execDetached(["sh", "-c", "command -v wl-mirror >/dev/null 2>&1 && exec wl-mirror \"$1\" || notify-send \"$2\" \"$3\"", "sh", fm, I18n.tr("Screen Mirroring"), I18n.tr("Install wl-mirror to mirror into a window")]);
        } else if (tool === "scrcpy") {
            Quickshell.execDetached(["sh", "-c", "command -v scrcpy >/dev/null 2>&1 && exec scrcpy || notify-send \"$1\" \"$2\"", "sh", I18n.tr("Screen Mirroring"), I18n.tr("Install scrcpy for phone mirroring")]);
        } else if (tool === "cast") {
            Quickshell.execDetached(["sh", "-c", "command -v gnome-network-displays >/dev/null 2>&1 && exec gnome-network-displays || notify-send \"$1\" \"$2\"", "sh", I18n.tr("Screen Mirroring"), I18n.tr("Install gnome-network-displays for Miracast / Wi-Fi display")]);
        }
    }

    // ═════════════ AIRDROP / NEARBY SHARE (Control Center module) ═════════════
    Timer { id: airdropRecheck; interval: 2000; onTriggered: barCtx.refreshAirDrop() }      // the daemon's real state after a toggle
    function cycleKeyboardLayout(step) { barCtx.switchKeyboardLayout(barCtx.kbIndex + (step === undefined ? 1 : step)); }
    function computePrivacy() {
        var mic = [], cam = [], share = [], L = barCtx.omValues(Pipewire.linkGroups);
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
    Timer { id: recStartDelay; interval: 900; onTriggered: if (barCtx.recording) barCtx.recRun = true }
    function toggleRecording() {
        if (!barCtx.recording && Date.now() < barCtx.recGuardUntil) return;   // a double click must not start two recorders
        barCtx.recGuardUntil = Date.now() + 1500;
        if (!barCtx.recording && (barCtx.recRun || recordProc.running)) {
            barCtx.recQueued = !barCtx.recQueued;               // the last recording is still being finished: start when it is
        } else if (!barCtx.recording) {
            barCtx.recordFile = Quickshell.env("HOME") + "/Videos/Screen-Recording-" + Qt.formatDateTime(new Date(), "yyyyMMdd-HHmmss") + ".mp4";
            barCtx.recSecs = 0;
            barCtx.recording = true;                            // the glass captures go quiet right away ...
            recStartDelay.restart();                     // ... and the recorder follows once they have
        } else {
            recStartDelay.stop();
            barCtx.recording = false;
            barCtx.recQueued = false;
            barCtx.recGuardUntil = 0;
            barCtx.recSecs = 0;
            if (barCtx.recRun) {
                // ask the recorder to finish (SIGINT: it writes the end of the file); recRun goes false when it has exited
                Quickshell.execDetached(["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; kill -INT \"$(cat \"$run/macbar-recorder.pid\" 2>/dev/null)\" 2>/dev/null || pkill -INT -x wf-recorder"]);
                recKill.recFile = barCtx.recordFile;
                recKill.restart();
            } else {
                barCtx.recordFile = "";
            }
        }
    }
    // it did not finish by itself: stop the process, but only while it still writes the file this timer was started for
    Timer { id: recKill; property string recFile: ""; interval: 10000; onTriggered: { if (barCtx.recordFile === recKill.recFile) barCtx.recRun = false; } }
    function recTime() {
        var m = Math.floor(barCtx.recSecs / 60), r = barCtx.recSecs % 60;
        return m + ":" + (r < 10 ? "0" : "") + r;
    }

    // ── local live transcription (AI2-BUG-005 / AI2-PERF-001: persistent NDJSON push client, 0 per-second forks) ──
    function registerLayerRule(force) {
        var rule = 'hl.layer_rule({ name = "macshell-bar-noanim", match = { namespace = "^macbar$" }, no_anim = true })';
        if (force) Quickshell.execDetached(["hyprctl", "eval", 'macshell_bar_rule = ' + rule]);
        else if (barCtx.hub && barCtx.hub.queueBootLayerRule) barCtx.hub.queueBootLayerRule("macshell_bar_rule", rule);
        else Quickshell.execDetached(["hyprctl", "eval", 'macshell_bar_rule = macshell_bar_rule or ' + rule]);
    }
    function clearNotifAppBadge(appName) {
        var key = String(appName || "").trim().toLowerCase();
        if (!key || !barCtx.notifAppCounts) return;
        var next = {}, changed = false;
        for (var k in barCtx.notifAppCounts) {
            if (k === key || k.indexOf(key) >= 0 || key.indexOf(k) >= 0) changed = true;
            else next[k] = barCtx.notifAppCounts[k];
        }
        if (changed) barCtx.notifAppCounts = next;
        var hist = barCtx.lazyIds.notifHist;
        for (var i = 0; i < hist.count; i++) {
            var r = hist.get(i);
            if (r.badgeCounted === false) continue;
            var rk = String(r.app || "").trim().toLowerCase();
            if (rk && (rk === key || rk.indexOf(key) >= 0 || key.indexOf(rk) >= 0))
                hist.setProperty(i, "badgeCounted", false);
        }
    }
    function notifDecAppCount(app) {
        var key = String(app || "").trim().toLowerCase();
        if (!key || !barCtx.notifAppCounts || barCtx.notifAppCounts[key] === undefined) return;
        var next = {}, left = barCtx.notifAppCounts[key] - 1;
        for (var k in barCtx.notifAppCounts) {
            if (k === key) { if (left > 0) next[k] = left; }
            else next[k] = barCtx.notifAppCounts[k];
        }
        barCtx.notifAppCounts = next;
    }
    function toggleNotifGroup(appKey) {
        var next = {};
        for (var k in barCtx.notifExpandedApps) next[k] = barCtx.notifExpandedApps[k];
        next[appKey] = !next[appKey];
        barCtx.notifExpandedApps = next;
    }
    function notifRefreshSummaries() {
        if (!barCtx.notifAi.aiEnabled || !barCtx.notifAi.summaryOn) {
            if (Object.keys(barCtx.notifSummaries).length > 0) barCtx.notifSummaries = ({});
            barCtx.notifSummaryPending = ({});
            return;
        }
        var unreadRows = function () {
            return barCtx.notifSummaryRows().slice(0, Math.max(0, barCtx.notifUnread));
        };
        var targets = NotifAiLogic.summaryTargets(unreadRows(), NotifAiLogic.SUMMARY_MIN);
        var keep = {}, next = {}, i;
        for (i = 0; i < targets.length; i++) {
            var t = targets[i], tk = NotifAiLogic.targetKey(t);
            keep[t.key] = true;
            var cached = barCtx.notifSummaries[t.key];
            if (cached && cached.key === tk && cached.text) { next[t.key] = cached; continue; }
            if (barCtx.notifSummaryPending[t.key]) continue;
            (function (target, targetKey) {
                var pending = {};
                for (var pk in barCtx.notifSummaryPending) pending[pk] = barCtx.notifSummaryPending[pk];
                pending[target.key] = targetKey;
                barCtx.notifSummaryPending = pending;
                barCtx.notifAi.summarize(target, NotifAiLogic.languageFor(target), function (res) {
                    if (barCtx.notifSummaryPending[target.key] !== targetKey) return;      // cleared since
                    var pp = {};
                    for (var rk in barCtx.notifSummaryPending) if (rk !== target.key) pp[rk] = barCtx.notifSummaryPending[rk];
                    barCtx.notifSummaryPending = pp;
                    var now = NotifAiLogic.summaryTargets(unreadRows(), NotifAiLogic.SUMMARY_MIN).filter(function (x) { return x.key === target.key; })[0];
                    if (NotifAiLogic.targetKey(now) !== targetKey) { barCtx.notifRefreshSummaries(); return; }      // the burst went on: ask again
                    var cur = barCtx.notifSummaries, copy = {};
                    for (var k in cur) copy[k] = cur[k];
                    if (res && res.ok && res.text) copy[target.key] = { text: String(res.text), key: targetKey };
                    else delete copy[target.key];
                    barCtx.notifSummaries = copy;
                });
            })(t, tk);
        }
        var pruned = false, rebuilt = {};
        for (var mk in barCtx.notifSummaries) {
            if (keep[mk]) rebuilt[mk] = barCtx.notifSummaries[mk]; else pruned = true;
        }
        if (pruned) barCtx.notifSummaries = rebuilt;
    }
    function notifSummaryFor(app) {
        var s = barCtx.notifSummaries[NotifAiLogic.appKey(app)];
        return s ? s.text : "";
    }
    function notifTriageLevel(id) { return barCtx.notifTriageLevels[id] || ""; }
    function notifRequestReplies(rec, id) {
        if (!barCtx.notifAi.aiEnabled || !barCtx.notifAi.repliesOn || !rec.hasReply) return;
        barCtx.notifAi.replies(rec, "", function (res) {
            var i = barCtx.notifIndex(barCtx.lazyIds.notifHist, id);
            if (i < 0 || barCtx.lazyIds.notifHist.get(i).gen !== rec.gen) return;      // deleted or replaced since
            var chips = (res && res.ok) ? NotifAiLogic.chips(res.replies) : [];
            var next = {};
            for (var k in barCtx.notifSuggestions) next[k] = barCtx.notifSuggestions[k];
            if (chips.length > 0) next[id] = chips; else delete next[id];
            barCtx.notifSuggestions = next;
        });
    }
    function notifRepliesFor(id) { return barCtx.notifSuggestions[id] || []; }
    function notifForget(id) {
        var hadS = barCtx.notifSuggestions[id] !== undefined, hadT = barCtx.notifTriageLevels[id] !== undefined;
        if (hadS) { var a = {}; for (var k in barCtx.notifSuggestions) if (String(k) !== String(id)) a[k] = barCtx.notifSuggestions[k]; barCtx.notifSuggestions = a; }
        if (hadT) { var b = {}; for (var k in barCtx.notifTriageLevels) if (String(k) !== String(id)) b[k] = barCtx.notifTriageLevels[k]; barCtx.notifTriageLevels = b; }
    }
    function appIconFor(app) {
        if (!app) return "";
        var e = null;
        try { e = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(app) : null; } catch (err) { e = null; }
        var nm = (e && e.icon) ? e.icon : app.toLowerCase();
        return Quickshell.iconPath(nm, true) || "";
    }
    function toggleWifi(want, cb) {
        if (typeof want !== "boolean") want = !barCtx.wifiOn;
        var s = ++barCtx.wifiOptSeq;
        var viaNm = Networking.backend !== NetworkBackendType.None;
        if (typeof cb === "function") barCtx.addWifiDone(s, cb, want, viaNm);
        ++barCtx.airplaneOptSeq;
        barCtx.airplaneOpt = -1;
        barCtx.wifiOpt = want ? 1 : 0;
        barCtx.lazyIds.wifiOptTimer.restart();
        if (viaNm) {
            Networking.wifiEnabled = want;
        } else {
            var cmd = ["sh", "-c", "timeout 5 nmcli radio wifi " + (want ? "on" : "off")];
            var cancel = typeof cb === "function" ? function () { barCtx.cancelWifi(s); } : null;
            barCtx.runLatest(barCtx.lazyIds.wifiToggleProc, "", function () {
                barCtx.lazyIds.wifiToggleProc.seq = s;
                barCtx.lazyIds.wifiToggleProc.command = cmd;
                barCtx.lazyIds.wifiToggleProc.running = true;
            }, cancel);
        }
    }
    // `timeout`: without a running bluetoothd, bluetoothctl waits forever, and the next wish would never run
    function toggleAirplane() {
        var turningOff = barCtx.airplane;
        var s = ++barCtx.airplaneOptSeq;
        barCtx.airplaneOpt = turningOff ? 0 : 1;
        ++barCtx.wifiOptSeq;
        ++barCtx.btOptSeq;
        barCtx.wifiOpt = turningOff ? 1 : 0;
        barCtx.btOpt = turningOff ? 1 : 0;
        barCtx.lazyIds.wifiOptTimer.restart();
        barCtx.lazyIds.btOptTimer.restart();
        var cmd = ["sh", "-c", turningOff ? "rfkill unblock all; sleep 0.5; timeout 5 bluetoothctl power on" : "rfkill block all"];
        barCtx.runLatest(barCtx.lazyIds.airplaneToggleProc, "", function () {
            barCtx.lazyIds.airplaneToggleProc.seq = s;
            barCtx.lazyIds.airplaneToggleProc.command = cmd;
            barCtx.lazyIds.airplaneToggleProc.running = true;
        });
    }
    function toggleBt(want, cb) {
        if (typeof want !== "boolean") want = !barCtx.btOn;
        var s = ++barCtx.btOptSeq;
        if (typeof cb === "function") barCtx.addBtDone(s, cb);
        barCtx.btPowerFailed = false;
        barCtx.btError = "";
        ++barCtx.airplaneOptSeq;
        barCtx.airplaneOpt = -1;
        barCtx.btOpt = want ? 1 : 0;
        barCtx.lazyIds.btOptTimer.restart();
        var cmd = ["sh", "-c",
            want ? "rfkill unblock bluetooth 2>/dev/null; sleep 0.3; timeout 5 bluetoothctl power on"
                 : "timeout 5 bluetoothctl power off"];
        var cancel = typeof cb === "function" ? function () { barCtx.cancelBt(s); } : null;
        barCtx.runLatest(barCtx.lazyIds.btToggleProc, "", function () {
            barCtx.lazyIds.btToggleProc.seq = s;
            barCtx.lazyIds.btToggleProc.command = cmd;
            barCtx.lazyIds.btToggleProc.running = true;
        }, cancel);
    }
    function toggleConnection(c) {
        if (!c || !c.name) return;
        var ent = connPendingEntry(c.name);
        var curActive = ent !== null ? ent.target : !!c.active;
        var want = !curActive;
        barCtx.connPending = barCtx.connPending.filter(function (x) { return x.name !== c.name; }).concat([{ name: c.name, target: want }]);
        barCtx.lazyIds.connPendingTimer.restart();
        var args = curActive ? ["nmcli", "-w", "10", "connection", "down", "id", c.name] : ["nmcli", "-w", "10", "connection", "up", "id", c.name];
        barCtx.runLatest(barCtx.lazyIds.connToggleProc, c.name, function () {
            barCtx.lazyIds.connToggleProc.connName = c.name;
            barCtx.lazyIds.connToggleProc.command = args;
            barCtx.lazyIds.connToggleProc.running = true;
        });
    }
    function toggleAirDrop() {
        if (barCtx.airdropTool === "") {
            Quickshell.execDetached(["notify-send", I18n.tr("AirDrop"), I18n.tr("Install LocalSend, KDE Connect, or Warpinator for nearby file sharing")]);
            return;
        }
        // stop only the app itself by its process name, not every process whose command line mentions it (BUG-023)
        if (barCtx.airdropTool === "localsend" || barCtx.airdropTool === "localsend_app") {
            if (barCtx.airdropActive) {
                Quickshell.execDetached(["pkill", "-x", "localsend|localsend_app"]);
                barCtx.airdropActive = false;
            } else {
                Quickshell.execDetached([barCtx.airdropTool]);
                barCtx.airdropActive = true;
            }
        } else if (barCtx.airdropTool === "kdeconnect-cli") {
            // the switch is the KDE Connect daemon: off stops it, on starts it (D-Bus activation through kdeconnect-cli) (BUG-024)
            if (barCtx.airdropActive) Quickshell.execDetached(["pkill", "-x", "kdeconnectd"]);
            else Quickshell.execDetached(["kdeconnect-cli", "--refresh"]);
            barCtx.airdropActive = !barCtx.airdropActive;
            airdropRecheck.restart();
        } else if (barCtx.airdropTool === "warpinator") {
            if (barCtx.airdropActive) { Quickshell.execDetached(["pkill", "-f", barCtx.warpinatorRe]); barCtx.airdropActive = false; }
            else { Quickshell.execDetached(["warpinator"]); barCtx.airdropActive = true; }
            airdropRecheck.restart();
        }
    }
    function setFocusMode(id, isAuto) {
        var nextId = String(id || ""), back = !!isAuto && nextId === "";
        if (back) nextId = barCtx.focusBeforeAuto;              // the schedule is over: the Focus set by hand before it, or none
        var prevProf = barCtx.activeFocusProfile;
        var nextProf = nextId !== "" ? FocusModes.findProfile(barCtx.focusProfiles, nextId) : null;
        if (nextId !== "" && !nextProf) nextProf = FocusModes.findProfile(barCtx.focusProfiles, "dnd");
        var resolvedId = nextProf ? nextProf.id : "";
        if (!isAuto) {
            var schedNow = FocusModes.scheduledProfileId(barCtx.focusProfiles, new Date());
            barCtx.focusManualOverride = (schedNow === "" || resolvedId === schedNow) ? "" : (resolvedId === "" ? ("off:" + schedNow) : resolvedId);
            barCtx.focusOverrideAt = Date.now();
        }
        if (!isAuto || back) barCtx.focusBeforeAuto = "";
        else if (!barCtx.focusAutoActive) barCtx.focusBeforeAuto = barCtx.focusActiveId;
        barCtx.focusAutoActive = !!isAuto && !back;
        if (barCtx.focusActiveId !== resolvedId) barCtx.focusActiveId = resolvedId;
        var on = resolvedId !== "";
        if (barCtx.dnd !== on) barCtx.dnd = on;
        if (barCtx.notifDnd !== on) barCtx.notifDnd = on;
        if (on) barCtx.sh("dunstctl set-paused true 2>/dev/null || makoctl mode -a do-not-disturb 2>/dev/null || swaync-client -dn 2>/dev/null");
        else barCtx.sh("dunstctl set-paused false 2>/dev/null || makoctl mode -r do-not-disturb 2>/dev/null || swaync-client -df 2>/dev/null");
        if (nextProf && nextProf.autoGaming && !barCtx.gamingMode) barCtx.gamingMode = true;
        else if (prevProf && prevProf.autoGaming && (!nextProf || !nextProf.autoGaming) && barCtx.gamingMode) barCtx.gamingMode = false;
        // Per-Focus wallpaper: apply when profile defines one, restore previous wallpaper on exit
        if (nextProf && nextProf.wallpaper) {
            if (barCtx.focusPrevWallpaper === "") barCtx.focusPrevWallpaper = barCtx.wallpaperVideo || barCtx.wallpaperPath || barCtx.dominantWallpaperPath || "";
            barCtx.applyFocusWallpaper(nextProf.wallpaper);
        } else if (barCtx.focusPrevWallpaper !== "") {      // not asking prevProf: its picture may have been cleared meanwhile
            var restore = barCtx.focusPrevWallpaper;
            barCtx.focusPrevWallpaper = "";
            barCtx.applyFocusWallpaper(restore);
            if (barCtx.spacesActive) barCtx.lazyIds.spaceWallT.restart();      // per-Space wallpapers: the Space now in front may have changed meanwhile
        }
    }
    function resetSettings() {
        barCtx.setTvMode(false);       // leave TV mode the normal way first: its off-command (monitor / audio hook) still has to run
        barCtx.barEnabled = true;
        // stop a running animated wallpaper before clearing its keys, so mpvpaper does not survive the reset
        if (barCtx.wallpaperVideo !== "")
            Quickshell.execDetached(["sh", "-c", barCtx.stopVideoScript]);
        barCtx.setAppearance("dark"); barCtx.accent = "#0a84ff"; barCtx.fontFamily = "Open Runde"; barCtx.glassOpacity = 0.42; barCtx.glassBlur = 5; barCtx.barBgOpacity = 0.10; barCtx.glassRealtime = false; barCtx.liveWallGlass = false;
        barCtx.barStyle = "liquid"; barCtx.use24h = true; barCtx.showDate = true; barCtx.showSeconds = false; barCtx.showBattery = true; barCtx.showBatteryPercent = true;
        barCtx.showTray = true; barCtx.trayCollapse = false; barCtx.showSearch = true; barCtx.showAudioHub = true;
        barCtx.spotlightEnabled = true; barCtx.ccEnabled = true; barCtx.notificationsEnabled = true; barCtx.clockAppEnabled = true; barCtx.ccStyle = "tiles";
        barCtx.barLogoMode = "arch"; barCtx.barCustomLogoPath = "";
        barCtx.barAutoHide = "never"; barCtx.globalMenuEnabled = true; barCtx.liveActivities = true;
        barCtx.mediaIsland = true; barCtx.quickPlaylists = MenuBar.DEFAULT_QUICK_PLAYLISTS.slice();
        barCtx.barRightOrder = MenuBar.DEFAULT_RIGHT_ORDER.slice();
        barCtx.barWidgets = ["appleMenu", "appMenus", "workspaces", "volume", "keyboard", "notifications", "wifi", "bluetooth", "privacy", "controlCenter", "clock"];
        barCtx.ccControls = barCtx.ccDefault.slice(); barCtx.ccPos = []; barCtx.ccSizes = barCtx.ccDefaultSizes.slice();
        barCtx.barItemModes = []; barCtx.clockStyle = "digital"; barCtx.clockFlashSep = false; barCtx.clockAnnounce = "off"; barCtx.trayBlocked = []; barCtx.energyModeShow = "active";
        barCtx.uiScaleAuto = true; barCtx.uiScaleManual = 1.0;
        barCtx.tvMode = false; barCtx.tvModeScale = 2.0; barCtx.tvModeDockIconSize = 80; barCtx.tvModeSavedDesktop = null; barCtx.tvModeOnCmd = ""; barCtx.tvModeOffCmd = "";
        barCtx.btAudioAutoSwitch = true;
        // every remaining persisted key (item 24: reset must not leave old values behind)
        barCtx.barHeight = 28; barCtx.barGlass = true; barCtx.glassRim = 0.45; barCtx.glassGrain = 0.015; barCtx.glassLiquid = 1.0; barCtx.glassDebug = false;
        barCtx.language = "auto";
        barCtx.showCpu = true; barCtx.showRam = true; barCtx.showGpu = true; barCtx.showDisk = false; barCtx.showTemp = false; barCtx.showNet = false;
        barCtx.reduceMotion = false; barCtx.reduceTransparency = false; barCtx.showBorders = false; barCtx.increaseContrast = false; barCtx.weekStart = "auto";
        barCtx.terminal = "kitty"; barCtx.launcher = ""; barCtx.filesCmd = "xdg-open \"$HOME\"";
        barCtx.clipboardCmd = "cliphist list | (fuzzel --dmenu || wofi --dmenu || rofi -dmenu) | cliphist decode | wl-copy";
        barCtx.appUsage = ({}); barCtx.clipHistory = true; barCtx.clipAutoPaste = true; barCtx.emojiRecent = [];
        barCtx.screenshotDir = ""; barCtx.screenshotDesktop = false; barCtx.screenshotSave = true; barCtx.screenshotClipboard = true; barCtx.screenshotNotify = true; barCtx.screenshotSearchEnabled = false; barCtx.screenshotAutoRename = true; barCtx.screenshotRenameSince = 0; barCtx.screenshotMigrated = true;
        barCtx.nightTemp = 4000; barCtx.ccUsage = ({});
        barCtx.wallpaperPath = ""; barCtx.wallpaperDir = ""; barCtx.wallpaperFavs = []; barCtx.wallpaperCmd = ""; barCtx.wallpaperVideo = ""; barCtx.wpRestorePath = "";
        barCtx.wallpaperAppearance = "auto"; barCtx.wpPairLight = ""; barCtx.wpPairDark = ""; barCtx.wallpaperAllSpaces = true; barCtx.wallpaperSpaces = ({});
        barCtx.uiSounds = true; barCtx.btAudioAutoSwitch = true;
        barCtx.txEnabled = true; barCtx.txSource = "mic"; barCtx.txMode = "note"; barCtx.txLanguage = "auto"; barCtx.txAutoPaste = false; barCtx.txNano = false;
        barCtx.iphoneMirroring = false; barCtx.iphoneMirroringName = ""; barCtx.iphoneControl = false;
        barCtx.gamingMode = false; barCtx.gamingAuto = true; barCtx.lockArtBackground = true;
        barCtx.lockClockStyle = "glass"; barCtx.switcherStyle = "glass"; barCtx.lockClockFont = "rounded"; barCtx.lockClockWeight = 680;
        barCtx.lockClockMaterial = "glass"; barCtx.lockClockIntensity = 0.6; barCtx.lockClockTint = "#FFFFFF"; barCtx.lockClockDate = "long"; barCtx.lockClockScope = "both";
        barCtx.autoContrast = true; barCtx.recordMicSource = ""; barCtx.recordSystemAudio = false;
        barCtx.notifDnd = false; barCtx.dnd = false; barCtx.nightOn = false; barCtx.keepAwake = false;
        barCtx.focusActiveId = ""; barCtx.focusProfiles = FocusModes.defaultProfiles(); barCtx.focusPrevWallpaper = ""; barCtx.focusAutoActive = false; barCtx.focusBeforeAuto = ""; barCtx.focusManualOverride = ""; barCtx.focusOverrideAt = 0; barCtx.spotlightActions = []; barCtx.spotlightQuicklinks = []; barCtx.spotlightSnippets = [];
        barCtx.kbRepeatRate = 35; barCtx.kbRepeatDelay = 250; barCtx.mouseSens = 0; barCtx.mouseNatural = false; barCtx.tpNatural = true; barCtx.tpTap = true; barCtx.tpDwt = true; barCtx.tpScroll = 0.7;
    }
    function notifReplyChip(id, text) {
        var n = barCtx.notifRefs[id];
        if (n && n.hasInlineReply) {
            barCtx.notifSendReply(id, text, false);
            return true;
        }
        // No inline reply on org.freedesktop.Notifications: copy the answer and confirm with a short toast.
        Quickshell.execDetached(["sh", "-c", "printf '%s' \"$1\" | wl-copy", "sh", String(text || "")]);
        Quickshell.execDetached(["notify-send", "-a", "MacShell", "-i", "edit-copy", I18n.tr("Reply copied"),
            String(text || "")]);
        barCtx.notifSuggestions = (function () {
            var next = {};
            for (var k in barCtx.notifSuggestions) next[k] = barCtx.notifSuggestions[k];
            delete next[id];
            return next;
        })();
        return false;
    }
    function notifInvokeAction(id, actionId, removeToast) {
        var n = barCtx.notifRefs[id], invoked = false;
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
        barCtx.notifClearReply(id);
        if (removeToast !== false && (!n || n.resident !== true)) barCtx.notifToastRemove(id);
        return invoked;
    }
    // seen: nid → gen of the cards to clear (Clear All: the ones shown when it was clicked); without it everything goes
    function notifClear(seen) {
        var unread = 0;
        [barCtx.lazyIds.notifToasts, barCtx.lazyIds.notifHist].forEach(function (m) {
            for (var i = m.count - 1; i >= 0; i--) {
                var r = m.get(i), id = r.nid;
                if (seen && seen[id] !== r.gen) {
                    if (m === barCtx.lazyIds.notifHist && i < barCtx.notifUnread) unread++;
                    continue;
                }
                m.remove(i);
                barCtx.notifClearReply(id);
                barCtx.notifForget(id);
                var n = barCtx.notifRefs[id];
                delete barCtx.notifRefs[id];
                if (n) { try { n.dismiss(); } catch (e) {} }
            }
        });
        barCtx.notifUnread = unread;
        if (unread > 0) barCtx.recomputeNotifAppCounts(); else barCtx.notifAppCounts = ({});
        barCtx.notifSummaries = ({});
        barCtx.notifSummaryPending = ({});
        barCtx.notifRefreshSummaries();
    }
    function notifFocusApp(id) {
        var i = barCtx.notifIndex(barCtx.lazyIds.notifHist, id), r = i >= 0 ? barCtx.lazyIds.notifHist.get(i) : null;
        if (!r) { i = barCtx.notifIndex(barCtx.lazyIds.notifToasts, id); r = i >= 0 ? barCtx.lazyIds.notifToasts.get(i) : null; }
        if (!r) return "";
        var addr = "";
        try { addr = barCtx.notifWindowFor(Hyprland.toplevels.values, r.desk, r.app); } catch (e) { addr = ""; }
        if (addr !== "") barCtx.hlx('hl.dsp.focus({ window = "address:' + addr + '" })');
        return addr;
    }
    // Clicking a notification brings its app forward. Quickshell 0.3.2 cannot hand the app an xdg-activation token (its
    // D-Bus XML lists the ActivationToken signal, but nothing emits it and QML cannot request a token), and Hyprland does
    // not let a window raise itself without one, so MacShell focuses the app's most recently used window itself.
    function notifWindowFor(tls, hint, app) {
        var keys = {};
        function key(s) { s = String(s || "").trim().toLowerCase().replace(/\.desktop$/, ""); if (s !== "") keys[s] = true; }
        key(hint); key(app);
        var e = barCtx.notifDesktopEntry(hint) || barCtx.lookup(String(app || "").trim());
        if (e) { key(e.id); key(e.startupClass); }
        var best = "", bestRank = Infinity;
        for (var i = 0; i < tls.length; i++) {
            var t = tls[i], o = t.lastIpcObject || {};
            var cls = String(o["class"] || (t.wayland ? t.wayland.appId : "") || "").toLowerCase();
            if (cls === "") continue;
            var hit = keys[cls] === true;
            if (!hit && e) { var we = barCtx.lookup(cls); hit = !!we && we.id === e.id; }
            if (!hit) continue;
            var addr = String(o.address || t.address || "");
            if (/^[0-9a-fA-F]+$/.test(addr)) addr = "0x" + addr;
            if (!/^0x[0-9a-fA-F]+$/.test(addr)) continue;
            var rank = typeof o.focusHistoryID === "number" && o.focusHistoryID >= 0 ? o.focusHistoryID : 100000 + i;
            if (rank < bestRank) { bestRank = rank; best = addr; }
        }
        return best;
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
    function setTvMode(on) {
        on = !!on;
        if (on === barCtx.tvMode) return;
        var patch;
        if (on) {
            var d = barCtx.tvDock();
            patch = TvMode.enter(barCtx.tvModeSavedDesktop, {
                barHeight: barCtx.barHeight, uiScaleAuto: barCtx.uiScaleAuto, uiScaleManual: barCtx.uiScaleManual,
                dockIconSize: d ? d.iconSize : 52
            }, barCtx.tvModeScale, barCtx.tvModeDockIconSize);
        } else {
            patch = TvMode.exit(barCtx.tvModeSavedDesktop);
        }
        barCtx.tvModeSavedDesktop = patch.tvModeSavedDesktop;
        if (patch.uiScaleAuto !== undefined) barCtx.uiScaleAuto = patch.uiScaleAuto;
        if (patch.uiScaleManual !== undefined) barCtx.uiScaleManual = patch.uiScaleManual;
        if (patch.barHeight !== undefined) barCtx.barHeight = patch.barHeight;
        if (patch.dockIconSize !== undefined) { var dd = barCtx.tvDock(); if (dd) dd.iconSize = patch.dockIconSize; }
        barCtx.tvMode = patch.tvMode;
        var hook = on ? barCtx.tvModeOnCmd : barCtx.tvModeOffCmd;
        if (hook) barCtx.sh(hook);
    }
    function chooseAudio(n) {      // make this device the default; wpctl ships with WirePlumber, pactl is the fallback
        if (!n) return;
        osdQuiet("volume", 1500);
        var isSink = n.type !== undefined ? ((n.type & PwNodeType.Sink) !== 0) : !!n.isSink;
        var s = ++barCtx.audioOptSeq;
        if (isSink) barCtx.pendingSinkId = n.id; else barCtx.pendingSourceId = n.id;
        barCtx.lazyIds.audioOptTimer.restart();
        var cmd = ["sh", "-c", "wpctl set-default \"$1\" 2>/dev/null || pactl \"$3\" \"$2\"", "sh", String(n.id), String(n.name),
                   isSink ? "set-default-sink" : "set-default-source"];
        barCtx.runLatest(barCtx.lazyIds.audioChooseProc, isSink ? "sink" : "source", function () {
            barCtx.lazyIds.audioChooseProc.seq = s;
            barCtx.lazyIds.audioChooseProc.isSink = isSink;
            barCtx.lazyIds.audioChooseProc.command = cmd;
            barCtx.lazyIds.audioChooseProc.running = true;
        });
    }
    // → { icon, alt }: alt is the next candidate, shown when icon (a file that may be missing) fails to load
    function notifIconChoices(n) {
        var out = [];
        function add(v) { if (v && out.indexOf(v) < 0) out.push(v); }
        var img = String(n.image || "");
        if (img.indexOf("image://qsimage/") === 0) add(img);                   // image-data hint
        else if (img.indexOf("image://icon/") === 0) add(img.charAt(13) === "/" ? barCtx.notifIconFile(img.substring(13)) : barCtx.notifIconName(img.substring(13)));
        else if (/^file:/.test(img)) add(barCtx.notifIconFile(img));
        var appIcon = String(n.appIcon || ""), desk = String(n.desktopEntry || ""), name = String(n.appName || "").trim();
        var key = appIcon + "\n" + desk + "\n" + name;
        var app = barCtx.notifIconCache[key];
        if (app === undefined) {
            app = [];
            function addApp(v) { if (v && app.indexOf(v) < 0) app.push(v); }
            addApp(barCtx.notifIconRef(appIcon));
            var e = barCtx.notifDesktopEntry(desk);
            if (e) addApp(barCtx.notifIconRef(e.icon));
            if (name !== "") {
                var e2 = null;
                try { e2 = DesktopEntries.heuristicLookup ? DesktopEntries.heuristicLookup(name) : null; } catch (err) { e2 = null; }
                if (e2) addApp(barCtx.notifIconRef(e2.icon));
                addApp(barCtx.notifIconName(name.toLowerCase()));
            }
            if (app.length > 0) {
                if (barCtx.notifIconCacheSize >= 64) { barCtx.notifIconCache = ({}); barCtx.notifIconCacheSize = 0; }
                var nextCache = Object.assign({}, barCtx.notifIconCache);
                nextCache[key] = app;
                barCtx.notifIconCache = nextCache;
                barCtx.notifIconCacheSize++;
            }
        }
        for (var i = 0; i < app.length; i++) add(app[i]);
        return { icon: out[0] || "", alt: out[1] || "" };
    }
    // updId: set when the app changed this notification in place (replaces_id), which Quickshell reports only as property changes
    function notifReceive(n, updId) {
        n.tracked = true;
        var update = updId !== undefined;
        var stack = barCtx.notifStackKey(n), prev = update ? barCtx.notifIndex(barCtx.lazyIds.notifHist, updId) : -1;
        if (update && prev < 0) return;
        if (!update && stack !== "") for (var si = 0; si < barCtx.lazyIds.notifHist.count; si++) if (barCtx.lazyIds.notifHist.get(si).stack === stack) { prev = si; break; }
        var id = prev >= 0 ? barCtx.lazyIds.notifHist.get(prev).nid : ++barCtx.notifSeq;
        var oldN = prev >= 0 ? barCtx.notifRefs[id] : null;
        var nextRefs = Object.assign({}, barCtx.notifRefs);
        nextRefs[id] = n;
        barCtx.notifRefs = nextRefs;
        // the replaced notification is closed as expired (not "dismissed by the user"); its closed handler sees it is
        // no longer notifRefs[id] and leaves the card alone
        if (oldN && oldN !== n) { try { oldN.expire(); } catch (e) {} }
        var ic = barCtx.notifIconChoices(n);
        var urg = 1;
        if (n.urgency === NotificationUrgency.Critical) urg = 2;
        else if (n.urgency === NotificationUrgency.Low) urg = 0;
        var rec = {
            nid: id, app: n.appName || "", summary: n.summary || "", body: n.body || "",
            icon: ic.icon, iconAlt: ic.alt, urgency: urg, time: Date.now(),
            // Quickshell 0.3.2 documents seconds but passes the D-Bus milliseconds through; accept both
            // here 0 = the app leaves it to us, -1 = never (on D-Bus it is the other way round)
            timeout: n.expireTimeout > 0 ? Math.round(n.expireTimeout >= 100 ? n.expireTimeout : n.expireTimeout * 1000) : (n.expireTimeout === 0 ? -1 : 0),
            actionsJson: JSON.stringify(barCtx.notifExtractActions(n)),
            hasReply: Boolean(n.hasInlineReply),
            replyPlaceholder: String(n.inlineReplyPlaceholder || ""),
            desk: String(n.desktopEntry || ""), stack: stack, badgeCounted: false,
            gen: prev >= 0 ? (barCtx.lazyIds.notifHist.get(prev).gen || 0) + 1 : 0      // set last: the popup restarts its clock on it
        };
        var focusAllows = barCtx.activeFocusProfile
            ? FocusModes.shouldAllowNotification(barCtx.activeFocusProfile, rec.app, urg)
            : (!barCtx.notifDnd || urg === 2);
        var countUnread = !barCtx.notifOpen;
        var prevRec = prev >= 0 ? barCtx.lazyIds.notifHist.get(prev) : null;
        var prevCounted = prevRec ? prevRec.badgeCounted !== false : false;
        var prevUnread = prev >= 0 && prev < barCtx.notifUnread;
        if (update && urg <= barCtx.lazyIds.notifHist.get(prev).urgency && n.hints && n.hints.value !== undefined) {
            // a progress step: new text and value only, no banner, no unread
            rec.badgeCounted = prevCounted;
            rec.gen--;
            for (var r0 in rec) upd(r0, rec[r0]);
            return;
        }
        if (prev >= 0) {
            // replace in place: same card in the centre (moved to the top), same popup if it is still up
            countUnread = countUnread && !prevUnread;   // an unread card stays one unread card
            rec.badgeCounted = prevUnread ? prevCounted : countUnread;
            if (barCtx.notifClearing) {                                 // its card is turning to dust: a new one takes over
                barCtx.lazyIds.notifHist.remove(prev);
                barCtx.lazyIds.notifHist.insert(0, rec);
                prev = 0;
            }
            for (var role in rec) barCtx.lazyIds.notifHist.setProperty(prev, role, rec[role]);
            if (prev > 0) barCtx.lazyIds.notifHist.move(prev, 0, 1);
            var ti = barCtx.notifIndex(barCtx.lazyIds.notifToasts, id);
            if (ti >= 0) { for (var r2 in rec) barCtx.lazyIds.notifToasts.setProperty(ti, r2, rec[r2]); barCtx.notifRequestReplies(rec, id); }
            else if (typeof barCtx.notifPostToast === "function") barCtx.notifPostToast(rec, n, id, focusAllows);
            else if (focusAllows && !barCtx.notifOpen) barCtx.lazyIds.notifToasts.insert(0, rec);
            if (!rec.hasReply) barCtx.notifClearReply(id);
        } else {
            rec.badgeCounted = countUnread;
            barCtx.lazyIds.notifHist.insert(0, rec);
            while (barCtx.lazyIds.notifHist.count > 60) {
                var old = barCtx.lazyIds.notifHist.get(barCtx.lazyIds.notifHist.count - 1).nid;
                barCtx.lazyIds.notifHist.remove(barCtx.lazyIds.notifHist.count - 1);
                barCtx.notifClearReply(old);
                // release it from the server too (expired, not "closed by the user"), or it stays tracked until Clear All
                var oldRef = barCtx.notifRefs[old];
                delete barCtx.notifRefs[old];
                if (oldRef) { try { oldRef.expire(); } catch (e) {} }
            }
            if (typeof barCtx.notifPostToast === "function") barCtx.notifPostToast(rec, n, id, focusAllows);
            else if (focusAllows && !barCtx.notifOpen) barCtx.lazyIds.notifToasts.insert(0, rec);
        }
        while (barCtx.lazyIds.notifToasts.count > 4) {
            // the oldest one goes, but a critical one or one being answered only when there is nothing else
            var last = barCtx.lazyIds.notifToasts.count - 1, drop = last;
            while (drop >= 0 && (barCtx.lazyIds.notifToasts.get(drop).urgency === 2 || barCtx.lazyIds.notifToasts.get(drop).nid === barCtx.notifReplyNid)) drop--;
            if (drop < 0) drop = last;
            var oldT = barCtx.lazyIds.notifToasts.get(drop).nid;
            barCtx.lazyIds.notifToasts.remove(drop);
            barCtx.notifClearReply(oldT);
        }
        if (countUnread) {
            barCtx.notifUnread++;
            var appK = String(rec.app || "").trim().toLowerCase();
            if (appK) {
                var nc = {};
                for (var ak in barCtx.notifAppCounts) nc[ak] = barCtx.notifAppCounts[ak];
                nc[appK] = (nc[appK] || 0) + 1;
                barCtx.notifAppCounts = nc;
                var hi = barCtx.notifIndex(barCtx.lazyIds.notifHist, id);
                if (hi >= 0 && barCtx.lazyIds.notifHist.get(hi).badgeCounted !== true)
                    barCtx.lazyIds.notifHist.setProperty(hi, "badgeCounted", true);
            }
        }
        if (!update) {
            try { n.closed.connect(function (reason) { if (barCtx.notifRefs[id] === n) { barCtx.notifCloseReason = reason; barCtx.notifHandleClosed(id); } }); } catch (e) {}
            // one update changes several properties one after the other: deliver it once, when all of them are set
            var redeliver = function () { if (barCtx.notifRefs[id] === n) barCtx.notifReceive(n, id); };
            var changed = function () { Qt.callLater(redeliver); };
            [n.summaryChanged, n.bodyChanged, n.urgencyChanged, n.appIconChanged, n.imageChanged, n.expireTimeoutChanged, n.hintsChanged,
             n.actionsChanged, n.hasInlineReplyChanged, n.inlineReplyPlaceholderChanged].forEach(function (sig) { if (sig) sig.connect(changed); });
        }
        function upd(role, val) {
            var i = barCtx.notifIndex(barCtx.lazyIds.notifToasts, id); if (i >= 0) barCtx.lazyIds.notifToasts.setProperty(i, role, val);
            var j = barCtx.notifIndex(barCtx.lazyIds.notifHist, id); if (j >= 0) barCtx.lazyIds.notifHist.setProperty(j, role, val);
        }
        if (typeof barCtx.notifRefreshSummaries === "function") barCtx.notifRefreshSummaries();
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
    // Smart Priority (AI-PERF-011 / AI-BUG-006): the banner shows at once and the async triage only takes it down again when
    // the level does not allow a banner (the notification stays in the Notification Center). Holding it for the triage cost up
    // to 12 s (cold model, or queued behind a replies / summary request); while the model is unavailable (ok=false) it stays.
    function notifPostToast(rec, n, id, focusAllows) {
        if (!focusAllows || barCtx.notifOpen) return;
        if (rec.urgency === 2) { barCtx.notifToastInsert(rec, id); return; }
        if (barCtx.notifAi.aiEnabled && barCtx.notifAi.priorityOn && String(rec.app || "").toLowerCase() !== "macshell") {
            barCtx.notifAi.triage(rec, function (res) {                 // queued before the banner's replies request
                if (barCtx.notifRefs[id] !== n) return;
                if (!res || !res.ok) return;
                var level = NotifAiLogic.normalizeLevel(res.level);
                if (!NotifAiLogic.allowsBanner(level)) barCtx.notifToastRemove(id);   // (it forgets the id's level: set after)
                barCtx.notifSetTriageLevel(id, level);
            });
        }
        barCtx.notifToastInsert(rec, id);
    }
    function notifToastInsert(rec, id) {
        if (barCtx.notifOpen) return;
        if (barCtx.notifIndex(barCtx.lazyIds.notifToasts, id) >= 0) return;      // already up (e.g. replaced in place)
        barCtx.lazyIds.notifToasts.insert(0, rec);
        barCtx.notifRequestReplies(rec, id);
    }
    function notifHandleClosed(id) {
        var reason = barCtx.notifCloseReason;
        barCtx.notifCloseReason = -1;
        barCtx.notifToastRemove(id);
        barCtx.notifClearReply(id);
        var closeReq = (typeof NotificationCloseReason !== "undefined" && NotificationCloseReason)
            ? NotificationCloseReason.CloseRequested : -1;
        var j = barCtx.notifIndex(barCtx.lazyIds.notifHist, id);
        if (j >= 0) {
            if (reason === closeReq) {
                var rec = barCtx.lazyIds.notifHist.get(j);
                var wasUnread = j < barCtx.notifUnread, wasCounted = wasUnread && rec.badgeCounted !== false;
                barCtx.lazyIds.notifHist.remove(j);
                if (wasUnread) {
                    barCtx.notifUnread = Math.max(0, barCtx.notifUnread - 1);
                    if (wasCounted) notifDecAppCount(rec.app);
                }
                if (typeof barCtx.notifForget === "function") barCtx.notifForget(id);
            } else {
                barCtx.lazyIds.notifHist.setProperty(j, "actionsJson", "[]");
                barCtx.lazyIds.notifHist.setProperty(j, "hasReply", false);
                barCtx.lazyIds.notifHist.setProperty(j, "replyPlaceholder", "");
            }
        }
        delete barCtx.notifRefs[id];
        if (typeof barCtx.notifRefreshSummaries === "function") barCtx.notifRefreshSummaries();
    }
    function notifSendReply(id, text, removeToast) {
        var trimmed = String(text || "").trim();
        if (trimmed === "") return false;
        var n = barCtx.notifRefs[id], sent = false;
        if (n && n.hasInlineReply && typeof n.sendInlineReply === "function") {
            try { n.sendInlineReply(trimmed); sent = true; } catch (e) {}
        }
        barCtx.notifClearReply(id);
        if (removeToast !== false && (!n || n.resident !== true)) barCtx.notifToastRemove(id);
        return sent;
    }
    function notifActivate(id) {
        var n = barCtx.notifRefs[id];
        if (n) {
            try {
                for (var i = 0; i < n.actions.length; i++)
                    if (n.actions[i].identifier === "default") { n.actions[i].invoke(); break; }
            } catch (e) {}
        }
        barCtx.notifFocusApp(id);
        barCtx.notifToastRemove(id);
    }
    function notifDelete(id, adjustUnread) {
        barCtx.notifToastRemove(id);
        var adjust = adjustUnread !== false;
        var i = barCtx.notifIndex(barCtx.lazyIds.notifHist, id);
        if (i >= 0) {
            var rec = barCtx.lazyIds.notifHist.get(i);
            var wasUnread = i < barCtx.notifUnread, wasCounted = wasUnread && rec.badgeCounted !== false;
            barCtx.lazyIds.notifHist.remove(i);
            if (wasUnread) {
                if (wasCounted) notifDecAppCount(rec.app);
                if (adjust) barCtx.notifUnread = Math.max(0, barCtx.notifUnread - 1);
            }
        }
        barCtx.notifClearReply(id);
        var n = barCtx.notifRefs[id];
        if (n) { delete barCtx.notifRefs[id]; try { n.dismiss(); } catch (e) {} }
        if (typeof barCtx.notifRefreshSummaries === "function") barCtx.notifRefreshSummaries();
    }
    function isSystemNotif(n) {
        var app = (n.appName || "").toLowerCase();
        try { if (n.hints && (n.hints["sound-file"] || n.hints["sound-name"])) return false; } catch (e) {}
        return barCtx.systemNotifApps.indexOf(app) >= 0;
    }
    function recomputeNotifAppCounts() {
        var counts = {}, n = Math.min(barCtx.notifUnread, barCtx.lazyIds.notifHist.count);
        for (var i = 0; i < n; i++) {
            var r = barCtx.lazyIds.notifHist.get(i);
            var app = String(r.app || "").trim().toLowerCase();
            if (app && r.badgeCounted !== false) counts[app] = (counts[app] || 0) + 1;
        }
        barCtx.notifAppCounts = counts;
    }
    function notifSummaryRows() {
        var out = [], n = Math.min(barCtx.lazyIds.notifHist.count, 40);
        for (var i = 0; i < n; i++) {
            var r = barCtx.lazyIds.notifHist.get(i);
            out.push({ nid: r.nid, app: r.app, summary: r.summary, body: r.body, time: r.time });
        }
        return out;
    }
    function lockNotifWrite() {
        var out = [], n = Math.min(barCtx.notifUnread, barCtx.lazyIds.notifHist.count, 20);
        for (var i = 0; i < n; i++) {
            var r = barCtx.lazyIds.notifHist.get(i);
            out.push({ id: r.nid, app: r.app || "Notification", icon: appIconFor(r.app), time: r.time });
        }
        barCtx.lockNotifRun(JSON.stringify(out) + "\n");
    }
    // `extra`: spare empty rows below the last control (edit mode), so a control can be dragged into free space
    function ccLayout(ids, extra, posList) {
        var cols = ccCols, occ = {}, out = [], seen = {}, rows = 0, posOf = {};
        var pl = posList || barCtx.ccPos;
        for (var pi = 0; pi < pl.length; pi++) {
            var pp = String(pl[pi]).split(":");
            if (pp.length === 3) posOf[pp[0]] = { col: parseInt(pp[1]), row: parseInt(pp[2]) };
        }
        function isFree(r, c, w, h) {
            for (var y = r; y < r + h; y++) for (var x = c; x < c + w; x++) if (occ[y * ccGridStride + x]) return false;
            return true;
        }
        function mark(r, c, w, h) {
            for (var y = r; y < r + h; y++) for (var x = c; x < c + w; x++) occ[y * ccGridStride + x] = true;
        }
        function put(d, r, c) {
            mark(r, c, d.w, d.h);
            out.push({ id: d.id, col: c, row: r, w: d.w, h: d.h });
            rows = Math.max(rows, r + d.h);
        }
        var rest = [];
        // 1st pass: controls that have a saved place keep it (nothing moves to close a gap)
        for (var i = 0; i < ids.length; i++) {
            var d = barCtx.ccDef(ids[i]);
            if (!d || seen[d.id]) continue;
            seen[d.id] = true;
            var ps = posOf[d.id];
            if (ps && !isNaN(ps.col) && !isNaN(ps.row) && ps.col >= 0 && ps.row >= 0 && ps.col + d.w <= cols && ps.row + d.h <= barCtx.ccMaxRows && isFree(ps.row, ps.col, d.w, d.h)) put(d, ps.row, ps.col);
            else rest.push(d);
        }
        // 2nd pass: the others (new, or never placed) go to the first free spot within ccMaxRows
        for (var j = 0; j < rest.length; j++) {
            var placed = false;
            for (var r = 0; !placed && r + rest[j].h <= barCtx.ccMaxRows; r++) {
                for (var c = 0; c + rest[j].w <= cols; c++) {
                    if (isFree(r, c, rest[j].w, rest[j].h)) { put(rest[j], r, c); placed = true; break; }
                }
            }
        }
        var gridRows = Math.min(barCtx.ccMaxRows, rows + Math.max(0, extra || 0));   // never more than ccMaxRows tall
        // pixel layout: tiles sit ccGap apart; the two slider tiles (Display, Sound) keep the wider ccSliderGap around them
        var sliderRow = [], ys = [];
        for (var k = 0; k < out.length; k++) {
            if (out[k].id === "display" || out[k].id === "sound" || out[k].id === "kbbacklight")
                for (var rr = out[k].row; rr < out[k].row + out[k].h; rr++) sliderRow[rr] = true;
        }
        for (var r2 = 0; r2 < gridRows; r2++)
            ys[r2] = r2 === 0 ? 0 : ys[r2 - 1] + barCtx.ccCellH + ((sliderRow[r2] || sliderRow[r2 - 1]) ? barCtx.ccSliderGap : barCtx.ccGap);
        for (var m = 0; m < out.length; m++) {
            out[m].y = ys[out[m].row];
            out[m].hpx = ys[out[m].row + out[m].h - 1] + barCtx.ccCellH - ys[out[m].row];
        }
        var free = [];
        if (extra > 0)
            for (var fr = 0; fr < gridRows; fr++)
                for (var fc = 0; fc < cols; fc++) if (!occ[fr * ccGridStride + fc]) free.push({ col: fc, row: fr, y: ys[fr] });
        return { items: out, rows: rows, gridRows: gridRows, ys: ys, free: free, total: gridRows > 0 ? ys[gridRows - 1] + barCtx.ccCellH : 0 };
    }
    // remember where every control is now (optionally leaving one out, and/or putting one somewhere else)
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
    function ccResize(id, w, h) {
        var d = barCtx.ccDef(id);
        if (!d || (d.w === w && d.h === h) || !ccFitsSize(id, w, h)) return;
        var frozen = ccFreeze(ccLayout(barCtx.ccControls, 0));          // everything keeps its cell; only this one changes size
        var next = [];
        for (var i = 0; i < barCtx.ccSizes.length; i++) if (String(barCtx.ccSizes[i]).split(":")[0] !== id) next.push(barCtx.ccSizes[i]);
        next.push(id + ":" + w + ":" + h);
        barCtx.ccPos = frozen;
        barCtx.ccSizes = next;
    }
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
    function btSinkScan(nodes, now) {         // -> { node: newly connected Bluetooth output or null, retry: a new one is still binding }
        if (!(barCtx.btSinkSeen instanceof Map)) barCtx.btSinkSeen = new Map();
        if (!(barCtx.btSinkProf instanceof Map)) barCtx.btSinkProf = new Map();
        var seen = barCtx.btSinkSeen, profs = barCtx.btSinkProf, here = new Map(), res = { node: null, retry: false };
        for (var i = 0; i < nodes.length; i++) {
            var n = nodes[i];
            if (!n || n.isStream || !n.isSink) continue;
            var p = n.properties || {}, m = /^bluez_output\.([^.]+)/.exec(n.name || "");   // the name is known before the node is bound
            var key = m ? m[1] : ((p["device.api"] === "bluez5" || p["device.bus"] === "bluetooth") ? String(p["api.bluez5.address"] || p["device.name"] || n.name) : "");
            if (!key) continue;
            here.set(key, true);
            var prof = p["api.bluez5.profile"] || "";
            if (seen.get(key) === -1) { if (n.ready) profs.set(key, prof); else res.retry = true; continue; }   // a sink swapped without a gap
            if (!n.ready) { res.retry = true; if (barCtx.btSinkPrimed) continue; }   // at start only recorded, its profile follows once bound
            var profSwitch = seen.has(key) && now - seen.get(key) < 10000 && prof !== profs.get(key);
            seen.set(key, -1); profs.set(key, prof);
            if (barCtx.btSinkPrimed && !profSwitch) res.node = n;
        }
        seen.forEach(function (ts, k) {
            if (ts === -1 && !here.has(k)) seen.set(k, now);
            else if (ts !== -1 && now - ts > 120000) { seen.delete(k); profs.delete(k); }   // evict long-gone outputs
        });
        if (nodes.length > 0) barCtx.btSinkPrimed = true;   // an empty first poll must not swallow the next real connect
        return res;
    }
    function kbSetActive(name, idx) {
        var L = barCtx.kbLayouts, found = -1, i;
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
            barCtx.kbIndex = found;
            barCtx.keyboardLayout = L[found].code.substring(0, 2).toUpperCase();
        } else if (n !== "") {
            var words = n.split(/[\s,()_-]+/);
            var mapped = "";
            for (var w = 0; w < words.length; w++) {
                if (barCtx.kbCodeAliases[words[w]]) { mapped = barCtx.kbCodeAliases[words[w]]; break; }
            }
            barCtx.keyboardLayout = mapped || String(name).replace(/[^A-Za-z]/g, "").substring(0, 2).toUpperCase() || "??";
        }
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

    Process {
        id: recordProc
        // assets/record.sh: wf-recorder on the focused monitor, with the microphone / system audio picked in Capture › Options
        command: ["sh", barCtx.recordScript, barCtx.recordFile, Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : "",
            barCtx.recordMicSource, barCtx.recordSystemAudio ? "1" : "0"]
        running: barCtx.recRun
        onExited: (code, status) => {
            var finishedFile = barCtx.recordFile;
            var queued = barCtx.recQueued;
            barCtx.recRun = false;
            if (barCtx.recording) barCtx.recording = false;
            barCtx.recSecs = 0;
            barCtx.recordFile = "";
            barCtx.recQueued = false;
            Quickshell.execDetached(["sh", barCtx.recordScript, "--cleanup"]);      // the temporary microphone + system audio mix
            Quickshell.execDetached(["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; rm -f \"$run/macbar-recorder.pid\"; if [ -s \"$1\" ]; then w=$(grep -m1 -e 'recording without' -e 'microphone only' \"$run/macbar-recorder.log\" 2>/dev/null); notify-send -a macbar \"$2\" \"$1${w:+ ($w)}\"; "
                + "elif ! command -v wf-recorder >/dev/null 2>&1; then notify-send -a macbar \"$4\" \"$3\"; "
                + "else notify-send -a macbar \"$4\" \"$(grep -v '^\\s*$' \"$run/macbar-recorder.log\" 2>/dev/null | tail -n 2)\"; fi", "sh", finishedFile, I18n.tr("Screen Recording Saved"), I18n.tr("wf-recorder is not installed"), I18n.tr("Screen Recording Failed")]);
            if (queued) { barCtx.recGuardUntil = 0; barCtx.toggleRecording(); }
        }
    }
}
