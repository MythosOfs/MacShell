// macOS Tahoe "Now Playing" widget (MPRIS: Spotify, Firefox, mpv, VLC, ...).
//   size:  "small"  – art, play / pause, title + scrolling artist line
//          "medium" – the wide Now Playing card: art, title, scrolling subtitle, waves, progress + times, shuffle / back / play / forward / repeat
//          "large"  – the same card, taller, with big artwork
//   Everything is drawn in "reference units" (RU): the wide card scales to the shell's 358 x 168 Medium footprint.
//   style: "light"  – plain light card (same face as the Clock widget), dark text
//          "dark"   – plain dark card (same face as the Clock widget), white text
//          "liquid" – normal Liquid Glass (Appearance sliders), exactly like the Clock / Calendar / Weather widgets
//
// The light and dark cards take their colour from the artwork (a pale / deep version of it). The liquid card never does.
//
// This file only draws. MacWidgets.qml owns the MPRIS player and feeds the data properties; the buttons emit
// togglePlaying() / nextTrack() / previousTrack().
import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "MenuBar.js" as MenuBar
import "shared"

Item {
    id: w

    // ── look ──
    property string style: "dark"            // "light" | "dark" | "liquid"
    property string size: "small"
    property real scaleF: 1.0
    property real contentScale: 1.0          // scales art / text / buttons; the card itself keeps the widget's full size
    property string fam: "Open Runde"
    property real screenX: x
    property real screenY: y
    property bool preview: false             // inside the Settings gallery: sample data, no wallpaper, not clickable
    property bool editing: false

    // ── data (from MacWidgets) ──
    property bool hasPlayer: false
    property string title: ""
    property string artist: ""
    property string album: ""
    property string artUrl: ""
    property bool playing: false
    property real position: 0                // seconds
    property real length: 0                  // seconds (0 = unknown)
    // ── background resource throttling / occlusion (macOS App Nap) ──
    property bool desktopCovered: false
    property bool appFocused: false
    readonly property bool isHovered: hoverHandler.hovered
    readonly property bool occluded: (desktopCovered || appFocused) && !isHovered && !editing

    HoverHandler { id: hoverHandler }

    property real livePos: position
    property real liveAt: Date.now()
    onPositionChanged: { livePos = position; liveAt = Date.now(); }
    // only run the 40 ms karaoke tick when synced lyrics are actually shown, playing, and unoccluded.
    readonly property bool lyricsTickActive: w.visible && w.playing && w.lyricsView && w.lyricsSynced && w.lyrics.length > 0 && !w.occluded && !w.preview
    Timer {
        id: lyricsTick
        interval: 40
        repeat: true
        running: w.lyricsTickActive
        onTriggered: {
            if (w.playing) {
                var delta = (Date.now() - w.liveAt) / 1000;
                w.livePos = w.position + delta;
            }
        }
    }
    readonly property real evalPos: w.lyricsTickActive ? w.livePos : w.position

    function resyncLyricsView() {
        if (w.playing) {
            var delta = (Date.now() - w.liveAt) / 1000;
            w.livePos = w.position + delta;
        }
        if (w.visible && !w.occluded && w.lyricsView && w.lyricsSynced) {
            Qt.callLater(() => {
                var idx = w.lyricIdx;
                if (idx >= 0 && typeof lyrList !== "undefined" && lyrList) {
                    lyrList.positionViewAtIndex(idx, ListView.Center);
                }
            });
        }
    }
    onOccludedChanged: if (!occluded) resyncLyricsView()
    onLyricsViewChanged: if (lyricsView) resyncLyricsView()
    onVisibleChanged: if (visible) resyncLyricsView()

    property bool shuffle: false
    property int loop: 0                     // 0 = off, 1 = repeat song, 2 = repeat all
    property bool canShuffle: true
    property bool canLoop: true

    property bool canSeek: false

    // lyrics (fetched by MacWidgets): [{ t: seconds (-1 = not synced), text: "..." }]
    property var lyrics: []
    property string lyricsState: "idle"      // idle | loading | ok | none
    property bool lyricsSynced: false
    property bool lyricsOn: false            // the lyrics view is open
    signal lyricsToggled(bool on)

    signal seek(real seconds)
    signal togglePlaying()
    signal nextTrack()
    signal previousTrack()
    signal toggleShuffle()
    signal cycleLoop()

    // ── liquid glass inputs (the Appearance sliders), same as the other widgets ──
    property bool glassReady: false
    property url shaderUrl: ""
    property url wallUrl: ""
    property string wallVideo: ""        // animated wallpaper to play behind the glass ("" = none / real-time glass off)
    property Item glassSource: null      // WidgetGlassSource shared by all glass widgets on this screen
    property Item sharedWall: null       // MacWidgets: the window's one screen-sized LiveWall, shown through WallCrop
    property real screenW: 1920
    property real screenH: 1080
    property real glassOpacity: 0.42
    property real glassBlur: 5
    property real glassLiquid: 1.0
    property real glassRim: 0.45
    property color borderTint: "#8A9AB5"      // Control Center border colour
    property real glassGrain: 0.03
    property bool darkGlass: true
    property color tintColor: "transparent"   // "Tinted" style: accent wash laid over the glass, under the content

    signal glassFailed()

    readonly property bool isSmall: size === "small"
    readonly property bool isMedium: size === "medium"
    readonly property bool isLarge: size === "large"

    // RU -> px. It follows the real size of the widget, so it still fits if the host stretches it.
    readonly property real k0: isSmall ? width / 202 : (isMedium ? height / 202 : width / 446)
    readonly property real k: contentScale * k0        // RU -> px for the contents
    readonly property real wr: width / k               // card size in RU: the layout stretches to fill the whole card
    readonly property real hr: height / k
    readonly property real radiusPx: 28 * scaleF * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1))

    width: (isSmall ? 158 : (isMedium ? 338 : 358)) * scaleF
           * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1.0))
    height: (isLarge ? 354 : 168) * scaleF

    readonly property bool glassOn: style === "liquid" && glassReady && !preview && wallUrl !== ""
    readonly property bool dark: style === "dark" || (style === "liquid" && darkGlass)
    readonly property real tint: Math.min(0.92, dark ? 0.06 + glassOpacity * 0.5 : 0.45 + glassOpacity * 0.9)

    // ───────────────────────── colours ─────────────────────────
    function fileUrl(p) { return FileUrl.fromPathOrUrl(p); }
    readonly property url artSrc: fileUrl(artUrl)

    function fa(a) { return dark ? Qt.rgba(1, 1, 1, a) : Qt.rgba(0, 0, 0, a); }
    readonly property color fg: fa(dark ? 0.90 : 0.86)          // title
    readonly property color fg2: fa(dark ? 0.52 : 0.50)         // subtitle, times
    readonly property color fgBtn: fa(dark ? 0.78 : 0.72)       // back / play / forward
    readonly property color fgDim: fa(dark ? 0.52 : 0.48)       // shuffle / repeat when off
    readonly property color trackCol: fa(dark ? 0.12 : 0.10)
    readonly property color fillCol: fa(dark ? 0.58 : 0.50)

    // ───────────────────────── artwork colour ─────────────────────────
    // The cover is drawn onto a tiny hidden canvas and averaged (saturated pixels count more, so a mostly-grey cover with
    // one bright subject still gives that colour). artH / artS are the hue and saturation of the result.
    property bool tintKnown: false
    property real tintH: 0
    property real tintS: 0
    Canvas {
        id: tintSampler
        width: 16; height: 16
        visible: false
        renderTarget: Canvas.Image
        property url want: w.artSrc
        property url loaded: ""
        property int tries: 0
        // A new cover always starts from scratch: the previous colour is dropped at once (never kept for the next song),
        // the previous image is unloaded, and a cover that is not on disk / downloaded yet is retried a few times.
        function startLoad() {
            if (String(loaded) !== "") { try { unloadImage(loaded); } catch (e) {} loaded = ""; }
            if (String(want) === "") { w.tintKnown = false; retry.stop(); return; }
            loaded = want;
            if (isImageLoaded(want)) requestPaint(); else { loadImage(want); retry.restart(); }
        }
        onWantChanged: { w.tintKnown = false; tries = 0; retry.stop(); startLoad(); }
        Component.onCompleted: startLoad()
        onImageLoaded: { retry.stop(); requestPaint(); }
        Timer {
            id: retry
            interval: 600
            // Canvas has no "load failed" signal: if the cover still is not loaded, try again (up to 8 times)
            onTriggered: { if (String(tintSampler.loaded) !== "" && !tintSampler.isImageLoaded(tintSampler.loaded) && ++tintSampler.tries <= 8) tintSampler.startLoad(); }
        }
        onPaint: {
            if (String(want) === "" || String(loaded) !== String(want) || !isImageLoaded(want)) return;
            var ctx = getContext("2d");
            ctx.clearRect(0, 0, 16, 16);
            ctx.drawImage(want, 0, 0, 16, 16);
            var d = ctx.getImageData(0, 0, 16, 16).data;
            var sr = 0, sg = 0, sb = 0, sw = 0;
            for (var i = 0; i < d.length; i += 4) {
                var r = d[i] / 255, g = d[i + 1] / 255, b = d[i + 2] / 255;
                var mx = Math.max(r, g, b), mn = Math.min(r, g, b);
                var wt = 0.05 + (mx - mn) * (mx - mn) * 4;           // favour saturated pixels
                sr += r * wt; sg += g * wt; sb += b * wt; sw += wt;
            }
            if (sw <= 0) { w.tintKnown = false; return; }
            var c = Qt.rgba(sr / sw, sg / sw, sb / sw, 1);
            w.tintH = c.hslHue < 0 ? 0 : c.hslHue;
            w.tintS = c.hslSaturation;
            w.tintKnown = true;
        }
    }
    readonly property bool faceTint: tintKnown && !preview && hasPlayer
    function tintFace(l, satMul) { return Qt.hsla(tintH, Math.min(0.7, tintS * satMul), l, 1); }

    // ───────────────────────── background ─────────────────────────
    // Light face
    Rectangle {
        anchors.fill: parent
        visible: w.style === "light"
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.faceTint ? w.tintFace(0.92, 0.85) : "#E9EAEB"; Behavior on color { ColorAnimation { duration: 400 } } }
            GradientStop { position: 0.55; color: w.faceTint ? w.tintFace(0.88, 0.85) : "#DFE0E2"; Behavior on color { ColorAnimation { duration: 400 } } }
            GradientStop { position: 1.0; color: w.faceTint ? w.tintFace(0.83, 0.85) : "#D6D7DA"; Behavior on color { ColorAnimation { duration: 400 } } }
        }
    }

    // Dark face
    Rectangle {
        anchors.fill: parent
        visible: w.style === "dark"
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.faceTint ? w.tintFace(0.29, 0.75) : "#38393D"; Behavior on color { ColorAnimation { duration: 400 } } }
            GradientStop { position: 0.55; color: w.faceTint ? w.tintFace(0.23, 0.75) : "#303135"; Behavior on color { ColorAnimation { duration: 400 } } }
            GradientStop { position: 1.0; color: w.faceTint ? w.tintFace(0.15, 0.75) : "#242529"; Behavior on color { ColorAnimation { duration: 400 } } }
        }
    }

    // Liquid fallback / gallery preview: frosted card
    Rectangle {
        anchors.fill: parent
        visible: w.style === "liquid" && !w.glassOn
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.dark ? Qt.rgba(0.22, 0.22, 0.25, 0.82) : Qt.rgba(1.0, 1.0, 1.0, 0.88) }
            GradientStop { position: 1.0; color: w.dark ? Qt.rgba(0.13, 0.13, 0.15, 0.82) : Qt.rgba(0.92, 0.92, 0.95, 0.88) }
        }
    }

    // Liquid Glass: wallpaper crop → blur → refraction shader (same maths as the Dock and the other widgets)
    // Shared screen wallpaper blur: one FBO for every glass widget (WidgetGlassSource).
    Loader {
        anchors.fill: parent
        active: w.glassOn && w.glassSource !== null
        sourceComponent: WidgetGlass {
            widget: w
            glassSource: w.glassSource
        }
    }
    Rectangle {
        anchors.fill: parent
        radius: w.radiusPx
        color: w.tintColor
        visible: w.tintColor.a > 0
    }

    // Control Center border (all styles)
    CornerBorder {
        z: 2
        anchors.fill: parent
        cornerR: w.radiusPx
        dark: w.dark
        tint: w.borderTint
        lineW: 0.8
    }

    // ───────────────────────── content ─────────────────────────
    readonly property bool noLength: hasPlayer && length <= 0      // live stream: no bar, no remaining time
    readonly property real progress: length > 0 ? Math.max(0, Math.min(1, position / length)) : 0
    // lyrics view is only for the wide cards (the small one has no room)
    readonly property bool lyricsView: lyricsOn && !isSmall
    // index of the line being sung (-1 = before the first line / not synced)
    readonly property int lyricIdx: {
        var L = lyrics;
        if (!lyricsSynced || !L || L.length === 0) return -1;
        var p = evalPos + 0.25, lo = 0, hi = L.length - 1, r = -1;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            if (L[mid].t <= p) { r = mid; lo = mid + 1; } else hi = mid - 1;
        }
        return r;
    }
    // while the bar is dragged (and a moment after, until the player reports the new position) show the dragged value
    property bool seeking: false
    property bool seekHold: false
    property real seekFrac: 0
    readonly property bool seekShown: seeking || seekHold
    readonly property real shownFrac: seekShown ? seekFrac : progress
    readonly property real shownPos: seekShown ? seekFrac * length : position
    Timer { id: seekHoldTimer; interval: 900; onTriggered: w.seekHold = false }
    readonly property string shownTitle: hasPlayer ? (title !== "" ? title : I18n.tr("Unknown Title")) : I18n.tr("Not Playing")
    readonly property string shownSub: hasPlayer ? (artist !== "" ? (album !== "" ? artist + " \u2014 " + album : artist) : album)
                                                 : "Open a music app"




    // ── layout numbers (RU), per size ──
    readonly property real mx: 23                                     // side margin
    readonly property real artX: isLarge ? (wr - artS) / 2 : w.mx
    readonly property real artY: 23
    readonly property real artS: isSmall ? 110 : (isMedium ? hr - 142 : hr - 218)
    readonly property real textX: isSmall ? w.mx : (isMedium ? w.mx + artS + 18 : w.mx)
    readonly property real titleCY: isSmall ? hr - 60 : (isMedium ? artY + artS / 2 - 16 : hr - 165)
    readonly property real subCY: isSmall ? hr - 31 : (isMedium ? artY + artS / 2 + 16 : hr - 137.5)
    readonly property real barCY: hr - 95.5
    readonly property real timeCY: hr - 75.2
    readonly property real ctlCY: hr - 44

    // the contents (artwork, title, controls) fill the card edge to edge
    Item {
        id: content
        anchors.fill: parent

        // ── artwork ──
        PlayerArt {
            id: artItem
            wd: w
            x: w.artX * w.k
            y: w.artY * w.k
            width: w.artS * w.k
            height: width
            r: (w.isLarge ? 22 : (w.isSmall ? 18 : 20)) * w.k
            opacity: w.lyricsView ? 0 : 1
            visible: opacity > 0
            scale: w.lyricsView ? 0.9 : 1
            transformOrigin: Item.TopLeft
            Behavior on opacity { NumberAnimation { duration: 420; easing.type: Easing.OutCubic } }
            Behavior on scale { NumberAnimation { duration: 480; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-16, -16, width + 32, height + 32)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 32; blur: Math.min(1, (1 - artItem.opacity) * 0.9) }
        }

        // ── title ──
        Text {
            id: titleItem
            x: w.textX * w.k
            y: w.titleCY * w.k - height / 2
            width: (w.wr - w.textX - w.mx - (w.isMedium ? 50 : 0)) * w.k
            height: 30 * w.k
            opacity: w.lyricsView ? 0 : 1
            visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: 380; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-12, -8, width + 24, height + 16)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 24; blur: Math.min(1, (1 - titleItem.opacity) * 0.9) }
            verticalAlignment: Text.AlignVCenter
            textFormat: Text.PlainText
            text: w.shownTitle
            elide: Text.ElideRight
            color: w.fg
            font.family: Fonts.forWeight(Font.DemiBold, w.fam)
            font.pixelSize: (w.isSmall ? 21 : 24) * w.k
            font.weight: Font.DemiBold
        }

        // ── subtitle: artist - album, scrolling when it does not fit ──
        MarqueeText {
            id: subItem
            x: (w.textX - 17) * w.k
            y: w.subCY * w.k - height / 2
            width: (w.wr - (w.textX - 17) - (w.mx - 17) - (w.isMedium ? 50 : 0)) * w.k
            opacity: w.lyricsView ? 0 : 1
            visible: opacity > 0
            Behavior on opacity { NumberAnimation { duration: 380; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-12, -8, width + 24, height + 16)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 24; blur: Math.min(1, (1 - subItem.opacity) * 0.9) }
            text: w.shownSub
            color: w.fg2
            fam: w.fam
            pixelSize: (w.isSmall ? 18 : 21) * w.k
            weight: Font.Medium
            fade: 20 * w.k
            startPad: 17 * w.k
            animate: !w.preview && w.playing && !w.occluded && !w.lyricsView
        }

        // ── small: play / pause at the top right ──
        PlayerBtn {
            visible: w.isSmall
            wd: w
            x: (w.wr - w.mx - 46) * w.k
            y: 23 * w.k
            width: 46 * w.k
            height: width
            kind: w.playing ? "pause" : "play"
            col: w.fgBtn
            gw: 22 * w.k
            gh: 26 * w.k
            on: true
            onClicked: w.togglePlaying()
        }

        // ── lyrics: plain text straight on the card (no panel, no glass); the current line is big and sharp,
        //    the others shrink, dim and blur with their distance, and everything glides when the song moves on ──
        Item {
            id: lyr
            x: w.mx * w.k
            y: 12 * w.k
            width: (w.wr - 2 * w.mx - 44) * w.k
            height: Math.max(86, (w.ctlCY - 30 - 12)) * w.k
            Behavior on height { NumberAnimation { duration: 480; easing.type: Easing.OutCubic } }
            opacity: w.lyricsView ? 1 : 0
            visible: opacity > 0
            scale: w.lyricsView ? 1 : 0.94
            transformOrigin: Item.Left
            Behavior on opacity { NumberAnimation { duration: 420; easing.type: Easing.OutCubic } }
            Behavior on scale { NumberAnimation { duration: 480; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-16, -16, width + 32, height + 32)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 32; blur: Math.min(1, (1 - lyr.opacity) * 0.9) }

            // feathered top and bottom edge: the lines melt away smoothly instead of being cut off
            // allocate the mask and list layers only while lyrics are visible and non-empty.
            readonly property bool listMaskOn: lyr.visible && w.lyrics.length > 0
            Rectangle {
                id: lyrMask
                anchors.fill: lyrList
                visible: false
                layer.enabled: lyr.listMaskOn
                readonly property real fpTop: Math.min(0.12, 14 * w.k / Math.max(1, height))
                readonly property real fpBot: Math.min(0.22, 26 * w.k / Math.max(1, height))
                gradient: Gradient {
                    GradientStop { position: 0.0;                  color: Qt.rgba(0, 0, 0, 0.0) }
                    GradientStop { position: lyrMask.fpTop;        color: Qt.rgba(0, 0, 0, 1.0) }
                    GradientStop { position: 1.0 - lyrMask.fpBot;  color: Qt.rgba(0, 0, 0, 1.0) }
                    GradientStop { position: 1.0;                  color: Qt.rgba(0, 0, 0, 0.0) }
                }
            }
            ListView {
                id: lyrList
                anchors.fill: parent
                clip: true
                interactive: !w.lyricsSynced
                boundsBehavior: Flickable.StopAtBounds
                model: w.lyrics
                currentIndex: Math.max(0, w.lyricIdx)
                highlightRangeMode: w.lyricsSynced ? ListView.StrictlyEnforceRange : ListView.NoHighlightRange
                preferredHighlightBegin: w.isLarge ? Math.round(height * 0.24) : Math.round(height * 0.18)
                preferredHighlightEnd: preferredHighlightBegin
                highlightMoveDuration: 550
                highlightMoveVelocity: -1
                layer.enabled: lyr.listMaskOn
                layer.effect: MultiEffect { maskEnabled: true; maskSource: lyrMask }

                delegate: Item {
                    id: ln
                    required property var modelData
                    required property int index
                    readonly property real dist: w.lyricsSynced ? Math.abs(index - w.lyricIdx) : 0
                    readonly property bool cur: w.lyricsSynced && index === w.lyricIdx
                    readonly property bool hovered: mouseArea.containsMouse
                    readonly property bool isGap: !modelData.text || modelData.text.trim() === ""
                    readonly property var words: !isGap ? modelData.text.trim().split(/\s+/) : []
                    readonly property real lineStart: modelData.t
                    readonly property real lineEnd: (index + 1 < w.lyrics.length && w.lyrics[index + 1].t > lineStart)
                                                    ? w.lyrics[index + 1].t
                                                    : (lineStart + Math.max(2.8, words.length * 0.45))
                    readonly property real lineDur: Math.max(0.6, lineEnd - lineStart)

                    // opacity-only dimming at rest (0 persistent blur FBOs); blur only during the 420 ms transition.
                    property real bl: 0
                    SequentialAnimation {
                        id: transBlurAnim
                        NumberAnimation { target: ln; property: "bl"; from: 0.36; to: 0; duration: 420; easing.type: Easing.OutCubic }
                    }
                    onCurChanged: {
                        if (lyr.visible && w.lyricsSynced && !w.occluded && !w.preview) transBlurAnim.restart();
                        else { transBlurAnim.stop(); bl = 0; }
                    }

                    width: ListView.view.width
                    height: isGap ? (22 * w.k) : (flowWrap.implicitHeight + 8 * w.k)

                    Item {
                        id: lineContent
                        width: parent.width
                        anchors.top: parent.top
                        anchors.topMargin: 4 * w.k
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 4 * w.k
                        x: cur ? 6 * w.k : 0
                        scale: cur ? 1.0 : (ln.hovered ? 0.96 : 0.92)
                        transformOrigin: Item.Left
                        Behavior on x { NumberAnimation { duration: 450; easing.type: Easing.OutBack } }
                        Behavior on scale { NumberAnimation { duration: 420; easing.type: Easing.OutQuint } }

                        // ── Apple Music style Word-by-word karaoke illumination ──
                        Flow {
                            id: flowWrap
                            visible: !ln.isGap
                            width: parent.width
                            spacing: 6 * w.k

                            Repeater {
                                model: ln.words
                                delegate: Text {
                                    id: wTxt
                                    required property var modelData
                                    required property int index

                                    readonly property real wFrac: ln.words.length > 0 ? (index / ln.words.length) : 0
                                    readonly property real wStart: ln.lineStart + wFrac * ln.lineDur
                                    readonly property real wDur: ln.words.length > 0 ? (ln.lineDur / ln.words.length) : 0.35
                                    readonly property real rawProg: ln.cur ? ((w.evalPos - wStart) / Math.max(0.16, wDur)) : (ln.index < w.lyricIdx ? 1.0 : 0.0)
                                    readonly property real prog: Math.max(0.0, Math.min(1.0, rawProg))
                                    readonly property bool activeNow: ln.cur && prog > 0.05 && prog < 0.96

                                    textFormat: Text.PlainText
                                    text: modelData
                                    font.family: w.fam
                                    font.pixelSize: (w.isLarge ? (ln.cur ? 26 : 21) : (ln.cur ? 21 : 17)) * w.k
                                    font.weight: ln.cur ? (prog > 0.1 ? Font.Bold : Font.DemiBold) : Font.DemiBold

                                    color: w.fg
                                    opacity: {
                                        if (!w.lyricsSynced) return 0.9;
                                        if (!ln.cur) return ln.hovered ? 0.88 : Math.max(0.12, 0.42 - ln.dist * 0.10);
                                        return 0.40 + 0.60 * prog;
                                    }

                                    scale: activeNow ? 1.06 : 1.0
                                    transformOrigin: Item.Left
                                    Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutBack } }
                                    Behavior on color { ColorAnimation { duration: 160; easing.type: Easing.OutQuad } }
                                    Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutQuad } }
                                }
                            }
                        }

                        // ── Instrumental break: 3 breathing / pulsing rhythm dots ──
                        Row {
                            visible: ln.isGap
                            anchors.verticalCenter: parent.verticalCenter
                            spacing: 8 * w.k
                            Repeater {
                                model: 3
                                delegate: Rectangle {
                                    required property int index
                                    width: 8 * w.k; height: width; radius: width / 2
                                    color: ln.cur ? "#FFFFFF" : Qt.rgba(1, 1, 1, 0.35)
                                    opacity: ln.cur ? 0.95 : 0.35
                                    SequentialAnimation on scale {
                                        running: lyr.visible && w.lyricsView && ln.cur && w.playing && !w.occluded; loops: Animation.Infinite
                                        PauseAnimation { duration: index * 160 }
                                        NumberAnimation { from: 0.75; to: 1.25; duration: 480; easing.type: Easing.InOutSine }
                                        NumberAnimation { from: 1.25; to: 0.75; duration: 480; easing.type: Easing.InOutSine }
                                    }
                                }
                            }
                        }

                        // Depth of field blur only during the 420 ms line transition
                        layer.enabled: lyr.visible && ln.bl > 0.02
                        layer.sourceRect: Qt.rect(-12, -8, width + 24, height + 16)
                        layer.effect: MultiEffect { blurEnabled: true; blurMax: 20; blur: ln.bl }
                    }

                    MouseArea {
                        id: mouseArea
                        anchors.fill: parent
                        hoverEnabled: true
                        enabled: w.lyricsSynced && w.canSeek && !w.preview && !w.editing
                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: w.seek(ln.modelData.t)
                    }
                }
            }
            Text {   // searching / nothing found
                anchors.centerIn: parent
                width: parent.width
                horizontalAlignment: Text.AlignHCenter
                visible: w.lyrics.length === 0
                textFormat: Text.PlainText
                text: w.lyricsState === "none" ? I18n.tr("No lyrics found") : I18n.tr("Searching for lyrics\u2026")
                color: w.fg2
                font.family: w.fam
                font.pixelSize: 20 * w.k
                font.weight: Font.Medium
            }
        }

        // ── progress bar: click or drag to seek ──
        Rectangle {
            id: bar
            visible: !w.isSmall && !w.noLength && opacity > 0
            opacity: w.lyricsView ? 0 : 1
            Behavior on opacity { NumberAnimation { duration: 380; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-12, -16, width + 24, height + 32)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 24; blur: Math.min(1, (1 - bar.opacity) * 0.9) }
            x: w.mx * w.k
            y: w.barCY * w.k - height / 2
            width: (w.wr - 2 * w.mx) * w.k
            height: (seekMa.pressed || seekMa.containsMouse ? 11 : 7) * w.k
            Behavior on height { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
            radius: height / 2
            color: w.trackCol
            Rectangle {
                width: w.hasPlayer && w.length > 0 ? Math.max(parent.height, parent.width * w.shownFrac) : 0
                height: parent.height
                radius: height / 2
                color: seekMa.pressed || seekMa.containsMouse ? w.fa(w.dark ? 0.78 : 0.66) : w.fillCol
                Behavior on color { ColorAnimation { duration: 140 } }
            }
            MouseArea {
                id: seekMa
                anchors.fill: parent
                anchors.topMargin: -14 * w.k          // taller touch area than the thin bar
                anchors.bottomMargin: -14 * w.k
                hoverEnabled: true
                preventStealing: true
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                enabled: !w.preview && !w.editing && w.hasPlayer && w.canSeek && w.length > 0
                function frac(mx) { return Math.max(0, Math.min(1, mapToItem(bar, mx, 0).x / bar.width)); }
                onPressed: mouse => { seekHoldTimer.stop(); w.seekHold = false; w.seekFrac = frac(mouse.x); w.seeking = true; }
                onPositionChanged: mouse => { if (pressed) w.seekFrac = frac(mouse.x); }
                onReleased: {
                    w.seeking = false;
                    w.seekHold = true;
                    seekHoldTimer.restart();
                    w.seek(w.seekFrac * w.length);
                }
                onCanceled: w.seeking = false
            }
        }
        Text {
            id: timeL
            visible: !w.isSmall && opacity > 0
            opacity: w.lyricsView ? 0 : 1
            Behavior on opacity { NumberAnimation { duration: 380; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-8, -8, width + 16, height + 16)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 16; blur: Math.min(1, (1 - timeL.opacity) * 0.9) }
            x: w.mx * w.k
            y: w.timeCY * w.k - height / 2
            height: 18 * w.k
            verticalAlignment: Text.AlignVCenter
            textFormat: Text.PlainText
            text: w.hasPlayer ? MenuBar.mediaTime(w.shownPos) : ""
            color: w.fg2
            font.family: w.fam
            font.pixelSize: 13 * w.k
            font.weight: Font.Medium
        }
        Text {
            id: timeR
            visible: !w.isSmall && (w.length > 0 || w.noLength) && opacity > 0
            opacity: w.lyricsView ? 0 : 1
            Behavior on opacity { NumberAnimation { duration: 380; easing.type: Easing.OutCubic } }
            layer.enabled: opacity > 0 && opacity < 0.999
            layer.sourceRect: Qt.rect(-8, -8, width + 16, height + 16)
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 16; blur: Math.min(1, (1 - timeR.opacity) * 0.9) }
            x: (w.wr - w.mx) * w.k - width
            y: w.timeCY * w.k - height / 2
            height: 18 * w.k
            verticalAlignment: Text.AlignVCenter
            textFormat: Text.PlainText
            text: w.noLength ? "--:--" : "\u2212" + MenuBar.mediaTime(w.length - Math.floor(w.shownPos))
            color: w.fg2
            font.family: w.fam
            font.pixelSize: 13 * w.k
            font.weight: Font.Medium
        }

        // ── controls: shuffle · back · play · forward · repeat ──
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: 25 * w.k
            y: w.ctlCY * w.k - height / 2
            width: 44 * w.k
            height: width
            kind: "shuffle"
            col: w.shuffle ? w.fgBtn : w.fgDim
            gw: 26 * w.k
            gh: 21 * w.k
            on: w.shuffle
            enabledBtn: w.canShuffle
            onClicked: w.toggleShuffle()
        }
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: 0.30 * content.width - width / 2
            y: w.ctlCY * w.k - height / 2
            width: 56 * w.k
            height: 44 * w.k
            kind: "prev"
            col: w.fgBtn
            gw: 44 * w.k
            gh: 25 * w.k
            onClicked: w.previousTrack()
        }
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: 0.50 * content.width - width / 2
            y: w.ctlCY * w.k - height / 2
            width: 56 * w.k
            height: 52 * w.k
            kind: w.playing ? "pause" : "play"
            col: w.fa(w.dark ? 0.84 : 0.78)
            gw: (w.playing ? 30 : 32) * w.k
            gh: 38 * w.k
            onClicked: w.togglePlaying()
        }
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: 0.70 * content.width - width / 2
            y: w.ctlCY * w.k - height / 2
            width: 56 * w.k
            height: 44 * w.k
            kind: "next"
            col: w.fgBtn
            gw: 44 * w.k
            gh: 25 * w.k
            onClicked: w.nextTrack()
        }
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: (w.wr - 25 - 44) * w.k
            y: w.ctlCY * w.k - height / 2
            width: 44 * w.k
            height: width
            kind: "repeat"
            col: w.loop > 0 ? w.fgBtn : w.fgDim
            gw: 26 * w.k
            gh: 22 * w.k
            on: w.loop > 0
            badge: w.loop === 1 ? "1" : ""
            enabledBtn: w.canLoop
            onClicked: w.cycleLoop()
        }

        // ── lyrics button (top right corner) ──
        PlayerBtn {
            visible: !w.isSmall
            wd: w
            x: (w.wr - w.mx - 40) * w.k
            y: 18 * w.k
            width: 40 * w.k
            height: width
            kind: "lyrics"
            col: w.lyricsOn ? w.fg : w.fgBtn
            gw: 22 * w.k
            gh: 20 * w.k
            on: w.lyricsOn
            idleFill: true
            onClicked: { w.lyricsOn = !w.lyricsOn; w.lyricsToggled(w.lyricsOn); }
        }
    }
}
