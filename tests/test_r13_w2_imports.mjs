// A QML file sees only its own imports: a JS library used without importing it throws a ReferenceError at the first call.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const files = execFileSync("find", [root, "-name", ".git", "-prune", "-o", "-type", "f", "-name", "*.qml", "-print"], { encoding: "utf8" })
    .trim().split("\n");
const raw = new Map(files.map(f => [f, readFileSync(f, "utf8")]));
const withoutCommentsAndStrings = text => text.replace(/\/\/.*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'/g, " ");
const jsImports = text => [...text.matchAll(/^\s*import\s+"[^"]+\.m?js"\s+as\s+(\w+)/gm)].map(m => m[1]);

const libraries = new Set([...raw.values()].flatMap(jsImports));
assert.ok(files.length > 50 && libraries.has("I18n") && libraries.has("Fonts"), "the scan found the QML files and their libraries");

const missing = [];
for (const [file, text] of raw) {
    const own = new Set([...text.matchAll(/^\s*import\s.*\sas\s+(\w+)/gm)].map(m => m[1]));
    const code = withoutCommentsAndStrings(text);
    for (const lib of libraries)
        if (!own.has(lib) && new RegExp(`(?<![\\w.$])${lib}\\.\\w`).test(code)) missing.push(`${file.slice(root.length + 1)}: ${lib}`);
}
assert.deepEqual(missing, [], "JS libraries used without an import");
console.log("ok: every JS library used in QML is imported");
