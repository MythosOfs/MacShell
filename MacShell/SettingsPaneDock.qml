// The Desktop & Dock page of System Settings (Dock look + Dock behaviour).
// SettingsWindow loads this file by URL into its content Loader; paneId picks the page.
import QtQuick
import QtQuick.Effects
import Quickshell
import "shared/I18n.js" as I18n
import "DockLogic.js" as DockLogic

Loader {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    sourceComponent: ({ dock: paneDesktopDock })[paneId]

    // ── Dock ──
    Component {
        id: paneDock
        Column {
            spacing: 10

            // live preview
            Rectangle {
                id: pv
                width: parent.width
                height: 150
                radius: 10
                clip: true
                border.width: 1
                border.color: pal.cardBorder
                gradient: Gradient {
                    GradientStop { position: 0.0; color: "#4158D0" }
                    GradientStop { position: 0.55; color: "#9B59D0" }
                    GradientStop { position: 1.0; color: "#F3805A" }
                }
                readonly property real base: root.iconSize * 0.5
                readonly property var apps: root.items.filter(function (i) {
                    return i.kind === "app" && !i.special;
                }).slice(0, 6)
                // magnification is previewed under the pointer, like the real Dock: at rest every icon sits flat in the pill
                HoverHandler { id: pvHov }

                Rectangle {
                    id: pbar
                    anchors.horizontalCenter: parent.horizontalCenter
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 10 + root.margin * 0.5
                    width: prow.width + 16
                    height: pv.base + 14
                    radius: root.cornerRadius * 0.6
                    // a lighter smoke than the real Dock's: dark icons (the Settings gear) keep their edge on the bright gradient
                    color: root.dockDark ? Qt.rgba(0.24, 0.24, 0.26, root.glassOpacity)
                                         : Qt.rgba(1, 1, 1, root.glassOpacity * 0.55)
                    border.width: 1
                    border.color: root.dockDark ? Qt.rgba(1, 1, 1, 0.24) : Qt.rgba(1, 1, 1, 0.45)
                }
                Row {
                    id: prow
                    anchors.horizontalCenter: pbar.horizontalCenter
                    anchors.bottom: pbar.bottom
                    anchors.bottomMargin: 7
                    spacing: root.spacing * 0.5
                    Repeater {
                        model: pv.apps
                        delegate: Item {
                            id: pi
                            required property var modelData
                            required property int index
                            width: pv.base
                            height: pv.base
                            // distance to the pointer in icon slots; 0 = right under it
                            readonly property real d: pvHov.hovered
                                ? Math.abs(pvHov.point.position.x - (prow.x + x + width / 2)) / (width + prow.spacing) : 99
                            readonly property real f: Math.pow(Math.max(0, 1 - d / 2.5), 1.6)
                            Image {
                                id: pimg
                                anchors.fill: parent
                                visible: false
                                source: root.iconSrc(pi.modelData.icon)
                                sourceSize: Qt.size(96, 96)
                                fillMode: Image.PreserveAspectFit
                                asynchronous: true
                                smooth: true
                                mipmap: true
                            }
                            MultiEffect {
                                anchors.fill: pimg
                                source: pimg
                                saturation: root.iconTint ? -0.75 * root.iconTintStrength : 0.0
                                colorization: root.iconTint ? 1.0 * root.iconTintStrength : 0.0
                                brightness: root.iconTint ? 0.14 * root.iconTintStrength : 0.0
                                contrast: root.iconTint ? 0.04 * root.iconTintStrength : 0.0
                                colorizationColor: root.iconTintColor
                                shadowEnabled: true
                                shadowBlur: 0.35
                                shadowOpacity: 0.32
                                shadowVerticalOffset: 1
                                transformOrigin: Item.Bottom
                                scale: root.magnificationEnabled ? 1 + (root.magnification - 1) * pi.f : 1
                                Behavior on scale { NumberAnimation { duration: 120 } }
                            }
                        }
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Size")
                    SettingsControls.SSlider {
                        t: pal
                        from: 32; to: 128; stepSize: 1
                        value: root.iconSize
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        resetValue: 52
                        onMoved: v => root.iconSize = Math.round(v)
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Magnification")
                    subtitle: I18n.tr("Enlarge icons as the pointer moves over them")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.magnificationEnabled
                        onToggled: v => root.magnificationEnabled = v
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Magnification amount")
                    SettingsControls.SSlider {
                        t: pal
                        enabled: root.magnificationEnabled
                        from: 1.1; to: 2.5; stepSize: 0.05
                        value: root.magnification
                        leftLabel: I18n.tr("Min"); rightLabel: I18n.tr("Max")
                        resetValue: 1.7
                        onMoved: v => root.magnification = v
                    }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Icon Tint") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Tint Dock icons")
                    subtitle: I18n.tr("Re-colours every icon with one colour. Works with any icon pack.")
                    SettingsControls.SSwitch { t: pal; checked: root.iconTint; onToggled: v => root.iconTint = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Colour")
                    opacity: root.iconTint ? 1 : 0.62
                    Row {
                        spacing: 6
                        Repeater {
                            model: root.tintChoices
                            delegate: Rectangle {
                                required property var modelData
                                width: 18; height: 18; radius: 9
                                color: modelData.c
                                border.width: String(root.iconTintColor).toLowerCase() === modelData.c ? 2 : 1
                                border.color: String(root.iconTintColor).toLowerCase() === modelData.c ? pal.text : pal.cardBorder
                                MouseArea { anchors.fill: parent; enabled: root.iconTint; onClicked: root.iconTintColor = parent.modelData.c }
                            }
                        }
                        Rectangle {
                            width: 74; height: 22; radius: 6
                            color: pal.ctrl
                            border.width: 1
                            border.color: pal.cardBorder
                            TextInput {
                                id: tintInput
                                anchors.fill: parent
                                anchors.leftMargin: 7; anchors.rightMargin: 7
                                verticalAlignment: TextInput.AlignVCenter
                                clip: true
                                selectByMouse: true
                                enabled: root.iconTint
                                maximumLength: 7
                                color: pal.text
                                selectionColor: pal.accent
                                font.family: root.fontForWeight(Font.Normal, pal.fam)
                                font.pixelSize: 12
                                text: root.iconTintColor
                                onEditingFinished: {
                                    if (/^#[0-9a-fA-F]{6}$/.test(text)) root.iconTintColor = text.toLowerCase();
                                    text = Qt.binding(() => root.iconTintColor);
                                }
                                Connections {
                                    target: root
                                    function onIconTintColorChanged() { tintInput.text = root.iconTintColor; }
                                }
                            }
                        }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Strength")
                    subtitle: I18n.tr("Lower values keep some of the original icon colours")
                    SettingsControls.SSlider {
                        t: pal
                        enabled: root.iconTint
                        from: 0.1; to: 1.0; stepSize: 0.05
                        value: root.iconTintStrength
                        leftLabel: I18n.tr("Subtle"); rightLabel: I18n.tr("Full")
                        resetValue: 1.0
                        onMoved: v => root.iconTintStrength = Math.round(v * 100) / 100
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Unified icon grid")
                    subtitle: I18n.tr("Sizes every icon to the same grid")
                    SettingsControls.SSwitch { t: pal; checked: root.iconTile; onToggled: v => root.iconTile = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Position on screen")
                    subtitle: I18n.tr("Place the Dock along the bottom, left, or right screen edge")
                    SettingsControls.SSegmented {
                        t: pal
                        model: [I18n.tr("Left"), I18n.tr("Bottom"), I18n.tr("Right")]
                        segWidth: 74
                        current: root.dockPosition === "left" ? 0 : (root.dockPosition === "right" ? 2 : 1)
                        onPicked: i => { root.dockPosition = ["left", "bottom", "right"][i]; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Notification badges")
                    subtitle: I18n.tr("Show red unread counters on Dock app icons")
                    SettingsControls.SSwitch { t: pal; checked: root.showBadges; onToggled: v => root.showBadges = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show recent applications in Dock")
                    subtitle: I18n.tr("Keep up to 3 recently closed apps between pinned apps and Trash")
                    SettingsControls.SSwitch { t: pal; checked: root.showRecentApps; onToggled: v => root.showRecentApps = v }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Dock Folders & Stacks") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Quick pin folders")
                    subtitle: I18n.tr("Pin folders next to Trash with Fan, Grid, or List popovers")
                    Row {
                        spacing: 6
                        SettingsControls.SButton { t: pal; text: I18n.tr("Downloads"); onClicked: root.addDockFolder("~/Downloads", "fan") }
                        SettingsControls.SButton { t: pal; text: I18n.tr("Documents"); onClicked: root.addDockFolder("~/Documents", "grid") }
                        SettingsControls.SButton { t: pal; text: I18n.tr("Pictures"); onClicked: root.addDockFolder("~/Pictures", "grid") }
                    }
                }
                Repeater {
                    model: root.dockFolders || []
                    delegate: SettingsControls.SRow {
                        id: dfRow
                        required property var modelData
                        t: pal
                        title: modelData.name || modelData.path
                        subtitle: modelData.path
                        Row {
                            spacing: 6
                            SettingsControls.SSegmented {
                                t: pal
                                model: ["Fan", "Grid", "List"]
                                segWidth: 46
                                current: dfRow.modelData.view === "grid" ? 1 : (dfRow.modelData.view === "list" ? 2 : 0)
                                onPicked: i => root.setDockFolderView(dfRow.modelData.path, ["fan", "grid", "list"][i])
                            }
                            SettingsControls.SButton { t: pal; text: I18n.tr("Remove"); onClicked: root.removeDockFolder(dfRow.modelData.path) }
                        }
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Icon spacing")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0; to: 20; stepSize: 1
                        value: root.spacing
                        leftLabel: I18n.tr("Tight"); rightLabel: I18n.tr("Loose")
                        resetValue: 6
                        onMoved: v => root.spacing = Math.round(v)
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Distance from screen edge")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0; to: 40; stepSize: 1
                        value: root.margin
                        leftLabel: I18n.tr("Flush"); rightLabel: I18n.tr("Floating")
                        resetValue: 6
                        onMoved: v => root.margin = Math.round(v)
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Corner radius")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0; to: 32; stepSize: 1
                        value: root.cornerRadius
                        leftLabel: I18n.tr("Square"); rightLabel: I18n.tr("Round")
                        resetValue: 18
                        onMoved: v => root.cornerRadius = Math.round(v)
                    }
                }
            }
            SettingsControls.SLabel { t: pal; text: I18n.tr("Changes apply to the Dock immediately.") }
        }
    }

    // ── Behavior ──
    Component {
        id: paneBehavior
        Column {
            spacing: 10

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Automatically hide and show the Dock")
                    subtitle: root.hideMode === "smart" ? I18n.tr("Hides only while a tiled window needs the space")
                            : (root.hideMode === "always" ? I18n.tr("Always hidden until the pointer touches the screen edge")
                                                          : I18n.tr("Always visible and reserves screen space"))
                    SettingsControls.SSegmented {
                        t: pal
                        model: ["Smart", "Always", "Never"]
                        segWidth: 64
                        current: root.hideMode === "smart" ? 0 : (root.hideMode === "always" ? 1 : 2)
                        onPicked: i => root.hideMode = ["smart", "always", "never"][i]
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: root.hideMode !== "never"
                    title: I18n.tr("Hide delay")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0; to: 1500; stepSize: 50
                        value: root.hideDelay
                        leftLabel: I18n.tr("Instant"); rightLabel: "1.5 s"
                        resetValue: 450
                        onMoved: v => root.hideDelay = Math.round(v)
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show Dock on")
                    SettingsControls.SSegmented {
                        // the pinned monitor while it is disconnected; a plain string, so a pick does not rebuild the model
                        readonly property string lostPin: root.monitor === "" || Quickshell.screens.some(s => s.name === root.monitor) ? "" : root.monitor
                        readonly property var choices: DockLogic.dockMonitorChoices(Quickshell.screens, lostPin)
                        t: pal
                        model: choices.labels
                        segWidth: model.length > 2 ? 0 : 96
                        current: Math.max(0, choices.values.indexOf(root.monitor))
                        onPicked: i => root.monitor = choices.values[i]
                    }
                }
            }

            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show labels")
                    subtitle: I18n.tr("Display an app's name when you hover its icon")
                    SettingsControls.SSwitch { t: pal; checked: root.showLabels; onToggled: v => root.showLabels = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show window previews")
                    subtitle: I18n.tr("Open windows appear as live previews next to the Trash, each with its app's icon")
                    SettingsControls.SSwitch { t: pal; checked: root.showThumbs; onToggled: v => root.showThumbs = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Live window capture")
                    subtitle: I18n.tr("Capture open windows for the previews. Turn off and the previews show the app icon instead (Liquid Glass is not affected)")
                    SettingsControls.SSwitch { t: pal; checked: root.windowCapture; onToggled: v => root.windowCapture = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show indicators for open applications")
                    SettingsControls.SSwitch { t: pal; checked: root.showIndicators; onToggled: v => root.showIndicators = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show open applications that are not in the Dock")
                    SettingsControls.SSwitch { t: pal; checked: root.showRunningApps; onToggled: v => root.showRunningApps = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Animate opening applications")
                    subtitle: I18n.tr("Icons bounce while an app is launching")
                    SettingsControls.SSwitch { t: pal; checked: root.bounceOnLaunch; onToggled: v => root.bounceOnLaunch = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Show Trash in the Dock")
                    SettingsControls.SSwitch { t: pal; checked: root.showTrash; onToggled: v => root.showTrash = v }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Windows") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("macOS window titlebars")
                    subtitle: I18n.tr("Draw traffic-light titlebars and outlines on Hyprland windows")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.hub && root.hub.decor ? root.hub.decor.enabled : false
                        onToggled: v => { if (root.hub && root.hub.decor) root.hub.decor.enabled = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: root.hub && root.hub.decor && root.hub.decor.enabled
                    title: I18n.tr("Show window title")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.hub && root.hub.decor ? root.hub.decor.showTitle : true
                        onToggled: v => { if (root.hub && root.hub.decor) root.hub.decor.showTitle = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Minimize effect")
                    subtitle: I18n.tr("Animation when minimizing or restoring windows to the Dock")
                    SettingsControls.SSegmented {
                        t: pal
                        model: [I18n.tr("Genie"), I18n.tr("Fade"), I18n.tr("Instant")]
                        segWidth: 72
                        current: Math.max(0, ["genie", "fade", "instant"].indexOf(root.minimizeEffect))
                        onPicked: i => root.minimizeEffect = ["genie", "fade", "instant"][i]
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: root.minimizeEffect === "genie"
                    title: I18n.tr("Genie speed")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0.2; to: 1.2; stepSize: 0.02
                        value: root.minimizeSpeed
                        leftLabel: I18n.tr("Fast"); rightLabel: I18n.tr("Slow")
                        resetValue: 0.42
                        onMoved: v => root.minimizeSpeed = Math.round(v * 100) / 100
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Minimize windows into application icon")
                    subtitle: I18n.tr("Off: each minimized window keeps its own preview tile next to the Trash")
                    SettingsControls.SSwitch { t: pal; checked: root.minimizeToAppIcon; onToggled: v => root.minimizeToAppIcon = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Drag windows to screen edges to tile")
                    subtitle: I18n.tr("Snap dragged titlebars to halves, quarters, or Fill Screen")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.snapToEdges : true
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.snapToEdges = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Tiled window margins")
                    SettingsControls.SSlider {
                        t: pal
                        from: 0; to: 24; stepSize: 2
                        value: root.hub && root.hub.wm ? root.hub.wm.tileGap : 8
                        leftLabel: "0 px"; rightLabel: "24 px"
                        resetValue: 8
                        onMoved: v => { if (root.hub && root.hub.wm) root.hub.wm.tileGap = Math.round(v); }
                    }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Desktop & Stage Manager") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Click wallpaper to reveal desktop")
                    subtitle: I18n.tr("Push open windows aside when clicking empty desktop space")
                    SettingsControls.SSegmented {
                        t: pal
                        model: [I18n.tr("Always"), I18n.tr("Stage"), I18n.tr("Off")]
                        segWidth: 74
                        current: {
                            var m = root.hub && root.hub.wm ? root.hub.wm.clickWallpaperReveal : "always";
                            return Math.max(0, ["always", "stage", "off"].indexOf(m));
                        }
                        onPicked: i => { if (root.hub && root.hub.wm) root.hub.wm.clickWallpaperReveal = ["always", "stage", "off"][i]; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Stage Manager")
                    subtitle: I18n.tr("Group windows into a left-edge strip of recent app stages")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.stageManager : false
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.stageManager = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: root.hub && root.hub.wm && root.hub.wm.stageManager
                    title: I18n.tr("Auto-hide Stage Manager strip")
                    subtitle: I18n.tr("Slide the left strip out of the way until you approach the left edge")
                    SettingsControls.SSwitch {
                        t: pal
                        checked: root.hub && root.hub.wm ? root.hub.wm.stageAutoHide : false
                        onToggled: v => { if (root.hub && root.hub.wm) root.hub.wm.stageAutoHide = v; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Mission Control & App Expos\u00e9")
                    subtitle: I18n.tr("Overview of all windows and Spaces, or spread one app's windows")
                    Row {
                        spacing: 6
                        SettingsControls.SButton { t: pal; text: I18n.tr("Mission Control"); onClicked: { prefsWindow.visible = false; if (root.hub && root.hub.mc) root.hub.mc.openMission(""); } }
                        SettingsControls.SButton { t: pal; text: I18n.tr("App Expos\u00e9"); onClicked: { prefsWindow.visible = false; if (root.hub && root.hub.mc) root.hub.mc.openExpose("", ""); } }
                    }
                }
            }

            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Hot Corners") }
            SettingsControls.SCard {
                id: hcCard
                t: pal
                readonly property var hcActs: root.hub && root.hub.wm ? root.hub.wm.hotCornerActions : []
                readonly property var hcLabels: hcActs.map(function (a) { return a.label; })
                function hcIndex(id) {
                    for (var i = 0; i < hcActs.length; i++) if (hcActs[i].id === id) return i;
                    return 0;
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Top Left")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerTL : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerTL = hcCard.hcActs[i].id; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Top Right")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerTR : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerTR = hcCard.hcActs[i].id; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Bottom Left")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerBL : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerBL = hcCard.hcActs[i].id; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Bottom Right")
                    SPopUp {
                        t: pal; model: hcCard.hcLabels
                        current: hcCard.hcIndex(root.hub && root.hub.wm ? root.hub.wm.hotCornerBR : "none")
                        onPicked: i => { if (root.hub && root.hub.wm && hcCard.hcActs[i]) root.hub.wm.hotCornerBR = hcCard.hcActs[i].id; }
                    }
                }
                SettingsControls.SRow {
                    t: pal
                    visible: root.hub && root.hub.wm && root.hub.wm.anyHotCorner
                    title: I18n.tr("Corner dwell delay")
                    SettingsControls.SSlider {
                        t: pal
                        from: 60; to: 500; stepSize: 20
                        value: root.hub && root.hub.wm ? root.hub.wm.hotCornerDelay : 180
                        leftLabel: "60 ms"; rightLabel: "500 ms"
                        resetValue: 180
                        onMoved: v => { if (root.hub && root.hub.wm) root.hub.wm.hotCornerDelay = Math.round(v); }
                    }
                }
            }
        }
    }

    // ── Desktop & Dock = Dock + Dock Behavior ──
    Component {
        id: paneDesktopDock
        Column {
            spacing: 18
            Loader { width: parent.width; sourceComponent: paneDock }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Desktop") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Desktop Icons")
                    subtitle: I18n.tr("Show files, folders, images and .desktop app shortcuts. Icons automatically avoid desktop widgets.")
                    SettingsControls.SSwitch { t: pal; checked: root.desktopIcons; onToggled: v => root.desktopIcons = v }
                }
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Icon Size")
                    subtitle: I18n.tr("Desktop icon size (") + root.desktopIconSize + " px)"
                    SettingsControls.SSlider {
                        t: pal; from: 32; to: 128; stepSize: 2
                        value: root.desktopIconSize
                        leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                        resetValue: 48
                        onMoved: v => root.desktopIconSize = Math.round(v / 2) * 2
                    }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Window Switcher (Alt + Tab)") }
            SettingsControls.SCard {
                t: pal
                SettingsControls.SRow {
                    t: pal
                    title: I18n.tr("Style")
                    subtitle: I18n.tr("Liquid Glass refracts what's behind it, Frosted blurs it, Opaque is a solid panel")
                    SettingsControls.SSegmented {
                        t: pal
                        model: ["Liquid Glass", "Frosted", "Opaque"]
                        segWidth: 92
                        current: Math.max(0, ["glass", "frosted", "opaque"].indexOf(root.bar ? root.bar.switcherStyle : "glass"))
                        onPicked: i => { if (root.bar) root.bar.switcherStyle = ["glass", "frosted", "opaque"][i]; }
                    }
                }
            }
            SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Behavior") }
            Loader { width: parent.width; sourceComponent: paneBehavior }
        }
    }
}
