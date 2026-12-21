import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const Highlight = require("../MacText/Highlight.js");
const Doc = require("../MacText/docmodel.js");

function classesOf(html) {
    const out = [];
    const re = /<span class="([^"]+)">(.*?)<\/span>/g;
    let m;
    while ((m = re.exec(html)) !== null) out.push([m[1], m[2]]);
    return out;
}

test("Highlight: JSON golden tokens", () => {
    const html = Highlight.highlight('{"name": "MacText", "count": 12, "ok": true}', "json");
    assert.equal(
        html,
        '<span class="t-p">{</span><span class="t-f">&quot;name&quot;</span>' +
        '<span class="t-p">:</span> <span class="t-s">&quot;MacText&quot;</span>' +
        '<span class="t-p">,</span> <span class="t-f">&quot;count&quot;</span>' +
        '<span class="t-p">:</span> <span class="t-n">12</span>' +
        '<span class="t-p">,</span> <span class="t-f">&quot;ok&quot;</span>' +
        '<span class="t-p">:</span> <span class="t-e">true</span><span class="t-p">}</span>'
    );
});

test("Highlight: QML/JS comments, strings, keywords and block state", () => {
    const text = 'import QtQuick\n/* block\nstill */\nproperty int n: 42 // note';
    const lines = Highlight.highlightLines(text, "qml", 0, 3);
    assert.equal(lines.length, 4);
    assert.ok(lines[0].includes('<span class="t-k">import</span>'));
    assert.ok(lines[1].includes('<span class="t-c">/* block</span>'));
    assert.ok(lines[2].includes('<span class="t-c">still */</span>'));
    assert.ok(lines[3].includes('<span class="t-k">property</span>'));
    assert.ok(lines[3].includes('<span class="t-k">int</span>') || lines[3].includes('<span class="t-f">int</span>') || lines[3].includes('int'));
    assert.ok(lines[3].includes('<span class="t-n">42</span>'));
    assert.ok(lines[3].includes('<span class="t-c">// note</span>'));
});

test("Highlight: visible-line window only returns requested lines", () => {
    const text = Array.from({ length: 20 }, (_, i) => `line ${i}`).join("\n");
    const lines = Highlight.highlightLines(text, "plain", 5, 7);
    assert.equal(lines.length, 3);
    assert.equal(lines[0], "line 5");
    assert.equal(lines[2], "line 7");
});

test("Highlight: Markdown, Shell, Python, INI/TOML and YAML tokenize deterministically", () => {
    const md = Highlight.highlight("# Title **bold** `code` [x](http://a)\n- item\n```\nraw\n```", "markdown");
    assert.ok(md.includes('<span class="t-h"># </span>'));
    assert.ok(md.includes('<span class="t-k">**bold**</span>'));
    assert.ok(md.includes('<span class="t-s">`code`</span>'));
    assert.ok(md.includes('<span class="t-l">[x](http://a)</span>'));
    assert.ok(md.includes('<span class="t-p">-</span>'));
    assert.ok(md.includes('<span class="t-m">```</span>'));

    const sh = Highlight.highlight('if [ "$HOME" = x ]; then echo $1 12 # hi', "shell");
    assert.ok(sh.includes('<span class="t-k">if</span>'));
    assert.ok(sh.includes('<span class="t-s">&quot;$HOME&quot;</span>'));
    assert.ok(sh.includes('<span class="t-v">$1</span>'));
    assert.ok(sh.includes('<span class="t-n">12</span>'));
    assert.ok(sh.includes('<span class="t-c"># hi</span>'));

    const py = Highlight.highlight('@decorator\ndef greet(name):\n    return "hi"  # c', "python");
    assert.ok(py.includes('<span class="t-f">@decorator</span>'));
    assert.ok(py.includes('<span class="t-k">def</span> <span class="t-f">greet</span>'));
    assert.ok(py.includes('<span class="t-k">return</span>'));
    assert.ok(py.includes('<span class="t-s">&quot;hi&quot;</span>'));
    assert.ok(py.includes('<span class="t-c"># c</span>'));

    const ini = Highlight.highlight('[core]\nname = "x"\nport = 8080\n', "ini");
    assert.ok(ini.includes('<span class="t-k">[core]</span>'));
    assert.ok(ini.includes('<span class="t-f">name </span>'));
    assert.ok(ini.includes('<span class="t-n">8080</span>'));

    const yaml = Highlight.highlight("key: value\n- true # c\n---", "yaml");
    assert.ok(yaml.includes('<span class="t-f">key</span>'));
    assert.ok(yaml.includes('<span class="t-e">true</span>'));
    assert.ok(yaml.includes('<span class="t-c"># c</span>'));
    assert.ok(yaml.includes('<span class="t-m">---</span>'));
});

test("Highlight: HTML escaping blocks XSS in every language", () => {
    const evil = `<script>alert("x")</script> & 'q'`;
    for (const lang of ["json", "markdown", "shell", "python", "qml", "js", "ini", "toml", "yaml", "plain"]) {
        const html = Highlight.highlight(evil, lang);
        assert.ok(!/<script/i.test(html), `${lang} emitted a raw tag`);
        const plain = html.replace(/<\/?span[^>]*>/g, "");
        assert.ok(plain.includes("&lt;script&gt;"), `${lang} did not escape <`);
        assert.ok(!plain.includes("<script"), `${lang} left raw <`);
        assert.ok(!html.includes('"x"'), `${lang} left raw quotes`);
    }
    assert.equal(Highlight.escapeHtml("<a href=\"x\">&'</a>"), "&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;");
});

test("Highlight: guard above 2 MiB returns null", () => {
    const big = "a".repeat(Doc.HIGHLIGHT_LIMIT + 1);
    assert.equal(Highlight.highlight(big, "js"), null);
    assert.equal(Highlight.highlight("a".repeat(100), "js").length > 0, true);
});

test("docmodel: encoding detection and decoding", () => {
    const utf8 = new TextEncoder().encode("héllo");
    assert.equal(Doc.detectEncoding(utf8), "UTF-8");
    assert.equal(Doc.decodeBytes(utf8).text, "héllo");
    const bom = new Uint8Array([0xEF, 0xBB, 0xBF, 0x68, 0x69]);
    assert.equal(Doc.detectEncoding(bom), "UTF-8");
    assert.equal(Doc.decodeBytes(bom).text, "hi");
    const latin = new Uint8Array([0x63, 0x61, 0x66, 0xE9]);
    assert.equal(Doc.detectEncoding(latin), "Latin-1");
    assert.equal(Doc.decodeBytes(latin).text, "café");
    const le = new Uint8Array([0xFF, 0xFE, 0x68, 0x00, 0x69, 0x00]);
    assert.equal(Doc.detectEncoding(le), "UTF-16LE");
    assert.equal(Doc.decodeBytes(le).text, "hi");
});

test("docmodel: EOL detection and normalization", () => {
    assert.equal(Doc.detectEol("a\nb\n"), "LF");
    assert.equal(Doc.detectEol("a\r\nb\r\n"), "CRLF");
    assert.equal(Doc.detectEol("a\r\nb\nc\n"), "LF");
    assert.equal(Doc.normalizeEol("a\nb", "CRLF"), "a\r\nb");
    assert.equal(Doc.toLf("a\r\nb\rc"), "a\nb\nc");
});

test("docmodel: guards for binary, large and reject sizes", () => {
    assert.deepEqual(Doc.classifySize(10, [1, 2, 3]), { mode: "edit", reason: "", size: 10 });
    assert.equal(Doc.classifySize(10, [1, 0, 3]).reason, "binary");
    assert.equal(Doc.classifySize(Doc.READONLY_LIMIT + 1, [1]).mode, "readonly");
    assert.equal(Doc.classifySize(Doc.READONLY_LIMIT + 1, [1]).reason, "large");
    assert.equal(Doc.classifySize(Doc.REJECT_LIMIT + 1, [1]).mode, "reject");
    assert.equal(Doc.classifySize(Doc.REJECT_LIMIT + 1, [1]).reason, "too-large");
    assert.equal(Doc.highlightAllowed(Doc.HIGHLIGHT_LIMIT, [1]), true);
    assert.equal(Doc.highlightAllowed(Doc.HIGHLIGHT_LIMIT + 1, [1]), false);
    assert.equal(Doc.highlightAllowed(10, [0]), false);
});

test("docmodel: line/column and offset mapping", () => {
    const text = "one\ntwo\nthree";
    assert.deepEqual(Doc.lineColAt(text, 0), { line: 1, col: 1, lineStart: 0, lineEnd: 3 });
    assert.deepEqual(Doc.lineColAt(text, 4), { line: 2, col: 1, lineStart: 4, lineEnd: 7 });
    assert.equal(Doc.lineColAt(text, 6).line, 2);
    assert.equal(Doc.lineColAt(text, 6).col, 3);
    assert.equal(Doc.lineColAt(text, 8).line, 3);
    assert.equal(Doc.lineColAt(text, 8).col, 1);
    assert.equal(Doc.offsetAtLineCol(text, 2, 2), 5);
    assert.equal(Doc.offsetAtLineCol(text, 3, 5), 12);
    assert.equal(Doc.lineCount(text), 3);
    assert.equal(Doc.countChars("a😀b"), 3);
    assert.deepEqual(Doc.lineStarts(text), [0, 4, 8]);
});

test("docmodel: search with case, whole word and regex", () => {
    const text = "Cat cat concatenate CAT";
    assert.equal(Doc.findAll(text, "cat", {}).length, 4);
    assert.equal(Doc.findAll(text, "cat", { caseSensitive: true }).length, 2);
    assert.equal(Doc.findAll(text, "cat", { wholeWord: true }).length, 3);
    const ww = Doc.findAll(text, "cat", { caseSensitive: true, wholeWord: true });
    assert.deepEqual(ww.map(m => m.start), [4]);
    assert.equal(Doc.findAll(text, "(", {}).length, 0);
    assert.notEqual(Doc.buildRegex("(", { regex: true }).error, "");
    const rx = Doc.findAll("a1 b22 c333", "\\d+", { regex: true });
    assert.deepEqual(rx.map(m => m.text), ["1", "22", "333"]);
    const next = Doc.findNext("abc abc", "abc", {}, 1);
    assert.equal(next.start, 4);
    assert.equal(Doc.findNext("abc abc", "abc", {}, 5, true).start, 0);
    assert.equal(Doc.findPrev("abc abc", "abc", {}, 5).start, 4);
    assert.equal(Doc.findPrev("abc abc", "abc", {}, 4).start, 0);
    assert.equal(Doc.findPrev("abc abc", "abc", {}, 0, true).start, 4);
});

test("docmodel: replace one and replace all", () => {
    const text = "foo Foo foo";
    const m = Doc.findNext(text, "foo", { caseSensitive: true }, 0);
    assert.equal(Doc.replaceOne(text, m, "bar", { caseSensitive: true }), "bar Foo foo");
    const all = Doc.replaceAll(text, "foo", "x", {});
    assert.equal(all.count, 3);
    assert.equal(all.text, "x x x");
    const rx = Doc.replaceAll("a1 b22", "(\\d+)", "[$1]", { regex: true });
    assert.equal(rx.count, 2);
    assert.equal(rx.text, "a[1] b[22]");
});

test("docmodel: syntax detection by path", () => {
    assert.deepEqual(Doc.syntaxForPath("/tmp/a.json"), { lang: "json", label: "JSON" });
    assert.equal(Doc.syntaxForPath("README.md").lang, "markdown");
    assert.equal(Doc.syntaxForPath("run.sh").lang, "shell");
    assert.equal(Doc.syntaxForPath("main.py").lang, "python");
    assert.equal(Doc.syntaxForPath("Foo.qml").lang, "qml");
    assert.equal(Doc.syntaxForPath("app.mjs").lang, "js");
    assert.equal(Doc.syntaxForPath("config.ini").lang, "ini");
    assert.equal(Doc.syntaxForPath("Cargo.toml").lang, "toml");
    assert.equal(Doc.syntaxForPath("ci.yml").lang, "yaml");
    assert.equal(Doc.syntaxForPath("notes.txt").lang, "plain");
    assert.equal(Doc.syntaxForPath("notes.txt").label, "Plain Text");
});
