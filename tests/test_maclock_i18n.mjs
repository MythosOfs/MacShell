// Checks the shared translation tables: ru and es define the same keys with non-empty strings.
// MacLock no longer keeps its own table; both MacShell and MacLock read shared/I18n.js.
import fs from "node:fs";
import assert from "node:assert/strict";

const load = (rel) => {
    const src = fs.readFileSync(new URL(rel, import.meta.url), "utf8").replace(/^\.pragma library/m, "");
    return new Function(src + ";return strings;")();
};
const ru = load("../shared/lang/ru.js");
const es = load("../shared/lang/es.js");

const ruKeys = Object.keys(ru).sort();
assert.deepEqual(Object.keys(es).sort(), ruKeys, "ru and es key sets differ");
for (const lang of ["ru", "es"])
    for (const [k, v] of Object.entries(lang === "ru" ? ru : es))
        assert.ok(typeof v === "string" && v !== "", `${lang}: empty value for ${JSON.stringify(k)}`);

// The lock screen's auth strings must still be translated after the merge.
for (const key of ["Incorrect password", "Caps Lock is on", "Authenticating…", "Shut Down", "Restart"])
    assert.ok(key in ru && key in es, `missing lock translation for ${JSON.stringify(key)}`);

// Every text of the lock screen exists in every language, including what it hands to fail().
const dicts = { ru, es, de: load("../shared/lang/de.js") };
const lock = ["shell.qml", "LockScreen.qml"].map(f => fs.readFileSync(new URL("../MacLock/" + f, import.meta.url), "utf8")).join("\n");
const used = [...lock.matchAll(/(?:I18n\.tr|\bfail)\("((?:[^"\\]|\\.)*)"\)/g)].map(m => JSON.parse(`"${m[1]}"`))
    .concat("Incorrect password", "Too many attempts, try again shortly");
assert.ok(used.length > 20, "found no lock screen texts");
for (const [lang, dict] of Object.entries(dicts))
    assert.deepEqual(used.filter(k => !(k in dict)), [], `${lang}: untranslated lock screen texts`);
console.log(`ok: ru/es share ${ruKeys.length} keys`);
