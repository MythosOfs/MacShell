// Hillclimb Wave 16 regression tests: Time Machine (BUG-110), Ecosystem/QuickLook/WritingTools/CaptureSuite QML
// fixes (BUG-163..168, 174..176, 190..192), pure-JS logic (BUG-183, 184, 193, 196) and PERF-101 diff speed/golden.
import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync, rmSync, symlinkSync, readdirSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const read = rel => readFileSync(join(root, rel), "utf8");
const STRICT_TIMING = process.env.MACSHELL_STRICT_TIMING === "1";
const lib = (rel, names) => {
    const src = read(rel).replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${names.join(", ")} };`)();
};
function fnOf(src, name) {
    const at = src.indexOf("function " + name + "(");
    assert.ok(at >= 0, `function ${name} missing`);
    let depth = 0, seen = false;
    for (let i = at; i < src.length; i++) {
        if (src[i] === "{") { depth++; seen = true; }
        else if (src[i] === "}" && seen && --depth === 0) return src.slice(at, i + 1);
    }
    assert.fail(`function ${name} has no end`);
}
// Extract a JS array expression starting at the first "[" after `needle`.
function arrayExprAfter(src, needle) {
    const at = src.indexOf(needle);
    assert.ok(at >= 0, `missing ${needle}`);
    const open = src.indexOf("[", at + needle.length);
    assert.ok(open >= 0, `missing [ after ${needle}`);
    let depth = 0; let quote = "";
    for (let i = open; i < src.length; i++) {
        const ch = src[i];
        if (quote) {
            if (ch === "\\") { i++; continue; }
            if (ch === quote) quote = "";
            continue;
        }
        if (ch === '"' || ch === "'" || ch === "`") { quote = ch; continue; }
        if (ch === "[") depth++;
        else if (ch === "]" && --depth === 0) return src.slice(open, i + 1);
    }
    assert.fail(`unterminated array after ${needle}`);
}

// ── PERF-101 + BUG-168: WritingTools diff golden equivalence and speed ──
{
    const WT = lib("MacShell/WritingTools.js", ["escapeHtml", "tokens", "diff", "diffHtml"]);
    // old reference algorithm copied verbatim from the pre-PERF-101 implementation (Map LCS + coarse >1400)
    function oldDiff(a, b) {
        const x = WT.tokens(a), y = WT.tokens(b);
        if (x.length + y.length > 1400) {
            const pre0 = (() => { let p = 0; while (p < x.length && p < y.length && x[p] === y[p]) p++; return p; })();
            let sx = x.length, sy = y.length;
            while (sx > pre0 && sy > pre0 && x[sx - 1] === y[sy - 1]) { sx--; sy--; }
            const out = [];
            const push = (kind, text) => {
                const last = out.length ? out[out.length - 1] : null;
                if (last && last.kind === kind) last.text += text; else out.push({ kind, text });
            };
            for (let i = 0; i < pre0; i++) push("same", x[i]);
            for (let j = pre0; j < sx; j++) push("del", x[j]);
            for (let k = pre0; k < sy; k++) push("add", y[k]);
            for (let t = sx; t < x.length; t++) push("same", x[t]);
            return out;
        }
        const n = x.length, m = y.length, dp = new Map();
        const score = (r, c) => dp.get(r * (m + 1) + c) || 0;
        for (let r = n - 1; r >= 0; r--) for (let c = m - 1; c >= 0; c--) {
            dp.set(r * (m + 1) + c, x[r] === y[c] ? score(r + 1, c + 1) + 1 : Math.max(score(r + 1, c), score(r, c + 1)));
        }
        const out = [];
        const push = (kind, text) => {
            const last = out.length ? out[out.length - 1] : null;
            if (last && last.kind === kind) last.text += text; else out.push({ kind, text });
        };
        let p = 0, q = 0;
        while (p < n && q < m) {
            if (x[p] === y[q]) { push("same", x[p]); p++; q++; }
            else if (score(p + 1, q) >= score(p, q + 1)) { push("del", x[p]); p++; }
            else { push("add", y[q]); q++; }
        }
        while (p < n) { push("del", x[p]); p++; }
        while (q < m) { push("add", y[q]); q++; }
        return out;
    }
    const corpus = [
        ["", ""],
        ["identical text stays identical", "identical text stays identical"],
        ["start edit: alpha beta gamma", "START edit: alpha beta gamma"],
        ["middle edit: alpha beta gamma delta", "middle edit: alpha CHANGED gamma delta"],
        ["end edit: alpha beta gamma", "end edit: alpha beta gamma END"],
        ["completely different one two three", "totally unrelated xyz 012345"],
        ["unicode: café über naïve — 日本語 中文 한국어 🚀", "unicode: caffè über naive — 日本語 日本 한국어 🚀!"],
        ["html <script>alert(\"x\")</script> & <b>bold</b>", "html <script>alert('y')</script> & <i>bold</i>"],
        ["line1\nline2\n  indented\tTabbed", "line1\nline2 changed\n  indented\tTabbed"],
        ["repeat a a a a b b b c", "repeat a a b b b b c c"],
        ["\n\n  leading and trailing  spaced  \n next", "x\n\n  leading and trailing  spaced  \n next"],
        [Array.from({ length: 40 }, (_, i) => `word${i}`).join(" "), Array.from({ length: 40 }, (_, i) => i % 4 === 0 ? `hen${i}` : `word${i}`).join(" ")],
        // > 1400 tokens exercises the coarse prefix/suffix path as well
        [Array.from({ length: 900 }, (_, i) => `w${i}`).join(" "), Array.from({ length: 900 }, (_, i) => i === 5 || i === 700 ? `X${i}` : `w${i}`).join(" ")],
    ];
    for (const [a, b] of corpus) {
        assert.deepEqual(WT.diff(a, b), oldDiff(a, b), `golden diff mismatch for ${JSON.stringify(a.slice(0, 40))} -> ${JSON.stringify(b.slice(0, 40))}`);
    }
    // BUG-168: repeated spaces and tabs survive as &nbsp; (RichText would collapse them)
    const indented = WT.diffHtml("line\n  indented\ttext", "line\n  indented\ttext");
    assert.ok(indented.includes("&nbsp;&nbsp;"), "double spaces are preserved as &nbsp;");
    assert.ok(indented.includes("&nbsp;&nbsp;&nbsp;&nbsp;"), "tabs are preserved as &nbsp;");
    assert.ok(indented.includes("<br/>"), "newlines are still <br/>");
    assert.equal(WT.diffHtml("a b", "a b"), "a b", "single word spaces stay normal and wrap");
    assert.ok(WT.diffHtml("a < b", "a < c").includes("a &lt;"), "HTML escaping still happens");
    assert.match(WT.diffHtml("a", "b"), /FF6B6B[\s\S]*30D158/);
    // speed: the old 300-word case was ~28 ms/call; require a wide margin over 20x locally
    const WORDS = "files firefox terminal settings music photos code editor mail calendar notes preview system monitor disk network bluetooth display sound keyboard mouse printer archive image video player browser chat discord steam game office writer calc draw wallpaper weather clock maps translate camera screenshot recorder backup update store".split(" ");
    let seed = 42;
    const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const para = Array.from({ length: 300 }, () => WORDS[Math.floor(rnd() * WORDS.length)]).join(" ");
    const para2 = para.replace(/e/g, "3").replace(/files/g, "folders");
    for (let i = 0; i < 20; i++) WT.diffHtml(para, para2);
    const t0 = process.hrtime.bigint();
    const N = 100;
    for (let i = 0; i < N; i++) WT.diffHtml(para, para2);
    const ms = Number(process.hrtime.bigint() - t0) / 1e6 / N;
    if (STRICT_TIMING) {
        assert.ok(ms < 1.4, `diffHtml(300w) expected >= 20x faster than 27.94 ms/call, got ${ms.toFixed(3)} ms/call (${(27.94 / ms).toFixed(1)}x)`);
    }
    const wtQml = read("MacShell/WritingTools.qml");
    assert.match(wtQml, /previewHtml:\s*\(showDiff && hasResult\)\s*\?\s*Diff\.diffHtml/, "diff HTML is computed lazily only while Diff is shown");
}

// ── BUG-110 + BUG-166: Ecosystem snapper/timeshift fixture parsing and QML wiring ──
{
    const EC = lib("MacShell/Ecosystem.js", ["parseSnapperList", "parseTimeshiftList", "parseTimeMachineOutput", "parseCsv", "snapshotsPrefixForSubvolume"]);
    const csv = "config,subvolume,number,default,active,type,pre-number,date,user,used-space,cleanup,description,userdata\n" +
        "root,/,0,yes,yes,single,,2026-11-01,root,,number,current,\n" +
        "home,/home,41,no,no,pre,,2026-11-23 12:00,root,12 MiB,number,\"before pacman, kernel update\",\n" +
        "home,/home,42,no,no,single,,2026-11-24 08:00,root,1 MiB,timeline,\"quoted \"\"desc\"\", tail\",x\n";
    const snaps = EC.parseSnapperList(csv);
    assert.equal(snaps.length, 2, "only numbered snapshots parsed");
    assert.equal(snaps[0].id, "42");
    assert.equal(snaps[0].desc, 'quoted "desc", tail', "CSV commas and quotes survive (BUG-166)");
    assert.equal(snaps[1].id, "41");
    assert.equal(snaps[1].desc, "before pacman, kernel update");
    // Default pipe table: description is detected from the header, not a fixed p[6] ("Cleanup" on newer snapper)
    const pipe = " # | Type   | Pre # | Date                | User | Cleanup  | Description         | Userdata\n" +
        "---+------+-------+---------------------+------+----------+---------------------+---------\n" +
        " 0 | single |     | 2026-11-01 10:00:00 | root | timeline | current             | \n" +
        " 7 | single |     | 2026-11-23 12:00:00 | root | number   | before update, foo  | \n";
    const psnaps = EC.parseSnapperList(pipe);
    assert.equal(psnaps.length, 1);
    assert.equal(psnaps[0].id, "7");
    assert.equal(psnaps[0].desc, "before update, foo");
    assert.equal(psnaps[0].date, "2026-11-23 12:00:00");
    // Config covering $HOME: home config snapshots @home, so subPath is basename(HOME)
    const homeOut = EC.parseTimeMachineOutput("TM_CONFIG:home\n" + csv, "/home/leon");
    assert.equal(homeOut.config, "home");
    assert.equal(homeOut.subvolume, "/home");
    assert.equal(homeOut.snapshotsPrefix, "/home/.snapshots");
    assert.equal(homeOut.snapshots[0].path, "/home/.snapshots/42/snapshot", "home config snapshots live under /home/.snapshots");
    assert.equal(homeOut.subPath, "leon");
    assert.equal(homeOut.snapshots.length, 2);
    const homeExplicit = EC.parseTimeMachineOutput("TM_CONFIG:home\nTM_SUBVOLUME:/home\n" + csv, "/home/leon");
    assert.equal(homeExplicit.snapshotsPrefix, "/home/.snapshots");
    assert.equal(homeExplicit.snapshots[0].path, "/home/.snapshots/42/snapshot");
    const rootOut = EC.parseTimeMachineOutput("TM_CONFIG:root\n" + csv.replace(/home,\/home/g, "root,/"), "/home/leon");
    assert.equal(rootOut.subvolume, "/");
    assert.equal(rootOut.snapshotsPrefix, "/.snapshots");
    assert.equal(rootOut.snapshots[0].path, "/.snapshots/42/snapshot", "root config snapshots live under /.snapshots");
    assert.equal(rootOut.subPath, "home/leon");
    assert.equal(EC.snapshotsPrefixForSubvolume("/"), "/.snapshots");
    assert.equal(EC.snapshotsPrefixForSubvolume("/home"), "/home/.snapshots");
    // Permission error text is shown instead of being swallowed
    const err = EC.parseTimeMachineOutput("TM_ERROR:home\nKeine Berechtigungen.", "/home/leon");
    assert.equal(err.snapshots.length, 0);
    assert.match(err.error, /Keine Berechtigungen/);
    const ts = EC.parseTimeMachineOutput("TM_TIMESHIFT:/run/timeshift/123/backup\n2026-11-23_12-00-00\n", "/home/leon");
    assert.equal(ts.backend, "timeshift");
    assert.equal(ts.snapshots[0].backend, "timeshift");
    const ecoQml = read("MacShell/EcosystemApps.qml");
    assert.match(ecoQml, /for c in home root; do/, "snapper config covering HOME is picked (home before root)");
    assert.match(ecoQml, /snapper -c \\"\$cfg\\" --csvout list 2>&1/, "snapper stderr is captured, not discarded");
    assert.match(ecoQml, /TM_ERROR:/, "permission errors are surfaced");
    assert.match(ecoQml, /\/run\/timeshift\/\*\/backup/, "Timeshift backups under /run/timeshift/*/backup are probed");
    assert.match(ecoQml, /TM_SUBVOLUME:/, "QML emits the snapper config SUBVOLUME for the parser");
    assert.match(ecoQml, /SUBVOLUME=/, "QML reads SUBVOLUME from /etc/snapper/configs/<cfg>");
    assert.match(ecoQml, /Eco\.parseTimeMachineOutput/, "QML uses the tested parser");
}

// ── BUG-163: Finder tags use FileView.setText with atomicWrites (no giant argv) ──
{
    const eco = read("MacShell/EcosystemApps.qml");
    const store = eco.slice(eco.indexOf("id: finderTagsStore"), eco.indexOf("function saveFinderTags"));
    assert.match(store, /atomicWrites:\s*true/);
    const save = fnOf(eco, "saveFinderTags");
    assert.match(save, /finderTagsStore\.setText\(/);
    assert.doesNotMatch(save, /execDetached/, "tags are not passed as one argv");
    assert.doesNotMatch(eco, /finder-tags\.XXXXXX/, "old sh/mktemp/mv race is gone");
}

// ── BUG-164: surfaces capture the focused monitor once at open, not as a live binding ──
{
    for (const [file, screens] of Object.entries({
        "MacShell/EcosystemApps.qml": ["contScreen", "tmScreen", "finderScreen"],
        "MacShell/WritingTools.qml": ["openScreen"],
        "MacShell/CaptureSuite.qml": ["toolbarScreen", "thumbScreen", "markupScreen"],
        "MacShell/QuickLook.qml": ["openScreen"],
    })) {
        const src = read(file);
        const surfaceSrc = file === "MacShell/WritingTools.qml" ? read("MacShell/WritingToolsWindow.qml") : src;
        assert.doesNotMatch(src, /screen:\s*(?:root\.)?focusedScreen\(\)/, `${file}: live focusedScreen binding remains`);
        assert.doesNotMatch(surfaceSrc, /screen:\s*(?:root\.)?focusedScreen\(\)/, `${file} surface: live focusedScreen binding remains`);
        for (const prop of screens) {
            assert.match(src, new RegExp(`property var ${prop}:`), `${file}: missing ${prop}`);
            assert.match(surfaceSrc, new RegExp(`screen: root\\.${prop}`), `${file}: ${prop} not wired to a surface`);
        }
    }
    const eco = read("MacShell/EcosystemApps.qml");
    assert.match(fnOf(eco, "openContinuity"), /contScreen = focusedScreen\(\)/);
    assert.match(fnOf(eco, "openTimeMachine"), /tmScreen = focusedScreen\(\)/);
    assert.match(fnOf(eco, "openFinder"), /finderScreen = focusedScreen\(\)/);
    const wt = read("MacShell/WritingTools.qml");
    assert.match(fnOf(wt, "openPanel"), /openScreen = focusedScreen\(\)/);
    const cap = read("MacShell/CaptureSuite.qml");
    assert.match(fnOf(cap, "openToolbar"), /toolbarScreen = focusedScreen\(\)/);
    assert.match(fnOf(cap, "showThumbnail"), /thumbScreen = focusedScreen\(\)/);
    assert.match(fnOf(cap, "openMarkup"), /markupScreen = focusedScreen\(\)/);
}

// ── BUG-165: restore uses a unique target (no nested directory, no overwrite), colour follows rc ──
{
    const eco = read("MacShell/EcosystemApps.qml");
    const arr = arrayExprAfter(eco, "tmRestoreProc.command =");
    assert.ok(arr.lastIndexOf('"sh"') > 0, "tmRestoreProc command passes argv-safe positional args");
    const snapshot = mkdtempSync(join(tmpdir(), "wave16-tm-src-"));
    const home = mkdtempSync(join(tmpdir(), "wave16-tm-home-"));
    try {
        // directory snapshot source named like the file; restore twice must create two siblings, never nest
        writeFileSync(join(snapshot, "notes.txt"), "new content");
        const destBase = join(home, "Desktop", "notes.txt.restored");
        const build = new Function("snapFilePath", "dest", `return ${arr};`);
        const run = (src, dest) => {
            const cmd = build(src, dest);
            const r = spawnSync(cmd[0], cmd.slice(1), { encoding: "utf8" });
            assert.equal(r.status, 0, `restore failed: ${r.stderr}`);
            return r.stdout.trim();
        };
        const d1 = run(join(snapshot, "notes.txt"), destBase);
        writeFileSync(join(snapshot, "notes.txt"), "second content");
        const d2 = run(join(snapshot, "notes.txt"), destBase);
        assert.equal(d1, destBase);
        assert.notEqual(d2, d1, "second restore gets a unique name");
        assert.equal(readFileSyncAbs(d1), "new content");
        assert.equal(readFileSyncAbs(d2), "second content", "first restore is not overwritten");
        // directory source: cp into missing unique target keeps one directory level (no dir/inside/ nested)
        mkdirSync(join(snapshot, "folder"));
        writeFileSync(join(snapshot, "folder", "a.txt"), "a");
        const dd = run(join(snapshot, "folder"), join(home, "Desktop", "folder.restored"));
        assert.equal(statSync(join(dd, "a.txt")).isFile(), true, "directory restored without nesting");
    } finally {
        rmSync(snapshot, { recursive: true, force: true });
        rmSync(home, { recursive: true, force: true });
    }
    assert.match(eco, /root\.tmStatusOk = true;[\s\S]*root\.tmStatusOk = false;/, "restore status colour follows exit code");
    assert.match(eco, /color: root\.tmStatusOk \? "#30D158" : "#FF453A"/, "status text uses success/error colour");
}
function readFileSyncAbs(p) { return readFileSync(p, "utf8"); }

// ── BUG-167: custom mode focus is requested without referencing the Loader-internal id from root ──
{
    const wt = read("MacShell/WritingTools.qml");
    for (const fn of ["applyMode", "startRewrite"]) {
        const body = fnOf(wt, fn);
        assert.doesNotMatch(body, /instrField\.forceActiveFocus/, `${fn} must not reference instrField across the Loader scope`);
        assert.match(body, /focusInstruction\(\)/, `${fn} requests focus through the root signal`);
    }
    assert.match(wt, /property int instrFocusRequest:\s*0/);
    const wtWin = read("MacShell/WritingToolsWindow.qml");
    const field = wtWin.slice(wtWin.indexOf("id: instrField"), wtWin.indexOf("Text {", wtWin.indexOf("id: instrField")));
    assert.match(field, /onInstrFocusRequestChanged\(\)/, "focus happens from inside the TextInput scope");
    assert.match(field, /instrField\.forceActiveFocus\(\)/);
}

// ── BUG-174/175/176: CaptureSuite defer, input mask/focus, source-size markup grab ──
{
    const cap = read("MacShell/CaptureSuite.qml");
    const exec = fnOf(cap, "executeCapture");
    assert.match(exec, /captureDefer\.restart\(\)/, "capture waits before shooting");
    assert.match(exec, /Qt\.callLater/, "one frame is allowed to pass");
    assert.match(cap, /Timer\s*\{\s*id: captureDefer\s*\n\s*interval:\s*50/, "50 ms defer timer exists");
    assert.match(cap, /root\.executeCaptureNow\(m\)/, "actual capture moved into executeCaptureNow");
    const now = fnOf(cap, "executeCaptureNow");
    assert.match(now, /bar\.shot\(/);

    // BUG-175: timer has keyboard focus None and mask = pill only
    const tb = cap.slice(cap.indexOf("id: toolbarLoader"), cap.indexOf("id: thumbLoader"));
    assert.match(tb, /WlrLayershell\.keyboardFocus:\s*root\.toolbarOpen \? WlrKeyboardFocus\.Exclusive : WlrKeyboardFocus\.None/);
    assert.doesNotMatch(tb, /root\.countdown > 0\) \? WlrKeyboardFocus\.Exclusive/);
    assert.match(tb, /mask:\s*Region\s*\{/);
    assert.match(tb, /id:\s*countdownPill/);
    assert.match(tb, /Region\s*\{[^}]*countdownPill\.x[^}]*countdownPill\.width/);

    // BUG-176: Save & Copy passes the source dimensions to grabToImage
    const saveClick = cap.slice(cap.indexOf('I18n.tr("Save & Copy")'), cap.indexOf("Rectangle {\n                            height: 28; radius: 8; width: mkClose"));
    assert.match(saveClick, /mkShot\.grabToImage\(onGrabbed,\s*Qt\.size\(root\.markupSrcW,\s*root\.markupSrcH\)\)/);
    const openMk = fnOf(cap, "openMarkup");
    assert.match(openMk, /imgDimsProc\.running = true/);
    assert.match(cap, /image-dims\.py/);
    // fixture: image-dims.py returns the PNG header dimensions
    const dir = mkdtempSync(join(tmpdir(), "wave16-dims-"));
    try {
        // tiny 2x3 PNG header (valid signature + IHDR) is enough for image-dims.py
        const png = Buffer.from("89504e470d0a1a0a0000000d4948445200000002000000030806000000", "hex");
        const p = join(dir, "x.png");
        writeFileSync(p, png);
        const r = spawnSync("python3", ["-S", "-B", join(root, "MacShell/assets/image-dims.py"), p], { encoding: "utf8" });
        assert.equal(r.status, 0);
        assert.equal(r.stdout.trim(), "2x3");
    } finally { rmSync(dir, { recursive: true, force: true }); }
    // evaluate the save callback shape with a mock grabToImage
    const seen = {};
    const mockRoot = { markupPath: "/shots/big.png", markupOutPath: p => p.replace(/\.png$/, "-markup.png"), markupSrcW: 3840, markupSrcH: 2160, closeMarkup() {} };
    const snippet = saveClick.slice(saveClick.indexOf("onClicked:") + "onClicked:".length).replace(/\/\/.*$/gm, "");
    // extract balanced onClicked body
    let depth = 0, quote = "", start = snippet.indexOf("{"), end = -1;
    for (let i = start; i < snippet.length; i++) {
        const ch = snippet[i];
        if (quote) { if (ch === "\\") { i++; continue; } if (ch === quote) quote = ""; continue; }
        if (ch === '"' || ch === "'" || ch === "`") { quote = ch; continue; }
        if (ch === "{") depth++;
        else if (ch === "}" && --depth === 0) { end = i; break; }
    }
    const body = snippet.slice(start, end + 1);
    const scope = {
        root: mockRoot,
        mkShot: { grabToImage(cb, size) { seen.size = size; cb({ saveToFile: () => true }); } },
        Qt: { size: (w, h) => ({ width: w, height: h }) },
        Quickshell: { execDetached() {} },
    };
    new Function("scope", `with (scope) ${body}`)(scope);
    assert.deepEqual(seen.size, { width: 3840, height: 2160 }, "grab targetSize is the source image size");
}

// ── BUG-183/184: DockLogic badge boundaries and single-file field codes ──
{
    const DL = lib("MacShell/DockLogic.js", ["badgeCountFor", "buildOpenFilesArgs", "buildOpenFilesInvocations"]);
    const app = (key, name) => ({ kind: "app", key, appId: key, name });
    assert.equal(DL.badgeCountFor(app("obsidian", "Obsidian"), { OBS: 5 }, {}), 0, "OBS must not badge Obsidian");
    assert.equal(DL.badgeCountFor(app("mail", "Mail"), { "Thunderbird Mail": 4 }, {}), 0, "'Thunderbird Mail' must not badge Mail");
    assert.equal(DL.badgeCountFor(app("obsidian", "Obsidian"), { obsidian: 3 }, {}), 3);
    assert.equal(DL.badgeCountFor(app("firefox", "Firefox"), { "Firefox Private Browsing": 2 }, {}), 2, "word-prefix matches stay");
    assert.equal(DL.badgeCountFor(app("mail", "Mail"), { mail: 7 }, {}), 7);
    assert.equal(DL.badgeCountFor(app("ab", "AB"), { "ab cd": 2 }, {}), 0, "partial matches need at least 4 chars");

    assert.deepEqual(DL.buildOpenFilesArgs(["app", "%f"], ["/a", "/b"]), ["app", "/a"],
        "buildOpenFilesArgs stays a flat string[] for one invocation (MacDock calls execDetached directly)");
    assert.deepEqual(DL.buildOpenFilesArgs(["app", "%u", "--flag"], ["/a", "/b"]), ["app", "/a", "--flag"]);
    assert.deepEqual(DL.buildOpenFilesArgs(["app", "%f"], ["/a"]), ["app", "/a"]);
    assert.deepEqual(DL.buildOpenFilesInvocations(["app", "%f"], ["/a", "/b"]),
        [["app", "/a"], ["app", "/b"]], "%f spawns one invocation per file");
    assert.deepEqual(DL.buildOpenFilesInvocations(["app", "%u", "--flag"], ["/a", "/b"]),
        [["app", "/a", "--flag"], ["app", "/b", "--flag"]], "%u spawns one invocation per file");
    for (const args of [DL.buildOpenFilesArgs(["app", "%f"], ["/a", "/b"]),
                        DL.buildOpenFilesArgs(["app", "%u"], ["/a", "/b"]),
                        DL.buildOpenFilesArgs(["app", "%F"], ["/a", "/b"])]) {
        assert.ok(Array.isArray(args) && args.every(x => typeof x === "string"), "buildOpenFilesArgs never nests");
    }
    assert.deepEqual(DL.buildOpenFilesArgs(["app", "%F"], ["/a", "/b"]), ["app", "/a", "/b"], "%F stays one instance");
    assert.deepEqual(DL.buildOpenFilesArgs(["app", "%U"], ["/a", "/b"]), ["app", "/a", "/b"], "%U stays one instance");
    assert.deepEqual(DL.buildOpenFilesArgs(["app"], ["/a", "/b"]), ["app", "/a", "/b"], "no file code appends all paths");
}

// ── BUG-190/191/192: QuickLook tokens + stale directory listings + symlinked folders ──
{
    const ql = read("MacShell/QuickLook.qml");
    assert.match(ql, /property int qlToken:\s*0/);
    assert.match(ql, /property int token:\s*0/, "per-run Process token");
    assert.match(ql, /function handleQlStream\(token, text\)\s*\{\s*if \(token !== root\.qlToken\) return;/);
    assert.match(fnOf(ql, "handleQlStream"), /root\.previewError = "";/, "a successful preview clears a previous error");
    assert.match(fnOf(ql, "stopQl"), /qlToken\+\+/, "stop invalidates the run token");
    assert.match(fnOf(ql, "startQl"), /token:\s*qlToken/, "the new job gets the current run token");
    // simulate stale stream ignored, valid stream resets error
    const scope = {
        root: {
            qlToken: 2, loading: true, previewData: null, previewError: "old error", fileKind: "file",
            I18n: { tr: s => s },
        },
        JSON,
    };
    // bind functions from QML into scope via extracted handleQlStream
    const fnSrc = fnOf(ql, "handleQlStream");
    const handler = new Function("root", "JSON", "I18n", `${fnSrc}; return handleQlStream;`)(scope.root, JSON, scope.root.I18n);
    handler(1, "{partial old");
    assert.equal(scope.root.previewError, "old error", "stale token ignored");
    assert.equal(scope.root.loading, true);
    handler(2, JSON.stringify({ ok: true, text: "fresh", kind: "file" }));
    assert.equal(scope.root.loading, false);
    assert.equal(scope.root.previewError, "", "success resets error");
    assert.equal(scope.root.previewData.text, "fresh");

    const eco = read("MacShell/EcosystemApps.qml");
    for (const [comp, done, field] of [["tmDirComp", "finishTmDir", "tmFiles"], ["fnCurComp", "finishFinderCur", "finderCurItems"], ["fnParComp", "finishFinderPar", "finderParentItems"]]) {
        const block = eco.slice(eco.indexOf(`id: ${comp}`), eco.indexOf("    }", eco.indexOf(`id: ${comp}`) + 100));
        assert.match(block, /property int runToken:\s*0/, `${comp} has a per-run token`);
        assert.match(block, new RegExp(`${done}\\(`));
        assert.match(fnOf(eco, done), new RegExp(`if \\(token !== root\\.\\w+Token\\) return;`), `${done} ignores stale runs`);
    }
    assert.match(fnOf(eco, "finishTmDir"), /DockLogic\.parseFolderListing\(text, path\)/, "uses the run's own targetPath");
    assert.ok(eco.includes("%T@\\\\t%Y\\\\t%f"), "find uses %Y (target type) for symlinked folders");
    assert.ok(!eco.includes("%T@\\\\t%y\\\\t%f"), "old %y symlink type gone");
    assert.match(eco, /-xtype d/, "parent listing includes symlinked directories");
    // filesystem fixture: symlink to a directory is reported as a directory by parseFolderListing with %Y
    const dir = mkdtempSync(join(tmpdir(), "wave16-eco-"));
    try {
        mkdirSync(join(dir, "real"));
        writeFileSync(join(dir, "file.txt"), "x");
        symlinkSync(join(dir, "real"), join(dir, "linkdir"));
        const find = spawnSync("sh", ["-c", "cd \"$1\" 2>/dev/null || exit 0; find . -maxdepth 1 -mindepth 1 -printf '%T@\\t%Y\\t%f\\n'", "sh", dir], { encoding: "utf8" });
        assert.equal(find.status, 0);
        const DL = lib("MacShell/DockLogic.js", ["parseFolderListing"]);
        const items = DL.parseFolderListing(find.stdout, dir);
        assert.equal(items.find(i => i.name === "linkdir").isDir, true, "symlinked folder appears as directory");
        assert.equal(items.find(i => i.name === "file.txt").isDir, false);
    } finally { rmSync(dir, { recursive: true, force: true }); }
}

// ── BUG-193: ShellAiFastPath parses duration chunks after idioms and rejects numeric labels ──
{
    const SA = lib("MacShell/ShellAiFastPath.js", ["parse"]);
    assert.deepEqual(SA.parse("timer eine stunde 30 minuten"), { tool: "start_timer", args: { minutes: 90 } });
    assert.deepEqual(SA.parse("timer eine stunde und 30 minuten"), { tool: "start_timer", args: { minutes: 90 } });
    assert.deepEqual(SA.parse("timer anderthalb stunden 20 minuten"), { tool: "start_timer", args: { minutes: 110 } });
    assert.deepEqual(SA.parse("timer eine stunde 30 minuten tee"), { tool: "start_timer", args: { minutes: 90, label: "tee" } });
    assert.deepEqual(SA.parse("timer 1 stunde und 30 minuten"), { tool: "start_timer", args: { minutes: 90 } });
    assert.equal(SA.parse("timer 5 min 30"), null, "unparsed numeric remainder is rejected as a label");
    assert.equal(SA.parse("timer 5 min 30 foo"), null);
}

// ── BUG-196: stale loaded snapshot is dropped when tvMode is false ──
{
    const TM = lib("MacShell/TvMode.js", ["normalizeSaved", "enter", "exit", "savedForLoad", "snapshot"]);
    const staleRaw = { barHeight: 34, uiScaleAuto: true, uiScaleManual: 1.1, dockIconSize: 52 };
    const loaded = TM.normalizeSaved(staleRaw);
    const current = { barHeight: 28, uiScaleAuto: true, uiScaleManual: 1.0, dockIconSize: 52 };
    const patch = TM.enter(loaded, current, 1.5, 80);
    assert.equal(patch.tvMode, true);
    assert.equal(patch.uiScaleManual, 1.5, "TV scale is applied even with a stale saved snapshot");
    assert.equal(patch.dockIconSize, 80, "TV dock icon size is applied");
    assert.deepEqual(patch.tvModeSavedDesktop, current, "fresh snapshot of the current desktop is stored instead of stale");
    assert.equal(TM.savedForLoad(false, staleRaw), null);
    assert.deepEqual(TM.savedForLoad(true, staleRaw), staleRaw);
    assert.equal(TM.normalizeSaved(staleRaw, false), null);
    // a live saved snapshot (created by enter) is still honored on a double activation
    const first = TM.enter(null, current, 2.0, 80);
    const second = TM.enter(first.tvModeSavedDesktop, { barHeight: 28, uiScaleAuto: false, uiScaleManual: 1.5, dockIconSize: 90 }, 1.5, 60);
    assert.deepEqual(second.tvModeSavedDesktop, current);
    assert.equal(second.uiScaleManual, undefined);
}

console.log("test_hillclimb_wave16_eco_writing: ok");
