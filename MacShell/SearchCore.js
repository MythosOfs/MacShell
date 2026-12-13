.pragma library

// Pure search helpers shared by MacBar.qml. Keeping the per-keystroke work here means the
// lowercased form of every app / clipboard entry is computed once when the source list is
// built, not again for every query character.

function buildAppIndex(list) {
    var out = [];
    if (!Array.isArray(list)) return out;
    for (var i = 0; i < list.length; i++) {
        var e = list[i], kw = e.keywords || [], kl = [];
        for (var k = 0; k < kw.length; k++) kl.push(String(kw[k]).toLowerCase());
        out.push({
            e: e,
            n: e.name.toLowerCase(),
            g: (e.genericName || "").toLowerCase(),
            c: (e.comment || "").toLowerCase(),
            kw: kl
        });
    }
    return out;
}

function searchApps(index, q, usage) {
    q = (q || "").trim().toLowerCase();
    if (q === "") return [];
    var hits = [];
    for (var i = 0; i < index.length; i++) {
        var it = index[i], n = it.n, sc = 0;
        if (n === q) sc = 100;
        else if (n.indexOf(q) === 0) sc = 80;
        else if (n.indexOf(" " + q) >= 0) sc = 60;
        else if (n.indexOf(q) >= 0) sc = 40;
        else if (it.g.indexOf(q) >= 0) sc = 25;
        else if (it.c.indexOf(q) >= 0) sc = 10;
        else {
            for (var k = 0; k < it.kw.length; k++) if (it.kw[k].indexOf(q) >= 0) { sc = 15; break; }
        }
        if (sc > 0) hits.push({ e: it.e, s: sc + Math.min(usage[it.e.id] || 0, 20) });
    }
    return rankHits(hits);
}

// Scores are small bounded integers, so a broad query that matches hundreds of apps is
// ordered by bucketing instead of an O(n log n) sort. Buckets keep insertion order inside a
// score, which is exactly the stable order the old sort produced.
function rankHits(hits) {
    var n = hits.length, out = [], i;
    if (n <= 64) {
        hits.sort(function (a, b) { return b.s - a.s; });
        for (i = 0; i < n; i++) out.push(hits[i].e);
        return out;
    }
    var buckets = {}, keys = [];
    for (i = 0; i < n; i++) {
        var s = hits[i].s;
        if (!buckets[s]) { buckets[s] = []; keys.push(s); }
        buckets[s].push(hits[i].e);
    }
    keys.sort(function (a, b) { return b - a; });
    for (i = 0; i < keys.length; i++) {
        var b = buckets[keys[i]];
        for (var j = 0; j < b.length; j++) out.push(b[j]);
    }
    return out;
}

// The lowercased text/label of a clipboard entry, stored once next to the entry itself.
function clipLower(txt, label) {
    return { _text: String(txt || "").toLowerCase(), _label: String(label || "").toLowerCase() };
}

// Same result as the old per-keystroke filter: each hit is still a fresh copy (delegates add
// confirm/run to it), only the repeated toLowerCase() calls are gone.
function filterClip(src, q, limit, runner) {
    q = (q || "").trim().toLowerCase();
    var out = [];
    for (var i = 0; i < src.length && out.length < limit; i++) {
        var en = src[i];
        if (q !== "" && en._text.indexOf(q) < 0 && en._label.indexOf(q) < 0) continue;
        var it = {
            id: en.id, text: en.text, kind: en.kind, title: en.title, label: en.label,
            host: en.host, thumb: en.thumb, color: en.color, sub: en.sub
        };
        it.confirm = false;
        it.run = runner(en);
        out.push(it);
    }
    return out;
}
