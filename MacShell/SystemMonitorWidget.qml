// macOS System Monitor Widget (Apple Activity Monitor / iStat Menus style)
// sizes: Small (168x168), Medium (358x168)
// styles: "liquid" | "normal"

import QtQuick
import Quickshell.Io
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units

Item {
    id: w

    property string style: "liquid"
    property string size: "small"
    property real scaleF: 1.0
    property string fam: "Inter"
    property real screenX: x
    property real screenY: y
    property bool editing: false
    property bool desktopCovered: false
    property bool appFocused: false
    readonly property bool isHovered: hoverHandler.hovered
    readonly property bool occluded: (desktopCovered || appFocused) && !isHovered && !editing

    HoverHandler { id: hoverHandler }

    // Liquid Glass properties
    property bool glassReady: false
    property url shaderUrl: ""
    property url wallUrl: ""
    property Item glassSource: null      // WidgetGlassSource shared by all glass widgets on this screen
    property real screenW: 1920
    property real screenH: 1080
    property real glassOpacity: 0.42
    property real glassBlur: 5
    property real glassLiquid: 1.0
    property real glassRim: 0.45
    property real glassGrain: 0.03
    property bool darkGlass: true
    property color tintColor: "transparent"   // "Tinted" style: accent wash laid over the glass, under the content

    signal glassFailed()

    readonly property bool isSmall: size === "small"
    readonly property bool isMedium: size === "medium"
    readonly property bool isLarge: size === "large"
    readonly property real s: scaleF * (isSmall ? 168 / 158 : (isMedium ? 358 / 338 : 1.0))
    readonly property real u: s
    readonly property real radiusPx: 28 * s

    readonly property bool dark: style === "dark" || (style === "liquid" && darkGlass)
    readonly property bool glassOn: style === "liquid" && glassReady && wallUrl !== ""

    width: (isSmall ? 158 : (isLarge ? 358 : 338)) * s
    height: (isLarge ? 354 : 168) * scaleF

    // System metrics data
    // One sysmon_reader stream feeds every System Monitor widget through the shared `stats` object (the MacWidgets
    // owner), so two widgets no longer run two python interpreters. Standalone use (stats === null) keeps a local
    // stream as a fallback.
    property var stats: null

    property int _cpuPct: 0
    property int _gpuPct: 0
    property int _ramPct: 0
    property string _ramUsed: "—"
    property string _ramTotal: "—"
    property int _diskPct: 0
    property string _diskFree: "—"
    property string _diskTotal: "—"
    property int _tempVal: 0
    property string _netSpeed: "—"

    readonly property int cpuPct: stats ? stats.sysmonCpu : _cpuPct
    readonly property int gpuPct: stats ? stats.sysmonGpu : _gpuPct
    readonly property int ramPct: stats ? stats.sysmonRam : _ramPct
    readonly property string ramUsed: stats ? stats.sysmonRamUsed : _ramUsed
    readonly property string ramTotal: stats ? stats.sysmonRamTotal : _ramTotal
    readonly property int diskPct: stats ? stats.sysmonDisk : _diskPct
    readonly property string diskFree: stats ? stats.sysmonDiskFree : _diskFree
    readonly property string diskTotal: stats ? stats.sysmonDiskTotal : _diskTotal
    readonly property int tempVal: stats ? stats.sysmonTemp : _tempVal
    readonly property string netSpeed: stats ? stats.sysmonNet : _netSpeed

    // Register this widget with the shared reader only while it is visible and not occluded, so the one
    // sysmon process still pauses in the background exactly like the old per-widget gate.
    readonly property bool readerOn: visible && !occluded
    property var _demandStats: null
    function _syncReaderDemand() {
        if (_demandStats && _demandStats !== stats) {
            _demandStats.sysmonDemand--;
            _demandStats = null;
        }
        if (!stats) return;
        if (readerOn && _demandStats !== stats) {
            stats.sysmonDemand++;
            _demandStats = stats;
        } else if (!readerOn && _demandStats === stats) {
            _demandStats.sysmonDemand--;
            _demandStats = null;
        }
    }
    onReaderOnChanged: _syncReaderDemand()
    onStatsChanged: _syncReaderDemand()
    Component.onCompleted: _syncReaderDemand()
    Component.onDestruction: { if (_demandStats) _demandStats.sysmonDemand--; }

    readonly property string readerScript: decodeURIComponent(Qt.resolvedUrl("sysmon_reader.py").toString().replace(/^file:\/\//, ""))

    Process {
        id: sysProc
        command: ["python3", "-S", "-I", "-B", w.readerScript, "--stream", "3"]
        running: w.stats === null && w.visible && !w.occluded
        stdout: SplitParser {
            onRead: data => {
                var s = String(data || "").trim();
                if (s.indexOf("{") >= 0) {
                    try {
                        var o = JSON.parse(s);
                        w._cpuPct = o.cpu !== undefined ? o.cpu : w._cpuPct;
                        w._gpuPct = o.gpu !== undefined ? o.gpu : w._gpuPct;
                        w._ramPct = o.ram !== undefined ? o.ram : (o.ram_pct !== undefined ? o.ram_pct : w._ramPct);
                        w._ramUsed = o.ram_used !== undefined ? (Units.decimals(o.ram_used, Qt.locale().decimalPoint) + "G") : (o.ram_used || w._ramUsed);
                        w._ramTotal = o.ram_total !== undefined ? (Units.decimals(o.ram_total, Qt.locale().decimalPoint) + "G") : (o.ram_total || w._ramTotal);
                        w._diskPct = o.disk !== undefined ? o.disk : (o.disk_pct !== undefined ? o.disk_pct : w._diskPct);
                        w._diskFree = o.disk_free !== undefined ? (Units.decimals(o.disk_free, Qt.locale().decimalPoint) + " GB") : (w._diskFree);
                        w._diskTotal = o.disk_total !== undefined ? (Units.decimals(o.disk_total, Qt.locale().decimalPoint) + " GB") : (o.disk_total || w._diskTotal);
                        w._tempVal = o.temp !== undefined ? o.temp : w._tempVal;
                        w._netSpeed = Units.decimals(o.net || o.net_speed || w._netSpeed, Qt.locale().decimalPoint);
                    } catch (e) {}
                }
            }
        }
    }

    // ───────────── Backdrop ─────────────
    Rectangle {
        anchors.fill: parent
        visible: !w.glassOn
        radius: w.radiusPx
        gradient: Gradient {
            GradientStop { position: 0.0; color: w.dark ? Qt.rgba(0.18, 0.18, 0.22, 0.92) : Qt.rgba(1.0, 1.0, 1.0, 0.92) }
            GradientStop { position: 1.0; color: w.dark ? Qt.rgba(0.11, 0.11, 0.14, 0.92) : Qt.rgba(0.93, 0.93, 0.96, 0.92) }
        }
        border.color: w.dark ? Qt.rgba(1, 1, 1, 0.15) : Qt.rgba(0, 0, 0, 0.08)
        border.width: 1
    }

    readonly property real tint: Math.min(0.92, dark ? 0.25 + glassOpacity * 0.8 : 0.45 + glassOpacity * 0.9)

    // Shared screen wallpaper blur: one FBO for every glass widget (WidgetGlassSource).
    Loader {
        anchors.fill: parent
        active: w.glassOn && w.glassSource !== null
        sourceComponent: WidgetGlass {
            widget: w
            glassSource: w.glassSource
            shadowAmt: 1
            flatInner: 0
            rimTint: 0
            ringW: 0
        }
    }
    Rectangle {
        anchors.fill: parent
        radius: w.radiusPx
        color: w.tintColor
        visible: w.tintColor.a > 0
    }

    Rectangle {
        anchors.fill: parent
        radius: w.radiusPx
        color: "transparent"
        border.color: w.dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(1, 1, 1, 0.45)
        border.width: 1
    }

    // BUG-159: repaint rings on pct, size, visibility, scale, and dark/light theme changes (not only *PctChanged).
    component GaugeRing: Canvas {
        id: gr
        property real pctVal: 0
        property color ringColor: "#007AFF"
        property real strokeBase: 4.5
        property bool active: true
        readonly property real pct: Math.max(0, Math.min(100, pctVal)) / 100.0
        function repaintIfActive() {
            if (gr.active && w.visible && gr.visible && gr.width > 0 && gr.height > 0)
                gr.requestPaint();
        }
        onPctChanged: repaintIfActive()
        onRingColorChanged: repaintIfActive()
        onActiveChanged: repaintIfActive()
        onVisibleChanged: repaintIfActive()
        onWidthChanged: repaintIfActive()
        onHeightChanged: repaintIfActive()
        Connections {
            target: w
            function onDarkChanged() { gr.repaintIfActive(); }
            function onVisibleChanged() { gr.repaintIfActive(); }
            function onSizeChanged() { gr.repaintIfActive(); }
            function onScaleFChanged() { gr.repaintIfActive(); }
        }
        Component.onCompleted: repaintIfActive()
        onPaint: {
            var ctx = getContext("2d"); ctx.reset();
            var cx = width / 2, cy = height / 2, r = (width - 6 * w.s) / 2;
            if (r <= 0) return;
            ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2);
            ctx.strokeStyle = w.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.12);
            ctx.lineWidth = strokeBase * w.s; ctx.stroke();
            if (pct > 0) {
                ctx.beginPath(); ctx.arc(cx, cy, r, -Math.PI / 2, -Math.PI / 2 + pct * Math.PI * 2);
                ctx.strokeStyle = ringColor; ctx.lineWidth = strokeBase * w.s; ctx.lineCap = "round"; ctx.stroke();
            }
        }
    }

    // ───────────── Content: Small (2x2 Quad Gauge Grid) ─────────────
    Item {
        id: smallContent
        anchors.fill: parent
        visible: w.isSmall

        Grid {
            anchors.centerIn: parent
            columns: 2
            spacing: 8 * w.s

            // 1. CPU Gauge
            Item {
                width: 62 * w.s; height: 62 * w.s
                GaugeRing {
                    id: cpuRing
                    anchors.centerIn: parent
                    width: 48 * w.s; height: 48 * w.s
                    pctVal: w.cpuPct; ringColor: "#007AFF"; strokeBase: 4.5; active: w.isSmall
                }
                Column {
                    anchors.centerIn: cpuRing
                    spacing: 0
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.cpuPct + "%"
                        font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Bold
                        color: w.dark ? "#FFFFFF" : "#1D1D1F"
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: "CPU"
                        font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                        color: "#007AFF"
                    }
                }
            }

            // 2. GPU Gauge
            Item {
                width: 62 * w.s; height: 62 * w.s
                GaugeRing {
                    id: gpuRing
                    anchors.centerIn: parent
                    width: 48 * w.s; height: 48 * w.s
                    pctVal: w.gpuPct; ringColor: "#30B0C7"; strokeBase: 4.5; active: w.isSmall
                }
                Column {
                    anchors.centerIn: gpuRing
                    spacing: 0
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.gpuPct + "%"
                        font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Bold
                        color: w.dark ? "#FFFFFF" : "#1D1D1F"
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: "GPU"
                        font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                        color: "#30B0C7"
                    }
                }
            }

            // 3. RAM Gauge
            Item {
                width: 62 * w.s; height: 62 * w.s
                GaugeRing {
                    id: ramRing
                    anchors.centerIn: parent
                    width: 48 * w.s; height: 48 * w.s
                    pctVal: w.ramPct; ringColor: "#BF5AF2"; strokeBase: 4.5; active: w.isSmall
                }
                Column {
                    anchors.centerIn: ramRing
                    spacing: 0
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.ramPct + "%"
                        font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Bold
                        color: w.dark ? "#FFFFFF" : "#1D1D1F"
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: "RAM"
                        font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                        color: "#BF5AF2"
                    }
                }
            }

            // 4. Disk Gauge
            Item {
                width: 62 * w.s; height: 62 * w.s
                GaugeRing {
                    id: diskRing
                    anchors.centerIn: parent
                    width: 48 * w.s; height: 48 * w.s
                    pctVal: w.diskPct; ringColor: "#FF9500"; strokeBase: 4.5; active: w.isSmall
                }
                Column {
                    anchors.centerIn: diskRing
                    spacing: 0
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.diskPct + "%"
                        font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Bold
                        color: w.dark ? "#FFFFFF" : "#1D1D1F"
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("DISK")
                        font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                        color: "#FF9500"
                    }
                }
            }
        }
    }

    // ───────────── Content: Medium (Dual Gauges + Detailed Stat Rows) ─────────────
    Item {
        id: medContent
        anchors.fill: parent
        anchors.leftMargin: 20 * w.s
        anchors.rightMargin: 20 * w.s
        anchors.topMargin: 16 * w.s
        anchors.bottomMargin: 16 * w.s
        visible: w.isMedium

        Row {
            anchors.fill: parent
            spacing: 14 * w.s

            // Left: Dual Circular Gauges (CPU & RAM)
            Row {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 8 * w.s

                // CPU
                Column {
                    spacing: 4 * w.s
                    GaugeRing {
                        id: medCpuRing
                        width: 52 * w.s; height: 52 * w.s
                        pctVal: w.cpuPct; ringColor: "#007AFF"; strokeBase: 5; active: w.isMedium
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.cpuPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "CPU"
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#007AFF"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Usage")
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }

                // RAM
                Column {
                    spacing: 4 * w.s
                    GaugeRing {
                        id: medRamRing
                        width: 52 * w.s; height: 52 * w.s
                        pctVal: w.ramPct; ringColor: "#BF5AF2"; strokeBase: 5; active: w.isMedium
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.ramPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "RAM"
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#BF5AF2"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.ramUsed
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }
            }

            // Divider line
            Rectangle {
                anchors.verticalCenter: parent.verticalCenter
                width: 1
                height: 72 * w.s
                color: w.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
            }

            // Right: Detailed Metric Cards (Disk, GPU, Temp, Network)
            Column {
                anchors.verticalCenter: parent.verticalCenter
                spacing: 9 * w.s
                width: parent.width - (52 * 2 + 8) * w.s - 28 * w.s - 1

                // Disk Bar
                Column {
                    width: parent.width
                    spacing: 4 * w.s
                    Item {
                        width: parent.width
                        height: 14 * w.s
                        Text {
                            anchors.left: parent.left
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Storage") + " " + w.diskPct + "%"
                            font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Medium
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.85)
                        }
                        Text {
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: w.diskFree + " " + I18n.tr("free")
                            font.family: w.fam; font.pixelSize: 9.5 * w.s
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                        }
                    }
                    Rectangle {
                        width: parent.width; height: 5 * w.s; radius: 2.5 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                        Rectangle {
                            width: parent.width * (Math.max(0, Math.min(100, w.diskPct)) / 100.0)
                            height: parent.height; radius: parent.radius
                            color: "#FF9500"
                        }
                    }
                }

                // GPU, Temp & Network Row
                Row {
                    width: parent.width
                    spacing: 6 * w.s

                    // GPU
                    Rectangle {
                        width: (parent.width - 12 * w.s) / 3
                        height: 44 * w.s
                        radius: 8 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                        Column {
                            anchors.centerIn: parent
                            spacing: 2 * w.s
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.gpuPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: "#30B0C7"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "GPU"
                                font.family: w.fam; font.pixelSize: 8 * w.s; font.weight: Font.Medium
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                            }
                        }
                    }

                    // Temp
                    Rectangle {
                        width: (parent.width - 12 * w.s) / 3
                        height: 44 * w.s
                        radius: 8 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                        Column {
                            anchors.centerIn: parent
                            spacing: 2 * w.s
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.tempVal + "°C"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.tempVal >= 75 ? "#FF3B30" : (w.dark ? "#FFFFFF" : "#1D1D1F")
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Thermal")
                                font.family: w.fam; font.pixelSize: 8 * w.s; font.weight: Font.Medium
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                            }
                        }
                    }

                    // Network
                    Rectangle {
                        width: (parent.width - 12 * w.s) / 3
                        height: 44 * w.s
                        radius: 8 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                        clip: true
                        Column {
                            anchors.centerIn: parent
                            spacing: 2 * w.s
                            width: parent.width - 4 * w.s
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.netSpeed
                                font.family: w.fam; font.pixelSize: 8.5 * w.s; font.weight: Font.Bold
                                color: "#34C759"
                                elide: Text.ElideRight
                                width: Math.min(parent.width, implicitWidth)
                                horizontalAlignment: Text.AlignHCenter
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Net")
                                font.family: w.fam; font.pixelSize: 8 * w.s; font.weight: Font.Medium
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                            }
                        }
                    }
                }
            }
        }
    }

    // ───────────── Content: Large (Apple Activity Monitor Dashboard) ─────────────
    Item {
        id: largeContent
        anchors.fill: parent
        anchors.leftMargin: 20 * w.s
        anchors.rightMargin: 20 * w.s
        anchors.topMargin: 18 * w.s
        anchors.bottomMargin: 18 * w.s
        visible: w.isLarge

        Column {
            anchors.fill: parent
            spacing: 12 * w.s

            // Header
            Item {
                width: parent.width
                height: 22 * w.s
                Text {
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("Activity Monitor")
                    font.family: w.fam
                    font.pixelSize: 13.5 * w.s
                    font.weight: Font.Bold
                    color: w.dark ? "white" : "#1C1C1E"
                }
                Text {
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("System Overview")
                    font.family: w.fam
                    font.pixelSize: 10.5 * w.s
                    color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                }
            }

            // Quad gauges row
            Row {
                width: parent.width
                spacing: (parent.width - 4 * 60 * w.s) / 3

                // CPU
                Column {
                    width: 60 * w.s
                    spacing: 4 * w.s
                    GaugeRing {
                        id: lCpuRing
                        width: 52 * w.s; height: 52 * w.s
                        anchors.horizontalCenter: parent.horizontalCenter
                        pctVal: w.cpuPct; ringColor: "#007AFF"; strokeBase: 5; active: w.isLarge
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.cpuPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "CPU"
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#007AFF"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Processor")
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }

                // GPU
                Column {
                    width: 60 * w.s
                    spacing: 4 * w.s
                    GaugeRing {
                        id: lGpuRing
                        width: 52 * w.s; height: 52 * w.s
                        anchors.horizontalCenter: parent.horizontalCenter
                        pctVal: w.gpuPct; ringColor: "#30B0C7"; strokeBase: 5; active: w.isLarge
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.gpuPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "GPU"
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#30B0C7"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Graphics")
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }

                // RAM
                Column {
                    width: 60 * w.s
                    spacing: 4 * w.s
                    GaugeRing {
                        id: lRamRing
                        width: 52 * w.s; height: 52 * w.s
                        anchors.horizontalCenter: parent.horizontalCenter
                        pctVal: w.ramPct; ringColor: "#BF5AF2"; strokeBase: 5; active: w.isLarge
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.ramPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: "RAM"
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#BF5AF2"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.ramUsed
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }

                // Disk
                Column {
                    width: 60 * w.s
                    spacing: 4 * w.s
                    GaugeRing {
                        id: lDiskRing
                        width: 52 * w.s; height: 52 * w.s
                        anchors.horizontalCenter: parent.horizontalCenter
                        pctVal: w.diskPct; ringColor: "#FF9500"; strokeBase: 5; active: w.isLarge
                        Column {
                            anchors.centerIn: parent
                            spacing: 0
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: w.diskPct + "%"
                                font.family: w.fam; font.pixelSize: 11.5 * w.s; font.weight: Font.Bold
                                color: w.dark ? "#FFFFFF" : "#1D1D1F"
                            }
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("DISK")
                                font.family: w.fam; font.pixelSize: 7.5 * w.s; font.weight: Font.DemiBold
                                color: "#FF9500"
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: w.diskFree
                        font.family: w.fam; font.pixelSize: 9 * w.s
                        color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                    }
                }
            }

            // Detailed Progress Bars Card
            Rectangle {
                width: parent.width
                height: 94 * w.s
                radius: 12 * w.s
                color: w.dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.04)

                Column {
                    anchors.fill: parent
                    anchors.margins: 12 * w.s
                    spacing: 10 * w.s

                    // RAM Bar
                    Column {
                        width: parent.width
                        spacing: 4 * w.s
                        Item {
                            width: parent.width
                            height: 14 * w.s
                            Text {
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Memory (RAM)")
                                font.family: w.fam; font.pixelSize: 11 * w.s; font.weight: Font.DemiBold
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.85)
                            }
                            Text {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: w.ramUsed + " / " + w.ramTotal
                                font.family: w.fam; font.pixelSize: 10 * w.s
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.5) : Qt.rgba(0, 0, 0, 0.5)
                            }
                        }
                        Rectangle {
                            width: parent.width; height: 6 * w.s; radius: 3 * w.s
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                            Rectangle {
                                width: parent.width * (Math.max(0, Math.min(100, w.ramPct)) / 100.0)
                                height: parent.height; radius: parent.radius
                                color: "#BF5AF2"
                            }
                        }
                    }

                    // Storage Bar
                    Column {
                        width: parent.width
                        spacing: 4 * w.s
                        Item {
                            width: parent.width
                            height: 14 * w.s
                            Text {
                                anchors.left: parent.left
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: I18n.tr("Storage")
                                font.family: w.fam; font.pixelSize: 11 * w.s; font.weight: Font.DemiBold
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.85) : Qt.rgba(0, 0, 0, 0.85)
                            }
                            Text {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: w.diskFree + " " + I18n.tr("free") + " / " + w.diskTotal + " " + I18n.tr("total")
                                font.family: w.fam; font.pixelSize: 10 * w.s
                                color: w.dark ? Qt.rgba(1, 1, 1, 0.5) : Qt.rgba(0, 0, 0, 0.5)
                            }
                        }
                        Rectangle {
                            width: parent.width; height: 6 * w.s; radius: 3 * w.s
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08)
                            Rectangle {
                                width: parent.width * (Math.max(0, Math.min(100, w.diskPct)) / 100.0)
                                height: parent.height; radius: parent.radius
                                color: "#FF9500"
                            }
                        }
                    }
                }
            }

            // Bottom 3 Cards: Thermal, Network, Load
            Row {
                width: parent.width
                spacing: 8 * w.s

                // Thermal
                Rectangle {
                    width: (parent.width - 16 * w.s) / 3
                    height: 52 * w.s
                    radius: 10 * w.s
                    color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                    Column {
                        anchors.centerIn: parent
                        spacing: 3 * w.s
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: w.tempVal + "°C"
                            font.family: w.fam; font.pixelSize: 13 * w.s; font.weight: Font.Bold
                            color: w.tempVal >= 75 ? "#FF3B30" : (w.dark ? "#FFFFFF" : "#1D1D1F")
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Thermal")
                            font.family: w.fam; font.pixelSize: 9 * w.s; font.weight: Font.Medium
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                        }
                    }
                }

                // Network
                Rectangle {
                    width: (parent.width - 16 * w.s) / 3
                    height: 52 * w.s
                    radius: 10 * w.s
                    color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                    clip: true
                    Column {
                        anchors.centerIn: parent
                        spacing: 3 * w.s
                        width: parent.width - 6 * w.s
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: w.netSpeed
                            font.family: w.fam; font.pixelSize: 10.5 * w.s; font.weight: Font.Bold
                            color: "#34C759"
                            elide: Text.ElideRight
                            width: Math.min(parent.width, implicitWidth)
                            horizontalAlignment: Text.AlignHCenter
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Network Speed")
                            font.family: w.fam; font.pixelSize: 9 * w.s; font.weight: Font.Medium
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                        }
                    }
                }

                // Load
                Rectangle {
                    width: (parent.width - 16 * w.s) / 3
                    height: 52 * w.s
                    radius: 10 * w.s
                    color: w.dark ? Qt.rgba(1, 1, 1, 0.07) : Qt.rgba(0, 0, 0, 0.04)
                    Column {
                        anchors.centerIn: parent
                        spacing: 3 * w.s
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr(w.cpuPct < 30 ? "Low" : (w.cpuPct < 70 ? "Moderate" : "High"))
                            font.family: w.fam; font.pixelSize: 12 * w.s; font.weight: Font.Bold
                            color: w.cpuPct < 70 ? "#007AFF" : "#FF9500"
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("System Load")
                            font.family: w.fam; font.pixelSize: 9 * w.s; font.weight: Font.Medium
                            color: w.dark ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                        }
                    }
                }
            }
        }
    }
}
