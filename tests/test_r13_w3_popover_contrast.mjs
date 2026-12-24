// R13 wave 3, package J: the LGlass veil is opt-in, and warning colours have a readable light-mode shade.
// The pixels themselves are measured by tests/e2e_r13_w3_j.py.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";

const dir = new URL("../MacShell/", import.meta.url);
const read = (f) => readFileSync(new URL(f, dir), "utf8");

function lum(hex) {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
const ratio = (a, b) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);

test("LGlass veil is off by default and only the text popovers switch it on", () => {
    assert.match(read("LGlass.qml"), /property real veil:\s*0\s/);
    const users = readdirSync(dir).filter((f) => f.endsWith(".qml"))
        .filter((f) => [...read(f).matchAll(/\bLGlass \{[^{}]*\}/g)].some((m) => /\n\s*veil:/.test(m[0])));
    assert.deepEqual(users.sort(), ["AppMenuDropdown.qml", "CalendarPopover.qml", "KeyboardLayoutPopover.qml",
        "LiveTranscribePopover.qml", "SystemMonitorPopover.qml"]);
});

test("the dark popover veil never reaches light mode", () => {
    assert.match(read("PopGlassCtx.qml"), /\n\s*veil:\s*barCtx\.effDark \? [\d.]+ : 0\s/);
});

test("warning numbers of the popover have a light-mode shade", () => {
    const src = read("SystemMonitorPopover.qml");
    const pairs = [...src.matchAll(/\.dark \? "(#(?:FF453A|FF9F0A))" : "(#[0-9A-F]{6})"/g)];
    assert.equal(pairs.length, 2);
    // the darkest glass a light popover shows (black wallpaper)
    for (const [, dark, light] of pairs) assert.ok(ratio(light, "#C4C4C4") >= 4.5, `${light} (for ${dark}) is only ${ratio(light, "#C4C4C4").toFixed(2)}:1`);
    assert.doesNotMatch(src, /netDownSpeed\s*\n\s*color: barRef\.accent/);
});

test("light-mode warning glyphs of the bar hold on a bright and on a dark bar", () => {
    // white, and the light bar measured over a black wallpaper: the bar does not know which one is behind it
    for (const file of ["BarSystemMonitor.qml", "BarBattery.qml"]) {
        const pairs = [...read(file).matchAll(/\.dark \? "(#(?:FF9F0A|FFD60A|30D158))" : "(#[0-9A-F]{6})"/g)];
        assert.ok(pairs.length >= 1, `${file}: light shades missing`);
        for (const [, dark, light] of pairs) for (const ground of ["#FFFFFF", "#3E4046"])
            assert.ok(ratio(light, ground) >= 2.95, `${file}: ${light} (for ${dark}) on ${ground} is only ${ratio(light, ground).toFixed(2)}:1`);
    }
});
