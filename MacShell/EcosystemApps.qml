// EcosystemApps — Continuity / AirDrop / Phone Mirroring Hub, Time Machine UI (Btrfs/Snapper/Timeshift), and Finder Companion (Miller Column View + Tags + Inspector).
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "Ecosystem.js" as Eco
import "DockLogic.js" as DockLogic
import "Spotlight.js" as Spotlight
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

Scope {
    id: root
    property var hub: null
    readonly property var dock: hub ? hub.dock : null
    readonly property var bar: hub ? hub.bar : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property color muted: darkMode ? Qt.rgba(1, 1, 1, 0.55) : Qt.rgba(0, 0, 0, 0.55)     // readable on glass too, a fixed grey is not
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"
    readonly property string home: Quickshell.env("HOME") || ""

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    // an unplugged monitor takes its windows along: show an open app on one that is left
    // (the compositor has closed the window by then: `visible` reads the screen too, so the new one shows it again)
    Connections {
        target: Quickshell
        function onScreensChanged() {
            if (Quickshell.screens.indexOf(root.contScreen) < 0) root.contScreen = root.focusedScreen();
            if (Quickshell.screens.indexOf(root.tmScreen) < 0) root.tmScreen = root.focusedScreen();
            if (Quickshell.screens.indexOf(root.finderScreen) < 0) {
                root.finderScreen = null;            // hides it for a moment: showing it again makes a new window
                Qt.callLater(function () { root.finderScreen = root.focusedScreen(); });
            }
        }
    }

    // ═════════════ 1. CONTINUITY / AIRDROP / PHONE MIRRORING ═════════════
    property bool continuityOpen: false
    property var contScreen: null
    property var kdeDevices: []
    property string continuityNotice: ""
    property bool continuityOk: true
    function openContinuity() { contScreen = focusedScreen(); continuityOpen = true; continuityNotice = ""; if (!kdeProc.running) kdeProc.running = true; }
    function closeContinuity() { continuityOpen = false; }
    // the window outlives a close by a moment: its screen capture (ScreenGlass) may still have a frame in flight
    onContinuityOpenChanged: if (!continuityOpen) contKeep.restart()
    Timer { id: contKeep; interval: 400 }
    function toggleContinuity() { if (continuityOpen) closeContinuity(); else openContinuity(); }
    function shareFile(path) {
        var p = String(path || "").trim();
        if (!p) return;
        Quickshell.execDetached(["sh", "-c",
            "f=\"$1\"; if command -v localsend >/dev/null 2>&1; then exec localsend \"$f\"; " +
            "elif command -v localsend_app >/dev/null 2>&1; then exec localsend_app \"$f\"; " +
            "elif command -v kdeconnect-cli >/dev/null 2>&1; then id=$(kdeconnect-cli -a --id-only 2>/dev/null | head -n1); [ -n \"$id\" ] && exec kdeconnect-cli -d \"$id\" --share \"$f\"; fi; " +
            "notify-send \"$2\" \"$3\"", "sh", p, I18n.tr("AirDrop / Continuity"), I18n.tr("Install LocalSend or pair a device in KDE Connect")]);
    }
    Process {
        id: kdeClipProc
        property string devName: ""
        onExited: (code, status) => {
            root.continuityOk = code === 0;
            root.continuityNotice = code === 0
                ? (I18n.tr("Clipboard sent to ") + devName)
                : (I18n.tr("Failed to send clipboard to ") + devName);
        }
    }
    function sendClipboardToDevice(devId, devName) {
        if (!devId || kdeClipProc.running) return;
        kdeClipProc.devName = devName || devId;
        kdeClipProc.command = ["kdeconnect-cli", "-d", devId, "--send-clipboard"];
        kdeClipProc.running = true;
    }
    Process {
        id: kdeProc
        command: ["sh", "-c", "command -v kdeconnect-cli >/dev/null 2>&1 && kdeconnect-cli -l 2>/dev/null || true"]
        stdout: StdioCollector { onStreamFinished: root.kdeDevices = Eco.parseKdeConnectDevices(text) }
    }

    Loader {
        id: continuityLoader
        active: root.continuityOpen || contKeep.running
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            id: contWin
            visible: root.continuityOpen && root.contScreen !== null
            screen: root.contScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "maccontinuity"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            Item {
                anchors.fill: parent; focus: true
                opacity: contGlass.ready ? 1 : 0
                Keys.onEscapePressed: root.closeContinuity()
                Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.30); MouseArea { anchors.fill: parent; onClicked: root.closeContinuity() } }

                Item {
                    anchors.centerIn: parent; width: 420; height: contCol.implicitHeight + 36
                    ScreenGlass { id: contGlass; anchors.fill: parent; bar: root.bar; screen: contWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.30 }
                    MouseArea { anchors.fill: parent }

                    Column {
                        id: contCol
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18
                        spacing: 10
                        Item {
                            width: parent.width; height: 24
                            Text {
                                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("AirDrop & Continuity")
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Close"); color: root.accent; font.pixelSize: 12
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeContinuity() }
                            }
                        }
                        Row {
                            width: parent.width; spacing: 8
                            Repeater {
                                model: [
                                    { id: "localsend", label: "LocalSend" },
                                    { id: "scrcpy", label: I18n.tr("Phone Mirroring") },
                                    { id: "refresh", label: I18n.tr("Refresh Devices") }
                                ]
                                delegate: Rectangle {
                                    id: cAct; required property var modelData
                                    height: 30; radius: 8; width: cActT.implicitWidth + 18
                                    color: cActMa.containsMouse ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06))
                                    Text { id: cActT; anchors.centerIn: parent; textFormat: Text.PlainText; text: cAct.modelData.label; color: cActMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                    MouseArea {
                                        id: cActMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            var id = cAct.modelData.id;
                                            if (id === "localsend") Quickshell.execDetached(["sh", "-c", "command -v localsend >/dev/null 2>&1 && exec localsend || command -v localsend_app >/dev/null 2>&1 && exec localsend_app || notify-send \"$1\" \"$2\"", "sh", I18n.tr("AirDrop"), I18n.tr("Install LocalSend for nearby file drops")]);
                                            else if (id === "scrcpy") Quickshell.execDetached(["sh", "-c", "command -v scrcpy >/dev/null 2>&1 && exec scrcpy --turn-screen-off || notify-send \"$1\" \"$2\"", "sh", I18n.tr("Phone Mirroring"), I18n.tr("Install scrcpy to mirror your phone")]);
                                            else if (!kdeProc.running) kdeProc.running = true;
                                        }
                                    }
                                }
                            }
                        }
                        Rectangle { width: parent.width; height: 1; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10) }
                        Text {
                            visible: root.kdeDevices.length === 0
                            width: parent.width; wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            text: I18n.tr("No KDE Connect / GSConnect devices detected. Pair a device in KDE Connect or use LocalSend / scrcpy above.")
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.55) : Qt.rgba(0, 0, 0, 0.55); font.pixelSize: 12
                        }
                        Repeater {
                            model: root.kdeDevices
                            delegate: Rectangle {
                                id: devRow; required property var modelData
                                width: contCol.width; height: 48; radius: 10
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04)
                                Column {
                                    x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 1
                                    Text { textFormat: Text.PlainText; text: devRow.modelData.name; color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 13; font.weight: Font.DemiBold }
                                    Text { textFormat: Text.PlainText; text: devRow.modelData.reachable ? I18n.tr("Connected") : I18n.tr("Offline"); color: devRow.modelData.reachable ? "#30D158" : root.muted; font.pixelSize: 11 }
                                }
                                Row {
                                    anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                    Rectangle {
                                        height: 24; radius: 6; width: cbTxt.implicitWidth + 12
                                        color: devRow.modelData.reachable ? root.accent : Qt.rgba(1, 1, 1, 0.10)
                                        opacity: devRow.modelData.reachable ? 1 : 0.45
                                        Text { id: cbTxt; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Send Clipboard"); color: "#FFFFFF"; font.pixelSize: 11 }
                                        MouseArea {
                                            anchors.fill: parent; enabled: devRow.modelData.reachable; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                            onClicked: root.sendClipboardToDevice(devRow.modelData.id, devRow.modelData.name)
                                        }
                                    }
                                    Rectangle {
                                        height: 24; radius: 6; width: rgTxt.implicitWidth + 12
                                        color: root.darkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.08)
                                        opacity: devRow.modelData.reachable ? 1 : 0.45
                                        Text { id: rgTxt; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Ring"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 11 }
                                        MouseArea { anchors.fill: parent; enabled: devRow.modelData.reachable; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor; onClicked: Quickshell.execDetached(["kdeconnect-cli", "-d", devRow.modelData.id, "--ring"]) }
                                    }
                                }
                            }
                        }
                        Text { visible: root.continuityNotice !== ""; textFormat: Text.PlainText; text: root.continuityNotice; color: root.continuityOk ? "#30D158" : "#FF453A"; font.pixelSize: 12 }
                    }
                }
            }
        }
    }

    // ═════════════ 2. TIME MACHINE UI (Btrfs + Snapper / Timeshift) ═════════════
    property bool timeMachineOpen: false
    property var tmScreen: null
    property var tmSnapshots: []
    property int tmSelected: 0
    property string tmSubPath: home.indexOf("/") === 0 ? home.substring(1) : "home"
    property var tmFiles: []
    property string tmStatus: ""
    property bool tmStatusOk: true
    property string tmConfig: ""
    property var tmListProc: null
    property var tmDirProc: null
    property int tmListToken: 0
    property int tmDirToken: 0
    property string tmRestoreFinal: ""
    function stopProc(job) {
        if (!job) return;
        try { job.running = false; } catch (e) {}
        try { job.destroy(); } catch (e2) {}
    }
    function openTimeMachine() {
        tmScreen = focusedScreen();
        timeMachineOpen = true;
        tmStatus = "";
        tmStatusOk = true;
        tmSelected = 0;
        tmSnapshots = [];
        tmFiles = [];
        tmListToken++;
        stopProc(tmListProc);
        var job = tmListComp.createObject(root, { runToken: tmListToken }) as Process;
        tmListProc = job;
        if (job) job.running = true;
    }
    function closeTimeMachine() {
        timeMachineOpen = false;
        tmListToken++;
        tmDirToken++;
        stopProc(tmListProc);
        stopProc(tmDirProc);
        tmListProc = null;
        tmDirProc = null;
    }
    onTimeMachineOpenChanged: if (!timeMachineOpen) tmKeep.restart()
    Timer { id: tmKeep; interval: 400 }
    function toggleTimeMachine() { if (timeMachineOpen) closeTimeMachine(); else openTimeMachine(); }
    function applyTmListing(token, text) {
        if (token !== root.tmListToken) return;
        var r = Eco.parseTimeMachineOutput(text, root.home);
        root.tmConfig = r.config;
        root.tmSubPath = r.subPath;
        root.tmSnapshots = r.snapshots;
        if (r.error !== "") {
            root.tmStatus = I18n.tr("Could not read snapshots. Check that Snapper is available and accessible.");
            root.tmStatusOk = false;
        }
        root.tmBrowseCurrent();
    }
    function startTmDir(full) {
        root.tmDirToken++;
        root.stopProc(root.tmDirProc);
        var job = tmDirComp.createObject(root, { runToken: root.tmDirToken, targetPath: full }) as Process;
        root.tmDirProc = job;
        if (job) job.running = true;
    }
    // Folder listings fetch one entry more than they show, so a cut list says so instead of looking complete.
    readonly property int tmMax: 60
    readonly property int fnCurMax: 120
    readonly property int fnParMax: 80
    property string tmNote: ""
    property string finderCurNote: ""
    property string finderParNote: ""
    function listingNote(text, count, max) {
        if (text.trim() === "!unreadable") return I18n.tr("This folder can't be read.");
        return count > max ? I18n.tr("More items are not shown.") : "";
    }
    component ListingNote: Column {
        property alias text: noteText.text
        width: ListView.view ? ListView.view.width : 0
        Text {
            id: noteText
            width: parent.width; visible: text !== ""
            padding: 8; wrapMode: Text.WordWrap
            textFormat: Text.PlainText; color: root.muted; font.pixelSize: 11
        }
    }
    function finishTmDir(token, path, text) {
        if (token !== root.tmDirToken) return;
        var items = DockLogic.parseFolderListing(text, path);
        root.tmFiles = items.slice(0, root.tmMax);
        root.tmNote = root.listingNote(text, items.length, root.tmMax);
    }
    function tmBrowseCurrent() {
        if (tmSnapshots.length === 0) { tmFiles = []; tmNote = ""; return; }
        var snap = tmSnapshots[Math.max(0, Math.min(tmSelected, tmSnapshots.length - 1))];
        if (!snap) return;
        var full = snap.path + (tmSubPath ? ("/" + tmSubPath) : "");
        startTmDir(full);
    }
    Process {
        id: tmRestoreProc
        property string destPath: ""
        property string finalPath: ""
        property bool exitedDone: false
        property bool streamDone: false
        property int exitCode: -1
        function maybeFinish() {
            if (!exitedDone || !streamDone) return;
            var shown = finalPath || root.tmRestoreFinal || destPath;
            if (exitCode === 0) {
                root.tmStatusOk = true;
                root.tmStatus = I18n.tr("Restored copy to ") + shown;
                Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("Time Machine"), I18n.tr("Restored to ") + shown]);
            } else {
                root.tmStatusOk = false;
                root.tmStatus = I18n.tr("Restore failed for ") + shown;
            }
        }
        stdout: StdioCollector {
            onStreamFinished: {
                root.tmRestoreFinal = text.trim();
                tmRestoreProc.finalPath = root.tmRestoreFinal;
                tmRestoreProc.streamDone = true;
                tmRestoreProc.maybeFinish();
            }
        }
        onExited: (code, status) => {
            tmRestoreProc.exitCode = code;
            tmRestoreProc.exitedDone = true;
            tmRestoreProc.maybeFinish();
        }
    }
    function tmRestoreFile(snapFilePath, fileName) {
        if (tmRestoreProc.running) return;
        var dest = root.home + "/Desktop/" + fileName + ".restored";
        tmRestoreProc.destPath = dest;
        tmRestoreProc.finalPath = "";
        tmRestoreProc.exitedDone = false;
        tmRestoreProc.streamDone = false;
        tmRestoreProc.exitCode = -1;
        root.tmRestoreFinal = "";
        root.tmStatusOk = true;
        // Unique, never overwriting target: cp -a sees a missing target, so a directory is not nested.
        tmRestoreProc.command = ["sh", "-c",
            "base=\"$2\"; dest=\"$base\"; n=1; while [ -e \"$dest\" ] || [ -L \"$dest\" ]; do dest=\"$base-$n\"; n=$((n+1)); done; " +
            "mkdir -p \"$(dirname \"$dest\")\" && cp -a -- \"$1\" \"$dest\" && printf '%s' \"$dest\"",
            "sh", snapFilePath, dest];
        tmRestoreProc.running = true;
    }
    Component {
        id: tmListComp
        Process {
            id: tmListJob
            property int runToken: 0
            command: ["sh", "-c",
                "home=\"${HOME%/}\"; " +
                "if command -v snapper >/dev/null 2>&1; then " +
                "  cfg=\"\"; " +
                "  for c in home root; do " +
                "    if snapper -c \"$c\" list >/dev/null 2>&1 || [ -f \"/etc/snapper/configs/$c\" ]; then cfg=\"$c\"; break; fi; " +
                "  done; " +
                "  if [ -z \"$cfg\" ]; then " +
                "    for f in /etc/snapper/configs/*; do [ -f \"$f\" ] || continue; " +
                "      sv=$(sed -n 's/^SUBVOLUME=\"//; s/\"$//p' \"$f\" 2>/dev/null | head -n1); [ -n \"$sv\" ] || continue; " +
                "      case \"$home/\" in \"$sv\"/*) cfg=$(basename \"$f\"); break;; esac; " +
                "    done; " +
                "  fi; " +
                "  [ -n \"$cfg\" ] || cfg=root; " +
                "  sv=\"\"; " +
                "  if [ -f \"/etc/snapper/configs/$cfg\" ]; then " +
                "    sv=$(sed -n 's/^SUBVOLUME=\"//; s/\"$//p' \"/etc/snapper/configs/$cfg\" 2>/dev/null | head -n1); " +
                "  fi; " +
                "  if [ -z \"$sv\" ]; then case \"$cfg\" in home) sv=/home;; *) sv=/;; esac; fi; " +
                "  out=$(snapper -c \"$cfg\" --csvout list 2>&1); rc=$?; " +
                "  if [ \"$rc\" -ne 0 ]; then printf 'TM_ERROR:%s\\n%s\\n' \"$cfg\" \"$out\"; " +
                "  else printf 'TM_CONFIG:%s\\nTM_SUBVOLUME:%s\\n%s\\n' \"$cfg\" \"$sv\" \"$out\"; fi; " +
                "else " +
                "  b=\"\"; for d in /run/timeshift/*/backup /run/timeshift/backup; do [ -d \"$d/timeshift-btrfs/snapshots\" ] && b=\"$d\" && break; done; " +
                "  if [ -n \"$b\" ]; then printf 'TM_TIMESHIFT:%s\\n' \"$b\"; ls -1r \"$b/timeshift-btrfs/snapshots\" 2>/dev/null; " +
                "  else echo 'TM_ERROR:No Snapper or Timeshift snapshots found.'; fi; " +
                "fi"]
            stdout: StdioCollector { onStreamFinished: root.applyTmListing(tmListJob.runToken, text) }
        }
    }
    Component {
        id: tmDirComp
        Process {
            id: tmDirJob
            property int runToken: 0
            property string targetPath: ""
            command: ["sh", "-c", "cd \"$1\" 2>/dev/null && [ -r . ] || { echo '!unreadable'; exit 0; }; find . -maxdepth 1 -mindepth 1 ! -name '.*' -printf '%T@\\t%Y\\t%f\\n' 2>/dev/null | sort -rn | head -n \"$2\"", "sh", targetPath, root.tmMax + 1]
            stdout: StdioCollector { onStreamFinished: root.finishTmDir(tmDirJob.runToken, tmDirJob.targetPath, text) }
        }
    }

    Loader {
        id: tmLoader
        active: root.timeMachineOpen || tmKeep.running
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            id: tmWin
            visible: root.timeMachineOpen && root.tmScreen !== null
            screen: root.tmScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "mactimemachine"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            Item {
                anchors.fill: parent; focus: true
                opacity: tmGlass.ready ? 1 : 0
                Keys.onEscapePressed: root.closeTimeMachine()
                Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.48); MouseArea { anchors.fill: parent; onClicked: root.closeTimeMachine() } }

                Item {
                    anchors.centerIn: parent
                    width: Math.min(parent.width - 60, 820)
                    height: Math.min(parent.height - 80, 560)
                    ScreenGlass { id: tmGlass; anchors.fill: parent; bar: root.bar; screen: tmWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.48 }
                    MouseArea { anchors.fill: parent }

                    Column {
                        anchors.fill: parent; anchors.margins: 16; spacing: 10
                        Item {
                            width: parent.width; height: 28
                            Text {
                                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Time Machine (Btrfs Snapshots)")
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Close"); color: root.accent; font.pixelSize: 12
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeTimeMachine() }
                            }
                        }
                        Row {
                            width: parent.width; height: parent.height - 64; spacing: 12
                            // Snapshot timeline sidebar
                            Rectangle {
                                width: 240; height: parent.height; radius: 12
                                color: root.darkMode ? Qt.rgba(0, 0, 0, 0.25) : Qt.rgba(0, 0, 0, 0.05)
                                clip: true
                                ListView {
                                    anchors.fill: parent; anchors.margins: 6
                                    model: root.tmSnapshots
                                    delegate: Rectangle {
                                        id: tmRow; required property var modelData; required property int index
                                        width: ListView.view.width; height: 42; radius: 8
                                        color: root.tmSelected === index ? root.accent : "transparent"
                                        Column {
                                            x: 8; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 16
                                            Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: "#" + tmRow.modelData.id + " · " + tmRow.modelData.desc; color: root.tmSelected === tmRow.index ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12; font.weight: Font.DemiBold }
                                            Text { width: parent.width; elide: Text.ElideRight; textFormat: Text.PlainText; text: tmRow.modelData.date; color: root.tmSelected === tmRow.index ? Qt.rgba(1, 1, 1, 0.85) : root.muted; font.pixelSize: 10 }
                                        }
                                        MouseArea { anchors.fill: parent; onClicked: { root.tmSelected = tmRow.index; root.tmBrowseCurrent(); } }
                                    }
                                }
                                Text {
                                    visible: root.tmSnapshots.length === 0
                                    anchors.centerIn: parent; width: parent.width - 24; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter
                                    textFormat: Text.PlainText
                                    text: root.tmStatus !== "" ? root.tmStatus : I18n.tr("No Snapper or Timeshift snapshots found.")
                                    maximumLineCount: 4; elide: Text.ElideRight
                                    color: root.muted; font.pixelSize: 12
                                }
                            }
                            // Files inside selected snapshot
                            Rectangle {
                                width: parent.width - 252; height: parent.height; radius: 12
                                color: root.darkMode ? Qt.rgba(0, 0, 0, 0.25) : Qt.rgba(0, 0, 0, 0.05)
                                clip: true
                                Column {
                                    anchors.fill: parent; anchors.margins: 8; spacing: 6
                                    Row {
                                        width: parent.width; spacing: 8
                                        Rectangle {
                                            height: 24; radius: 6; width: tmUp.implicitWidth + 14
                                            opacity: root.tmSnapshots.length > 0 ? 1 : 0.4
                                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                            Text { id: tmUp; anchors.centerIn: parent; textFormat: Text.PlainText; text: "\u2190 " + I18n.tr("Up"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 11 }
                                            MouseArea {
                                                anchors.fill: parent; enabled: root.tmSnapshots.length > 0; cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                                onClicked: {
                                                    var p = root.tmSubPath;
                                                    var ix = p.lastIndexOf("/");
                                                    root.tmSubPath = ix > 0 ? p.substring(0, ix) : "";
                                                    root.tmBrowseCurrent();
                                                }
                                            }
                                        }
                                        Text { anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: "/" + root.tmSubPath; color: root.muted; font.pixelSize: 12; elide: Text.ElideMiddle; width: parent.width - 70 }
                                    }
                                    ListView {
                                        width: parent.width; height: parent.height - 32; clip: true
                                        model: root.tmFiles
                                        footer: ListingNote { text: root.tmNote }
                                        delegate: Rectangle {
                                            id: tmf; required property var modelData
                                            width: ListView.view.width; height: 30; radius: 6
                                            color: tmfMa.containsMouse ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.24) : "transparent"
                                            Text {
                                                x: 8; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 150; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: (tmf.modelData.isDir ? "\ud83d\udcc1 " : "\ud83d\udcc4 ") + tmf.modelData.name
                                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12
                                            }
                                            Row {
                                                anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                                                Rectangle {
                                                    visible: !tmf.modelData.isDir
                                                    height: 22; radius: 5; width: tmPv.implicitWidth + 10; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                                    Text { id: tmPv; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Preview"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 10 }
                                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (root.hub && root.hub.quickLook) root.hub.quickLook.openPath(tmf.modelData.path); } }
                                                }
                                                Rectangle {
                                                    height: 22; radius: 5; width: tmRs.implicitWidth + 12; color: root.accent
                                                    Text { id: tmRs; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Restore"); color: "#FFFFFF"; font.pixelSize: 10 }
                                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.tmRestoreFile(tmf.modelData.path, tmf.modelData.name) }
                                                }
                                            }
                                            MouseArea {
                                                id: tmfMa; anchors.fill: parent; hoverEnabled: true; z: -1
                                                onClicked: {
                                                    if (tmf.modelData.isDir) {
                                                        root.tmSubPath = root.tmSubPath ? (root.tmSubPath + "/" + tmf.modelData.name) : tmf.modelData.name;
                                                        root.tmBrowseCurrent();
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        Text {
                            visible: root.tmStatus !== ""
                            width: parent.width; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                            textFormat: Text.PlainText; text: root.tmStatus
                            color: root.tmStatusOk ? "#30D158" : "#FF453A"; font.pixelSize: 12
                        }
                    }
                }
            }
        }
    }

    // ═════════════ 3. FINDER COMPANION (Miller Column View + Color Tags + Inspector) ═════════════
    property bool finderOpen: false
    property var finderScreen: null
    property string finderDir: home
    property string finderParentDir: Eco.parentDir(home)
    property var finderParentItems: []
    property var finderCurItems: []
    property var finderSelected: null
    property var finderTags: ({})
    property var finderTagDirs: ({})
    property string finderTagFilter: ""
    property bool finderParentVisible: false   // Miller column 1 is only laid out at >= 540 px
    property var fnCurProc: null
    property var fnParProc: null
    property int fnCurToken: 0
    property int fnParToken: 0
    function isKnownDir(path) {
        if (finderTagDirs && finderTagDirs[path] !== undefined) return !!finderTagDirs[path];
        for (var i = 0; i < finderCurItems.length; i++)
            if (finderCurItems[i] && finderCurItems[i].path === path) return !!finderCurItems[i].isDir;
        for (var j = 0; j < finderParentItems.length; j++)
            if (finderParentItems[j] && finderParentItems[j].path === path) return !!finderParentItems[j].isDir;
        return false;
    }
    function refreshFinderTagDirs() {
        if (finderTagFilter === "") return;
        var ps = Eco.taggedPaths(finderTags, finderTagFilter);
        if (ps.length === 0 || finderTagDirProc.running) return;
        finderTagDirProc.command = ["sh", "-c", "for p in \"$@\"; do if [ -d \"$p\" ]; then printf 'd\\t%s\\0' \"$p\"; else printf 'f\\t%s\\0' \"$p\"; fi; done", "sh"].concat(ps);
        finderTagDirProc.running = true;
    }
    onFinderTagFilterChanged: refreshFinderTagDirs()
    onFinderTagsChanged: if (finderTagFilter !== "") refreshFinderTagDirs()
    Process {
        id: finderTagDirProc
        stdout: StdioCollector {
            onStreamFinished: {
                var next = Object.assign({}, root.finderTagDirs);
                var entries = text.split("\u0000");
                for (var i = 0; i < entries.length; i++) {
                    var e = entries[i];
                    if (e.length < 3 || e.charAt(1) !== "\t") continue;
                    next[e.substring(2)] = (e.charAt(0) === "d");
                }
                root.finderTagDirs = next;
            }
        }
    }

    FileView {
        id: finderTagsStore
        path: root.home + "/.config/macshell/finder-tags.json"
        printErrors: false
        atomicWrites: true
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if (o && typeof o === "object" && !Array.isArray(o)) { root.finderTags = o; return; }
            } catch (e) { }
            // Damaged: the next tag click writes a new file, so keep a copy of what was in this one.
            if (text().trim() !== "") Quickshell.execDetached(["cp", "-f", "--", finderTagsStore.path, finderTagsStore.path + ".bak"]);
            root.finderTags = ({});
        }
    }
    function tagName(id) {
        for (var i = 0; i < Eco.FINDER_TAGS.length; i++) if (Eco.FINDER_TAGS[i].id === id) return I18n.tr(Eco.FINDER_TAGS[i].name);
        return id;
    }
    function saveFinderTags() {
        // FileView.setText with atomicWrites writes a unique temp file and renames it: no argv size limit and
        // rapid tag toggles never race each other.
        finderTagsStore.setText(JSON.stringify(finderTags, null, 2) + "\n");
    }
    function toggleFinderTag(path, tagId) {
        finderTags = Eco.toggleFileTag(finderTags, path, tagId);
        saveFinderTags();
    }
    function openFinder(dirPath) {
        finderScreen = focusedScreen();
        finderOpen = true;
        finderTagFilter = "";
        finderNavigate(dirPath || home);
    }
    // Like Spotlight and the Dock: programs from Downloads etc. are asked about first
    readonly property string openScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-path.sh")).replace(/^file:\/\//, ""))
    function openFile(path) { Quickshell.execDetached(["bash", openScript, path]); }
    function closeFinder() { finderOpen = false; }
    function toggleFinder(dirPath) { if (finderOpen) closeFinder(); else openFinder(dirPath); }
    function startFinderCur(path) {
        root.fnCurToken++;
        root.stopProc(root.fnCurProc);
        var job = fnCurComp.createObject(root, { runToken: root.fnCurToken, targetPath: path }) as Process;
        root.fnCurProc = job;
        if (job) job.running = true;
    }
    function startFinderPar(path) {
        root.fnParToken++;
        root.stopProc(root.fnParProc);
        var job = fnParComp.createObject(root, { runToken: root.fnParToken, targetPath: path }) as Process;
        root.fnParProc = job;
        if (job) job.running = true;
    }
    function finishFinderCur(token, path, text) {
        if (token !== root.fnCurToken) return;
        var items = DockLogic.parseFolderListing(text, path);
        root.finderCurItems = items.slice(0, root.fnCurMax);
        root.finderCurNote = root.listingNote(text, items.length, root.fnCurMax);
    }
    function finishFinderPar(token, path, text) {
        if (token !== root.fnParToken) return;
        var items = DockLogic.parseFolderListing(text, path);
        root.finderParentItems = items.slice(0, root.fnParMax);
        root.finderParNote = root.listingNote(text, items.length, root.fnParMax);
    }
    function finderRefreshParent() {
        // Only scan the parent folder when its Miller column is actually laid out. A narrow Finder window
        // hides column 1, so the old unconditional second `find` was pure work with no visible result.
        if (!finderParentVisible) return;
        startFinderPar(finderParentDir);
    }
    function finderNavigate(dirPath) {
        var clean = String(dirPath || home).replace(/\/+$/, "") || "/";
        finderDir = clean;
        finderParentDir = Eco.parentDir(clean);
        finderSelected = null;
        finderTagFilter = "";
        startFinderCur(finderDir);
        finderRefreshParent();
    }
    Component {
        id: fnCurComp
        Process {
            id: fnCurJob
            property int runToken: 0
            property string targetPath: ""
            // %Y (not %y) reports the type of a symlink target, so symlinked folders stay folders.
            command: ["sh", "-c", "cd \"$1\" 2>/dev/null && [ -r . ] || { echo '!unreadable'; exit 0; }; find . -maxdepth 1 -mindepth 1 ! -name '.*' -printf '%T@\\t%Y\\t%f\\n' 2>/dev/null | sort -t\"$(printf '\\t')\" -k2,2 -k3,3f | head -n \"$2\"", "sh", targetPath, root.fnCurMax + 1]
            stdout: StdioCollector { onStreamFinished: root.finishFinderCur(fnCurJob.runToken, fnCurJob.targetPath, text) }
        }
    }
    Component {
        id: fnParComp
        Process {
            id: fnParJob
            property int runToken: 0
            property string targetPath: ""
            command: ["sh", "-c", "cd \"$1\" 2>/dev/null && [ -r . ] || { echo '!unreadable'; exit 0; }; find . -maxdepth 1 -mindepth 1 ! -name '.*' -xtype d -printf '%T@\\t%Y\\t%f\\n' 2>/dev/null | sort -t\"$(printf '\\t')\" -k3,3f | head -n \"$2\"", "sh", targetPath, root.fnParMax + 1]
            stdout: StdioCollector { onStreamFinished: root.finishFinderPar(fnParJob.runToken, fnParJob.targetPath, text) }
        }
    }

    Loader {
        id: finderLoader
        active: root.finderOpen
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            id: fnWin
            visible: root.finderScreen !== null
            screen: root.finderScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macfinder"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            readonly property var shownCurItems: {
                if (root.finderTagFilter === "") return root.finderCurItems;
                var ps = Eco.taggedPaths(root.finderTags, root.finderTagFilter);
                return ps.map(function (p) {
                    var nm = p.substring(p.lastIndexOf("/") + 1) || p;
                    var isDir = root.isKnownDir(p);
                    return { name: nm, path: p, isDir: isDir, isImage: !isDir && Spotlight.fileKindFromPath(p, false) === "image" };
                });
            }

            Item {
                anchors.fill: parent; focus: true
                Keys.onEscapePressed: root.closeFinder()
                Keys.onSpacePressed: if (root.finderSelected && root.hub && root.hub.quickLook) root.hub.quickLook.togglePath(root.finderSelected.path)
                Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.34); MouseArea { anchors.fill: parent; onClicked: root.closeFinder() } }

                Rectangle {
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: -24
                    width: Math.min(parent.width - 60, 960)
                    height: Math.min(parent.height - 150, 560)
                    radius: 18
                    color: root.darkMode ? "#1A1A1E" : "#F5F5F7"
                    border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                    MouseArea { anchors.fill: parent }

                    Column {
                        anchors.fill: parent; anchors.margins: 14; spacing: 8
                        // Title bar
                        Item {
                            width: parent.width; height: 28
                            Rectangle {
                                x: 0; anchors.verticalCenter: parent.verticalCenter
                                width: 13; height: 13; radius: 6.5; color: "#FF5F57"
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeFinder() }
                            }
                            Text {
                                x: 24; anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Finder") + " \u2014 " + (root.finderTagFilter ? (I18n.tr("Tag: ") + root.tagName(root.finderTagFilter)) : root.finderDir)
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Rectangle {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                height: 24; radius: 6; width: fnExtT.implicitWidth + 14
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Text { id: fnExtT; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Open External"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 11 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { Quickshell.execDetached(["xdg-open", root.finderDir]); root.closeFinder(); } }
                            }
                        }

                        // Sidebar + 3-column Miller View (responsive proportional widths)
                        Row {
                            id: fnMillerRow
                            width: parent.width; height: parent.height - 38; spacing: 8
                            readonly property bool showParentCol: width >= 540
                            // Fetch the parent listing only while column 1 is visible, and refresh it when the window
                            // grows back wide enough to show the column again.
                            onShowParentColChanged: {
                                root.finderParentVisible = showParentCol;
                                if (showParentCol) root.finderRefreshParent();
                            }
                            Component.onCompleted: {
                                root.finderParentVisible = showParentCol;
                                if (showParentCol) root.finderRefreshParent();
                            }
                            readonly property int sideW: Math.min(156, Math.max(115, Math.floor(width * 0.22)))
                            readonly property int gaps: showParentCol ? 24 : 16
                            readonly property int remW: Math.max(180, width - sideW - gaps)
                            readonly property int col1W: showParentCol ? Math.floor(remW * 0.24) : 0
                            readonly property int col2W: showParentCol ? Math.floor(remW * 0.42) : Math.floor(remW * 0.56)
                            readonly property int col3W: Math.max(100, remW - col1W - col2W)

                            // Sidebar: Favorites + Finder Color Tags (scrollable & clipped)
                            Rectangle {
                                width: fnMillerRow.sideW; height: parent.height; radius: 12; clip: true
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.05) : Qt.rgba(0, 0, 0, 0.04)
                                Flickable {
                                    id: fnSideFlick
                                    anchors.fill: parent; anchors.margins: 8
                                    contentHeight: fnSideCol.implicitHeight; clip: true
                                    Column {
                                        id: fnSideCol
                                        width: parent.width; spacing: 1
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Favorites"); color: root.muted; font.pixelSize: 10; font.weight: Font.DemiBold }
                                    Repeater {
                                        model: [
                                            { label: I18n.tr("Home"), path: root.home },
                                            { label: I18n.tr("Desktop"), path: root.home + "/Desktop" },
                                            { label: I18n.tr("Documents"), path: root.home + "/Documents" },
                                            { label: I18n.tr("Downloads"), path: root.home + "/Downloads" },
                                            { label: I18n.tr("Pictures"), path: root.home + "/Pictures" }
                                        ]
                                        delegate: Rectangle {
                                            id: favR; required property var modelData
                                            width: parent.width; height: 22; radius: 6
                                            color: root.finderDir === modelData.path && root.finderTagFilter === "" ? root.accent : "transparent"
                                            Text { x: 8; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: favR.modelData.label; color: root.finderDir === favR.modelData.path && root.finderTagFilter === "" ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.finderNavigate(favR.modelData.path) }
                                        }
                                    }
                                    Item { width: 1; height: 4 }
                                    Text { textFormat: Text.PlainText; text: I18n.tr("Tags"); color: root.muted; font.pixelSize: 10; font.weight: Font.DemiBold }
                                    Repeater {
                                        model: Eco.FINDER_TAGS
                                        delegate: Rectangle {
                                            id: tagF; required property var modelData
                                            width: parent.width; height: 20; radius: 6
                                            color: root.finderTagFilter === modelData.id ? root.accent : "transparent"
                                            Row {
                                                x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 7
                                                Rectangle { width: 8; height: 8; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: tagF.modelData.color }
                                                Text { textFormat: Text.PlainText; text: I18n.tr(tagF.modelData.name); color: root.finderTagFilter === tagF.modelData.id ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 11 }
                                            }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { root.finderTagFilter = root.finderTagFilter === tagF.modelData.id ? "" : tagF.modelData.id; root.finderSelected = null; } }
                                        }
                                    }
                                }
                                }
                                Rectangle {
                                    visible: fnSideFlick.contentHeight > fnSideFlick.height + 1
                                    anchors.right: parent.right; anchors.rightMargin: 2
                                    y: 8 + fnSideFlick.visibleArea.yPosition * (fnSideFlick.height)
                                    width: 3; radius: 1.5
                                    height: Math.max(18, fnSideFlick.visibleArea.heightRatio * fnSideFlick.height)
                                    color: root.darkMode ? Qt.rgba(1, 1, 1, 0.25) : Qt.rgba(0, 0, 0, 0.22)
                                }
                            }

                            // Column 1: Parent directory
                            Rectangle {
                                visible: fnMillerRow.showParentCol
                                width: fnMillerRow.col1W; height: parent.height; radius: 12
                                color: root.darkMode ? Qt.rgba(0, 0, 0, 0.22) : Qt.rgba(0, 0, 0, 0.04)
                                clip: true
                                ListView {
                                    anchors.fill: parent; anchors.margins: 6
                                    model: root.finderParentItems
                                    footer: ListingNote { text: root.finderParNote }
                                    delegate: Rectangle {
                                        id: pColR; required property var modelData
                                        width: ListView.view.width; height: 26; radius: 6
                                        color: root.finderDir === modelData.path ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.32) : "transparent"
                                        Text { x: 8; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 14; elide: Text.ElideRight; textFormat: Text.PlainText; text: "\ud83d\udcc1 " + pColR.modelData.name; color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                                        MouseArea { anchors.fill: parent; onClicked: root.finderNavigate(pColR.modelData.path) }
                                    }
                                }
                            }

                            // Column 2: Current directory
                            Rectangle {
                                width: fnMillerRow.col2W; height: parent.height; radius: 12
                                color: root.darkMode ? Qt.rgba(0, 0, 0, 0.22) : Qt.rgba(0, 0, 0, 0.04)
                                clip: true
                                ListView {
                                    anchors.fill: parent; anchors.margins: 6
                                    model: shownCurItems
                                    footer: ListingNote { text: root.finderTagFilter === "" ? root.finderCurNote : "" }
                                    delegate: Rectangle {
                                        id: cColR; required property var modelData
                                        readonly property bool sel: root.finderSelected && root.finderSelected.path === modelData.path
                                        width: ListView.view.width; height: 28; radius: 6
                                        color: sel ? root.accent : "transparent"
                                        Row {
                                            x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6; width: parent.width - 16
                                            Text {
                                                width: parent.width - 36; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: (cColR.modelData.isDir ? "\ud83d\udcc1 " : "\ud83d\udcc4 ") + cColR.modelData.name
                                                color: cColR.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12
                                            }
                                            Row {
                                                spacing: 3; anchors.verticalCenter: parent.verticalCenter
                                                Repeater {
                                                    model: root.finderTags[cColR.modelData.path] || []
                                                    delegate: Rectangle {
                                                        required property string modelData
                                                        width: 7; height: 7; radius: 3.5
                                                        color: {
                                                            for (var ti = 0; ti < Eco.FINDER_TAGS.length; ti++)
                                                                if (Eco.FINDER_TAGS[ti].id === modelData) return Eco.FINDER_TAGS[ti].color;
                                                            return root.muted;
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            onClicked: root.finderSelected = cColR.modelData
                                            onDoubleClicked: {
                                                if (cColR.modelData.isDir) root.finderNavigate(cColR.modelData.path);
                                                else root.openFile(cColR.modelData.path);
                                            }
                                        }
                                    }
                                }
                            }

                            // Column 3: Inspector & Quick Actions
                            Rectangle {
                                width: fnMillerRow.col3W; height: parent.height; radius: 12; clip: true
                                color: root.darkMode ? Qt.rgba(0, 0, 0, 0.22) : Qt.rgba(0, 0, 0, 0.04)
                                Column {
                                    visible: root.finderSelected !== null
                                    anchors.fill: parent; anchors.margins: 12; spacing: 8
                                    Item {
                                        visible: !!(root.finderSelected && root.finderSelected.isImage)
                                        width: parent.width; height: 150
                                        Image {
                                            // Decoded at most 2x the 150 px box. Default fillMode on purpose: PreserveAspectFit
                                            // plus sourceSize would upscale small or thin images at decode; this only scales down
                                            // and the fit comes from the size below (same rect as PreserveAspectFit).
                                            readonly property real fit: implicitWidth > 0 && implicitHeight > 0 ? Math.min(parent.width / implicitWidth, parent.height / implicitHeight) : 0
                                            anchors.centerIn: parent
                                            width: implicitWidth * fit; height: implicitHeight * fit
                                            sourceSize.height: Math.ceil(150 * Math.max(2, fnWin.devicePixelRatio))
                                            source: (root.finderSelected && root.finderSelected.isImage) ? FileUrl.fromPath(root.finderSelected.path) : ""
                                            asynchronous: true; smooth: true
                                        }
                                    }
                                    Text {
                                        width: parent.width; wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        text: root.finderSelected ? root.finderSelected.name : ""
                                        color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 14; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        width: parent.width; elide: Text.ElideMiddle
                                        textFormat: Text.PlainText
                                        text: root.finderSelected ? root.finderSelected.path : ""
                                        color: root.muted; font.pixelSize: 10
                                    }
                                    // Tag picker
                                    Row {
                                        spacing: 6
                                        Repeater {
                                            model: Eco.FINDER_TAGS
                                            delegate: Rectangle {
                                                id: inspTag; required property var modelData
                                                readonly property bool hasTag: root.finderSelected && Array.isArray(root.finderTags[root.finderSelected.path]) && root.finderTags[root.finderSelected.path].indexOf(modelData.id) >= 0
                                                width: 16; height: 16; radius: 8
                                                color: modelData.color
                                                border.width: hasTag ? 2 : 0; border.color: "#FFFFFF"
                                                opacity: hasTag ? 1 : 0.45
                                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: if (root.finderSelected) root.toggleFinderTag(root.finderSelected.path, inspTag.modelData.id) }
                                            }
                                        }
                                    }
                                    Rectangle { width: parent.width; height: 1; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10) }
                                    // Quick Actions
                                    Repeater {
                                        model: [
                                            { id: "open", label: I18n.tr("Open") },
                                            { id: "ql", label: I18n.tr("Quick Look") },
                                            { id: "markup", label: I18n.tr("Markup (Images)") },
                                            { id: "share", label: I18n.tr("Share via AirDrop") },
                                            { id: "copy", label: I18n.tr("Copy Path") }
                                        ]
                                        delegate: Rectangle {
                                            id: qaBtn; required property var modelData
                                            visible: modelData.id !== "markup" || !!(root.finderSelected && root.finderSelected.isImage)
                                            width: parent.width; height: 28; radius: 7
                                            color: qaMa.containsMouse ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06))
                                            Text { anchors.centerIn: parent; textFormat: Text.PlainText; text: qaBtn.modelData.label; color: qaMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                            MouseArea {
                                                id: qaMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    var s = root.finderSelected; if (!s) return;
                                                    var aid = qaBtn.modelData.id;
                                                    if (aid === "open") { if (s.isDir) root.finderNavigate(s.path); else root.openFile(s.path); }
                                                    else if (aid === "ql" && root.hub && root.hub.quickLook) root.hub.quickLook.openPath(s.path);
                                                    else if (aid === "markup" && root.hub && root.hub.capture) { root.closeFinder(); root.hub.capture.openMarkup(s.path); }
                                                    else if (aid === "share") root.shareFile(s.path);
                                                    else if (aid === "copy") Quickshell.execDetached(["wl-copy", "--", s.path]);
                                                }
                                            }
                                        }
                                    }
                                }
                                Text {
                                    visible: root.finderSelected === null
                                    anchors.centerIn: parent
                                    width: parent.width - 16
                                    horizontalAlignment: Text.AlignHCenter
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Select a file to inspect")
                                    color: root.muted; font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
