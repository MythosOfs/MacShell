// macOS Tahoe style Weather widget.
//   size:  "small" 158x158 · "medium" 338x158 · "large" 338x354   (macOS point sizes, times scaleF)
//   style: "liquid" – Liquid Glass: the wallpaper behind the widget is blurred + refracted by liquidglass.frag, using the
//                     Appearance sliders (Translucency / Blur / Liquid strength)
//          "normal" – solid card (same as the Calendar widget)
//   The look (glass, tint, text colours, border) is the same as the Clock and Calendar widgets: it follows the shell's
//   Dark / Light setting.
//
// The item's own x / y are its position on the screen, which is how the glass knows which part of the wallpaper
// sits behind it (it follows the widget while it is dragged).
import QtQuick
import "shared/Fonts.js" as Fonts
import "shared/I18n.js" as I18n
import "shared"

Item {
    id: w

    // ── look ──
    property string style: "liquid"
    property string size: "small"
    property real scaleF: 1.0
    property string fam: "Open Runde"
    property real screenX: x
    property real screenY: y

    // ── data (from MacWidgets) ──
    property string city: "—"
    property bool located: true         // show the little location arrow (automatic location)
    property bool hasData: false
    property int temp: 0
    property int hi: 0
    property int lo: 0
    property string cond: "Loading…"
    property string kind: "sun"         // WeatherIcon kind
    property bool isDay: true
    property string unitSuffix: "°"
    property var hourly: []             // [{ h: "Now", t: 58, k: "sun" }, ...]
    property var daily: []              // [{ d: "Today", lo: 56, hi: 79, k: "sun" }, ...]

    // ── liquid glass inputs (the Appearance sliders) ──
    property bool glassReady: false     // liquidglass.frag.qsb compiled
    property url shaderUrl: ""
    property url wallUrl: ""
    property string wallVideo: ""        // animated wallpaper to play behind the glass ("" = none / real-time glass off)
    property Item glassSource: null      // WidgetGlassSource shared by all glass widgets on this screen
    property Item sharedWall: null       // MacWidgets: the window's one screen-sized LiveWall, shown through WallCrop
    property real screenW: 1920
    property real screenH: 1080
    property real glassOpacity: 0.42    // Translucency
    property real glassBlur: 5          // Blur
    property real glassLiquid: 1.0      // Liquid strength
    property real glassRim: 0.45
    property color borderTint: "#8A9AB5"      // Control Center border colour
    property real glassGrain: 0.03
    property bool darkGlass: true
    property color tintColor: "transparent"   // "Tinted" style: accent wash laid over the glass, under the content
    property bool preview: false        // inside the Settings gallery: no wallpaper, simplified glass

    // ── desktop edit mode ──
    property bool editing: false

    signal glassFailed()                // the shader did not compile / load → MacWidgets falls back to the frosted card

    readonly property bool isSmall: size === "small"
    readonly property bool isMedium: size === "medium"
    readonly property bool isLarge: size === "large"
    // Small / Medium are slightly enlarged; Large shares the widened footprint without stretching its vertical content.
    readonly property real s: scaleF * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1.0))
    readonly property real radiusPx: 28 * s
    readonly property bool glassOn: style === "liquid" && glassReady && !preview && wallUrl !== ""
    width: (isSmall ? 158 : (isLarge ? 358 : 338)) * s
    height: (isLarge ? 354 : 168) * scaleF

    function showIcon(k) {
        return k === "sun" || k === "moon" || k === "partly" || k === "partlyNight"
            || k === "cloud" || k === "fog" || k === "rain" || k === "snow" || k === "storm";
    }

    // ── light / dark (same rules as the Clock and Calendar widgets) ──
    readonly property bool dark: darkGlass
    readonly property color fg: dark ? Qt.rgba(1, 1, 1, 0.96) : Qt.rgba(0, 0, 0, 0.86)
    readonly property color fgSub: dark ? Qt.rgba(1, 1, 1, 0.62) : Qt.rgba(0, 0, 0, 0.52)
    readonly property color fgHour: dark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.70)
    readonly property color line: dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
    readonly property color barTrack: dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.14)
    readonly property color barFill: dark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.62)
    // glass tint: the same as Clock / Calendar, so dark (light mode) / white (dark mode) text stays readable on any wallpaper
    readonly property real tint: Math.min(0.92, dark ? 0.06 + glassOpacity * 0.5 : 0.45 + glassOpacity * 0.9)

    // ───────────────────────── background ─────────────────────────
    // Normal: solid card
    Rectangle {
        anchors.fill: parent
        visible: w.style === "normal"
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.dark ? "#3A3A3D" : "#FFFFFF" }
            GradientStop { position: 1.0; color: w.dark ? "#2A2A2D" : "#EFEFF3" }
        }
    }

    // Liquid fallback / gallery preview: frosted card (while the shader builds, if it fails, and in Settings)
    Rectangle {
        anchors.fill: parent
        visible: w.style === "liquid" && !w.glassOn
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.dark ? Qt.rgba(0.22, 0.22, 0.25, 0.82) : Qt.rgba(1.0, 1.0, 1.0, 0.88) }
            GradientStop { position: 1.0; color: w.dark ? Qt.rgba(0.13, 0.13, 0.15, 0.82) : Qt.rgba(0.92, 0.92, 0.95, 0.88) }
        }
        Rectangle {
            anchors.fill: parent
            radius: parent.radius
            gradient: Gradient {
                GradientStop { position: 0.0; color: Qt.rgba(1, 1, 1, w.dark ? 0.10 : 0.35) }
                GradientStop { position: 0.6; color: Qt.rgba(1, 1, 1, 0.0) }
            }
        }
    }

    // Liquid Glass: wallpaper crop → blur → refraction shader (the same maths as the Dock)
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

    // Control Center border (all styles): thin, fades out at the top-right / bottom-left corners, in the wallpaper's colour
    CornerBorder {
        z: 2
        anchors.fill: parent
        cornerR: w.radiusPx
        dark: w.dark
        tint: w.borderTint
        lineW: 0.8
    }

    // ───────────────────────── content ─────────────────────────
    readonly property real pad: 15 * s

    // city (+ location arrow)
    Row {
        x: w.pad
        y: w.pad - 1 * w.s
        spacing: 4 * w.s
        Text {
            id: cityText
            textFormat: Text.PlainText
            text: w.city
            width: Math.min(implicitWidth, 158 * w.s - 2 * w.pad - (w.located ? 14 * w.s : 0))
            elide: Text.ElideRight
            color: w.fg
            font.family: Fonts.forWeight(Font.DemiBold, w.fam)
            font.pixelSize: 15 * w.s
            font.weight: Font.DemiBold
        }
        Canvas {
            visible: w.located
            anchors.verticalCenter: cityText.verticalCenter
            anchors.verticalCenterOffset: 1 * w.s
            width: 9 * w.s
            height: 9 * w.s
            onWidthChanged: requestPaint()
            Connections { target: w; function onDarkChanged() { loc.requestPaint(); } }
            id: loc
            onPaint: {
                var ctx = getContext("2d");
                ctx.reset();
                ctx.clearRect(0, 0, width, height);
                ctx.fillStyle = w.dark ? "white" : "#1c1c1e";
                ctx.beginPath();            // location arrow, pointing up-right
                ctx.moveTo(width, 0);
                ctx.lineTo(0.05 * width, 0.42 * height);
                ctx.lineTo(0.58 * width, 0.46 * height);
                ctx.lineTo(0.62 * width, 1.0 * height);
                ctx.closePath();
                ctx.fill();
            }
        }
    }

    // big temperature
    Text {
        x: w.pad - 1 * w.s
        y: 30 * w.s
        textFormat: Text.PlainText
        text: w.hasData ? (w.temp + w.unitSuffix) : "–°"
        color: w.fg
        font.family: w.fam
        font.pixelSize: 46 * w.s
        font.weight: Font.Light
    }

    // condition + high / low (bottom-left; top-right in the large widget)
    Column {
        id: condCol
        width: w.isLarge ? 150 * w.s : 158 * w.s - 2 * w.pad
        x: w.isLarge ? w.width - w.pad - width : w.pad
        y: w.isLarge ? 36 * w.s : 158 * w.s - w.pad + 1 * w.s - implicitHeight
        spacing: 1 * w.s

        Item {
            visible: w.showIcon(w.kind)
            width: parent.width
            height: visible ? 23 * w.s : 0
            WeatherIcon {
                x: w.isLarge ? parent.width - width : 0
                kind: w.kind
                size: 20 * w.s
            }
        }
        Text {
            width: parent.width
            horizontalAlignment: w.isLarge ? Text.AlignRight : Text.AlignLeft
            textFormat: Text.PlainText
            text: I18n.tr(w.cond)
            elide: Text.ElideRight
            color: w.fg
            font.family: Fonts.forWeight(Font.DemiBold, w.fam)
            font.pixelSize: 14 * w.s
            font.weight: Font.DemiBold
        }
        Text {
            width: parent.width
            horizontalAlignment: w.isLarge ? Text.AlignRight : Text.AlignLeft
            textFormat: Text.PlainText
            text: w.hasData ? (I18n.tr("H:") + w.hi + w.unitSuffix + " " + I18n.tr("L:") + w.lo + w.unitSuffix) : " "
            color: w.fg
            font.family: Fonts.forWeight(Font.DemiBold, w.fam)
            font.pixelSize: 14 * w.s
            font.weight: Font.DemiBold
        }
    }


    // ── medium: hourly forecast on the right ──
    Rectangle {   // divider
        visible: w.isMedium
        x: 164 * w.s; y: 16 * w.s
        width: 1; height: w.height - 32 * w.s
        color: w.line
    }
    Row {
        visible: w.isMedium
        x: 172 * w.s
        anchors.verticalCenter: parent.verticalCenter
        Repeater {
            model: w.isMedium ? w.hourly.slice(0, 4) : []
            delegate: WeatherHourCol {
                required property var modelData
                info: modelData
                wd: w
                colW: (w.width - 172 * w.s - w.pad + 4 * w.s) / 4
            }
        }
    }

    // ── large: hourly strip + 5-day list ──
    Rectangle { visible: w.isLarge; x: w.pad; y: 134 * w.s; width: w.width - 2 * w.pad; height: 1; color: w.line }
    Row {
        visible: w.isLarge
        x: w.pad
        y: 142 * w.s
        Repeater {
            model: w.isLarge ? w.hourly.slice(0, 6) : []
            delegate: WeatherHourCol {
                required property var modelData
                info: modelData
                wd: w
                colW: (w.width - 2 * w.pad) / 6
            }
        }
    }
    Rectangle { visible: w.isLarge; x: w.pad; y: 206 * w.s; width: w.width - 2 * w.pad; height: 1; color: w.line }
    Column {
        id: dailyCol
        visible: w.isLarge
        x: w.pad
        y: 210 * w.s
        width: w.width - 2 * w.pad
        readonly property var days: w.daily.slice(0, 5)
        readonly property real minT: { var m = 1e9; for (var i = 0; i < days.length; i++) m = Math.min(m, days[i].lo); return m; }
        readonly property real maxT: { var m = -1e9; for (var i = 0; i < days.length; i++) m = Math.max(m, days[i].hi); return m; }
        Repeater {
            model: dailyCol.days
            delegate: Item {
                id: dr
                required property var modelData
                width: dailyCol.width
                height: 27 * w.s
                readonly property real span: Math.max(1, dailyCol.maxT - dailyCol.minT)
                Text {
                    x: 0
                    width: 66 * w.s
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr(dr.modelData.d)
                    color: w.fg
                    font.family: Fonts.forWeight(Font.DemiBold, w.fam)
                    font.pixelSize: 14 * w.s
                    font.weight: Font.DemiBold
                }
                WeatherIcon {
                    x: 72 * w.s
                    anchors.verticalCenter: parent.verticalCenter
                    visible: w.showIcon(dr.modelData.k)
                    kind: dr.modelData.k
                    size: 18 * w.s
                }
                Text {
                    x: 104 * w.s
                    width: 32 * w.s
                    horizontalAlignment: Text.AlignRight
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: dr.modelData.lo + w.unitSuffix
                    color: w.fgSub
                    font.family: Fonts.forWeight(Font.DemiBold, w.fam)
                    font.pixelSize: 14 * w.s
                    font.weight: Font.DemiBold
                }
                Rectangle {   // temperature range bar
                    id: track
                    x: 144 * w.s
                    width: dr.width - 144 * w.s - 38 * w.s
                    height: 4 * w.s
                    radius: height / 2
                    anchors.verticalCenter: parent.verticalCenter
                    color: w.barTrack
                    Rectangle {
                        x: track.width * (dr.modelData.lo - dailyCol.minT) / dr.span
                        width: Math.max(track.height, track.width * (dr.modelData.hi - dr.modelData.lo) / dr.span)
                        height: parent.height
                        radius: height / 2
                        color: w.barFill
                    }
                }
                Text {
                    x: dr.width - 32 * w.s
                    width: 32 * w.s
                    horizontalAlignment: Text.AlignRight
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: dr.modelData.hi + w.unitSuffix
                    color: w.fg
                    font.family: Fonts.forWeight(Font.DemiBold, w.fam)
                    font.pixelSize: 14 * w.s
                    font.weight: Font.DemiBold
                }
            }
        }
    }
}
