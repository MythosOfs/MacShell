// Item 492: @screen / @sel context and ~ semantic search wiring in Spotlight.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { qmlSource } from "./qml_source.mjs";

const content = readFileSync(new URL("../MacShell/SpotlightContent.qml", import.meta.url), "utf8");
const bar = ["MacBar.qml", "MacBarScreen.qml"].map((f) => f === "MacBar.qml" ? qmlSource(f) : readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8")).join("\n");
const panel = readFileSync(new URL("../MacShell/SpotlightPanel.qml", import.meta.url), "utf8");

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `${name} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

const contextMode = new Function(`return (${qmlFunction(content, "contextMode")});`)();
for (const [q, mode] of [["@screen Was ist das?", "screen"], ["@SEL fasse zusammen", "sel"],
    ["@selection x", ""], ["? screen", ""], ["ask @screen x", ""], ["", ""]])
    assert.equal(contextMode(q), mode, `context mode of ${JSON.stringify(q)}`);

const question = new Function(`return (${qmlFunction(content, "question")});`)();
assert.equal(question("@screen Was ist das für ein Fehler?"), "Was ist das für ein Fehler?");
assert.equal(question("@sel: Fasse zusammen"), "Fasse zusammen");
assert.equal(question("? Was ist ein Thread?"), "Was ist ein Thread?");
assert.equal(question("@selection untouched"), "@selection untouched");

for (const [needle, what] of [
    ['assets/semantic-search.py', "semantic search helper wired"],
    ['id: semDebounce', "semantic search debounce"],
    ['semanticItems(q, taken)', "semantic rows are merged into home results"],
    ['function contextMode(q)', "screen / selection mode parser"],
    ['context: mode ? { mode: mode } : undefined', "context sent to the shell-ai client"],
    ['property string askContext', "context part of the ask identity"],
    ['Analysing the active window', "screen context label in the ask card"],
    ['I18n.tr("Selection")', "selection context label in the ask card"],
]) assert.ok(content.includes(needle), `${what} missing (${needle})`);

for (const [needle, what] of [
    ['scope === "semantic"', "semantic scope routing"],
    ['"semantic", "settings", "actions"', "semantic scope chip state"],
    ['/^~\\s/.test(spQuery) ? "semantic"', "~ prefix counts as semantic"],
    ['spotContent.semanticItems("~ " + q, [])', "semantic chip searches the semantic index"],
]) assert.ok(bar.includes(needle), `${what} missing (${needle})`);
assert.ok(panel.includes('{ id: "semantic", label: I18n.tr("Semantic") }'), "Semantic chip is in the chip row");

console.log("spotlight ai context ok");
