// Item 608: Autostart Apps helpers (desktop entry parsing/update, Exec quoting, monitor targeting, picker wiring).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const read = (rel) => readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");
const src = read("MacShell/SystemSettingsPanes.js").replace(/^\s*\.pragma\s+library\s*/m, "");
const names = [
    "parseAutostartList", "parseDesktopEntry", "parseAutostartFiles", "updateDesktopEntry",
    "cleanDesktopValue", "desktopQuote", "stripFieldCodes", "desktopExecToArgv", "desktopExecFromArgv",
    "shellQuote", "luaQuote", "autostartExecValue", "autostartFileName", "buildAutostartFile",
    "autostartMonitorOptions"
];
const SP = new Function(`${src}\nreturn { ${names.join(", ")} };`)();

const sample = `[Desktop Entry]
Type=Application
Name=Firefox
Comment=Web Browser
Icon=firefox
Exec=/usr/bin/firefox %u
Hidden=false
X-MacShell-Background=true
X-MacShell-Monitor=DP-2
X-MacShell-Exec=/usr/bin/firefox %u

[Desktop Action Private]
Name=New Private Window
Exec=/usr/bin/firefox --private-window
`;

// parseDesktopEntry reads the main section only, with MacShell metadata.
{
    const d = SP.parseDesktopEntry(sample);
    assert.equal(d.name, "Firefox");
    assert.equal(d.exec, "/usr/bin/firefox %u");
    assert.equal(d.comment, "Web Browser");
    assert.equal(d.icon, "firefox");
    assert.equal(d.hidden, false);
    assert.equal(d.background, true);
    assert.equal(d.monitor, "DP-2");
    assert.equal(d.originalExec, "/usr/bin/firefox %u");
    const hidden = SP.parseDesktopEntry("[Desktop Entry]\nName=Old\nExec=old\nHidden=true\n");
    assert.equal(hidden.hidden, true);
}

// parseAutostartFiles splits the NUL-free delimiter stream, sorts by name and falls back to the file stem.
{
    const stream = "\u001e/home/u/.config/autostart/zeta.desktop\u001f[Desktop Entry]\nName=Zeta\nExec=zeta\nHidden=true\n"
        + "\u001e/home/u/.config/autostart/alpha.desktop\u001f[Desktop Entry]\nName=Alpha\nExec=alpha --flag\nX-MacShell-Background=true\nX-MacShell-Monitor=HDMI-A-1\n";
    const list = SP.parseAutostartFiles(stream);
    assert.deepEqual(list.map((x) => x.name), ["Alpha", "Zeta"]);
    assert.equal(list[0].enabled, true);
    assert.equal(list[0].background, true);
    assert.equal(list[0].monitor, "HDMI-A-1");
    assert.equal(list[0].originalExec, "alpha --flag");
    assert.equal(list[1].enabled, false);
    const noName = SP.parseAutostartFiles("\u001e/p/foo.desktop\u001f[Desktop Entry]\nExec=foo\n");
    assert.equal(noName[0].name, "foo");
}

// updateDesktopEntry updates/removes keys only inside [Desktop Entry], preserving other actions and comments.
{
    const updated = SP.updateDesktopEntry(sample, {
        Hidden: "true",
        Exec: 'hyprctl eval "lua"',
        "X-MacShell-Background": "",
        "X-MacShell-Monitor": "DP-1",
        "X-MacShell-Exec": "/usr/bin/firefox %u"
    });
    assert.match(updated, /^\[Desktop Entry\]\n/);
    assert.match(updated, /\nHidden=true\n/);
    assert.match(updated, /\nExec=hyprctl eval "lua"\n/);
    assert.doesNotMatch(updated, /X-MacShell-Background/);
    assert.match(updated, /\nX-MacShell-Monitor=DP-1\n/);
    assert.match(updated, /\[Desktop Action Private\]\nName=New Private Window\nExec=\/usr\/bin\/firefox --private-window\n/);
    assert.ok(updated.includes('\n\n[Desktop Action'), "blank separator stays between sections");
    assert.ok(!updated.endsWith('\n\n'), "single trailing newline");
    assert.ok(updated.endsWith("\n"));
    const removed = SP.updateDesktopEntry(updated, { "X-MacShell-Monitor": "", "X-MacShell-Exec": "" });
    assert.doesNotMatch(removed, /X-MacShell-Monitor|X-MacShell-Exec/);
    const fresh = SP.updateDesktopEntry("[Desktop Action X]\nExec=x\n", { Name: "Fresh", Exec: "run %U" });
    assert.equal(fresh, "[Desktop Entry]\nName=Fresh\nExec=run %U\n");
}

// Desktop Exec quoting and argv round-trips (spaces, quotes, backslashes, $, %, field codes).
{
    assert.equal(SP.cleanDesktopValue("a\nb\rc"), "a b c");
    assert.equal(SP.shellQuote("it's"), "'it'\\''s'");
    assert.equal(SP.luaQuote('a"b\\c\n'), '"a\\"b\\\\c\\n"');
    assert.equal(SP.stripFieldCodes("run %f %U 100%% %x"), "run   100% %x");

    const argv = ["/usr/bin/kitty", "--title", "My Term", "a'b", "$HOME", 'q"x', "back\\slash", "100%"];
    const exec = SP.desktopExecFromArgv(argv);
    assert.deepEqual(SP.desktopExecToArgv(exec), argv);
    assert.deepEqual(SP.desktopExecToArgv('"/opt/My App/bin" --flag "a \\"b\\"" %U'), ["/opt/My App/bin", "--flag", 'a "b"']);
    assert.deepEqual(SP.desktopExecToArgv("app %%f %F literal"), ["app", "%f", "literal"]);
    assert.equal(SP.desktopExecFromArgv(["app", "%U", "%f"]), '"app"');
}

// Monitor-targeted Exec uses the verified Hyprland Lua dispatcher and stays escaped.
{
    const base = SP.desktopExecFromArgv(["/usr/bin/kitty", "--title", "My Term", "a'b", "$HOME", 'q"x', "back\\slash"]);
    const exec = SP.autostartExecValue(base, "DP-2");
    const tokens = SP.desktopExecToArgv(exec);
    assert.equal(tokens.length, 3);
    assert.equal(tokens[0], "hyprctl");
    assert.equal(tokens[1], "eval");
    const cmd = ["/usr/bin/kitty", "--title", "My Term", "a'b", "$HOME", 'q"x', "back\\slash"].map(SP.shellQuote).join(" ");
    assert.equal(tokens[2], "hl.dispatch(hl.dsp.exec_cmd(" + SP.luaQuote(cmd) + ", { monitor = " + SP.luaQuote("DP-2") + " }))");
    assert.equal(SP.autostartExecValue(base, ""), base);
    assert.equal(SP.autostartExecValue("", "DP-2"), "");
    const hostile = SP.autostartExecValue("app", 'DP-2" })) os.execute("boom") \\');
    assert.equal(SP.desktopExecToArgv(hostile)[2],
        "hl.dispatch(hl.dsp.exec_cmd(" + SP.luaQuote(SP.shellQuote("app")) + ", { monitor = " + SP.luaQuote('DP-2" })) os.execute("boom") \\') + " }))");
}

// File naming and generated desktop entries are safe and preserve background/original Exec metadata.
{
    assert.equal(SP.autostartFileName("org.gnome.Nautilus.desktop"), "org.gnome.Nautilus.desktop");
    assert.equal(SP.autostartFileName("app/weird name??"), "app-weird-name.desktop");
    assert.equal(SP.autostartFileName(""), "app.desktop");
    const plain = SP.buildAutostartFile({ name: "My App", comment: "Line\nbreak", icon: "app", exec: '"app" "--flag"' });
    assert.equal(plain, "[Desktop Entry]\nType=Application\nName=My App\nComment=Line break\nIcon=app\nExec=\"app\" \"--flag\"\nHidden=false\n");
    const bg = SP.buildAutostartFile({
        name: "Varia", exec: "varia", enabled: false, background: true, monitor: "DP-1",
        originalExec: "varia %u"
    });
    assert.match(bg, /\nHidden=true\n/);
    assert.match(bg, /\nX-MacShell-Background=true\n/);
    assert.match(bg, /\nX-MacShell-Monitor=DP-1\n/);
    assert.match(bg, /\nX-MacShell-Exec=varia %u\n/);
    const wrapped = SP.buildAutostartFile({ name: "Kitty", exec: 'hyprctl eval "lua"', monitor: "DP-2", originalExec: "kitty" });
    assert.match(wrapped, /\nX-MacShell-Exec=kitty\n/);
}

// Monitor options: live monitors dedupe, descriptions show the connector name, disconnected saved monitors stay selectable.
{
    const live = [
        { name: "DP-2", description: "Dell U2723QE" },
        { name: "DP-1", description: "" },
        { name: "DP-2", description: "duplicate" },
        { name: "", description: "bad" }
    ];
    const opts = SP.autostartMonitorOptions(live, "HDMI-A-1", "Default", "(getrennt)");
    assert.deepEqual(opts.map((o) => o.label), ["Default", "Dell U2723QE (DP-2)", "DP-1", "HDMI-A-1 (getrennt)"]);
    assert.deepEqual(opts.map((o) => o.name), ["", "DP-2", "DP-1", "HDMI-A-1"]);
    assert.equal(opts[3].disconnected, true);
    assert.equal(opts[1].disconnected, false);
    const attached = SP.autostartMonitorOptions(live, "DP-1", "Default", "(getrennt)");
    assert.deepEqual(attached.map((o) => o.name), ["", "DP-2", "DP-1"]);
    assert.ok(attached.every((o) => !o.disconnected));
    assert.equal(SP.autostartMonitorOptions(live, "", "Standard", "(getrennt)")[0].label, "Standard");
}

// Pane wiring: renamed title, lazy picker over DesktopEntries.applications + SearchCore, no old Login Items title.
{
    const pane = read("MacShell/SettingsPaneSystem.qml");
    assert.match(pane, /title: I18n\.tr\("Autostart Apps"\)/);
    assert.doesNotMatch(pane, /Login Items/);
    assert.match(pane, /Loader \{\s*id: pickerLoader\s*active: loginPaneCol\.pickerOpen/);
    assert.match(pane, /id: appPicker[\s\S]*?onOpened:[\s\S]*?ensurePickerCatalog\(\)/);
    assert.match(pane, /function ensurePickerCatalog\(\)[\s\S]*?DesktopEntries\.applications\.values/);
    assert.match(pane, /SearchCore\.searchApps\(pickerIndex, q, \(\{\}\)\)/);
    assert.match(pane, /id: liToggleProc[\s\S]{0,400}onExited:/);
    assert.match(pane, /"X-MacShell-Background": next\.background \? "true" : ""/);
    assert.match(pane, /"X-MacShell-Monitor": next\.monitor \|\| ""/);
    assert.match(pane, /I18n\.tr\("\(disconnected\)"\)/);
    const dock = read("MacShell/MacDock.qml");
    assert.match(dock, /name: "Autostart Apps"[\s\S]*?keys: "autostart apps login items/);
    const de = read("shared/lang/de.js");
    for (const key of ["Autostart Apps", "Add App", "Background", "Target Display", "(disconnected)", "apps in ~/.config/autostart"]) {
        assert.ok(de.includes(JSON.stringify(key)), `de.js missing ${key}`);
    }
    assert.ok(de.includes('"(getrennt)"'));
}

console.log("ok: autostart apps helpers, monitor targeting and pane wiring");
