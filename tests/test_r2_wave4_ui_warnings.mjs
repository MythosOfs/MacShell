// Regression tests for R2-Wave 4 (Item 549):
// R2-BUG-002 (CCButton arrow reserve only on hover)
// R2-BUG-003 (ControlCenterPanel Edit Controls pill grid alignment)
// R2-BUG-007 (SettingsWindow SRow icon column, Language wrap, avatar initials fallback)
// R2-BUG-008 (SpotlightPanel PauseAnimation negative duration guard)
// R2-BUG-009 (Desktop placeNear var declarations before nested column())
// R2-BUG-015 (SpotlightPanel hint contrast >= 4.5:1 in light/dark + search pill glass parity)
// R2-BUG-016 (MacWidgets weather unit switch mid-flight race condition)
// R2-PERF-009 (IconClass redundant Canvas paint guard / key dedup)

import assert from "node:assert/strict";
import { execFileSync, spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import vm from "node:vm";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const ROOT = process.cwd();
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), "utf8");

// WCAG relative luminance & contrast ratio helpers
function srgbToLin(c) {
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}
function luminance([r, g, b]) {
  return 0.2126 * srgbToLin(r) + 0.7152 * srgbToLin(g) + 0.0722 * srgbToLin(b);
}
function blendOver(fg, bg) {
  const a = fg[3];
  return [
    fg[0] * a + bg[0] * (1 - a),
    fg[1] * a + bg[1] * (1 - a),
    fg[2] * a + bg[2] * (1 - a),
  ];
}
function contrastRatio(rgbA, rgbB) {
  const l1 = luminance(rgbA);
  const l2 = luminance(rgbB);
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

function parseRgba(expr) {
  const m = expr.match(/Qt\.rgba\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)/);
  assert.ok(m, `Expected Qt.rgba(...) in ${expr}`);
  return [Number(m[1]), Number(m[2]), Number(m[3]), Number(m[4])];
}

// ── R2-BUG-016: MacWidgets weather unit switch mid-flight ──
{
  const src = read("MacShell/MacWidgets.qml");
  assert.ok(src.includes("property int wxGen: 0"), "MacWidgets must track wxGen");
  assert.ok(src.includes("property int wxReqId: 0"), "MacWidgets must track wxReqId");
  assert.ok(src.includes("property string wxReqUnit: \"\""), "MacWidgets must track wxReqUnit");
  assert.ok(src.includes("root.startWxFetch()"), "locProc/geoProc must use startWxFetch()");
  assert.ok(src.includes("root.wxSaveCache(reqUnit)"), "wxProc must save cache using reqUnit");
  assert.ok(src.includes("onTempUnitChanged: { wxGen = wxGen + 1;"), "onTempUnitChanged must bump wxGen");

  const startFn = src.match(/function startWxFetch\(\)\s*\{[\s\S]*?\n    \}/);
  const staleFn = src.match(/function wxResponseIsStale\([^\)]*\)\s*\{[\s\S]*?\n    \}/);
  const flushFn = src.match(/function flushWxRefresh\(\)\s*\{[\s\S]*?\n    \}/);
  const refreshFn = src.match(/function refresh\(\)\s*\{[\s\S]*?\n    \}/);
  const saveFn = src.match(/function wxSaveCache\([^\)]*\)\s*\{[\s\S]*?\n    \}/);
  assert.ok(startFn && staleFn && flushFn && refreshFn && saveFn, "Could not extract weather helpers");

  const cacheWrites = [];
  const laterQueue = [];
  const locProc = { running: false };
  const geoProc = { running: false };
  const wxProc = { running: false };
  const wxCache = { setText: (txt) => cacheWrites.push(JSON.parse(txt)) };

  const sandbox = {
    ready: true,
    wxNeeded: true,
    locMode: "auto",
    cityName: "",
    wxHavePos: true,
    tempUnit: "C",
    wxRefreshPending: false,
    wxGen: 0,
    wxReqId: 0,
    wxReqUnit: "",
    wxCity: "Berlin",
    wxPlace: "Berlin",
    wxTemp: 0,
    wxHi: 0,
    wxLo: 0,
    wxCode: 0,
    wxDay: true,
    wxHourly: [],
    wxDaily: [],
    wxLat: 52.52,
    wxLon: 13.4,
    wxLocated: true,
    wxReady: false,
    wxError: "",
    wxFails: 0,
    locProc,
    geoProc,
    wxProc,
    wxCache,
    Qt: { callLater: (fn) => laterQueue.push(fn) },
    Date,
    JSON,
  };
  sandbox.root = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    [startFn[0], staleFn[0], flushFn[0], refreshFn[0], saveFn[0]].join("\n"),
    sandbox
  );

  // Start request #1 in Celsius
  sandbox.refresh();
  assert.equal(wxProc.running, true);
  assert.equal(sandbox.wxReqId, 1);
  assert.equal(sandbox.wxReqUnit, "C");

  // User switches unit C -> F mid-flight BEFORE debounce fires (wxRefreshPending still false)
  sandbox.tempUnit = "F";
  sandbox.wxGen += 1;

  // Stale C response arrives while tempUnit is already F
  const staleCheck = sandbox.wxResponseIsStale(sandbox.wxReqId, sandbox.wxReqUnit);
  assert.equal(staleCheck, true, "Stale C response must be discarded after C->F switch");
  if (staleCheck) {
    sandbox.wxRefreshPending = true;
  } else {
    sandbox.wxTemp = 20;
    sandbox.wxSaveCache(sandbox.wxReqUnit);
  }
  assert.equal(cacheWrites.length, 0, "Stale C response must NOT write cache tagged as F");
  assert.equal(sandbox.wxTemp, 0, "Stale C response must NOT overwrite wxTemp");

  // Process exits -> flushWxRefresh queues fresh refresh
  wxProc.running = false;
  sandbox.flushWxRefresh();
  assert.equal(laterQueue.length, 1, "Fresh refresh must be scheduled after stale exit");
  laterQueue.shift()();
  assert.equal(wxProc.running, true);
  assert.equal(sandbox.wxReqUnit, "F", "Fresh fetch must use new unit F");
  const req2Id = sandbox.wxReqId;

  // Matching F response arrives -> accepted and cached as F
  assert.equal(sandbox.wxResponseIsStale(req2Id, "F"), false);
  sandbox.wxTemp = 68;
  sandbox.wxSaveCache("F");
  assert.equal(cacheWrites.length, 1);
  assert.equal(cacheWrites[0].unit, "F");
  assert.equal(cacheWrites[0].temp, 68);

  // ABA flip (F -> C -> F) while request #3 is in flight must still invalidate via wxGen
  wxProc.running = false;
  sandbox.refresh();
  const req3Id = sandbox.wxReqId;
  assert.equal(sandbox.wxReqUnit, "F");
  sandbox.tempUnit = "C";
  sandbox.wxGen += 1;
  sandbox.tempUnit = "F";
  sandbox.wxGen += 1;
  assert.equal(sandbox.wxResponseIsStale(req3Id, "F"), true, "ABA unit flip must invalidate request token");
}

// ── R2-BUG-008: SpotlightPanel PauseAnimation negative duration guard ──
{
  const src = read("MacShell/SpotlightPanel.qml");
  const pauseMatches = [...src.matchAll(/PauseAnimation\s*\{\s*duration:\s*([^\n}]+)\}/g)];
  assert.ok(pauseMatches.length >= 1, "Expected PauseAnimation in SpotlightPanel.qml");
  const rrPause = pauseMatches.find((m) => m[1].includes("rr.index"));
  assert.ok(rrPause, "Expected PauseAnimation referencing rr.index");
  assert.match(
    rrPause[1],
    /Math\.max\(\s*0\s*,\s*Math\.min\(\s*rr\.index\s*,\s*7\s*\)\s*\)\s*\*\s*16/,
    `Expected guarded duration, got: ${rrPause[1]}`
  );
  const evalDur = (idx) => vm.runInNewContext(rrPause[1], { rr: { index: idx }, Math });
  assert.equal(evalDur(-1), 0, "index=-1 must clamp to 0 ms");
  assert.equal(evalDur(-5), 0, "index=-5 must clamp to 0 ms");
  assert.equal(evalDur(0), 0);
  assert.equal(evalDur(3), 48);
  assert.equal(evalDur(7), 112);
  assert.equal(evalDur(20), 112);
}

// ── R2-BUG-009: Desktop.qml placeNear var declarations before column() ──
{
  const src = read("MacShell/Desktop.qml");
  const m = src.match(/function placeNear\([\s\S]*?\n    \}/);
  assert.ok(m, "placeNear not found in Desktop.qml");
  const body = m[0];
  const colIdx = body.indexOf("function column(c)");
  assert.ok(colIdx > 0, "nested function column(c) not found");
  for (const name of ["bx", "by", "best", "xs", "ys", "bestK", "c0", "r0"]) {
    const declIdx = body.search(new RegExp(`(?:var\\s+|,\\s*)${name}\\s*=`));
    assert.ok(declIdx >= 0 && declIdx < colIdx, `var ${name} must be declared before function column(c)`);
  }
  const fn = vm.runInNewContext(`(${body.replace(/^function placeNear/, "function")})`, {
    blockers: () => [{ x: 100, y: 100, width: 100, height: 100 }],
    barBottom: () => 28,
    Math,
    isFinite,
  });
  const res = fn(50, 50, 120, 120, "DP-1", 800, 600);
  assert.equal(typeof res.x, "number");
  assert.equal(typeof res.y, "number");
  assert.ok(res.x >= 200 || res.y >= 200 || res.x + 50 <= 100 || res.y + 50 <= 100, "placeNear must avoid blocker");
}

// ── R2-BUG-002: CCButton arrow reserve only on hover ──
{
  const src = read("MacShell/CCButton.qml");
  assert.match(src, /readonly property bool arrowShown:\s*arrowOn\s*&&\s*hovered/, "arrowShown must require hover");
  assert.match(
    src,
    /property real rightReserve:\s*btn\.arrowShown\s*&&\s*btn\.isWide\s*\?\s*28\s*:\s*12/,
    "rightReserve must only be 28 when arrowShown && isWide"
  );
  assert.match(src, /Behavior on rightReserve/, "rightReserve should animate smoothly");
  // the arrow fades in over 200 ms: a click during the fade must open the detail, not fall through to the tile and toggle it
  const arrowArea = src.slice(src.indexOf("id: arrowMa"), src.indexOf("btn.arrowClicked()"));
  assert.ok(arrowArea.length > 0);
  assert.doesNotMatch(arrowArea, /\benabled:|\bvisible:/, "the arrow takes clicks as soon as the tile has one");
  assert.match(src, /width:\s*Math\.max\(\s*0\s*,\s*btn\.width\s*-\s*x\s*-\s*rightReserve\s*\)/);
}

// ── R2-BUG-003: ControlCenterPanel Edit Controls pill grid alignment ──
{
  const src = read("MacShell/ControlCenterPanel.qml");
  const editIdx = src.indexOf("id: ccEditRow");
  assert.ok(editIdx > 0, "ccEditRow not found");
  const block = src.slice(editIdx);
  assert.match(block, /width:\s*ccGrid\.width/, "ccEditRow must align to ccGrid.width");
  assert.match(block, /spacing:\s*barCtx\.ccGap/, "ccEditRow Row must use barCtx.ccGap");
  assert.match(
    block,
    /width:\s*uiCtx\.ccEdit\s*\?\s*\(ccEditRow\.width\s*-\s*barCtx\.ccGap\)\s*\/\s*2\s*:\s*ccEditRow\.width/,
    "Edit Controls pill must span full grid width when not editing, and split evenly with Reset when editing"
  );
}

// ── R2-BUG-007: SettingsWindow General tab polish & initials fallback ──
{
  const src = Object.values(loadSources()).join("\n");
  assert.match(
    src,
    /readonly property bool hasIcon:\s*String\(r\.iconSource\s*\|\|\s*""\)\.trim\(\)\s*!==\s*""/,
    "SRow must check String(r.iconSource) instead of QUrl !== ''"
  );
  assert.match(src, /x:\s*r\.hasIcon\s*\?\s*54\s*:\s*14/, "SRow textCol must only reserve icon column when hasIcon");
  assert.match(src, /wrapMode:\s*r\.subtitleOneLine\s*\?\s*Text\.NoWrap\s*:\s*Text\.WordWrap/, "SRow subtitle must WordWrap");

  const langIdx = src.indexOf("Automatic follows the system language");
  assert.ok(langIdx > 0, "Language subtitle not found");
  const langBlock = src.slice(langIdx, langIdx + 420);
  assert.match(langBlock, /segWidth:\s*0/, "Language SSegmented must auto-size segments to avoid 4-line wrap");

  const initFnMatch = src.match(/function userInitials\(name\)\s*\{[\s\S]*?\n    \}/);
  assert.ok(initFnMatch, "userInitials helper not found in SettingsWindow.qml");
  const userInitials = vm.runInNewContext(`(${initFnMatch[0].replace(/^function userInitials/, "function")})`, {
    Quickshell: { env: (k) => (k === "USER" ? "leon" : "") },
  });
  assert.equal(userInitials("Leon"), "L");
  assert.equal(userInitials("Leon Muster"), "LM");
  assert.equal(userInitials("  alice bob carol "), "AC");
  assert.equal(userInitials(""), "L");

  const acctPicCount = (src.match(/text:\s*prefsWindow\.userInitials\(root\.userName\)/g) || []).length;
  assert.equal(acctPicCount, 2, "Both sidebar acctPic and Users upic must render initials fallback");
}

// ── R2-BUG-015: SpotlightPanel hint contrast >= 4.5:1 & search pill glass parity ──
{
  const src = read("MacShell/SpotlightPanel.qml");
  const spPillIdx = src.indexOf("id: spPill");
  const resPanelIdx = src.indexOf("id: resPanel");
  assert.ok(spPillIdx > 0 && resPanelIdx > 0);
  const pillGlass = src.slice(spPillIdx).match(/GGlass\s*\{[^}]+\}/);
  const resGlass = src.slice(resPanelIdx).match(/GGlass\s*\{[^}]+\}/);
  assert.ok(pillGlass && resGlass, "GGlass blocks must exist in spPill and resPanel");
  for (const param of ["thickness: 30", "strengthMul: 1.0", "shadowAmt: 0.14"]) {
    assert.ok(pillGlass[0].includes(param), `spPill GGlass missing ${param}: ${pillGlass[0]}`);
    assert.ok(resGlass[0].includes(param), `resPanel GGlass missing ${param}: ${resGlass[0]}`);
  }
  assert.ok(!pillGlass[0].includes("tintMul: 0"), "spPill GGlass should match panel tintMul");

  const footerIdx = src.indexOf("id: spotFooter");
  assert.ok(footerIdx > 0, "spotFooter not found");
  const footer = src.slice(footerIdx);
  const bgMatch = footer.match(/color:\s*barCtx\.panelDarkMode\s*\?\s*(Qt\.rgba\([^)]+\))\s*:\s*(Qt\.rgba\([^)]+\))/);
  const labelColorMatch = footer.match(/text:\s*modelData\.l[\s\S]{0,160}?color:\s*barCtx\.panelDarkMode\s*\?\s*(Qt\.rgba\([^)]+\))\s*:\s*(Qt\.rgba\([^)]+\))/);
  assert.ok(bgMatch && labelColorMatch, "spotFooter must define theme-aware pill bg and label colors");

  const darkBgWorst = blendOver(parseRgba(bgMatch[1]), [1, 1, 1]); // white wallpaper worst-case
  const darkTextWorst = blendOver(parseRgba(labelColorMatch[1]), darkBgWorst);
  const darkCR = contrastRatio(darkTextWorst, darkBgWorst);
  assert.ok(darkCR >= 4.5, `Dark mode hint contrast too low: ${darkCR.toFixed(2)}:1`);

  const lightBgWorst = blendOver(parseRgba(bgMatch[2]), [0, 0, 0]); // black wallpaper worst-case
  const lightTextWorst = blendOver(parseRgba(labelColorMatch[2]), lightBgWorst);
  const lightCR = contrastRatio(lightTextWorst, lightBgWorst);
  assert.ok(lightCR >= 4.5, `Light mode hint contrast too low: ${lightCR.toFixed(2)}:1`);
}

// ── R2-PERF-009: IconClass Canvas paint guard ──
{
  const src = read("MacShell/IconClass.qml");
  assert.ok(src.includes("property string paintedKey: \"\""), "IconClass must track paintedKey");
  assert.ok(src.includes("property string pendingKey: \"\""), "IconClass must track pendingKey");
  assert.match(src, /if \(!visible \|\| !available \|\| !ready \|\| width <= 0 \|\| height <= 0\) return;/);
  assert.match(src, /if \(iconKey !== "" && paintedKey === iconKey\) return;/);
}

// ── Real Qt6 offscreen check (when qml6 is present) ──
let hasQml6 = false;
try {
  execFileSync("which", ["qml6"], { stdio: "ignore" });
  hasQml6 = true;
} catch {}

if (hasQml6) {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "r2w4-test-"));
  try {
    const deskSrc = read("MacShell/Desktop.qml");
    const placeNear = deskSrc.match(/function placeNear\([\s\S]*?\n    \}/)[0];
    const deskFile = path.join(tmp, "desk.qml");
    fs.writeFileSync(
      deskFile,
      `import QtQuick
Item {
    function blockers(s, w, h) { return [{ x: 100, y: 100, width: 100, height: 100 }]; }
    function barBottom() { return 28; }
    ${placeNear}
    Component.onCompleted: {
        var r = placeNear(50, 50, 120, 120, "DP-1", 800, 600);
        if (!isFinite(r.x) || !isFinite(r.y)) Qt.exit(2);
        Qt.quit();
    }
}
`
    );
    const spotSrc = read("MacShell/SpotlightPanel.qml");
    const pauseExpr = spotSrc.match(/PauseAnimation\s*\{\s*duration:\s*[^\n}]+rr\.index[^\n}]*\}/)[0];
    const spotFile = path.join(tmp, "spot.qml");
    fs.writeFileSync(
      spotFile,
      `import QtQuick
Item {
    id: rr
    property int index: -1
    SequentialAnimation { id: rowEnter; ${pauseExpr} }
    Component.onCompleted: { rowEnter.start(); Qt.quit(); }
}
`
    );
    const cleanEnv = {
      ...process.env,
      QT_QPA_PLATFORM: "offscreen",
      QT_FORCE_STDERR_LOGGING: "1",
      TMPDIR: "/tmp",
    };
    delete cleanEnv.WAYLAND_DISPLAY;
    delete cleanEnv.DISPLAY;
    delete cleanEnv.HYPRLAND_INSTANCE_SIGNATURE;

    for (const [label, file] of [
      ["Desktop.placeNear", deskFile],
      ["SpotlightPanel.PauseAnimation", spotFile],
    ]) {
      const res = spawnSync("qml6", [file], { env: cleanEnv, encoding: "utf8" });
      assert.equal(res.status, 0, `${label} exited ${res.status}: ${res.stderr}`);
      const combined = `${res.stdout || ""}\n${res.stderr || ""}`;
      assert.ok(!/usedbeforedeclared|used before/i.test(combined), `${label} logged used-before-declared: ${combined}`);
      assert.ok(!/duration of < 0|negative duration/i.test(combined), `${label} logged negative duration: ${combined}`);
    }

    // IconClass must analyse the loaded picture: an app tile is "proper", a tapered shape (the Trash) is not and
    // gets the neutral tile, not one of its own colour.
    // Served over HTTP because the Canvas loads that asynchronously, like the Dock's image://icon; a local file is there at once
    const shapes = {
      "/tile.svg": '<rect x="8" y="8" width="112" height="112" rx="26" fill="#d02020"/>',
      "/bin.svg": '<path d="M28 16H100Q112 16 112 28V45L104 80V112H24V80L16 45V28Q16 16 28 16Z" fill="#d02020"/>',
    };
    const server = http.createServer((req, res) => {
      res.setHeader("Content-Type", "image/svg+xml");
      res.end(`<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128">${shapes[req.url]}</svg>`);
    });
    await new Promise((done) => server.listen(0, "127.0.0.1", done));
    const base = `http://127.0.0.1:${server.address().port}`;
    fs.copyFileSync("MacShell/IconClass.qml", path.join(tmp, "IconClass.qml"));
    const iconFile = path.join(tmp, "icon.qml");
    fs.writeFileSync(
      iconFile,
      `import QtQuick
Window {
    visible: true; width: 200; height: 200
    Image { id: tile; source: "${base}/tile.svg"; cache: false }
    Image { id: bin; source: "${base}/bin.svg"; cache: false }
    IconClass { id: a; icon: tile }
    IconClass { id: b; icon: bin }
    Timer {
        property int n: 0
        interval: 50; running: true; repeat: true
        onTriggered: {
            if (a.proper && a.art < 1 && a.dom.r > 0.7 && !b.proper && b.art < 1 && b.dom.r < 0.3) Qt.quit();
            else if (++n > 100) { console.warn("tile", a.proper, a.art, a.dom, "bin", b.proper, b.art, b.dom); Qt.exit(3); }
        }
    }
}
`
    );
    try {
      const { code, log } = await new Promise((done) => {
        const p = spawn("qml6", [iconFile], { env: cleanEnv });
        let log = "";
        p.stderr.on("data", (d) => { log += d; });
        p.on("close", (code) => done({ code, log }));
      });
      assert.equal(code, 0, `IconClass analysis exited ${code}: ${log}`);
    } finally {
      server.close();
    }
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

console.log("test_r2_wave4_ui_warnings.mjs: ALL PASS");
