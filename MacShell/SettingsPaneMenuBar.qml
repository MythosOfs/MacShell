// The Menu Bar page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import Quickshell.Io
import Quickshell.Services.SystemTray
import "shared/I18n.js" as I18n
import "MenuBar.js" as MenuBar
import "ShellAiModels.js" as AiModels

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
            title: I18n.tr("Menu Bar style")
            subtitle: (root.bar && root.bar.barStyle === "liquid" && root.bar.glassState === "failed")
                      ? I18n.tr("Liquid Glass couldn't start (install qt6-shadertools)")
                      : I18n.tr("Style of the menus and popovers")
            SettingsControls.SSegmented {
                t: pal
                model: ["Normal Blur", "Apple Liquid Glass"]
                segWidth: 128
                current: (root.bar && root.bar.barStyle === "liquid") ? 1 : 0
                onPicked: i => { if (root.bar) root.bar.barStyle = (i === 1 ? "liquid" : "blur"); }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Liquid Glass bar")
            subtitle: I18n.tr("The menu bar strip itself is Liquid Glass, refracting the wallpaper and windows under it (needs Apple Liquid Glass style)")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.barGlass : true
                onToggled: v => { if (root.bar) root.bar.barGlass = v; }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Menu Bar size")
            subtitle: I18n.tr("Scales the bar, its widgets, the menus and the Control Center; the left and right groups stay tucked into the screen corners")
            SettingsControls.SSlider {
                t: pal; from: 18; to: 48; stepSize: 1
                value: root.bar ? root.bar.barHeight : 28
                leftLabel: I18n.tr("Compact"); rightLabel: I18n.tr("Large")
                resetValue: 28
                onMoved: v => { if (root.bar) root.bar.barHeight = Math.round(v); }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Automatic scaling")
            subtitle: I18n.tr("Shrinks the menu bar, its menus, Spotlight, Control Center and the Settings / About windows on screens smaller than 1920\u00d71080")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.uiScaleAuto : true
                onToggled: v => { if (root.bar) root.bar.uiScaleAuto = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("UI scale")
            subtitle: I18n.tr("Your own multiplier, applied on top of automatic scaling (") + Math.round((root.bar ? root.bar.uiScale : 1) * 100) + "%)"
            // The scale is applied only when the knob is released: applying it while dragging resizes this very window
            // under the pointer. While held, the knob follows the pointer through `pend` only.
            SettingsControls.SSlider {
                id: scaleSlider
                property real pend: 1
                t: pal; from: 0.5; to: 2.0; stepSize: 0.05
                resetValue: 1.0
                value: pressed ? pend : (root.bar ? root.bar.uiScaleManual : 1)
                leftLabel: I18n.tr("Smaller"); rightLabel: I18n.tr("Larger")
                onMoved: v => {
                    var r = Math.round(v * 100) / 100;
                    if (pressed) pend = r;
                    else if (root.bar) root.bar.uiScaleManual = r;     // e.g. "Reset to default"
                }
                onReleased: { if (root.bar) root.bar.uiScaleManual = Math.round(pend * 100) / 100; }
            }
        }
    }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("TV Mode")
            subtitle: I18n.tr("Switches the menu bar, menus, Spotlight, Control Center and Dock to living-room size, and restores the desktop values when turned off")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.tvMode : false
                onToggled: v => { if (root.bar) root.bar.setTvMode(v); }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("TV scale")
            subtitle: I18n.tr("Scale applied while TV mode is on (") + Math.round((root.bar ? root.bar.tvModeScale : 2.0) * 100) + "%)"
            SettingsControls.SSlider {
                id: tvScaleSlider
                property real pend: 2.0
                t: pal; from: 1.25; to: 2.0; stepSize: 0.05
                resetValue: 2.0
                value: pressed ? pend : (root.bar ? root.bar.tvModeScale : 2.0)
                leftLabel: I18n.tr("Smaller"); rightLabel: I18n.tr("Larger")
                onMoved: v => {
                    var r = Math.round(v * 100) / 100;
                    if (pressed) pend = r;
                    else if (root.bar) root.bar.tvModeScale = r;
                }
                onReleased: { if (root.bar) root.bar.tvModeScale = Math.round(pend * 100) / 100; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("TV Dock icon size")
            subtitle: I18n.tr("Dock icon size while TV mode is on (") + (root.bar ? root.bar.tvModeDockIconSize : 80) + " px)"
            SettingsControls.SSlider {
                t: pal; from: 40; to: 128; stepSize: 2
                resetValue: 80
                value: root.bar ? root.bar.tvModeDockIconSize : 80
                leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                onMoved: v => { if (root.bar) root.bar.tvModeDockIconSize = Math.round(v / 2) * 2; }
            }
        }
    }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Menu Bar logo")
            subtitle: I18n.tr("Choose the Arch mark, Apple logo, or a custom image")
            SettingsControls.SSegmented {
                t: pal
                model: ["Arch", "Apple", "Custom"]
                segWidth: 68
                current: !root.bar || root.bar.barLogoMode === "arch" ? 0 : (root.bar.barLogoMode === "apple" ? 1 : 2)
                onPicked: i => {
                    if (root.bar) root.bar.barLogoMode = ["arch", "apple", "custom"][i];
                }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: root.bar && root.bar.barLogoMode === "custom"
            title: I18n.tr("Custom image path")
            subtitle: I18n.tr("Enter a local image path (PNG, SVG, or other supported format)")
            Row {
                spacing: 8
                Rectangle {
                    width: 210; height: 26; radius: 6
                    color: pal.ctrl
                    border.width: 1
                    border.color: pal.cardBorder
                    TextInput {
                        id: barLogoPathInput
                        anchors.fill: parent
                        anchors.leftMargin: 8; anchors.rightMargin: 8
                        verticalAlignment: TextInput.AlignVCenter
                        clip: true
                        selectByMouse: true
                        color: pal.text
                        selectionColor: pal.accent
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                        text: root.bar ? root.bar.barCustomLogoPath : ""
                        onEditingFinished: { if (root.bar && root.bar.barCustomLogoPath !== text) root.bar.barCustomLogoPath = text; }
                        Connections {
                            target: root.bar
                            function onBarCustomLogoPathChanged() {
                                if (root.bar && barLogoPathInput.text !== root.bar.barCustomLogoPath)
                                    barLogoPathInput.text = root.bar.barCustomLogoPath;
                            }
                        }
                    }
                    Text {
                        visible: barLogoPathInput.text === ""
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: "~/Pictures/logo.png"
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                    }
                }
                SettingsControls.SButton {
                    t: pal; text: I18n.tr("Clear")
                    onClicked: { if (root.bar) root.bar.barCustomLogoPath = ""; }
                }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Bar background")
            subtitle: I18n.tr("A separate layer (macbarbg) so Hyprland can blur it. Needs: hl.layer_rule({ name = \"macbarbg\", match = { namespace = \"macbarbg\" }, blur = true, ignore_alpha = 0.05 })")
            SettingsControls.SSlider {
                t: pal
                from: 0; to: 0.6; stepSize: 0.01
                value: root.bar ? root.bar.barBgOpacity : 0.10
                leftLabel: I18n.tr("Hidden"); rightLabel: I18n.tr("Tinted")
                resetValue: 0.10
                onMoved: v => { if (root.bar) root.bar.barBgOpacity = v; }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("24-hour clock")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.use24h : false
                onToggled: v => { if (root.bar) root.bar.use24h = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show date")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.showDate : false
                onToggled: v => { if (root.bar) root.bar.showDate = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show seconds")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.showSeconds : false
                onToggled: v => { if (root.bar) root.bar.showSeconds = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Clock style")
            SettingsControls.SSegmented {
                t: pal
                model: [I18n.tr("Digital"), I18n.tr("Analog")]
                segWidth: 82
                current: root.bar && root.bar.clockStyle === "analog" ? 1 : 0
                onPicked: i => { if (root.bar) root.bar.clockStyle = ["digital", "analog"][i]; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Flash the time separators")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.clockFlashSep : false
                onToggled: v => { if (root.bar) root.bar.clockFlashSep = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Announce the time")
            subtitle: I18n.tr("Speaks the time on the hour, half hour or quarter hour with spd-say (speech-dispatcher), if installed")
            SettingsControls.SSegmented {
                t: pal
                model: [I18n.tr("Off"), I18n.tr("Hourly"), I18n.tr("Half Hour"), I18n.tr("Quarter")]
                segWidth: 70
                current: !root.bar ? 0 : Math.max(0, ["off", "hour", "half", "quarter"].indexOf(root.bar.clockAnnounce))
                onPicked: i => { if (root.bar) root.bar.clockAnnounce = ["off", "hour", "half", "quarter"][i]; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Week starts on Monday")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.weekStartsMonday : false
                onToggled: v => { if (root.bar) root.bar.weekStart = v ? "mon" : "sun"; }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show battery in menu bar")
            subtitle: I18n.tr("Battery level and the energy mode badge")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.showBattery : true
                onToggled: v => { if (root.bar) root.bar.showBattery = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Battery percentage")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.showBatteryPercent : false
                onToggled: v => { if (root.bar) root.bar.showBatteryPercent = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show Energy Mode")
            subtitle: I18n.tr("A badge for the power-profiles-daemon mode. When Active: only in Low Power or High Performance")
            SettingsControls.SSegmented {
                t: pal
                model: [I18n.tr("Always"), I18n.tr("When Active"), I18n.tr("Never")]
                segWidth: 92
                current: !root.bar ? 1 : Math.max(0, ["always", "active", "never"].indexOf(root.bar.energyModeShow))
                onPicked: i => { if (root.bar) root.bar.energyModeShow = ["always", "active", "never"][i]; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Real-time glass")
            subtitle: I18n.tr("Keep window captures live so popovers, Spotlight and the Dock open on current pixels. Turn off to save GPU.")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.glassRealtime : true
                onToggled: v => { if (root.bar) root.bar.glassRealtime = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Animated wallpaper in glass")
            subtitle: I18n.tr("Play the animated wallpaper inside the Liquid Glass in real time. Off by default: the glass refracts a still frame and uses no video memory.")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.liveWallGlass : false
                onToggled: v => { if (root.bar) root.bar.liveWallGlass = v; }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Menu Bar Behavior") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Automatically hide and show the menu bar")
            subtitle: I18n.tr("Slide the menu bar out of view and reveal it when the pointer hits the top screen edge")
            SettingsControls.SSegmented {
                t: pal
                model: [I18n.tr("Never"), I18n.tr("Full Screen"), I18n.tr("Always")]
                segWidth: 82
                current: !root.bar ? 0 : (root.bar.barAutoHide === "fullscreen" ? 1 : (root.bar.barAutoHide === "always" ? 2 : 0))
                onPicked: i => { if (root.bar) root.bar.barAutoHide = ["never", "fullscreen", "always"][i]; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Global application menus (DBusMenu)")
            subtitle: root.bar && root.bar.dbusMenuRegistrar
                      ? I18n.tr("Active: reading real app menu trees via com.canonical.AppMenu.Registrar")
                      : I18n.tr("Show real application menu trees when exported by the focused app, falling back to built-in menus")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.globalMenuEnabled : true
                onToggled: v => { if (root.bar) root.bar.globalMenuEnabled = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Live Activities")
            subtitle: I18n.tr("Show compact status pills in the menu bar for active timers, recordings, and voice calls")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.liveActivities : true
                onToggled: v => { if (root.bar) root.bar.liveActivities = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Now Playing island")
            subtitle: I18n.tr("Shows the playing track with its controls in the centre of the menu bar")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.mediaIsland : true
                onToggled: v => { if (root.bar) root.bar.mediaIsland = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Menu bar item order")
            subtitle: I18n.tr("Hold Alt and drag status icons on the bar to reorder them, or drag down off the bar to hide")
            SettingsControls.SButton {
                t: pal; text: I18n.tr("Reset Order")
                onClicked: { if (root.bar) root.bar.barRightOrder = []; }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Quick Playlists") }
    SettingsControls.SCard {
        id: quickCard
        t: pal
        readonly property var lists: root.bar ? root.bar.quickPlaylists : []
        function edit(i, name, url) {
            root.bar.quickPlaylists = lists.map(function (e, j) { return j === i ? { name: name, url: url } : e; });
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Playlist links")
            subtitle: I18n.tr("Shown in the Now Playing island for browsers, which don't share their playlists with the system")
            SettingsControls.SButton {
                t: pal; text: I18n.tr("Add")
                onClicked: { if (root.bar) root.bar.quickPlaylists = quickCard.lists.concat([{ name: "", url: "" }]); }
            }
        }
        Repeater {
            model: quickCard.lists.length      // a count, so editing one field does not rebuild the others
            delegate: SettingsControls.SRow {
                id: quickRow
                required property int index
                readonly property var entry: quickCard.lists[index] || { name: "", url: "" }
                readonly property real fields: Math.max(120, Math.min(350, width - 28 - quickRemove.width - 16))
                t: pal
                Row {
                    spacing: 8
                    SettingsControls.SField {
                        t: pal; width: Math.round(quickRow.fields * 125 / 350)
                        value: quickRow.entry.name; placeholder: I18n.tr("Name")
                        onCommitted: v => quickCard.edit(quickRow.index, v, quickRow.entry.url)
                    }
                    SettingsControls.SField {
                        t: pal; width: Math.round(quickRow.fields * 225 / 350)
                        value: quickRow.entry.url; placeholder: "https://music.youtube.com/playlist?list=…"
                        border.color: value !== "" && MenuBar.webUrl(value) === "" ? pal.danger : pal.cardBorder
                        onCommitted: v => quickCard.edit(quickRow.index, quickRow.entry.name, MenuBar.webUrl(v) || v)
                    }
                    SettingsControls.SButton {
                        id: quickRemove
                        t: pal; text: I18n.tr("Remove"); destructive: true
                        onClicked: root.bar.quickPlaylists = quickCard.lists.filter(function (e, i) { return i !== quickRow.index; })
                    }
                }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Menu Bar Controls") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Control Center items in the menu bar")
            subtitle: I18n.tr("Show When Active keeps an item hidden until it is in use. In Control Center edit mode, drag a tile into the menu bar to pin it, or Alt-drag it off the bar to remove it")
        }
        Repeater {
            model: root.bar ? root.bar.barControlRows : []
            delegate: SettingsControls.SRow {
                required property var modelData
                t: pal
                title: modelData.label
                SettingsControls.SSegmented {
                    t: pal
                    model: [I18n.tr("Always"), I18n.tr("When Active"), I18n.tr("Never")]
                    segWidth: 92
                    current: !root.bar ? 2 : Math.max(0, ["always", "active", "never"].indexOf(root.bar.barMode(modelData.id)))
                    onPicked: i => { if (root.bar) root.bar.setBarMode(modelData.id, ["always", "active", "never"][i]); }
                }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Allow in the Menu Bar") }
    SettingsControls.SCard {
        id: trayAllowCard
        t: pal
        // running status-notifier apps plus the ones already kept out, so a blocked app that quit can be re-allowed
        readonly property var apps: {
            var out = [], seen = new Set(), v = prefsWindow.omValues(SystemTray.items);
            for (var i = 0; i < v.length; i++) {
                var id = String(v[i].id || "");
                if (id === "" || seen.has(id)) continue;
                seen.add(id);
                out.push({ id: id, label: String(v[i].title || v[i].tooltipTitle || id) });
            }
            var b = root.bar ? root.bar.trayBlocked : [];
            for (var j = 0; j < b.length; j++) {
                var bid = String(b[j]);
                if (seen.has(bid)) continue;
                seen.add(bid);
                out.push({ id: b[j], label: b[j] });
            }
            return out;
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Apps in the system tray")
            subtitle: trayAllowCard.apps.length === 0 ? I18n.tr("No apps have added an item to the menu bar yet")
                                                      : I18n.tr("Turn an app off to keep its icon out of the menu bar")
        }
        Repeater {
            model: trayAllowCard.apps
            delegate: SettingsControls.SRow {
                required property var modelData
                t: pal
                title: modelData.label
                SettingsControls.SSwitch {
                    t: pal
                    checked: root.bar ? root.bar.trayBlocked.indexOf(modelData.id) < 0 : true
                    onToggled: v => { if (root.bar) root.bar.setTrayAllowed(modelData.id, v); }
                }
            }
        }
    }

    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Top Bar Widgets") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Apple menu")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("appleMenu") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("appleMenu", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Audio & Comms Hub")
            subtitle: I18n.tr("Wireless earbuds, noise control, equalizer, 360\u00b0 audio, and Discord voice controls")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showAudioHub : true; onToggled: v => { if (root.bar) root.bar.showAudioHub = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Application menus")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("appMenus") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("appMenus", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Workspace switcher")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("workspaces") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("workspaces", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Weather")
            subtitle: I18n.tr("Current conditions and temperature; click for the hourly forecast. Uses the desktop Weather widget's data and location")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("weather") : false; onToggled: v => { if (root.bar) root.bar.setBarWidget("weather", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("System Monitor")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("cpuRam") : false; onToggled: v => { if (root.bar) root.bar.setBarWidget("cpuRam", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("System tray")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showTray : true; onToggled: v => { if (root.bar) root.bar.showTray = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Collapse the system tray behind an arrow")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.trayCollapse : false; onToggled: v => { if (root.bar) root.bar.trayCollapse = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Volume")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("volume") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("volume", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Bluetooth")
            subtitle: I18n.tr("Show the Bluetooth status icon, even while Bluetooth is off")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("bluetooth") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("bluetooth", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Keyboard layout")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("keyboard") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("keyboard", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Notifications")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("notifications") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("notifications", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Wi-Fi and network")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("wifi") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("wifi", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Spotlight search")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.showSearch : true; onToggled: v => { if (root.bar) root.bar.showSearch = v; } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Privacy indicators")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("privacy") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("privacy", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Control Center")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("controlCenter") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("controlCenter", v); } }
        }
        SettingsControls.SRow {
            t: pal; title: I18n.tr("Clock and calendar")
            SettingsControls.SSwitch { t: pal; checked: root.bar ? root.bar.barWidgetEnabled("clock") : true; onToggled: v => { if (root.bar) root.bar.setBarWidget("clock", v); } }
        }
    }

    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Keep clipboard history")
            subtitle: I18n.tr("Spotlight \u2192 Clipboard (needs wl-clipboard and cliphist). Turn off to stop recording what you copy")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.clipHistory : false
                onToggled: v => { if (root.bar) root.bar.clipHistory = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Paste after choosing")
            subtitle: I18n.tr("Insert the chosen clipboard entry or emoji into the focused app (Shift+Return only copies)")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.clipAutoPaste : false
                onToggled: v => { if (root.bar) root.bar.clipAutoPaste = v; }
            }
        }
    }
    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Spotlight") }
    SettingsControls.SCard {
        t: pal
        readonly property var sc: root.bar ? root.bar.spotContent : null
        property bool aiCustom: false      // "Custom path…" picked in the Model pop-up (shows the path field)
        id: spotCard
        Component.onCompleted: if (spotCard.sc) spotCard.sc.loadConfig()
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Note folders")
            subtitle: I18n.tr("Spotlight searches the text of Markdown and text notes here (separate with commas)")
            SettingsControls.SField {
                t: pal
                value: spotCard.sc ? spotCard.sc.contentDirs.join(", ") : ""
                placeholder: "~/Documents, ~/Notes"
                onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("contentDirs", v); }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Shell AI")
            subtitle: I18n.tr("Type a normal sentence in Spotlight (e.g. “mach mal leiser”). Prefix with ? to force a question. A small local model starts only when needed and unloads after 3 minutes")
            SettingsControls.SSwitch {
                t: pal
                checked: spotCard.sc ? spotCard.sc.aiEnabled : false
                onToggled: v => { if (spotCard.sc) spotCard.sc.setConfig("aiEnabled", v); }
            }
        }
        SettingsControls.SRow {
            id: modelRow
            t: pal
            visible: spotCard.sc ? spotCard.sc.aiEnabled : false
            readonly property var models: (spotCard.sc ? spotCard.sc.models : []).filter(function (m) {
                var s = (String((m && m.path) || "") + " " + String((m && m.name) || "")).toLowerCase();
                // Chat models only: the same GGUF inventory also holds router, embedding, vision and STT files.
                return !/(^|\/)(shell-ai-tiny|shell-ai-router|router|tiny)(\/|$)|tiny|router|orpo|\/embed\/|embed|e5-small|bge-|jina|embeddinggemma|qwen3-embedding|\/stt\/|cohere|whisper|parakeet|transcribe|\bstt\b|\/vision\/|vision|mmproj|qwen3vl|smolvlm|minicpm-v|-vl-|vl-instruct/.test(s);
            })
            readonly property string path: spotCard.sc ? spotCard.sc.aiModel : ""
            readonly property int pick: AiModels.choice(models, path, spotCard.aiCustom)
            title: I18n.tr("Model")
            subtitleOneLine: true
            subtitle: pick === 0 ? (models.length === 0 ? I18n.tr("No local GGUF models found")
                                                        : models.length === 1 ? I18n.tr("Auto — 1 model found")
                                                        : I18n.tr("Auto — %1 models found").arg(models.length))
                    : path !== "" ? AiModels.tilde(path) : I18n.tr("Enter the path to a GGUF file below")
            SPopUp {
                t: pal; width: 300; menuWidth: 400
                model: [I18n.tr("Auto")].concat(AiModels.labels(modelRow.models), [I18n.tr("Custom path…")])
                current: modelRow.pick
                onPicked: i => {
                    spotCard.aiCustom = i === modelRow.models.length + 1;
                    if (!spotCard.aiCustom) spotCard.sc.setConfig("aiModel", i === 0 ? "" : modelRow.models[i - 1].path);
                }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: modelRow.visible && modelRow.pick === modelRow.models.length + 1
            title: I18n.tr("Model file")
            subtitle: I18n.tr("A GGUF file, 1.5–4B parameters")
            SettingsControls.SField {
                t: pal; width: 300
                value: AiModels.tilde(modelRow.path)
                placeholder: "~/models/…/model.gguf"
                onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiModel", v); }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: spotCard.sc ? spotCard.sc.aiEnabled : false
            title: I18n.tr("Local endpoint")
            subtitle: I18n.tr("Optional: an OpenAI-compatible server on this computer instead of the model file")
            SettingsControls.SField {
                t: pal
                value: spotCard.sc ? spotCard.sc.aiEndpoint : ""
                placeholder: "http://127.0.0.1:8080"
                onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiEndpoint", v); }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: spotCard.sc ? spotCard.sc.aiEnabled : false
            title: I18n.tr("Screen context")
            subtitle: I18n.tr("Type @screen to ask the vision model about the active window (Qwen3VL-2B, CPU-only)")
            SettingsControls.SSwitch {
                t: pal
                checked: spotCard.sc ? spotCard.sc.aiVisionEnabled : true
                onToggled: v => { if (spotCard.sc) spotCard.sc.setConfig("aiVisionEnabled", v); }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: spotCard.sc ? (spotCard.sc.aiEnabled && spotCard.sc.aiVisionEnabled) : false
            title: I18n.tr("Vision endpoint")
            subtitle: I18n.tr("Optional loopback endpoint with Qwen3VL instead of the local model files")
            SettingsControls.SField {
                t: pal
                value: spotCard.sc ? spotCard.sc.aiVisionEndpoint : ""
                placeholder: "http://127.0.0.1:8081"
                onCommitted: v => { if (spotCard.sc) spotCard.sc.setConfig("aiVisionEndpoint", v); }
            }
        }
    }
    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Screenshots") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Save on Desktop")
            subtitle: I18n.tr("New screenshots land on the Desktop as icons. Turn off to save them in the folder below")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotDesktop : false
                onToggled: v => { if (root.bar) root.bar.screenshotDesktop = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Save to a folder")
            subtitle: I18n.tr("Press Print to select an area. Turn off to only copy it to the clipboard")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotSave : true
                onToggled: v => { if (root.bar) root.bar.screenshotSave = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: !(root.bar ? root.bar.screenshotDesktop : false)
            title: I18n.tr("Save location")
            subtitle: I18n.tr("Leave empty to use ~/Pictures/Screenshots")
            Row {
                spacing: 8
                Rectangle {
                    width: 200; height: 24; radius: 6
                    color: pal.ctrl
                    border.width: 1
                    border.color: pal.cardBorder
                    TextInput {
                        id: shotDirInput
                        anchors.fill: parent
                        anchors.leftMargin: 8; anchors.rightMargin: 8
                        verticalAlignment: TextInput.AlignVCenter
                        clip: true
                        selectByMouse: true
                        color: pal.text
                        selectionColor: pal.accent
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                        text: root.bar ? root.bar.screenshotDir : ""
                        onEditingFinished: { if (root.bar && root.bar.screenshotDir !== text) root.bar.screenshotDir = text; }
                        Connections {
                            target: root.bar
                            function onScreenshotDirChanged() {
                                if (root.bar && shotDirInput.text !== root.bar.screenshotDir)
                                    shotDirInput.text = root.bar.screenshotDir;
                            }
                        }
                    }
                    Text {
                        visible: shotDirInput.text === ""
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: "~/Pictures/Screenshots"
                        color: pal.text2
                        font.family: root.fontForWeight(Font.Normal, pal.fam)
                        font.pixelSize: 12
                    }
                }
                SettingsControls.SButton { t: pal; text: I18n.tr("Choose\u2026"); onClicked: shotPick.running = true }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: !(root.bar ? root.bar.screenshotDesktop : false)
            title: I18n.tr("Quick folders")
            SettingsControls.SSegmented {
                t: pal
                property var dirs: ["", "~/Pictures", "~/Desktop", "~/Downloads"]
                model: ["Screenshots", "Pictures", "Desktop", "Downloads"]
                segWidth: 84
                current: {
                    var d = root.bar ? root.bar.screenshotDir.replace(/\/+$/, "") : "";
                    return dirs.indexOf(d === "" ? dirs[0] : d);
                }
                onPicked: i => { if (root.bar) root.bar.screenshotDir = dirs[i]; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Copy to clipboard")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotClipboard : true
                onToggled: v => { if (root.bar) root.bar.screenshotClipboard = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Search screenshots in Spotlight")
            subtitle: I18n.tr("Type shot followed by a search. Saved screenshots are indexed locally.")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotSearchEnabled : false
                onToggled: v => { if (root.bar) root.bar.screenshotSearchEnabled = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: root.bar ? root.bar.screenshotSearchEnabled : false
            title: I18n.tr("Auto-rename new screenshots")
            subtitle: I18n.tr("Add a short title to new captures when a local vision model is available. Existing filenames stay unchanged.")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotAutoRename : true
                onToggled: v => { if (root.bar) root.bar.screenshotAutoRename = v; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show a notification")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.screenshotNotify : true
                onToggled: v => { if (root.bar) root.bar.screenshotNotify = v; }
            }
        }
    }
    SettingsControls.SLabel {
        t: pal
        text: I18n.tr("Bind the Print key:  bind = , Print, exec, qs -c MacShell ipc call screenshot region.  Choose\u2026 needs zenity, kdialog or yad; otherwise type the path. Screenshots need grim.")
    }
    Process {
        id: shotPick
        command: ["sh", "-c",
            "if command -v zenity >/dev/null 2>&1; then zenity --file-selection --directory --title='Screenshot folder' 2>/dev/null; "
            + "elif command -v kdialog >/dev/null 2>&1; then kdialog --getexistingdirectory \"$HOME\" 2>/dev/null; "
            + "elif command -v yad >/dev/null 2>&1; then yad --file --directory --title='Screenshot folder' 2>/dev/null; fi"]
        stdout: StdioCollector {
            onStreamFinished: {
                var d = text.trim();
                if (d !== "" && root.bar) root.bar.screenshotDir = d;
            }
        }
    }
    SettingsControls.SLabel {
        t: pal
        text: I18n.tr("Accent color, appearance and font are in Appearance. Commands (terminal, launcher, files, clipboard) can be edited in ~/.config/macbar/settings.json.")
    }
}
