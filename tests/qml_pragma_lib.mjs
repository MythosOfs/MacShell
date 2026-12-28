// Loader for QML `.pragma library` JS files (including `.import "..." as Alias` directives) in Node tests.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");

export function loadPragmaLib(relPath, exportsList = null) {
    const absPath = resolve(REPO_ROOT, relPath);
    const raw = readFileSync(absPath, "utf8");
    const imports = [];
    const stripped = raw
        .replace(/^\s*\.pragma\s+library\s*$/gm, "")
        .replace(/^\s*\.import\s+"([^"]+)"\s+as\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*$/gm, (_, target, alias) => {
            const targetAbs = resolve(dirname(absPath), target);
            const targetSrc = readFileSync(targetAbs, "utf8").replace(/^\s*\.pragma\s+library\s*$/gm, "");
            const fnNames = [...targetSrc.matchAll(/^function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(/gm)].map((m) => m[1]);
            const mod = new Function(`${targetSrc}\nreturn { ${[...new Set(fnNames)].join(", ")} };`)();
            imports.push([alias, mod]);
            return "";
        });
    const names = exportsList
        ? exportsList
        : [...new Set([...stripped.matchAll(/^(?:function|var|const|let)\s+([A-Za-z_$][A-Za-z0-9_$]*)/gm)].map((m) => m[1]))];
    const params = imports.map(([alias]) => alias);
    const args = imports.map(([, mod]) => mod);
    return new Function(...params, `${stripped}\nreturn { ${names.join(", ")} };`)(...args);
}
