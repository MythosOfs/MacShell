// The Wallpaper page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import QtQuick.Effects
import QtQuick.Controls
import Quickshell
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

Column {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    id: wpPane
    spacing: 10
    property int filter: 0          // 0 all, 1 pictures, 2 animated, 3 favourites
    property string searchText: ""
    readonly property var files: root.bar ? root.bar.wpFiles : []
    readonly property var shown: {
        var out = [], f = files, q = searchText.trim().toLowerCase();
        for (var i = 0; i < f.length; i++) {
            var typeMatch = filter === 0 || (filter === 1 && !f[i].video) || (filter === 2 && f[i].video) || (filter === 3 && f[i].fav);
            var textMatch = q === "" || f[i].name.toLowerCase().indexOf(q) >= 0;
            if (typeMatch && textMatch) out.push(f[i]);
        }
        return out;
    }
    readonly property string curVideo: root.bar ? root.bar.wallpaperVideo : ""
    readonly property string curStill: root.bar ? root.bar.wallpaperPath : root.wallpaperPath
    readonly property string curPath: curVideo !== "" ? curVideo : curStill
    readonly property string curPreview: (root.bar && curVideo !== "") ? (root.bar.wpPreviews[curVideo] || "") : ""
    function nameOf(p) { var n = p.substring(p.lastIndexOf("/") + 1); var k = n.lastIndexOf("."); return k > 0 ? n.substring(0, k) : n; }
    // Another filter or search starts at the top; a favourite toggled or a file added keeps the scroll position.
    property string shownFor: ""
    function showFiles() {
        var y = wpFlow.contentY, key = filter + "/" + searchText;
        wpFlow.model = shown;
        wpFlow.forceLayout();
        wpFlow.contentY = key === shownFor ? Math.max(0, Math.min(y, wpFlow.contentHeight - wpFlow.height)) : 0;
        shownFor = key;
    }
    onShownChanged: showFiles()
    Component.onCompleted: { showFiles(); if (root.bar) root.bar.wpRefresh(); }

    // current wallpaper, big, playing if it's animated
    SettingsControls.SCard {
        t: pal
        Item {
            width: parent.width
            height: 190
            Item {
                id: curBox
                x: 14; y: 14
                width: 256; height: 160
                Item {
                    id: curMask
                    anchors.fill: parent; visible: false
                    layer.enabled: true; layer.smooth: true
                    Rectangle { anchors.fill: parent; radius: 10; color: "black" }
                }
                Item {
                    anchors.fill: parent
                    layer.enabled: true; layer.smooth: true
                    layer.effect: MultiEffect { maskEnabled: true; maskSource: curMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                    Rectangle { anchors.fill: parent; color: pal.ctrl }
                    Image {
                        anchors.fill: parent
                        source: wpPane.curStill !== "" ? FileUrl.fromPath(wpPane.curStill) : ""
                        sourceSize.width: 520
                        fillMode: Image.PreserveAspectCrop
                        asynchronous: true; smooth: true
                    }
                    Loader {
                        anchors.fill: parent
                        active: wpPane.curVideo !== "" && prefsWindow.visible && wpPane.curPreview !== ""
                        sourceComponent: AnimatedImage {
                            source: FileUrl.fromPath(wpPane.curPreview)
                            sourceSize.width: Math.ceil(520 * Math.max(1, Screen.devicePixelRatio))
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true; cache: false; playing: true
                        }
                    }
                }
                Rectangle { anchors.fill: parent; radius: 10; color: "transparent"; border.width: 1; border.color: pal.cardBorder }
            }
            Column {
                x: curBox.x + curBox.width + 18
                anchors.verticalCenter: curBox.verticalCenter
                width: parent.width - x - 14
                spacing: 6
                Text {
                    width: parent.width; elide: Text.ElideRight
                    textFormat: Text.PlainText
                    text: wpPane.curPath !== "" ? wpPane.nameOf(wpPane.curPath) : I18n.tr("No wallpaper")
                    color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 15; font.weight: Font.DemiBold
                }
                Text {
                    width: parent.width
                    textFormat: Text.PlainText
                    text: wpPane.curVideo !== "" ? I18n.tr("Animated wallpaper") : I18n.tr("Picture")
                    color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                }
                Text {
                    width: parent.width; wrapMode: Text.WordWrap
                    visible: wpPane.curVideo !== ""
                    textFormat: Text.PlainText
                    text: I18n.tr("Plays on every display and pauses behind fullscreen windows. The Liquid Glass and the lock screen use it too.")
                    color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
                }
                Flow {
                    width: parent.width
                    spacing: 8
                    topPadding: 4
                    SettingsControls.SButton { t: pal; text: I18n.tr("Open Folder"); onClicked: Quickshell.execDetached(["xdg-open", root.bar ? root.bar.wpDirEff : ""]) }
                    SettingsControls.SButton { t: pal; text: I18n.tr("Refresh"); onClicked: if (root.bar) root.bar.wpRefresh() }
                }
            }
        }
    }

    SettingsControls.SCard {
        t: pal
        visible: wpPane.curVideo !== "" || (root.bar && root.bar.liveWallGlass)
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

    // macOS: a wallpaper that comes in light and dark versions gets an appearance picker
    SettingsControls.SCard {
        t: pal
        visible: root.bar && root.bar.wpHasPair
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Appearance")
            subtitle: {
                var a = root.bar ? root.bar.wallpaperAppearance : "auto";
                return I18n.tr(a === "auto" ? "Follows Light / Dark Mode"
                     : a === "dynamic" ? "Changes through the day: light by day, dark at night, blending at sunrise and sunset"
                     : a === "light" ? "Always the light version" : "Always the dark version");
            }
            SettingsControls.SSegmented {
                t: pal
                model: ["Automatic", "Light", "Dark", "Dynamic"]
                segWidth: 78
                current: ["auto", "light", "dark", "dynamic"].indexOf(root.bar ? root.bar.wallpaperAppearance : "auto")
                onPicked: i => { if (root.bar) root.bar.wallpaperAppearance = ["auto", "light", "dark", "dynamic"][i]; }
            }
        }
    }

    // macOS "Show on all Spaces": off = every workspace keeps its own picture
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Show on all Spaces")
            subtitle: root.bar && !root.bar.wallpaperAllSpaces
                ? I18n.tr("Off: a picture you pick is for the Space in front. Click a Space to go there and pick its picture.")
                : I18n.tr("One picture on every workspace. Turn off to give each Space its own (pictures only)")
            SettingsControls.SSwitch {
                t: pal
                checked: root.bar ? root.bar.wallpaperAllSpaces : true
                onToggled: v => { if (root.bar) root.bar.wallpaperAllSpaces = v; }
            }
        }
        Flow {
            id: spaceFlow
            visible: root.bar && !root.bar.wallpaperAllSpaces
            width: parent.width - 28; x: 14
            topPadding: 4; bottomPadding: 12
            spacing: 10
            Repeater {
                model: root.bar && !root.bar.wallpaperAllSpaces ? root.bar.spaceIds(root.bar.wsIds, root.bar.wallpaperSpaces) : []
                delegate: Column {
                    id: spTile
                    required property int modelData
                    readonly property string own: root.bar ? root.bar.spaceWallpaper(root.bar.wallpaperSpaces, modelData, "") : ""
                    readonly property string pic: own !== "" ? own : (root.bar ? root.bar.wpRestorePath : "")
                    readonly property bool front: root.bar && root.bar.focusedWsId === modelData
                    spacing: 4
                    Item {
                        width: 96; height: 60
                        scale: spMa.pressed ? 0.96 : 1
                        Behavior on scale { NumberAnimation { duration: 140; easing.type: Easing.OutCubic } }
                        Rectangle { anchors.fill: parent; radius: 8; color: pal.ctrl }
                        Image {
                            anchors.fill: parent; anchors.margins: 1
                            source: FileUrl.fromPath(spTile.pic)
                            sourceSize.width: 192
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true; smooth: true
                            opacity: spTile.own !== "" ? 1 : 0.55
                            layer.enabled: true
                            layer.effect: MultiEffect { maskEnabled: true; maskSource: spMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                        }
                        Rectangle { id: spMask; anchors.fill: parent; anchors.margins: 1; radius: 7; visible: false; layer.enabled: true }
                        Rectangle {
                            anchors.fill: parent; radius: 8; color: "transparent"
                            border.width: spTile.front ? 2.5 : 1; border.color: spTile.front ? pal.accent : pal.cardBorder
                            Behavior on border.width { NumberAnimation { duration: 160 } }
                        }
                        MouseArea { id: spMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: if (root.bar) root.bar.hlWorkspace(String(spTile.modelData)) }
                        // forget this Space's own picture (it shows the all-Spaces one again)
                        Rectangle {
                            visible: spTile.own !== "" && spMa.containsMouse || spClrMa.containsMouse
                            anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 4
                            width: 18; height: 18; radius: 9
                            color: spClrMa.containsMouse ? "#FF453A" : Qt.rgba(0, 0, 0, 0.6)
                            Text { anchors.centerIn: parent; text: "×"; color: "white"; font.pixelSize: 12 }
                            MouseArea {
                                id: spClrMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    root.bar.wallpaperSpaces = root.bar.withSpaceWallpaper(root.bar.wallpaperSpaces, spTile.modelData, "");
                                    if (spTile.front) root.bar.wpShowSpace();
                                }
                            }
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Desktop") + " " + spTile.modelData
                        color: spTile.front ? pal.accent : pal.text2
                        font.family: root.fontForWeight(spTile.front ? Font.DemiBold : Font.Normal, pal.fam); font.pixelSize: 11
                        font.weight: spTile.front ? Font.DemiBold : Font.Normal
                    }
                }
            }
        }
    }

    Item {
        id: wpFilterRow
        readonly property bool stacked: width < wpFilterLabel.implicitWidth + wpFilterSeg.width + 12
        width: parent.width; height: stacked ? 56 : 30
        SettingsControls.SLabel { id: wpFilterLabel; t: pal; header: true; width: implicitWidth; y: wpFilterRow.stacked ? 0 : (30 - height) / 2; text: I18n.tr("Wallpapers"); topPadding: 0 }
        SettingsControls.SSegmented {
            id: wpFilterSeg
            t: pal
            anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.bottomMargin: (30 - height) / 2
            model: ["All", "Pictures", "Animated", "★ Favourites"]
            segWidth: Math.min(88, Math.floor((wpFilterRow.width - 8) / 4))
            current: wpPane.filter
            onPicked: i => wpPane.filter = i
        }
    }

    Rectangle {
        width: parent.width
        height: 36
        radius: 10
        color: pal.ctrl
        border.width: 1
        border.color: wpSearchInput.activeFocus ? pal.accent : pal.cardBorder
        Row {
            anchors.fill: parent
            anchors.leftMargin: 12
            anchors.rightMargin: 8
            spacing: 8
            Text {
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: "⌕"
                color: pal.text3
                font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 19
            }
            Item {
                width: parent.width - 52
                height: parent.height
                TextInput {
                    id: wpSearchInput
                    anchors.fill: parent
                    verticalAlignment: TextInput.AlignVCenter
                    color: pal.text
                    selectionColor: pal.accent
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 12
                    clip: true
                    selectByMouse: true
                    onTextChanged: wpPane.searchText = text
                    // like the sidebar search: Esc clears first, only then leaves the field
                    Keys.onEscapePressed: ev => {
                        if (text !== "") { text = ""; ev.accepted = true; }
                        else ev.accepted = false;
                    }
                }
                Text {
                    anchors.fill: parent
                    verticalAlignment: Text.AlignVCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("Search wallpapers")
                    color: pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 12
                    visible: wpSearchInput.text === "" && !wpSearchInput.activeFocus
                    MouseArea { anchors.fill: parent; onClicked: wpSearchInput.forceActiveFocus() }
                }
            }
            Text {
                anchors.verticalCenter: parent.verticalCenter
                visible: wpSearchInput.text !== ""
                textFormat: Text.PlainText
                text: "×"
                color: pal.text2
                font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 18
                MouseArea {
                    anchors.fill: parent
                    anchors.margins: -6
                    onClicked: { wpSearchInput.clear(); wpSearchInput.forceActiveFocus(); }
                }
            }
        }
    }

    GridView {
        id: wpFlow
        width: parent.width
        cellWidth: Math.floor((width - 20) / 3)
        cellHeight: Math.round(cellWidth * 0.625) + 32
        height: Math.min(contentHeight, cellHeight * 3)
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar {
            policy: ScrollBar.AsNeeded
            width: 6
            background: Rectangle {
                color: pal.cardBorder
                radius: 3
                opacity: 0.45
            }
            contentItem: Rectangle {
                color: pal.text3
                radius: 3
            }
        }
        delegate: Item {
                id: wt
                required property var modelData
                width: wpFlow.cellWidth
                height: wpFlow.cellHeight
                readonly property bool cur: modelData.video ? wpPane.curVideo === modelData.path
                                                            : (wpPane.curVideo === "" && wpPane.curStill === modelData.path)
                Item {
                    id: wtBox
                    x: 5; y: 5
                    width: parent.width - 10; height: parent.height - 32
                    scale: wtMa.pressed ? 0.98 : 1
                    Item {
                        id: wtMask
                        anchors.fill: parent; visible: false
                        layer.enabled: true; layer.smooth: true
                        Rectangle { anchors.fill: parent; radius: 9; color: "black" }
                    }
                    Item {
                        anchors.fill: parent
                        layer.enabled: true; layer.smooth: true
                        layer.effect: MultiEffect { maskEnabled: true; maskSource: wtMask; maskThresholdMin: 0.5; maskSpreadAtMin: 1.0 }
                        Rectangle { anchors.fill: parent; color: pal.ctrl }
                        Image {
                            anchors.fill: parent
                            source: FileUrl.fromPath(wt.modelData.video ? wt.modelData.thumb : wt.modelData.path)
                            sourceSize.width: 260
                            fillMode: Image.PreserveAspectCrop
                            asynchronous: true; smooth: true
                            opacity: status === Image.Ready ? 1 : 0
                            Behavior on opacity { NumberAnimation { duration: 250 } }
                        }
                        Loader {
                            anchors.fill: parent
                            active: wt.modelData.video && wt.modelData.preview !== "" && wtMa.containsMouse
                            sourceComponent: AnimatedImage {
                                source: FileUrl.fromPath(wt.modelData.preview)
                                sourceSize.width: Math.ceil(260 * Math.max(1, Screen.devicePixelRatio))
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true; cache: false; playing: true
                            }
                        }
                        Rectangle {
                            visible: wt.modelData.video
                            x: 6; y: 6
                            width: wtBadge.implicitWidth + 12; height: 18; radius: 9
                            color: Qt.rgba(0, 0, 0, 0.5)
                            Text {
                                id: wtBadge
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("\u25B6  Animated")
                                color: "white"; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 9; font.weight: Font.DemiBold
                            }
                        }
                    }
                    Rectangle {
                        anchors.fill: parent; anchors.margins: wt.cur ? -3 : 0
                        radius: wt.cur ? 12 : 9
                        color: "transparent"
                        border.width: wt.cur ? 2.5 : 1
                        border.color: wt.cur ? pal.accent : pal.cardBorder
                    }
                    MouseArea {
                        id: wtMa
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.bar) root.bar.wpApply(wt.modelData.path)
                    }
                        Rectangle {
                            anchors.right: parent.right; anchors.top: parent.top
                            anchors.margins: 7
                            width: 26; height: 26; radius: 13
                            visible: wt.modelData.fav || wtMa.containsMouse || wtFavMa.containsMouse
                            color: Qt.rgba(0, 0, 0, wtFavMa.containsMouse ? 0.72 : 0.52)
                            Text {
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: wt.modelData.fav ? "★" : "☆"
                                color: wt.modelData.fav ? "#ffd60a" : "white"
                                font.family: Fonts.forWeight(Font.Normal, pal.fam); font.pixelSize: 16
                            }
                            MouseArea {
                                id: wtFavMa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: if (root.bar) root.bar.wpToggleFav(wt.modelData.path)
                            }
                        }
                }
                Text {
                    anchors.bottom: parent.bottom
                    x: 5
                    width: parent.width - 10
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideMiddle
                    textFormat: Text.PlainText
                    text: wt.modelData.name
                    color: wt.cur ? pal.text : pal.text2
                    font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 11
                }
        }
    }
    SettingsControls.SLabel {
        t: pal
        visible: wpPane.shown.length === 0
        text: wpPane.searchText.trim() !== "" ? I18n.tr("No wallpapers match “") + wpPane.searchText + "”."
            : wpPane.filter === 2 ? I18n.tr("No animated wallpapers yet. Drop .mp4 / .webm videos into %1.").replace("%1", () => root.bar ? root.bar.wpDirEff : "~/Pictures/Wallpapers")
                                  : I18n.tr("Nothing here yet.")
    }
    SettingsControls.SLabel { t: pal; text: I18n.tr("Tip: Ctrl+Alt+W opens the quick wallpaper picker, which shows animated wallpapers too.") }
}
