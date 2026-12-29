// PolkitAuth — Native macOS Liquid Glass Authentication Prompt (one sudo -k -S -- argv call, password on stdin, no sh -c).
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts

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
    // Brute-force brake: every failed password raises the delay before the next attempt may be sent.
    // The state lives on the Scope, not on the dialog, so Escape / the idle timeout / any re-prompt keeps
    // the brake. Only a successful auth or a long quiet period (decay) resets the counter.
    property int failedAttempts: 0
    property bool backoff: false
    property double backoffUntilMs: 0
    property double lastFailureMs: 0
    readonly property int backoffDecayMs: 300000

    // Fixed privileged actions the IPC surface may request. The IPC target never accepts a free-form
    // command line, only one of these IDs, so a same-process client cannot turn a prompt into root.
    readonly property var allowedActions: ({
        "restart-greetd": { message: I18n.tr("Restart the login manager?"), argv: ["systemctl", "restart", "greetd"] },
        // Not privileged: root's `systemctl --user` reaches root's manager, never this shell. The shell reloads itself.
        "restart-shell": { message: I18n.tr("Restart the desktop shell?"), reload: true },
        "update-packages": { message: I18n.tr("Install available system updates?"), argv: ["pacman", "-Syu", "--noconfirm"] }
    })
    // Binaries a privileged prompt may execute. Sudo uses its secure_path, so only the basename matters.
    readonly property var allowedCommands: ({
        "systemctl": true, "pacman": true, "dnf": true, "apt": true, "apt-get": true,
        "flatpak": true, "fwupdmgr": true, "hyprctl": true, "loginctl": true, "hostnamectl": true,
        "timedatectl": true, "nmcli": true, "mount": true, "umount": true, "swapon": true, "swapoff": true
    })
    function commandBase(argv) {
        if (!Array.isArray(argv) || argv.length === 0) return "";
        return String(argv[0]).split("/").pop();
    }
    function commandAllowed(argv) {
        return allowedCommands[commandBase(argv)] === true;
    }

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
        // Interpreter/wrapper argv0 (env, find -exec, xargs, python -c, …) bypasses every later check.
        var blocked = { sh: 1, bash: 1, zsh: 1, dash: 1, ash: 1, ksh: 1, env: 1, xargs: 1, find: 1,
            nohup: 1, setsid: 1, timeout: 1, nice: 1, ionice: 1, stdbuf: 1, chroot: 1, unshare: 1,
            nsenter: 1, su: 1, doas: 1, pkexec: 1, sudo: 1, script: 1, expect: 1, busybox: 1, toybox: 1,
            python: 1, python3: 1, perl: 1, ruby: 1, node: 1, nodejs: 1, php: 1, lua: 1, awk: 1, gawk: 1, mawk: 1 };
        if (blocked[base] === 1) return null;
        return argv;
    }

    function classifySudoError(stderrText, code, isExec) {
        var lines = String(stderrText || "").split(/\r?\n/).map(function (l) {
            return l.replace(/^\[sudo\]\s+password for [^:]+:\s*/i, "").trim();
        }).filter(function (l) { return l !== ""; });
        var joined = lines.join(" ").toLowerCase();
        if (joined.indexOf("not in the sudoers") >= 0 || joined.indexOf("not allowed to execute") >= 0)
            return I18n.tr("Your account is not authorized to use sudo.");
        // A wrong password must never be reported as "locked": match only concrete lock/expiry messages,
        // never the bare substring "pam" (every PAM line contains it).
        if (joined.indexOf("account is locked") >= 0 || joined.indexOf("account has expired") >= 0
                || joined.indexOf("authentication token is locked") >= 0 || joined.indexOf("authentication token expired") >= 0)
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

    function noteActivity() {
        if (open) idleTimeout.restart();
    }
    function noteAuthFailure() {
        failedAttempts += 1;
        var delay = Math.min(30000, 1000 * Math.pow(2, failedAttempts - 1));
        backoffUntilMs = Date.now() + delay;
        lastFailureMs = Date.now();
        backoff = true;
        backoffT.interval = delay;
        backoffT.restart();
        var wait = Math.ceil(delay / 1000);
        errorText = (errorText !== "" ? errorText + " " : "")
            + I18n.tr("Too many attempts. Please wait before trying again.") + " (" + wait + " s)";
    }
    function resetAttempts() {
        failedAttempts = 0;
        backoff = false;
        backoffUntilMs = 0;
        lastFailureMs = 0;
        if (backoffT.running) backoffT.stop();
    }
    // The brake is durable across Esc / idle close. Decay it only after a long quiet period without any new
    // failure, so waiting out one delay still escalates the next one instead of clearing the whole counter.
    function maybeDecay() {
        if (failedAttempts <= 0) return;
        var now = Date.now();
        if (backoff && now >= backoffUntilMs) backoff = false;
        if (now - lastFailureMs >= backoffDecayMs) resetAttempts();
    }

    function abortAuth() {
        authTimeout.stop();
        authProc.pw = "";
        authProc.failedSeq = -1;
        authProc.hasCommand = false;
        if (authProc.running) authProc.running = false;
    }

    // sudo runs with a command (password phase or command phase) that nobody has given up on yet.
    function commandLive() { return authProc.running && authProc.hasCommand && authProc.runSeq === authSeq; }
    // Shows why a request is turned down. A command that is still running goes on behind the message.
    function refuse(msg, action, why) {
        if (commandLive()) authProc.detached = true;
        else { authSeq++; abortAuth(); }
        maybeDecay();
        pendingArgv = [];
        commandBlocked = true;
        message = String(msg || I18n.tr("Authentication is required to perform this action."));
        actionId = String(action || "");
        errorText = why;
        busy = false;
        open = true;
    }
    function notify(title, body) { Quickshell.execDetached(["notify-send", "-a", "MacShell", title, body]); }

    function prompt(msg, cmd, action) {
        if (commandLive()) { refuse(msg, action, I18n.tr("Another administrator task is still running.")); return; }
        authSeq++;
        abortAuth();
        // Re-prompting inside an active cooldown must not clear the brake; otherwise a caller could retry
        // instantly by opening a new prompt. The failure count and the running backoff timer are preserved,
        // and only a long quiet period decays them (maybeDecay).
        maybeDecay();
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
        errorText = backoff ? I18n.tr("Too many attempts. Please wait before trying again.") : "";
        open = true;
    }
    // the window outlives a close by a moment: its screen capture (ScreenGlass) may still have a frame in flight
    onOpenChanged: {
        if (open) idleTimeout.restart();
        else { idleTimeout.stop(); keepT.restart(); }
    }
    Timer { id: keepT; interval: 400 }
    // A prompt left untouched must not keep a keyboard grab (and the auth path) alive forever.
    Timer {
        id: idleTimeout
        interval: 120000
        repeat: false
        onTriggered: {
            if (!root.open) return;
            if (root.busy) { idleTimeout.restart(); return; }
            root.close();
        }
    }
    Timer { id: backoffT; interval: 1000; repeat: false; onTriggered: { root.backoff = false; } }
    // Closing gives up on the password check, never on a command that sudo has already started (a killed pacman leaves
    // a half-finished transaction): phaseProbe finds out which it is, the window is gone either way.
    // Returns true when a command may still be running.
    function close() {
        var live = commandLive();
        if (live) { authProc.detached = true; probePhase(); }
        else { authSeq++; abortAuth(); }
        // Deliberately do NOT reset the brute-force brake here: Esc, Cancel and the idle timeout all close the
        // prompt, and resetting would let anyone bypass the backoff by closing and reopening. resetAttempts()
        // is only called after a successful auth or by maybeDecay() after a long quiet period.
        open = false;
        busy = false;
        commandBlocked = false;
        errorText = "";
        pendingArgv = [];
        return live;
    }

    // Password check and command run in one sudo call, so the 30 s limit may only end the password phase. Once sudo
    // has a child or has exec'd the command, the password was accepted: a long command (pacman -Syu) keeps running.
    Timer {
        id: authTimeout
        interval: 30000
        onTriggered: {
            if (!authProc.running || authProc.runSeq !== root.authSeq) return;
            root.probePhase();
        }
    }
    function probePhase() {
        var pid = String(authProc.processId);
        phaseProbe.runSeq = authProc.runSeq;
        phaseProbe.command = ["ps", "-o", "comm=", "-p", pid, "--ppid", pid];
        phaseProbe.running = true;
    }
    Process {
        id: phaseProbe
        property int runSeq: -1
        stdout: StdioCollector { id: probeOut }
        onExited: (code, status) => {
            if (!authProc.running || authProc.runSeq !== runSeq || runSeq !== root.authSeq) return;
            var procs = probeOut.text.trim().split("\n");
            if (procs.length !== 1 || procs[0] !== "sudo") {   // the command runs (or ps failed): never kill it
                if (authProc.detached && !root.open) {
                    authTimeout.stop();
                    root.notify(I18n.tr("Still running in the background"), authProc.commandText);
                }
                return;
            }
            authProc.runSeq = -1;              // a late onExited must not be mistaken for a new attempt
            authProc.pw = "";
            authProc.running = false;
            if (authProc.detached) return;     // given up on by the user: no window to report to
            root.busy = false;
            root.errorText = I18n.tr("Authentication timed out.");
        }
    }
    // sudo's own refusal lines: the password or the account failed, as opposed to the command exiting non-zero.
    function authRejected(stderrText) {
        return /sorry, try again|incorrect password attempt|no password was provided|not in the sudoers|not allowed to execute|account is locked|account has expired|authentication token is locked|authentication token expired/i
            .test(String(stderrText || ""));
    }
    Process {
        id: authProc
        property string pw: ""
        property int runSeq: 0
        property int failedSeq: -1
        property int failedCode: 0
        property bool hasCommand: false
        property bool detached: false          // the dialog no longer belongs to this run: its result goes to a notification
        property string commandText: ""
        property bool failedExec: false        // the last failure came from the command, not from sudo's password check
        stdinEnabled: true
        // Absolute path: sudo must never be resolved through PATH.
        command: []
        stderr: StdioCollector {
            id: authErr
            onStreamFinished: {
                if (authProc.failedSeq === root.authSeq) {
                    root.errorText = root.classifySudoError(text, authProc.failedCode, authProc.failedExec);
                }
            }
        }
        onStarted: {
            var p = pw;
            pw = "";
            try {
                write(p + "\n");
                stdinEnabled = false;          // EOF after one line: a wrong password fails at once instead of waiting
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
            root.busy = false;
            if (code === 0) {
                root.resetAttempts();
                if (authProc.detached) root.notify(I18n.tr("Finished"), authProc.commandText);
                else root.close();
                return;
            }
            if (authProc.detached) {
                if (root.authRejected(authErr.text)) root.noteAuthFailure();
                else root.notify(I18n.tr("Command failed") + " (exit " + code + ")", authProc.commandText);
                return;
            }
            failedSeq = runSeq;
            failedCode = code;
            // A command that ran and failed is not a wrong password: it must not trip the brute-force brake.
            failedExec = hasCommand && !root.authRejected(authErr.text);
            root.errorText = root.classifySudoError(authErr.text, code, failedExec);
            if (!failedExec) root.noteAuthFailure();
        }
    }
    function submitPassword(pw) {
        if (!pw || busy || backoff || commandBlocked || authProc.running) return;
        noteActivity();
        // Only allowlisted binaries may be executed as root; a parse-valid but unknown argv0 is blocked.
        if (pendingArgv.length > 0 && !commandAllowed(pendingArgv)) {
            commandBlocked = true;
            errorText = I18n.tr("This action is not allowed.");
            return;
        }
        busy = true;
        errorText = "";
        authProc.runSeq = root.authSeq;
        authProc.failedSeq = -1;
        authProc.hasCommand = pendingArgv.length > 0;
        authProc.detached = false;
        authProc.commandText = pendingArgv.join(" ");
        // One call: -k ignores any cached ticket, -S reads the password from stdin (never argv), and the command
        // runs inside the same sudo. A separate `sudo -k -S -v` caches no ticket, so a later `sudo -n` always failed.
        authProc.command = authProc.hasCommand
            ? ["/usr/bin/sudo", "-k", "-S", "--"].concat(pendingArgv)
            : ["/usr/bin/sudo", "-k", "-S", "-v"];
        authProc.stdinEnabled = true;
        authProc.pw = pw;
        authProc.running = true;
        authTimeout.restart();
    }
    // IPC entry point: only fixed action IDs, never a caller-supplied command line.
    function promptAction(action, msg) {
        var id = String(action || "");
        var act = Object.prototype.hasOwnProperty.call(allowedActions, id) ? allowedActions[id] : null;
        if (act && act.reload) {
            // a reload ends every child process, a running command included
            if (close()) { refuse(msg || act.message, action, I18n.tr("Another administrator task is still running.")); return; }
            Quickshell.reload(true);
            return;
        }
        if (!act) { refuse(msg, action, I18n.tr("This action is not allowed.")); return; }
        prompt(String(msg || act.message), act.argv, String(action));
    }

    component PkButton: Rectangle {
        id: pkb
        property string text: ""
        property bool main: false
        signal clicked()
        width: 120; height: 30; radius: 8
        activeFocusOnTab: true
        opacity: enabled ? 1 : 0.55
        color: main ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08))
        Keys.onReturnPressed: clicked()
        Keys.onEnterPressed: clicked()
        Keys.onSpacePressed: clicked()
        Rectangle {
            anchors.fill: parent; anchors.margins: -3; radius: 11
            visible: pkb.activeFocus
            color: "transparent"; border.width: 2; border.color: root.accent
        }
        Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: pkb.text; color: pkb.main || root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12; font.weight: pkb.main ? Font.DemiBold : Font.Normal }
        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: pkb.clicked() }
    }

    Loader {
        id: polkitLoader
        active: root.open || keepT.running
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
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

            // Escape must close the prompt even when the password field cannot take focus (e.g. a blocked
            // command), so the dialog can never become an unclosable keyboard grab.
            Shortcut {
                sequence: "Escape"
                onActivated: root.close()
            }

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
                        textFormat: Text.PlainText
                        text: I18n.tr("Authentication Required")
                        color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                        font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                    }
                    Text {
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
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
                            Keys.onReturnPressed: submit()
                            Keys.onEnterPressed: submit()
                            function submit() {
                                // never clear the field for an attempt that will not be sent
                                if (root.busy || root.backoff || root.commandBlocked) return;
                                var p = text; text = ""; root.submitPassword(p);
                            }
                            onTextChanged: root.noteActivity()
                            Connections {
                                target: root
                                function onErrorTextChanged() {
                                    if (root.errorText !== "") { pkPw.forceActiveFocus(); root.noteActivity(); }
                                }
                            }
                        }
                        Text {
                            visible: pkPw.text === ""
                            x: 10; anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Password for ") + root.userName
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.42) : Qt.rgba(0, 0, 0, 0.42); font.pixelSize: 12
                        }
                    }
                    Text {
                        visible: root.errorText !== ""
                        width: parent.width; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: root.errorText
                        // darker red on light glass, lighter red on dark glass, both >= 4.5:1 over the scrim
                        color: root.darkMode ? "#FF7A70" : "#B3140B"; font.pixelSize: 12; font.weight: Font.DemiBold
                    }
                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: 10
                        PkButton { text: I18n.tr("Cancel"); onClicked: root.close() }
                        PkButton {
                            main: true
                            enabled: !root.busy && !root.backoff && !root.commandBlocked
                            text: root.busy ? I18n.tr("Checking\u2026") : I18n.tr("Unlock")
                            onClicked: pkPw.submit()
                        }
                    }
                }
            }
        }
    }
}
