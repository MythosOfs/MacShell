// SystemDialogs — macOS Force Quit Applications (Cmd+Opt+Esc) & Native Liquid Glass Activity Monitor.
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

    // ── Force Quit dialog state ──
    property bool forceQuitOpen: false
    property int fqSelected: 0
    property bool fqConfirmArmed: false
    property string fqArmedKey: ""
    property int fqArmedPid: 0
    property string fqArmedName: ""
    function clearFqArm() { fqConfirmArmed = false; fqArmedKey = ""; fqArmedPid = 0; fqArmedName = ""; }
    function openForceQuit() { forceQuitOpen = true; fqSelected = 0; clearFqArm(); }
    // the dialog's window outlives a close by a moment: its screen capture (ScreenGlass) may still have a frame in flight
    onForceQuitOpenChanged: if (!forceQuitOpen) fqKeep.restart()
    Timer { id: fqKeep; interval: 400 }
    function closeForceQuit() { forceQuitOpen = false; clearFqArm(); }
    function toggleForceQuit() { if (forceQuitOpen) closeForceQuit(); else openForceQuit(); }
    // keyboard: Up/Down move the selection, Tab does the same (the list has no other focus targets), Return arms then kills
    function fqMove(delta, apps) {
        apps = apps || [];
        if (apps.length === 0) return;
        fqSelected = (Math.max(0, Math.min(fqSelected, apps.length - 1)) + delta + apps.length) % apps.length;
        clearFqArm();
    }
    function fqForceQuit(apps) {
        apps = apps || [];
        if (apps.length === 0) return;
        if (!fqConfirmArmed) {
            var idx = Math.max(0, Math.min(fqSelected, apps.length - 1));
            var t0 = apps[idx];
            if (!t0) return;
            fqArmedKey = t0.key;
            fqArmedPid = t0.pid;
            fqArmedName = t0.name;
            fqConfirmArmed = true;
            return;
        }
        // Verify the exact armed app is still present before sending SIGKILL
        var match = null;
        for (var ri = 0; ri < apps.length; ri++) {
            if (apps[ri].key === fqArmedKey && apps[ri].pid === fqArmedPid) {
                match = apps[ri]; break;
            }
        }
        if (!match) { clearFqArm(); return; }
        var sendKill = function () {
            if (match.pid > 0) Quickshell.execDetached(["kill", "-9", String(match.pid)]);
            else Quickshell.execDetached(["pkill", "-9", "-x", match.name]);
        };
        clearFqArm();
        closeForceQuit();
        // Pause every glass / preview capture first (hold now, kill after 150 ms) so no capture frame is in flight when the
        // target toplevel vanishes (Force Quit Crash, Item 543).
        if (root.hub && root.hub.closeQuietly) root.hub.closeQuietly(sendKill); else sendKill();
    }

    // ── Native Activity Monitor state ──
    property bool activityOpen: false
    property string actTab: "cpu"       // "cpu" | "memory" | "disk" | "network"
    property string actFilter: ""
    property var procList: []           // [{ pid, name, cpu, mem, rssMb }]
    property int actSelectedPid: -1
    property int liveCpuPct: 0
    property int liveRamPct: 0
    property int liveDiskPct: 0
    property string liveNetSpeed: "\u2014"
    readonly property string sysmonScript: decodeURIComponent(String(Qt.resolvedUrl("sysmon_reader.py")).replace(/^file:\/\//, ""))
    function openActivity() { activityOpen = true; refreshProcs(); }
    onActivityOpenChanged: if (!activityOpen) actKeep.restart()
    Timer { id: actKeep; interval: 400 }
    function closeActivity() { activityOpen = false; }
    function toggleActivity() { if (activityOpen) closeActivity(); else openActivity(); }
    readonly property var actTabs: ["cpu", "memory", "disk", "network"]
    // the same filter the Activity Monitor list uses, shared by mouse and keyboard selection
    function actVisible() {
        var q = actFilter.trim().toLowerCase();
        if (!q) return procList;
        return procList.filter(function (p) {
            return String(p.name).toLowerCase().indexOf(q) >= 0 || String(p.pid).indexOf(q) >= 0;
        });
    }
    function actMove(delta) {
        var l = actVisible();
        if (l.length === 0) return;
        var idx = -1;
        for (var i = 0; i < l.length; i++) if (l[i].pid === actSelectedPid) { idx = i; break; }
        idx = idx < 0 ? (delta > 0 ? 0 : l.length - 1) : (idx + delta + l.length) % l.length;
        actSelectedPid = l[idx].pid;
    }
    property int actArmedPid: 0
    property string actArmedName: ""
    onActSelectedPidChanged: if (actSelectedPid !== actArmedPid) { actArmedPid = 0; actArmedName = ""; }
    onActFilterChanged: actSelectedPid = -1
    function removeProc(pid) { procList = procList.filter(function (p) { return p.pid !== pid; }); }
    function actProcFor(pid) {
        for (var i = 0; i < procList.length; i++) if (procList[i].pid === pid) return procList[i];
        return null;
    }
    function actKill(sig) {
        if (actSelectedPid <= 0) return;
        var p = actProcFor(actSelectedPid);
        if (!p) { actSelectedPid = -1; return; }
        Quickshell.execDetached(["kill", sig, String(p.pid)]);
        removeProc(p.pid);
        actSelectedPid = -1;
    }
    function actForceQuit() {
        if (actSelectedPid <= 0) return;
        var p = actProcFor(actSelectedPid);
        if (!p) { actSelectedPid = -1; return; }
        if (actArmedPid !== p.pid || actArmedName !== p.name) { actArmedPid = p.pid; actArmedName = p.name; return; }
        var sendKill = function () { Quickshell.execDetached(["kill", "-9", String(p.pid)]); };
        actArmedPid = 0; actArmedName = "";
        removeProc(p.pid);
        actSelectedPid = -1;
        // Same capture pause as the Force Quit dialog (Item 543).
        if (root.hub && root.hub.closeQuietly) root.hub.closeQuietly(sendKill); else sendKill();
    }
    function actCycleTab(dir) {
        var i = actTabs.indexOf(actTab);
        actTab = actTabs[(i + dir + actTabs.length) % actTabs.length];
    }

    // One long-lived sampler while the Activity Monitor is open: --stream prints a snapshot line
    // every 2 s, so no new python3 process is spawned per update.
    Process {
        id: sumPoll
        command: ["python3", "-S", "-I", "-B", root.sysmonScript, "--stream", "2"]
        running: root.activityOpen
        stdout: SplitParser {
            onRead: data => {
                var s = String(data || "").trim();
                if (!s) return;
                try {
                    var o = JSON.parse(s);
                    if (o.cpu !== undefined) root.liveCpuPct = Math.round(o.cpu);
                    if (o.ram !== undefined) root.liveRamPct = Math.round(o.ram);
                    else if (o.ram_pct !== undefined) root.liveRamPct = Math.round(o.ram_pct);
                    if (o.disk !== undefined) root.liveDiskPct = Math.round(o.disk);
                    else if (o.disk_pct !== undefined) root.liveDiskPct = Math.round(o.disk_pct);
                    if (o.net || o.net_speed) root.liveNetSpeed = String(o.net || o.net_speed);
                } catch (e) {}
            }
        }
    }
    function refreshProcs() {
        if (!procPoll.running) procPoll.running = true;
    }
    Process {
        id: procPoll
        command: ["sh", "-c",
            root.actTab === "memory"
            ? "ps -eo pid=,pcpu=,pmem=,rss=,comm= --sort=-rss | head -n 45"
            : (root.actTab === "disk"
               ? "ps -eo pid=,pcpu=,pmem=,rss=,comm= --sort=-rss | head -n 45"
               : "ps -eo pid=,pcpu=,pmem=,rss=,comm= --sort=-pcpu | head -n 45")]
        stdout: StdioCollector {
            onStreamFinished: {
                var out = [], lines = text.trim().split("\n");
                for (var i = 0; i < lines.length; i++) {
                    // comm comes last: names may contain spaces ("Web Content", "Isolated Web Co")
                    var m = /^\s*(\d+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+(.+)$/.exec(lines[i]);
                    if (!m) continue;
                    out.push({
                        pid: parseInt(m[1], 10),
                        name: m[5],
                        cpu: parseFloat(m[2]) || 0,
                        mem: parseFloat(m[3]) || 0,
                        rssMb: Math.round((parseInt(m[4], 10) || 0) / 1024)
                    });
                }
                root.procList = out;
            }
        }
    }
    Timer {
        interval: 2000; repeat: true
        running: root.activityOpen
        onTriggered: root.refreshProcs()
    }
    onActTabChanged: { actSelectedPid = -1; if (activityOpen) refreshProcs(); }

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }

    // ═════════════ FORCE QUIT APPLICATIONS (Cmd+Opt+Esc) ═════════════
    Loader {
        id: fqLoader
        active: root.forceQuitOpen || fqKeep.running
        sourceComponent: PanelWindow {
            id: fqWin
            visible: root.forceQuitOpen
            screen: root.focusedScreen()
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macforcequit"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            readonly property var runningApps: {
                var ts = Hyprland.toplevels.values, byApp = {}, out = [];
                for (var i = 0; i < ts.length; i++) {
                    var o = ts[i].lastIpcObject || {};
                    var cls = String(o["class"] || (ts[i].wayland ? ts[i].wayland.appId : "") || "");
                    if (!cls || cls === "org.quickshell") continue;
                    var key = cls.toLowerCase();
                    if (!byApp[key]) {
                        var rec = { key: key, name: cls, pid: Number(o.pid) || 0, count: 1 };
                        byApp[key] = rec;
                        out.push(rec);
                    } else {
                        byApp[key].count++;
                    }
                }
                return out;
            }

            Item {
                anchors.fill: parent
                focus: true
                opacity: fqGlass.ready ? 1 : 0
                Keys.onEscapePressed: root.closeForceQuit()
                Keys.onUpPressed: root.fqMove(-1, runningApps)
                Keys.onDownPressed: root.fqMove(1, runningApps)
                Keys.onTabPressed: root.fqMove(1, runningApps)
                Keys.onBacktabPressed: root.fqMove(-1, runningApps)
                Keys.onReturnPressed: root.fqForceQuit(runningApps)
                Keys.onEnterPressed: root.fqForceQuit(runningApps)

                Rectangle {
                    anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.28)
                    MouseArea { anchors.fill: parent; onClicked: root.closeForceQuit() }
                }

                Item {
                    anchors.centerIn: parent
                    width: 360; height: 380
                    ScreenGlass { id: fqGlass; anchors.fill: parent; bar: root.bar; screen: fqWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.28
                        veil: root.darkMode ? 1.4 : 0 }   // denser dark layer: secondary text stays >= 4.5:1 over a bright wallpaper
                    MouseArea { anchors.fill: parent }

                    Column {
                        anchors.fill: parent; anchors.margins: 16; spacing: 10
                        Text {
                            text: I18n.tr("Force Quit Applications")
                            color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                            font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                        }
                        Text {
                            width: parent.width; wrapMode: Text.WordWrap
                            text: I18n.tr("If an app doesn't respond, select its name and click Force Quit.")
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.78) : Qt.rgba(0, 0, 0, 0.70)
                            font.pixelSize: 12
                        }
                        Rectangle {
                            width: parent.width; height: 224; radius: 10
                            color: root.darkMode ? Qt.rgba(0, 0, 0, 0.25) : Qt.rgba(0, 0, 0, 0.05)
                            border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.08)
                            clip: true
                            ListView {
                                anchors.fill: parent; anchors.margins: 6
                                model: runningApps
                                delegate: Rectangle {
                                    id: fqRow; required property var modelData; required property int index
                                    width: ListView.view.width; height: 34; radius: 8
                                    color: root.fqSelected === index ? root.accent : "transparent"
                                    Text {
                                        x: 10; anchors.verticalCenter: parent.verticalCenter
                                        text: fqRow.modelData.name + (fqRow.modelData.count > 1 ? (" (" + fqRow.modelData.count + ")") : "")
                                        color: root.fqSelected === fqRow.index ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                        font.family: Fonts.forWeight(Font.Medium, root.fam); font.pixelSize: 13
                                    }
                                    MouseArea { anchors.fill: parent; onClicked: { root.fqSelected = fqRow.index; root.clearFqArm(); } }
                                }
                            }
                            Text {
                                visible: runningApps.length === 0
                                anchors.centerIn: parent
                                text: I18n.tr("No open applications")
                                color: "#8E8E93"; font.pixelSize: 12
                            }
                        }
                        Item {
                            width: parent.width; height: 32
                            Rectangle {
                                anchors.left: parent.left; height: 30; radius: 8; width: fqCan.implicitWidth + 20
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Text { id: fqCan; anchors.centerIn: parent; text: I18n.tr("Close"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeForceQuit() }
                            }
                            Rectangle {
                                anchors.right: parent.right; height: 30; radius: 8; width: fqKill.implicitWidth + 24
                                color: runningApps.length > 0 ? (root.fqConfirmArmed ? "#D70015" : "#FF453A") : (root.darkMode ? Qt.rgba(1, 1, 1, 0.15) : Qt.rgba(0, 0, 0, 0.06))
                                Text { id: fqKill; anchors.centerIn: parent; text: root.fqConfirmArmed ? (I18n.tr("Confirm: ") + root.fqArmedName) : I18n.tr("Force Quit")
                                    // disabled in light mode: white on the pale fill was invisible
                                    color: runningApps.length > 0 || root.darkMode ? "#FFFFFF" : Qt.rgba(0, 0, 0, 0.35); font.pixelSize: 12; font.weight: Font.DemiBold }
                                MouseArea {
                                    anchors.fill: parent; enabled: runningApps.length > 0; cursorShape: Qt.PointingHandCursor
                                    onClicked: root.fqForceQuit(runningApps)
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ═════════════ NATIVE LIQUID GLASS ACTIVITY MONITOR ═════════════
    Loader {
        id: actLoader
        active: root.activityOpen || actKeep.running
        sourceComponent: PanelWindow {
            id: actWin
            visible: root.activityOpen
            screen: root.focusedScreen()
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macactivity"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            readonly property var filteredProcs: root.actVisible()

            Item {
                anchors.fill: parent
                focus: true
                opacity: actGlass.ready ? 1 : 0
                Keys.onEscapePressed: root.closeActivity()
                Keys.onUpPressed: root.actMove(-1)
                Keys.onDownPressed: root.actMove(1)
                Keys.onTabPressed: root.actCycleTab(1)
                Keys.onBacktabPressed: root.actCycleTab(-1)
                Keys.onReturnPressed: root.actKill("-TERM")
                Keys.onEnterPressed: root.actKill("-TERM")

                Rectangle {
                    anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.30)
                    MouseArea { anchors.fill: parent; onClicked: root.closeActivity() }
                }

                Item {
                    anchors.centerIn: parent
                    width: Math.min(parent.width - 60, 740)
                    height: Math.min(parent.height - 80, 540)
                    ScreenGlass { id: actGlass; anchors.fill: parent; bar: root.bar; screen: actWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.30
                        veil: root.darkMode ? 1.4 : 0 }
                    MouseArea { anchors.fill: parent }

                    Column {
                        anchors.fill: parent; anchors.margins: 16; spacing: 10
                        // Header row 1: close, title, search filter (never overlaps tabs on narrow screens)
                        Item {
                            width: parent.width; height: 28
                            Rectangle {
                                x: 0; anchors.verticalCenter: parent.verticalCenter
                                width: 13; height: 13; radius: 6.5; color: "#FF5F57"
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeActivity() }
                            }
                            Text {
                                x: 24; anchors.verticalCenter: parent.verticalCenter
                                width: parent.width - 190; elide: Text.ElideRight
                                text: I18n.tr("Activity Monitor")
                                color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                                font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Rectangle {
                                anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                width: 150; height: 26; radius: 7
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.06)
                                border.width: 1; border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.10)
                                TextInput {
                                    anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                    verticalAlignment: TextInput.AlignVCenter; clip: true
                                    color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12
                                    text: root.actFilter; onTextEdited: root.actFilter = text
                                    focus: root.activityOpen
                                    Keys.onEscapePressed: root.closeActivity()
                                    Keys.onUpPressed: { root.actMove(-1); event.accepted = true; }
                                    Keys.onDownPressed: { root.actMove(1); event.accepted = true; }
                                    Keys.onTabPressed: { root.actCycleTab(1); event.accepted = true; }
                                    Keys.onBacktabPressed: { root.actCycleTab(-1); event.accepted = true; }
                                    Keys.onReturnPressed: { root.actKill("-TERM"); event.accepted = true; }
                                    Keys.onEnterPressed: { root.actKill("-TERM"); event.accepted = true; }
                                }
                                Text {
                                    visible: root.actFilter === ""
                                    x: 8; anchors.verticalCenter: parent.verticalCenter
                                    text: I18n.tr("Filter\u2026"); color: root.darkMode ? Qt.rgba(1, 1, 1, 0.4) : Qt.rgba(0, 0, 0, 0.4); font.pixelSize: 12
                                }
                            }
                        }
                        // Header row 2: segmented tabs
                        Row {
                            anchors.horizontalCenter: parent.horizontalCenter; spacing: 6
                            Repeater {
                                model: [
                                    { id: "cpu", label: "CPU" },
                                    { id: "memory", label: I18n.tr("Memory") },
                                    { id: "disk", label: I18n.tr("Disk") },
                                    { id: "network", label: I18n.tr("Network") }
                                ]
                                delegate: Rectangle {
                                    id: aTab; required property var modelData
                                    height: 26; radius: 8; width: aTabTxt.implicitWidth + 18
                                    color: root.actTab === aTab.modelData.id ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06))
                                    Text { id: aTabTxt; anchors.centerIn: parent; text: aTab.modelData.label; color: root.actTab === aTab.modelData.id ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.actTab = aTab.modelData.id }
                                }
                            }
                        }

                        // Summary stats bar
                        Row {
                            width: parent.width; spacing: 10
                            Repeater {
                                model: [
                                    { label: "CPU", val: root.liveCpuPct + "%" },
                                    { label: "RAM", val: root.liveRamPct + "%" },
                                    { label: "Disk", val: root.liveDiskPct + "%" },
                                    { label: "Net", val: root.liveNetSpeed }
                                ]
                                delegate: Rectangle {
                                    required property var modelData
                                    width: Math.floor((parent.width - 30) / 4); height: 48; radius: 10
                                    color: root.darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04)
                                    Column {
                                        anchors.centerIn: parent; spacing: 1
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.label; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 10 }
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.val; color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 14; font.weight: Font.DemiBold }
                                    }
                                }
                            }
                        }

                        // Table header
                        Row {
                            width: parent.width; height: 20
                            Text { width: parent.width - 240; text: I18n.tr("Process Name"); color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 70; text: "PID"; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 75; text: "% CPU"; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 95; text: I18n.tr("Memory"); color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                        }

                        // Process list
                        Rectangle {
                            width: parent.width; height: Math.max(120, parent.height - 210); radius: 10
                            color: root.darkMode ? Qt.rgba(0, 0, 0, 0.24) : Qt.rgba(0, 0, 0, 0.04)
                            clip: true
                            ListView {
                                anchors.fill: parent; anchors.margins: 4
                                model: filteredProcs
                                delegate: Rectangle {
                                    id: prRow; required property var modelData
                                    readonly property bool sel: root.actSelectedPid === modelData.pid
                                    width: ListView.view.width; height: 26; radius: 6
                                    color: sel ? root.accent : "transparent"
                                    Row {
                                        anchors.fill: parent; anchors.leftMargin: 6
                                        Text { width: parent.width - 240; anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight; text: prRow.modelData.name; color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                        Text { width: 70; anchors.verticalCenter: parent.verticalCenter; text: String(prRow.modelData.pid); color: prRow.sel ? "#FFFFFF" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.65) : Qt.rgba(0, 0, 0, 0.65)); font.pixelSize: 12 }
                                        Text { width: 75; anchors.verticalCenter: parent.verticalCenter; text: prRow.modelData.cpu.toFixed(1) + "%"; color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                        Text { width: 95; anchors.verticalCenter: parent.verticalCenter; text: prRow.modelData.rssMb + " MB"; color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                    }
                                    MouseArea { anchors.fill: parent; onClicked: root.actSelectedPid = prRow.modelData.pid }
                                }
                            }
                        }

                        // Bottom action bar
                        Item {
                            width: parent.width; height: 30
                            Text {
                                anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                text: filteredProcs.length + " " + I18n.tr("processes shown")
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 12
                            }
                            Row {
                                anchors.right: parent.right; spacing: 8
                                Rectangle {
                                    height: 28; radius: 8; width: actTerm.implicitWidth + 18
                                    color: root.actSelectedPid > 0 ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.08)) : Qt.rgba(1, 1, 1, 0.06)
                                    Text { id: actTerm; anchors.centerIn: parent; text: I18n.tr("Quit"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                                    MouseArea {
                                        anchors.fill: parent; enabled: root.actSelectedPid > 0; cursorShape: Qt.PointingHandCursor
                                        onClicked: root.actKill("-TERM")
                                    }
                                }
                                Rectangle {
                                    height: 28; radius: 8; width: actForce.implicitWidth + 18
                                    color: root.actSelectedPid > 0 ? "#FF453A" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.06))
                                    Text { id: actForce; anchors.centerIn: parent; text: root.actArmedPid > 0 ? (I18n.tr("Confirm: ") + root.actArmedName) : I18n.tr("Force Quit"); color: root.actSelectedPid > 0 || root.darkMode ? "#FFFFFF" : Qt.rgba(0, 0, 0, 0.35); font.pixelSize: 12; font.weight: Font.DemiBold }
                                    MouseArea {
                                        anchors.fill: parent; enabled: root.actSelectedPid > 0; cursorShape: Qt.PointingHandCursor
                                        onClicked: root.actForceQuit()
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
