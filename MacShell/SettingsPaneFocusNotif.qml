// The Focus, Notifications and Control Center pages of System Settings.
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "FocusModes.js" as FocusModes

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ controlcenter: paneCC, notifications: paneNotif, focus: paneFocus })[paneId]

    // ── Focus ──
    // Text field of a Focus profile: what is typed is noted in the pane at once, so nothing can discard it unsaved
    component ProfileField: TextInput {
        id: pf
        required property var col               // the Focus pane
        required property string key           // field of col.savedText()
        verticalAlignment: TextInput.AlignVCenter
        font.pixelSize: 12
        text: col.savedText(col.curProf, key)
        function sync() { text = Qt.binding(function () { return pf.col.savedText(pf.col.curProf, pf.key); }); }
        onTextEdited: col.typed(key, text)
        onEditingFinished: {
            if (!col.dropOnEscape()) col.commitEdits({});
            sync();
        }
        Connections {
            target: pf.col
            function onCurProfChanged() { pf.sync(); }
        }
    }
    Component {
        id: paneFocus
        Column {
            id: focusPaneCol
            spacing: 10
            property string selectedId: (root.bar && root.bar.focusActiveId !== "") ? root.bar.focusActiveId : "dnd"
            readonly property var profiles: root.bar ? root.bar.focusProfiles : FocusModes.defaultProfiles()
            readonly property var curProf: FocusModes.findProfile(profiles, selectedId) || (profiles.length > 0 ? profiles[0] : null)
            // Typed but unsaved text and the profile it belongs to. Every change of a profile rebuilds the fields, so it goes
            // out together with that change, and before the profile or the page is left.
            property var openEdits: ({})
            property string openId: ""
            property bool timeRejected: false
            readonly property bool neverRuns: !!(curProf && curProf.schedule) && FocusModes.parseHHMM(curProf.schedule.start) === FocusModes.parseHHMM(curProf.schedule.end)
            function accentText(c) {
                function lin(v) { return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
                var l = 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
                return l > 0.35 ? "#000000" : "#FFFFFF";
            }
            function savedText(prof, key) {
                if (!prof) return "";
                if (key === "allowApps") return FocusModes.formatAllowApps(prof.allowApps);
                if (key === "wallpaper") return prof.wallpaper || "";
                return prof.schedule ? prof.schedule[key] : "";      // start, end
            }
            function typed(key, text) {
                if (!curProf) return;
                openId = curProf.id;
                var edits = Object.assign({}, openEdits);
                edits[key] = text;
                openEdits = edits;
                timeRejected = false;
            }
            function dropOnEscape() {
                if (!prefsWindow || !prefsWindow.escapeCancel) return false;
                openEdits = {}; openId = ""; timeRejected = false;
                return true;
            }
            function commitEdits(patch) {
                var id = openId || (curProf ? curProf.id : ""), typedNow = openEdits, out = {}, sched = {};
                openEdits = {}; openId = "";
                if (typedNow.allowApps !== undefined) out.allowApps = FocusModes.parseAllowAppsText(typedNow.allowApps);
                if (typedNow.wallpaper !== undefined) out.wallpaper = typedNow.wallpaper.trim();
                ["start", "end"].forEach(function (k) {
                    if (typedNow[k] === undefined) return;
                    if (FocusModes.parseHHMM(typedNow[k]) >= 0) sched[k] = typedNow[k].trim();
                    else timeRejected = true;
                });
                for (var p in patch) if (p !== "schedule") out[p] = patch[p];
                for (var q in patch.schedule || {}) sched[q] = patch.schedule[q];
                if (Object.keys(sched).length > 0) out.schedule = sched;
                if (root.bar && id !== "" && Object.keys(out).length > 0) root.bar.updateFocusProfile(id, out);
            }
            onSelectedIdChanged: { commitEdits({}); timeRejected = false; }
            Component.onDestruction: commitEdits({})

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Do Not Disturb")
                    subtitle: I18n.tr("Silences notification banners")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.notifDnd : false; onToggled: v => { if (root.bar) root.bar.notifDnd = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Keep Awake")
                    subtitle: I18n.tr("Stop the computer from going to sleep or locking")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.keepAwake : false; onToggled: v => { if (root.bar) root.bar.keepAwake = v; } }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Focus Profiles") }
            SettingsControls.SCard {
                t: pal
                Repeater {
                    model: focusPaneCol.profiles
                    delegate: SettingsControls.SRow {
                        id: fpRow
                        required property var modelData
                        readonly property bool isSel: focusPaneCol.selectedId === modelData.id
                        readonly property bool isOn: !!root.bar && root.bar.focusActiveId === modelData.id
                        t: pal
                        title: I18n.tr(modelData.name)
                        subtitle: (modelData.schedule && modelData.schedule.enabled ? (modelData.schedule.start + " \u2013 " + modelData.schedule.end + " \u00b7 ") : "")
                                  + (modelData.allowApps && modelData.allowApps.length > 0
                                     ? (I18n.tr("Allows") + ": " + modelData.allowApps.join(", "))
                                     : I18n.tr("Blocks all non-critical banners"))
                        Row {
                            spacing: 8
                            SettingsControls.SButton {
                                t: pal
                                text: fpRow.isSel ? I18n.tr("Editing") : I18n.tr("Configure")
                                onClicked: focusPaneCol.selectedId = fpRow.modelData.id
                            }
                            SettingsControls.SSwitch {
                                t: pal
                                checked: fpRow.isOn
                                onToggled: v => { if (root.bar) root.bar.setFocusMode(v ? fpRow.modelData.id : "", false); }
                            }
                        }
                    }
                }
            }

            SettingsControls.SLabel {
                t: pal; header: true
                text: focusPaneCol.curProf ? (I18n.tr("Configure") + ": " + I18n.tr(focusPaneCol.curProf.name)) : ""
                visible: focusPaneCol.curProf !== null
            }
            SettingsControls.SCard {
                t: pal
                visible: focusPaneCol.curProf !== null
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Allowed apps")
                    subtitle: I18n.tr("Comma-separated app names allowed to show notification banners during this Focus")
                    Rectangle {
                        width: 220; height: 26; radius: 6
                        color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                        ProfileField {
                            col: focusPaneCol; key: "allowApps"
                            anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                            clip: true; selectByMouse: true
                            color: pal.text; selectionColor: pal.accent
                            font.family: root.fontForWeight(Font.Normal, pal.fam)
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Allow critical notifications")
                    subtitle: I18n.tr("Urgent system alerts still break through")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: focusPaneCol.curProf ? focusPaneCol.curProf.allowCritical !== false : true
                        onToggled: v => focusPaneCol.commitEdits({ allowCritical: v })
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Schedule")
                    subtitle: I18n.tr("Automatically activate this Focus during the configured hours")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                        onToggled: v => focusPaneCol.commitEdits({ schedule: { enabled: v } })
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                    title: I18n.tr("Active hours")
                    subtitle: I18n.tr("24-hour HH:MM (overnight ranges like 22:00 to 07:00 supported)")
                              + (focusPaneCol.timeRejected ? "\n" + I18n.tr("Not saved: enter the time as HH:MM, for example 22:00")
                                 : focusPaneCol.neverRuns ? "\n" + I18n.tr("Start and end are the same, so this schedule never runs") : "")
                    Row {
                        spacing: 6
                        Rectangle {
                            width: 68; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            ProfileField {
                                col: focusPaneCol; key: "start"
                                anchors.fill: parent; horizontalAlignment: TextInput.AlignHCenter
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                            }
                        }
                        Text { anchors.verticalCenter: parent.verticalCenter; text: "\u2013"; color: pal.text2; font.pixelSize: 12 }
                        Rectangle {
                            width: 68; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            ProfileField {
                                col: focusPaneCol; key: "end"
                                anchors.fill: parent; horizontalAlignment: TextInput.AlignHCenter
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.enabled)
                    title: I18n.tr("Repeat days")
                    Row {
                        spacing: 4
                        Repeater {
                            model: ["S", "M", "T", "W", "T", "F", "S"]
                            delegate: Rectangle {
                                id: fDayBtn
                                required property string modelData
                                required property int index
                                readonly property bool picked: !!(focusPaneCol.curProf && focusPaneCol.curProf.schedule && focusPaneCol.curProf.schedule.days.indexOf(index) >= 0)
                                width: 24; height: 24; radius: 12
                                color: picked ? pal.accent : pal.ctrl
                                border.width: 1; border.color: picked ? pal.accent : pal.cardBorder
                                Text {
                                    anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: fDayBtn.modelData
                                    color: fDayBtn.picked ? focusPaneCol.accentText(pal.accent) : pal.text2
                                    font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                }
                                MouseArea {
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (!root.bar || !focusPaneCol.curProf) return;
                                        var ds = (focusPaneCol.curProf.schedule.days || []).slice();
                                        var ix = ds.indexOf(fDayBtn.index);
                                        if (ix >= 0) ds.splice(ix, 1); else ds.push(fDayBtn.index);
                                        ds.sort();
                                        focusPaneCol.commitEdits({ schedule: { days: ds } });
                                    }
                                }
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Focus wallpaper")
                    subtitle: I18n.tr("Optional image path applied while this Focus is active")
                    Row {
                        spacing: 6
                        Rectangle {
                            width: 190; height: 26; radius: 6
                            color: pal.ctrl; border.width: 1; border.color: pal.cardBorder
                            ProfileField {
                                col: focusPaneCol; key: "wallpaper"
                                anchors.fill: parent; anchors.leftMargin: 8; anchors.rightMargin: 8
                                clip: true; selectByMouse: true
                                color: pal.text; selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                            }
                        }
                        SettingsControls.SButton {
                            t: pal; text: I18n.tr("Clear")
                            onClicked: focusPaneCol.commitEdits({ wallpaper: "" })
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Link with Game Mode")
                    subtitle: I18n.tr("Pause Liquid Glass effects and background polling while this Focus is active")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: !!(focusPaneCol.curProf && focusPaneCol.curProf.autoGaming)
                        onToggled: v => focusPaneCol.commitEdits({ autoGaming: v })
                    }
                }
            }
        }
    }

    // ── Notifications ──
    Component {
        id: paneNotif
        Column {
            spacing: 10
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Show notification banners")
                    subtitle: I18n.tr("Off = Do Not Disturb: notifications still go to Notification Center, without banners")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? !root.bar.notifDnd : true; onToggled: v => { if (root.bar) root.bar.notifDnd = !v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Play sound for notifications")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.uiSounds : true; onToggled: v => { if (root.bar) root.bar.uiSounds = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Screenshot notifications")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.screenshotNotify : true; onToggled: v => { if (root.bar) root.bar.screenshotNotify = v; } }
                }
            }
            SettingsControls.SCard {
                id: notifAiCard
                t: pal
                readonly property var na: root.bar ? root.bar.notifAi : null
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Notification AI")
                    subtitle: I18n.tr("A small local model (LFM2-1.2B, CPU-only) summarizes bursts, sorts interruptions and drafts replies. Idle costs nothing")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiEnabled", v); }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Summarize notifications")
                    subtitle: I18n.tr("One short line above the stack for 3+ unread from the same app")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.summaryOn : true
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiSummary", v); }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Reduce Interruptions")
                    subtitle: I18n.tr("Only urgent notifications pop up; the rest wait quietly in Notification Center")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.priorityOn : false
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiPriority", v); }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Smart replies")
                    subtitle: I18n.tr("2–3 reply suggestions in chat toasts; inline reply, or copy when the app does not support it")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: notifAiCard.na ? notifAiCard.na.repliesOn : true
                        onToggled: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiReplies", v); }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: notifAiCard.na ? notifAiCard.na.aiEnabled : false
                    title: I18n.tr("Model")
                    subtitle: notifAiCard.na && notifAiCard.na.modelReady ? I18n.tr("Local model found") : I18n.tr("No model found — put LFM2-1.2B in ~/models or set a path")
                    SettingsControls.SField {
                        t: pal; width: 300
                        value: notifAiCard.na ? notifAiCard.na.model : ""
                        placeholder: "~/models/macshell-ai-bench/text/LFM2-1.2B-Q4_K_M.gguf"
                        onCommitted: v => { if (notifAiCard.na) notifAiCard.na.setConfig("notifAiModel", v); }
                    }
                }
            }
            Row {
                spacing: 8
                SettingsControls.SButton { t: pal; text: I18n.tr("Send Test Notification"); onClicked: Quickshell.execDetached(["notify-send", "-a", I18n.tr("Settings"), I18n.tr("Test notification"), I18n.tr("Notifications are working")]) }
                SettingsControls.SButton { t: pal; text: I18n.tr("Clear Notification Center"); onClicked: if (root.bar) root.bar.notifClearAnimated() }
            }
        }
    }

    // ── Control Center ──
    Component {
        id: paneCC
        Column {
            spacing: 10
            SettingsControls.SLabel { t: pal; text: I18n.tr("Choose which controls appear in Control Center. You can also drag them around and resize them with the corner knob in Control Center → Edit Controls.") }
            SettingsControls.SCard {
                t: pal
                Repeater {
                    model: root.bar ? root.bar.ccCatalog : []
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: I18n.tr(modelData.label)
                        SettingsControls.SSwitch {
                            t: pal
                            checked: root.bar ? root.bar.ccControls.indexOf(modelData.id) >= 0 : false
                            onToggled: v => {
                                if (!root.bar) return;
                                var cl = root.bar.ccControls.filter(function (x) { return x !== modelData.id; });
                                if (v) cl.push(modelData.id);
                                root.bar.ccControls = cl;
                            }
                        }
                    }
                }
            }
        }
    }
}
