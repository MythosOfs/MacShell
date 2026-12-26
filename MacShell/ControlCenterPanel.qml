import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "MenuBar.js" as MenuBar
import "shared"

Item {
    property var barCtx: null
    property var uiCtx: null
    property var ccPalCtx: null
    property var palCtx: null
    property var hostLoader: null
    property var wifiContentComp: null
    property var btContentComp: null
    function loaderItem(ld) { return ld ? ld.item : null; }
    function loaderProp(ld, name) { return ld && ld.item ? ld.item[name] : undefined; }

                        id: cc
                        z: 10
                        width: 300
                        height: uiCtx.ccPage === "" ? ccCol.height
                                : (uiCtx.ccPage === "wifi" ? ccWifiPage.height
                                : (uiCtx.ccPage === "bt" ? ccBtPage.height
                                : (uiCtx.ccPage === "focus" ? ccFocusPage.height : ccMirrorPage.height)))
                        // right margin wide enough for the 12 px matte backing around the tiles: at 10 px the backing
                        // reached the last screen pixel and was cut off at the right edge
                        x: Math.max(8, uiCtx.width - width - 24)
                        y: barCtx.barH + 8
                        // Viewport fit: at TV scale (2x) the 300 px panel would grow past the bottom edge;
                        // the effective scale shrinks only as much as the screen and the popup layer require.
                        readonly property real popScale: barCtx.fitPopupScale(width, height, y, barCtx.barPopupScale)
                        // opening: the panel grows out of the Control Center button on a critically damped spring (no overshoot, like
                        // macOS), while the controls stretch up into place one row after another. Closing is a quicker spring.
                        readonly property bool opening: uiCtx.pop === "cc" && hostLoader.status === Loader.Ready
                        property int openSeq: 0
                        // critically damped spring: macOS popovers settle without overshoot (response 0.32 s open, 0.1 s close: the layer only shrinks once the panel is gone, so a long tail is felt as a slow close)
                        Spring { id: ccOpenS; target: cc.opening ? 1 : 0; response: cc.opening ? 0.32 : 0.1; epsilon: cc.opening ? 0.001 : 0.02; animated: !barCtx.reduceMotion }
                        readonly property real openT: ccOpenS.value
                        opacity: Math.max(0, Math.min(1, openT * 2.2))
                        visible: opacity > 0.05
                        // morph: the panel grows out of the button a little while it springs open
                        scale: cc.popScale * (0.94 + 0.06 * Math.min(1.0, openT))
                        transformOrigin: Item.TopRight
                        // morph blur: the whole panel starts out of focus and sharpens as it opens; on close it blurs out again.
                        // The layer only exists while the animation runs, so the open panel is drawn directly (crisp text, no extra pass).
                        readonly property real blurAmt: Math.pow(Math.max(0, 1 - Math.min(1, openT)), 1.4)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 40
                            blur: cc.blurAmt * 0.85
                            autoPaddingEnabled: true
                        }
                        // the panel itself never moves above the bar (the menu bar is transparent, so anything that did would
                        // show straight through it). The motion lives in the controls: they slide up into place inside it.
                        onOpeningChanged: if (opening) openSeq++
                        onVisibleChanged: if (visible) Qt.callLater(function () { if (cc.visible) { barCtx.refreshBrightness(); barCtx.refreshKbBrightness(); barCtx.refreshAirDrop(); } })

                        // Resize refresh: when the menu bar is made smaller / bigger (or the panel itself changes size or position) the
                        // Control Center's backdrop capture used to stay stuck on the old rectangle. Every such change now drops and
                        // re-attaches the capture source for a moment (glassFlip) and forces every stage of the glass to re-render.
                        property bool glassFlip: false
                        // The panel is drawn scaled by barPopupScale around its top-right corner, but the glass shaders position every
                        // slab in the panel's own UNSCALED coordinates. So the backdrop is described twice:
                        //   capLocal  = the region in those unscaled coordinates (what the shaders map their pixels against)
                        //   capScreen = where that same region really is on screen (what is captured): scaled about the top-right corner
                        // At the default size both are identical; at any other bar size the old code captured the unscaled rectangle, so the
                        // backdrop (the tree in the wallpaper) landed in the wrong place and at the wrong size.
                        readonly property rect capLocal: Qt.rect(cc.x - 64, cc.y - 64, cc.width + 128, cc.height + 128)
                        readonly property real capS: cc.popScale
                        readonly property rect capScreen: Qt.rect((cc.x + cc.width) + (capLocal.x - (cc.x + cc.width)) * capS,
                                                                  cc.y + (capLocal.y - cc.y) * capS,
                                                                  capLocal.width * capS, capLocal.height * capS)
                        // a Gaussian blur of 8 px or more doesn't need full resolution: blurring at half size is visually identical
                        // and costs a quarter of the GPU work and VRAM (same rule as the bar/dock backdrops and the widgets)
                        // The panel's own backdrop is frosted far harder than the global glass blur. The capture is the
                        // screen, i.e. it contains the desktop icons: at the global 5 px, and even at 28 px, a desktop
                        // icon cell plus its file name stayed legible through the slab and the tiles. Measured with an
                        // icon cell right behind the Now Playing tile: the panel changed by up to 78 grey levels (blob of
                        // 2000 pixels > 20) at 18, 30 at 64 and 15 at 96 - below one percent of contrast, i.e. gone.
                        readonly property real bb: Math.max(ccg.blur * ccg.blurMul, 91)
                        readonly property real ds: cc.bb >= 8 ? 0.5 : 1.0
                        Timer {
                            id: ccRefresh
                            interval: 40
                            // true only after a menu-bar size change (the capture really can get stuck then). Plain size / position changes of the
                            // panel (opening the Wi-Fi or Bluetooth page, Edit Controls, a network list filling in) just refresh the capture in
                            // place: detaching the source for a moment made the whole Control Center blink every time.
                            property bool flip: false
                            onTriggered: {
                                if (!flip) { ccSrc.scheduleUpdate(); ccBlur.scheduleUpdate(); ccBlur2.scheduleUpdate(); }
                                else if (!cc.glassFlip) { cc.glassFlip = true; ccRefresh.restart(); }
                                else {
                                    flip = false;
                                    cc.glassFlip = false;
                                    ccSrc.scheduleUpdate(); ccBlur.scheduleUpdate(); ccBlur2.scheduleUpdate();
                                }
                            }
                        }
                        function refreshGlass() { cc.glassFlip = false; ccRefresh.flip = true; ccRefresh.restart(); }   // bar resized: full re-attach
                        function softRefresh() { if (!ccRefresh.flip) ccRefresh.restart(); }                              // panel moved / resized: refresh in place
                        Connections { target: barCtx; function onBarHeightChanged() { cc.refreshGlass(); } function onBarPopupScaleChanged() { cc.refreshGlass(); } }
                        onWidthChanged: softRefresh()
                        onHeightChanged: softRefresh()
                        onXChanged: softRefresh()
                        onYChanged: softRefresh()

                        ShaderEffectSource {
                            id: ccSrc
                            sourceItem: cc.glassFlip ? null : uiCtx.glassSrc
                            hideSource: true
                            live: cc.visible
                            visible: false
                            sourceRect: cc.capScreen
                            textureSize: Qt.size(Math.max(1, Math.round(sourceRect.width * cc.ds)), Math.max(1, Math.round(sourceRect.height * cc.ds)))
                        }
                        MultiEffect {
                            id: ccBlurFx
                            source: ccSrc
                            width: ccSrc.sourceRect.width * cc.ds; height: ccSrc.sourceRect.height * cc.ds
                            blurEnabled: true
                            blurMax: 64
                            blur: Math.min(1.0, cc.bb * cc.ds * 1.4 / 64.0)
                            autoPaddingEnabled: false
                            visible: false
                        }
                        // real Gaussian pre-blur of the backdrop (Qt MultiEffect): the glass shader refracts THIS texture,
                        // so there are no sampled copies of the background any more
                        ShaderEffectSource {
                            id: ccBlur
                            sourceItem: ccBlurFx
                            live: cc.visible
                            visible: false
                        }
                        MultiEffect {
                            id: ccBlur2Fx
                            source: ccBlur
                            width: ccSrc.sourceRect.width * cc.ds; height: ccSrc.sourceRect.height * cc.ds
                            blurEnabled: cc.bb * cc.ds * 1.4 / 64.0 > 1.0
                            blurMax: 64
                            blur: Math.max(0.0, Math.min(1.0, cc.bb * cc.ds * 1.4 / 64.0 - 1.0))
                            autoPaddingEnabled: false
                            visible: false
                        }
                        // second Gaussian pass: only active when the slider goes past a single pass's 64 px limit
                        ShaderEffectSource {
                            id: ccBlur2
                            sourceItem: cc.bb * cc.ds * 1.4 / 64.0 > 1.0 ? ccBlur2Fx : null
                            live: cc.visible && cc.bb * cc.ds * 1.4 / 64.0 > 1.0
                            visible: false
                        }
                        GlassCtx {
                            id: ccg
                            showBorders: barCtx.showBorders
                            contrastBoost: barCtx.increaseContrast ? 0.25 : 0
                            src: (blur * blurMul) * cc.ds * 1.4 / 64.0 > 1.0 ? ccBlur2 : ccBlur
                            srcRect: cc.capLocal
                            frame: uiCtx
                            liquid: barCtx.liquidActive
                            shaderUrl: barCtx.glassShaderUrl
                            dark: barCtx.ccDark
                            // macOS style: the panel is the glass, so each control only keeps a faint shape on top of it
                            intensity: barCtx.glassIntensity
                            // the tiles follow the Liquid Glass slider noticeably towards Tinted (Standard unchanged: intensity 1 there);
                            // towards Clear the old tint is the contrast floor (like ScreenGlass): white labels stay as readable as before
                            tint: barCtx.rtTint(barCtx.ccDark, (barCtx.ccStyle === "macos" ? 0.30 : 1) * barCtx.glassOpacity * Math.max(1, barCtx.glassIntensity))
                            strength: barCtx.ccStyle === "macos" ? barCtx.glassLiquid * 0.30 : barCtx.glassLiquid
                            rim: barCtx.ccStyle === "macos" ? barCtx.glassRim * 0.10 : barCtx.glassRim * 0.25
                            rimTint: 1
                            ringW: 0                            // the border is the QML CornerBorder now (see component CornerBorder)
                            borderTint: barCtx.menuBorderColor
                            borderAmount: 1                     // strength of the CornerBorder on every tile / button / the panel
                            whiteEdge: false                    // no light inner ring on the non-liquid fallback pane
                            grain: barCtx.glassGrain
                            blur: barCtx.glassBlur
                            debug: barCtx.glassDebug
                            onFailed: barCtx.glassState = "failed"
                        }

                        // ── the controls themselves (instantiated by the grid below) ──
                        function ccComp(id) {
                            switch (id) {
                            case "wifi": return cWifi;
                            case "bluetooth": return cBt;
                            case "airplane": return cAirplane;
                            case "focus": return cFocus;
                            case "nightshift": return cNight;
                            case "keepawake": return cAwake;
                            case "darkmode": return cDark;
                            case "nowplaying": return cNowPlaying;
                            case "display": return cDisplay;
                            case "sound": return cSound;
                            case "kbbacklight": return cKbBacklight;
                            case "mirroring": return cMirroring;
                            case "airdrop": return cAirDrop;
                            case "record": return cRecord;
                            case "gaming": return cGaming;
                            case "tv": return cTv;
                            case "stagemanager": return cStage;
                            }
                            return null;
                        }
                        // every normal button is one CCButton: it picks its look (circle / pill / big square) from its size
                        Component {
                            id: cWifi
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.wifiOn
                                kind: "wifi"; level: barCtx.wifiOn ? (barCtx.wifiLevel || 3) : 3
                                onTint: String(barCtx.accent)
                                title: I18n.tr("Wi-Fi")
                                subtitle: !barCtx.wifiOn ? I18n.tr("Off") : (barCtx.wifiSsid !== "" ? barCtx.wifiSsid : I18n.tr("Disconnected"))
                                hasArrow: true
                                onClicked: barCtx.toggleWifi()
                                // only the arrow opens the Wi-Fi page inside the Control Center; the rest of the tile switches Wi-Fi on / off
                                onArrowClicked: { barCtx.wifiError = ""; barCtx.scanWifi(); barCtx.refreshConnections(); uiCtx.ccPage = "wifi"; }
                            }
                        }
                        Component {
                            id: cBt
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.btOn
                                kind: "bluetooth"
                                onTint: String(barCtx.accent)
                                title: I18n.tr("Bluetooth")
                                subtitle: !barCtx.btOn ? (barCtx.btPowerFailed ? I18n.tr("Unavailable") : I18n.tr("Off")) : (barCtx.btConnected > 0 ? (barCtx.btConnectedName || (barCtx.btConnected + I18n.tr(" Connected"))) : I18n.tr("Disconnected"))
                                hasArrow: true
                                onClicked: barCtx.toggleBt()
                                onArrowClicked: { if (!barCtx.btPowerFailed) barCtx.btError = ""; barCtx.scanBt(); uiCtx.ccPage = "bt"; }
                            }
                        }
                        Component {
                            id: cAirplane
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.airplane
                                kind: "airplane"
                                title: I18n.tr("Airplane Mode")
                                subtitle: barCtx.airplane ? I18n.tr("On") : I18n.tr("Off")
                                onClicked: barCtx.toggleAirplane()
                            }
                        }
                        Component {
                            id: cFocus
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.activeFocusProfile !== null
                                kind: barCtx.activeFocusProfile ? barCtx.activeFocusProfile.glyph : "moon"
                                onTint: barCtx.activeFocusProfile ? barCtx.activeFocusProfile.color : "#AF52DE"
                                title: barCtx.activeFocusProfile ? I18n.tr(barCtx.activeFocusProfile.name) : I18n.tr("Focus")
                                subtitle: barCtx.activeFocusProfile ? (barCtx.focusAutoActive ? I18n.tr("Scheduled") : I18n.tr("On")) : I18n.tr("Off")
                                hasArrow: true
                                onClicked: barCtx.toggleDnd()
                                onArrowClicked: uiCtx.ccPage = "focus"
                            }
                        }
                        Component {
                            id: cMirroring
                            // the title wraps to two lines ("Screen Mirroring" does not fit one line of a 2x1 tile), so the
                            // tile's own title is blanked and drawn here at the same position and style
                            CCButton { barCtx: cc.barCtx;
                                id: mirBtn
                                t: ccPalCtx; gx: ccg
                                on: barCtx.mirroringActive
                                kind: "mirror"; onTint: String(barCtx.accent)
                                title: ""
                                hasArrow: true
                                onClicked: { if (barCtx.mirroringActive) barCtx.stopMirroring(); else uiCtx.ccPage = "mirroring"; }
                                onArrowClicked: uiCtx.ccPage = "mirroring"
                                Column {
                                    visible: !mirBtn.isSmall
                                    x: mirBtn.isBig ? 14 : 54
                                    y: mirBtn.isBig ? mirBtn.height - height - 13 : (mirBtn.height - height) / 2
                                    property real rightReserve: mirBtn.arrowShown && mirBtn.isWide ? 28 : 12
                                    Behavior on rightReserve { NumberAnimation { duration: (barCtx && barCtx.reduceMotion) ? 0 : 180; easing.type: Easing.OutCubic } }
                                    width: Math.max(0, mirBtn.width - x - rightReserve)
                                    spacing: 1
                                    Text {
                                        width: parent.width
                                        wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Screen Mirroring"); color: mirBtn.fg
                                        font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        width: parent.width; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: barCtx.mirroringActive ? (barCtx.mirrorSource + " \u2192 " + barCtx.mirrorDest) : I18n.tr("Displays")
                                        color: mirBtn.fg2
                                        font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                }
                            }
                        }
                        Component {
                            id: cAirDrop
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.airdropActive
                                kind: "airdrop"; onTint: String(barCtx.accent)
                                title: I18n.tr("AirDrop")
                                subtitle: barCtx.airdropActive ? (barCtx.airdropTool ? barCtx.airdropTool : I18n.tr("On")) : (barCtx.airdropTool ? I18n.tr("Off") : I18n.tr("Unavailable"))
                                onClicked: barCtx.toggleAirDrop()
                            }
                        }
                        Component {
                            id: cGaming
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.gaming
                                kind: "gamepad"; onTint: "#30D158"
                                title: I18n.tr("Game Mode")
                                subtitle: barCtx.gamingAutoActive && !barCtx.gamingMode ? I18n.tr("On (game detected)") : (barCtx.gaming ? I18n.tr("On") : (barCtx.gamingAuto ? I18n.tr("Auto") : I18n.tr("Off")))
                                onClicked: barCtx.toggleGaming()
                            }
                        }
                        Component {
                            id: cTv
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.tvMode
                                kind: "tv"; onTint: String(barCtx.accent)
                                title: I18n.tr("TV Mode")
                                subtitle: barCtx.tvMode ? (Math.round(barCtx.tvModeScale * 10) / 10) + "\u00d7 " + I18n.tr("Scale") : I18n.tr("Off")
                                onClicked: barCtx.toggleTvMode()
                            }
                        }
                        Component {
                            id: cRecord
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.recording
                                kind: barCtx.recording ? "stoprec" : "record"; onTint: "#FF453A"
                                title: barCtx.recording ? I18n.tr("Stop") : I18n.tr("Record")
                                subtitle: barCtx.recording ? barCtx.recTime() : I18n.tr("Screen")
                                onClicked: barCtx.toggleRecording()
                            }
                        }
                        Component {
                            id: cNight
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.nightOn
                                kind: "nightshift"
                                title: I18n.tr("Night Shift")
                                subtitle: barCtx.nightOn ? I18n.tr("On") : I18n.tr("Off")
                                onClicked: barCtx.nightOn = !barCtx.nightOn
                            }
                        }
                        Component {
                            id: cAwake
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.keepAwake
                                kind: "coffee"
                                title: I18n.tr("Keep Awake")
                                subtitle: barCtx.keepAwake ? I18n.tr("On") : I18n.tr("Off")
                                onClicked: barCtx.keepAwake = !barCtx.keepAwake
                            }
                        }
                        // Stage Manager (WindowMgmt): the tile only flips the saved switch; turning it off puts every parked window back
                        Component {
                            id: cStage
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.stageManagerOn
                                kind: "stage"
                                title: I18n.tr("Stage Manager")
                                subtitle: barCtx.stageManagerOn ? I18n.tr("On") : I18n.tr("Off")
                                onClicked: barCtx.toggleStageManager()
                            }
                        }
                        Component {
                            id: cDark
                            CCButton { barCtx: cc.barCtx;
                                t: ccPalCtx; gx: ccg
                                on: barCtx.darkMode
                                kind: "contrast"
                                title: I18n.tr("Dark Mode")
                                subtitle: barCtx.darkMode ? I18n.tr("On") : I18n.tr("Off")
                                onClicked: barCtx.setAppearance(barCtx.darkMode ? "light" : "dark")
                            }
                        }
                        Component {
                            id: cNowPlaying
                            CCTile { barCtx: cc.barCtx;
                                id: np
                                t: ccPalCtx; gx: ccg
                                readonly property var pl: barCtx.player
                                // 2x2 = cover on top, title, buttons at the bottom; 4x2 (wide) = cover on the left, title + AirPlay,
                                // the three buttons and the progress bar on the right
                                readonly property bool wide: width > 200
                                // 4x1 (compact) = one pill row: cover on the left, title, then play / next / AirPlay on the right
                                readonly property bool compact: wide && height < 100
                                radius: compact ? 33 : (wide ? 30 : 34)
                                readonly property real len: MenuBar.mediaLength(pl && pl.lengthSupported && pl.positionSupported ? pl.length : 0)
                                readonly property bool hasLen: len > 0
                                readonly property real frac: hasLen ? Math.max(0, Math.min(1, pl.position / len)) : 0
                                // the position is not pushed by the player: ask for it twice a second while it plays and the wide player is on screen
                                Timer {
                                    interval: 500; repeat: true
                                    running: np.wide && !np.compact && !!np.pl && np.pl.isPlaying && uiCtx.pop === "cc"
                                    onTriggered: { try { np.pl.positionChanged(); } catch (e) { } }
                                }
                                Rectangle {
                                    id: art
                                    x: np.compact ? 8 : 12
                                    y: x
                                    width: np.compact ? np.height - 16 : (np.wide ? np.height - 30 : 52)
                                    height: width
                                    radius: np.compact ? 18 : (np.wide ? 18 : 13)
                                    color: ccPalCtx.btnOff
                                    Glyph { visible: artImg.status !== Image.Ready; anchors.centerIn: parent; width: np.wide ? 40 : 22; height: width; kind: "note"; color: ccPalCtx.fg2 }
                                    // `clip: true` only clips to a plain rectangle, so the cover is masked with a rounded shape instead
                                    Item {
                                        id: artMask
                                        anchors.fill: parent
                                        visible: false
                                        layer.enabled: true
                                        layer.smooth: true
                                        Rectangle { anchors.fill: parent; radius: art.radius; color: "black" }
                                    }
                                    Image {
                                        id: artImg
                                        anchors.fill: parent
                                        source: np.pl && np.pl.trackArtUrl ? np.pl.trackArtUrl : ""
                                        fillMode: Image.PreserveAspectCrop
                                        asynchronous: true
                                        // shown at most ~112 px (wide 4x2 tile): decode about 2x that, never the full-size cover
                                        sourceSize.width: 256
                                        sourceSize.height: 256
                                        smooth: true
                                        layer.enabled: true
                                        layer.smooth: true
                                        layer.effect: MultiEffect {
                                            maskEnabled: true
                                            maskSource: artMask
                                            maskThresholdMin: 0.5
                                            maskSpreadAtMin: 1.0
                                        }
                                    }
                                    // hairline edge like the macOS cover art
                                    Rectangle {
                                        anchors.fill: parent
                                        radius: art.radius
                                        color: "transparent"
                                        border.width: 1
                                        border.color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.10)
                                    }
                                }
                                Column {
                                    x: np.wide ? art.x + art.width + 14 : 12
                                    // idle (title only): centred in the band between the cover and the transport row, no dead gap
                                    y: np.compact ? (np.height - height) / 2
                                       : (np.wide ? (np.pl ? 14 : 20) : (np.pl ? 66 : (art.y + art.height + ctrlRow.y - height) / 2))
                                    width: np.compact ? parent.width - x - 12 - airBtn.width - 8 - ctrlRow.width - 8
                                           : (np.wide ? parent.width - x - 12 - 40 : parent.width - 24)
                                    spacing: 1
                                    Text {
                                        width: parent.width; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: np.pl && np.pl.trackTitle ? np.pl.trackTitle : (np.wide ? I18n.tr("Not Playing") : I18n.tr("Now Playing"))
                                        color: np.pl ? ccPalCtx.fg : ccPalCtx.fg2
                                        font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        visible: np.pl !== null && np.pl !== undefined
                                        width: parent.width; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: np.pl && np.pl.trackArtist ? np.pl.trackArtist : ""
                                        color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.weight: Font.DemiBold; font.pixelSize: 12
                                    }
                                }
                                // wide player only: the AirPlay-style button (opens the audio output list)
                                CCBtn { barCtx: cc.barCtx;
                                    id: airBtn
                                    visible: np.wide
                                    t: ccPalCtx; gx: ccg
                                    d: 32
                                    glass: false
                                    x: parent.width - 12 - width; y: np.compact ? (np.height - height) / 2 : 12
                                    kind: "airplay"
                                    onClicked: uiCtx.openPop("vol", airBtn.mapToItem(uiCtx, 0, 0).x + airBtn.width / 2)
                                }
                                Row {
                                    id: ctrlRow
                                    x: np.compact ? np.width - 12 - airBtn.width - 8 - width
                                       : (np.wide ? art.x + art.width + 14 + (np.width - (art.x + art.width + 14) - 12 - width) / 2 : (parent.width - width) / 2)
                                    y: np.compact ? (np.height - height) / 2 : (np.wide ? (np.pl ? 52 : 44) : parent.height - 38)
                                    spacing: 2
                                    opacity: np.pl ? 1 : 0.62
                                    Repeater {
                                        model: np.compact ? ["play", "next"] : ["prev", "play", "next"]
                                        delegate: Item {
                                            id: pbtn
                                            required property string modelData
                                            width: 32; height: 30
                                            Glyph {
                                                anchors.centerIn: parent
                                                width: 26; height: 26
                                                kind: pbtn.modelData === "play" ? (np.pl && np.pl.isPlaying ? "pause" : "play") : pbtn.modelData
                                                color: ccPalCtx.fg
                                                scale: pma.pressed ? 0.88 : 1
                                                Behavior on scale { NumberAnimation { duration: 230; easing.type: Easing.OutBack; easing.overshoot: 3.2 } }
                                            }
                                            MouseArea {
                                                id: pma
                                                anchors.fill: parent
                                                enabled: np.pl !== null && np.pl !== undefined
                                                onClicked: {
                                                    if (pbtn.modelData === "prev") np.pl.previous();
                                                    else if (pbtn.modelData === "next") np.pl.next();
                                                    else barCtx.toggleIslandPlayer();
                                                }
                                            }
                                        }
                                    }
                                }
                                // wide player only: progress bar with the elapsed / remaining time under it
                                Item {
                                    id: prog
                                    visible: np.wide && !np.compact
                                    x: art.x + art.width + 14
                                    y: np.height - 12 - 34
                                    width: np.width - x - 14
                                    height: 34
                                    Rectangle {
                                        id: progTrack
                                        visible: np.hasLen || !np.pl      // a live stream has no progress
                                        y: 6; width: parent.width; height: 5; radius: 2.5
                                        color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.16)
                                        Rectangle {
                                            width: parent.width * np.frac; height: parent.height; radius: parent.radius
                                            color: ccPalCtx.fg
                                            opacity: np.hasLen ? 0.85 : 0
                                        }
                                    }
                                    MouseArea {
                                        anchors.left: parent.left; anchors.right: parent.right
                                        y: 0; height: 18
                                        enabled: np.hasLen && np.pl.canSeek
                                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                        onClicked: mouse => { np.pl.position = Math.max(0, Math.min(1, mouse.x / width)) * np.len; }
                                    }
                                    Text {
                                        y: 16
                                        textFormat: Text.PlainText
                                        text: np.hasLen ? MenuBar.mediaTime(np.pl.position) : "-:--"
                                        color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 10; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        y: 16; anchors.right: parent.right
                                        textFormat: Text.PlainText
                                        text: np.hasLen ? "-" + MenuBar.mediaTime(np.len - Math.floor(np.pl.position)) : "--:--"
                                        color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 10; font.weight: Font.DemiBold
                                    }
                                }
                            }
                        }
                        Component {
                            id: cDisplay
                            CCTile { barCtx: cc.barCtx;
                                // no backlight and no monitor that answers over DDC: nothing here could change the brightness
                                readonly property bool available: barCtx.brightMode !== "none"
                                function kbStep(d) { if (available) barCtx.setBrightness(barCtx.brightness + d * 0.05); }
                                t: ccPalCtx; gx: ccg
                                radius: 26
                                Text {
                                    x: 14 + (uiCtx.ccEdit ? 14 : 0); y: 8
                                    Behavior on x { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                                    text: I18n.tr("Display")
                                    textFormat: Text.PlainText
                                    color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Text {
                                    visible: !parent.available
                                    anchors.right: parent.right; anchors.rightMargin: 14; y: 8
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Unavailable")
                                    color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 11
                                }
                                HoverHandler { id: tileHovDisplay }
                                CCSlider {
                                    tileHover: tileHovDisplay.hovered
                                    enabled: parent.available
                                    opacity: parent.available ? 1 : 0.45
                                    t: ccPalCtx
                                    gx: ccg; glassMul: barCtx.ccStyle === "macos" ? 3 : 1
                                    x: 12; y: 28
                                    width: parent.width - 24
                                    value: barCtx.brightness
                                    leftKind: "sun"; leftLevel: 1
                                    rightKind: "sun"; rightLevel: 3
                                    onMoved: v => barCtx.setBrightness(v)
                                }
                            }
                        }
                        Component {
                            id: cSound
                            CCTile { barCtx: cc.barCtx;
                                // Left on a muted output keeps it muted, Right unmutes it (like the volume keys)
                                function kbStep(d) { if (d > 0 || !barCtx.muted) barCtx.setVolume(barCtx.volume + d * 0.05); }
                                onClicked: barCtx.toggleMute()      // Return / Space (the tile itself takes no mouse click)
                                t: ccPalCtx; gx: ccg
                                radius: 26
                                Text {
                                    x: 14 + (uiCtx.ccEdit ? 14 : 0); y: 8
                                    Behavior on x { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                                    text: I18n.tr("Sound")
                                    textFormat: Text.PlainText
                                    color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                HoverHandler { id: tileHovSound }
                                CCSlider {
                                    tileHover: tileHovSound.hovered
                                    t: ccPalCtx
                                    gx: ccg; glassMul: barCtx.ccStyle === "macos" ? 3 : 1
                                    x: 12; y: 28
                                    width: parent.width - 24 - 24
                                    value: barCtx.muted ? 0 : barCtx.volume
                                    leftKind: "speaker"; leftLevel: 1
                                    rightKind: ""
                                    onMoved: v => barCtx.setVolume(v)
                                }
                                CCBtn { barCtx: cc.barCtx;
                                    t: ccPalCtx; gx: ccg
                                    d: 28
                                    glass: false
                                    x: parent.width - 12 - 28; y: 28
                                    kind: "speaker"; level: barCtx.muted ? 0 : 3
                                    on: barCtx.muted
                                    onClicked: barCtx.toggleMute()
                                }
                            }
                        }
                        Component {
                            id: cKbBacklight
                            CCTile { barCtx: cc.barCtx;
                                function kbStep(d) { if (barCtx.kbBrightAvailable) barCtx.setKbBrightness(barCtx.kbBrightness + d * 0.05); }
                                t: ccPalCtx; gx: ccg
                                radius: 26
                                Text {
                                    x: 14 + (uiCtx.ccEdit ? 14 : 0); y: 8
                                    Behavior on x { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 180; easing.type: Easing.OutCubic } }
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Keyboard Brightness")
                                    color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Text {
                                    visible: !barCtx.kbBrightAvailable
                                    anchors.right: parent.right; anchors.rightMargin: 14; y: 8
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Unavailable")
                                    color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 11
                                }
                                HoverHandler { id: tileHovKbLight }
                                CCSlider {
                                    tileHover: tileHovKbLight.hovered
                                    enabled: barCtx.kbBrightAvailable
                                    opacity: barCtx.kbBrightAvailable ? 1 : 0.45
                                    t: ccPalCtx
                                    gx: ccg; glassMul: barCtx.ccStyle === "macos" ? 3 : 1
                                    x: 12; y: 28
                                    width: parent.width - 24
                                    value: barCtx.kbBrightness
                                    leftKind: "kblight"; leftLevel: 1
                                    rightKind: "kblight"; rightLevel: 3
                                    onMoved: v => barCtx.setKbBrightness(v)
                                }
                            }
                        }

                        // matte frosted backing under the controls: keeps sharp desktop icons behind the panel from
                        // showing through the translucent tiles and gaps (theme-aware, like the Notification Center)
                        Rectangle {
                            id: ccBacking
                            x: -12; y: -12; width: cc.width + 24; height: cc.height + 24
                            radius: 24
                            // near-opaque in both glass modes: at 0.90 a sharp desktop icon label behind the panel kept 10 %
                            // of its contrast and stayed readable through the gaps and translucent tiles
                            color: ccg.dark
                                   ? Qt.rgba(0.11, 0.11, 0.13, 0.97)
                                   : Qt.rgba(0.96, 0.96, 0.98, 0.97)
                        }

                        // macOS Control Center: one frosted slab behind everything (the tiles sit on it, instead of each
                        // control being its own piece of glass)
                        Loader {
                            active: barCtx.ccStyle === "macos"
                            x: -12; y: -12
                            width: cc.width + 24; height: cc.height + 24
                            sourceComponent: Item {
                                GGlass { anchors.fill: parent; gx: ccg; cornerR: 24; thickness: 26; strengthMul: 1.0; shadowAmt: 0.6 }
                                CornerBorder { z: 2; anchors.fill: parent; cornerR: 24; dark: ccg.dark; tint: barCtx.menuBorderColor; amount: ccg.borderAmount; lineW: 0.8 }
                            }
                        }

                        // Wi-Fi page: the network list opens inside the Control Center (back arrow in the header) instead of
                        // switching to the top-bar Wi-Fi popover
                        Item {
                            id: ccWifiPage
                            readonly property bool shown: uiCtx.ccPage === "wifi"
                            width: parent.width
                            height: wifiPageLoad.height + 24
                            opacity: shown ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                            GGlass { visible: barCtx.ccStyle !== "macos"; anchors.fill: parent; gx: ccg; cornerR: 26; thickness: 22; shadowAmt: 0.45 }
                            CornerBorder { visible: barCtx.ccStyle !== "macos"; z: 2; anchors.fill: parent; cornerR: 26; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                            MouseArea { anchors.fill: parent }
                            Loader {
                                id: wifiPageLoad
                                active: ccWifiPage.shown || ccWifiPage.visible
                                x: 12; y: 12
                                width: parent.width - 24
                                sourceComponent: wifiContentComp
                                onLoaded: { var w = loaderItem(wifiPageLoad); w.pp = ccPalCtx; w.showBack = true; w.back.connect(function () { uiCtx.ccPage = ""; }); }
                            }
                        }

                        // Bluetooth page: the device list opens inside the Control Center, like the Wi-Fi page
                        Item {
                            id: ccBtPage
                            readonly property bool shown: uiCtx.ccPage === "bt"
                            width: parent.width
                            height: btPageLoad.height + 24
                            opacity: shown ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                            GGlass { visible: barCtx.ccStyle !== "macos"; anchors.fill: parent; gx: ccg; cornerR: 26; thickness: 22; shadowAmt: 0.45 }
                            CornerBorder { visible: barCtx.ccStyle !== "macos"; z: 2; anchors.fill: parent; cornerR: 26; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                            MouseArea { anchors.fill: parent }
                            Loader {
                                id: btPageLoad
                                active: ccBtPage.shown || ccBtPage.visible
                                x: 12; y: 12
                                width: parent.width - 24
                                sourceComponent: btContentComp
                                onLoaded: { var w = loaderItem(btPageLoad); w.pp = ccPalCtx; w.showBack = true; w.back.connect(function () { uiCtx.ccPage = ""; }); }
                            }
                        }

                        // Focus page: pick any Focus profile inside Control Center
                        Item {
                            id: ccFocusPage
                            readonly property bool shown: uiCtx.ccPage === "focus"
                            width: parent.width
                            height: focusPageCol.implicitHeight + 24
                            opacity: shown ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                            GGlass { visible: barCtx.ccStyle !== "macos"; anchors.fill: parent; gx: ccg; cornerR: 26; thickness: 22; shadowAmt: 0.45 }
                            CornerBorder { visible: barCtx.ccStyle !== "macos"; z: 2; anchors.fill: parent; cornerR: 26; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                            MouseArea { anchors.fill: parent }
                            Column {
                                id: focusPageCol
                                x: 12; y: 12
                                width: parent.width - 24
                                spacing: 6
                                Item {
                                    width: parent.width; height: 28
                                    Row {
                                        anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                        spacing: 6
                                        Item {
                                            width: 24; height: 24
                                            Rectangle { anchors.fill: parent; radius: 12; color: focusBackMa.containsMouse ? ccPalCtx.hover : "transparent" }
                                            Glyph { anchors.centerIn: parent; width: 13; height: 13; kind: "chevL"; color: ccPalCtx.fg }
                                            MouseArea { id: focusBackMa; anchors.fill: parent; hoverEnabled: true; onClicked: uiCtx.ccPage = "" }
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Focus")
                                            color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                        }
                                    }
                                }
                                Repeater {
                                    model: ccFocusPage.visible ? barCtx.focusProfiles : []
                                    delegate: Rectangle {
                                        id: fRow
                                        required property var modelData
                                        readonly property bool active: barCtx.focusActiveId === modelData.id
                                        width: focusPageCol.width; height: 42; radius: 12
                                        color: active ? Qt.rgba(Qt.color(modelData.color).r, Qt.color(modelData.color).g, Qt.color(modelData.color).b, 0.24)
                                                      : (fRowMa.containsMouse ? ccPalCtx.hover : Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.05 : 0.25))
                                        border.width: active ? 1 : 0
                                        border.color: active ? Qt.rgba(Qt.color(modelData.color).r, Qt.color(modelData.color).g, Qt.color(modelData.color).b, 0.55) : "transparent"
                                        Rectangle {
                                            x: 8; anchors.verticalCenter: parent.verticalCenter
                                            width: 28; height: 28; radius: 14
                                            color: fRow.active ? fRow.modelData.color : ccPalCtx.btnOff
                                            Glyph { anchors.centerIn: parent; width: 15; height: 15; kind: fRow.modelData.glyph; color: fRow.active ? "white" : ccPalCtx.fg }
                                        }
                                        Column {
                                            x: 44; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 78
                                            spacing: 1
                                            Text {
                                                width: parent.width; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: I18n.tr(fRow.modelData.name)
                                                color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                            }
                                            Text {
                                                width: parent.width; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: fRow.modelData.schedule && fRow.modelData.schedule.enabled
                                                      ? (fRow.modelData.schedule.start + " \u2013 " + fRow.modelData.schedule.end)
                                                      : (fRow.modelData.allowApps && fRow.modelData.allowApps.length > 0
                                                         ? (fRow.modelData.allowApps.length + " " + I18n.tr("allowed apps"))
                                                         : I18n.tr("Silences notifications"))
                                                color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 10
                                            }
                                        }
                                        Text {
                                            visible: fRow.active
                                            anchors.right: parent.right; anchors.rightMargin: 12
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("On")
                                            color: fRow.modelData.color; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                        }
                                        MouseArea {
                                            id: fRowMa
                                            anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: barCtx.setFocusMode(fRow.active ? "" : fRow.modelData.id, false)
                                        }
                                    }
                                }
                                Rectangle { width: parent.width; height: 1; color: ccPalCtx.sep }
                                Item {
                                    width: parent.width; height: 28
                                    Rectangle { visible: fSetMa.containsMouse; anchors.fill: parent; radius: 8; color: ccPalCtx.hover }
                                    Text {
                                        x: 8; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Focus Settings\u2026")
                                        color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                    }
                                    MouseArea {
                                        id: fSetMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: { uiCtx.pop = ""; if (barCtx.hub && barCtx.hub.openSettings) barCtx.hub.openSettings("focus"); }
                                    }
                                }
                            }
                        }

                        // Screen Mirroring / Display Casting sub-page
                        Item {
                            id: ccMirrorPage
                            readonly property bool shown: uiCtx.ccPage === "mirroring"
                            width: parent.width
                            height: mirrorPageCol.implicitHeight + 24
                            opacity: shown ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                            GGlass { visible: barCtx.ccStyle !== "macos"; anchors.fill: parent; gx: ccg; cornerR: 26; thickness: 22; shadowAmt: 0.45 }
                            CornerBorder { visible: barCtx.ccStyle !== "macos"; z: 2; anchors.fill: parent; cornerR: 26; dark: ccg.dark; tint: ccg.borderTint; amount: ccg.borderAmount; lineW: 0.8 }
                            MouseArea { anchors.fill: parent }
                            Column {
                                id: mirrorPageCol
                                x: 12; y: 12
                                width: parent.width - 24
                                spacing: 6
                                Item {
                                    width: parent.width; height: 28
                                    Row {
                                        anchors.left: parent.left; anchors.verticalCenter: parent.verticalCenter
                                        spacing: 6
                                        Item {
                                            width: 24; height: 24
                                            Rectangle { anchors.fill: parent; radius: 12; color: mirrorBackMa.containsMouse ? ccPalCtx.hover : "transparent" }
                                            Glyph { anchors.centerIn: parent; width: 13; height: 13; kind: "chevL"; color: ccPalCtx.fg }
                                            MouseArea { id: mirrorBackMa; anchors.fill: parent; hoverEnabled: true; onClicked: uiCtx.ccPage = "" }
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("Screen Mirroring")
                                            color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                        }
                                    }
                                }
                                Repeater {
                                    model: ccMirrorPage.visible ? Quickshell.screens : []
                                    delegate: Rectangle {
                                        id: mMonRow
                                        required property var modelData
                                        readonly property string srcName: Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : (Quickshell.screens.length > 0 ? Quickshell.screens[0].name : "")
                                        readonly property bool isSource: modelData.name === srcName
                                        readonly property bool isMirrored: barCtx.mirroringActive && barCtx.mirrorDest === modelData.name
                                        width: mirrorPageCol.width; height: 36; radius: 10
                                        color: isMirrored ? Qt.rgba(barCtx.accent.r, barCtx.accent.g, barCtx.accent.b, 0.25)
                                                          : (mMonMa.containsMouse && !isSource ? ccPalCtx.hover : Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.05 : 0.25))
                                        Text {
                                            x: 10; anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: mMonRow.modelData.name + " (" + mMonRow.modelData.width + "\u00d7" + mMonRow.modelData.height + ")"
                                            color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                        }
                                        Text {
                                            anchors.right: parent.right; anchors.rightMargin: 10
                                            anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: mMonRow.isSource ? I18n.tr("This Display") : (mMonRow.isMirrored ? I18n.tr("Stop") : I18n.tr("Mirror"))
                                            color: mMonRow.isMirrored ? barCtx.accent : ccPalCtx.fg2
                                            font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 11
                                        }
                                        MouseArea {
                                            id: mMonMa
                                            anchors.fill: parent; enabled: !mMonRow.isSource; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                if (mMonRow.isMirrored) barCtx.stopMirroring();
                                                else barCtx.mirrorMonitors(mMonRow.srcName, mMonRow.modelData.name);
                                            }
                                        }
                                    }
                                }
                                Rectangle { width: parent.width; height: 1; color: ccPalCtx.sep }
                                Repeater {
                                    model: [
                                        { id: "wl-mirror", label: I18n.tr("Mirror Window (wl-mirror)") },
                                        { id: "scrcpy", label: I18n.tr("Phone Mirroring (scrcpy)") },
                                        { id: "cast", label: I18n.tr("Wireless Display (Miracast)") }
                                    ]
                                    delegate: Item {
                                        id: castRow
                                        required property var modelData
                                        width: mirrorPageCol.width; height: 28
                                        Rectangle { visible: castMa.containsMouse; anchors.fill: parent; radius: 8; color: ccPalCtx.hover }
                                        Text {
                                            x: 8; anchors.verticalCenter: parent.verticalCenter
                                            textFormat: Text.PlainText
                                            text: castRow.modelData.label
                                            color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                        }
                                        MouseArea {
                                            id: castMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                            onClicked: { uiCtx.pop = ""; barCtx.launchCastTool(castRow.modelData.id); }
                                        }
                                    }
                                }
                            }
                        }

                        Column {
                            id: ccCol
                            x: 0; y: 0
                            width: parent.width
                            spacing: 10
                            opacity: uiCtx.ccPage === "" ? 1 : 0
                            visible: opacity > 0.01
                            Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

                            // ── privacy: a small glass pill (icons + the apps using them), only while something is active ──
                            Item {
                                id: ccPriv
                                visible: barCtx.privacyAny && barCtx.barWidgetEnabled("privacy")
                                width: parent.width
                                height: visible ? 32 : 0
                                // one icon per kind of use (screen sharing and recording share the purple one)
                                readonly property var icons: {
                                    var a = [], seen = {};
                                    for (var i = 0; i < barCtx.privacyRows.length; i++) {
                                        var r = barCtx.privacyRows[i];
                                        if (seen[r.c + r.glyph]) continue;
                                        seen[r.c + r.glyph] = true;
                                        a.push({ glyph: r.glyph, c: r.c });
                                    }
                                    return a;
                                }
                                // every app using the mic / camera / screen, once each
                                readonly property string names: {
                                    var all = barCtx.privacy.mic.concat(barCtx.privacy.cam).concat(barCtx.privacy.share), out = [];
                                    for (var i = 0; i < all.length; i++) if (out.indexOf(all[i]) < 0) out.push(all[i]);
                                    if (out.length === 0 && barCtx.recording) return I18n.tr("Screen Recording") + " " + barCtx.recTime();
                                    return out.join(", ");
                                }
                                Item {
                                    id: privPill
                                    anchors.horizontalCenter: parent.horizontalCenter
                                    height: 32
                                    width: Math.min(parent.width, 14 + privIcons.width + 8 + privText.implicitWidth + (barCtx.recording ? 8 + privStop.width : 0) + 14)
                                    CCTile { barCtx: cc.barCtx; anchors.fill: parent; t: ccPalCtx; gx: ccg; radius: 16 }
                                    Row {
                                        id: privIcons
                                        x: 14
                                        anchors.verticalCenter: parent.verticalCenter
                                        spacing: 4
                                        Repeater {
                                            model: ccPriv.icons
                                            delegate: Rectangle {
                                                required property var modelData
                                                width: 18; height: 18; radius: 9
                                                color: modelData.c
                                                Glyph { anchors.centerIn: parent; width: 10; height: 10; kind: modelData.glyph; color: "white" }
                                            }
                                        }
                                    }
                                    Text {
                                        id: privText
                                        x: 14 + privIcons.width + 8
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: Math.min(implicitWidth, privPill.width - x - 14 - (barCtx.recording ? 8 + privStop.width : 0))
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: ccPriv.names
                                        color: ccPalCtx.fg
                                        font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    // while recording, the pill also carries the Stop button
                                    Rectangle {
                                        id: privStop
                                        visible: barCtx.recording
                                        anchors.right: parent.right; anchors.rightMargin: 7
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: Math.max(44, privStopText.implicitWidth + 16); height: 20; radius: 10
                                        color: "#FF453A"
                                        Text { id: privStopText; textFormat: Text.PlainText; anchors.centerIn: parent; text: I18n.tr("Stop"); color: "white"; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 11; font.weight: Font.DemiBold }
                                        MouseArea { anchors.fill: parent; onClicked: barCtx.toggleRecording() }
                                    }
                                }
                            }

                            // ── the control grid ──
                            Item {
                                id: ccGrid
                                width: parent.width
                                height: Math.max(66, barCtx.ccPlan.total)
                                readonly property real cw: (width - 3 * barCtx.ccGap) / 4

                                Text {
                                    visible: barCtx.ccPlan.items.length === 0
                                    anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: I18n.tr("No controls. Use Edit Controls to add some.")
                                    color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.weight: Font.DemiBold; font.pixelSize: 12
                                }

                                // edit mode: the empty cells of the grid (and two spare rows) as soft circles, like the Home Screen grid
                                Repeater {
                                    model: uiCtx.ccEdit ? barCtx.ccPlan.free : []
                                    delegate: Rectangle {
                                        required property var modelData
                                        x: modelData.col * (ccGrid.cw + barCtx.ccGap) + (ccGrid.cw - width) / 2
                                        y: modelData.y + (barCtx.ccCellH - height) / 2
                                        width: 63; height: 63; radius: 31.5
                                        color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.13) : Qt.rgba(0, 0, 0, 0.09)
                                        border.width: 1
                                        border.color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.08)
                                    }
                                }
                                // nearest free spot for the control being dragged (used on release; nothing is drawn for it)
                                property var ghost: null
                                // cells the dragged control came from: they keep showing as empty circles while it is moved
                                property var dragCells: []
                                Repeater {
                                    model: ccGrid.dragCells
                                    delegate: Rectangle {
                                        required property var modelData
                                        x: modelData.col * (ccGrid.cw + barCtx.ccGap) + (ccGrid.cw - width) / 2
                                        y: modelData.y + (barCtx.ccCellH - height) / 2
                                        width: 63; height: 63; radius: 31.5
                                        color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.13) : Qt.rgba(0, 0, 0, 0.09)
                                        border.width: 1
                                        border.color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.08)
                                    }
                                }

                                Repeater {
                                    model: barCtx.ccCatalog
                                    delegate: Item {
                                        id: ct
                                        required property var modelData
                                        readonly property var slot: {
                                            var it = barCtx.ccPlan.items;
                                            for (var i = 0; i < it.length; i++) if (it[i].id === modelData.id) return it[i];
                                            return null;
                                        }
                                        property real dx: 0
                                        property real dy: 0
                                        property bool dragging: false
                                        property bool sizing: false                  // the corner knob is held (and for a moment after): the tile eases to its new size
                                        property real liveW: -1                      // while the knob is held the tile follows the pointer in real time
                                        property real liveH: -1
                                        Timer { id: sizeSettle; interval: 200; onTriggered: ct.sizing = false }
                                        readonly property int sizeCount: modelData.sizes ? modelData.sizes.length : 1

                                        visible: slot !== null
                                        x: (slot ? slot.col * (ccGrid.cw + barCtx.ccGap) : 0) + dx
                                        y: (slot ? slot.y : 0) + dy
                                        width: liveW >= 0 ? liveW : (slot ? slot.w * ccGrid.cw + (slot.w - 1) * barCtx.ccGap : 0)
                                        height: liveH >= 0 ? liveH : (slot ? slot.hpx : 0)
                                        z: dragging ? 100 : 0
                                        // stretch-and-settle, a touch later for each row / column (ColorOS 17)
                                        property real ap: 1
                                        Connections {
                                            target: cc
                                            function onOpenSeqChanged() { ct.ap = 0; tileIn.restart(); }
                                        }
                                        SequentialAnimation {
                                            id: tileIn
                                            PauseAnimation { duration: ct.slot ? Math.min(220, ct.slot.row * 55 + ct.slot.col * 18) : 0 }
                                            NumberAnimation { target: ct; property: "ap"; from: 0; to: 1; duration: 460; easing.type: Easing.OutBack; easing.overshoot: 1.8 }
                                        }
                                        transform: Translate { y: (1 - ct.ap) * 16 }
                                        opacity: Math.max(0, Math.min(1, ct.ap * 1.6))
                                        scale: dragging ? 1.04 : 1
                                        Behavior on x { enabled: !ct.dragging; NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                        Behavior on y { enabled: !ct.dragging; NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                                        Behavior on scale { NumberAnimation { duration: 110; easing.type: Easing.OutCubic } }
                                        Behavior on width { enabled: ct.sizing && ct.liveW < 0; NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }
                                        Behavior on height { enabled: ct.sizing && ct.liveH < 0; NumberAnimation { duration: 170; easing.type: Easing.OutCubic } }

                                        // one-cell controls (the circle buttons) are drawn as a smaller circle centred in their grid cell
                                        readonly property bool small: slot !== null && slot.w === 1 && slot.h === 1
                                        Loader {
                                            id: ctLoader
                                            anchors.centerIn: parent
                                            width: (ct.small && ct.liveW < 0) ? 63 : ct.width
                                            height: (ct.small && ct.liveH < 0) ? 63 : ct.height
                                            active: ct.slot !== null
                                            sourceComponent: cc.ccComp(ct.modelData.id)
                                        }
                                        // keyboard: Tab moved here (macOS focus ring, concentric with the control), Return / Space clicks it
                                        readonly property bool kbFocus: uiCtx.ccKbId === modelData.id
                                        Connections {
                                            target: ctLoader.item
                                            ignoreUnknownSignals: true
                                            function onClicked() { if (!uiCtx.ccEdit) barCtx.ccNoteUse(ct.modelData.id); }
                                        }
                                        Connections {
                                            target: uiCtx
                                            function onCcKbStep(d) {
                                                var it = loaderItem(ctLoader);
                                                if (!ct.kbFocus || !it) return;
                                                if (typeof it.kbStep === "function") it.kbStep(d);
                                                else if (d > 0 && it.hasArrow === true) it.arrowClicked();
                                            }
                                            function onCcKbFireChanged() { var it = loaderItem(ctLoader); if (ct.kbFocus && it && typeof it.clicked === "function") it.clicked(); }
                                        }
                                        Rectangle {
                                            visible: ct.kbFocus
                                            z: 80
                                            anchors.centerIn: ctLoader
                                            width: ctLoader.width + 7; height: ctLoader.height + 7
                                            radius: 3.5 + (ct.small ? 31.5 : Math.min((loaderProp(ctLoader, "radius") !== undefined) ? loaderProp(ctLoader, "radius") : 34, ctLoader.width / 2, ctLoader.height / 2))
                                            color: "transparent"
                                            border.width: 3
                                            border.color: Qt.rgba(barCtx.accent.r, barCtx.accent.g, barCtx.accent.b, 0.75)
                                        }

                                        // edit mode: the resize knob on the control's bottom-right corner (same one the desktop widgets have).
                                        // Dragging it steps through the sizes the control has (circle / pill / big square, narrow / wide player).
                                        Item {
                                            id: ctShape
                                            anchors.centerIn: parent
                                            width: (ct.small && ct.liveW < 0) ? 63 : ct.width
                                            height: (ct.small && ct.liveH < 0) ? 63 : ct.height
                                            z: 70
                                            ResizeKnob {
                                                id: ctKnob
                                                active: uiCtx.ccEdit && ct.slot !== null && ct.sizeCount > 1
                                                ref: ccGrid
                                                tightHit: true              // the clickable area is just the drawn knob
                                                hitInset: 4                 // ...and a little smaller than it (the stroke's padding + 1px)
                                                cornerR: ct.small ? 31.5
                                                         : Math.min((loaderProp(ctLoader, "radius") !== undefined) ? loaderProp(ctLoader, "radius") : 34, ctShape.width / 2, ctShape.height / 2)
                                                inset: ct.small ? 1.5 : 1
                                                property real p0x: 0
                                                property real p0y: 0
                                                property real w0: 0
                                                property real h0: 0
                                                property bool armed: false
                                                onDragStarted: { armed = false; sizeSettle.stop(); ct.sizing = true; ct.liveW = ct.width; ct.liveH = ct.height; }
                                                onDragMoved: (x, y) => {
                                                    if (!armed) { p0x = x; p0y = y; w0 = ct.width; h0 = ct.height; armed = true; return; }
                                                    var gw = ccGrid.cw + barCtx.ccGap, gh = barCtx.ccCellH + barCtx.ccGap;
                                                    var sz = barCtx.ccSizeForDrag(ct.modelData.id, (w0 + (x - p0x) + barCtx.ccGap) / gw, (h0 + (y - p0y) + barCtx.ccGap) / gh);
                                                    if (sz) barCtx.ccResize(ct.modelData.id, sz[0], sz[1]);
                                                    // real time: the tile's frame tracks the pointer between its smallest and largest size
                                                    var dd = barCtx.ccDef(ct.modelData.id), minC = 4, maxC = 1, minR = 4, maxR = 1;
                                                    if (dd && dd.sizes) for (var q = 0; q < dd.sizes.length; q++) {
                                                        minC = Math.min(minC, dd.sizes[q][0]); maxC = Math.max(maxC, dd.sizes[q][0]);
                                                        minR = Math.min(minR, dd.sizes[q][1]); maxR = Math.max(maxR, dd.sizes[q][1]);
                                                    }
                                                    var loW = minC * ccGrid.cw + (minC - 1) * barCtx.ccGap, hiW = maxC * ccGrid.cw + (maxC - 1) * barCtx.ccGap;
                                                    var loH = minR * barCtx.ccCellH + (minR - 1) * barCtx.ccGap, hiH = maxR * barCtx.ccCellH + (maxR - 1) * barCtx.ccGap;
                                                    ct.liveW = Math.max(loW, Math.min(hiW, w0 + (x - p0x)));
                                                    ct.liveH = Math.max(loH, Math.min(hiH, h0 + (y - p0y)));
                                                }
                                                onDragEnded: { armed = false; ct.liveW = -1; ct.liveH = -1; sizeSettle.restart(); }
                                            }
                                        }

                                        // edit mode: this layer sits above the control, so clicks drag it instead of using it
                                        MouseArea {
                                            id: dragArea
                                            anchors.fill: parent
                                            z: 50
                                            enabled: uiCtx.ccEdit
                                            visible: uiCtx.ccEdit      // a hidden area can't leave the grab cursor behind
                                            preventStealing: true
                                            cursorShape: !uiCtx.ccEdit ? Qt.ArrowCursor : (ct.dragging ? Qt.ClosedHandCursor : Qt.OpenHandCursor)
                                            property point startP: Qt.point(0, 0)
                                            onPressed: mouse => {
                                                var q = mapToItem(ccGrid, mouse.x, mouse.y);
                                                startP = Qt.point(q.x, q.y);
                                                var cells = [];
                                                for (var rr = 0; rr < ct.slot.h; rr++)
                                                    for (var cc2 = 0; cc2 < ct.slot.w; cc2++)
                                                        cells.push({ col: ct.slot.col + cc2, y: barCtx.ccPlan.ys[ct.slot.row + rr] });
                                                ccGrid.dragCells = cells;
                                                ct.dragging = true;
                                            }
                                            onPositionChanged: mouse => {
                                                if (!pressed) return;
                                                var q = mapToItem(ccGrid, mouse.x, mouse.y);
                                                ct.dx = q.x - startP.x;
                                                ct.dy = q.y - startP.y;
                                                // over the menu bar: dropping pins the control there (it stays in the Control Center too)
                                                uiCtx.ccPinHover = MenuBar.barControl(ct.modelData.id) !== null && mapToItem(uiCtx, mouse.x, mouse.y).y < barCtx.barH;
                                                // preview of the cell it would land in (the nearest free spot)
                                                ccGrid.ghost = uiCtx.ccPinHover ? null : barCtx.ccSnap(ct.modelData.id, ct.slot.col * (ccGrid.cw + barCtx.ccGap) + ct.dx, ct.slot.y + ct.dy, ccGrid.cw);
                                            }
                                            onReleased: mouse => {
                                                var snap = ccGrid.ghost, pin = uiCtx.ccPinHover;
                                                ccGrid.ghost = null;
                                                ccGrid.dragCells = [];
                                                ct.dragging = false;
                                                ct.dx = 0; ct.dy = 0;
                                                uiCtx.ccPinHover = false;
                                                if (pin) barCtx.setBarMode(ct.modelData.id, "always");
                                                else barCtx.ccMove(ct.modelData.id, snap);       // nothing else moves: the other controls keep their cells
                                            }
                                            onCanceled: { ccGrid.ghost = null; ccGrid.dragCells = []; ct.dragging = false; ct.dx = 0; ct.dy = 0; uiCtx.ccPinHover = false; }
                                        }

                                        // remove badge
                                        Rectangle {
                                            visible: uiCtx.ccEdit
                                            z: 60
                                            x: -5; y: -5
                                            width: 22; height: 22; radius: 11
                                            color: Qt.rgba(1, 1, 1, 0.65)
                                            border.width: 0
                                            Rectangle { anchors.centerIn: parent; width: 10; height: 2; radius: 1; color: "#314C67" }
                                            MouseArea {
                                                anchors.fill: parent; anchors.margins: -3
                                                onClicked: barCtx.ccRemove(ct.modelData.id)
                                            }
                                        }
                                    }
                                }
                            }

                            // ── edit mode: "Search Controls" filters the Suggested row and the Add Controls list below ──
                            Rectangle {
                                id: ccSearch
                                visible: uiCtx.ccEdit
                                width: parent.width; height: 32; radius: 16
                                color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06)
                                border.width: ccQueryIn.activeFocus ? 1.5 : 0
                                border.color: barCtx.accent
                                MouseArea { anchors.fill: parent; cursorShape: Qt.IBeamCursor; onClicked: ccQueryIn.forceActiveFocus() }
                                Glyph { id: ccSearchIco; x: 11; anchors.verticalCenter: parent.verticalCenter; width: 14; height: 14; kind: "search"; color: ccPalCtx.fg2 }
                                TextInput {
                                    id: ccQueryIn
                                    anchors.left: ccSearchIco.right; anchors.leftMargin: 8
                                    anchors.right: ccQueryClear.left; anchors.rightMargin: 4
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: uiCtx.ccQuery
                                    onTextEdited: uiCtx.ccQuery = text
                                    color: ccPalCtx.fg; selectionColor: barCtx.accent; selectByMouse: true; clip: true
                                    font.family: Fonts.forWeight(Font.Normal, barCtx.boldFontFamily); font.pixelSize: 13
                                    Keys.onEscapePressed: ev => {
                                        if (text !== "") uiCtx.ccQuery = "";
                                        else { uiCtx.ccEdit = false; uiCtx.forceActiveFocus(); }
                                        ev.accepted = true;
                                    }
                                    Text {
                                        visible: ccQueryIn.text === ""
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Search Controls")
                                        color: ccPalCtx.fg2; font: ccQueryIn.font
                                    }
                                }
                                Item {
                                    id: ccQueryClear
                                    anchors.right: parent.right; anchors.rightMargin: 6
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: uiCtx.ccQuery !== "" ? 20 : 0; height: 20
                                    Rectangle { anchors.fill: parent; radius: 10; visible: uiCtx.ccQuery !== ""; color: ccPalCtx.fg2; opacity: 0.5 }
                                    Text { anchors.centerIn: parent; visible: uiCtx.ccQuery !== ""; text: "\u00d7"; color: ccPalCtx.dark ? "#000" : "#fff"; font.pixelSize: 13; font.weight: Font.Bold }
                                    MouseArea { anchors.fill: parent; enabled: uiCtx.ccQuery !== ""; onClicked: uiCtx.ccQuery = "" }
                                }
                            }
                            Text {
                                visible: uiCtx.ccEdit && uiCtx.ccQuery !== "" && ccSuggestCol.shown.length === 0 && ccAddRep.count === 0
                                width: parent.width; horizontalAlignment: Text.AlignHCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("No Results")
                                color: ccPalCtx.fg2; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                            }

                            // ── edit mode: "Suggested", the most used controls that are not on the grid yet (one click adds one) ──
                            Column {
                                id: ccSuggestCol
                                readonly property var shown: barCtx.ccSuggested.filter(function (id) {
                                    var d = barCtx.ccDef(id);
                                    return MenuBar.ccMatches(d ? d.label : id, id, uiCtx.ccQuery);
                                })
                                visible: uiCtx.ccEdit && shown.length > 0
                                width: parent.width
                                spacing: 8
                                Text {
                                    leftPadding: 4
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Suggested")
                                    color: ccPalCtx.fg2
                                    font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Row {
                                    id: ccSuggestRow
                                    spacing: 8
                                    readonly property real cellW: (parent.width - 3 * spacing) / 4
                                    Repeater {
                                        model: ccSuggestCol.shown
                                        delegate: CCTile { barCtx: cc.barCtx;
                                            id: sug
                                            required property string modelData
                                            readonly property var def: barCtx.ccDef(modelData) || ({ label: modelData, glyph: "" })
                                            readonly property bool canAdd: barCtx.ccCanAdd(modelData)
                                            t: ccPalCtx; gx: ccg
                                            radius: 20
                                            width: ccSuggestRow.cellW; height: 92
                                            clickable: canAdd
                                            opacity: canAdd ? 1 : 0.4
                                            onClicked: barCtx.ccAdd(modelData)
                                            Rectangle {      // the icon in its circle, like a small control
                                                id: sugIcon
                                                anchors.horizontalCenter: parent.horizontalCenter
                                                y: 10
                                                width: 32; height: 32; radius: 16
                                                color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                                                Glyph { anchors.centerIn: parent; width: 17; height: 17; kind: sug.def.glyph; color: ccPalCtx.fg }
                                            }
                                            Text {
                                                anchors.top: sugIcon.bottom; anchors.topMargin: 5
                                                x: 4; width: parent.width - 8
                                                horizontalAlignment: Text.AlignHCenter
                                                wrapMode: Text.WordWrap
                                                maximumLineCount: 2
                                                elide: Text.ElideRight
                                                lineHeight: 1.05
                                                textFormat: Text.PlainText
                                                text: I18n.tr(sug.def.label)
                                                color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.weight: Font.DemiBold; font.pixelSize: 11
                                            }
                                            Rectangle {      // green "+" badge, top right (concentric inset with the tile corner)
                                                x: parent.width - width - 6; y: 6
                                                width: 18; height: 18; radius: 9
                                                color: "#30D158"
                                                Text { anchors.centerIn: parent; text: "+"; color: "white"; font.family: Fonts.forWeight(Font.Bold, palCtx.fam); font.pixelSize: 14; font.weight: Font.Bold }
                                            }
                                        }
                                    }
                                }
                            }

                            // ── edit mode: controls that are not on the grid yet ──
                            Column {
                                visible: uiCtx.ccEdit && ccAddRep.count > 0
                                width: parent.width
                                spacing: 8
                                Text {
                                    leftPadding: 4
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Add Controls")
                                    color: ccPalCtx.fg2
                                    font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Flow {
                                    width: parent.width
                                    spacing: 8
                                    Repeater {
                                        id: ccAddRep
                                        model: barCtx.ccCatalog.filter(function (d) { return barCtx.ccControls.indexOf(d.id) < 0 && barCtx.ccSuggested.indexOf(d.id) < 0 && MenuBar.ccMatches(d.label, d.id, uiCtx.ccQuery); })
                                        delegate: CCTile { barCtx: cc.barCtx;
                                            id: chip
                                            required property var modelData
                                            t: ccPalCtx; gx: ccg
                                            radius: 17
                                            width: chipRow.implicitWidth + 24; height: 34
                                            Row {
                                                id: chipRow
                                                anchors.centerIn: parent
                                                spacing: 7
                                                Rectangle {
                                                    width: 18; height: 18; radius: 9
                                                    color: "#30D158"
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    Text { anchors.centerIn: parent; text: "+"; color: "white"; font.family: Fonts.forWeight(Font.Bold, palCtx.fam); font.pixelSize: 14; font.weight: Font.Bold }
                                                }
                                                Glyph {
                                                    width: 16; height: 16
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    kind: chip.modelData.glyph; color: ccPalCtx.fg
                                                }
                                                Text {
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    textFormat: Text.PlainText
                                                    text: I18n.tr(chip.modelData.label)
                                                    color: ccPalCtx.fg; font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.weight: Font.DemiBold; font.pixelSize: 12
                                                }
                                            }
                                            clickable: barCtx.ccCanAdd(chip.modelData.id)
                                            opacity: clickable ? 1 : 0.4
                                            onClicked: barCtx.ccAdd(chip.modelData.id)
                                        }
                                    }
                                }
                            }

                            // ── edit controls / done ──
                            Item {
                                id: ccEditRow
                                width: ccGrid.width; height: 28
                                // same stretch-and-settle as the control tiles, arriving after the last row
                                property real ap: 1
                                Connections {
                                    target: cc
                                    function onOpenSeqChanged() { ccEditRow.ap = 0; editIn.restart(); }
                                }
                                SequentialAnimation {
                                    id: editIn
                                    PauseAnimation { duration: Math.min(220, barCtx.ccPlan.rows * 55 + 40) }
                                    NumberAnimation { target: ccEditRow; property: "ap"; from: 0; to: 1; duration: 460; easing.type: Easing.OutBack; easing.overshoot: 1.8 }
                                }
                                transform: Translate { y: (1 - ccEditRow.ap) * 16 }
                                opacity: Math.max(0, Math.min(1, ccEditRow.ap * 1.6))
                                Row {
                                    width: parent.width
                                    anchors.verticalCenter: parent.verticalCenter
                                    spacing: barCtx.ccGap
                                    CCPill { barCtx: cc.barCtx;
                                        visible: uiCtx.ccEdit
                                        width: (ccEditRow.width - barCtx.ccGap) / 2
                                        t: ccPalCtx; gx: ccg
                                        text: I18n.tr("Reset")
                                        onClicked: { barCtx.ccControls = barCtx.ccDefault.slice(); barCtx.ccPos = []; barCtx.ccSizes = barCtx.ccDefaultSizes.slice(); }
                                    }
                                    CCPill { barCtx: cc.barCtx;
                                        width: uiCtx.ccEdit ? (ccEditRow.width - barCtx.ccGap) / 2 : ccEditRow.width
                                        t: ccPalCtx; gx: ccg
                                        text: uiCtx.ccEdit ? I18n.tr("Done") : I18n.tr("Edit Controls")
                                        strong: uiCtx.ccEdit
                                        onClicked: uiCtx.ccEdit = !uiCtx.ccEdit
                                    }
                                }
                            }
                        }
                    
}
