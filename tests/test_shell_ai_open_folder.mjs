import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const spot = read("MacShell/SpotlightContent.qml");
const script = new URL("../MacShell/assets/open-standard-folder.sh", import.meta.url).pathname;
const brightScript = new URL("../MacShell/assets/brightness.sh", import.meta.url).pathname;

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
    const marker = join(home, "xdg-open-called");
    writeFileSync(join(bin, "xdg-open"), `#!/bin/sh\ntouch "${marker}"\n`);
    spawnSync("chmod", ["+x", join(bin, "xdg-open")]);

    const resolve = (key, name) => {
        const r = spawnSync("sh", [script, key, name], {
            env: { HOME: home, XDG_CONFIG_HOME: cfg, PATH: `${bin}:${process.env.PATH}` },
            encoding: "utf8",
        });
        return { status: r.status, out: r.stdout.trim(), opened: existsSync(marker) };
    };

    // Missing documents: no silent $HOME fallback, nothing printed.
    assert.deepEqual(resolve("DOCUMENTS", "Documents"), { status: 1, out: "", opened: false });

    // A regular file with the folder name is not a directory.
    assert.deepEqual(resolve("PICTURES", "Pictures"), { status: 1, out: "", opened: false });

    // Existing fallback folder prints its path without launching xdg-open.
    assert.deepEqual(resolve("DOWNLOAD", "Downloads"), { status: 0, out: join(home, "Downloads"), opened: false });

    // Localized xdg user-dir from user-dirs.dirs prints its path when present.
    writeFileSync(join(cfg, "user-dirs.dirs"),
        `XDG_DOCUMENTS_DIR="$HOME/Meine Dokumente"\nXDG_PICTURES_DIR="$HOME/Pictures"\n`);
    assert.deepEqual(resolve("DOCUMENTS", "Documents"), { status: 0, out: join(home, "Meine Dokumente"), opened: false });

    // XDG-disabled entry "$HOME/" must not count as the documents folder.
    writeFileSync(join(cfg, "user-dirs.dirs"), 'XDG_DOCUMENTS_DIR="$HOME/"\n');
    assert.deepEqual(resolve("DOCUMENTS", "Documents"), { status: 1, out: "", opened: false });

    const calls = [];
    const requests = [];
    const scope = {
        Quickshell: { env: key => (key === "HOME" ? home : ""), execDetached: cmd => calls.push(cmd) },
        I18n: { tr: s => s },
        bar: {}, chat: { count: 0 }, askQ: "", ran: [], feedback: "",
        requestOpenFolder: (name, fk) => requests.push([name, fk]),
    };
    scope.runAction = new Function("scope", `with (scope) { return (${qmlFunction(spot, "runAction")}); }`)(scope);
    assert.equal(scope.runAction({ tool: "open_folder", args: { name: "documents" } }), "");
    assert.deepEqual(requests, [["documents", "DOCUMENTS"]]);
    assert.deepEqual(calls, []);
    assert.equal(scope.runAction({ tool: "open_folder", args: { name: "home" } }), "✓ Opened folder home");
    assert.deepEqual(calls, [["xdg-open", home]]);
    assert.equal(scope.runAction({ tool: "open_folder", args: { name: "trash" } }), "✓ Opened folder trash");
    assert.deepEqual(calls.at(-1), ["xdg-open", "trash:///"]);

    // Failure feedback instead of a false checkmark: no brightness/audio control, async radio toggles.
    const feedbackCalls = [];
    const toggles = [];
    scope.bar = {
        brightMode: "none", brightness: 0.5, sink: null, volume: 0.5, muted: false, btOn: false, wifiOn: true,
        btActual: false, wifiActual: true,
        setBrightness: v => feedbackCalls.push(["bright", v]), setVolume: v => feedbackCalls.push(["vol", v]),
        toggleMute: () => feedbackCalls.push(["mute"]),
        toggleBt: (want, cb) => toggles.push(["bt", want, typeof cb]), toggleWifi: (want, cb) => toggles.push(["wifi", want, typeof cb]),
    };
    assert.equal(scope.runAction({ tool: "set_brightness", args: { percent: 50 } }), "No brightness control found");
    assert.equal(scope.runAction({ tool: "adjust_brightness", args: { delta: 10 } }), "No brightness control found");
    assert.equal(scope.runAction({ tool: "set_volume", args: { percent: 50 } }), "No audio output found");
    assert.equal(scope.runAction({ tool: "adjust_volume", args: { delta: 10 } }), "No audio output found");
    assert.equal(scope.runAction({ tool: "set_mute", args: { muted: true } }), "No audio output found");
    assert.deepEqual(feedbackCalls, []);
    assert.equal(scope.runAction({ tool: "set_wifi", args: { on: true } }), "✓ Wi-Fi On");
    assert.equal(scope.runAction({ tool: "set_wifi", args: { on: false } }), "… Turning Wi-Fi Off…");
    assert.equal(scope.runAction({ tool: "set_bluetooth", args: { on: false } }), "✓ Bluetooth Off");
    assert.equal(scope.runAction({ tool: "set_bluetooth", args: { on: true } }), "… Turning Bluetooth On…");
    assert.deepEqual(toggles, [["wifi", false, "function"], ["bt", true, "function"]]);
    scope.bar = {};

    // Fast-path queue: current chat row is matched, missing folder gives clear feedback without checkmark.
    const fb = {
        ok: true,
        askQ: "öffne meine dokumente ordner",
        ran: [], feedback: "", reControlChars: /[\x00-\x1f\x7f]/g,
        I18n: { tr: s => s }, folderOpenQueue: [], folderOpenCurrent: null,
        folderOpenResolved: "", standardFolderScript: script,
        Quickshell: { execDetached: cmd => calls.push(cmd) },
        standardFolderProc: { running: false, command: [] },
        chat: {
            count: 1, rows: [{ id: 1 }],
            get(i) { return this.rows[i]; },
            setProperty(i, k, v) {
                if (i < 0 || i >= this.count) throw new Error("bad chat row " + i);
                this.rows[i][k] = v;
            },
        },
    };
    fb.sc = fb;
    calls.length = 0;
    for (const n of ["requestOpenFolder", "startNextFolderOpen", "finishOpenFolder"])
        fb[n] = new Function("scope", `with (scope) { return (${qmlFunction(spot, n)}); }`)(fb);

    fb.requestOpenFolder("documents", "DOCUMENTS");
    assert.deepEqual(fb.standardFolderProc.command, ["sh", script, "DOCUMENTS", "Documents"]);
    assert.equal(fb.standardFolderProc.running, true);
    assert.deepEqual(fb.folderOpenCurrent, { name: "documents", fk: "DOCUMENTS", fallback: "Documents", turn: 1, ask: fb.askQ });
    fb.standardFolderProc.running = false;
    fb.finishOpenFolder(1, "");
    assert.deepEqual(calls, [], "missing folder must not launch xdg-open");
    assert.equal(fb.feedback, "Folder not found “documents”");
    assert.ok(!fb.feedback.includes("✓"));
    assert.equal(fb.chat.rows[0].tools, "Folder not found “documents”");

    // Existing folder: QML launches xdg-open detached after the resolver exits.
    fb.ran = []; fb.feedback = ""; fb.chat.rows = [{ id: 1 }];
    fb.requestOpenFolder("documents", "DOCUMENTS");
    fb.standardFolderProc.running = false;
    fb.finishOpenFolder(0, join(home, "Meine Dokumente"));
    assert.deepEqual(calls, [["xdg-open", join(home, "Meine Dokumente")]]);
    assert.equal(fb.feedback, "✓ Opened folder documents");

    // No chat row (count 0): finish must not throw or call setProperty.
    fb.ran = []; fb.feedback = ""; fb.chat.rows = []; fb.chat.count = 0;
    fb.requestOpenFolder("documents", "DOCUMENTS");
    fb.standardFolderProc.running = false;
    fb.finishOpenFolder(1, "");
    assert.equal(fb.feedback, "");

    assert.ok(!spot.includes("exec xdg-open"), "resolver must not exec xdg-open");
    assert.ok(spot.includes('"xdg-open", "trash:///"'), "trash opens via xdg-open trash:///");
    assert.ok(!spot.includes('[ -d "$d" ] || d="$HOME"'), "silent HOME fallback must be gone");
    for (const lang of ["de", "es", "ru"])
        assert.ok(read(`shared/lang/${lang}.js`).includes('"Folder not found"'), `${lang} translation missing`);

    // brightness.sh set: no backlight/DDC or DDC without displays must fail instead of silent success.
    const brightBin = join(home, "bright-bin");
    mkdirSync(brightBin);
    for (const x of ["tr", "sed", "cut"]) spawnSync("ln", ["-s", `/usr/bin/${x}`, join(brightBin, x)]);
    const brightEnv = { PATH: brightBin, HOME: home, XDG_RUNTIME_DIR: home };
    assert.equal(spawnSync("/bin/sh", [brightScript, "set", "50"], { env: brightEnv }).status, 1);
    writeFileSync(join(brightBin, "ddcutil"), "#!/bin/sh\nexit 0\n");
    spawnSync("chmod", ["+x", join(brightBin, "ddcutil")]);
    assert.equal(spawnSync("/bin/sh", [brightScript, "set", "50"], { env: brightEnv }).status, 1);
    console.log("test_shell_ai_open_folder: ok");
} finally {
    rmSync(home, { recursive: true, force: true });
}
