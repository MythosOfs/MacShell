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
    var dp = new Map();
    function score(r, c) { return dp.get(r * (m + 1) + c) || 0; }
    for (var r = n - 1; r >= 0; r--) {
        for (var c = m - 1; c >= 0; c--) {
            dp.set(r * (m + 1) + c,
                   x[r] === y[c] ? score(r + 1, c + 1) + 1 : Math.max(score(r + 1, c), score(r, c + 1)));
        }
    }
    var out = [], p = 0, q = 0;
    while (p < n && q < m) {
        if (x[p] === y[q]) { push(out, "same", x[p]); p++; q++; }
        else if (score(p + 1, q) >= score(p, q + 1)) { push(out, "del", x[p]); p++; }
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

function diffHtml(a, b) {
    var parts = diff(a, b);
    var html = "";
    for (var i = 0; i < parts.length; i++) {
        var p = parts[i];
        var body = escapeHtml(p.text).replace(/\n/g, "<br/>");
        if (p.kind === "del") html += '<span style="color:#FF6B6B; text-decoration:line-through;">' + body + "</span>";
        else if (p.kind === "add") html += '<span style="color:#30D158;">' + body + "</span>";
        else html += body;
    }
    return html;
}
