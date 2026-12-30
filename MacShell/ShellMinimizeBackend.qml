import QtQuick
import Quickshell.Hyprland

// Minimizing windows into the Dock and bringing them back. ShellMain.qml loads it with the first minimize or restore;
// the records (minimizedInfo, minimizedOrder, pendingMinimize) stay on the hub.
QtObject {
    property var hubCtx: null

    function findToplevel(addr) {
        var want = hubCtx.normAddr(addr);
        if (want === "") return null;
        var ts = Hyprland.toplevels.values;
        for (var i = 0; i < ts.length; i++) {
            var o = ts[i].lastIpcObject || {};
            var a = hubCtx.normAddr(o.address || ts[i].address);
            if (a === want) return { tl: ts[i], ipc: o, addr: a };
        }
        return null;
    }
    function monitorByIdOrName(idOrName) {
        var ms = hubCtx.monData && hubCtx.monData.length ? hubCtx.monData : [];
        for (var i = 0; i < ms.length; i++) {
            if (ms[i].id === idOrName || ms[i].name === idOrName) return ms[i];
        }
        var hms = Hyprland.monitors.values;
        for (var j = 0; j < hms.length; j++) {
            var m = hms[j].lastIpcObject;
            if (m && (m.id === idOrName || m.name === idOrName)) return m;
        }
        return null;
    }
    function dockTargetRect(mon, appId, addr) {
        var name = mon ? mon.name : "";
        var r = (hubCtx.dock && hubCtx.dock.iconRectFor && name !== "") ? hubCtx.dock.iconRectFor(name, appId, addr) : null;
        if (r && r.width > 0 && r.height > 0) return r;
        var mx = mon ? mon.x : 0, my = mon ? mon.y : 0, mw = mon ? mon.width : 1920, mh = mon ? mon.height : 1080;
        // width / height are the mode's pixels; x, y and windows are logical: turned with the output and divided by its scale
        var s = mon && mon.scale > 0 ? mon.scale : 1;
        if (mon && mon.transform % 2 === 1) { var t = mw; mw = mh; mh = t; }
        mw /= s; mh /= s;
        return { x: mx + mw / 2 - 26, y: my + mh - 64, width: 52, height: 52 };
    }
    function minimizeWindow(addr) {
        // "minimize active" (IPC / shortcut) passes no address: resolve the focused window first, so it gets the same
        // record as a Dock minimize and can be restored from the Dock
        if (hubCtx.normAddr(addr) === "") addr = hubCtx.activeWindowAddr();
        var hit = findToplevel(addr);
        var norm = hit ? hit.addr : hubCtx.normAddr(addr);
        if (!hit || !hit.ipc || !hit.ipc.at || !hit.ipc.size) {
            var sel = norm ? (', window = "address:' + norm + '"') : "";
            Hyprland.dispatch('hl.dsp.window.move({ workspace = "special:minimized", follow = false' + sel + ' })');
            return;
        }
        var o = hit.ipc;
        if (hubCtx.isMinimizedClient(o) || (hubCtx.pendingMinimize instanceof Map ? hubCtx.pendingMinimize.has(norm) : hubCtx.pendingMinimize[norm])) return;
        var m = monitorByIdOrName(o.monitor);
        var monName = m ? m.name : "";
        var winRect = { x: o.at[0], y: o.at[1], width: o.size[0], height: o.size[1] };
        var appId = String(o["class"] || (hit.tl.wayland ? hit.tl.wayland.appId : "") || "");
        var wsId = (o.workspace && o.workspace.id > 0) ? o.workspace.id : (m && m.activeWorkspace ? m.activeWorkspace.id : 1);
        var info = {};
        for (var k in hubCtx.minimizedInfo) info[k] = hubCtx.minimizedInfo[k];
        info[norm] = { ws: wsId, mon: monName, win: winRect, appId: appId };
        hubCtx.minimizedInfo = info;
        hubCtx.minimizedOrder = hubCtx.minimizedOrder.filter(function (x) { return x !== norm; }).concat([norm]);
        var target = dockTargetRect(m, appId, norm);
        var moveCmd = 'hl.dsp.window.move({ workspace = "special:minimized", follow = false, window = "address:' + norm + '" })';
        if (hubCtx.minimizeFx && monName !== "" && hit.tl.wayland) {
            var minJob = {
                screen: monName, tl: hit.tl.wayland, win: winRect, target: target, reverse: false,
                before: function () {
                    if (hubCtx.pendingMinimize.get(norm) === minJob) hubCtx.pendingMinimize.delete(norm);
                    Hyprland.dispatch(moveCmd);
                },
                after: null
            };
            hubCtx.pendingMinimize.set(norm, minJob);
            hubCtx.minimizeFx.play(minJob);
        } else {
            Hyprland.dispatch(moveCmd);
        }
    }
    function restoreWindow(addr) {
        var norm = hubCtx.normAddr(addr);
        if (!norm) return false;
        var pend = hubCtx.pendingMinimize instanceof Map ? hubCtx.pendingMinimize.get(norm) : hubCtx.pendingMinimize[norm];
        if (pend) {
            if (hubCtx.pendingMinimize instanceof Map) hubCtx.pendingMinimize.delete(norm);
            else delete hubCtx.pendingMinimize[norm];
            if (hubCtx.minimizeFx && hubCtx.minimizeFx.cancel && hubCtx.minimizeFx.cancel(pend)) {
                var cinfo = {};
                for (var pk in hubCtx.minimizedInfo) if (pk !== norm) cinfo[pk] = hubCtx.minimizedInfo[pk];
                hubCtx.minimizedInfo = cinfo;
                hubCtx.minimizedOrder = hubCtx.minimizedOrder.filter(function (x) { return x !== norm; });
                Hyprland.dispatch('hl.dsp.focus({ window = "address:' + norm + '" })');
                return true;
            }
        }
        var hit = findToplevel(norm);
        var saved = hubCtx.minimizedInfo[norm];
        if (!hit || !hubCtx.isMinimizedClient(hit.ipc)) {
            if (saved) {
                var clean = {};
                for (var ck in hubCtx.minimizedInfo) if (ck !== norm) clean[ck] = hubCtx.minimizedInfo[ck];
                hubCtx.minimizedInfo = clean;
                hubCtx.minimizedOrder = hubCtx.minimizedOrder.filter(function (x) { return x !== norm; });
            }
            return false;
        }
        var o = hit.ipc;
        var m = monitorByIdOrName((saved && saved.mon) ? saved.mon : o.monitor);
        var monName = m ? m.name : "";
        var destWs = (saved && saved.ws > 0) ? saved.ws : (m && m.activeWorkspace && m.activeWorkspace.id > 0 ? m.activeWorkspace.id : 1);
        var winRect = (saved && saved.win) ? saved.win : ((o && o.at && o.size) ? { x: o.at[0], y: o.at[1], width: o.size[0], height: o.size[1] } : null);
        var appId = (saved && saved.appId) ? saved.appId : String(o["class"] || "");
        var target = dockTargetRect(m, appId, norm);
        var info = {};
        for (var k in hubCtx.minimizedInfo) if (k !== norm) info[k] = hubCtx.minimizedInfo[k];
        hubCtx.minimizedInfo = info;
        hubCtx.minimizedOrder = hubCtx.minimizedOrder.filter(function (x) { return x !== norm; });
        var finishRestore = function () {
            Hyprland.dispatch('hl.dsp.window.move({ workspace = "' + destWs + '", follow = false, window = "address:' + norm + '" })');
            Hyprland.dispatch('hl.dsp.focus({ window = "address:' + norm + '" })');
        };
        if (hubCtx.minimizeFx && monName !== "" && winRect && hit.tl.wayland) {
            hubCtx.minimizeFx.play({
                screen: monName, tl: hit.tl.wayland, win: winRect, target: target, reverse: true,
                before: null,
                after: finishRestore
            });
        } else {
            finishRestore();
        }
        return true;
    }
    function restoreLastMinimized() {
        while (hubCtx.minimizedOrder.length > 0) {
            var lenBefore = hubCtx.minimizedOrder.length;
            var last = hubCtx.minimizedOrder[lenBefore - 1];
            if (restoreWindow(last)) return true;
            if (hubCtx.minimizedOrder.length >= lenBefore) hubCtx.minimizedOrder = hubCtx.minimizedOrder.slice(0, lenBefore - 1);
        }
        var ts = Hyprland.toplevels.values;
        for (var i = ts.length - 1; i >= 0; i--) {
            var o = ts[i].lastIpcObject;
            if (hubCtx.isMinimizedClient(o)) return restoreWindow(o.address || ts[i].address);
        }
        return false;
    }
}
