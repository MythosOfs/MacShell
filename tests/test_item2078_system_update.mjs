import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";

const SRC = process.env.SETTINGS_SRC || new URL("..", import.meta.url).pathname;
const qml = readFileSync(join(SRC, "MacShell", "SettingsPaneSystem.qml"), "utf8");
const cmd = /I18n\.tr\("Update Now"\)[\s\S]*?openTerminalCommand\("([^"]+)"\)/.exec(qml)?.[1];
const tmp = mkdtempSync(join(tmpdir(), "item2078-"));
after(() => rmSync(tmp, { recursive: true, force: true }));
let n = 0;

function run(helpers) {
    const root = join(tmp, String(n++)), bin = join(root, "bin");
    mkdirSync(bin, { recursive: true });
    for (const h of helpers) writeFileSync(join(bin, h), h === "sudo" ? "#!/bin/sh\nexec \"$@\"\n" : `#!/bin/sh\necho ${h} "$@"\n`, { mode: 0o755 });
    const r = spawnSync("/bin/sh", ["-c", cmd], { env: { HOME: root, PATH: bin }, encoding: "utf8", timeout: 10000 });
    assert.equal(r.status, 0);
    return r.stdout.trim();
}

test("Update Now picks paru before yay and distro tools", () => {
    assert.ok(cmd, "Update Now command missing");
    assert.equal(run(["paru", "yay", "pacman", "apt", "dnf", "sudo"]), "paru -Syu");
    assert.equal(run(["yay", "pacman", "apt", "dnf", "sudo"]), "yay -Syu");
    assert.equal(run(["pacman", "apt", "dnf", "sudo"]), "pacman -Syu");
    assert.equal(run(["apt", "dnf", "sudo"]), "apt update\napt upgrade");
    assert.equal(run(["dnf", "sudo"]), "dnf upgrade");
});
