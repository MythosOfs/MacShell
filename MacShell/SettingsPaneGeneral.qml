// The General page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import "shared/I18n.js" as I18n

Column {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    spacing: 10

    // System Settings header: the pane icon, its name and what it covers
    SettingsControls.SCard {
        t: pal
        Item {
            id: genHead
            readonly property var p: { var ps = prefsWindow.panes; for (var i = 0; i < ps.length; i++) if (ps[i].id === "general") return ps[i]; return ({}); }
            width: parent.width
            height: genHeadCol.height + 36
            Column {
                id: genHeadCol
                y: 18
                width: parent.width
                spacing: 6
                Item {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 52; height: 52
                    SettingsControls.SGlyph {
                        anchors.centerIn: parent
                        scale: 52 / 22
                        fam: pal.fam
                        kind: genHead.p.glyph || ""
                        wg: genHead.p.wg || ""
                        c1: genHead.p.c1
                        c2: genHead.p.c2
                    }
                }
                Text {
                    width: parent.width
                    horizontalAlignment: Text.AlignHCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("General")
                    color: pal.text
                    font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                }
                Text {
                    width: Math.min(parent.width - 40, 420)
                    anchors.horizontalCenter: parent.horizontalCenter
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: I18n.tr("Manage the language, which parts of the shell are shown, and software updates.")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 12
                }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Language")
            subtitle: I18n.tr("Automatic follows the system language")
            SettingsControls.SSegmented {
                t: pal
                readonly property var codes: ["auto", "en", "ru", "es", "de"]
                model: ["Automatic", "English", "Русский", "Español", "Deutsch"]
                segWidth: 0
                labelPad: 10
                current: codes.indexOf(root.bar ? root.bar.language : "auto")
                onPicked: i => { if (root.bar) root.bar.language = codes[i]; }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Shell") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Dock")
            subtitle: I18n.tr("Show the Dock at the bottom of the screen")
            SettingsControls.SSwitch { t: pal; checked: root.dockEnabled; onToggled: v => root.dockEnabled = v }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Menu Bar")
            subtitle: I18n.tr("Show the panel at the top of the screen. Spotlight, Control Center and the calendar belong to it.")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.barEnabled : true
                onToggled: v => { if (root.bar) root.bar.barEnabled = v; }
            }
        }
    }
    SettingsControls.SLabel {
        t: pal
        text: I18n.tr("If you turn both off, reopen this window with:  qs -c MacShell ipc call settings open")
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Software Update")
            subtitle: !root.bar ? ""
                      : root.bar.updateChecking ? I18n.tr("Checking for updates…")
                      : root.bar.updateState === "available" ? I18n.tr("New update ") + root.bar.updateVersion
                      : root.bar.updateState === "uptodate" ? I18n.tr("MacShell is up to date")
                      : root.bar.updateState === "error" ? I18n.tr("Couldn't check for updates")
                      : ""
            Row {
                spacing: 8
                SettingsControls.SButton {
                    t: pal
                    visible: root.bar && root.bar.updateState === "available"
                    text: I18n.tr("Update")
                    onClicked: { if (root.bar) root.bar.openUpdateLink(); }
                }
                SettingsControls.SButton {
                    t: pal
                    opacity: root.bar && root.bar.updateChecking ? 0.5 : 1
                    text: I18n.tr("Check for updates")
                    onClicked: { if (root.bar && !root.bar.updateChecking) root.bar.checkForUpdates(false, true); }
                }
            }
        }
    }

}
