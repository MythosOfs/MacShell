import QtQuick
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n

Scope {
    property var barCtx: null
    property bool wpScanPending: false
    function wpResolveDir() {
        var d = (barCtx.wallpaperDir || "").trim();
        if (d === "") d = "~/Pictures/Wallpapers";
        if (d.indexOf("~") === 0) d = Quickshell.env("HOME") + d.substring(1);
        while (d.length > 1 && d.charAt(d.length - 1) === "/") d = d.substring(0, d.length - 1);
        return d;
    }
    function wpName(path) {
        var n = path.substring(path.lastIndexOf("/") + 1);
        var k = n.lastIndexOf(".");
        return k > 0 ? n.substring(0, k) : n;
    }
    function wpRebuild() {
        var favs = barCtx.wallpaperFavs || [], inDir = {}, seen = {}, out = [], i;
        for (i = 0; i < barCtx.wpDirList.length; i++) inDir[barCtx.wpDirList[i]] = true;
        for (i = 0; i < favs.length; i++) {
            if (!(inDir[favs[i]] || barCtx.wpFavOk[favs[i]]) || seen[favs[i]]) continue;
            seen[favs[i]] = true;
            out.push({ path: favs[i], name: wpName(favs[i]), fav: true, video: barCtx.wpIsVideo(favs[i]), thumb: barCtx.wpThumbs[favs[i]] || "", preview: barCtx.wpPreviews[favs[i]] || "" });
        }
        for (i = 0; i < barCtx.wpDirList.length; i++) {
            var f = barCtx.wpDirList[i];
            if (seen[f]) continue;
            out.push({ path: f, name: wpName(f), fav: false, video: barCtx.wpIsVideo(f), thumb: barCtx.wpThumbs[f] || "", preview: barCtx.wpPreviews[f] || "" });
        }
        barCtx.wpFiles = out;
    }
    function wpMergeThumbs(text) {
        var th = Object.assign({}, barCtx.wpThumbs || {}), lines = text.split("\n");
        for (var i = 0; i < lines.length; i++) {
            if (lines[i].indexOf("T:") !== 0) continue;
            var k = lines[i].indexOf("\t");
            if (k > 2) th[lines[i].substring(2, k)] = lines[i].substring(k + 1);
        }
        barCtx.wpThumbs = th;
        barCtx.wpRebuild();
    }
    function wpRefresh() {
        if (wpScan.running) { wpScanPending = true; return; }
        wpScanPending = false;
        var script = [
            'd="$1"; mk="$2"; shift 2',
            '[ "$mk" = "1" ] && [ ! -d "$d" ] && mkdir -p "$d" 2>/dev/null',
            'if [ -d "$d" ]; then find -L "$d" -maxdepth 3 -type f 2>/dev/null | grep -iE "[.](jpe?g|png|webp|bmp|gif|mp4|webm|mkv|mov|m4v)$" | sort -V | sed "s/^/A:/"; fi',
            'for f in "$@"; do [ -f "$f" ] && echo "F:$f"; done',
            'exit 0'
        ].join("\n");
        wpScan.dir = barCtx.wpDirEff;
        wpScan.command = ["sh", "-c", script, "sh", barCtx.wpDirEff, (barCtx.wallpaperDir || "").trim() === "" ? "1" : "0"].concat(barCtx.wallpaperFavs || []);
        wpScan.running = true;
    }
    function wpSetDir(d) {
        barCtx.wallpaperDir = (d || "").trim();
        barCtx.wpStatus = "";
        barCtx.wpRefresh();
    }
    function wpToggleFav(path) {
        var f = (barCtx.wallpaperFavs || []).slice(), i = f.indexOf(path);
        if (i >= 0) f.splice(i, 1); else f.push(path);
        barCtx.wallpaperFavs = f;
        barCtx.wpRebuild();
    }
    function wpIsVideo(p) { return /[.](mp4|webm|mkv|mov|m4v)$/i.test(p || ""); }
    function wpPairOf(path) {
        var m = /^(.*[-_ ])(light|dark)(\.[a-z0-9]+)$/i.exec(path || "");
        if (!m) return null;
        var other = m[2].toLowerCase() === "light" ? "Dark" : "Light", list = barCtx.wpDirList, cand = null;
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
    function wpApplyAppearance() {
        if (!barCtx.wpHasPair) return;
        var mode = barCtx.wallpaperAppearance === "auto" ? (barCtx.darkMode ? "dark" : "light") : barCtx.wallpaperAppearance;
        var rise = 390, set_ = 1110;
        try {
            var wx = barCtx.hub && barCtx.hub.widgets ? barCtx.hub.widgets.weather : null;
            if (wx && wx.daily && wx.daily.sunrise) { var a = hhmmToMin(wx.daily.sunrise[0]), b2 = hhmmToMin(wx.daily.sunset[0]); if (a > 0) rise = a; if (b2 > 0) set_ = b2; }
        } catch (e) {}
        if (mode === "dynamic") { var d = new Date(), n = d.getHours() * 60 + d.getMinutes(); mode = (n >= rise && n < set_) ? "light" : "dark"; }
        var p = mode === "dark" ? barCtx.wpPairDark : barCtx.wpPairLight;
        if (p === "") return;
        barCtx.wallpaperVideo = "";
        barCtx.wallpaperPath = p;
        try { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.wallpaperPath = p; } catch (e) {}
        if (p === barCtx.wpAppliedPair) return;                         // already on screen
        barCtx.wpAppliedPair = p;
        barCtx.wpRun(["sh", "-c", barCtx.awwwScript, "sh", p]);  // the real desktop wallpaper, through awww
    }
    Connections { target: barCtx; function onWallpaperAppearanceChanged() { wpApplyAppearance(); } }
    Connections { target: barCtx; function onDarkModeChanged() { if (barCtx.wallpaperAppearance === "auto") wpApplyAppearance(); } }
    function wpShow(path) {
        barCtx.wallpaperPath = path;                                            // the glass refracts the new image straight away
        try { if (barCtx.hub && barCtx.hub.dock) barCtx.hub.dock.wallpaperPath = path; } catch (e) {}
        var cmd = (barCtx.wallpaperCmd || "").trim();
        var script = cmd !== "" ? barCtx.stopVideoScript + "\n" + cmd.split("{}").join('"$1"') : barCtx.awwwScript;
        barCtx.wpRun(["sh", "-c", script, "sh", path]);
    }

    // ── Wallpaper per Space (Settings › Wallpaper › "Show on all Spaces" off) ──
    // A picture picked while a workspace is in front belongs to that workspace; switching workspaces fades (awww, 0.7 s)
    // to its picture, workspaces without one show the all-Spaces picture (wpRestorePath). Only one picture is decoded at
    // a time: the glass follows wallpaperPath like any other change, nothing is preloaded per Space. Pictures only:
    // animated wallpapers, light/dark pairs and a Focus wallpaper stay on every Space.
    // With several monitors the focused workspace decides (awww sets one picture on every output).
    function wpToggle() {
        barCtx.wpOpen = !barCtx.wpOpen;
        if (barCtx.wpOpen) barCtx.wpRefresh();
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
        wpPick.command = ["sh", "-c", script, "sh", barCtx.wpDirEff];
        barCtx.wpOpen = false;                       // the overlay would sit on top of the dialog, so hide it meanwhile
        wpPick.running = true;
    }
    Process {
        id: wpScan
        property string dir: ""
        onExited: if (wpScanPending) { wpScanPending = false; wpRefresh(); }
        stdout: StdioCollector { onStreamFinished: if (wpScan.dir === barCtx.wpDirEff) barCtx.wpParse(text) }
    }
    Process {
        id: wpPick
        stdout: StdioCollector {
            onStreamFinished: {
                var r = text.trim();
                if (r === "!nopicker") barCtx.wpStatus = I18n.tr("No folder dialog found (install zenity or kdialog) - type the path instead.");
                else if (r !== "") barCtx.wpSetDir(r);
                barCtx.wpOpen = true;
                barCtx.wpRefresh();
            }
        }
    }
    Connections { target: barCtx; function onWallpaperFavsChanged() { if (barCtx.wpOpen) wpRebuild(); } }
}
