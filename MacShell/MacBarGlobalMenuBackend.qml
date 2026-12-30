import QtQuick
import Quickshell
import Quickshell.Wayland
import "shared/I18n.js" as I18n

Scope {
    property var barCtx: null
    function convertDbusItems(list) {
        var out = [];
        if (!Array.isArray(list)) return out;
        for (var i = 0; i < list.length; i++) {
            var it = list[i];
            if (!it) continue;
            if (it.kind === "sep") { out.push(barCtx.msep()); continue; }
            var kids = Array.isArray(it.children) && it.children.length > 0 ? convertDbusItems(it.children) : null;
            var rec = {
                kind: "item",
                label: String(it.label || ""),
                shortcut: String(it.shortcut || ""),
                disabled: it.disabled === true,
                run: (function (id) { return function () { barCtx.activateAppMenuItem(id); }; })(it.id)
            };
            if (it.checked !== undefined) rec.checked = !!it.checked;
            if (it.id !== undefined) rec.dbusId = Number(it.id);
            if (kids && kids.length > 0) rec.children = kids;
            out.push(rec);
        }
        return out;
    }
    function menuModelFor(name) {
        var m = [], i;
        if (String(name).indexOf("dbus:") === 0) {
            var rawIdx = String(name).substring(5);
            if (!/^\d+$/.test(rawIdx)) return [];
            var dIdx = parseInt(rawIdx, 10);
            if (!isNaN(dIdx) && dIdx >= 0 && dIdx < barCtx.dbusMenus.length) {
                return convertDbusItems(barCtx.dbusMenus[dIdx].items || []);
            }
            return [];
        }
        if (name === "apple") {
            m.push(barCtx.ico(barCtx.mi("About This Linux", "", function () {
                if (barCtx.hub && barCtx.hub.about) barCtx.hub.about.open();
                else Quickshell.execDetached(["sh", "-c", "exec \"$1\" -e sh -c 'fastfetch || neofetch; echo; printf \"Press Enter \"; read -r _'", "sh", barCtx.terminal]);
            }), "m_about"));
            m.push(barCtx.msep());
            m.push(barCtx.ico(barCtx.mi("System Settings\u2026", "", function () { barCtx.openSettings(); }), "gear"));
            m.push(barCtx.ico(barCtx.mi("Force Quit\u2026", "", function () { if (barCtx.hub && barCtx.hub.dialogs) barCtx.hub.dialogs.openForceQuit(); }), "close"));
            m.push(barCtx.ico(barCtx.mi("Activity Monitor", "", function () { if (barCtx.hub && barCtx.hub.dialogs) barCtx.hub.dialogs.openActivity(); }), "cpu"));
            m.push(barCtx.msep());
            m.push(barCtx.ico(barCtx.mi("Sleep", "", function () { barCtx.sleepMachine(); }), "moon"));
            m.push(barCtx.ico(barCtx.mc("Restart\u2026", function () { barCtx.sh("systemctl reboot"); }), "m_restart"));
            m.push(barCtx.ico(barCtx.mc("Shut Down\u2026", function () { barCtx.sh("systemctl poweroff"); }), "m_power"));
            m.push(barCtx.msep());
            m.push(barCtx.ico(barCtx.mi("Lock Screen", "", function () { barCtx.lockScreen(); }), "m_lock"));
            m.push(barCtx.ico(barCtx.mc("Log Out\u2026", function () { barCtx.logOut(); }), "m_logout"));
        } else {
            var id = barCtx.activeAppId.toLowerCase(), kind = barCtx.appKind(id), has = barCtx.activeAppId !== "";
            var aw = (has && barCtx.activeWin && String(barCtx.activeWin["class"]).toLowerCase() === id) ? barCtx.activeWin : null;
            var term = kind === "terminal", browser = kind === "browser", files = kind === "files", editor = kind === "editor";
            var floating = aw ? aw.floating === true : false, fsMode = aw ? Number(aw.fullscreen) : 0;
            var n = barCtx.appName;

            if (name === "app") {
                if (!has) {
                    m.push(barCtx.mi("New Terminal", "", function () { barCtx.sh(barCtx.terminal); }));
                    m.push(barCtx.mi("Open Home Folder", "", function () { barCtx.sh(barCtx.filesCmd); }));
                    m.push(barCtx.msep());
                    m.push(barCtx.mi("Search\u2026", "", function () { barCtx.search(); }));
                } else {
                    m.push(barCtx.mi(I18n.tr("About ") + n, "", function () { barCtx.aboutActive(aw, n); }));
                    if (editor || files) {
                        m.push(barCtx.msep());
                        m.push(barCtx.mi("Preferences\u2026", "Ctrl+,", barCtx.keys(["ctrl"], "comma")));
                    }
                    m.push(barCtx.msep());
                    m.push(barCtx.mi(I18n.tr("Hide ") + n, "", barCtx.disp('hl.dsp.window.move({ workspace = "special:hidden", follow = false })')));
                    m.push(barCtx.mi("Show Hidden Windows", "", barCtx.disp('hl.dsp.workspace.toggle_special("hidden")')));
                    m.push(barCtx.msep());
                    m.push(barCtx.mi(I18n.tr("Quit ") + n, "Ctrl+Q", function () { barCtx.quitActive(); }));
                    m.push(barCtx.mc("Force Quit " + n, function () { barCtx.forceQuitActive(aw); }));
                }
            } else if (name === "file") {
                if (!has) {
                    m.push(barCtx.mi("New Terminal", "", function () { barCtx.sh(barCtx.terminal); }));
                    m.push(barCtx.mi("New Files Window", "", function () { barCtx.sh(barCtx.filesCmd); }));
                } else {
                    m.push(barCtx.mi("New Window", "", function () { barCtx.launchActive(); }));
                    if (browser) {
                        var ff = /firefox|librewolf|floorp|zen|waterfox/.test(id);
                        m.push(barCtx.mi("New Private Window", ff ? "Ctrl+Shift+P" : "Ctrl+Shift+N", barCtx.keys(["ctrl", "shift"], ff ? "p" : "n")));
                    }
                    if (browser || files) m.push(barCtx.mi("New Tab", "Ctrl+T", barCtx.keys(["ctrl"], "t")));
                    if (term) m.push(barCtx.mi("New Tab", "Ctrl+Shift+T", barCtx.keys(["ctrl", "shift"], "t")));
                    if (browser) m.push(barCtx.mi("Reopen Closed Tab", "Ctrl+Shift+T", barCtx.keys(["ctrl", "shift"], "t")));
                    if (!term && !files) m.push(barCtx.mi("Open\u2026", "Ctrl+O", barCtx.keys(["ctrl"], "o")));
                    if (!term && !files) {
                        m.push(barCtx.msep());
                        m.push(barCtx.mi(browser ? "Save Page As\u2026" : "Save", "Ctrl+S", barCtx.keys(["ctrl"], "s")));
                        if (!browser) m.push(barCtx.mi("Save As\u2026", "Ctrl+Shift+S", barCtx.keys(["ctrl", "shift"], "s")));
                        m.push(barCtx.mi("Print\u2026", "Ctrl+P", barCtx.keys(["ctrl"], "p")));
                    }
                    m.push(barCtx.msep());
                    if (browser || files || editor) m.push(barCtx.mi("Close Tab", "Ctrl+W", barCtx.keys(["ctrl"], "w")));
                    if (term) m.push(barCtx.mi("Close Tab", "Ctrl+Shift+W", barCtx.keys(["ctrl", "shift"], "w")));
                    m.push(barCtx.mi("Close Window", "", function () { var go = barCtx.disp('hl.dsp.window.close()'); if (barCtx.hub && barCtx.hub.closeQuietly) barCtx.hub.closeQuietly(go); else go(); }));
                }
                m.push(barCtx.msep());
                if (aw) m.push(barCtx.mi("Screenshot Window", "", function () { barCtx.shotWindow(aw); }));
                m.push(barCtx.mi("Screenshot Selection\u2026", "", function () { barCtx.shot("sel"); }));
                m.push(barCtx.mi("Screenshot Screen", "", function () { barCtx.shot(""); }));
                m.push(barCtx.mi(barCtx.recording ? "Stop Screen Recording" : "Start Screen Recording", "", function () { barCtx.toggleRecording(); }));
                m.push(barCtx.mi("Pick Color", "", function () { barCtx.pickColor(); }));
            } else if (name === "edit") {
                if (has && term) {
                    m.push(barCtx.mi("Copy", "Ctrl+Shift+C", barCtx.keys(["ctrl", "shift"], "c")));
                    m.push(barCtx.mi("Paste", "Ctrl+Shift+V", barCtx.keys(["ctrl", "shift"], "v")));
                } else if (has) {
                    m.push(barCtx.mi("Undo", "Ctrl+Z", barCtx.keys(["ctrl"], "z")));
                    m.push(barCtx.mi("Redo", "Ctrl+Shift+Z", barCtx.keys(["ctrl", "shift"], "z")));
                    m.push(barCtx.msep());
                    m.push(barCtx.mi("Cut", "Ctrl+X", barCtx.keys(["ctrl"], "x")));
                    m.push(barCtx.mi("Copy", "Ctrl+C", barCtx.keys(["ctrl"], "c")));
                    m.push(barCtx.mi("Paste", "Ctrl+V", barCtx.keys(["ctrl"], "v")));
                    if (browser || editor) m.push(barCtx.mi("Paste and Match Style", "Ctrl+Shift+V", barCtx.keys(["ctrl", "shift"], "v")));
                    m.push(barCtx.mi("Select All", "Ctrl+A", barCtx.keys(["ctrl"], "a")));
                    m.push(barCtx.msep());
                    m.push(barCtx.mi("Find\u2026", "Ctrl+F", barCtx.keys(["ctrl"], "f")));
                }
                if (has) m.push(barCtx.msep());
                m.push(barCtx.mi("Clipboard History\u2026", "", function () { barCtx.spotOpen("clip"); }));
                m.push(barCtx.mi("Emoji & Symbols", "", function () { barCtx.spotOpen("emoji"); }));
            } else if (name === "view") {
                if (has) {
                    m.push(barCtx.mi((fsMode & 2) !== 0 ? "Exit Full Screen" : "Enter Full Screen", "", barCtx.disp('hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })')));
                    m.push(barCtx.msep());
                    m.push(barCtx.mchk("Floating", "", floating, barCtx.disp('hl.dsp.window.float({ action = "toggle" })')));
                    m.push(barCtx.dis(barCtx.mchk("Pin to All Workspaces", "", aw && aw.pinned === true, barCtx.disp('hl.dsp.window.pin({ action = "toggle" })')), !floating));
                    m.push(barCtx.dis(barCtx.mi("Center Window", "", barCtx.disp('hl.dsp.window.center()')), !floating));
                    m.push(barCtx.dis(barCtx.mi("Toggle Split Direction", "", barCtx.disp('hl.dsp.layout("togglesplit")')), floating));
                    if (!term) {
                        m.push(barCtx.msep());
                        m.push(barCtx.mi("Actual Size", "Ctrl+0", barCtx.keys(["ctrl"], "0")));
                        m.push(barCtx.mi("Zoom In", "Ctrl+=", barCtx.keys(["ctrl"], "equal")));
                        m.push(barCtx.mi("Zoom Out", "Ctrl+-", barCtx.keys(["ctrl"], "minus")));
                    }
                    if (browser || files) {
                        m.push(barCtx.msep());
                        m.push(barCtx.mi("Reload", "F5", barCtx.keys([], "F5")));
                        if (browser) {
                            m.push(barCtx.mi("Reload Ignoring Cache", "Ctrl+Shift+R", barCtx.keys(["ctrl", "shift"], "r")));
                            m.push(barCtx.mi("Developer Tools", "F12", barCtx.keys([], "F12")));
                        }
                    }
                    m.push(barCtx.msep());
                }
                m.push(barCtx.mchk("Dark Mode", "", barCtx.darkMode, function () { barCtx.setAppearance(barCtx.darkMode ? "light" : "dark"); }));
            } else if (name === "window") {
                if (has) {
                    var tileAct = function (preset) {
                        return function () { if (barCtx.hub && barCtx.hub.wm) barCtx.hub.wm.tileWindow(preset, aw ? aw.address : ""); };
                    };
                    m.push(barCtx.mi("Minimize", "", function () {
                        if (barCtx.hub && barCtx.hub.minimizeWindow) barCtx.hub.minimizeWindow(aw ? aw.address : "");
                        else barCtx.disp('hl.dsp.window.move({ workspace = "special:minimized", follow = false })')();
                    }));
                    m.push(barCtx.mchk("Zoom", "", (fsMode & 1) !== 0, barCtx.disp('hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" })')));
                    m.push(barCtx.mi(floating ? "Tile Window" : "Float Window", "", barCtx.disp('hl.dsp.window.float({ action = "toggle" })')));
                    m.push(barCtx.msep());
                    m.push(barCtx.mi("Fill", "", tileAct("fill")));
                    m.push(barCtx.mi("Center", "", tileAct("center")));
                    m.push(barCtx.mi("Move & Resize: Left Half", "", tileAct("left")));
                    m.push(barCtx.mi("Move & Resize: Right Half", "", tileAct("right")));
                    m.push(barCtx.mi("Move & Resize: Top Half", "", tileAct("top")));
                    m.push(barCtx.mi("Move & Resize: Bottom Half", "", tileAct("bottom")));
                    m.push(barCtx.mi("Move & Resize: Top Left Quarter", "", tileAct("top-left")));
                    m.push(barCtx.mi("Move & Resize: Top Right Quarter", "", tileAct("top-right")));
                    m.push(barCtx.mi("Move & Resize: Bottom Left Quarter", "", tileAct("bottom-left")));
                    m.push(barCtx.mi("Move & Resize: Bottom Right Quarter", "", tileAct("bottom-right")));
                    m.push(barCtx.mi("Move & Resize: Left & Right", "", tileAct("arrange-left-right")));
                    m.push(barCtx.mi("Return to Previous Size", "", tileAct("restore")));
                    m.push(barCtx.msep());
                    if (Quickshell.screens.length > 1) m.push(barCtx.mi("Move to Next Monitor", "", barCtx.disp('hl.dsp.window.move({ monitor = "+1" })')));
                    m.push(barCtx.mi("Move to Next Workspace", "", barCtx.disp('hl.dsp.window.move({ workspace = "+1" })')));
                    m.push(barCtx.mi("Move to Previous Workspace", "", barCtx.disp('hl.dsp.window.move({ workspace = "-1" })')));
                    m.push(barCtx.msep());
                }
                m.push(barCtx.mi("Mission Control", "", function () { if (barCtx.hub && barCtx.hub.mc) barCtx.hub.mc.toggleMission(""); }));
                if (has) m.push(barCtx.mi("App Expos\u00e9", "", function () { if (barCtx.hub && barCtx.hub.mc) barCtx.hub.mc.toggleExpose(id, ""); }));
                m.push(barCtx.mchk("Stage Manager", "", barCtx.stageManagerOn, function () { barCtx.toggleStageManager(); }));
                m.push(barCtx.mi((barCtx.hub && barCtx.hub.wm && barCtx.hub.wm.desktopRevealed) ? "Restore Desktop Windows" : "Show Desktop", "", function () { if (barCtx.hub && barCtx.hub.wm) barCtx.hub.wm.toggleRevealDesktop(""); }));
                m.push(barCtx.msep());
                m.push(barCtx.mi("Show Hidden Windows", "", barCtx.disp('hl.dsp.workspace.toggle_special("hidden")')));
                m.push(barCtx.mi("Show Minimized Windows", "", barCtx.disp('hl.dsp.workspace.toggle_special("minimized")')));
                var tls = ToplevelManager.toplevels.values;
                if (tls.length > 0) m.push(barCtx.msep());
                for (i = 0; i < tls.length && i < 8; i++) {
                    (function (w) {
                        var t = (w.title && w.title.length > 0) ? w.title : w.appId;
                        m.push(barCtx.mchk(t, "", w.activated, function () { w.activate(); }));
                    })(tls[i]);
                }
            } else if (name === "help") {
                m.push(barCtx.mi("Search\u2026", "", function () { barCtx.search(); }));
                if (has) m.push(barCtx.mi(n + " Help", "", function () { barCtx.helpFor(id, n); }));
                m.push(barCtx.msep());
                m.push(barCtx.mi("Hyprland Keybinds", "", function () { Quickshell.execDetached(["xdg-open", "https://github.com/0-ss/MacShell#hyprland-configuration-lua"]); }));
                m.push(barCtx.mi("Reload Hyprland Config", "", function () { Quickshell.execDetached(["hyprctl", "reload"]); }));
                m.push(barCtx.msep());
                m.push(barCtx.mi("Hyprland Wiki", "", function () { Quickshell.execDetached(["xdg-open", "https://wiki.hypr.land"]); }));
                m.push(barCtx.mi("Quickshell Documentation", "", function () { Quickshell.execDetached(["xdg-open", "https://quickshell.org/docs"]); }));
            }
        }
        return m;
    }
    function allMenuSearchPool() {
        var pool = [];
        if (barCtx.globalMenuEnabled && barCtx.dbusMenus && barCtx.dbusMenus.length > 0) {
            for (var i = 0; i < barCtx.dbusMenus.length; i++) {
                var dm = barCtx.dbusMenus[i];
                if (!dm || !dm.label) continue;
                pool.push({ label: dm.label, items: convertDbusItems(dm.items || []) });
            }
            pool.push({ label: I18n.tr("Help"), items: menuModelFor("help") });
            return pool;
        }
        var cats = [
            { id: "app", label: barCtx.appName },
            { id: "file", label: I18n.tr("File") },
            { id: "edit", label: I18n.tr("Edit") },
            { id: "view", label: I18n.tr("View") },
            { id: "window", label: I18n.tr("Window") },
            { id: "help", label: I18n.tr("Help") }
        ];
        for (var j = 0; j < cats.length; j++) {
            pool.push({ label: cats[j].label, items: menuModelFor(cats[j].id) });
        }
        return pool;
    }

    // BUG-189: the open submenu chain found again in a refreshed menu. Each level's parent entry is looked up in the old
    // level, then matched in the new one by its DBusMenu id (by label for menus without ids); a level that is gone cuts the chain.
    function remapMenuStack(stack, oldModel, newModel) {
        var out = [], oldItems = oldModel || [], newItems = newModel || [], i, j;
        for (i = 0; i < stack.length; i++) {
            var lvl = stack[i], src = null, hit = null;
            for (j = 0; j < oldItems.length && !src; j++) if (oldItems[j] && oldItems[j].children === lvl.items) src = oldItems[j];
            for (j = 0; j < newItems.length && !hit; j++) {
                var it = newItems[j];
                if (!it || !Array.isArray(it.children) || it.children.length === 0) continue;
                if (src && src.dbusId !== undefined ? it.dbusId === src.dbusId : it.label === lvl.title) hit = it;
            }
            if (!hit) break;
            out.push({ title: hit.label, items: hit.children });
            oldItems = lvl.items || [];
            newItems = hit.children;
        }
        return out;
    }
}
