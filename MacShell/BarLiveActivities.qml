// Live Activities pill (macOS Tahoe style: recording, active Clock timer / stopwatch, ringing alarm, Discord call)
// in the menu bar, built once the shell modules are staged (MacBarScreen.qml).
import QtQuick
import "MenuBar.js" as MenuBar
import "shared/I18n.js" as I18n

Item {
    id: liveActBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    property var rightRow: null
    property var win: null
    readonly property var clk: barRef.hub ? barRef.hub.clock : null
    readonly property var activities: barRef.liveActivities ? MenuBar.buildLiveActivities({
        tr: I18n.tr,
        recording: barRef.recording || barRef.recRun,
        recSecs: barRef.recSecs,
        transcribing: barRef.txRecording,
        transcribeBusy: barRef.txBusy,
        transcribeBusyText: I18n.tr(barRef.txState === "summarizing" ? "Summarizing\u2026" : "Transcribing\u2026"),
        transcribeSecs: barRef.txSecs,
        transcribeSource: barRef.txSource,
        transcribeIdle: barRef.txEnabled,
        ringing: clk ? clk.ringing : null,
        timerState: clk && clk.timer ? clk.timer.state : "idle",
        timerLeftMs: clk && clk.timerLeft ? barRef.ticked(clk.nowMs, clk.timerLeft()) : 0,
        stopwatchRunning: !!(clk && clk.sw && clk.sw.running),
        stopwatchMs: clk && clk.swElapsed ? barRef.ticked(clk.nowMs, clk.swElapsed()) : 0,
        clockWinVisible: !!(clk && clk.winVisible),
        discordInCall: !!(barRef.discordState && barRef.discordState.inCall),
        discordMuted: !!(barRef.discordState && barRef.discordState.muted),
        discordDeaf: !!(barRef.discordState && barRef.discordState.deafened)
    }) : []
    ListModel { id: liveActModel }
    onActivitiesChanged: barRef.syncLiveActs(liveActModel, activities)
    Component.onCompleted: barRef.syncLiveActs(liveActModel, activities)
    readonly property bool shown: activities.length > 0
    width: shown ? (liveActRow.implicitWidth + 6) : 0
    height: 28

    // One slow beat for every pill: a running QML animation would draw the whole bar at the monitor's refresh rate.
    // Only while a pulsing pill is on screen (not hidden, not auto-hidden, not tucked in a closed overflow shelf, not
    // behind a fullscreen window, not in Game Mode).
    readonly property int beatMs: 175
    property int beat: 0
    readonly property bool beating: visible && win.visible && win.barShown && (!rightRow.over.liveActivity || ui.pop === "overflow") && !barRef.reduceMotion && !barRef.gaming && !(win.modelData ? barRef.screenFullscreen[win.modelData.name] : false) && activities.some(a => a.pulse)
    Timer { interval: liveActBtn.beatMs; repeat: true; running: liveActBtn.beating; onTriggered: liveActBtn.beat++ }
    // 0 → 1 → 0 over periodMs
    function swing(periodMs, phase) {
        var period = Number(periodMs), ph = Number(phase || 0);
        if (!(period > 0) || !isFinite(period) || !isFinite(ph)) return 0;
        var t = ((beat * beatMs / period + ph) % 1 + 1) % 1;
        return 1 - Math.abs(2 * t - 1);
    }

    Row {
        id: liveActRow
        anchors.centerIn: parent
        spacing: 4
        Repeater {
            model: liveActModel
            delegate: Rectangle {
                id: actPill
                required property string actKind
                required property string actText
                required property string actColor
                required property bool actPulse
                required property string actAction
                required property string actStop
                readonly property bool animActive: liveActBtn.beating && actPulse
                height: 20; radius: 10
                width: actContent.implicitWidth + 14
                color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.24)
                border.width: 1
                border.color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.55)
                Row {
                    id: actContent
                    anchors.centerIn: parent
                    spacing: 5
                    Item {       // no Row: laying it out again on every beat would cost a second frame
                        id: actWaveRow
                        visible: actPill.actKind === "wave"
                        anchors.verticalCenter: parent.verticalCenter
                        width: 10; height: 12
                        Repeater {
                            model: [7, 12, 8]
                            Rectangle {
                                id: actWaveBar
                                required property int modelData
                                required property int index
                                x: index * 4; width: 2; radius: 1
                                height: actPill.animActive ? 4 + Math.round(8 * liveActBtn.swing(800 + index * 160, index * 0.3)) : modelData
                                anchors.verticalCenter: parent.verticalCenter
                                color: barBpal.fg       // the pill is already tinted in actColor; bars in it would vanish
                            }
                        }
                    }
                    Rectangle {
                        id: actPulseDot
                        visible: actPill.actKind !== "wave"
                        width: 6; height: 6; radius: 3
                        anchors.verticalCenter: parent.verticalCenter
                        color: actPill.actColor
                        opacity: actPill.animActive ? 1 - 0.65 * liveActBtn.swing(1400, 0) : 1
                    }
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: actPill.actText
                        color: barBpal.fg
                        font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam)
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    Rectangle {
                        visible: !!actPill.actStop
                        width: 14; height: 14; radius: 4
                        anchors.verticalCenter: parent.verticalCenter
                        color: Qt.rgba(Qt.color(actPill.actColor).r, Qt.color(actPill.actColor).g, Qt.color(actPill.actColor).b, 0.92)
                        Rectangle { anchors.centerIn: parent; width: 6; height: 6; radius: 1.5; color: "#FFFFFF" }
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    cursorShape: Qt.PointingHandCursor
                    onClicked: mouse => {
                        var a = actPill.actAction;
                        if (a === "stopRecording") barRef.toggleRecording();
                        else if (a === "transcribeOpen") ui.openPop("transcribe", actPill.mapToItem(ui, actPill.width / 2, 0).x);
                        else if (a === "stopRing") { if (liveActBtn.clk) liveActBtn.clk.stopRing(); }
                        else if (a === "timer") {
                            if (!liveActBtn.clk) return;
                            if (mouse.button === Qt.RightButton) liveActBtn.clk.open("timers");
                            else if (liveActBtn.clk.timer.state === "running") liveActBtn.clk.pauseTimer();
                            else liveActBtn.clk.resumeTimer();
                        } else if (a === "stopwatch") {
                            if (liveActBtn.clk) liveActBtn.clk.open("stopwatch");
                        } else if (a === "discord") {
                            if (mouse.button === Qt.RightButton) barRef.discordAction("toggle-mute");
                            else ui.openPop("hub", 38);
                        }
                    }
                }
                MouseArea {
                    visible: !!actPill.actStop
                    width: 18; height: 18
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.right: parent.right
                    anchors.rightMargin: 1
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        if (actPill.actStop === "transcribeStop") barRef.txStop();
                    }
                }
            }
        }
    }
}
