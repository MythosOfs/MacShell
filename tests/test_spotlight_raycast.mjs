// Spotlight Power-Upgrade: the pure calculators, quicklinks, snippets and action dispatch in Spotlight.js,
// plus the hot-word prefixes and window-management wiring in MacBar.qml.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const SP = loadPragmaLib("MacShell/Spotlight.js", [
    "parseCalculator", "evalMath", "evalPercent", "parseDimension", "convertUnit", "unitFamily",
    "findSnippet", "parseQuicklink", "quicklinkTable", "DEFAULT_QUICKLINKS",
    "actionsFor", "resultKind", "answerBlocks"
]);

// ── calculator: plain arithmetic ──
assert.equal(SP.evalMath("24*60"), 1440);
assert.equal(SP.evalMath("(128+64)/3"), 64);
assert.equal(SP.evalMath("=2+2"), 4);
assert.equal(SP.evalMath("2 + 3 * 4"), 14, "operator precedence");
assert.equal(SP.evalMath("1/0"), null, "division by zero is not a result");
assert.equal(SP.evalMath("hello"), null);
assert.equal(SP.evalMath("5 % 2"), 1);
assert.equal(SP.evalMath("1,5*2"), 3, "decimal comma");
assert.equal(SP.evalMath("2^3"), 8, "power");
assert.equal(SP.evalMath("2^3^2"), 512, "power is right-associative");
assert.equal(SP.evalMath("(3+4)^2"), 49);
assert.equal(SP.evalMath("2**3"), 8, "** is power");
assert.equal(SP.evalMath("2*3"), 6, "single * still multiplies");
assert.equal(SP.evalMath("-2^2"), -4, "unary minus binds weaker than power");
assert.equal(SP.evalMath("(-2)^2"), 4);
assert.equal(SP.evalMath("2^-1"), 0.5);
assert.equal(SP.evalMath("sqrt(16)"), 4);
assert.equal(SP.evalMath("sqrt(-1)"), null, "NaN is not a result");
assert.equal(SP.evalMath("abs(-3)+1"), 4);
assert.equal(SP.evalMath("pi*2"), Math.PI * 2);
assert.equal(SP.evalMath("PI*2"), Math.PI * 2, "constants are case-insensitive");
assert.equal(SP.evalMath("e*1"), Math.E);
assert.equal(SP.evalMath("5!"), 120);
assert.equal(SP.evalMath("0!"), 1);
assert.equal(SP.evalMath("170!") > 7e306, true);
assert.equal(SP.evalMath("171!"), null, "factorial above 170 would be Infinity");
assert.equal(SP.evalMath("(-1)!"), null);
assert.equal(SP.evalMath("2.5!"), null);
assert.equal(SP.evalMath("1e3+1"), 1001);
assert.equal(SP.evalMath("2.5e-2*4"), 0.1);
assert.equal(SP.evalMath("2(3)"), 6, "implicit multiplication");
assert.equal(SP.evalMath("(2)(3)"), 6);
assert.equal(SP.evalMath("2pi"), Math.PI * 2);
assert.equal(SP.evalMath("1.000,5*2"), 2001, "EU thousands dot + decimal comma");
assert.equal(SP.evalMath("1.5*2"), 3, "plain decimals unchanged");
for (const [expr, decimal, want] of [
    ["1.000*2", ",", 2000], ["1.000*2", ".", 2], ["1,000*2", ".", 2000], ["1,000*2", ",", 2],
    ["1,000,000/2", ",", 500000], ["1.000.000/2", ".", 500000], ["1,000.50*2", ",", 2001], ["1.000,5*2", ".", 2001],
    ["0.125*8", ",", 1], ["0,125*8", ".", 1], ["1.5*2", ",", 3], ["1,5*2", ".", 3], ["12.3456*1", ",", 12.3456], ["1000.250*2", ",", 2000.5],
    [",5*2", ".", 1], [".5*2", ",", 1], ["1.00.000*2", ",", null], ["1,00,5*2", ".", null],
]) assert.equal(SP.evalMath(expr, decimal), want, `${expr} with decimal "${decimal}"`);
assert.equal(SP.parseCalculator("1.000*2", null, ",").detail, "= 1000*2", "the result shows how the number was read");
assert.equal(SP.parseCalculator("1.000 USD to EUR", null, ",").valueText, "920,00 EUR");
assert.equal(SP.parseCalculator("1,000.50 USD to EUR", null, ",").valueText, "920,46 EUR");
assert.ok(SP.parseCalculator("1,000 USD to EUR", null, ".").detail.startsWith("1000 USD"));
assert.equal(SP.parseCalculator("1.000 km in m", null, ",").valueText, "1000000 m");
assert.equal(SP.parseCalculator("1.000 + 10%", null, ",").valueText, "1100");
// a result typed or pasted back in is the same number: the locale's decimal separator, no lost digits
for (const [q, value] of [["9/8", 1.125], ["10,5% of 10,5", 1.1025], ["1125 m in km", 1.125]]) {
    for (const decimal of [",", "."]) {
        const copy = SP.parseCalculator(q, null, decimal).copy.split(" ")[0];
        assert.equal(copy, String(value).replace(".", decimal), q);
        assert.equal(SP.evalMath(copy + "*2", decimal), value * 2, `${q}: ${copy} read back`);
    }
}
for (const [q, want] of [["1234567*1234567", "1524155677489"], ["99999999999999*9", "899999999999991"], ["1 gib in b", "1073741824 b"], ["7÷2", "3.5"], ["1e18*10", "1e+19"]])
    assert.equal(SP.parseCalculator(q, null, ".")?.copy, want, q);
assert.equal(SP.evalMath("2^99999"), null, "Infinity is not a result");
assert.equal(SP.evalMath("9^9^9"), null);
assert.equal(SP.evalMath("(".repeat(500) + "1" + ")".repeat(500)), null, "length/depth capped");
assert.equal(SP.evalMath("-".repeat(100) + "1"), null, "unary depth capped");
assert.equal(SP.evalMath("sqrt"), null);
assert.equal(SP.evalMath("constructor(1)"), null, "no prototype lookups");
for (const word of ["ex-1", "pix-2", "ex(2)", "email", "pie", "setup", "file.txt", "e", "pi", "42"]) {
    assert.equal(SP.parseCalculator(word, null), null, `${word} is not a calculation`);
}
assert.equal(SP.evalMath("ex-1"), null, "x only multiplies between numbers");
assert.equal(SP.evalMath("3x4"), 12);
assert.equal(SP.evalMath("3 x (2)"), 6);
assert.equal(SP.evalMath("3×4"), 12);
assert.ok(Math.abs(SP.evalMath("ln(e)") - 1) < 1e-12);
assert.ok(Math.abs(SP.evalMath("sin(pi)")) < 1e-12);
assert.equal(SP.evalMath("cos(pi)"), -1);
assert.equal(SP.evalMath("pi+e"), Math.PI + Math.E);
assert.equal(SP.evalMath("pi*e"), Math.PI * Math.E);
assert.equal(SP.parseCalculator("ln(e)", null).valueText, "1");
assert.equal(SP.parseCalculator("pi+e", null).kind, "math");
assert.equal(SP.parseCalculator("2pi", null).valueText, "6.28318530718");
assert.equal(SP.parseCalculator("5!", null).valueText, "120");
assert.equal(SP.parseCalculator("2^10", null).valueText, "1024");
assert.equal(SP.parseCalculator("sqrt(16)", null).valueText, "4");

const math = SP.parseCalculator("24*60", null);
assert.equal(math.kind, "math");
assert.equal(math.valueText, "1440");
assert.equal(math.copy, "1440");
assert.ok(math.card && math.card.title === "1440");
assert.equal(SP.parseCalculator("42", null), null, "a bare number is not a calculation");

// ── percent ──
assert.equal(SP.evalPercent("15% of 240").value, 36);
assert.equal(SP.evalPercent("240 + 15%").value, 276);
assert.equal(SP.evalPercent("240 - 15%").value, 204);
assert.equal(SP.parseCalculator("15% of 240", null).valueText, "36");

// ── units ──
assert.ok(Math.abs(SP.convertUnit(45, "km", "mi") - 27.9617) < 0.001);
assert.ok(Math.abs(SP.convertUnit(100, "c", "f") - 212) < 0.0001);
assert.ok(Math.abs(SP.convertUnit(32, "f", "c") - 0) < 0.0001);
assert.equal(SP.convertUnit(1, "kg", "km"), null, "different families never convert");
assert.equal(SP.unitFamily("miles"), "len");
const miles = SP.parseCalculator("45 km in miles", null);
assert.equal(miles.kind, "unit");
assert.ok(/^27\.96/.test(miles.valueText), `got ${miles.valueText}`);
assert.equal(SP.parseCalculator("5 kg to lb", null).kind, "unit");

// ── dimensions ──
const dim = SP.parseDimension("1920x1080");
assert.equal(dim.w, 1920);
assert.equal(dim.h, 1080);
assert.ok(dim.detail.includes("16:9"), dim.detail);
assert.equal(SP.parseCalculator("1920x1080", null).kind, "dimension");
assert.equal(SP.parseDimension("1920 x"), null);

// ── base conversion ──
assert.equal(SP.parseCalculator("0xff in dec", null).valueText, "255");
assert.equal(SP.parseCalculator("0b1010 in dec", null).valueText, "10");
assert.equal(SP.parseCalculator("255 in hex", null), null, "bare decimal heuristics stay conservative");

// ── currency uses the existing parser ──
const cur = SP.parseCalculator("50 eur in usd", { USD: 1.0, EUR: 0.9 });
assert.equal(cur.kind, "currency");
assert.ok(/USD/.test(cur.valueText), cur.valueText);

// ── snippets ──
const snippets = [{ name: "Signature", text: "Best regards,\nLeon" }, { name: "Address", text: "Main St 1" }];
assert.equal(SP.findSnippet("snip sig", snippets).name, "Signature");
assert.equal(SP.findSnippet("snippet sign", snippets).name, "Signature");
assert.equal(SP.findSnippet("snip S", snippets).name, "Signature", "case-insensitive, first start match");
assert.equal(SP.findSnippet("signature", snippets), null, "needs the snip prefix");
assert.equal(SP.findSnippet("snip nothing", snippets), null);

// ── quicklinks / bangs ──
assert.equal(SP.parseQuicklink("g cats", []).name, "Google");
assert.equal(SP.parseQuicklink("g cats", []).url, "https://www.google.com/search?q=cats");
assert.equal(SP.parseQuicklink("gh", []).ready, false, "a bare key only suggests");
assert.equal(SP.parseQuicklink("gh foo/bar baz", []).name, "GitHub");
assert.ok(SP.parseQuicklink("gh foo/bar baz", []).url.includes("foo%2Fbar%20baz"));
assert.equal(SP.parseQuicklink("aw pacman", []).name, "Arch Wiki");
assert.equal(SP.parseQuicklink("zz something", []), null);
const custom = SP.parseQuicklink("g cats", [{ key: "g", name: "Kagi", url: "https://kagi.com/search?q={query}" }]);
assert.equal(custom.name, "Kagi", "a user quicklink replaces the same default key");
assert.equal(SP.quicklinkTable([{ key: "x", name: "X", url: "https://x.test/?q={query}" }]).filter((l) => l.key === "x").length, 1);
for (const key of ["g", "gh", "yt", "aw", "r"]) assert.ok(SP.DEFAULT_QUICKLINKS.some((l) => l.key === key), `default quicklink ${key}`);

// ── action panel: pure actions and the platform callbacks they call ──
function envSpy() {
    const calls = [];
    const rec = (name) => (...args) => calls.push([name, ...args]);
    return {
        calls,
        env: { copy: rec("copy"), paste: rec("paste"), openPath: rec("openPath"), revealPath: rec("revealPath"),
               openWith: rec("openWith"), trash: rec("trash"), launch: rec("launch"), launchNew: rec("launchNew"),
               copyAppPath: rec("copyAppPath"), insertClip: rec("insertClip"), copyEmoji: rec("copyEmoji") }
    };
}

assert.equal(SP.resultKind(null), "");
assert.equal(SP.resultKind({ filePath: "/tmp/a", isDir: false }), "file");
assert.equal(SP.resultKind({ filePath: "/tmp/a", isDir: true }), "dir");
assert.equal(SP.resultKind({ appEntry: { id: "x.desktop" } }), "app");
assert.equal(SP.resultKind({ clip: true }), "clip");
assert.equal(SP.resultKind({ emoji: ["😀"] }), "emoji");
assert.equal(SP.resultKind(["😀", "grinning"]), "emoji", "the emoji grid passes raw arrays");
assert.equal(SP.resultKind({ snippetText: "hi" }), "snippet");
assert.equal(SP.resultKind({ card: { title: "1" } }), "card");

{
    const { calls, env } = envSpy();
    const acts = SP.actionsFor({ filePath: "/tmp/a.txt" }, env);
    assert.deepEqual(acts.map((a) => a.id), ["open", "reveal", "copy-path", "open-with", "trash"]);
    assert.equal(acts.find((a) => a.id === "trash").destructive, true);
    acts.find((a) => a.id === "trash").run();
    acts.find((a) => a.id === "copy-path").run();
    assert.deepEqual(calls, [["trash", "/tmp/a.txt"], ["copy", "/tmp/a.txt"]]);
}

{
    const { calls, env } = envSpy();
    const e = { id: "firefox.desktop", command: ["firefox", "--new-window"] };
    const acts = SP.actionsFor({ appEntry: e }, env);
    assert.deepEqual(acts.map((a) => a.id), ["launch", "launch-new", "copy-app-path"]);
    acts.find((a) => a.id === "launch-new").run();
    acts.find((a) => a.id === "copy-app-path").run();
    assert.deepEqual(calls, [["launchNew", e], ["copyAppPath", e]]);
}

{
    const { calls, env } = envSpy();
    const acts = SP.actionsFor({ snippetText: "hello" }, env);
    assert.deepEqual(acts.map((a) => a.id), ["copy", "paste"]);
    acts.find((a) => a.id === "paste").run();
    assert.deepEqual(calls, [["paste", "hello"]]);
}

{
    const { calls, env } = envSpy();
    SP.actionsFor({ clip: true, text: "clip text" }, env).find((a) => a.id === "copy").run();
    SP.actionsFor(["😀", "grinning"], env).find((a) => a.id === "copy").run();
    assert.deepEqual(calls, [["copy", "clip text"], ["copyEmoji", "😀"]]);
}

{
    const { calls, env } = envSpy();
    const acts = SP.actionsFor({ card: { title: "90.00 EUR", subtitle: "100 USD → EUR", body: "rate" }, actionValue: "90.00 EUR" }, env);
    assert.deepEqual(acts.map((a) => a.id), ["copy-value", "copy-all"]);
    acts.find((a) => a.id === "copy-value").run();
    acts.find((a) => a.id === "copy-all").run();
    assert.deepEqual(calls, [["copy", "90.00 EUR"], ["copy", "90.00 EUR\n100 USD → EUR\nrate"]]);
}

{
    const ran = [];
    const acts = SP.actionsFor({ title: "Top", sub: "Sub", run: () => ran.push("run") }, envSpy().env);
    assert.equal(acts.map((a) => a.id).join(","), "copy-title,copy-sub,run");
    acts.find((a) => a.id === "run").run();
    assert.deepEqual(ran, ["run"]);
}

assert.deepEqual(SP.actionsFor(null, envSpy().env), []);

// ── MacBar wiring: hot-word prefixes, window actions, footer/action-panel keys ──
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f, "root.") : readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8")).join("\n");
function qmlFunction(name) {
    const start = bar.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `${name} missing`);
    let i = bar.indexOf("{", start), depth = 0;
    for (; i < bar.length; i++) {
        if (bar[i] === "{") depth++;
        else if (bar[i] === "}" && --depth === 0) break;
    }
    return bar.slice(start, i + 1);
}
const hot = new Function(`return (${qmlFunction("spHotWord")});`)();
assert.deepEqual(hot("cb invoice"), { mode: "clip", rest: "invoice" });
assert.deepEqual(hot(":emoji smile"), { mode: "emoji", rest: "smile" });
assert.deepEqual(hot(": smile"), { mode: "emoji", rest: "smile" });
assert.deepEqual(hot("apps code"), { mode: "apps", rest: "code" });
assert.equal(hot("cats"), null);

assert.ok(bar.includes("function snapWindow("), "window snap helper missing");
assert.ok(bar.includes('root.snapWindow("left")') && bar.includes('root.snapWindow("right")'), "left/right window actions missing");
assert.ok(bar.includes('root.snapWindow("max")') && bar.includes('root.snapWindow("center")'), "maximize/center window actions missing");

// monitorSize/snapWindow: a focused secondary HiDPI monitor must keep its layout origin (never snap to 0,0),
// and Centre Window must only centre, not resize the window to the full monitor first.
const wmSrc = readFileSync(new URL("../MacShell/WindowMgmt.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*/m, "");
const WM = new Function(`${wmSrc}\nreturn { usableArea };`)();
function snapHarness(fm, screens) {
    const calls = [];
    const root = { hlx: (expr) => calls.push(expr) };
    const api = new Function("WM", "Hyprland", "Quickshell", "root",
        `${qmlFunction("monitorSize")}\n${qmlFunction("snapWindow")}\nreturn { monitorSize, snapWindow };`
    )(WM, { focusedMonitor: fm }, { screens }, root);
    root.monitorSize = () => api.monitorSize();
    return { calls, api };
}
const hidpi = { x: 2560, y: 0, width: 3840, height: 2160, scale: 2, reserved: [0, 0, 0, 0] };
{
    const h = snapHarness(hidpi, []);
    assert.deepEqual(h.api.monitorSize(), { x: 2560, y: 0, width: 1920, height: 1080, monX: 2560, monY: 0, monW: 1920, monH: 1080 });
    h.api.snapWindow("right");
    assert.ok(h.calls.includes('hl.dsp.window.resize({ x = 960, y = 1080, "exact" })'), h.calls.join(" | "));
    assert.ok(h.calls.includes('hl.dsp.window.move({ x = 3520, y = 0, "exact" })'), `right half keeps the monitor origin: ${h.calls.join(" | ")}`);
    h.api.snapWindow("left");
    assert.ok(h.calls.includes('hl.dsp.window.move({ x = 2560, y = 0, "exact" })'), `left half keeps the monitor origin: ${h.calls.join(" | ")}`);
}
{
    const h = snapHarness(hidpi, []);
    h.api.snapWindow("center");
    assert.ok(h.calls.includes("hl.dsp.window.center()"));
    assert.ok(!h.calls.some((c) => c.includes("resize")), "center must not resize the window to the monitor first");
}

assert.ok(bar.includes("spOpenActions") && bar.includes("spRunAction") && bar.includes("spMoveAction"), "action panel handlers missing");
assert.ok(bar.includes("spotActionsFor") && bar.includes("Spotlight.actionsFor"), "action dispatch wiring missing");
assert.ok(!bar.includes("function calcValue(") && !bar.includes("function conversion("), "legacy calculator duplicate must be gone");

// ── Shell AI answers: prose and code blocks as plain text, also while the fence is still open ──
assert.deepEqual(SP.answerBlocks("# Titel\n- **eins**\n- `zwei`\n```sh\nls -la\n  cd ..\n```\nEnde"), [
    { code: false, text: "Titel\n• eins\n• zwei" }, { code: true, text: "ls -la\n  cd .." }, { code: false, text: "Ende" }]);
assert.deepEqual(SP.answerBlocks("Nimm:\n```py\nprint(1)"), [{ code: false, text: "Nimm:" }, { code: true, text: "print(1)" }]);
assert.deepEqual(SP.answerBlocks("2 * 3 * 4 <b>x</b>"), [{ code: false, text: "2 * 3 * 4 <b>x</b>" }]);
assert.deepEqual(SP.answerBlocks(""), []);

console.log("ok");
