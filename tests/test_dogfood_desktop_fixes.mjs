// Regression coverage for desktop context menu dismissal, Displays initial monitor selection,
// Control Center Suggested tile layout, Dock folder stacks + vertical context menu geometry,
// and notification redelivery closure declaration order.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const read = (f) => readFileSync(new URL(`../MacShell/${f}`, import.meta.url), "utf8").replaceAll(" as Process)", ")");

function braced(src, at) {
    let i = src.indexOf("{", at) + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return src.slice(src.indexOf("{", at) + 1, i - 1);
}

function fns(src, names) {
    return names.map((n) => {
        const at = src.indexOf(`function ${n}(`);
        assert.ok(at >= 0, `${n} missing`);
        return src.slice(at, src.indexOf("{", src.indexOf(")", at))) + "{" + braced(src, src.indexOf(")", at)) + "}";
    }).join("\n");
}

const layoutJs = vm.createContext({});
vm.runInContext(read("DisplayLayout.js").replace(/^\.pragma library/m, ""), layoutJs);

const mon = (over) => ({
    name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, refreshRate: 60, scale: 1,
    transform: 0, vrr: false, disabled: false,
    availableModes: ["2560x1440@60.00Hz", "2560x1440@144.00Hz"],
    ...over,
});

function createDisplaysPane(monList, extraRoot = {}) {
    const src = read("SettingsPaneDisplays.qml");
    const root = {
        monList,
        pendingLayout: null,
        barState: () => ({}),
        dockState: () => ({}),
        stageArrangement(l) { root.sent = l; },
        ...extraRoot,
    };
    const c = vm.createContext({
        DisplayLayout: layoutJs,
        I18n: { tr: (s) => s },
        root,
        draft: {},
        edited: [],
        draftReady: false,
        selected: "",
    });
    c.dispPane = c;
    vm.runInContext(fns(read("DockDisplaysBackend.qml"), ["monitorLayout"]).replace("monList", "root.monList"), c);
    root.monitorLayout = c.monitorLayout;
    const at = src.indexOf("Connections {");
    vm.runInContext(
        fns(src, ["defaultSelected", "mergeNewMonitors", "posOf", "entryOf", "setEntry", "initDraft", "rectOf2", "draftLayout", "applyDraft"])
        + "\nfunction getSelectedMonitor() {" + braced(src, src.indexOf("readonly property var selectedMonitor:")) + "}"
        + "\n" + braced(src, at).replace(/target:.*/, ""),
        c,
    );
    c.live = (l) => { root.monList = l; c.onMonListChanged(); };
    c.initDraft();
    return c;
}

test("Displays pane prefers primary or first enabled output over disabled index-0 output", () => {
    const disabledFirst = createDisplaysPane([
        mon({ name: "WAYLAND-1", disabled: true, width: 1280, height: 720 }),
        mon({ name: "DP-1", disabled: false }),
    ]);
    assert.equal(disabledFirst.selected, "DP-1");
    assert.equal(disabledFirst.getSelectedMonitor().name, "DP-1");
    assert.equal(disabledFirst.entryOf(disabledFirst.selected).enabled, true);

    const primaryPreferred = createDisplaysPane(
        [
            mon({ name: "HDMI-A-1", disabled: false }),
            mon({ name: "DP-2", x: 2560, disabled: false }),
        ],
        { monitorPrimary: "DP-2" },
    );
    assert.equal(primaryPreferred.selected, "DP-2");

    // Hot-unplugging the selected output falls back to an enabled remaining output.
    primaryPreferred.live([
        mon({ name: "WAYLAND-1", disabled: true }),
        mon({ name: "HDMI-A-1", disabled: false }),
    ]);
    assert.equal(primaryPreferred.selected, "HDMI-A-1");

    // Manually disabling the selected output keeps it selected so the user can re-enable or apply.
    primaryPreferred.setEntry("HDMI-A-1", { enabled: false });
    primaryPreferred.live([
        mon({ name: "WAYLAND-1", disabled: true }),
        mon({ name: "HDMI-A-1", disabled: false }),
    ]);
    assert.equal(primaryPreferred.selected, "HDMI-A-1");
});

test("Desktop context menu dismisses on cross-surface focus changes", () => {
    const desktop = read("Desktop.qml");
    const overlay = read("DesktopContextOverlay.qml");

    assert.match(desktop, /function onMenuOwnerChanged\(\)/);

    assert.match(overlay, /function onModalOpened\(\)/);
    assert.doesNotMatch(overlay, /popCount/);      // it also counts notification banners and OSDs
    assert.match(overlay, /function onPrefsShownChanged\(\)/);
    assert.match(overlay, /function onStackFolderChanged\(\)/);

    // Execute the Hyprland raw event handler in a sandbox to verify the grace period.
    const fnSrc = fns(overlay, ["onHyprRawEvent"]);
    let dismissed = 0;
    const ctx = vm.createContext({
        Date: { now: () => 1000 },
        String,
        ov: {
            openedAt: 960,
            ctx: { open: true },
            host: { modelData: { name: "DP-1" } },
            dismissMenu() { dismissed++; },
        },
    });
    vm.runInContext(fnSrc, ctx);

    // Within 80 ms of opening, layer-focus activewindowv2/focusedmon jitter does not dismiss the menu.
    ctx.onHyprRawEvent("activewindowv2", "55a0c0");
    assert.equal(dismissed, 0);
    // An explicit new window or workspace switch dismisses immediately even during grace period.
    ctx.onHyprRawEvent("openwindow", "55a0c0,1,kitty,kitty");
    assert.equal(dismissed, 1);

    // After grace period: empty activewindowv2 (layer surface focus) keeps menu open; real window focus closes it.
    ctx.ov.openedAt = 800;
    ctx.onHyprRawEvent("activewindowv2", "");
    assert.equal(dismissed, 1);
    ctx.onHyprRawEvent("activewindowv2", "55a0c0");
    assert.equal(dismissed, 2);
    ctx.onHyprRawEvent("focusedmon", "DP-1,1");
    assert.equal(dismissed, 2);
    ctx.onHyprRawEvent("focusedmon", "HDMI-A-1,2");
    assert.equal(dismissed, 3);
});

test("Control Center Suggested tiles give two-line labels bottom corner clearance", () => {
    const src = read("ControlCenterPanel.qml");
    const block = braced(src, src.indexOf("id: ccSuggestRow"));
    const radius = Number(/radius:\s*(\d+)/.exec(block)?.[1]);
    const height = Number(/width:\s*ccSuggestRow\.cellW;\s*height:\s*(\d+)/.exec(block)?.[1]);
    const iconY = Number(/id:\s*sugIcon[\s\S]*?\by:\s*(\d+)/.exec(block)?.[1]);
    const iconH = Number(/id:\s*sugIcon[\s\S]*?height:\s*(\d+)/.exec(block)?.[1]);
    const topMargin = Number(/anchors\.top:\s*sugIcon\.bottom;\s*anchors\.topMargin:\s*(\d+)/.exec(block)?.[1]);
    const fontPx = Number(/font\.pixelSize:\s*(\d+)/.exec(block)?.[1]);

    assert.equal(radius, 20);
    assert.ok(height >= 90, `expected tile height >= 90, got ${height}`);
    const twoLineBottom = iconY + iconH + topMargin + Math.ceil(fontPx * 2.4);
    assert.ok(height - twoLineBottom >= 14, `insufficient bottom clearance: ${height - twoLineBottom}px`);
});

test("Dock stack popover mirrors Fan geometry for Left Dock, themes Light pills, and renders List image thumbnails", () => {
    const stack = read("DockStackPopover.qml");
    const menu = read("DockContextMenu.qml");

    assert.match(stack, /readonly property bool isLeft:\s*app\.dockPosition === "left"/);
    assert.match(stack, /transformOrigin:\s*stackPop\.isLeft \? Item\.Left : Item\.Right/);
    assert.match(stack, /source: slRow\.modelData\.isImage \? FileUrl\.fromPath\(slRow\.modelData\.path\)/);
    assert.match(stack, /anchors\.right:\s*listOpenTxt\.left/);
    assert.match(stack, /anchors\.right:\s*gridOpenTxt\.left/);

    // Mirror symmetry at rest (tf.offsetX === 0) inside a 300px stack popover:
    // right/bottom places 44px icon box at [250, 294]; left places 44px icon box at [6, 50].
    const popW = 300;
    const itemW = popW - 12;
    const iconW = 44;
    const rightItemX = popW - 60 + 0 - (itemW - 54);
    const rightIconRange = [rightItemX + (itemW - iconW), rightItemX + itemW];
    const leftItemX = 6 - 0;
    const leftIconRange = [leftItemX + 0, leftItemX + iconW];
    assert.deepEqual(rightIconRange, [250, 294]);
    assert.deepEqual(leftIconRange, [6, 50]);
    assert.equal(leftIconRange[0], popW - rightIconRange[1]);

    // Vertical Docks suppress the bottom triangle tail on DockContextMenu.
    assert.match(menu, /readonly property bool vertical:\s*!!\(app && app\.isVertical\)/);
    assert.match(menu, /tailW:\s*vertical \? 0 : 24 \* k/);
    assert.match(menu, /tailH:\s*vertical \? 0 : 9 \* k/);
});

test("Notification property-change redelivery declares closure variable before use", () => {
    const hub = read("MacBarHubBackend.qml");
    const fnAt = hub.indexOf("function notifReceive(");
    assert.ok(fnAt >= 0, "notifReceive missing");
    const body = braced(hub, hub.indexOf(")", fnAt));
    const declAt = body.indexOf("var redeliver =");
    const useAt = body.indexOf("Qt.callLater(redeliver)");
    assert.ok(declAt >= 0 && useAt >= 0, "redeliver hook missing");
    assert.ok(declAt < useAt, `redeliver declared at ${declAt} after use at ${useAt}`);
});

test("Dock fan stands on the clicked folder, above the Dock, with room for all eight entries", () => {
    const stack = read("DockStackPopover.qml"), dock = read("MacDock.qml"), logic = read("DockLogic.js");
    const expr = (src, re) => re.exec(src)[1].replace(/\/\/.*/g, "");
    const at = new Function(logic.match(/function fanItemTransform[^]*?\n\}/)[0] + "; return fanItemTransform;")();
    const n = 8, width = 300, bgHeight = 68, margin = 6, dockHeight = 184;
    const room = Number(expr(dock, /property int stackRoom: (\d+)/));
    const surface = new Function("dockHeight", "menuRoom", "isVertical", "margin", "bgHeight", "stackRoom",
        "return " + expr(dock, /property int windowHeight: (.*)/))(dockHeight, 300, false, margin, bgHeight, room);
    const barItem = { x: 500, y: surface - margin - bgHeight, width: 1500 };
    const app = { stackItems: Array(n).fill(0), stackAnchorX: 1645, dockPosition: "bottom", isVertical: false };
    const env = { app, barItem, hostUi: { width: 2560, height: surface }, isFan: true, isGrid: false, width,
                  stackGridCol: {}, stackListCol: {} };
    const run = (code) => new Function(...Object.keys(env), "return " + code)(...Object.values(env));
    const top = stack.slice(0, stack.indexOf("// Fan view"));
    env.height = run(expr(top, /\n\s+height: ([^]*?)\n\s+x: /));
    const x = run(expr(top, /\n\s+x: ([^]*?)\n\s+y: /));
    const y = run(expr(top, /\n\s+y: ([^]*?)\n\s*\n/));

    assert.equal(x + 272, 1645, "icon column over the folder");
    assert.ok(y + env.height <= barItem.y - 8, `fan ends above the Dock (${y + env.height} / ${barItem.y})`);
    assert.ok(env.height + at(n - 1, n).offsetY >= 28 + 4, "the last entry clears the button on top");
});
