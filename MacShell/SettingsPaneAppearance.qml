// The Appearance page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import "shared/I18n.js" as I18n

Column {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    spacing: 10

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Appearance")
            subtitle: I18n.tr("Light, Dark, or Auto for everything: Dock, Menu Bar, menus, Spotlight, Settings and About. The Control Center tile and the Dark Mode menu item use this same setting.")
            Row {
                spacing: 14
                SettingsControls.SThemeTile {
                    t: pal; label: I18n.tr("Light"); dark: false
                    selected: root.appearanceMode === "light"
                    onClicked: root.setAppearance("light")
                }
                SettingsControls.SThemeTile {
                    t: pal; label: I18n.tr("Dark"); dark: true
                    selected: root.appearanceMode === "dark"
                    onClicked: root.setAppearance("dark")
                }
                SettingsControls.SThemeTile {
                    t: pal; label: I18n.tr("Auto"); split: true
                    selected: root.appearanceMode === "auto"
                    onClicked: root.setAppearance("auto")
                }
            }
        }
    }

    // macOS 27: one Liquid Glass slider for the whole shell (Menu Bar, popovers, Control Center, Spotlight, Dock,
    // dialogs, widgets), live while it is dragged
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Liquid Glass")
            subtitle: I18n.tr("Clear shows more of what is behind the glass, Tinted makes it more opaque and easier to read")
            SettingsControls.SSlider {
                t: pal
                from: 0.2; to: 0.85; stepSize: 0.01
                value: root.glassOpacity
                leftLabel: I18n.tr("Clear"); rightLabel: I18n.tr("Tinted")
                resetValue: 0.42
                onMoved: v => root.setLook("glassOpacity", v)
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Accent color")
            subtitle: I18n.tr("Highlights in the Dock menu and this window")
            Row {
                spacing: 6
                Repeater {
                    model: root.accentChoices
                    delegate: Item {
                        id: sw
                        required property var modelData
                        readonly property bool sel: String(root.accent).toLowerCase() === modelData.c.toLowerCase()
                        width: 26; height: 26
                        Rectangle {
                            x: 4; y: 4
                            width: 18; height: 18; radius: 9
                            color: sw.modelData.c
                            border.width: 1
                            border.color: Qt.rgba(0, 0, 0, 0.18)
                        }
                        Rectangle {         // selection ring: same centre as the dot, whole pixels only
                            x: 0; y: 0
                            visible: sw.sel
                            width: 26; height: 26; radius: 13
                            color: "transparent"
                            border.width: 2
                            border.color: pal.text3
                        }
                        MouseArea {
                            anchors.fill: parent
                            onClicked: root.setLook("accent", sw.modelData.c)
                        }
                    }
                }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Dock style")
            subtitle: root.dockStyle === "liquid" && root.glassState === "failed"
                      ? I18n.tr("Liquid Glass couldn't start (install qt6-shadertools) – using Normal Blur")
                      : (root.dockStyle === "liquid" && root.glassState === "building"
                         ? I18n.tr("Preparing the Liquid Glass shader…")
                         : I18n.tr("Blur of the desktop, or refracting Liquid Glass"))
            SettingsControls.SSegmented {
                t: pal
                model: ["Normal Blur", "Apple Liquid Glass"]
                segWidth: 128
                current: root.dockStyle === "liquid" ? 1 : 0
                onPicked: i => root.dockStyle = (i === 1 ? "liquid" : "blur")
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        visible: root.dockStyle === "liquid"     // both rows below are Liquid Glass only: no empty card in Normal Blur
        SettingsControls.SRow {
            t: pal
            visible: root.dockStyle === "liquid"
            title: I18n.tr("Blur")
            subtitle: I18n.tr("How strongly the glass blurs what's behind it")
            SettingsControls.SSlider {
                t: pal
                from: 0; to: 80; stepSize: 1
                value: root.glassBlur
                leftLabel: I18n.tr("Sharp"); rightLabel: I18n.tr("Very blurry")
                resetValue: 5
                onMoved: v => root.setLook("glassBlur", Math.round(v))
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: root.dockStyle === "liquid"
            title: I18n.tr("Liquid strength")
            subtitle: I18n.tr("Refraction, magnification and colour fringing of the glass")
            SettingsControls.SSlider {
                t: pal
                from: 0.5; to: 2.5; stepSize: 0.05
                value: root.glassLiquid
                leftLabel: I18n.tr("Subtle"); rightLabel: I18n.tr("Very liquid")
                resetValue: 1.0
                onMoved: v => root.setLook("glassLiquid", v)
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Font")
            subtitle: I18n.tr("Used for labels and menus")
            SettingsControls.SSegmented {
                t: pal
                model: ["Open Runde", "Noto Sans", "System"]
                segWidth: 76
                current: root.fontFamily === "Open Runde" ? 0 : (root.fontFamily === "Noto Sans" ? 1 : 2)
                onPicked: i => root.setLook("fontFamily", ["Open Runde", "Noto Sans", "sans-serif"][i])
            }
        }
    }
    SettingsControls.SCard {
        t: pal
        visible: root.dockStyle === "liquid"
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Real-time glass")
            subtitle: I18n.tr("Windows behind the Dock stream live (every frame); workspace switches, new windows and wallpaper changes show through at once")
            SettingsControls.SSwitch { t: pal; checked: root.glassLive; onToggled: v => root.glassLive = v }
        }
    }
    SettingsControls.SLabel { t: pal; text: root.dockStyle === "liquid"
                           ? I18n.tr("Liquid Glass refracts the wallpaper and windows behind the Dock in real time. Corner radius also shapes the glass.")
                           : I18n.tr("The blur behind the Dock comes from your Hyprland layer rule.") }
}
