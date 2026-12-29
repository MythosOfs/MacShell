// App installer: the window for one .flatpakref, .flatpak or .AppImage file. It is its own process (mac-app-installer.sh), so
// the shell carries nothing of it; the last file closed ends it. app-installer.py reads the file and installs it.
import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "shared"

ShellRoot {
    id: root

    // ───────────── look (follows the shell's settings) ─────────────
    property bool darkMode: true
    property color accent: "#0A84FF"
    property string fam: "Open Runde"
    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Regular.otf") }
    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Semibold.otf") }
    FileView {
        path: Quickshell.env("HOME") + "/.config/macbar/settings.json"
        printErrors: false
        blockLoading: true
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if (o.darkMode !== undefined) root.darkMode = !!o.darkMode;
                if (o.accent) root.accent = String(o.accent);
                if (o.fontFamily) root.fam = String(o.fontFamily);
                if (o.language && o.language !== "auto") Qt.uiLanguage = String(o.language);
            } catch (e) { }
        }
    }
    QtObject {
        id: pal
        readonly property bool dark: root.darkMode
        readonly property color bg: dark ? "#1E1E1E" : "#F5F5F7"
        readonly property color card: dark ? "#2B2B2D" : "#FFFFFF"
        readonly property color edgeOuter: Qt.rgba(1, 1, 1, 0.50)
        readonly property color edgeInner: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.65)
        readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.10)
        readonly property color text: dark ? "#F5F5F7" : "#1D1D1F"
        readonly property color text2: dark ? Qt.rgba(1, 1, 1, 0.62) : Qt.rgba(0, 0, 0, 0.58)
        readonly property color pill: dark ? Qt.rgba(1, 1, 1, 0.13) : Qt.rgba(0, 0, 0, 0.07)
        readonly property color lightOff: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.15)
        readonly property color good: "#30D158"
        readonly property color warn: "#FF9F0A"
        readonly property color danger: dark ? "#FF453A" : "#D70015"
    }

    // ───────────── state: everything comes from the helper's messages ─────────────
    property var files: []                    // [0] is the one shown, the rest waits
    property string phase: "loading"          // loading · source · preview · installed · working · done · cancelled · error
    property var meta: ({})
    property var info: ({})                   // the last message that is not "meta" or "progress"
    property real fraction: -1
    property int part: 1
    property int parts: 1
    property bool closeRefused: false         // closing was tried while something is being installed: say why nothing happened
    property bool loadingDetails: false       // a source added just now is still telling icon and version
    property bool showDetail: false           // the original error message is folded out
    property bool leaving: false
    readonly property bool busy: phase === "working"
    readonly property bool appimage: meta.kind === "appimage"
    readonly property string fileName: files.length > 0 ? files[0].split("/").pop() : ""
    readonly property string appName: meta.name || fileName
    onPhaseChanged: { closeRefused = false; showDetail = false; }

    function start() {
        phase = "loading"; meta = {}; info = {}; fraction = -1; leaving = false; loadingDetails = false;
        helper.command = ["python3", "-I", decodeURIComponent(String(Qt.resolvedUrl("app-installer.py")).replace("file://", "")), files[0]];
        helper.stdinEnabled = true;
        helper.running = true;
    }
    function say(word) { helper.write(word + "\n"); }
    function add(text) {
        var known = files, fresh = String(text).split("\n").filter(function (f) { return f !== "" && known.indexOf(f) < 0; });
        files = files.concat(fresh);
    }
    function install() { phase = "working"; fraction = -1; say("install"); }
    // The helper gets the end of its stdin and cleans up; this process waits for it, so nothing is left behind.
    function leave() {
        if (busy) { closeRefused = true; return; }
        if (leaving) return;
        leaving = true;
        if (files.length < 2) win.visible = false;
        if (helper.running) helper.stdinEnabled = false;
        else next();
    }
    function next() {
        files = files.slice(1);
        if (files.length > 0) start(); else Qt.quit();
    }
    function openApp() { Quickshell.execDetached(["gio", "launch", info.desktop]); leave(); }

    Component.onCompleted: {
        add(Quickshell.env("MACSHELL_OPEN_FILES") || "");
        if (files.length > 0) start(); else Qt.quit();
    }
    IpcHandler {
        target: "installer"
        function open(paths: string): string {
            if (root.leaving && root.files.length < 2) return "closing";     // the launcher tries again with a new window
            root.add(paths);
            win.raise(); win.requestActivate();
            return "ok";
        }
    }
    Process {
        id: helper
        stdout: SplitParser {
            onRead: line => {
                var m;
                try { m = JSON.parse(line); } catch (e) { return; }
                if (m.type === "meta") { root.meta = m; root.loadingDetails = false; return; }
                if (m.type === "progress") { root.fraction = m.fraction; root.part = m.part; root.parts = m.parts; return; }
                if (m.type === "started") { root.phase = "done"; root.leave(); return; }
                root.phase = "loading";      // no state may read the message of another one
                root.info = m;
                root.loadingDetails = m.details === true;
                root.phase = m.type;
            }
        }
        onExited: {
            if (root.leaving) { root.next(); return; }
            if (["done", "installed", "cancelled", "error"].indexOf(root.phase) < 0) {
                root.info = { code: "failed", detail: I18n.tr("The installer stopped unexpectedly.") };
                root.phase = "error";
            }
        }
    }

    // ───────────── texts ─────────────
    function bytes(n) {
        var units = ["B", "KB", "MB", "GB"], i = 0;
        while (n >= 1000 && i < 3) { n /= 1000; i++; }
        return Qt.locale(I18n.code()).toString(n, "f", i === 3 ? 1 : 0) + " " + units[i];
    }
    function folderText(name) {
        var known = { desktop: "Desktop", documents: "Documents", download: "Downloads", music: "Music", pictures: "Pictures", videos: "Videos" };
        return known[name] ? I18n.tr(known[name]) : name;
    }
    function permissionText(p) {
        switch (p.code) {
        case "host": return I18n.tr("Read and change all your files");
        case "host-ro": return I18n.tr("Read all your files");
        case "home": return I18n.tr("Read and change your home folder");
        case "home-ro": return I18n.tr("Read your home folder");
        case "folders": return I18n.tr("Folders: ") + p.detail.split(", ").map(folderText).join(", ");
        case "network": return I18n.tr("Internet and local network");
        case "audio": return I18n.tr("Sound and microphone");
        case "devices": return I18n.tr("All devices, such as webcam and controllers");
        case "some-devices": return I18n.tr("Devices: ") + p.detail;
        case "x11": return I18n.tr("Old window system (X11): can see input for other X11 apps");
        case "bus": return I18n.tr("Unlimited access to system services");
        case "escape": return I18n.tr("Start programs outside the sandbox");
        }
        return p.code;
    }
    function risky(p) { return ["host", "home", "devices", "bus", "escape"].indexOf(p.code) >= 0; }
    readonly property string headline: {
        switch (phase) {
        case "source": return I18n.tr("Add a new source?");
        case "installed": return I18n.tr("Already installed");
        case "working": return I18n.tr("Installing…");
        case "done": return I18n.tr("Installed");
        case "cancelled": return I18n.tr("Cancelled");
        case "error": return I18n.tr("Could not be installed");
        }
        return "";
    }
    readonly property string explanation: {
        switch (phase) {
        case "source": return I18n.tr("This app comes from a source that is not set up yet. Only add it if you trust it: it will also deliver the app's updates.");
        case "installed": return info.version ? I18n.tr("You already have this app, version ") + info.version + "." : I18n.tr("You already have this app.");
        case "done": return info.hidden ? "" : info.desktop ? I18n.tr("You can find the app in Spotlight.") : I18n.tr("This package has no app to open.");
        case "cancelled": return info.kept ? I18n.tr("The app was not installed. Parts that were already finished stay for the next try: ") + info.kept : I18n.tr("Nothing was installed.");
        case "error": return errorText(info.code) + (info.kept ? " " + I18n.tr("Parts that were already finished stay for the next try: ") + info.kept : "");
        }
        return "";
    }
    function errorText(code) {
        switch (code) {
        case "missing": return I18n.tr("The file no longer exists.");
        case "broken": return I18n.tr("The file is damaged or is not an app package.");
        case "truncated": return I18n.tr("The file is incomplete. Download it again.");
        case "type1": return I18n.tr("This AppImage uses an old format that is no longer supported.");
        case "offline": return I18n.tr("The source could not be reached. Check your internet connection.");
        case "busy": return I18n.tr("The source has a problem right now. Try again later.");
        case "gone": return I18n.tr("The source does not offer this app, or not for this computer.");
        case "runtime": return I18n.tr("A part this app needs was not found in any source.");
        case "untrusted": return I18n.tr("The source could not prove that it is genuine. For your safety the app was not installed.");
        case "space": return I18n.tr("There is not enough free disk space.");
        case "permission": return I18n.tr("Permission is missing. Check the access rights of the file and of your home folder.");
        case "no-flatpak": return I18n.tr("Installing this file needs the program Flatpak.");
        case "old-flatpak": return I18n.tr("This app needs a newer version of Flatpak. Update your system first.");
        }
        return I18n.tr("Something went wrong. The app was not installed.");
    }
    readonly property var rows: {
        if (phase === "source") return [[I18n.tr("Name"), info.name], [I18n.tr("Address"), info.url]];
        if (phase !== "preview") return [];
        var unknown = I18n.tr("Not specified");
        if (appimage) {
            var r = [[I18n.tr("Version"), (info.replaces && info.replaces.version ? info.replaces.version + " → " : "") + (meta.version || unknown)],
                     [I18n.tr("Size"), bytes(info.size)], [I18n.tr("Updates"), info.updates ? I18n.tr("Automatic, by AppManager") : unknown]];
            if (info.installable) r.push([I18n.tr("Location"), I18n.tr("Is moved to ") + "~/Applications"]);
            return r;
        }
        return [[I18n.tr("Version"), meta.version || (loadingDetails ? I18n.tr("Loading…") : unknown)],
                [I18n.tr("Source"), (meta.origin || I18n.tr("This file")) + (info.newSource ? " · " + I18n.tr("new") : "")],
                [I18n.tr("Download"), info.download > 0 ? I18n.tr("up to ") + bytes(info.download) : I18n.tr("Not needed")],
                [I18n.tr("Disk space"), I18n.tr("up to ") + bytes(info.size) + (info.extra > 0 ? " · " + I18n.tr("with shared parts") : "")]];
    }

    // ───────────── pieces ─────────────
    component T: Text {
        property bool semi: false
        textFormat: Text.PlainText
        color: pal.text
        font.family: Fonts.forWeight(semi ? Font.DemiBold : Font.Normal, root.fam)
        font.weight: semi ? Font.DemiBold : Font.Normal
        font.pixelSize: 13
    }
    component Btn: Rectangle {
        id: b
        property string text: ""
        property bool main: false
        signal clicked()
        width: Math.max(92, label.implicitWidth + 32); height: 32; radius: 10
        color: main ? (area.pressed ? Qt.darker(root.accent, 1.15) : root.accent) : (area.pressed ? pal.lightOff : pal.pill)
        scale: area.pressed ? 0.96 : 1
        Behavior on scale { NumberAnimation { duration: 160; easing.type: Easing.OutQuint } }
        T { id: label; anchors.centerIn: parent; text: b.text; semi: b.main; color: b.main ? "white" : pal.text }
        MouseArea { id: area; anchors.fill: parent; onClicked: b.clicked() }
    }
    component Card: Rectangle {
        default property alias content: inner.data
        width: parent.width; height: inner.height
        radius: 10; color: pal.card
        border.width: 1; border.color: pal.sep
        Column { id: inner; width: parent.width }
    }

    Window {
        id: win
        title: I18n.tr("App Installer")
        width: 480; height: 580
        minimumWidth: width; maximumWidth: width
        minimumHeight: height; maximumHeight: height
        visible: true
        color: "transparent"
        flags: Qt.Window | Qt.FramelessWindowHint
        onClosing: close => { close.accepted = false; root.leave(); }

        Shortcut { sequences: ["Escape", "Ctrl+W"]; onActivated: root.leave() }
        Shortcut { sequences: ["Return", "Enter"]; onActivated: { var a = buttons.main; if (a) a.run(); } }

        // the window draws its own edge (same as the MacShell installer)
        Timer {
            property int tries: 0
            interval: 60; repeat: true; running: true
            onTriggered: {
                var sel = 'window = "pid:' + Quickshell.processId + '"';
                Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel + ' })');
                Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "' + frame.radius + '", ' + sel + ' })');
                if (++tries >= 5) stop();
            }
        }

        Rectangle {
            id: frame
            anchors.fill: parent
            radius: 18
            color: pal.bg
            border.width: 1; border.color: pal.edgeOuter

            DragHandler { target: null; onActiveChanged: if (active) win.startSystemMove() }

            // the app's own colours, softly behind its icon
            Item {
                anchors.fill: parent; anchors.margins: 2
                clip: true
                Image {
                    id: glow
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: -70; width: 320; height: 320
                    source: appIcon.source; sourceSize: Qt.size(64, 64)
                    visible: false
                }
                MultiEffect {
                    anchors.fill: glow; source: glow
                    visible: appIcon.status === Image.Ready
                    blurEnabled: true; blur: 1; blurMax: 64; blurMultiplier: 2
                    saturation: 0.3
                    opacity: pal.dark ? 0.22 : 0.18
                }
            }
            Rectangle {
                anchors.fill: parent; anchors.margins: 1
                radius: frame.radius - 1; color: "transparent"
                border.width: 1; border.color: pal.edgeInner
            }

            // ── traffic lights: only closing makes sense here, and not while something is being installed ──
            Item {
                x: 17; y: 16; width: 58; height: 14
                Row {
                    spacing: 8
                    Repeater {
                        model: [{ c: "#FF5F57", g: "×", on: true }, { c: "#FEBC2E", g: "−", on: false }, { c: "#28C840", g: "↗", on: false }]
                        delegate: Rectangle {
                            required property var modelData
                            readonly property bool lit: modelData.on && !root.busy && (win.active || lights.containsMouse)
                            width: 13; height: 13; radius: 6.5
                            color: lit ? modelData.c : pal.lightOff
                            Behavior on color { ColorAnimation { duration: 220 } }
                            TLGlyph { anchors.fill: parent; kind: parent.modelData.g; opacity: lights.containsMouse && parent.lit ? 1 : 0 }
                        }
                    }
                }
                MouseArea { id: lights; anchors.fill: parent; anchors.margins: -6; hoverEnabled: true; onClicked: mouse => { if (mouse.x < 26) root.leave(); } }
            }

            // ── the app ──
            Column {
                id: hero
                x: 32; y: 44; width: parent.width - 64
                spacing: 4
                Item {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 96; height: 96
                    Image {
                        id: appIcon
                        anchors.fill: parent
                        readonly property string file: (root.phase === "done" || root.phase === "installed") && root.info.icon ? root.info.icon : (root.meta.icon || "")
                        source: file !== "" ? FileUrl.fromPath(file) : ""
                        sourceSize: Qt.size(192, 192)
                        fillMode: Image.PreserveAspectFit
                        smooth: true; mipmap: true
                    }
                    Rectangle {      // no icon known: the first letter
                        anchors.fill: parent; anchors.margins: 4
                        radius: 20; color: pal.pill
                        visible: appIcon.status !== Image.Ready && root.phase !== "loading"
                        T { anchors.centerIn: parent; text: root.appName.charAt(0).toUpperCase(); semi: true; font.pixelSize: 42; color: pal.text2 }
                    }
                    Rectangle {
                        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: -4
                        width: 32; height: 32; radius: 16
                        color: pal.good
                        border.width: 3; border.color: pal.bg
                        scale: root.phase === "done" ? 1 : 0
                        visible: scale > 0
                        Behavior on scale { NumberAnimation { duration: 320; easing.type: Easing.OutBack } }
                        T { anchors.centerIn: parent; text: "✓"; semi: true; color: "white"; font.pixelSize: 16 }
                    }
                }
                Item { width: 1; height: 6 }
                T { width: parent.width; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight; text: root.appName; semi: true; font.pixelSize: 21 }
                T {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                    visible: text !== ""
                    text: root.meta.developer || ""
                    color: pal.text2; font.pixelSize: 12
                }
                T {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                    visible: text !== ""
                    text: root.meta.summary || ""
                    color: pal.text2
                }
            }

            // ── what is known, what happens ──
            Flickable {
                id: page
                x: 32; width: parent.width - 64
                anchors.top: hero.bottom; anchors.topMargin: 18
                anchors.bottom: footer.top; anchors.bottomMargin: 14
                contentHeight: body.height
                boundsBehavior: Flickable.StopAtBounds
                clip: true
                Column {
                    id: body
                    width: page.width
                    spacing: 12

                    T {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter
                        visible: text !== ""
                        text: root.headline
                        semi: true; font.pixelSize: 15
                        color: root.phase === "error" ? pal.danger : pal.text
                    }
                    T {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; lineHeight: 1.15
                        visible: text !== ""
                        text: root.explanation
                        color: pal.text2
                    }
                    T {
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: root.phase === "error" && !!root.info.detail
                        text: I18n.tr("Technical details") + (root.showDetail ? " ▴" : " ▾")
                        color: pal.text2; font.pixelSize: 12
                        MouseArea { anchors.fill: parent; anchors.margins: -6; cursorShape: Qt.PointingHandCursor; onClicked: root.showDetail = !root.showDetail }
                    }
                    T {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
                        visible: root.phase === "error" && root.showDetail
                        text: root.info.detail || ""
                        color: pal.text2; font.pixelSize: 11
                    }

                    // progress; without a number the bar runs through
                    Item {
                        visible: root.phase === "loading" || root.busy
                        width: parent.width; height: 34
                        Rectangle {
                            id: track
                            width: parent.width; height: 6; radius: 3
                            color: pal.pill; clip: true
                            Rectangle {
                                visible: root.fraction >= 0
                                height: parent.height; radius: 3; color: root.accent
                                width: Math.max(6, track.width * root.fraction)
                                Behavior on width { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
                            }
                            Rectangle {
                                id: runner
                                visible: root.fraction < 0
                                height: parent.height; radius: 3; color: root.accent; width: track.width * 0.3
                                NumberAnimation on x { running: runner.visible && win.visible; loops: Animation.Infinite; from: -runner.width; to: track.width; duration: 1300; easing.type: Easing.InOutQuad }
                            }
                        }
                        T {
                            anchors.bottom: parent.bottom
                            text: root.phase === "loading" ? I18n.tr("Reading details…") : root.parts > 1 ? I18n.tr("Part") + " " + root.part + " " + I18n.tr("of") + " " + root.parts : ""
                            color: pal.text2; font.pixelSize: 12
                        }
                        T {
                            anchors.bottom: parent.bottom; anchors.right: parent.right
                            visible: root.fraction >= 0
                            text: Math.floor(root.fraction * 100) + " %"
                            color: pal.text2; font.pixelSize: 12; font.features: ({ "tnum": 1 })
                        }
                    }

                    Card {
                        visible: root.rows.length > 0
                        Repeater {
                            model: root.rows
                            delegate: Item {
                                id: row
                                required property var modelData
                                required property int index
                                width: parent.width; height: 34
                                Rectangle { visible: row.index > 0; x: 14; width: parent.width - 28; height: 1; color: pal.sep }
                                T { id: rowName; x: 14; anchors.verticalCenter: parent.verticalCenter; text: row.modelData[0] }
                                T {
                                    anchors.left: rowName.right; anchors.leftMargin: 16; anchors.right: parent.right; anchors.rightMargin: 14
                                    anchors.verticalCenter: parent.verticalCenter
                                    horizontalAlignment: Text.AlignRight; elide: Text.ElideMiddle
                                    text: row.modelData[1]; color: pal.text2
                                }
                            }
                        }
                    }

                    T { visible: access.visible; leftPadding: 14; text: I18n.tr("This app may"); semi: true; font.pixelSize: 12; color: pal.text2 }
                    Card {
                        id: access
                        visible: root.phase === "preview"
                        Item { width: 1; height: 9 }
                        Repeater {
                            model: root.phase !== "preview" ? [] : root.appimage ? [{ code: "unconfined" }]
                                 : root.info.permissions.length > 0 ? root.info.permissions : [{ code: "nothing" }]
                            delegate: Item {
                                id: perm
                                required property var modelData
                                width: parent.width; height: permText.height + 8
                                Rectangle { x: 16; y: 9; width: 7; height: 7; radius: 3.5; color: perm.modelData.code === "unconfined" || root.risky(perm.modelData) ? pal.warn : pal.lightOff }
                                T {
                                    id: permText
                                    x: 34; y: 4; width: parent.width - 48; wrapMode: Text.WordWrap
                                    text: perm.modelData.code === "unconfined" ? I18n.tr("Do everything you can do: AppImages run without a sandbox")
                                        : perm.modelData.code === "nothing" ? I18n.tr("Access nothing outside its sandbox") : root.permissionText(perm.modelData)
                                }
                            }
                        }
                        Item { width: 1; height: 9 }
                    }
                    T {
                        width: parent.width; wrapMode: Text.WordWrap; leftPadding: 14; rightPadding: 14
                        visible: root.phase === "preview" && root.appimage && !root.info.installable
                        text: root.phase === "preview" && root.info.hasEntry ? I18n.tr("Installing AppImages needs the program AppManager (app-manager).")
                            : I18n.tr("This AppImage does not say which app it contains, so it can only be opened, not installed.")
                        color: pal.warn; font.pixelSize: 12
                    }
                }
            }
            Rectangle {      // scroll position, only when there is something to scroll
                visible: page.contentHeight > page.height + 1
                x: parent.width - 14; width: 5; radius: 2.5; color: pal.lightOff
                height: page.height * page.height / Math.max(1, page.contentHeight)
                y: page.y + page.contentY / Math.max(1, page.contentHeight) * page.height
            }

            // ── footer ──
            Item {
                id: footer
                x: 32; width: parent.width - 64; height: 32
                anchors.bottom: parent.bottom; anchors.bottomMargin: 24
                T {
                    anchors.left: parent.left; anchors.right: buttons.left; anchors.rightMargin: 12
                    anchors.verticalCenter: parent.verticalCenter
                    wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                    text: root.closeRefused ? (root.appimage ? I18n.tr("One moment, almost done.") : I18n.tr("Still installing. Cancel first to close."))
                        : root.files.length > 1 ? I18n.tr("Next: ") + root.files[1].split("/").pop() : ""
                    color: root.closeRefused ? pal.warn : pal.text2; font.pixelSize: 12
                }
                Row {
                    id: buttons
                    anchors.right: parent.right
                    spacing: 10
                    readonly property var list: {
                        var close = { t: I18n.tr("Close"), run: root.leave }, cancel = { t: I18n.tr("Cancel"), run: root.leave };
                        var open = { t: I18n.tr("Open"), run: root.openApp, main: true };
                        close.main = !root.info.desktop;
                        switch (root.phase) {
                        case "loading": return [cancel];
                        case "source": return [cancel, { t: I18n.tr("Add Source"), run: function () { root.phase = "loading"; root.say("ok"); }, main: true }];
                        case "preview":
                            var run = { t: I18n.tr("Just Open"), run: function () { root.say("run"); } };
                            if (root.appimage && !root.info.installable) { run.main = true; return [cancel, run]; }
                            var go = { t: root.info.replaces ? I18n.tr("Replace") : I18n.tr("Install"), run: root.install, main: true };
                            return root.appimage ? [cancel, run, go] : [cancel, go];
                        case "working": return root.appimage ? [] : [{ t: I18n.tr("Cancel"), run: function () { root.say("cancel"); } }];
                        case "installed":
                            var list = root.info.again ? [close, { t: I18n.tr("Reinstall"), run: root.install }] : [close];
                            return root.info.desktop ? list.concat([open]) : list;
                        case "done": return root.info.desktop ? [close, open] : [close];
                        }
                        return [close];
                    }
                    readonly property var main: list.find(function (b) { return b.main === true; })
                    Repeater {
                        model: buttons.list
                        delegate: Btn { required property var modelData; text: modelData.t; main: modelData.main === true; onClicked: modelData.run() }
                    }
                }
            }
        }
    }
}
