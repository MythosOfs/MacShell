import QtQuick

// BackdropPool: what every Liquid Glass backdrop of ONE screen shares. MacBar keeps one per screen (`backdropPool(name)`);
// unplugging a screen destroys its pool together with the views on it.
//
// Each layer-shell window (bar, Spotlight, switcher, OSD, wallpaper picker) is its own Qt Quick scene with its own GPU
// context, and a texture cannot cross windows, so each of them still draws a thin Backdrop view in its own window.
// Everything that is not a texture lives here once per screen instead of once per view:
//   * the windows behind the glass: one ListModel and one sync per glassClients / monData change. Every view's Repeater
//     is a delegate set over this model, and a closed window's row is dropped only once no view still holds its capture.
//   * the desktop-icon layout the glass mirrors.
//   * the wallpaper decode key (`wallUrl`, `wallDecodeW`): every view asks Qt's process-wide pixmap cache for the same
//     entry, so the screen's wallpaper is decoded once however many views show it.
//   * `texture`: the bar window's flattened backdrop (wallpaper + desktop widgets + windows, opaque). A reader in the
//     bar window of this screen (e.g. an auto-contrast luminance downsample) samples it with a ShaderEffectSource and
//     `sourceRect`; it is null while the bar's view is not loaded.
Item {
    id: pool
    visible: false

    property var barRef: null
    property var screen: null                       // the ShellScreen this pool belongs to
    readonly property string name: screen ? screen.name : ""
    readonly property real screenW: screen ? screen.width : 0
    readonly property real screenH: screen ? screen.height : 0

    property Item texture: null                     // set by the bar's own view (Backdrop.primary)

    // the decode every view of this screen shares: the glass only reads the wallpaper through a blur of >= 4 px, where
    // half the physical resolution is enough (a quarter of the memory); below that the logical size
    readonly property real wallScale: !!barRef && barRef.glassBlur >= 4 ? 0.5 * (screen && screen.devicePixelRatio ? screen.devicePixelRatio : 1) : 0
    readonly property url wallUrl: barRef && name !== "" ? barRef.fileUrl(barRef.wallpaperFor(name)) : ""
    readonly property real wallDecodeW: wallScale > 0 ? screenW * wallScale : screenW

    // the desktop icons (files, folders, apps), same layout as the real desktop
    readonly property var deskLayout: {
        var d = barRef && barRef.hub ? barRef.hub.desktop : null;
        if (!d || !d.enabled || name === "") return ({});
        var wd = barRef.hub.widgets;
        var _items = d.items.length, _places = d.places, _rev = wd ? wd.rev : 0, _scale = wd ? wd.widgetScale : 1;
        return d.computeLayout(name, screenW, screenH);
    }

    // ── the windows behind the glass ──
    readonly property ListModel model: wm
    ListModel { id: wm }
    property int syncCount: 0                       // how often the window list was rebuilt (tests / benchmarks)
    property var views: []                          // the Backdrop views drawing this model (plain list: no bindings read it)
    signal relaid()                                 // the bar changed size and the model follows: views take fresh frames

    function attach(v) { if (views.indexOf(v) < 0) views.push(v); if (v.readsAll) catchUp(); }
    function detach(v) { var i = views.indexOf(v); if (i >= 0) views.splice(i, 1); }
    // Down to where do the views read right now? An idle bar reads only the strip under itself, a hidden overlay nothing. A window that
    // moves or gains focus below that changes nothing on screen, but updating its row redraws the bar's window; the row
    // is brought up to date when a view starts to read everything (Backdrop.readsAll).
    property bool stale: false
    function catchUp() { if (stale) sync(); }
    function readDepth() {
        var depth = 0;
        for (var i = 0; i < views.length; i++) {
            if (!views[i]) continue;
            if (views[i].readsAll) return Infinity;
            depth = Math.max(depth, views[i].stripH);
        }
        return depth;
    }
    // does any view still hold the capture of row q (a frame may still be in flight)?
    function rowHeld(q) {
        for (var i = 0; i < views.length; i++)
            if (views[i] && views[i].holdsCapture(q)) return true;
        return false;
    }

    function sync() {
        if (!barRef || name === "") return;
        syncCount++;
        var mon = null, i;
        for (i = 0; i < barRef.monData.length; i++)
            if (barRef.monData[i].name === name) mon = barRef.monData[i];
        if (!mon) return;
        var ws = [mon.activeWorkspace ? mon.activeWorkspace.id : -999];
        if (mon.specialWorkspace && mon.specialWorkspace.id !== 0) ws.push(mon.specialWorkspace.id);
        var want = {};
        var cs = barRef.glassClients;
        for (var c = 0; c < cs.length; c++) {
            var cl = cs[c];
            if (!cl || !cl.mapped || cl.hidden || cl.monitor !== mon.id || !cl.workspace || ws.indexOf(cl.workspace.id) < 0) continue;
            if (!cl.at || !cl.size || cl.at.length < 2 || cl.size.length < 2) continue;
            var x = cl.at[0] - mon.x, y = cl.at[1] - mon.y, w = cl.size[0], h = cl.size[1];
            if (x + w <= 0 || x >= screenW || y + h <= 0 || y >= screenH) continue;
            var fh = typeof cl.focusHistoryID === "number" ? cl.focusHistoryID : 99;
            var z = cl.floating || cl.fullscreen ? (cl.pinned ? 200 : 100) - Math.min(fh, 90) : 0;   // floating, maximized and fullscreen on top, most recently focused highest, pinned above all
            want[cl.address] = { addr: cl.address, wx: x, wy: y, ww: w, wh: h, wz: z, gone: false };
        }
        var depth = readDepth();
        stale = false;
        for (var j = wm.count - 1; j >= 0; j--) {
            var cur = wm.get(j), a = cur.addr;
            if (want[a] === undefined) { if (!cur.gone) { wm.setProperty(j, "gone", true); sweep.restart(); } }
            else {
                var nw = want[a];
                if (cur.wx !== nw.wx || cur.wy !== nw.wy || cur.ww !== nw.ww || cur.wh !== nw.wh || cur.wz !== nw.wz || cur.gone !== nw.gone) {
                    if (!cur.gone && cur.wy >= depth && nw.wy >= depth) stale = true;
                    else wm.set(j, nw);
                }
                delete want[a];
            }
        }
        for (var k in want) wm.append(want[k]);
    }
    // a closed window first lets go of its capture in every view (gone → captureSource null), its row is removed a moment later
    Timer {
        id: sweep
        interval: 700
        onTriggered: {
            var retry = false;
            for (var q = wm.count - 1; q >= 0; q--) {
                if (!wm.get(q).gone) continue;
                if (pool.rowHeld(q)) { retry = true; continue; }
                wm.remove(q);
            }
            if (retry) restart();
        }
    }
    Connections {
        target: pool.barRef
        function onGlassClientsChanged() { pool.sync(); }
        function onMonDataChanged() { pool.sync(); }
        function onBarRelayout() { pool.sync(); pool.relaid(); }
    }
    onNameChanged: sync()
    Component.onCompleted: sync()
}
