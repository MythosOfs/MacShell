// Item 563 AI7-Wave 7: QML/JS client hygiene.
// Covers (a) the real-code match of the lazy WritingToolsWindow onLoaded hook, (b) exhaustive NotifAi.qml
// IPC payload caps + null safety, and (c) the module-scope closure/regex hoist in ShellAiFastPath.js,
// Spotlight.js and NotifAi.js (static guards + 100 % behaviour parity, no stateful /g//y lastIndex leaks).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

function blockOf(src, start) {
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(src.indexOf("{", start) + 1, i);
}

function fullFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    return src.slice(start, src.indexOf("{", start)) + "{" + blockOf(src, start) + "}";
}

const jsFunction = fullFunction;
const qmlFunction = fullFunction;

// QML JS function bodies run against an injected env object (same technique as the AI3/AI6 harnesses).
function makeScope(src, fnNames, env) {
    const fns = fnNames.map(n => qmlFunction(src, n)).join("\n");
    return new Function("env", `with (env) { ${fns}\n return { ${fnNames.join(", ")} }; }`)(env);
}

const pragmaLib = (rel, exports) => {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exports.join(", ")} };`)();
};

const wt = read("MacShell/WritingTools.qml");
const notifQml = read("MacShell/NotifAi.qml");
const notifJs = read("MacShell/NotifAi.js");
const fastPathSrc = read("MacShell/ShellAiFastPath.js");
const spotlightSrc = read("MacShell/Spotlight.js");

// ── 0. AI3 follow-up: the typed cast on onLoaded is real code; only the comment workaround is gone ──
{
    const noComments = wt.replace(/\/\/[^\n]*/g, "");
    assert.match(noComments, /^\s*onLoaded:\s*root\.attachWindow\(item\)[\s\S]*function attachWindow\(win\)\s*\{\s*win\.wt\s*=\s*root;/m,
        "onLoaded must hand the window `wt = root` through the untyped attachWindow helper");
    assert.doesNotMatch(noComments, /\bas\s+WritingToolsWindow\b/,
        "an `as WritingToolsWindow` cast would compile the window file at shell startup");
    assert.doesNotMatch(noComments, /equivalent\s+to:\s*onLoaded/,
        "the qmllint workaround comment must be gone from WritingTools.qml");
}

// ── 0b. NotifAi.qml structural integrity: QML braces balance and the root Item is closed ──
{
    // Strip // comments and string literals so braces inside them do not confuse the depth counter.
    let depth = 0, inStr = null;
    for (let i = 0; i < notifQml.length; i++) {
        const ch = notifQml[i];
        if (inStr) {
            if (ch === "\\") { i++; continue; }
            if (ch === inStr) inStr = null;
            continue;
        }
        if (ch === '"' || ch === "'" || ch === "`") { inStr = ch; continue; }
        if (ch === "/" && notifQml[i + 1] === "/") {
            i = notifQml.indexOf("\n", i);
            if (i < 0) break;
            continue;
        }
        if (ch === "{") depth++;
        else if (ch === "}") depth--;
        assert.ok(depth >= 0, `NotifAi.qml has a stray closing brace at offset ${i}`);
    }
    assert.equal(depth, 0, "NotifAi.qml must have balanced braces (root Item closed)");
    assert.equal(notifQml.trimEnd().slice(-1), "}", "NotifAi.qml must end with the root Item's closing brace");
}

// ── 1. NotifAi.qml: every IPC payload is clamped, missing records never throw ──
{
    const sent = [];
    const env = {
        maxSummaryItems: 12,
        maxTriageSummaryChars: 300,
        maxTriageBodyChars: 600,
        maxAppChars: 80,
        maxLangChars: 8,
        request(op, payload, cb) { sent.push({ op, payload, cb }); return sent.length; },
    };
    const { summarize, triage, replies } = makeScope(notifQml, ["summarize", "triage", "replies"], env);

    const HUGE = 10 * 1024;
    const big = ch => ch.repeat(HUGE);

    // 12 items x 10 KB each: count stays at 12, strings are clamped to the triage caps.
    const items = Array.from({ length: 12 }, () => ({ summary: big("S"), body: big("B") }));
    assert.doesNotThrow(() => summarize({ app: big("A"), items }, "de", () => {}));
    const sum = sent[sent.length - 1];
    assert.equal(sum.op, "summary");
    assert.equal(sum.payload.items.length, 12, "summarize must keep at most 12 items");
    assert.equal(sum.payload.app.length, 80, "summarize app must clamp to 80 chars");
    for (const it of sum.payload.items) {
        assert.equal(it.summary.length, 300, "summarize summary must clamp to 300 chars");
        assert.equal(it.body.length, 600, "summarize body must clamp to 600 chars");
    }
    assert.ok(sum.payload.lang.length <= 8, "summarize lang must clamp to 8 chars");

    // A 10 KB replies payload (and a 10 KB lang) is clamped deterministically, not forwarded.
    assert.doesNotThrow(() => replies({ app: big("A"), summary: big("S"), body: big("B") }, big("x"), () => {}));
    const rep = sent[sent.length - 1];
    assert.equal(rep.op, "replies");
    assert.equal(rep.payload.app.length, 80);
    assert.equal(rep.payload.summary.length, 300);
    assert.equal(rep.payload.body.length, 600);
    assert.equal(rep.payload.lang.length, 8);

    // Short payloads stay byte-identical (no accidental trimming / re-encoding).
    summarize({ app: "Chat", items: [{ summary: "sum", body: "body" }] }, "", () => {});
    assert.deepEqual(sent[sent.length - 1].payload,
        { app: "Chat", items: [{ summary: "sum", body: "body" }], lang: "" });

    // null / undefined / malformed records: capped to empty payloads, never a TypeError.
    const malformedTargets = [null, undefined, {}, { items: null }, { items: "nope" }, { items: [] }];
    for (const t of malformedTargets) {
        assert.doesNotThrow(() => summarize(t, undefined, () => {}), `summarize(${String(t)}) must not throw`);
        const p = sent[sent.length - 1].payload;
        assert.deepEqual(p, { app: "", items: [], lang: "" });
    }

    // Null / undefined entries inside an item list are replaced by empty strings.
    assert.doesNotThrow(() => summarize({ app: null, items: [null, undefined, {}] }, null, () => {}));
    const mixed = sent[sent.length - 1].payload;
    assert.equal(mixed.app, "");
    assert.deepEqual(mixed.items, [
        { summary: "", body: "" }, { summary: "", body: "" }, { summary: "", body: "" },
    ]);

    for (const fn of ["triage", "replies"]) {
        const scope = makeScope(notifQml, [fn], env);
        for (const rec of [null, undefined, {}, { app: null, summary: null, body: null }]) {
            assert.doesNotThrow(() => scope[fn](rec, "de", () => {}), `${fn}(${String(rec)}) must not throw`);
            const p = sent[sent.length - 1].payload;
            assert.equal(p.app, "");
            assert.equal(p.summary, "");
            assert.equal(p.body, "");
        }
    }

    // A missing cap property falls back to the fixed 80/8 budget on the sent payload instead of sending
    // unbounded strings (the typeof guard must stay functional).
    const bare = { maxSummaryItems: 12, maxTriageSummaryChars: 300, maxTriageBodyChars: 600, request(op, payload) { sent.push({ op, payload }); return 1; } };
    const bareScope = makeScope(notifQml, ["summarize", "replies"], bare);
    assert.doesNotThrow(() => bareScope.summarize({ app: big("A"), items: [] }, big("l"), () => {}));
    const bareSummary = sent[sent.length - 1].payload;
    assert.equal(bareSummary.app.length, 80, "summarize must fall back to 80 app chars");
    assert.equal(bareSummary.lang.length, 8, "summarize must fall back to 8 lang chars");
    assert.doesNotThrow(() => bareScope.replies({ app: big("A"), summary: big("S"), body: big("B") }, big("l"), () => {}));
    const bareReplies = sent[sent.length - 1].payload;
    assert.equal(bareReplies.app.length, 80, "replies must fall back to 80 app chars");
    assert.equal(bareReplies.summary.length, 300);
    assert.equal(bareReplies.body.length, 600);
    assert.equal(bareReplies.lang.length, 8, "replies must fall back to 8 lang chars");
}

// ── 2. Static guards: no hot-path regex left inside the parsers ──
const moduleRegexes = src => src.split("\n")
    .map(line => /^var (\w+) = (\/.*\/[gimsuy]*);\s*$/.exec(line))
    .filter(Boolean)
    .map(m => ({ name: m[1], literal: m[2], flags: (/\/([gimsuy]*)$/.exec(m[2]) || [, ""])[1] }));

{
    // ShellAiFastPath.parse(): zero nested function declarations, zero inline regex literals.
    const parseBody = blockOf(fastPathSrc, fastPathSrc.indexOf("function parse(q)"));
    const parseNoComments = parseBody.replace(/\/\/[^\n]*/g, "");
    assert.doesNotMatch(parseNoComments, /\bfunction\s+\w+\s*\(/,
        "parse() must not declare nested functions (closure hoist)");
    assert.doesNotMatch(parseNoComments, /\/[^\/*\n][^/\n]*\//,
        "parse() must not contain inline regex literals (all hoisted to module scope)");
    for (const name of ["cleanSlot", "stripAppWord", "validSlot"]) {
        assert.match(fastPathSrc, new RegExp(`^function ${name}\\(`, "m"), `${name} must be module-scoped`);
    }
    assert.match(fastPathSrc, /^var SLOT_QUOTE_LEAD = \//m);
    assert.match(fastPathSrc, /^var APP_WORD_SUFFIX = \//m);
    assert.match(fastPathSrc, /^var TIMER_CMD_RE = \//m);
    assert.match(fastPathSrc, /^var FOCUS_RE_10 = \//m);

    // The hot functions of Spotlight.js / NotifAi.js carry no inline regex literals either.
    for (const [src, fns] of [
        [spotlightSrc, ["parseCalculator", "parseQuickAction", "parseCurrencyQuery", "parseQuicklink", "parseDurationMs"]],
        [notifJs, ["detectLang", "chips"]],
    ]) {
        for (const fn of fns) {
            const body = jsFunction(src, fn).replace(/\/\/[^\n]*/g, "");
            assert.doesNotMatch(body, /\/[^\/*\n][^/\n]*\//, `${fn}() must not contain inline regex literals`);
        }
    }

    // No stateful /g or /y module-scope regex may be used with .exec()/.test() without a lastIndex reset.
    for (const [label, src] of [["ShellAiFastPath.js", fastPathSrc], ["Spotlight.js", spotlightSrc], ["NotifAi.js", notifJs]]) {
        const regs = moduleRegexes(src);
        assert.ok(regs.length >= 6, `${label} must keep its hot-path regexes module-scoped (found ${regs.length})`);
        for (const re of regs) {
            assert.ok(!re.flags.includes("y"), `${label}: ${re.name} must not use a sticky /y regex`);
            if (!re.flags.includes("g")) continue;
            const used = new RegExp(`\\b${re.name}\\.(?:exec|test)\\(`).test(src);
            if (used) {
                assert.match(src, new RegExp(`\\b${re.name}\\.lastIndex\\s*=\\s*0`),
                    `${label}: ${re.name} is /g and used with exec/test, so it must reset lastIndex`);
            }
        }
    }
}

// ── 3. Behaviour parity: ShellAiFastPath.parse() ──
{
    const { parse } = pragmaLib("MacShell/ShellAiFastPath.js", ["parse"]);
    const cases = [
        ["Lautstärke auf 40%", { tool: "set_volume", args: { percent: 40 } }],
        ["set volume to 85%", { tool: "set_volume", args: { percent: 85 } }],
        ["Mach lauter", { tool: "adjust_volume", args: { delta: 10 } }],
        ["volume down", { tool: "adjust_volume", args: { delta: -10 } }],
        ["stumm", { tool: "set_mute", args: { muted: true } }],
        ["unmute", { tool: "set_mute", args: { muted: false } }],
        ["Helligkeit auf 70%", { tool: "set_brightness", args: { percent: 70 } }],
        ["dunkler", { tool: "adjust_brightness", args: { delta: -10 } }],
        ["dark mode", { tool: "set_appearance", args: { mode: "dark" } }],
        ["dark mode aus", { tool: "set_appearance", args: { mode: "light" } }],
        ["DND an", { tool: "set_dnd", args: { on: true } }],
        ["Bluetooth an", { tool: "set_bluetooth", args: { on: true } }],
        ["WLAN aus", { tool: "set_wifi", args: { on: false } }],
        ["Timer 5 min", { tool: "start_timer", args: { minutes: 5 } }],
        ["5 minuten timer für tee", { tool: "start_timer", args: { minutes: 5, label: "tee" } }],
        ["timer 1 stunde und 30 minuten", { tool: "start_timer", args: { minutes: 90 } }],
        ["öffne Firefox", { tool: "open_app", args: { name: "Firefox" } }],
        ["fokussiere Terminal", { tool: "focus_window", args: { query: "Terminal" } }],
        ["bring firefox to the front", { tool: "focus_window", args: { query: "firefox" } }],
        ["Was ist Dark Mode?", null],
        ["Mach das Licht an", null],
        ["Lautstärke auf 40? und dann Musik", null],
    ];
    for (const [input, expected] of cases) {
        for (let r = 0; r < 3; r++) {
            assert.deepEqual(parse(input), expected, `parse(${JSON.stringify(input)}) run ${r}`);
        }
    }
}

// ── 4. Behaviour parity: Spotlight.js calculators / quick actions / quicklinks ──
{
    const SP = pragmaLib("MacShell/Spotlight.js", [
        "parseCalculator", "parseQuickAction", "parseCurrencyQuery", "parseQuicklink", "parseDurationMs", "evalMath",
    ]);
    const eq = (label, actual, expected) => {
        for (let r = 0; r < 3; r++) assert.deepEqual(actual(), expected, `${label} run ${r}`);
    };

    eq("evalMath 24*60", () => SP.evalMath("24*60"), 1440);
    eq("evalMath 1,5*2", () => SP.evalMath("1,5*2"), 3);
    eq("evalMath 2x3x4", () => SP.evalMath("2x3x4"), 24);

    eq("calc math", () => SP.parseCalculator("24*60", null).valueText, "1440");
    eq("calc unit", () => SP.parseCalculator("45 km in mi", null).valueText, "27.961704 mi");
    eq("calc percent", () => SP.parseCalculator("15% of 240", null).valueText, "36");
    eq("calc dimension", () => SP.parseCalculator("1920x1080", null).valueText, "1920 × 1080");
    eq("calc currency", () => SP.parseCalculator("100 usd to eur", null).valueText, "92.00 EUR");
    eq("calc plain number", () => SP.parseCalculator("42", null), null);

    eq("currency", () => SP.parseCurrencyQuery("50€ in $", null).formatted, "54.35 USD");
    eq("currency not a query", () => SP.parseCurrencyQuery("hello", null), null);

    eq("quickAction timer", () => SP.parseQuickAction("t 5m Tea"),
        { kind: "timer", ms: 300000, label: "Tea" });
    eq("quickAction note", () => SP.parseQuickAction("note buy milk"),
        { kind: "note", text: "buy milk" });
    eq("quickAction remind", () => SP.parseQuickAction("remind 10:00"),
        { kind: "remind", text: "10:00" });
    eq("quickAction focus", () => SP.parseQuickAction("focus"),
        { kind: "focus", target: "" });
    eq("quickAction define", () => SP.parseQuickAction("define serendipity"),
        { kind: "define", word: "serendipity" });
    eq("quickAction unknown", () => SP.parseQuickAction("kit"), null);

    // Repeated /g-regex calls must not leak lastIndex (this loop caught nothing if parses stay identical).
    for (let r = 0; r < 5; r++) {
        assert.equal(SP.parseDurationMs("1h 30m"), 5400000, `parseDurationMs run ${r}`);
        assert.equal(SP.parseDurationMs("1h 30m"), 5400000, `parseDurationMs immediate re-run ${r}`);
    }

    eq("quicklink query", () => SP.parseQuicklink("g cats", []).url,
        "https://www.google.com/search?q=cats");
    eq("quicklink bare", () => SP.parseQuicklink("g", []),
        { key: "g", name: "Google", query: "", url: "", ready: false });
    eq("quicklink unknown", () => SP.parseQuicklink("zz cats", []), null);
}

// ── 5. Behaviour parity: NotifAi.js detectLang / chips ──
{
    const NA = pragmaLib("MacShell/NotifAi.js", ["detectLang", "chips"]);
    const eq = (label, actual, expected) => {
        for (let r = 0; r < 3; r++) assert.deepEqual(actual(), expected, `${label} run ${r}`);
    };

    eq("detectLang umlaut", () => NA.detectLang("Grüße"), "de");
    eq("detectLang de words", () => NA.detectLang("bitte neue nachricht"), "de");
    eq("detectLang en words", () => NA.detectLang("the new message please"), "en");
    eq("detectLang neutral", () => NA.detectLang("abc 123"), "");
    eq("detectLang empty", () => NA.detectLang(null), "");

    eq("chips", () => NA.chips(['"Yes"', " Yes ", "Sure!", "sure!"]), ["Yes", "Sure!"]);
    eq("chips cap", () => NA.chips(["a", "b", "c", "d"], 2), ["a", "b"]);
    eq("chips empty", () => NA.chips(null), []);
    const longChip = "word ".repeat(40);
    assert.equal(NA.chips([longChip])[0].endsWith("…"), true, "over-long chip is shortened with an ellipsis");
    assert.ok(NA.chips([longChip])[0].length <= 90);
}

console.log("test_ai7_wave7_qml_clients: ok");
