import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl

Item {
    id: stackPop
    property var app: null
    property var hostUi: null
    property Item barItem: null
    property var loader: null
                        // The folder stays while the stack closes: app.stackFolder is already null then.
                        property var folder: null
                        Component.onCompleted: { folder = app.stackFolder; loader.closing = true; }
                        Timer { interval: 300; running: !hostUi.stackOpen; onTriggered: loader.closing = false }     // folded in: unload
                        Connections { target: app; function onStackFolderChanged() { if (app.stackFolder) stackPop.folder = app.stackFolder; } }
                        // Opens once the listing is there. Every part has its own spring, so a click in mid-flight turns it around.
                        readonly property bool opening: ready && hostUi.stackOpen && !app.stackLoading
                        // a spring starts at rest on its first target: that has to be "closed", also when the listing is already there
                        property bool ready: false
                        Timer { interval: 0; running: true; onTriggered: stackPop.ready = true }
                        readonly property bool motion: !(app.bar && app.bar.reduceMotion)
                        enabled: hostUi.stackOpen
                        signal snapShut()
                        // another folder's listing starts empty: its stack comes out of the Dock from the beginning
                        Connections { target: app; function onStackLoadingChanged() { if (app.stackLoading && app.stackItems.length === 0) stackPop.snapShut(); } }
                        readonly property string viewMode: folder ? (folder.view || "fan") : ""
                        readonly property bool isFan: viewMode === "fan"
                        readonly property bool isGrid: viewMode === "grid"
                        readonly property bool isLeft: app.dockPosition === "left"
                        // a file from a Dock folder can come from anywhere (Downloads): open-path.sh runs a .desktop or AppImage
                        // only from a trusted location or after the user confirms it, like the Desktop does
                        readonly property string openPathScript: decodeURIComponent(String(Qt.resolvedUrl("assets/open-path.sh")).replace(/^file:\/\//, ""))
                        function openPath(p) { Quickshell.execDetached(["bash", openPathScript, p]); app.closeFolderStack(); }
                        readonly property var typeIcons: ({
                            "application-pdf": ["pdf"], "package-x-generic": ["zip", "gz", "tgz", "xz", "zst", "bz2", "7z", "rar", "tar", "deb", "rpm"],
                            "audio-x-generic": ["mp3", "flac", "ogg", "opus", "m4a", "wav", "aac"], "video-x-generic": ["mp4", "mkv", "webm", "mov", "avi", "m4v"],
                            "x-office-document": ["doc", "docx", "odt", "rtf"], "x-office-spreadsheet": ["xls", "xlsx", "ods", "csv"],
                            "x-office-presentation": ["ppt", "pptx", "odp"], "text-html": ["html", "htm"], "application-x-cd-image": ["iso", "img"],
                            "text-x-script": ["sh", "py", "js", "rb", "pl"], "application-x-executable": ["appimage", "run", "exe"]
                        })
                        function iconName(item) {
                            if (item.isDir) return "folder";
                            for (var name in typeIcons)
                                if (typeIcons[name].indexOf(item.ext) >= 0) return name;
                            return "text-x-generic";
                        }
                        readonly property bool empty: !app.stackLoading && app.stackItems.length === 0
                        // entries of the folder that this view does not show
                        readonly property int moreCount: Math.max(0, app.stackTotal - Math.min(app.stackItems.length, isFan ? 8 : (isGrid ? 24 : app.stackItems.length)))
                        readonly property string moreText: I18n.tr("%1 more in Files \u2197").arg(moreCount)
                        readonly property int fanCount: Math.min(8, app.stackItems.length)
                        readonly property int fanPitch: 54
                        readonly property int fanHeadH: 40
                        // the names stand on the side with room; the icons stay in one line with the Dock icon
                        readonly property bool labelsRight: isLeft || (!app.isVertical && app.stackAnchorX < 300)
                        readonly property real fanCx: labelsRight ? 30 : width - 30
                        // the Dock icon in this item's coordinates: everything comes out of it and goes back into it
                        readonly property real originX: app.stackAnchorX - x
                        // (the Dock's surface grows for the stack, so a height taken at the click only holds for a vertical Dock)
                        readonly property real originY: (app.isVertical ? app.stackAnchorY : barItem.y + barItem.height / 2) - y
                        width: isFan ? 300 : (isGrid ? 356 : 272)
                        height: isFan ? fanCount * fanPitch + fanHeadH
                                      : (isGrid ? Math.min(360, stackGridCol.implicitHeight + 24)
                                                : Math.min(340, stackListCol.implicitHeight + 24))
                        // whole pixels: the Dock icon stands on a fraction while it is magnified, and the names would get blurred with it
                        x: Math.round(app.dockPosition === "left"
                           ? (barItem.x + barItem.width + 28)
                           : (app.dockPosition === "right"
                              ? Math.max(8, barItem.x - width - 28)
                              : Math.max(8, Math.min(hostUi.width - width - 8, app.stackAnchorX - (isFan ? fanCx : width / 2)))))
                        y: Math.round(app.isVertical
                           ? Math.max(12, Math.min(hostUi.height - height - 12, app.stackAnchorY - height / 2))
                           : Math.max(8, barItem.y - height - 12))

                        // Fan view: up to 8 files in a straight line above the Dock icon, then the way into the folder
                        Item {
                            visible: stackPop.isFan
                            anchors.fill: parent
                            Repeater {
                                // fixed slots: a new listing changes what a slot shows, not where its spring is
                                model: stackPop.isFan ? 9 : 0
                                delegate: Item {
                                    id: fanItem
                                    required property int index
                                    readonly property bool isHead: index === 8
                                    readonly property int row: isHead ? stackPop.fanCount : index
                                    readonly property var entry: isHead ? null : (app.stackItems[index] || null)
                                    readonly property string iconName: entry ? stackPop.iconName(entry) : ""
                                    readonly property real p: fanS.value
                                    readonly property real restY: isHead ? 0 : stackPop.height - (row + 1) * stackPop.fanPitch
                                    visible: (isHead || entry !== null) && p > 0.004
                                    z: -index
                                    width: stackPop.width
                                    height: isHead ? 34 : stackPop.fanPitch
                                    x: (stackPop.originX - stackPop.fanCx) * (1 - p)
                                    y: restY + (stackPop.originY - height / 2 - restY) * (1 - p)
                                    opacity: Math.max(0, Math.min(1, p * 3 - 0.3))     // gone before it lies on the Dock icon
                                    transform: Scale { origin.x: stackPop.fanCx; origin.y: fanItem.height / 2; xScale: 0.5 + 0.5 * fanItem.p; yScale: xScale }
                                    // All rows start together; the farther ones take a little longer, which spreads the stack out.
                                    Spring {
                                        id: fanS
                                        target: stackPop.opening ? 1 : 0
                                        response: stackPop.opening ? 0.34 + 0.022 * fanItem.row : 0.24
                                        damping: stackPop.opening ? 0.86 : 1
                                        epsilon: stackPop.opening ? 0.001 : 0.01
                                        animated: stackPop.motion
                                    }
                                    Connections { target: stackPop; function onSnapShut() { fanS.snap(); } }

                                    Rectangle {
                                        id: fanPill
                                        x: stackPop.labelsRight ? stackPop.fanCx + 32 : stackPop.fanCx - 32 - width
                                        anchors.verticalCenter: parent.verticalCenter
                                        height: 26; radius: 13
                                        width: Math.min(230, fanLbl.implicitWidth + 22)
                                        opacity: Math.max(0, Math.min(1, fanItem.p * 2.5 - 1.5))     // the names follow the icons
                                        color: fanMa.containsMouse ? app.accent : (app.darkMode ? Qt.rgba(0.10, 0.10, 0.12, 0.84) : Qt.rgba(0.96, 0.96, 0.98, 0.94))
                                        border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                                        Text {
                                            id: fanLbl
                                            anchors.centerIn: parent
                                            width: Math.min(implicitWidth, parent.width - 22)
                                            elide: Text.ElideMiddle
                                            textFormat: Text.PlainText
                                            text: fanItem.entry ? fanItem.entry.name
                                                : (stackPop.moreCount > 0 ? stackPop.moreText : (stackPop.empty ? I18n.tr("This folder is empty") : (stackPop.folder ? stackPop.folder.name : ""))).replace(/\s*\u2197$/, "")
                                            color: (fanMa.containsMouse || app.darkMode) ? "#FFFFFF" : "#1D1D1F"
                                            font.family: app.fontForWeight(Font.Medium, app.fontFamily)
                                            font.pixelSize: 13
                                        }
                                    }
                                    Rectangle {
                                        visible: fanItem.isHead
                                        x: stackPop.fanCx - width / 2; anchors.verticalCenter: parent.verticalCenter
                                        width: 32; height: 32; radius: 16
                                        color: fanPill.color
                                        border.width: 1; border.color: fanPill.border.color
                                        Text { anchors.centerIn: parent; text: "\u2197"; color: fanLbl.color; font.family: app.fontFamily; font.pixelSize: 16 }
                                    }
                                    Rectangle {
                                        // a photo print: white edge around the thumbnail
                                        visible: !!fanItem.entry && fanItem.entry.isImage && fanImg.status === Image.Ready
                                        anchors.centerIn: fanImg
                                        width: fanImg.paintedWidth + 4; height: fanImg.paintedHeight + 4; radius: 3
                                        color: "#FFFFFF"; border.width: 1; border.color: Qt.rgba(0, 0, 0, 0.18)
                                    }
                                    Image {
                                        id: fanImg
                                        readonly property int size: fanItem.entry && fanItem.entry.isImage ? 42 : 48
                                        visible: !fanItem.isHead
                                        x: stackPop.fanCx - width / 2; anchors.verticalCenter: parent.verticalCenter
                                        width: size; height: size
                                        source: fanItem.entry && fanItem.entry.isImage ? FileUrl.fromPath(fanItem.entry.path)
                                                : Quickshell.iconPath(String(fanItem.iconName).replace(/[^A-Za-z0-9_-]/g, "_"), "text-x-generic")
                                        sourceSize: Qt.size(96, 96); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                    }
                                    MouseArea {
                                        id: fanMa; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        enabled: fanItem.p > 0.9        // before that it lies on the Dock icon and would take a double click
                                        x: stackPop.labelsRight ? stackPop.fanCx - 28 : fanPill.x
                                        width: fanPill.width + 60; height: parent.height
                                        onClicked: {
                                            var f = fanItem.isHead ? stackPop.folder : fanItem.entry;
                                            if (f) stackPop.openPath(f.path);
                                        }
                                    }
                                }
                            }
                        }

                        // Grid & List views inside Liquid Glass container
                        Rectangle {
                            id: stackPanel
                            visible: !stackPop.isFan && panelS.value > 0.004
                            anchors.fill: parent; radius: 18
                            opacity: Math.min(1, panelS.value * 1.6)
                            transform: Scale { origin.x: stackPop.originX; origin.y: stackPop.originY; xScale: 0.3 + 0.7 * panelS.value; yScale: xScale }
                            Spring { id: panelS; target: stackPop.opening ? 1 : 0; response: stackPop.opening ? 0.34 : 0.24; epsilon: stackPop.opening ? 0.001 : 0.01; animated: stackPop.motion }
                            Connections { target: stackPop; function onSnapShut() { panelS.snap(); } }
                            color: app.darkMode ? Qt.rgba(0.12, 0.12, 0.14, 0.92) : Qt.rgba(0.96, 0.96, 0.98, 0.94)
                            border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                            clip: true
                            MouseArea { anchors.fill: parent }      // a click on the panel itself is not a click outside

                            // Grid view
                            Column {
                                id: stackGridCol
                                visible: stackPop.isGrid
                                x: 12; y: 12; width: parent.width - 24; spacing: 8
                                Item {
                                    width: parent.width; height: 20
                                    Text {
                                        anchors.left: parent.left; anchors.right: gridOpenTxt.left; anchors.rightMargin: 8
                                        anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: stackPop.folder ? stackPop.folder.name : ""
                                        color: app.darkMode ? "#FFFFFF" : "#1D1D1F"
                                        font.family: app.fontForWeight(Font.DemiBold, app.fontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        id: gridOpenTxt
                                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: stackPop.moreCount > 0 ? stackPop.moreText : I18n.tr("Open in Files \u2197")
                                        color: app.accent; font.family: app.fontForWeight(Font.Medium, app.fontFamily); font.pixelSize: 12
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (stackPop.folder) stackPop.openPath(stackPop.folder.path); } }
                                    }
                                }
                                Text {
                                    visible: stackPop.empty
                                    width: parent.width; height: 56
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("This folder is empty")
                                    color: app.darkMode ? Qt.rgba(1, 1, 1, 0.6) : Qt.rgba(0, 0, 0, 0.55)
                                    font.family: app.fontForWeight(Font.Normal, app.fontFamily); font.pixelSize: 12
                                }
                                Flickable {
                                    width: parent.width; height: Math.min(280, sgGrid.implicitHeight)
                                    contentHeight: sgGrid.implicitHeight; clip: true
                                    Grid {
                                        id: sgGrid; columns: 4; spacing: 8; width: parent.width
                                        Repeater {
                                            model: stackPop.isGrid ? app.stackItems.slice(0, 24) : []
                                            delegate: Rectangle {
                                                id: sgCell; required property var modelData
                                                readonly property string iconName: stackPop.iconName(modelData)
                                                width: Math.floor((sgGrid.width - 24) / 4); height: 76; radius: 10
                                                color: sgMa.containsMouse ? Qt.rgba(app.accent.r, app.accent.g, app.accent.b, 0.25) : "transparent"
                                                Image {
                                                    anchors.horizontalCenter: parent.horizontalCenter; y: 8; width: 38; height: 38
                                                    source: sgCell.modelData.isImage ? FileUrl.fromPath(sgCell.modelData.path) : Quickshell.iconPath(String(sgCell.iconName).replace(/[^A-Za-z0-9_-]/g, "_"), "text-x-generic")
                                                    sourceSize: Qt.size(76, 76); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                                }
                                                Text {
                                                    x: 4; y: 50; width: parent.width - 8; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight
                                                    wrapMode: Text.Wrap; maximumLineCount: 2
                                                    textFormat: Text.PlainText
                                                    text: sgCell.modelData.name
                                                    color: app.darkMode ? "#FFFFFF" : "#1D1D1F"
                                                    font.family: app.fontForWeight(Font.Normal, app.fontFamily); font.pixelSize: 10
                                                }
                                                MouseArea {
                                                    id: sgMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                    onClicked: stackPop.openPath(sgCell.modelData.path)
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // List view
                            Column {
                                id: stackListCol
                                visible: !stackPop.isFan && !stackPop.isGrid
                                x: 10; y: 10; width: parent.width - 20; spacing: 4
                                Item {
                                    width: parent.width; height: 20
                                    Text {
                                        anchors.left: parent.left; anchors.right: listOpenTxt.left; anchors.rightMargin: 8
                                        anchors.verticalCenter: parent.verticalCenter; elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: stackPop.folder ? stackPop.folder.name : ""
                                        color: app.darkMode ? "#FFFFFF" : "#1D1D1F"
                                        font.family: app.fontForWeight(Font.DemiBold, app.fontFamily); font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        id: listOpenTxt
                                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: stackPop.moreCount > 0 ? stackPop.moreText : I18n.tr("Open \u2197")
                                        color: app.accent; font.family: app.fontForWeight(Font.Medium, app.fontFamily); font.pixelSize: 12
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (stackPop.folder) stackPop.openPath(stackPop.folder.path); } }
                                    }
                                }
                                Text {
                                    visible: stackPop.empty
                                    width: parent.width; height: 56
                                    horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter
                                    textFormat: Text.PlainText
                                    text: I18n.tr("This folder is empty")
                                    color: app.darkMode ? Qt.rgba(1, 1, 1, 0.6) : Qt.rgba(0, 0, 0, 0.55)
                                    font.family: app.fontForWeight(Font.Normal, app.fontFamily); font.pixelSize: 12
                                }
                                Flickable {
                                    width: parent.width; height: Math.min(280, slCol.implicitHeight)
                                    contentHeight: slCol.implicitHeight; clip: true
                                    Column {
                                        id: slCol; width: parent.width; spacing: 2
                                        Repeater {
                                            model: (!stackPop.isFan && !stackPop.isGrid) ? app.stackItems : []
                                            delegate: Rectangle {
                                                id: slRow; required property var modelData
                                                readonly property string iconName: stackPop.iconName(modelData)
                                                width: slCol.width; height: 28; radius: 7
                                                color: slMa.containsMouse ? app.accent : "transparent"
                                                Image {
                                                    x: 7; anchors.verticalCenter: parent.verticalCenter; width: 18; height: 18
                                                    source: slRow.modelData.isImage ? FileUrl.fromPath(slRow.modelData.path) : Quickshell.iconPath(String(slRow.iconName).replace(/[^A-Za-z0-9_-]/g, "_"), "text-x-generic")
                                                    sourceSize: Qt.size(36, 36); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                                }
                                                Text {
                                                    x: 30; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 38; elide: Text.ElideRight
                                                    textFormat: Text.PlainText
                                                    text: slRow.modelData.name
                                                    color: slMa.containsMouse ? "#FFFFFF" : (app.darkMode ? "#FFFFFF" : "#1D1D1F")
                                                    font.family: app.fontForWeight(Font.Normal, app.fontFamily); font.pixelSize: 12
                                                }
                                                MouseArea {
                                                    id: slMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                                    onClicked: stackPop.openPath(slRow.modelData.path)
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
