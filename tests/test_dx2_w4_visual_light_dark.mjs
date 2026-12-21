// Light/dark visual polish: Spotlight pill follows the light theme, Screen Mirroring title wraps instead of eliding,
// Mail notifications get an envelope glyph, the Mission Control hint sits on a readable capsule.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const cc = read("MacShell/ControlCenterPanel.qml");
const spot = read("MacShell/SpotlightPanel.qml");
const glyphs = read("MacShell/Glyph.qml");
const notif = read("MacShell/NotifBody.qml");
const mc = read("MacShell/MissionControl.qml");

// the block of `src` from `marker` to the next `end` marker
const slice = (src, marker, end) => {
    const at = src.indexOf(marker);
    assert.ok(at >= 0, `marker missing: ${marker}`);
    const stop = src.indexOf(end, at + marker.length);
    assert.ok(stop > at, `end marker missing: ${end}`);
    return src.slice(at, stop);
};

// ── Spotlight pill: light frosted glass, dark text, light border; dark mode keeps the smoke ──
{
    const pill = slice(spot, "id: spPill", "TextInput {");
    assert.match(pill, /barCtx\.panelDarkMode \? Qt\.rgba\(0, 0, 0, spot\.smokeLow/, "dark smoke kept in dark mode");
    assert.match(pill, /: Qt\.rgba\(1, 1, 1, 0\.\d+\)/, "light frosted fill in light mode");
    assert.match(pill, /MenuBorder \{[^}]*dark: barCtx\.panelDarkMode/, "pill border follows the theme");
    assert.doesNotMatch(pill, /dark: true/, "no hard-coded dark border");
    assert.match(pill, /kind: "search"; color: barCtx\.panelDarkMode \? Qt\.rgba\(1, 1, 1, 0\.78\) : "#1D1D1F"/, "search glyph");
    assert.match(pill, /rgba\(29 \/ 255, 29 \/ 255, 31 \/ 255, 0\.52\)/, "light placeholder contrast");
    const comp = slice(spot, "id: spComp", "font.family");
    assert.match(comp, /color: barCtx\.panelDarkMode \? Qt\.rgba\(1, 1, 1, 0\.08\) : Qt\.rgba\(0, 0, 0, 0\.06\)/, "completion chip fill");
    assert.match(comp, /color: barCtx\.panelDarkMode \? Qt\.rgba\(1, 1, 1, 0\.7\) : Qt\.rgba\(29 \/ 255, 29 \/ 255, 31 \/ 255, 0\.56\)/, "completion text");
    const input = slice(spot, "id: spInput", "selectionColor");
    assert.match(input, /color: barCtx\.panelDarkMode \? "white" : "#1D1D1F"/, "input text colour");
}

// ── Control Center: "Screen Mirroring" wraps to two lines ──
{
    const mir = slice(cc, "id: cMirroring", "id: cAirDrop");
    assert.match(mir, /text: I18n\.tr\("Screen Mirroring"\)/);
    assert.match(mir, /wrapMode: Text\.WordWrap/);
    assert.match(mir, /maximumLineCount: 2/);
    assert.doesNotMatch(mir, /signal clicked|readonly property real radius/, "no wrapper Item: scale, clicked and radius come from CCButton");
    assert.match(mir, /CCButton \{[^]*?id: mirBtn[^]*?Column \{/, "title column is a child of the CCButton");
    assert.match(mir, /property real rightReserve: mirBtn\.arrowShown && mirBtn\.isWide \? 28 : 12/);
    assert.match(mir, /Behavior on rightReserve/);
    assert.match(mir, /y: mirBtn\.isBig \? mirBtn\.height - height - 13 : \(mirBtn\.height - height\) \/ 2/);
}

// ── Mail glyph + notification routing ──
{
    assert.ok(glyphs.includes('k === "mail"'), "Glyph.qml draws mail");
    assert.match(notif, /m: \["mail", "thunderbird", "evolution", "geary"\], g: "mail"/);
}

// ── Mission Control hint: brighter text on a dark capsule ──
{
    const hint = slice(mc, "Drag a window onto a Desktop above", "}");
    assert.match(hint, /Qt\.rgba\(1, 1, 1, 0\.82\)/);
    const before = mc.slice(mc.lastIndexOf("Rectangle {", mc.indexOf("id: mcHint")), mc.indexOf("id: mcHint"));
    assert.match(before, /color: Qt\.rgba\(0, 0, 0, 0\.\d+\)/, "dark capsule behind the hint");
}
console.log("ok");
