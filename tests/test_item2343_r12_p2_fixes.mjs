// Item 2343 (R12 P2): Bluetooth-off requires a real backend, and FastPath clamps volume/brightness percentages.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const barSrc = read("MacShell/MacBar.qml");
const fastSrc = read("MacShell/ShellAiFastPath.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { parse } = new Function(`${fastSrc}\nreturn { parse };`)();

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}
function bind(scope, src, names) {
    for (const n of names) scope[n] = new Function("scope", `with (scope) { return (${qmlFunction(src, n)}); }`)(scope);
    return scope;
}
const listModel = () => ({ rows: [], get count() { return this.rows.length; }, get(i) { return this.rows[i]; }, append(r) { this.rows.push({ ...r }); },
    set(i, r) { Object.assign(this.rows[i], r); }, setProperty(i, k, v) { this.rows[i][k] = v; }, remove(i) { this.rows.splice(i, 1); }, clear() { this.rows = []; } });

function makeSpot(overrides = {}) {
    const chat = listModel(), toggles = [];
    const bar = Object.assign({
        btActual: false, btOn: false,
        toggleBt: (want, cb) => toggles.push(["bt", want, cb]),
    }, overrides);
    const s = {
        bar, toggles, chat, askQ: "", ran: [], feedback: "", reControlChars: /[\x00-\x1f\x7f]/g, I18n: { tr: x => x },
    };
    s.sc = s;
    return bind(s, spot, ["runAction", "finishRadioToggle"]);
}

// 1) FastPath clamping
assert.deepEqual(parse("helligkeit 0"), { tool: "set_brightness", args: { percent: 1 } });
assert.deepEqual(parse("helligkeit 150"), { tool: "set_brightness", args: { percent: 100 } });
assert.deepEqual(parse("helligkeit 100"), { tool: "set_brightness", args: { percent: 100 } });
assert.deepEqual(parse("helligkeit 1"), { tool: "set_brightness", args: { percent: 1 } });
assert.deepEqual(parse("lautstärke 150"), { tool: "set_volume", args: { percent: 100 } });
assert.deepEqual(parse("lautstärke 0"), { tool: "set_volume", args: { percent: 0 } });
assert.deepEqual(parse("lautstärke 100"), { tool: "set_volume", args: { percent: 100 } });
assert.deepEqual(parse("helligkeit -5"), { tool: "set_brightness", args: { percent: 1 } });
assert.equal(parse("helligkeit 1000"), null);
assert.deepEqual(parse("lautstärke -1"), { tool: "set_volume", args: { percent: 0 } });
assert.equal(parse("lautstärke 1000"), null);

// 2) Bluetooth-off without backend must run the toggle path, not short-circuit to a false check.
{
    const s = makeSpot({ btBackend: false, btActual: false, btOn: false });
    s.askQ = "schalte bluetooth aus";
    s.chat.append({ q: s.askQ, id: 1, answer: "", tools: "", status: "running" });
    const pending = s.runAction({ tool: "set_bluetooth", args: { on: false } });
    assert.equal(pending, "… Turning Bluetooth Off…");
    assert.equal(s.toggles.length, 1);
    assert.deepEqual([s.toggles[0][0], s.toggles[0][1]], ["bt", false]);
    s.ran = [pending];
    s.chat.setProperty(0, "tools", pending);
    s.toggles[0][2](false, 127);
    assert.equal(s.chat.rows[0].tools, "Bluetooth could not be switched: bluetoothctl is missing.");
    assert.ok(!s.chat.rows[0].tools.includes("✓"));
}
// With a real backend, confirmed off state still short-circuits with a check.
{
    const s = makeSpot({ btBackend: true, btActual: false, btOn: false });
    assert.equal(s.runAction({ tool: "set_bluetooth", args: { on: false } }), "✓ Bluetooth Off");
    assert.equal(s.toggles.length, 0);
}
// Legacy mocks without btBackend stay compatible.
{
    const s = makeSpot({ btActual: false, btOn: false });
    assert.equal(s.runAction({ tool: "set_bluetooth", args: { on: false } }), "✓ Bluetooth Off");
}
assert.match(spot, /bar\.btBackend !== false && bar\.btActual === btWant && bar\.btOn === btWant/);
assert.match(barSrc, /readonly property bool btBackend: typeof Bluetooth !== "undefined" && !!Bluetooth && Bluetooth\.defaultAdapter !== null/);

console.log("item2343 r12 p2 fixes ok");
