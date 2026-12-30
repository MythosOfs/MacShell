.pragma library

// ── Module-scope regexes ─────────────────────────────────────────────────────────────────────────────
// Compiled once per engine. The /g patterns below are only used with String.replace (which resets lastIndex
// itself) or with an explicit lastIndex reset, so no state leaks between calls.
var BARE_DURATION_RE = /^\d+(?:[.,]\d+)?$/;
var CURRENCY_QUERY_RE = /^([$€£¥])?\s*(\d+(?:[.,]\d+)*)\s*([$€£¥]|[a-zA-Z]{3,7})?\s+(?:to|in|=)\s+([$€£¥]|[a-zA-Z]{3,7})$/i;
var DIMENSION_RE = /^(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)$/i;
var DIVIDE_SIGN_RE = /÷/g;
var DURATION_MS_RE = /(\d+(?:[.,]\d+)?)\s*(h(?:r|rs|our|ours)?|m(?:in|ins|inute|inutes)?|s(?:ec|ecs|econd|econds)?)(?![a-z])(?:(?!\d)|(?=\d+(?:[.,]\d+)?\s*(?:h(?:r|rs|our|ours)?|m(?:in|ins|inute|inutes)?|s(?:ec|ecs|econd|econds)?)(?![a-z])))/g;
var HEX_CONVERT_RE = /^(0x[0-9a-f]+|0b[01]+|0o[0-7]+)\s+(?:in|to|as)\s+(dec|decimal|hex|bin|binary|oct|octal)$/i;
var LEADING_EQ_RE = /^=\s*/;
var SEPARATED_NUMBER_RE = /\d*(?:[.,]\d+)+/g;
var THOUSANDS_RE = /^\d{1,3}(?:([.,])\d{3})(?:\1\d{3})*$/;
var MATH_VALUE_RE = /\d|\b(?:pi|e)\b/;      // without a number or constant there is nothing to compute
var MATH_CHARSET_RE = /^[0-9a-z+\-*/%^!.()\s]+$/;
var MATH_NUMBER_RE = /^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+\-]?\d+)?/;
var MATH_OPERATOR_RE = /[+\-*/÷×%^!()]/;
var MATH_WORD_RE = /^[a-z]+/;
var MATH_MAX_DEPTH = 64;
var MATH_MAX_LENGTH = 200;
var MULTIPLY_SIGN_RE = /×/g;
var MULTIPLY_X_RE = /(\d|\))\s*x(?=\s*[\d.(])/gi;
var MATH_IMPLICIT_RE = /\d[a-z]|[a-z]\d/i;
var PERCENT_DELTA_RE = /^(\d+(?:\.\d+)?)\s*([+\-])\s*(\d+(?:\.\d+)?)\s*%$/;
var PERCENT_OF_RE = /^(\d+(?:\.\d+)?)\s*%\s*(?:of|von)\s*(\d+(?:\.\d+)?)$/i;
var QA_DEFINE_RE = /^(?:define|def|dict)\s+([a-zA-Z\-]{2,40})$/i;
var QA_FOCUS_RE = /^focus(?:\s+(.*))?$/i;
var QA_NOTE_RE = /^(?:note|n)\s+(.+)$/i;
var QA_REMIND_RE = /^(?:remind|reminder|r)\s+(.+)$/i;
var QA_STOCK_RE = /^(?:stock\s+|\$)([a-zA-Z.\-]{1,10})$/i;
var QA_TIMER_DUR_RE = /^((?:\d+(?:[.,]\d+)?\s*(?:h(?:r|rs|our|ours)?|m(?:in|ins|inute|inutes)?|s(?:ec|ecs|econd|econds)?)(?![a-z])(?:(?!\d)|(?=\d+(?:[.,]\d+)?\s*(?:h(?:r|rs|our|ours)?|m(?:in|ins|inute|inutes)?|s(?:ec|ecs|econd|econds)?)(?![a-z])))\s*)+|\d+(?:[.,]\d+)?(?![.,]\d))\s*(.*)$/i;
var QA_TIMER_RE = /^(?:timer|t)\s+(.+)$/i;
var QA_WEATHER_RE = /^(?:weather|wetter)(?:\s+.*)?$/i;
var QUICKLINK_RE = /^([a-zA-Z][a-zA-Z0-9]{0,7})(?:\s+([\s\S]*))?$/;
var SNIPPET_RE = /^(?:snip|snippet)\s+(.+)$/i;
var UNIT_CONVERT_RE = /^(-?\d+(?:[.,]\d+)*)\s*([a-z°]+)\s+(?:to|in|=)\s+([a-z°]+)$/i;
var WS_TEST_RE = /\s/;

var FALLBACK_RATES_USD = {
    USD: 1.0, EUR: 0.92, GBP: 0.79, JPY: 154.0, CHF: 0.88, CAD: 1.39,
    AUD: 1.53, CNY: 7.24, SEK: 10.6, NOK: 10.9, DKK: 6.86, PLN: 4.02,
    BRL: 5.75, INR: 84.2, KRW: 1390.0, MXN: 20.1, TRY: 34.4
};

var CURRENCY_SYMBOLS = {
    "$": "USD", "usd": "USD", "dollar": "USD", "dollars": "USD",
    "\u20ac": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "\u00a3": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
    "\u00a5": "JPY", "jpy": "JPY", "yen": "JPY",
    "chf": "CHF", "cad": "CAD", "aud": "AUD", "cny": "CNY", "rmb": "CNY",
    "sek": "SEK", "nok": "NOK", "dkk": "DKK", "pln": "PLN", "brl": "BRL",
    "inr": "INR", "krw": "KRW", "mxn": "MXN", "try": "TRY"
};

function normCurrency(tok) {
    var k = String(tok || "").trim().toLowerCase();
    return CURRENCY_SYMBOLS[k] || "";
}

// Rewrites every number with separators to plain digits with a decimal point. Only one separator followed by exactly
// three digits is ambiguous ("1.000"); `decimal`, the locale's decimal separator, decides it. Not a number: unchanged.
function plainNumbers(text, decimal) {
    return String(text).replace(SEPARATED_NUMBER_RE, function (n) {
        var last = Math.max(n.lastIndexOf("."), n.lastIndexOf(",")), sep = n[last];
        var whole = n.substring(0, last), single = whole.search(/[.,]/) < 0;
        if (THOUSANDS_RE.test(n) && !(single && (sep === (decimal || ".") || whole === "0"))) return n.replace(/[.,]/g, "");
        if (single) return whole + "." + n.substring(last + 1);
        if (whole.indexOf(sep) < 0 && THOUSANDS_RE.test(whole)) return whole.replace(/[.,]/g, "") + "." + n.substring(last + 1);
        return n;
    });
}

function parseCurrencyQuery(q, liveRates, decimal) {
    var s = String(q || "").trim();
    if (!s) return null;
    // Supports: "100 USD to EUR", "50€ in $", "$120 to eur", "42.5 gbp in chf"
    var m = CURRENCY_QUERY_RE.exec(s);
    if (!m) return null;
    var amount = Number(plainNumbers(m[2], decimal));
    if (isNaN(amount) || !isFinite(amount)) return null;
    var fromCode = normCurrency(m[1] || m[3]);
    var toCode = normCurrency(m[4]);
    if (!fromCode || !toCode || fromCode === toCode) return null;
    var rates = (liveRates && typeof liveRates === "object" && liveRates.EUR) ? liveRates : FALLBACK_RATES_USD;
    var rFrom = Number(rates[fromCode] || FALLBACK_RATES_USD[fromCode] || 0);
    var rTo = Number(rates[toCode] || FALLBACK_RATES_USD[toCode] || 0);
    if (rFrom <= 0 || rTo <= 0) return null;
    var converted = (amount / rFrom) * rTo;
    var decimals = (toCode === "JPY" || toCode === "KRW") ? 0 : 2;
    return {
        amount: amount,
        from: fromCode,
        to: toCode,
        result: converted,
        formatted: converted.toFixed(decimals) + " " + toCode,
        rateText: "1 " + fromCode + " = " + (rTo / rFrom).toFixed(4) + " " + toCode,
        live: !!(liveRates && liveRates.EUR)
    };
}

function parseDurationMs(str) {
    var s = String(str || "").trim().toLowerCase();
    if (!s) return 0;
    var total = 0, matched = false;
    var m;
    DURATION_MS_RE.lastIndex = 0;   // module-scope /g regex: reset so repeated calls never start mid-string
    while ((m = DURATION_MS_RE.exec(s)) !== null) {
        var prev = m.index > 0 ? s.charAt(m.index - 1) : "";
        if ((prev >= "0" && prev <= "9") || prev === "." || prev === ",") continue;
        var n = parseFloat(m[1].replace(",", "."));
        var u = m[2].charAt(0);
        if (u === "h") total += n * 3600000;
        else if (u === "m") total += n * 60000;
        else if (u === "s") total += n * 1000;
        matched = true;
    }
    if (!matched && BARE_DURATION_RE.test(s)) {
        total = parseFloat(s.replace(",", ".")) * 60000; // bare number defaults to minutes
        matched = total > 0;
    }
    return matched ? total : 0;
}

function parseQuickAction(q) {
    var s = String(q || "").trim();
    if (!s) return null;
    var tm = QA_TIMER_RE.exec(s);
    if (tm) {
        var rest = tm[1].trim();
        var durRe = QA_TIMER_DUR_RE.exec(rest);
        if (durRe) {
            var ms = parseDurationMs(durRe[1]);
            if (ms > 0) return { kind: "timer", ms: ms, label: durRe[2].trim() };
        }
    }
    var nm = QA_NOTE_RE.exec(s);
    if (nm && nm[1].trim()) return { kind: "note", text: nm[1].trim() };

    var rm = QA_REMIND_RE.exec(s);
    if (rm && rm[1].trim()) return { kind: "remind", text: rm[1].trim() };

    var fm = QA_FOCUS_RE.exec(s);
    if (fm) return { kind: "focus", target: String(fm[1] || "").trim().toLowerCase() };

    var dm = QA_DEFINE_RE.exec(s);
    if (dm) return { kind: "define", word: dm[1].trim().toLowerCase() };

    if (QA_WEATHER_RE.test(s)) return { kind: "weather" };

    var sm = QA_STOCK_RE.exec(s);
    if (sm) return { kind: "stock", symbol: sm[1].toUpperCase() };

    return null;
}

var FILE_KINDS = (function () {
    var m = {}, groups = {
        image: "png jpg jpeg webp gif bmp svg avif",
        pdf: "pdf",
        video: "mp4 mkv webm mov avi",
        audio: "mp3 flac wav ogg m4a opus",
        text: "txt md json js ts py qml sh lua toml yaml yml ini conf css html xml c cpp h rs go log csv"
    };
    for (var kind in groups) {
        var exts = groups[kind].split(" ");
        for (var i = 0; i < exts.length; i++) m[exts[i]] = kind;
    }
    return m;
}());

function fileKindFromPath(path, isDir) {
    if (isDir) return "dir";
    var s = String(path || "").toLowerCase();
    var dot = s.lastIndexOf(".");
    var ext = dot >= 0 ? s.substring(dot + 1) : "";
    return FILE_KINDS[ext] || "file";
}

// hex: the first 16 bytes of a file as `od -An -tx1` prints them. True when they start one of the picture formats Qt may decode
// (the name decides nothing: a PNG called .jpg opens, a text file, a web page or a film called .png does not).
function isPicture(hex) {
    var h = String(hex || "").replace(/\s+/g, "");
    return /^(89504e470d0a1a0a|ffd8ff|47494638|52494646.{8}57454250|424d|.{8}66747970(617669|686569|6d696631|6d736631)|49492a00|4d4d002a|00000100|ff0a|0000000c4a584c20|1f8b|(efbbbf)?(20|09|0a|0d)*3c(?![46]8[57]4|21[46]4[46]f[46]3[57]4[57]9[57]0[46]520[46]8))/.test(h);
}

function parseSearchJson(text) {
    try {
        var arr = JSON.parse(String(text || "[]"));
        if (!Array.isArray(arr)) return [];
        for (var i = 0; i < arr.length; i++) {
            var x = arr[i];
            if (!x || typeof x.path !== "string" || x.path === "")
                return arr.filter(function (y) { return y && typeof y.path === "string" && y.path !== ""; });
        }
        return arr;
    } catch (e) {
        return [];
    }
}

function parseDictionaryJson(text, word) {
    try {
        var data = JSON.parse(String(text || "[]"));
        if (!Array.isArray(data) || data.length === 0) return null;
        var entry = data[0];
        var meanings = Array.isArray(entry.meanings) ? entry.meanings : [];
        var defs = [];
        for (var i = 0; i < meanings.length && defs.length < 3; i++) {
            var pos = meanings[i].partOfSpeech || "";
            var list = Array.isArray(meanings[i].definitions) ? meanings[i].definitions : [];
            if (list.length > 0 && list[0].definition) {
                defs.push({ pos: pos, text: String(list[0].definition) });
            }
        }
        if (defs.length === 0) return null;
        return {
            word: String(entry.word || word || ""),
            phonetic: String(entry.phonetic || ""),
            defs: defs
        };
    } catch (e) {
        return null;
    }
}

// ── Calculator, units and dimensions ──────────────────────────────────────────────────────────────────────────────
// One pure parser for the whole query field (never per result row), so typing stays O(length of the query).

// length in metres, mass in kilograms, volume in litres, time in seconds; temperature is its own family
var UNIT_TABLE = {
    mm: ["len", 0.001], cm: ["len", 0.01], m: ["len", 1], km: ["len", 1000], in: ["len", 0.0254],
    ft: ["len", 0.3048], yd: ["len", 0.9144], mi: ["len", 1609.344], nmi: ["len", 1852],
    g: ["mass", 0.001], kg: ["mass", 1], t: ["mass", 1000], lb: ["mass", 0.45359237], oz: ["mass", 0.028349523125],
    ml: ["vol", 0.001], l: ["vol", 1], gal: ["vol", 3.785411784], qt: ["vol", 0.946352946], pt: ["vol", 0.473176473],
    ms: ["time", 0.001], s: ["time", 1], min: ["time", 60], h: ["time", 3600], day: ["time", 86400],
    b: ["data", 1], kb: ["data", 1000], mb: ["data", 1000000], gb: ["data", 1000000000], tb: ["data", 1000000000000],
    kib: ["data", 1024], mib: ["data", 1048576], gib: ["data", 1073741824], tib: ["data", 1099511627776],
    "°c": ["temp", 1], c: ["temp", 1], "°f": ["temp", 1], f: ["temp", 1], k: ["temp", 1]
};

// spelled-out units map onto the table keys
var UNIT_ALIASES = {
    inch: "in", inches: "in", foot: "ft", feet: "ft", yard: "yd", yards: "yd", mile: "mi", miles: "mi",
    kilometer: "km", kilometers: "km", metre: "m", meter: "m", metres: "m", meters: "m", centimeter: "cm", centimeters: "cm",
    millimeter: "mm", millimeters: "mm", gram: "g", grams: "g", kilogram: "kg", kilograms: "kg", pounds: "lb", pound: "lb",
    lbs: "lb", ounces: "oz", ounce: "oz", liter: "l", liters: "l", litre: "l", litres: "l", gallons: "gal", gallon: "gal",
    hours: "h", hour: "h", hr: "h", hrs: "h", minutes: "min", minute: "min", seconds: "s", second: "s", sec: "s", secs: "s",
    days: "day", celsius: "°c", fahrenheit: "°f", kilobyte: "kb", kilobytes: "kb", megabyte: "mb", megabytes: "mb",
    gigabyte: "gb", gigabytes: "gb", terabyte: "tb", terabytes: "tb",
    kibibyte: "kib", kibibytes: "kib", mebibyte: "mib", mebibytes: "mib",
    gibibyte: "gib", gibibytes: "gib", tebibyte: "tib", tebibytes: "tib"
};

function unitKey(u) {
    var k = String(u || "").toLowerCase();
    return UNIT_ALIASES[k] || k;
}

function unitFamily(u) {
    var e = UNIT_TABLE[unitKey(u)];
    return e ? e[0] : "";
}

function convertUnit(val, from, to) {
    from = unitKey(from); to = unitKey(to);
    var a = UNIT_TABLE[from], b = UNIT_TABLE[to];
    if (!a || !b || a[0] !== b[0]) return null;
    if (a[0] === "temp") {
        var c = (from === "f" || from === "°f") ? (val - 32) * 5 / 9 : (from === "k" ? val - 273.15 : val);
        return (to === "f" || to === "°f") ? c * 9 / 5 + 32 : (to === "k" ? c + 273.15 : c);
    }
    return val * a[1] / b[1];
}

// 1920x1080 → dimensions (also 1920 x 1080 with spaces); "16:9 at 1920" → the missing side
function parseDimension(q) {
    var m = DIMENSION_RE.exec(String(q || "").trim());
    if (!m) return null;
    var w = parseFloat(m[1]), h = parseFloat(m[2]);
    if (!(w > 0 && h > 0)) return null;
    var decimals = Math.max((m[1].split(".")[1] || "").length, (m[2].split(".")[1] || "").length);
    var scale = Math.pow(10, Math.min(decimals, 9));
    var aw = Math.round(w * scale), ah = Math.round(h * scale);
    var g = (function (a, b) { while (b) { var t = a % b; a = b; b = t; } return a; })(aw, ah) || 1;
    var mp = w * h / 1e6;
    return {
        kind: "dimension", w: w, h: h,
        valueText: w + " × " + h,
        detail: m[0].trim() + " px · " + (mp >= 0.1 ? mp.toFixed(mp < 10 ? 2 : 1) + " MP" : fmtNumber(w * h) + " px") + " · " + (aw / g) + ":" + (ah / g)
    };
}

// Arithmetic on numbers with + - * / % ( ) and a leading =; × ÷, a decimal comma and thousands separators are accepted.
function evalMath(expr, decimal) {
    var t = String(expr || "").replace(LEADING_EQ_RE, "").replace(MULTIPLY_SIGN_RE, "*").replace(MULTIPLY_X_RE, "$1*").replace(DIVIDE_SIGN_RE, "/").trim().toLowerCase();
    if (t.length > MATH_MAX_LENGTH) return null;
    t = plainNumbers(t, decimal);
    return MATH_CHARSET_RE.test(t) && MATH_VALUE_RE.test(t) ? mathValue(t) : null;
}

// Kept apart from evalMath: every call creates the nested functions, and most typed queries hold no number at all.
function mathValue(t) {
    var i = 0, depth = 0;
    function ws() { while (i < t.length && WS_TEST_RE.test(t[i])) i++; }
    function enter() { if (++depth > MATH_MAX_DEPTH) throw 0; }
    function factorial(n) {
        if (n < 0 || n > 170 || Math.floor(n) !== n) throw 0;
        var f = 1;
        for (var k = 2; k <= n; k++) f *= k;
        return f;
    }
    function atom() {
        ws();
        if (t[i] === "(") { i++; var v = sum(); ws(); if (t[i] !== ")") throw 0; i++; return v; }
        var m = t.substring(i).match(MATH_NUMBER_RE);
        if (m) { i += m[0].length; return Number(m[0]); }
        var w = t.substring(i).match(MATH_WORD_RE);
        if (!w) throw 0;
        i += w[0].length;
        if (w[0] === "pi") return Math.PI;
        if (w[0] === "e") return Math.E;
        ws();
        if (t[i] !== "(") throw 0;
        var a = atom();
        switch (w[0]) {
        case "sqrt": return Math.sqrt(a);
        case "abs": return Math.abs(a);
        case "sin": return Math.sin(a);
        case "cos": return Math.cos(a);
        case "ln": return Math.log(a);
        case "log": return Math.log10(a);
        default: throw 0;
        }
    }
    function power() {
        var v = atom();
        for (;;) {
            ws();
            if (t[i] !== "!") break;
            i++;
            v = factorial(v);
        }
        if (t[i] === "^" || (t[i] === "*" && t[i + 1] === "*")) {
            i += t[i] === "^" ? 1 : 2;
            return Math.pow(v, unary());
        }
        return v;
    }
    function unary() {
        ws();
        enter();
        var v;
        if (t[i] === "+") { i++; v = unary(); }
        else if (t[i] === "-") { i++; v = -unary(); }
        else v = power();
        depth--;
        return v;
    }
    function term() {
        var v = unary();
        for (;;) {
            ws();
            var op = t[i];
            var implicit = op === "(" || (op !== undefined && op >= "a" && op <= "z");
            if (implicit) { v = v * unary(); continue; }
            if (op === "*" && t[i + 1] === "*") break;
            if (op !== "*" && op !== "/" && op !== "%") break;
            i++;
            var r = unary();
            if ((op === "/" || op === "%") && r === 0) throw 0;
            v = op === "*" ? v * r : (op === "/" ? v / r : v % r);
        }
        return v;
    }
    function sum() {
        enter();
        var v = term();
        for (;;) {
            ws();
            var op = t[i];
            if (op !== "+" && op !== "-") break;
            i++;
            var r = term();
            v = op === "+" ? v + r : v - r;
        }
        depth--;
        return v;
    }
    try {
        var v = sum();
        ws();
        return i === t.length && isFinite(v) ? v : null;
    } catch (e) {
        return null;
    }
}

function fmtNumber(v) {
    if (v === null || v === undefined || !isFinite(v)) return "";
    if (Number.isSafeInteger(v)) return String(v);      // exact: rounding would copy a wrong result
    var a = Math.abs(v);
    if (a !== 0 && (a >= 1e12 || a < 1e-6)) return v.toExponential(4).replace(/\.?0+e/, "e");
    var s = String(Number(v.toPrecision(12)));
    return s;
}

// ── Snippets: "snip <name>" expands a saved text snippet ─────────────────────────────────────────────────────────
// entries: [{ name, text }] (settings); matching is case-insensitive on the name and its start.
function findSnippet(q, snippets) {
    var m = SNIPPET_RE.exec(String(q || "").trim());
    if (!m) return null;
    var want = m[1].trim().toLowerCase(), list = Array.isArray(snippets) ? snippets : [];
    var best = null, bestScore = 0;
    for (var i = 0; i < list.length; i++) {
        var sn = list[i];
        if (!sn || !sn.name || !sn.text) continue;
        var n = String(sn.name).toLowerCase();
        var sc = n === want ? 100 : (n.indexOf(want) === 0 ? 80 : (n.indexOf(want) >= 0 ? 50 : 0));
        if (sc > bestScore) { bestScore = sc; best = { name: String(sn.name), text: String(sn.text), exact: sc === 100 }; }
    }
    return best;
}

// "15% of 240", "240 + 15%", "240 - 15%"
function evalPercent(expr) {
    var s = String(expr || "").trim();
    var m = PERCENT_OF_RE.exec(s);
    if (m) return { value: parseFloat(m[1]) / 100 * parseFloat(m[2]), label: m[1] + "% of " + m[2] };
    m = PERCENT_DELTA_RE.exec(s);
    if (m) {
        var base = parseFloat(m[1]), p = parseFloat(m[3]) / 100 * base;
        return { value: m[2] === "+" ? base + p : base - p, label: m[1] + " " + m[2] + " " + m[3] + "%" };
    }
    return null;
}

// The inline calculator card for a query, or null. Returns
//   { kind, valueText, detail, copy }   copy = what Return puts on the clipboard
// Order: currency (needs its own parser, network rates) → dimensions → unit conversion → percent → plain math.
function parseCalculator(q, liveRates, decimal, translate) {
    var tr = translate || function (t) { return t; };
    var s = String(q || "").trim();
    if (!s || s.length > 80) return null;
    // results use the locale's decimal separator, so one that is typed or pasted back in is read as the same number
    var loc = function (t) { return decimal === "," ? String(t).split(".").join(",") : String(t); };
    var num = function (n) { return loc(fmtNumber(n)); };
    var fx = parseCurrencyQuery(s, liveRates, decimal);
    if (fx) { fx.formatted = loc(fx.formatted); fx.amount = loc(fx.amount); fx.rateText = loc(fx.rateText); }
    if (fx) return { kind: "currency", valueText: fx.formatted, detail: fx.amount + " " + fx.from + " · " + fx.rateText + (fx.live ? "" : " " + tr("(est.)")), copy: fx.formatted, card: { kind: "currency", title: fx.formatted, subtitle: fx.amount + " " + fx.from + " → " + fx.to, body: fx.rateText + (fx.live ? "\n" + tr("Live exchange rate") : "\n" + tr("Fallback rate (fetching live rate…)")) } };
    var dim = parseDimension(s);
    if (dim) return { kind: "dimension", valueText: dim.valueText, detail: dim.detail, copy: dim.valueText, card: { kind: "dimension", title: dim.valueText, subtitle: tr("Resolution"), body: dim.detail } };
    var um = UNIT_CONVERT_RE.exec(s);
    if (um && unitFamily(um[2]) && unitFamily(um[3])) {
        var val = Number(plainNumbers(um[1], decimal));
        var r = convertUnit(val, um[2], um[3]);
        if (r !== null && isFinite(r)) {
            var to = um[3].toLowerCase(), txt = num(Number.isSafeInteger(r) ? r : Number(r.toPrecision(8))) + " " + to;
            return { kind: "unit", valueText: txt, detail: loc(val) + " " + um[2].toLowerCase() + " → " + to, copy: txt, card: { kind: "unit", title: txt, subtitle: tr("Unit conversion"), body: loc(val) + " " + um[2].toLowerCase() + " = " + txt } };
        }
    }
    var hx = HEX_CONVERT_RE.exec(s);
    if (hx) {
        var n = parseInt(hx[1].toLowerCase().startsWith("0x") ? hx[1].substring(2) : hx[1].substring(2), hx[1].toLowerCase().startsWith("0b") ? 2 : (hx[1].toLowerCase().startsWith("0o") ? 8 : 16));
        var want = hx[2].toLowerCase(), txt2;
        if (want.indexOf("dec") === 0) txt2 = String(n);
        else if (want.indexOf("hex") === 0) txt2 = "0x" + n.toString(16).toUpperCase();
        else if (want.indexOf("oct") === 0) txt2 = "0o" + n.toString(8);
        else txt2 = "0b" + n.toString(2);
        return { kind: "number", valueText: txt2, detail: hx[1] + " → " + want, copy: txt2, card: { kind: "number", title: txt2, subtitle: tr("Base conversion"), body: hx[1] + " = " + txt2 + "\nDec " + n + " · Hex 0x" + n.toString(16).toUpperCase() + " · Bin 0b" + n.toString(2) } };
    }
    var shown = plainNumbers(s, decimal).replace(LEADING_EQ_RE, "");       // the numbers as they were read
    var pc = evalPercent(shown);
    if (pc) return { kind: "percent", valueText: num(pc.value), detail: loc(pc.label), copy: num(pc.value), card: { kind: "percent", title: num(pc.value), subtitle: loc(pc.label), body: loc(pc.label) + " = " + num(pc.value) } };
    var v = evalMath(shown, ".");
    if (v === null) return null;
    if (!MATH_OPERATOR_RE.test(s) && !LEADING_EQ_RE.test(s) && !MATH_IMPLICIT_RE.test(s)) return null;      // a bare number is not a calculation
    return { kind: "math", valueText: num(v), detail: "= " + loc(shown), copy: num(v), card: { kind: "math", title: num(v), subtitle: tr("Calculator"), body: loc(shown) + " = " + num(v) + "\n" + tr("Return copies the result") } };
}

// ── Quicklinks / bangs: "<word> <query>" opens a site; configured ones win over the defaults ────────────────────────
var DEFAULT_QUICKLINKS = [
    { key: "g", name: "Google", url: "https://www.google.com/search?q={query}" },
    { key: "gh", name: "GitHub", url: "https://github.com/search?q={query}" },
    { key: "yt", name: "YouTube", url: "https://www.youtube.com/results?search_query={query}" },
    { key: "aw", name: "Arch Wiki", url: "https://wiki.archlinux.org/index.php?search={query}" },
    { key: "r", name: "Reddit", url: "https://www.reddit.com/search/?q={query}" },
    { key: "w", name: "Wikipedia", url: "https://en.wikipedia.org/w/index.php?search={query}" },
    { key: "ddg", name: "DuckDuckGo", url: "https://duckduckgo.com/?q={query}" },
    { key: "npm", name: "npm", url: "https://www.npmjs.com/search?q={query}" },
    { key: "so", name: "Stack Overflow", url: "https://stackoverflow.com/search?q={query}" }
];

// user entries: [{ key, name, url }] (url with {query}); a user key replaces the default with the same key
function quicklinkTable(userLinks) {
    var out = [], seen = {}, i;
    var user = Array.isArray(userLinks) ? userLinks : [];
    for (i = 0; i < user.length; i++) {
        var u = user[i];
        if (!u || !u.key || !u.url) continue;
        var k = String(u.key).toLowerCase();
        if (seen[k]) continue;
        seen[k] = true;
        out.push({ key: k, name: String(u.name || k), url: String(u.url) });
    }
    for (i = 0; i < DEFAULT_QUICKLINKS.length; i++) {
        var d = DEFAULT_QUICKLINKS[i];
        if (!seen[d.key]) out.push(d);
    }
    return out;
}

// The quicklink a query triggers, or null. A bare key ("g") only suggests; "g cats" is a real search.
function parseQuicklink(q, userLinks) {
    var s = String(q || "").trim();
    var m = QUICKLINK_RE.exec(s);
    if (!m) return null;
    var k = m[1].toLowerCase(), rest = String(m[2] || "").trim();
    var table = quicklinkTable(userLinks);
    for (var i = 0; i < table.length; i++) {
        if (table[i].key !== k) continue;
        return { key: k, name: table[i].name, query: rest, url: rest === "" ? "" : table[i].url.replace("{query}", encodeURIComponent(rest)), ready: rest !== "" };
    }
    return null;
}

// ── Action panel: the actions that apply to a Spotlight result ────────────────────────────────────────────────────
// Every action is a plain { id, label, glyph, destructive, run } object; MacBar supplies the platform callbacks, so
// this stays testable without a compositor. `env` = { copy(text), paste(text), openPath(p), revealPath(p),
// openWith(p), trash(p), launch(app), launchNew(app), copyAppPath(app), insertClip(en) }.
function resultKind(it) {
    if (!it) return "";
    if (Array.isArray(it)) return "emoji";      // emoji rows are [glyph, name, keywords, category, search]
    if (it.card) return "card";
    if (it.clip) return "clip";
    if (it.emoji) return "emoji";
    if (it.snippetText) return "snippet";
    if (it.appEntry) return "app";
    if (it.filePath) return it.isDir ? "dir" : "file";
    if (it.ask) return "ask";
    return "row";
}

function actionsFor(it, env) {
    var out = [], kind = resultKind(it);
    function add(id, label, glyph, run, destructive) {
        out.push({ id: id, label: label, glyph: glyph || "", run: run, destructive: destructive === true });
    }
    if (!it) return out;
    if (kind === "file" || kind === "dir") {
        var p = String(it.filePath || "");
        add("open", "Open", "return", function () { env.openPath(p); });
        add("reveal", "Show in File Manager", "folder", function () { env.revealPath(p); });
        add("copy-path", "Copy Path", "doc", function () { env.copy(p); });
        add("open-with", "Open With…", "layers", function () { env.openWith(p); });
        add("trash", "Move to Trash", "close", function () { env.trash(p); }, true);
    } else if (kind === "app") {
        var e = it.appEntry || null;
        add("launch", "Launch", "return", function () { env.launch(e); });
        if (e && e.command && e.command.length > 0) add("launch-new", "Launch as New Instance", "layers", function () { env.launchNew(e); });
        add("copy-app-path", "Copy Desktop File Path", "doc", function () { env.copyAppPath(e); });
    } else if (kind === "snippet") {
        var st = String(it.snippetText || "");
        add("copy", "Copy Snippet", "doc", function () { env.copy(st); });
        add("paste", "Paste Snippet", "return", function () { env.paste(st); });
    } else if (kind === "clip") {
        add("copy", "Copy", "doc", function () { env.copy(String(it.text || "")); });
        add("paste", "Paste", "return", function () { env.insertClip(it); });
    } else if (kind === "emoji") {
        // emoji rows are [glyph, name, keywords, category, search] arrays
        var ch = Array.isArray(it) ? String(it[0] || "") : String((it.emoji ? it.emoji[0] : "") || it.glyphChar || it.title || "");
        add("copy", "Copy Emoji", "doc", function () { env.copyEmoji(ch); });
        add("paste", "Paste Emoji", "return", function () { env.paste(ch); });
    } else if (kind === "card") {
        var c = it.card || {};
        var body = [c.title, c.subtitle, c.body].filter(function (x) { return x; }).join("\n");
        add("copy-value", "Copy Result", "doc", function () { env.copy(String(it.actionValue !== undefined ? it.actionValue : (c.title || ""))); });
        add("copy-all", "Copy Details", "doc", function () { env.copy(body); });
    } else {
        if (it.title) add("copy-title", "Copy", "doc", function () { env.copy(String(it.title)); });
        if (it.sub) add("copy-sub", "Copy Subtitle", "doc", function () { env.copy(String(it.sub)); });
        if (typeof it.run === "function" && !it.hint) add("run", "Run", "return", function () { it.run(); });
    }
    return out;
}

// A Shell AI answer as plain-text blocks for the conversation view: fenced code apart from prose, and the Markdown marks
// that would show literally (**bold**, # heading, - item) turned into plain typography. An open fence (still streaming)
// already counts as code.
function answerBlocks(text) {
    var out = [];
    String(text || "").replace(/\r/g, "").split(/^[ \t]*```/m).forEach(function (part, i) {
        var code = i % 2 === 1;
        var body = code ? part.replace(/^[\w+#.-]*[ \t]*(?:\n|$)/, "").replace(/(?:```)?\s*$/, "")
            : part.replace(/^#{1,6}[ \t]+/gm, "").replace(/^([ \t]*)[-*][ \t]+/gm, "$1\u2022 ")
                  .replace(/\*\*([^*\n]+)\*\*/g, "$1").replace(/`([^`\n]+)`/g, "$1").trim();
        if (body !== "") out.push({ code: code, text: body });
    });
    return out;
}
