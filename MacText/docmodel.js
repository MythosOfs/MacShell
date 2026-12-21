// Document model for MacText: encodings, line endings, guards, line/column math, search and replace.
// Pure functions, no Qt dependency, so the whole module runs under node for tests.

var HIGHLIGHT_LIMIT = 2 * 1024 * 1024;
var READONLY_LIMIT = 20 * 1024 * 1024;
var REJECT_LIMIT = 200 * 1024 * 1024;
var BINARY_SNIFF = 8192;

function isBinary(bytes) {
    if (!bytes) return false;
    var n = Math.min(bytes.length, BINARY_SNIFF);
    for (var i = 0; i < n; i++) {
        if (bytes[i] === 0) return true;
    }
    return false;
}

function classifySize(size, bytes) {
    if (size > REJECT_LIMIT) return { mode: "reject", reason: "too-large", size: size };
    if (isBinary(bytes)) return { mode: "reject", reason: "binary", size: size };
    if (size > READONLY_LIMIT) return { mode: "readonly", reason: "large", size: size };
    return { mode: "edit", reason: "", size: size };
}

function highlightAllowed(size, bytes) {
    if (size > HIGHLIGHT_LIMIT) return false;
    return !isBinary(bytes);
}

function detectEncoding(bytes) {
    if (!bytes || bytes.length === 0) return "UTF-8";
    if (bytes.length >= 3 && bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF) return "UTF-8";
    if (bytes.length >= 2 && bytes[0] === 0xFF && bytes[1] === 0xFE) return "UTF-16LE";
    if (bytes.length >= 2 && bytes[0] === 0xFE && bytes[1] === 0xFF) return "UTF-16BE";
    try {
        new TextDecoder("utf-8", { fatal: true }).decode(bytes);
        return "UTF-8";
    } catch (e) {
        return "Latin-1";
    }
}

function decodeBytes(bytes) {
    var enc = detectEncoding(bytes);
    var start = 0;
    if (enc === "UTF-8" && bytes.length >= 3 && bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF) start = 3;
    if ((enc === "UTF-16LE" || enc === "UTF-16BE") && bytes.length >= 2) start = 2;
    var text = "";
    if (enc === "UTF-16LE" || enc === "UTF-16BE") {
        var le = enc === "UTF-16LE";
        var units = [];
        for (var i = start; i + 1 < bytes.length; i += 2) {
            units.push(le ? (bytes[i] | (bytes[i + 1] << 8)) : ((bytes[i] << 8) | bytes[i + 1]));
        }
        if (typeof String.fromCharCode === "function") {
            for (var j = 0; j < units.length; j += 4096) {
                text += String.fromCharCode.apply(null, units.slice(j, j + 4096));
            }
        }
    } else if (enc === "Latin-1") {
        var parts = [];
        for (var k = start; k < bytes.length; k += 4096) {
            parts.push(String.fromCharCode.apply(null, bytes.subarray(k, k + 4096)));
        }
        text = parts.join("");
    } else {
        text = new TextDecoder("utf-8").decode(bytes.subarray(start));
    }
    return { text: text, encoding: enc };
}

function detectEol(text) {
    var s = String(text || "");
    var crlf = 0, lf = 0;
    for (var i = 0; i < s.length; i++) {
        if (s.charCodeAt(i) === 10) {
            if (i > 0 && s.charCodeAt(i - 1) === 13) crlf++;
            else lf++;
        }
    }
    return crlf > lf ? "CRLF" : "LF";
}

function toLf(text) {
    return String(text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
}

function normalizeEol(text, eol) {
    var lf = toLf(text);
    return eol === "CRLF" ? lf.replace(/\n/g, "\r\n") : lf;
}

function countChars(text) {
    var s = String(text || "");
    var n = 0;
    for (var i = 0; i < s.length; i++) {
        var c = s.charCodeAt(i);
        if (c >= 0xD800 && c <= 0xDBFF && i + 1 < s.length) {
            var d = s.charCodeAt(i + 1);
            if (d >= 0xDC00 && d <= 0xDFFF) i++;
        }
        n++;
    }
    return n;
}

function lineStarts(text) {
    var s = String(text || "");
    var out = [0];
    for (var i = 0; i < s.length; i++) {
        if (s.charCodeAt(i) === 10) out.push(i + 1);
    }
    return out;
}

function lineCount(text) {
    return lineStarts(text).length;
}

function lineColAt(text, pos) {
    var s = String(text || "");
    var p = Math.max(0, Math.min(s.length, pos | 0));
    var line = 1, lineStart = 0;
    for (var i = 0; i < p; i++) {
        if (s.charCodeAt(i) === 10) { line++; lineStart = i + 1; }
    }
    var col = p - lineStart + 1;
    var lineEnd = s.indexOf("\n", p);
    if (lineEnd < 0) lineEnd = s.length;
    return { line: line, col: col, lineStart: lineStart, lineEnd: lineEnd };
}

function offsetAtLineCol(text, line, col) {
    var s = String(text || "");
    var starts = lineStarts(s);
    var li = Math.max(1, Math.min(starts.length, line | 0)) - 1;
    var lineStart = starts[li];
    var lineEnd = li + 1 < starts.length ? starts[li + 1] - 1 : s.length;
    if (lineEnd > lineStart && s.charCodeAt(lineEnd - 1) === 13) lineEnd--;
    return Math.max(lineStart, Math.min(lineEnd, lineStart + Math.max(0, (col | 0) - 1)));
}

function escapeRegExp(s) {
    return String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function buildRegex(query, opts) {
    var o = opts || {};
    if (query === "" || query === undefined || query === null) return { regex: null, error: "" };
    var src = o.regex ? String(query) : escapeRegExp(query);
    if (o.wholeWord) src = "\\b(?:" + src + ")\\b";
    try {
        return { regex: new RegExp(src, o.caseSensitive ? "g" : "gi"), error: "" };
    } catch (e) {
        return { regex: null, error: String(e.message || e) };
    }
}

function findAll(text, query, opts, limit) {
    var s = String(text || "");
    var b = buildRegex(query, opts);
    if (!b.regex) return [];
    var max = limit === undefined ? 10000 : limit;
    var out = [];
    var m;
    b.regex.lastIndex = 0;
    while ((m = b.regex.exec(s)) !== null) {
        if (m[0].length === 0) {
            b.regex.lastIndex++;
            if (b.regex.lastIndex > s.length) break;
            continue;
        }
        out.push({ start: m.index, end: m.index + m[0].length, text: m[0], groups: m.slice(1) });
        if (out.length >= max) break;
    }
    return out;
}

function findNext(text, query, opts, from, wrap) {
    var matches = findAll(text, query, opts);
    if (matches.length === 0) return null;
    var pos = Math.max(0, from | 0);
    for (var i = 0; i < matches.length; i++) {
        if (matches[i].start >= pos) return matches[i];
    }
    return wrap === false ? null : matches[0];
}

function findPrev(text, query, opts, from, wrap) {
    var matches = findAll(text, query, opts);
    if (matches.length === 0) return null;
    var pos = Math.max(0, from | 0);
    for (var i = matches.length - 1; i >= 0; i--) {
        if (matches[i].start < pos) return matches[i];
    }
    return wrap === false ? null : matches[matches.length - 1];
}

function replacementText(match, replacement, opts) {
    var r = String(replacement === undefined ? "" : replacement);
    if (!opts || !opts.regex) return r;
    return r.replace(/\$(\d+|\$|&)/g, function (all, g) {
        if (g === "$" || g === "&") return match.text;
        var groups = match.groups || [];
        var v = groups[Number(g) - 1];
        return v !== undefined ? v : "";
    });
}

function replaceAll(text, query, replacement, opts) {
    var s = String(text || "");
    var b = buildRegex(query, opts);
    if (!b.regex) return { text: s, count: 0 };
    var count = 0;
    var out = s.replace(b.regex, function () {
        count++;
        var args = Array.prototype.slice.call(arguments);
        var full = args[0];
        var offset = args[args.length - 2];
        if (full.length === 0) return full;
        var rep = String(replacement === undefined ? "" : replacement);
        if (opts && opts.regex) {
            var groups = args.slice(1, args.length - 2);
            return rep.replace(/\$(\d+|\$|&)/g, function (all, g) {
                if (g === "$" || g === "&") return full;
                var idx = Number(g) - 1;
                return groups[idx] !== undefined ? groups[idx] : "";
            });
        }
        return rep;
    });
    return { text: out, count: count };
}

function replaceOne(text, match, replacement, opts) {
    var s = String(text || "");
    if (!match || match.start < 0 || match.end > s.length) return s;
    return s.slice(0, match.start) + replacementText(match, replacement, opts) + s.slice(match.end);
}

var SYNTAX_BY_EXT = {
    json: { lang: "json", label: "JSON" },
    md: { lang: "markdown", label: "Markdown" },
    markdown: { lang: "markdown", label: "Markdown" },
    sh: { lang: "shell", label: "Shell" },
    bash: { lang: "shell", label: "Shell" },
    zsh: { lang: "shell", label: "Shell" },
    py: { lang: "python", label: "Python" },
    qml: { lang: "qml", label: "QML" },
    js: { lang: "js", label: "JavaScript" },
    mjs: { lang: "js", label: "JavaScript" },
    cjs: { lang: "js", label: "JavaScript" },
    ts: { lang: "js", label: "JavaScript" },
    ini: { lang: "ini", label: "INI" },
    cfg: { lang: "ini", label: "INI" },
    conf: { lang: "ini", label: "INI" },
    toml: { lang: "toml", label: "TOML" },
    yaml: { lang: "yaml", label: "YAML" },
    yml: { lang: "yaml", label: "YAML" }
};

function syntaxForPath(path) {
    var s = String(path || "");
    var base = s.replace(/\\/g, "/").split("/").pop();
    var dot = base.lastIndexOf(".");
    var ext = dot > 0 ? base.slice(dot + 1).toLowerCase() : "";
    var hit = SYNTAX_BY_EXT[ext];
    if (hit) return { lang: hit.lang, label: hit.label };
    if (/^(Makefile|Dockerfile)$/.test(base)) return { lang: "shell", label: base };
    return { lang: "plain", label: "Plain Text" };
}

var api = {
    HIGHLIGHT_LIMIT: HIGHLIGHT_LIMIT,
    READONLY_LIMIT: READONLY_LIMIT,
    REJECT_LIMIT: REJECT_LIMIT,
    BINARY_SNIFF: BINARY_SNIFF,
    isBinary: isBinary,
    classifySize: classifySize,
    highlightAllowed: highlightAllowed,
    detectEncoding: detectEncoding,
    decodeBytes: decodeBytes,
    detectEol: detectEol,
    toLf: toLf,
    normalizeEol: normalizeEol,
    countChars: countChars,
    lineStarts: lineStarts,
    lineCount: lineCount,
    lineColAt: lineColAt,
    offsetAtLineCol: offsetAtLineCol,
    escapeRegExp: escapeRegExp,
    buildRegex: buildRegex,
    findAll: findAll,
    findNext: findNext,
    findPrev: findPrev,
    replaceAll: replaceAll,
    replaceOne: replaceOne,
    replacementText: replacementText,
    syntaxForPath: syntaxForPath
};

if (typeof module !== "undefined" && module.exports) module.exports = api;
