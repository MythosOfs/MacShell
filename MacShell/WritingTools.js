.pragma library

function escapeHtml(s) {
    return String(s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

function tokens(s) {
    return String(s || "").match(/\s+|[A-Za-z0-9_\u00C0-\u024F\u1E00-\u1EFF]+|[^\sA-Za-z0-9_\u00C0-\u024F\u1E00-\u1EFF]/g) || [];
}

// Word-level diff. Same runs stay plain, deletions are red + struck through, additions green.
// A very large input falls back to a common-prefix/suffix split so the O(n*m) table stays small.
function diff(a, b) {
    var x = tokens(a), y = tokens(b);
    if (x.length + y.length > 1400) return coarse(x, y);
    var n = x.length, m = y.length;
    if (n === 0) { var onlyB = []; for (var q0 = 0; q0 < m; q0++) push(onlyB, "add", y[q0]); return onlyB; }
    if (m === 0) { var onlyA = []; for (var p0 = 0; p0 < n; p0++) push(onlyA, "del", x[p0]); return onlyA; }
    // Bit-parallel LCS (Hyyrö): same recurrence/tie-break as the old Map table, but each DP row is a
    // 32-bit word list (n*m/32 operations instead of n*m Map/RAM cells). Rows are kept for traceback.
    var ids = new Map(), nextId = 1, xv = [], yv = [];
    for (var xi = 0; xi < n; xi++) {
        var t = x[xi], id = ids.get(t);
        if (id === undefined) { id = nextId++; ids.set(t, id); }
        xv.push(id);
    }
    for (var yi = 0; yi < m; yi++) {
        var t2 = y[yi], id2 = ids.get(t2);
        if (id2 === undefined) { id2 = nextId++; ids.set(t2, id2); }
        yv.push(id2);
    }
    var W = (m + 31) >>> 5;
    var posBy = new Map();
    for (var j = 0; j < m; j++) {
        var pos = m - 1 - j, mid = yv[j], plist = posBy.get(mid);
        if (!plist) { plist = []; posBy.set(mid, plist); }
        plist.push(pos);
    }
    var matches = new Map();
    posBy.forEach(function (plist, idm) {
        var words = [];
        for (var wi = 0; wi < W; wi++) {
            var v = 0;
            for (var p = 0; p < plist.length; p++) {
                var q = plist[p];
                if ((q >>> 5) === wi) v |= (1 << (q & 31));
            }
            words.push(v >>> 0);
        }
        matches.set(idm, words);
    });
    var S = [], rows = [];
    for (var z = 0; z < W; z++) S.push(0);
    for (var r = n - 1; r >= 0; r--) {
        var mbits = matches.get(xv[r]);
        if (mbits) {
            var YB = [], carry = 1;
            for (var w = 0; w < W; w++) {
                var sw = S[w];
                YB.push(((sw << 1) | carry) >>> 0);
                carry = sw >>> 31;
            }
            var XB = [], D = [], borrow = 0;
            for (var w2 = 0; w2 < W; w2++) {
                var xb = (S[w2] | mbits[w2]) >>> 0;
                XB.push(xb);
                var d = xb - YB[w2] - borrow;
                borrow = d < 0 ? 1 : 0;
                D.push(d >>> 0);
            }
            var NS = [];
            for (var w3 = 0; w3 < W; w3++) NS.push((XB[w3] & ~D[w3]) >>> 0);
            S = NS;
        }
        rows.push(S);
    }
    function popcount(v) {
        v = v >>> 0;
        v = v - ((v >>> 1) & 0x55555555);
        v = (v & 0x33333333) + ((v >>> 2) & 0x33333333);
        return (((v + (v >>> 4)) & 0x0F0F0F0F) * 0x01010101) >>> 24;
    }
    function lcs(r0, c0) {
        if (r0 >= n || c0 >= m) return 0;
        var count = m - c0, full = count >>> 5, rem = count & 31;
        var row = rows[n - 1 - r0], total = 0;
        for (var w = 0; w < full; w++) total += popcount(row[w]);
        if (rem) total += popcount(row[full] & ((1 << rem) - 1));
        return total;
    }
    var out = [], p = 0, q = 0;
    while (p < n && q < m) {
        if (xv[p] === yv[q]) { push(out, "same", x[p]); p++; q++; }
        else if (lcs(p + 1, q) >= lcs(p, q + 1)) { push(out, "del", x[p]); p++; }
        else { push(out, "add", y[q]); q++; }
    }
    while (p < n) { push(out, "del", x[p]); p++; }
    while (q < m) { push(out, "add", y[q]); q++; }
    return out;
}

function coarse(x, y) {
    var pre = 0;
    while (pre < x.length && pre < y.length && x[pre] === y[pre]) pre++;
    var sx = x.length, sy = y.length;
    while (sx > pre && sy > pre && x[sx - 1] === y[sy - 1]) { sx--; sy--; }
    var out = [];
    for (var i = 0; i < pre; i++) push(out, "same", x[i]);
    for (var j = pre; j < sx; j++) push(out, "del", x[j]);
    for (var k = pre; k < sy; k++) push(out, "add", y[k]);
    for (var t = sx; t < x.length; t++) push(out, "same", x[t]);
    return out;
}

function push(out, kind, text) {
    var last = out.length ? out[out.length - 1] : null;
    if (last && last.kind === kind) last.text += text;
    else out.push({ kind: kind, text: text });
}

// RichText collapses runs of spaces and tabs, which hides indentation in the Diff view (BUG-168).
// Keep normal word spaces wrapping, but turn tabs, repeated spaces and line-edge spaces into &nbsp;.
function htmlText(s) {
    var raw = String(s);
    // Fast path for ordinary words / single spaces: byte-identical to the pre-BUG-168 HTML (keeps wrapping).
    if (raw.indexOf("&") < 0 && raw.indexOf("<") < 0 && raw.indexOf(">") < 0 &&
        raw.indexOf("\n") < 0 && raw.indexOf("\r") < 0 && raw.indexOf("\t") < 0 &&
        raw.indexOf("  ") < 0) return raw;
    var h = escapeHtml(raw).replace(/\r\n?/g, "\n");
    h = h.replace(/\t/g, "&nbsp;&nbsp;&nbsp;&nbsp;");
    h = h.replace(/ {2,}/g, function (m) {
        var out = "";
        for (var i = 0; i < m.length; i++) out += "&nbsp;";
        return out;
    });
    h = h.replace(/\n /g, "<br/>&nbsp;");
    return h.replace(/\n/g, "<br/>");
}

function diffHtml(a, b) {
    var parts = diff(a, b);
    var html = "";
    for (var i = 0; i < parts.length; i++) {
        var p = parts[i];
        var body = htmlText(p.text);
        if (p.kind === "del") html += '<span style="color:#FF6B6B; text-decoration:line-through;">' + body + "</span>";
        else if (p.kind === "add") html += '<span style="color:#30D158;">' + body + "</span>";
        else html += body;
    }
    return html;
}
