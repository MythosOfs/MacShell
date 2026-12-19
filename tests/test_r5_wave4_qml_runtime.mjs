// R5-Wave 4 (Item 557): secondary QML runtime — ClockWidget 30 Hz -> 1 Hz with render-thread tick
// interpolation, atomic MacWidgets FileViews, MissionControl on the shared hub + async wallpaper
// decode, the remaining synchronous image decodes, and the last non-AI qmllint [missing-property]
// warnings. Pure source/AST-shape checks: no QML engine, no display, runs in milliseconds.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

const ROOT = new URL("..", import.meta.url).pathname;
const read = (rel) => readFileSync(join(ROOT, rel), "utf8");

// The body of the item that owns `owner` (e.g. `Image {` / `Connections {`): a naive brace matcher
// that is exact enough for these flat QML blocks and keeps the assertions scoped.
function block(src, startIndex) {
    const open = src.indexOf("{", startIndex);
    assert.ok(open > 0, "block must open with a brace");
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        const c = src[i];
        if (c === "{") depth++;
        else if (c === "}") {
            depth--;
            if (depth === 0) return src.slice(open + 1, i);
        }
    }
    throw new Error("unbalanced braces");
}

// every `Image { ... }` block that matches `predicate` on its own source line
function imageBlocksWith(src, needle) {
    const out = [];
    const re = /(^|\n)[ \t]*Image\s*\{/g;
    let m;
    while ((m = re.exec(src))) {
        const start = m.index + m[0].length - 1;
        const body = block(src, start);
        if (!body.includes(needle)) continue;
        out.push(body);
    }
    return out;
}

// ── 1. ClockWidget: 30 Hz JS timer -> 1 Hz + render-thread interpolation ──
test("R5-WAVE4 ClockWidget: 1 Hz timer, minuteKey-driven displayTime, Behavior on opacity", () => {
    const src = read("MacShell/ClockWidget.qml");

    const intervals = [...src.matchAll(/\binterval:\s*(\d+)/g)].map((m) => Number(m[1]));
    assert.ok(intervals.length > 0, "ClockWidget must still drive its hands from a Timer");
    for (const ms of intervals)
        assert.ok(ms >= 1000, `every ClockWidget timer must tick at <= 1 Hz (found ${ms} ms)`);

    // minuteKey: the minute is extracted into its own key, and displayTime follows the once-a-minute text
    assert.match(src, /readonly property string minuteKey:/, "minuteKey must exist");
    assert.match(src, /onMinuteKeyChanged:\s*w\.syncMinute\(\)/, "the minute text must be refreshed on minuteKey changes only");
    assert.match(src, /readonly property string displayTime:\s*\n?\s*preview \? previewTime : w\.liveTime/,
        "displayTime must read the cached per-minute text, not recompute from `now`");
    assert.doesNotMatch(src, /liveTime:\s*\{[\s\S]{0,200}w\.now/, "liveTime must not be a live binding over `now`");

    // ticks glide on the render thread instead of being re-evaluated 30x per second
    const ticks = src.slice(src.indexOf("model: 60"));
    assert.match(ticks, /Behavior on opacity\s*\{\s*NumberAnimation\s*\{\s*duration:\s*950;\s*easing\.type:\s*Easing\.Linear\s*\}\s*\}/,
        "tick delegates must interpolate opacity with a 950 ms linear NumberAnimation");
});

// ── 2. MacWidgets: both writing FileViews are atomic ──
test("R5-WAVE4 MacWidgets: atomicWrites on settings.json and weather-cache.json", () => {
    const src = read("MacShell/MacWidgets.qml");
    for (const file of ["settings.json", "weather-cache.json"]) {
        const i = src.indexOf(`+ "/${file}"`);
        assert.ok(i > 0, `${file} FileView must exist`);
        const start = src.lastIndexOf("FileView", i);
        const body = block(src, start);
        assert.match(body, /atomicWrites:\s*true/, `${file} FileView must set atomicWrites: true`);
    }
});

// ── 3. MissionControl: shared hub instead of a second Hyprland listener + async wallpaper ──
test("R5-WAVE4 MissionControl: hub.hyprRawEvent listener and async space thumbnail", () => {
    const src = read("MacShell/MissionControl.qml");

    assert.match(src, /function onHyprRawEvent\(name, data\)/, "MissionControl must consume the shared hub signal");
    assert.match(src, /target:\s*root\.hasHyprHub \? root\.hub : null/, "the primary listener must target hub.hyprRawEvent");
    assert.match(src, /target:\s*root\.hasHyprHub \? null : Hyprland/, "Hyprland itself may only be the fallback when no hub exists");
    assert.equal((src.match(/target:\s*Hyprland\b/g) || []).length, 0, "no unconditional `target: Hyprland` Connections may remain");

    const thumbs = imageBlocksWith(src, "mcWin.wpUrl");
    assert.ok(thumbs.length >= 1, "the space thumbnail Image must exist");
    for (const body of thumbs)
        assert.match(body, /asynchronous:\s*true/, "every Image sourcing mcWin.wpUrl must decode asynchronously");
});

// ── 4. no blocking synchronous decodes left in the secondary surfaces ──
test("R5-WAVE4: asynchronous decodes in CaptureSuite, AboutApp and VolumePopover", () => {
    const capture = read("MacShell/CaptureSuite.qml");
    const markup = imageBlocksWith(capture, "root.markupPath");
    assert.equal(markup.length, 1, "exactly one Image shows the markup screenshot");
    assert.match(markup[0], /asynchronous:\s*true/, "the 4K markup screenshot must decode asynchronously");

    const about = read("MacShell/AboutApp.qml");
    for (const needle of ["root.info.userlogo", "root.distroLogo"]) {
        const imgs = imageBlocksWith(about, needle);
        assert.equal(imgs.length, 1, `AboutApp must have one Image for ${needle}`);
        assert.match(imgs[0], /asynchronous:\s*true/, `${needle} must decode asynchronously`);
    }

    const vol = read("MacShell/VolumePopover.qml");
    const fav = imageBlocksWith(vol, "favIconUrl");
    assert.equal(fav.length, 1, "the tab favicon Image must exist");
    assert.match(fav[0], /asynchronous:\s*true/, "the browser favicon must decode asynchronously");
});

// ── 5. the last non-AI qmllint [missing-property] warnings are gone ──
test("R5-WAVE4: untyped createObject results are typed (no qmllint missing-property)", () => {
    for (const file of ["MacShell/EcosystemApps.qml", "MacShell/QuickLook.qml"]) {
        const src = read(file);
        const matches = src.match(/createObject\(root,[^\n]*/g) || [];
        assert.ok(matches.length > 0, `${file} must still create its Process objects`);
        for (const line of matches)
            assert.match(line, /\bas Process;/, `${file}: createObject result must be cast \`as Process\` -> ${line.trim()}`);
        assert.doesNotMatch(src, /var job = \w+\.createObject\(root,[^\n]*\);\n\s*(if \(job\) )?job\.running/,
            `${file}: no untyped job.running assignment may remain`);
    }

    const dialogs = read("MacShell/SystemDialogs.qml");
    assert.match(dialogs, /\(actLoader\.item as PanelWindow\)\.visible/,
        "SystemDialogs must cast the Activity Monitor loader item to PanelWindow");
});
