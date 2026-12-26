import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl
import "GlassWall.js" as GlassWall

// The desktop's right-click menu and its Rename / Add Folder to Desktop sheets, in a window of their own on the Top layer.
// The desktop window is on the Bottom layer, under every app window, so a menu drawn there was cut off by any window next to
// the click. Loaded by Desktop.qml (one per screen) while the menu or one of these sheets is open; the menu's state and actions
// (which rows, what a row does) stay in Desktop.qml (dctx).
PanelWindow {
    id: ov
    property var app: null          // the Desktop scope (Desktop.qml root)
    property var ctx: null          // the menu's state and actions (Desktop.qml dctx)
    property var host: null         // this screen's desktop window (Desktop.qml w): same size and place as this one
    readonly property bool sheetOpen: renameSheet.open || linkSheet.open
    function beginRename(it) { renameSheet.begin(it); }
    function beginLink() { linkSheet.begin(); }
    function closeSheets() { renameSheet.open = false; linkSheet.open = false; }
    // Like any menu it closes as soon as something else comes up: a window, a popover, Spotlight, Settings, another workspace or screen.
    function dismissMenu() { if (ov.ctx.open) ov.ctx.item = undefined; }
    property real openedAt: Date.now()
    Connections {
        target: ov.ctx
        function onShown() { ov.openedAt = Date.now(); }
    }
    Connections {
        target: ov.app.hasHyprHub ? ov.app.hub : null
        function onHyprRawEvent(name, data) {
            if (!ov.ctx.open) return;
            if (name === "openwindow" || name === "workspace" || name === "fullscreen") { ov.dismissMenu(); return; }
            // the right-click itself moves the focus: its events can arrive just after the menu opened
            if (Date.now() - ov.openedAt <= 80) return;
            if (name === "activewindowv2" && data.trim() !== "") ov.dismissMenu();
            else if (name === "focusedmon" && data.indexOf(ov.host.modelData.name + ",") !== 0) ov.dismissMenu();
        }
    }
    Connections {
        target: ov.app.bar
        function onModalOpened() { ov.dismissMenu(); }
    }
    Connections {
        target: ov.app.dock
        function onPrefsShownChanged() { if (ov.app.dock.prefsShown) ov.dismissMenu(); }
        function onStackFolderChanged() { if (ov.app.dock.stackFolder !== null) ov.dismissMenu(); }
    }
    readonly property bool glassNeeded: ctx.open || renameSheet.visible || linkSheet.visible
    // hidden while the folder picker (an app window, under this layer) is up, so it is not covered; back with the picked path
    visible: glassNeeded && !app.picking
    anchors { top: true; bottom: true; left: true; right: true }
    exclusionMode: ExclusionMode.Ignore
    color: "transparent"
    WlrLayershell.namespace: "macdesktopmenu"
    WlrLayershell.layer: WlrLayer.Top
    // the menu needs the keyboard too: Escape has to close it with no icon selected (the desktop window itself has no
    // keyboard focus on an empty desktop)
    WlrLayershell.keyboardFocus: (ctx.open || sheetOpen) ? WlrKeyboardFocus.Exclusive : WlrKeyboardFocus.None

    Item {
        id: layer
        anchors.fill: parent

        Item {
            anchors.fill: parent
            focus: ov.ctx.open
            Keys.onEscapePressed: ov.ctx.item = undefined
        }

        // A monitor-sized wallpaper copy is the source for the menu's and the sheets' glass. It is never visible on screen:
        // opacity 0 (a ShaderEffectSource ignores its source's own opacity).
        Item {
            id: ctxGlassBackdrop
            anchors.fill: parent
            z: -1
            visible: true
            opacity: 0
            Rectangle { anchors.fill: parent; color: ov.app.darkMode ? "#242428" : "#e8e8ed" }
            Image {
                anchors.fill: parent
                visible: status === Image.Ready
                asynchronous: true
                cache: true
                smooth: true
                fillMode: Image.PreserveAspectCrop
                sourceSize.width: Math.max(1, Math.round(width * 0.5 * Math.max(1, ov.devicePixelRatio || 1)))
                source: ov.glassNeeded && ov.app.dock && ov.app.dock.wallpaperFor && ov.app.dock.fileUrl && ov.host.modelData
                    ? FileUrl.fromPath(GlassWall.file(ov.app.hub, ov.app.dock.wallpaperFor(ov.host.modelData.name), sourceSize.width)) : ""
            }
            LiveWall {
                anchors.fill: parent
                role: "desktop"
                video: ov.app.bar ? ov.app.bar.glassVideo : ""
                live: !!ov.app.dock && ov.app.dock.glassLive && ov.ctx.open
                priority: 35
                preferred: Quickshell.screens.length > 0 && !!ov.host.modelData && ov.host.modelData.name === Quickshell.screens[0].name
                paused: !ov.glassNeeded || !ov.host.modelData || (!!ov.app.bar && (ov.app.bar.gaming || ov.app.bar.screenCovered[ov.host.modelData.name] === true))
            }
        }

        // Right-click menu uses the same glass bubble component as the Dock's context menu.
        DockGlassPanel {
            id: menu
            shadow: false
            // hidden until positionAt() has run for THIS click: otherwise the menu showed for a frame where the previous one was
            property bool placed: false
            visible: ov.ctx.open && placed
            opacity: 1
            z: 50
            backdrop: ctxGlassBackdrop
            live: visible
            frozen: false
            dark: ov.app.darkMode
            k: ov.app.dock ? ov.app.dock.labelK : 1
            radius: 16 * k
            tailW: 0
            tailH: 0
            tailTipR: 0
            readonly property real pad: Math.round(5 * k)
            width: 224 * k
            bodyH: col.height + 2 * pad
            // Opens with its top-left corner under the pointer. It flips to the other side of the pointer when it would run off
            // the screen, under the top bar, or behind a widget or the Dock.
            function positionAt() {
                var W = ov.host.width, H = ov.host.height, n = ov.host.modelData.name, a = ov.app, cx = ov.ctx.clickX, cy = ov.ctx.clickY;
                var opts = [a.placeNear(width, height, cx, cy, n, W, H),
                            a.placeNear(width, height, cx - width, cy, n, W, H),
                            a.placeNear(width, height, cx, cy - height, n, W, H),
                            a.placeNear(width, height, cx - width, cy - height, n, W, H)];
                var r = opts[0];
                for (var i = 1; i < opts.length; i++) if (opts[i].score < r.score) r = opts[i];
                x = r.x; y = r.y;
            }
            function placeNow() { if (ov.ctx.open) { menu.positionAt(); menu.placed = true; } }
            // The overlay is created lazily on the first right-click, after dctx.show() already emitted shown():
            // place the already-open menu here so it is never visible-but-empty while its full-screen click-away eats clicks.
            Component.onCompleted: if (ov.ctx.open) { placeNow(); Qt.callLater(placeNow); }
            Connections {
                target: ov.ctx
                // a new right-click: placed once the rows for it are laid out
                function onShown() {
                    menu.placed = false;
                    Qt.callLater(menu.placeNow);
                }
            }
            // Opened by `ipc call desktopmenu menu` before the desktop window had its first configure, the host was still at its
            // default size (100, then 500 px) when the menu was placed: the clamp put it near the top-left instead of at the pointer.
            Connections {
                target: ov.host
                function onWidthChanged() { if (menu.placed) menu.positionAt(); }
                function onHeightChanged() { if (menu.placed) menu.positionAt(); }
            }
            Column {
                id: col
                x: menu.pad; y: menu.pad; width: menu.width - 2 * menu.pad
                Repeater {
                    model: ov.ctx.menuModel
                    delegate: Item {
                        id: mrow
                        required property var modelData
                        readonly property bool sep: modelData.t === "sep"
                        readonly property bool colors: modelData.t === "colors"
                        width: parent.width
                        height: sep ? Math.round(11 * menu.k) : (colors ? Math.round(30 * menu.k) : Math.round(22 * menu.k))
                        Rectangle {
                            visible: mrow.sep
                            x: 10 * menu.k; y: 4 * menu.k; width: parent.width - 20 * menu.k; height: 1
                            color: menu.dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
                        }
                        Rectangle {
                            visible: !mrow.sep && !mrow.colors && mMa.containsMouse
                            x: 4 * menu.k; width: parent.width - 8 * menu.k; height: parent.height - 2 * menu.k; y: menu.k
                            radius: 8 * menu.k
                            color: ov.app.accent
                        }
                        // folder colour dots
                        Row {
                            visible: mrow.colors
                            anchors.centerIn: parent
                            spacing: Math.round(6 * menu.k)
                            Repeater {
                                model: ov.app.folderSwatches
                                delegate: Item {
                                    id: sw
                                    required property var modelData
                                    width: Math.round(16 * menu.k); height: width
                                    Rectangle {
                                        anchors.fill: parent; radius: width / 2
                                        color: sw.modelData.name === "none" ? "transparent" : sw.modelData.color
                                        border.width: sw.modelData.name === "none" ? 1.5 : 1
                                        border.color: sw.modelData.name === "none" ? (menu.dark ? Qt.rgba(1, 1, 1, 0.55) : Qt.rgba(0, 0, 0, 0.4)) : Qt.rgba(0, 0, 0, 0.22)
                                        scale: swMa.containsMouse ? 1.18 : 1
                                        Behavior on scale { NumberAnimation { duration: 90 } }
                                        Rectangle {   // the "no colour" dot is a ring with a slash
                                            visible: sw.modelData.name === "none"
                                            anchors.centerIn: parent
                                            width: parent.width * 0.9; height: 1.5; rotation: -45
                                            color: menu.dark ? Qt.rgba(1, 1, 1, 0.55) : Qt.rgba(0, 0, 0, 0.4)
                                        }
                                    }
                                    MouseArea { id: swMa; anchors.fill: parent; hoverEnabled: true; onClicked: ov.ctx.run("color:" + sw.modelData.name) }
                                }
                            }
                        }
                        Text {
                            visible: !mrow.sep && !mrow.colors
                            x: 11 * menu.k; anchors.verticalCenter: parent.verticalCenter
                            // translate the fixed text and its value separately (a joined string has no translation)
                            textFormat: Text.PlainText
                            text: (mrow.modelData.checked ? "\u2713 " : "")
                                  + (mrow.modelData.arg !== undefined ? I18n.tr(mrow.modelData.t).arg(I18n.tr(mrow.modelData.arg)) : I18n.tr(mrow.modelData.t))
                            color: mMa.containsMouse ? "white"
                                   : (mrow.modelData.danger ? (menu.dark ? "#FF453A" : ov.app.dangerLight) : (menu.dark ? Qt.rgba(1, 1, 1, 0.92) : Qt.rgba(0, 0, 0, 0.86)))
                            font.family: ov.app.fam; font.pixelSize: Math.max(9, Math.round(13 * menu.k))
                        }
                        MouseArea {
                            id: mMa
                            anchors.fill: parent
                            hoverEnabled: true
                            enabled: !mrow.sep && !mrow.colors
                            onClicked: ov.ctx.run(mrow.modelData.k)
                        }
                    }
                }
            }
        }
        // a click anywhere else closes the menu (this window covers the whole screen while it is open)
        MouseArea {
            anchors.fill: parent
            z: 40
            visible: ov.ctx.open
            enabled: ov.ctx.open
            acceptedButtons: Qt.AllButtons
            onPressed: ov.ctx.item = undefined
        }
        // click outside a sheet closes it
        MouseArea {
            anchors.fill: parent
            z: 55
            visible: ov.sheetOpen
            enabled: ov.sheetOpen && !ov.app.picking
            acceptedButtons: Qt.AllButtons
            onPressed: ov.closeSheets()
        }

        // ───────── Rename ─────────
        DesktopSheet {
            id: renameSheet
            z: 60
            property var item: null
            property string error: ""
            title: I18n.tr("Rename")
            backdrop: ctxGlassBackdrop
            dark: ov.app.darkMode
            fam: ov.app.fam
            k: ov.app.dock ? ov.app.dock.labelK : 1
            contentW: 340; contentH: error !== "" ? 74 : 56
            onCloseRequested: open = false
            function begin(it) {
                item = it;
                error = "";
                ov.host.placeSheet(renameSheet);
                var c = ov.host.iconCenter(it);
                ox = c.x - x; oy = c.y - y;
                nameIn.text = it.name;
                open = true;
                Qt.callLater(function () { nameIn.forceActiveFocus(); nameIn.selectAll(); });
            }
            function isValidFileName(name) {
                return name !== "" && name !== "." && name !== ".." && name.indexOf("/") < 0 && name.indexOf("\0") < 0;
            }
            function commit() {
                var it = item, t = nameIn.text.trim();
                if (!it || !isValidFileName(t) || t === it.name) { open = false; return; }
                error = "";
                renameProc.start(it.path, ov.app.dir + "/" + t);
            }
            // One no-clobber rename (mv -n -T: never move into, or over, a same-named folder), then check that the
            // source really went away: `mv -n` exits 0 even when it refused, and a silent refusal looked like a lost rename.
            Process {
                id: renameProc
                property string src: ""
                property string dst: ""
                readonly property string script: 'if [ -e "$2" ] || [ -L "$2" ]; then exit 3; fi; '
                                                 + 'mv -n -T -- "$1" "$2" || exit 4; '
                                                 + 'if [ -e "$1" ] || [ -L "$1" ]; then exit 4; fi'
                function start(src, dst) {
                    renameProc.src = src; renameProc.dst = dst;
                    command = ["sh", "-c", script, "sh", src, dst];
                    running = true;
                }
                onExited: (code, status) => {
                    if (code === 0) {
                        renameSheet.open = false;
                        ov.app.itemRenamed(src, dst);
                        ov.app.rescanSoon();
                        return;
                    }
                    renameSheet.error = code === 3
                        ? I18n.tr("A file with that name already exists.")
                        : I18n.tr("The item could not be renamed.");
                    Qt.callLater(function () { nameIn.forceActiveFocus(); nameIn.selectAll(); });
                }
            }
            Rectangle {
                x: Math.round(16 * renameSheet.k); y: Math.round(2 * renameSheet.k)
                width: renameSheet.width - 2 * x; height: Math.round(36 * renameSheet.k)
                radius: Math.round(11 * renameSheet.k)
                color: ov.app.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                TextInput {
                    id: nameIn
                    anchors.fill: parent; anchors.leftMargin: Math.round(12 * renameSheet.k); anchors.rightMargin: Math.round(12 * renameSheet.k)
                    verticalAlignment: TextInput.AlignVCenter
                    color: ov.app.darkMode ? "white" : "#1d1d1f"
                    selectionColor: ov.app.accent
                    font.family: ov.app.fam; font.pixelSize: Math.max(10, Math.round(14 * renameSheet.k))
                    selectByMouse: true
                    clip: true
                    onAccepted: renameSheet.commit()
                    Keys.onEscapePressed: renameSheet.open = false
                }
            }
            Text {
                x: Math.round(16 * renameSheet.k); y: Math.round(42 * renameSheet.k)
                width: renameSheet.width - 2 * x
                visible: renameSheet.error !== ""
                textFormat: Text.PlainText
                text: renameSheet.error
                color: ov.app.darkMode ? "#FF453A" : ov.app.dangerLight
                elide: Text.ElideRight
                font.family: ov.app.fam; font.pixelSize: Math.max(9, Math.round(11 * renameSheet.k))
            }
        }

        // ───────── Add Folder to Desktop ─────────
        DesktopSheet {
            id: linkSheet
            z: 60
            property string error: ""
            title: I18n.tr("Add Folder to Desktop")
            backdrop: ctxGlassBackdrop
            dark: ov.app.darkMode
            fam: ov.app.fam
            k: ov.app.dock ? ov.app.dock.labelK : 1
            contentW: 420; contentH: 128
            onCloseRequested: open = false
            function begin() {
                error = "";
                pathIn.text = "";
                ov.host.placeSheet(linkSheet);
                ox = width / 2; oy = height / 2;
                open = true;
                Qt.callLater(function () { pathIn.forceActiveFocus(); });
            }
            function commit() {
                var t = pathIn.text.trim();
                if (t === "") { error = I18n.tr("Type or choose a folder."); return; }
                error = "";
                ov.app.linkFolder(t);
            }
            Connections {
                target: ov.app
                function onLinkFinished(code) {
                    if (!linkSheet.open) return;
                    if (code === 0) linkSheet.open = false;
                    else linkSheet.error = I18n.tr("That folder doesn't exist.");
                }
                function onPathPicked(p) { if (linkSheet.open) { pathIn.text = p; linkSheet.error = ""; } }
            }
            Text {
                x: Math.round(18 * linkSheet.k); y: Math.round(0 * linkSheet.k)
                textFormat: Text.PlainText
                text: I18n.tr("Shows the folder on your desktop as a link. The original stays where it is.")
                width: linkSheet.width - 2 * x
                wrapMode: Text.Wrap
                color: linkSheet.fg2
                font.family: ov.app.fam; font.pixelSize: Math.max(9, Math.round(12 * linkSheet.k))
            }
            Rectangle {
                id: pathBox
                x: Math.round(18 * linkSheet.k); y: Math.round(40 * linkSheet.k)
                width: linkSheet.width - 2 * x - chooseBtn.width - Math.round(8 * linkSheet.k)
                height: Math.round(36 * linkSheet.k)
                radius: Math.round(11 * linkSheet.k)
                color: ov.app.darkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.07)
                TextInput {
                    id: pathIn
                    anchors.fill: parent; anchors.leftMargin: Math.round(12 * linkSheet.k); anchors.rightMargin: Math.round(12 * linkSheet.k)
                    verticalAlignment: TextInput.AlignVCenter
                    color: ov.app.darkMode ? "white" : "#1d1d1f"
                    selectionColor: ov.app.accent
                    font.family: ov.app.fam; font.pixelSize: Math.max(10, Math.round(14 * linkSheet.k))
                    selectByMouse: true
                    clip: true
                    onAccepted: linkSheet.commit()
                    onTextChanged: linkSheet.error = ""
                    Keys.onEscapePressed: linkSheet.open = false
                    Text {
                        visible: pathIn.text === ""
                        anchors.verticalCenter: parent.verticalCenter
                        textFormat: Text.PlainText
                        text: "/home/" + (Quickshell.env("USER") || "user")
                        color: linkSheet.fg2
                        font: pathIn.font
                    }
                }
            }
            Rectangle {
                id: chooseBtn
                x: pathBox.x + pathBox.width + Math.round(8 * linkSheet.k); y: pathBox.y
                width: Math.round(84 * linkSheet.k); height: pathBox.height
                radius: Math.round(11 * linkSheet.k)
                color: chMa.pressed ? (ov.app.darkMode ? Qt.rgba(1, 1, 1, 0.26) : Qt.rgba(0, 0, 0, 0.16))
                                    : (ov.app.darkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(0, 0, 0, 0.09))
                Text {
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: I18n.tr("Choose…")
                    color: linkSheet.fg
                    font.family: ov.app.fam; font.pixelSize: Math.max(10, Math.round(13 * linkSheet.k))
                }
                MouseArea { id: chMa; anchors.fill: parent; onClicked: ov.app.pickFolder() }
            }
            Text {
                x: Math.round(18 * linkSheet.k); y: Math.round(88 * linkSheet.k)
                width: linkSheet.width - 2 * x - addBtn.width - Math.round(10 * linkSheet.k)
                textFormat: Text.PlainText
                text: linkSheet.error
                color: ov.app.darkMode ? "#FF6A5F" : ov.app.dangerLight
                font.family: ov.app.fam; font.pixelSize: Math.max(9, Math.round(12 * linkSheet.k))
                elide: Text.ElideRight
            }
            Rectangle {
                id: addBtn
                x: linkSheet.width - width - Math.round(18 * linkSheet.k); y: Math.round(84 * linkSheet.k)
                width: Math.round(84 * linkSheet.k); height: Math.round(34 * linkSheet.k)
                radius: Math.round(11 * linkSheet.k)
                color: addMa.pressed ? Qt.darker(ov.app.accent, 1.2) : ov.app.accent
                Text {
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: I18n.tr("Add")
                    color: "white"
                    font.family: ov.app.fam; font.weight: Font.DemiBold; font.pixelSize: Math.max(10, Math.round(13 * linkSheet.k))
                }
                MouseArea { id: addMa; anchors.fill: parent; onClicked: linkSheet.commit() }
            }
        }
    }
}
