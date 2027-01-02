import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const script = new URL("../MacShell/assets/open-standard-folder.sh", import.meta.url).pathname;

function qmlFunction(src, name) {
    const start = src.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    return src.slice(start, i + 1);
}

const home = mkdtempSync(join(tmpdir(), "macshell-open-folder-"));
try {
    mkdirSync(join(home, "Downloads"));
    mkdirSync(join(home, "Meine Dokumente"));
    writeFileSync(join(home, "Pictures"), "not a directory");
    const cfg = join(home, ".config");
    mkdirSync(cfg);
    const bin = join(home, "bin");
    mkdirSync(bin);
    const log = join(home, "opened.log");
    writeFileSync(join(bin, "xdg-open"), `#!/bin/sh\nprintf '%s\\n' "$1" >> "${log}"\n`);
    spawnSync("chmod", ["+x", join(bin, "xdg-open")]);

    const open = (key, name) => {
        const r = spawnSync("sh", [script, key, name], {
            env: { HOME: home, XDG_CONFIG_HOME: cfg, PATH: `${bin}:${process.env.PATH}` },
            encoding: "utf8",
        });
        const opened = existsSync(log) ? readFileSync(log, "utf8").trim().split("\n").filter(Boolean) : [];
        if (existsSync(log)) writeFileSync(log, "");
        return { status: r.status, opened };
    };

    // Missing documents: no silent $HOME fallback.
    assert.deepEqual(open("DOCUMENTS", "Documents"), { status: 1, opened: [] });

    // A regular file with the folder name is not a directory.
    assert.deepEqual(open("PICTURES", "Pictures"), { status: 1, opened: [] });

    // Existing fallback folder (English default) still opens.
    assert.deepEqual(open("DOWNLOAD", "Downloads"), { status: 0, opened: [join(home, "Downloads")] });

    // Localized xdg user-dir from user-dirs.dirs opens when present.
    writeFileSync(join(cfg, "user-dirs.dirs"),
        `XDG_DOCUMENTS_DIR="$HOME/Meine Dokumente"\nXDG_PICTURES_DIR="$HOME/Pictures"\n`);
    assert.deepEqual(open("DOCUMENTS", "Documents"), { status: 0, opened: [join(home, "Meine Dokumente")] });

    // XDG-disabled entry "$HOME/" must not count as the documents folder.
    writeFileSync(join(cfg, "user-dirs.dirs"), 'XDG_DOCUMENTS_DIR="$HOME/"\n');
    assert.deepEqual(open("DOCUMENTS", "Documents"), { status: 1, opened: [] });

    // runAction routes non-home folders to the action-time process and keeps home synchronous.
    const calls = [];
    const requests = [];
    const scope = {
        Quickshell: { env: key => (key === "HOME" ? home : ""), execDetached: cmd => calls.push(cmd) },
        I18n: { tr: s => s },
        bar: {},
        requestOpenFolder: (name, fk) => requests.push([name, fk]),
    };
    scope.runAction = new Function("scope", `with (scope) { return (${qmlFunction(spot, "runAction")}); }`)(scope);
    assert.equal(scope.runAction({ tool: "open_folder", args: { name: "documents" } }), "");
    assert.deepEqual(requests, [["documents", "DOCUMENTS"]]);
    assert.deepEqual(calls, []);
    assert.equal(scope.runAction({ tool: "open_folder", args: { name: "home" } }), "✓ Opened folder home");
    assert.deepEqual(calls, [["xdg-open", home]]);

    // Missing folder feedback is clear and carries no success checkmark.
    const fb = {
        ran: [], feedback: "", askQ: "öffne meine dokumente", reControlChars: /[\x00-\x1f\x7f]/g,
        I18n: { tr: s => s }, folderOpenQueue: [], folderOpenCurrent: { name: "documents", turn: 0, ask: "öffne meine dokumente" },
        standardFolderProc: { running: true },
        startNextFolderOpen() {},
        chat: { count: 1, rows: [{}], setProperty(i, k, v) { this.rows[i][k] = v; } },
    };
    fb.finishOpenFolder = new Function("scope", `with (scope) { return (${qmlFunction(spot, "finishOpenFolder")}); }`)(fb);
    fb.finishOpenFolder(false);
    assert.equal(fb.feedback, "Folder not found “documents”");
    assert.ok(!fb.feedback.includes("✓"));
    assert.equal(fb.chat.rows[0].tools, "Folder not found “documents”");

    fb.ran = []; fb.feedback = ""; fb.chat.rows = [{}];
    fb.folderOpenCurrent = { name: "documents", turn: 0, ask: "öffne meine dokumente" };
    fb.finishOpenFolder(true);
    assert.equal(fb.feedback, "✓ Opened folder documents");

    assert.ok(!spot.includes('[ -d "$d" ] || d="$HOME"'), "silent HOME fallback must be gone");
    for (const lang of ["de", "es", "ru"])
        assert.ok(read(`shared/lang/${lang}.js`).includes('"Folder not found"'), `${lang} translation missing`);
    console.log("test_shell_ai_open_folder: ok");
} finally {
    rmSync(home, { recursive: true, force: true });
}
