import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "DockLogic.js" as DockLogic

// Cold Dock actions (context menu, reorder, drops, reset), compiled on their first use.
Scope {
    property var dockCtx: null
    function menuFor(item) {
        var m = [];
        if (item.kind === "win") {
            m.push({ kind: "item", label: I18n.tr("Show"), run: function () { dockCtx.activate(item, false); } });
            m.push({ kind: "item", label: I18n.tr("Close"), run: function () { var t = item.tl; if (!t) return; if (dockCtx.hub) dockCtx.hub.closeQuietly(function () { if (t) t.close(); }); else t.close(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { dockCtx.openPrefs(); } });
            return m;
        }
        if (item.special === "apps") {
            m.push({ kind: "item", label: I18n.tr("Open"), run: function () { dockCtx.activate(item, false); } });
            if (item.pinned) m.push({ kind: "item", label: I18n.tr("Reset Position"), run: function () { dockCtx.resetAppsSlot(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { dockCtx.openPrefs(); } });
            return m;
        }
        if (item.special === "folder" && item.folderPath) {
            var fp = item.folderPath, fv = item.folderView || "fan";
            m.push({ kind: "item", label: (fv === "fan" ? "\u2713  " : "") + I18n.tr("View as Fan"), run: function () { dockCtx.setDockFolderView(fp, "fan"); } });
            m.push({ kind: "item", label: (fv === "grid" ? "\u2713  " : "") + I18n.tr("View as Grid"), run: function () { dockCtx.setDockFolderView(fp, "grid"); } });
            m.push({ kind: "item", label: (fv === "list" ? "\u2713  " : "") + I18n.tr("View as List"), run: function () { dockCtx.setDockFolderView(fp, "list"); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Open in Files"), run: function () { Quickshell.execDetached(["xdg-open", fp]); } });
            m.push({ kind: "item", label: I18n.tr("Remove from Dock"), run: function () { dockCtx.removeDockFolder(fp); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { dockCtx.openPrefs("dock"); } });
            return m;
        }
        if (item.special === "trash") {
            m.push({ kind: "item", label: I18n.tr("Open"), run: function () { dockCtx.activate(item, false); } });
            // the Trash state is NOT frozen into the menu model — the row asks root.trashFull live, so "Empty Trash"
            // greys out and comes back while the menu stays open (see the delegate's `off` binding).
            m.push({ kind: "item", label: I18n.tr("Empty Trash"), confirm: true, liveTrash: true, run: function () { dockCtx.emptyTrash(); } });
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { dockCtx.openPrefs(); } });
            return m;
        }
        var wins = dockCtx.windowsFor(item.key);
        if (wins.length > 0) {
            m.push({ kind: "item", label: I18n.tr("Show All Windows"),
                     run: function () {
                         if (dockCtx.hub && dockCtx.hub.mc) dockCtx.hub.mc.openExpose(item.appId || item.key, "");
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
                     run: function () { dockCtx.activate(item, true); } });
        }
        if (wins.length > 0) {
            m.push({ kind: "sep" });
            m.push({ kind: "item", label: I18n.tr("Quit"), run: function () {
                var ws = dockCtx.windowsFor(item.key);
                var closeAll = function () { for (var j = 0; j < ws.length; j++) { try { if (ws[j]) ws[j].close(); } catch (err) { } } };
                if (dockCtx.hub) dockCtx.hub.closeQuietly(closeAll); else closeAll();
            } });
        }
        
        m.push({ kind: "sep" });
        m.push({ kind: "item", label: I18n.tr("Settings\u2026"), run: function() { dockCtx.openPrefs(); } });

        return m;
    }
    function reorderPinned(from, to) {
        var vis = [];
        for (var i = 0; i < dockCtx.items.length; i++) {
            var it = dockCtx.items[i];
            if (it.kind === "app" && it.pinned && (!it.special || it.special === "apps")) vis.push(it);
            else break;
        }
        if (from < 0) return;
        if (from >= vis.length) {
            // "Apps" dragged out of its default spot (after the separators / windows) into the pinned block
            var ai = dockCtx.items[from];
            if (!ai || ai.special !== "apps") return;
            vis.splice(Math.max(0, Math.min(to, vis.length)), 0, ai);
        } else {
            var moved = vis.splice(from, 1)[0];
            vis.splice(Math.max(0, Math.min(to, vis.length)), 0, moved);
        }

        var out = [], have = new Set();
        for (var v = 0; v < vis.length; v++) { out.push(vis[v].special === "apps" ? "__apps" : vis[v].entry.id); have.add(vis[v].key); }
        for (var p = 0; p < dockCtx.pinned.length; p++) {
            var id = String(dockCtx.pinned[p]).replace(/\.desktop$/, "");
            if (!have.has(id.toLowerCase())) out.push(dockCtx.pinned[p]);
        }
        dockCtx.pinned = out;
        dockCtx.lazyIds.store.setText(JSON.stringify(out, null, 2));
        dockCtx.scheduleRebuild();
    }
    function resetSettings() {
        dockCtx.dockEnabled = true;
        dockCtx.settingsEnabled = true;
        if (dockCtx.bar) {
            dockCtx.bar.resetSettings();
            dockCtx.bar.uiSounds = true; dockCtx.bar.gamingMode = false; dockCtx.bar.gamingAuto = true; dockCtx.bar.lockArtBackground = true;
            dockCtx.bar.applyLockClockPreset("glass");
            dockCtx.bar.wallpaperAppearance = "auto"; dockCtx.bar.notifDnd = false; dockCtx.bar.nightOn = false; dockCtx.bar.keepAwake = false;
            dockCtx.bar.kbRepeatRate = 35; dockCtx.bar.kbRepeatDelay = 250; dockCtx.bar.mouseSens = 0; dockCtx.bar.mouseNatural = false;
            dockCtx.bar.tpNatural = true; dockCtx.bar.tpTap = true; dockCtx.bar.tpDwt = true; dockCtx.bar.tpScroll = 0.7;
        }
        if (dockCtx.hub && dockCtx.hub.widgets) { dockCtx.hub.widgets.tempUnit = "C"; dockCtx.hub.widgets.locMode = "auto"; dockCtx.hub.widgets.cityName = ""; dockCtx.hub.widgets.widgetScale = 1.0; }
        Quickshell.execDetached(["sh", "-c", "rm -f \"$HOME/.config/maclock/settings.json\""]);
        dockCtx.desktopIcons = true; dockCtx.desktopIconSize = 48;
        dockCtx.iconSize = 52; dockCtx.magnification = 1.7; dockCtx.magnificationEnabled = true;
        dockCtx.spacing = 6; dockCtx.margin = 6; dockCtx.cornerRadius = 18;
        dockCtx.darkMode = true; dockCtx.appearanceMode = "dark"; dockCtx.glassOpacity = 0.42; dockCtx.glassBlur = 5; dockCtx.glassLiquid = 1.0; dockCtx.dockStyle = "liquid"; dockCtx.accent = "#0a84ff"; dockCtx.fontFamily = "Open Runde";
        dockCtx.glassRim = 0.45; dockCtx.glassGrain = 0.03; dockCtx.glassDebug = false; dockCtx.wallpaperPath = "";
        dockCtx.iconTint = false; dockCtx.iconTintColor = "#0a84ff"; dockCtx.iconTintStrength = 1.0;
        dockCtx.hideMode = "smart"; dockCtx.hideDelay = 450; dockCtx.monitor = "";
        dockCtx.showTrash = true; dockCtx.showLabels = true; dockCtx.showIndicators = true; dockCtx.showRunningApps = true; dockCtx.iconTile = true; dockCtx.bounceOnLaunch = true; dockCtx.showThumbs = true; dockCtx.windowCapture = true; dockCtx.glassLive = true;
        dockCtx.dockPosition = "bottom"; dockCtx.showBadges = true; dockCtx.showRecentApps = true; dockCtx.maxRecentApps = 3; dockCtx.recentApps = [];
        dockCtx.dockFolders = [{ path: Quickshell.env("HOME") + "/Downloads", name: "Downloads", view: "fan" }];
        dockCtx.minimizeEffect = "genie"; dockCtx.minimizeSpeed = 0.42; dockCtx.minimizeToAppIcon = true;
        if (dockCtx.hub && dockCtx.hub.decor) { dockCtx.hub.decor.enabled = false; dockCtx.hub.decor.showTitle = true; }
    }
    function openFolderStack(folder, screenName, ax, ay) {
        if (!folder || !folder.path) return;
        if (dockCtx.stackFolder && dockCtx.stackFolder.path === folder.path && dockCtx.stackScreen === screenName) {
            dockCtx.stackFolder = null;
            return;
        }
        dockCtx.stackFolder = folder;
        dockCtx.stackScreen = screenName || "";
        dockCtx.stackAnchorX = ax || 0;
        dockCtx.stackAnchorY = ay || 0;
        if (dockCtx.stackRequestPath !== folder.path) { dockCtx.stackItems = []; dockCtx.stackTotal = 0; }     // same folder: a stack still closing keeps its files
        dockCtx.stackLoading = true;
        dockCtx.stackRequestPath = folder.path;
        dockCtx.lazyIds.stackListProc.running = false;
        dockCtx.lazyIds.stackListProc.targetPath = folder.path;
        dockCtx.lazyIds.stackListProc.running = true;
    }
    function openFilesWithApp(item, paths) {
        if (!item || !Array.isArray(paths) || paths.length === 0) return;
        var ent = null;
        var rid = item.appId || item.key;
        try { ent = DesktopEntries.byId(rid); } catch (e) {}
        if (!ent && DesktopEntries.heuristicLookup) { try { ent = DesktopEntries.heuristicLookup(item.key); } catch (e2) {} }
        // the parsed argv as it is (no join + sh -c: that re-split arguments with spaces and ran shell syntax again)
        var cmd = [];
        if (ent && ent.command) for (var i = 0; i < ent.command.length; i++) cmd.push(String(ent.command[i]));
        DockLogic.buildOpenFilesInvocations(cmd, paths).forEach(function (args) { Quickshell.execDetached(args); });
    }
    function dropFilesOnApp(appKey, paths) {
        var it = dockCtx.itemMap[appKey];
        if (!it) return;
        var clean = DockLogic.normalizeLocalPaths(paths);
        if (clean.length === 0) return;
        if (it.special === "folder" && it.folderPath) {
            Quickshell.execDetached(["sh", "-c", "d=\"$1\"; shift; for f in \"$@\"; do [ \"$f\" = \"$d\" ] && continue; b=$(basename -- \"$f\"); stem=\"$b\"; ext=\"\"; case \"$b\" in *.*) stem=\"${b%.*}\"; ext=\".${b##*.}\";; esac; n=\"$b\"; i=2; while [ -e \"$d/$n\" ] || [ -L \"$d/$n\" ]; do n=\"$stem $i$ext\"; i=$((i+1)); done; mv -n -- \"$f\" \"$d/$n\"; done", "sh", it.folderPath].concat(clean));
            return;
        }
        openFilesWithApp(it, clean);
    }
    function removeRecentApp(key) {
        var k = String(key || "").toLowerCase();
        dockCtx.recentApps = (dockCtx.recentApps || []).filter(function (x) { return x !== k; });
        dockCtx.scheduleRebuild();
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
        dockCtx.lazyIds.trashAfterEmpty.restart();
        dockCtx.trashEmptyAnimAll();
        if (dockCtx.bar) dockCtx.bar.playSound("trash", 0.8);
    }
    function setBadgeOverride(appName, count) {
        var k = String(appName || "").trim().toLowerCase();
        if (!k) return;
        var next = {};
        for (var bk in dockCtx.badgeOverrides) next[bk] = dockCtx.badgeOverrides[bk];
        var n = parseInt(count, 10) || 0;
        if (n <= 0) delete next[k]; else next[k] = n;
        dockCtx.badgeOverrides = next;
    }
    function togglePin(item) {
        var out = [], found = false;
        for (var i = 0; i < dockCtx.pinned.length; i++) {
            var id = String(dockCtx.pinned[i]).replace(/\.desktop$/, "");
            if (id.toLowerCase() === item.key) { found = true; continue; }
            out.push(dockCtx.pinned[i]);
        }
        if (!found && item.entry) out.push(item.entry.id);
        dockCtx.pinned = out;
        dockCtx.lazyIds.store.setText(JSON.stringify(out, null, 2));
        dockCtx.scheduleRebuild();
    }
}
