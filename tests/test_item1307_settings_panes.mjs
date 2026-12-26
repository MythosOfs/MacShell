// Item 1307: regression checks for real settings-pane binding/validation/contrast bugs.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (name) => readFileSync(new URL(`../MacShell/${name}`, import.meta.url), "utf8");

// Focus profile fields: a TextInput loses its binding after typing, so rebind on commit and when the profile changes.
{
    const src = read("SettingsPaneFocusNotif.qml");
    const field = src.slice(src.indexOf("component ProfileField: TextInput"), src.indexOf("    Component {\n        id: paneFocus"));
    assert.match(field, /function sync\(\)\s*\{\s*text = Qt\.binding\(/, "ProfileField must restore its savedText binding");
    assert.match(field, /onEditingFinished:\s*\{[\s\S]*?\bsync\(\);/, "ProfileField must rebind after editing ends");
    assert.match(field, /Connections\s*\{[\s\S]*?onCurProfChanged\(\)\s*\{\s*pf\.sync\(\);/, "ProfileField must rebind when switching Focus profiles");
    assert.doesNotMatch(field, /if \(col\.dropOnEscape\(\)\) text = Qt\.binding/, "ProfileField only rebinding on Escape is the stale-text bug");
}

// Dock tint colour: valid commits and swatch clicks must keep the hex field in sync.
{
    const src = read("SettingsPaneDock.qml");
    const at = src.indexOf("text: root.iconTintColor");
    assert.notEqual(at, -1, "Dock tint hex TextInput missing");
    const block = src.slice(src.lastIndexOf("TextInput {", at), at + 900);
    assert.match(block, /onEditingFinished:\s*\{[\s\S]*?text = Qt\.binding\(\(\) => root\.iconTintColor\);/, "Dock tint field must rebind after every commit");
    assert.match(block, /Connections\s*\{[\s\S]*?target: root[\s\S]*?onIconTintColorChanged\(\)\s*\{\s*tintInput\.text = root\.iconTintColor;/, "Dock tint field must follow swatch/root colour changes");
}

// Displays custom scale: reject bad input visibly instead of silently discarding or clamping it.
{
    const src = read("SettingsPaneDisplays.qml");
    const at = src.indexOf("id: customScale");
    assert.notEqual(at, -1, "customScale field missing");
    const rowStart = src.lastIndexOf("SettingsControls.SRow {", at);
    const row = src.slice(rowStart, src.indexOf("        SettingsControls.SRow {", at) > 0 ? src.indexOf("        SettingsControls.SRow {", at) : src.length);
    assert.match(row, /property bool customScaleInvalid: false/, "custom scale must track invalid input");
    assert.match(row, /color: scaleRow\.customScaleInvalid \? pal\.danger : pal\.cardBorder/, "invalid custom scale must be visibly marked");
    assert.match(row, /Not saved: enter a number between 0\.50 and/, "invalid custom scale must explain the valid range");
    assert.match(row, /var v = parseFloat\(text\.replace\(",", "\."\)\)/, "custom scale must accept decimal comma");
    assert.match(row, /isFinite\(v\) && v >= 0\.5 && v <= scaleRow\.maxScale/, "custom scale must validate the range before applying");
    assert.doesNotMatch(row, /DisplayLayout\.clamp\(v, 0\.5, scaleRow\.maxScale\)/, "custom scale must not silently clamp invalid values");
    assert.match(row, /customScale\.focusInput\(\)/, "choosing Custom must focus the input");
    assert.match(src, /function dismissCustomScale\(\)\s*\{/, "monitor switch/preset needs a cleanup helper");
    assert.match(src, /customScale\.discardInput\(\);\s*customScale\.visible = false;/, "cleanup must discard text and hide");
    assert.match(src, /onSelectedChanged:\s*dismissCustomScale\(\)/, "monitor switch must dismiss the custom field");
    assert.match(row, /if \(!visible \|\| scaleRow\.customScaleTarget === "" \|\| !dispPane\.selectedMonitor[\s\S]*?dispPane\.selectedMonitor\.name !== scaleRow\.customScaleTarget\) return;/, "commit must be guarded by visibility and target monitor");
    assert.match(row, /customScale\.discardInput\(\);[\s\S]*?customScale\.visible = true;/, "reopening Custom must start from a clean field");
    assert.match(row, /onCancelled:\s*scaleRow\.customScaleInvalid = false/, "Escape must clear the validation marker");
    const controls = read("SettingsControls.qml");
    assert.match(controls, /function focusInput\(\)\s*\{\s*fin\.forceActiveFocus\(\);/, "SField must expose focusInput()");
    assert.match(controls, /function discardInput\(\)\s*\{\s*fin\.text = Qt\.binding/, "SField must discard uncommitted text");
    assert.match(controls, /signal cancelled\(\)/, "SField must report Escape cancellation");
    assert.match(controls, /Keys\.onEscapePressed:[\s\S]*?f\.cancelled\(\);/, "Escape must emit cancelled()");
    assert.match(controls, /onEditingFinished:[\s\S]*?escapeCancel[\s\S]*?return;/, "Escape must not commit on focus loss");
}

// Light accents need dark foreground; one shared helper avoids diverging copies.
{
    const contrast = readFileSync(new URL("../shared/Contrast.js", import.meta.url), "utf8");
    const m = contrast.match(/function textFor\(c\) \{([\s\S]*?)\n\}/);
    assert.ok(m, "Contrast.textFor helper missing");
    const textFor = new Function("c", m[1]);
    const focus = read("SettingsPaneFocusNotif.qml");
    const displays = read("SettingsPaneDisplays.qml");
    for (const [name, src] of [["Focus", focus], ["Displays", displays]]) {
        assert.match(src, /import "shared\/Contrast\.js" as Contrast/, `${name} must import shared Contrast helper`);
        assert.doesNotMatch(src, /function accentText\(/, `${name} must not duplicate the accent contrast helper`);
    }
    assert.match(focus, /color: fDayBtn\.picked \? Contrast\.textFor\(pal\.accent\) : pal\.text2/);
    assert.match(displays, /color: chip\.active \? Contrast\.textFor\(root\.accent\) : pal\.text/);
    assert.match(displays, /color: Contrast\.textFor\(root\.accent\); font\.family: pal\.fam; font\.pixelSize: 9/);
    assert.doesNotMatch(focus, /fDayBtn\.picked \? "white"/);
    assert.doesNotMatch(displays, /chip\.active \? "white"/);

    const hex = (h) => ({ r: parseInt(h.slice(1, 3), 16) / 255, g: parseInt(h.slice(3, 5), 16) / 255, b: parseInt(h.slice(5, 7), 16) / 255 });
    const lum = (c) => {
        const lin = (v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
        return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
    };
    const ratio = (a, b) => {
        const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
        return (hi + 0.05) / (lo + 0.05);
    };
    const accents = [["blue", "#0a84ff"], ["purple", "#bf5af2"], ["pink", "#ff375f"], ["red", "#ff453a"],
                     ["orange", "#ff9f0a"], ["yellow", "#ffd60a"], ["green", "#30d158"], ["graphite", "#8e8e93"]];
    for (const [name, color] of accents) {
        const fg = textFor(hex(color));
        assert.ok(ratio(hex(color), hex(fg)) >= 3, `${name}: contrast below 3:1`);
        if (["orange", "yellow", "green"].includes(name))
            assert.ok(ratio(hex(color), hex(fg)) >= 4.5, `${name}: light accent needs >= 4.5:1 contrast`);
    }
}
console.log("ok item1307 settings panes");
