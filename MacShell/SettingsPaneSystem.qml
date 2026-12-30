// The system pages of System Settings: Applications, Storage, Privacy, Accessibility, Autostart Apps, Date & Time, Printers, Sharing, Software Update, About.
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import QtQuick.Controls
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import "shared/Contrast.js" as Contrast
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "SearchCore.js" as SearchCore
import "SystemSettingsPanes.js" as SysPanes

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ storage: paneStorage, sysupdate: paneSysUpdate, datetime: paneDateTime, loginitems: paneLoginItems, sharing: paneSharing, accessibility: paneAccessibility, privacy: panePrivacy, printers: panePrinters, apps: paneApps, about: paneAbout })[paneId]
    function accentOnCard(c, bg) {
        if (Contrast.ratio(c, bg) >= 4.5) return c;
        for (var f = 2; f <= 5; f += 0.5) {
            var d = Qt.darker(c, f);
            if (Contrast.ratio(d, bg) >= 4.5) return d;
        }
        return Contrast.textFor(bg);
    }

    // ── Applications ──
    Component {
        id: paneApps
        Column {
            id: appsCol
            spacing: 10
            readonly property int pinCount: root.items.filter(function (i) {
                return i.kind === "app" && i.pinned && !i.special;
            }).length

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Kept in Dock") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    visible: appsCol.pinCount === 0
                    title: I18n.tr("No apps are kept in the Dock")
                    subtitle: I18n.tr("Right-click a running app and choose Keep in Dock.")
                }
                Repeater {
                    model: root.items
                    delegate: SettingsControls.SRow {
                        id: appRow
                        required property var modelData
                        t: pal
                        visible: modelData.kind === "app" && modelData.pinned === true && !modelData.special
                        title: modelData.name || ""
                        iconSource: modelData.icon ? root.iconSrc(modelData.icon) : ""
                        SettingsControls.SButton {
                            t: pal
                            text: I18n.tr("Remove")
                            onClicked: root.togglePin(appRow.modelData)
                        }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; text: I18n.tr("Drag icons in the Dock to reorder them. Pins are saved to ~/.config/macdock/pinned.json.") }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Reset Dock Items")
                    subtitle: I18n.tr("Go back to the default set of apps")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Reset"); onClicked: root.resetPins() }
                }
            }
        }
    }

    // ── Storage ──
    Component {
        id: paneStorage
        Column {
            id: storagePaneCol
            spacing: 10
            property var info: prefsWindow.storageCache
            Component.onCompleted: {
                if (prefsWindow.storageCacheTs > 0 && (Date.now() - prefsWindow.storageCacheTs) < prefsWindow.storageCacheTtlMs) {
                    info = prefsWindow.storageCache;
                } else {
                    stProc.running = true;
                }
            }
            function sizeText(gb) { return Units.size(gb * 1073741824, Qt.locale().decimalPoint); }
            function rescan() {
                if (!stProc.running) stProc.running = true;
            }
            Process {
                id: stProc
                command: ["sh", "-c",
                    "df -Pk \"$HOME\" 2>/dev/null | awk 'NR==2{printf \"DF\\t%s\\t%s\\t%s\\n\",$2,$3,$4}'; " +
                    "du_cmd='du -sk'; command -v ionice >/dev/null 2>&1 && du_cmd='ionice -c3 du -sk'; " +
                    "for pair in Documents:$HOME/Documents Downloads:$HOME/Downloads Pictures:$HOME/Pictures Videos:$HOME/Videos Cache:$HOME/.cache Trash:$HOME/.local/share/Trash; do " +
                    "  n=${pair%%:*}; p=${pair#*:}; [ -d \"$p\" ] && $du_cmd \"$p\" 2>/dev/null | awk -v n=\"$n\" '{printf \"CAT\\t%s\\t%s\\n\",n,$1}'; done"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var parsed = SysPanes.parseStorageBreakdown(text);
                        prefsWindow.storageCache = parsed;
                        prefsWindow.storageCacheTs = Date.now();
                        storagePaneCol.info = parsed;
                    }
                }
            }
            Process {
                id: emptyTrashProc
                command: ["sh", "-c",
                    "command -v ktrash6 >/dev/null 2>&1 && ktrash6 --empty && exit 0; " +
                    "command -v ktrash5 >/dev/null 2>&1 && ktrash5 --empty && exit 0; " +
                    "d=\"${XDG_DATA_HOME:-$HOME/.local/share}/Trash\"; " +
                    "chmod -R u+w \"$d/files\" 2>/dev/null; " +
                    "find \"$d/files\" \"$d/info\" -mindepth 1 -delete 2>/dev/null; " +
                    "rm -f \"$d/directorysizes\""]
                onExited: {
                    if (root.trashCheck) root.trashCheck();
                    storagePaneCol.rescan();
                }
            }
            Process {
                id: clearCacheProc
                // $1: the glass video on screen (kept), $2: 1 while the bar is writing a new one (glass is left alone then)
                property string keep: ""
                property bool building: false
                command: ["sh", "-c",
                    "c=\"$HOME/.cache/macshell\"; rm -rf \"$c/canvas\" \"$c/thumbs\"; [ \"$2\" = 1 ] && exit 0; " +
                    "for f in \"$c\"/glass/*; do [ \"$f\" = \"$1\" ] || rm -rf -- \"$f\"; done",
                    "sh", keep, building ? "1" : "0"]
                function start() {
                    if (running) return;
                    keep = root.bar ? root.bar.glassVideo : "";
                    building = !!root.bar && root.bar.glassProxyFor !== "";
                    running = true;
                }
                onExited: {
                    var bar = root.bar;
                    if (bar) {
                        if (!building) {
                            var left = {};
                            for (var v in bar.glassProxy) if (bar.glassProxy[v] === keep) left[v] = keep;
                            bar.glassProxy = left;
                            bar.glassProxyEnsure();
                        }
                        bar.wpRefresh();
                    }
                    storagePaneCol.rescan();
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Disk Usage")
                    subtitle: storagePaneCol.info.totalGb > 0
                              ? (storagePaneCol.sizeText(storagePaneCol.info.usedGb) + " " + I18n.tr("used of") + " " + storagePaneCol.sizeText(storagePaneCol.info.totalGb) + " (" + storagePaneCol.sizeText(storagePaneCol.info.availGb) + " " + I18n.tr("free") + ")")
                              : I18n.tr("Scanning disk\u2026")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: storagePaneCol.rescan() }
                }
                Item {
                    width: parent.width; height: 22
                    Rectangle {
                        x: 12; anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 24; height: 12; radius: 6
                        color: pal.ctrl; clip: true
                        Row {
                            anchors.fill: parent; spacing: 1
                            Repeater {
                                model: storagePaneCol.info.segments || []
                                delegate: Rectangle {
                                    required property var modelData
                                    height: parent.height
                                    width: Math.max(modelData.gb > 0.01 ? 6 : 0, (storagePaneCol.info.totalGb > 0 ? (modelData.gb / storagePaneCol.info.totalGb) : 0) * parent.width)
                                    color: modelData.color
                                }
                            }
                        }
                    }
                }
                Repeater {
                    model: storagePaneCol.info.segments || []
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: I18n.tr(modelData.name)
                        subtitle: storagePaneCol.sizeText(modelData.gb)
                        Rectangle { width: 10; height: 10; radius: 5; color: modelData.color }
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Empty Trash")
                    subtitle: I18n.tr("Permanently remove files from the Trash folder")
                    SettingsControls.SButton {
                        id: emptyTrashBtn
                        property bool armed: false
                        property real armedAt: 0
                        t: pal; destructive: armed
                        text: armed ? I18n.tr("Click again to confirm") : I18n.tr("Empty Trash")
                        Timer { id: emptyTrashReset; interval: 4000; onTriggered: emptyTrashBtn.armed = false }
                        onClicked: {
                            if (emptyTrashProc.running || (armed && Date.now() - armedAt < 600)) return;     // a double click is no confirmation
                            armed = !armed;
                            if (armed) { armedAt = Date.now(); emptyTrashReset.restart(); return; }
                            emptyTrashReset.stop();
                            emptyTrashProc.running = true;
                            if (root.trashEmptyAnimAll) root.trashEmptyAnimAll();
                            if (root.bar && root.bar.playSound) root.bar.playSound("trash", 0.8);
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Clear MacShell Cache")
                    subtitle: I18n.tr("Remove cached thumbnails and shader proxies in ~/.cache/macshell")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Clear Cache"); onClicked: clearCacheProc.start() }
                }
            }
        }
    }

    // ── Privacy & Security ──
    Component {
        id: panePrivacy
        Column {
            id: privPaneCol
            spacing: 10
            property string fwState: ""
            readonly property string fwStatus: ({
                active: I18n.tr("Active"),
                inactive: I18n.tr("Inactive"),
                admin: I18n.tr("Administrator rights are needed to read the firewall status"),
                none: I18n.tr("No firewall tool detected")
            })[fwState] || I18n.tr("Checking\u2026")
            Component.onCompleted: fwProc.running = true
            Process {
                id: fwProc
                // `ufw status` needs root, so ufw is read from its config and its unit instead
                command: ["sh", "-c",
                    "has() { command -v \"$1\" >/dev/null 2>&1; }; on() { systemctl is-active -q \"$1\" 2>/dev/null; }; " +
                    "if has firewall-cmd && { firewall-cmd --state >/dev/null 2>&1 || on firewalld; }; then echo active; " +
                    "elif has ufw; then if [ ! -r \"$1\" ]; then echo admin; elif ! grep -qi '^ENABLED=yes' \"$1\"; then echo inactive; elif on ufw; then echo active; else echo admin; fi; " +
                    "elif has firewall-cmd; then echo inactive; else echo none; fi",
                    "sh", "/etc/ufw/ufw.conf"]
                stdout: StdioCollector { onStreamFinished: privPaneCol.fwState = text.trim() }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Firewall")
                    subtitle: privPaneCol.fwStatus
                    SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!fwProc.running) fwProc.running = true }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Microphone access")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.mic.length > 0) ? root.bar.privacy.mic.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Camera access")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.cam.length > 0) ? root.bar.privacy.cam.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Screen sharing / capture")
                    subtitle: (root.bar && root.bar.privacy && root.bar.privacy.share.length > 0) ? root.bar.privacy.share.join(", ") : I18n.tr("No active apps")
                    Item { width: 1; height: 1 }
                }
            }
        }
    }

    // ── Accessibility ──
    Component {
        id: paneAccessibility
        Column {
            id: accPaneCol
            spacing: 10
            property real zoomLevel: 1.0
            property int cursorSize: 24
            property string cursorTheme: "default"
            readonly property string accStateFile: (Quickshell.env("XDG_CONFIG_HOME") || (Quickshell.env("HOME") + "/.config")) + "/macshell/accessibility.json"
            function persistAcc() {
                var payload = JSON.stringify({ zoomLevel: Number(zoomLevel.toFixed(2)), cursorSize: Math.round(cursorSize) });
                Quickshell.execDetached(["sh", "-c",
                    "p=\"$1\"; mkdir -p \"$(dirname \"$p\")\" && t=$(mktemp \"${p}.XXXXXX\") && printf '%s\\n' \"$2\" > \"$t\" && mv -f \"$t\" \"$p\"",
                    "sh", accStateFile, payload]);
            }
            Component.onCompleted: accReadProc.running = true
            Process {
                id: accReadProc
                command: ["sh", "-c",
                    "z=$(hyprctl -j getoption cursor:zoom_factor 2>/dev/null); " +
                    "f=\"$1\"; s=''; [ -r \"$f\" ] && s=$(cat \"$f\" 2>/dev/null); " +
                    "t=\"${XCURSOR_THEME:-}\"; [ -n \"$t\" ] || t=$(gsettings get org.gnome.desktop.interface cursor-theme 2>/dev/null | tr -d \"'\"); " +
                    "printf '%s\\n---\\n%s\\n---\\n%s\\n---\\n%s\\n' \"$z\" \"$s\" \"${XCURSOR_SIZE:-24}\" \"${t:-default}\"",
                    "sh", accPaneCol.accStateFile]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var parts = String(text || "").split("\n---\n");
                        var zRaw = (parts[0] || "").trim();
                        var sRaw = (parts[1] || "").trim();
                        var envCur = parseInt((parts[2] || "").trim(), 10);
                        accPaneCol.cursorTheme = (parts[3] || "").trim() || "default";
                        var zGot = false;
                        if (zRaw) {
                            try {
                                var zo = JSON.parse(zRaw);
                                if (typeof zo.float === "number" && zo.float >= 1.0) {
                                    accPaneCol.zoomLevel = Math.max(1.0, Math.min(3.0, zo.float));
                                    zGot = true;
                                }
                            } catch (e) {}
                        }
                        if (sRaw) {
                            try {
                                var so = JSON.parse(sRaw);
                                if (!zGot && typeof so.zoomLevel === "number" && so.zoomLevel >= 1.0)
                                    accPaneCol.zoomLevel = Math.max(1.0, Math.min(3.0, so.zoomLevel));
                                if (typeof so.cursorSize === "number" && so.cursorSize >= 16)
                                    accPaneCol.cursorSize = Math.max(16, Math.min(64, Math.round(so.cursorSize)));
                            } catch (e) {}
                        } else if (!isNaN(envCur) && envCur >= 16 && envCur <= 64) {
                            accPaneCol.cursorSize = envCur;
                        }
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Reduce motion")
                    subtitle: I18n.tr("Simplify Spotlight, Dock, and popover animations")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.reduceMotion : false; onToggled: v => { if (root.bar) root.bar.reduceMotion = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Reduce transparency")
                    subtitle: I18n.tr("Solid menu bar, menus and Control Center instead of Liquid Glass. Saves GPU memory, animations stay")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.reduceTransparency : false; onToggled: v => { if (root.bar) root.bar.reduceTransparency = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Show borders")
                    subtitle: I18n.tr("Outline glass buttons, popovers, Control Center tiles and the Dock")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showBorders : false; onToggled: v => { if (root.bar) root.bar.showBorders = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Increase contrast")
                    subtitle: I18n.tr("Make glass less transparent and secondary text easier to read")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.increaseContrast : false; onToggled: v => { if (root.bar) root.bar.increaseContrast = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Screen zoom")
                    subtitle: Math.round(accPaneCol.zoomLevel * 100) + "%"
                    SettingsControls.SSlider {
                        t: pal; from: 1.0; to: 3.0; stepSize: 0.25; value: accPaneCol.zoomLevel; resetValue: 1.0
                        leftLabel: "100%"; rightLabel: "300%"
                        onMoved: v => {
                            accPaneCol.zoomLevel = v;
                            Quickshell.execDetached(["hyprctl", "eval", "hl.config({ cursor = { zoom_factor = " + v.toFixed(2) + " } })"]);
                            accPaneCol.persistAcc();
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Cursor size")
                    subtitle: accPaneCol.cursorSize + " px"
                    SettingsControls.SSlider {
                        t: pal; from: 16; to: 64; stepSize: 4; value: accPaneCol.cursorSize; resetValue: 24
                        leftLabel: "16"; rightLabel: "64"
                        onMoved: v => {
                            accPaneCol.cursorSize = Math.round(v);
                            Quickshell.execDetached(["hyprctl", "setcursor", accPaneCol.cursorTheme, String(accPaneCol.cursorSize)]);
                            accPaneCol.persistAcc();
                        }
                    }
                }
            }
        }
    }

    // ── Autostart Apps / XDG Autostart ──
    Component {
        id: paneLoginItems
        Column {
            id: loginPaneCol
            spacing: 10
            property var entries: []
            property var writeQueue: []
            property bool pickerOpen: false
            property bool pickerLoaded: false
            property string pickerQuery: ""
            property var pickerCatalog: []
            property var pickerIndex: []

            readonly property var liveMonitors: {
                var out = [], seen = {}, ml = root ? (root.monList || []) : [];
                function descOf(name) {
                    for (var j = 0; j < ml.length; j++) if (ml[j] && ml[j].name === name) return String(ml[j].description || "");
                    return "";
                }
                var qs = (typeof Quickshell !== "undefined" && Quickshell.screens) ? Quickshell.screens : [];
                for (var i = 0; i < qs.length; i++) {
                    var q = qs[i] || {}, nm = String(q.name || q.model || "").trim();
                    if (!nm || seen[nm]) continue;
                    seen[nm] = true;
                    out.push({ name: nm, description: descOf(nm) });
                }
                for (var k = 0; k < ml.length; k++) {
                    var m = ml[k] || {}, n = String(m.name || "").trim();
                    if (!n || seen[n] || m.disabled) continue;
                    seen[n] = true;
                    out.push({ name: n, description: String(m.description || "") });
                }
                return out;
            }
            readonly property var pickerResults: {
                if (!pickerOpen || !pickerLoaded) return [];
                var q = pickerQuery.trim();
                if (q === "") return pickerCatalog.slice(0, 80);
                return SearchCore.searchApps(pickerIndex, q, ({})).slice(0, 80);
            }

            Component.onCompleted: {
                if (root) root.refreshMons();
                liProc.running = true;
            }
            function monitorOptionsFor(saved) {
                return SysPanes.autostartMonitorOptions(liveMonitors, saved || "", I18n.tr("Default"), I18n.tr("(disconnected)"));
            }
            function monitorLabels(saved) {
                return monitorOptionsFor(saved).map(function (o) { return o.label; });
            }
            function monitorIndex(saved) {
                var opts = monitorOptionsFor(saved), s = saved || "";
                for (var i = 0; i < opts.length; i++) if (opts[i].name === s) return i;
                return 0;
            }
            function monitorNameAt(saved, idx) {
                var opts = monitorOptionsFor(saved);
                return opts[idx] ? opts[idx].name : "";
            }
            function enqueueWrite(path, content) {
                writeQueue = writeQueue.concat([{ path: path, content: content }]);
                if (!liToggleProc.running) runNextWrite();
            }
            function runNextWrite() {
                if (writeQueue.length === 0) return;
                var job = writeQueue[0];
                writeQueue = writeQueue.slice(1);
                if (job.content === null) {
                    liToggleProc.command = ["sh", "-c", "rm -f -- \"$1\"", "sh", job.path];
                } else {
                    var body = String(job.content).replace(/\n+$/, "");
                    liToggleProc.command = ["sh", "-c",
                        "umask 077; f=\"$1\"; shift; mkdir -p -- \"${f%/*}\" || exit 1; " +
                        "t=$(mktemp \"${f}.XXXXXX\") || exit 1; trap 'rm -f -- \"$t\"' EXIT; " +
                        "printf '%s\\n' \"$@\" > \"$t\" && mv -f -- \"$t\" \"$f\"",
                        "sh", job.path].concat(body === "" ? [""] : body.split("\n"));
                }
                liToggleProc.running = true;
            }
            function refresh() { if (!liProc.running) liProc.running = true; }
            function updateEntry(entry, patch) {
                var next = {};
                for (var k in entry) next[k] = entry[k];
                for (var p in patch) next[p] = patch[p];
                var base = next.originalExec || next.exec;
                var wrapped = !next.background && !!next.monitor;
                var execVal = wrapped ? SysPanes.autostartExecValue(base, next.monitor) : base;
                var raw = SysPanes.updateDesktopEntry(next.raw, {
                    "Hidden": next.enabled ? "false" : "true",
                    "Exec": execVal,
                    "X-MacShell-Background": next.background ? "true" : "",
                    "X-MacShell-Monitor": next.monitor || "",
                    "X-MacShell-Exec": wrapped ? base : ""
                });
                next.exec = execVal;
                next.originalExec = base;
                next.raw = raw;
                var copy = entries.slice();
                for (var i = 0; i < copy.length; i++) if (copy[i].path === next.path) { copy[i] = next; break; }
                entries = copy;
                enqueueWrite(next.path, raw);
            }
            function removeEntry(entry) {
                var copy = entries.filter(function (e) { return e.path !== entry.path; });
                entries = copy;
                enqueueWrite(entry.path, null);
            }
            function ensurePickerCatalog() {
                if (pickerLoaded) return;
                var vals = DesktopEntries.applications.values || [], list = [];
                for (var i = 0; i < vals.length; i++) if (!vals[i].noDisplay) list.push(vals[i]);
                list.sort(function (a, b) { return String(a.name || "").localeCompare(String(b.name || "")); });
                pickerCatalog = list;
                pickerIndex = SearchCore.buildAppIndex(list);
                pickerLoaded = true;
            }
            function autostartPathFor(app) {
                return Quickshell.env("HOME") + "/.config/autostart/" + SysPanes.autostartFileName(app.id || app.name);
            }
            function isAppAdded(app) {
                var path = autostartPathFor(app);
                for (var i = 0; i < entries.length; i++) if (entries[i].path === path) return true;
                return false;
            }
            function addApp(app) {
                if (!app || isAppAdded(app)) return;
                var cmd = app.command ? Array.prototype.slice.call(app.command) : [];
                var exec = SysPanes.desktopExecFromArgv(cmd);
                if (!exec.trim()) return;
                var content = SysPanes.buildAutostartFile({
                    name: app.name || app.id || "Application",
                    comment: app.comment || "",
                    icon: app.icon || "",
                    exec: exec
                });
                pickerOpen = false;
                enqueueWrite(autostartPathFor(app), content);
            }
            function closePicker() { pickerOpen = false; pickerQuery = ""; }

            Process {
                id: liToggleProc
                onExited: {
                    if (loginPaneCol.writeQueue.length > 0) loginPaneCol.runNextWrite();
                    else loginPaneCol.refresh();
                }
            }
            Process {
                id: liProc
                command: ["sh", "-c",
                    "d=\"$HOME/.config/autostart\"; [ -d \"$d\" ] || exit 0; " +
                    "for f in \"$d\"/*.desktop; do [ -f \"$f\" ] || continue; " +
                    "printf '\\036%s\\037' \"$f\"; cat -- \"$f\"; done"]
                stdout: StdioCollector { onStreamFinished: loginPaneCol.entries = SysPanes.parseAutostartFiles(text) }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Autostart Apps")
                    subtitle: loginPaneCol.entries.length + " " + I18n.tr("apps in ~/.config/autostart")
                    Row {
                        spacing: 8
                        SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: loginPaneCol.refresh() }
                        SettingsControls.SButton { t: pal; text: I18n.tr("Add App"); onClicked: loginPaneCol.pickerOpen = true }
                    }
                }
                Repeater {
                    model: loginPaneCol.entries
                    delegate: Column {
                        id: liEntry
                        required property var modelData
                        width: parent ? parent.width : 0
                        SettingsControls.SRow {
                            t: pal
                            title: liEntry.modelData.name
                            subtitle: liEntry.modelData.path
                            subtitleOneLine: true
                            iconSource: liEntry.modelData.icon ? root.iconSrc(liEntry.modelData.icon) : root.iconSrc("")
                            Row {
                                spacing: 8
                                SettingsControls.SButton {
                                    t: pal; text: I18n.tr("Remove"); destructive: true
                                    onClicked: loginPaneCol.removeEntry(liEntry.modelData)
                                }
                                SettingsControls.SSwitch {
                                    t: pal; checked: liEntry.modelData.enabled
                                    onToggled: v => loginPaneCol.updateEntry(liEntry.modelData, { enabled: v })
                                }
                            }
                        }
                        Item {
                            width: parent.width; height: 46
                            Rectangle { x: 14; y: 0; width: parent.width - 28; height: 1; color: pal.sep }
                            Row {
                                x: 54
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 8
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Target Display")
                                    color: pal.text; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                }
                                SPopUp {
                                    id: liMonPop
                                    readonly property bool bg: liEntry.modelData.background
                                    readonly property var opts: loginPaneCol.monitorOptionsFor(liEntry.modelData.monitor)
                                    t: pal
                                    width: 190; height: 24; menuWidth: 240
                                    enabled: !bg
                                    opacity: enabled ? 1 : 0.35
                                    model: loginPaneCol.monitorLabels(liEntry.modelData.monitor)
                                    current: loginPaneCol.monitorIndex(liEntry.modelData.monitor)
                                    onPicked: function (idx) {
                                        loginPaneCol.updateEntry(liEntry.modelData, { monitor: loginPaneCol.monitorNameAt(liEntry.modelData.monitor, idx) });
                                    }
                                }
                            }
                            Row {
                                anchors.right: parent.right
                                anchors.rightMargin: 14
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 8
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Background")
                                    color: pal.text; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                                }
                                SettingsControls.SSwitch {
                                    t: pal; checked: liEntry.modelData.background
                                    onToggled: v => loginPaneCol.updateEntry(liEntry.modelData, { background: v })
                                }
                            }
                        }
                    }
                }
            }

            Loader {
                id: pickerLoader
                active: loginPaneCol.pickerOpen
                sourceComponent: Component {
                    Popup {
                        id: appPicker
                        Component.onCompleted: open()
                        parent: Overlay.overlay
                        width: 480; height: 530
                        x: Math.round((parent.width - width) / 2)
                        y: Math.round((parent.height - height) / 2)
                        padding: 0
                        modal: true; focus: true
                        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                        onOpened: {
                            loginPaneCol.ensurePickerCatalog();
                            Qt.callLater(function () { pickerSearch.forceActiveFocus(); });
                        }
                        onClosed: loginPaneCol.closePicker()
                        background: Item {
                            RectangularShadow { anchors.fill: parent; radius: 14; blur: 28; offset.y: 8; color: Qt.rgba(0, 0, 0, pal.dark ? 0.5 : 0.25) }
                            Rectangle {
                                anchors.fill: parent; radius: 14
                                color: pal.card; border.width: 1; border.color: pal.cardBorder
                            }
                        }
                        contentItem: Item {
                            Column {
                                anchors.fill: parent
                                anchors.margins: 0
                                Item {
                                    width: parent.width; height: 54
                                    Text {
                                        x: 18; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Add App")
                                        color: pal.text
                                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                                        font.pixelSize: 15; font.weight: Font.DemiBold
                                    }
                                    SettingsControls.SButton {
                                        anchors.right: parent.right; anchors.rightMargin: 16
                                        anchors.verticalCenter: parent.verticalCenter
                                        t: pal; text: I18n.tr("Cancel")
                                        onClicked: appPicker.close()
                                    }
                                    Rectangle { x: 14; y: parent.height - 1; width: parent.width - 28; height: 1; color: pal.sep }
                                }
                                Item {
                                    width: parent.width; height: 46
                                    Rectangle {
                                        x: 18; y: 8; width: parent.width - 36; height: 30; radius: 8
                                        color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                                        SettingsControls.SSearchIcon { t: pal; x: 9; anchors.verticalCenter: parent.verticalCenter }
                                        TextInput {
                                            id: pickerSearch
                                            anchors.fill: parent
                                            anchors.leftMargin: 30; anchors.rightMargin: 10
                                            verticalAlignment: TextInput.AlignVCenter
                                            clip: true; selectByMouse: true
                                            color: pal.text; selectionColor: pal.accent
                                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                                            font.pixelSize: 13
                                            text: loginPaneCol.pickerQuery
                                            onTextChanged: loginPaneCol.pickerQuery = text
                                            Keys.onEscapePressed: ev => { appPicker.close(); ev.accepted = true; }
                                        }
                                        Text {
                                            visible: pickerSearch.text === ""
                                            anchors.fill: pickerSearch
                                            anchors.leftMargin: 0
                                            verticalAlignment: Text.AlignVCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Search apps…")
                                            color: pal.text2
                                            font: pickerSearch.font
                                        }
                                    }
                                }
                                Item {
                                    width: parent.width; height: 34
                                    Text {
                                        x: 18; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Choose an app to start at login")
                                        color: pal.text2
                                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                                        font.pixelSize: 12
                                    }
                                }
                                Item {
                                    width: parent.width; height: parent.height - 54 - 46 - 34
                                    ListView {
                                        id: pickerList
                                        anchors.fill: parent
                                        anchors.leftMargin: 12; anchors.rightMargin: 12
                                        clip: true
                                        model: loginPaneCol.pickerResults
                                        spacing: 2
                                        delegate: Item {
                                            id: pickerRow
                                            required property var modelData
                                            readonly property bool added: loginPaneCol.isAppAdded(modelData)
                                            width: pickerList.width; height: 46
                                            Rectangle {
                                                anchors.fill: parent; radius: 8
                                                color: rowMa.containsMouse && !pickerRow.added ? pal.hover : "transparent"
                                            }
                                            SettingsControls.SRow {
                                                width: parent.width; height: parent.height
                                                t: pal
                                                title: pickerRow.modelData.name || ""
                                                subtitle: pickerRow.modelData.genericName || pickerRow.modelData.comment || ""
                                                subtitleOneLine: true
                                                iconSource: pickerRow.modelData.icon ? root.iconSrc(pickerRow.modelData.icon) : root.iconSrc("")
                                                Text {
                                                    visible: pickerRow.added
                                                    textFormat: Text.PlainText
                                                    text: I18n.tr("Added")
                                                    color: pal.text2
                                                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                                                    font.pixelSize: 12
                                                }
                                            }
                                            MouseArea {
                                                id: rowMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                enabled: !pickerRow.added
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: loginPaneCol.addApp(pickerRow.modelData)
                                            }
                                        }
                                    }
                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        width: parent.width; height: 26
                                        gradient: Gradient {
                                            GradientStop { position: 0.0; color: Qt.rgba(pal.card.r, pal.card.g, pal.card.b, 0) }
                                            GradientStop { position: 1.0; color: pal.card }
                                        }
                                    }
                                    Text {
                                        anchors.centerIn: parent
                                        visible: loginPaneCol.pickerResults.length === 0
                                        textFormat: Text.PlainText
                                        text: I18n.tr("No apps found")
                                        color: pal.text2
                                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                                        font.pixelSize: 13
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ── Date & Time ──
    Component {
        id: paneDateTime
        Column {
            id: dtPaneCol
            spacing: 10
            property var td: ({ timezone: "UTC", ntp: true })
            Component.onCompleted: dtProc.running = true
            Process {
                id: dtProc
                command: ["timedatectl", "status"]
                stdout: StdioCollector { onStreamFinished: dtPaneCol.td = SysPanes.parseTimedatectl(text) }
            }
            property bool ntpFailed: false
            readonly property bool ntpBusy: ntpProc.running || ntpSettle.running || dtProc.running
            Process {
                id: ntpProc
                stderr: StdioCollector { id: ntpErr }
                onExited: (code, status) => {
                    dtPaneCol.ntpFailed = code !== 0;
                    if (code === 0) ntpSettle.restart();
                    else dtProc.running = true;
                }
            }
            Timer { id: ntpSettle; interval: 400; onTriggered: dtProc.running = true }     // the unit needs a moment to change state
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Time zone")
                    subtitle: dtPaneCol.td.timezone
                    SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!dtPaneCol.ntpBusy) dtProc.running = true }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Set time and date automatically (NTP)")
                    subtitle: dtPaneCol.ntpFailed ? (ntpErr.text.trim() || I18n.tr("The time service could not be changed.")) : ""
                    SettingsControls.SSwitch {
                        t: pal; checked: dtPaneCol.td.ntp
                        enabled: !dtPaneCol.ntpBusy
                        onToggled: v => {
                            dtPaneCol.ntpFailed = false;
                            dtPaneCol.td = { timezone: dtPaneCol.td.timezone, ntp: v };
                            ntpProc.command = ["timedatectl", "set-ntp", v ? "true" : "false"];
                            ntpProc.running = true;
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("24-hour time")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.use24h : true; onToggled: v => { if (root.bar) root.bar.use24h = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Show date in menu bar")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showDate : true; onToggled: v => { if (root.bar) root.bar.showDate = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Show seconds")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showSeconds : false; onToggled: v => { if (root.bar) root.bar.showSeconds = v; } }
                }
            }
        }
    }

    // ── Printers & Scanners ──
    Component {
        id: panePrinters
        Column {
            id: prPaneCol
            spacing: 10
            property var printers: []
            Component.onCompleted: prProc.running = true
            Process {
                id: prProc
                command: ["sh", "-c", "lpstat -p 2>/dev/null || true"]
                stdout: StdioCollector { onStreamFinished: prPaneCol.printers = SysPanes.parsePrinters(text) }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("CUPS Printers")
                    subtitle: prPaneCol.printers.length > 0 ? (prPaneCol.printers.length + " " + I18n.tr("configured")) : I18n.tr("No printers configured")
                    Row {
                        spacing: 6
                        SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!prProc.running) prProc.running = true }
                        SettingsControls.SButton { t: pal; text: I18n.tr("CUPS Admin"); onClicked: Quickshell.execDetached(["xdg-open", "http://localhost:631"]) }
                    }
                }
                Repeater {
                    model: prPaneCol.printers
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal; title: modelData.name; subtitle: modelData.status
                        Item { width: 1; height: 1 }
                    }
                }
            }
        }
    }

    // ── Sharing ──
    Component {
        id: paneSharing
        Column {
            id: shPaneCol
            spacing: 10
            property bool sshOn: false
            property bool smbOn: false
            property bool vncOn: false
            property string hostName: ""
            Component.onCompleted: { shProbe.running = true; if (root.bar) { root.bar.mirrorRefresh(); root.bar.hidRefresh(); } }
            // MAC-019: never expose wayvnc on 0.0.0.0 without authentication. Start only when
            // ${XDG_CONFIG_HOME:-$HOME/.config}/wayvnc/config actively sets enable_auth=true; otherwise point
            // the user at the required config instead of starting an unauthenticated server.
            function wayvncStartCmd() {
                return "cfg=\"${XDG_CONFIG_HOME:-$HOME/.config}/wayvnc/config\"; "
                    + "title=\"$1\"; missing=\"$2\"; auth=\"$3\"; "
                    + "[ -n \"$title\" ] || title='Sharing'; "
                    + "[ -n \"$missing\" ] || missing='Install wayvnc for screen sharing'; "
                    + "[ -n \"$auth\" ] || auth='Screen sharing needs authentication: set enable_auth=true, username and password in ~/.config/wayvnc/config'; "
                    + "if [ -f \"$cfg\" ] && grep -Eiq '^[[:space:]]*enable_auth[[:space:]]*=[[:space:]]*true[[:space:]]*$' \"$cfg\"; then "
                    + "command -v wayvnc >/dev/null 2>&1 && exec wayvnc 0.0.0.0 || notify-send \"$title\" \"$missing\"; "
                    + "else notify-send \"$title\" \"$auth\"; fi";
            }
            Timer {
                id: vncResync
                interval: 700; repeat: false
                onTriggered: if (!shProbe.running) shProbe.running = true
            }
            Process {
                id: shProbe
                command: ["sh", "-c", "printf '%s\\t%s\\t%s\\t%s\\n' \"$(uname -n)\" \"$( (systemctl is-active -q sshd 2>/dev/null || systemctl is-active -q ssh 2>/dev/null) && echo active || echo inactive)\" \"$( (systemctl is-active -q smb 2>/dev/null || systemctl is-active -q smbd 2>/dev/null) && echo active || echo inactive)\" \"$(pgrep -x wayvnc >/dev/null 2>&1 && echo active || echo inactive)\""]
                stdout: StdioCollector {
                    onStreamFinished: {
                        var p = text.trim().split("\t");
                        shPaneCol.hostName = p[0] || "";
                        shPaneCol.sshOn = p[1] === "active";
                        shPaneCol.smbOn = p[2] === "active";
                        shPaneCol.vncOn = p[3] === "active";
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow { t: pal; title: I18n.tr("Local Hostname"); subtitle: shPaneCol.hostName || "linux"; SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (!shProbe.running) shProbe.running = true } }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Remote Login (SSH)"); subtitle: shPaneCol.sshOn ? I18n.tr("Active") : I18n.tr("Inactive")
                    SettingsControls.SButton { t: pal; text: shPaneCol.sshOn ? I18n.tr("Stop") : I18n.tr("Start"); onClicked: { root.openTerminalCommand("sudo systemctl " + (shPaneCol.sshOn ? "stop" : "start") + " sshd || sudo systemctl " + (shPaneCol.sshOn ? "stop" : "start") + " ssh"); } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("File Sharing (SMB / Samba)"); subtitle: shPaneCol.smbOn ? I18n.tr("Active") : I18n.tr("Inactive")
                    SettingsControls.SButton { t: pal; text: shPaneCol.smbOn ? I18n.tr("Stop") : I18n.tr("Start"); onClicked: { root.openTerminalCommand("sudo systemctl " + (shPaneCol.smbOn ? "stop" : "start") + " smb || sudo systemctl " + (shPaneCol.smbOn ? "stop" : "start") + " smbd"); } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Screen Sharing (wayvnc)"); subtitle: shPaneCol.vncOn ? I18n.tr("Running") : I18n.tr("Off")
                    SettingsControls.SSwitch {
                        t: pal; checked: shPaneCol.vncOn
                        onToggled: v => {
                            if (v) {
                                Quickshell.execDetached(["sh", "-c", shPaneCol.wayvncStartCmd(), "sh", I18n.tr("Sharing"), I18n.tr("Install wayvnc for screen sharing"), I18n.tr("Screen sharing needs authentication: set enable_auth=true, username and password in ~/.config/wayvnc/config")]);
                                shPaneCol.vncOn = false;
                                vncResync.restart();
                            } else {
                                Quickshell.execDetached(["pkill", "-x", "wayvnc"]);
                                shPaneCol.vncOn = false;
                            }
                        }
                    }
                }
            }
            // iPhone Mirroring: opt-in AirPlay receiver (uxplay); the bar owns the process, this only flips its setting
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("iPhone Mirroring") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    id: mirrorRow
                    readonly property string st: root.bar ? root.bar.mirrorState : ""
                    readonly property bool on: !!root.bar && root.bar.iphoneMirroring
                    t: pal; title: I18n.tr("iPhone Mirroring (AirPlay / UxPlay)")
                    subtitle: st === "missing" ? I18n.tr("uxplay is not installed \u2013 install it with: sudo pacman -S uxplay")
                              : st === "running" ? I18n.tr("Active \u2013 your iPhone or iPad can mirror to this computer")
                              : on ? I18n.tr("Starting\u2026")
                              : st === "" ? I18n.tr("Off") : I18n.tr("Available \u2013 off")
                    SettingsControls.SSwitch {
                        t: pal
                        enabled: mirrorRow.st !== "missing"
                        opacity: enabled ? 1 : 0.4
                        checked: !!root.bar && root.bar.iphoneMirroring
                        onToggled: v => { if (root.bar) root.bar.iphoneMirroring = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Device Name"); subtitle: I18n.tr("Shown on the iPhone under Screen Mirroring")
                    Rectangle {
                        width: 210; height: 26; radius: 6
                        color: pal.ctrl
                        border.width: 1
                        border.color: pal.cardBorder
                        TextInput {
                            id: mirrorName
                            anchors.fill: parent
                            anchors.leftMargin: 8; anchors.rightMargin: 8
                            verticalAlignment: TextInput.AlignVCenter
                            clip: true
                            selectByMouse: true
                            maximumLength: 63
                            color: pal.text
                            selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                            font.pixelSize: 12
                            text: root.bar ? root.bar.iphoneMirroringName : ""
                            function sync() { text = Qt.binding(function () { return root.bar ? root.bar.iphoneMirroringName : ""; }); }
                            onEditingFinished: {
                                if (root.bar && root.bar.iphoneMirroringName !== text.trim()) root.bar.iphoneMirroringName = text.trim();
                                mirrorName.sync();
                            }
                            Connections {
                                target: root ? root.bar : null
                                function onIphoneMirroringNameChanged() { mirrorName.sync(); }
                            }
                        }
                        Text {
                            visible: mirrorName.text === "" && !mirrorName.activeFocus
                            anchors.fill: mirrorName
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            color: pal.text2
                            font: mirrorName.font
                            textFormat: Text.PlainText
                            text: shPaneCol.hostName || "MacShell"
                        }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; text: I18n.tr("Shows your iPhone or iPad screen and sound in a window. Needs avahi-daemon and the same network. To control it from the PC, turn on PC \u2192 iPhone Control below.") }

            // PC -> iPhone control: opt-in Bluetooth LE mouse + keyboard (assets/iphone-hid-ctl.sh); the bar owns the process
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("PC \u2192 iPhone Control (Bluetooth HID)") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    id: hidRow
                    readonly property string st: root.bar ? root.bar.hidState : ""
                    readonly property var info: root.bar ? root.bar.hidInfo : ({})
                    readonly property bool on: !!root.bar && root.bar.iphoneControl
                    readonly property bool connected: st === "running" && info.link === "connected"
                    // badge: [text, color]
                    readonly property var badge: !on ? (st === "unavailable" ? [I18n.tr("Not Available"), pal.warn] : [I18n.tr("Off"), pal.text2])
                        : st !== "running" ? [I18n.tr("Starting\u2026"), pal.text2]
                        : info.passkey ? [I18n.tr("Pairing"), pal.info]
                        : info.capture === "1" ? [I18n.tr("Controlling"), pal.info]
                        : connected ? [I18n.tr("Connected"), pal.ok]
                        : [I18n.tr("Waiting for iPhone"), pal.warn]
                    t: pal; title: I18n.tr("Control iPhone with Mouse and Keyboard")
                    subtitle: st === "unavailable" && !on && root.bar ? root.bar.hidNeedText(info.need)
                              : !on ? I18n.tr("The iPhone or iPad uses this computer as a Bluetooth mouse and keyboard")
                              : info.passkey ? I18n.tr("Pairing code: ") + info.passkey + I18n.tr(" \u2013 type it on your iPhone")
                              : info.capture === "1" ? I18n.tr("Mouse and keyboard control the iPhone \u2013 Ctrl+Alt+Esc gives them back")
                              : connected ? I18n.tr("Connected \u2013 press Super+Ctrl+I or Control iPhone to take over")
                              : info.pairing === "1" ? I18n.tr("Ready to pair \u2013 open Settings \u203a Bluetooth on your iPhone")
                              : I18n.tr("Waiting for a paired iPhone to connect")
                    Row {
                        spacing: 10
                        Rectangle {
                            anchors.verticalCenter: parent.verticalCenter
                            width: hidBadge.implicitWidth + 14; height: 18; radius: 9
                            color: Qt.rgba(0, 0, 0, 0)
                            border.width: 1
                            border.color: hidRow.badge[1]
                            Text {
                                id: hidBadge
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: hidRow.badge[0]
                                color: hidRow.badge[1]
                                font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 10; font.weight: Font.DemiBold
                            }
                        }
                        SettingsControls.SSwitch {
                            t: pal
                            anchors.verticalCenter: parent.verticalCenter
                            enabled: hidRow.on || hidRow.st !== "unavailable"
                            opacity: enabled ? 1 : 0.4
                            checked: hidRow.on
                            onToggled: v => { if (root.bar) root.bar.iphoneControl = v; }
                        }
                    }
                }
                SettingsControls.SRow {
                    visible: hidRow.on
                    t: pal; title: I18n.tr("Take Control"); subtitle: I18n.tr("Super+Ctrl+I \u2013 Ctrl+Alt+Esc gives mouse and keyboard back")
                    Row {
                        spacing: 8
                        SettingsControls.SButton { t: pal; text: I18n.tr("Pair New iPhone"); enabled: hidRow.st === "running"; opacity: enabled ? 1 : 0.4; onClicked: root.bar.hidSignal("pair") }
                        SettingsControls.SButton { t: pal; text: I18n.tr("Control iPhone"); enabled: hidRow.connected; opacity: enabled ? 1 : 0.4; onClicked: root.bar.hidSignal("capture") }
                    }
                }
                Timer {
                    interval: 2000; repeat: true
                    running: hidRow.on && prefsWindow.visible
                    onTriggered: if (root.bar) root.bar.hidRefresh()
                }
            }
            SettingsControls.SLabel { t: pal; text: I18n.tr("Once: on the iPhone turn on Settings \u203a Accessibility \u203a Touch \u203a AssistiveTouch, then pair under Settings \u203a Bluetooth and type the code shown here. Super+Ctrl+I hands mouse and keyboard to the iPhone; Ctrl+Alt+Esc always gives them back.") }
        }
    }

    // ── System Software Update ──
    Component {
        id: paneSysUpdate
        Column {
            id: updPaneCol
            spacing: 10
            property var info: ({ count: 0, sample: [] })
            property bool checking: false
            property string checkError: ""
            property int lastExitCode: 0
            Component.onCompleted: checkNow()
            function checkNow() {
                if (!updProc.running) {
                    checkError = "";
                    lastExitCode = 0;
                    checking = true;
                    updProc.running = true;
                }
            }
            Process {
                id: updProc
                command: ["sh", "-c",
                    "if command -v checkupdates >/dev/null 2>&1; then " +
                        "out=$(checkupdates 2>&1); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then printf '%s\\n' \"$out\"; exit 0; " +
                        "elif [ \"$rc\" -eq 2 ]; then exit 0; " +
                        "else printf '%s\\n' \"$out\" >&2; exit 1; fi; " +
                    "elif command -v pacman >/dev/null 2>&1; then " +
                        "err=$(mktemp) || exit 1; out=$(pacman -Qu 2>\"$err\"); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then rm -f \"$err\"; printf '%s\\n' \"$out\"; exit 0; " +
                        "elif [ \"$rc\" -eq 1 ] && [ ! -s \"$err\" ]; then rm -f \"$err\"; exit 0; " +
                        "else cat \"$err\" >&2; rm -f \"$err\"; exit 1; fi; " +
                    "elif command -v apt >/dev/null 2>&1; then " +
                        "out=$(apt list --upgradable 2>/dev/null); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then printf '%s\\n' \"$out\" | tail -n +2; exit 0; else exit 1; fi; " +
                    "elif command -v dnf >/dev/null 2>&1; then " +
                        "out=$(dnf check-update -q 2>&1); rc=$?; " +
                        "if [ \"$rc\" -eq 0 ]; then exit 0; elif [ \"$rc\" -eq 100 ]; then printf '%s\\n' \"$out\"; exit 0; " +
                        "else printf '%s\\n' \"$out\" >&2; exit 1; fi; " +
                    "else echo 'No supported package manager found' >&2; exit 2; fi"]
                stdout: StdioCollector {
                    onStreamFinished: {
                        if (updPaneCol.lastExitCode === 0) {
                            updPaneCol.info = SysPanes.parseUpdatesCount(text);
                        }
                    }
                }
                onExited: (code, status) => {
                    updPaneCol.lastExitCode = code;
                    updPaneCol.checking = false;
                    if (code === 0) {
                        updPaneCol.checkError = "";
                    } else {
                        updPaneCol.info = { count: 0, sample: [] };
                        updPaneCol.checkError = code === 2
                            ? I18n.tr("No supported package manager found")
                            : I18n.tr("Couldn't check for updates");
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("System Packages")
                    subtitle: updPaneCol.checking ? I18n.tr("Checking for updates\u2026")
                              : (updPaneCol.checkError !== "" ? updPaneCol.checkError
                              : (updPaneCol.info.count > 0 ? (updPaneCol.info.count + " " + I18n.tr("updates available")) : I18n.tr("Your system is up to date")))
                    Row {
                        spacing: 6
                        SettingsControls.SButton { t: pal; text: I18n.tr("Check Again"); onClicked: updPaneCol.checkNow() }
                        SettingsControls.SButton {
                            t: pal; text: I18n.tr("Update Now")
                            onClicked: root.openTerminalCommand("if command -v paru >/dev/null 2>&1; then paru -Syu; elif command -v yay >/dev/null 2>&1; then yay -Syu; elif command -v pacman >/dev/null 2>&1; then sudo pacman -Syu; elif command -v apt >/dev/null 2>&1; then sudo apt update && sudo apt upgrade; elif command -v dnf >/dev/null 2>&1; then sudo dnf upgrade; fi")
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("MacShell Updates")
                    subtitle: I18n.tr("Check or update MacShell in General")
                    SettingsControls.SButton { t: pal; text: I18n.tr("Open General"); onClicked: root.openPrefs("general") }
                }
            }
        }
    }

    // ── About ──
    Component {
        id: paneAbout
        Column {
            id: aboutCol
            spacing: 10
            property bool armed: false
            Timer { id: disarm; interval: 3000; onTriggered: aboutCol.armed = false }

            SettingsControls.SCard {
                t: pal
                Item {
                    width: parent.width
                    height: 176
                    Image {
                        x: (parent.width - width) / 2
                        y: 16
                        width: 84; height: 84
                        source: Qt.resolvedUrl("shared/assets/macshell-logo.png")
                        sourceSize.width: 256; sourceSize.height: 256
                        fillMode: Image.PreserveAspectFit
                        asynchronous: true
                        smooth: true; mipmap: true
                    }
                    Text {
                        y: 108
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: "macshell"
                        color: pal.text
                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                        font.pixelSize: 21
                        font.weight: Font.DemiBold
                    }
                    Text {
                        y: 138
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Version 0.5.3 \u2022 Hyprland \u2022 Quickshell")
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Configuration")
                    Text {
                        textFormat: Text.PlainText
                        text: "~/.config/macdock"
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 13
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Open configuration folder")
                    SettingsControls.SButton {
                        t: pal
                        text: I18n.tr("Open")
                        onClicked: Quickshell.execDetached(["xdg-open", root.configDir])
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Install dependencies")
                    subtitle: I18n.tr("Installs everything MacShell uses (Quickshell, awww, mpvpaper, ffmpeg, wf-recorder, fonts, icons…) with your package manager, in a terminal")
                    SettingsControls.SButton {
                        t: pal
                        text: I18n.tr("Install\u2026")
                        onClicked: {
                            var inst = Quickshell.env("HOME") + "/.local/share/macshell/install.sh";
                            root.openTerminalCommand("'" + inst.split("'").join("'\\''") + "' --deps-only");
                        }
                    }
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Reset MacShell")
                    subtitle: I18n.tr("Restore every setting to its default (appearance, Dock, Menu Bar, widgets, lock screen, input). Pinned apps and your widgets' layout are kept.")
                    SettingsControls.SButton {
                        t: pal
                        destructive: true
                        text: aboutCol.armed ? I18n.tr("Click to Confirm") : I18n.tr("Reset\u2026")
                        onClicked: {
                            if (aboutCol.armed) { aboutCol.armed = false; root.resetSettings(); }
                            else { aboutCol.armed = true; disarm.restart(); }
                        }
                    }
                }
            }

            // ── Credits ──
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Credits") }
            SettingsControls.SCard {
                t: pal
                Repeater {
                    model: [
                        { img: "assets/credits/0-ss.jpg", name: "Rickky", gh: "0-ss",
                          role: "Owner — the menu bar, the Dock, the Liquid Glass the widgets and more... The one who actually knew what he was doing" },
                        { img: "assets/credits/vsoultann.png", name: "vSuol", gh: "vsoultann",
                          role: "Contributors — improved the Settings app, and most of the bugs you would find" }
                    ]
                    delegate: Item {
                        id: cr
                        required property var modelData
                        required property int index
                        width: parent.width; height: 72
                        Rectangle { visible: cr.y > 0.5; x: 14; width: parent.width - 14; height: 1; color: pal.sep }
                        Item {
                            id: crPic
                            x: 14; anchors.verticalCenter: parent.verticalCenter
                            width: 44; height: 44
                            Item { id: crMask; anchors.fill: parent; visible: false; layer.enabled: true; Rectangle { anchors.fill: parent; radius: width / 2; color: "black" } }
                            Image {
                                anchors.fill: parent
                                source: cr.index === 0 ? Qt.resolvedUrl("assets/credits/0-ss.jpg") : Qt.resolvedUrl("assets/credits/vsoultann.png")
                                sourceSize: Qt.size(96, 96)
                                fillMode: Image.PreserveAspectCrop; asynchronous: true; smooth: true; mipmap: true
                                layer.enabled: true
                                layer.effect: MultiEffect { maskEnabled: true; maskSource: crMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                            }
                            Rectangle { anchors.fill: parent; radius: width / 2; color: "transparent"; border.width: 1; border.color: pal.cardBorder }
                        }
                        Column {
                            x: 70; anchors.verticalCenter: parent.verticalCenter
                            width: parent.width - 70 - 90
                            spacing: 2
                            Text { textFormat: Text.PlainText; text: cr.modelData.name; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                            Text { width: parent.width; textFormat: Text.PlainText; text: I18n.tr(cr.modelData.role); wrapMode: Text.WordWrap; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11 }
                        }
                        Text {
                            anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: "@" + cr.modelData.gh
                            color: accentOnCard(pal.accent, pal.card); font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                            font.underline: crMa.containsMouse
                            MouseArea { id: crMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: Quickshell.execDetached(["xdg-open", "https://github.com/" + cr.modelData.gh]) }
                        }
                    }
                }
            }
            Text {
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                topPadding: 4
                textFormat: Text.PlainText
                text: I18n.tr("Designed by Rick.\nRebuilt on Linux by two people who could not afford the Mac.")
                color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
            }

            // (keep scrolling…)
            Item { width: 1; height: 900 }

            // ── AppleCare+ — nobody asked. The button does nothing. ──
            SettingsControls.SCard {
                t: pal
                Item {
                    width: parent.width; height: 214
                    Image {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 16
                        width: 36; height: 36
                        source: Qt.resolvedUrl(pal.dark ? "apple-logo-white.svg" : "apple-logo-black.svg")
                        sourceSize: Qt.size(72, 72); fillMode: Image.PreserveAspectFit; smooth: true
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 64
                        textFormat: Text.PlainText
                        text: I18n.tr("Protect your MacShell with AppleCare+")
                        color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 17; font.weight: Font.DemiBold
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 90
                        width: parent.width - 60; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: I18n.tr("Unlimited repairs for accidental damage, 24/7 priority access to Apple experts, and battery service coverage. Same price as for a MacBook Pro.")
                        color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 136
                        textFormat: Text.PlainText
                        text: I18n.tr("$279.00 for 3 years or $99.99/yr.")
                        color: pal.text; font.family: root.fontForWeight(Font.Medium, pal.fam); font.pixelSize: 13; font.weight: Font.Medium
                    }
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter; y: 166
                        width: 150; height: 32; radius: 16
                        color: careMa.pressed ? Qt.darker(pal.accent, 1.15) : pal.accent
                        scale: careMa.pressed ? 0.96 : 1
                        Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutQuint } }
                        Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Add AppleCare+"); color: Contrast.textFor(pal.accent); font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                        MouseArea { id: careMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor }
                    }
                }
            }
        }
    }
}
