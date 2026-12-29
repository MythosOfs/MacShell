// M27-B3: desktop widgets auto-dim while windows are open, and Liquid Glass widgets follow bar.reduceTransparency.
// Black-box: the decision functions are lifted out of MacWidgets.qml and fed window lists / settings.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const qml = readFileSync(new URL("../MacShell/MacWidgets.qml", import.meta.url), "utf8");
function lift(name) {
    const m = qml.match(new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n    \\}`));
    assert.ok(m, `MacWidgets.${name}() must exist`);
    return new Function(...m[1].split(",").map((s) => s.trim()), m[2]);
}
const shouldDim = lift("shouldDim");
const effectiveStyle = lift("effectiveStyle");

// window list in -> dimmed yes/no
const win = (o) => ({ lastIpcObject: { address: "0x1", mapped: true, hidden: false, ...o } });
assert.equal(shouldDim([], "auto", false, false), false, "empty desktop: full opacity");
assert.equal(shouldDim(null, "auto", false, false), false, "no workspace: full opacity");
assert.equal(shouldDim([win()], "auto", false, false), true, "one mapped window dims");
assert.equal(shouldDim([{ lastIpcObject: {} }], "auto", false, false), true, "fresh toplevel without IPC data yet counts");
assert.equal(shouldDim([win({ mapped: false })], "auto", false, false), false, "unmapped window does not dim");
assert.equal(shouldDim([win({ hidden: true })], "auto", false, false), false, "hidden window does not dim");
assert.equal(shouldDim([win({ hidden: true }), win()], "auto", false, false), true, "any visible window dims");
assert.equal(shouldDim([{ mapped: true }], "auto", false, false), true, "plain IPC objects work too");
// lifted by edit mode, hover and widgetDim "never"
assert.equal(shouldDim([win()], "auto", true, false), false, "edit mode lifts the dim");
assert.equal(shouldDim([win()], "auto", false, true), false, "hover lifts the dim");
assert.equal(shouldDim([win()], "never", false, false), false, 'widgetDim "never" never dims');

// setting: default "auto", saved and loaded only as "auto" | "never"
assert.match(qml, /property string widgetDim:\s*"auto"/);
assert.match(qml, /widgetDim:\s*widgetDim,\s*widgets:\s*list/, "saveSettings keeps widgetDim");
assert.match(qml, /o\.widgetDim === "auto" \|\| o\.widgetDim === "never"/, "applySettings validates widgetDim");

// opacity only (no shader / MultiEffect), animated by Spring.qml honouring reduceMotion, event-driven (no Timer)
const dimBlock = qml.slice(qml.indexOf("// auto-dim: fade"), qml.indexOf("WidgetVisual {", qml.indexOf("// auto-dim: fade")));
assert.match(dimBlock, /Spring \{[\s\S]*animated: !root\.reduceMotion/);
assert.match(dimBlock, /opacity: dimS\.value/);
assert.doesNotMatch(dimBlock, /MultiEffect|ShaderEffect|Timer/);
assert.match(qml, /readonly property real dimOpacity: 0\.45/);
assert.match(qml, /hyprMon: modelData \? Hyprland\.monitorFor\(modelData\) : null\s+readonly property var deskWindows: root\.windowsOn\(hyprMon\)/);
assert.match(qml, /function windowsOn\(m\) \{[\s\S]{0,60}activeWorkspace[\s\S]{0,120}toplevels\.values/);

// reduceTransparency: Liquid -> plain fallback; undefined (no such bar setting yet) keeps Liquid
assert.equal(effectiveStyle("weather", "liquid", true), "normal");
assert.equal(effectiveStyle("sysmon", "liquid", true), "normal");
assert.equal(effectiveStyle("clock", "liquid", true), "dark");
assert.equal(effectiveStyle("player", "liquid", true), "dark");
assert.equal(effectiveStyle("clock", "light", true), "light");
assert.equal(effectiveStyle("weather", "liquid", false), "liquid");
assert.equal(effectiveStyle("weather", "liquid", !!undefined), "liquid");
assert.match(qml, /reduceTransparency: !!\(hub && hub\.bar && hub\.bar\.reduceTransparency\)/);
assert.match(qml, /wstyle: root\.effectiveStyle\(ww\.wtype, ww\.wstyle, root\.reduceTransparency\)/);

console.log("ok");
