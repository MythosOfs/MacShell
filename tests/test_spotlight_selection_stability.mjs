// The action panel and the chosen row must stay on their result while providers add rows.
// Runs the real Spotlight block of MacBarScreen.qml on mocks.   node tests/test_spotlight_selection_stability.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/MacBarScreen.qml", import.meta.url), "utf8");
function block(marker) {
    const at = src.indexOf(marker);
    if (at < 0) return "";
    const from = src.indexOf("{", marker.includes("(") ? src.indexOf(")", at) : at);
    let i = from + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(from, i);
}
const FNS = ["spMove", "spOpenActions", "spCloseActions", "spMoveAction", "spRunAction", "spRowKey", "spFollowRow"];

function ui(rows, mode = "home") {
    const ran = [];
    const s = {
        spMode: mode, spQuery: "x", spScope: "all", spExpanded: {}, spActionOpen: false, spActionSel: 0, spActionArmed: "", spEmojiForActions: null,
        spActionTarget: null, spSelKey: "", spFollowing: false, armed: "", pop: "spotlight",
        MenuBar: { spotHomeQuery: () => "" }, barScreenshotSearch: {},
        barRef: { homeQueryEffects() {}, isScreenshotQuery: () => false, spotContent: null },
        spotActionsFor: (it) => !it ? [] : [
            { id: "trash", destructive: true, run: () => ran.push(`trash ${it.filePath}`) },
            { id: "open", run: () => ran.push(`open ${it.filePath}`) }],
    };
    let sel = 0, results = rows, query = "x";
    const run = (body, args = [], vals = []) => new Function("s", ...args, `with (s) ${body}`)(s, ...vals);
    Object.defineProperty(s, "spSel", { get: () => sel, set(v) { if (v !== sel) { sel = v; run(block("onSpSelChanged:") || "{}"); } } });
    Object.defineProperty(s, "spResults", { get: () => results, set(v) { results = v; run(block("onSpResultsChanged:") || "{}"); } });
    Object.defineProperty(s, "spQuery", { get: () => query, set(v) { if (v !== query) { query = v; run(block("onSpQueryChanged:")); } } });
    Object.defineProperty(s, "spActionItems", { get: () => run(block("readonly property var spActionItems:")) });
    for (const f of FNS) {
        const at = src.indexOf(`function ${f}(`);
        if (at < 0) continue;
        const params = src.slice(src.indexOf("(", at) + 1, src.indexOf(")", at)).split(",").map((x) => x.trim()).filter(Boolean);
        s[f] = (...a) => run(block(`function ${f}(`), params, a);
    }
    return { s, ran };
}
const A = { filePath: "/A" }, B = { filePath: "/B" }, C = { filePath: "/C" };

{   // armed trash on A, then B lands above A: the confirming Return must never reach B
    const { s, ran } = ui([A]);
    s.spOpenActions();
    s.spRunAction(0);
    s.spResults = [B, A];
    s.spRunAction(0);
    assert.deepEqual(ran, ["trash /A"]);
}
{   // the target's row disappears: still A
    const { s, ran } = ui([A, B]);
    s.spOpenActions();
    s.spResults = [B];
    s.spRunAction(1);
    assert.deepEqual(ran, ["open /A"]);
}
{   // typing with the panel open leaves the old target behind
    const { s } = ui([A]);
    s.spOpenActions();
    s.spQuery = "xy";
    assert.equal(s.spActionOpen, false);
}
{   // a chosen row keeps the selection, also across several landings and via row 0
    const { s } = ui([A, B]);
    s.spMove(1);
    s.spResults = [C, A, { ...B }];
    assert.equal(s.spSel, 2);
    s.spResults = [B, A];
    assert.equal(s.spSel, 0);
    s.spResults = [C, A, B];
    assert.equal(s.spSel, 2);
}
{   // nothing chosen: the top hit stays selected; a new query forgets the choice
    const { s } = ui([A]);
    s.spResults = [B, A];
    assert.equal(s.spSel, 0);
    s.spMove(1);
    s.spQuery = "xy"; s.spSel = 0;
    s.spResults = [C, B, A];
    assert.equal(s.spSel, 0);
}
{   // equal titles: the row already selected wins over an earlier twin; a removed row leaves the index
    const { s } = ui([{ title: "W" }, { title: "W" }, { title: "Z" }]);
    s.spMove(1);
    s.spResults = [{ title: "W" }, { title: "W" }];
    assert.equal(s.spSel, 1);
    const clip = ui([{ id: "3", title: "same" }, { id: "2", title: "same" }, { id: "1", title: "same" }], "clip").s;
    clip.spMove(1);
    clip.spResults = [{ id: "3", title: "same" }, { id: "1", title: "same" }];
    assert.equal(clip.spSel, 1);
    clip.spResults = [{ id: "4", title: "same" }, { id: "3", title: "same" }, { id: "1", title: "same" }];
    assert.equal(clip.spSel, 2);
}
console.log("spotlight selection stability: ok");
