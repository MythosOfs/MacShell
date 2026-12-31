import QtQuick
import Qt.labs.folderlistmodel
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl
import "SearchCore.js" as SearchCore
import "FocusModes.js" as FocusModes
import "Spotlight.js" as Spotlight
import "MenuBar.js" as MenuBar
import "WindowMgmt.js" as WM

Scope {
    property var barCtx: null
    // Icons lying directly in ~/.local/share/icons (AppImages put them there): the icon theme spec has them as the last
    // fallback, but Qt only searches theme folders and /usr/share/pixmaps. They join
    // the bar's freshIcons (name -> file), .png before .svg before .xpm; an icon told by the app installer wins.
    readonly property string looseIconDir: (Quickshell.env("XDG_DATA_HOME") || (Quickshell.env("HOME") || "") + "/.local/share") + "/icons"
    property var looseIcons: ({})
    FolderListModel {
        id: looseIconModel
        folder: FileUrl.fromPath(looseIconDir)
        nameFilters: ["*.png", "*.svg", "*.xpm"]
        showDirs: false
        onStatusChanged: if (status === FolderListModel.Ready) readLooseIcons()
        onCountChanged: if (status === FolderListModel.Ready) readLooseIcons()
    }
    function readLooseIcons() {
        var m = {};
        for (var i = 0; i < looseIconModel.count; i++) {
            var f = String(looseIconModel.get(i, "filePath")), n = f.substring(looseIconDir.length + 1);
            // without the folder the model lists the working directory instead
            if (f !== looseIconDir + "/" + n) continue;
            var base = n.slice(0, -4);
            if (!m[base] || n.slice(-4) < m[base].slice(-4)) m[base] = f;
        }
        var all = Object.assign({}, barCtx.freshIcons);
        for (var k in looseIcons) if (all[k] === looseIcons[k]) delete all[k];
        barCtx.freshIcons = Object.assign({}, m, all);
        looseIcons = m;
    }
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
        if (barCtx.wpIsVideo(p)) {
            barCtx.wallpaperVideo = p;
            barCtx.wpRun([barCtx.setwallScript, p]);
            return;
        }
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
        // the choice made by hand counts until its schedule has ended once, also while the shell was off or asleep
        for (var t = Date.now(), n = 0; barCtx.focusManualOverride !== "" && t > barCtx.focusOverrideAt; t -= 60000)
            if (++n > 1440 || FocusModes.scheduledProfileId(barCtx.focusProfiles, new Date(t)) === "") barCtx.focusManualOverride = "";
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
        running: barCtx.settingsReady && (barCtx.focusAutoActive || FocusModes.hasAnySchedule(barCtx.focusProfiles))
        onTriggered: evaluateFocusSchedules()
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
            l.push(I18n.tr("Class") + ": " + aw["class"]);
            l.push("PID: " + aw.pid);
            if (aw.workspace) l.push(I18n.tr("Workspace") + ": " + aw.workspace.name);
            if (aw.title) l.push(I18n.tr("Title") + ": " + aw.title);
        } else l.push(I18n.tr("Class") + ": " + barCtx.activeAppId);
        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("About ") + n, l.join("\n")]);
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
        command: ["sh", "-c", clipListCmd]
        stdout: StdioCollector {
            onStreamFinished: {
                barCtx.clipLoading = false;
                if (text.indexOf("@@MISSING@@") === 0) { barCtx.clipState = "missing"; barCtx.clipEntries = []; return; }
                barCtx.clipEntries = clipParse(text);
            }
        }
    }
    function clipEntry(id, txt, ts) {
        var en = { id: id, text: txt, kind: "text", title: txt, label: I18n.tr("Text"), host: "", thumb: "", color: "" };
        var m = /^\[\[ binary data ([\d.]+ \w+) (\w+) (\d+x\d+) \]\]$/.exec(txt);
        if (m) {
            en.kind = "image";
            en.title = I18n.tr("Image") + " " + m[3].replace("x", "\u00D7");
            en.label = I18n.tr("Image") + " \u2022 " + m[2].toUpperCase() + " \u2022 " + m[1];
            en.thumb = FileUrl.fromPath(barCtx.clipDir + "/clip/" + id + ".img");
        } else if (/^(https?|ftp):\/\/\S+$/i.test(txt) || /^www\.\S+\.\S+$/i.test(txt)) {
            en.kind = "url";
            en.host = txt.replace(/^[a-z]+:\/\//i, "").split(/[\/?#]/)[0];
            en.label = "URL \u2022 " + en.host;
        } else if (/^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(txt)) {
            en.kind = "color";
            en.color = txt;
            en.label = I18n.tr("Color");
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
        // decode to a file first: a failed decode must not empty the clipboard
        copyThenPaste(["sh", "-c", "f=$(mktemp -p \"${XDG_RUNTIME_DIR:?}\") || exit 1; timeout 10 cliphist decode \"$1\" > \"$f\" && [ -s \"$f\" ] && wl-copy < \"$f\"; r=$?; rm -f \"$f\"; exit $r", "sh", String(id)],
                      paste === undefined ? barCtx.clipAutoPaste : paste);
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
    Timer { id: pasteTimer; interval: 230; onTriggered: pasteIfReady() }
    // The paste waits for the copy, so a slow decode cannot paste the previous clipboard; a newer copy replaces a waiting one.
    property var copyNext: null
    property bool copyBusy: false
    function copyThenPaste(argv, paste) {
        barCtx.pasteFn = null;
        pasteTimer.stop();
        copyNext = argv;
        if (!copyBusy) copyStart();
        if (paste) pasteSoon();
    }
    function copyStart() {
        copyBusy = true;
        copyProc.command = copyNext;
        copyNext = null;
        copyProc.running = true;
    }
    function copyDone(ok) {
        if (copyNext) { Qt.callLater(copyStart); return; }
        copyBusy = false;
        if (ok) { pasteIfReady(); return; }
        barCtx.pasteFn = null;
        Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("Copy failed"), I18n.tr("The clipboard was not changed.")]);
    }
    function pasteIfReady() {
        if (copyBusy || pasteTimer.running || !barCtx.pasteFn) return;
        var fn = barCtx.pasteFn;
        barCtx.pasteFn = null;
        fn();
    }
    Process { id: copyProc; onExited: (exitCode, exitStatus) => copyDone(exitCode === 0 && exitStatus === 0) }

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
        copyThenPaste(["sh", "-c", "printf %s \"$1\" | wl-copy", "sh", en[0]], paste === undefined ? barCtx.clipAutoPaste : paste);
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
    // System Settings panes and Spotlight actions with their search text, rebuilt when the language or a state they show
    // changes instead of for every key
    readonly property var paneIndex: barCtx.hub && barCtx.hub.dock ? SearchCore.buildPaneIndex(barCtx.hub.dock.settingsPanes, I18n.tr) : []
    readonly property var actionList: buildActions()
    function settingsItems(q, limit) {
        var s = (q || "").trim().toLowerCase();
        if (s.length < 2) return [];
        var dock = barCtx.hub && barCtx.hub.dock;
        if (!dock || dock.settingsEnabled === false || !dock.settingsPanes) return [];
        var hits = [], i;
        var norm = s.replace(/-/g, "");
        if (norm.length < 2) return [];
        var word = " " + s, startsS = function (w) { return w.indexOf(s) === 0; };
        for (i = 0; i < paneIndex.length; i++) {
            var it = paneIndex[i], de = it.de, sc = 0;
            if (it.n === s || it.t === s || it.nh === norm || it.th === norm) sc = 100;
            else if (it.n.indexOf(s) === 0 || it.t.indexOf(s) === 0 || it.nh.indexOf(norm) === 0 || it.th.indexOf(norm) === 0) sc = 80;
            else if (it.nw.indexOf(word) >= 0 || it.tw.indexOf(word) >= 0) sc = 65;
            else if (de.indexOf(s) >= 0) sc = 60;
            else if (s.length >= 4 && de.length > 0 && de[0].indexOf(s) === 0) sc = 55; // the first word names the pane itself
            else if (it.n.indexOf(s) >= 0 || it.t.indexOf(s) >= 0) sc = 50;
            else if (it.kw.indexOf(word) >= 0) sc = 40;
            else if (s.length >= 4 && de.some(startsS)) sc = 40;
            else if (s.length >= 3 && it.kw.indexOf(s) >= 0) sc = 25;
            if (sc > 0) hits.push({ p: it.p, label: it.label, s: sc });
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
                run: (function (id) { return function () { barCtx.openSettings(id); }; })(hits[i].p.id)
            });
        }
        return out;
    }
    function buildActions() {
        var all = [
            { title: I18n.tr("Toggle Dark Mode"), en: "Toggle Dark Mode", de: ["dunkel", "dunkelmodus", "dunkler modus", "hell", "erscheinungsbild"], aliases: ["dark", "light", "theme", "appearance"], glyph: "contrast",
              run: function () { barCtx.setAppearance(barCtx.darkMode ? "light" : "dark"); } },
            { title: barCtx.activeFocusProfile ? I18n.tr("Turn Off Focus") : I18n.tr("Toggle Do Not Disturb"), en: barCtx.activeFocusProfile ? "Turn Off Focus" : "Toggle Do Not Disturb", de: ["nicht stören", "fokus"], aliases: ["dnd", "focus"], glyph: "moon",
              run: function () { barCtx.toggleDnd(); } },
            { title: I18n.tr("Mission Control"), en: "Mission Control", de: ["übersicht"], aliases: ["mc", "spaces", "overview"], glyph: "layers",
              run: function () { if (barCtx.hub && barCtx.hub.mc) barCtx.hub.mc.toggleMission(""); } },
            { title: I18n.tr("Toggle Stage Manager"), en: "Toggle Stage Manager", aliases: ["stage", "stagemanager"], glyph: "layers",
              run: function () { barCtx.toggleStageManager(); } },
            { title: I18n.tr("TV Mode"), aliases: ["tv", "tv mode", "tv-modus", "tvmodus", "big screen"],
              sub: barCtx.tvMode ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              glyph: "tv", run: function () { barCtx.toggleTvMode(); } },
            { title: I18n.tr("Show Desktop"), en: "Show Desktop", de: ["schreibtisch"], aliases: ["desktop"], glyph: "folder",
              run: function () { if (barCtx.hub && barCtx.hub.wm) barCtx.hub.wm.toggleRevealDesktop(""); } },
            { title: I18n.tr("Window Left"), en: "Window Left", de: ["fenster links"], aliases: ["window left", "snap left", "left half", "tile left"], glyph: "chevron",
              run: function () { barCtx.snapWindow("left"); } },
            { title: I18n.tr("Window Right"), en: "Window Right", de: ["fenster rechts"], aliases: ["window right", "snap right", "right half", "tile right"], glyph: "chevron",
              run: function () { barCtx.snapWindow("right"); } },
            { title: I18n.tr("Maximize Window"), en: "Maximize Window", de: ["maximieren", "fenster maximieren"], aliases: ["maximize", "maximise", "zoom", "window max"], glyph: "monitor",
              run: function () { barCtx.snapWindow("max"); } },
            { title: I18n.tr("Center Window"), en: "Center Window", de: ["zentrieren", "fenster zentrieren"], aliases: ["center window", "centre window", "window center"], glyph: "layers",
              run: function () { barCtx.snapWindow("center"); } },
            { title: I18n.tr("New Quick Note"), en: "New Quick Note", de: ["schnellnotiz"], aliases: ["quick note", "quicknote"], glyph: "doc",
              run: function () { if (barCtx.hub && barCtx.hub.wm) barCtx.hub.wm.openQuickNote(); } },
            { title: I18n.tr("Open Clock & Timers"), en: "Open Clock & Timers", de: ["uhr", "wecker"], aliases: ["clock", "alarm"], glyph: "clock",
              run: function () { if (barCtx.hub && barCtx.hub.clock) barCtx.hub.clock.open("timers"); } },
            { title: I18n.tr("Time Machine Snapshots"), en: "Time Machine Snapshots", de: ["sicherung"], aliases: ["timemachine", "time machine", "backup", "snapper"], glyph: "clock",
              run: function () { if (barCtx.hub && barCtx.hub.eco) barCtx.hub.eco.openTimeMachine(); } },
            { title: I18n.tr("Finder Companion"), en: "Finder Companion", aliases: ["finder", "files"], glyph: "folder",
              run: function () { if (barCtx.hub && barCtx.hub.eco) barCtx.hub.eco.openFinder(""); } },
            { title: I18n.tr("AirDrop & Continuity"), en: "AirDrop & Continuity", de: ["handy"], aliases: ["airdrop", "continuity", "phone", "scrcpy"], glyph: "airdrop",
              run: function () { if (barCtx.hub && barCtx.hub.eco) barCtx.hub.eco.openContinuity(); } },
            { title: I18n.tr("iPhone Mirroring"), en: "iPhone Mirroring", de: ["bildschirmsynchronisierung"], glyph: "airplay",
              aliases: ["iphone", "ipad", "airplay", "airplay mirroring", "screen mirroring", "mirroring", "uxplay"],
              sub: barCtx.mirrorState === "missing" ? I18n.tr("uxplay not installed \u2013 open Sharing settings")
                   : barCtx.iphoneMirroring ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              run: function () { if (barCtx.mirrorState === "missing") barCtx.openSettings("sharing"); else barCtx.toggleIphoneMirroring(); } },
            { title: I18n.tr("iPhone Control (Bluetooth)"), en: "iPhone Control (Bluetooth)", de: ["iphone steuern", "iphone-steuerung"], glyph: "bluetooth",
              aliases: ["iphone control", "control iphone", "bluetooth mouse", "bluetooth keyboard", "assistivetouch"],
              sub: barCtx.hidState === "unavailable" && !barCtx.iphoneControl ? I18n.tr("Not available \u2013 open Sharing settings")
                   : barCtx.iphoneControl ? I18n.tr("On \u2013 press Return to turn off") : I18n.tr("Off \u2013 press Return to turn on"),
              run: function () { if (barCtx.hidState === "unavailable" && !barCtx.iphoneControl) barCtx.openSettings("sharing"); else barCtx.toggleIphoneControl(); } },
            { title: I18n.tr("Capture Toolbar"), en: "Capture Toolbar", de: ["aufnahmeleiste"], aliases: ["capture", "screenshot bar"], glyph: "search",
              run: function () { if (barCtx.hub && barCtx.hub.capture) barCtx.hub.capture.openToolbar(); } },
            { title: I18n.tr("Activity Monitor"), en: "Activity Monitor", de: ["aktivitätsanzeige", "prozesse"], aliases: ["activity", "processes", "task manager"], glyph: "cpu",
              run: function () { if (barCtx.hub && barCtx.hub.dialogs) barCtx.hub.dialogs.openActivity(); } },
            { title: I18n.tr("Force Quit Applications"), en: "Force Quit Applications", de: ["sofort beenden", "programm beenden", "app beenden"], aliases: ["force quit", "kill"], glyph: "close",
              run: function () { if (barCtx.hub && barCtx.hub.dialogs) barCtx.hub.dialogs.openForceQuit(); } },
            { title: I18n.tr("Screenshot Selection\u2026"), en: "Screenshot Selection\u2026", de: ["bildschirmfoto", "bildschirmausschnitt"], aliases: ["screenshot", "capture"], glyph: "search",
              run: function () { barCtx.shot("sel"); } },
            { title: I18n.tr("Reload Hyprland Config"), en: "Reload Hyprland Config", de: ["neu laden", "konfiguration neu laden"], aliases: ["reload", "reload config", "hyprland reload"], glyph: "restart",
              run: function () { Quickshell.execDetached(["hyprctl", "reload"]); } },
            { title: barCtx.recording ? I18n.tr("Stop Screen Recording") : I18n.tr("Start Screen Recording"), en: barCtx.recording ? "Stop Screen Recording" : "Start Screen Recording", de: ["bildschirmaufnahme", "aufnehmen"], aliases: ["record", "recording"], glyph: "record",
              run: function () { barCtx.toggleRecording(); } },
            { title: I18n.tr("Empty Trash"), en: "Empty Trash", de: ["papierkorb", "papierkorb leeren", "papierkorb entleeren"], aliases: ["trash"], glyph: "close", confirm: true,
              run: function () { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.emptyTrash(); } },
            { title: I18n.tr("Lock Screen"), en: "Lock Screen", de: ["sperren", "bildschirm sperren", "sperrbildschirm"], glyph: "lock", run: function () { barCtx.lockScreen(); } },
            { title: I18n.tr("Sleep"), en: "Sleep", de: ["ruhezustand", "schlafen"], glyph: "moon", run: function () { barCtx.sleepMachine(); } },
            { title: I18n.tr("System Settings\u2026"), en: "System Settings\u2026", de: ["systemeinstellungen"], aliases: ["settings", "system settings", "einstellungen"],
              glyph: "gear", run: function () { barCtx.openSettings(); } },
            { title: I18n.tr("Log Out"), en: "Log Out", de: ["abmelden", "ausloggen"], glyph: "logout", confirm: true, run: function () { barCtx.logOut(); } },
            { title: I18n.tr("Restart"), en: "Restart", de: ["neustart", "neustarten", "neu starten"], glyph: "restart", confirm: true, run: function () { barCtx.sh("systemctl reboot"); } },
            { title: I18n.tr("Shut Down"), en: "Shut Down", de: ["herunterfahren", "ausschalten", "abschalten", "runterfahren"], glyph: "power", confirm: true, run: function () { barCtx.sh("systemctl poweroff"); } }
        ];
        // a connected iPhone: hand it mouse and keyboard (Ctrl+Alt+Esc gives them back)
        if (barCtx.iphoneControl && barCtx.hidState === "running")
            all.push({ title: I18n.tr("Take Control of iPhone"), aliases: ["control iphone", "iphone control"], glyph: "bluetooth",
                       sub: I18n.tr("Mouse and keyboard go to the iPhone \u2013 Ctrl+Alt+Esc gives them back"),
                       run: function () { barCtx.hidSignal("capture"); } });
        // Append user-defined custom Spotlight actions/shortcuts from settings.json
        var custom = (typeof barCtx.spotlightActions !== "undefined" && Array.isArray(barCtx.spotlightActions)) ? barCtx.spotlightActions : [];
        for (var ci = 0; ci < custom.length; ci++) {
            var ca = custom[ci];
            if (!ca || !ca.title || !ca.cmd) continue;
            all.push({
                title: String(ca.title),
                aliases: ca.key ? [String(ca.key).toLowerCase()] : [],
                glyph: "bolt",
                run: (function (c) { return function () { barCtx.sh(c); }; })(String(ca.cmd))
            });
        }
        for (var i = 0; i < all.length; i++) all[i].names = [all[i].title.toLowerCase(), (all[i].en || "").toLowerCase()];
        return all;
    }
    function actionItems(q, prefixOnly) {
        var s = (q || "").trim().toLowerCase(), out = [], none = [];
        var named = function (title) {
            var match = title.indexOf(s);
            // several words name an action without its verb: "dark mode" finds "Toggle Dark Mode"
            return match >= 0 && (!prefixOnly || match === 0 || (s.indexOf(" ") > 0 && title.charAt(match - 1) === " "));
        };
        var germanStart = s.length >= 4 && "bildschirm".indexOf(s) !== 0 ? function (w) { return w.indexOf(s) === 0; } : null;
        for (var i = 0; i < actionList.length; i++) {
            var action = actionList[i];
            var german = action.de || none;
            var preferred = (!!action.aliases && action.aliases.indexOf(s) >= 0) || german.indexOf(s) >= 0;
            // the English title and the start of a German word (from 4 letters on) match in every interface language;
            // "bildschirm" alone means the display, not every action whose name starts with it
            var found = action.names.some(named) || (germanStart !== null && german.some(germanStart));
            if (!preferred && !found) continue;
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
            var t=ts[i], o=t.lastIpcObject||{}, title=String(o.title||t.title||""), cls=String(o["class"]||t.appId||""), app=barCtx.lookup(cls), label=title||app&&app.name||cls;
            if((label+" "+cls+" "+(app?app.name:" ")).toLowerCase().indexOf(s)<0)continue;
            var addr=String(o.address||t.address||""); if(addr!=="" && addr.indexOf("0x")!==0) addr="0x"+addr;
            (function(win,addr,workspace,cl,name,icon){out.push({title:name,sub:I18n.tr("Open Window"),icon:icon||"",glyph:"layers",run:function(){barCtx.swPending={addr:addr,ws:workspace,cls:cl};barCtx.swFocusSoon();}});})(t,addr,o.workspace&&o.workspace.id>0?o.workspace.id:0,cls,label,app?barCtx.iconSrc(app.icon):"");
        }
        return out;
    }
    function fileItems(q) {
        var out = [];
        for (var i = 0; i < barCtx.fileHits.length && out.length < 60; i++) {
            var h = barCtx.fileHits[i];
            if (typeof h === "string") out.push(pathItem(h, false, "", "", 0));
            else if (h && h.path) out.push(pathItem(h.path, !!h.isDir, "", h.snippet || "", h.size || 0));
        }
        return out;
    }
    function recentItems() {
        var out = [];
        for (var i = 0; i < barCtx.recentHits.length && out.length < 40; i++) out.push(pathItem(barCtx.recentHits[i].path, barCtx.recentHits[i].kind === "d", relTime(barCtx.recentHits[i].t)));
        return out;
    }
    function screenshotItems(q) {
        var message;
        if (!barCtx.screenshotSearchEnabled) message = I18n.tr("Enable screenshot search in System Settings");
        else if (!barCtx.screenshotSearchLoaded || q !== barCtx.screenshotSearch.request) message = I18n.tr("Searching screenshots…");
        else if (barCtx.screenshotSearch.hits.length > 0) return barCtx.screenshotSearch.hits.map(function (hit) {
            var item = pathItem(hit.path, false, "");
            if (hit.title) item.title = hit.title;
            if (hit.description) item.sub = hit.description;
            item.icon = FileUrl.fromPath(hit.path);
            item.preview = item.icon;           // hovering the row shows the screenshot larger (shotPeek)
            return item;
        });
        else if (barCtx.screenshotSearch.failed || barCtx.screenshotSearch.indexFailed) message = I18n.tr("Screenshot index unavailable");
        else if (barCtx.screenshotSearch.pending) message = I18n.tr("Searching screenshots…");
        else if (barCtx.screenshotSearch.indexing) message = I18n.tr("Indexing screenshots…");
        else message = I18n.tr("No matching screenshots");
        return [{title: message, sub: I18n.tr("Screenshots"), glyph: "search"}];
    }
    // Spotlight results for one scope chip. "all" (or a typed "file " prefix) is the mixed home list; the other chips list only
    // their kind, with a "No Results" row so the panel and its chips stay on screen when a scope has nothing.
    function scopedItems(q, scope) {
        if (scope === "all" || /^(file|find)\s/i.test(q || "")) return homeItems(q);
        if (scope === "semantic") {
            var sem = (typeof barCtx.spotContent !== "undefined" && barCtx.spotContent) ? barCtx.spotContent.semanticItems("~ " + q, []) : [];
            if (sem.length > 0) return sem;
            var sq = String(q || "").trim(), sc = barCtx.spotContent;
            if (sc && sc.semFailedFor !== "" && sc.semFailedFor === sq)
                return [{ title: I18n.tr("Semantic search unavailable"), sub: I18n.tr("Semantic"), glyph: "search", hint: true, run: function () {} }];
            if (sc && sc.semResultsFor === sq)
                return [{ title: I18n.tr("No Results"), sub: I18n.tr("Semantic"), glyph: "search", hint: true, run: function () {} }];
            return [{ title: I18n.tr("Searching semantically…"), sub: I18n.tr("Semantic"), glyph: "search",
                      hint: true, run: function () {} }];
        }
        var r = scope === "apps" ? barCtx.appItems(q, 12) : scope === "files" ? homeItems("file " + q)
              : scope === "settings" ? settingsItems(q, 12) : actionItems(q);
        return r.length > 0 ? r : [{ title: I18n.tr("No Results"), sub: "", glyph: "search", hint: true, run: function () {} }];
    }
    // Side effects of a Spotlight home query (file search, dictionary lookup, FX rates). They run when the query changes,
    // never from the homeItems result binding: a fetch started there re-ran on every re-evaluation (an endless curl loop
    // for a word without definition, BUG-003; a file search per binding pass, BUG-015).
    function homeQueryEffects(q) {
        if (q === null || q === undefined) return;
        q = String(q);
        if (barCtx.isScreenshotQuery(q) || (typeof barCtx.spotContent !== "undefined" && barCtx.spotContent && barCtx.spotContent.isAsk(q))) return;
        if (/^(file|find)\s+/i.test(q)) {
            var fq = q.trim().toLowerCase().replace(/^(file|find)\s+/, "").trim();
            if (fq !== "") barCtx.updateFileSearch(fq);
            return;
        }
        var calc = Spotlight.parseCalculator(q, barCtx.fxRates);
        if (calc && calc.kind === "currency") barCtx.ensureFxRates();
        var qa = Spotlight.parseQuickAction(q);
        if (qa && qa.kind === "define") barCtx.lookupWord(qa.word);
    }
    function webAskRow(q) {
        return { title: I18n.tr("Ask “") + q.trim() + "”", sub: I18n.tr("Web · Return to open"), glyph: "search", ask: true,
                 run: function () { Quickshell.execDetached(["xdg-open", "https://search.brave.com/search?q=" + encodeURIComponent(q.trim())]); } };
    }
    function exactHomeHit(q) {
        var k = String(q || "").trim().toLowerCase();
        if (k === "") return false;
        var apps = barCtx.searchApps(q);
        if (apps && apps.length > 0 && String(apps[0].name || "").trim().toLowerCase() === k) return true;
        var calc = (typeof Spotlight !== "undefined") ? Spotlight.parseCalculator(q, typeof barCtx.fxRates !== "undefined" ? barCtx.fxRates : null, Qt.locale().decimalPoint) : null;
        if (calc) return true;
        if ((typeof Spotlight !== "undefined") && Spotlight.parseQuicklink(q, barCtx.spotlightQuicklinks)) return true;
        if ((typeof Spotlight !== "undefined") && Spotlight.findSnippet(q, barCtx.spotlightSnippets)) return true;
        return false;
    }
    function homeItems(q) {
        var out = [], s = (q || "").trim().toLowerCase();
        if (barCtx.isScreenshotQuery(q)) return screenshotItems(q);
        var sc = (typeof barCtx.spotContent !== "undefined" && barCtx.spotContent) ? barCtx.spotContent : null;
        var naturalAsk = sc && typeof sc.isNaturalAsk === "function" && sc.isNaturalAsk(q);
        if (sc && (sc.isExplicitAsk(q) || (naturalAsk && !exactHomeHit(q)))) {
            var askRows = sc.askItems(q);
            // Natural sentences offer Shell AI first, but keep the web row reachable at the end.
            if (naturalAsk && !sc.isExplicitAsk(q) && s.length > 0) askRows = askRows.concat([webAskRow(q)]);
            return askRows;
        }
        if (/^(file|find)\s+/i.test(q || "")) {
            var fq=s.replace(/^(file|find)\s+/,"").trim();
            if (fq === "") {
                out = recentItems();
                if (out.length === 0) out.push({title:barCtx.recentLoading?I18n.tr("Loading recent files…"):I18n.tr("No recent files"),sub:I18n.tr("Files"),glyph:"folder",hint:true,run:function(){}});
                return out;
            }
            out=fileItems(fq); if(out.length===0) out.push({title:barCtx.fileSearchPending?I18n.tr("Searching files…"):I18n.tr("No matching files"),sub:I18n.tr("Files"),glyph:"folder",hint:true,run:function(){}});
            return out;
        }
        if(s.length>0) out=barCtx.appItems(q,4);
        // Inline calculator card (currency, units, dimensions, percent, plain math) from the one shared parser.
        // Its row carries the split-view card so the preview pane shows the result while the list keeps its width for rows.
        var calc = (typeof Spotlight !== "undefined") ? Spotlight.parseCalculator(q, typeof barCtx.fxRates !== "undefined" ? barCtx.fxRates : null, Qt.locale().decimalPoint, I18n.tr) : null;
        if (calc) {
            out.unshift({
                title: calc.valueText,
                sub: I18n.tr("Calculator") + " \u00b7 " + calc.detail + " \u00b7 " + I18n.tr("Return copies"),
                glyph: calc.kind === "unit" || calc.kind === "currency" ? "link" : "search",
                card: calc.card,
                actionValue: calc.copy,
                run: (function (val) { return function () { barCtx.copyWithFeedback(val); }; })(calc.copy)
            });
        }
        // Snippets: "snip signature" expands a saved text snippet; Return copies it, the action panel pastes it
        var snip = (typeof Spotlight !== "undefined") ? Spotlight.findSnippet(q, barCtx.spotlightSnippets) : null;
        if (snip) {
            out.unshift({
                title: snip.name + " \u2014 " + snip.text.replace(/\s+/g, " ").substring(0, 80),
                sub: I18n.tr("Snippet") + " \u00b7 " + I18n.tr("Return copies"),
                glyph: "doc",
                snippetText: snip.text,
                card: { kind: "snippet", title: snip.name, subtitle: I18n.tr("Snippet"), body: snip.text },
                actionValue: snip.text,
                run: (function (t) { return function () { barCtx.copyWithFeedback(t); }; })(snip.text)
            });
        }
        // Quicklinks / bangs: "g cats" opens the search, "gh <repo>" GitHub, ... a bare key shows what it would open
        var ql = (typeof Spotlight !== "undefined") ? Spotlight.parseQuicklink(q, barCtx.spotlightQuicklinks) : null;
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
                    run: (function (ms, lbl) { return function () { if (barCtx.hub && barCtx.hub.clock) barCtx.hub.clock.startTimer(ms, lbl); }; })(qa.ms, qa.label)
                });
            } else if (qa.kind === "note") {
                out.unshift({
                    title: I18n.tr("Add Note") + ": " + qa.text,
                    sub: I18n.tr("Quick Key \u00b7 Quick Note"),
                    glyph: "doc",
                    run: (function (txt) {
                        return function () {
                            if (barCtx.hub) barCtx.hub.addQuickNote(txt);
                        };
                    })(qa.text)
                });
            } else if (qa.kind === "remind") {
                out.unshift({
                    title: I18n.tr("Save as Note") + ": " + qa.text,
                    sub: I18n.tr("Quick Key \u00b7 Saved without an alarm"),
                    glyph: "doc",
                    run: (function (txt) {
                        return function () {
                            Quickshell.execDetached(["sh", "-c", "mkdir -p \"$HOME/.config/macbar\" && printf '%s  %s\\n' \"$(date '+%Y-%m-%d %H:%M')\" \"$1\" >> \"$HOME/.config/macbar/reminders.txt\" && notify-send -a macbar \"$2\" \"$1\"", "sh", txt, I18n.tr("Saved as Note")]);
                        };
                    })(qa.text)
                });
            } else if (qa.kind === "focus") {
                var ft = qa.target;
                if (ft === "off" || ft === "none") {
                    out.unshift({ title: I18n.tr("Turn Off Focus"), sub: I18n.tr("Focus Mode"), glyph: "moon", run: function () { barCtx.setFocusMode("", false); } });
                } else {
                    for (var fpi = 0; fpi < barCtx.focusProfiles.length; fpi++) {
                        var fp = barCtx.focusProfiles[fpi];
                        if (!ft || fp.id.indexOf(ft) >= 0 || fp.name.toLowerCase().indexOf(ft) >= 0) {
                            out.unshift({
                                title: I18n.tr("Enable Focus") + ": " + I18n.tr(fp.name),
                                sub: I18n.tr("Focus Mode"),
                                glyph: fp.glyph || "moon",
                                run: (function (fid) { return function () { barCtx.setFocusMode(fid, false); }; })(fp.id)
                            });
                        }
                    }
                }
            } else if (qa.kind === "define") {
                var dr = barCtx.dictResult;
                var defBody = dr ? dr.defs.map(function (d) { return (d.pos ? ("(" + d.pos + ") ") : "") + d.text; }).join("\n\n")
                                 : (barCtx.dictPending ? I18n.tr("Looking up definition\u2026") : I18n.tr("No definition found"));
                out.unshift({
                    title: dr ? (dr.word + (dr.phonetic ? "  " + dr.phonetic : "")) : (I18n.tr("Define") + " " + qa.word),
                    sub: dr && dr.defs.length > 0 ? dr.defs[0].text : I18n.tr("Dictionary"),
                    glyph: "doc",
                    card: { kind: "dictionary", title: dr ? dr.word : qa.word, subtitle: dr ? (dr.phonetic || I18n.tr("Dictionary")) : I18n.tr("Dictionary"), body: defBody },
                    run: (function (txt) { return function () { Quickshell.execDetached(["wl-copy", "--", txt]); }; })(defBody)
                });
            } else if (qa.kind === "weather") {
                var wgt = barCtx.hub && barCtx.hub.widgets ? barCtx.hub.widgets : null;
                var wTitle = (wgt && wgt.wxReady) ? (wgt.wxCity + " \u00b7 " + Math.round(wgt.wxTemp) + "\u00b0") : I18n.tr("Weather");
                var wSub = (wgt && wgt.wxReady && wgt.wxInfo) ? (I18n.tr(wgt.wxInfo.t) + " \u00b7 " + I18n.tr("H:") + Math.round(wgt.wxHi) + "\u00b0 " + I18n.tr("L:") + Math.round(wgt.wxLo) + "\u00b0") : I18n.tr("Current weather");
                out.unshift({
                    title: wTitle, sub: wSub, glyph: "sun",
                    card: { kind: "weather", title: wTitle, subtitle: wSub, body: (wgt && wgt.wxReady) ? (I18n.tr("Location") + ": " + wgt.wxCity + "\n" + I18n.tr("Temperature") + ": " + Math.round(wgt.wxTemp) + "\u00b0\n" + I18n.tr("High / Low") + ": " + Math.round(wgt.wxHi) + "\u00b0 / " + Math.round(wgt.wxLo) + "\u00b0") : I18n.tr("Weather widget data loading\u2026") },
                    run: function () { Quickshell.execDetached(["xdg-open", "https://wttr.in"]); }
                });
            } else if (qa.kind === "stock") {
                var sym = qa.symbol;
                var ex = barCtx.hub && barCtx.hub.widgets && barCtx.hub.widgets.extra ? barCtx.hub.widgets.extra : null;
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
                    card: { kind: "stock", title: sym, subtitle: stTitle, body: foundSt ? (I18n.tr("Symbol") + ": " + sym + "\n" + I18n.tr("Price") + ": " + foundSt.price + "\n" + I18n.tr("Change") + ": " + foundSt.chg) : I18n.tr("Press Return to open %1 on Yahoo Finance.").replace("%1", () => sym) },
                    run: (function (sy) { return function () { Quickshell.execDetached(["xdg-open", "https://finance.yahoo.com/quote/" + encodeURIComponent(sy)]); }; })(sym)
                });
            }
        }
        var acts=actionItems(q,true);
        if(acts.length>0 && acts[0].preferred) out.unshift(acts.shift());
        var wins=windowItems(q); for(var j=0;j<wins.length&&out.length<6;j++)out.push(wins[j]);
        var cont=(typeof barCtx.spotContent !== "undefined" && barCtx.spotContent) ? barCtx.spotContent.items(q, out) : []; for(var ci=0;ci<cont.length&&ci<4&&out.length<6;ci++)out.push(cont[ci]);
        var prefs=settingsItems(q,3);
        var actCap=6;
        if(prefs.length>0){
            actCap=5;
            var fitActs=Math.min(acts.length,Math.max(0,6-out.length));
            if(out.length+fitActs>5) out=out.slice(0,5-fitActs);
        }
        // "bildschirm" on its own means the display: its pane comes before "Bildschirmfoto" and "Bildschirmaufnahme"
        if(s.length>=4 && "bildschirm".indexOf(s)===0 && prefs.length>0){ out.push(prefs.shift()); actCap=6; }
        for(var k=0;k<acts.length&&out.length<actCap;k++)out.push(acts[k]);
        for(var p=0;p<prefs.length&&out.length<6;p++)out.push(prefs[p]);
        // Natural sentences with an exact app/calculator/file hit keep that hit at #1 and still offer Shell AI + web.
        if(s.length>0) { out=out.slice(0, naturalAsk ? 6 : 7); if (naturalAsk) out.push(sc.askItems(q)[0]); out.push(webAskRow(q)); }
        return out.slice(0,8);
    }
    function sendFileSearchQuery(q) {
        if (!q || q.length === 0) return;
        barCtx.fileSearchFor = q;
        barCtx.fileSearchPending = true;
        var nextId = Math.max(Number(barCtx.fileSearchReqSeq) || 0, Number(barCtx.spPreviewReqSeq) || 0) + 1;
        barCtx.fileSearchReqSeq = nextId;
        barCtx.spPreviewReqSeq = nextId;
        barCtx.fileSearchActiveReqId = nextId;
        barCtx.lazyIds.spotSearchIdleTimer.restart();
        try {
            barCtx.lazyIds.fileSearchProc.write(JSON.stringify({ id: barCtx.fileSearchActiveReqId, op: "search", query: q }) + "\n");
        } catch (e) {
            barCtx.fileSearchClientReady = false;
            barCtx.spPreviewClientReady = false;
            barCtx.fileSearchPending = false;
            if (barCtx.lazyIds.fileSearchProc.running) barCtx.lazyIds.fileSearchProc.running = false;
        }
    }
    function dispatchFileSearch() {
        if (barCtx.fileQuery.length === 0) return;
        if (barCtx.fileSearchFailedFor === barCtx.fileQuery && barCtx.fileSearchFailCount >= 3) {
            barCtx.fileSearchPending = false;
            return;
        }
        barCtx.lazyIds.spotSearchIdleTimer.restart();
        if (!barCtx.fileSearchUseClient) {
            if (!barCtx.lazyIds.fileSearchFallbackProc.running) {
                barCtx.fileSearchFor = barCtx.fileQuery;
                barCtx.fileSearchGotLine = false;
                barCtx.fileSearchPending = true;
                barCtx.lazyIds.fileSearchFallbackProc.running = true;
            }
            return;
        }
        barCtx.fileSearchFor = barCtx.fileQuery;
        barCtx.fileSearchPending = true;
        if (!barCtx.lazyIds.fileSearchProc.running) {
            barCtx.fileSearchStopping = false;
            barCtx.spPreviewStopping = false;
            barCtx.fileSearchClientReady = false;
            barCtx.spPreviewClientReady = false;
            barCtx.fileSearchGotLine = false;
            barCtx.spPreviewGotLine = false;
            barCtx.fileSearchPendingQuery = barCtx.fileQuery;
            barCtx.lazyIds.fileSearchProc.running = true;
            return;
        }
        if (!barCtx.fileSearchClientReady) {
            barCtx.fileSearchPendingQuery = barCtx.fileQuery;
            return;
        }
        barCtx.sendFileSearchQuery(barCtx.fileQuery);
    }
    function applyFileSearchHits(a) {
        if (barCtx.fileQuery.length === 0) { barCtx.fileHits = []; barCtx.fileSearchPending = false; return; }
        if (barCtx.fileSearchFor === barCtx.fileQuery) { barCtx.fileHits = a; barCtx.fileSearchPending = false; }
        else {
            if (barCtx.fileSearchFor.length > 0 && barCtx.fileQuery.toLowerCase().indexOf(barCtx.fileSearchFor.toLowerCase()) === 0 && a.length > 0) barCtx.fileHits = a;
            if (barCtx.fileSearchUseClient && barCtx.fileSearchClientReady) barCtx.sendFileSearchQuery(barCtx.fileQuery);
            else barCtx.lazyIds.fileDebounce.restart();
        }
    }
    function handleFileSearchLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        barCtx.fileSearchGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (Array.isArray(msg)) {
            barCtx.fileSearchFailCount = 0;
            barCtx.fileSearchFailedFor = "";
            barCtx.applyFileSearchHits(msg);
            return;
        }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            if (barCtx.fileSearchStopping || barCtx.spPreviewStopping) return;
            barCtx.fileSearchClientReady = true;
            barCtx.spPreviewClientReady = true;
            barCtx.fileSearchFailCount = 0;
            barCtx.spPreviewFailCount = 0;
            var pq = barCtx.fileSearchPendingQuery || "";
            barCtx.fileSearchPendingQuery = "";
            if (pq.length > 0) barCtx.sendFileSearchQuery(pq);
            var pp = barCtx.spPreviewPendingPath || "";
            barCtx.spPreviewPendingPath = "";
            if (pp && Spotlight.fileKindFromPath(pp, false) !== "image") barCtx.sendSpotPreview(pp);
            return;
        }
        if (msg.op === "preview") return;
        if (msg.id !== undefined && Number(msg.id) !== Number(barCtx.fileSearchActiveReqId)) return;
        if (msg.ok === true && Array.isArray(msg.result)) {
            barCtx.fileSearchFailCount = 0;
            barCtx.fileSearchFailedFor = "";
            // partial: the complete answer follows under the same id
            if (msg.partial === true && msg.result.length === 0) return;
            barCtx.applyFileSearchHits(msg.result);
            if (msg.partial === true) barCtx.fileSearchPending = true;
        } else {
            barCtx.fileSearchPending = false;
        }
    }
    function handleSpotlightClientLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (Array.isArray(msg)) { barCtx.handleFileSearchLine(s); return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.type === "ready") {
            barCtx.fileSearchGotLine = true;
            barCtx.spPreviewGotLine = true;
            barCtx.handleFileSearchLine(s);
            return;
        }
        var id = msg.id === undefined ? -1 : Number(msg.id);
        var op = msg.op || msg.cmd || "";
        if (op === "preview" || (Number(barCtx.spPreviewActiveReqId) > 0 && id === Number(barCtx.spPreviewActiveReqId))) {
            barCtx.spPreviewGotLine = true;
            barCtx.handleSpotPreviewLine(s);
            return;
        }
        barCtx.fileSearchGotLine = true;
        barCtx.handleFileSearchLine(s);
    }
    function updateFileSearch(q) {
        q = String(q || "");
        if (q === barCtx.fileQuery) return;
        var prev = barCtx.fileQuery;
        barCtx.fileQuery = q;
        if (q.length === 0) { barCtx.fileHits = []; barCtx.fileSearchPending = false; barCtx.lazyIds.fileDebounce.stop(); return; }
        // Stale-while-revalidate: keep previous hits visible while refining/backspacing instead of flashing empty
        var ql = q.toLowerCase(), pl = prev.toLowerCase();
        if (pl === "" || (ql.indexOf(pl) !== 0 && pl.indexOf(ql) !== 0)) barCtx.fileHits = [];
        barCtx.fileSearchPending = true;
        barCtx.lazyIds.fileDebounce.restart();
    }
    function sendSpotPreview(p) {
        if (!p) return;
        barCtx.spPreviewForPath = p;
        var nextId = Math.max(Number(barCtx.fileSearchReqSeq) || 0, Number(barCtx.spPreviewReqSeq) || 0) + 1;
        barCtx.fileSearchReqSeq = nextId;
        barCtx.spPreviewReqSeq = nextId;
        barCtx.spPreviewActiveReqId = nextId;
        barCtx.spPreviewInFlight = true;
        barCtx.lazyIds.spotSearchIdleTimer.restart();
        try {
            barCtx.lazyIds.fileSearchProc.write(JSON.stringify({ id: barCtx.spPreviewActiveReqId, op: "preview", path: p }) + "\n");
        } catch (e) {
            barCtx.spPreviewInFlight = false;
            barCtx.fileSearchClientReady = false;
            barCtx.spPreviewClientReady = false;
            if (barCtx.lazyIds.fileSearchProc.running) barCtx.lazyIds.fileSearchProc.running = false;
        }
    }
    function handleSpotPreviewLine(line) {
        var s = String(line || "").trim();
        if (!s) return;
        barCtx.spPreviewGotLine = true;
        var msg = null;
        try { msg = JSON.parse(s); } catch (e) { return; }
        if (!msg || typeof msg !== "object" || Array.isArray(msg)) return;
        if (msg.type === "ready") {
            if (barCtx.fileSearchStopping || barCtx.spPreviewStopping) return;
            barCtx.fileSearchClientReady = true;
            barCtx.spPreviewClientReady = true;
            barCtx.fileSearchFailCount = 0;
            barCtx.spPreviewFailCount = 0;
            var pq = barCtx.fileSearchPendingQuery || "";
            barCtx.fileSearchPendingQuery = "";
            if (pq.length > 0) barCtx.sendFileSearchQuery(pq);
            var pp = barCtx.spPreviewPendingPath || "";
            barCtx.spPreviewPendingPath = "";
            if (pp && Spotlight.fileKindFromPath(pp, false) !== "image") barCtx.sendSpotPreview(pp);
            return;
        }
        if (msg.op === "search") return;
        if (msg.id !== undefined && Number(msg.id) !== Number(barCtx.spPreviewActiveReqId)) return;
        if (!barCtx.spPreviewUseClient) {
            barCtx.spPreviewInFlight = false;
            if ((barCtx.spPreviewForPath || barCtx.spPreviewPath) === barCtx.spPreviewPath) barCtx.spPreviewData = msg;
            return;
        }
        barCtx.spPreviewInFlight = false;
        barCtx.spPreviewFailCount = 0;
        barCtx.spPreviewFailedPath = "";
        if ((barCtx.spPreviewForPath || barCtx.spPreviewPath) === barCtx.spPreviewPath) {
            barCtx.spPreviewData = (msg.ok === true && msg.result && typeof msg.result === "object")
                ? msg.result : { ok: false, text: "" };
        } else if (barCtx.spPreviewPath && Spotlight.fileKindFromPath(barCtx.spPreviewPath, false) !== "image") {
            barCtx.sendSpotPreview(barCtx.spPreviewPath);
        }
    }
    function stopSpotlightSearchClients() {
        barCtx.lazyIds.fileDebounce.stop();
        barCtx.lazyIds.fileSearchRetryTimer.stop();
        barCtx.lazyIds.spPreviewRetryTimer.stop();
        barCtx.lazyIds.spotSearchIdleTimer.stop();
        barCtx.fileSearchPending = false;
        barCtx.fileSearchPendingQuery = "";
        barCtx.spPreviewPendingPath = "";
        barCtx.spPreviewInFlight = false;
        if (barCtx.lazyIds.fileSearchProc.running) {
            barCtx.fileSearchStopping = true;
            barCtx.spPreviewStopping = true;
            barCtx.fileSearchClientReady = false;
            barCtx.spPreviewClientReady = false;
            barCtx.lazyIds.fileSearchProc.running = false;
        }
        if (barCtx.lazyIds.fileSearchFallbackProc.running) barCtx.lazyIds.fileSearchFallbackProc.running = false;
    }
    // started when Spotlight opens, so the first keystroke finds the client ready
    function prewarmSpotlightSearch() {
        if (!barCtx.fileSearchUseClient || barCtx.lazyIds.fileSearchProc.running) return;
        barCtx.fileSearchStopping = false;
        barCtx.spPreviewStopping = false;
        barCtx.fileSearchClientReady = false;
        barCtx.spPreviewClientReady = false;
        barCtx.fileSearchGotLine = false;
        barCtx.spPreviewGotLine = false;
        barCtx.fileSearchPendingQuery = "";
        barCtx.lazyIds.fileSearchProc.running = true;
    }
    function requestSpotPreview(p) {
        var clean = String(p || "").trim();
        if (clean !== barCtx.spPreviewPath) { barCtx.spPreviewFailCount = 0; barCtx.spPreviewFailedPath = ""; }
        barCtx.spPreviewPath = clean;
        if (!clean) { barCtx.spPreviewData = null; barCtx.spPreviewPendingPath = ""; barCtx.spPreviewInFlight = false; return; }
        var k = Spotlight.fileKindFromPath(clean, false);
        if (k === "image") { barCtx.spPreviewData = { ok: true, kind: "image", text: "" }; barCtx.spPreviewPendingPath = ""; barCtx.spPreviewInFlight = false; return; }
        if (barCtx.spPreviewFailedPath === clean && barCtx.spPreviewFailCount >= 3) return;
        barCtx.lazyIds.spotSearchIdleTimer.restart();
        if (!barCtx.spPreviewUseClient) {
            barCtx.spPreviewInFlight = false;
            barCtx.spPreviewData = { ok: false, text: "" };
            return;
        }
        barCtx.spPreviewForPath = clean;
        if (!barCtx.lazyIds.fileSearchProc.running) {
            barCtx.fileSearchStopping = false;
            barCtx.spPreviewStopping = false;
            barCtx.fileSearchClientReady = false;
            barCtx.spPreviewClientReady = false;
            barCtx.fileSearchGotLine = false;
            barCtx.spPreviewGotLine = false;
            barCtx.spPreviewPendingPath = clean;
            barCtx.spPreviewInFlight = true;
            barCtx.lazyIds.fileSearchProc.running = true;
            return;
        }
        if (!barCtx.fileSearchClientReady || !barCtx.spPreviewClientReady) {
            barCtx.spPreviewPendingPath = clean;
            barCtx.spPreviewInFlight = true;
            return;
        }
        sendSpotPreview(clean);
    }

    function fileSearchExited(exitCode, exitStatus) {
        var wasReady = barCtx.fileSearchClientReady || barCtx.spPreviewClientReady;
        var gotLine = barCtx.fileSearchGotLine || barCtx.spPreviewGotLine;
        var stopping = barCtx.fileSearchStopping || barCtx.spPreviewStopping;
        var prevPath = barCtx.spPreviewForPath || barCtx.spPreviewPath;
        barCtx.fileSearchClientReady = false;
        barCtx.spPreviewClientReady = false;
        barCtx.fileSearchPendingQuery = "";
        barCtx.spPreviewPendingPath = "";
        barCtx.fileSearchGotLine = false;
        barCtx.spPreviewGotLine = false;
        barCtx.fileSearchStopping = false;
        barCtx.spPreviewStopping = false;
        barCtx.spPreviewInFlight = false;
        if (stopping) { barCtx.fileSearchPending = false; return; }
        if (barCtx.fileSearchUseClient && !wasReady && !gotLine && exitCode === 2) {
            barCtx.fileSearchUseClient = false;
            barCtx.spPreviewUseClient = false;
            barCtx.fileSearchFailCount = 0;
            barCtx.spPreviewFailCount = 0;
            if (barCtx.fileQuery.length > 0) barCtx.lazyIds.fileSearchRetryTimer.restart();
            if (barCtx.spPreviewPath) barCtx.lazyIds.spPreviewRetryTimer.restart();
            return;
        }
        var crashed = exitCode !== 0 || exitStatus !== 0;
        if (crashed) {
            barCtx.fileSearchFailCount = Math.min(5, barCtx.fileSearchFailCount + 1);
            barCtx.fileSearchFailedFor = barCtx.fileQuery;
            barCtx.fileSearchPending = false;
            barCtx.spPreviewFailCount = Math.min(5, barCtx.spPreviewFailCount + 1);
            barCtx.spPreviewFailedPath = prevPath;
            if (prevPath === barCtx.spPreviewPath && !gotLine) barCtx.spPreviewData = { ok: false, text: "" };
            if (barCtx.fileQuery.length > 0 && barCtx.fileSearchFailCount < 3) {
                barCtx.lazyIds.fileSearchRetryTimer.interval = Math.min(4000, 300 * Math.pow(2, barCtx.fileSearchFailCount - 1));
                barCtx.lazyIds.fileSearchRetryTimer.restart();
            }
            if (barCtx.spPreviewPath && barCtx.spPreviewPath !== prevPath && barCtx.spPreviewFailCount < 3) {
                barCtx.lazyIds.spPreviewRetryTimer.interval = Math.min(4000, 300 * Math.pow(2, barCtx.spPreviewFailCount - 1));
                barCtx.lazyIds.spPreviewRetryTimer.restart();
            }
            return;
        }
        if (barCtx.fileQuery.length > 0 && barCtx.fileSearchFor !== barCtx.fileQuery) {
            barCtx.lazyIds.fileSearchRetryTimer.interval = 60;
            barCtx.lazyIds.fileSearchRetryTimer.restart();
        } else if (!gotLine) {
            barCtx.fileSearchPending = false;
        }
        if (barCtx.spPreviewPath && barCtx.spPreviewPath !== prevPath) {
            barCtx.lazyIds.spPreviewRetryTimer.interval = 60;
            barCtx.lazyIds.spPreviewRetryTimer.restart();
        }
    }
    function fileSearchFallbackExited(exitCode, exitStatus) {
        if (barCtx.fileQuery.length > 0 && barCtx.fileSearchFor !== barCtx.fileQuery) {
            barCtx.lazyIds.fileSearchRetryTimer.interval = 60;
            barCtx.lazyIds.fileSearchRetryTimer.restart();
        } else if (exitCode !== 0 || exitStatus !== 0) {
            barCtx.fileSearchPending = false;
        }
    }
    Process {
        id: fxProc
        command: ["sh", "-c", "curl -fsS --max-time 4 'https://open.er-api.com/v6/latest/USD' 2>/dev/null || true"]
        stdout: StdioCollector {
            onStreamFinished: {
                try {
                    var o = JSON.parse(text);
                    if (o && o.rates && o.rates.EUR) { barCtx.fxRates = o.rates; barCtx.fxFetchedMs = Date.now(); }
                } catch (e) {}
            }
        }
        // a failed fetch (offline, timeout, bad answer) may be retried by the next currency query (BUG-025)
        onExited: if (!barCtx.fxRates) barCtx.fxRequested = false
    }
    function ensureFxRates() {
        // rates older than the TTL are fetched again; they stay in use meanwhile (and while offline, retried per query)
        if (barCtx.fxRates && barCtx.fxRequested && !fxProc.running && Date.now() - barCtx.fxFetchedMs >= barCtx.fxTtlMs) barCtx.fxRequested = false;
        if ((barCtx.fxRates && Date.now() - barCtx.fxFetchedMs < barCtx.fxTtlMs) || barCtx.fxRequested || fxProc.running) return;
        barCtx.fxRequested = true;
        fxProc.running = true;
    }
    Process {
        id: dictProc
        property string word: ""
        property string encodedWord: ""
        command: ["sh", "-c", "curl -g -fsS --max-time 4 \"https://api.dictionaryapi.dev/api/v2/entries/en/$1\" 2>/dev/null || true", "sh", encodedWord]
        stdout: StdioCollector {
            onStreamFinished: {
                if (dictProc.word !== barCtx.dictQuery) return;
                barCtx.dictResult = Spotlight.parseDictionaryJson(text, dictProc.word);
                barCtx.dictDoneWord = dictProc.word;
                barCtx.dictPending = false;
            }
        }
        // the query changed while curl ran (the debounce found the process busy): look up the current word now (BUG-006)
        onExited: {
            if (dictProc.word === barCtx.dictQuery) { barCtx.dictDoneWord = dictProc.word; barCtx.dictPending = false; }
            else if (barCtx.dictQuery !== "") dictDebounce.restart();
        }
    }
    Timer {
        id: dictDebounce
        interval: 320
        onTriggered: {
            if (barCtx.dictQuery === "" || dictProc.running) return;
            dictProc.word = barCtx.dictQuery;
            dictProc.encodedWord = barCtx.dictUrlWord || encodeURIComponent(barCtx.dictQuery);
            barCtx.dictPending = true;
            dictProc.running = true;
        }
    }
    function lookupWord(w) {
        var clean = String(w || "").trim().toLowerCase();
        if (/[\/\\?#]/.test(clean)) return;
        if (clean === "." || clean === "..") return;
        if (clean === barCtx.dictQuery && (barCtx.dictPending || clean === barCtx.dictDoneWord)) return;
        barCtx.dictQuery = clean;
        barCtx.dictUrlWord = encodeURIComponent(clean);
        barCtx.dictResult = null;
        if (!clean) { barCtx.dictPending = false; return; }
        barCtx.dictPending = true;
        dictDebounce.restart();
    }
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
        if (mode === "max") { barCtx.hlx('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" })'); return; }
        var a = barCtx.monitorSize(), w = Math.round(a.width), h = Math.round(a.height), x = Math.round(a.x), y = Math.round(a.y);
        barCtx.hlx('hl.dsp.window.float({ action = "enable" })');
        barCtx.hlx('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset" })');
        // Centre keeps the current window size: only centre it, never grow it to the full monitor first.
        if (mode === "center") { barCtx.hlx('hl.dsp.window.center()'); return; }
        if (mode === "left") w = Math.round(a.width / 2);
        else if (mode === "right") { w = Math.round(a.width / 2); x = Math.round(a.x + a.width - w); }
        barCtx.hlx('hl.dsp.window.resize({ x = ' + w + ', y = ' + h + ', "exact" })');
        barCtx.hlx('hl.dsp.window.move({ x = ' + x + ', y = ' + y + ', "exact" })');
    }
    function keys(mods, k) {
        return function () {
            var c = barCtx.buildKeyCommand(mods, k, barCtx.activeWin ? barCtx.activeWin.address : "");
            if (!c) return;
            // Lua dispatch first, legacy sendshortcut next, then focus + wtype; arguments are positional so nothing is interpolated into the shell.
            Quickshell.execDetached(["sh", "-c", '[ "$(hyprctl dispatch "$1" 2>/dev/null)" = "ok" ] || [ "$(hyprctl dispatch sendshortcut "$2" 2>/dev/null)" = "ok" ] || { [ -n "$3" ] && hyprctl dispatch "$3" >/dev/null 2>&1; sleep 0.04; shift 3; command -v wtype >/dev/null 2>&1 && exec wtype "$@"; }', "sh", c.luaExpr, c.legacyArg, c.focusLua].concat(c.wtypeArgs));
        };
    }
    function forceQuitActive(aw) {
        if (!aw || !(aw.pid > 0)) return;
        var sendKill = function () { Quickshell.execDetached(["kill", "-9", String(Math.floor(aw.pid))]); };
        // Pause every glass / preview capture first (closeQuietly: hold now, kill after 150 ms) so no capture frame is
        // still in flight when the target toplevel vanishes (Force Quit Crash, Item 543). Beim Wegbrechen des Toplevels
        // hielt SafeCapture sonst eine aktive Hyprland-Screencopy, worauf die Wayland-Verbindung mit "invalid object" starb.
        if (barCtx.hub && barCtx.hub.closeQuietly) barCtx.hub.closeQuietly(sendKill); else sendKill();
    }
    function helpFor(id, n) {    // man page if there is one, otherwise a web search
        var c = (id || "").toLowerCase().replace(/[^a-z0-9._+-]/g, "");
        if (c === "") return;
        var q = encodeURIComponent(n + " linux help").replace(/'/g, "%27");
        // the Terminal setting is an argument, split into words but never run as shell code (BUG-028)
        Quickshell.execDetached(["sh", "-c", "set -f; if man -w \"$2\" >/dev/null 2>&1; then exec $1 -e man \"$2\"; else exec xdg-open \"https://duckduckgo.com/?q=$3\"; fi",
                                 "sh", barCtx.terminal || "kitty", c, q]);
    }
    function ensureEmojiFont() {
        if (barCtx.emojiFontTried) return;
        barCtx.emojiFontTried = true;
        emojiFontProc.running = true;
    }
    Process {
        id: emojiFontProc
        command: ["sh", "-c", "fc-match -f '%{family[0]}|%{color}' emoji 2>/dev/null"]
        stdout: StdioCollector {
            onStreamFinished: {
                var p = text.trim().split("|");
                if (p.length === 2 && p[0] !== "" && p[1].toLowerCase() === "true") barCtx.emojiFont = p[0];
            }
        }
    }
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
    function clipRunner(en) { return function () { barCtx.clipPick(en, undefined); }; }
    function clipFiltered(q) {
        var out = SearchCore.filterClip(barCtx.clipEntries, q, 150, clipRunner);
        for (var i = 0; i < out.length; i++) out[i].clip = true;      // the action panel treats them as clipboard entries
        return out;
    }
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
    function emojiEnsure() {
        ensureEmojiFont();
        if (barCtx.emojiTried) return;
        barCtx.emojiTried = true;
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
        command: ["sh", "-c", emojiLoadCmd]
        stdout: StdioCollector { onStreamFinished: barCtx.emojiLoad(text) }
    }
    function clipWhen(ts) {
        if (!ts) return "";
        var d = new Date(ts * 1000), n = new Date();
        var tm = Qt.formatDateTime(d, barCtx.use24h ? "HH:mm" : "h:mm ap");
        var today = Date.UTC(n.getFullYear(), n.getMonth(), n.getDate());
        var day = Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
        if (day === today) return I18n.tr("Copied %1").arg(tm);
        if (day === today - 86400000) return I18n.tr("Copied Yesterday, %1").arg(tm);
        return I18n.tr("Copied %1").arg(I18n.locale().toString(d, "d MMM") + ", " + tm);
    }
}
