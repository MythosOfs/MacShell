// Desktop-experience round 1, visual polish: Control Center pills and sliders, Notification Center chrome and fallback
// icons, Spotlight hover/selection and glass, and the Settings window (sidebar affordance, seam, General header, Dock
// preview, disabled rows, one active-pane Loader). Structural checks plus the real JS pulled out of the QML and executed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadSources } from "../scripts/gen-settings-index.mjs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
// the balanced {...} or [...] that starts at `open` (an index of "{" or "[")
const balanced = (src, open) => {
    const o = src[open], c = o === "{" ? "}" : "]";
    let depth = 0;
    for (let i = open; i < src.length; i++) {
        if (src[i] === o) depth++;
        else if (src[i] === c && --depth === 0) return src.slice(open, i + 1);
    }
    throw new Error(`unbalanced ${o} at ${open}`);
};
const after = (src, marker, ch) => {
    const at = src.indexOf(marker);
    assert.ok(at >= 0, `marker missing: ${marker}`);
    return balanced(src, src.indexOf(ch, at));
};
const num = (src, re, what) => {
    const m = src.match(re);
    assert.ok(m, `${what} not found`);
    return Number(m[1]);
};

const ccButton = read("MacShell/CCButton.qml");
const cc = read("MacShell/ControlCenterPanel.qml");
const notif = read("MacShell/NotifCenterPanel.qml");
const notifBody = read("MacShell/NotifBody.qml");
const spot = read("MacShell/SpotlightPanel.qml");
const settings = Object.values(loadSources()).join("\n");

// ── V2: a 2-column pill has room for "Game Mode" without an ellipsis ──
{
    const iconD = num(ccButton, /d: btn\.isBig \? 44 : (\d+)/, "pill icon size");
    const iconX = num(ccButton, /x: btn\.isSmall \? \(btn\.width - width\) \/ 2 : (\d+)/, "pill icon x");
    const textX = num(ccButton, /x: btn\.isBig \? 14 : (\d+)/, "pill text x");
    const reserve = num(ccButton, /btn\.arrowShown && btn\.isWide \? 28 : (\d+)/, "pill right reserve");
    assert.match(ccButton, /y: btn\.isBig \? 12 : \(btn\.height - height\) \/ 2/, "pill icon stays vertically centred");
    assert.equal(iconD, 36);
    assert.equal(iconX, 10);
    assert.ok(textX >= iconX + iconD + 6, "label clears the icon with a gap");
    assert.ok(textX - (iconX + iconD) <= 10, "label stays close to the icon");
    // Control Center grid: 4 columns, 6 px gap; the measured 2-column pill is ~148 px wide
    const pill = 148;
    const before = pill - 62 - 12, now = pill - textX - reserve;
    // "Game Mode" at 13 px DemiBold measures ~76-80 px in Open Runde / Inter (it elided at 74 px)
    assert.ok(before < 76, "sanity: the old budget really elided");
    assert.ok(now >= 82, `2-column label budget ${now} px fits "Game Mode"`);
}

// ── V5 / V6: Sound slider without a second speaker; idle Now Playing transport readable and without a dead gap ──
{
    const sound = after(cc, "id: cSound", "{");
    const slider = after(sound, "CCSlider {", "{");
    assert.doesNotMatch(slider, /rightKind:\s*"speaker"/, "the mute button already shows the speaker");
    assert.match(slider, /rightKind:\s*""/);
    assert.match(sound, /CCBtn \{[\s\S]*kind: "speaker"/, "the mute button keeps its speaker glyph");
    const np = after(cc, "id: cNowPlaying", "{");
    assert.match(np, /opacity: np\.pl \? 1 : 0\.62/);
    assert.doesNotMatch(np, /opacity: np\.pl \? 1 : 0\.4\b/);
    // the idle title is centred between the cover (12 + 52) and the transport row (h - 38) of the 2x2 tile
    const yExpr = np.match(/\(np\.pl \? 66 : (\(art\.y[^\n]*\/ 2)\)\)\n/);
    assert.ok(yExpr, "idle title position");
    const tileH = 2 * 66 + 6, title = 16;
    const y = new Function("art", "ctrlRow", "height", `return (${yExpr[1]});`)({ y: 12, height: 52 }, { y: tileH - 38 }, title);
    const gapAbove = y - 64, gapBelow = (tileH - 38) - (y + title);
    assert.ok(Math.abs(gapAbove - gapBelow) <= 1, `balanced idle gaps ${gapAbove}/${gapBelow}`);
    assert.ok(gapBelow < 18, "less dead space between the idle title and the controls than before (18 px)");
}

// ── V7 / V8 / V9: Notification Center title, legible weekday + empty weather, one clean glass edge ──
{
    assert.match(notif, /I18n\.tr\("Notification Center"\)/);
    assert.doesNotMatch(notif, /Notification system/);
    assert.doesNotMatch(notif, /#FF453A/i, "the low-contrast red is gone");
    assert.match(notif, /barCtx\.effDark \? "#FF8A80" : "#D70015"/, "weekday coral per theme");
    const wx = after(notif, "id: wxCard", "{");
    assert.match(wx, /wxEmpty \? Qt\.rgba\(palCtx\.fg\.r, palCtx\.fg\.g, palCtx\.fg\.b, 0\.78\) : palCtx\.fg2/,
        "empty weather text uses the full foreground");
    const border = after(notif, "MenuBorder {", "{");
    assert.match(border, /outline: false/, "no dark hairline outside the glass rim");
    assert.equal((notif.match(/MenuBorder \{/g) || []).length, 1);
    // MenuBorder's outline is the dark outer hairline the flag turns off
    assert.match(read("MacShell/MenuBorder.qml"), /visible: mb\.outline[\s\S]*anchors\.margins: -1/);
}

// ── V10: notifications without a loadable icon get an app-specific glyph and colour ──
{
    const list = after(notifBody, "readonly property var fallbackIcons:", "[");
    const fn = after(notifBody, "readonly property var fallbackIcon:", "{");
    const pick = (app) => new Function("nb", "fallbackIcons", fn)({ app }, new Function(`return ${list};`)());
    const glyphs = read("MacShell/Glyph.qml");
    const cases = {
        Messages: "smile", Mail: "mail", Thunderbird: "mail", Calendar: "clock", Reminders: "check", Terminal: "cpu",
        ghostty: "cpu", Music: "note", Spotify: "note", System: "gear", Settings: "gear", Downloads: "folder",
        Browser: "globe", Firefox: "globe", Discord: "gamepad", Slack: "briefcase", NetworkManager: "wifi",
    };
    for (const [app, glyph] of Object.entries(cases)) {
        const r = pick(app);
        assert.ok(r, `${app} has a fallback`);
        assert.equal(r.g, glyph, `${app} glyph`);
        assert.match(r.c, /^#[0-9A-F]{6}$/i);
        assert.ok(glyphs.includes(`k === "${r.g}"`), `Glyph.qml draws ${r.g}`);
    }
    assert.notEqual(pick("Messages").c, pick("Mail").c, "apps differ in colour too");
    assert.notEqual(pick("Calendar").c, pick("Music").c);
    assert.equal(pick("some-unknown-tool"), null, "unknown apps keep the accent bell");
    assert.equal(pick(""), null);
    assert.match(notifBody, /kind: nb\.fallbackIcon \? nb\.fallbackIcon\.g : "bell"/);
    assert.match(notifBody, /color: nb\.fallbackIcon \? nb\.fallbackIcon\.c : nb\.t\.accent/);
    assert.match(notifBody, /visible: nimg\.status !== Image\.Ready/, "the fallback still only shows without an image");
}

// ── V11: a resting pointer never steals the selection; Return after open / typing launches row 1 ──
{
    const fnStart = spot.indexOf("function hoverSelect(p, idx)");
    assert.ok(fnStart >= 0);
    const body = balanced(spot, spot.indexOf("{", fnStart));
    const reset = balanced(spot, spot.indexOf("{", spot.indexOf("function resetPointer()")));
    const root = { pointerMoved: false, pointerX: NaN, pointerY: NaN };
    const picks = balanced(spot, spot.indexOf("{", spot.indexOf("function pointerPicks(p)")));
    root.pointerPicks = new Function("root", `return function (p) { with (root) ${picks} };`)(root);
    const uiCtx = { spSel: 0, spHover: false, spActionOpen: false };
    const hover = new Function("root", "uiCtx", `return function (p, idx) { with (root) ${body} };`)(root, uiCtx);
    const resetPointer = new Function("root", `return function () { with (root) ${reset} };`)(root);

    // the list opens under a pointer that rests on row 3: entered + synthetic position events at the same spot
    hover({ x: 300, y: 200 }, 3);
    hover({ x: 300, y: 200 }, 3);
    hover({ x: 301, y: 201 }, 3);                    // sub-threshold jitter
    assert.equal(uiCtx.spSel, 0, "Return still opens row 1");
    assert.equal(uiCtx.spHover, false);
    hover({ x: 303, y: 202 }, 4);                    // a real move (5 px)
    assert.equal(uiCtx.spSel, 4, "a moving pointer selects");
    assert.equal(uiCtx.spHover, true);
    hover({ x: 303, y: 250 }, 5);
    assert.equal(uiCtx.spSel, 5);
    // typing (query change) re-arms the guard
    resetPointer();
    uiCtx.spSel = 0;
    hover({ x: 303, y: 250 }, 5);
    assert.equal(uiCtx.spSel, 0, "after typing the resting pointer does not move the selection");

    for (const sig of ["onPopChanged", "onSpQueryChanged", "onSpModeChanged"])
        assert.match(spot, new RegExp(`function ${sig}\\(\\) \\{ spotRoot\\.resetPointer\\(\\); \\}`), `${sig} resets`);
    // no row picks the selection on a bare enter any more
    assert.doesNotMatch(spot, /onEntered: \{ if \(uiCtx\.spSel !== \w+\.index\)/);
    for (const r of ["rr", "cr", "ec"]) {
        assert.match(spot, new RegExp(`onEntered: spotRoot\\.hoverSelect\\(mapToItem\\(spotRoot, mouseX, mouseY\\), ${r}\\.index\\)`));
    }
    assert.equal((spot.match(/spotRoot\.hoverSelect\(/g) || []).length, 6, "enter + move on result, clipboard and emoji rows");
}

// ── V12 / V13: translucent smoked search pill, readable and wider result subtitles ──
{
    const smoke = spot.match(/readonly property real smokeLow: Math\.max\(([\d.]+), Math\.min\(([\d.]+),/);
    assert.ok(smoke);
    const [lo, hi] = [Number(smoke[1]), Number(smoke[2])];
    const pill = after(spot, "// smoke: a little denser on top", "{");
    const stops = [...pill.matchAll(/Qt\.rgba\(0, 0, 0, ([^)]*)\)/g)].map((m) => m[1]);
    assert.equal(stops.length, 3);
    for (const tint of [0, 0.3, 0.6, 1]) {
        const smokeLow = Math.max(lo, Math.min(hi, tint));
        for (const s of stops) {
            const a = new Function("spot", `return ${s};`)({ smokeLow });
            assert.ok(a < 0.78, `pill alpha ${a} stays translucent (tint ${tint})`);
            assert.ok(a >= 0.38, "enough smoke for white text");
        }
    }
    assert.doesNotMatch(pill, /0\.9\)|Math\.max\(0\.8/);
    const subExpr = spot.match(/id: rowSub[^]*?\n\s*width: ([^]*?)\n\s*elide:/)[1].replace(/\/\/.*/g, "");
    const mainExpr = spot.match(/id: rowMain[^]*?\n\s*width: ([^]*?)\n\s*elide:/)[1];
    const rowWidths = (row, title, sub) => {
        const rr = { twoLine: false }, parent = { width: row }, rowMain = { implicitWidth: title };
        const subW = new Function("rr", "parent", "rowMain", "implicitWidth", `return ${subExpr};`)(rr, parent, rowMain, sub);
        return [new Function("rr", "parent", "rowSub", `return ${mainExpr};`)(rr, parent, { width: subW }), subW];
    };
    assert.ok(rowWidths(400, 170, 600)[0] >= 170, "a long subtitle never cuts a title that fits");
    assert.deepEqual(rowWidths(400, 60, 90)[1], 90, "a short subtitle shows whole");
    const [mainW, subW] = rowWidths(400, 900, 900);
    assert.ok(mainW > subW && subW > 100 && 50 + mainW + 12 + subW + 16 <= 400, `long texts share the row without overlap (${mainW}/${subW})`);
    assert.doesNotMatch(spot, /parent\.width \* 0\.4\)/);
    assert.match(spot, /color: rr\.sel \? Qt\.rgba\(1, 1, 1, 0\.86\) : spotRoot\.hintInk/);
}

// ── V14: Settings window ──
{
    // one Loader builds only the shown pane (pane coverage itself is pinned by test_settings_nav.mjs)
    const ld = settings.slice(settings.indexOf("id: paneLoader"), settings.indexOf("onLoaded: fadeIn.restart()"));
    assert.match(ld, /readonly property string pane: prefsWindow\.panes\[prefsWindow\.cur\]\.id\n/, "the shown pane is picked by id");
    assert.match(ld, /paneLoader\.setSource\(Qt\.resolvedUrl\("SettingsPane\w+\.qml"\), \{ ctx: prefsWindow, paneId: paneLoader\.pane \}\)/, "a page file per pane, loaded by URL");
    assert.match(ld, /active: prefsWindow\.visible/, "nothing is built while the window is closed");
    assert.match(ld, /asynchronous: true/, "pane instantiation stays off the open path");
    assert.equal((settings.match(/id: paneLoader/g) || []).length, 1);

    // V14a: the sidebar list shows it scrolls (stronger edge fade + overlay scrollbar)
    assert.match(settings, /readonly property real size: 34\n\s*readonly property real topFade/);
    const bar = settings.slice(settings.indexOf("// overlay scrollbar: always faintly there"), settings.indexOf("HoverHandler { id: navScrollHov }"));
    assert.match(bar, /visible: navFlick\.navOverflows/);
    assert.match(bar, /navFlick\.visibleArea\.yPosition/);
    assert.match(bar, /navFlick\.visibleArea\.heightRatio/);
    assert.match(bar, /navFeather\.bottomFade > 0 \? 0\.45 : 0/, "faintly visible while rows hide below");

    // V14b: one crisp divider colour on every seam (glass column, fallback column, the < > pill backdrop)
    assert.match(settings, /readonly property color divider: dark \? Qt\.rgba\(0, 0, 0, 0\.45\) : Qt\.rgba\(0, 0, 0, 0\.10\)/);
    assert.equal((settings.match(/pal\.divider/g) || []).length >= 3, true);
    assert.match(settings, /radius: windowFrame\.radius - sidebar\.inset/, "concentric sidebar corners");

    // V14c: General opens with a header card (row order below stays as the generated search index expects)
    const general = loadSources()["SettingsPaneGeneral.qml"];
    const head = general.indexOf("id: genHead"), upd = general.indexOf('I18n.tr("Software Update")'), lang = general.indexOf('I18n.tr("Language")');
    assert.ok(head > 0 && head < lang && lang < upd, "the header comes first");
    assert.equal((general.match(/I18n\.tr\("Software Update"\)/g) || []).length, 1);
    assert.match(general, /ps\[i\]\.id === "general"/, "the header icon is the General pane's own");

    // V14d: Dock preview magnifies under the pointer only, icons keep an edge on the pill
    const prev = settings.slice(settings.indexOf("id: pv\n"), settings.indexOf('title: I18n.tr("Size")'));
    assert.match(prev, /HoverHandler \{ id: pvHov \}/);
    assert.doesNotMatch(prev, /readonly property int mid:/, "no fixed magnified middle icon");
    const fExpr = prev.match(/readonly property real f: ([^\n]+)/)[1];
    const f = (d) => new Function("d", `return ${fExpr};`)(d);
    assert.equal(f(99), 0, "at rest (pointer outside) no icon is magnified");
    assert.equal(f(0), 1);
    assert.ok(f(1) > 0 && f(1) < 1 && f(3) === 0);
    assert.match(prev, /shadowEnabled: true/);
    assert.match(prev, /Qt\.rgba\(0\.24, 0\.24, 0\.26, root\.glassOpacity\)/);

    // V14e: disabled Icon Tint rows stay readable
    const tint = settings.slice(settings.indexOf('I18n.tr("Icon Tint")'), settings.indexOf('I18n.tr("Unified icon grid")'));
    const ops = [...tint.matchAll(/opacity: root\.iconTint \? 1 : ([\d.]+)/g)].map((m) => Number(m[1]));
    assert.equal(ops.length, 1);
    for (const o of ops) assert.ok(o >= 0.58, `disabled tint opacity ${o}`);
}

// ── V15: the Spotlight text preview wraps at word boundaries, long tokens still break ──
{
    assert.match(spot, /font\.family: "monospace"; font\.pixelSize: 10\s+wrapMode: Text\.WrapAtWordBoundaryOrAnywhere/, "preview words are not split mid-word");
}

// ── hygiene: no ticket / wave markers in the touched production files ──
for (const [name, src] of Object.entries({ ccButton, cc, notif, notifBody, spot, settings }))
    assert.doesNotMatch(src, /\/\/.*(\b(DX1|W4|V1[0-4]|V[2-9])\b|Item 593|\bwave\b)/i, `${name} carries no wave/ticket comments`);

console.log("ok: dx1 w4 visual polish");
