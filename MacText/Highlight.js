// Deterministic line tokenizer for MacText's syntax overlay. Tokens carry a class only; HTML output is always
// escaped. Only visible lines are turned into tokens/HTML; block-comment state is carried from line 0.

var LIMIT = 2 * 1024 * 1024;

var KEYWORDS = {
    qml: ("import property readonly default required signal function on alias enum component pragma library as var let const " +
          "if else for while do switch case return break continue try catch finally throw new typeof instanceof in of this " +
          "true false null undefined void").split(" "),
    js: ("import export from default function var let const if else for while do switch case return break continue try " +
         "catch finally throw new typeof instanceof in of this class extends super async await yield static get set true " +
         "false null undefined void delete").split(" "),
    python: ("and as assert async await break class continue def del elif else except finally for from global if import in " +
             "is lambda nonlocal not or pass raise return try while with yield True False None").split(" "),
    shell: ("if then else elif fi for while until do done case esac function in return exit export local readonly declare " +
            "unset shift source alias set echo printf test").split(" "),
    yaml: ("true false null yes no on off").split(" "),
    ini: ("true false null yes no on off").split(" ")
};

var ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, function (c) { return ESC[c]; });
}

function push(tokens, cls, text) {
    if (text === "" || text === undefined || text === null) return;
    var t = String(text);
    if (tokens.length > 0 && tokens[tokens.length - 1].c === cls) tokens[tokens.length - 1].t += t;
    else tokens.push({ c: cls || "", t: t });
}

function isWordChar(c) {
    return /[A-Za-z0-9_$]/.test(c);
}

function isSpace(c) {
    return c === " " || c === "\t";
}

function readString(line, i, quote) {
    var j = i + 1;
    while (j < line.length) {
        var c = line.charAt(j);
        if (c === "\\") { j += 2; continue; }
        if (c === quote) { j++; break; }
        j++;
    }
    return j;
}

function readNumber(line, i) {
    var m = /^(?:0[xX][0-9a-fA-F]+|0[bB][01]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/.exec(line.slice(i));
    return m ? i + m[0].length : i + 1;
}

function tokenizeC(line, lang, state, tokens) {
    var kws = KEYWORDS[lang] || KEYWORDS.js;
    var i = 0;
    var prevWord = "";
    while (i < line.length) {
        if (state.block) {
            var end = line.indexOf("*/", i);
            if (end < 0) { push(tokens, "c", line.slice(i)); i = line.length; break; }
            push(tokens, "c", line.slice(i, end + 2));
            i = end + 2;
            state.block = false;
            continue;
        }
        var ch = line.charAt(i);
        if (isSpace(ch)) { push(tokens, "", ch); i++; continue; }
        if (ch === "/" && line.charAt(i + 1) === "/") { push(tokens, "c", line.slice(i)); break; }
        if (ch === "/" && line.charAt(i + 1) === "*") {
            var close = line.indexOf("*/", i + 2);
            if (close < 0) { state.block = true; push(tokens, "c", line.slice(i)); break; }
            push(tokens, "c", line.slice(i, close + 2));
            i = close + 2;
            continue;
        }
        if (ch === '"' || ch === "'" || (lang === "js" && ch === "`")) {
            var j = readString(line, i, ch);
            push(tokens, "s", line.slice(i, j));
            i = j; prevWord = ""; continue;
        }
        if (/[0-9]/.test(ch) && (i === 0 || !isWordChar(line.charAt(i - 1)))) {
            var jn = readNumber(line, i);
            push(tokens, "n", line.slice(i, jn));
            i = jn; prevWord = ""; continue;
        }
        if (/[A-Za-z_$]/.test(ch)) {
            var w = i;
            while (w < line.length && isWordChar(line.charAt(w))) w++;
            var word = line.slice(i, w);
            if (prevWord === "def" || prevWord === "class") push(tokens, "f", word);
            else if (kws.indexOf(word) >= 0) push(tokens, "k", word);
            else if (/^[A-Z][A-Za-z0-9_]*$/.test(word)) push(tokens, "t", word);
            else if (line.charAt(w) === "(") push(tokens, "f", word);
            else push(tokens, "", word);
            prevWord = word;
            i = w; continue;
        }
        if ("{}[](),.;:+-*/%=<>!&|?~^".indexOf(ch) >= 0) {
            push(tokens, "p", ch);
            prevWord = "";
            i++; continue;
        }
        push(tokens, "", ch);
        prevWord = "";
        i++;
    }
}

function tokenizeJson(line, state, tokens) {
    var i = 0;
    while (i < line.length) {
        var ch = line.charAt(i);
        if (isSpace(ch)) { push(tokens, "", ch); i++; continue; }
        if (ch === '"') {
            var j = readString(line, i, '"');
            var rest = line.slice(j);
            var isKey = /^\s*:/.test(rest);
            push(tokens, isKey ? "f" : "s", line.slice(i, j));
            i = j; continue;
        }
        if (/[0-9-]/.test(ch) && (ch !== "-" || /[0-9]/.test(line.charAt(i + 1)))) {
            var jn = readNumber(line, i);
            push(tokens, "n", line.slice(i, jn));
            i = jn; continue;
        }
        if (/[A-Za-z]/.test(ch)) {
            var w = i;
            while (w < line.length && /[A-Za-z]/.test(line.charAt(w))) w++;
            var word = line.slice(i, w);
            push(tokens, (word === "true" || word === "false" || word === "null") ? "e" : "", word);
            i = w; continue;
        }
        if ("{}[],:".indexOf(ch) >= 0) { push(tokens, "p", ch); i++; continue; }
        push(tokens, "", ch); i++;
    }
}

function tokenizeMarkdownInline(text, tokens) {
    var i = 0;
    while (i < text.length) {
        var ch = text.charAt(i);
        if (ch === "`") {
            var end = text.indexOf("`", i + 1);
            if (end > i) { push(tokens, "s", text.slice(i, end + 1)); i = end + 1; continue; }
        }
        if (ch === "[") {
            var close = text.indexOf("]", i + 1);
            if (close > i && text.charAt(close + 1) === "(") {
                var paren = text.indexOf(")", close + 2);
                if (paren > close) {
                    push(tokens, "l", text.slice(i, paren + 1));
                    i = paren + 1; continue;
                }
            }
        }
        if (ch === "*" && text.charAt(i + 1) === "*") {
            var be = text.indexOf("**", i + 2);
            if (be > i) { push(tokens, "k", text.slice(i, be + 2)); i = be + 2; continue; }
        }
        if (ch === "*" || ch === "_") {
            var ie = text.indexOf(ch, i + 1);
            if (ie > i + 1) { push(tokens, "t", text.slice(i, ie + 1)); i = ie + 1; continue; }
        }
        push(tokens, "", ch);
        i++;
    }
}

function tokenizeMarkdown(line, state, tokens) {
    if (/^\s*```/.test(line)) {
        state.fence = !state.fence;
        push(tokens, "m", line);
        return;
    }
    if (state.fence) { push(tokens, "s", line); return; }
    var m = /^(#{1,6}\s+)(.*)$/.exec(line);
    if (m) {
        push(tokens, "h", m[1]);
        tokenizeMarkdownInline(m[2], tokens);
        return;
    }
    if (/^\s*>/.test(line)) { push(tokens, "m", line); return; }
    var lm = /^(\s*)([-*+]|\d+\.)(\s+)(.*)$/.exec(line);
    if (lm) {
        push(tokens, "", lm[1]);
        push(tokens, "p", lm[2]);
        push(tokens, "", lm[3]);
        tokenizeMarkdownInline(lm[4], tokens);
        return;
    }
    tokenizeMarkdownInline(line, tokens);
}

function tokenizePython(line, state, tokens) {
    var kws = KEYWORDS.python;
    var i = 0;
    var prevWord = "";
    while (i < line.length) {
        if (state.triple) {
            var end = line.indexOf(state.triple, i);
            if (end < 0) { push(tokens, "s", line.slice(i)); break; }
            push(tokens, "s", line.slice(i, end + 3));
            i = end + 3; state.triple = ""; continue;
        }
        var ch = line.charAt(i);
        if (isSpace(ch)) { push(tokens, "", ch); i++; continue; }
        if (ch === "#") { push(tokens, "c", line.slice(i)); break; }
        if (ch === '"' || ch === "'") {
            if (line.slice(i, i + 3) === ch + ch + ch) {
                state.triple = ch + ch + ch;
                push(tokens, "s", ch + ch + ch);
                i += 3; continue;
            }
            var j = readString(line, i, ch);
            push(tokens, "s", line.slice(i, j));
            i = j; prevWord = ""; continue;
        }
        if (ch === "@" && /[A-Za-z_]/.test(line.charAt(i + 1))) {
            var d = i + 1;
            while (d < line.length && /[A-Za-z0-9_.]/.test(line.charAt(d))) d++;
            push(tokens, "f", line.slice(i, d));
            i = d; continue;
        }
        if (/[0-9]/.test(ch) && (i === 0 || !isWordChar(line.charAt(i - 1)))) {
            var jn = readNumber(line, i);
            push(tokens, "n", line.slice(i, jn));
            i = jn; prevWord = ""; continue;
        }
        if (/[A-Za-z_]/.test(ch)) {
            var w = i;
            while (w < line.length && /[A-Za-z0-9_]/.test(line.charAt(w))) w++;
            var word = line.slice(i, w);
            if (prevWord === "def" || prevWord === "class") push(tokens, "f", word);
            else if (kws.indexOf(word) >= 0) push(tokens, "k", word);
            else if (line.charAt(w) === "(") push(tokens, "f", word);
            else if (/^[A-Z][A-Za-z0-9_]*$/.test(word)) push(tokens, "t", word);
            else push(tokens, "", word);
            prevWord = word;
            i = w; continue;
        }
        if ("{}[](),.;:+-*/%=<>!&|?~^".indexOf(ch) >= 0) { push(tokens, "p", ch); prevWord = ""; i++; continue; }
        push(tokens, "", ch); prevWord = ""; i++;
    }
}

function tokenizeShell(line, state, tokens) {
    var kws = KEYWORDS.shell;
    var i = 0;
    while (i < line.length) {
        var ch = line.charAt(i);
        if (isSpace(ch)) { push(tokens, "", ch); i++; continue; }
        if (ch === "#" && (i === 0 || isSpace(line.charAt(i - 1)))) { push(tokens, "c", line.slice(i)); break; }
        if (ch === '"' || ch === "'") {
            var j = readString(line, i, ch);
            push(tokens, "s", line.slice(i, j));
            i = j; continue;
        }
        if (ch === "$") {
            var m = /^\$(?:\{[^}]*\}|[A-Za-z_][A-Za-z0-9_]*|[0-9?!#@*$-])/.exec(line.slice(i));
            if (m) { push(tokens, "v", m[0]); i += m[0].length; continue; }
        }
        if (/[0-9]/.test(ch) && (i === 0 || !isWordChar(line.charAt(i - 1)))) {
            var jn = readNumber(line, i);
            push(tokens, "n", line.slice(i, jn));
            i = jn; continue;
        }
        if (/[A-Za-z_]/.test(ch)) {
            var w = i;
            while (w < line.length && /[A-Za-z0-9_]/.test(line.charAt(w))) w++;
            var word = line.slice(i, w);
            if (line.charAt(w) === "=" && (w + 1 >= line.length || line.charAt(w + 1) !== "=")) push(tokens, "v", word);
            else if (kws.indexOf(word) >= 0) push(tokens, "k", word);
            else if (w === line.length || isSpace(line.charAt(w)) || ";|&".indexOf(line.charAt(w)) >= 0) {
                push(tokens, (i === 0 || /[|&;(]\s*$/.test(line.slice(0, i))) ? "f" : "", word);
            } else push(tokens, "", word);
            i = w; continue;
        }
        if ("{}[](),.;:+-*/%=<>!&|?~^".indexOf(ch) >= 0) { push(tokens, "p", ch); i++; continue; }
        push(tokens, "", ch); i++;
    }
}

function tokenizeIniValue(text, tokens) {
    var i = 0;
    while (i < text.length) {
        var ch = text.charAt(i);
        if (isSpace(ch)) { push(tokens, "", ch); i++; continue; }
        if (ch === "#" || ch === ";") { push(tokens, "c", text.slice(i)); break; }
        if (ch === '"' || ch === "'") {
            var j = readString(text, i, ch);
            push(tokens, "s", text.slice(i, j));
            i = j; continue;
        }
        if (/[0-9]/.test(ch)) {
            var jn = readNumber(text, i);
            push(tokens, "n", text.slice(i, jn));
            i = jn; continue;
        }
        if (/[A-Za-z_]/.test(ch)) {
            var w = i;
            while (w < text.length && /[A-Za-z0-9_]/.test(text.charAt(w))) w++;
            var word = text.slice(i, w);
            push(tokens, /^(true|false|null|yes|no|on|off)$/i.test(word) ? "e" : "", word);
            i = w; continue;
        }
        push(tokens, "", ch); i++;
    }
}

function tokenizeIni(line, state, tokens) {
    var trimmed = line.replace(/^\s+/, "");
    var lead = line.slice(0, line.length - trimmed.length);
    if (/^[#;]/.test(trimmed)) { push(tokens, "", line); return; }
    if (/^\[.*\]/.test(trimmed)) {
        var close = trimmed.indexOf("]");
        push(tokens, "", lead);
        push(tokens, "k", trimmed.slice(0, close + 1));
        push(tokens, "", trimmed.slice(close + 1));
        return;
    }
    var eq = trimmed.indexOf("=");
    if (eq < 0) eq = trimmed.indexOf(":");
    if (eq >= 0) {
        push(tokens, "", lead);
        push(tokens, "f", trimmed.slice(0, eq));
        push(tokens, "p", trimmed.charAt(eq));
        tokenizeIniValue(trimmed.slice(eq + 1), tokens);
        return;
    }
    tokenizeIniValue(line, tokens);
}

function tokenizeYaml(line, state, tokens) {
    var trimmed = line.replace(/^\s+/, "");
    var lead = line.slice(0, line.length - trimmed.length);
    if (/^#/.test(trimmed)) { push(tokens, "", line); return; }
    if (/^(---|\.\.\.)$/.test(trimmed)) { push(tokens, "", lead); push(tokens, "m", trimmed); return; }
    push(tokens, "", lead);
    var body = trimmed;
    var lm = /^(-\s+)(.*)$/.exec(body);
    if (lm) { push(tokens, "p", lm[1]); body = lm[2]; }
    var km = /^([A-Za-z0-9_.-]+)(\s*:)(\s*)(.*)$/.exec(body);
    if (km) {
        push(tokens, "f", km[1]);
        push(tokens, "p", km[2]);
        push(tokens, "", km[3]);
        tokenizeIniValue(km[4], tokens);
        return;
    }
    tokenizeIniValue(body, tokens);
}

function tokenizeLineTokens(line, lang, state) {
    var s = state || { block: false, fence: false, triple: "" };
    var tokens = [];
    switch (lang) {
        case "json": tokenizeJson(line, s, tokens); break;
        case "markdown": tokenizeMarkdown(line, s, tokens); break;
        case "python": tokenizePython(line, s, tokens); break;
        case "shell": tokenizeShell(line, s, tokens); break;
        case "ini": case "toml": tokenizeIni(line, s, tokens); break;
        case "yaml": tokenizeYaml(line, s, tokens); break;
        case "qml": case "js": tokenizeC(line, lang, s, tokens); break;
        default: push(tokens, "", line);
    }
    return { tokens: tokens, state: s };
}

function tokensToHtml(tokens) {
    var out = "";
    for (var i = 0; i < tokens.length; i++) {
        var tk = tokens[i];
        if (tk.c) out += '<span class="t-' + tk.c + '">' + escapeHtml(tk.t) + "</span>";
        else out += escapeHtml(tk.t);
    }
    return out;
}

function tokenizeLine(line, lang, state) {
    var r = tokenizeLineTokens(line, lang, state);
    return { html: tokensToHtml(r.tokens), state: r.state };
}

function collectVisible(text, lang, from, to) {
    var src = String(text || "");
    if (src.length > LIMIT) return null;
    var lines = src.split("\n");
    var start = Math.max(0, from | 0);
    var end = Math.min(lines.length - 1, to === undefined ? lines.length - 1 : to | 0);
    var state = { block: false, fence: false, triple: "" };
    var out = [];
    for (var i = 0; i <= end; i++) {
        var r = tokenizeLineTokens(lines[i], lang, state);
        state = r.state;
        if (i >= start) out.push(r.tokens);
    }
    return out;
}

function highlightLineTokens(text, lang, from, to) {
    return collectVisible(text, lang, from, to);
}

function highlightLines(text, lang, from, to) {
    var all = collectVisible(text, lang, from, to);
    if (all === null) return null;
    var out = [];
    for (var i = 0; i < all.length; i++) out.push(tokensToHtml(all[i]));
    return out;
}

function highlight(text, lang) {
    var lines = highlightLines(text, lang, 0, undefined);
    return lines === null ? null : lines.join("\n");
}

var api = {
    LIMIT: LIMIT,
    escapeHtml: escapeHtml,
    tokenizeLineTokens: tokenizeLineTokens,
    tokensToHtml: tokensToHtml,
    tokenizeLine: tokenizeLine,
    highlightLineTokens: highlightLineTokens,
    highlightLines: highlightLines,
    highlight: highlight
};

if (typeof module !== "undefined" && module.exports) module.exports = api;
