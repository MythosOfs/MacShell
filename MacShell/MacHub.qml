import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n
import "shared"

Item {
    property var barCtx: null
    property var uiCtx: null
    property var ccPalCtx: null
    property var hostLoader: null
    property var barHoverCtx: null
    property var screenSnapCtx: null

                        id: hubPop
                        z: 10
                        width: 336
                        height: hubCol.height
                        x: 10
                        y: barCtx.barH + 6

                        readonly property bool opening: uiCtx.pop === "hub" && hostLoader.status === Loader.Ready
                        property int openSeq: 0
                        // critically damped spring: macOS popovers settle without overshoot (response 0.3 s open, 0.2 s close)
                        Spring { id: hubPopOpenS; target: hubPop.opening ? 1 : 0; response: hubPop.opening ? 0.3 : 0.2; epsilon: hubPop.opening ? 0.001 : 0.02; animated: !barCtx.reduceMotion }
                        readonly property real openT: hubPopOpenS.value
                        opacity: Math.max(0, Math.min(1, openT * 2.2))
                        visible: opacity > 0
                        scale: barCtx.barPopupScale * (0.94 + 0.06 * Math.min(1.0, openT))
                        transformOrigin: Item.TopLeft

                        // Focus-pull morph blur: starts out of focus and sharpens to crisp text as it settles
                        readonly property real blurAmt: Math.pow(Math.max(0, 1 - Math.min(1, openT)), 1.4)
                        readonly property bool morphing: openT > 0.002 && Math.abs(openT - 1) > 0.002
                        layer.enabled: morphing
                        layer.smooth: true
                        layer.effect: MultiEffect {
                            blurEnabled: true
                            blurMax: 40
                            blur: hubPop.blurAmt * 0.85
                            autoPaddingEnabled: true
                        }
                        onOpeningChanged: {
                            if (opening) {
                                openSeq++;
                                hubPop.refreshGlass();
                                if (barHoverCtx && screenSnapCtx) screenSnapCtx.grab();
                                if (barCtx.sampleWallpaperColor) barCtx.sampleWallpaperColor();
                            }
                        }
                        // keyboard brightness and AirDrop are only shown here / in Control Center: probe on first visibility
                        onVisibleChanged: if (visible) { barCtx.refreshKbBrightness(); barCtx.refreshAirDrop(); }

                        // Live 2-pass Gaussian backdrop capture scaled around TopLeft (identical optical glass pipeline to `cc`)
                        property bool glassFlip: false
                        readonly property real capLeft: Math.max(0, hubPop.x - 64)
                        readonly property real capTop: Math.max(0, hubPop.y - 64)
                        readonly property real capW: Math.min(uiCtx.width - capLeft, hubPop.width + 128)
                        readonly property real capH: Math.min((barCtx.barH + barCtx.popRoom) - capTop, Math.max(200, hubPop.height) + 128)
                        readonly property rect capLocal: Qt.rect(capLeft, capTop, capW, capH)
                        readonly property real capS: barCtx.barPopupScale
                        readonly property rect capScreen: Qt.rect(hubPop.x + (capLocal.x - hubPop.x) * capS,
                                                                  Math.max(0, hubPop.y + (capLocal.y - hubPop.y) * capS),
                                                                  capLocal.width * capS, capLocal.height * capS)
                        // a Gaussian blur of 8 px or more doesn't need full resolution: blurring at half size is visually identical
                        // and costs a quarter of the GPU work and VRAM (same rule as the bar/dock backdrops and the widgets)
                        readonly property real ds: hubg.blur * hubg.blurMul >= 8 ? 0.5 : 1.0
                        Timer {
                            id: hubGlassRefresh
                            interval: 40
                            property bool flip: false
                            onTriggered: {
                                if (!flip) { hubSrc.scheduleUpdate(); hubBlur.scheduleUpdate(); hubBlur2.scheduleUpdate(); }
                                else if (!hubPop.glassFlip) { hubPop.glassFlip = true; hubGlassRefresh.restart(); }
                                else {
                                    flip = false;
                                    hubPop.glassFlip = false;
                                    hubSrc.scheduleUpdate(); hubBlur.scheduleUpdate(); hubBlur2.scheduleUpdate();
                                }
                            }
                        }
                        function refreshGlass() { hubPop.glassFlip = false; hubGlassRefresh.flip = true; hubGlassRefresh.restart(); }
                        function softRefresh() { if (!hubGlassRefresh.flip) hubGlassRefresh.restart(); }
                        Connections { target: barCtx; function onBarHeightChanged() { hubPop.refreshGlass(); } function onBarPopupScaleChanged() { hubPop.refreshGlass(); } }
                        onWidthChanged: softRefresh()
                        onHeightChanged: softRefresh()
                        onXChanged: softRefresh()
                        onYChanged: softRefresh()

                        ShaderEffectSource {
                            id: hubSrc
                            sourceItem: hubPop.glassFlip ? null : uiCtx.glassSrc
                            hideSource: true
                            live: hubPop.visible
                            visible: false
                            sourceRect: hubPop.capScreen
                            textureSize: Qt.size(Math.max(1, Math.round(sourceRect.width * hubPop.ds)), Math.max(1, Math.round(sourceRect.height * hubPop.ds)))
                        }
                        MultiEffect {
                            id: hubBlurFx
                            source: hubSrc
                            width: hubSrc.sourceRect.width * hubPop.ds; height: hubSrc.sourceRect.height * hubPop.ds
                            blurEnabled: true
                            blurMax: 64
                            blur: Math.min(1.0, (hubg.blur * hubg.blurMul) * hubPop.ds * 1.4 / 64.0)
                            autoPaddingEnabled: false
                            visible: false
                        }
                        ShaderEffectSource {
                            id: hubBlur
                            sourceItem: hubBlurFx
                            live: hubPop.visible
                            visible: false
                        }
                        MultiEffect {
                            id: hubBlur2Fx
                            source: hubBlur
                            width: hubSrc.sourceRect.width * hubPop.ds; height: hubSrc.sourceRect.height * hubPop.ds
                            blurEnabled: (hubg.blur * hubg.blurMul) * hubPop.ds * 1.4 / 64.0 > 1.0
                            blurMax: 64
                            blur: Math.max(0.0, Math.min(1.0, (hubg.blur * hubg.blurMul) * hubPop.ds * 1.4 / 64.0 - 1.0))
                            autoPaddingEnabled: false
                            visible: false
                        }
                        ShaderEffectSource {
                            id: hubBlur2
                            sourceItem: (hubg.blur * hubg.blurMul) * hubPop.ds * 1.4 / 64.0 > 1.0 ? hubBlur2Fx : null
                            live: hubPop.visible && (hubg.blur * hubg.blurMul) * hubPop.ds * 1.4 / 64.0 > 1.0
                            visible: false
                        }
                        GlassCtx {
                            id: hubg
                            showBorders: barCtx.showBorders
                            contrastBoost: barCtx.increaseContrast ? 0.25 : 0
                            src: (blur * blurMul) * hubPop.ds * 1.4 / 64.0 > 1.0 ? hubBlur2 : hubBlur
                            srcRect: hubPop.capLocal
                            frame: uiCtx
                            liquid: barCtx.liquidActive
                            shaderUrl: barCtx.glassShaderUrl
                            dark: barCtx.panelDarkMode
                            intensity: barCtx.glassIntensity
                            tint: barCtx.rtTint(barCtx.panelDarkMode, barCtx.panelDarkMode ? Math.max(barCtx.glassOpacity, 0.55 * Math.min(1, barCtx.glassIntensity)) : barCtx.glassOpacity)
                            strength: 0.55 * barCtx.glassLiquid
                            rim: barCtx.glassRim
                            rimTint: 1
                            ringW: 1.4
                            menuDepth: true
                            borderTint: barCtx.menuBorderColor
                            borderAmount: 1
                            whiteEdge: false
                            grain: barCtx.glassGrain
                            blur: barCtx.glassBlur
                            debug: barCtx.glassDebug
                            onFailed: barCtx.glassState = "failed"
                        }

                        // Swallow clicks inside the Bento grid gaps so clicking between two tiles doesn't dismiss the dashboard
                        MouseArea { anchors.fill: parent }

                        Column {
                            id: hubCol
                            width: parent.width
                            spacing: 8
                            readonly property real halfW: (width - 8) / 2

                            // ════════════════════════════════════════════════════════════════
                            // BENTO ROW 0: DISCORD VOICE CAPSULE PAIR (MIC MUTE + DEAFEN/FOCUS)
                            // ════════════════════════════════════════════════════════════════
                            Row {
                                width: parent.width
                                spacing: 8

                                // Left Capsule: Discord Mic Mute (exact Control Center 2-cell tile geometry)
                                HubBento {
                                    seq: hubPop.openSeq; row: 0; col: 0; cornerR: 33
                                    width: hubCol.halfW; height: 66

                                    CCTile { barCtx: hubPop.barCtx;
                                        id: dcMicTile
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 33
                                        clickable: true
                                        on: barCtx.discordState.muted
                                        onTint: "#FF453A"
                                        onClicked: barCtx.discordAction("toggle-mute")

                                        CCBtn { barCtx: hubPop.barCtx;
                                            plain: true
                                            t: ccPalCtx; gx: hubg
                                            x: 12; anchors.verticalCenter: parent.verticalCenter
                                            kind: "mic"
                                            flag: barCtx.discordState.muted
                                            on: barCtx.discordState.muted
                                            onTint: "#FF453A"
                                        }
                                        Column {
                                            x: 60; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 72
                                            spacing: 1
                                            Row {
                                                spacing: 5
                                                Text {
                                                    textFormat: Text.PlainText
                                                    text: I18n.tr("Discord Mic")
                                                    color: dcMicTile.fg
                                                    font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                    font.pixelSize: 13; font.weight: Font.DemiBold
                                                }
                                                Rectangle {
                                                    visible: barCtx.discordState.inCall
                                                    width: 6; height: 6; radius: 3
                                                    color: barCtx.discordState.muted ? "#FF453A" : "#30D158"
                                                    anchors.verticalCenter: parent.verticalCenter
                                                }
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: I18n.tr(barCtx.discordState.muted ? "Muted" : (barCtx.discordState.inCall ? "Voice Live" : (barCtx.discordState.running ? "Standby" : "Offline")))
                                                color: dcMicTile.fg2
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                            }
                                        }
                                    }
                                }

                                // Right Capsule: Deafen + Right-Edge Focus/Launch Arrow (exact `cWifi` / `cBt` pattern)
                                HubBento {
                                    seq: hubPop.openSeq; row: 0; col: 1; cornerR: 33
                                    width: hubCol.halfW; height: 66

                                    CCTile { barCtx: hubPop.barCtx;
                                        id: dcDeafTile
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 33
                                        clickable: true
                                        on: barCtx.discordState.deafened
                                        onTint: "#FF453A"
                                        onClicked: barCtx.discordAction("toggle-deaf")

                                        CCBtn { barCtx: hubPop.barCtx;
                                            plain: true
                                            t: ccPalCtx; gx: hubg
                                            x: 12; anchors.verticalCenter: parent.verticalCenter
                                            kind: "speaker"
                                            level: barCtx.discordState.deafened ? 0 : 3
                                            on: barCtx.discordState.deafened
                                            onTint: "#FF453A"
                                        }
                                        Column {
                                            x: 60; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 88
                                            spacing: 1
                                            Text {
                                                width: parent.width; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Call Audio")
                                                color: dcDeafTile.fg
                                                font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: I18n.tr(barCtx.discordState.deafened ? "Deafened" : (barCtx.discordState.running ? "Active" : "Launch"))
                                                color: dcDeafTile.fg2
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                            }
                                        }
                                        // Right-edge chevron opens/focuses Vesktop (just like Wi-Fi/BT arrow zone in Control Center)
                                        Glyph {
                                            anchors.right: parent.right; anchors.rightMargin: 13
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 11; height: 11
                                            kind: "chevR"
                                            color: dcFocusMa.containsMouse ? ccPalCtx.fg : ccPalCtx.fg2
                                        }
                                        MouseArea {
                                            id: dcFocusMa
                                            x: parent.width - 36; width: 36; height: parent.height
                                            hoverEnabled: true
                                            onClicked: barCtx.discordAction("focus")
                                        }
                                    }
                                }
                            }

                            // ════════════════════════════════════════════════════════════════
                            // BENTO ROW 1: GALAXY BUDS 4 WATERY ORBITAL & LIQUID GLASS HERO STAGE
                            // ════════════════════════════════════════════════════════════════
                            HubBento {
                                id: budsHeroSlot
                                seq: hubPop.openSeq; row: 1; col: 0; cornerR: 30
                                width: parent.width; height: 248

                                readonly property string ncMode: barCtx.earbudsState.noiseControl || "anc"
                                property color modeColor: ncMode === "anc" ? "#38BDF8" : (ncMode === "ambient" ? "#34D399" : (ncMode === "adaptive" ? "#A78BFA" : "#94A3B8"))
                                property color modeColor2: ncMode === "anc" ? "#6366F1" : (ncMode === "ambient" ? "#2DD4BF" : (ncMode === "adaptive" ? "#F472B6" : "#64748B"))
                                Behavior on modeColor { ColorAnimation { duration: 420; easing.type: Easing.OutCubic } }
                                Behavior on modeColor2 { ColorAnimation { duration: 420; easing.type: Easing.OutCubic } }
                                readonly property string shortDeviceName: I18n.tr(barCtx.earbudsState.name || "Wireless Buds")
                                                                          .replace(/^(Samsung|Apple|Sony|Bose)\s+/i, "")
                                                                          .replace(/^Galaxy\s+/i, "")
                                readonly property string shortModeLabel: I18n.tr(ncMode === "anc" ? "ANC"
                                                                       : (ncMode === "ambient" ? "Ambient"
                                                                       : (ncMode === "adaptive" ? "Adaptive" : "Standby")))
                                onNcModeChanged: modeOrbPopAnim.restart()

                                // visionOS 3D cursor-reactive spatial parallax across Z-depth strata
                                HoverHandler { id: stageParallaxHov }
                                property real tiltX: stageParallaxHov.hovered && width > 0
                                                     ? Math.max(-1, Math.min(1, (stageParallaxHov.point.position.x - width / 2) / (width * 0.5))) : 0
                                property real tiltY: stageParallaxHov.hovered && height > 0
                                                     ? Math.max(-1, Math.min(1, (stageParallaxHov.point.position.y - height / 2) / (height * 0.5))) : 0
                                Behavior on tiltX { NumberAnimation { duration: 280; easing.type: Easing.OutCubic } }
                                Behavior on tiltY { NumberAnimation { duration: 280; easing.type: Easing.OutCubic } }

                                CCTile { barCtx: hubPop.barCtx;
                                    anchors.fill: parent
                                    t: ccPalCtx; gx: hubg; radius: 30

                                    // ── Top Header: 40×40 Liquid Glass Aurora & Dynamic-Island Waveform Orb + MorphText + CCPill ──
                                    Item {
                                        z: 4
                                        x: 12; y: 12
                                        width: parent.width - 24; height: 40

                                        // Interactive Spherical Liquid Glass Acoustic Waveform Medallion (aligned at x:12 like every CCBtn)
                                        Item {
                                            id: modeOrbBtn
                                            width: 40; height: 40
                                            anchors.verticalCenter: parent.verticalCenter

                                            property real pop: 0
                                            SequentialAnimation {
                                                id: modeOrbPopAnim
                                                NumberAnimation { target: modeOrbBtn; property: "pop"; to: 1; duration: 115; easing.type: Easing.OutCubic }
                                                NumberAnimation { target: modeOrbBtn; property: "pop"; to: 0; duration: 420; easing.type: Easing.OutBack; easing.overshoot: 2.6 }
                                            }

                                            property real hoverScale: modeOrbMa.pressed ? 0.89 : (modeOrbMa.containsMouse ? 1.08 : 1.0)
                                            Behavior on hoverScale { NumberAnimation { duration: 240; easing.type: Easing.OutBack; easing.overshoot: 2.5 } }
                                            scale: (1 - 0.16 * pop) * hoverScale

                                            // 1. Spherical Optical Liquid Glass Lens
                                            GGlass {
                                                anchors.fill: parent
                                                gx: hubg
                                                cornerR: 20
                                                thickness: 18
                                                strengthMul: 1.30
                                                tintMul: 0.78
                                                flatInner: 0
                                                shadowAmt: 0.45
                                            }

                                            // 2. Swirling Dual-Tone Siri/Tahoe Liquid Aurora & Live Dynamic-Island Acoustic Waveform
                                            Canvas {
                                                id: modeOrbCanvas
                                                anchors.fill: parent
                                                antialiasing: true
                                                property real orbPhase: budsStage.wavePhase
                                                property color c1: budsHeroSlot.modeColor
                                                property color c2: budsHeroSlot.modeColor2
                                                property string mName: budsHeroSlot.ncMode
                                                onOrbPhaseChanged: requestPaint()
                                                onC1Changed: requestPaint()
                                                onC2Changed: requestPaint()
                                                onMNameChanged: requestPaint()
                                                onPaint: {
                                                    var ctx = getContext("2d");
                                                    ctx.reset();
                                                    var cx = width / 2, cy = height / 2, rad = 18.6;
                                                    var ph = orbPhase;

                                                    ctx.save();
                                                    ctx.beginPath();
                                                    ctx.arc(cx, cy, rad, 0, Math.PI * 2);
                                                    ctx.clip();

                                                    // Subtle deep optical core for high-contrast waveform clarity
                                                    ctx.fillStyle = Qt.rgba(c1.r * 0.25, c1.g * 0.25, c1.b * 0.30, ccPalCtx.dark ? 0.22 : 0.14);
                                                    ctx.fillRect(0, 0, width, height);

                                                    // Primary orbiting liquid aurora lobe
                                                    var l1x = cx + Math.cos(ph * 1.35) * 6.0;
                                                    var l1y = cy + Math.sin(ph * 1.35) * 6.0;
                                                    var g1 = ctx.createRadialGradient(l1x, l1y, 1.0, l1x, l1y, 16.5);
                                                    g1.addColorStop(0.0, Qt.rgba(c1.r, c1.g, c1.b, 0.55));
                                                    g1.addColorStop(0.65, Qt.rgba(c1.r, c1.g, c1.b, 0.16));
                                                    g1.addColorStop(1.0, Qt.rgba(c1.r, c1.g, c1.b, 0.0));
                                                    ctx.fillStyle = g1;
                                                    ctx.fillRect(0, 0, width, height);

                                                    // Counter-orbiting complementary liquid aurora lobe
                                                    var l2x = cx + Math.cos(-ph * 1.1 + 2.2) * 6.2;
                                                    var l2y = cy + Math.sin(-ph * 1.1 + 2.2) * 6.2;
                                                    var g2 = ctx.createRadialGradient(l2x, l2y, 1.0, l2x, l2y, 15.5);
                                                    g2.addColorStop(0.0, Qt.rgba(c2.r, c2.g, c2.b, 0.48));
                                                    g2.addColorStop(0.65, Qt.rgba(c2.r, c2.g, c2.b, 0.12));
                                                    g2.addColorStop(1.0, Qt.rgba(c2.r, c2.g, c2.b, 0.0));
                                                    ctx.fillStyle = g2;
                                                    ctx.fillRect(0, 0, width, height);

                                                    // Tri-color cyan iridescence lobe in Adaptive Audio mode
                                                    if (mName === "adaptive") {
                                                        var l3x = cx + Math.cos(ph * 0.95 + 4.1) * 5.8;
                                                        var l3y = cy + Math.sin(ph * 0.95 + 4.1) * 5.8;
                                                        var g3 = ctx.createRadialGradient(l3x, l3y, 0.5, l3x, l3y, 13.5);
                                                        g3.addColorStop(0.0, Qt.rgba(0.22, 0.74, 0.97, 0.38));
                                                        g3.addColorStop(1.0, Qt.rgba(0.22, 0.74, 0.97, 0.0));
                                                        ctx.fillStyle = g3;
                                                        ctx.fillRect(0, 0, width, height);
                                                    }

                                                    // Top-left spherical droplet caustic sheen
                                                    var sheen = ctx.createRadialGradient(cx - 5.5, cy - 7.5, 0.5, cx - 4.0, cy - 5.5, 13.0);
                                                    sheen.addColorStop(0.0, Qt.rgba(1, 1, 1, 0.34));
                                                    sheen.addColorStop(1.0, Qt.rgba(1, 1, 1, 0.0));
                                                    ctx.fillStyle = sheen;
                                                    ctx.fillRect(0, 0, width, height);

                                                    // Mode-specific Dynamic-Island Fluid Acoustic Waveform Glyph
                                                    ctx.lineCap = "round";
                                                    if (mName === "anc") {
                                                        // Inward acoustic shield arcs + focused phase-canceled core bars
                                                        var shR = 11.4 - 0.7 * (0.5 + 0.5 * Math.sin(ph * 2.1));
                                                        ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.62);
                                                        ctx.lineWidth = 1.5;
                                                        ctx.beginPath();
                                                        ctx.arc(cx, cy, shR, Math.PI - 0.52, Math.PI + 0.52);
                                                        ctx.stroke();
                                                        ctx.beginPath();
                                                        ctx.arc(cx, cy, shR, -0.52, 0.52);
                                                        ctx.stroke();

                                                        ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.96);
                                                        ctx.lineWidth = 2.1;
                                                        for (var a = -1; a <= 1; a++) {
                                                            var ah = a === 0 ? (9.4 + 2.2 * Math.sin(ph * 2.1))
                                                                             : (4.0 + 1.0 * Math.cos(ph * 2.1));
                                                            var ax = cx + a * 4.1;
                                                            ctx.beginPath();
                                                            ctx.moveTo(ax, cy - ah / 2);
                                                            ctx.lineTo(ax, cy + ah / 2);
                                                            ctx.stroke();
                                                        }
                                                    } else {
                                                        var isOff = (mName === "off");
                                                        ctx.strokeStyle = Qt.rgba(1, 1, 1, isOff ? 0.76 : 0.96);
                                                        ctx.lineWidth = 2.05;
                                                        for (var i = -2; i <= 2; i++) {
                                                            var bx = cx + i * 3.55;
                                                            var env = 1.0 - Math.abs(i) * 0.13;
                                                            var bh = 3.0;
                                                            if (mName === "adaptive") {
                                                                // Silky traveling sinusoidal Dynamic-Island waveform
                                                                bh = (4.2 + 9.4 * (0.5 + 0.5 * Math.sin(ph * 2.65 - i * 0.85))) * env;
                                                            } else if (mName === "ambient") {
                                                                // Open outward-radiating acoustic transparency wave
                                                                bh = 4.0 + 8.4 * (0.5 + 0.5 * Math.cos(ph * 2.35 - Math.abs(i) * 0.95));
                                                            } else {
                                                                // Calm minimal resting horizon capsules
                                                                bh = 2.6 + (2 - Math.abs(i)) * 1.05 + 0.45 * Math.sin(ph * 1.2 + i);
                                                            }
                                                            ctx.beginPath();
                                                            ctx.moveTo(bx, cy - bh / 2);
                                                            ctx.lineTo(bx, cy + bh / 2);
                                                            ctx.stroke();
                                                        }
                                                    }

                                                    ctx.restore();
                                                }
                                            }

                                            // 3. Specular Glass Rim
                                            CornerBorder {
                                                z: 2
                                                anchors.fill: parent
                                                cornerR: 20
                                                dark: hubg.dark
                                                tint: modeOrbMa.containsMouse ? budsHeroSlot.modeColor : barCtx.menuBorderColor
                                                amount: 1
                                                lineW: 1.0
                                            }

                                            // 4. Connected Bluetooth Status Micro-Jewel (visible when paired earbuds link is active)
                                            Rectangle {
                                                z: 3
                                                visible: barCtx.earbudsState.connected
                                                x: 29; y: 29
                                                width: 9; height: 9; radius: 4.5
                                                color: "#30D158"
                                                border.width: 1.5
                                                border.color: ccPalCtx.dark ? "#181B22" : "#F5F7FA"
                                            }

                                            MouseArea {
                                                id: modeOrbMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    var order = ["off", "ambient", "adaptive", "anc"];
                                                    var nextIdx = (order.indexOf(budsHeroSlot.ncMode) + 1) % order.length;
                                                    budsStage.triggerSplash();
                                                    barCtx.earbudsAction("set-mode", order[nextIdx]);
                                                }
                                            }
                                        }

                                        Column {
                                            x: 48; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 126
                                            spacing: 1
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: budsHeroSlot.shortDeviceName
                                                color: ccPalCtx.fg
                                                font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                                font.letterSpacing: -0.15
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: barCtx.earbudsState.connected
                                                      ? ((barCtx.earbudsState.codec || I18n.tr("Live")) + " · " + budsHeroSlot.shortModeLabel)
                                                      : budsHeroSlot.shortModeLabel
                                                color: barCtx.earbudsState.connected ? "#30D158" : ccPalCtx.fg2
                                                opacity: barCtx.earbudsState.connected ? 0.95 : 0.72
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 11
                                            }
                                        }

                                        CCPill { barCtx: hubPop.barCtx;
                                            t: ccPalCtx; gx: hubg
                                            anchors.right: parent.right
                                            anchors.verticalCenter: parent.verticalCenter
                                            strong: false
                                            text: I18n.tr(barCtx.earbudsState.connected ? "Disconnect" : (barCtx.earbudsState.mac ? "Connect" : "Pair"))
                                            onClicked: {
                                                budsStage.triggerSplash();
                                                if (barCtx.earbudsState.mac) barCtx.earbudsAction("connect", barCtx.earbudsState.mac);
                                                else uiCtx.openPop("bt", 0);
                                            }
                                        }
                                    }

                                    // ── Centerpiece Stage: 3-Strata visionOS Depth Chamber, Silk Acoustic Flow & 3D Occluded Orbit ──
                                    Item {
                                        id: budsStage
                                        x: 4; y: 54
                                        width: parent.width - 8; height: 142

                                        property real orbitT: 1
                                        property real splashT: 1
                                        property real wavePhase: 0
                                        property real lastWaveMs: 0
                                        readonly property real waveRadPerMs: (Math.PI * 200) / 240000

                                        function triggerSplash() { splashAnim.restart(); }
                                        function triggerOrbit() { orbitAnim.restart(); splashAnim.restart(); }

                                        Connections {
                                            target: hubPop
                                            function onOpenSeqChanged() {
                                                if (hubPop.openSeq > 0) budsStage.triggerOrbit();
                                            }
                                            function onVisibleChanged() {
                                                budsStage.lastWaveMs = hubPop.visible ? Date.now() : 0;
                                            }
                                        }

                                        NumberAnimation {
                                            id: orbitAnim
                                            target: budsStage; property: "orbitT"
                                            from: 0; to: 1; duration: 780
                                            easing.type: Easing.OutBack; easing.overshoot: 1.24
                                        }
                                        NumberAnimation {
                                            id: splashAnim
                                            target: budsStage; property: "splashT"
                                            from: 0; to: 1; duration: 880
                                            easing.type: Easing.OutCubic
                                        }
                                        // 25 fps monotonic phase clock: cuts 9-Canvas repaints 2.4-5.8x on 60-144 Hz
                                        // and eliminates the 240 s wrap jump across non-integer frequency multipliers.
                                        Timer {
                                            id: waveTimer
                                            interval: 40
                                            repeat: true
                                            running: hubPop.visible && !(barCtx && barCtx.reduceMotion) && !!(barCtx && barCtx.earbudsState && barCtx.earbudsState.connected)
                                            onRunningChanged: if (running) budsStage.lastWaveMs = 0
                                            onTriggered: {
                                                var now = Date.now();
                                                var dt = budsStage.lastWaveMs > 0 ? Math.min(100, Math.max(0, now - budsStage.lastWaveMs)) : interval;
                                                budsStage.lastWaveMs = now;
                                                budsStage.wavePhase += dt * budsStage.waveRadPerMs;
                                            }
                                        }

                                        onWavePhaseChanged: { waterCanvas.requestPaint(); frontOrbitCanvas.requestPaint(); }
                                        onSplashTChanged: { waterCanvas.requestPaint(); frontOrbitCanvas.requestPaint(); }

                                        // Z-Strata 0 & 1 (Back Pass): Recessed Acoustic Depth Well, Silk Energy Tethers & Far-Side 3D Orbit
                                        Canvas {
                                            id: waterCanvas
                                            z: 1
                                            anchors.fill: parent
                                            antialiasing: true
                                            property color mCol: budsHeroSlot.modeColor
                                            property color mCol2: budsHeroSlot.modeColor2
                                            property bool sp360: barCtx.earbudsState.spatial360
                                            property real pTiltX: budsHeroSlot.tiltX
                                            property real pTiltY: budsHeroSlot.tiltY
                                            onMColChanged: requestPaint()
                                            onMCol2Changed: requestPaint()
                                            onSp360Changed: requestPaint()
                                            onPTiltXChanged: requestPaint()
                                            onPTiltYChanged: requestPaint()
                                            onPaint: {
                                                var ctx = getContext("2d");
                                                ctx.reset();
                                                var cx = width / 2 - pTiltX * 3.4;
                                                var cy = 62 - pTiltY * 2.2;
                                                var ph = budsStage.wavePhase;
                                                var col = mCol;
                                                var col2 = mCol2;
                                                var dir = budsHeroSlot.ncMode === "anc" ? -1.0 : 1.0;

                                                // 0. Subtle specular top & bottom chamber horizon hairlines (100% pure glass transparency preserved)
                                                var hLine = ctx.createLinearGradient(16, 0, width - 16, 0);
                                                hLine.addColorStop(0.0, Qt.rgba(1, 1, 1, 0.0));
                                                hLine.addColorStop(0.5, Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.07 : 0.14));
                                                hLine.addColorStop(1.0, Qt.rgba(1, 1, 1, 0.0));
                                                ctx.fillStyle = hLine;
                                                ctx.fillRect(16, 1, width - 32, 0.75);
                                                ctx.fillRect(16, height - 2, width - 32, 0.75);

                                                // 1. Whisper-soft flowing liquid caustic mist (pure glass clarity preserved, zero chunky disc)
                                                var grad = ctx.createRadialGradient(cx, cy, 2, cx, cy, 115);
                                                grad.addColorStop(0.0, Qt.rgba(col.r, col.g, col.b, 0.08));
                                                grad.addColorStop(0.40, Qt.rgba(col2.r, col2.g, col2.b, 0.035));
                                                grad.addColorStop(0.75, Qt.rgba(col.r, col.g, col.b, 0.010));
                                                grad.addColorStop(1.0, Qt.rgba(col.r, col.g, col.b, 0.0));
                                                ctx.fillStyle = grad;
                                                ctx.fillRect(0, 0, width, height);

                                                // 2. Three 3D perspective-shaded undulating water-wave contours (1 gradient stroke per ring: 168 -> 3 strokes)
                                                var bases = [38, 69, 102];
                                                var alphas = [0.14, 0.08, 0.03];
                                                for (var rIdx = 0; rIdx < 3; rIdx++) {
                                                    var rb = bases[rIdx];
                                                    var ryMax = (rb + 6.4 * 0.65) * 0.43;
                                                    var wGrad = ctx.createLinearGradient(0, cy - ryMax, 0, cy + ryMax);
                                                    wGrad.addColorStop(0.0, Qt.rgba(col.r, col.g, col.b, alphas[rIdx] * 0.42));
                                                    wGrad.addColorStop(0.5, Qt.rgba(col.r, col.g, col.b, alphas[rIdx] * 0.71));
                                                    wGrad.addColorStop(1.0, Qt.rgba(col.r, col.g, col.b, alphas[rIdx]));
                                                    ctx.beginPath();
                                                    for (var st = 0; st <= 56; st++) {
                                                        var ang = (st / 56) * Math.PI * 2;
                                                        var wob = 3.0 * Math.sin(3 * ang + ph * 1.5 * dir + rIdx * 1.1)
                                                                + 1.8 * Math.cos(5 * ang - ph * 1.9 * dir + rIdx);
                                                        if (budsHeroSlot.ncMode === "adaptive") {
                                                            wob += 1.6 * Math.sin(4 * ang + ph * 2.2);
                                                        }
                                                        var rx = rb + wob;
                                                        var ry = (rb + wob * 0.65) * 0.43;
                                                        var px = cx + Math.cos(ang) * rx;
                                                        var py = cy + Math.sin(ang) * ry;
                                                        if (st === 0) ctx.moveTo(px, py);
                                                        else ctx.lineTo(px, py);
                                                    }
                                                    ctx.closePath();
                                                    ctx.lineWidth = rIdx === 0 ? 0.85 : 0.60;
                                                    ctx.strokeStyle = wGrad;
                                                    ctx.stroke();
                                                }

                                                // 3. Flowing Silk Bezier Acoustic Energy Tethers (Case <-> Left Bud & Case <-> Right Bud)
                                                var clOrb = Math.max(0.05, Math.min(1.08, budsStage.orbitT));
                                                var cCenterX = width / 2 + pTiltX * 4.6;
                                                var cCenterY = 58 + Math.sin(ph * 1.05 + 1.55) * 2.5 + pTiltY * 3.0;
                                                for (var sDir = -1; sDir <= 1; sDir += 2) {
                                                    var swTh = (sDir < 0 ? Math.PI : 0) - (1 - Math.min(1, budsStage.orbitT)) * sDir * Math.PI * 0.68;
                                                    var bCenterX = width / 2 + Math.cos(swTh) * (96 * clOrb) + pTiltX * 2.2;
                                                    var bCenterY = 61 + Math.sin(swTh) * 24 * (1 - Math.min(1, budsStage.orbitT))
                                                                 + Math.sin(ph * 1.05 + (sDir + 1) * 1.55) * 2.5 + pTiltY * 1.5;

                                                    var cp1x = cCenterX + (bCenterX - cCenterX) * 0.36;
                                                    var cp1y = cCenterY + Math.sin(ph * 1.8 + sDir) * 10.5 - 5.0;
                                                    var cp2x = cCenterX + (bCenterX - cCenterX) * 0.68;
                                                    var cp2y = bCenterY - Math.sin(ph * 1.8 - sDir) * 10.5 + 5.0;

                                                    // Outer soft aurora silk ribbon glow
                                                    var tGrad = ctx.createLinearGradient(cCenterX, cCenterY, bCenterX, bCenterY);
                                                    tGrad.addColorStop(0.0, Qt.rgba(col.r, col.g, col.b, 0.12));
                                                    tGrad.addColorStop(0.5, Qt.rgba(col2.r, col2.g, col2.b, 0.08));
                                                    tGrad.addColorStop(1.0, Qt.rgba(col.r, col.g, col.b, 0.12));
                                                    ctx.beginPath();
                                                    ctx.moveTo(cCenterX, cCenterY);
                                                    ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, bCenterX, bCenterY);
                                                    ctx.lineWidth = 2.2;
                                                    ctx.strokeStyle = tGrad;
                                                    ctx.stroke();

                                                    // Inner razor-crisp iridescent optical filament
                                                    var fGrad = ctx.createLinearGradient(cCenterX, cCenterY, bCenterX, bCenterY);
                                                    fGrad.addColorStop(0.0, Qt.rgba(col.r, col.g, col.b, 0.35));
                                                    fGrad.addColorStop(0.5, Qt.rgba(1, 1, 1, 0.50));
                                                    fGrad.addColorStop(1.0, Qt.rgba(col2.r, col2.g, col2.b, 0.35));
                                                    ctx.beginPath();
                                                    ctx.moveTo(cCenterX, cCenterY);
                                                    ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, bCenterX, bCenterY);
                                                    ctx.lineWidth = 0.75;
                                                    ctx.strokeStyle = fGrad;
                                                    ctx.stroke();

                                                    // Gliding liquid-light acoustic energy pulses flowing along the tether
                                                    for (var pIdx = 0; pIdx < 2; pIdx++) {
                                                        var rawP = (ph * 0.42 * (dir > 0 ? 1 : -1) + pIdx * 0.5 + (sDir > 0 ? 0.25 : 0.0)) % 1.0;
                                                        if (rawP < 0) rawP += 1.0;
                                                        var u = 1.0 - rawP;
                                                        var qx = u*u*u*cCenterX + 3*u*u*rawP*cp1x + 3*u*rawP*rawP*cp2x + rawP*rawP*rawP*bCenterX;
                                                        var qy = u*u*u*cCenterY + 3*u*u*rawP*cp1y + 3*u*rawP*rawP*cp2y + rawP*rawP*rawP*bCenterY;
                                                        var edgeFade = Math.sin(rawP * Math.PI);
                                                        ctx.beginPath();
                                                        ctx.arc(qx, qy, 2.2, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(col.r, col.g, col.b, 0.15 * edgeFade);
                                                        ctx.fill();
                                                        ctx.beginPath();
                                                        ctx.arc(qx, qy, 1.1, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(1, 1, 1, 0.75 * edgeFade);
                                                        ctx.fill();
                                                    }
                                                }

                                                // 4. Interactive expanding water-droplet shockwave ring on open / mode switch / tap
                                                if (budsStage.splashT < 0.99) {
                                                    var stT = budsStage.splashT;
                                                    var spR = 20 + stT * 118;
                                                    var spAlpha = 0.62 * Math.pow(1 - stT, 1.65);
                                                    ctx.beginPath();
                                                    for (var k = 0; k <= 60; k++) {
                                                        var a2 = (k / 60) * Math.PI * 2;
                                                        var wx = cx + Math.cos(a2) * spR;
                                                        var wy = cy + Math.sin(a2) * (spR * 0.45);
                                                        if (k === 0) ctx.moveTo(wx, wy);
                                                        else ctx.lineTo(wx, wy);
                                                    }
                                                    ctx.closePath();
                                                    ctx.lineWidth = 1.4 * (1 - stT * 0.65);
                                                    ctx.strokeStyle = Qt.rgba(1, 1, 1, spAlpha * 0.40);
                                                    ctx.stroke();
                                                }

                                                // 5. Far-Side (Back-Occluded, sin <= 0) 3D Orbital Comet Droplets
                                                var orbRx = 98, orbRy = 27;
                                                for (var m = 0; m < 3; m++) {
                                                    var headA = ph * 0.95 + m * (Math.PI * 2 / 3);
                                                    for (var seg = 0; seg < 9; seg++) {
                                                        var ta0 = headA - seg * 0.065;
                                                        var ta1 = headA - (seg + 1) * 0.065;
                                                        if (Math.sin(ta0) <= 0.08) {
                                                            ctx.beginPath();
                                                            ctx.moveTo(cx + Math.cos(ta0) * orbRx, cy + Math.sin(ta0) * orbRy);
                                                            ctx.lineTo(cx + Math.cos(ta1) * orbRx, cy + Math.sin(ta1) * orbRy);
                                                            ctx.lineWidth = 1.0 * (1 - seg / 9);
                                                            ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, 0.16 * (1 - seg / 9));
                                                            ctx.stroke();
                                                        }
                                                    }
                                                    if (Math.sin(headA) <= 0.0) {
                                                        var hx = cx + Math.cos(headA) * orbRx;
                                                        var hy = cy + Math.sin(headA) * orbRy;
                                                        ctx.beginPath();
                                                        ctx.arc(hx, hy, 2.8, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(col.r, col.g, col.b, 0.10);
                                                        ctx.fill();
                                                        ctx.beginPath();
                                                        ctx.arc(hx, hy, 1.2, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(1, 1, 1, 0.60);
                                                        ctx.fill();
                                                    }
                                                }

                                                // 6. Back half of tilted 360° Spatial Audio gyroscopic orbit ring
                                                if (sp360) {
                                                    ctx.save();
                                                    ctx.translate(cx, cy);
                                                    ctx.rotate(-0.26);
                                                    ctx.beginPath();
                                                    for (var s3 = 28; s3 <= 56; s3++) {
                                                        var sa = (s3 / 56) * Math.PI * 2;
                                                        var sx = Math.cos(sa) * 80;
                                                        var sy = Math.sin(sa) * 33;
                                                        if (s3 === 28) ctx.moveTo(sx, sy);
                                                        else ctx.lineTo(sx, sy);
                                                    }
                                                    ctx.lineWidth = 1.1;
                                                    ctx.strokeStyle = Qt.rgba(0.22, 0.74, 0.97, 0.24);
                                                    ctx.stroke();
                                                    ctx.restore();
                                                }
                                            }
                                        }

                                        // ── Z-Strata 2: Three Elevated Liquid Glass Droplet Pods with Contact Shadows & Parallax ──
                                        Repeater {
                                            model: [
                                                // static model: battery values are bound in the delegate, so a status poll does not rebuild the pods
                                                { side: -1, kind: "budL", shortTag: "L", fullTag: "Left" },
                                                { side:  0, kind: "case", shortTag: "Case", fullTag: "Case" },
                                                { side:  1, kind: "budR", shortTag: "R", fullTag: "Right" }
                                            ]
                                            delegate: Item {
                                                id: podNode
                                                required property var modelData
                                                readonly property bool isCenter: modelData.side === 0
                                                readonly property real orbD: isCenter ? 70 : 56
                                                readonly property var val: { var b = barCtx.earbudsState.battery; return b ? (modelData.side < 0 ? b.left : modelData.side > 0 ? b.right : b.case) : null; }
                                                readonly property bool hasVal: val !== null && val !== undefined
                                                readonly property real pct: hasVal ? Math.max(0, Math.min(100, Number(val))) : 0

                                                // 3D elliptical orbital sweep + continuous water buoyancy + visionOS Z-parallax
                                                readonly property real clampedOrb: Math.max(0, Math.min(1.08, budsStage.orbitT))
                                                readonly property real sweepTheta: (modelData.side < 0 ? Math.PI : 0)
                                                                                 - (1 - Math.min(1, budsStage.orbitT)) * modelData.side * Math.PI * 0.68
                                                readonly property real stageCx: budsStage.width / 2
                                                readonly property real stageCy: 59
                                                readonly property real bobY: Math.sin(budsStage.wavePhase * 1.05 + (modelData.side + 1) * 1.55) * 2.6
                                                readonly property real parX: budsHeroSlot.tiltX * (isCenter ? 4.6 : 2.2)
                                                readonly property real parY: budsHeroSlot.tiltY * (isCenter ? 3.0 : 1.5)

                                                z: isCenter ? 3 : 2
                                                width: orbD; height: orbD
                                                x: (isCenter ? stageCx : (stageCx + Math.cos(sweepTheta) * (96 * clampedOrb))) + parX - orbD / 2
                                                y: (isCenter ? (stageCy - 3 + (1 - Math.min(1, budsStage.orbitT)) * 10)
                                                             : (stageCy + Math.sin(sweepTheta) * 24 * (1 - Math.min(1, budsStage.orbitT))))
                                                   + bobY + parY - orbD / 2

                                                property real hoverScale: podMa.pressed ? 0.92 : (podMa.containsMouse ? 1.09 : 1.0)
                                                Behavior on hoverScale { NumberAnimation { duration: 280; easing.type: Easing.OutBack; easing.overshoot: 2.3 } }
                                                scale: (isCenter ? (0.82 + 0.18 * clampedOrb) : (0.58 + 0.42 * clampedOrb)) * hoverScale

                                                // 0. Grounded visionOS Contact Shadow + Caustic Water Floor Reflection (breathes with bobY)
                                                Canvas {
                                                    id: contactShadowCanvas
                                                    z: -1
                                                    anchors.horizontalCenter: parent.horizontalCenter
                                                    y: parent.height - 6 - podNode.bobY * 0.45
                                                    width: podNode.orbD * 1.15
                                                    height: 22
                                                    antialiasing: true
                                                    property real cBob: podNode.bobY
                                                    property color cCol: budsHeroSlot.modeColor
                                                    onCBobChanged: requestPaint()
                                                    onCColChanged: requestPaint()
                                                    onPaint: {
                                                        var sc = getContext("2d");
                                                        sc.reset();
                                                        var w = width, h = height;
                                                        // Closer to floor (bobY > 0) = tighter, deeper contact shadow & brighter caustic bounce
                                                        var prox = Math.max(0.55, Math.min(1.25, 1.0 + cBob * 0.08));
                                                        sc.save();
                                                        sc.translate(w / 2, h / 2);
                                                        sc.scale(1.0 / prox, 0.34);
                                                        var sg = sc.createRadialGradient(0, 0, 1, 0, 0, w * 0.44);
                                                        sg.addColorStop(0.0, Qt.rgba(0, 0, 0, (ccPalCtx.dark ? 0.18 : 0.10) * prox));
                                                        sg.addColorStop(0.55, Qt.rgba(cCol.r, cCol.g, cCol.b, 0.08 * prox));
                                                        sg.addColorStop(1.0, Qt.rgba(0, 0, 0, 0.0));
                                                        sc.fillStyle = sg;
                                                        sc.beginPath();
                                                        sc.arc(0, 0, w * 0.44, 0, Math.PI * 2);
                                                        sc.fill();
                                                        sc.restore();
                                                    }
                                                }

                                                // 1. Real Optical Liquid Glass Droplet Sphere (`flatInner: 0` = spherical droplet refraction)
                                                GGlass {
                                                    anchors.fill: parent
                                                    gx: hubg
                                                    cornerR: podNode.orbD / 2
                                                    thickness: podNode.isCenter ? 26 : 21
                                                    strengthMul: 1.45
                                                    tintMul: 0.72
                                                    flatInner: 0
                                                    shadowAmt: 0.58
                                                }

                                                // 2. Pure Water-Droplet Specular Fresnel Sheen (zero dark muddiness)
                                                Rectangle {
                                                    anchors.fill: parent
                                                    radius: podNode.orbD / 2
                                                    gradient: Gradient {
                                                        GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.24 : 0.36) }
                                                        GradientStop { position: 0.42; color: Qt.rgba(1, 1, 1, 0.02) }
                                                        GradientStop { position: 1.0; color: Qt.rgba(budsHeroSlot.modeColor.r, budsHeroSlot.modeColor.g, budsHeroSlot.modeColor.b, 0.14) }
                                                    }
                                                }

                                                // 3. Outer Specular Glass Rim + Subtle Inner Fresnel Ring
                                                CornerBorder {
                                                    z: 2
                                                    anchors.fill: parent
                                                    cornerR: podNode.orbD / 2
                                                    dark: hubg.dark
                                                    tint: podMa.containsMouse ? budsHeroSlot.modeColor : barCtx.menuBorderColor
                                                    amount: 1
                                                    lineW: podNode.isCenter ? 1.25 : 1.05
                                                }

                                                // 4. Precision Dual-Tone Gradient Shimmer / Circular Battery Bezel
                                                Canvas {
                                                    id: podRingCanvas
                                                    anchors.fill: parent
                                                    anchors.margins: 3
                                                    antialiasing: true
                                                    property real rPhase: budsStage.wavePhase
                                                    property real rPct: podNode.pct
                                                    property bool liveBat: podNode.hasVal
                                                    property bool idle: !liveBat && !barCtx.earbudsState.connected     // connected without a reading: just the empty track
                                                    property color rCol: budsHeroSlot.modeColor
                                                    property color rCol2: budsHeroSlot.modeColor2
                                                    onRPhaseChanged: if (idle) requestPaint()
                                                    onRPctChanged: requestPaint()
                                                    onLiveBatChanged: requestPaint()
                                                    onIdleChanged: requestPaint()
                                                    onRColChanged: requestPaint()
                                                    onRCol2Changed: requestPaint()
                                                    onPaint: {
                                                        var c = getContext("2d");
                                                        c.reset();
                                                        var cxR = width / 2, cyR = height / 2;
                                                        var rad = Math.min(width, height) / 2 - 2;
                                                        c.lineCap = "round";

                                                        // Fine recessed inner bezel track
                                                        c.lineWidth = 1.6;
                                                        c.strokeStyle = Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.10 : 0.22);
                                                        c.beginPath();
                                                        c.arc(cxR, cyR, rad, 0, Math.PI * 2);
                                                        c.stroke();

                                                        if (liveBat) {
                                                            var bCol = rPct <= 15 ? "#FF453A" : "#30D158";
                                                            c.lineWidth = 2.4;
                                                            c.strokeStyle = bCol;
                                                            c.beginPath();
                                                            c.arc(cxR, cyR, rad, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * (rPct / 100));
                                                            c.stroke();
                                                        } else if (idle) {
                                                            // Dual-tone gradient liquid-light shimmer arc + specular tip jewel
                                                            var a0 = rPhase * (podNode.isCenter ? -0.78 : 0.96) + podNode.modelData.side * 1.4;
                                                            var a1 = a0 + 1.95;
                                                            var rg = c.createLinearGradient(cxR + Math.cos(a0) * rad, cyR + Math.sin(a0) * rad,
                                                                                            cxR + Math.cos(a1) * rad, cyR + Math.sin(a1) * rad);
                                                            rg.addColorStop(0.0, Qt.rgba(rCol2.r, rCol2.g, rCol2.b, 0.10));
                                                            rg.addColorStop(0.55, Qt.rgba(rCol.r, rCol.g, rCol.b, 0.72));
                                                            rg.addColorStop(1.0, Qt.rgba(1, 1, 1, 0.90));
                                                            c.lineWidth = 2.2;
                                                            c.strokeStyle = rg;
                                                            c.beginPath();
                                                            c.arc(cxR, cyR, rad, a0, a1);
                                                            c.stroke();
                                                        }
                                                    }
                                                }

                                                // 5. High-Clarity 3D Studio-Lit Galaxy Buds 4 Vector Artwork
                                                BudsPodArt {
                                                    z: 2
                                                    anchors.centerIn: parent
                                                    width: podNode.isCenter ? 35 : 28
                                                    height: width
                                                    kind: podNode.modelData.kind
                                                    color: ccPalCtx.fg
                                                    accentColor: barCtx.earbudsState.connected ? "#30D158" : budsHeroSlot.modeColor
                                                }

                                                // 6. Minimalist Frosted Status Micro-Pill Below Contact Shadow
                                                Rectangle {
                                                    anchors.horizontalCenter: parent.horizontalCenter
                                                    y: parent.height + 7
                                                    width: podBadgeLbl.implicitWidth + 14
                                                    height: 17; radius: 8.5
                                                    color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, podMa.containsMouse ? 0.18 : 0.09)
                                                                      : Qt.rgba(0, 0, 0, podMa.containsMouse ? 0.12 : 0.06)
                                                    border.width: 0.65
                                                    border.color: Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.17 : 0.32)

                                                    Text {
                                                        id: podBadgeLbl
                                                        anchors.centerIn: parent
                                                        textFormat: Text.PlainText
                                                        text: (podNode.hasVal || barCtx.earbudsState.connected)
                                                              ? (I18n.tr(podNode.modelData.shortTag) + " · " + (podNode.hasVal ? Math.round(podNode.pct) + "%" : "–"))
                                                              : I18n.tr(podNode.modelData.fullTag)
                                                        color: (podNode.hasVal || barCtx.earbudsState.connected || podMa.containsMouse) ? ccPalCtx.fg : ccPalCtx.fg2
                                                        opacity: (podNode.hasVal || barCtx.earbudsState.connected || podMa.containsMouse) ? 0.96 : 0.80
                                                        font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                        font.pixelSize: 10; font.weight: Font.DemiBold
                                                        font.letterSpacing: 0.25
                                                    }
                                                }

                                                MouseArea {
                                                    id: podMa
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    cursorShape: Qt.PointingHandCursor
                                                    onClicked: budsStage.triggerSplash()
                                                }
                                            }
                                        }

                                        // ── Z-Strata 3 (Foreground Pass): Near-Side 3D Orbiting Light Droplets Passing IN FRONT of Orbs ──
                                        Canvas {
                                            id: frontOrbitCanvas
                                            z: 4
                                            anchors.fill: parent
                                            enabled: false
                                            antialiasing: true
                                            property color mCol: budsHeroSlot.modeColor
                                            property bool sp360: barCtx.earbudsState.spatial360
                                            property real pTiltX: budsHeroSlot.tiltX
                                            property real pTiltY: budsHeroSlot.tiltY
                                            onMColChanged: requestPaint()
                                            onSp360Changed: requestPaint()
                                            onPTiltXChanged: requestPaint()
                                            onPTiltYChanged: requestPaint()
                                            onPaint: {
                                                var ctx = getContext("2d");
                                                ctx.reset();
                                                var cx = width / 2 - pTiltX * 3.4;
                                                var cy = 62 - pTiltY * 2.2;
                                                var ph = budsStage.wavePhase;
                                                var col = mCol;
                                                var orbRx = 98, orbRy = 27;

                                                // Near-half (sin > 0) 3D foreground comet tails & luminous water droplets
                                                for (var m = 0; m < 3; m++) {
                                                    var headA = ph * 0.95 + m * (Math.PI * 2 / 3);
                                                    for (var seg = 0; seg < 9; seg++) {
                                                        var ta0 = headA - seg * 0.065;
                                                        var ta1 = headA - (seg + 1) * 0.065;
                                                        if (Math.sin(ta0) > 0.0) {
                                                            var nearBoost = Math.sin(ta0);
                                                            ctx.beginPath();
                                                            ctx.moveTo(cx + Math.cos(ta0) * orbRx, cy + Math.sin(ta0) * orbRy);
                                                            ctx.lineTo(cx + Math.cos(ta1) * orbRx, cy + Math.sin(ta1) * orbRy);
                                                            ctx.lineWidth = (1.5 * (1 - seg / 9)) * (0.75 + 0.35 * nearBoost);
                                                            ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, 0.28 * (1 - seg / 9) * (0.65 + 0.35 * nearBoost));
                                                            ctx.stroke();
                                                        }
                                                    }
                                                    if (Math.sin(headA) > 0.0) {
                                                        var hx = cx + Math.cos(headA) * orbRx;
                                                        var hy = cy + Math.sin(headA) * orbRy;
                                                        ctx.beginPath();
                                                        ctx.arc(hx, hy, 3.6, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(col.r, col.g, col.b, 0.14);
                                                        ctx.fill();
                                                        ctx.beginPath();
                                                        ctx.arc(hx, hy, 1.5, 0, Math.PI * 2);
                                                        ctx.fillStyle = Qt.rgba(1, 1, 1, 0.85);
                                                        ctx.fill();
                                                    }
                                                }

                                                // Front half of tilted 360° Spatial Audio gyroscopic orbit ring
                                                if (sp360) {
                                                    ctx.save();
                                                    ctx.translate(cx, cy);
                                                    ctx.rotate(-0.26);
                                                    ctx.beginPath();
                                                    for (var s3 = 0; s3 <= 28; s3++) {
                                                        var sa = (s3 / 56) * Math.PI * 2;
                                                        var sx = Math.cos(sa) * 80;
                                                        var sy = Math.sin(sa) * 33;
                                                        if (s3 === 0) ctx.moveTo(sx, sy);
                                                        else ctx.lineTo(sx, sy);
                                                    }
                                                    ctx.lineWidth = 1.35;
                                                    ctx.strokeStyle = Qt.rgba(0.22, 0.74, 0.97, 0.45);
                                                    ctx.stroke();
                                                    var nodeA = -ph * 1.4;
                                                    if (Math.sin(nodeA) >= -0.05) {
                                                        ctx.beginPath();
                                                        ctx.arc(Math.cos(nodeA) * 80, Math.sin(nodeA) * 33, 2.7, 0, Math.PI * 2);
                                                        ctx.fillStyle = "#38BDF8";
                                                        ctx.fill();
                                                    }
                                                    ctx.restore();
                                                }
                                            }
                                        }
                                    }

                                    // ── Bottom Control: Native MacShell `GlassSegmented` Water-Droplet Stretching Noise Control ──
                                    // Clicking OR dragging across Off · Ambient · ANC · Adaptive melts the marker into a stretching,
                                    // refractive Liquid Glass water-droplet lens that magnifies the words underneath!
                                    GlassSegmented {
                                        z: 4
                                        x: 12; y: 200
                                        height: 36
                                        segWidth: (budsHeroSlot.width - 28) / 4
                                        readonly property var modeIds: ["off", "ambient", "adaptive", "anc"]
                                        model: ["Off", "Ambient", "Adaptive", "ANC"]
                                        current: Math.max(0, modeIds.indexOf(budsHeroSlot.ncMode))
                                        onPicked: i => {
                                            budsStage.triggerSplash();
                                            barCtx.earbudsAction("set-mode", modeIds[i]);
                                        }
                                        dark: ccPalCtx.dark
                                        textColor: ccPalCtx.fg
                                        fontFamily: ccPalCtx.fam
                                        fontSize: 12
                                        trackColor: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06)
                                        trackBorder: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.13) : Qt.rgba(0, 0, 0, 0.08)
                                        dividerColor: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.15) : Qt.rgba(0, 0, 0, 0.12)
                                        pillColor: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.23) : "#FFFFFF"
                                        baseColor: ccPalCtx.dark ? "#1E222B" : "#F2F4F8"
                                        glass: barCtx.liquidActive
                                        shaderUrl: barCtx.glassShaderUrl
                                        glassLiquid: barCtx.glassLiquid
                                        glassRim: barCtx.glassRim
                                        glassGrain: barCtx.glassGrain
                                        glassTint: barCtx.glassOpacity
                                        borderTint: barCtx.menuBorderColor
                                        lensStrength: 0.36
                                        onGlassFailed: barCtx.glassState = "failed"
                                    }
                                }
                            }

                            // ════════════════════════════════════════════════════════════════
                            // BENTO ROW 2: 360° SPATIAL AUDIO & SAMSUNG GAMING MODE CAPSULES
                            // ════════════════════════════════════════════════════════════════
                            Row {
                                width: parent.width
                                spacing: 8

                                HubBento {
                                    seq: hubPop.openSeq; row: 2; col: 0; cornerR: 33
                                    width: hubCol.halfW; height: 66

                                    CCTile { barCtx: hubPop.barCtx;
                                        id: sp360Tile
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 33
                                        clickable: true
                                        on: barCtx.earbudsState.spatial360
                                        onClicked: {
                                            budsStage.triggerSplash();
                                            barCtx.earbudsAction("toggle-360");
                                        }

                                        CCBtn { barCtx: hubPop.barCtx;
                                            plain: true
                                            t: ccPalCtx; gx: hubg
                                            x: 12; anchors.verticalCenter: parent.verticalCenter
                                            kind: "headphones"
                                            on: barCtx.earbudsState.spatial360
                                        }
                                        Column {
                                            x: 60; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 70
                                            spacing: 1
                                            Text {
                                                width: parent.width; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: I18n.tr("360° Audio")
                                                color: sp360Tile.fg
                                                font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: I18n.tr(barCtx.earbudsState.spatial360 ? "Binaural On" : "Off")
                                                color: sp360Tile.fg2
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                            }
                                        }
                                    }
                                }

                                HubBento {
                                    seq: hubPop.openSeq; row: 2; col: 1; cornerR: 33
                                    width: hubCol.halfW; height: 66

                                    CCTile { barCtx: hubPop.barCtx;
                                        id: gameSyncTile
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 33
                                        clickable: true
                                        on: barCtx.earbudsState.lowLatency
                                        onTint: "#30D158"
                                        onClicked: barCtx.earbudsAction("toggle-latency")

                                        CCBtn { barCtx: hubPop.barCtx;
                                            plain: true
                                            t: ccPalCtx; gx: hubg
                                            x: 12; anchors.verticalCenter: parent.verticalCenter
                                            kind: "gamepad"
                                            on: barCtx.earbudsState.lowLatency
                                            onTint: "#30D158"
                                        }
                                        Column {
                                            x: 60; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 70
                                            spacing: 1
                                            Text {
                                                width: parent.width; elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Gaming Mode")
                                                color: gameSyncTile.fg
                                                font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: I18n.tr(barCtx.earbudsState.lowLatency ? "Low Latency" : "Off")
                                                color: gameSyncTile.fg2
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 12
                                            }
                                        }
                                    }
                                }
                            }

                            // ════════════════════════════════════════════════════════════════
                            // BENTO ROW 3: EQUALIZER SPECTRUM CAPSULE + ROUND TOUCH-LOCK BUTTON
                            // ════════════════════════════════════════════════════════════════
                            Row {
                                width: parent.width
                                spacing: 8

                                HubBento {
                                    seq: hubPop.openSeq; row: 3; col: 0; cornerR: 32
                                    width: parent.width - 72; height: 64

                                    CCTile { barCtx: hubPop.barCtx;
                                        id: eqBentoTile
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 32
                                        clickable: true
                                        onClicked: barCtx.earbudsEqExpanded = !barCtx.earbudsEqExpanded

                                        // 40×40 Spherical Liquid Glass 5-Band Spectrum Medallion (morphs live with active EQ preset!)
                                        Item {
                                            id: eqOrbMedallion
                                            x: 12; anchors.verticalCenter: parent.verticalCenter
                                            width: 40; height: 40

                                            property real pop: 0
                                            Connections {
                                                target: eqStudioSlot
                                                function onPresetNameChanged() { eqOrbPopAnim.restart(); }
                                            }
                                            SequentialAnimation {
                                                id: eqOrbPopAnim
                                                NumberAnimation { target: eqOrbMedallion; property: "pop"; to: 1; duration: 110; easing.type: Easing.OutCubic }
                                                NumberAnimation { target: eqOrbMedallion; property: "pop"; to: 0; duration: 380; easing.type: Easing.OutBack; easing.overshoot: 2.5 }
                                            }
                                            scale: 1 - 0.15 * pop

                                            GGlass {
                                                anchors.fill: parent
                                                gx: hubg
                                                cornerR: 20
                                                thickness: 18
                                                strengthMul: 1.32
                                                tintMul: 0.72
                                                flatInner: 0
                                                shadowAmt: 0.42
                                            }

                                            Canvas {
                                                anchors.fill: parent
                                                antialiasing: true
                                                property real ph: budsStage.wavePhase
                                                property color c1: eqStudioSlot.eqCol1
                                                property color c2: eqStudioSlot.eqCol2
                                                property real v0: eqStudioSlot.b0
                                                property real v1: eqStudioSlot.b1
                                                property real v2: eqStudioSlot.b3
                                                property real v3: eqStudioSlot.b5
                                                property real v4: eqStudioSlot.b6
                                                onPhChanged: requestPaint()
                                                onC1Changed: requestPaint()
                                                onC2Changed: requestPaint()
                                                onV0Changed: requestPaint()
                                                onV2Changed: requestPaint()
                                                onV4Changed: requestPaint()
                                                onPaint: {
                                                    var ctx = getContext("2d");
                                                    ctx.reset();
                                                    var cx = width / 2, cy = height / 2;
                                                    ctx.save();
                                                    ctx.beginPath();
                                                    ctx.arc(cx, cy, 18.6, 0, Math.PI * 2);
                                                    ctx.clip();

                                                    // Swirling dual-tone EQ mood aurora inside the glass sphere
                                                    var lx = cx + Math.cos(ph * 1.15) * 5.2;
                                                    var ly = cy + Math.sin(ph * 1.15) * 5.2;
                                                    var g1 = ctx.createRadialGradient(lx, ly, 1, lx, ly, 16);
                                                    g1.addColorStop(0.0, Qt.rgba(c1.r, c1.g, c1.b, 0.65));
                                                    g1.addColorStop(1.0, Qt.rgba(c1.r, c1.g, c1.b, 0.0));
                                                    ctx.fillStyle = g1;
                                                    ctx.fillRect(0, 0, width, height);

                                                    var lx2 = cx + Math.cos(-ph * 0.95 + 2.0) * 5.5;
                                                    var ly2 = cy + Math.sin(-ph * 0.95 + 2.0) * 5.5;
                                                    var g2 = ctx.createRadialGradient(lx2, ly2, 1, lx2, ly2, 15);
                                                    g2.addColorStop(0.0, Qt.rgba(c2.r, c2.g, c2.b, 0.55));
                                                    g2.addColorStop(1.0, Qt.rgba(c2.r, c2.g, c2.b, 0.0));
                                                    ctx.fillStyle = g2;
                                                    ctx.fillRect(0, 0, width, height);

                                                    // Top-left spherical droplet specular sheen
                                                    var sh = ctx.createRadialGradient(cx - 5.5, cy - 7.5, 0.5, cx - 4, cy - 5.5, 12.5);
                                                    sh.addColorStop(0.0, Qt.rgba(1, 1, 1, 0.32));
                                                    sh.addColorStop(1.0, Qt.rgba(1, 1, 1, 0.0));
                                                    ctx.fillStyle = sh;
                                                    ctx.fillRect(0, 0, width, height);

                                                    // 5 sculpted rounded EQ spectrum bars reflecting the active frequency curve
                                                    var vals = [v0, v1, v2, v3, v4];
                                                    ctx.lineCap = "round";
                                                    ctx.lineWidth = 2.15;
                                                    ctx.strokeStyle = Qt.rgba(1, 1, 1, 0.95);
                                                    for (var bi = 0; bi < 5; bi++) {
                                                        var bx = cx + (bi - 2) * 3.65;
                                                        var wob = 1.1 * Math.sin(ph * 2.2 + bi * 0.9);
                                                        var bh = Math.max(3.4, Math.min(15.5, 7.6 + vals[bi] * 5.8 + wob));
                                                        ctx.beginPath();
                                                        ctx.moveTo(bx, cy - bh / 2);
                                                        ctx.lineTo(bx, cy + bh / 2);
                                                        ctx.stroke();
                                                    }
                                                    ctx.restore();
                                                }
                                            }

                                            CornerBorder {
                                                z: 2
                                                anchors.fill: parent
                                                cornerR: 20
                                                dark: hubg.dark
                                                tint: barCtx.menuBorderColor
                                                amount: 1
                                                lineW: 1.0
                                            }
                                        }

                                        Column {
                                            x: 60; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 102
                                            spacing: 1
                                            Text {
                                                textFormat: Text.PlainText
                                                text: I18n.tr("Equalizer")
                                                color: ccPalCtx.fg
                                                font.family: barCtx.fontForWeight(Font.DemiBold, ccPalCtx.fam)
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                            }
                                            MorphText {
                                                animateWidth: false; duration: 320
                                                width: parent.width; elide: Text.ElideRight
                                                text: eqStudioSlot.presetLabel(eqStudioSlot.presetName)
                                                color: ccPalCtx.fg2
                                                opacity: 0.78
                                                font.family: barCtx.fontForWeight(Font.Normal, ccPalCtx.fam); font.pixelSize: 11
                                            }
                                        }

                                        Rectangle {
                                            anchors.right: parent.right; anchors.rightMargin: 14
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 24; height: 24; radius: 12
                                            color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, barCtx.earbudsEqExpanded ? 0.14 : 0.07)
                                                              : Qt.rgba(0, 0, 0, barCtx.earbudsEqExpanded ? 0.10 : 0.05)
                                            border.width: 0.6
                                            border.color: Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.14 : 0.25)
                                            Glyph {
                                                anchors.centerIn: parent
                                                width: 10; height: 10
                                                kind: "chevR"
                                                rotation: barCtx.earbudsEqExpanded ? 90 : 0
                                                Behavior on rotation { NumberAnimation { duration: 260; easing.type: Easing.OutBack; easing.overshoot: 1.9 } }
                                                color: barCtx.earbudsEqExpanded ? ccPalCtx.fg : ccPalCtx.fg2
                                            }
                                        }
                                    }
                                }

                                // 1-Cell Circle Button: Touchpad Lock (turns solid white when locked, exact Control Center circle tile!)
                                HubBento {
                                    seq: hubPop.openSeq; row: 3; col: 1; cornerR: 32
                                    width: 64; height: 64

                                    CCTile { barCtx: hubPop.barCtx;
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 32
                                        clickable: true
                                        on: barCtx.earbudsState.touchLock
                                        onClicked: barCtx.earbudsAction("toggle-touch")

                                        CCBtn { barCtx: hubPop.barCtx;
                                            plain: true
                                            t: ccPalCtx; gx: hubg
                                            anchors.centerIn: parent
                                            kind: "lock"
                                            on: barCtx.earbudsState.touchLock
                                        }
                                    }
                                }
                            }

                            // ════════════════════════════════════════════════════════════════
                            // BENTO ROW 4: MINIMAL TAHOE 2D WATER-DROPLET EQUALIZER DROPDOWN
                            // ════════════════════════════════════════════════════════════════
                            HubBento {
                                id: eqStudioSlot
                                seq: hubPop.openSeq; row: 4; col: 0; cornerR: 21
                                width: parent.width
                                readonly property var eqList: barCtx.earbudsState.supportedEq || ["Normal", "Bass Boost", "Soft", "Dynamic", "Clear", "Treble Boost"]
                                readonly property int eqRows: Math.max(2, Math.ceil(Math.max(1, eqList.length) / 3))
                                readonly property real fullEqH: 10 + eqRows * 30 + (eqRows - 1) * 2
                                property real openP: barCtx.earbudsEqExpanded ? 1 : 0
                                Behavior on openP {
                                    NumberAnimation {
                                        duration: barCtx.earbudsEqExpanded ? 380 : 210
                                        easing.type: barCtx.earbudsEqExpanded ? Easing.OutBack : Easing.OutCubic
                                        easing.overshoot: 1.14
                                    }
                                }
                                height: Math.max(0, Math.round(fullEqH * Math.min(1.0, openP)))
                                visible: openP > 0.008
                                glow: openP > 0.92
                                readonly property string presetName: barCtx.earbudsState.eqPreset || "Dynamic"
                                // "Clear" alone is the button that empties a list
                                function presetLabel(name) { return I18n.tr(name === "Clear" ? "Clear Sound" : name); }
                                readonly property int activeIdx: Math.max(0, eqList.indexOf(presetName))

                                // Drives the 40×40 5-band spectrum medallion (`eqOrbMedallion`) on the collapsed Equalizer capsule above
                                readonly property var eqProfiles: ({
                                    "Normal":       { c1: "#94A3B8", c2: "#CBD5E1", b: [ 0.00,  0.00,  0.00,  0.00,  0.00,  0.00,  0.00] },
                                    "Bass Boost":   { c1: "#FB7185", c2: "#F59E0B", b: [ 0.92,  0.76,  0.32, -0.06,  0.04,  0.10,  0.08] },
                                    "Soft":         { c1: "#34D399", c2: "#2DD4BF", b: [ 0.24,  0.32,  0.18, -0.06, -0.26, -0.46, -0.58] },
                                    "Dynamic":      { c1: "#38BDF8", c2: "#A78BFA", b: [ 0.82,  0.54, -0.18, -0.10,  0.38,  0.74,  0.86] },
                                    "Clear":        { c1: "#22D3EE", c2: "#60A5FA", b: [-0.26, -0.14,  0.20,  0.70,  0.86,  0.52,  0.30] },
                                    "Treble Boost": { c1: "#C084FC", c2: "#F472B6", b: [-0.14, -0.08,  0.04,  0.24,  0.60,  0.86,  0.96] }
                                })
                                readonly property var curProf: Object.prototype.hasOwnProperty.call(eqProfiles, presetName) ? eqProfiles[presetName] : eqProfiles["Dynamic"]

                                property color eqCol1: curProf.c1
                                property color eqCol2: curProf.c2
                                Behavior on eqCol1 { ColorAnimation { duration: 380; easing.type: Easing.OutCubic } }
                                Behavior on eqCol2 { ColorAnimation { duration: 380; easing.type: Easing.OutCubic } }

                                property real b0: curProf.b[0]
                                property real b1: curProf.b[1]
                                property real b3: curProf.b[3]
                                property real b5: curProf.b[5]
                                property real b6: curProf.b[6]
                                Behavior on b0 { NumberAnimation { duration: 420; easing.type: Easing.OutBack; easing.overshoot: 1.45 } }
                                Behavior on b1 { NumberAnimation { duration: 420; easing.type: Easing.OutBack; easing.overshoot: 1.45 } }
                                Behavior on b3 { NumberAnimation { duration: 420; easing.type: Easing.OutBack; easing.overshoot: 1.45 } }
                                Behavior on b5 { NumberAnimation { duration: 420; easing.type: Easing.OutBack; easing.overshoot: 1.45 } }
                                Behavior on b6 { NumberAnimation { duration: 420; easing.type: Easing.OutBack; easing.overshoot: 1.45 } }

                                Item {
                                    id: eqCardBody
                                    width: parent.width
                                    height: eqStudioSlot.fullEqH
                                    y: -(1 - Math.min(1.0, eqStudioSlot.openP)) * 10
                                    scale: 0.95 + 0.05 * eqStudioSlot.openP
                                    transformOrigin: Item.Top
                                    opacity: Math.max(0, Math.min(1, eqStudioSlot.openP * 1.35))

                                    // Optical water-coalescing focus pull during unfold/fold (matches `hubPop` & `volPop`)
                                    readonly property bool unfolding: eqStudioSlot.openP > 0.01 && Math.abs(eqStudioSlot.openP - 1) > 0.012
                                    layer.enabled: unfolding
                                    layer.smooth: true
                                    layer.effect: MultiEffect {
                                        blurEnabled: true
                                        blurMax: 24
                                        blur: Math.pow(Math.max(0, 1 - Math.min(1, eqStudioSlot.openP)), 1.35) * 0.65
                                        autoPaddingEnabled: true
                                    }

                                    CCTile { barCtx: hubPop.barCtx;
                                        anchors.fill: parent
                                        t: ccPalCtx; gx: hubg; radius: 21

                                        // Borderless 2D Tahoe Segmented Water Surface (exact 2D sibling of `GlassSegmented.qml`)
                                        Item {
                                            id: eqSeg2D
                                            x: 5; y: 5
                                            width: parent.width - 10
                                            height: parent.height - 10

                                            readonly property int cols: 3
                                            readonly property int rows: Math.max(2, Math.ceil(Math.max(1, count) / cols))
                                            readonly property real colGap: 2
                                            readonly property real rowGap: 2
                                            readonly property real cellW: (width - colGap * (cols - 1)) / cols
                                            readonly property real cellH: (height - rowGap * (rows - 1)) / rows
                                            readonly property int count: eqStudioSlot.eqList.length

                                            function cellX(i) { return (i % cols) * (cellW + colGap); }
                                            function cellY(i) { return Math.floor(i / cols) * (cellH + rowGap); }

                                            // 4 independent edges for 2D viscous surface-tension stretching
                                            property real pL: 0
                                            property real pR: 100
                                            property real pT: 0
                                            property real pB: 30
                                            property int tgtIdx: eqStudioSlot.activeIdx
                                            property int hovIdx: -1
                                            property bool ready: false
                                            property bool dragging: false

                                            // Water-droplet refraction state: swells into pure magnifying Liquid Glass while touched or sliding
                                            property bool hold: false
                                            readonly property bool glassOn: eqMa.pressed || hold
                                            property real pressT: glassOn ? 1 : 0
                                            Behavior on pressT {
                                                NumberAnimation {
                                                    duration: eqSeg2D.glassOn ? 400 : 320
                                                    easing.type: Easing.OutBack
                                                    easing.overshoot: 2.2
                                                }
                                            }
                                            Timer { id: eqHoldT; interval: 480; onTriggered: eqSeg2D.hold = false }

                                            // Subtle clear-water meniscus ripple ring on selection
                                            property real ripP: 1
                                            property int ripIdx: 0
                                            NumberAnimation {
                                                id: eqRipAnim
                                                target: eqSeg2D; property: "ripP"
                                                from: 0; to: 1; duration: 440
                                                easing.type: Easing.OutCubic
                                            }
                                            function triggerRipple(i) { ripIdx = i; eqRipAnim.restart(); }

                                            NumberAnimation { id: animEqL; target: eqSeg2D; property: "pL" }
                                            NumberAnimation { id: animEqR; target: eqSeg2D; property: "pR" }
                                            NumberAnimation { id: animEqT; target: eqSeg2D; property: "pT" }
                                            NumberAnimation { id: animEqB; target: eqSeg2D; property: "pB" }

                                            function snapTo(i) {
                                                var idx = Math.max(0, Math.min(count - 1, i));
                                                tgtIdx = idx;
                                                pL = cellX(idx); pR = pL + cellW;
                                                pT = cellY(idx); pB = pT + cellH;
                                            }

                                            function settleTo(i) {
                                                if (i < 0 || i >= count) return;
                                                var tl = cellX(i), tr = tl + cellW;
                                                var tt = cellY(i), tb = tt + cellH;
                                                if (!ready || cellW <= 1) { snapTo(i); return; }
                                                tgtIdx = i;
                                                var moveRight = tr >= pR;
                                                var moveDown = tb >= pB;
                                                animEqL.stop(); animEqR.stop(); animEqT.stop(); animEqB.stop();

                                                var leadX = moveRight ? animEqR : animEqL;
                                                var trailX = moveRight ? animEqL : animEqR;
                                                leadX.duration = 285;  leadX.easing.type = Easing.OutBack;  leadX.easing.overshoot = 1.55;
                                                trailX.duration = 430; trailX.easing.type = Easing.OutBack; trailX.easing.overshoot = 0.85;

                                                var leadY = moveDown ? animEqB : animEqT;
                                                var trailY = moveDown ? animEqT : animEqB;
                                                leadY.duration = 285;  leadY.easing.type = Easing.OutBack;  leadY.easing.overshoot = 1.45;
                                                trailY.duration = 420; trailY.easing.type = Easing.OutBack; trailY.easing.overshoot = 0.85;

                                                animEqL.to = tl; animEqR.to = tr;
                                                animEqT.to = tt; animEqB.to = tb;
                                                animEqL.start(); animEqR.start();
                                                animEqT.start(); animEqB.start();
                                            }

                                            function commit(i) {
                                                var idx = Math.max(0, Math.min(count - 1, i));
                                                hold = true; eqHoldT.restart();
                                                if (idx !== tgtIdx) triggerRipple(idx);
                                                settleTo(idx);
                                                if (idx !== eqStudioSlot.activeIdx) {
                                                    barCtx.earbudsAction("set-eq", eqStudioSlot.eqList[idx]);
                                                }
                                            }

                                            onWidthChanged: if (ready && !animEqL.running && !animEqR.running && !dragging && !eqMa.pressed) snapTo(eqStudioSlot.activeIdx)
                                            Component.onCompleted: Qt.callLater(function() { snapTo(eqStudioSlot.activeIdx); ready = true; })

                                            Connections {
                                                target: eqStudioSlot
                                                function onActiveIdxChanged() {
                                                    if (!eqSeg2D.ready || eqSeg2D.dragging || eqMa.pressed) return;
                                                    if (eqStudioSlot.activeIdx === eqSeg2D.tgtIdx && (animEqL.running || animEqT.running)) return;
                                                    eqSeg2D.hold = true; eqHoldT.restart();
                                                    eqSeg2D.triggerRipple(eqStudioSlot.activeIdx);
                                                    eqSeg2D.settleTo(eqStudioSlot.activeIdx);
                                                }
                                            }

                                            // 1. Whisper-faint 1px vertical dividers between unselected neighbors (auto-dissolve next to active droplet)
                                            Repeater {
                                                model: eqSeg2D.rows * (eqSeg2D.cols - 1)
                                                delegate: Rectangle {
                                                    required property int index
                                                    readonly property int rowIdx: Math.floor(index / (eqSeg2D.cols - 1))
                                                    readonly property int colIdx: index % (eqSeg2D.cols - 1)
                                                    readonly property int leftCell: rowIdx * eqSeg2D.cols + colIdx
                                                    readonly property int rightCell: leftCell + 1
                                                    visible: rightCell < eqSeg2D.count
                                                    width: 1; height: 13
                                                    x: Math.round(eqSeg2D.cellX(leftCell) + eqSeg2D.cellW + eqSeg2D.colGap * 0.5)
                                                    y: Math.round(eqSeg2D.cellY(leftCell) + (eqSeg2D.cellH - height) / 2)
                                                    color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.11)
                                                    opacity: (eqSeg2D.tgtIdx === leftCell || eqSeg2D.tgtIdx === rightCell) ? 0 : 1
                                                    Behavior on opacity { NumberAnimation { duration: 200 } }
                                                }
                                            }

                                            // 2. Monochrome translucent water-meniscus ripple ring
                                            Rectangle {
                                                visible: eqSeg2D.ripP < 0.99
                                                x: eqSeg2D.cellX(eqSeg2D.ripIdx)
                                                y: eqSeg2D.cellY(eqSeg2D.ripIdx)
                                                width: eqSeg2D.cellW; height: eqSeg2D.cellH
                                                radius: height / 2
                                                scale: 0.86 + 0.22 * eqSeg2D.ripP
                                                color: "transparent"
                                                border.width: 1
                                                border.color: Qt.rgba(1, 1, 1, (ccPalCtx.dark ? 0.20 : 0.32) * (1 - eqSeg2D.ripP))
                                            }

                                            // 3. The 2D Water-Droplet Marker: calm monochrome capsule at rest, magnifying Liquid Glass lens while moving
                                            Item {
                                                id: eqMarker
                                                z: 2
                                                readonly property real gw: 4.5
                                                readonly property real gh: 2.2
                                                x: eqSeg2D.pL - gw * eqSeg2D.pressT / 2
                                                y: eqSeg2D.pT - gh * eqSeg2D.pressT / 2
                                                width: Math.max(24, eqSeg2D.pR - eqSeg2D.pL + gw * eqSeg2D.pressT)
                                                height: Math.max(20, eqSeg2D.pB - eqSeg2D.pT + gh * eqSeg2D.pressT)
                                                readonly property real rad: Math.min(width, height) / 2

                                                Rectangle {
                                                    anchors.fill: parent
                                                    radius: eqMarker.rad
                                                    color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.23) : "#FFFFFF"
                                                    border.width: 1
                                                    border.color: ccPalCtx.dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.08)
                                                    opacity: barCtx.liquidActive ? Math.max(0, Math.min(1, 1 - eqSeg2D.pressT * 1.4)) : 1
                                                }

                                                Loader {
                                                    anchors.fill: parent
                                                    active: barCtx.liquidActive && eqSeg2D.pressT > 0.02
                                                    opacity: Math.max(0, Math.min(1, eqSeg2D.pressT * 1.55))
                                                    sourceComponent: Item {
                                                        GGlass {
                                                            anchors.fill: parent
                                                            gx: hubg
                                                            cornerR: eqMarker.rad
                                                            thickness: 20
                                                            strengthMul: 1.52
                                                            tintMul: 0.40
                                                            flatInner: 1
                                                            shadowAmt: 0.45
                                                        }
                                                        CornerBorder {
                                                            z: 2
                                                            anchors.fill: parent
                                                            cornerR: eqMarker.rad
                                                            dark: hubg.dark
                                                            tint: barCtx.menuBorderColor
                                                            amount: 1
                                                            lineW: 0.9
                                                        }
                                                        Rectangle {
                                                            anchors.fill: parent
                                                            radius: eqMarker.rad
                                                            gradient: Gradient {
                                                                GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.16 : 0.24) }
                                                                GradientStop { position: 0.5; color: Qt.rgba(1, 1, 1, 0.02) }
                                                                GradientStop { position: 1.0; color: Qt.rgba(1, 1, 1, ccPalCtx.dark ? 0.05 : 0.09) }
                                                            }
                                                        }
                                                    }
                                                }
                                            }

                                            // 4. Pure Minimalist Preset Typography (zero boxes, zero colored dots)
                                            Repeater {
                                                model: eqStudioSlot.eqList
                                                delegate: Item {
                                                    z: 3
                                                    required property string modelData
                                                    required property int index
                                                    readonly property bool active: eqSeg2D.tgtIdx === index
                                                    readonly property bool hovered: eqSeg2D.hovIdx === index
                                                    x: eqSeg2D.cellX(index)
                                                    y: eqSeg2D.cellY(index)
                                                    width: eqSeg2D.cellW
                                                    height: eqSeg2D.cellH

                                                    Text {
                                                        anchors.centerIn: parent
                                                        textFormat: Text.PlainText
                                                        text: eqStudioSlot.presetLabel(modelData)
                                                        color: ccPalCtx.fg
                                                        opacity: active ? 1.0 : (hovered ? 0.98 : 0.86)
                                                        Behavior on opacity { NumberAnimation { duration: 180 } }
                                                        scale: active ? (1.0 + 0.03 * eqSeg2D.pressT) : 1.0
                                                        font.family: barCtx.fontForWeight(active ? Font.DemiBold : Font.Medium, ccPalCtx.fam)
                                                        font.pixelSize: 12
                                                        font.weight: active ? Font.DemiBold : Font.Medium
                                                    }
                                                }
                                            }

                                            // 5. Unified Click & 2D Viscous Water-Droplet Drag Surface
                                            MouseArea {
                                                id: eqMa
                                                z: 4
                                                anchors.fill: parent
                                                anchors.margins: -3
                                                hoverEnabled: true
                                                preventStealing: true
                                                cursorShape: Qt.PointingHandCursor

                                                property real pressX: 0
                                                property real pressY: 0
                                                property real lastX: 0
                                                property real lastY: 0
                                                property real grabX: 0
                                                property real grabY: 0
                                                property real vx: 0
                                                property real vy: 0

                                                function pt(m) { return eqMa.mapToItem(eqSeg2D, m.x, m.y); }
                                                function idxAt(px, py) {
                                                    var c = Math.max(0, Math.min(eqSeg2D.cols - 1, Math.floor(px / Math.max(1, eqSeg2D.cellW + eqSeg2D.colGap))));
                                                    var r = Math.max(0, Math.min(eqSeg2D.rows - 1, Math.floor(py / Math.max(1, eqSeg2D.cellH + eqSeg2D.rowGap))));
                                                    return Math.max(0, Math.min(eqSeg2D.count - 1, r * eqSeg2D.cols + c));
                                                }

                                                onEntered: eqSeg2D.hovIdx = -1
                                                onExited: eqSeg2D.hovIdx = -1

                                                onPressed: mouse => {
                                                    eqHoldT.stop(); eqSeg2D.hold = false;
                                                    animEqL.stop(); animEqR.stop(); animEqT.stop(); animEqB.stop();
                                                    var p = pt(mouse);
                                                    pressX = p.x; pressY = p.y;
                                                    lastX = p.x;  lastY = p.y;
                                                    vx = 0; vy = 0;
                                                    var cx = (eqSeg2D.pL + eqSeg2D.pR) / 2;
                                                    var cy = (eqSeg2D.pT + eqSeg2D.pB) / 2;
                                                    var inside = Math.abs(p.x - cx) <= eqSeg2D.cellW * 0.6 && Math.abs(p.y - cy) <= eqSeg2D.cellH * 0.6;
                                                    grabX = inside ? (p.x - cx) : 0;
                                                    grabY = inside ? (p.y - cy) : 0;
                                                    eqSeg2D.dragging = false;
                                                }

                                                onPositionChanged: mouse => {
                                                    var p = pt(mouse);
                                                    eqSeg2D.hovIdx = idxAt(p.x, p.y);
                                                    if (!pressed) return;
                                                    if (!eqSeg2D.dragging && (Math.abs(p.x - pressX) > 4 || Math.abs(p.y - pressY) > 4)) {
                                                        eqSeg2D.dragging = true;
                                                    }
                                                    if (!eqSeg2D.dragging) return;
                                                    var w = eqSeg2D.cellW, h = eqSeg2D.cellH;
                                                    var minCx = w / 2, maxCx = eqSeg2D.width - w / 2;
                                                    var minCy = h / 2, maxCy = eqSeg2D.height - h / 2;
                                                    var cx = Math.max(minCx, Math.min(maxCx, p.x - grabX));
                                                    var cy = Math.max(minCy, Math.min(maxCy, p.y - grabY));
                                                    vx = vx * 0.5 + (p.x - lastX) * 0.5;
                                                    vy = vy * 0.5 + (p.y - lastY) * 0.5;
                                                    lastX = p.x; lastY = p.y;
                                                    // Subtle viscous velocity stretch along drag vector
                                                    var sx = Math.min(6, Math.abs(vx) * 0.35);
                                                    var sy = Math.min(3, Math.abs(vy) * 0.25);
                                                    eqSeg2D.pL = cx - w / 2 - (vx < 0 ? sx : 0);
                                                    eqSeg2D.pR = cx + w / 2 + (vx > 0 ? sx : 0);
                                                    eqSeg2D.pT = cy - h / 2 - (vy < 0 ? sy : 0);
                                                    eqSeg2D.pB = cy + h / 2 + (vy > 0 ? sy : 0);
                                                    eqSeg2D.tgtIdx = idxAt(cx, cy);
                                                }

                                                onReleased: mouse => {
                                                    var p = pt(mouse);
                                                    var target = eqSeg2D.dragging
                                                        ? idxAt((eqSeg2D.pL + eqSeg2D.pR) / 2 + vx * 4, (eqSeg2D.pT + eqSeg2D.pB) / 2 + vy * 4)
                                                        : idxAt(p.x, p.y);
                                                    eqSeg2D.dragging = false;
                                                    eqSeg2D.commit(target);
                                                }

                                                onCanceled: {
                                                    eqSeg2D.dragging = false;
                                                    eqSeg2D.settleTo(eqStudioSlot.activeIdx);
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    
}
