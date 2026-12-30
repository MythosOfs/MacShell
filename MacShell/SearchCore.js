.pragma library

// Pure search helpers shared by MacBar.qml. Keeping the per-keystroke work here means the
// lowercased form of every app / clipboard entry is computed once when the source list is
// built, not again for every query character.

var FOLD_RE = /[äöüß]/g;
var FOLD_MAP = { "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss" };
var APP_SEP_RE = /[\s\-_/]+/g;

function foldAppText(s) {
    return String(s || "").toLowerCase()
        .replace(FOLD_RE, function (c) { return FOLD_MAP[c]; })
        .replace(APP_SEP_RE, " ")
        .trim();
}

function buildAppIndex(list) {
    var out = [];
    if (!Array.isArray(list)) return out;
    for (var i = 0; i < list.length; i++) {
        var e = list[i], kw = e.keywords || [], kl = [];
        for (var k = 0; k < kw.length; k++) kl.push(foldAppText(kw[k]));
        out.push({
            e: e,
            n: foldAppText(e.name),
            g: foldAppText(e.genericName),
            c: foldAppText(e.comment),
            kw: kl
        });
    }
    return out;
}

// System Settings panes: name and translated name (plain, without "-" and with a leading space for the word search), keywords
function buildPaneIndex(panes, tr) {
    var out = [];
    for (var i = 0; panes && i < panes.length; i++) {
        var p = panes[i], name = String(p.name || ""), label = tr(name), n = name.toLowerCase(), t = label.toLowerCase();
        out.push({ p: p, label: label, n: n, t: t, nh: n.replace(/-/g, ""), th: t.replace(/-/g, ""), nw: " " + n, tw: " " + t,
                   kw: " " + String(p.keys || "").toLowerCase(), de: p.de || [] });
    }
    return out;
}

function searchApps(index, q, usage) {
    q = foldAppText(q);
    usage = usage || {};
    if (q === "") return [];
    var hits = [], word = " " + q;
    for (var i = 0; i < index.length; i++) {
        var it = index[i], n = it.n, sc = 0;
        if (n === q) sc = 100;
        else if (n.indexOf(q) === 0) sc = 80;
        else if (n.indexOf(word) >= 0) sc = 60;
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

// ── what an app is for: "open image viewer" / "öffne den Bildbetrachter" ──
// Phrases are compared lowercased without separators ("Bilder-Viewer" → "bilderviewer"). `own` is MacShell's app for the
// kind and `ownRe` the names that mean exactly that app; `mime` asks the user's xdg default, `cat` the installed apps.
var APP_ROLES = [
    { re: /^(?:macshell|macos|mac|system|desktop)?(?:settings|preferences|einstellung(?:en)?|systemsteuerung|controlpanel)$/, settings: true },
    { re: /^(?:macshell)?(?:(?:images?|pictures?|pics?|photos?|fotos?|bild(?:er)?)(?:viewer|betrachter|anzeiger?|anzeigeprogramm|programm|vorschau|preview|app)|grafik(?:viewer|betrachter|anzeiger?))$/,
      own: "macshell-preview", ownRe: /^(?:vorschau|preview|(?:mac|macshell)(?:preview|vorschau))$/, mime: "image/png", cat: ["Viewer"], also: "Graphics" },
    { re: /^(?:editor|(?:(?:plain)?te?xt|notiz(?:en)?|notes?)(?:editor|bearbeitung|verarbeiter|programm))$/,
      own: "macshell-text", ownRe: /^(?:textedit|(?:mac|macshell)text(?:edit|editor)?|notiz(?:en)?editor)$/, mime: "text/plain", cat: ["TextEditor"] },
    { re: /^(?:photos|fotos|galerie|gallery)$/, mime: "image/png", cat: ["Viewer"], also: "Graphics" },
    { re: /^(?:code|quellcode|programmier)editor$|^(?:ide|entwicklungsumgebung)$/, cat: ["IDE"] },
    { re: /^(?:web|internet)?browser$|^internet$/, mime: "x-scheme-handler/https", cat: ["WebBrowser"] },
    { re: /^(?:files?|datei(?:en)?|ordner|folder)(?:manager|browser|explorer|verwaltung|verwalter)$|^(?:files|dateien|ordner|folder|finder|explorer)$/, mime: "inode/directory", cat: ["FileManager"] },
    { re: /^terminal(?:emulator|programm)?$|^(?:konsole|console|kommandozeile|eingabeaufforderung|commandline)$/, mime: "x-scheme-handler/terminal", cat: ["TerminalEmulator"] },
    { re: /^(?:videos?|filme?|movies?|media|medien)(?:player|viewer|betrachter|wiedergabe|programm)$/, mime: "video/mp4", cat: ["Player"], also: "AudioVideo" },
    { re: /^(?:musik|music|audio|mp3)(?:player|wiedergabe|programm|app)$/, mime: "audio/mpeg", cat: ["Music", "Player"], also: "Audio" },
    { re: /^e?mails?(?:client|programm|app)?$/, mime: "x-scheme-handler/mailto", cat: ["Email"] },
    { re: /^pdfs?(?:viewer|reader|betrachter|leser|anzeiger?|programm)$/, mime: "application/pdf" },
    { re: /^(?:taschen)?rechner$|^calculator$/, cat: ["Calculator"] },
    { re: /^(?:kalender|calendar)(?:app|programm)?$/, mime: "text/calendar", cat: ["Calendar"] },
    { re: /^(?:bild(?:er)?|foto)(?:bearbeitung(?:sprogramm)?|editor)$|^(?:image|photo|picture)editor$|^(?:grafik|mal|zeichen)programm$/, cat: ["RasterGraphics"] },
    { re: /^(?:system|task|aktivitäts|activity|prozess|process)(?:monitor|manager|überwachung|anzeige)$/, cat: ["Monitor"] },
    { re: /^(?:archiv|archive|zip)(?:manager|programm|verwaltung)$/, mime: "application/zip", cat: ["Archiving"] }
];
var ROLE_LEAD = /^(?:(?:the|my|an?|den|die|das|dem|eine[nmr]?|ein|(?:mein|unser)(?:e[nmr]?)?|our)\s+)+/;
var ROLE_TAIL = /(?:[\s-]+(?:app|anwendung|application))?(?:\s+(?:von|from|of|in)\s+(?:der\s+)?mac\s?shell)?$/;
var ROLE_SEP = /[\s\-_.]+/g;

function appRole(name) {
    var s = String(name || "").trim().toLowerCase().replace(ROLE_LEAD, "").replace(ROLE_TAIL, "").replace(ROLE_SEP, "");
    for (var i = 0; i < APP_ROLES.length; i++) {
        var r = APP_ROLES[i], named = !!r.ownRe && r.ownRe.test(s);
        if (named || r.re.test(s)) return { role: r, named: named };
    }
    return null;
}

// The mime types whose xdg defaults resolveApp() wants, keyed the same way in its `defaults` ({ mime: desktop id }).
function roleMimes() {
    return APP_ROLES.filter(function (r) { return !!r.mime; }).map(function (r) { return r.mime; });
}

// The installed app a spoken name or kind of app means: a desktop entry of the index, "settings" for MacShell's own
// Settings window, or null.
function resolveApp(index, name, usage, defaults) {
    var hit = appRole(name), i;
    if (hit) {
        var r = hit.role;
        if (r.settings) return "settings";
        var byId = {}, exact = null, said = String(name).trim().toLowerCase();
        for (i = 0; i < index.length; i++) {
            byId[index[i].e.id] = index[i].e;
            if (!exact && index[i].n === said) exact = index[i].e;
        }
        var def = (r.mime && defaults && byId[defaults[r.mime]]) || null, own = (r.own && byId[r.own]) || null;
        var pick = hit.named ? own || exact || def : own ? def || own : exact || def;
        if (pick) return pick;
        for (var c = 0; r.cat && c < r.cat.length; c++) {
            var best = null;
            for (i = 0; i < index.length; i++) {
                var e = index[i].e, cats = e.categories || [];
                if (cats.indexOf(r.cat[c]) < 0 || (r.also && cats.indexOf(r.also) < 0)) continue;
                if (!best || (usage[e.id] || 0) > (usage[best.id] || 0)) best = e;
            }
            if (best) return best;
        }
    }
    return searchApps(index, name, usage)[0] || null;
}

// "Bildbetrachter öffnen", "Öffne …", "kannst du … öffnen?": the kind of app asked for, or "". Free names are not taken
// here (the strict fast path and the model decide about those), so a wrong guess cannot start anything.
var ASK_LEAD = /^(?:(?:bitte|please|kannst\s+du|könntest\s+du|can\s+you|could\s+you|mir|mal)\s+)+/i;
var ASK_TAIL = /(?:\s+(?:bitte|please))?[\s.!?]*$/i;
var OPEN_ASKS = [
    /^(?:öffne|oeffne|starte?|open|launch)\s+(?:(?:mir|mal|bitte|up)\s+)*(.+)$/i,
    /^mache?\s+(?:(?:mir|mal|bitte)\s+)*(.+?)\s+auf$/i,
    /^(?:mir\s+)?(.+?)\s+(?:öffnen|starten|aufmachen)$/i
];
function roleRequest(q) {
    var s = String(q || "").trim();
    if (s.length > 80) return "";
    s = s.replace(ASK_LEAD, "").replace(ASK_TAIL, "");
    for (var i = 0; i < OPEN_ASKS.length; i++) {
        var m = OPEN_ASKS[i].exec(s);
        if (m) return appRole(m[1]) ? m[1] : "";
    }
    return "";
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
