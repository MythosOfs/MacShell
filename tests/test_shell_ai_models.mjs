// System Settings → Spotlight → Model pop-up: short model names, which item is chosen, and the wiring that stores the path.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const src = read("MacShell/ShellAiModels.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const { tilde, labels, choice } = new Function(`${src}\nreturn { tilde, labels, choice };`)();

const m = (path) => ({ path, name: path.split("/").pop().replace(/\.gguf$/, "") });
// the models `shell-ai.py config` found on the owner's PC
const found = [
    m("/home/leon/models/vision-compare/lfm3-vl-2b/LFM3-VL-2B-Q4_K_M.gguf"),
    m("/home/leon/models/vision-compare/qwen35-2b/Qwen3.5-2B-Q4_K_M.gguf"),
    m("/home/leon/models/macshell-vision/Qwen3VL-4B-Instruct-Q4_K_M.gguf"),
    m("/home/leon/models/vision-compare/qwen3vl-4b/Qwen3VL-4B-Instruct-Q4_K_M.gguf"),
];

assert.deepEqual(labels(found), [
    "LFM3-VL-2B-Q4_K_M",
    "Qwen3.5-2B-Q4_K_M",
    "Qwen3VL-4B-Instruct-Q4_K_M (macshell-vision)",
    "Qwen3VL-4B-Instruct-Q4_K_M (vision-compare)",
]);
// same name in two sibling folders deeper down: the folder where the paths differ
assert.deepEqual(labels([m("/home/a/models/x/q4/M.gguf"), m("/home/a/models/x/q8/M.gguf")]), ["M (q4)", "M (q8)"]);
// one file directly in the other's parent folder: falls back to its own folder, never an empty tag
assert.deepEqual(labels([m("/home/a/models/x/M.gguf"), m("/home/a/models/x/y/M.gguf")]), ["M (x)", "M (y)"]);
assert.deepEqual(labels([]), []);

assert.equal(tilde("/home/leon/models/a.gguf"), "~/models/a.gguf");
assert.equal(tilde(""), "");

// items: 0 Auto, 1..n found models, n+1 Custom path…
const n = found.length;
assert.equal(choice(found, "", false), 0);                                         // Auto
assert.equal(choice(found, found[2].path, false), 3);                              // a found model, exact path
assert.equal(choice(found, "~/models/vision-compare/qwen35-2b/Qwen3.5-2B-Q4_K_M.gguf", false), 2);   // typed with ~
assert.equal(choice(found, "/opt/llm/other.gguf", false), n + 1);                  // not in the list → Custom stays on
assert.equal(choice(found, "", true), n + 1);                                      // Custom picked by hand
assert.equal(choice(found, found[0].path, true), n + 1);
assert.equal(choice([], "", false), 0);
assert.equal(choice([], "/x.gguf", false), 1);

// Settings wiring: Auto stores "", a model its exact path, Custom path… only shows the field (stores what is typed there)
const qml = Object.values(loadSources()).join("\n");
const row = qml.slice(qml.indexOf("id: modelRow"), qml.indexOf('I18n.tr("Local endpoint")'));
const onPicked = row.slice(row.indexOf("onPicked: i => {") + "onPicked: i => {".length, row.indexOf("}\n", row.indexOf("onPicked:")));
const pick = (i, aiModel) => {
    const stored = [];
    const spotCard = { aiCustom: false, sc: { aiModel, setConfig: (k, v) => stored.push([k, v]) } };
    new Function("i", "spotCard", "modelRow", onPicked)(i, spotCard, { models: found });
    return { custom: spotCard.aiCustom, stored };
};
assert.deepEqual(pick(0, found[1].path), { custom: false, stored: [["aiModel", ""]] });
assert.deepEqual(pick(4, ""), { custom: false, stored: [["aiModel", found[3].path]] });
assert.deepEqual(pick(n + 1, found[1].path), { custom: true, stored: [] });
assert.ok(!/Found"\)\s*\+/.test(row), "the comma-separated path list is gone");
assert.match(row, /SField[\s\S]*setConfig\("aiModel", v\)/);

console.log("shell ai models ok");
