// Edge-case hardening regressions in untouched QML modules.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

function binding(src, needle, key) {
    const line = src.split("\n").find((l) => l.includes(needle));
    assert.ok(line, `binding with ${needle} must exist`);
    const at = line.indexOf(key + ":");
    assert.ok(at >= 0, `binding with ${needle} must have ${key}:`);
    return line.slice(at + key.length + 1).trim().replace(/\s*\}\s*$/, "");
}

function evalExpr(expr, ctx) {
    const names = Object.keys(ctx);
    return new Function(...names, `return (${expr});`)(...names.map((k) => ctx[k]));
}

const failures = [];
function check(name, fn) {
    try {
        fn();
    } catch (err) {
        failures.push(`${name}: ${err.message}`);
    }
}

// 1. BarWeather: before the forecast is ready (startup, offline, error) the menu bar must not show 0° / sun.
check("BarWeather not-ready state", () => {
    const src = read("MacShell/BarWeather.qml");
    const kindExpr = binding(src, "kind: wxBtn.wx", "kind");
    const textExpr = binding(src, "wxBtn.wx.wxTemp", "text");
    const render = (wx) => {
        const ctx = { wxBtn: { wx } };
        return { kind: evalExpr(kindExpr, ctx), text: evalExpr(textExpr, ctx) };
    };
    assert.deepEqual(render({ wxReady: false, wxTemp: 0, wxInfo: { k: "sun", t: "Sunny" } }),
        { kind: "cloud", text: "\u2014\u00b0" }, "not-ready weather must show placeholder, not 0°/sun");
    assert.deepEqual(render({ wxReady: false, wxTemp: 15, wxInfo: { k: "rain", t: "Rain" } }),
        { kind: "cloud", text: "\u2014\u00b0" }, "stale cached temperature must stay hidden until ready");
    assert.deepEqual(render({ wxReady: true, wxTemp: 21.4, wxInfo: { k: "rain", t: "Rain" } }),
        { kind: "rain", text: "21\u00b0" }, "ready weather renders real values");
    assert.deepEqual(render(null), { kind: "cloud", text: "" }, "missing widget data stays empty");
});

// 2. WeatherPopover: the same readiness guard for the main temperature, icon, condition and H/L line.
check("WeatherPopover not-ready state", () => {
    const src = read("MacShell/WeatherPopover.qml");
    const tempExpr = binding(src, "wxPop.wx.wxTemp", "text");
    const kindExpr = binding(src, "kind: wxPop.wx", "kind");
    const condExpr = binding(src, "wxPop.wx.wxInfo.t", "text");
    const hlExpr = binding(src, "wxPop.wx.wxHi", "text");
    const render = (wx) => {
        const ctx = { wxPop: { wx }, I18n: { tr: (s) => s } };
        return {
            temp: evalExpr(tempExpr, ctx), kind: evalExpr(kindExpr, ctx),
            cond: evalExpr(condExpr, ctx), hl: evalExpr(hlExpr, ctx),
        };
    };
    assert.deepEqual(render({ wxReady: false, wxTemp: 0, wxHi: 0, wxLo: 0, wxInfo: { k: "sun", t: "Sunny" } }),
        { temp: "\u2014\u00b0", kind: "cloud", cond: "", hl: "" }, "not-ready popover must not show fake 0° / Sunny / H:0 L:0");
    assert.deepEqual(render({ wxReady: true, wxTemp: 18.6, wxHi: 22, wxLo: 11, wxInfo: { k: "partly", t: "Partly Cloudy" } }),
        { temp: "19\u00b0", kind: "partly", cond: "Partly Cloudy", hl: "H:22\u00b0  L:11\u00b0" });
});

// 3. WeatherHourCol: a missing/non-finite hourly temperature must render an em dash, not "NaN°" / "null°".
check("WeatherHourCol missing temperature", () => {
    const src = read("MacShell/WeatherHourCol.qml");
    const expr = binding(src, "hc.info.t", "text");
    const render = (t) => evalExpr(expr, { hc: { info: { t }, wd: { unitSuffix: "\u00b0" } } });
    for (const bad of [null, undefined, "", "n/a", NaN]) {
        assert.equal(render(bad), "\u2014", `bad hourly temperature ${String(bad)} must use em dash`);
    }
    assert.equal(render(58), "58\u00b0");
    assert.equal(render("58"), "58\u00b0");
    assert.equal(render(-3), "-3\u00b0");
});

if (failures.length) {
    for (const f of failures) console.error("FAIL: " + f);
    assert.fail(`${failures.length} wave12 check(s) failed`);
}
console.log("test_wave12_qml_hardening: ok");
