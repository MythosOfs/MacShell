// Regression tests for R2-Wave 12 E2E Block-A blockers:
// 1. SpotlightContent.qml: no reactive property write (semRequestedInItems) inside spResults/items() evaluation.
// 2. NotificationPopups.qml: dismiss() before synchronous-close-capable barRef callbacks (no post-destroy TypeError).
// 3. MacBar.qml: brightness readback matching Math.round(brightness * 100) must not trigger a phantom brightness OSD.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const readQml = (name) => readFileSync(new URL(`../MacShell/${name}`, import.meta.url), "utf8");
const spotQml = readQml("SpotlightContent.qml");
const popupsQml = readQml("NotificationPopups.qml");
const barQml = readQml("MacBar.qml");

function extractFn(src, name) {
    const marker = `function ${name}(`;
    const sigStart = src.indexOf(marker);
    assert.ok(sigStart >= 0, `Could not find ${marker}`);
    const paramsStart = sigStart + marker.length;
    const paramsEnd = src.indexOf(")", paramsStart);
    const params = src.slice(paramsStart, paramsEnd).split(",").map((s) => s.trim()).filter(Boolean);
    const bodyStart = src.indexOf("{", paramsEnd);
    let depth = 0;
    for (let i = bodyStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return { params, body: src.slice(bodyStart + 1, i) };
    }
    throw new Error(`Unclosed function ${name}`);
}

function extractHandler(src, anchor, label) {
    const idx = src.indexOf(anchor);
    assert.ok(idx >= 0, `Could not find ${label}`);
    const braceStart = src.indexOf("{", idx + anchor.length - 1);
    assert.ok(braceStart >= 0, `Could not find opening brace for ${label}`);
    let depth = 0;
    for (let i = braceStart; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) return src.slice(braceStart + 1, i);
    }
    throw new Error(`Unclosed handler ${label}`);
}

test("SpotlightContent items() does not mutate semRequestedInItems and deduplicates requestSemantic", () => {
    assert.equal(
        /semRequestedInItems/.test(spotQml),
        false,
        "semRequestedInItems reactive property must be removed to eliminate spResults binding loop"
    );

    const itemsSpec = extractFn(spotQml, "items");
    const semSpec = extractFn(spotQml, "semanticItems");
    const semImplSpec = extractFn(spotQml, "semanticItemsImpl");

    const laterCalls = [];
    const writes = [];
    const Qt = {
        callLater(fn, ...args) { laterCalls.push([fn, args]); },
    };
    const rawSc = {
        resultsFor: "hello world",
        semResultsFor: "hello world",
        rows: [{ title: "Note A", kind: "note" }],
        semRows: [{ title: "Semantic Hit", kind: "semantic" }],
        request: function request() {},
        requestSemantic: function requestSemantic() {},
        semanticWanted: (s) => s.length >= 2,
        semanticQueryOf: (s) => s,
    };
    const sc = new Proxy(rawSc, {
        set(target, prop, value) {
            writes.push([String(prop), value]);
            target[prop] = value;
            return true;
        },
    });
    const runSemanticItemsImpl = new Function(...semImplSpec.params, "sc", "Qt", "semResultsFor", "semRows", "semanticWanted", "semanticQueryOf", semImplSpec.body);
    const runSemanticItems = new Function(...semSpec.params, "sc", semSpec.body);
    const runItems = new Function(...itemsSpec.params, "sc", "Qt", "resultsFor", "rows", itemsSpec.body);

    sc.semanticItemsImpl = (q, taken, skip) => runSemanticItemsImpl(q, taken, skip, sc, Qt, sc.semResultsFor, sc.semRows, sc.semanticWanted, sc.semanticQueryOf);
    sc.semanticItems = (q, taken) => runSemanticItems(q, taken, sc);
    writes.length = 0;

    // Via items(): semantic rows merged, zero property writes, requestSemantic queued exactly once
    const merged = runItems("hello world", [], sc, Qt, sc.resultsFor, sc.rows);
    assert.deepEqual(merged.map((r) => r.title), ["Note A", "Semantic Hit"]);
    assert.deepEqual(writes, [], "items() must not write any property on sc during binding evaluation");
    const semCallsFromItems = laterCalls.filter(([fn]) => fn === sc.requestSemantic);
    assert.equal(semCallsFromItems.length, 1, "items() must schedule requestSemantic exactly once");

    // Direct call via semanticItems(q, taken) still schedules requestSemantic once
    laterCalls.length = 0;
    const direct = sc.semanticItems("hello world", []);
    assert.deepEqual(direct.map((r) => r.title), ["Semantic Hit"]);
    const semCallsDirect = laterCalls.filter(([fn]) => fn === sc.requestSemantic);
    assert.equal(semCallsDirect.length, 1, "direct semanticItems(q, taken) must schedule requestSemantic");
});

test("NotificationPopups handlers dismiss before synchronous-close barRef calls", () => {
    const cases = [
        {
            label: "MouseArea.onClicked",
            anchor: "onClicked: {",
            callName: "notifActivate",
            argDecl: "",
            argVal: undefined,
            resident: false,
            hasInlineReply: false,
            expectDismiss: true,
        },
        {
            label: "onActionClicked (non-resident)",
            anchor: "onActionClicked: actionId => {",
            callName: "notifInvokeAction",
            argDecl: "actionId",
            argVal: "open",
            resident: false,
            hasInlineReply: false,
            expectDismiss: true,
        },
        {
            label: "onActionClicked (resident)",
            anchor: "onActionClicked: actionId => {",
            callName: "notifInvokeAction",
            argDecl: "actionId",
            argVal: "like",
            resident: true,
            hasInlineReply: false,
            expectDismiss: false,
        },
        {
            label: "onReplySubmitted (non-resident)",
            anchor: "onReplySubmitted: txt => {",
            callName: "notifSendReply",
            argDecl: "txt",
            argVal: "ok",
            resident: false,
            hasInlineReply: true,
            expectDismiss: true,
        },
        {
            label: "onReplySubmitted (resident)",
            anchor: "onReplySubmitted: txt => {",
            callName: "notifSendReply",
            argDecl: "txt",
            argVal: "ok",
            resident: true,
            hasInlineReply: true,
            expectDismiss: false,
        },
        {
            label: "onReplyChipClicked (inline reply)",
            anchor: "onReplyChipClicked: txt => {",
            callName: "notifReplyChip",
            argDecl: "txt",
            argVal: "Thanks!",
            resident: false,
            hasInlineReply: true,
            expectDismiss: true,
        },
        {
            label: "onReplyChipClicked (copy only, no inline reply)",
            anchor: "onReplyChipClicked: txt => {",
            callName: "notifReplyChip",
            argDecl: "txt",
            argVal: "Thanks!",
            resident: false,
            hasInlineReply: false,
            expectDismiss: false,
        },
    ];

    for (const c of cases) {
        const body = extractHandler(popupsQml, c.anchor, c.label);
        const events = [];
        let destroyed = false;
        // Simulate Quickshell destroying the Repeater delegate synchronously during barRef.<call>()
        const toast = {
            get nid() {
                if (destroyed) throw new TypeError("QQmlVMEMetaObject invalid context: nid");
                return 42;
            },
            dismiss() {
                if (destroyed) throw new TypeError("Property 'dismiss' of object QQuickItem is not a function");
                events.push("dismiss");
            },
        };
        const barRef = {
            notifRefs: { 42: { resident: c.resident, hasInlineReply: c.hasInlineReply } },
            [c.callName]() {
                events.push(c.callName);
                destroyed = true;
                return c.hasInlineReply;
            },
        };
        const fn = c.argDecl
            ? new Function(c.argDecl, "toast", "barRef", body)
            : new Function("toast", "barRef", body);
        if (c.argDecl) fn(c.argVal, toast, barRef);
        else fn(toast, barRef);

        const expected = c.expectDismiss ? ["dismiss", c.callName] : [c.callName];
        assert.deepEqual(events, expected, `${c.label}: unexpected event order`);
    }
});

test("MacBar brightness readback ignores matching rounded integer percent and accepts real changes", () => {
    const refreshSpec = extractFn(barQml, "refreshBrightness");
    const runRefresh = new Function(
        "brightMode", "brightKnown", "brightProc", "brightSet", "brightApply",
        "brightPending", "brightDev", "blCurFile", "blMaxFile", "backlightPct", "state",
        refreshSpec.body.replace(/\bbrightness\b/g, "state.brightness"),
    );

    const osdChanges = [];
    const state = {
        _b: 0.8234,
        get brightness() { return this._b; },
        set brightness(v) { this._b = v; osdChanges.push(v); },
    };
    const idle = { running: false };
    const noopFile = { reload() {}, text() { return "82"; } };

    // Readback matches Math.round(0.8234 * 100) === 82 -> no reassignment, no phantom OSD
    runRefresh("bl", true, idle, idle, idle, -1, "amdgpu_bl0", noopFile, noopFile, () => 82, state);
    assert.deepEqual(osdChanges, [], "sysfs readback matching rounded percent must not trigger onBrightnessChanged");

    // Genuine external change (30% != 82%) -> updates brightness
    runRefresh("bl", true, idle, idle, idle, -1, "amdgpu_bl0", noopFile, noopFile, () => 30, state);
    assert.deepEqual(osdChanges, [0.3], "genuine brightness change must still update brightness");

    // brightProc onStreamFinished path: same rounded guard
    const procIdx = barQml.indexOf("id: brightProc");
    assert.ok(procIdx >= 0, "brightProc must exist");
    const streamBody = extractHandler(barQml.slice(procIdx, procIdx + 800), "onStreamFinished: {", "brightProc.onStreamFinished");
    const rootState = {
        brightMode: "bl",
        brightKnown: true,
        brightDev: "e2e_bl",
        _b: 0.8234,
        get brightness() { return this._b; },
        set brightness(v) { this._b = v; rootChanges.push(v); },
    };
    const rootChanges = [];
    const runStream = new Function("text", "root", streamBody);

    runStream("bl 82 e2e_bl\n", rootState);
    assert.deepEqual(rootChanges, [], "brightProc readback matching rounded percent must not trigger onBrightnessChanged");

    runStream("bl 40 e2e_bl\n", rootState);
    assert.deepEqual(rootChanges, [0.4], "brightProc genuine brightness change must still update brightness");
});

test("MacBar asks the brightness script once more, not on every tick, when the backlight cannot be read from sysfs", () => {
    const procIdx = barQml.indexOf("id: brightProc");
    const root = {
        brightMode: "bl", brightKnown: true, brightPending: -1, brightness: 0.5, brightDev: "bl0", brightUnreadable: "",
        brightProc: { starts: 0, get running() { return false; }, set running(v) { this.starts++; } },
        brightSet: { running: false }, brightApply: { running: false },
        blCurFile: { reload() {}, text: () => root.sysfs }, blMaxFile: { reload() {}, text: () => "100" },
        backlightPct: (cur) => isNaN(cur) ? -1 : cur, sysfs: "",
    };
    const refresh = new Function("root", `with (root) {${extractFn(barQml, "refreshBrightness").body}}`);
    const stream = new Function("text", "root", extractHandler(barQml.slice(procIdx, procIdx + 800), "onStreamFinished: {", "brightProc.onStreamFinished"));
    const ticks = (device, n) => {               // the poll timer runs only while a device is known
        for (let i = 0; i < n; i++) {
            if (root.brightDev === "") continue;
            const before = root.brightProc.starts;
            refresh(root);
            if (root.brightProc.starts > before) stream(`bl 40 ${device}\n`, root);
        }
    };
    ticks("bl0", 10);
    assert.equal(root.brightProc.starts, 1, "an unreadable device must not start the script on every tick");
    assert.equal(root.brightness, 0.4, "the script's value counts");

    stream("bl 40 bl1\n", root);                 // another device that can be read is polled in-process again
    root.sysfs = "70";
    ticks("bl1", 3);
    assert.deepEqual([root.brightDev, root.brightness, root.brightProc.starts], ["bl1", 0.7, 1]);

    root.sysfs = "";                             // one failed read, then Control Center opens with the device readable again
    ticks("bl1", 3);
    assert.equal(root.brightDev, "");
    root.sysfs = "30";
    refresh(root);
    stream("bl 30 bl1\n", root);
    assert.equal(root.brightDev, "bl1", "a device that recovers is polled again");
});
