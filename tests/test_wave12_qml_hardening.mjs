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

// QLocale wraps Qt's 1-based month (1..12) and day (1=Monday..7=Sunday) numbering; 0 is invalid/empty.
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const loc = {
    monthName: (m) => (m >= 1 && m <= 12 ? MONTHS[m - 1] : ""),
    dayName: (d) => (d >= 1 && d <= 7 ? DAYS[d - 1] : ""),
};

// 1. CalendarPopover: the header month is a JS 0-based Date month, but QLocale.monthName() is 1-based.
check("CalendarPopover month header", () => {
    const src = read("MacShell/CalendarPopover.qml");
    const expr = binding(src, "monthName(uiRef.calMonth", "text");
    const heading = (month, year) => evalExpr(expr, {
        I18n: { locale: () => loc }, Locale: { LongFormat: 1 }, uiRef: { calMonth: month, calYear: year },
    });
    assert.equal(heading(0, 2026), "January 2026", "January must not render as a blank month");
    assert.equal(heading(11, 2026), "December 2026", "December must not shift to November");
    assert.equal(heading(5, 2026), "June 2026");
});

// 2. CalendarPopover: weekday column headers must map Sunday to 7, not invalid dayName(0).
check("CalendarPopover weekday headers", () => {
    const src = read("MacShell/CalendarPopover.qml");
    const expr = binding(src, "dayName(", "text");
    const headers = (weekStartsMonday) => Array.from({ length: 7 }, (_, index) => evalExpr(expr, {
        I18n: { locale: () => loc }, Locale: { ShortFormat: 2 }, index, barRef: { weekStartsMonday },
    }));
    assert.deepEqual(headers(false), ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"], "Sunday-first headers must all be filled");
    assert.deepEqual(headers(true), ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"], "Monday-first headers must end with Sunday");
});

// 3. BarWeather: before the forecast is ready (startup, offline, error) the menu bar must not show 0° / sun.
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

// 4. WeatherPopover: the same readiness guard for the main temperature, icon, condition and H/L line.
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

// 5. WeatherHourCol: a missing/non-finite hourly temperature must render an em dash, not "NaN°" / "null°".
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
