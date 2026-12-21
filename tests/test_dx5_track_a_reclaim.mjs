// A popover or overlay is dropped 45 s after it closed. Its textures go back to the driver only when the render thread syncs
// the next frame of the hosting window, and a closed, idle shell draws none. The shipped timer handlers run here against a
// Loader mock: the unload must be followed by a frame request, and nothing may happen while the panel is open again.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const src = readFileSync(new URL("../MacShell/MacBarScreen.qml", import.meta.url), "utf8");

function component(name) {
    const start = src.indexOf(`component ${name}: Loader {`);
    assert.ok(start >= 0, `component ${name} not found in MacBarScreen.qml`);
    let i = src.indexOf("{", start), depth = 0;
    for (; i < src.length; i++) {
        if (src[i] === "{") depth++;
        else if (src[i] === "}" && --depth === 0) break;
    }
    const body = src.slice(start, i + 1);
    const id = /\bid: (\w+)/.exec(body)[1];
    const timers = {};
    for (const m of body.matchAll(/Timer \{ id: (\w+); interval: (\d+); onTriggered: (.*) \}$/gm)) timers[m[1]] = { interval: +m[2], js: m[3] };
    return { id, timers };
}

function run(name, open) {
    const { id, timers } = component(name);
    const ctx = vm.createContext({});
    const names = Object.keys(timers);
    vm.runInContext(`var collected = 0, updates = 0, started = [];
        function gc() { collected++; }
        var win = { update() { updates++; } };
        var ${id} = { open: ${open}, active: true, Window: { window: win } };
        ${names.map(n => `var ${n} = { start() { started.push("${n}"); } };`).join("\n")}
        ${names.map(n => `function fire_${n}() { ${timers[n].js} }`).join("\n")}`, ctx);
    return { ctx, id, timers, names };
}

for (const name of ["PopLoader", "OverlayLoader"]) {
    test(`${name}: the idle unload asks the window for one more frame`, () => {
        const { ctx, id, timers, names } = run(name, false);
        const idle = names.find(n => timers[n].interval === 45000);
        const frame = names.find(n => n !== idle);
        assert.ok(idle && frame, `${name} needs the 45 s unload timer and a frame timer`);
        assert.ok(timers[frame].interval <= 1000, "the frame follows the unload closely");
        vm.runInContext(`fire_${idle}()`, ctx);
        assert.equal(ctx[id].active, false);
        assert.equal(ctx.collected, 1);
        assert.deepEqual([...ctx.started], [frame]);
        assert.equal(ctx.updates, 0, "the frame waits until the dropped objects are deleted");
        vm.runInContext(`fire_${frame}()`, ctx);
        assert.equal(ctx.updates, 1);
        vm.runInContext(`${id}.Window.window = null; fire_${frame}()`, ctx);
        assert.equal(ctx.updates, 1, "no window (screen gone): nothing to repaint, no throw");
    });

    test(`${name}: reopened before the timeout, nothing is dropped`, () => {
        const { ctx, id, timers, names } = run(name, true);
        const idle = names.find(n => timers[n].interval === 45000);
        vm.runInContext(`fire_${idle}()`, ctx);
        assert.equal(ctx[id].active, true);
        assert.equal(ctx.collected, 0);
        assert.deepEqual([...ctx.started], []);
    });
}
