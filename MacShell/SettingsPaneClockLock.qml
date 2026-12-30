// The Lock Screen, Sound and Transcription pages of System Settings.
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import Quickshell.Services.Pipewire
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ sound: paneSound, transcribe: paneTranscribe, lockscreen: paneLock })[paneId]

    // ── Lock Screen ──
    Component {
        id: paneLock
        Column {
            id: lockPane
            spacing: 10
            property string slot: "top"
            // merge mediaSlot into settings.json (keeps canvasMode etc.); atomic via mktemp + mv; jq-less fallback overwrites
            readonly property string slotCmd: "f=\"$HOME/.config/maclock/settings.json\"; mkdir -p \"${f%/*}\" && if command -v jq >/dev/null 2>&1; then t=$(mktemp \"$f.XXXXXX\") && { { jq --arg s \"$1\" '(if type==\"object\" then . else {} end) | .mediaSlot=$s' \"$f\" > \"$t\" 2>/dev/null && [ -s \"$t\" ]; } || jq -n --arg s \"$1\" '{mediaSlot:$s}' > \"$t\"; } && mv -f \"$t\" \"$f\"; else printf '{\"mediaSlot\": \"%s\"}\\n' \"$1\" > \"$f\"; fi"
            property bool syncing: false
            property string syncNotice: ""
            property string syncOutput: ""
            property bool nunitoFontExists: false
            property bool serifFontExists: false
            Component.onCompleted: { slotGet.running = true; lockFontProbe.running = true; }
            Process {
                id: lockFontProbe
                command: ["sh", "-c", "h=\"$HOME/.local/share/fonts\"; n=0; s=0; [ -r \"$h/Nunito/Nunito.ttf\" ] && n=1; [ -r \"$h/NotoSerifDisplay/NotoSerifDisplay.ttf\" ] && s=1; printf '%s %s\\n' \"$n\" \"$s\""]
                stdout: StdioCollector { onStreamFinished: {
                    var f = text.trim().split(/\s+/);
                    lockPane.nunitoFontExists = f[0] === "1";
                    lockPane.serifFontExists = f[1] === "1";
                } }
            }
            // live clock for the previews below; ticks only while this pane is on screen
            property date clockNow: new Date()
            readonly property string clockStr: root.bar && !root.bar.use24h ? ((clockNow.getHours() % 12) || 12) + Qt.formatTime(clockNow, ":mm")
                                                                         : Qt.formatTime(clockNow, "H:mm")
            Timer { interval: 1000; repeat: true; running: lockPane.visible && prefsWindow.visible; triggeredOnStart: true; onTriggered: lockPane.clockNow = new Date() }
            Process { id: slotGet; command: ["sh", "-c", "jq -r '.mediaSlot // \"top\"' \"$HOME/.config/maclock/settings.json\" 2>/dev/null || echo top"]
                      stdout: StdioCollector { onStreamFinished: lockPane.slot = text.trim() === "bottom" ? "bottom" : "top" } }
            Process {
                id: wallpaperSyncProc
                command: ["bash", Quickshell.env("MACSHELL_INSTALL_SH") || (Quickshell.env("HOME") + "/.local/bin/macshell-install"), "--login-sync"]
                stdout: SplitParser { onRead: d => { var line = String(d).trim(); if (line) lockPane.syncOutput = line; } }
                stderr: SplitParser { onRead: d => { var line = String(d).trim(); if (line) lockPane.syncOutput = line; } }
                onExited: (code, status) => {
                    lockPane.syncing = false;
                    lockPane.syncNotice = code === 0
                        ? I18n.tr("The login screen now shows your current wallpaper and picture.")
                        : I18n.tr("Wallpaper sync failed") + (lockPane.syncOutput !== "" ? ": " + lockPane.syncOutput : ".");
                }
            }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Now Playing position")
                    subtitle: I18n.tr("You can also drag it on the lock screen")
                    SettingsControls.SSegmented {
                        t: pal; model: ["Under Clock", "Above Password"]; segWidth: 110
                        current: lockPane.slot === "bottom" ? 1 : 0
                        onPicked: i => {
                            lockPane.slot = i === 1 ? "bottom" : "top";
                            Quickshell.execDetached(["sh", "-c", lockPane.slotCmd, "sh", lockPane.slot]);
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Album background when the cover is enlarged")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.lockArtBackground : true; onToggled: v => { if (root.bar) root.bar.lockArtBackground = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("24-hour clock")
                    subtitle: I18n.tr("Shared with the menu bar clock")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.use24h : true; onToggled: v => { if (root.bar) root.bar.use24h = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Sync wallpaper and picture")
                    subtitle: I18n.tr("Copies your wallpaper, picture, name and clock look for the login screen. MacShell also does this after every login")
                    SettingsControls.SButton {
                        t: pal
                        text: lockPane.syncing ? I18n.tr("Syncing…") : I18n.tr("Sync Now")
                        enabled: !lockPane.syncing
                        onClicked: {
                            lockPane.syncNotice = "";
                            lockPane.syncOutput = "";
                            lockPane.syncing = true;
                            wallpaperSyncProc.running = true;
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Greetd service")
                    subtitle: I18n.tr("Restarting greetd may interrupt your current session; sudo runs in a terminal")
                    SettingsControls.SButton {
                        t: pal
                        text: I18n.tr("Restart Greetd")
                        onClicked: root.openTerminalCommand("sudo systemctl restart greetd")
                    }
                }
            }
            ProgressBar { visible: lockPane.syncing; indeterminate: true }
            SettingsControls.SLabel { t: pal; visible: lockPane.syncNotice !== ""; text: lockPane.syncNotice }
            // ── Clock ──
            // the clock fonts, loaded straight from their files so the previews never fall back to another face
            Loader { id: fNunitoLoader; active: lockPane.nunitoFontExists; sourceComponent: FontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/Nunito/Nunito.ttf") } }
            Loader { id: fSerifLoader; active: lockPane.serifFontExists; sourceComponent: FontLoader { source: FileUrl.fromPath(Quickshell.env("HOME") + "/.local/share/fonts/NotoSerifDisplay/NotoSerifDisplay.ttf") } }
            readonly property var nunitoFont: fNunitoLoader.item
            readonly property var serifFont: fSerifLoader.item
            readonly property string nunitoFam: nunitoFont && nunitoFont.status === FontLoader.Ready ? nunitoFont.name : "Nunito"
            readonly property string serifFam: serifFont && serifFont.status === FontLoader.Ready ? serifFont.name : "Noto Serif Display"
            SettingsControls.SLabel { t: pal; text: I18n.tr("Clock"); font.weight: Font.DemiBold; topPadding: 6 }
            SettingsControls.SCard {
                t: pal
                // live preview: the real clock with the settings below, on the wallpaper
                Item {
                    width: parent.width; height: 206
                    Rectangle {
                        id: ckPrev
                        anchors.fill: parent; anchors.margins: 12
                        radius: 10; clip: true
                        color: "#3E3530"
                        readonly property var b: root.bar
                        readonly property bool big: !b || b.lockClockScope !== "never"
                        readonly property real inten: b ? b.lockClockIntensity : 0.6
                        readonly property color tint: b ? b.lockClockTint : "#FFFFFF"
                        readonly property bool solid: !!b && b.lockClockMaterial === "solid"
                        readonly property string fam: b && b.lockClockFont === "serif" ? lockPane.serifFam
                                                      : (b && b.lockClockFont === "inter" ? "Open Runde" : lockPane.nunitoFam)
                        readonly property int wght: b ? b.lockClockWeight : 680
                        Image {
                            anchors.fill: parent
                            source: FileUrl.fromPath(root.wallpaperFor(prefsWindow.glassMon))
                            sourceSize.width: 640
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true
                        }
                        Rectangle { anchors.fill: parent; color: Qt.rgba(0, 0, 0, 0.18) }
                        Column {
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: ckPrev.big ? 14 : (ckPrev.height - height) / 2
                            Behavior on y { NumberAnimation { duration: 450; easing.type: Easing.OutCubic } }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: I18n.locale().toString(lockPane.clockNow, ckPrev.b && ckPrev.b.lockClockDate === "short" ? I18n.tr("ddd MMM d") : I18n.tr("dddd, MMMM d"))
                                      + (ckPrev.big ? "" : "  " + lockPane.clockStr)
                                color: Qt.rgba(1, 1, 1, 0.92)
                                font.family: ckPrev.fam; font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: lockPane.clockStr
                                height: ckPrev.big ? implicitHeight : 0
                                opacity: ckPrev.big ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: 450; easing.type: Easing.OutCubic } }
                                font.family: Fonts.forWeight(Math.max(100, Math.min(900, ckPrev.wght)), ckPrev.fam); font.pixelSize: 104
                                font.weight: Math.max(100, Math.min(900, ckPrev.wght))
                                font.variableAxes: ({ "wght": ckPrev.wght })
                                font.letterSpacing: ckPrev.wght < 330 ? 0 : -1
                                // Solid = vibrancy (brightness slider), Glass = a clear body with a lit rim (clear → frosted)
                                color: Qt.rgba(ckPrev.tint.r, ckPrev.tint.g, ckPrev.tint.b, ckPrev.solid ? 0.5 + 0.45 * ckPrev.inten : 0.1 + 0.5 * ckPrev.inten)
                                style: ckPrev.solid ? Text.Normal : Text.Outline
                                styleColor: Qt.rgba(ckPrev.tint.r, ckPrev.tint.g, ckPrev.tint.b, 0.85)
                                Behavior on color { ColorAnimation { duration: 300 } }
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Show large clock")
                    SPopUp {
                        t: pal; width: 270
                        model: [I18n.tr("Never"), I18n.tr("On Lock Screen"), I18n.tr("On Screen Saver and Lock Screen")]
                        readonly property var ids: ["never", "lock", "both"]
                        current: Math.max(0, ids.indexOf(root.bar ? root.bar.lockClockScope : "both"))
                        onPicked: i => { if (root.bar) root.bar.lockClockScope = ids[i]; }
                    }
                }
                // preset tiles
                Item {
                    width: parent.width; height: presetRow.height + 18
                    Row {
                        id: presetRow
                        // all five side by side: at 92 px the last one wrapped into a line of its own
                        readonly property real tileSize: Math.min(92, Math.floor((parent.width - 28 - 4 * spacing) / 5))
                        anchors.centerIn: parent
                        spacing: 10
                        Repeater {
                            model: [
                                { id: "glass",   name: "Glass",   fam: lockPane.nunitoFam, w: 680, tall: false, liquid: false },
                                { id: "classic", name: "Classic", fam: lockPane.nunitoFam,             w: 640, tall: false, liquid: false },
                                { id: "serif",   name: "Serif",   fam: lockPane.serifFam, w: 560, tall: false, liquid: false },
                                { id: "liquid",  name: "Liquid",  fam: lockPane.nunitoFam, w: 560, tall: false, liquid: true },
                                { id: "thin",    name: "Thin",    fam: lockPane.nunitoFam,             w: 220, tall: false, liquid: true }
                            ]
                            delegate: Column {
                                id: tile
                                required property var modelData
                                readonly property bool sel: root.bar && root.bar.lockClockStyle === modelData.id
                                spacing: 6
                                Rectangle {
                                    width: presetRow.tileSize; height: width; radius: 14
                                    gradient: Gradient {
                                        GradientStop { position: 0; color: "#8C7A6B" }
                                        GradientStop { position: 1; color: "#3E3530" }
                                    }
                                    border.width: tile.sel ? 3 : 0; border.color: pal.accent
                                    Behavior on border.width { NumberAnimation { duration: 160 } }
                                    Text {
                                        anchors.centerIn: parent
                                        textFormat: Text.PlainText
                                        text: lockPane.clockStr
                                        font.family: Fonts.forWeight(Math.max(100, Math.min(900, tile.modelData.w)), tile.modelData.fam); font.pixelSize: tile.modelData.tall ? 40 : 30
                                        font.weight: Math.max(100, Math.min(900, tile.modelData.w))
                                        font.variableAxes: ({ "wght": tile.modelData.w })
                                        color: tile.modelData.liquid ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(1, 1, 1, 0.78)
                                        style: tile.modelData.liquid ? Text.Outline : Text.Normal
                                        styleColor: Qt.rgba(1, 1, 1, 0.85)
                                    }
                                    MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.applyLockClockPreset(tile.modelData.id) }
                                }
                                Text { anchors.horizontalCenter: parent.horizontalCenter; textFormat: Text.PlainText; text: I18n.tr(tile.modelData.name); color: tile.sel ? pal.accent : pal.text; font.family: root.fontForWeight((tile.sel ? Font.DemiBold : Font.Normal), pal.fam); font.pixelSize: 12; font.weight: tile.sel ? Font.DemiBold : Font.Normal }
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Font")
                    SPopUp {
                        t: pal
                        model: ["Rounded", "Serif", "Default"]
                        readonly property var ids: ["rounded", "serif", "inter"]
                        current: Math.max(0, ids.indexOf(root.bar ? root.bar.lockClockFont : "rounded"))
                        onPicked: i => { if (root.bar) { root.bar.lockClockFont = ids[i]; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Weight")
                    SettingsControls.SSlider {
                        t: pal; resetValue: 680; width: 220; from: 100; to: 1000; stepSize: 10
                        leftLabel: I18n.tr("Thin"); rightLabel: I18n.tr("Heavy")
                        value: root.bar ? root.bar.lockClockWeight : 680
                        onMoved: v => { if (root.bar) { root.bar.lockClockWeight = Math.round(v); root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Style")
                    subtitle: I18n.tr("Solid glows with a hint of the wallpaper; Glass is Liquid Glass that catches the light")
                    SettingsControls.SSegmented {
                        t: pal; model: ["Solid", "Glass"]; segWidth: 80
                        current: root.bar && root.bar.lockClockMaterial === "solid" ? 0 : 1
                        onPicked: i => { if (root.bar) { root.bar.lockClockMaterial = i === 0 ? "solid" : "glass"; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Brightness") : I18n.tr("Glass")
                    SettingsControls.SSlider {
                        t: pal; resetValue: 0.6; width: 220; from: 0; to: 1
                        leftLabel: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Subtle") : I18n.tr("Clear")
                        rightLabel: root.bar && root.bar.lockClockMaterial === "solid" ? I18n.tr("Bright") : I18n.tr("Frosted")
                        value: root.bar ? root.bar.lockClockIntensity : 0.6
                        onMoved: v => { if (root.bar) { root.bar.lockClockIntensity = v; root.bar.lockClockStyle = "custom"; } }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Color")
                    Row {
                        spacing: 8
                        Repeater {
                            model: ["#FFFFFF", "#FFE7C2", "#FFC2D6", "#D9C8FF", "#BFE3FF", "#C6F2D6", "#FFF3A8"]
                            delegate: Rectangle {
                                required property string modelData
                                readonly property bool sel: root.bar && root.bar.lockClockTint.toUpperCase() === modelData
                                width: 22; height: 22; radius: 11
                                color: modelData
                                border.width: sel ? 2.5 : 1
                                border.color: sel ? pal.accent : Qt.rgba(0, 0, 0, 0.2)
                                scale: swMa.pressed ? 0.88 : 1
                                Behavior on scale { NumberAnimation { duration: 200; easing.type: Easing.OutQuint } }
                                MouseArea { id: swMa; anchors.fill: parent; anchors.margins: -3; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.lockClockTint = parent.modelData }
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Date")
                    SettingsControls.SSegmented {
                        t: pal; model: ["Friday, October 16", "Fri Oct 16"]; segWidth: 130
                        current: root.bar && root.bar.lockClockDate === "short" ? 1 : 0
                        onPicked: i => { if (root.bar) { root.bar.lockClockDate = i === 1 ? "short" : "long"; root.bar.lockClockStyle = "custom"; } }
                    }
                }
            }
            Row {
                spacing: 8
                // a 6-second look at the lock screen (no real lock) with the settings above
                SettingsControls.SButton {
                    t: pal; text: I18n.tr("Preview"); enabled: !!root.bar
                    onClicked: {
                        if (!root.bar) return;
                        var b = root.bar;
                        var cfg = JSON.stringify({ f: b.lockClockFont, w: b.lockClockWeight, m: b.lockClockMaterial, i: b.lockClockIntensity, c: b.lockClockTint, d: b.lockClockDate, s: b.lockClockScope });
                        Quickshell.execDetached(["sh", "-c", "MACLOCK_PREVIEW=1 MACLOCK_CLOCK=\"$1\" timeout 6 qs -c MacLock >/dev/null 2>&1", "sh", cfg]);
                    }
                }
                SettingsControls.SButton { t: pal; text: I18n.tr("Lock Screen Now"); onClicked: { prefsWindow.visible = false; Quickshell.execDetached(["sh", "-c", "exec sh \"$HOME/.config/quickshell/MacLock/lock-via-ipc.sh\""]); } }
            }
        }
    }

    // ── Sound ──
    Component {
        id: paneSound
        Column {
            id: sndPane
            spacing: 10
            readonly property var outs: prefsWindow.omValues(Pipewire.nodes).filter(function (n) { return n.isSink && !n.isStream && n.audio; })
            readonly property var ins: prefsWindow.omValues(Pipewire.nodes).filter(function (n) { return !n.isSink && !n.isStream && n.audio && (n.name || "").indexOf("monitor") < 0; })
            readonly property var src: Pipewire.defaultAudioSource
            PwObjectTracker { objects: [Pipewire.defaultAudioSink, Pipewire.defaultAudioSource] }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Play user interface sound effects")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.uiSounds : true; onToggled: v => { if (root.bar) root.bar.uiSounds = v; } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Switch to Bluetooth audio when it connects")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.btAudioAutoSwitch : true; onToggled: v => { if (root.bar) root.bar.btAudioAutoSwitch = v; } }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Output") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Output volume")
                    SettingsControls.SSlider { t: pal; resetValue: 0.5; value: root.bar ? (root.bar.muted ? 0 : root.bar.volume) : 0; onMoved: v => { if (root.bar) root.bar.setVolume(v); } }
                }
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Mute")
                    SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.muted : false; onToggled: v => { if (root.bar && root.bar.muted !== v) root.bar.toggleMute(); } }
                }
                Repeater {
                    model: sndPane.outs
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: modelData.description || modelData.nickname || modelData.name
                        id: devRowSink
                        readonly property bool cur: Pipewire.defaultAudioSink === modelData
                        subtitle: cur ? I18n.tr("Selected") : ""
                        SettingsControls.SButton { t: pal; text: devRowSink.cur ? I18n.tr("In Use") : I18n.tr("Use"); onClicked: Pipewire.preferredDefaultAudioSink = devRowSink.modelData }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Input") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal; title: I18n.tr("Input volume")
                    SettingsControls.SSlider { t: pal; resetValue: 1.0; value: sndPane.src && sndPane.src.audio ? sndPane.src.audio.volume : 0; onMoved: v => { if (sndPane.src && sndPane.src.audio) sndPane.src.audio.volume = v; } }
                }
                Repeater {
                    model: sndPane.ins
                    delegate: SettingsControls.SRow {
                        required property var modelData
                        t: pal
                        title: modelData.description || modelData.nickname || modelData.name
                        id: devRowSource
                        readonly property bool cur: Pipewire.defaultAudioSource === modelData
                        subtitle: cur ? I18n.tr("Selected") : ""
                        SettingsControls.SButton { t: pal; text: devRowSource.cur ? I18n.tr("In Use") : I18n.tr("Use"); onClicked: Pipewire.preferredDefaultAudioSource = devRowSource.modelData }
                    }
                }
            }
        }
    }

    // ── Transcription (local, on-device) ──
    Component {
        id: paneTranscribe
        Column {
            id: txPane
            spacing: 10
            readonly property var bar: root.bar
            function clockText(secs) {
                var total = Math.max(0, Math.floor(secs || 0));
                var m = Math.floor(total / 60), s = total % 60;
                return m + ":" + (s < 10 ? "0" : "") + s;
            }
            readonly property string status: !bar ? ""
                : bar.txState === "recording" ? I18n.tr("Recording") + "  " + clockText(bar.txSecs)
                : bar.txState === "transcribing" ? I18n.tr("Transcribing\u2026")
                : bar.txState === "summarizing" ? I18n.tr("Summarizing\u2026")
                : bar.txTranscript !== "" ? I18n.tr("Ready")
                : I18n.tr("Idle")

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Live Transcription")
                    subtitle: txPane.status + (bar && bar.txAvailable ? "" : "  \u00b7  " + I18n.tr("transcribe.cpp or the Cohere model was not found"))
                    Row {
                        spacing: 8
                        SettingsControls.SButton {
                            t: pal
                            text: bar && bar.txState === "recording" ? I18n.tr("Stop") : I18n.tr("Record")
                            onClicked: { if (bar) bar.txToggle(); }
                        }
                        SettingsControls.SButton {
                            t: pal
                            text: I18n.tr("Transcripts")
                            onClicked: { if (bar && bar.txDir !== "") Quickshell.execDetached(["xdg-open", bar.txDir]); }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show in Menu Bar")
                    subtitle: I18n.tr("Compact waveform pill in Live Activities; while recording it carries the timer and a stop button")
                    SettingsControls.SSwitch { t: pal; checked: bar ? bar.txEnabled : true; onToggled: v => { if (bar) bar.txEnabled = v; } }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Capture") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Audio Source")
                    subtitle: I18n.tr("Microphone for voice notes and dictation, System Audio for call recaps")
                    SettingsControls.SSegmented {
                        t: pal
                        readonly property var codes: ["mic", "system"]
                        model: [I18n.tr("Microphone"), I18n.tr("System Audio")]
                        segWidth: 112
                        current: codes.indexOf(bar ? bar.txSource : "mic")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txSource = codes[i]; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Mode")
                    subtitle: I18n.tr("Dictation copies the transcript to the clipboard; Notes saves it and offers a summary")
                    SettingsControls.SSegmented {
                        t: pal
                        readonly property var codes: ["dictation", "note"]
                        model: [I18n.tr("Dictation"), I18n.tr("Note + Summary")]
                        segWidth: 112
                        current: codes.indexOf(bar ? bar.txMode : "note")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txMode = codes[i]; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Language")
                    subtitle: I18n.tr("Automatic detects German, English and Denglisch")
                    SettingsControls.SSegmented {
                        t: pal
                        readonly property var codes: ["auto", "de", "en"]
                        model: [I18n.tr("Automatic"), "DE", "EN"]
                        segWidth: 84
                        current: codes.indexOf(bar ? bar.txLanguage : "auto")
                        onPicked: i => { if (bar && bar.txState !== "recording") bar.txLanguage = codes[i]; }
                    }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Dictation") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Paste automatically")
                    subtitle: I18n.tr("Type the finished transcript into the focused window (needs wtype or ydotool)")
                    SettingsControls.SSwitch { t: pal; checked: bar ? bar.txAutoPaste : false; onToggled: v => { if (bar) bar.txAutoPaste = v; } }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Models") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Ultra-fast Nano model")
                    subtitle: I18n.tr("Cohere Transcribe 2.0 Nano: about 2.7\u00d7 faster and 2.5\u00d7 smaller, slightly less accurate on Denglisch")
                    SettingsControls.SSwitch { t: pal; checked: bar ? bar.txNano : false; onToggled: v => { if (bar) bar.txNano = v; } }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Model paths")
                    subtitle: bar && bar.txModel !== "" ? bar.txModel : I18n.tr("Set MACSHELL_TRANSCRIBE_MODEL and MACSHELL_SUMMARY_MODEL")
                }
            }

            SettingsControls.SLabel {
                t: pal
                text: I18n.tr("Everything runs locally on the CPU through transcribe.cpp and llama.cpp. No audio leaves this computer. The transcript is saved under ~/.local/share/macshell/transcripts/.")
            }
        }
    }
}
