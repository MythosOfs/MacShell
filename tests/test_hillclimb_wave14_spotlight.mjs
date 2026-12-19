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

// ── BUG-148: provider crash / JSON error resets query so retyping retries ──
{
    assert.match(content, /sc\.providerFailed = true/, "JSON parse error must flag providerFailed");
    assert.match(content, /onExited:\s*\(exitCode,\s*exitStatus\)\s*=>/, "providerProc must inspect exitCode/exitStatus");
    assert.match(content, /if\s*\(crashed && sc\.runFor === sc\.query\)\s*sc\.query = "";/,
        "crashed provider must clear query so retyping retries");
    assert.match(content, /if\s*\(sc\.query\.length >= 2 && sc\.runFor !== sc\.query\)\s*\{\s*debounce\.restart\(\);\s*return;\s*\}/,
        "newer typed query must still restart even after previous crash");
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

// ── BUG-150: contentDirs splits on newline only (commas and colons preserved) ──
{
    const parseContentDirs = new Function(`return (${qmlFunction(content, "parseContentDirs")});`)();
    assert.deepEqual(parseContentDirs("~/a:b"), ["~/a:b"]);
    assert.deepEqual(parseContentDirs("~/a,b"), ["~/a,b"]);
    assert.deepEqual(parseContentDirs("~/a, b\n~/c:d\r\n  \n~/Notes"), ["~/a, b", "~/c:d", "~/Notes"]);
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
