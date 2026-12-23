// Expanded media island: cover, seek bar, shuffle / repeat, player switcher and playlists. Opened from BarMediaIsland.
import QtQuick
import QtQuick.Effects
import QtQml
import Quickshell
import Quickshell.Io
import Quickshell.Services.Mpris
import "shared/FileUrl.js" as FileUrl
import "shared/I18n.js" as I18n
import "MenuBar.js" as MenuBar

Item {
    id: med
    property var barRef: null
    property var uiRef: null
    property var palRef: null
    property var pill: null             // the island Loader in MacBarScreen
    property var popLoader: null
    z: 10

    readonly property var p: barRef.islandPlayer
    readonly property bool playing: !!p && p.isPlaying
    readonly property var choices: barRef.players.filter(function (o) { return o.playbackState !== MprisPlaybackState.Stopped; })
    readonly property string bus: p ? p.dbusName : ""
    readonly property bool latchOn: uiRef.pop === "media" && popLoader.status === Loader.Ready
    property real mx: 0
    property real srcW: 300
    onLatchOnChanged: if (latchOn) { mx = uiRef.menuX; srcW = Math.max(60, pill.fit.w); }
    onPChanged: if (!p && latchOn) uiRef.pop = ""

    // ── what the player can do ──
    readonly property bool canShuffle: !!p && p.canControl && p.shuffleSupported
    readonly property bool canLoop: !!p && p.canControl && p.loopSupported
    readonly property int loop: canLoop ? p.loopState : MprisLoopState.None
    readonly property real len: MenuBar.mediaLength(p && p.lengthSupported ? p.length : 0)
    readonly property real pos: p && p.positionSupported ? Math.max(0, Math.min(len, p.position)) : 0
    readonly property bool canSeek: len > 0 && !!p && p.canSeek && p.positionSupported
    // MPRIS does not push the position
    Timer { interval: 1000; repeat: true; triggeredOnStart: true; running: med.latchOn && med.playing && med.len > 0; onTriggered: med.p.positionChanged() }

    // ── playlists the player itself offers (org.mpris.MediaPlayer2.Playlists), asked for once per opening and player ──
    property var ownLists: []
    onBusChanged: ownLists = []
    readonly property var quickLists: barRef.quickPlaylists.filter(function (e) { return MenuBar.webUrl(e.url) !== ""; })
    Instantiator {
        model: med.latchOn && med.bus !== "" ? [med.bus] : []
        delegate: Process {
            required property string modelData
            command: ["busctl", "--user", "--json=short", "--timeout=2", "call", modelData, "/org/mpris/MediaPlayer2",
                      "org.mpris.MediaPlayer2.Playlists", "GetPlaylists", "uusb", "0", "100", "Alphabetical", "false"]
            running: true
            stdout: StdioCollector { onStreamFinished: med.ownLists = MenuBar.parsePlaylists(text) }
            stderr: StdioCollector { }
        }
    }
    function openList(e) {
        if (e.id) Quickshell.execDetached(["busctl", "--user", "call", med.bus, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Playlists", "ActivatePlaylist", "o", e.id]);
        else { Quickshell.execDetached(["xdg-open", MenuBar.webUrl(e.url)]); uiRef.pop = ""; }
    }

    // ── morph out of the pill, as in WeatherPopover ──
    readonly property real ps: barRef.barPopupScale
    readonly property real fullW: 320
    readonly property real fullH: col.height + 28
    readonly property real srcH: 24 * pill.s
    readonly property real srcX: mx - srcW / 2
    readonly property real srcY: Math.max(0, (barRef.barH - srcH) / 2)
    readonly property real dstX: Math.max(6, Math.min(uiRef.width - fullW * ps - 8, mx - fullW * ps / 2))
    readonly property real dstY: barRef.barH + 6
    Spring { id: openS; target: med.latchOn ? 1 : 0; response: med.latchOn ? 0.3 : 0.2; epsilon: med.latchOn ? 0.001 : 0.02; animated: !barRef.reduceMotion }
    readonly property real openT: openS.value
    readonly property real t: Math.max(0, Math.min(1, openT))
    readonly property real contentT: Math.max(0, Math.min(1, (openT - 0.28) / 0.55))
    readonly property real cornerR: Math.min(24, 12 + 12 * t)
    width: (srcW + (fullW * ps - srcW) * openT) / ps
    height: (srcH + (fullH * ps - srcH) * openT) / ps
    x: srcX + (dstX - srcX) * openT
    y: srcY + (dstY - srcY) * openT
    opacity: Math.min(1, t * 4)
    visible: openT > 0.002
    scale: ps
    transformOrigin: Item.TopLeft
    readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
    layer.enabled: morphing
    layer.smooth: true
    layer.effect: MultiEffect { blurEnabled: true; blurMax: 48; blur: Math.pow(1 - med.t, 1.3) * 0.9; autoPaddingEnabled: true }

    PopGlassCtx { barCtx: barRef; id: medGlass; pop: med; frame: uiRef; source: uiRef.glassSrc; fullW: med.fullW; fullH: med.fullH }
    GGlass { anchors.fill: parent; gx: medGlass.ctx; cornerR: med.cornerR; thickness: 22; shadowAmt: 0; flatInner: 1 }
    MenuBorder { z: 2; anchors.fill: parent; cornerR: med.cornerR; dark: medGlass.ctx.dark; tint: medGlass.ctx.borderTint; amount: 1 }
    MouseArea { anchors.fill: parent }      // clicks inside don't close the popover

    component Label: Text {
        required property var o
        property int weight: Font.Normal
        width: parent.width
        elide: Text.ElideRight
        textFormat: Text.PlainText
        color: o.palRef.fg
        font.family: o.barRef.fontForWeight(weight, o.palRef.fam)
        font.weight: weight
        font.pixelSize: 12
    }

    Item {
        anchors.fill: parent
        anchors.margins: 1
        clip: true
        Item {
            x: -1; y: -1 + 10 * (1 - med.contentT)
            width: med.fullW; height: med.fullH
            opacity: med.contentT
            Column {
                id: col
                x: 14; y: 14
                width: med.fullW - 28
                spacing: 12

                Item {
                    width: parent.width; height: 84
                    PlayerArt {
                        width: 84; height: 84; r: 10
                        wd: ({ artSrc: med.p ? FileUrl.fromPathOrUrl(med.p.trackArtUrl) : "" })
                    }
                    Column {
                        x: 98; width: parent.width - x
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 2
                        Label { o: med
                            text: med.p ? (med.p.trackTitle || med.p.identity) : ""
                            font.pixelSize: 15; weight: Font.DemiBold
                            wrapMode: Text.Wrap; maximumLineCount: 2
                        }
                        Label { o: med; visible: text !== ""; text: med.p ? med.p.trackArtist : ""; font.pixelSize: 13; color: palRef.fg2 }
                        Label { o: med; visible: text !== ""; text: med.p ? med.p.trackAlbum : ""; color: palRef.fg2 }
                        Label { o: med; visible: med.choices.length < 2 && !!med.p && med.p.trackTitle !== ""; text: med.p ? med.p.identity : ""; font.pixelSize: 11; color: palRef.fg2 }
                    }
                }

                Flow {      // player switcher
                    id: switcher
                    visible: med.choices.length > 1
                    width: parent.width
                    spacing: 6
                    Repeater {
                        model: switcher.visible ? med.choices : []
                        delegate: Rectangle {
                            id: chip
                            required property var modelData
                            readonly property bool cur: modelData === med.p
                            readonly property bool twin: med.choices.filter(function (o) { return o.identity === chip.modelData.identity; }).length > 1
                            width: Math.min(140, chipT.implicitWidth + 30); height: 24; radius: 12
                            color: cur ? palRef.fg : (chipMa.containsMouse ? palRef.btnHover : palRef.btnOff)
                            Rectangle {
                                x: 10; width: 6; height: 6; radius: 3
                                anchors.verticalCenter: parent.verticalCenter
                                color: chip.modelData.isPlaying ? "#30D158" : (chip.cur ? palRef.content : palRef.fg3)
                                opacity: chip.modelData.isPlaying ? 1 : 0.5
                            }
                            Label { o: med
                                id: chipT
                                x: 21; width: parent.width - 30
                                anchors.verticalCenter: parent.verticalCenter
                                text: chip.twin && chip.modelData.trackTitle ? chip.modelData.trackTitle : chip.modelData.identity
                                color: chip.cur ? palRef.content : palRef.fg
                                font.pixelSize: 11; weight: Font.Medium
                            }
                            MouseArea {
                                id: chipMa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: barRef.playerPick = MenuBar.playerPickFor(barRef.players, chip.modelData.dbusName)
                            }
                        }
                    }
                }

                Item {      // seek bar; read-only when the player cannot seek
                    id: seek
                    visible: med.len > 0
                    width: parent.width; height: 26
                    property real drag: -1
                    readonly property real frac: drag >= 0 ? drag : (med.len > 0 ? med.pos / med.len : 0)
                    readonly property bool hot: med.canSeek && (seekMa.containsMouse || seekMa.pressed)
                    Rectangle {
                        id: track
                        width: parent.width; height: seek.hot ? 7 : 5; radius: height / 2
                        y: 5 - height / 2
                        color: palRef.track
                        Behavior on height { NumberAnimation { duration: 120 } }
                        Rectangle { width: Math.max(parent.height, parent.width * seek.frac); height: parent.height; radius: parent.radius; color: palRef.fg; opacity: med.canSeek ? 0.9 : 0.5 }
                    }
                    Label { o: med; y: 12; text: MenuBar.mediaTime(seek.frac * med.len); font.pixelSize: 11; font.features: ({ "tnum": 1 }); color: palRef.fg2 }
                    Label { o: med; y: 12; horizontalAlignment: Text.AlignRight; text: "-" + MenuBar.mediaTime(med.len - Math.floor(seek.frac * med.len)); font.pixelSize: 11; font.features: ({ "tnum": 1 }); color: palRef.fg2 }
                    MouseArea {
                        id: seekMa
                        x: -4; y: -6; width: parent.width + 8; height: 22
                        enabled: med.canSeek
                        hoverEnabled: true
                        preventStealing: true
                        function at(mx) { return Math.max(0, Math.min(1, (mx - 4) / seek.width)); }
                        onPressed: ev => seek.drag = at(ev.x)
                        onPositionChanged: ev => { if (pressed) seek.drag = at(ev.x); }
                        onReleased: { if (med.canSeek && seek.drag >= 0) med.p.position = seek.drag * med.len; seek.drag = -1; }
                        onCanceled: seek.drag = -1
                    }
                }

                Item {
                    id: transport
                    width: parent.width; height: 46
                    readonly property var btnCtx: ({ dark: palRef.dark, fam: palRef.fam, hasPlayer: med.p !== null, preview: false, editing: false })
                    readonly property string tip: shuffleB.hovered && !med.canShuffle ? I18n.tr("This player has no shuffle control")
                                                : (repeatB.hovered && !med.canLoop ? I18n.tr("This player has no repeat control") : "")
                    MediaIslandBtn {
                        id: shuffleB
                        x: 0; width: 34; height: 34; gw: 18; gh: 18
                        anchors.verticalCenter: parent.verticalCenter
                        wd: transport.btnCtx; kind: "shuffle"; label: I18n.tr("Shuffle")
                        enabledBtn: med.canShuffle
                        on: med.canShuffle && med.p.shuffle
                        col: on ? palRef.accent : palRef.fg
                        onClicked: med.p.shuffle = !med.p.shuffle
                    }
                    Row {
                        anchors.centerIn: parent
                        spacing: 10
                        MediaIslandBtn {
                            width: 40; height: 40; gw: 24; gh: 24
                            anchors.verticalCenter: parent.verticalCenter
                            wd: transport.btnCtx; col: palRef.fg; kind: "prev"; label: I18n.tr("Previous Track")
                            enabledBtn: !!med.p && med.p.canGoPrevious
                            onClicked: med.p.previous()
                        }
                        MediaIslandBtn {
                            width: 46; height: 46; gw: 20; gh: 20
                            wd: transport.btnCtx; col: palRef.content; disc: palRef.fg
                            kind: med.playing ? "pause" : "play"; label: med.playing ? I18n.tr("Pause") : I18n.tr("Play")
                            enabledBtn: !!med.p && med.p.canTogglePlaying
                            onClicked: barRef.toggleIslandPlayer()
                        }
                        MediaIslandBtn {
                            width: 40; height: 40; gw: 24; gh: 24
                            anchors.verticalCenter: parent.verticalCenter
                            wd: transport.btnCtx; col: palRef.fg; kind: "next"; label: I18n.tr("Next Track")
                            enabledBtn: !!med.p && med.p.canGoNext
                            onClicked: med.p.next()
                        }
                    }
                    MediaIslandBtn {
                        id: repeatB
                        x: parent.width - width; width: 34; height: 34; gw: 18; gh: 18
                        anchors.verticalCenter: parent.verticalCenter
                        wd: transport.btnCtx; kind: "repeat"; label: I18n.tr("Repeat")
                        enabledBtn: med.canLoop
                        on: med.loop !== MprisLoopState.None
                        badge: med.loop === MprisLoopState.Track ? "1" : ""
                        col: on ? palRef.accent : palRef.fg
                        onClicked: med.p.loopState = med.loop === MprisLoopState.None ? MprisLoopState.Playlist
                                                   : (med.loop === MprisLoopState.Playlist ? MprisLoopState.Track : MprisLoopState.None)
                    }
                }

                Rectangle { width: parent.width; height: 1; color: palRef.sep }

                Column {
                    id: lists
                    readonly property bool own: med.ownLists.length > 0
                    width: parent.width
                    spacing: 4
                    Item {
                        width: parent.width; height: 24
                        Label { o: med; width: parent.width - 28; anchors.verticalCenter: parent.verticalCenter; text: lists.own ? I18n.tr("Playlists") : I18n.tr("Quick Playlists"); weight: Font.DemiBold; color: palRef.fg2 }
                        Rectangle {
                            visible: !lists.own
                            x: parent.width - width; width: 24; height: 24; radius: 12
                            color: addMa.containsMouse ? palRef.hover : "transparent"
                            Rectangle { anchors.centerIn: parent; width: 11; height: 1.6; radius: 0.8; color: palRef.fg }
                            Rectangle { anchors.centerIn: parent; width: 1.6; height: 11; radius: 0.8; color: palRef.fg }
                            Accessible.role: Accessible.Button
                            Accessible.name: I18n.tr("Edit quick playlists")
                            MouseArea { id: addMa; anchors.fill: parent; hoverEnabled: true; onClicked: { uiRef.pop = ""; barRef.openSettings("menubar"); } }
                        }
                    }
                    Flickable {
                        width: parent.width
                        height: Math.min(contentHeight, 150)
                        contentHeight: rows.height
                        interactive: contentHeight > height
                        clip: interactive
                        boundsBehavior: Flickable.StopAtBounds
                        Column {
                            id: rows
                            width: parent.width
                            Repeater {
                                model: lists.own ? med.ownLists : med.quickLists
                                delegate: Item {
                                    id: listRow
                                    required property var modelData
                                    width: rows.width; height: 30
                                    Rectangle { anchors.fill: parent; radius: 8; color: palRef.hover; visible: rowMa.containsMouse }
                                    Glyph { x: 8; width: 14; height: 14; anchors.verticalCenter: parent.verticalCenter; kind: lists.own ? "note" : "globe"; color: palRef.fg2 }
                                    Label { o: med; x: 30; width: parent.width - 38; anchors.verticalCenter: parent.verticalCenter; text: listRow.modelData.name || listRow.modelData.url; font.pixelSize: 13 }
                                    MouseArea { id: rowMa; anchors.fill: parent; hoverEnabled: true; onClicked: med.openList(listRow.modelData) }
                                }
                            }
                        }
                    }
                    Label { o: med
                        visible: !lists.own
                        text: I18n.tr("This player doesn't share its playlists with the system. These links open in your browser.")
                        wrapMode: Text.Wrap; elide: Text.ElideNone
                        font.pixelSize: 11; color: palRef.fg2
                    }
                }
            }

            Rectangle {     // why shuffle / repeat are greyed out
                id: tipBox
                z: 5
                visible: opacity > 0
                opacity: transport.tip !== "" ? 1 : 0
                Behavior on opacity { SequentialAnimation { PauseAnimation { duration: transport.tip !== "" ? 350 : 0 } NumberAnimation { duration: 120 } } }
                property string shownTip: ""
                Connections { target: transport; function onTipChanged() { if (transport.tip !== "") tipBox.shownTip = transport.tip; } }
                anchors.horizontalCenter: parent.horizontalCenter
                y: col.y + transport.y + transport.height + 4
                width: tipT.implicitWidth + 20; height: 24; radius: 12
                color: palRef.dark ? Qt.rgba(0.17, 0.17, 0.19, 0.96) : Qt.rgba(0.98, 0.98, 0.99, 0.96)
                border.width: 1
                border.color: palRef.dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                Label { o: med; id: tipT; anchors.centerIn: parent; width: implicitWidth; text: tipBox.shownTip; weight: Font.Medium }
            }
        }
    }
}
