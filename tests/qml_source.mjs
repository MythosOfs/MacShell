// MacBar.qml / MacDock.qml keep cold functions in lazily loaded backend files and forward to them with
// `function f(a) { var b = root.xBackend(); return b ? b.f(a) : fallback; }`. Source-level tests read the host
// file through qmlSource(), which puts each forwarded function's real body back in place and appends the rest of
// every used backend, so the tests check the shipped code as if it still lived in the host file. Backend ids
// (`barCtx.lazyIds.x`) become bare `x`; host members (`barCtx.x` / `dockCtx.x`) become `${prefix}x`, i.e. bare by
// default or `root.x` for tests that run the code against a root mock. MacBarScreen.qml (`uiCtx.x`, its ui item) and
// ShellMain.qml (`hubCtx.x`, its sharedHub) work the same way, always bare.
import { readFileSync } from "node:fs";

const DIR = new URL("../MacShell/", import.meta.url);
const read = (f) => readFileSync(new URL(f, DIR), "utf8");

function fnEnd(src, decl) {
    let i = src.indexOf("{", src.indexOf(")", decl)) + 1;
    for (let depth = 1; depth > 0; i++) depth += src[i] === "{" ? 1 : src[i] === "}" ? -1 : 0;
    return i;
}

export function qmlSource(file, prefix = "") {
    const host = read(file);
    const unprefix = (text, ctx) => text.split(`${ctx}.lazyIds.`).join("")
        .split(`${ctx}.`).join(ctx === "uiCtx" || ctx === "hubCtx" ? "" : prefix);
    const backends = {};
    for (const m of host.matchAll(/(?:Loader|Module) \{ id: (\w+)L;[^\n]*?setSource\(Qt\.resolvedUrl\("(\w+\.qml)"\), \{ (\w+Ctx): (?:root|ui|sharedHub)\b[^\n]*\}\) \}/g))
        backends[m[1]] = { file: m[2], ctx: m[3], src: read(m[2]), used: new Set() };
    let out = "";
    let pos = 0;
    for (const m of host.matchAll(/function (\w+)\([^)]*\) \{ var b = (?:root|ui|sharedHub)\.(\w+)\(\); (?:return b \? b\.|if \(b\) (?:return )?b\.)\1\(/g)) {
        const be = backends[m[2]];
        if (!be) continue;
        const decl = be.src.indexOf(`function ${m[1]}(`);
        if (decl < 0) throw new Error(`${file}: ${m[1]} forwards to ${be.file}, which has no such function`);
        const body = be.src.slice(decl, fnEnd(be.src, decl));
        be.used.add(body);
        out += host.slice(pos, m.index) + unprefix(body, be.ctx);
        pos = fnEnd(host, m.index);
    }
    out += host.slice(pos);
    for (const be of Object.values(backends)) {
        if (!be.used.size) continue;
        let rest = be.src;
        for (const body of be.used) rest = rest.replace(body, "");
        out += `\n// ---- ${be.file} ----\n` + unprefix(rest, be.ctx);
    }
    return out;
}

// new Function(...params, body) for code read with qmlSource(file, "root."): moved code calls the host's functions
// as root.f(), so every function a test injects as a bare parameter after "root" is also put on its root mock.
export function hostFunction(params, body) {
    const fn = new Function(...params, body);
    const r = params.indexOf("root");
    return (...args) => {
        params.slice(r + 1).forEach((name, i) => { if (typeof args[r + 1 + i] === "function") args[r][name] = args[r + 1 + i]; });
        return fn(...args);
    };
}

// Body of Spotlight's settingsItems() / actionItems() with the list it reads (a binding in the shell) built in front of it.
// `src` is qmlSource("MacBar.qml", "root."); the code sees `hub`, `root` and `I18n` of the test.
export function spotlightBody(src, name) {
    const inner = (text, decl) => text.slice(text.indexOf("{", text.indexOf(")", text.indexOf(decl))) + 1, fnEnd(text, text.indexOf(decl)) - 1);
    const search = read("SearchCore.js");
    const list = name === "settingsItems"
        ? `const paneIndex = (function (panes, tr) {${inner(search, "function buildPaneIndex(")}})(hub.dock.settingsPanes, I18n.tr);`
        : `const actionList = (function () {${inner(src, "function buildActions(")}})();`;
    return list + inner(src, `function ${name}(`);
}
