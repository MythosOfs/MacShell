import QtQuick
import Quickshell
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl

Item {
    id: stackPop
    property var app: null
    property var hostUi: null
    property Item barItem: null
    property var fanItemTransform: null
                        readonly property var folder: app.stackFolder
                        readonly property string viewMode: folder ? (folder.view || "fan") : "fan"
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
                        width: isFan ? 300 : (isGrid ? 356 : 272)
                        height: isFan ? Math.max(120, Math.min(8, app.stackItems.length) * 56 + 62)
                                      : (isGrid ? Math.min(360, stackGridCol.implicitHeight + 24)
                                                : Math.min(340, stackListCol.implicitHeight + 24))
                        x: app.dockPosition === "left"
                           ? (barItem.x + barItem.width + 12)
                           : (app.dockPosition === "right"
                              ? Math.max(8, barItem.x - width - 12)
                              : Math.max(8, Math.min(hostUi.width - width - 8, app.stackAnchorX - (isFan ? width - 28 : width / 2))))   // the fan's icon column stands on the folder
                        y: app.isVertical
                           ? Math.max(12, Math.min(hostUi.height - height - 12, app.stackAnchorY - height / 2))
                           : Math.max(8, barItem.y - height - 12)

                        // Fan view: curved macOS arc of up to 8 files
                        Item {
                            visible: stackPop.isFan
                            anchors.fill: parent
                            Repeater {
                                model: stackPop.isFan ? app.stackItems.slice(0, 8) : []
                                delegate: Item {
                                    id: fanItem
                                    required property var modelData
                                    readonly property string iconName: stackPop.iconName(modelData)
                                    required property int index
                                    readonly property var tf: fanItemTransform(index, Math.min(8, app.stackItems.length))
                                    width: stackPop.width - 12
                                    height: 46
                                    x: stackPop.isLeft ? (6 - tf.offsetX) : (stackPop.width - 60 + tf.offsetX - (width - 54))
                                    y: stackPop.height + tf.offsetY
                                    rotation: stackPop.isLeft ? -tf.rotation : tf.rotation
                                    transformOrigin: stackPop.isLeft ? Item.Left : Item.Right

                                    Rectangle {
                                        x: stackPop.isLeft ? (fanIconBox.width + 10) : (fanIconBox.x - width - 10)
                                        anchors.verticalCenter: parent.verticalCenter
                                        height: 24; radius: 12
                                        width: Math.min(200, fanLbl.implicitWidth + 18)
                                        color: fanMa.containsMouse ? app.accent : (app.darkMode ? Qt.rgba(0.10, 0.10, 0.12, 0.84) : Qt.rgba(0.96, 0.96, 0.98, 0.94))
                                        border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                                        Text {
                                            id: fanLbl
                                            anchors.centerIn: parent
                                            width: Math.min(implicitWidth, parent.width - 14)
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: fanItem.modelData.name
                                            color: (fanMa.containsMouse || app.darkMode) ? "#FFFFFF" : "#1D1D1F"
                                            font.family: app.fontForWeight(Font.Medium, app.fontFamily)
                                            font.pixelSize: 12
                                        }
                                    }
                                    Rectangle {
                                        id: fanIconBox
                                        x: stackPop.isLeft ? 0 : (parent.width - width); anchors.verticalCenter: parent.verticalCenter
                                        width: 44; height: 44; radius: 10
                                        color: app.darkMode ? Qt.rgba(0.18, 0.18, 0.22, 0.94) : Qt.rgba(0.96, 0.96, 0.98, 0.96)
                                        border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.12)
                                        Image {
                                            anchors.centerIn: parent; width: 32; height: 32
                                            source: fanItem.modelData.isImage ? FileUrl.fromPath(fanItem.modelData.path) : Quickshell.iconPath(String(fanItem.iconName).replace(/[^A-Za-z0-9_-]/g, "_"), "text-x-generic")
                                            sourceSize: Qt.size(64, 64); fillMode: Image.PreserveAspectFit; asynchronous: true; smooth: true
                                        }
                                    }
                                    MouseArea {
                                        id: fanMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                        onClicked: stackPop.openPath(fanItem.modelData.path)
                                    }
                                }
                            }
                            Rectangle {
                                x: stackPop.isLeft ? 12 : (parent.width - width - 12)
                                anchors.top: parent.top; anchors.topMargin: 4
                                height: 24; radius: 12; width: fanOpenTxt.implicitWidth + 18
                                color: fanOpenMa.containsMouse ? app.accent : (app.darkMode ? Qt.rgba(0.10, 0.10, 0.12, 0.84) : Qt.rgba(0.96, 0.96, 0.98, 0.94))
                                border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.2) : Qt.rgba(0, 0, 0, 0.12)
                                Text {
                                    id: fanOpenTxt; anchors.centerIn: parent
                                    textFormat: Text.PlainText
                                    text: stackPop.moreCount > 0 ? stackPop.moreText : (stackPop.empty ? I18n.tr("This folder is empty") : (stackPop.folder ? stackPop.folder.name : "")) + " \u2197"
                                    color: (fanOpenMa.containsMouse || app.darkMode) ? "#FFFFFF" : "#1D1D1F"; font.family: app.fontForWeight(Font.DemiBold, app.fontFamily); font.pixelSize: 12
                                }
                                MouseArea {
                                    id: fanOpenMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                    onClicked: { if (stackPop.folder) stackPop.openPath(stackPop.folder.path); }
                                }
                            }
                        }

                        // Grid & List views inside Liquid Glass container
                        Rectangle {
                            visible: !stackPop.isFan
                            anchors.fill: parent; radius: 18
                            color: app.darkMode ? Qt.rgba(0.12, 0.12, 0.14, 0.92) : Qt.rgba(0.96, 0.96, 0.98, 0.94)
                            border.width: 1; border.color: app.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.12)
                            clip: true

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
