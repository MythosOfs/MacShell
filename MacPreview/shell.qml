import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "shared/I18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "zoom_math.js" as ZoomMath
import "folder_images.js" as FolderImages

Scope {
    id: root

    readonly property string home: Quickshell.env("HOME") || ""
    readonly property string exifScript: decodeURIComponent(Qt.resolvedUrl("exif-info.py").toString().replace("file://", ""))
    readonly property string trashScript: decodeURIComponent(Qt.resolvedUrl("trash-uri.py").toString().replace("file://", ""))

    property bool darkMode: true
    property color accent: "#0A84FF"
    property string fam: "Open Runde"
    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Regular.otf") }
    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Semibold.otf") }

    function applyTheme(t) {
        try {
            var o = JSON.parse(t);
            if (o.darkMode !== undefined) darkMode = !!o.darkMode;
            if (o.accent) accent = String(o.accent);
            if (o.fontFamily) fam = String(o.fontFamily);
        } catch (e) { }
    }
    FileView {
        path: root.home + "/.config/macbar/settings.json"
        printErrors: false
        watchChanges: true
        onFileChanged: reload()
        onLoaded: root.applyTheme(text())
    }

    QtObject {
        id: palObj
        readonly property bool dark: root.darkMode
        readonly property color accent: root.accent
        readonly property string fam: root.fam
        readonly property color bg: dark ? "#1c1c1ec7" : "#f2f2f7c7"
        readonly property color glassBase: dark ? Qt.rgba(0.17, 0.17, 0.18, 0.58) : Qt.rgba(1, 1, 1, 0.86)
        readonly property color fg: dark ? "#F5F5F7" : "#1D1D1F"
        readonly property color subFg: dark ? Qt.rgba(1, 1, 1, 0.56) : Qt.rgba(0, 0, 0, 0.52)
        readonly property color rim: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.08)
        readonly property color rimTint: "#8A9AB5"
        readonly property color edgeOuter: Qt.rgba(1, 1, 1, 0.50)
        readonly property color edgeInner: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.65)
        // lies under the whole glass slab, so on light glass it would only grey the bar out
        readonly property color shadow: dark ? "#000000" : "transparent"
        readonly property color sep: dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.12)
        readonly property color track: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.13)
        readonly property color knob: dark ? "#F5F5F7" : "#FFFFFF"
        readonly property color knobBorder: dark ? Qt.rgba(0, 0, 0, 0.30) : Qt.rgba(0, 0, 0, 0.18)
        readonly property color hover: dark ? Qt.rgba(1, 1, 1, 0.06) : Qt.rgba(0, 0, 0, 0.05)
        readonly property color buttonPressed: dark ? Qt.rgba(1, 1, 1, 0.24) : "#E4E4E7"
        readonly property color buttonActive: dark ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.08)
        readonly property color card: dark ? Qt.rgba(0.17, 0.17, 0.18, 0.52) : Qt.rgba(1, 1, 1, 0.46)
        readonly property color cardBorder: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.10)
        readonly property color danger: "#FF453A"
        readonly property color good: "#30D158"
        readonly property color warn: "#FF9F0A"
        readonly property color tlClose: "#FF5F57"
        readonly property color tlMin: "#FEBC2E"
        readonly property color tlFull: "#28C840"
        readonly property color tlOff: dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.14)
        readonly property color checkerA: dark ? Qt.rgba(1, 1, 1, 0.045) : Qt.rgba(0, 0, 0, 0.045)
        readonly property color checkerB: dark ? Qt.rgba(1, 1, 1, 0.012) : Qt.rgba(0, 0, 0, 0.012)
        readonly property color imageOutline: Qt.rgba(0, 0, 0, 0.1)
    }
    readonly property var pal: palObj
    function fw(w) { return Fonts.forWeight(w, root.fam) }

    readonly property var deStrings: ({
        "Drop an image here": "Bild hierher ziehen",
        "or press Ctrl+O": "oder Ctrl+O drücken",
        "Fit": "Anpassen",
        "Info": "Info",
        "Reading metadata…": "Metadaten werden gelesen…",
        "Dimensions": "Abmessungen",
        "File size": "Dateigröße",
        "Format": "Format",
        "Frames": "Bilder",
        "Camera": "Kamera",
        "Lens": "Objektiv",
        "Exposure": "Belichtung",
        "Date": "Datum",
        "GPS": "GPS",
        "Moved to Trash": "In den Papierkorb verschoben",
        "Restored": "Wiederhergestellt",
        "Undo": "Rückgängig",
        "Copied to clipboard": "In die Zwischenablage kopiert",
        "Copy failed": "Kopieren fehlgeschlagen",
        "Delete failed": "Löschen fehlgeschlagen",
        "Paused": "Pausiert",
        "Could not open image": "Bild konnte nicht geöffnet werden",
        "This format needs the qt6-imageformats or kimageformats plugin.": "Dieses Format benötigt qt6-imageformats oder kimageformats.",
        "Open Image": "Bild öffnen",
        "Images": "Bilder",
        "Loading…": "Wird geladen…"
    })
    function tr(s) {
        var lang = String(I18n.code ? I18n.code() : "").toLowerCase();
        if (lang === "de" && root.deStrings[s] !== undefined) return root.deStrings[s];
        return I18n.tr(s);
    }

    readonly property int defaultWidth: 1100
    readonly property int defaultHeight: 700
    property string filePath: ""
    property url imageSource: ""
    property string fileName: "Preview"
    property string status: "empty"
    property string errorMsg: ""
    property bool animated: false
    property bool paused: false
    property bool showChecker: false
    property real imageWidth: 0
    property real imageHeight: 0
    property bool chromeVisible: true
    property bool infoOpen: false
    property bool infoLoading: false
    property var infoData: null
    property string infoError: ""
    property bool zoomMenuOpen: false
    property bool fullscreen: false
    property bool dragOver: false
    property bool glassOk: true
    property bool loadingSlow: false
    property string toast: ""
    property string undoPath: ""
    property bool canUndo: false
    property var folderFiles: []
    property int folderIndex: -1
    property string folderDir: ""
    property string cmdOut: ""
    property string exifOut: ""
    property string folderOut: ""
    property var folderOutLines: []

    readonly property bool canPrev: folderIndex > 0
    readonly property bool canNext: folderIndex >= 0 && folderIndex < folderFiles.length - 1
    readonly property real minZoom: ZoomMath.zoomLimits(canvas.fitZoom).min
    readonly property real maxZoom: ZoomMath.zoomLimits(canvas.fitZoom).max

    function showToast(msg, undo) {
        toast = msg;
        canUndo = !!undo;
        toastTimer.interval = undo ? 5000 : 2000;
        toastTimer.restart();
    }

    function pokeChrome() {
        chromeVisible = true;
        hideTimer.restart();
    }

    function toggleInfo() {
        if (status !== "image") return;
        infoOpen = !infoOpen;
        if (infoOpen && infoData === null && !infoLoading) loadExif();
        pokeChrome();
    }

    function loadExif() {
        if (!filePath) return;
        infoLoading = true;
        infoError = "";
        exifOut = "";
        exifProc.command = ["python3", "-B", root.exifScript, root.filePath];
        exifProc.running = true;
    }

    function openFile(path) {
        var p = FolderImages.urlToPath(path);
        if (!p) return;
        if (p.charAt(0) !== "/") return;
        filePath = p;
        fileName = FolderImages.fileName(p) || "Preview";
        status = "loading";
        errorMsg = "";
        paused = false;
        infoOpen = false;
        infoData = null;
        infoError = "";
        loadingSlow = false;
        loadDelay.restart();
        imageSource = "";
        var ext = FolderImages.extOf(p);
        animated = ext === "gif" || ext === "webp";
        showChecker = ["png", "webp", "gif", "svg", "ico", "avif", "tiff", "tif"].indexOf(ext) >= 0;
        imageSource = FolderImages.pathToUrl(p);
        var dir = FolderImages.folderOf(p);
        if (dir !== folderDir || folderFiles.length === 0) listFolder(dir);
        else folderIndex = FolderImages.indexOfPath(folderFiles, p);
        pokeChrome();
    }

    function closeFile() {
        status = "empty";
        filePath = "";
        imageSource = "";
        fileName = "Preview";
        imageWidth = 0;
        imageHeight = 0;
        animated = false;
        paused = false;
        showChecker = false;
        infoOpen = false;
        infoData = null;
        errorMsg = "";
        loadingSlow = false;
        loadDelay.stop();
    }

    function onImageLoaded(w, h) {
        if (status !== "loading") return;
        var ww = w > 0 ? w : 1;
        var hh = h > 0 ? h : 1;
        imageWidth = ww;
        imageHeight = hh;
        status = "image";
        loadingSlow = false;
        loadDelay.stop();
        Qt.callLater(function () { canvas.resetForImage(); });
    }

    function onImageFailed() {
        status = "error";
        loadingSlow = false;
        loadDelay.stop();
        var ext = FolderImages.extOf(filePath);
        var pluginExts = ["webp", "tif", "tiff", "tga", "mng", "avif", "heic", "heif", "jxl", "psd", "exr", "qoi"];
        if (pluginExts.indexOf(ext) >= 0)
            errorMsg = tr("This format needs the qt6-imageformats or kimageformats plugin.");
        else
            errorMsg = tr("Could not open image");
    }

    function listFolder(dir) {
        folderDir = dir;
        folderOut = "";
        folderOutLines = [];
        listProc.command = ["find", dir, "-maxdepth", "1", "-type", "f", "-printf", "%f\\n"];
        listProc.running = true;
    }

    function navigate(delta) {
        if (folderFiles.length === 0) return;
        var target = FolderImages.neighbor(folderFiles, filePath, delta);
        if (target !== "") openFile(target);
    }

    function copyImage() {
        if (!filePath) return;
        copyProc.command = ["sh", "-c",
            "ext=\"${1##*.}\"; case \"$ext\" in png|PNG) wl-copy --type image/png < \"$1\" ;; "
            + "*) if command -v magick >/dev/null 2>&1; then magick \"$1\" png:- | wl-copy --type image/png; "
            + "else convert \"$1\" png:- | wl-copy --type image/png; fi ;; esac",
            "sh", filePath];
        copyProc.running = true;
    }

    function trashCurrent() {
        if (!filePath) return;
        trashTarget = filePath;
        trashProc.command = ["gio", "trash", trashTarget];
        trashProc.running = true;
    }

    property string trashTarget: ""
    property string trashUri: ""
    property string trashOut: ""

    function undoTrash() {
        if (!undoPath) return;
        trashOut = "";
        trashUri = "";
        uriProc.command = ["python3", "-B", root.trashScript, "find", root.undoPath];
        uriProc.running = true;
    }

    function restoreDirect() {
        if (!undoPath) return;
        directRestoreProc.command = ["python3", "-B", root.trashScript, "restore", root.undoPath];
        directRestoreProc.running = true;
    }

    function finishRestore() {
        var p = undoPath;
        undoPath = "";
        trashUri = "";
        folderDir = "";
        showToast(tr("Restored"), false);
        if (p !== "") openFile(p);
    }

    function toggleFullscreen() {
        fullscreen = !fullscreen;
        win.visibility = fullscreen ? Window.FullScreen : Window.Windowed;
        pokeChrome();
    }

    function openDialog() {
        openDialogProc.command = ["zenity", "--file-selection", "--title=" + tr("Open Image"),
            "--file-filter=" + tr("Images") + " | *.png *.jpg *.jpeg *.gif *.webp *.svg *.bmp *.tif *.tiff *.avif *.heic *.jxl *.qoi"];
        openDialogProc.running = true;
    }

    Timer {
        id: hideTimer
        interval: 2200
        repeat: false
        onTriggered: {
            if (!root.infoOpen && !root.zoomMenuOpen && !root.dragOver && !infoMa.pressed) root.chromeVisible = false;
        }
    }
    Timer {
        id: loadDelay
        interval: 150
        repeat: false
        onTriggered: if (root.status === "loading") root.loadingSlow = true;
    }
    Timer {
        id: toastTimer
        interval: 2000
        repeat: false
        onTriggered: { root.toast = ""; root.canUndo = false; root.undoPath = ""; }
    }

    Process {
        id: cmdlineProc
        command: ["sh", "-c", FolderImages.cliFileCommand()]
        stdout: SplitParser {
            onRead: d => {
                var l = d.trim();
                if (l !== "" && l.charAt(0) === "/" && root.filePath === "") root.openFile(l);
            }
        }
    }

    Process {
        id: listProc
        stdout: SplitParser {
            onRead: d => root.folderOutLines.push(d)
        }
        onExited: (code, status) => {
            if (code !== 0) return;
            var files = FolderImages.listFromOutput(root.folderOutLines.join("\n"), root.folderDir);
            root.folderFiles = files;
            root.folderIndex = FolderImages.indexOfPath(files, root.filePath);
        }
    }

    Process {
        id: exifProc
        stdout: SplitParser {
            onRead: d => root.exifOut += d
        }
        onExited: (code, status) => {
            root.infoLoading = false;
            try {
                var o = JSON.parse(root.exifOut);
                if (o && o.ok === false) root.infoError = String(o.error || tr("Could not open image"));
                root.infoData = o || {};
            } catch (e) {
                root.infoData = {};
                root.infoError = tr("Could not open image");
            }
        }
    }

    Process {
        id: copyProc
        onExited: (code, status) => root.showToast(code === 0 ? root.tr("Copied to clipboard") : root.tr("Copy failed"), false)
    }

    Process {
        id: trashProc
        onExited: (code, status) => {
            if (code !== 0) { root.showToast(root.tr("Delete failed"), false); return; }
            var oldPath = root.trashTarget;
            var oldIdx = FolderImages.indexOfPath(root.folderFiles, oldPath);
            var next = [];
            for (var i = 0; i < root.folderFiles.length; i++)
                if (root.folderFiles[i] !== oldPath) next.push(root.folderFiles[i]);
            root.folderFiles = next;
            root.undoPath = oldPath;
            root.showToast(root.tr("Moved to Trash"), true);
            if (next.length === 0) { root.closeFile(); root.folderIndex = -1; }
            else root.openFile(next[Math.min(oldIdx, next.length - 1)]);
        }
    }

    Process {
        id: uriProc
        stdout: SplitParser {
            onRead: d => root.trashOut += d
        }
        onExited: (code, status) => {
            var uri = root.trashOut.trim();
            if (code === 0 && uri.indexOf("trash:///") === 0) {
                root.trashUri = uri;
                undoProc.command = ["gio", "trash", "--restore", root.trashUri];
                undoProc.running = true;
            } else {
                root.restoreDirect();
            }
        }
    }

    Process {
        id: undoProc
        onExited: (code, status) => {
            if (code === 0) root.finishRestore();
            else root.restoreDirect();
        }
    }

    Process {
        id: directRestoreProc
        onExited: (code, status) => {
            if (code === 0) root.finishRestore();
            else root.showToast(root.tr("Delete failed"), false);
        }
    }

    Process {
        id: openDialogProc
        stdout: SplitParser {
            onRead: d => { var l = d.trim(); if (l.charAt(0) === "/") root.openFile(l); }
        }
    }

    Component.onCompleted: {
        var f = Quickshell.env("MACPREVIEW_FILE") || "";
        if (f !== "") root.openFile(f);
        else cmdlineProc.running = true;
        hideTimer.restart();
        floatTries = 0;
        floatTimer.restart();
    }

    // floats and centres itself with no Hyprland border (the window draws its own edge)
    property int floatTries: 0
    Timer {
        id: floatTimer
        interval: 60
        repeat: true
        onTriggered: {
            var sel = 'window = "title:^(Preview)$"';
            Hyprland.dispatch('hl.dsp.window.float({ action = "enable", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel + ' })');
            Hyprland.dispatch('hl.dsp.window.set_prop({ prop = "rounding", value = "18", ' + sel + ' })');
            if (root.floatTries >= 2) {
                Hyprland.dispatch('hl.dsp.window.resize({ x = ' + root.defaultWidth + ', y = ' + root.defaultHeight + ', "exact", ' + sel + ' })');
                Hyprland.dispatch('hl.dsp.window.center({ ' + sel + ' })');
            }
            if (++root.floatTries >= 12) stop();
        }
    }

    Window {
        id: win
        title: "Preview"
        width: root.defaultWidth
        height: root.defaultHeight
        minimumWidth: 520
        minimumHeight: 380
        visible: true
        color: "transparent"
        flags: Qt.Window | Qt.FramelessWindowHint
        onClosing: Qt.quit()
        onVisibleChanged: if (visible) { root.floatTries = 0; floatTimer.restart(); }

        Shortcut { sequence: "+"; onActivated: { root.pokeChrome(); canvas.zoomBy(1.25); } }
        Shortcut { sequence: "="; onActivated: { root.pokeChrome(); canvas.zoomBy(1.25); } }
        Shortcut { sequence: "-"; onActivated: { root.pokeChrome(); canvas.zoomBy(1 / 1.25); } }
        Shortcut { sequence: "0"; onActivated: { root.pokeChrome(); canvas.applyFit(true); } }
        Shortcut { sequence: "1"; onActivated: { root.pokeChrome(); canvas.setZoomPercent(100); } }
        Shortcut { sequence: "2"; onActivated: { root.pokeChrome(); canvas.setZoomPercent(200); } }
        Shortcut { sequence: "Left"; onActivated: { root.pokeChrome(); root.navigate(-1); } }
        Shortcut { sequence: "Right"; onActivated: { root.pokeChrome(); root.navigate(1); } }
        Shortcut { sequence: "R"; onActivated: { root.pokeChrome(); canvas.rotateBy(90); } }
        Shortcut { sequence: "Shift+R"; onActivated: { root.pokeChrome(); canvas.rotateBy(-90); } }
        Shortcut { sequence: "I"; onActivated: root.toggleInfo() }
        Shortcut { sequence: "Space"; onActivated: { root.pokeChrome(); if (root.animated) root.paused = !root.paused; } }
        Shortcut { sequence: "Ctrl+C"; onActivated: { root.pokeChrome(); root.copyImage(); } }
        Shortcut { sequence: "Delete"; onActivated: { root.pokeChrome(); root.trashCurrent(); } }
        Shortcut { sequence: "F"; onActivated: root.toggleFullscreen() }
        Shortcut { sequence: "F11"; onActivated: root.toggleFullscreen() }
        Shortcut { sequence: "Ctrl+O"; onActivated: { root.pokeChrome(); root.openDialog(); } }
        Shortcut {
            sequence: "Escape"
            onActivated: {
                if (root.infoOpen) root.infoOpen = false;
                else if (root.zoomMenuOpen) root.zoomMenuOpen = false;
                else Qt.quit();
            }
        }
        Shortcut { sequence: "Ctrl+W"; onActivated: Qt.quit() }
        Shortcut { sequence: "Q"; onActivated: Qt.quit() }

        HoverHandler {
            cursorShape: root.chromeVisible ? Qt.ArrowCursor : Qt.BlankCursor
            onPointChanged: root.pokeChrome()
        }

        Rectangle {
            id: frame
            anchors.fill: parent
            radius: 18
            color: root.pal.bg
            border.width: 1
            border.color: root.pal.edgeOuter

            Rectangle {
                anchors.fill: parent
                anchors.margins: 1
                radius: 17
                color: "transparent"
                border.width: 1
                border.color: root.pal.edgeInner
                z: 900
            }

            PreviewCanvas {
                id: canvas
                anchors.fill: parent
                pal: root.pal
                source: root.imageSource
                filePath: root.filePath
                animated: root.animated
                paused: root.paused
                imageW: root.imageWidth
                imageH: root.imageHeight
                showChecker: root.showChecker
                visible: root.status === "image" || root.status === "loading"
                onLoaded: (w, h) => root.onImageLoaded(w, h)
                onFailed: root.onImageFailed()
            }

            // ── loading ──
            Item {
                anchors.fill: parent
                visible: root.status === "loading"
                Column {
                    anchors.centerIn: parent
                    spacing: 14
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        textFormat: Text.PlainText
                        text: root.fileName
                        color: root.pal.fg
                        font.family: root.fw(Font.DemiBold)
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }
                    Item {
                        id: spinBox
                        anchors.horizontalCenter: parent.horizontalCenter
                        width: 28
                        height: 28
                        visible: root.loadingSlow
                        Canvas {
                            id: spinner
                            anchors.fill: parent
                            onPaint: {
                                var c = getContext("2d");
                                c.reset();
                                c.strokeStyle = root.pal.accent;
                                c.lineWidth = 2.5;
                                c.lineCap = "round";
                                c.beginPath();
                                c.arc(14, 14, 10, 0, Math.PI * 1.5);
                                c.stroke();
                            }
                        }
                        RotationAnimation on rotation {
                            from: 0; to: 360; duration: 900
                            loops: Animation.Infinite
                            running: spinBox.visible
                        }
                    }
                    Text {
                        anchors.horizontalCenter: parent.horizontalCenter
                        visible: root.loadingSlow
                        textFormat: Text.PlainText
                        text: root.tr("Loading…")
                        color: root.pal.subFg
                        font.family: root.fw(Font.Normal)
                        font.pixelSize: 12
                    }
                }
            }

            // ── empty / dropzone ──
            Item {
                anchors.fill: parent
                visible: root.status === "empty"
                Rectangle {
                    anchors.centerIn: parent
                    width: 380
                    height: 220
                    radius: 18
                    color: root.pal.card
                    border.width: root.dragOver ? 2 : 1
                    border.color: root.dragOver ? root.pal.accent : root.pal.cardBorder
                    Behavior on border.color { ColorAnimation { duration: 140 } }
                    Column {
                        anchors.centerIn: parent
                        spacing: 12
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "▧"
                            color: root.pal.subFg
                            font.pixelSize: 42
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: root.tr("Drop an image here")
                            color: root.pal.fg
                            font.family: root.fw(Font.DemiBold)
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                        }
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            textFormat: Text.PlainText
                            text: root.tr("or press Ctrl+O")
                            color: root.pal.subFg
                            font.family: root.fw(Font.Normal)
                            font.pixelSize: 12
                        }
                    }
                }
            }

            // ── error / unsupported ──
            Item {
                anchors.fill: parent
                visible: root.status === "error"
                Rectangle {
                    anchors.centerIn: parent
                    width: 400
                    height: 230
                    radius: 18
                    color: root.pal.card
                    border.width: 1
                    border.color: root.pal.cardBorder
                    Column {
                        anchors.centerIn: parent
                        width: parent.width - 44
                        spacing: 10
                        Text {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: "⚠"
                            color: root.pal.warn
                            font.pixelSize: 34
                        }
                        Text {
                            width: parent.width
                            horizontalAlignment: Text.AlignHCenter
                            textFormat: Text.PlainText
                            text: root.fileName
                            color: root.pal.fg
                            font.family: root.fw(Font.DemiBold)
                            font.pixelSize: 14
                            font.weight: Font.DemiBold
                            elide: Text.ElideMiddle
                        }
                        Text {
                            width: parent.width
                            horizontalAlignment: Text.AlignHCenter
                            textFormat: Text.PlainText
                            text: root.errorMsg
                            color: root.pal.subFg
                            font.family: root.fw(Font.Normal)
                            font.pixelSize: 12
                            wrapMode: Text.WordWrap
                        }
                    }
                }
            }

            // ── toast ──
            Rectangle {
                visible: root.toast !== ""
                anchors.horizontalCenter: parent.horizontalCenter
                y: parent.height - 118
                width: toastRow.implicitWidth + 28
                height: 36
                radius: 12
                color: root.pal.card
                border.width: 1
                border.color: root.pal.cardBorder
                Row {
                    id: toastRow
                    anchors.centerIn: parent
                    spacing: 12
                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: root.toast
                        color: root.pal.fg
                        font.family: root.fw(Font.Normal)
                        font.pixelSize: 12
                    }
                    Rectangle {
                        visible: root.canUndo
                        width: undoText.implicitWidth + 16
                        height: 24
                        radius: 8
                        color: undoMa.containsMouse ? root.pal.buttonPressed : root.pal.buttonActive
                        Text {
                            id: undoText
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: root.tr("Undo")
                            color: root.pal.accent
                            font.family: root.fw(Font.DemiBold)
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                        }
                        MouseArea {
                            id: undoMa
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.undoTrash()
                        }
                    }
                }
            }

            // ── paused badge (GIF) ──
            Rectangle {
                visible: root.status === "image" && root.animated && root.paused
                anchors.horizontalCenter: parent.horizontalCenter
                y: 66
                width: pausedText.implicitWidth + 20
                height: 26
                radius: 9
                color: root.pal.card
                border.width: 1
                border.color: root.pal.cardBorder
                Text {
                    id: pausedText
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: root.tr("Paused")
                    color: root.pal.fg
                    font.family: root.fw(Font.DemiBold)
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }
            }

            // ── floating toolbar ──
            PreviewToolbar {
                id: toolbar
                x: 10
                y: 10
                width: parent.width - 20
                height: 44
                z: 30
                pal: root.pal
                fam: root.fam
                title: root.status === "empty" ? "Preview" : root.fileName
                fitMode: canvas.fitMode
                zoomPercent: canvas.zoomPercent
                glassOk: root.glassOk
                active: win.active
                infoOpen: root.infoOpen
                opacity: root.chromeVisible ? 1 : 0
                visible: root.chromeVisible || opacity > 0.01
                Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
                onCloseRequested: Qt.quit()
                onMinimizeRequested: Hyprland.dispatch('hl.dsp.window.move({ workspace = "special:preview", follow = false })')
                onFullscreenRequested: root.toggleFullscreen()
                onFitRequested: { root.pokeChrome(); if (canvas.fitMode) canvas.setZoomPercent(100); else canvas.applyFit(true); }
                onRotateRequested: { root.pokeChrome(); canvas.rotateBy(90); }
                onInfoRequested: root.toggleInfo()
                onOpenRequested: { root.pokeChrome(); root.openDialog(); }
            }

            // ── floating zoom pill ──
            ZoomPill {
                id: zoomPill
                z: 30
                anchors.horizontalCenter: parent.horizontalCenter
                y: parent.height - height - 12
                pal: root.pal
                fam: root.fam
                glassOk: root.glassOk
                zoom: canvas.zoom
                minZoom: root.minZoom
                maxZoom: root.maxZoom
                zoomPercent: canvas.zoomPercent
                canPrev: root.canPrev
                canNext: root.canNext
                menuOpen: root.zoomMenuOpen
                opacity: root.chromeVisible ? 1 : 0
                onPrevRequested: { root.pokeChrome(); root.navigate(-1); }
                onNextRequested: { root.pokeChrome(); root.navigate(1); }
                onZoomRequested: z => { root.pokeChrome(); root.zoomMenuOpen = false; canvas.setZoomAt(z, canvas.width / 2, canvas.height / 2, true); }
                onMenuToggled: { root.pokeChrome(); root.zoomMenuOpen = !root.zoomMenuOpen; }
                onPresetRequested: preset => {
                    root.zoomMenuOpen = false;
                    if (preset === "Fit") canvas.applyFit(true);
                    else canvas.setZoomPercent(parseInt(preset, 10));
                    root.pokeChrome();
                }
                visible: root.status === "image" && (root.chromeVisible || opacity > 0.01)
                Behavior on opacity { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
            }

            // ── info popover ──
            InfoPopover {
                id: infoPop
                z: 40
                visible: root.infoOpen && root.status === "image"
                opacity: visible ? 1 : 0
                x: parent.width - width - 12
                y: 64
                pal: root.pal
                fam: root.fam
                glassOk: root.glassOk
                info: root.infoData
                loading: root.infoLoading
                errorText: root.infoError
                fileName: root.fileName
                Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
                onCloseRequested: root.infoOpen = false
            }

            MouseArea {
                id: infoMa
                anchors.fill: parent
                z: -1
                acceptedButtons: Qt.LeftButton | Qt.MiddleButton
                onClicked: {
                    if (root.zoomMenuOpen) root.zoomMenuOpen = false;
                }
                onPressed: root.pokeChrome()
            }
        }

        DropArea {
            anchors.fill: parent
            z: 500
            onEntered: drag => { root.dragOver = true; root.pokeChrome(); }
            onExited: root.dragOver = false
            onDropped: drop => {
                root.dragOver = false;
                if (drop.hasUrls && drop.urls.length > 0) {
                    var p = FolderImages.urlToPath(drop.urls[0]);
                    if (p) root.openFile(p);
                }
                drop.accept(Qt.CopyAction);
            }
        }
    }
}
