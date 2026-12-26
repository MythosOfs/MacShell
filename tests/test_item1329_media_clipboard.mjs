import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");
const M = new Function(`${read("MacShell/MenuBar.js").replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { pickPlayer, playerPickFor };`)();

const PAUSED = 2;
const player = (name, state) => ({
    dbusName: `org.mpris.MediaPlayer2.${name}`,
    isPlaying: state === "play",
    playbackState: { play: 1, pause: PAUSED, stop: 0 }[state],
});
const shown = (players, pick) => M.pickPlayer(players, pick, PAUSED, { name: "" })?.dbusName.split(".")[3] ?? null;

{
    const a = player("a", "pause");
    const b = player("b", "play");
    const pick = M.playerPickFor([a, b], a.dbusName);
    assert.equal(shown([a, b], pick), "a");
    assert.equal(shown([a, player("b", "pause")], pick), "a");
    assert.equal(shown([a, player("b", "play")], pick), "b", "a player that paused and restarted counts as newly started");
}

{
    const a = player("a", "pause");
    const pick = M.playerPickFor([a], a.dbusName);
    assert.equal(shown([player("a", "play")], pick), "a", "the picked player may start itself");
    assert.equal(pick.name, a.dbusName);
}

const backendPath = new URL("../MacShell/MacBarSpotlightBackend.qml", import.meta.url).pathname;
const child = String.raw`
const fs = require("node:fs");
const src = fs.readFileSync(process.env.CLIP_BACKEND, "utf8");
const start = src.indexOf("    function clipWhen(ts) {");
if (start < 0) throw new Error("clipWhen not found");
let depth = 0, end = -1;
for (let i = src.indexOf("{", start); i < src.length; i++) {
    if (src[i] === "{") depth++;
    else if (src[i] === "}") {
        depth--;
        if (depth === 0) { end = i + 1; break; }
    }
}
if (end < 0) throw new Error("clipWhen end not found");
const fnSource = src.slice(start, end) + "\nreturn clipWhen;";
class FixedDate extends Date {
    constructor(...args) { if (args.length === 0) super(2026, 2, 30, 12, 0, 0); else super(...args); }
}
const Qt = {
    formatDateTime: (d, fmt) => {
        const two = (n) => String(n).padStart(2, "0");
        return fmt === "HH:mm" ? two(d.getHours()) + ":" + two(d.getMinutes())
                               : (d.getHours() % 12 || 12) + ":" + two(d.getMinutes()) + " " + (d.getHours() < 12 ? "am" : "pm");
    },
};
const I18n = {
    tr: (s) => ({ arg: (v) => String(s).replace("%1", String(v)) }),
    locale: () => ({ toString: () => "29 Mar" }),
};
const barCtx = { use24h: true };
const clipWhen = new Function("Qt", "I18n", "barCtx", "Date", fnSource)(Qt, I18n, barCtx, FixedDate);
const yesterday = new Date(2026, 2, 29, 9, 5, 0).getTime() / 1000;
const today = new Date(2026, 2, 30, 8, 0, 0).getTime() / 1000;
console.log(JSON.stringify({ yesterday: clipWhen(yesterday), today: clipWhen(today) }));
`;
const res = spawnSync(process.execPath, ["-e", child], {
    env: { ...process.env, TZ: "Europe/Berlin", CLIP_BACKEND: backendPath },
    encoding: "utf8",
});
assert.equal(res.status, 0, res.stderr);
const labels = JSON.parse(res.stdout);
assert.equal(labels.yesterday, "Copied Yesterday, 09:05", "the day after spring-forward still says Yesterday");
assert.equal(labels.today, "Copied 08:00");

console.log("ok item 1329 media/clipboard");
