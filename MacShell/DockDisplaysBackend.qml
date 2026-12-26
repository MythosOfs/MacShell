import QtQuick
import Quickshell
import Quickshell.Io
import "DisplayLayout.js" as DisplayLayout

Scope {
    id: backend
    property var dock: null
    readonly property var bar: dock ? dock.bar : null
    // ═════ Displays: main display + resolution / refresh, with a macOS-style "keep or revert" safety net ═════
    property var displays: ({ primary: "", modes: {}, profiles: [], activeProfile: "" })   // saved in ~/.config/macshell/displays.json
    property var monList: []                                  // hyprctl monitors all (live)
    property int revertLeft: 0
    // Optional test/preview source for the monitor list (used by the headless screenshot run):
    // MACSHELL_MONITORS_MOCK=/path/to/monitors.json shows a fake arrangement without touching the real outputs.
    readonly property string monitorsMock: Quickshell.env("MACSHELL_MONITORS_MOCK") || ""
    FileView {
        id: dispFile
        path: Quickshell.env("HOME") + "/.config/macshell/displays.json"
        atomicWrites: true
        printErrors: false
        property string lastWritten: ""
        onLoaded: {
            try { displays = normalizeDisplays(JSON.parse(text())) } catch (e) {}
            lastWritten = text()
            applySavedModes()
        }
    }
    function normalizeDisplays(d) {
        d = d && typeof d === "object" ? d : {}
        return {
            primary: typeof d.primary === "string" ? d.primary : "",
            modes: d.modes && typeof d.modes === "object" ? d.modes : {},
            profiles: Array.isArray(d.profiles) ? d.profiles.map(function (p) { return DisplayLayout.normalizeProfile(p) }).filter(function (p) { return p !== null }) : [],
            activeProfile: typeof d.activeProfile === "string" ? d.activeProfile : ""
        }
    }
    // Diff-gated write: the file is only touched when something actually changed.
    function saveDisplays() {
        var s = JSON.stringify(displays, null, 2)
        if (s === dispFile.lastWritten) return
        dispFile.lastWritten = s
        dispFile.setText(s)
    }
    property bool monRefreshPending: false
    function refreshMons() { if (!monListProc.running) monListProc.running = true; else monRefreshPending = true }
    Process {
        id: monListProc
        command: monitorsMock !== "" ? ["cat", monitorsMock] : ["hyprctl", "-j", "monitors", "all"]
        stdout: StdioCollector { onStreamFinished: {
            try { monList = JSON.parse(text); } catch (e) {}
            var names = connectedNames(), changed = knownNames !== "" && names !== "" && names !== knownNames;
            if (names !== "") knownNames = names;
            if (savedModesPending) { if (names !== "") applySavedModes(); }
            else if (changed) { if (pendingLayout !== null) applyLayout(pendingLayout); else applySavedModes(); }
            if (monRefreshPending) { monRefreshPending = false; refreshMons(); }
        } }
    }
    function normalizeModeEntry(entry, liveMon) { return dock ? dock.normalizeModeEntry(entry, liveMon) : null; }
    Timer { id: monRefreshSoon; interval: 700; onTriggered: refreshMons() }
    // A display was plugged in or pulled: Hyprland keeps "disabled" rules, so the saved layout runs again through the guard
    // in applyLayout. Displays that are merely switched off stay in the list and change nothing here.
    property string knownNames: ""
    function connectedNames() {
        if (!Array.isArray(monList)) return "";
        return monList.map(function (m) { return m && typeof m.name === "string" ? m.name : ""; })
            .filter(function (n) { return n !== "" && n !== "FALLBACK"; }).sort().join(" ");
    }
    Connections { target: Quickshell; function onScreensChanged() { monRefreshSoon.restart() } }
    // Display changes are staged by stageArrangement() below; if the user does not press "Keep Changes"
    // within 15 s this timer fires and rolls the whole arrangement back on its own.
    Timer {
        id: revertTimer; interval: 1000; repeat: true
        onTriggered: { revertLeft--; if (revertLeft <= 0) revertDisplayChanges(); }
    }
    property bool savedModesPending: false
    function applySavedModes() {
        var mm = displays.modes || {};
        if (displays.primary) monitorPrimary = displays.primary;
        // legacy entries need the live positions/scales and applyLayout needs to know what is connected: wait for the monitor list
        savedModesPending = Object.keys(mm).length > 0 && connectedNames() === "";
        if (savedModesPending) { refreshMons(); return; }
        var layout = {};
        for (var k in mm) {
            if (!/^[A-Za-z0-9._-]+$/.test(k)) continue;
            var lm = null;
            for (var i = 0; i < monList.length; i++) if (monList[i].name === k) lm = monList[i];
            var e = normalizeModeEntry(mm[k], lm);
            if (e) layout[k] = e;
        }
        applyLayout(layout);
        refreshMons();
    }
    property string monitorPrimary: ""
    function setPrimary(name) {
        var d = displays;
        displays = { primary: name, modes: d.modes || {}, profiles: d.profiles || [], activeProfile: d.activeProfile || "" };
        saveDisplays();
        monitorPrimary = name;
        dock.monitor = name;                                         // the Dock lives on the main display
    }

    // ═════ Display arrangement + profiles: canvas draft, staged apply, 15 s revert, Work/Gaming/TV ═════
    property var pendingLayout: null          // staged monitor layout (null = nothing pending)
    property var pendingBar: null            // staged bar state { enabled, autoHide }
    property var pendingDock: null           // staged dock state { enabled, autoHide }
    // `mode` is the exact auto-hide mode, so Revert restores it; profiles only carry the `autoHide` flag.
    function barState() { return { enabled: !!(bar && bar.barEnabled), autoHide: !!(bar && bar.barAutoHide !== "never"), mode: bar ? bar.barAutoHide : "" } }
    function dockState() { return { enabled: dock.dockEnabled, autoHide: dock.hideMode !== "never", mode: dock.hideMode } }
    function monitorLayout() {
        var out = {}, l = monList || [];
        for (var i = 0; i < l.length; i++) {
            var m = l[i], name = DisplayLayout.sanitizeName(m.name);
            if (!name) continue;
            out[name] = {
                enabled: !m.disabled,
                mode: DisplayLayout.currentModeOf(m),
                position: (Number(m.x) || 0) + "x" + (Number(m.y) || 0),
                scale: m.scale > 0 ? m.scale : 1,
                transform: Number(m.transform || 0) % 4,
                vrr: m.vrr ? 1 : 0
            };
        }
        return out;
    }
    // Returns what was really sent: the last active display is never switched off.
    function applyLayout(layout) {
        layout = DisplayLayout.keepOneActive(layout, monList, monitorPrimary || (dock ? dock.monitor : ""));
        var code = DisplayLayout.buildEval(layout, Object.keys(layout || {}), monList || []);
        if (code === "") return layout;
        Quickshell.execDetached(DisplayLayout.applyArgv(code));
        monRefreshSoon.restart();
        return layout;
    }
    function applyChrome(barS, dockS) {
        if (barS) {
            if (bar) {
                bar.barEnabled = !!barS.enabled;
                if (barS.mode) bar.barAutoHide = barS.mode;
                else if ((bar.barAutoHide !== "never") !== !!barS.autoHide) bar.barAutoHide = barS.autoHide ? "always" : "never";
            }
        }
        if (dockS) {
            dock.dockEnabled = !!dockS.enabled;
            if (dockS.mode) dock.hideMode = dockS.mode;
            else if ((dock.hideMode !== "never") !== !!dockS.autoHide) dock.hideMode = dockS.autoHide ? "smart" : "never";
        }
    }
    // Stage a whole arrangement (monitors + bar + dock) and start the keep/revert countdown.
    function stageArrangement(layout, barS, dockS, label) {
        if (pendingLayout === null) {
            pendingPrevLayout = monitorLayout();
            pendingPrevBar = barState();
            pendingPrevDock = dockState();
        }
        pendingLayout = applyLayout(layout) || layout;
        pendingProfile = null;
        pendingBar = barS || barState();
        pendingDock = dockS || dockState();
        pendingLabel = label || "";
        applyChrome(pendingBar, pendingDock);
        revertLeft = 15;
        revertTimer.restart();
    }
    property var pendingPrevLayout: null
    property var pendingPrevBar: null
    property var pendingPrevDock: null
    property string pendingLabel: ""
    property var pendingProfile: null         // id of the staged profile; it becomes activeProfile with "Keep Changes"
    function keepDisplayChanges() {
        revertTimer.stop();
        var d = displays, mm = {}, old = d.modes || {};
        if (pendingLayout !== null) {
            for (var k in old) mm[k] = old[k];
            for (var n in pendingLayout) {
                var e = pendingLayout[n];
                mm[n] = { mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, enabled: e.enabled, vrr: e.vrr };
            }
            displays = { primary: d.primary || "", modes: mm, profiles: d.profiles || [], activeProfile: pendingProfile || "" };
            saveDisplays();
        }
        pendingLayout = null; pendingBar = null; pendingDock = null;
        pendingPrevLayout = null; pendingPrevBar = null; pendingPrevDock = null; pendingLabel = "";
    }
    function revertDisplayChanges() {
        revertTimer.stop();
        if (pendingPrevLayout !== null) applyLayout(pendingPrevLayout);
        if (pendingPrevBar !== null) applyChrome(pendingPrevBar);
        if (pendingPrevDock !== null) applyChrome(null, pendingPrevDock);
        pendingLayout = null; pendingBar = null; pendingDock = null;
        pendingPrevLayout = null; pendingPrevBar = null; pendingPrevDock = null; pendingLabel = "";
    }
    // Built-in templates are generated from the live monitors so they fit whatever is plugged in.
    function builtinProfiles() {
        return [
            DisplayLayout.preset("work", monList, monitorPrimary || dock.monitor),
            DisplayLayout.preset("gaming", monList, monitorPrimary || dock.monitor),
            DisplayLayout.preset("tv", monList, monitorPrimary || dock.monitor)
        ];
    }
    function allProfiles() {
        var out = builtinProfiles(), custom = displays.profiles || [];
        for (var i = 0; i < custom.length; i++) {
            var c = DisplayLayout.normalizeProfile(custom[i]);
            if (c) out.push(c);
        }
        return out;
    }
    function findProfile(id) {
        var all = allProfiles();
        for (var i = 0; i < all.length; i++) if (all[i] && all[i].id === id) return all[i];
        return null;
    }
    function activeDisplayProfile() {
        return DisplayLayout.activeProfileId(allProfiles(), monList, barState(), dockState());
    }
    function applyDisplayProfile(id) {
        var p = findProfile(id);
        if (!p) return;
        var layout = {};
        for (var n in p.monitors) {
            var e = p.monitors[n];
            layout[n] = { enabled: e.enabled, mode: e.mode, position: e.position, scale: e.scale, transform: e.transform, vrr: e.vrr };
        }
        stageArrangement(layout, p.bar, p.dock, p.name);
        pendingProfile = id;
    }
    // `layout`: the arrangement on the canvas when it has changes that were not applied yet, else the live state is saved
    function saveCurrentAsProfile(name, layout) {
        var clean = String(name || "").trim();
        if (!clean) return "";
        var id = "custom-" + clean.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32);
        if (id === "custom-") id = "custom-" + Date.now();
        var existing = findProfile(id);
        if (existing && existing.builtin) id += "-" + Date.now();
        var p = DisplayLayout.profileFromState(id, clean, monList, barState(), dockState());
        if (layout) p.monitors = layout;
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.upsertProfile(d.profiles || [], p), activeProfile: layout ? (d.activeProfile || "") : id };
        saveDisplays();
        return id;
    }
    function renameDisplayProfile(id, name) {
        var p = findProfile(id);
        if (!p || p.builtin) return;
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.renameProfile(d.profiles || [], id, name), activeProfile: d.activeProfile || "" };
        saveDisplays();
    }
    function deleteDisplayProfile(id) {
        var p = findProfile(id);
        if (!p || p.builtin) return;
        var d = displays;
        displays = { primary: d.primary || "", modes: d.modes || {}, profiles: DisplayLayout.removeProfile(d.profiles || [], id), activeProfile: d.activeProfile === id ? "" : (d.activeProfile || "") };
        saveDisplays();
    }
}
