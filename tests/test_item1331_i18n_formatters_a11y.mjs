// Item 1331: I18n lookup edge cases, missing translations, ClockApp time formatters and Force Quit keyboard selection.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const loadLang = (code) => {
    const src = read(`shared/lang/${code}.js`).replace(/^\.pragma library/m, "");
    return new Function(`${src}\nreturn strings;`)();
};
const langs = { de: loadLang("de"), es: loadLang("es"), ru: loadLang("ru") };

// ── I18n: case/region, inherited object keys and empty translations ──
{
    const src = read("shared/I18n.js").replace(/^\s*\.(pragma|import)\b.*$/gm, "");
    const make = (Qt, de = langs.de) =>
        new Function("Qt", "Ru", "Es", "De", `${src}\nreturn { tr, code, locale };`)(
            Qt, { strings: langs.ru }, { strings: langs.es }, { strings: de });

    const germany = make({ uiLanguage: "DE_de", locale: () => ({ name: "DE_de" }) });
    assert.equal(germany.code(), "de", "language codes are normalized to lower case");
    assert.equal(germany.tr("Off"), "Aus", "region and upper-case German locale resolves");
    assert.equal(germany.tr("toString"), "toString", "prototype keys must not leak as translations");
    assert.equal(germany.tr("constructor"), "constructor");
    assert.equal(make({ uiLanguage: "constructor", locale: () => ({ name: "en_US" }) }).tr("name"), "name");
    assert.equal(make({ uiLanguage: "", locale: () => ({ name: "DE_de" }) }).tr("Off"), "Aus", "system locale is normalized too");
    const withEmpty = Object.assign({}, langs.de, { "Empty Key": "" });
    assert.equal(make({ uiLanguage: "de", locale: () => ({ name: "de_DE" }) }, withEmpty).tr("Empty Key"), "Empty Key",
        "an empty translation falls back to English");
    assert.equal(make({ uiLanguage: "de", locale: () => ({ name: "de_DE" }) }).tr(42), 42, "non-string passthrough");
}

// ── ClockApp: negative, NaN and infinite durations must render as zero, never garbage ──
{
    const clock = read("MacShell/ClockApp.qml");
    const fn = (name) => {
        const start = clock.indexOf(`function ${name}(`);
        assert.ok(start >= 0, `ClockApp: function ${name} missing`);
        let i = clock.indexOf("{", start), depth = 0;
        for (; i < clock.length; i++) {
            if (clock[i] === "{") depth++;
            else if (clock[i] === "}" && --depth === 0) return clock.slice(start, i + 1);
        }
        throw new Error(`unterminated function ${name}`);
    };
    const { fmtDur, fmtSw } = new Function(`${fn("pad")}\n${fn("fmtDur")}\n${fn("fmtSw")}\nreturn { fmtDur, fmtSw };`)();
    assert.equal(fmtDur(0), "00:00");
    assert.equal(fmtDur(90000), "01:30");
    assert.equal(fmtSw(0), "00:00,00");
    assert.equal(fmtSw(3661250), "1:01:01,25");
    for (const bad of [-1500, NaN, Infinity, undefined, "nope"]) {
        assert.equal(fmtDur(bad), "00:00", `fmtDur(${String(bad)})`);
        assert.equal(fmtSw(bad), "00:00,00", `fmtSw(${String(bad)})`);
    }
}

// ── Translation tables: SystemDialogs, autostart picker and placeholder parity ──
{
    const sd = read("MacShell/SystemDialogs.qml");
    const keys = [...sd.matchAll(/I18n\.tr\("((?:[^"\\]|\\.)*)"\)/g)].map((m) => JSON.parse(`"${m[1]}"`));
    assert.ok(keys.length >= 15);
    for (const code of ["de", "es", "ru"]) {
        for (const k of new Set(keys)) {
            assert.ok(Object.prototype.hasOwnProperty.call(langs[code], k), `${code}.js missing SystemDialogs key ${JSON.stringify(k)}`);
            assert.ok(typeof langs[code][k] === "string" && langs[code][k].trim() !== "", `${code}.js empty SystemDialogs value for ${JSON.stringify(k)}`);
        }
    }
    for (const k of ["Autostart Apps", "Add App", "Added", "Background", "Target Display", "(disconnected)",
                     "Search apps…", "No apps found", "Choose an app to start at login", "apps in ~/.config/autostart"]) {
        for (const code of ["es", "ru"]) {
            assert.ok(Object.prototype.hasOwnProperty.call(langs[code], k), `${code}.js missing autostart picker key ${JSON.stringify(k)}`);
            assert.notEqual(langs[code][k], k, `${code}.js leaves autostart picker key untranslated: ${JSON.stringify(k)}`);
        }
    }
    assert.ok(sd.includes('I18n.tr(filteredProcs.length === 1 ? "1 process shown" : "%1 processes shown").arg(filteredProcs.length)'),
        "Activity Monitor pluralizes the process count");
    for (const k of ["1 process shown", "%1 processes shown"]) {
        for (const code of ["de", "es", "ru"]) assert.ok(k in langs[code], `${code}.js missing ${JSON.stringify(k)}`);
    }
    const placeholders = (s) => [...String(s).matchAll(/%\d+|%[sd]|\$\d+|\{[a-z0-9_]+\}/gi)].map((m) => m[0]).sort().join(",");
    for (const [code, table] of Object.entries(langs)) {
        for (const [k, v] of Object.entries(table)) {
            assert.equal(placeholders(v), placeholders(k), `${code}.js placeholder mismatch for ${JSON.stringify(k)}: ${JSON.stringify(v)}`);
        }
    }
}

// ── Force Quit keyboard focus: keep the selection valid and scrolled into view ──
{
    const sd = read("MacShell/SystemDialogs.qml");
    assert.match(sd, /id:\s*fqList\b/, "Force Quit list needs an id for keyboard scrolling");
    assert.match(sd, /id:\s*fqList[\s\S]{0,400}?currentIndex:\s*root\.fqSelected/, "Force Quit list follows the keyboard selection");
    assert.match(sd, /onCurrentIndexChanged:\s*if \(currentIndex >= 0\) positionViewAtIndex\(currentIndex, ListView\.Contain\)/,
        "Force Quit list scrolls the keyboard-selected row into view");
    assert.match(sd, /onRunningAppsChanged:\s*\{[\s\S]*?root\.fqSelected\s*=\s*runningApps\.length\s*-\s*1/,
        "Force Quit selection is clamped when the app list shrinks");
    assert.match(sd, /onRunningAppsChanged:\s*\{[\s\S]*?root\.clearFqArm\(\)/,
        "Force Quit drops the confirm arm when the armed app disappears");
}

console.log("ok: item 1331 i18n/formatters/a11y");
