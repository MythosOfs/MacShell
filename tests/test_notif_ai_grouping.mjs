// Tests the pure Notification AI logic (MacShell/NotifAi.js): burst grouping, summary trigger, triage mapping and
// smart-reply chips. No QML, no model.
import assert from "node:assert";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/NotifAi.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*/m, "");
const ctx = vm.createContext({});
vm.runInContext(src, ctx, { filename: "MacShell/NotifAi.js" });

const { groups, summaryTargets, targetKey, normalizeLevel, allowsBanner, chips, detectLang, languageFor, SUMMARY_MIN } = ctx;

assert.equal(SUMMARY_MIN, 3);

// newest first, apps interleaved; empty app names are skipped
const hist = [
    { nid: 9, app: "Discord", summary: "Anna: are we still on?", body: "" },
    { nid: 8, app: "Mail", summary: "Invoice", body: "" },
    { nid: 7, app: "discord", summary: "Ben: push in 5", body: "" },
    { nid: 6, app: "", summary: "ignored", body: "" },
    { nid: 5, app: "Discord", summary: "Cara: done", body: "" },
];
const gs = groups(hist);
assert.deepEqual(gs.map((g) => g.key), ["discord", "mail"]);
assert.equal(gs[0].items.length, 3);
assert.equal(gs[0].app, "Discord");            // label keeps first seen casing
assert.equal(gs[0].items[0].nid, 9);            // newest first inside the group

// only apps with >= 3 unread trigger a summary
const targets = summaryTargets(hist, 3);
assert.deepEqual(targets.map((t) => t.key), ["discord"]);
assert.equal(targets[0].count, 3);

// the trigger also fires for a single app with exactly the threshold and not below it
assert.equal(summaryTargets([hist[0], hist[2]], 3).length, 0);
assert.equal(summaryTargets([hist[0], hist[2], hist[4]], 3)[0].count, 3);

// burst identity stays stable until a new item arrives, so cached summaries are reused
const tk1 = targetKey(targets[0]);
const tk2 = targetKey(summaryTargets(hist, 3)[0]);
assert.equal(tk1, tk2);
const moved = [{ nid: 10, app: "Discord", summary: "new", body: "" }, ...hist];
assert.notEqual(targetKey(summaryTargets(moved, 3)[0]), tk1);

// triage mapping never escalates by accident
assert.equal(normalizeLevel("Urgent"), "urgent");
assert.equal(normalizeLevel("critical"), "urgent");
assert.equal(normalizeLevel("low"), "low");
assert.equal(normalizeLevel("whatever"), "normal");
assert.equal(normalizeLevel(""), "normal");
assert.equal(allowsBanner("urgent"), true);
assert.equal(allowsBanner("normal"), false);
assert.equal(allowsBanner("low"), false);

// chips: trim, de-dupe, cap, drop empties and trim long lines
assert.deepEqual(chips([" Sure! ", "Sure!", "- On my way", "", "Call you later", "4th"]),
                 ["Sure!", "- On my way", "Call you later"]);
assert.equal(chips(["a", "b", "c", "d"], 2).length, 2);
assert.equal(chips(null).length, 0);
assert.ok(chips(["word ".repeat(60)])[0].length <= 90);

// language detection for DE/EN notifications
assert.equal(detectLang("Hallo, hast du die neue Nachricht gesehen?"), "de");
assert.equal(detectLang("Neue Nachricht von Anna"), "de");
assert.equal(detectLang("Can you send me the file please"), "en");
assert.equal(detectLang("12345"), "");
assert.equal(languageFor({ items: [{ summary: "Hallo", body: "danke" }] }), "de");
assert.equal(languageFor({ items: [{ summary: "Hello", body: "thanks" }] }), "en");
assert.equal(languageFor(null), "");

console.log("notification AI grouping tests passed");
