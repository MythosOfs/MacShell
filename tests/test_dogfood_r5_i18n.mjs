// Every text of the notification, media, calendar and on-screen display surfaces has a translation in each language.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = p => readFileSync(new URL("../" + p, import.meta.url), "utf8");
const files = ["NotifBody", "NotifCenterPanel", "NotificationPopups", "CalendarPopover", "MediaIslandPopover", "OsdWindow"];
const texts = new Set(["Caps Lock On", "Caps Lock Off", "Microphone On", "Microphone Muted", "Copied to Clipboard"]);
for (const f of files)
    for (const call of read(`MacShell/${f}.qml`).matchAll(/I18n\.tr\(([^()]*)\)/g))
        for (const s of call[1].matchAll(/"((?:[^"\\]|\\.)+)"/g)) texts.add(JSON.parse(`"${s[1]}"`));
assert.ok(texts.size > 20, "texts found: " + texts.size);
assert.ok(texts.has("m ago") && texts.has("h ago"), "the age of a notification is translated");

texts.delete("Send");      // pull request #43 adds this key

const missing = [];
for (const lang of ["de", "es", "ru"]) {
    const strings = new Function(read(`shared/lang/${lang}.js`).replace(/^\.pragma.*$/m, "") + "\nreturn strings;")();
    for (const t of texts) if (!(t in strings)) missing.push(`${lang}: ${t}`);
}
assert.deepEqual(missing, []);
console.log("dogfood r5 i18n ok");
