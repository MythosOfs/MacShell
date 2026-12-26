.pragma library

// Pure display-arrangement math shared by the Settings canvas and the display-profile system.
// No Quickshell / QML state lives here so tests/test_display_layout.mjs can run it in a plain vm.

var SCALES = [1.0, 1.25, 1.5, 1.75, 2.0]
var TRANSFORMS = [0, 1, 2, 3]              // Hyprland transform ids: 0°, 90°, 180°, 270°
var TRANSFORM_DEGREES = { 0: 0, 1: 90, 2: 180, 3: 270 }
var SNAP_THRESHOLD = 14                    // logical px before an edge magnet engages

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)) }

function num(v, fallback) {
    var n = Number(v)
    return isFinite(n) ? n : fallback
}

// ── monitor geometry ─────────────────────────────────────────────────────────

function transformSwaps(transform) {
    var t = num(transform, 0) % 4
    return t === 1 || t === 3
}

// Logical size the monitor occupies in the arrangement: physical size / scale, rotated when needed.
function logicalSize(mon) {
    if (!mon) return { w: 0, h: 0 }
    var w = num(mon.width, 0), h = num(mon.height, 0)
    if ((w <= 0 || h <= 0) && mon.availableModes) {
        // a powered-off output reports 0x0: size it from its first advertised mode so it stays on the canvas
        var p = parseMode(firstMode(mon.availableModes))
        if (p) { w = p.w; h = p.h }
    }
    if (transformSwaps(mon.transform)) { var t = w; w = h; h = t }
    var s = num(mon.scale, 1)
    if (s <= 0) s = 1
    return { w: Math.round(w / s), h: Math.round(h / s) }
}

function monitorRect(mon) {
    var size = logicalSize(mon)
    return { name: mon && mon.name ? String(mon.name) : "", x: num(mon && mon.x, 0), y: num(mon && mon.y, 0), w: size.w, h: size.h }
}

// The monitor as the draft `entry` describes it: a resolution picked but not applied yet already counts.
function draftMonitor(mon, entry) {
    var e = entry || {}, p = parseMode(e.mode), at = /^(-?\d+)x(-?\d+)$/.exec(String(e.position || ""))
    return {
        name: mon.name, x: at ? parseInt(at[1], 10) : 0, y: at ? parseInt(at[2], 10) : 0,
        width: p ? p.w : mon.width, height: p ? p.h : mon.height,
        scale: e.scale, transform: e.transform, availableModes: mon.availableModes
    }
}

// First pair of switched-on displays that lie on top of each other in the draft ([nameA, nameB]), or null.
// 1 px is rounding of fractional scales; a mirrored output shares its place on purpose.
function draftOverlap(monitors, layout) {
    var rects = []
    for (var i = 0; i < (monitors || []).length; i++) {
        var m = monitors[i], e = (layout || {})[m.name]
        if (!e || e.enabled === false || (m.mirrorOf && m.mirrorOf !== "none")) continue
        var r = monitorRect(draftMonitor(m, e))
        for (var j = 0; j < rects.length; j++) if (rectsOverlap(r, rects[j], -1)) return [rects[j].name, r.name]
        rects.push(r)
    }
    return null
}

function rectsOverlap(a, b, gap) {
    var g = num(gap, 0)
    return a.x < b.x + b.w + g && a.x + a.w + g > b.x && a.y < b.y + b.h + g && a.y + a.h + g > b.y
}

function boundsOf(rects) {
    if (!rects || rects.length === 0) return { minX: 0, minY: 0, maxX: 0, maxY: 0, w: 1, h: 1 }
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
    for (var i = 0; i < rects.length; i++) {
        var r = rects[i]
        minX = Math.min(minX, r.x); minY = Math.min(minY, r.y)
        maxX = Math.max(maxX, r.x + r.w); maxY = Math.max(maxY, r.y + r.h)
    }
    return { minX: minX, minY: minY, maxX: maxX, maxY: maxY, w: Math.max(1, maxX - minX), h: Math.max(1, maxY - minY) }
}

// Fit the arrangement into a canvas. Returns scale + offset so logical (x,y) → canvas (px,py).
function fitTransform(rects, canvasW, canvasH, pad) {
    var b = boundsOf(rects), p = num(pad, 12)
    var availW = Math.max(1, canvasW - 2 * p), availH = Math.max(1, canvasH - 2 * p)
    var scale = Math.min(availW / b.w, availH / b.h)
    if (!isFinite(scale) || scale <= 0) scale = 1
    var ox = p + (availW - b.w * scale) / 2 - b.minX * scale
    var oy = p + (availH - b.h * scale) / 2 - b.minY * scale
    return { scale: scale, ox: ox, oy: oy }
}

function toCanvas(x, y, view) { return { x: x * view.scale + view.ox, y: y * view.scale + view.oy } }
function toLogical(x, y, view) { return { x: (x - view.ox) / view.scale, y: (y - view.oy) / view.scale } }

// ── magnetic snapping ────────────────────────────────────────────────────────

// Best snap for one axis: the moving span [pos, pos+size] against every edge of the others.
// Returns { pos, delta, guide } where guide is the coordinate line to draw (or null).
function snapAxis(pos, size, others, axis, threshold) {
    var best = null
    var th = num(threshold, SNAP_THRESHOLD)
    for (var i = 0; i < others.length; i++) {
        var o = others[i]
        var oPos = axis === "x" ? o.x : o.y
        var oSize = axis === "x" ? o.w : o.h
        var candidates = [oPos, oPos + oSize - size, oPos + oSize, oPos - size]
        for (var c = 0; c < candidates.length; c++) {
            var d = candidates[c] - pos
            if (Math.abs(d) <= th && (best === null || Math.abs(d) < Math.abs(best.delta))) {
                best = { pos: candidates[c], delta: d, guide: candidates[c] }
            }
        }
    }
    if (best === null) return { pos: pos, delta: 0, guide: null }
    return best
}

function overlapsAny(rect, others) {
    for (var i = 0; i < others.length; i++) if (rectsOverlap(rect, others[i], 0)) return others[i]
    return null
}

// Snap a dragged monitor into the arrangement: magnetic edges, then push out of any remaining overlap.
// Returns { x, y, guides: [{axis, at, from, to}] }.
function snapMove(rect, others, threshold) {
    var list = []
    for (var i = 0; i < others.length; i++) if (others[i].name !== rect.name) list.push(others[i])
    var sx = snapAxis(rect.x, rect.w, list, "x", threshold)
    var sy = snapAxis(rect.y, rect.h, list, "y", threshold)
    var out = { x: Math.round(sx.pos), y: Math.round(sy.pos), guides: [] }
    if (sx.guide !== null) out.guides.push(guideFor(out, list, "x", sx.guide))
    if (sy.guide !== null) out.guides.push(guideFor(out, list, "y", sy.guide))

    var candidate = { name: rect.name, x: out.x, y: out.y, w: rect.w, h: rect.h }
    var hit = overlapsAny(candidate, list)
    if (hit) {
        // push along the axis that needs the smaller move, preferring the drag direction
        var pushes = [
            { x: hit.x + hit.w, y: candidate.y },
            { x: hit.x - candidate.w, y: candidate.y },
            { x: candidate.x, y: hit.y + hit.h },
            { x: candidate.x, y: hit.y - candidate.h }
        ]
        var best = null
        for (var p = 0; p < pushes.length; p++) {
            var pr = { name: rect.name, x: pushes[p].x, y: pushes[p].y, w: rect.w, h: rect.h }
            if (overlapsAny(pr, list)) continue
            var dist = Math.abs(pr.x - candidate.x) + Math.abs(pr.y - candidate.y)
            if (best === null || dist < best.dist) best = { x: pr.x, y: pr.y, dist: dist }
        }
        if (best) { out.x = best.x; out.y = best.y }
    }
    return out
}

function guideFor(rect, others, axis, at) {
    var from = Infinity, to = -Infinity
    for (var i = 0; i < others.length; i++) {
        var o = others[i]
        if (axis === "x") {
            if (o.x === at || o.x + o.w === at) {
                from = Math.min(from, o.y, rect.y); to = Math.max(to, o.y + o.h, rect.y + rect.h)
            }
        } else {
            if (o.y === at || o.y + o.h === at) {
                from = Math.min(from, o.x, rect.x); to = Math.max(to, o.x + o.w, rect.x + rect.w)
            }
        }
    }
    if (!isFinite(from)) { from = axis === "x" ? rect.y : rect.x; to = axis === "x" ? rect.y + rect.h : rect.x + rect.w }
    return { axis: axis, at: at, from: from, to: to }
}

// Place every monitor in a tidy left-to-right row (used when a profile has no saved positions).
function autoArrange(monitors) {
    var sorted = (monitors || []).slice().sort(function (a, b) {
        var an = monitorRect(a), bn = monitorRect(b)
        if (an.y !== bn.y) return an.y - bn.y
        if (an.x !== bn.x) return an.x - bn.x
        return an.name < bn.name ? -1 : 1
    })
    var x = 0, result = {}
    for (var i = 0; i < sorted.length; i++) {
        var m = sorted[i], r = monitorRect(m)
        result[m.name] = { x: x, y: 0 }
        x += r.w
    }
    return result
}

// ── modes ───────────────────────────────────────────────────────────────────

function parseMode(s) {
    var m = /^(\d+)x(\d+)@([\d.]+)(?:Hz)?$/.exec(String(s || ""))
    if (!m) return null
    return { w: parseInt(m[1], 10), h: parseInt(m[2], 10), hz: parseFloat(m[3]) }
}

function modeString(w, h, hz) {
    return parseInt(w, 10) + "x" + parseInt(h, 10) + "@" + Number(hz).toFixed(2)
}

// First usable mode from an availableModes list (Hyprland reports 0x0 for a powered-off output).
function firstMode(modes) {
    for (var i = 0; i < (modes || []).length; i++) {
        var p = parseMode(modes[i])
        if (p) return modeString(p.w, p.h, p.hz)
    }
    return ""
}

// The best mode string for a monitor: its current mode, or the first advertised one when it is off.
function currentModeOf(mon) {
    if (!mon) return ""
    if (num(mon.width, 0) > 0 && num(mon.height, 0) > 0) return modeString(mon.width, mon.height, mon.refreshRate)
    return firstMode(mon.availableModes)
}

// Every mode the pickers offer: the advertised ones plus the current one, which a custom mode does not advertise.
function pickableModes(mon) {
    var modes = (mon && mon.availableModes) || [], cur = parseMode(currentModeOf(mon))
    if (!cur || ratesFor(modes, cur.w, cur.h).indexOf(Math.round(cur.hz)) >= 0) return modes
    return modes.concat([modeString(cur.w, cur.h, cur.hz)])
}

function resolutionsOf(modes) {
    var seen = {}, out = []
    for (var i = 0; i < (modes || []).length; i++) {
        var p = parseMode(modes[i])
        if (!p) continue
        var key = p.w + "x" + p.h
        if (seen[key]) continue
        seen[key] = true
        out.push({ w: p.w, h: p.h, area: p.w * p.h })
    }
    out.sort(function (a, b) { return b.area - a.area })
    return out
}

function ratesFor(modes, w, h) {
    var seen = {}, out = []
    for (var i = 0; i < (modes || []).length; i++) {
        var p = parseMode(modes[i])
        if (!p || p.w !== Number(w) || p.h !== Number(h)) continue
        var r = Math.round(p.hz)
        if (seen[r]) continue
        seen[r] = true
        out.push(r)
    }
    out.sort(function (a, b) { return b - a })
    return out
}

function bestMode(modes, w, h, hz) {
    var best = null, bestD = Infinity
    for (var i = 0; i < (modes || []).length; i++) {
        var p = parseMode(modes[i])
        if (!p || p.w !== Number(w) || p.h !== Number(h)) continue
        var d = Math.abs(p.hz - Number(hz))
        if (d < bestD) { bestD = d; best = p }
    }
    return best
}

// Largest scale that leaves a usable desktop (960x540 logical px); the presets up to 2 stay available everywhere.
function maxScale(w, h) {
    var longSide = Math.max(num(w, 0), num(h, 0)), shortSide = Math.min(num(w, 0), num(h, 0))
    return Math.floor(clamp(Math.min(longSide / 960, shortSide / 540), 2, 8) * 100) / 100
}

function maxScaleOf(mode) {
    var p = parseMode(mode)
    return p ? maxScale(p.w, p.h) : 2
}

// "on" / "off" as Hyprland reports the output right now, "" when it does not say.
function hdrState(mon) {
    var preset = String((mon && mon.colorManagementPreset) || "")
    if (preset === "") return ""
    return /^hdr/i.test(preset) ? "on" : "off"
}

// ── hyprctl command generation ──────────────────────────────────────────────

var SAFE_NAME = /^[A-Za-z0-9._-]+$/
var SAFE_MODE = /^\d+x\d+@[\d.]+$/
var SAFE_POS = /^(auto|-?\d+x-?\d+)$/
var SAFE_TRANSFORM = /^[0-7]$/

function sanitizeName(name) { return SAFE_NAME.test(String(name || "")) ? String(name) : "" }

function validMode(mode) { return SAFE_MODE.test(String(mode || "")) }

function validPosition(pos) { return SAFE_POS.test(String(pos || "")) }

function validScale(scale) {
    var s = Number(scale)
    return isFinite(s) && s > 0 && s <= 8
}

function validTransform(t) {
    return SAFE_TRANSFORM.test(String(t))
}

// Hyprland 0.57 removed the `hyprctl keyword`/`--batch` monitor requests ("unknown request"); monitor rules are
// applied through Lua now: hyprctl eval 'hl.monitor({ output = "...", ... })'. Names/modes/positions are already
// restricted to a conservative charset, but cope with the escapes anyway so a literal can never break out.
function luaString(s) {
    return '"' + String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/[\r\n]/g, " ") + '"'
}

// One hl.monitor({...}) call for a monitor, or "" when the name/mode is unusable.
// Accepted fields (Hyprland 0.57 MONITOR_FIELDS): output, mode, position, scale, transform, vrr, disabled, ...
function monitorLua(name, cfg, isOff) {
    var n = sanitizeName(name)
    if (!n) return ""
    cfg = cfg || {}
    if (cfg.enabled === false) return "hl.monitor({ output = " + luaString(n) + ", disabled = true })"
    var mode = String(cfg.mode || "")
    if (!validMode(mode) && mode !== "preferred") return ""
    var pos = cfg.position === undefined || cfg.position === null ? "auto" : String(cfg.position)
    if (!validPosition(pos)) pos = "auto"
    var scale = validScale(cfg.scale) ? Number(cfg.scale) : 1
    var fields = [
        "output = " + luaString(n),
        "mode = " + luaString(mode),
        "position = " + luaString(pos),
        "scale = " + scale
    ]
    if (isOff) fields.splice(1, 0, "disabled = false")      // else Hyprland keeps the earlier "disabled = true" and the display stays off
    if (validTransform(cfg.transform)) fields.push("transform = " + parseInt(cfg.transform, 10))
    var vrr = parseInt(cfg.vrr, 10)
    if (cfg.vrr !== undefined && cfg.vrr !== null && cfg.vrr !== "" && isFinite(vrr)) fields.push("vrr = " + clamp(vrr, 0, 2))
    return "hl.monitor({ " + fields.join(", ") + " })"
}

// Lua payload for a whole layout: { NAME: {enabled, mode, position, scale, transform, vrr} } -> newline-separated calls.
// `monitors` (hyprctl monitors all): a display that is not listed as on right now is switched on explicitly.
function buildEval(layout, order, monitors) {
    var names = order && order.length ? order.slice() : Object.keys(layout || {})
    var calls = []
    for (var i = 0; i < names.length; i++) {
        var name = names[i]
        if (!layout || layout[name] === undefined) continue
        var isOn = !monitors || monitors.some(function (m) { return m.name === name && !m.disabled })
        var call = monitorLua(name, layout[name], !isOn)
        if (call) calls.push(call)
    }
    return calls.join("\n")
}

// Runs before every apply: a layout that would leave no connected display on gets the primary one (else the first) back.
// Returns `layout` itself when nothing has to change. FALLBACK is Hyprland's placeholder output, not a display.
function keepOneActive(layout, monitors, primary) {
    var first = null, main = null
    for (var i = 0; i < (monitors || []).length; i++) {
        var m = monitors[i]
        if (!sanitizeName(m.name) || m.name === "FALLBACK") continue
        var e = (layout || {})[m.name]
        // an entry without a usable mode sends nothing, the display then stays as it is
        var on = e && e.enabled === false ? false : (e && (validMode(e.mode) || e.mode === "preferred") ? true : !m.disabled)
        if (on) return layout
        if (!first) first = m
        if (m.name === primary) main = m
    }
    var keep = main || first
    if (!keep) return layout
    var out = {}, entry = (layout || {})[keep.name]
    for (var k in layout) out[k] = layout[k]
    out[keep.name] = profileMonitor(keep, {
        enabled: true,
        mode: entry && validMode(entry.mode) ? entry.mode : (currentModeOf(keep) || "preferred"),
        position: entry && entry.position, scale: entry ? entry.scale : undefined,
        transform: entry ? entry.transform : undefined, vrr: entry ? entry.vrr : undefined
    })
    return out
}

function applyArgv(code) {
    return ["hyprctl", "eval", String(code || "")]
}

// ── profiles ────────────────────────────────────────────────────────────────

function clone(o) { return JSON.parse(JSON.stringify(o)) }

function profileMonitor(mon, opts) {
    opts = opts || {}
    return {
        enabled: opts.enabled === undefined ? !(mon && mon.disabled) : !!opts.enabled,
        mode: opts.mode || currentModeOf(mon),
        position: opts.position || (mon ? (num(mon.x, 0) + "x" + num(mon.y, 0)) : "auto"),
        scale: opts.scale !== undefined ? opts.scale : (mon && mon.scale > 0 ? mon.scale : 1),
        transform: opts.transform !== undefined ? opts.transform : (mon ? num(mon.transform, 0) % 4 : 0),
        vrr: opts.vrr !== undefined ? opts.vrr : (mon && mon.vrr ? 1 : 0)
    }
}

function monitorsToLayout(monitors) {
    var out = {}
    for (var i = 0; i < (monitors || []).length; i++) out[monitors[i].name] = profileMonitor(monitors[i])
    return out
}

function isTvLike(mon) {
    if (!mon) return false
    var text = String(mon.description || "") + " " + String(mon.name || "") + " " + String(mon.model || "")
    return /(^|[^a-z])(tv|television|couch|medion|projector)([^a-z]|$)/i.test(text) || /HDMI/i.test(text)
}

function pickTv(monitors, primary) {
    var list = monitors || []
    for (var i = 0; i < list.length; i++) if (isTvLike(list[i])) return list[i]
    var fallback = null
    for (var j = 0; j < list.length; j++) {
        if (primary && list[j].name === primary) continue
        var r = monitorRect(list[j])
        if (fallback === null || r.w * r.h > monitorRect(fallback).w * monitorRect(fallback).h) fallback = list[j]
    }
    return fallback || list[list.length - 1] || null
}

function baseProfile(id, name, builtin) {
    return {
        id: id,
        name: name,
        builtin: !!builtin,
        monitors: {},
        bar: { enabled: true, autoHide: false },
        dock: { enabled: true, autoHide: false }
    }
}

// Work: every monitor stays where it is, bar + dock fully visible.
function presetWork(monitors, primary) {
    var p = baseProfile("work", "Work", true)
    p.monitors = monitorsToLayout(monitors)
    p.bar = { enabled: true, autoHide: false }
    p.dock = { enabled: true, autoHide: false }
    return p
}

// Gaming: only the main display, bar + dock auto-hide so nothing covers the game.
function presetGaming(monitors, primary) {
    var p = baseProfile("gaming", "Gaming", true)
    var main = primary || (monitors && monitors[0] ? monitors[0].name : "")
    var mons = {}
    for (var i = 0; i < (monitors || []).length; i++) {
        var m = monitors[i]
        mons[m.name] = profileMonitor(m, { enabled: m.name === main })
    }
    p.monitors = mons
    p.bar = { enabled: true, autoHide: true }
    p.dock = { enabled: true, autoHide: true }
    return p
}

// TV / Couch: the TV (Medion over HDMI) is the only active display, chrome tucked away.
function presetTv(monitors, primary) {
    var p = baseProfile("tv", "TV", true)
    var tv = pickTv(monitors, primary)
    var mons = {}
    for (var i = 0; i < (monitors || []).length; i++) {
        var m = monitors[i]
        mons[m.name] = profileMonitor(m, { enabled: !!tv && m.name === tv.name })
    }
    p.monitors = mons
    p.bar = { enabled: true, autoHide: true }
    p.dock = { enabled: true, autoHide: true }
    return p
}

function preset(kind, monitors, primary) {
    if (kind === "work") return presetWork(monitors, primary)
    if (kind === "gaming") return presetGaming(monitors, primary)
    if (kind === "tv") return presetTv(monitors, primary)
    return null
}

// Custom profile from the current live state.
function profileFromState(id, name, monitors, bar, dock) {
    var p = baseProfile(id, name, false)
    p.monitors = monitorsToLayout(monitors)
    p.bar = { enabled: !bar || bar.enabled !== false, autoHide: !!(bar && bar.autoHide) }
    p.dock = { enabled: !dock || dock.enabled !== false, autoHide: !!(dock && dock.autoHide) }
    return p
}

function normalizeProfile(p) {
    if (!p || typeof p !== "object") return null
    var id = String(p.id || "").replace(/[^A-Za-z0-9._-]/g, "")
    if (!id) return null
    var out = baseProfile(id, String(p.name || id).slice(0, 60), !!p.builtin)
    var src = p.monitors && typeof p.monitors === "object" && !Array.isArray(p.monitors) ? p.monitors : {}
    var mons = {}
    for (var k in src) {
        var n = sanitizeName(k)
        if (!n) continue
        var e = src[k] || {}
        mons[n] = {
            enabled: e.enabled !== false,
            mode: validMode(e.mode) || String(e.mode) === "preferred" ? String(e.mode) : "",
            position: validPosition(e.position) ? String(e.position) : "auto",
            scale: validScale(e.scale) ? Number(e.scale) : 1,
            transform: validTransform(e.transform) ? parseInt(e.transform, 10) : 0,
            vrr: clamp(parseInt(e.vrr, 10) || 0, 0, 2)
        }
    }
    out.monitors = mons
    out.bar = { enabled: !(p.bar && p.bar.enabled === false), autoHide: !!(p.bar && p.bar.autoHide) }
    out.dock = { enabled: !(p.dock && p.dock.enabled === false), autoHide: !!(p.dock && p.dock.autoHide) }
    return out
}

function canonical(p) {
    var n = normalizeProfile(p)
    if (!n) return null
    var mons = {}, keys = Object.keys(n.monitors).sort()
    for (var i = 0; i < keys.length; i++) mons[keys[i]] = n.monitors[keys[i]]
    return JSON.stringify({ m: mons, b: n.bar, d: n.dock })
}

// Content equality (identity and label ignored): is this the same arrangement + chrome state?
function profilesEqual(a, b) {
    var ca = canonical(a), cb = canonical(b)
    return ca !== null && ca === cb
}

// Diff-gated write: only report a change when a meaningful field actually differs.
function diffProfile(a, b) {
    var na = normalizeProfile(a), nb = normalizeProfile(b)
    if (!na || !nb) return ["profile"]
    var out = []
    if (na.name !== nb.name) out.push("name")
    var names = {}
    for (var k in na.monitors) names[k] = true
    for (var j in nb.monitors) names[j] = true
    for (var n in names) {
        if (JSON.stringify(na.monitors[n] || null) !== JSON.stringify(nb.monitors[n] || null)) out.push("monitors." + n)
    }
    if (JSON.stringify(na.bar) !== JSON.stringify(nb.bar)) out.push("bar")
    if (JSON.stringify(na.dock) !== JSON.stringify(nb.dock)) out.push("dock")
    return out
}

function upsertProfile(list, profile) {
    var p = normalizeProfile(profile)
    if (!p) return list || []
    var out = (list || []).filter(function (x) { return x && x.id !== p.id })
    out.push(p)
    return out
}

function removeProfile(list, id) {
    return (list || []).filter(function (x) { return x && x.id !== id })
}

function renameProfile(list, id, name) {
    var clean = String(name || "").trim().slice(0, 60)
    if (!clean) return list || []
    return (list || []).map(function (x) {
        if (!x || x.id !== id) return x
        var c = clone(x); c.name = clean; return c
    })
}

// Which profile matches the live state (for the highlighted chip); "" when none does.
function activeProfileId(profiles, monitors, bar, dock) {
    var live = profileFromState("live", "live", monitors, bar, dock)
    for (var i = 0; i < (profiles || []).length; i++) {
        if (profilesEqual(profiles[i], live)) return profiles[i].id
    }
    return ""
}

// ── 15-second revert guard ─────────────────────────────────────────────────

function revertState() { return { active: false, left: 0, snapshot: null } }

function revertBegin(state, snapshot, seconds) {
    return { active: true, left: Math.max(1, num(seconds, 15)), snapshot: clone(snapshot || {}) }
}

function revertTick(state) {
    if (!state || !state.active) return { state: revertState(), expired: false }
    var left = state.left - 1
    if (left <= 0) return { state: { active: false, left: 0, snapshot: state.snapshot }, expired: true }
    return { state: { active: true, left: left, snapshot: state.snapshot }, expired: false }
}

function revertKeep(state) {
    return { state: revertState(), snapshot: state && state.active ? state.snapshot : null }
}

function revertCancel(state) {
    return { state: revertState(), snapshot: state && state.active ? state.snapshot : null }
}
