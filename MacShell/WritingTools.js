.pragma library

function escapeHtml(s) {
    return String(s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");
}

// Words are Latin, Greek and Cyrillic letters incl. combining accents; a surrogate pair (emoji) is one token.
function tokens(s) {
    return String(s || "").match(/\s+|[A-Za-z0-9_\u00C0-\u036F\u0370-\u0373\u0376\u0377\u037B-\u037D\u0386\u0388-\u03FF\u0400-\u0481\u0483-\u052F\u1E00-\u1FFF]+|[\uD800-\uDBFF][\uDC00-\uDFFF]|[^\s]/g) || [];
}

function popcount(v) {
    v = v >>> 0;
    v = v - ((v >>> 1) & 0x55555555);
    v = (v & 0x33333333) + ((v >>> 2) & 0x33333333);
    return (((v + (v >>> 4)) & 0x0F0F0F0F) * 0x01010101) >>> 24;
}

// Word-level diff. Same runs stay plain, deletions are red + struck through, additions green.
// A very large input falls back to a common-prefix/suffix split so the O(n*m) table stays small.
function diff(a, b) {
    var x = tokens(a), y = tokens(b);
    if (x.length + y.length > 1400) return coarse(x, y);
    var n = x.length, m = y.length, lim = n < m ? n : m, pre = 0;
    while (pre < lim && x[pre] === y[pre]) pre++;
    var sx = n, sy = m;
    while (sx > pre && sy > pre && x[sx - 1] === y[sy - 1]) { sx--; sy--; }
    var out = [];
    if (pre) push(out, "same", x.slice(0, pre).join(""));
    var res = middle(x, y, pre, sx, sy, out);
    // The forward traceback of the untrimmed table may still pair a trimmed suffix token with a
    // token left over in the middle; the run order (and so the output) would differ, so redo it.
    if (res && sx < n && crossesSuffix(x, y, pre, sx, sy, res)) {
        sx = n; sy = m;
        out = [];
        if (pre) push(out, "same", x.slice(0, pre).join(""));
        middle(x, y, pre, n, m, out);
    }
    if (sx < n) push(out, "same", x.slice(sx).join(""));
    return out;
}

// Bit-parallel LCS (Hyyrö) over the trimmed middle: one flat Uint32Array row table, match masks as
// packed bits, and a per-row prefix popcount array so the traceback needs one word lookup, not a
// W-word popcount scan. Returns the leftover middle position range, or null when both sides ran out.
function middle(x, y, pre, sx, sy, out) {
    var n1 = sx - pre, m1 = sy - pre, i;
    if (n1 === 0) { if (m1) push(out, "add", y.slice(pre, sy).join("")); return [0, 0, 0, m1]; }
    if (m1 === 0) { push(out, "del", x.slice(pre, sx).join("")); return [0, 0, n1, 0]; }
    // .slice() keeps these fresh local typed arrays on the QML audit's plain-local-store path.
    var ids = new Map(), nextId = 1, xv = new Uint32Array(n1).slice(), yv = new Uint32Array(m1).slice();
    for (i = 0; i < n1; i++) {
        var t = x[pre + i], id = ids.get(t);
        if (id === undefined) { id = nextId++; ids.set(t, id); }
        xv[i] = id;
    }
    for (i = 0; i < m1; i++) {
        var t2 = y[pre + i], id2 = ids.get(t2);
        if (id2 === undefined) { id2 = nextId++; ids.set(t2, id2); }
        yv[i] = id2;
    }
    var W = (m1 + 31) >>> 5;
    var masks = new Uint32Array(nextId * W).slice();
    for (i = 0; i < m1; i++) {
        var col = m1 - 1 - i;
        var mi = yv[i] * W + (col >>> 5);
        masks[mi] = (masks[mi] | 0) | (1 << (col & 31));
    }
    var rows = new Uint32Array((n1 + 1) * W).slice();
    var cum = new Uint16Array((n1 + 1) * (W + 1)).slice();
    for (var r = n1 - 1; r >= 0; r--) {
        var row = r * W, nxt = row + W, mb = xv[r] * W, cb = r * (W + 1);
        var carry = 1, borrow = 0, acc = 0;
        for (var w = 0; w < W; w++) {
            var sw = rows[nxt + w];
            var yb = ((sw << 1) | carry) >>> 0;
            carry = sw >>> 31;
            var xb = (sw | masks[mb + w]) >>> 0;
            var d = xb - yb - borrow;
            borrow = d < 0 ? 1 : 0;
            var v = (xb & ~(d >>> 0)) >>> 0;
            rows[row + w] = v;
            cum[cb + w] = acc;
            acc += popcount(v);
        }
        cum[cb + W] = acc;
    }
    var p = 0, q = 0;
    while (p < n1 && q < m1) {
        if (xv[p] === yv[q]) { push(out, "same", x[pre + p]); p++; q++; }
        else if (lcs(p + 1, q) >= lcs(p, q + 1)) { push(out, "del", x[pre + p]); p++; }
        else { push(out, "add", y[pre + q]); q++; }
    }
    if (p < n1) push(out, "del", x.slice(pre + p, sx).join(""));
    if (q < m1) push(out, "add", y.slice(pre + q, sy).join(""));
    if (p >= n1 && q >= m1) return null;
    return [p, q, n1, m1];

    // LCS length of x[p..] vs y[q..]: popcount of the row bits at and above q's column.
    function lcs(r, c) {
        if (r >= n1 || c >= m1) return 0;
        var hi = m1 - c, wf = hi >>> 5, rem = hi & 31;
        var v = cum[r * (W + 1) + wf];
        if (rem) v += popcount(rows[r * W + wf] & ((1 << rem) - 1));
        return v;
    }
}

function crossesSuffix(x, y, pre, sx, sy, res) {
    var tail = x.length - sx, i, j;
    if ((sx - pre - res[0] + sy - pre - res[1]) * (tail + 1) > 8192) return true;
    for (i = pre + res[0]; i < sx; i++) {
        var t = x[i];
        for (j = sx; j < x.length; j++) if (x[j] === t) return true;
    }
    for (i = pre + res[1]; i < sy; i++) {
        var t2 = y[i];
        for (j = sx; j < x.length; j++) if (x[j] === t2) return true;
    }
    return false;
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

// RichText collapses runs of spaces and tabs, which hides indentation in the Diff view.
// Keep normal word spaces wrapping, but turn tabs, repeated spaces and line-edge spaces into &nbsp;.
function htmlText(s) {
    var raw = String(s);
    // Fast path for ordinary words / single spaces: byte-identical to the previous HTML (keeps wrapping).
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
