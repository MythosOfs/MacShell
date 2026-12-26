// WritingTools.js typed-array bit-parallel diff (parity + speed) and ScreenshotSearch.qml isolated
// python (-I) plus no keystroke flicker on query changes.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const lib = (rel, names) => {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${names.join(", ")} };`)();
};

const WT = lib("MacShell/WritingTools.js", ["tokens", "diff", "diffHtml"]);

// ── reference: plain full LCS table + greedy traceback, the pre-bit-parallel semantics ──
function push(out, kind, text) {
    const last = out.length ? out[out.length - 1] : null;
    if (last && last.kind === kind) last.text += text;
    else out.push({ kind, text });
}
function coarseRef(x, y) {
    let pre = 0;
    while (pre < x.length && pre < y.length && x[pre] === y[pre]) pre++;
    let sx = x.length, sy = y.length;
    while (sx > pre && sy > pre && x[sx - 1] === y[sy - 1]) { sx--; sy--; }
    const out = [];
    for (let i = 0; i < pre; i++) push(out, "same", x[i]);
    for (let j = pre; j < sx; j++) push(out, "del", x[j]);
    for (let k = pre; k < sy; k++) push(out, "add", y[k]);
    for (let t = sx; t < x.length; t++) push(out, "same", x[t]);
    return out;
}
function refDiff(a, b) {
    const x = WT.tokens(a), y = WT.tokens(b);
    if (x.length + y.length > 1400) return coarseRef(x, y);
    const n = x.length, m = y.length, dp = new Map();
    const score = (r, c) => dp.get(r * (m + 1) + c) || 0;
    for (let r = n - 1; r >= 0; r--) for (let c = m - 1; c >= 0; c--) {
        dp.set(r * (m + 1) + c, x[r] === y[c] ? score(r + 1, c + 1) + 1 : Math.max(score(r + 1, c), score(r, c + 1)));
    }
    const out = [];
    let p = 0, q = 0;
    while (p < n && q < m) {
        if (x[p] === y[q]) { push(out, "same", x[p]); p++; q++; }
        else if (score(p + 1, q) >= score(p, q + 1)) { push(out, "del", x[p]); p++; }
        else { push(out, "add", y[q]); q++; }
    }
    while (p < n) { push(out, "del", x[p]); p++; }
    while (q < m) { push(out, "add", y[q]); q++; }
    return out;
}
function htmlTextRef(s) {
    const raw = String(s);
    const esc = raw.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\r\n?/g, "\n");
    return esc
        .replace(/\t/g, "&nbsp;&nbsp;&nbsp;&nbsp;")
        .replace(/ {2,}/g, (m) => "&nbsp;".repeat(m.length))
        .replace(/\n /g, "<br/>&nbsp;")
        .replace(/\n/g, "<br/>");
}
function refHtml(a, b) {
    let html = "";
    for (const part of refDiff(a, b)) {
        const body = htmlTextRef(part.text);
        if (part.kind === "del") html += '<span style="color:#FF6B6B; text-decoration:line-through;">' + body + "</span>";
        else if (part.kind === "add") html += '<span style="color:#30D158;">' + body + "</span>";
        else html += body;
    }
    return html;
}

// ── 1. the Qt6 QML library directive stays on line 1 and the DP uses packed typed arrays ──
{
    const src = read("MacShell/WritingTools.js");
    assert.equal(src.split("\n")[0].trim(), ".pragma library", ".pragma library must stay line 1 of a QML JS library");
    assert.match(src, /new Uint32Array\(/, "match masks / DP rows are packed Uint32 words");
    assert.match(src, /new Uint32Array\(\(n1 \+ 1\) \* W\)/, "one flat (n+1)*W DP row table");
}

// ── 2. bit-identical parity with the reference LCS traceback ──
{
    const corpus = [
        ["", ""],
        ["", "only additions here"],
        ["only deletions here", ""],
        ["identical text stays identical", "identical text stays identical"],
        ["   ", "   "],
        ["start edit: alpha beta gamma", "START edit: alpha beta gamma"],
        ["middle edit: alpha beta gamma delta", "middle edit: alpha CHANGED gamma delta"],
        ["end edit: alpha beta gamma", "end edit: alpha beta gamma END"],
        ["completely different one two three", "totally unrelated xyz 012345"],
        // common prefix AND suffix around a changed middle
        ["the quick brown fox jumps over the lazy dog", "the quick red fox jumps over the lazy dog"],
        ["alpha beta gamma delta epsilon", "alpha BETA gamma DELTA epsilon"],
        ["same head same tail same", "same HEAD same tail same"],
        // a trimmed suffix token that also occurs in the middle: the fallback must reproduce the order
        ["a a", "a"],
        ["babbab ababbaa b ", "b "],
        ["a b", "b a b"],
        ["aaaaa a aaaaa aaaa ", "aa aaaaaa "],
        ["  abab  abaabb baab aaba", "a a b ab"],
        ["x x y x", "y x"],
        // streaming edits (append / prepend / growing sentence)
        ["stream one two", "stream one two three four"],
        ["prefix stream one two", "stream one two"],
        ["tokens arrive one by one", "tokens arrive one by one and then some more"],
        // 1-word edits at every position of a longer line
        ...Array.from({ length: 5 }, (_, i) => {
            const words = "zero one two three four five six seven eight nine".split(" ");
            return [words.join(" "), words.map((w, j) => (j === i * 2 ? "changed" : w)).join(" ")];
        }),
        ["repeat a a a a b b b c", "repeat a a b b b b c c"],
        ["unicode: café über naïve — 日本語 中文 한국어 🚀", "unicode: caffè über naive — 日本語 日本 한국어 🚀!"],
        ["emoji 👨‍👩‍👧 mixed ½ ⅓ text", "emoji 👨‍👩‍👧 mixed ½ text"],
        ["html <script>alert(\"x\")</script> & <b>bold</b>", "html <script>alert('y')</script> & <i>bold</i>"],
        ["\n\n  leading and trailing  spaced  \n next", "x\n\n  leading and trailing  spaced  \n next"],
        ["line1\nline2\n  indented\tTabbed", "line1\nline2 changed\n  indented\tTabbed"],
        [Array.from({ length: 40 }, (_, i) => `word${i}`).join(" "),
         Array.from({ length: 40 }, (_, i) => (i % 4 === 0 ? `hen${i}` : `word${i}`)).join(" ")],
        // around the >1400 token coarse threshold (1400 stays in the DP, 1404 takes coarse())
        ["a ".repeat(350), "a ".repeat(350)],
        ["a ".repeat(350), "a ".repeat(349) + "b "],
        ["a ".repeat(351), "a ".repeat(351)],
        ["a ".repeat(351), "b " + "a ".repeat(350)],
        [Array.from({ length: 900 }, (_, i) => `w${i}`).join(" "),
         Array.from({ length: 900 }, (_, i) => (i === 5 || i === 700 ? `X${i}` : `w${i}`)).join(" ")],
        // unique vocab, no common prefix/suffix
        [Array.from({ length: 60 }, (_, i) => `uq${i}`).join(" "),
         Array.from({ length: 60 }, (_, i) => (i % 2 ? `uq${i}` : `zz${i}`)).join(" ")],
    ];
    for (const [a, b] of corpus) {
        assert.deepEqual(WT.diff(a, b), refDiff(a, b),
            `diff parity (${JSON.stringify(a.slice(0, 32))} -> ${JSON.stringify(b.slice(0, 32))})`);
        assert.equal(WT.diffHtml(a, b), refHtml(a, b),
            `diffHtml parity (${JSON.stringify(a.slice(0, 32))} -> ${JSON.stringify(b.slice(0, 32))})`);
    }

    // deterministic randomized parity over small alphabets (repeated tokens are the hard case)
    let seed = 12345;
    const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const alphabets = [["a"], ["a", "b"], ["a", "b", " "], ["x", "y", "z", " "], ["café", "über", "日", " ", "—"]];
    for (let it = 0; it < 3000; it++) {
        const alpha = alphabets[it % alphabets.length];
        const gen = () => {
            const len = Math.floor(rnd() * 18);
            let s = "";
            for (let i = 0; i < len; i++) s += alpha[Math.floor(rnd() * alpha.length)];
            return s;
        };
        const a = gen(), b = gen();
        assert.deepEqual(WT.diff(a, b), refDiff(a, b), `random diff parity (#${it}: ${JSON.stringify(a)} -> ${JSON.stringify(b)})`);
    }

    // HTML escaping / whitespace preservation survives the rewrite
    assert.ok(WT.diffHtml("a < b", "a < c").includes("a &lt;"), "HTML escaping still happens");
    assert.ok(WT.diffHtml("line\n  indented\ttext", "line\n  indented\ttext").includes("&nbsp;&nbsp;"), "double spaces stay &nbsp;");
    assert.ok(WT.diffHtml("line\n  indented\ttext", "line\n  indented\ttext").includes("<br/>"), "newlines stay <br/>");
    assert.equal(WT.diffHtml("a b", "a b"), "a b", "single word spaces stay plain");
    assert.match(WT.diffHtml("a", "b"), /FF6B6B[\s\S]*30D158/);
}

// ── 3. speed: the previous per-row-array bit-parallel diff stays the baseline ──
{
    // previous implementation (rows as fresh JS arrays, two W-word popcount scans per traceback step)
    function legacyDiff(a, b) {
        const x = WT.tokens(a), y = WT.tokens(b);
        if (x.length + y.length > 1400) return coarseRef(x, y);
        const n = x.length, m = y.length;
        const out = [];
        if (n === 0) { for (let q0 = 0; q0 < m; q0++) push(out, "add", y[q0]); return out; }
        if (m === 0) { for (let p0 = 0; p0 < n; p0++) push(out, "del", x[p0]); return out; }
        const ids = new Map();
        let nextId = 1;
        const xv = [], yv = [];
        for (let xi = 0; xi < n; xi++) {
            const t = x[xi];
            let id = ids.get(t);
            if (id === undefined) { id = nextId++; ids.set(t, id); }
            xv.push(id);
        }
        for (let yi = 0; yi < m; yi++) {
            const t = y[yi];
            let id = ids.get(t);
            if (id === undefined) { id = nextId++; ids.set(t, id); }
            yv.push(id);
        }
        const W = (m + 31) >>> 5;
        const posBy = new Map();
        for (let j = 0; j < m; j++) {
            const pos = m - 1 - j, mid = yv[j];
            let plist = posBy.get(mid);
            if (!plist) { plist = []; posBy.set(mid, plist); }
            plist.push(pos);
        }
        const matches = new Map();
        posBy.forEach((plist, idm) => {
            const words = [];
            for (let wi = 0; wi < W; wi++) {
                let v = 0;
                for (let p = 0; p < plist.length; p++) {
                    const q = plist[p];
                    if ((q >>> 5) === wi) v |= 1 << (q & 31);
                }
                words.push(v >>> 0);
            }
            matches.set(idm, words);
        });
        let S = [];
        for (let z = 0; z < W; z++) S.push(0);
        const rows = [];
        for (let r = n - 1; r >= 0; r--) {
            const mbits = matches.get(xv[r]);
            if (mbits) {
                const YB = [];
                let carry = 1;
                for (let w = 0; w < W; w++) {
                    const sw = S[w];
                    YB.push(((sw << 1) | carry) >>> 0);
                    carry = sw >>> 31;
                }
                const XB = [], D = [];
                let borrow = 0;
                for (let w = 0; w < W; w++) {
                    const xb = (S[w] | mbits[w]) >>> 0;
                    XB.push(xb);
                    const d = xb - YB[w] - borrow;
                    borrow = d < 0 ? 1 : 0;
                    D.push(d >>> 0);
                }
                const NS = [];
                for (let w = 0; w < W; w++) NS.push((XB[w] & ~D[w]) >>> 0);
                S = NS;
            }
            rows.push(S);
        }
        function popcount(v) {
            v = v >>> 0;
            v = v - ((v >>> 1) & 0x55555555);
            v = (v & 0x33333333) + ((v >>> 2) & 0x33333333);
            return (((v + (v >>> 4)) & 0x0F0F0F0F) * 0x01010101) >>> 24;
        }
        function lcs(r0, c0) {
            if (r0 >= n || c0 >= m) return 0;
            const count = m - c0, full = count >>> 5, rem = count & 31;
            const row = rows[n - 1 - r0];
            let total = 0;
            for (let w = 0; w < full; w++) total += popcount(row[w]);
            if (rem) total += popcount(row[full] & ((1 << rem) - 1));
            return total;
        }
        let p = 0, q = 0;
        while (p < n && q < m) {
            if (xv[p] === yv[q]) { push(out, "same", x[p]); p++; q++; }
            else if (lcs(p + 1, q) >= lcs(p, q + 1)) { push(out, "del", x[p]); p++; }
            else { push(out, "add", y[q]); q++; }
        }
        while (p < n) { push(out, "del", x[p]); p++; }
        while (q < m) { push(out, "add", y[q]); q++; }
        return out;
    }

    const WORDS = ("files firefox terminal settings music photos code editor mail calendar notes preview system monitor disk "
        + "network bluetooth display sound keyboard mouse printer archive image video player browser chat discord steam game "
        + "office writer calc draw wallpaper weather clock maps translate camera screenshot recorder backup update store").split(" ");
    let seed = 42;
    const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const words = Array.from({ length: 340 }, () => WORDS[Math.floor(rnd() * WORDS.length)]);
    const base = words.join(" ");
    const oneWordEdit = words.map((w, i) => (i === 170 ? "changed" : w)).join(" ");
    const streaming = base + " and the answer keeps streaming in";
    const uniq = Array.from({ length: 340 }, (_, i) => `uq${i}`);
    const uniqBase = uniq.join(" ");
    const uniqWorst = uniq.map((w, i) => (i % 2 ? w : `zz${i}`)).join(" ");

    function median(fn, iters, runs = 7) {
        for (let i = 0; i < Math.min(iters, 60); i++) fn();
        const samples = [];
        for (let r = 0; r < runs; r++) {
            const t0 = process.hrtime.bigint();
            for (let i = 0; i < iters; i++) fn();
            samples.push(Number(process.hrtime.bigint() - t0) / 1e6 / iters);
        }
        samples.sort((a, b) => a - b);
        return samples[runs >> 1];
    }
    const quiet = process.env.MACSHELL_QUIET_BENCH === "1";
    const cases = [
        ["340w 1-word edit", base, oneWordEdit, quiet ? 4.9 : 3.0],
        ["340w streaming", base, streaming, quiet ? 4.9 : 3.0],
        ["340w unique vocab", uniqBase, uniqWorst, quiet ? 1.8 : 1.4],
    ];
    for (const [name, a, b, target] of cases) {
        const AS = 240;
        const before = median(() => legacyDiff(a, b), AS);
        const after = median(() => WT.diff(a, b), AS);
        const speedup = before / after;
        if (STRICT_TIMING) {
            assert.ok(speedup >= target,
                `${name}: expected >= ${target}x faster than the per-row-array diff, got ${speedup.toFixed(2)}x `
                + `(${before.toFixed(4)} ms -> ${after.toFixed(4)} ms)`);
        }
    }
}

// ── 4. ScreenshotSearch: both python children run isolated (-S -I -B) ──
{
    const shot = read("MacShell/ScreenshotSearch.qml");
    assert.match(shot, /id:\s*indexer[\s\S]*?command:\s*\["python3",\s*"-S",\s*"-I",\s*"-B",\s*root\.checkScript,/,
        "indexer gate process runs with -S -I -B");
    assert.match(shot, /id:\s*lookup[\s\S]*?command:\s*\["python3",\s*"-S",\s*"-I",\s*"-B",\s*root\.script,\s*"client"\]/,
        "lookup client process runs with -S -I -B");
    assert.equal((shot.match(/"-I"/g) || []).length, 2, "exactly the two python invocations carry -I");
}

// ── 5. ScreenshotSearch: a keystroke no longer blanks the visible hits ──
{
    const shot = read("MacShell/ScreenshotSearch.qml");
    const start = shot.indexOf("onRequestChanged:");
    assert.ok(start >= 0, "onRequestChanged missing");
    let i = shot.indexOf("{", start), depth = 0;
    for (; i < shot.length; i++) {
        if (shot[i] === "{") depth++;
        else if (shot[i] === "}" && --depth === 0) break;
    }
    const body = shot.slice(shot.indexOf("{", start) + 1, i);
    assert.match(body, /if \(request === ""\)\s*\{[\s\S]*?hits = \[\]/,
        "hits are only cleared when the request becomes empty");
    assert.doesNotMatch(body.slice(0, body.indexOf('request === ""')), /hits = \[\]/,
        "a non-empty query keeps the previous hits visible until the new result arrives");

    const handler = new Function("s", "debounce", "clientIdleTimer", "lookup", "refresh",
        `return function () { ${body.replace(/\b(hits|failed|failedFor|pending|enabled|request)\b/g, "s.$1")} };`);

    const mkRoot = (over) => ({
        enabled: true, request: "", pending: false, hits: [], failed: false, failedFor: "",
        ...over,
    });
    const counters = () => ({ stops: 0, restarts: 0, refreshes: 0 });
    const deps = (useRunning = true) => {
        const c = counters();
        return {
            c,
            debounce: { stop() { c.stops++; }, restart() {} },
            clientIdleTimer: { stop() { c.stops++; }, restart() { c.restarts++; } },
            lookup: { running: useRunning },
            refresh: () => { c.refreshes++; },
        };
    };

    // typing another character keeps the old hits while the new query is pending
    {
        const d = deps();
        const hits = [{ path: "/old.png" }];
        const s = mkRoot({ request: "quartz 42", hits, failed: true, failedFor: "quartz 4" });
        handler(s, d.debounce, d.clientIdleTimer, d.lookup, d.refresh)();
        assert.equal(s.hits, hits, "existing hits survive a non-empty query change");
        assert.equal(s.pending, true, "the panel shows pending instead of an empty list");
        assert.equal(s.failed, false);
        assert.equal(s.failedFor, "");
        assert.equal(d.c.refreshes, 1, "the debounced lookup is re-armed");
    }
    // clearing the query really does clear the list
    {
        const d = deps();
        const s = mkRoot({ request: "", hits: [{ path: "/old.png" }], pending: true });
        handler(s, d.debounce, d.clientIdleTimer, d.lookup, d.refresh)();
        assert.deepEqual(s.hits, [], "an empty query drops the hits");
        assert.equal(s.pending, false);
        assert.equal(d.c.stops, 1, "the debounce timer is stopped");
        assert.equal(d.c.restarts, 1, "an idle running client is parked");
    }
}

console.log("test_ai11_wave5_ai_qml_ux: ok");
