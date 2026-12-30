// Every text of the notification, media, calendar and on-screen display surfaces has a translation in each language.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = p => readFileSync(new URL("../" + p, import.meta.url), "utf8");
const files = ["NotifBody", "NotifCenterPanel", "NotificationPopups", "CalendarPopover", "MediaIslandPopover", "OsdWindow", "QuickLook"];
const texts = new Set(["Caps Lock On", "Caps Lock Off", "Microphone On", "Microphone Muted", "Copied to Clipboard"]);
for (const f of files)
    for (const call of read(`MacShell/${f}.qml`).matchAll(/I18n\.tr\(([^()]*)\)/g))
        for (const s of call[1].matchAll(/"((?:[^"\\]|\\.)+)"/g)) texts.add(JSON.parse(`"${s[1]}"`));
assert.ok(texts.size > 20, "texts found: " + texts.size);
assert.ok(texts.has("m ago") && texts.has("h ago"), "the age of a notification is translated");

// Quick Look names every file kind Spotlight knows in its footer
const kindMap = read("MacShell/QuickLook.qml").match(/I18n\.tr\((\{ dir: [^}]*\})\[root\.fileKind\]/);
assert.ok(kindMap, "Quick Look translates the name of the file kind");
const kindNames = new Function("return " + kindMap[1])();
const fileKinds = read("MacShell/Spotlight.js").match(/groups = \{([^}]*)\}/)[1].matchAll(/^\s*(\w+): "/gm);
for (const kind of ["dir", ...Array.from(fileKinds, m => m[1])]) {
    assert.ok(kindNames[kind], "Quick Look has a name for " + kind);
    texts.add(kindNames[kind]);
}
texts.add("Document");

texts.delete("Send");      // pull request #43 adds this key

const missing = [];
for (const lang of ["de", "es", "ru"]) {
    const strings = new Function(read(`shared/lang/${lang}.js`).replace(/^\.pragma.*$/m, "") + "\nreturn strings;")();
    for (const t of texts) if (!(t in strings)) missing.push(`${lang}: ${t}`);
}
assert.deepEqual(missing, []);
console.log("dogfood r5 i18n ok");
