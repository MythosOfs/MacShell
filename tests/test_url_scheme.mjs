// Clipboard/quicklink URLs handed to xdg-open must stay on a small scheme allowlist (#379).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

function loadPragmaLib(relPath, exportsList) {
    const src = readFileSync(new URL(`../${relPath}`, import.meta.url), "utf8")
        .replace(/^\s*\.pragma\s+library\s*/m, "");
    return new Function(`${src}\nreturn { ${exportsList.join(", ")} };`)();
}

const FileUrl = loadPragmaLib("shared/FileUrl.js", ["safeOpenUrl"]);

for (const good of [
    "https://example.com/a?b=1",
    "http://example.com",
    "mailto:someone@example.com",
    "www.example.com/path",
    "example.org",
    "  https://example.com/x  ",
]) {
    assert.ok(FileUrl.safeOpenUrl(good) !== "", `should be allowed: ${good}`);
}
assert.equal(FileUrl.safeOpenUrl("www.example.com/path"), "https://www.example.com/path");

for (const bad of [
    "file:///etc/passwd",
    "file:///$HOME/.ssh/id_rsa",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "/usr/bin/kitty",
    "//example.com/x",
    "foo/bar",
    "not a url",
    "",
    "   ",
]) {
    assert.equal(FileUrl.safeOpenUrl(bad), "", `should be refused: ${bad}`);
}

// The desktop clipboard drop path must use the guard, not pass en.text straight to xdg-open.
const bar = readFileSync(new URL("../MacShell/MacBar.qml", import.meta.url), "utf8");
assert.ok(bar.includes("FileUrl.safeOpenUrl(en.text)"), "clipOpen must route clipboard URLs through the scheme guard");
assert.ok(!/clipOpen[\s\S]{0,600}xdg-open\"\,\s*\/\^www/.test(bar), "clipOpen must not inline the old www-only check");

console.log("ok: clipboard URL scheme allowlist");
