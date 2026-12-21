import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Pipewire
import "shared/FileUrl.js" as FileUrl
import "MenuBar.js" as MenuBar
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
    // ToneProbe: tone.sh's measurement (brightness after a 3x3 median, spread of the raw pixels, the panel's own rect left
    // out) on a glass backdrop's flattened texture, in the window that draws it (textures cannot cross windows). It reads the
    // area at k x the grid tone.sh's grim grab has (0.1 of the logical size), box-averages that down to the grid and runs the
    // same statistics, so the result matches tone.sh. measure() returns false while the texture is not live; cb gets
    // { v, sd } or null when the grab failed.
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
    function ccRemove(id) {
        barCtx.ccPos = ccFreeze(barCtx.ccLayout(barCtx.ccControls, 0), id);
        barCtx.ccControls = barCtx.ccControls.filter(function (x) { return x !== id; });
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
        if (!me || me.col + w > 4 || me.row + h > barCtx.ccMaxRows) return false;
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
                var cpuParts = line.split(/\s+/).slice(1);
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
                }
            } else if (line.indexOf("NET:") === 0) {
                var np = line.substring(4).split(":");
                var rxBytes = parseFloat(np[0]) || 0;
                var txBytes = parseFloat(np[1]) || 0;
                var nowNet = Date.now();
                if (barCtx._netPrev.time > 0 && rxBytes > 0) {
                    var dtSec = Math.max(0.1, (nowNet - barCtx._netPrev.time) / 1000);
                    var dRx = Math.max(0, rxBytes - barCtx._netPrev.rx) / dtSec;
                    var dTx = Math.max(0, txBytes - barCtx._netPrev.tx) / dtSec;
                    var totSpeed = dRx + dTx;
                    var fmt = function(b) {
                        if (b >= 1048576) return (b / 1048576).toFixed(1) + " MB/s";
                        if (b >= 1024) return Math.round(b / 1024) + " KB/s";
                        return Math.round(b) + " B/s";
                    };
                    barCtx.netDownSpeed = fmt(dRx);
                    barCtx.netUpSpeed = fmt(dTx);
                    barCtx.netSpeed = fmt(totSpeed);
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
        command: ["python3", barCtx.discordCtlScript, "status"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) { barCtx.discordCtlState = o; barCtx.applyDiscord(); }
                } catch (e) {}
            }
        }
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
            Quickshell.execDetached(["python3", barCtx.discordCtlScript, "toggle-mute", targetMute ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-deaf") {
            var targetDeaf = !next.deafened;
            next.deafened = targetDeaf;
            if (targetDeaf) next.muted = true;
            barCtx.discordState = next;
            var outs = barCtx.discordOutNodes;
            for (var j = 0; j < outs.length; j++) if (outs[j] && outs[j].audio) outs[j].audio.muted = targetDeaf;
            if (targetDeaf && barCtx.micSource && barCtx.micSource.audio) barCtx.micSource.audio.muted = true;
            Quickshell.execDetached(["python3", barCtx.discordCtlScript, "toggle-deaf", targetDeaf ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        var cmd = ["python3", barCtx.discordCtlScript, subcmd];
        if (arg !== undefined) cmd.push(String(arg));
        Quickshell.execDetached(cmd);
        hubSyncT.restart();
    }

    // Earbuds & 360 Spatial Audio state (0 ms optimistic updates + async RFCOMM/PipeWire dispatch)
    function setEarbudsState(o) {
        var old = barCtx.earbudsState.supportedEq;
        if (old && JSON.stringify(o.supportedEq) === JSON.stringify(old)) o.supportedEq = old;
        barCtx.earbudsState = o;
    }
    function refreshEarbuds() { if (!hubEarbudsProc.running) hubEarbudsProc.running = true; }
    Process {
        id: hubEarbudsProc
        command: ["python3", barCtx.earbudsCtlScript, "status"]
        stdout: StdioCollector {
            onStreamFinished: {
                if (Date.now() - barCtx.lastEarbudsActMs < 1500) return;
                try {
                    var o = JSON.parse(text.trim());
                    if (o && typeof o === "object" && !o.error) barCtx.setEarbudsState(o);
                } catch (e) {}
            }
        }
    }
    function earbudsAction(subcmd, arg) {
        barCtx.lastEarbudsActMs = Date.now();
        var next = Object.assign({}, barCtx.earbudsState);
        if (subcmd === "set-mode") {
            next.noiseControl = String(arg);
            barCtx.earbudsState = next;
            Quickshell.execDetached(["python3", barCtx.earbudsCtlScript, "set-mode", String(arg)]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "set-eq") {
            next.eqPreset = String(arg);
            barCtx.earbudsState = next;
            Quickshell.execDetached(["python3", barCtx.earbudsCtlScript, "set-eq", String(arg)]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-touch") {
            var nextLock = !next.touchLock;
            next.touchLock = nextLock;
            barCtx.earbudsState = next;
            Quickshell.execDetached(["python3", barCtx.earbudsCtlScript, "toggle-touch", nextLock ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-latency") {
            var nextLat = !next.lowLatency;
            next.lowLatency = nextLat;
            barCtx.earbudsState = next;
            Quickshell.execDetached(["python3", barCtx.earbudsCtlScript, "toggle-latency", nextLat ? "1" : "0"]);
            hubSyncT.restart();
            return;
        }
        if (subcmd === "toggle-360") {
            var next360 = !next.spatial360;
            next.spatial360 = next360;
            barCtx.earbudsState = next;
            Quickshell.execDetached(["python3", barCtx.earbudsCtlScript, "toggle-360", next360 ? "1" : "0"]);
            hubSyncT.restart();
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
                    if (o && typeof o === "object" && o.name !== undefined) barCtx.setEarbudsState(o);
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
        if (/secrets were required|no secrets|password/i.test(s)) return "Incorrect password.";
        if (/no network with ssid|not found/i.test(s)) return "Network not found.";
        return s !== "" ? s : "Couldn't join the network.";
    }
    function scanWifi() {
        if (wifiListProc.running) return;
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
        stderr: StdioCollector { onStreamFinished: if (text.trim() !== "") barCtx.btError = text.trim(); }
        onExited: (code, status) => {
            btActionWatchdog.stop();
            barCtx.btBusy = "";
            if (code !== 0 && barCtx.btError === "") barCtx.btError = "Failed to connect to device.";
        }
    }
    Timer {
        id: btActionWatchdog
        interval: 90000
        onTriggered: {
            if (!btActionProc.running) return;
            btActionProc.running = false;
            barCtx.btBusy = "";
            if (barCtx.btError === "") barCtx.btError = "Bluetooth action timed out.";
        }
    }

    // power: a soft-blocked adapter (rfkill, e.g. after Airplane Mode) refuses "power on", so unblock it first
    function hwVolume(d) {
        if (!barCtx.sink || !barCtx.sink.audio) return;
        var v = Math.max(0, Math.min(1, Math.round((barCtx.sink.audio.volume + d) * 100) / 100));
        if (d > 0) barCtx.sink.audio.muted = false;
        barCtx.sink.audio.volume = v;
        barCtx.showOsd("volume", barCtx.sink.audio.muted ? 0 : v);
    }
    function hwMute() {
        if (!barCtx.sink || !barCtx.sink.audio) return;
        barCtx.sink.audio.muted = !barCtx.sink.audio.muted;
        barCtx.showOsd("volume", barCtx.sink.audio.muted ? 0 : barCtx.sink.audio.volume);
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
            Quickshell.execDetached(["sh", "-c", "command -v wl-mirror >/dev/null 2>&1 && exec wl-mirror \"$1\" || notify-send 'Screen Mirroring' 'Install wl-mirror to mirror into a window'", "sh", fm]);
        } else if (tool === "scrcpy") {
            Quickshell.execDetached(["sh", "-c", "command -v scrcpy >/dev/null 2>&1 && exec scrcpy || notify-send 'Screen Mirroring' 'Install scrcpy for phone mirroring'"]);
        } else if (tool === "cast") {
            Quickshell.execDetached(["sh", "-c", "command -v gnome-network-displays >/dev/null 2>&1 && exec gnome-network-displays || notify-send 'Screen Mirroring' 'Install gnome-network-displays for Miracast / Wi-Fi display'"]);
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
        if (Date.now() < barCtx.recGuardUntil) return;          // a double click must not start two recorders
        barCtx.recGuardUntil = Date.now() + 1500;
        if (!barCtx.recording) {
            barCtx.recordFile = Quickshell.env("HOME") + "/Videos/Screen-Recording-" + Qt.formatDateTime(new Date(), "yyyyMMdd-HHmmss") + ".mp4";
            barCtx.recSecs = 0;
            barCtx.recording = true;                            // the glass captures go quiet right away ...
            recStartDelay.restart();                     // ... and the recorder follows once they have
        } else {
            recStartDelay.stop();
            barCtx.recording = false;
            if (barCtx.recRun) {
                // ask the recorder to finish (SIGINT: it writes the end of the file); recRun goes false when it has exited
                Quickshell.execDetached(["sh", "-c", "run=\"${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/macshell}\"; kill -INT \"$(cat \"$run/macbar-recorder.pid\" 2>/dev/null)\" 2>/dev/null || pkill -INT -x wf-recorder"]);
                recKill.restart();
            }
        }
    }
    Timer { id: recKill; interval: 10000; onTriggered: barCtx.recRun = false }      // it did not finish by itself: stop the process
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
        var targets = NotifAiLogic.summaryTargets(barCtx.notifSummaryRows(), NotifAiLogic.SUMMARY_MIN);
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
                pending[target.key] = true;
                barCtx.notifSummaryPending = pending;
                barCtx.notifAi.summarize(target, NotifAiLogic.languageFor(target), function (res) {
                    var pp = {};
                    for (var rk in barCtx.notifSummaryPending) if (rk !== target.key) pp[rk] = barCtx.notifSummaryPending[rk];
                    barCtx.notifSummaryPending = pp;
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
}
