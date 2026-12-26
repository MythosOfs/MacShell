.pragma library

// Pure helpers for Notification AI (summaries, Reduce Interruptions, smart replies). Kept free of QML and
// processes so they can be unit-tested with node (tests/test_notif_ai_grouping.mjs).

var SUMMARY_MIN = 3;      // 3+ unread from one app earns a one-line summary above the stack
var MAX_CHIPS = 3;

// Module-scope regexes: compiled once, never rebuilt per notification / per keystroke.
// No /g or /y flags, so there is no shared lastIndex state that could leak between calls.
var WS_SPLIT = /\s+/;
var CHIP_QUOTE_LEAD = /^["'`]+/;
var CHIP_QUOTE_TRAIL = /["'`]+$/;
var CHIP_TRAILING_WORD = /\s+\S*$/;
var LONE_HIGH_SURROGATE = /[\uD800-\uDBFF]$/;
var UMLAUT_RE = /[äöüß]/;
var DE_WORDS_RE = /\b(?:der|die|das|und|nicht|ist|hast|hallo|danke|bitte|neue|nachricht)\b/;
var EN_WORDS_RE = /\b(?:the|and|you|your|new|message|thanks|please|hello)\b/;

function appKey(app) { return String(app || "").trim().toLowerCase(); }

// rows: newest first, each { nid, app, summary, body, time }. Returns the apps in first-seen order with their rows.
function groups(list) {
    var byKey = Object.create(null), order = [];
    var rows = Array.isArray(list) ? list : [];
    for (var i = 0; i < rows.length; i++) {
        var r = rows[i] || {};
        var key = appKey(r.app);
        if (key === "") continue;
        if (!byKey[key]) { byKey[key] = { key: key, app: String(r.app || ""), items: [] }; order.push(key); }
        byKey[key].items.push({ nid: r.nid, summary: String(r.summary || ""), body: String(r.body || ""), time: r.time || 0 });
    }
    var out = [];
    for (var j = 0; j < order.length; j++) out.push(byKey[order[j]]);
    return out;
}

// Groups that reached the summary threshold, newest-first (a single app keeps its own group).
function summaryTargets(list, threshold) {
    var min = threshold > 0 ? threshold : SUMMARY_MIN;
    var gs = groups(list), out = [];
    for (var i = 0; i < gs.length; i++) {
        if (gs[i].items.length >= min) {
            out.push({ key: gs[i].key, app: gs[i].app, items: gs[i].items, count: gs[i].items.length });
        }
    }
    return out;
}

// Stable identity of a burst: same app + same count + same newest item means the cached summary is still valid.
function targetKey(target) {
    if (!target) return "";
    var first = target.items && target.items.length > 0 ? target.items[0] : {};
    return target.key + "\u001f" + target.count + "\u001f" + String(first.nid || "") + "\u001f" + String(first.summary || "");
}

function normalizeLevel(level) {
    var s = String(level || "").trim().toLowerCase();
    if (s === "urgent" || s === "critical" || s === "time-sensitive") return "urgent";
    if (s === "low" || s === "spam" || s === "promo") return "low";
    return "normal";
}

// Which notifications may pop up in Reduce Interruptions mode: only what triage called urgent.
function allowsBanner(level) { return normalizeLevel(level) === "urgent"; }

// Smart-reply chips: trimmed, de-duplicated, at most MAX_CHIPS short lines.
function chips(replies, max) {
    var out = [], seen = Object.create(null);
    var arr = Array.isArray(replies) ? replies : [];
    var cap = max > 0 ? max : MAX_CHIPS;
    for (var i = 0; i < arr.length && out.length < cap; i++) {
        var s = String(arr[i] || "").split(WS_SPLIT).join(" ").trim().replace(CHIP_QUOTE_LEAD, "").replace(CHIP_QUOTE_TRAIL, "");
        if (s === "") continue;
        if (s.length > 90) s = s.slice(0, 88).replace(LONE_HIGH_SURROGATE, "").replace(CHIP_TRAILING_WORD, "") + "…";
        var low = s.toLowerCase();
        if (seen[low]) continue;
        seen[low] = true;
        out.push(s);
    }
    return out;
}

// Heuristic DE/EN so the model answers in the language of the notifications.
function detectLang(text) {
    var s = String(text || "").toLowerCase();
    if (UMLAUT_RE.test(s)) return "de";
    if (DE_WORDS_RE.test(s)) return "de";
    if (EN_WORDS_RE.test(s)) return "en";
    return "";
}

function languageFor(target) {
    if (!target || !target.items) return "";
    var text = "";
    for (var i = 0; i < target.items.length; i++) {
        text += " " + (target.items[i].summary || "") + " " + (target.items[i].body || "");
    }
    return detectLang(text);
}
