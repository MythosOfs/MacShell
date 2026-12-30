// Regression tests for Item 469 (MacShell interaction spikes):
// 1. tone.sh + magick cached per wallpaper+region, invalidated on wallpaper change, never measured on close
// 2. wallpaper picker without a per-tile FBO (layer + MultiEffect mask), capped decode size, shorter unload
// 3. SettingsWindow binding loop gone and the automatic update check cached + manual check forced
// 4. Mission Control warm hold shortened (the screenshot gate is covered in test_spike_fixes_469.py)
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";
import { qmlSource } from "./qml_source.mjs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const bar = qmlSource("MacBar.qml") + "\n" + qmlSource("MacBarScreen.qml") + "\n" + read("MacShell/WallpaperPickerWindow.qml");
const settings = Object.values(loadSources()).join("\n");
const mc = read("MacShell/MissionControl.qml");

// ── 1. Tone caching ──
{
    assert.match(bar, /property var toneCache: \[\]/, "tone results must be cached");
    // BUG-022 (Item 546): the cache is an LRU list (MenuBar.lruGet / lruPut, capped at 64), still keyed by region
    assert.match(bar, /if \(fresh === true\) \{\s*var hit = MenuBar\.lruGet\(toneCache, key\);\s*if \(hit\) \{[^\n]*return; \}/,
        "a cached region must reuse its measured value instead of spawning grim+magick");
    assert.match(bar, /panelToneProc\.fresh && panelToneProc\.key !== ""[^\n]*(?:root\.)?toneCache = MenuBar\.lruPut\((?:root\.)?toneCache, \{ key: panelToneProc\.key/,
        "only one-shot (open) measurements may feed the cache, not the live poll");
    assert.match(bar, /property string key: ""/, "the running tone process must remember its cache key");
    assert.match(bar, /(?:root\.)?toneCache = MenuBar\.lruPut\((?:root\.)?toneCache, \{ key: panelToneProc\.key, v: v, sd:/,
        "a finished measurement must be stored in the cache");
    assert.match(bar, /function onWallpaperPathChanged\(\) \{ (?:root\.)?toneCache = \[\]; \}/,
        "the cache must be invalidated when the wallpaper path changes");
    assert.match(bar, /function onWallpaperVideoChanged\(\) \{ (?:root\.)?toneCache = \[\]; \}/,
        "the cache must be invalidated when an animated wallpaper changes");
    // closes must never trigger a measurement
    assert.match(bar, /id: toneT; interval: 20[\s\S]{0,240}if \(ui\.pop === "" \|\| ui\.pop === "spot"\) return;/,
        "toneT must bail when the popup is already closing");
}

// ── 2. Wallpaper picker ──
{
    const start = bar.indexOf("readonly property bool cur: modelData.video");
    assert.ok(start > 0, "wallpaper grid delegate not found");
    const delegate = bar.slice(start, start + 8000);
    assert.doesNotMatch(delegate, /layer\.enabled:\s*true/, "the old layer.enabled FBO must be gone");
    // Qt 6 does not provide a texture for an invisible Image used directly as a ShaderEffect source.
    assert.match(delegate, /ShaderEffectSource \{\s*id: wpTileTex\s*sourceItem: wpTileImg\s*hideSource: true\s*live: false/,
        "the static thumbnail must be rendered into a hidden one-shot ShaderEffectSource texture");
    assert.match(delegate, /ShaderEffectSource \{\s*id: wpTilePreviewTex\s*sourceItem: wpTilePreview\s*hideSource: true\s*live: wpWin\.visible/,
        "the animated preview needs a hidden ShaderEffectSource texture that is live only while the picker is on screen");
    assert.doesNotMatch(delegate, /id: wpTileImg[\s\S]{0,320}?visible:\s*false/,
        "the thumbnail image must not be invisible (no texture on Qt 6)");
    assert.doesNotMatch(delegate, /id: wpTilePreview[\s\S]{0,320}?visible:\s*false/,
        "the preview image must not be invisible (no texture on Qt 6)");
    // live: false only re-renders on scheduleUpdate(); async loads and delegate recycling must trigger it.
    assert.match(delegate, /onStatusChanged: if \(status === Image\.Ready\) wpTileTex\.scheduleUpdate\(\)/,
        "an asynchronously loaded thumbnail must schedule its FBO update");
    assert.match(delegate, /onSourceChanged: if \(status === Image\.Ready\) wpTileTex\.scheduleUpdate\(\)/,
        "a recycled delegate (source swap) must schedule its FBO update");
    assert.match(delegate, /Component\.onCompleted: if \(status === Image\.Ready\) wpTileTex\.scheduleUpdate\(\)/,
        "a synchronously ready thumbnail must schedule its FBO update");
    assert.doesNotMatch(delegate, /maskSource:\s*wcMask/, "per-tile MultiEffect mask must be removed");
    assert.match(delegate, /fragmentShader: Qt\.resolvedUrl\("wpclip\.frag\.qsb"\)/,
        "the tile must use the lightweight rounded clip shader");
    assert.match(delegate, /sourceSize\.width: Math\.max\(1, Math\.round\(wcBox\.width \* Math\.max\(1, Screen\.devicePixelRatio\)\)\)/,
        "decode size must be capped at the tile size (devicePixelRatio aware) instead of a fixed 420");
    assert.doesNotMatch(bar, /id: wcMask/, "the shared per-cell mask item must be gone");
    assert.ok(existsSync(new URL("../MacShell/wpclip.frag.qsb", import.meta.url)),
        "the rounded clip shader must ship with its built .qsb");
    assert.match(bar, /readonly property int wpUnloadMs: 12000/, "wallpaper picker must unload after 12 s");
    assert.match(bar, /id: wpHideT; interval: root\.wpUnloadMs/, "wpHideT must use the shorter unload interval");
}

// ── 3. SettingsWindow ──
{
    assert.match(settings, /\bid: windowFrame\b/, "the frame item needs an id that does not shadow a member");
    assert.doesNotMatch(settings, /\bid: frame\b/, "the self-shadowing id 'frame' must be gone");
    assert.match(settings, /\n\s*frame: windowFrame\b/, "GlassCtx.frame must bind to the renamed item");
    assert.match(settings, /id: updateCheckDelay\s*\n\s*interval: 1500\s*\n\s*onTriggered: if \(prefsWindow\.visible && root\.bar\) root\.bar\.checkForUpdates\(true, false\)/,
        "the automatic update check must be deferred by 1.5 s and cached");
    assert.match(settings, /checkForUpdates\(false, true\)/, "the manual button must force a fresh check");

    assert.match(bar, /readonly property int updateCacheTtlMs: 8 \* 60 \* 60 \* 1000/, "update checks need an 8 h TTL");
    assert.match(bar, /function checkForUpdates\(announce, force\)/, "checkForUpdates must take a force flag");
    assert.match(bar, /force !== true && updateLastCheckMs > 0 && \(Date\.now\(\) - updateLastCheckMs\) < updateCacheTtlMs/,
        "an automatic check inside the TTL must be served from cache");
    assert.match(bar, /if \(updateAnnounce && updateState === "available"\) updateDialogOpen = true;/,
        "a cached 'available' answer must still open the update dialog");
    assert.match(bar, /updateLastCheckMs = Date\.now\(\);[\s\S]{0,120}if \(o\.url\)/,
        "a completed check must refresh the cache timestamp");
    assert.doesNotMatch(bar, /if \(!o\) \{[^}]*updateLastCheckMs/,
        "a parse failure must not be cached for the whole TTL");
}

// ── 4. Mission Control warm hold ──
{
    assert.match(mc, /readonly property int warmMs: 15000/, "Mission Control warm hold must be 15 s, not 120 s");
}

console.log("test_spike_fixes_469.mjs: ok");
