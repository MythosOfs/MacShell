import QtQuick
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "Spotlight.js" as Spotlight

Scope {
    property var barCtx: null
    function updateScreenshotRenameSince() {
        if (!barCtx.settingsReady) return;
        if (!barCtx.screenshotSearchEnabled || !barCtx.screenshotAutoRename) barCtx.screenshotRenameSince = 0;
        else if (barCtx.screenshotRenameSince === 0) barCtx.screenshotRenameSince = Date.now();
    }
    Connections { target: barCtx; function onScreenshotAutoRenameChanged() { updateScreenshotRenameSince(); } }
    Connections { target: barCtx; function onScreenshotSearchEnabledChanged() { updateScreenshotRenameSince(); } }
    // recent files / folders for the Files button (assets/recent-files.sh)
    Process {
        id: recentProc
        command: ["bash", barCtx.recentScript, "40"]
        stdout: StdioCollector { onStreamFinished: {
            var out = [], lines = text.split("\n");
            for (var i = 0; i < lines.length; i++) {
                var f = lines[i].split("\t");
                if (f.length < 3 || f[2] === "") continue;
                out.push({ t: Number(f[0]) || 0, kind: f[1], path: f.slice(2).join("\t") });
            }
            barCtx.recentHits = out;
            barCtx.recentLoading = false;
        } }
        onExited: barCtx.recentLoading = false
    }
    function loadRecents() {
        if (recentProc.running) return;
        barCtx.recentLoading = true;
        recentProc.running = true;
    }
    // folders open in the file manager, AppImages are made executable and started, everything else goes to its default app
    function openWithPath(p) { Quickshell.execDetached(["sh", "-c", "command -v xdg-open >/dev/null && exec xdg-open \"$1\"", "sh", String(p || "")]); }
    function trashPath(p) {
        if (barCtx.hub && barCtx.hub.desktop && typeof barCtx.hub.desktop.trash === "function") { barCtx.hub.desktop.trash(String(p)); return; }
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
        barCtx.showOsd("copy", 1);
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
    function applyFocusWallpaper(path) {
        var p = String(path || "").trim();
        if (!p) return;
        if (p.indexOf("~/") === 0) p = Quickshell.env("HOME") + p.substring(1);
        barCtx.wallpaperVideo = "";
        barCtx.wallpaperPath = p;
        try { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.wallpaperPath = p; } catch (e) {}
        barCtx.wpRun(["sh", "-c", barCtx.awwwScript, "sh", p]);
    }
    function toggleDnd() {
        if (barCtx.focusActiveId !== "" || barCtx.dnd) barCtx.setFocusMode("", false);
        else barCtx.setFocusMode("dnd", false);
    }
    function updateFocusProfile(id, patch) {
        barCtx.focusProfiles = FocusModes.updateProfile(barCtx.focusProfiles, id, patch);
    }
    function evaluateFocusSchedules() {
        var want = FocusModes.scheduledProfileId(barCtx.focusProfiles, new Date());
        if (want === "") {
            barCtx.focusManualOverride = "";
            if (barCtx.focusAutoActive && barCtx.focusActiveId !== "") barCtx.setFocusMode("", true);
            return;
        }
        if (barCtx.focusManualOverride === ("off:" + want)) return;
        if (barCtx.focusManualOverride !== "" && barCtx.focusManualOverride !== want) return;
        if (barCtx.focusActiveId !== want) barCtx.setFocusMode(want, true);
    }
    Timer {
        id: focusSchedTimer
        interval: 60000; repeat: true; triggeredOnStart: true
        running: barCtx.settingsReady && FocusModes.hasAnySchedule(barCtx.focusProfiles)
        onTriggered: barCtx.evaluateFocusSchedules()
    }
    Process {
        id: awakeProc
        command: ["systemd-inhibit", "--what=idle:sleep", "--who=macbar", "--why=Keep Awake", "sleep", "infinity"]
        running: barCtx.keepAwake
    }

    // ═════════════ MENUS ═════════════
    function msep() { return { kind: "sep" }; }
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
    function shotWindow(aw) {
        if (!aw || !aw.at || !aw.size) return;
        var geom = Math.round(aw.at[0]) + "," + Math.round(aw.at[1]) + " " + Math.round(aw.size[0]) + "x" + Math.round(aw.size[1]);
        barCtx.shotFinish(geom, "", {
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
        } else l.push("Class: " + barCtx.activeAppId);
        Quickshell.execDetached(["notify-send", "-a", "macbar", "About " + n, l.join("\n")]);
    }
    function quitActive() {
        var tls = ToplevelManager.toplevels.values, mine = [];
        for (var i = 0; i < tls.length; i++) if (tls[i].appId === barCtx.activeAppId) mine.push(tls[i]);
        var go = function () { for (var j = 0; j < mine.length; j++) { try { if (mine[j]) mine[j].close(); } catch (err) { } } };
        if (barCtx.hub && barCtx.hub.closeQuietly) barCtx.hub.closeQuietly(go); else go();     // live captures pause for a moment first
    }
    function launchActive() {
        var e = barCtx.lookup(barCtx.activeAppId);
        if (e) runEntry(e);
    }
    function clipRefresh() {
        if (barCtx.clipLoading) return;
        barCtx.clipLoading = true;
        clipListProc.running = true;
    }
    Process {
        id: clipListProc
        command: ["sh", "-c", barCtx.clipListCmd]
        stdout: StdioCollector {
            onStreamFinished: {
                barCtx.clipLoading = false;
                if (text.indexOf("@@MISSING@@") === 0) { barCtx.clipState = "missing"; barCtx.clipEntries = []; return; }
                barCtx.clipEntries = barCtx.clipParse(text);
            }
        }
    }
    function clipEntry(id, txt, ts) {
        var en = { id: id, text: txt, kind: "text", title: txt, label: I18n.tr("Text"), host: "", thumb: "", color: "" };
        var m = /^\[\[ binary data ([\d.]+ \w+) (\w+) (\d+x\d+) \]\]$/.exec(txt);
        if (m) {
            en.kind = "image";
            en.title = "Image " + m[3].replace("x", "\u00D7");
            en.label = "Image \u2022 " + m[2].toUpperCase() + " \u2022 " + m[1];
            en.thumb = FileUrl.fromPath(barCtx.clipDir + "/clip/" + id + ".img");
        } else if (/^(https?|ftp):\/\/\S+$/i.test(txt) || /^www\.\S+\.\S+$/i.test(txt)) {
            en.kind = "url";
            en.host = txt.replace(/^[a-z]+:\/\//i, "").split(/[\/?#]/)[0];
            en.label = "URL \u2022 " + en.host;
        } else if (/^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(txt)) {
            en.kind = "color";
            en.color = txt;
            en.label = "Color";
        }
        var w = barCtx.clipWhen(ts);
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
    function clipPick(en, paste) {
        var id = parseInt(en.id);
        if (isNaN(id)) return;
        barCtx.sh("cliphist decode " + id + " | wl-copy");
        if (paste === undefined ? barCtx.clipAutoPaste : paste) pasteSoon();
    }
    // a clipboard entry dropped on the desktop: open it (image → viewer, URL → browser, text → editor)
    function clipDelete(en) {
        if (!en) return;
        var id = parseInt(en.id);
        if (isNaN(id)) return;
        barCtx.clipEntries = barCtx.clipEntries.filter(function (x) { return x.id !== en.id; });
        barCtx.sh("printf '%s\\t\\n' " + id + " | cliphist delete; rm -f \"$HOME/.cache/macbar/clip/" + id + ".img\"");
    }
    function clipClear() {
        barCtx.clipEntries = [];
        barCtx.sh("cliphist wipe; rm -f \"$HOME/.cache/macbar/clip-times\" \"$HOME/.cache/macbar/clip/\"*");
    }
    // paste into the app that had focus before Spotlight (terminals paste with Ctrl+Shift+V)
    function pasteSoon() {
        barCtx.pasteFn = appKind(barCtx.activeAppId) === "terminal" ? barCtx.keys(["ctrl", "shift"], "v") : barCtx.keys(["ctrl"], "v");
        pasteTimer.restart();
    }
    Timer { id: pasteTimer; interval: 230; onTriggered: if (barCtx.pasteFn) barCtx.pasteFn() }

    // emoji: search by name / keyword, categories, recents
    // Data comes from the system's own Unicode files when they exist (emoji-test.txt = every emoji with its official name and
    // category, CLDR annotations = search keywords), so it always matches your installed emoji font. EmojiData.js is the fallback.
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
        barCtx.emojiList = list;
        barCtx.emojiSource = "system";
    }
    function emojiItems(q, cat) {
        var L = barCtx.emojiList, out = [], i;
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
            for (i = 0; i < barCtx.emojiRecent.length; i++) if (barCtx.emojiIndex[barCtx.emojiRecent[i]]) out.push(barCtx.emojiIndex[barCtx.emojiRecent[i]]);
            return out;
        }
        for (i = 0; i < L.length; i++) if (L[i][3] === cat - 1) out.push(L[i]);
        return out;
    }
    function emojiPick(en, paste) {
        if (!en) return;
        var r = [en[0]];
        for (var i = 0; i < barCtx.emojiRecent.length && r.length < 24; i++) if (barCtx.emojiRecent[i] !== en[0]) r.push(barCtx.emojiRecent[i]);
        barCtx.emojiRecent = r;
        Quickshell.execDetached(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", en[0]]);
        if (paste === undefined ? barCtx.clipAutoPaste : paste) pasteSoon();
    }

    // the MacShell logo: the icon of MacShell's own windows in the Alt+Tab switcher
    function appSearchSection(q) {
        var r = barCtx.searchApps(q);
        return r.length > 0 ? [{ name: "Top Hits", apps: r }] : [];
    }
    function launchAppNew(e) {
        if (!e) return;
        var cmd = [];
        try { cmd = e.command ? Array.prototype.slice.call(e.command) : []; } catch (err) { cmd = []; }
        if (cmd.length > 0) Quickshell.execDetached(cmd);
        else barCtx.launchApp(e);
    }
    // Quickshell's DesktopEntry.execute() ignores Terminal=true, so TUI apps (htop, btop, ncdu, ...) started and died at once.
    // Those entries are run inside the configured terminal instead ("$@" keeps every argument intact, no quoting issues).
    function runEntry(e) {
        if (!e) return;
        var cmd = [];
        try { cmd = e.command ? Array.prototype.slice.call(e.command) : []; } catch (err) { cmd = []; }
        if (e.runInTerminal === true && cmd.length > 0) {
            var t = (barCtx.terminal || "").trim() !== "" ? barCtx.terminal : "kitty";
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
    function appRunner(e) { return function () { barCtx.launchApp(e); }; }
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
            run: (function (p) { return function () { barCtx.openPath(p); }; })(path)
        };
    }
}
