// System-Wide Quick Look (Space / IPC) — floating Liquid Glass preview for images, PDFs, audio/video metadata, code, markdown, and folders.
import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import Quickshell.Hyprland
import "Spotlight.js" as Spotlight
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl

Scope {
    id: root
    property var hub: null
    readonly property var dock: hub ? hub.dock : null
    readonly property var bar: hub ? hub.bar : null
    readonly property bool darkMode: dock ? dock.darkMode : true
    readonly property color accent: dock ? dock.accent : "#0A84FF"
    readonly property string fam: dock ? dock.fontFamily : "Open Runde"
    readonly property string previewScript: decodeURIComponent(String(Qt.resolvedUrl("assets/spotlight-search.py")).replace(/^file:\/\//, ""))
    readonly property string nativePreviewPath: Quickshell.env("HOME") + "/.local/lib/macshell-ai/macshell-preview"
    property bool nativePreview: false
    readonly property bool truncatedHintVisible: !!(root.previewData && root.previewData.truncated === true
                                                     && root.fileKind !== "image"
                                                     && root.previewData.text && root.previewData.text !== "")
    readonly property string truncatedHintText: root.truncatedHintVisible
        ? I18n.tr("Preview shortened \u2014 showing the first %1 characters").arg(root.previewData.text.length)
        : ""

    property bool open: false
    property string filePath: ""
    property string fileName: ""
    property string fileKind: "file"
    property var previewData: null
    property bool loading: false
    property string previewError: ""
    property bool pictureOk: false          // the file starts like a picture: only then the Image below decodes it
    property var openScreen: null
    property int qlToken: 0
    property var qlProc: null

    function focusedScreen() {
        var fm = Hyprland.focusedMonitor;
        if (fm) {
            for (var i = 0; i < Quickshell.screens.length; i++)
                if (Quickshell.screens[i].name === fm.name) return Quickshell.screens[i];
        }
        return Quickshell.screens.length > 0 ? Quickshell.screens[0] : null;
    }
    // an unplugged monitor takes its windows along: show an open preview on one that is left
    // (the compositor has closed the window by then: `visible` reads the screen too, so the new one shows it again)
    Connections {
        target: Quickshell
        function onScreensChanged() { if (Quickshell.screens.indexOf(root.openScreen) < 0) root.openScreen = root.focusedScreen(); }
    }
    FileView {
        id: nativePreviewProbe
        path: Quickshell.env("HOME") + "/.local/lib/macshell-ai/macshell-preview"
        printErrors: false
        onLoaded: root.nativePreview = true
        onLoadFailed: root.nativePreview = false
    }
    // Super+X (assets/quicklook-clipboard.sh) reads the open state from this file instead of spawning hyprctl.
    FileView {
        id: qlStateFile
        path: Quickshell.env("HOME") + "/.cache/macshell/quicklook-state"
        printErrors: false
        onLoadFailed: function (error) {
            if (error === FileViewError.FileNotFound) Qt.callLater(function () { qlStateFile.setText("0"); });
        }
    }
    function stopQl() {
        qlToken++;
        if (qlProc) {
            try { qlProc.running = false; } catch (e) {}
            try { qlProc.destroy(); } catch (e2) {}
            qlProc = null;
        }
    }
    function startQl(path) {
        stopQl();
        var job = qlRunComp.createObject(root, { token: qlToken, targetPath: path }) as Process;
        qlProc = job;
        if (job) job.running = true;
    }
    function handleQlStream(token, text) {
        if (token !== root.qlToken) return;       // a stopped/older job's partial stream is ignored (BUG-190)
        root.loading = false;
        if (root.fileKind === "image") {
            root.pictureOk = Spotlight.isPicture(text);
            if (!root.pictureOk) root.previewError = I18n.tr("Preview failed");
            return;
        }
        try {
            var o = JSON.parse(text);
            if (!o || typeof o !== "object" || Array.isArray(o)) {
                root.previewData = null;
                root.previewError = I18n.tr("Preview failed");
                return;
            }
            root.previewData = o;
            root.previewError = "";
            if (o.kind === "dir") root.fileKind = "dir";
            if (o.ok === false) root.previewError = o.error === "missing" ? I18n.tr("File not found") : I18n.tr("Preview failed");
        } catch (e) {
            root.previewData = null;
            root.previewError = I18n.tr("Preview failed") + (String(text).trim() !== "" ? ": " + String(e.message || e) : "");
        }
    }

    function openPath(path) {
        var p = String(path || "").trim();
        if (!p) return;
        if (p.indexOf("file://") === 0) {
            try { p = decodeURIComponent(p.substring(7)); } catch (e) { p = p.substring(7); }
        }
        if (open && filePath === p) { close(); return; }
        filePath = p;
        var clean = p.replace(/\/+$/, "");
        fileName = clean.substring(clean.lastIndexOf("/") + 1) || p;
        fileKind = Spotlight.fileKindFromPath(p, false);
        previewData = null;
        previewError = "";
        pictureOk = false;
        openScreen = focusedScreen();
        open = true;
        loading = true;
        startQl(p);
    }

    function togglePath(path) {
        if (open && (!path || path === filePath)) close();
        else openPath(path);
    }

    // the window outlives a close by a moment: its screen capture (ScreenGlass) may still have a frame in flight
    onOpenChanged: { if (!open) keepT.restart(); qlStateFile.setText(open ? "1" : "0"); }
    Timer { id: keepT; interval: 400 }
    function close() {
        open = false;
        loading = false;
        stopQl();
    }
    // Return opens the file in its default app. Also wired to the preview TextArea, whose focus otherwise swallows the keys.
    function activate() {
        var p = filePath;
        close();
        if (p) Quickshell.execDetached(["xdg-open", p]);
    }

    Component {
        id: qlRunComp
        Process {
            id: qlJob
            property int token: 0
            property string targetPath: ""
            command: root.fileKind === "image" ? ["od", "-An", "-tx1", "-N16", "--", targetPath]
                                               : root.nativePreview ? [root.nativePreviewPath, "preview", targetPath]
                                                                    : ["python3", "-S", "-B", root.previewScript, "preview", targetPath]
            stdout: StdioCollector {
                onStreamFinished: root.handleQlStream(qlJob.token, text)
            }
            onExited: if (qlJob.token === root.qlToken) root.loading = false
        }
    }

    Loader {
        id: qlWinLoader
        active: root.open || keepT.running
        onItemChanged: if (!item && root.bar) root.bar.trimVram()
        sourceComponent: PanelWindow {
            id: qlWin
            visible: root.open && root.openScreen !== null
            screen: root.openScreen
            anchors { top: true; bottom: true; left: true; right: true }
            exclusionMode: ExclusionMode.Ignore
            color: "transparent"
            WlrLayershell.namespace: "macquicklook"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            Item {
                id: qlRoot
                anchors.fill: parent
                focus: true
                opacity: qlGlass.ready ? 1 : 0
                // arrows, Page Up/Down, Home and End scroll a long text; with a modifier they stay with the text selection
                function scrollKey(e) {
                    if (!qlScroll.visible || (e.modifiers & (Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))) return;
                    const f = qlScroll.contentItem as Flickable, end = Math.max(0, f.contentHeight - f.height), page = f.height - 32;
                    const to = ({ [Qt.Key_Down]: f.contentY + 48, [Qt.Key_Up]: f.contentY - 48, [Qt.Key_PageDown]: f.contentY + page,
                                  [Qt.Key_PageUp]: f.contentY - page, [Qt.Key_Home]: 0, [Qt.Key_End]: end })[e.key];
                    if (to === undefined) return;
                    f.contentY = Math.max(0, Math.min(end, to));
                    e.accepted = true;
                }
                Keys.onPressed: e => scrollKey(e)
                Keys.onEscapePressed: root.close()
                Keys.onSpacePressed: root.close()
                Keys.onReturnPressed: root.activate()
                Keys.onEnterPressed: root.activate()

                Rectangle {
                    anchors.fill: parent
                    color: Qt.rgba(0, 0, 0, 0.32)
                    MouseArea { anchors.fill: parent; onClicked: root.close() }
                }

                Item {
                    id: qlCard
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: -24
                    width: Math.min(parent.width - 80, root.fileKind === "image" ? 820 : 680)
                    height: Math.min(parent.height - 160, root.fileKind === "image" ? 560 : 480)
                    ScreenGlass { id: qlGlass; anchors.fill: parent; bar: root.bar; screen: qlWin.screen; dark: root.darkMode; cornerR: 18; scrim: 0.32 }
                    MouseArea { anchors.fill: parent }

                    // Title bar
                    Item {
                        id: qlHeader
                        anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right
                        height: 44
                        Rectangle {
                            id: qlClose; x: 14; anchors.verticalCenter: parent.verticalCenter
                            width: 13; height: 13; radius: 6.5; color: "#FF5F57"
                            Accessible.role: Accessible.Button
                            Accessible.name: I18n.tr("Close")
                            MouseArea {
                                anchors.fill: parent; anchors.margins: -6; cursorShape: Qt.PointingHandCursor; onClicked: root.close()
                                Accessible.role: Accessible.Button
                                Accessible.name: I18n.tr("Close")
                            }
                        }
                        Text {
                            anchors.centerIn: parent
                            width: parent.width - 190
                            horizontalAlignment: Text.AlignHCenter; elide: Text.ElideMiddle
                            textFormat: Text.PlainText
                            text: root.fileName
                            color: root.darkMode ? "#FFFFFF" : "#1D1D1F"
                            font.family: Fonts.forWeight(Font.DemiBold, root.fam); font.pixelSize: 14; font.weight: Font.DemiBold
                        }
                        Rectangle {
                            anchors.right: parent.right; anchors.rightMargin: 12; anchors.verticalCenter: parent.verticalCenter
                            height: 26; radius: 8; width: qlOpenLbl.implicitWidth + 18
                            color: qlOpenBtnMa.containsMouse ? root.accent : (root.darkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.08))
                            activeFocusOnTab: true
                            border.width: activeFocus ? 2 : 0
                            border.color: root.accent
                            Accessible.role: Accessible.Button
                            Accessible.name: I18n.tr("Open")
                            Keys.onReturnPressed: root.activate()
                            Keys.onEnterPressed: root.activate()
                            Text {
                                id: qlOpenLbl; anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: I18n.tr("Open")
                                color: qlOpenBtnMa.containsMouse ? "#FFFFFF" : (root.darkMode ? "#FFFFFF" : "#1D1D1F")
                                font.family: Fonts.forWeight(Font.Medium, root.fam); font.pixelSize: 12
                            }
                            MouseArea {
                                id: qlOpenBtnMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                                onClicked: { var p = root.filePath; root.close(); Quickshell.execDetached(["xdg-open", p]); }
                            }
                        }
                        Rectangle {
                            anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right
                            height: 1; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.08)
                        }
                    }

                    // Body
                    Item {
                        anchors.top: qlHeader.bottom; anchors.bottom: qlFooter.top; anchors.left: parent.left; anchors.right: parent.right
                        anchors.margins: 14
                        clip: true

                        Image {
                            id: qlImage
                            visible: root.fileKind === "image"
                            anchors.fill: parent
                            source: root.fileKind === "image" && root.pictureOk ? FileUrl.fromPath(root.filePath) : ""
                            // decode into the on-screen body box instead of a fixed 1600² texture (both dimensions,
                            // so tall/portrait images are capped too; Qt fits inside the box keeping the aspect).
                            // scale by the device pixel ratio so the preview stays sharp on HiDPI outputs.
                            readonly property real dpr: Window.window ? Math.max(1, Window.window.devicePixelRatio) : 1
                            sourceSize: Qt.size(Math.max(1, Math.round(width * dpr)), Math.max(1, Math.round(height * dpr)))
                            fillMode: Image.PreserveAspectFit
                            asynchronous: true; smooth: true
                        }

                        ScrollView {
                            id: qlScroll
                            visible: root.fileKind !== "image" && !!(root.previewData && root.previewData.text && root.previewData.text !== "")
                            anchors.fill: parent
                            clip: true
                            TextArea {
                                readOnly: true
                                selectByMouse: true
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.Wrap
                                text: (root.previewData && root.previewData.text) ? root.previewData.text : ""
                                color: root.darkMode ? "#EAECEF" : "#1D1D1F"
                                font.family: root.fileKind === "text" ? "monospace" : root.fam
                                font.pixelSize: 12
                                background: Rectangle { color: "transparent" }
                                Keys.onPressed: e => qlRoot.scrollKey(e)
                                Keys.onEscapePressed: root.close()
                                Keys.onSpacePressed: root.close()
                                Keys.onReturnPressed: root.activate()
                                Keys.onEnterPressed: root.activate()
                            }
                        }

                        Column {
                            visible: root.fileKind === "image" ? root.previewError !== "" || qlImage.status === Image.Error
                                     : root.previewError !== "" || !root.previewData || !root.previewData.text
                            anchors.centerIn: parent
                            width: parent.width
                            spacing: 10
                            Text {
                                anchors.horizontalCenter: parent.horizontalCenter
                                textFormat: Text.PlainText
                                text: root.previewError !== "" ? root.previewError
                                      : root.fileKind === "image" ? I18n.tr("Preview failed")
                                      : (root.loading ? I18n.tr("Loading preview\u2026")
                                      : (root.fileKind === "video" || root.fileKind === "audio"
                                         ? I18n.tr("Media file — press Return to play")
                                         : (root.fileKind === "pdf" ? I18n.tr("PDF document — press Return to open")
                                            : I18n.tr("Press Return to open file"))))
                                color: root.previewError !== "" || root.fileKind === "image" ? (root.darkMode ? "#FF6B63" : "#B3000F")
                                      : (root.darkMode ? Qt.rgba(1, 1, 1, 0.72) : Qt.rgba(0, 0, 0, 0.65))
                                font.family: Fonts.forWeight(Font.Medium, root.fam); font.pixelSize: 14
                            }
                            Text {
                                width: parent.width
                                horizontalAlignment: Text.AlignHCenter; elide: Text.ElideMiddle
                                textFormat: Text.PlainText
                                text: root.filePath
                                color: root.darkMode ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                                font.pixelSize: 12
                            }
                        }
                    }
                    Rectangle {
                        visible: root.truncatedHintVisible
                        z: 10
                        anchors.right: parent.right
                        anchors.bottom: qlFooter.top
                        anchors.rightMargin: 10
                        anchors.bottomMargin: 10
                        height: 24
                        width: qlTruncatedLabel.implicitWidth + 18
                        radius: 7
                        color: root.darkMode ? Qt.rgba(0.08, 0.08, 0.09, 0.88) : Qt.rgba(0.98, 0.98, 0.99, 0.94)
                        border.width: 1
                        border.color: root.darkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                        Text {
                            id: qlTruncatedLabel
                            anchors.centerIn: parent
                            text: root.truncatedHintText
                            textFormat: Text.PlainText
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.88) : Qt.rgba(0, 0, 0, 0.78)
                            font.family: Fonts.forWeight(Font.Normal, root.fam)
                            font.pixelSize: 11
                        }
                    }

                    // Footer metadata
                    Item {
                        id: qlFooter
                        anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right
                        height: 30
                        Rectangle {
                            anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right
                            height: 1; color: root.darkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.08)
                        }
                        Text {
                            anchors.left: parent.left; anchors.leftMargin: 14; anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: {
                                var kind = I18n.tr({ dir: "Folder", image: "Image", video: "Video", audio: "Audio", pdf: "PDF", text: "Text" }[root.fileKind] || "Document");
                                // a folder's own size says nothing about what is in it
                                var sz = root.fileKind !== "dir" && root.previewData && root.previewData.size ? Units.size(root.previewData.size, Qt.locale().decimalPoint) : "";
                                return kind.toUpperCase() + (sz ? " \u00b7 " + sz : "");
                            }
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.52) : Qt.rgba(0, 0, 0, 0.50)
                            font.pixelSize: 11
                        }
                        Text {
                            anchors.right: parent.right; anchors.rightMargin: 14; anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: I18n.tr("Space to close \u00b7 Return to open")
                            color: root.darkMode ? Qt.rgba(1, 1, 1, 0.45) : Qt.rgba(0, 0, 0, 0.45)
                            font.pixelSize: 11
                        }
                    }
                }
            }
        }
    }
}
