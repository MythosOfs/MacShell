import QtQuick

// tone.sh's measurement (brightness after a 3x3 median, spread of the raw pixels, the panel's own rect left
// out) on a glass backdrop's flattened texture, in the window that draws it (textures cannot cross windows). It reads the
// area at k x the grid tone.sh's grim grab has (0.1 of the logical size), box-averages that down to the grid and runs the
// same statistics, so the result matches tone.sh. measure() returns false while the texture is not live, while a
// job is pending or while a failed grab backs off (the caller keeps its last tone); cb gets { v, sd }, or null
// only when a real grab failed.
// Loaded by URL when something is measured (BarToneProbe.qml, Backdrop.qml).
Item {
    id: tp
    property var tex: null                  // the backdrop's texture (Backdrop.texture: a live ShaderEffectSource)
    property var screen: null               // the screen the texture shows (x / y / width / height)
    property bool usable: true              // the owner's condition that the texture shows what is on screen now
    readonly property bool ready: usable && !!tex && tex.live === true && tex.width > 0 && !!screen
    property bool diffOnly: false           // the owner only asks whether the area changed: a new result per change, no tone statistics
    property int runs: 0                    // measurements done in-process (tests / benchmarks)
    property var job: null
    property var next: null
    property string grabUrl: ""             // the running grab's itemgrabber: url (grabImg loads it)
    property real failUntil: 0              // a grab that failed (window not rendering) benches the probe for 10 s
    property bool grabFailed: false         // last grab failed; cleared by the next successful measurement
    width: 1; height: 1; opacity: 0
    function measure(rect, inner, cb) {
        // false = not ready, invalid rect, or in backoff: no tone.sh fallback, the caller retries on its next poll.
        if (!ready || rect.width < 1 || rect.height < 1 || Date.now() < failUntil) return false;
        var req = { rect: rect, inner: inner, cb: cb };
        if (job) next = req; else start(req);
        return true;
    }
    function start(req) {
        var gw = Math.max(1, Math.round(req.rect.width * 0.1)), gh = Math.max(1, Math.round(req.rect.height * 0.1));
        var k = gw * gh * 16 <= 160000 ? 4 : gw * gh * 4 <= 160000 ? 2 : 1;
        var j = { rect: req.rect, inner: req.inner, cb: req.cb, gw: gw, gh: gh, img: "", res: null };
        job = j;
        grabSrc.sourceRect = req.rect;
        grabSrc.width = gw; grabSrc.height = gh;           // k x k samples per cell, averaged by the texture's mipmaps
        grabSrc.textureSize = Qt.size(gw * k, gh * k);
        readCv.width = gw; readCv.height = gh;
        grabSrc.scheduleUpdate();
        watchdog.restart();
        var gtw = Math.max(1, Math.min(4096, gw)), gth = Math.max(1, Math.min(4096, gh));
        var ok = grabSrc.grabToImage(function (r) {     // targetSize: the grab is decoded at the canvas size it is drawn into
            if (tp.job !== j) return;
            j.res = r;                          // the url is only valid while the grab result is referenced
            j.img = String(r.url);
            tp.grabUrl = j.img;
        }, Qt.size(gtw, gth));
        if (!ok) finish(null);
    }
    function finish(res) {
        watchdog.stop();
        stats = null;
        var j = job, n = next;
        job = null; next = null;
        grabUrl = "";
        if (j && j.img !== "") readCv.unloadImage(j.img);
        if (res) { runs++; grabFailed = false; }
        else { failUntil = Date.now() + 10000; grabFailed = true; }
        if (n) { if (res && ready) start(n); else n.cb(null); }
        if (j) j.cb(res);
    }
    // the poll of an open panel mostly finds the pixels of the measurement before: that result still holds
    property var last: null
    function* toneOnce(d, j) {
        var area = [j.gw, j.gh, j.rect, j.inner].join(), old = last && last.area === area ? last.d : [], i = 0;
        while (i < d.length && d[i] === old[i]) i++;
        if (i === d.length) return last.res;
        var res = diffOnly ? { v: runs, sd: 0 } : yield* toneStats(d, j.gw, j.gh, j.rect, j.inner);
        last = { area: area, d: d, res: res };
        return res;
    }
    // tone.sh's numbers from RGBA pixels d (gw x gh): the luma-weighted stddev of the raw grid and the luma mean after a
    // per-channel 3x3 median (edges clamped); with `inner`, its median-filtered crop is taken out area-weighted unless
    // less than 8 % of the area would be left. A generator that yields per row: the whole run is 20-250 ms of V4 for Spotlight / a
    // large menu, so step() spreads it over frames. Reads the pixels in place: copies were most of the garbage while typing there.
    function* toneStats(d, gw, gh, rect, inner) {
        var n = gw * gh, cx = 0, cy = 0, cw = 0, ch = 0, kept = 0, raw = 0, squares = 0, all = 0, cut = 0, sd = 0;
        if (inner && inner.width > 0 && inner.height > 0) {
            var rx = gw / rect.width, ry = gh / rect.height;
            cx = ((inner.x - rect.x) * rx) | 0; cy = ((inner.y - rect.y) * ry) | 0;
            cw = (inner.width * rx) | 0; ch = (inner.height * ry) | 0;     // | 0, not Math.trunc: V4 allocates per array access with a double index
            if (cx < 0) { cw += cx; cx = 0; } if (cy < 0) { ch += cy; cy = 0; }
            cw = Math.min(cw, gw - cx); ch = Math.min(ch, gh - cy);
            if (cw <= 0 || ch <= 0 || n - cw * ch < n * 0.08) cw = ch = 0;
        }
        // Sum of the 3x3 medians of channel c, by a 19-exchange sorting network (Paeth) over locals; sort() with a comparator
        // per cell was 3x slower. The pass over the whole area also sums the raw values and the medians inside the crop (kept):
        // only the cells on the crop's edge have other neighbours there, so the crop pass computes just them
        function* median(c, crop, x0, y0, w, h) {
            var sum = 0, row = gw * 4, xl = cx, xr = cx + cw - 1;
            for (var py = 0; py < h; py++) {
                var r1 = ((y0 + py) * gw + x0) * 4 + c, r0 = py > 0 ? r1 - row : r1, r2 = py < h - 1 ? r1 + row : r1;
                var within = crop ? py > 0 && py < h - 1 : py > cy && py < cy + ch - 1;
                for (var px = 0; px < w; px++) {
                    if (crop && within && px > 0 && px < w - 1) continue;
                    var m = px * 4, a = px > 0 ? m - 4 : 0, z = px < w - 1 ? m + 4 : m;
                    var p0 = d[r0 + a], p1 = d[r0 + m], p2 = d[r0 + z], p3 = d[r1 + a], p4 = d[r1 + m], p5 = d[r1 + z];
                    var p6 = d[r2 + a], p7 = d[r2 + m], p8 = d[r2 + z], s;
                    if (!crop) { raw += p4; squares += p4 * p4; }
                    if (p1 > p2) { s = p1; p1 = p2; p2 = s; } if (p4 > p5) { s = p4; p4 = p5; p5 = s; } if (p7 > p8) { s = p7; p7 = p8; p8 = s; } if (p0 > p1) { s = p0; p0 = p1; p1 = s; }
                    if (p3 > p4) { s = p3; p3 = p4; p4 = s; } if (p6 > p7) { s = p6; p6 = p7; p7 = s; } if (p1 > p2) { s = p1; p1 = p2; p2 = s; } if (p4 > p5) { s = p4; p4 = p5; p5 = s; }
                    if (p7 > p8) { s = p7; p7 = p8; p8 = s; } if (p0 > p3) { s = p0; p0 = p3; p3 = s; } if (p5 > p8) { s = p5; p5 = p8; p8 = s; } if (p4 > p7) { s = p4; p4 = p7; p7 = s; }
                    if (p3 > p6) { s = p3; p3 = p6; p6 = s; } if (p1 > p4) { s = p1; p1 = p4; p4 = s; } if (p2 > p5) { s = p2; p2 = p5; p5 = s; } if (p4 > p7) { s = p4; p4 = p7; p7 = s; }
                    if (p4 > p2) { s = p4; p4 = p2; p2 = s; } if (p6 > p4) { s = p6; p6 = p4; p4 = s; } if (p4 > p2) { s = p4; p4 = p2; p2 = s; }
                    sum += p4;
                    if (!crop && within && px > xl && px < xr) kept += p4;
                }
                yield;
            }
            return sum;
        }
        for (var c = 0; c < 3; c++) {
            var weight = c === 0 ? 0.299 : c === 1 ? 0.587 : 0.114;
            kept = raw = squares = 0;
            all += weight * (yield* median(c, false, 0, 0, gw, gh));
            if (cw > 0) cut += weight * ((yield* median(c, true, cx, cy, cw, ch)) + kept);
            sd += weight * Math.sqrt(Math.max(0, squares / n - (raw / n) * (raw / n)));
        }
        return { v: (all - cut) / (n - cw * ch) / 255, sd: sd / 255 };
    }
    ShaderEffectSource {
        id: grabSrc
        sourceItem: tp.tex
        live: false
        hideSource: false
        mipmap: true
        width: 1; height: 1
    }
    Canvas {
        id: readCv
        width: 1; height: 1
        renderStrategy: Canvas.Immediate
        onPaint: {
            var j = tp.job;
            if (!j || j.img === "" || grabImg.status !== Image.Ready || String(grabImg.source) !== j.img) return;
            var c = getContext("2d");
            c.clearRect(0, 0, width, height);
            c.drawImage(grabImg, 0, 0, width, height);   // the grab is width x height x dpr: scale it back to the canvas
            tp.stats = tp.toneOnce(c.getImageData(0, 0, j.gw, j.gh).data, j);
        }
    }
    // the documented ItemGrabResult route: an Image shows result.url, the canvas draws that Image
    Image {
        id: grabImg
        visible: false
        cache: false
        source: tp.grabUrl
        onStatusChanged: if (status === Image.Ready) readCv.requestPaint(); else if (status === Image.Error && tp.job) tp.finish(null)
    }
    property var stats: null
    // at most ~4 ms of the computation per tick, so a frame is never held up by more than that
    function step() {
        var t0 = Date.now();
        while (stats) {
            var r = stats.next();
            if (r.done) { finish(r.value); return; }
            if (Date.now() - t0 >= 4) return;
        }
    }
    Timer { interval: 1; repeat: true; running: tp.stats !== null; onTriggered: tp.step() }
    Timer { id: watchdog; interval: 1500; onTriggered: tp.finish(null) }
}
