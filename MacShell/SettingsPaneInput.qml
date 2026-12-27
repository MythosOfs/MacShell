// The Users, Keyboard, Mouse and Trackpad pages of System Settings.
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ users: paneUsers, keyboard: paneKeyboard, mouse: paneMouse, trackpad: paneTrackpad })[paneId]

    // ── Users & Groups ──
    Component {
        id: paneUsers
        Column {
            spacing: 14
            Item {
                width: parent.width; height: 120
                Item {
                    id: upic
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 84; height: 84
                    property int ver: 0
                    Item { id: upMask; anchors.fill: parent; visible: false; layer.enabled: true; Rectangle { anchors.fill: parent; radius: width / 2; color: "black" } }
                    Rectangle { anchors.fill: parent; radius: width / 2; color: pal.ctrl }
                    Text {
                        visible: !prefsWindow.faceExists
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: prefsWindow.userInitials(root.userName)
                        color: pal.text
                        font.family: root.fontForWeight(Font.DemiBold, pal.fam)
                        font.pixelSize: 32
                        font.weight: Font.DemiBold
                    }
                    Loader {
                        anchors.fill: parent
                        active: prefsWindow.faceExists
                        sourceComponent: Image {
                            cache: false; fillMode: Image.PreserveAspectCrop; sourceSize: Qt.size(200, 200)
                            source: FileUrl.fromPath(Quickshell.env("HOME") + "/.face") + "?" + upic.ver
                            layer.enabled: true; layer.effect: MultiEffect { maskEnabled: true; maskSource: upMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                        }
                    }
                }
                Text { anchors.top: upic.bottom; anchors.topMargin: 8; anchors.horizontalCenter: parent.horizontalCenter; textFormat: Text.PlainText; text: root.userName; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 17; font.weight: Font.DemiBold }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow { t: pal; title: I18n.tr("Full name"); Text { textFormat: Text.PlainText; text: root.userName; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SettingsControls.SRow { t: pal; title: I18n.tr("Account name"); Text { textFormat: Text.PlainText; text: Quickshell.env("USER"); color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SettingsControls.SRow { t: pal; title: I18n.tr("Home folder"); Text { textFormat: Text.PlainText; text: Quickshell.env("HOME"); color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 13 } }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Picture")
                    subtitle: I18n.tr("Used on the lock screen and here")
                    SettingsControls.SButton {
                        t: pal; text: I18n.tr("Change…")
                        onClicked: picProc.running = true
                    }
                }
            }
            Process {
                id: picProc
                command: ["sh", "-c", "f=$(if command -v zenity >/dev/null; then zenity --file-selection --title='Choose a picture' --file-filter='Images | *.png *.jpg *.jpeg *.webp' 2>/dev/null; else kdialog --getopenfilename \"$HOME/Pictures\" 'image/png image/jpeg image/webp' 2>/dev/null; fi); [ -n \"$f\" ] || exit 0; tmp=$(mktemp \"$HOME/.face.XXXXXX\") || exit 1; trap 'rm -f \"$tmp\"' EXIT; magick \"$f\" -resize 512x512^ -gravity center -extent 512x512 \"$tmp\" && chmod 644 \"$tmp\" && mv -f \"$tmp\" \"$HOME/.face\" && echo ok"]
                stdout: StdioCollector {
                    onStreamFinished: if (text.indexOf("ok") >= 0) {
                        prefsWindow.faceExists = true;
                        prefsWindow.faceVer++;
                        upic.ver++;
                    }
                }
            }
        }
    }

    // ── Keyboard ──
    Component {
        id: paneKeyboard
        Column {
            id: kbPane
            spacing: 10
            readonly property string layoutName: {
                var l = root.bar && root.bar.kbLayouts ? root.bar.kbLayouts[root.bar.kbIndex] : null;
                return l && l.name ? l.name : "";
            }
            Component.onCompleted: if (root.bar) root.bar.refreshKeyboardLayout()
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Key repeat rate")
                    SettingsControls.SSlider { t: pal; resetValue: 35; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: 10; to: 80; value: root.bar ? root.bar.kbRepeatRate : 35; onMoved: v => { if (root.bar) root.bar.kbRepeatRate = Math.round(v); } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Delay until repeat")
                    SettingsControls.SSlider { t: pal; resetValue: 0.846; leftLabel: I18n.tr("Long"); rightLabel: I18n.tr("Short"); from: 0; to: 1; value: root.bar ? 1 - (root.bar.kbRepeatDelay - 150) / 650 : 0.6; onMoved: v => { if (root.bar) root.bar.kbRepeatDelay = Math.round(150 + (1 - v) * 650); } }
                }
            }
            SettingsControls.SLabel { t: pal; text: (kbPane.layoutName !== "" ? I18n.tr("Layout: ") + kbPane.layoutName + ". " : "") + I18n.tr("Changes apply right away.") }
        }
    }

    // ── Mouse ──
    Component {
        id: paneMouse
        Column {
            spacing: 10
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Tracking speed")
                    SettingsControls.SSlider { t: pal; resetValue: 0; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: -1; to: 1; value: root.bar ? root.bar.mouseSens : 0; onMoved: v => { if (root.bar) root.bar.mouseSens = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Natural scrolling")
                    subtitle: I18n.tr("Content tracks finger movement")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.mouseNatural : false; onToggled: v => { if (root.bar) root.bar.mouseNatural = v; } }
                }
            }
        }
    }

    // ── Trackpad ──
    Component {
        id: paneTrackpad
        Column {
            spacing: 10
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Tap to click")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.tpTap : true; onToggled: v => { if (root.bar) root.bar.tpTap = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Natural scrolling")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.tpNatural : true; onToggled: v => { if (root.bar) root.bar.tpNatural = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Ignore trackpad while typing")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.tpDwt : true; onToggled: v => { if (root.bar) root.bar.tpDwt = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Scrolling speed")
                    SettingsControls.SSlider { t: pal; resetValue: 0.7; leftLabel: I18n.tr("Slow"); rightLabel: I18n.tr("Fast"); from: 0.2; to: 2; value: root.bar ? root.bar.tpScroll : 0.7; onMoved: v => { if (root.bar) root.bar.tpScroll = v; } }
                }
            }
        }
    }
}
