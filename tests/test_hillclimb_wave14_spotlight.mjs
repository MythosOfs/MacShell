// Regression tests for Hillclimb Wave 14 — SpotlightContent.qml & SpotlightPanel.qml (BUG-147..151, PERF-108).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const content = readFileSync(new URL("../MacShell/SpotlightContent.qml", import.meta.url), "utf8");
const panel = readFileSync(new URL("../MacShell/SpotlightPanel.qml", import.meta.url), "utf8");
const chipRow = readFileSync(new URL("../MacShell/SpChipRow.qml", import.meta.url), "utf8");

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

// ── BUG-147: semantic search starts before stale-provider early return ──
{
    const itemsSrc = qmlFunction(content, "items");
    const calls = [];
    const sc = {
        request: (q) => calls.push(["provider", q]),
        semanticWanted: (q) => q.split(/\s+/).length >= 3,
        semanticQueryOf: (q) => q.replace(/^~\s+/, ""),
        requestSemantic: (q) => calls.push(["semantic", q]),
        semanticItems: () => [],
    };
    const items = new Function("Qt", "sc", "I18n", "resultsFor", "rows",
        `return (${itemsSrc});`)(
        { callLater: (fn, arg) => fn(arg) },
        sc,
        { tr: (s) => s },
        "old",
        [{ kind: "bookmark", title: "Old" }],
    );
    const out = items("unrelated three words", []);
    assert.deepEqual(out, [], "unrelated stale provider rows still return empty");
    assert.deepEqual(calls, [["provider", "unrelated three words"], ["semantic", "unrelated three words"]],
        "semantic request must fire immediately in parallel before early return");
}

// ── BUG-148: provider exitStatus uses 0 (not Process.NormalExit) and never loops on crash ──
{
    assert.ok(!content.includes("Process.NormalExit"), "Process.NormalExit is undefined in Quickshell and causes an infinite spawn loop");
    assert.match(content, /exitStatus !== 0/, "providerProc must compare exitStatus against numeric 0");
    assert.match(content, /sc\.providerFailed = true/, "JSON parse error must flag providerFailed");
    assert.match(content, /if\s*\(crashed && sc\.runFor === sc\.query\)\s*sc\.failedFor = sc\.runFor;/,
        "crashed provider must record failedFor without clearing query");
    assert.match(content, /if\s*\(sc\.query\.length >= 2 && sc\.runFor !== sc\.query\)\s*\{\s*debounce\.restart\(\);\s*return;\s*\}/,
        "newer typed query must still restart even after previous crash");

    const reqSrc = qmlFunction(content, "request");
    function makeReqCtx() {
        const s = { query: "", providerFailed: false, failedFor: "", hits: [], rows: [], resultsFor: "", restarts: 0, stops: 0 };
        const debounce = { restart() { s.restarts++; }, stop() { s.stops++; } };
        const fn = new Function("s", "debounce",
            `return (${reqSrc.replace(/\b(query|providerFailed|failedFor|hits|rows|resultsFor)\b/g, "s.$1")});`)(s, debounce);
        return { s, fn };
    }
    const ctx = makeReqCtx();
    ctx.fn("hello", true);
    assert.equal(ctx.s.restarts, 1, "first query starts provider");
    ctx.s.failedFor = "hello";
    ctx.fn("hello", true);
    assert.equal(ctx.s.restarts, 1, "binding re-eval must NOT auto-retry a crashed query");
    ctx.fn("hello", false);
    assert.equal(ctx.s.restarts, 2, "explicit non-binding retry must re-run a crashed query");
    assert.equal(ctx.s.failedFor, "", "retry clears failedFor");
    ctx.s.failedFor = "hello";
    ctx.fn("hell", true);
    ctx.fn("hello", true);
    assert.equal(ctx.s.restarts, 4, "retyping a different prefix and back retries cleanly");
}

// ── BUG-149: set_dnd off does not cancel a non-DND focus mode ──
{
    const runActionSrc = qmlFunction(content, "runAction");
    function makeRunner(focusActiveId) {
        const calls = [];
        const bar = {
            focusActiveId,
            setFocusMode: (id, isAuto) => calls.push([id, isAuto]),
        };
        const fn = new Function("bar", "I18n", "Hyprland", "focusWindow", "clampNum",
            `return (${runActionSrc});`)(
            bar, { tr: (s) => s }, { toplevels: { values: [] } }, () => {}, () => null,
        );
        return { fn, calls };
    }
    const work = makeRunner("work");
    const msgWork = work.fn({ tool: "set_dnd", args: { on: false } });
    assert.deepEqual(work.calls, [], "set_dnd off must not end Work focus");
    assert.ok(msgWork.includes("work"), `message should explain active focus: ${msgWork}`);

    const sleep = makeRunner("sleep");
    sleep.fn({ tool: "set_dnd", args: { on: false } });
    assert.deepEqual(sleep.calls, [], "set_dnd off must not end Sleep focus");

    const dnd = makeRunner("dnd");
    const msgDnd = dnd.fn({ tool: "set_dnd", args: { on: false } });
    assert.deepEqual(dnd.calls, [["", false]], "set_dnd off must end active DND");
    assert.ok(msgDnd.includes("Off"));

    const turnOn = makeRunner("work");
    turnOn.fn({ tool: "set_dnd", args: { on: true } });
    assert.deepEqual(turnOn.calls, [["dnd", false]], "set_dnd on still activates DND");
}

// ── BUG-150: contentDirs splits on commas and newlines (NOT ':'), preserving colon paths and SettingsWindow input ──
{
    const parseContentDirs = new Function("reDirsSplit", `return (${qmlFunction(content, "parseContentDirs")});`)(new Function(`return ${content.match(/readonly property var reDirsSplit: (\/.+\/)\s*$/m)[1]};`)());
    assert.deepEqual(parseContentDirs("~/Documents, ~/Notes, ~/Work"), ["~/Documents", "~/Notes", "~/Work"]);
    assert.deepEqual(parseContentDirs("~/2026:Notes"), ["~/2026:Notes"]);
    assert.deepEqual(parseContentDirs("~/2026:Notes, ~/Work:A\n~/Docs\r\n  \n~/Journal"), ["~/2026:Notes", "~/Work:A", "~/Docs", "~/Journal"]);
    assert.deepEqual(parseContentDirs([" ~/x:1 ", "", "~/y,2"]), ["~/x:1", "~/y,2"]);
    assert.ok(!content.includes("split(/[,:\\n]/)"), "legacy [,:\\n] split must be gone");
}

// ── BUG-151: clip drag drop test uses spot local coordinates (scale-aware) ──
{
    assert.ok(panel.includes("var s = mapToItem(spot, mouse.x, mouse.y);"),
        "clip drag drop must map pointer into spot local coords");
    assert.ok(panel.includes("var out = s.x < 0 || s.x > spot.width || s.y < 0 || s.y > spot.height;"),
        "outside check must compare local coords against spot width/height");
    assert.ok(!panel.includes("p.x < spot.x || p.x > spot.x + spot.width"),
        "unscaled spot.x/width check must be removed");
}

// ── BUG-222 & PERF-108 structural checks ──
{
    assert.ok(!chipRow.includes("!c.on"), "SpChipRow must not read stale delegate c.on binding");
    assert.ok(chipRow.includes("chip.id !== current"), "SpChipRow must compare chips[i].id with current");
    assert.ok(panel.includes("ListModel { id: resModel }"), "results must use keyed ListModel");
    assert.ok(panel.includes("model: resModel"), "results Repeater must bind to resModel");
}

console.log("hillclimb wave14 spotlight ok");
