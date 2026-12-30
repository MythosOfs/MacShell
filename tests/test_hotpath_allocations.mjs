// Hot paths of the shell (run per frame, per pointer move, per poll or per list entry) must not create JS garbage: every
// array, object, closure, regex or joined string there ends up in V4's GC and shows as a dropped frame. Static check of the
// functions in HOT; a new hot function belongs into that table.
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";

const DIR = process.env.MACSHELL_HOTPATH_DIR || new URL("../MacShell/", import.meta.url).pathname;

const FIND = {
    array: /(?:^|[=(,:?&|{;]|\breturn)\s*\[/,
    object: /(?:[=(,?&|[]|\breturn)\s*\{/,
    closure: /\bfunction\b|=>/,
    regex: /(?:[=(,:?&|{;!]|\breturn)\s*\/(?![/*])/,
    construct: /\bnew\s+\w/,
    concat: /""\s*\+|\+=?\s*""/,
    push: /\.(?:push|concat|slice|splice|map|filter|join|split|replace)\s*\(/,
};
const ALL = Object.keys(FIND);

// where: "body" = the whole function, "loops" = only what runs per iteration; until = the check ends at this text (the
// rare branch behind it may allocate); only = the kinds that are checked
const HOT = [
    { file: "ShellMain.qml", decl: "function ipcPoll(", where: "body", until: "decorClients = ipcObjects(", why: "up to 60 polls a second" },
    { file: "ShellMain.qml", decl: "function geoPut(", where: "body", why: "per field of every window, per poll" },
    { file: "ShellMain.qml", decl: "function tlIndex(", where: "body", until: "return st.idx;", why: "per window and binding" },
    { file: "ToneProbe.qml", decl: "function* toneStats(", where: "loops", why: "per pixel of an open panel" },
    { file: "ToneProbe.qml", decl: "function step()", where: "body", why: "per tick of the tone probe" },
    { file: "MacDock.qml", decl: "onPointChanged: {", where: "body", why: "per pointer move over the Dock" },
    { file: "GlassShape.js", decl: "function outline(", where: "body", why: "per frame while the bubble resizes" },
    { file: "GlassShape.js", decl: "function svg(", where: "body", why: "per frame while the bubble resizes" },
    { file: "Spotlight.js", decl: "function evalMath(", where: "body", only: ["array", "object", "closure", "regex", "construct"], why: "every key press, mostly no arithmetic" },
    { file: "SearchCore.js", decl: "function searchApps(", where: "loops", only: ["array", "closure", "regex", "construct", "concat"], why: "per app and key press" },
    { file: "Desktop.qml", decl: "function layoutGrid(", where: "loops", only: ["array", "object", "closure", "regex", "concat"], why: "per grid cell" },
];

// comments out, string contents out ("" stays); offsets are not needed afterwards
const strip = (src) => src.replace(/"(?:[^"\\\n]|\\.)*"|\/\/[^\n]*|\/\*[^]*?\*\//g, (m) => (m[0] === '"' ? '""' : " "));
function block(src, open) {
    let i = open + 1;
    for (let depth = 1; depth > 0; i++) {
        assert.ok(i < src.length, "unbalanced braces");
        depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    }
    return src.slice(open + 1, i - 1);
}
function closing(src, open) {
    let i = open + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "(" ? 1 : src[i] === ")" ? -1 : 0;
    return i;
}
function loops(body) {
    const out = [];
    for (const m of body.matchAll(/\b(?:for|while)\s*\(/g)) {
        const head = closing(body, m.index + m[0].length - 1), rest = body.slice(head), brace = rest.match(/^\s*\{/);
        out.push(body.slice(m.index + m[0].length, head - 1).split(";").slice(1).join(";"));
        out.push(brace ? block(rest, brace[0].length - 1) : rest.slice(0, rest.indexOf(";") + 1));
    }
    assert.ok(out.length > 0, "no loop found");
    return out.join("\n;");
}
function allocations(src, spec) {
    const code = strip(src), at = code.indexOf(spec.decl);
    assert.ok(at >= 0, `${spec.file}: ${spec.decl} not found, update HOT`);
    const open = spec.decl.endsWith("{") ? at + spec.decl.length - 1 : code.indexOf("{", code.indexOf(")", at));
    let body = block(code, open);
    if (spec.until) {
        const end = body.indexOf(spec.until);
        assert.ok(end >= 0, `${spec.file}: ${spec.decl} no longer contains "${spec.until}", update HOT`);
        body = body.slice(0, end);
    }
    if (spec.where === "loops") body = loops(body);
    return (spec.only || ALL).filter((k) => FIND[k].test(body));
}

// the check itself: each kind is found, plain arithmetic, calls and index access are not
for (const [code, kind] of [
    ["var a = [];", "array"], ["f([1]);", "array"], ["return [x];", "array"], ["var o = { a: 1 };", "object"], ["f({ a: 1 });", "object"],
    ["function g() {}", "closure"], ["f(x => x);", "closure"], ["s.match(/a/);", "regex"], ["var d = new Date();", "construct"],
    ['k = x + "," + y;', "concat"], ['k += "x";', "concat"], ["l.push(1);", "push"],
]) assert.ok(allocations(`function t() { ${code} }`, { file: "sample", decl: "function t(", where: "body" }).includes(kind), `${kind} missed in: ${code}`);
assert.deepEqual(allocations('function t(l) { /* [] */ var a = l[0] / 2, b = a / 3; if (a) { l[1] = a + b; } while (a < 2) { a++; } return a === "" ? 0 : b; }',
    { file: "sample", decl: "function t(", where: "body" }), []);
assert.deepEqual(allocations("function t(l) { var a = []; for (var i = 0; i < 2; i++) a[i] = l[i]; }", { file: "sample", decl: "function t(", where: "loops" }), []);
assert.deepEqual(allocations("function t(l) { for (var i = 0; i < 2; i++) l[i] = [i]; }", { file: "sample", decl: "function t(", where: "loops" }), ["array"]);

const found = [];
for (const spec of HOT) {
    assert.ok(existsSync(DIR + "/" + spec.file), spec.file);
    try {
        const kinds = allocations(readFileSync(DIR + "/" + spec.file, "utf8"), spec);
        if (kinds.length > 0) found.push(`${spec.file} ${spec.decl} allocates (${kinds.join(", ")}): ${spec.why}`);
    } catch (e) { found.push(e.message); }
}
assert.deepEqual(found, [], "allocations in hot paths:\n" + found.join("\n"));
console.log(`test_hotpath_allocations.mjs: ok (${HOT.length} hot paths)`);
