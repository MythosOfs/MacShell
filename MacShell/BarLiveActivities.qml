// Live Activities pill (macOS Tahoe style: recording, active Clock timer / stopwatch, ringing alarm, Discord call)
// in the menu bar, built once the shell modules are staged (MacBarScreen.qml).
import QtQuick
import "MenuBar.js" as MenuBar

Item {
    id: liveActBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    property var rightRow: null
    property var win: null
    readonly property var clk: barRef.hub ? barRef.hub.clock : null
    readonly property var activities: barRef.liveActivities ? MenuBar.buildLiveActivities({
        recording: barRef.recording || barRef.recRun,
        recSecs: barRef.recSecs,
        transcribing: barRef.txRecording,
        transcribeBusy: barRef.txBusy,
        transcribeBusyText: barRef.txState === "summarizing" ? "Summarizing\u2026" : "Transcribing\u2026",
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
        discordDeaf: !!(barRef.discordState && barRef.discordState.deaf)
    }) : []
    ListModel { id: liveActModel }
    onActivitiesChanged: barRef.syncLiveActs(liveActModel, activities)
    Component.onCompleted: barRef.syncLiveActs(liveActModel, activities)
    readonly property bool shown: activities.length > 0
    width: shown ? (liveActRow.implicitWidth + 6) : 0
    height: 28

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
                // Only animate while this pill is actually visible on screen (not hidden,
                // not auto-hidden, not tucked in a closed overflow shelf, not in Game Mode).
                readonly property bool animActive: visible && liveActBtn.visible && win.visible && win.barShown && (!rightRow.over.liveActivity || ui.pop === "overflow") && actPulse && !barRef.reduceMotion && !barRef.gaming
                height: 20; radius: 10
                width: actContent.implicitWidth + 14
                color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.24)
                border.width: 1
                border.color: Qt.rgba(Qt.color(actColor).r, Qt.color(actColor).g, Qt.color(actColor).b, 0.55)
                Row {
                    id: actContent
                    anchors.centerIn: parent
                    spacing: 5
                    Row {
                        id: actWaveRow
                        visible: actPill.actKind === "wave"
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 2
                        Repeater {
                            model: [7, 12, 8]
                            Rectangle {
                                id: actWaveBar
                                required property int modelData
                                required property int index
                                width: 2; radius: 1
                                height: modelData
                                anchors.verticalCenter: parent.verticalCenter
                                color: barBpal.fg       // the pill is already tinted in actColor; bars in it would vanish
                                SequentialAnimation on height {
                                    running: actWaveBar.visible && actWaveRow.visible && actPill.animActive
                                    loops: Animation.Infinite
                                    NumberAnimation { from: 4; to: 12; duration: 380 + index * 90 }
                                    NumberAnimation { from: 12; to: 5; duration: 420 + index * 70 }
                                }
                            }
                        }
                    }
                    Rectangle {
                        id: actPulseDot
                        visible: actPill.actKind !== "wave"
                        width: 6; height: 6; radius: 3
                        anchors.verticalCenter: parent.verticalCenter
                        color: actPill.actColor
                        SequentialAnimation on opacity {
                            running: actPulseDot.visible && actPill.animActive
                            loops: Animation.Infinite
                            NumberAnimation { from: 1.0; to: 0.35; duration: 700 }
                            NumberAnimation { from: 0.35; to: 1.0; duration: 700 }
                        }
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
