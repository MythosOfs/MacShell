 // macOS Clock widget for the desktop widget layer.
 // styles: "light" | "dark" | "liquid"
 // sizes: Small 168x168 · Medium 358x168 · Large 358x354

pragma ComponentBehavior: Bound
import QtQuick
import "shared/Fonts.js" as Fonts
import "shared"

Item {
    id: w

    property string style: "light"       // "light" | "dark" | "liquid"
    property string size: "small"
    property real scaleF: 1.0
    property string fam: "Open Runde"
    property string boldFam: "Open Runde Semibold"
    property real screenX: x
    property real screenY: y
    property bool preview: false
    property string previewTime: "9:41"
    property bool editing: false
    property bool desktopCovered: false
    readonly property bool occluded: (desktopCovered || wallPaused) && !editing

    // City label supplied by the widget host.
    // Riyadh = RIY, Dubai = DXB, London = LON, New York = NYC.
    property string cityCode: "RIY"

    // Liquid Glass inputs shared with Weather / Calendar.
    property bool glassReady: false
    property url shaderUrl: ""
    property url wallUrl: ""
    property string wallVideo: ""        // animated wallpaper to play behind the glass ("" = none / real-time glass off)
    property bool wallPaused: false      // desktop covered / Game Mode: keep the decoder idle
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

    // content scale: follows the real size of the widget, so it still fits if the host stretches it
    readonly property real u: Math.min(width, height) / 158
    readonly property real s: u
    // same corner radius as the Weather / Calendar widgets
    readonly property real radiusPx: 28 * scaleF * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1))

    readonly property bool dark:
        style === "dark" || (style === "liquid" && darkGlass)

    readonly property bool glassOn:
        style === "liquid" && glassReady && !preview && wallUrl !== ""

    readonly property real tint:
        Math.min(0.92,
                 dark ? 0.06 + glassOpacity * 0.5
                      : 0.45 + glassOpacity * 0.9)

    width: (isSmall ? 158 : 358) * scaleF
           * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1.0))

    height: (isLarge ? 354 : 168) * scaleF

    property var now: new Date()
    property real prevSecs: -1
    // true on the tick that wraps the minute (59 -> 0): all 60 tick targets jump at once, so the
    // opacity Behavior must be disabled for that tick instead of fading every tick backwards.
    property bool wrapReset: false
    function applyNow(d) {
        var nextSecs = d.getSeconds() + d.getMilliseconds() / 1000
        w.wrapReset = w.prevSecs >= 0 && nextSecs < w.prevSecs
        w.prevSecs = nextSecs
        w.now = d
    }

    // 1 Hz instead of 33 ms. The dial ticks are interpolated on the render thread by a
    // `Behavior on opacity` (see the Repeater delegate below), so the JS engine wakes up once a second
    // instead of 30 times (~7200 binding evaluations/s -> ~240) and still gets a smooth sweep.
    // Pause while hidden behind windows or gaming.
    Timer {
        interval: 1000
        repeat: true
        running: !w.preview && w.visible && !w.occluded
        onTriggered: w.applyNow(new Date())
    }
    onOccludedChanged: if (!occluded && !preview) applyNow(new Date())
    onVisibleChanged: if (visible && !preview) applyNow(new Date())

    // The minute is all `displayTime` depends on, so it is extracted into its own key: the text only
    // re-evaluates when the minute actually changed (once a minute), not on every 1 Hz tick.
    readonly property string minuteKey: {
        var d = w.now
        return d.getFullYear() + "-" + (d.getMonth() + 1) + "-" + d.getDate()
             + "T" + d.getHours() + ":" + d.getMinutes()
    }

    property string liveTime: ""
    function syncMinute() {
        var d = w.now
        var hour = d.getHours() % 12
        if (hour === 0)
            hour = 12

        var t = hour + ":" + ("0" + d.getMinutes()).slice(-2)
        if (t !== liveTime)
            liveTime = t
    }
    onMinuteKeyChanged: w.syncMinute()
    Component.onCompleted: {
        w.prevSecs = w.now.getSeconds() + w.now.getMilliseconds() / 1000
        w.syncMinute()
    }

    readonly property string displayTime:
        preview ? previewTime : w.liveTime

    // seconds into the minute (fractional); the Settings preview freezes the dial half way round, like the macOS picture
    readonly property real secs:
        preview ? 30.4 : w.now.getSeconds() + w.now.getMilliseconds() / 1000

    // Light face.
    Rectangle {
        anchors.fill: parent
        visible: w.style === "light"
        radius: w.radiusPx

        gradient: Gradient {
            GradientStop { position: 0.0; color: "#E9EAEB" }
            GradientStop { position: 0.55; color: "#DFE0E2" }
            GradientStop { position: 1.0; color: "#D6D7DA" }
        }
    }

    // Dark face.
    Rectangle {
        anchors.fill: parent
        visible: w.style === "dark"
        radius: w.radiusPx

        gradient: Gradient {
            GradientStop { position: 0.0; color: "#38393D" }
            GradientStop { position: 0.55; color: "#303135" }
            GradientStop { position: 1.0; color: "#242529" }
        }
    }

    // Liquid style fallback and Settings preview.
    Rectangle {
        anchors.fill: parent
        visible: w.style === "liquid" && !w.glassOn
        radius: w.radiusPx

        gradient: Gradient {
            GradientStop {
                position: 0.0
                color: w.dark
                    ? Qt.rgba(0.22, 0.22, 0.25, 0.82)
                    : Qt.rgba(1.0, 1.0, 1.0, 0.88)
            }
            GradientStop {
                position: 1.0
                color: w.dark
                    ? Qt.rgba(0.13, 0.13, 0.15, 0.82)
                    : Qt.rgba(0.92, 0.92, 0.95, 0.88)
            }
        }

        Rectangle {
            anchors.fill: parent
            radius: parent.radius

            gradient: Gradient {
                GradientStop {
                    position: 0.0
                    color: Qt.rgba(1, 1, 1, w.dark ? 0.10 : 0.35)
                }
                GradientStop {
                    position: 0.6
                    color: Qt.rgba(1, 1, 1, 0.0)
                }
            }
        }
    }

    // Live wallpaper backdrop and refraction shader.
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

    // ── dial ticks ──
    // 60 ticks, one every 6 degrees starting at 12 o'clock. Each sits where its ray from the centre meets a rounded rectangle
    // inset from the widget's edge, and points at the centre (that is how the macOS face looks, also in the corners).
    readonly property real tickLen: 5.6 * u
    readonly property var tickGeo: {
        var W = w.width, H = w.height, inset = 9 * w.u, L = w.tickLen;
        var hw = W / 2 - inset, hh = H / 2 - inset;
        var cr = Math.max(4 * w.u, w.radiusPx - inset);
        var cx = hw - cr, cy = hh - cr, out = [];
        for (var i = 0; i < 60; i++) {
            var th = i * Math.PI / 30, dx = Math.sin(th), dy = -Math.cos(th);
            var ax = Math.abs(dx), ay = Math.abs(dy);
            var t = Math.min(ax > 1e-9 ? hw / ax : 1e9, ay > 1e-9 ? hh / ay : 1e9);
            var px = ax * t, py = ay * t;
            if (px > cx && py > cy) {            // inside a rounded corner: meet the corner circle instead
                var b = ax * cx + ay * cy, c = cx * cx + cy * cy - cr * cr;
                t = b + Math.sqrt(Math.max(0, b * b - c));
                px = ax * t; py = ay * t;
            }
            var ex = dx < 0 ? -px : px, ey = dy < 0 ? -py : py;      // outer end of the tick, relative to the centre
            out.push({ x: W / 2 + ex - dx * L / 2, y: H / 2 + ey - dy * L / 2, a: Math.atan2(dx, -dy) * 180 / Math.PI });
        }
        return out;
    }

    Repeater {
        model: 60

        delegate: Rectangle {
            required property int index

            readonly property var tick: w.tickGeo[index]

            // The seconds that already passed this minute form a dark trail that gets stronger towards the current second;
            // the ticks still to come are faint. frac = how much of this tick's second has elapsed (smooth sweep).
            readonly property real frac: Math.max(0, Math.min(1, w.secs - index))
            readonly property real past: 0.40 + 0.58 * Math.min(1, index / Math.max(1, w.secs))
            readonly property real ahead: 0.12 + 0.28 * Math.max(0, Math.min(1, (index - w.secs) / Math.max(1, 60 - w.secs)))

            width: 1.7 * w.u
            height: w.tickLen
            x: tick.x - width / 2
            y: tick.y - height / 2
            radius: width / 2
            rotation: tick.a
            color: w.dark ? "white" : "#0C0D0F"
            opacity: (w.dark ? 0.9 : 1.0) * (ahead + (past - ahead) * frac)
            // the 1 Hz tick only sets the target opacity; the render thread glides between
            // the two values (950 of 1000 ms, linear), so the sweep stays smooth without JS wakeups.
            Behavior on opacity {
                enabled: !w.wrapReset && !w.preview && w.visible && !w.occluded
                NumberAnimation { duration: 950; easing.type: Easing.Linear }
            }
        }
    }

    // City label (Cupertino is "CUP" on the Mac): small, bold, grey, a fifth of the way down.
    Text {
        id: cityLabel

        anchors.horizontalCenter: parent.horizontalCenter
        y: 0.20 * w.height - height / 2
        height: 17 * w.u

        textFormat: Text.PlainText
        text: w.cityCode

        color: w.dark
            ? Qt.rgba(1, 1, 1, 0.55)
            : Qt.rgba(0, 0, 0, 0.46)

        font.family: Fonts.forWeight(Font.Bold, w.fam)
        font.pixelSize: 11.5 * w.u
        font.weight: Font.Bold
        font.letterSpacing: 0.4 * w.u

        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }

    // The time: Open Runde Semibold, drawn smooth (no synthetic outline, no hinting) and stretched slightly taller than wide,
    // like the Mac Clock widget. 12-hour, no leading zero; longer times like 12:45 shrink to stay inside the ticks.
    Text {
        id: clockText

        readonly property real xs: 0.94       // horizontal squeeze
        readonly property real ys: 1.14       // vertical stretch

        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: -1 * w.u

        width: (w.width - 56 * w.u) / xs      // layout width before the squeeze
        height: 64 * w.u * 1.25

        textFormat: Text.PlainText
        text: w.displayTime

        color: w.dark ? "#FFFFFF" : "#0C0D0F"
        opacity: 0.96

        font.family: w.boldFam
        font.pixelSize: 64 * w.u
        font.letterSpacing: -2.2 * w.u
        font.features: { "tnum": 1, "ss01": 0 }   // tabular figures: the digits don't jitter as the minutes change

        renderType: Text.QtRendering
        antialiasing: true

        transform: Scale {
            origin.x: clockText.width / 2
            origin.y: clockText.height / 2
            xScale: clockText.xs
            yScale: clockText.ys
        }

        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter

        fontSizeMode: Text.Fit
        minimumPixelSize: 10
    }
}
