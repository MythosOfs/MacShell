import QtQuick
import Quickshell
import Quickshell.Io
import "MenuBar.js" as MenuBar

Scope {
    property var barCtx: null

    readonly property string toneScript: decodeURIComponent(String(Qt.resolvedUrl("assets/tone.sh")).replace(/^file:\/\//, ""))
    // cur: 1 = dark text now (bright backdrop), -1 = white text now, 0 = undecided; v/sd = brightness / spread 0..1
    function pickTone(cur, v, sd, fresh) {
        v = Math.max(0, Math.min(1, v)); sd = Math.max(0, Math.min(0.5, sd || 0));
        var hi = Math.min(1, v + 0.6 * sd), lo = Math.max(0, v - 0.6 * sd);
        var cw = 1.05 / (Math.pow(hi, 2.2) + 0.05);          // contrast of white text on the brightest part
        var cd = (Math.pow(lo, 2.2) + 0.05) / 0.0623;         // contrast of dark text on the darkest part
        if (!fresh && cur === 1) return cw > cd * 1.2 ? -1 : 1;
        if (!fresh && cur === -1) return cd > cw * 1.2 ? 1 : -1;
        if (Math.abs(cw - cd) < 0.08 * Math.max(cw, cd)) return barCtx.darkMode ? -1 : 1;
        return cd > cw ? 1 : -1;
    }
    property var tonePending: null
    property int toneGen: 0                 // only the newest measurement may overwrite panelTone
    // measure a screen rect (logical coords, in a screen scr); inner (optional) = the panel's own rect, left out of the measurement.
    function measureArea(scr, rect, inner, fresh) {
        if (!barCtx.autoContrast) return;
        var x = rect.x, y = rect.y, w = rect.width, h = rect.height;
        if (scr) {                                           // clamp to the screen (grim refuses areas outside the outputs)
            var x1 = Math.max(scr.x, x), y1 = Math.max(scr.y, y), x2 = Math.min(scr.x + scr.width, x + w), y2 = Math.min(scr.y + scr.height, y + h);
            x = x1; y = y1; w = x2 - x1; h = y2 - y1;
        }
        if (w < 8 || h < 8) return;
        var args = [Number(0.1), Math.round(x), Math.round(y), Math.round(w), Math.round(h)];
        if (inner) args.push(Math.round(inner.x), Math.round(inner.y), Math.round(inner.width), Math.round(inner.height));
        var key = args.join(",");
        // Only the one-shot measurement when a panel opens is cached; the live poll while it stays open must keep
        // re-reading (windows moving behind it) and never feed the cache.
        if (fresh === true) {
            var hit = MenuBar.lruGet(barCtx.toneCache, key);
            if (hit) { barCtx.panelTone = pickTone(barCtx.panelTone, hit.v, hit.sd, true); return; }
        }
        var req = { args: args, fresh: fresh === true, gen: ++toneGen, key: key };
        if (measureInProcess(req, inner ? Qt.rect(args[5], args[6], args[7], args[8]) : null)) return;
        fallbackTone(req);
    }
    property int toneForks: 0               // tone.sh runs (tests / benchmarks)
    property real lastToneForkAt: -1e9
    readonly property int toneFallbackGapMs: 2000
    // Real fallback only: no probe for this screen at all, or a probe's grab really failed (cb null).
    // Live polls are rate-limited so a broken/disabled probe cannot spawn grim+magick every 700 ms.
    function fallbackTone(req) {
        if (!req.fresh && Date.now() - lastToneForkAt < toneFallbackGapMs) return;
        if (panelToneProc.running) { tonePending = req; return; }
        runPanelTone(req);
    }
    function measureInProcess(req, inner) {
        var a = req.args, cx = a[1] + a[3] / 2, cy = a[2] + a[4] / 2;
        var waiting = false;
        for (var i = 0; i < barCtx.toneProbes.length; i++) {
            var p = barCtx.toneProbes[i], s = p ? p.screen : null;
            if (!p || !s || cx < s.x || cy < s.y || cx >= s.x + s.width || cy >= s.y + s.height) continue;
            // The owner turned this probe off for the current panel (e.g. the bar probe while Spotlight is open):
            // another probe on the screen may still answer, otherwise this is a real no-probe fallback.
            if (p.usable === false) continue;
            // Probe exists on this screen but its texture is not live yet: keep the last tone and retry on the next poll.
            if (!p.ready) { waiting = true; continue; }
            // the probe works in its screen's (= the texture's) coordinates, clamped to the screen like grim would
            var x1 = Math.max(0, a[1] - s.x), y1 = Math.max(0, a[2] - s.y);
            var r = Qt.rect(x1, y1, Math.min(s.width, a[1] - s.x + a[3]) - x1, Math.min(s.height, a[2] - s.y + a[4]) - y1);
            var ir = inner ? Qt.rect(inner.x - s.x, inner.y - s.y, inner.width, inner.height) : null;
            if (!p.measure(r, ir, function (res) {
                if (req.gen !== toneGen) return;               // a newer area is being measured
                if (!res) { fallbackTone(req); return; }       // real grab failure: rate-limited old-way measurement
                if (req.fresh) barCtx.toneCache = MenuBar.lruPut(barCtx.toneCache, { key: req.key, v: res.v, sd: res.sd }, 64);
                barCtx.panelTone = pickTone(barCtx.panelTone, res.v, res.sd, req.fresh);
            })) {
                waiting = true;                                    // busy or backing off after a failed grab: no fallback
                continue;
            }
            tonePending = null;                                     // an older queued tone.sh run is superseded
            return true;
        }
        if (waiting) { tonePending = null; return true; }     // probe exists but is temporarily unavailable: keep tone
        return false;
    }
    function runPanelTone(req) {
        panelToneProc.fresh = req.fresh;
        panelToneProc.gen = req.gen;
        panelToneProc.key = req.key;
        panelToneProc.command = ["sh", toneScript].concat(req.args.map(String));
        panelToneProc.running = true;
        lastToneForkAt = Date.now();
        toneForks++;
    }
    // the area around a panel rect (what its glass shows), for measuring while the panel is open
    Process {
        id: panelToneProc
        property bool fresh: false
        property int gen: 0
        property string key: ""
        stdout: StdioCollector {
            onStreamFinished: {
                if (panelToneProc.gen !== toneGen) return;      // a newer area is being measured
                var p = text.trim().split(/\s+/);
                var v = parseFloat(p[0]), sd = parseFloat(p[1]);
                if (isNaN(v)) return;
                if (panelToneProc.fresh && panelToneProc.key !== "") barCtx.toneCache = MenuBar.lruPut(barCtx.toneCache, { key: panelToneProc.key, v: v, sd: isNaN(sd) ? 0 : sd }, 64);
                barCtx.panelTone = pickTone(barCtx.panelTone, v, isNaN(sd) ? 0 : sd, panelToneProc.fresh);
            }
        }
        onRunningChanged: if (!running && tonePending) { var r = tonePending; tonePending = null; runPanelTone(r); }
    }
}
