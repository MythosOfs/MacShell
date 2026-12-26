// Item 1341: offscreen-QML regression tests for the remaining settings panes.
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const root = new URL("..", import.meta.url).pathname;
const runner = ["/usr/lib/qt6/bin/qmltestrunner", "/usr/bin/qmltestrunner"].find(existsSync);
if (!runner) throw new Error("qmltestrunner not installed");

function writeStub(dir) {
    const root = join(dir, "qmlstub");
    const write = (rel, text) => {
        const path = join(root, rel);
        mkdirSync(join(path, ".."), { recursive: true });
        writeFileSync(path, text);
    };
    write("Quickshell/qmldir", "module Quickshell\nsingleton Quickshell 1.0 Quickshell.qml\n");
    write("Quickshell/Quickshell.qml", `pragma Singleton
import QtQuick
QtObject {
    function env(name) { return name === "HOME" ? "/tmp" : ""; }
    function execDetached(args) { return []; }
    property var screens: []
}
`);
    write("Quickshell/Io/qmldir", "module Quickshell.Io\nProcess 1.0 Process.qml\nStdioCollector 1.0 StdioCollector.qml\nSplitParser 1.0 SplitParser.qml\n");
    write("Quickshell/Io/Process.qml", `import QtQuick
QtObject {
    property var command: []
    property bool running: false
    property var stdout: null
    property var stderr: null
    signal exited(int code, int status)
}
`);
    write("Quickshell/Io/StdioCollector.qml", `import QtQuick
QtObject {
    property string text: ""
    signal streamFinished()
}
`);
    write("Quickshell/Io/SplitParser.qml", `import QtQuick
QtObject {
    signal read(var line)
}
`);
    write("Quickshell/Services/UPower/qmldir", "module Quickshell.Services.UPower\nsingleton UPower 1.0 UPower.qml\nsingleton PowerProfiles 1.0 PowerProfiles.qml\nUPowerDeviceState 1.0 UPowerDeviceState.qml\n");
    write("Quickshell/Services/UPower/UPower.qml", `pragma Singleton
import QtQuick
QtObject { property var displayDevice: null }
`);
    write("Quickshell/Services/UPower/PowerProfiles.qml", `pragma Singleton
import QtQuick
QtObject { property int profile: 0 }
`);
    write("Quickshell/Services/UPower/UPowerDeviceState.qml", `import QtQuick
QtObject {
    enum State { Unknown, Charging, Discharging, Empty, FullyCharged, PendingCharge, PendingDischarge }
}
`);
    write("Quickshell/Services/Pipewire/qmldir", "module Quickshell.Services.Pipewire\nsingleton Pipewire 1.0 Pipewire.qml\nPwObjectTracker 1.0 PwObjectTracker.qml\n");
    write("Quickshell/Services/Pipewire/Pipewire.qml", `pragma Singleton
import QtQuick
QtObject {
    property var nodes: []
    property var defaultAudioSink: null
    property var defaultAudioSource: null
    property var preferredDefaultAudioSink: null
    property var preferredDefaultAudioSource: null
}
`);
    write("Quickshell/Services/Pipewire/PwObjectTracker.qml", `import QtQuick
QtObject { property var objects: [] }
`);
}
const failures = [];
function runSuite(name, paneFile, extraFiles, qml) {
    const dir = mkdtempSync(join(tmpdir(), `item1341-${name}-`));
    try {
        for (const f of ["SettingsControls.qml", "SPopUp.qml", "GlassSlider.qml", paneFile, ...extraFiles])
            cpSync(join(root, "MacShell", f), join(dir, f));
        const qmlDir = join(root, "shared");
        const dest = join(dir, "shared");
        mkdirSync(dest);
        for (const entry of readdirSync(qmlDir, { withFileTypes: true })) {
            if (entry.isFile() && /\.(qml|js|qsb|frag)$/.test(entry.name))
                cpSync(join(qmlDir, entry.name), join(dest, entry.name));
        }
        cpSync(join(qmlDir, "lang"), join(dest, "lang"), { recursive: true });
        const credits = join(root, "MacShell", "assets", "credits");
        if (existsSync(credits)) {
            mkdirSync(join(dir, "assets"), { recursive: true });
            cpSync(credits, join(dir, "assets", "credits"), { recursive: true });
        }
        writeFileSync(join(dir, `tst_${name}.qml`), qml);
        writeStub(dir);
        const env = { ...process.env, LANG: "C.UTF-8", LC_ALL: "C.UTF-8", QT_QPA_PLATFORM: "offscreen", QT_ASSUME_STDERR_HAS_CONSOLE: "1", QML_IMPORT_PATH: join(dir, "qmlstub") };
        delete env.WAYLAND_DISPLAY;
        delete env.DISPLAY;
        delete env.HYPRLAND_INSTANCE_SIGNATURE;
        const r = spawnSync(runner, ["-input", join(dir, `tst_${name}.qml`), "-o", "-,txt"], { env, encoding: "utf8" });
        const out = `${r.stdout || ""}\n${r.stderr || ""}`;
        if (r.status !== 0 || !/Totals: \d+ passed, 0 failed/.test(out)) {
            failures.push(`${name} offscreen QML test failed:\n${out}`);
            return out;
        }
        console.log(`ok item1341 ${name}`);
        return out;
    } finally {
        rmSync(dir, { recursive: true, force: true });
    }
}

const palette = `
    QtObject {
        id: pal
        property bool dark: false
        property color card: "#f5f5f7"
        property color cardBorder: "#d0d0d5"
        property color ctrl: "#ffffff"
        property color ctrlSel: "#ffffff"
        property color hover: "#e8e8ed"
        property color text: "#111111"
        property color text2: "#666666"
        property color text3: "#999999"
        property color track: "#dddddd"
        property color switchOff: "#dddddd"
        property color button: "#ffffff"
        property color buttonPressed: "#e4e4e7"
        property color buttonBorder: "#cccccc"
        property color field: "#f0f0f0"
        property color accent: "#ffd60a"
        property color danger: "#cc0014"
        property color ok: "#19722f"
        property color warn: "#9a5200"
        property color info: "#0066cc"
        property color sep: "#e0e0e5"
        property string fam: "DejaVu Sans"
        property var frame: win
        property var dock: dockObj
        property var win: winObj
    }
    QtObject { id: winObj; property bool escapeCancel: false }
`;

const findHelpers = `
    function walk(item, fn) {
        if (!item) return;
        fn(item);
        var kids = item.children || [];
        for (var i = 0; i < kids.length; i++) walk(kids[i], fn);
    }
    function find(pred) {
        var out = null;
        walk(win, function(o) { if (!out && pred(o)) out = o; });
        return out;
    }
    function buttonFor(text) {
        var t = find(function(o) { return o.text === text && o.font !== undefined && o.visible === true; });
        return t ? t.parent : null;
    }
`;

runSuite("widgets", "SettingsPaneWidgets.qml", [], `
import QtQuick
import QtTest 1.0

Item {
    id: win
    width: 900; height: 1600

    QtObject {
        id: hubObj
        property var widgets: wdgObj
    }
    QtObject {
        id: wdgObj
        property int rev: 1
        property int widgetCount: 0
        property bool editing: false
        property real widgetScale: 1
        property string tempUnit: "C"
        property string locMode: "city"
        property string cityName: "Riyadh"
        property string pickError: ""
        property var model: null
        property var typeNames: ({})
        property var sizeNames: ({})
        property var styleNames: ({})
        function count(type) { return 0 }
        function removeWidget(id) {}
        function addWidget(type, style, size) {}
        function setStyle(id, style) {}
        function pickImage(_, size) {}
        function pickGif(_, size) {}
    }
    QtObject {
        id: dockObj
        property color accent: pal.accent
        property var hub: hubObj
        property var items: []
        property bool settingsGlass: false
        property url glassShaderUrl: ""
        property real glassLiquid: 1
        property real glassRim: 0.1
        property real glassGrain: 0.03
        property real glassOpacity: 0.42
        property string glassState: "ok"
        function fontForWeight(w, f) { return f }
    }
    ${palette}
    QtObject {
        id: ctxObj
        property var dock: dockObj
        property var settingsPal: pal
    }
    SettingsPaneWidgets {
        id: pane
        ctx: ctxObj
        paneId: "widgets"
        width: 800
    }
    ${findHelpers}
    function cityInput() {
        return find(function(o) { return o.cursorPosition !== undefined && o.text !== undefined && o.echoMode === TextInput.Normal; });
    }

    TestCase {
        name: "WidgetsCity"
        when: windowShown

        function init() {
            wdgObj.cityName = "Riyadh";
            wdgObj.locMode = "city";
            wait(0);
        }

        function test_city_field_follows_backend_after_commit() {
            var input = cityInput();
            verify(input !== null, "city input exists");
            compare(input.text, "Riyadh");
            input.forceActiveFocus();
            input.text = "Dubai";
            keyClick(Qt.Key_Return);
            compare(wdgObj.cityName, "Dubai");
            compare(input.text, "Dubai");
            wdgObj.cityName = "London";
            compare(input.text, "London", "external city change must update the field");
        }

        function test_switching_to_auto_discards_uncommitted_city() {
            var input = cityInput();
            input.forceActiveFocus();
            input.text = "Paris";
            wdgObj.locMode = "auto";
            wait(0);
            compare(wdgObj.cityName, "Riyadh", "uncommitted city must not commit when the row hides");
            compare(input.activeFocus, false, "hidden city field must release focus");
            wdgObj.locMode = "city";
            wait(0);
            compare(input.text, "Riyadh", "reopened city field starts from the saved value");
        }
    }
}
`);

runSuite("system", "SettingsPaneSystem.qml", ["SearchCore.js", "SystemSettingsPanes.js"], `
import QtQuick
import QtTest 1.0

Item {
    id: win
    width: 900; height: 2200

    QtObject {
        id: barObj
        property string iphoneMirroringName: ""
        property bool iphoneMirroring: false
        property string mirrorState: ""
        property bool iphoneControl: false
        property string hidState: ""
        property var hidInfo: ({})
        property string hidSignalValue: ""
        function mirrorRefresh() {}
        function hidRefresh() {}
        function hidSignal(s) { hidSignalValue = s }
    }
    QtObject {
        id: dockObj
        property color accent: pal.accent
        property var bar: barObj
        property string configDir: "~/.config/macdock"
        property string userName: "Leon"
        property var items: []
        property bool settingsGlass: false
        property url glassShaderUrl: ""
        property real glassLiquid: 1
        property real glassRim: 0.1
        property real glassGrain: 0.03
        property real glassOpacity: 0.42
        property string glassState: "ok"
        property bool trashCheck: false
        property bool trashEmptyAnimAll: false
        function fontForWeight(w, f) { return f }
        function iconSrc(i) { return i || "" }
        function openPrefs(id) {}
        function openTerminalCommand(c) {}
        function resetPins() {}
        function resetSettings() {}
        function togglePin(i) {}
    }
    ${palette}
    QtObject {
        id: ctxObj
        property var dock: dockObj
        property var settingsPal: pal
    }
    SettingsPaneSystem {
        id: sharePane
        ctx: ctxObj
        paneId: "sharing"
        width: 800
    }
    SettingsPaneSystem {
        id: aboutPane
        ctx: ctxObj
        paneId: "about"
        width: 800
    }
    ${findHelpers}
    function contrastRatio(a, b) {
        function lin(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
        function lum(c) { return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b); }
        var la = lum(a), lb = lum(b);
        return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
    }
    function mirrorInput() {
        return find(function(o) { return o.cursorPosition !== undefined && o.text !== undefined && o.maximumLength === 63; });
    }

    TestCase {
        name: "SystemPanes"
        when: windowShown

        function init() {
            pal.dark = false;
            pal.card = "#f5f5f7";
            pal.text = "#111111";
            pal.accent = "#ffd60a";
            barObj.iphoneMirroringName = "Leon Mac";
            wait(0);
        }

        function test_device_name_follows_trimmed_commit_and_backend_change() {
            var input = mirrorInput();
            verify(input !== null, "device name input exists");
            compare(input.text, "Leon Mac");
            input.forceActiveFocus();
            input.text = "  Mac Mini  ";
            keyClick(Qt.Key_Return);
            compare(barObj.iphoneMirroringName, "Mac Mini");
            compare(input.text, "Mac Mini", "field shows the trimmed committed name");
            barObj.iphoneMirroringName = "Studio";
            compare(input.text, "Studio", "external device name change must update the field");
        }

        function test_applecare_button_text_contrasts_with_accent() {
            var txt = find(function(o) { return o.text === "Add AppleCare+" && o.font !== undefined; });
            verify(txt !== null, "AppleCare button label exists");
            verify(contrastRatio(txt.color, pal.accent) >= 4.5, "white label on light accent is unreadable");
        }

        function test_credit_link_contrasts_with_light_card() {
            var link = find(function(o) { return typeof o.text === "string" && o.text.indexOf("@") === 0 && o.font !== undefined; });
            verify(link !== null, "credit handle link exists");
            verify(contrastRatio(link.color, pal.card) >= 4.5, "accent link unreadable on light card");
        }
    }
}
`);

runSuite("connectivity", "SettingsPaneConnectivity.qml", ["SteamVpnExceptions.qml"], `
import QtQuick
import QtTest 1.0

Item {
    id: win
    width: 900; height: 1800

    QtObject {
        id: barObj
        property bool wifiOn: true
        property string wifiSsid: ""
        property var wifiNets: [
            { ssid: "Home", signal: 80, secure: true, inUse: false, saved: false },
            { ssid: "Cafe", signal: 55, secure: false, inUse: false, saved: false }
        ]
        property string wifiBusy: ""
        property string wifiError: ""
        property var btDevices: []
        property bool btScanning: false
        property bool btOn: false
        property string btError: ""
        function scanWifi() {}
        function connectWifi(ssid, pw) { wifiBusy = ssid; connectedWith = { ssid: ssid, pw: pw } }
        function toggleWifi() { wifiOn = !wifiOn }
        property var connectedWith: null
        function scanBt() {}
    }
    QtObject {
        id: dockObj
        property color accent: pal.accent
        property var bar: barObj
        property bool settingsGlass: false
        property url glassShaderUrl: ""
        property real glassLiquid: 1
        property real glassRim: 0.1
        property real glassGrain: 0.03
        property real glassOpacity: 0.42
        property string glassState: "ok"
        function fontForWeight(w, f) { return f }
    }
    ${palette}
    QtObject {
        id: ctxObj
        property var dock: dockObj
        property var settingsPal: pal
        property bool visible: true
        property int cur: 0
        property var panes: [{ id: "wifi" }]
        function omValues(v) { return v || [] }
    }
    SettingsPaneConnectivity {
        id: pane
        ctx: ctxObj
        paneId: "wifi"
        width: 800
    }
    ${findHelpers}
    function passwordInput() {
        return find(function(o) { return o.echoMode === TextInput.Password && o.cursorPosition !== undefined; });
    }

    TestCase {
        name: "ConnectivityWifi"
        when: windowShown

        function init() {
            barObj.wifiOn = true;
            barObj.wifiBusy = "";
            barObj.wifiNets = [
                { ssid: "Home", signal: 80, secure: true, inUse: false, saved: false },
                { ssid: "Cafe", signal: 55, secure: false, inUse: false, saved: false }
            ];
            wait(0);
        }

        function test_wifi_off_closes_password_prompt_and_refreshes_networks() {
            var joinBtn = buttonFor("Join\u2026");
            verify(joinBtn !== null, "Join button exists");
            mouseClick(joinBtn);
            wait(0);
            var pw = passwordInput();
            verify(pw !== null && pw.visible === true, "password field opens");
            compare(pw.activeFocus, true, "password field takes focus");
            pw.text = "secret";
            barObj.wifiNets = [
                { ssid: "Home", signal: 80, secure: true, inUse: false, saved: false },
                { ssid: "Cafe", signal: 55, secure: false, inUse: false, saved: false },
                { ssid: "NewNet", signal: 70, secure: true, inUse: false, saved: false }
            ];
            barObj.wifiOn = false;
            wait(0);
            barObj.wifiOn = true;
            wait(0);
            var reopened = passwordInput();
            verify(reopened === null || reopened.visible === false, "password prompt must not reopen after Wi-Fi off/on");
            verify(find(function(o) { return o.text === "NewNet" && o.font !== undefined; }) !== null, "network list refreshed while password prompt was closed");
        }
    }
}
`, );

runSuite("clocklock", "SettingsPaneClockLock.qml", [], `
import QtQuick
import QtTest 1.0

Item {
    id: win
    width: 900; height: 2600

    QtObject {
        id: barObj
        property bool use24h: false
        property bool lockArtBackground: true
        property string lockClockStyle: "glass"
        property string lockClockFont: "rounded"
        property int lockClockWeight: 680
        property string lockClockMaterial: "glass"
        property real lockClockIntensity: 0.6
        property string lockClockTint: "#FFFFFF"
        property string lockClockDate: "long"
        property string lockClockScope: "both"
        function applyLockClockPreset(n) { lockClockStyle = n }
    }
    QtObject {
        id: dockObj
        property color accent: pal.accent
        property var bar: null
        property bool settingsGlass: false
        property url glassShaderUrl: ""
        property real glassLiquid: 1
        property real glassRim: 0.1
        property real glassGrain: 0.03
        property real glassOpacity: 0.42
        property string glassState: "ok"
        function fontForWeight(w, f) { return f }
        function wallpaperFor(m) { return "" }
        function openTerminalCommand(c) {}
    }
    ${palette}
    QtObject {
        id: ctxObj
        property var dock: dockObj
        property var settingsPal: pal
        property bool visible: true
        property string glassMon: "DP-1"
        function omValues(v) { return v || [] }
    }
    SettingsPaneClockLock {
        id: pane
        ctx: ctxObj
        paneId: "lockscreen"
        width: 800
    }
    ${findHelpers}

    TestCase {
        name: "ClockLockPreview"
        when: windowShown

        function test_preview_disabled_without_bar_backend() {
            var b = buttonFor("Preview");
            verify(b !== null, "Preview button exists");
            compare(b.enabled, false, "Preview must be disabled while the menu bar backend is missing");
            dockObj.bar = barObj;
            wait(0);
            compare(b.enabled, true, "Preview becomes available with the backend");
        }
    }
}
`);
if (failures.length) throw new Error(failures.join("\n\n"));
