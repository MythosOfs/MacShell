import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Wayland
import "shared/I18n.js" as I18n

Scope {
    property var barCtx: null
    function wsOccupied(id) {
        var vals = Hyprland.workspaces.values;
        for (var i = 0; i < vals.length; i++) if (vals[i].id === id) return (vals[i].toplevels ? vals[i].toplevels.values.length : 0) > 0;
        return false;
    }

    // ═════════════ WINDOW SWITCHER (ALT + TAB) ═════════════
    // Hyprland binds (put these in hyprland.conf, and remove any existing ALT+TAB bind):
    //   bind   = ALT, TAB, exec, qs -c MacShell ipc call switcher next
    //   bind   = ALT SHIFT, TAB, exec, qs -c MacShell ipc call switcher prev
    //   bindrt = ALT, Alt_L, exec, qs -c MacShell ipc call switcher commit     # optional safety net: switch on ALT release
    // (use the same `qs ...` prefix you use for the Spotlight bind). Hold ALT, tap TAB to cycle, release ALT to switch.
    // Layer namespace: "macswitch" (only needed for a blur layerrule if you are NOT using the Liquid Glass style).
    function swTrack() {
        var t = barCtx.activeTl;
        if (!t) return;
        var a = [t];
        for (var i = 0; i < barCtx.swMru.length && a.length < 60; i++) if (barCtx.swMru[i] !== t) a.push(barCtx.swMru[i]);
        barCtx.swMru = a;
    }
    function swIcon(a) {
        if (a.icon) return barCtx.iconSrc(a.icon);
        if (!a.appId) return barCtx.iconSrc("");
        var p = Quickshell.iconPath(a.appId, true);
        if (p === "") p = Quickshell.iconPath(a.appId.toLowerCase(), true);
        return p !== "" ? p : barCtx.iconSrc("");
    }
    function swNext(dir) {
        if (!barCtx.swOpen) {
            var windows = barCtx.swBuild();
            if (windows.length === 0) return;
            barCtx.swWindows = windows;
            barCtx.swIndex = 0;                // First Tab selects the previous window.
            barCtx.swOpen = true;
        }
        var n = barCtx.swWindows.length;
        barCtx.swIndex = (barCtx.swIndex + (dir >= 0 ? 1 : n - 1)) % n;
    }
    // The switcher layer holds EXCLUSIVE keyboard focus while open, and Hyprland can refuse to focus / switch
    // workspace while an exclusive layer is up. So: close the layer first, then dispatch a moment later.
    function swCancel() { barCtx.swOpen = false; }
    function swBuild() {
        var vals = ToplevelManager.toplevels.values, all = [];
        for (var i = 0; i < vals.length; i++) all.push(vals[i]);
        var order = [];
        if (barCtx.activeTl && all.indexOf(barCtx.activeTl) >= 0) order.push(barCtx.activeTl);
        for (var m = 0; m < barCtx.swMru.length; m++) if (all.indexOf(barCtx.swMru[m]) >= 0 && order.indexOf(barCtx.swMru[m]) < 0) order.push(barCtx.swMru[m]);
        for (var j = 0; j < all.length; j++) if (order.indexOf(all[j]) < 0) order.push(all[j]);
        var windows = [];
        for (var k = 0; k < order.length; k++) {
            var t = order[k], rawId = t.appId || "", id = rawId;
            // MacShell's own windows share an app ID but use different icons.
            var own = rawId === "org.quickshell";
            if (own) id = t.title === "Clock" ? "macshell-clock"
                             : (t.title === "App Store" ? "macshell-appstore"
                             : (t.title === "macshell Settings" ? "systemsettings" : id));
            // A plain MacShell window keeps the shell identity even if an org.quickshell.desktop entry exists.
            var plainOwn = own && id === rawId;
            var e = plainOwn ? null : barCtx.lookup(id);
            var ownName = t.title === "macshell Settings" ? I18n.tr("System Settings") : (t.title || "MacShell");
            var icon = id === "systemsettings" ? "preferences-system"
                     : (plainOwn ? barCtx.logoPath : (e ? e.icon : (own ? barCtx.logoPath : "")));
            windows.push({ appId: id, name: (own && (plainOwn || !e)) ? ownName : (e ? e.name : (id || I18n.tr("Window"))),
                           icon: icon, win: t });
        }
        return windows;
    }
    // A window that closes while the switcher is open leaves the list; the selection stays on its window or moves to the next one.
    function swPrune() {
        if (!barCtx.swOpen) return;
        var live = ToplevelManager.toplevels.values, left = [], before = 0;
        for (var i = 0; i < barCtx.swWindows.length; i++) {
            if (live.indexOf(barCtx.swWindows[i].win) >= 0) left.push(barCtx.swWindows[i]);
            else if (i < barCtx.swIndex) before++;
        }
        if (left.length === barCtx.swWindows.length) return;
        if (left.length === 0) { swCancel(); return; }
        barCtx.swIndex = Math.min(barCtx.swIndex - before, left.length - 1);
        barCtx.swWindows = left;
    }
    Connections { target: ToplevelManager.toplevels; function onValuesChanged() { swPrune(); } }
    function swCommit() {
        if (!barCtx.swOpen) return;
        var target = barCtx.swWindows[barCtx.swIndex];
        barCtx.swOpen = false;
        if (!target || !target.win || ToplevelManager.toplevels.values.indexOf(target.win) < 0) return;
        // Class and title can both be identical for two windows.
        var hit = Hyprland.toplevels.values.find(t => t.wayland === target.win);
        if (hit && hit.address) {
            var ws = 0;
            var addr = "" + hit.address;
            if (addr.indexOf("0x") !== 0) addr = "0x" + addr;
            var w = hit.workspace;
            if (w && w.id > 0) ws = w.id;
            else if (hit.lastIpcObject && hit.lastIpcObject.workspace && hit.lastIpcObject.workspace.id > 0) ws = hit.lastIpcObject.workspace.id;
            barCtx.swPending = { addr: addr, ws: ws };
        } else {
            barCtx.swPending = { win: target.win };
        }
        barCtx.lazyIds.swFocusTimer.restart();
    }

    // Pure: builds the Hyprland Lua focus expression from untrusted window data, "" when nothing safe to focus.
    function buildFocusLua(t) {
        var ws = Math.floor(Number(t.ws));
        var addr = String(t.addr || "");
        if (/^[0-9a-fA-F]+$/.test(addr)) addr = "0x" + addr;
        if (!/^0x[0-9a-fA-F]+$/.test(addr)) addr = "";
        // class is matched as an exact regex literal: escape RE2 metacharacters, then escape for a Lua "..." string
        var cls = String(t.cls || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
            .replace(/[\\"\x00-\x1f\x7f]/g, function (c) { return c === "\\" || c === "\"" ? "\\" + c : "\\" + ("00" + c.charCodeAt(0)).slice(-3); });
        if (addr === "" && cls === "") return "";
        var lua = "";
        if (ws > 0) lua += "hl.dispatch(hl.dsp.focus({ workspace = \"" + ws + "\" })); ";
        lua += "hl.dispatch(hl.dsp.focus({ window = \"" + (addr !== "" ? "address:" + addr : "class:^(" + cls + ")$") + "\" })); ";
        lua += "hl.dispatch(hl.dsp.window.bring_to_top())";
        return lua;
    }
}
