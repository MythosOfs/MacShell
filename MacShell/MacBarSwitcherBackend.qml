import QtQuick
import Quickshell
import Quickshell.Hyprland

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
}
