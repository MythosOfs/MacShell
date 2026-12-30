// SystemDialogs — macOS Force Quit Applications (Cmd+Opt+Esc) & Native Liquid Glass Activity Monitor.
import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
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
        };
        clearFqArm();
        closeForceQuit();
        // Pause every glass / preview capture first (hold now, kill after 150 ms) so no capture frame is in flight when the
        // target toplevel vanishes (Force Quit Crash).
        if (root.hub && root.hub.closeQuietly) root.hub.closeQuietly(sendKill); else sendKill();
    }

    // ── Native Activity Monitor state ──
    property bool activityOpen: false
    property string actTab: "cpu"       // "cpu" | "memory" | "disk"
    property string actFilter: ""
    property var procList: []           // [{ pid, name, cpu, mem, rssMb, ioKbs }]
    property int actSelectedPid: -1
    property string actError: ""
    property int liveCpuPct: 0
    property int liveRamPct: 0
    property int liveDiskPct: 0
    property string liveNetSpeed: "\u2014"
    readonly property string sysmonScript: decodeURIComponent(String(Qt.resolvedUrl("sysmon_reader.py")).replace(/^file:\/\//, ""))
    function openActivity() { activityOpen = true; actError = ""; }
    onActivityOpenChanged: if (!activityOpen) { actKeep.restart(); actError = ""; }
    Timer { id: actKeep; interval: 400 }
    function closeActivity() { activityOpen = false; }
    function toggleActivity() { if (activityOpen) closeActivity(); else openActivity(); }
    readonly property var actTabs: ["cpu", "memory", "disk"]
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
    property int killTargetPid: 0
    Process {
        id: actKillProc
        running: false
        onExited: code => {
            var pid = root.killTargetPid;
            root.killTargetPid = 0;
            if (code === 0) {
                root.actError = "";
                root.removeProc(pid);
                if (root.actSelectedPid === pid) root.actSelectedPid = -1;
            } else {
                root.actError = I18n.tr("Could not stop process") + " (PID " + pid + ")";
            }
        }
    }
    function actKill(sig) {
        if (actSelectedPid <= 0 || actKillProc.running) return;
        var p = actProcFor(actSelectedPid);
        if (!p) { actSelectedPid = -1; return; }
        actError = "";
        killTargetPid = p.pid;
        actKillProc.command = ["kill", sig, String(p.pid)];
        actKillProc.running = true;
    }
    function actForceQuit() {
        if (actSelectedPid <= 0 || actKillProc.running) return;
        var p = actProcFor(actSelectedPid);
        if (!p) { actSelectedPid = -1; return; }
        if (actArmedPid !== p.pid || actArmedName !== p.name) { actArmedPid = p.pid; actArmedName = p.name; return; }
        var pid = p.pid;
        var sendKill = function () {
            root.actError = "";
            root.killTargetPid = pid;
            actKillProc.command = ["kill", "-9", String(pid)];
            actKillProc.running = true;
        };
        actArmedPid = 0; actArmedName = "";
        // Same capture pause as the Force Quit dialog.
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
                    if (o.net || o.net_speed) root.liveNetSpeed = Units.decimals(o.net || o.net_speed, Qt.locale().decimalPoint);
                } catch (e) {}
            }
        }
    }
    readonly property bool actVisibleNow: root.activityOpen && actLoader.status === Loader.Ready && !!actLoader.item && (actLoader.item as PanelWindow).visible
    // One long-lived sampler: every 2 s it prints a block (ended by an empty line) with live % CPU (not lifetime ps pcpu) and the
    // real disk I/O rate (KB/s, disk tab only) since the previous /proc snapshot. The first block, and the first after a tab name
    // arrives on stdin, compares two snapshots 250 ms apart. End of stdin ends it.
    readonly property string procSamplerCode:
        "import os,select,sys,time\n" +
        "mode=sys.argv[1] if len(sys.argv)>1 else 'cpu'\n" +
        "pg=os.sysconf('SC_PAGE_SIZE')\n" +
        "ncpu=os.cpu_count() or 1\n" +
        "def total_cpu():\n" +
        "  try:\n" +
        "    with open('/proc/stat') as f: p=f.readline().split()\n" +
        "    return sum(int(x) for x in p[1:8])\n" +
        "  except Exception: return 0\n" +
        "def mem_total_kb():\n" +
        "  try:\n" +
        "    with open('/proc/meminfo') as f:\n" +
        "      for l in f:\n" +
        "        if l.startswith('MemTotal:'): return int(l.split()[1])\n" +
        "  except Exception: pass\n" +
        "  return 1\n" +
        "def snap():\n" +
        "  res={}\n" +
        "  for n in os.listdir('/proc'):\n" +
        "    if not n.isdigit(): continue\n" +
        "    try:\n" +
        "      with open('/proc/'+n+'/stat') as f: s=f.read()\n" +
        "      i=s.rfind(')')\n" +
        "      if i<0: continue\n" +
        "      name=s[s.find('(')+1:i]\n" +
        "      flds=s[i+2:].split()\n" +
        "      cpu=int(flds[11])+int(flds[12])\n" +
        "      rss=int(flds[21])*pg\n" +
        "      io=0\n" +
        "      if mode=='disk':\n" +
        "        try:\n" +
        "          with open('/proc/'+n+'/io') as f:\n" +
        "            for l in f:\n" +
        "              if l.startswith(('rchar:','wchar:')): io+=int(l.split()[1])\n" +
        "        except Exception: pass\n" +
        "      res[int(n)]=(name,cpu,rss,io)\n" +
        "    except Exception: pass\n" +
        "  return res\n" +
        "mkb=mem_total_kb()\n" +
        "def report(a,b):\n" +
        "  w1,t1,s1=a; w2,t2,s2=b\n" +
        "  dt=max(0.001,w2-w1); dtot=max(1,t2-t1)\n" +
        "  out=[]\n" +
        "  for pid,(name,c2,rss,io2) in s2.items():\n" +
        "    old=s1.get(pid)\n" +
        "    c1=old[1] if old else c2; io1=old[3] if old else io2\n" +
        "    pct=max(0.0,min(100.0*ncpu,((c2-c1)/dtot)*100.0*ncpu))\n" +
        "    rss_mb=round(rss/1048576.0)\n" +
        "    mem_pct=(rss/1024.0)/mkb*100.0\n" +
        "    io_kbs=max(0.0,(io2-io1)/(1024.0*dt))\n" +
        "    out.append({'pid':pid,'name':name,'cpu':round(pct,1),'mem':round(mem_pct,1),'rssMb':rss_mb,'ioKbs':round(io_kbs,1)})\n" +
        "  key=('rssMb' if mode=='memory' else ('ioKbs' if mode=='disk' else 'cpu'))\n" +
        "  out.sort(key=lambda r:(r[key],r['rssMb'],r['cpu']),reverse=True)\n" +
        "  for r in out[:45]:\n" +
        "    print(f\"{r['pid']:5d} {r['cpu']:5.1f} {r['mem']:4.1f} {r['rssMb']*1024:6d} {r['name']}\\t{r['ioKbs']:.1f}\")\n" +
        "  print(flush=True)\n" +
        "def take(): return time.monotonic(),total_cpu(),snap()\n" +
        "prev=None\n" +
        "while True:\n" +
        "  if prev is None: prev=take(); time.sleep(0.25)\n" +
        "  cur=take(); report(prev,cur); prev=cur\n" +
        "  if select.select([0],[],[],2)[0]:\n" +
        "    line=os.read(0,4096).decode().split()\n" +
        "    if not line: break\n" +
        "    mode=line[-1]; prev=None\n"
    Process {
        id: procPoll
        command: ["python3", "-S", "-I", "-B", "-c", root.procSamplerCode, root.actTab]
        stdinEnabled: true
        stdout: SplitParser {
            splitMarker: "\n\n"
            onRead: data => {
                var out = [], lines = data.split("\n");
                for (var i = 0; i < lines.length; i++) {
                    // name comes last (before optional \tioKbs): names may contain spaces ("Web Content", "Isolated Web Co")
                    var m = /^\s*(\d+)\s+([\d.]+)\s+([\d.]+)\s+(\d+)\s+([^\t]+?)(?:\t([\d.]+))?$/.exec(lines[i]);
                    if (!m) continue;
                    out.push({
                        pid: parseInt(m[1], 10),
                        name: m[5],
                        cpu: parseFloat(m[2]) || 0,
                        mem: parseFloat(m[3]) || 0,
                        rssMb: Math.round((parseInt(m[4], 10) || 0) / 1024),
                        ioKbs: m[6] !== undefined ? (parseFloat(m[6]) || 0) : 0
                    });
                }
                root.procList = out;
            }
        }
    }
    onActVisibleNowChanged: procPoll.running = actVisibleNow
    // brings the sampler back when it died on its own
    Timer {
        interval: 2000; repeat: true
        running: root.actVisibleNow
        onTriggered: if (!procPoll.running) procPoll.running = true
    }
    onActTabChanged: { actSelectedPid = -1; if (procPoll.running) procPoll.write(actTab + "\n"); }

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
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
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
                var ts = Hyprland.toplevels.values, seenPid = {}, clsCount = {}, out = [];
                for (var i = 0; i < ts.length; i++) {
                    var o = ts[i].lastIpcObject || {};
                    var cls = String(o["class"] || (ts[i].wayland ? ts[i].wayland.appId : "") || "");
                    if (!cls || cls === "org.quickshell") continue;
                    var pid = Number(o.pid) || 0;
                    if (pid > 0 && seenPid[pid]) continue;
                    if (pid > 0) seenPid[pid] = true;
                    var low = cls.toLowerCase();
                    clsCount[low] = (clsCount[low] || 0) + 1;
                    out.push({
                        key: low + ":" + (pid > 0 ? pid : i),
                        name: cls,
                        pid: pid,
                        title: String(o.title || ""),
                        count: 1
                    });
                }
                for (var j = 0; j < out.length; j++) {
                    if (clsCount[out[j].name.toLowerCase()] > 1 && out[j].pid > 0)
                        out[j].label = out[j].name + " (PID " + out[j].pid + ")";
                    else
                        out[j].label = out[j].name;
                }
                return out;
            }
            onRunningAppsChanged: {
                if (runningApps.length === 0) root.fqSelected = 0;
                else if (root.fqSelected >= runningApps.length) root.fqSelected = runningApps.length - 1;
                if (root.fqConfirmArmed) {
                    var armedPresent = false;
                    for (var ai = 0; ai < runningApps.length; ai++)
                        if (runningApps[ai].key === root.fqArmedKey && runningApps[ai].pid === root.fqArmedPid) { armedPresent = true; break; }
                    if (!armedPresent) root.clearFqArm();
                }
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
                            textFormat: Text.PlainText
                            text: I18n.tr("Force Quit Applications")
                            color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                            font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                        }
                        Text {
                            width: parent.width; wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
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
                                id: fqList
                                anchors.fill: parent; anchors.margins: 6
                                model: runningApps
                                currentIndex: root.fqSelected
                                onCurrentIndexChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)
                                delegate: Rectangle {
                                    id: fqRow; required property var modelData; required property int index
                                    width: ListView.view.width; height: 34; radius: 8
                                    color: root.fqSelected === index ? root.accent : "transparent"
                                    Text {
                                        x: 10; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: fqRow.modelData.label || fqRow.modelData.name
                                        color: root.fqSelected === fqRow.index ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                        font.family: Fonts.forWeight(Font.Medium, root.fam); font.pixelSize: 13
                                    }
                                    MouseArea { anchors.fill: parent; onClicked: { root.fqSelected = fqRow.index; root.clearFqArm(); } }
                                }
                            }
                            Text {
                                visible: runningApps.length === 0
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("No open applications")
                                color: "#8E8E93"; font.pixelSize: 12
                            }
                        }
                        Item {
                            width: parent.width; height: 32
                            Rectangle {
                                anchors.left: parent.left; height: 30; radius: 8; width: fqCan.implicitWidth + 20
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                Text { id: fqCan; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Close"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: root.closeForceQuit() }
                            }
                            Rectangle {
                                anchors.right: parent.right; height: 30; radius: 8; width: fqKill.implicitWidth + 24
                                color: runningApps.length > 0 ? (root.fqConfirmArmed ? "#D70015" : "#FF453A") : (root.darkMode ? Qt.rgba(1, 1, 1, 0.15) : Qt.rgba(0, 0, 0, 0.06))
                                Text { id: fqKill; anchors.centerIn: parent; textFormat: Text.PlainText; text: root.fqConfirmArmed ? (I18n.tr("Confirm: ") + root.fqArmedName) : I18n.tr("Force Quit")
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
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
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
                                textFormat: Text.PlainText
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
                                    Keys.onUpPressed: event => { root.actMove(-1); event.accepted = true; }
                                    Keys.onDownPressed: event => { root.actMove(1); event.accepted = true; }
                                    Keys.onTabPressed: event => { root.actCycleTab(1); event.accepted = true; }
                                    Keys.onBacktabPressed: event => { root.actCycleTab(-1); event.accepted = true; }
                                    Keys.onReturnPressed: event => { root.actKill("-TERM"); event.accepted = true; }
                                    Keys.onEnterPressed: event => { root.actKill("-TERM"); event.accepted = true; }
                                }
                                Text {
                                    visible: root.actFilter === ""
                                    x: 8; anchors.verticalCenter: parent.verticalCenter
                                    textFormat: Text.PlainText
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
                                    { id: "disk", label: I18n.tr("Disk") }
                                ]
                                delegate: Rectangle {
                                    id: aTab; required property var modelData
                                    height: 26; radius: 8; width: aTabTxt.implicitWidth + 18
                                    color: root.actTab === aTab.modelData.id ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06))
                                    Text { id: aTabTxt; anchors.centerIn: parent; textFormat: Text.PlainText; text: aTab.modelData.label; color: root.actTab === aTab.modelData.id ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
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
                                    { label: I18n.tr("Disk"), val: root.liveDiskPct + "%" },
                                    { label: I18n.tr("Net"), val: root.liveNetSpeed }
                                ]
                                delegate: Rectangle {
                                    required property var modelData
                                    width: Math.floor((parent.width - 30) / 4); height: 48; radius: 10
                                    color: root.darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04)
                                    Column {
                                        anchors.centerIn: parent; spacing: 1
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; textFormat: Text.PlainText; text: modelData.label; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 10 }
                                        Text { anchors.horizontalCenter: parent.horizontalCenter; textFormat: Text.PlainText; text: modelData.val; color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 14; font.weight: Font.DemiBold }
                                    }
                                }
                            }
                        }

                        // Table header
                        Row {
                            width: parent.width; height: 20
                            Text { width: parent.width - 240; textFormat: Text.PlainText; text: I18n.tr("Process Name"); color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 70; text: "PID"; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 75; textFormat: Text.PlainText; text: root.actTab === "disk" ? I18n.tr("Disk I/O") : "% CPU"; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
                            Text { width: 95; textFormat: Text.PlainText; text: I18n.tr("Memory"); color: root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64); font.pixelSize: 11 }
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
                                        Text { width: parent.width - 240; anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight; textFormat: Text.PlainText; text: prRow.modelData.name; color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                        Text { width: 70; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: String(prRow.modelData.pid); color: prRow.sel ? "#FFFFFF" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.65) : Qt.rgba(0, 0, 0, 0.65)); font.pixelSize: 12 }
                                        Text { width: 75; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: root.actTab === "disk" ? Units.rate((prRow.modelData.ioKbs || 0) * 1024, Qt.locale().decimalPoint) : (Units.decimals(prRow.modelData.cpu.toFixed(1), Qt.locale().decimalPoint) + "%"); color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
                                        Text { width: 95; anchors.verticalCenter: parent.verticalCenter; textFormat: Text.PlainText; text: prRow.modelData.rssMb + " MB"; color: prRow.sel ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F"); font.pixelSize: 12 }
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
                                width: parent.width - 210; elide: Text.ElideRight
                                textFormat: Text.PlainText
                                text: root.actError !== "" ? root.actError : I18n.tr(filteredProcs.length === 1 ? "1 process shown" : "%1 processes shown").arg(filteredProcs.length)
                                color: root.actError !== "" ? "#FF453A" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.70) : Qt.rgba(0, 0, 0, 0.64)); font.pixelSize: 12
                            }
                            Row {
                                anchors.right: parent.right; spacing: 8
                                Rectangle {
                                    height: 28; radius: 8; width: actTerm.implicitWidth + 18
                                    color: root.actSelectedPid > 0 ? (root.darkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.08)) : Qt.rgba(1, 1, 1, 0.06)
                                    Text { id: actTerm; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Quit"); color: root.darkMode ? "#FFFFFF" : "#1D1D1F"; font.pixelSize: 12 }
                                    MouseArea {
                                        anchors.fill: parent; enabled: root.actSelectedPid > 0; cursorShape: Qt.PointingHandCursor
                                        onClicked: root.actKill("-TERM")
                                    }
                                }
                                Rectangle {
                                    height: 28; radius: 8; width: actForce.implicitWidth + 18
                                    color: root.actSelectedPid > 0 ? "#FF453A" : (root.darkMode ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.06))
                                    Text { id: actForce; anchors.centerIn: parent; textFormat: Text.PlainText; text: root.actArmedPid > 0 ? (I18n.tr("Confirm: ") + root.actArmedName) : I18n.tr("Force Quit"); color: root.actSelectedPid > 0 || root.darkMode ? "#FFFFFF" : Qt.rgba(0, 0, 0, 0.35); font.pixelSize: 12; font.weight: Font.DemiBold }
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
