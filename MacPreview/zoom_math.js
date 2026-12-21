function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
}

function fitZoom(imgW, imgH, viewW, viewH, rot, pad) {
    if (!(imgW > 0) || !(imgH > 0) || !(viewW > 0) || !(viewH > 0)) return 1;
    var p = pad || 0;
    var r = ((rot || 0) % 360 + 360) % 360;
    var w = (r === 90 || r === 270) ? imgH : imgW;
    var h = (r === 90 || r === 270) ? imgW : imgH;
    return clamp(Math.min((viewW - p) / w, (viewH - p) / h), 0.01, 1);
}

function zoomLimits(fit) {
    var f = fit > 0 ? fit : 1;
    return { min: Math.max(f * 0.1, 0.01), max: 32 };
}

function clampZoom(z, fit) {
    var l = zoomLimits(fit);
    return clamp(z, l.min, l.max);
}

function zoomAt(viewW, viewH, cursorX, cursorY, oldZoom, newZoom, panX, panY) {
    if (!(oldZoom > 0) || !(newZoom > 0)) return { zoom: oldZoom, panX: panX, panY: panY };
    var cx = viewW / 2, cy = viewH / 2;
    var ratio = newZoom / oldZoom;
    return {
        zoom: newZoom,
        panX: cursorX - cx - (cursorX - cx - panX) * ratio,
        panY: cursorY - cy - (cursorY - cy - panY) * ratio
    };
}

function zoomFactor(delta) {
    return Math.exp(-delta * 0.0015);
}

function panBounds(zoom, imgW, imgH, viewW, viewH, rot) {
    var r = ((rot || 0) % 360 + 360) % 360;
    var w = (r === 90 || r === 270) ? imgH : imgW;
    var h = (r === 90 || r === 270) ? imgW : imgH;
    return {
        maxX: Math.max(0, (w * zoom - viewW) / 2),
        maxY: Math.max(0, (h * zoom - viewH) / 2)
    };
}

function clampPan(panX, panY, maxX, maxY) {
    var x = clamp(panX, -maxX, maxX);
    var y = clamp(panY, -maxY, maxY);
    return { x: x === 0 ? 0 : x, y: y === 0 ? 0 : y };
}

function rubberBand(value, min, max, dim, constant) {
    if (value >= min && value <= max) return value;
    if (!(dim > 0)) return value > max ? max : min;
    var c = constant === undefined ? 0.55 : constant;
    var d = dim;
    if (value > max) {
        var over = value - max;
        return max + (over * d * c) / (d + c * Math.abs(over));
    }
    var under = min - value;
    return min - (under * d * c) / (d + c * Math.abs(under));
}

function projectMomentum(velocity, decelerationRate) {
    var d = decelerationRate === undefined ? 0.998 : decelerationRate;
    return (velocity / 1000) * d / (1 - d);
}

function nextIndex(index, delta, count) {
    if (!(count > 0)) return -1;
    var i = index + delta;
    return (i < 0 || i >= count) ? -1 : i;
}

function naturalCompare(a, b) {
    var sa = String(a || ""), sb = String(b || "");
    var ia = 0, ib = 0;
    while (ia < sa.length && ib < sb.length) {
        var ca = sa.charAt(ia), cb = sb.charAt(ib);
        var da = ca >= "0" && ca <= "9", db = cb >= "0" && cb <= "9";
        if (da && db) {
            var na = ia; while (ia < sa.length && sa.charAt(ia) >= "0" && sa.charAt(ia) <= "9") ia++;
            var nb = ib; while (ib < sb.length && sb.charAt(ib) >= "0" && sb.charAt(ib) <= "9") ib++;
            var va = Number(sa.slice(na, ia)), vb = Number(sb.slice(nb, ib));
            if (va !== vb) return va - vb;
            continue;
        }
        var la = ca.toLowerCase(), lb = cb.toLowerCase();
        if (la !== lb) return la < lb ? -1 : 1;
        ia++; ib++;
    }
    if (ia < sa.length) return 1;
    if (ib < sb.length) return -1;
    return 0;
}

function naturalSort(list) {
    return (list || []).slice().sort(naturalCompare);
}

if (typeof module !== "undefined") {
    module.exports = {
        clamp: clamp, fitZoom: fitZoom, zoomLimits: zoomLimits, clampZoom: clampZoom,
        zoomAt: zoomAt, zoomFactor: zoomFactor, panBounds: panBounds, clampPan: clampPan,
        rubberBand: rubberBand, projectMomentum: projectMomentum, nextIndex: nextIndex,
        naturalCompare: naturalCompare, naturalSort: naturalSort
    };
}
