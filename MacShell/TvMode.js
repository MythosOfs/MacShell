.pragma library

var UI_SCALE_MIN = 0.5;
var UI_SCALE_MAX = 2.0;
var WIDGET_SCALE_MIN = 0.45;
var POPUP_SCALE_MIN = 0.5;
var POPUP_SCALE_MAX = 1.65;
var TV_SCALE_MIN = 1.25;
var TV_SCALE_MAX = 2.0;
var TV_DOCK_MIN = 24;
var TV_DOCK_MAX = 256;
var DEFAULT_DESKTOP = { barHeight: 28, uiScaleAuto: true, uiScaleManual: 1.0, dockIconSize: 52 };

function clamp(v, lo, hi) {
    var n = Number(v);
    if (!isFinite(n)) n = lo;
    return Math.max(lo, Math.min(hi, n));
}

function uiScale(auto, manual, autoVal) {
    var a = auto ? Number(autoVal) : 1;
    if (!isFinite(a)) a = 1;
    var m = Number(manual);
    if (!isFinite(m)) m = 1;
    return clamp(a * m, UI_SCALE_MIN, UI_SCALE_MAX);
}

function barWidgetScale(barHeight, scale) {
    var h = Number(barHeight);
    if (!isFinite(h)) h = 28;
    var s = Number(scale);
    if (!isFinite(s)) s = 1;
    return clamp(h / 28 * s, WIDGET_SCALE_MIN, UI_SCALE_MAX);
}

function barPopupScale(barHeight, scale) {
    var h = Number(barHeight);
    if (!isFinite(h)) h = 28;
    var s = Number(scale);
    if (!isFinite(s)) s = 1;
    return clamp((1 + (h - 28) / 60) * s, POPUP_SCALE_MIN, POPUP_SCALE_MAX);
}

function clampTvScale(v) {
    var n = Number(v);
    if (!isFinite(n)) n = TV_SCALE_MAX;
    return clamp(n, TV_SCALE_MIN, TV_SCALE_MAX);
}

function clampTvDockIconSize(v) {
    var n = Number(v);
    if (!isFinite(n)) n = 80;
    return Math.round(clamp(n, TV_DOCK_MIN, TV_DOCK_MAX));
}

function fitPopupScale(baseScale, width, height, top, viewW, viewH) {
    var base = Number(baseScale);
    if (!isFinite(base)) base = 1;
    var w = Math.max(1, Number(width) || 1);
    var h = Math.max(1, Number(height) || 1);
    var t = Math.max(0, Number(top) || 0);
    var vw = Math.max(1, Number(viewW) || 1);
    var vh = Math.max(1, Number(viewH) || 1);
    var availW = Math.max(1, vw - 16);
    var availH = Math.max(1, vh - t - 8);
    return clamp(Math.min(base, availW / w, availH / h), POPUP_SCALE_MIN, base);
}

function fitCenteredScale(baseScale, width, height, centerY, viewW, viewH) {
    var base = Number(baseScale);
    if (!isFinite(base)) base = 1;
    var w = Math.max(1, Number(width) || 1);
    var h = Math.max(1, Number(height) || 1);
    var cy = Number(centerY);
    if (!isFinite(cy)) cy = 540;
    var vw = Math.max(1, Number(viewW) || 1);
    var vh = Math.max(1, Number(viewH) || 1);
    var maxW = Math.max(1, vw - 16) / w;
    var half = Math.max(1, h / 2);
    var maxH = Math.min(Math.max(1, cy - 8) / half, Math.max(1, vh - 8 - cy) / half);
    return clamp(Math.min(base, maxW, maxH), POPUP_SCALE_MIN, base);
}

// Snapshots returned by normalizeSaved() came from persisted settings (MacBar calls it on load); a snapshot created
// by enter() is a live one. A persisted snapshot loaded while tvMode is false is stale (BUG-196): dropping it on the
// next enter() makes TV mode apply its TV scale and Dock size instead of returning only { tvMode: true }.
// WeakSet keeps this bookkeeping invisible to deepEqual/JSON.
var LOADED_SAVED = (typeof WeakSet === "function") ? new WeakSet() : null;

function normalizeSaved(saved, tvMode) {
    if (tvMode === false) return null;
    if (!saved || typeof saved !== "object" || Array.isArray(saved)) return null;
    // Number(null) and Number("") are 0: a damaged snapshot would restore a 14 px bar at half scale.
    var raw = [saved.barHeight, saved.uiScaleManual, saved.dockIconSize];
    if (raw.indexOf(null) >= 0 || raw.indexOf("") >= 0) return null;
    var barHeight = Number(saved.barHeight);
    var uiScaleManual = Number(saved.uiScaleManual);
    var dockIconSize = Number(saved.dockIconSize);
    if (!isFinite(barHeight) || !isFinite(uiScaleManual) || !isFinite(dockIconSize)) return null;
    if (typeof saved.uiScaleAuto !== "boolean") return null;
    var out = {
        barHeight: Math.max(14, Math.min(128, Math.round(barHeight))),
        uiScaleAuto: saved.uiScaleAuto,
        uiScaleManual: clamp(uiScaleManual, UI_SCALE_MIN, UI_SCALE_MAX),
        dockIconSize: Math.max(TV_DOCK_MIN, Math.min(TV_DOCK_MAX, Math.round(dockIconSize)))
    };
    if (LOADED_SAVED) LOADED_SAVED.add(out);
    return out;
}

function savedForLoad(tvMode, saved) { return tvMode ? normalizeSaved(saved) : null; }

function snapshot(current) {
    var cur = current || {};
    var bh = Number(cur.barHeight);
    var um = Number(cur.uiScaleManual);
    var di = Number(cur.dockIconSize);
    return {
        barHeight: isFinite(bh) ? Math.round(bh) : 28,
        uiScaleAuto: typeof cur.uiScaleAuto === "boolean" ? cur.uiScaleAuto : true,
        uiScaleManual: isFinite(um) ? um : 1.0,
        dockIconSize: isFinite(di) ? Math.round(di) : 52
    };
}

function enter(saved, current, scale, tvDockIconSize) {
    var prev = normalizeSaved(saved);
    if (prev && LOADED_SAVED && LOADED_SAVED.has(saved)) prev = null;   // stale on-disk snapshot while tvMode=false
    if (prev) return { tvMode: true, tvModeSavedDesktop: prev };
    var snap = snapshot(current);
    return {
        tvMode: true,
        tvModeSavedDesktop: snap,
        uiScaleAuto: false,
        uiScaleManual: clampTvScale(scale),
        dockIconSize: clampTvDockIconSize(tvDockIconSize)
    };
}

function exit(saved) {
    var prev = normalizeSaved(saved) || DEFAULT_DESKTOP;
    return {
        tvMode: false,
        tvModeSavedDesktop: null,
        barHeight: prev.barHeight,
        uiScaleAuto: prev.uiScaleAuto,
        uiScaleManual: prev.uiScaleManual,
        dockIconSize: prev.dockIconSize
    };
}

function toggle(tvMode, saved, current, scale, tvDockIconSize) {
    return tvMode ? exit(saved) : enter(saved, current, scale, tvDockIconSize);
}
