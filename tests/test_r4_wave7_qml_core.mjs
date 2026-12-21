// R4-Wave 7 (Item 552): QML-Core regressions — MacBar ccLayout free cells, MenuBar prototype pollution,
// CaptureSuite thumbnail hover reset + Esc countdown cancel, QuickLook undefined->bool warning.
import assert from "node:assert/strict";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import vm from "node:vm";
import { qmlSource } from "./qml_source.mjs";

const ROOT = new URL("..", import.meta.url).pathname;
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

function lift(src, name, indent = "    ", env = {}) {
    const m = src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([^\\n}]*)\\}`))
        || src.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n${indent}\\}`));
    assert.ok(m, `${name}() must exist`);
    const params = m[1].split(",").map((s) => s.trim()).filter(Boolean);
    return new Function(...Object.keys(env), `return function(${params.join(",")}) {${m[2]}\n}`)(...Object.values(env));
}

// ── 1. R4-BUG-050: MacBar ccLayout `free` uses the flat occ map (y * 4096 + x) ──
{
    const bar = qmlSource("MacBar.qml");
    assert.doesNotMatch(bar, /occ\[[^\]]+\]\s*\[[^\]]+\]/, "ccLayout must not index occ two-dimensionally");
    const catalog = {
        wifi: { id: "wifi", w: 2, h: 1 }, bluetooth: { id: "bluetooth", w: 2, h: 1 },
        airplane: { id: "airplane", w: 1, h: 1 }, focus: { id: "focus", w: 2, h: 1 },
        nightshift: { id: "nightshift", w: 1, h: 1 }, keepawake: { id: "keepawake", w: 1, h: 1 },
        gaming: { id: "gaming", w: 2, h: 1 }, record: { id: "record", w: 2, h: 1 },
        nowplaying: { id: "nowplaying", w: 2, h: 2 }, display: { id: "display", w: 4, h: 1 },
        sound: { id: "sound", w: 4, h: 1 }, kbbacklight: { id: "kbbacklight", w: 4, h: 1 },
        mirroring: { id: "mirroring", w: 2, h: 1 }, airdrop: { id: "airdrop", w: 1, h: 1 },
        stagemanager: { id: "stagemanager", w: 1, h: 1 },
    };
    const ccLayout = lift(bar, "ccLayout", "    ", {
        ccPos: [],
        ccDef: (id) => catalog[id] || null,
        ccMaxRows: 8,
        ccCellH: 66,
        ccGap: 6,
        ccSliderGap: 10,
    });
    // display 4x1 + sound 4x1 + airdrop 1x1 = exactly 9 occupied cells, extra=1 -> 4 grid rows (16 cells)
    const plan = ccLayout(["display", "sound", "airdrop"], 1, []);
    const occupied = new Set();
    for (const it of plan.items)
        for (let y = it.row; y < it.row + it.h; y++)
            for (let x = it.col; x < it.col + it.w; x++) occupied.add(`${y}:${x}`);
    assert.equal(occupied.size, 9, "the layout occupies exactly 9 cells");
    assert.equal(plan.gridRows, plan.rows + 1, "extra adds one grid row");
    const cells = plan.gridRows * 4;
    assert.equal(plan.free.length, cells - 9, `free must be gridRows*4 - occupied (${cells - 9})`);
    for (const f of plan.free) {
        assert.ok(f.col >= 0 && f.col < 4, `free col ${f.col} must be 0 <= x < 4`);
        assert.ok(f.row >= 0 && f.row < plan.gridRows, `free row ${f.row} inside gridRows`);
        assert.ok(!occupied.has(`${f.row}:${f.col}`), `occupied cell (${f.row},${f.col}) reported as free`);
    }
}

// ── 2. R4-BUG-051: MenuBar.hideableBarItem uses hasOwnProperty (prototype keys return null) ──
{
    const src = read("MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "");
    const ctx = vm.createContext({ URL, encodeURI, decodeURIComponent });
    vm.runInContext(src, ctx, { filename: "MenuBar.js" });
    const hideable = ctx.hideableBarItem;
    for (const bad of ["constructor", "toString", "__proto__", "hasOwnProperty", "valueOf"])
        assert.equal(hideable(bad), null, `hideableBarItem(${JSON.stringify(bad)}) must be null`);
    assert.equal(hideable("doesNotExist"), null);
    assert.equal(hideable("clock").kind, "barWidget");
    assert.equal(hideable("clock").id, "clock");
    assert.equal(hideable("tray").kind, "prop");
    assert.equal(hideable("tray").prop, "showTray");
    assert.equal(hideable("ccPinned").kind, "pinned");
    assert.equal(hideable("battery").prop, "showBattery");
}

const HAS_QS = spawnSync("which", ["qs"], { encoding: "utf8" }).status === 0;

function transformPanels(src) {
    const lines = src.split("\n");
    let panelIndent = null;
    const out = [];
    for (const line of lines) {
        const m = line.match(/^(\s*)(?:sourceComponent:\s*)?PanelWindow\s*\{/);
        if (m) {
            panelIndent = m[1].length;
            out.push(line.replace(/PanelWindow\s*\{/, "FloatingWindow {"));
            continue;
        }
        if (panelIndent !== null) {
            const ind = (line.match(/^\s*/) || [""])[0].length;
            if (line.trim() !== "" && ind <= panelIndent) panelIndent = null;
            else if (ind === panelIndent + 4 && /^\s*(anchors\b|exclusionMode\s*:|WlrLayershell\.)/.test(line)) continue;
        }
        out.push(line);
    }
    return out.join("\n");
}

function runHeadlessShell(dirTag, copyFiles, harness) {
    assert.ok(HAS_QS, "qs (Quickshell) not installed");
    const td = mkdtempSync(join(tmpdir(), `r4w7-${dirTag}-`));
    try {
        const home = join(td, "h");
        const cfg = join(td, "c");
        const proj = join(td, "p");
        const run = join(td, "r");
        for (const d of [home, cfg, proj, join(home, ".cache"), join(home, ".local/state")])
            mkdirSync(d, { recursive: true });
        mkdirSync(run, { recursive: true, mode: 0o700 });
        cpSync(join(ROOT, "MacShell"), proj, { recursive: true, dereference: true });
        for (const copyFile of copyFiles)
            writeFileSync(join(proj, copyFile), transformPanels(read(`MacShell/${copyFile}`)));
        writeFileSync(join(proj, "shell.qml"), harness);
        const env = { ...process.env };
        for (const k of ["WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK"]) delete env[k];
        Object.assign(env, {
            HOME: home,
            XDG_CONFIG_HOME: cfg,
            XDG_CACHE_HOME: join(home, ".cache"),
            XDG_STATE_HOME: join(home, ".local/state"),
            XDG_RUNTIME_DIR: run,
            QT_QPA_PLATFORM: "offscreen",
            QT_QUICK_BACKEND: "software",
            QT_FORCE_STDERR_LOGGING: "1",
        });
        const res = spawnSync("qs", ["-p", proj], { env, encoding: "utf8", timeout: 20000 });
        return {
            status: res.status,
            signal: res.signal,
            stdout: res.stdout || "",
            stderr: res.stderr || "",
            out: `${res.stdout || ""}\n${res.stderr || ""}`,
        };
    } finally {
        rmSync(td, { recursive: true, force: true });
    }
}

// ── 3. R4-BUG-040/041: CaptureSuite hover reset on dismiss + Esc cancels countdown ──
// ── 4. QuickLook 100x open/close with previewData without text -> 0 undefined->bool warnings ──
{
    if (HAS_QS) {
        const harness = `import QtQuick
import Quickshell
import QtTest
ShellRoot {
    id: shell
    CaptureSuite { id: cs }
    QuickLook { id: ql }
    TestEvent { id: keySender }
    property int steps: 0
    property bool csKeyed: false
    property bool qlDone: false
    function maybeFinish() {
        if (!csKeyed || !qlDone) return;
        Qt.callLater(function() {
            console.log("CS_DONE " + JSON.stringify({ hover: cs.thumbHovered, countdown: cs.countdown }));
            Qt.quit();
        });
    }
    Timer {
        interval: 5; running: true; repeat: false
        onTriggered: {
            cs.showThumbnail("/tmp/r4w7-thumb.png");
            cs.thumbHovered = true;
            cs.dismissThumbnail();
            console.log("CS_HOVER " + cs.thumbHovered);
            cs.delaySecs = 5;
            cs.runCapture("screen");
            console.log("CS_COUNTDOWN_START " + cs.countdown);
            cs.toolbarScreen = null;
            keyClickTimer.restart();
            qlTimer.restart();
        }
    }
    Timer {
        id: keyClickTimer; interval: 5; repeat: false
        onTriggered: {
            var ok = keySender.keyClick(Qt.Key_Escape, Qt.NoModifier, 10);
            console.log("CS_KEY " + ok + " " + cs.countdown);
            shell.csKeyed = true;
            shell.maybeFinish();
        }
    }
    Timer {
        id: qlTimer; interval: 1; repeat: true
        onTriggered: {
            if (shell.steps === 0) {
                ql.filePath = "/tmp/r4w7-quicklook.txt";
                ql.fileKind = "text";
                ql.previewData = { ok: true, kind: "text" };
                ql.open = true;
                shell.steps = 1;
                qlTimer.interval = 5;
                return;
            }
            if (shell.steps === 1) {
                shell.steps = 2;
                qlTimer.interval = 1;
                return;
            }
            for (var i = 0; i < 20 && shell.steps <= 200; i++) {
                ql.previewData = { ok: true, kind: "text" };
                ql.open = !ql.open;
                shell.steps++;
            }
            if (shell.steps > 200) {
                qlTimer.stop();
                console.log("QL_DONE 100");
                shell.qlDone = true;
                shell.maybeFinish();
            }
        }
    }
    Timer { interval: 12000; running: true; onTriggered: { console.log("TIMEOUT"); Qt.quit(); } }
}
`;
        const r = runHeadlessShell("capture-ql", ["CaptureSuite.qml", "QuickLook.qml"], harness);
        assert.equal(r.status, 0, `headless CaptureSuite/QuickLook qs -p failed (rc=${r.status}, sig=${r.signal}):\n${r.out}`);
        assert.match(r.out, /CS_HOVER false/, `dismissThumbnail must reset thumbHovered:\n${r.out}`);
        assert.match(r.out, /CS_COUNTDOWN_START 5/, `countdown must start:\n${r.out}`);
        assert.match(r.out, /CS_KEY true 0/, `Esc must cancel countdown to 0:\n${r.out}`);
        assert.match(r.out, /CS_DONE \{"hover":false,"countdown":0\}/, `unexpected final state:\n${r.out}`);
        assert.match(r.out, /QL_DONE 100/, `missing completion marker:\n${r.out}`);
        const warnings = (r.out.match(/Unable to assign/g) || []).length;
        const stderrWarnings = (r.stderr.match(/Unable to assign/g) || []).length;
        assert.equal(warnings, 0, `QuickLook emitted ${warnings} "Unable to assign" warning(s):\n${r.out.slice(-4000)}`);
        assert.equal(stderrWarnings, 0, `QuickLook emitted ${stderrWarnings} "Unable to assign" warning(s) on stderr`);
    } else {
        console.log("test_r4_wave7_qml_core: qs missing, skipping capture/quicklook headless tests");
    }
}

console.log("test_r4_wave7_qml_core: ok");
