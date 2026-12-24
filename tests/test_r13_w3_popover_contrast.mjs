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

test("every warning colour of text and glyphs has a light-mode shade", () => {
    // the darkest glass a light popover shows (black wallpaper) and a mid-bright menu bar
    for (const [file, ground] of [["SystemMonitorPopover.qml", "#C4C4C4"], ["BarSystemMonitor.qml", "#C8C8C8"], ["BarBattery.qml", "#C8C8C8"]]) {
        const src = read(file);
        const pairs = [...src.matchAll(/\.dark \? "(#(?:FF453A|FF9F0A|FFD60A|30D158))" : "(#[0-9A-F]{6})"/g)];
        assert.ok(pairs.length >= 2, `${file}: light shades missing`);
        for (const [, dark, light] of pairs) {
            const need = file === "SystemMonitorPopover.qml" ? 4.5 : 3;       // text, graphics (WCAG 1.4.3 / 1.4.11)
            assert.ok(ratio(light, ground) >= need, `${file}: ${light} (for ${dark}) is only ${ratio(light, ground).toFixed(2)}:1`);
        }
    }
    assert.doesNotMatch(read("SystemMonitorPopover.qml"), /netDownSpeed\s*\n\s*color: barRef\.accent/);
});
