// Regression tests for Opt-Batch A (VRAM/GPU & Shader Quick-Wins, Item 399).
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { qmlSource } from "./qml_source.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

// 1. Dissolve.qml: no inverted `live: dz.progress <= 0`; one-shot capture only while dissolving
{
    const src = read("MacShell/Dissolve.qml");
    assert.doesNotMatch(src, /live:\s*dz\.progress\s*<=\s*0/, "Dissolve snap must not stay live while idle");
    assert.match(src, /ShaderEffectSource\s*\{\s*id:\s*snap;\s*sourceItem:\s*dz\.dissolving\s*\?\s*inner\s*:\s*null;\s*live:\s*false;\s*hideSource:\s*dz\.progress\s*>\s*0/);
    assert.match(src, /dz\.dissolving\s*=\s*true;\s*snap\.scheduleUpdate\(\);\s*dzAnim\.restart\(\)/);
}

// 2. LockScreen.qml: glassTex, sceneTex, and lyrView gated on visibility/state + primary
{
    const src = read("MacLock/LockScreen.qml");
    assert.match(src, /readonly property bool glassChainActive:\s*ls\.isPrimary\s*&&\s*ls\.shown/);
    assert.match(src, /id:\s*glassTex[\s\S]*?sourceItem:\s*ls\.glassChainActive\s*\?\s*sceneBlurFx\s*:\s*null[\s\S]*?live:\s*ls\.glassChainActive\s*&&\s*!ls\.leaving\s*&&\s*!wallVideo\.active\s*&&\s*!canvasBgLoader\.active\s*&&\s*ls\.sceneBurst/);
    assert.match(src, /id:\s*sceneTex[\s\S]*?sourceItem:\s*ls\.glassChainActive\s*\?\s*scene\s*:\s*null[\s\S]*?live:\s*ls\.glassChainActive\s*&&\s*!ls\.leaving\s*&&\s*!wallVideo\.active\s*&&\s*!canvasBgLoader\.active\s*&&\s*ls\.sceneBurst/);
    assert.match(src, /id:\s*lyrView[\s\S]*?layer\.enabled:\s*lyr\.opacity\s*>\s*0\.01/);
}

// 3. MinimizeFx.qml: capTex & fadeTex use one-shot scheduleUpdate() with live: false and gated sourceItem
{
    const src = read("MacShell/MinimizeFx.qml");
    assert.match(src, /id:\s*capTex;\s*sourceItem:\s*\(ow\.mine\s*&&\s*fx\.effect\s*===\s*"genie"\)\s*\?\s*cap\s*:\s*null;[^}]*live:\s*false/);
    assert.match(src, /id:\s*fadeTex;[^}]*sourceItem:\s*\(ow\.mine\s*&&\s*fx\.effect\s*===\s*"fade"\)\s*\?\s*cap\s*:\s*null;[^}]*live:\s*false/);
    assert.match(src, /if\s*\(fx\.effect\s*===\s*"fade"\)\s*fadeTex\.scheduleUpdate\(\);\s*else\s*capTex\.scheduleUpdate\(\)/);
}

// 4. MacBar.qml: single shw.snap Image with cache: false + crop ShaderEffectSource only while grabbing; preview bounds
{
    const src = qmlSource("MacBar.qml") + "\n" + read("MacShell/MacBarScreen.qml") + "\n" + read("MacShell/WallpaperPickerWindow.qml") + "\n" + read("MacShell/SpotlightPanel.qml");
    const snapImgs = src.match(/source:\s*FileUrl\.fromPath\(shw\.snap\)/g) || [];
    assert.equal(snapImgs.length, 1, "MacBar screenshot overlay must decode shw.snap only once");
    assert.match(src, /id:\s*frozen;[^}]*source:\s*FileUrl\.fromPath\(shw\.snap\);[^}]*asynchronous:\s*true;\s*cache:\s*false/);
    assert.match(src, /id:\s*cutLoader[\s\S]*?active:\s*shw\.grabbing\s*&&\s*shw\.hasSel\s*&&\s*frozen\.status\s*===\s*Image\.Ready[\s\S]*?sourceItem:\s*frozen[\s\S]*?live:\s*false/);
    assert.match(src, /sourceComponent:\s*Item\s*\{[\s\S]*?AnimatedImage\s*\{[\s\S]*?source:\s*FileUrl\.fromPath\(wc\.modelData\.preview\)[\s\S]*?sourceSize\.width:\s*Math\.max\(1,\s*Math\.round\(wcBox\.width \* Math\.max\(1,\s*Screen\.devicePixelRatio\)\)\)/);
    assert.match(src, /id:\s*peekImg[\s\S]*?cache:\s*false/);
    assert.doesNotMatch(src, /id:\s*peekImg[\s\S]*?Qt\.size\(1920,\s*1920\)/);
}

// 5. MacWidgets.qml: WidgetVisual only instantiated on the matching screen
{
    const src = read("MacShell/MacWidgets.qml");
    assert.match(src, /Loader\s*\{\s*id:\s*visualLoader[\s\S]*?active:\s*ww\.onThisScreen[\s\S]*?sourceComponent:\s*WidgetVisual\s*\{/);
}

// 6. Additional KEEP shader/layer/texture gates
{
    const fb = read("shared/FeatherBlur.qml");
    assert.match(fb, /readonly property bool active:\s*fb\.visible\s*&&\s*fb\.target\s*!==\s*null\s*&&\s*fb\.topAmount\s*>\s*0\.01/);
    assert.match(fb, /Loader\s*\{\s*id:\s*fx[\s\S]*?active:\s*fb\.active[\s\S]*?sourceComponent:\s*Item\s*\{[\s\S]*?id:\s*raw[\s\S]*?sourceItem:\s*fb\.target[\s\S]*?hideSource:\s*true[\s\S]*?live:\s*true[\s\S]*?id:\s*sharpMask[\s\S]*?layer\.enabled:\s*true[\s\S]*?id:\s*src[\s\S]*?sourceItem:\s*raw[\s\S]*?live:\s*true[\s\S]*?id:\s*blurMask[\s\S]*?layer\.enabled:\s*true/);
    assert.doesNotMatch(fb, /layer\.enabled:\s*fb\.active/, "FeatherBlur masks must not toggle layer.enabled in-place (breaks MultiEffect maskSource)");
    assert.ok(fb.length > 100, "shared/FeatherBlur.qml is the single source");

    const wc = read("MacShell/WallCrop.qml");
    assert.match(wc, /live:\s*visible/);

    const gs = read("shared/GlassSlab.qml");
    assert.match(gs, /id:\s*ownSes[\s\S]*?live:\s*gs\.own\s*&&\s*gs\.glass\s*&&\s*gs\.visible/);

    const pb = read("MacShell/PlayerBtn.qml");
    assert.match(pb, /layer\.enabled:\s*visible\s*&&\s*\(b\.pulse\s*>\s*0\.001\s*\|\|\s*b\.visA\s*<\s*0\.999\)/);
    assert.match(pb, /layer\.enabled:\s*visible\s*&&\s*\(b\.pulse\s*>\s*0\.001\s*\|\|\s*b\.visB\s*<\s*0\.999\)/);

    const pa = read("MacShell/PlayerArt.qml");
    assert.match(pa, /id:\s*noteSrc[\s\S]*?layer\.enabled:\s*idle\.visible/);
    assert.match(pa, /id:\s*rimSrc[\s\S]*?layer\.enabled:\s*idle\.visible/);
    // the 18 px cover in the bar: decoded at its own size, never builds the two 512 px placeholder layers
    assert.match(pa, /id:\s*idle\s[\s\S]*?visible:\s*art\.placeholder\s*&&\s*!art\.ready/);
    assert.match(pa, /sourceSize\.width:\s*art\.texSize\s*sourceSize\.height:\s*art\.texSize/);
    assert.match(read("MacShell/BarMediaIsland.qml"), /PlayerArt\s*\{[^}]*placeholder:\s*false[^}]*texSize:\s*Math\.ceil\(cover\.width/);

    const dk = read("MacShell/Desktop.qml");
    assert.match(dk, /id:\s*desktopGlassBackdrop[\s\S]*?sourceSize\.width:\s*Math\.max\(1,\s*Math\.round\(width\s*\*\s*0\.5\s*\*\s*Math\.max\(1,\s*w\.devicePixelRatio\s*\|\|\s*1\)\)\)[\s\S]*?source:\s*w\.glassNeeded\s*&&/);

    const md = qmlSource("MacDock.qml") + "\n" + read("MacShell/DockBackdrop.qml") + "\n" + read("MacShell/DockGlass.qml") + "\n" + read("MacShell/DockDragOverlay.qml");
    assert.match(md, /id:\s*oldSv[\s\S]*?layer\.enabled:\s*oldSnap\.visible\s*&&\s*oldSv\.hasContent\s*===\s*true/);
    assert.match(md, /id:\s*gsv[\s\S]*?layer\.enabled:\s*gsv\.visible/);
    assert.match(md, /id:\s*wpNext[\s\S]*?source:\s*bd\.targetPath\s*!==\s*bd\.shownPath\s*\?\s*FileUrl\.fromPath\(bd\.targetPath\)\s*:\s*""/);
    assert.doesNotMatch(md, /id:\s*tileMask/);
    assert.doesNotMatch(md, /FrameAnimation\s*\{[^}]*syncMenu/, "an open Dock menu must not poll its icon every frame");
    assert.match(md, /onMenuGeomChanged:\s*syncMenu\(\)/);
    assert.match(md, /id:\s*tileFill[\s\S]*?width:\s*1\s*height:\s*1/);
    assert.match(md, /id:\s*fillTex[\s\S]*?textureSize:\s*Qt\.size\(1,\s*1\)[\s\S]*?live:\s*false/);
    assert.match(md, /id:\s*badge[\s\S]*?asynchronous:\s*true/);
}

console.log("opt-batch-a-vram tests passed");
