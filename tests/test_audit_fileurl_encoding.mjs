import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const src = readFileSync(new URL("../MacShell/shared/FileUrl.js", import.meta.url), "utf8")
    .replace(/^\s*\.pragma\s+library\s*/m, "");
const FileUrl = new Function(`${src}\nreturn { fromPath };`)();

assert.equal(FileUrl.fromPath("/tmp/evil%2Eqml"), "", "percent-encoded .qml must be rejected");
assert.equal(FileUrl.fromPath("/tmp/evil%2ejs"), "", "percent-encoded .js must be rejected");
assert.equal(FileUrl.fromPath("/tmp/evil%252Eqml"), "", "double-encoded .qml must be rejected");
assert.equal(FileUrl.fromPath("/tmp/evil%25252Efrag"), "", "triple-encoded .frag must be rejected");
assert.equal(FileUrl.fromPath("file:///tmp/evil%252Eqml"), "", "encoded existing file URL must be rejected");

assert.equal(FileUrl.fromPath("/tmp/photo%20one.png"), "file:///tmp/photo%2520one.png");
assert.equal(FileUrl.fromPath("/tmp/100% real.png"), "file:///tmp/100%25%20real.png");
assert.equal(FileUrl.fromPath("/tmp/a#b?c.png"), "file:///tmp/a%23b%3Fc.png");
assert.equal(FileUrl.fromPath("/tmp/evil%23frag.qml"), "", "encoded # must not hide the extension");

console.log("ok: file URL encoding audit");
