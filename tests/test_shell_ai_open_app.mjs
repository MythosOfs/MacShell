// Shell AI "open <app>": the spoken phrase goes through the real fast path and runAction against a desktop with several
// image viewers and editors. The two MacShell entries are the shipped .desktop files; nothing is launched.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = rel => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const lib = (rel, names) => new Function(`${read(rel).replace(/^\s*\.pragma\s+library\s*/m, "")}\nreturn { ${names} };`)();
const spot = read("MacShell/SpotlightContent.qml");
const SearchCore = lib("MacShell/SearchCore.js", "buildAppIndex, searchApps, resolveApp: typeof resolveApp === 'function' ? resolveApp : null, roleRequest: typeof roleRequest === 'function' ? roleRequest : null");
const FastPath = lib("MacShell/ShellAiFastPath.js", "parse");

function qmlFunction(name) {
    const start = spot.indexOf(`function ${name}(`);
    assert.ok(start >= 0, `function ${name} missing`);
    let i = spot.indexOf("{", start), depth = 0;
    for (; i < spot.length; i++) {
        if (spot[i] === "{") depth++;
        else if (spot[i] === "}" && --depth === 0) break;
    }
    return spot.slice(start, i + 1);
}
function shipped(id) {
    const get = k => (new RegExp(`^${k}=(.*)$`, "m").exec(read(`applications/${id}.desktop`)) || [, ""])[1];
    const list = k => get(k).split(";").filter(Boolean);
    return { id, name: get("Name"), genericName: get("GenericName"), comment: get("Comment"), keywords: list("Keywords"), categories: list("Categories") };
}
const app = (id, name, genericName = "", categories = [], keywords = [], comment = "") => ({ id, name, genericName, categories, keywords, comment });
const PREVIEW = shipped("macshell-preview"), TEXT = shipped("macshell-text");
const OTHERS = [
    app("org.gnome.Loupe", "Image Viewer", "", ["GNOME", "Graphics", "Viewer"]),
    app("org.kde.gwenview", "Gwenview", "Image Viewer", ["Qt", "KDE", "Graphics", "Viewer"]),
    app("org.gnome.TextEditor", "Text Editor", "", ["GNOME", "Utility", "TextEditor"], ["write", "notepad"]),
    app("vim", "Vim", "Text Editor", ["Utility", "TextEditor"]),
    app("gimp", "GNU Image Manipulation Program", "Image Editor", ["Graphics", "2DGraphics", "RasterGraphics"]),
    app("helium", "Helium", "Web Browser", ["Network", "WebBrowser"]),
    app("firefox", "Firefox", "Web Browser", ["Network", "WebBrowser"]),
    app("com.mitchellh.ghostty", "Ghostty", "Terminal", ["System", "TerminalEmulator"]),
    app("org.kde.konsole", "Konsole", "Terminal", ["System", "TerminalEmulator"]),
    app("dev.noctalia.luciole", "Luciole", "File Manager", ["System", "FileManager"]),
    app("mpv", "mpv Media Player", "Multimedia player", ["AudioVideo", "Player", "Video"]),
    app("org.gnome.Calculator", "Calculator", "", ["Utility", "Calculator"]),
    app("nwg-look", "nwg-look", "GTK Settings", ["Settings"]),
];
const DEFAULTS = {
    "image/png": "macshell-preview", "text/plain": "macshell-text", "x-scheme-handler/https": "helium",
    "x-scheme-handler/terminal": "com.mitchellh.ghostty", "inode/directory": "dev.noctalia.luciole", "video/mp4": "mpv",
};

// → the id that would start, "settings", or the text shown instead; "LLM" when the phrase needs the model
function say(phrase, { apps = [...OTHERS, PREVIEW, TEXT], defaults = DEFAULTS, usage = {} } = {}) {
    let got = null;
    const index = SearchCore.buildAppIndex(apps);
    const scope = {
        SearchCore, FastPath, I18n: { tr: t => t }, sc: null, mimeDefaults: defaults, clampNum: () => null,
        bar: {
            searchApps: q => SearchCore.searchApps(index, q, usage),
            resolveApp: (q, d) => SearchCore.resolveApp(index, q, usage, d),
            launchApp: e => { got = e.id; }, openSettings: () => { got = "settings"; },
        },
    };
    scope.sc = scope;
    for (const n of ["runAction"].concat(spot.includes("function fastAction(") ? ["fastAction"] : []))
        scope[n] = new Function("scope", `with (scope) { return (${qmlFunction(n)}); }`)(scope);
    const act = scope.fastAction ? scope.fastAction(phrase) : FastPath.parse(phrase);
    if (!act) return "LLM";
    const text = scope.runAction(act);
    return got || text;
}
const expect = (phrases, want, opt) => { for (const p of phrases) assert.equal(say(p, opt), want, `"${p}"`); };

expect(["öffne Image viewer", "Öffne Image Viewer", "open image viewer", "Open the image viewer", "öffne Bilder Viewer", "öffne Bild-Viewer",
        "mach den Bildbetrachter auf", "Mach mal den Bildbetrachter auf", "Bildbetrachter öffnen", "kannst du den Bildbetrachter öffnen?",
        "öffne Vorschau", "Vorschau öffnen", "öffne preview", "open Preview", "launch photo viewer", "öffne mac-preview", "öffne bitte die Vorschau",
        "öffne die Vorschau App", "kannst du mir bitte den Image Viewer öffnen", "öffne den Bilder Betrachter von MacShell",
        "öffne unseren Mac Shell Bilder viewer", "öffne Fotos", "öffne die Galerie"], "macshell-preview");
expect(["öffne Texteditor", "Öffne Text Editor", "öffne den Text-Editor", "starte Editor", "Editor starten", "open text editor", "open TextEdit",
        "öffne Notizen-Editor", "öffne mac-text"], "macshell-text");
expect(["öffne Einstellungen", "Öffne die Einstellungen", "open settings", "öffne Systemeinstellungen", "starte MacShell Settings", "Einstellungen öffnen"], "settings");
expect(["öffne den Browser", "Browser öffnen", "open web browser"], "helium");
expect(["öffne Terminal", "start the terminal"], "com.mitchellh.ghostty");
expect(["öffne Dateimanager", "open file manager", "öffne Finder", "open a folder"], "dev.noctalia.luciole");
expect(["starte Videoplayer"], "mpv");
expect(["öffne Taschenrechner", "Rechner öffnen"], "org.gnome.Calculator");
expect(["öffne Bildbearbeitung", "open image editor", "öffne Grafikprogramm"], "gimp");

// an app called by its own name is that app, whatever its kind
expect(["öffne Konsole"], "org.kde.konsole");
expect(["öffne firefox"], "firefox");
expect(["open Photos"], "photos", { apps: [...OTHERS, PREVIEW, app("photos", "Photos", "", ["Graphics"])] });
expect(["starte gwenview"], "org.kde.gwenview");

// no xdg defaults: the MacShell apps still win over other viewers; usage does not tip it
expect(["öffne Image viewer", "öffne Vorschau"], "macshell-preview", { defaults: {}, usage: { "org.kde.gwenview": 90 } });
expect(["öffne Texteditor"], "macshell-text", { defaults: {} });
// the user's own default wins for the kind, the name still means the MacShell app
expect(["öffne Bildbetrachter"], "org.kde.gwenview", { defaults: { "image/png": "org.kde.gwenview" } });
expect(["öffne Vorschau"], "macshell-preview", { defaults: { "image/png": "org.kde.gwenview" } });
// only installed apps: a default whose app is gone, and MacShell's apps not installed
expect(["open image viewer"], "macshell-preview", { defaults: { "image/png": "uninstalled" } });
expect(["öffne Vorschau"], "org.gnome.Loupe", { apps: OTHERS, defaults: DEFAULTS });
assert.match(say("öffne Texteditor", { apps: [OTHERS[5]] }), /No app named/);
assert.match(say("öffne gibtsnicht"), /No app named/);
assert.notEqual(say("öffne das Programm"), "macshell-text");

// not an app request
for (const p of ["Was ist ein Bildbetrachter?", "warum kann ich die Vorschau nicht öffnen?", "erkläre mir den Editor", "schließe den Editor und öffne Vorschau", "starte Musik", "Datei öffnen", "das Programm öffnen"])
    assert.equal(say(p), "LLM", `"${p}"`);
expect(["mach Musik an", "mach die Musik an"], "Nothing is playing");
console.log("test_shell_ai_open_app: ok");
