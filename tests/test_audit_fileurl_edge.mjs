import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../shared/FileUrl.js", import.meta.url), "utf8").replace(/^\s*\.pragma\s+library\s*/m, "");
const ctx = vm.createContext({ decodeURIComponent, encodeURI });
vm.runInContext(src, ctx, { filename: "shared/FileUrl.js" });

assert.equal(ctx.fromPath("/tmp/evil#x.qml"), "", "local # must not hide a .qml extension");
assert.equal(ctx.fromPath("/tmp/evil?x.js"), "", "local ? must not hide a .js extension");
assert.equal(ctx.fromPath("/tmp/evil#x.png"), "file:///tmp/evil%23x.png");
assert.equal(ctx.fromPath("file:///tmp/x.png#a.qml"), "file:///tmp/x.png#a.qml");
