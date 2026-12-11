// PolkitAuth — Native macOS Liquid Glass Authentication Prompt (sudo -k -S -v + argv exec, no sh -c).
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "I18n.js" as I18n
import "Fonts.js" as Fonts

Scope {
    id: root
    property var hub: null
    readonly property var dock: hub ? hub.dock : null
    readonly property var bar: hub ? hub.bar : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"

    property bool open: false
    property string message: I18n.tr("Authentication is required to perform this action.")
    property string actionId: ""
    property string userName: Quickshell.env("USER") || "user"
    property string errorText: ""
    property bool busy: false
    property bool commandBlocked: false
    property var pendingArgv: []
    property int authSeq: 0

    function parseCommandArgv(cmd) {
        var argv = [];
        if (Array.isArray(cmd)) {
            for (var i = 0; i < cmd.length; i++) {
                var a = String(cmd[i] === undefined || cmd[i] === null ? "" : cmd[i]);
                if (a.indexOf("\x00") >= 0) return null;
                argv.push(a);
            }
        } else if (typeof cmd === "string") {
            var s = cmd.trim();
            if (s === "") return [];
            if (s.indexOf("\x00") >= 0) return null;
            if (s.charAt(0) === "[") {
                var parsed = null;
                try { parsed = JSON.parse(s); } catch (e) { parsed = null; }
                if (Array.isArray(parsed)) return parseCommandArgv(parsed);
            }
            var cur = "", quote = "", esc = false, hasTok = false;
            for (var j = 0; j < s.length; j++) {
                var ch = s.charAt(j);
                if (esc) { cur += ch; esc = false; hasTok = true; continue; }
                if (quote !== "") {
                    if (quote === "\"" && ch === "\\") { esc = true; continue; }
                    if (ch === quote) { quote = ""; continue; }
                    cur += ch; hasTok = true; continue;
                }
                if (ch === "\\" ) { esc = true; hasTok = true; continue; }
                if (ch === "'" || ch === "\"") { quote = ch; hasTok = true; continue; }
                if (/\s/.test(ch)) {
                    if (hasTok) { argv.push(cur); cur = ""; hasTok = false; }
                    continue;
                }
                cur += ch; hasTok = true;
            }
            if (quote !== "" || esc) return null;
            if (hasTok) argv.push(cur);
        } else {
            return [];
        }
        if (argv.length === 0) return [];
        if (argv[0] === "" || argv[0].charAt(0) === "-") return null;
        var base = argv[0].split("/").pop();
        if (base === "sh" || base === "bash" || base === "zsh" || base === "dash" || base === "ash" || base === "ksh") {
            for (var k = 1; k < argv.length; k++) {
                if (/^-[A-Za-z]*c[A-Za-z]*$/.test(argv[k]) || argv[k] === "--command") return null;
            }
        }
        return argv;
    }

    function classifySudoError(stderrText, code, isExec) {
        var lines = String(stderrText || "").split(/\r?\n/).map(function (l) {
            return l.replace(/^\[sudo\]\s+password for [^:]+:\s*/i, "").trim();
        }).filter(function (l) { return l !== ""; });
        var joined = lines.join(" ").toLowerCase();
        if (joined.indexOf("not in the sudoers") >= 0 || joined.indexOf("not allowed to execute") >= 0)
            return I18n.tr("Your account is not authorized to use sudo.");
        if (joined.indexOf("account is locked") >= 0 || joined.indexOf("account has expired") >= 0 || joined.indexOf("pam") >= 0)
            return I18n.tr("Account is locked or authentication is unavailable.");
        if (joined.indexOf("no tty") >= 0 || joined.indexOf("askpass") >= 0)
            return I18n.tr("Authentication backend error.");
        if (!isExec && (joined.indexOf("sorry, try again") >= 0 || joined.indexOf("incorrect password") >= 0 || joined.indexOf("authentication failure") >= 0))
            return I18n.tr("Incorrect password. Please try again.");
        if (lines.length > 0) return lines[lines.length - 1].slice(0, 160);
        return isExec
            ? (I18n.tr("Command failed") + " (exit " + code + ").")
            : I18n.tr("Incorrect password. Please try again.");
    }

    function abortAuth() {
        authTimeout.stop();
        authProc.pw = "";
        authProc.failedSeq = -1;
        authProc.hasCommand = false;
        if (authProc.running) authProc.running = false;
    }

    function prompt(msg, cmd, action) {
        authSeq++;
        abortAuth();
        message = String(msg || I18n.tr("Authentication is required to perform this action."));
        actionId = String(action || "");
        busy = false;
        var parsed = parseCommandArgv(cmd);
        if (parsed === null) {
            pendingArgv = [];
            commandBlocked = true;
            errorText = I18n.tr("Blocked unsafe command format.");
            open = true;
            return;
        }
        pendingArgv = parsed;
        commandBlocked = false;
        errorText = "";
        open = true;
    }
    // the window outlives a close by a moment: its screen capture (ScreenGlass) may still have a frame in flight
    onOpenChanged: if (!open) keepT.restart()
    Timer { id: keepT; interval: 400 }
    function close() {
        authSeq++;
        abortAuth();
        open = false;
        busy = false;
        commandBlocked = false;
        errorText = "";
        pendingArgv = [];
    }

    Timer {
        id: authTimeout
        interval: 30000
        onTriggered: {
            if (!authProc.running || authProc.runSeq !== root.authSeq) return;
            authProc.pw = "";
            authProc.running = false;
            root.busy = false;
            root.errorText = I18n.tr("Authentication timed out.");
        }
    }
    Process {
        id: authProc
        property string pw: ""
        property int runSeq: 0
        property int failedSeq: -1
        property int failedCode: 0
        property bool hasCommand: false
        stdinEnabled: true
        command: ["sudo", "-k", "-S", "-v"]
        stderr: StdioCollector {
            id: authErr
            onStreamFinished: {
                if (authProc.failedSeq === root.authSeq) {
                    root.errorText = root.classifySudoError(text, authProc.failedCode, authProc.hasCommand);
                }
            }
        }
        onStarted: {
            var p = pw;
            pw = "";
            try {
                write(p + "\n");
            } catch (e) {
                authTimeout.stop();
                if (runSeq === root.authSeq) {
                    root.busy = false;
                    root.errorText = I18n.tr("Could not send password to sudo.");
                }
                running = false;
            }
        }
        onExited: (code, status) => {
            authTimeout.stop();
            pw = "";
            if (runSeq !== root.authSeq) return;
            if (code === 0) {
                root.busy = false;
                root.close();
            } else {
                root.busy = false;
                failedSeq = runSeq;
                failedCode = code;
                root.errorText = root.classifySudoError(authErr.text, code, hasCommand);
            }
        }
    }
    function submitPassword(pw) {
        if (!pw || busy || commandBlocked || authProc.running) return;
        busy = true;
        errorText = "";
        authProc.runSeq = root.authSeq;
        authProc.failedSeq = -1;
        var argv = root.pendingArgv.slice();
        authProc.hasCommand = argv.length > 0;
        authProc.command = argv.length > 0
            ? ["sudo", "-k", "-S", "--"].concat(argv)
            : ["sudo", "-k", "-S", "-v"];
        authProc.pw = pw;
        authProc.running = true;
        authTimeout.restart();
    }

    Loader {
        id: polkitLoader
        active: root.open || keepT.running
        sourceComponent: PanelWindow {
            id: pkWin
            visible: root.open
            screen: {
                var fm = Hyprland.focusedMonitor;
                if (fm) {
                    for (var i = 0; i < Quickshell.screens.length; i++)
                        if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
                }
                return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
            }
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macpolkit"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            contentItem.opacity: pkGlass.ready ? 1 : 0

            Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.36) }

            Item {
                anchors.centerIn: parent
                width: 340; height: pkCol.implicitHeight + 36
                ScreenGlass { id: pkGlass; anchors.fill: parent; bar: root.bar; screen: pkWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.36
                    veil: root.darkMode ? 1.4 : 0 }   // denser dark layer: the message stays >= 4.5:1 over a bright wallpaper (Review 271)

                Column {
                    id: pkCol
                    anchors.left: parent.left; anchors.right: parent.right
                    anchors.top: parent.top; anchors.margins: 20
                    spacing: 10

                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: 44; height: 44; radius: 22
                        color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.22)
                        Text { anchors.centerIn: parent; text: "\ud83d\udd12"; font.pixelSize: 20 }
                    }
                    Text {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        text: I18n.tr("Authentication Required")
                        color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                        font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                    }
                    Text {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        text: root.message
                        color: root.darkMode ? Qt.rgba(1, 1, 1, 0.82) : Qt.rgba(0, 0, 0, 0.72)
                        font.pixelSize: 12
                    }
                    Rectangle {
                        width: parent.width; height: 32; radius: 8
                        color: root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
                        border.width: 1; border.color: pkPw.activeFocus ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12))
                        TextInput {
                            id: pkPw
                            anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10
                            verticalAlignment: TextInput.AlignVCenter
                            echoMode: TextInput.Password
                            enabled: !root.commandBlocked
                            focus: true
                            color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 13
                            Keys.onEscapePressed: root.close()
                            Keys.onReturnPressed: { var p = text; text = ""; root.submitPassword(p); }
                        }
                        Text {
                            visible: pkPw.text === ""
                            x: 10; anchors.verticalCenter: parent.verticalCenter
                            text: I18n.tr("Password for ") + root.userName
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.42) : Qt.rgba(0, 0, 0, 0.42); font.pixelSize: 12
                        }
                    }
                    Text {
                        visible: root.errorText !== ""
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        text: root.errorText; color: "#FF453A"; font.pixelSize: 12
                    }
                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: 10
                        Rectangle {
                            width: 120; height: 30; radius: 8
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                            Text { anchors.centerIn: parent; text: I18n.tr("Cancel"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.close() }
                        }
                        Rectangle {
                            width: 120; height: 30; radius: 8; color: root.accent
                            opacity: (root.busy || root.commandBlocked) ? 0.55 : 1
                            Text { anchors.centerIn: parent; text: root.busy ? I18n.tr("Checking\u2026") : I18n.tr("Unlock"); color: "#FFFFFF"; font.pixelSize: 12; font.weight: Font.DemiBold }
                            MouseArea {
                                anchors.fill: parent; enabled: !root.busy && !root.commandBlocked; cursorShape: Qt.PointingHandCursor
                                onClicked: { var p = pkPw.text; pkPw.text = ""; root.submitPassword(p); }
                            }
                        }
                    }
                }
            }
        }
    }
}
