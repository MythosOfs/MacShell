import QtQuick
import QtQuick.Effects
import Quickshell
import Quickshell.Io
import "shared/I18n.js" as I18n
import "shared/Units.js" as Units
import "shared/Fonts.js" as Fonts
import "shared/FileUrl.js" as FileUrl
import "TvMode.js" as TvMode
import "Spotlight.js" as Spotlight
import "shared"

Item {
    property var barCtx: null
    property var uiCtx: null
    property var panelPalCtx: null
    property var palCtx: null
    property var spotBackdropCtx: null
    property var spotWinCtx: null

                        id: spotRoot
                        readonly property Item spotItem: spot
                        function clearSearchInputs() { spInput.text = ""; appsInput.text = ""; clipInput.text = ""; emojiInput.text = ""; agentPanel.input.text = ""; }
                        function focusSearch() { spot.curInput.forceActiveFocus(); }
                        function setSearch(t) { spInput.text = t; spInput.cursorPosition = t.length; }
                        function takeAgentText() { var t = agentPanel.input.text.trim(); agentPanel.input.text = ""; return t; }
                        function scrollAgent(pages) { agentPanel.scrollPages(pages); }
                        function searchTextEmpty() { return spInput.text === ""; }
                        // scope chip picked (click or Ctrl+Left/Right): the active chip again clears the filter; a typed "file " prefix
                        // is dropped, since the chip now says what is searched
                        function setScope(id) {
                            var next = (uiCtx.spScopeEff === id && id !== "all") ? "all" : id;
                            if (/^(file|find|~)\s/i.test(spInput.text)) spInput.text = spInput.text.replace(/^(file|find|~)\s+/i, "");
                            uiCtx.spScope = next; uiCtx.spSel = 0;
                        }
                        // the pointer picks a row only once it really moved since Spotlight opened or the query changed: a pointer
                        // resting where the list pops up must not steal Return from the top hit
                        property bool pointerMoved: false
                        property real pointerX: NaN
                        property real pointerY: NaN
                        function resetPointer() { pointerMoved = false; pointerX = NaN; pointerY = NaN; }
                        function pointerPicks(p) {
                            if (!pointerMoved) {
                                if (isNaN(pointerX)) { pointerX = p.x; pointerY = p.y; return false; }
                                if (Math.abs(p.x - pointerX) + Math.abs(p.y - pointerY) < 4) return false;
                                pointerMoved = true;
                            }
                            return true;
                        }
                        function hoverSelect(p, idx) {
                            if (uiCtx.spActionOpen || !pointerPicks(p)) return;     // the open action panel belongs to the selected row
                            if (uiCtx.spSel !== idx) { uiCtx.spHover = true; uiCtx.spSel = idx; }
                        }
                        // secondary text: the foreground, slightly muted; fg2, fg3 and the accent stay below 4.5:1 over colourful frosted glass
                        readonly property color hintInk: barCtx.increaseContrast ? panelPalCtx.fg : Qt.rgba(panelPalCtx.fg.r, panelPalCtx.fg.g, panelPalCtx.fg.b, 0.8)
                        Connections {
                            target: uiCtx
                            function onPopChanged() { spotRoot.resetPointer(); }
                            function onSpQueryChanged() { spotRoot.resetPointer(); }
                            function onSpModeChanged() { spotRoot.resetPointer(); }
                            function onSpActionOpenChanged() { spotRoot.resetPointer(); }
                        }
                        Connections {       // a new query or scope selects its top hit: show it
                            target: uiCtx
                            function onSpQueryChanged() { resFlick.contentY = 0; }
                            function onSpScopeChanged() { resFlick.contentY = 0; }
                        }
                        // first open: uiCtx's onPopChanged ran before this tree existed, so the focus kick happens here
                        Component.onCompleted: if (uiCtx.pop === "spot") focusSearch()
                        // every open maps a new window. Focusing the field once more inside it also focuses the window's root item; Qt would
                        // do that only when it reports the window active, and drops the keys that arrive with the keyboard focus before.
                        Window.onWindowChanged: if (Window.window && uiCtx.pop === "spot") focusSearch()
                        Component.onDestruction: if (barCtx && barCtx.spotContent && typeof barCtx.spotContent.onPanelClosed === "function") barCtx.spotContent.onPanelClosed()

                        // a clipboard entry being dragged out of Spotlight
                        Item {
                            id: clipGhost
                            z: 50
                            property var en: null
                            property real px: 0
                            property real py: 0
                            property real zoom: 1
                            property real wob: 0
                            property real homeX: 0
                            property real homeY: 0
                            visible: en !== null
                            width: 220; height: en && en.kind === "image" ? 150 : 64
                            x: px - width / 2; y: py - height / 2
                            scale: zoom; rotation: wob
                            function start(e) { en = e; zoom = 1.06; opacity = 1; homeX = px; homeY = py; wiggleClip.restart(); }
                            function drop(out) {
                                wiggleClip.stop();
                                if (out) { clipLaunch.restart(); }
                                else { clipBack.restart(); }
                            }
                            Rectangle {
                                anchors.fill: parent; radius: 14
                                color: barCtx.panelDarkMode ? Qt.rgba(0.16, 0.16, 0.18, 0.92) : Qt.rgba(0.97, 0.97, 0.98, 0.95)
                                border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.18)
                            }
                            Image {
                                visible: clipGhost.en && clipGhost.en.kind === "image"
                                anchors.fill: parent; anchors.margins: 6
                                source: clipGhost.en && clipGhost.en.thumb ? FileUrl.fromPath(clipGhost.en.thumb) : ""
                                sourceSize: Qt.size(72, 72)          // same request as the clipboard row: pixmap cache hit
                                fillMode: Image.PreserveAspectCrop; asynchronous: true
                            }
                            Text {
                                visible: !(clipGhost.en && clipGhost.en.kind === "image")
                                anchors.fill: parent; anchors.margins: 12
                                textFormat: Text.PlainText
                                text: clipGhost.en ? clipGhost.en.text : ""
                                wrapMode: Text.Wrap; elide: Text.ElideRight; maximumLineCount: 2
                                color: barCtx.panelTextWhite ? "white" : "#1d1d1f"; font.family: barCtx.fontForWeight(Font.Normal, barCtx.fontFamily); font.pixelSize: 13
                            }
                            SequentialAnimation {
                                id: wiggleClip; loops: Animation.Infinite
                                NumberAnimation { target: clipGhost; property: "wob"; to: 3; duration: 90; easing.type: Easing.InOutSine }
                                NumberAnimation { target: clipGhost; property: "wob"; to: -3; duration: 180; easing.type: Easing.InOutSine }
                                NumberAnimation { target: clipGhost; property: "wob"; to: 0; duration: 90; easing.type: Easing.InOutSine }
                            }
                            SequentialAnimation {
                                id: clipLaunch
                                ParallelAnimation {
                                    NumberAnimation { target: clipGhost; property: "zoom"; to: 2.2; duration: 460; easing.type: Easing.OutQuint }
                                    NumberAnimation { target: clipGhost; property: "opacity"; to: 0; duration: 460; easing.type: Easing.OutCubic }
                                    NumberAnimation { target: clipGhost; property: "wob"; to: 0; duration: 200 }
                                }
                                ScriptAction { script: { var e = clipGhost.en; var bar = barCtx; clipGhost.en = null; uiCtx.pop = ""; if (e && bar) bar.clipOpen(e); } }
                            }
                            SequentialAnimation {
                                id: clipBack
                                ParallelAnimation {
                                    NumberAnimation { target: clipGhost; property: "px"; to: clipGhost.homeX; duration: 380; easing.type: Easing.OutQuint }
                                    NumberAnimation { target: clipGhost; property: "py"; to: clipGhost.homeY; duration: 380; easing.type: Easing.OutQuint }
                                    NumberAnimation { target: clipGhost; property: "wob"; to: 0; duration: 200 }
                                    NumberAnimation { target: clipGhost; property: "opacity"; to: 0; duration: 380; easing.type: Easing.InCubic }
                                }
                                ScriptAction { script: clipGhost.en = null }
                            }
                        }

                        // click outside Spotlight closes it
                        MouseArea {
                            anchors.fill: parent
                            acceptedButtons: Qt.AllButtons
                            onPressed: uiCtx.pop = ""
                        }

                        // Split-view Quick Look Preview Pane inside Spotlight (right half of resPanel when a file/screenshot/knowledge card is selected)
                        Item {
                            id: spPreviewPane
                            parent: resPanel
                            visible: resPanel.splitShown
                            x: Math.round((resPanel.width - 16) * 0.54) + 14
                            y: resPanel.listTop + 2
                            width: Math.max(0, resPanel.width - x - 10)
                            height: Math.max(0, resPanel.height - y - 10)
                            readonly property var item: resPanel.selectedItem
                            readonly property bool isCard: !!(item && item.card)
                            readonly property bool isLiveAi: !!(isCard && item.card.kind === "ai" && item.card.live === true && barCtx && barCtx.spotContent)
                            readonly property string cardBody: isLiveAi
                                ? (barCtx.spotContent.streamBodyText.length > 0 ? barCtx.spotContent.streamBodyText : String(item.card.body || ""))
                                : (isCard ? String(item.card.body || "") : "")
                            readonly property string imagePath: item && item.filePath ? String(item.filePath) : ""
                            readonly property bool wantsImage: !!(item && (item.preview || item.fileKind === "image"))
                            property string imageHeaderPath: ""
                            property bool imageHeaderDone: false
                            property bool imageHeaderOk: false
                            property bool nativePreviewAvailable: false
                            property int imageGen: 0
                            property var imageFallback: null
                            property string imageFallbackPath: ""
                            readonly property bool isImage: wantsImage && imageHeaderDone && imageHeaderPath === imagePath && imageHeaderOk
                            readonly property var previewData: (imageFallback && imageFallbackPath === imagePath) ? imageFallback : barCtx.spPreviewData
                            readonly property bool truncatedHintVisible: !!(previewData && previewData.truncated === true && previewData.text && previewData.text !== "" && !isImage)
                            readonly property string truncatedHintText: truncatedHintVisible
                                ? I18n.tr("Preview shortened \u2014 showing the first %1 characters").arg(previewData.text.length)
                                : ""
                            readonly property string previewScript: decodeURIComponent(String(Qt.resolvedUrl("assets/spotlight-search.py")).replace(/^file:\/\//, ""))
                            readonly property string nativePreviewPath: Quickshell.env("HOME") + "/.local/lib/macshell-ai/macshell-preview"

                            function probeImageHeader(p, needed) {
                                var clean = needed && p ? String(p) : "";
                                imageGen++;
                                imageHeaderPath = clean;
                                imageHeaderDone = false;
                                imageHeaderOk = false;
                                imageFallback = null;
                                imageFallbackPath = "";
                                spImageHeaderProc.pendingPath = ""; spImageHeaderProc.pendingGen = 0;
                                spImagePreviewProc.pendingPath = ""; spImagePreviewProc.pendingGen = 0;
                                if (clean !== "") startImageHeader(imageGen, clean);
                            }
                            function startImageHeader(gen, p) {
                                if (!p || gen !== imageGen) return;
                                if (spImageHeaderProc.running) {
                                    spImageHeaderProc.pendingPath = p;
                                    spImageHeaderProc.pendingGen = gen;
                                    return;
                                }
                                spImageHeaderProc.probePath = p;
                                spImageHeaderProc.probeGen = gen;
                                spImageHeaderProc.running = true;
                            }
                            function applyImageHeader(gen, hex) {
                                if (!gen || gen !== imageGen || imageHeaderDone) return;
                                imageHeaderDone = true;
                                imageHeaderOk = Spotlight.isPicture(hex);
                                if (!imageHeaderOk) startImagePreview(gen, imageHeaderPath);
                            }
                            function startImagePreview(gen, p) {
                                if (!p || gen !== imageGen) return;
                                if (spImagePreviewProc.running) {
                                    spImagePreviewProc.pendingPath = p;
                                    spImagePreviewProc.pendingGen = gen;
                                    return;
                                }
                                spImagePreviewProc.probePath = p;
                                spImagePreviewProc.probeGen = gen;
                                spImagePreviewProc.running = true;
                            }
                            function applyImagePreview(gen, text) {
                                if (!gen || gen !== imageGen) return;
                                try {
                                    var o = JSON.parse(text);
                                    if (o && typeof o === "object" && !Array.isArray(o)) {
                                        imageFallback = o;
                                        imageFallbackPath = imageHeaderPath;
                                    }
                                } catch (e) {}
                            }

                            Process {
                                id: spImageHeaderProc
                                property string probePath: ""
                                property int probeGen: 0
                                property string pendingPath: ""
                                property int pendingGen: 0
                                command: probePath !== "" ? ["od", "-An", "-tx1", "-N16", "--", probePath] : []
                                stdout: StdioCollector {
                                    onStreamFinished: spPreviewPane.applyImageHeader(spImageHeaderProc.probeGen, text)
                                }
                                onExited: (exitCode, exitStatus) => {
                                    var p = pendingPath, g = pendingGen;
                                    pendingPath = ""; pendingGen = 0;
                                    if (p !== "" && g === spPreviewPane.imageGen) {
                                        Qt.callLater(function() { spPreviewPane.startImageHeader(g, p); });
                                        return;
                                    }
                                    var endedGen = probeGen;
                                    Qt.callLater(function() {
                                        if (endedGen !== 0 && endedGen === spPreviewPane.imageGen && !spPreviewPane.imageHeaderDone)
                                            spPreviewPane.applyImageHeader(endedGen, "");
                                    });
                                }
                            }
                            Process {
                                id: spImagePreviewProc
                                property string probePath: ""
                                property int probeGen: 0
                                property string pendingPath: ""
                                property int pendingGen: 0
                                command: probePath !== "" ? (spPreviewPane.nativePreviewAvailable ? [spPreviewPane.nativePreviewPath, "preview", probePath]
                                                                                                : ["python3", "-S", "-B", spPreviewPane.previewScript, "preview", probePath]) : []
                                stdout: StdioCollector {
                                    onStreamFinished: spPreviewPane.applyImagePreview(spImagePreviewProc.probeGen, text)
                                }
                                onExited: (exitCode, exitStatus) => {
                                    var p = pendingPath, g = pendingGen;
                                    pendingPath = ""; pendingGen = 0;
                                    if (p !== "" && g === spPreviewPane.imageGen)
                                        Qt.callLater(function() { spPreviewPane.startImagePreview(g, p); });
                                }
                            }
                            FileView {
                                id: spNativePreviewProbe
                                path: Quickshell.env("HOME") + "/.local/lib/macshell-ai/macshell-preview"
                                printErrors: false
                                onLoaded: spPreviewPane.nativePreviewAvailable = true
                                onLoadFailed: spPreviewPane.nativePreviewAvailable = false
                            }

                            Rectangle { x: -6; y: 4; width: 1; height: parent.height - 8; color: panelPalCtx.sep }

                            // Knowledge Card preview (Currency / Dictionary / Weather / Stock / live Shell AI)
                            Flickable {
                                visible: spPreviewPane.isCard
                                anchors.fill: parent; anchors.margins: 8
                                contentHeight: cardCol.height
                                clip: true                                  // long answers scroll inside the pane
                                boundsBehavior: Flickable.StopAtBounds
                                readonly property string cardTitle: spPreviewPane.isCard ? String(spPreviewPane.item.card.title || "") : ""
                                onCardTitleChanged: contentY = 0            // another card starts at its top; a streaming answer keeps its place
                            Column {
                                id: cardCol
                                width: parent.width
                                spacing: 6
                                Text {
                                    width: parent.width; wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    text: spPreviewPane.isCard ? String(spPreviewPane.item.card.title || "") : ""
                                    color: panelPalCtx.fg
                                    font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 18; font.weight: Font.DemiBold
                                }
                                Text {
                                    width: parent.width; wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    text: spPreviewPane.isCard ? String(spPreviewPane.item.card.subtitle || "") : ""
                                    color: spotRoot.hintInk
                                    font.family: Fonts.forWeight(Font.DemiBold, panelPalCtx.fam); font.pixelSize: 12
                                }
                                Rectangle { width: parent.width; height: 1; color: panelPalCtx.sep }
                                Text {
                                    width: parent.width; wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    text: spPreviewPane.cardBody
                                    color: spotRoot.hintInk
                                    font.family: Fonts.forWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                }
                            }
                            }

                            // File / Image / Screenshot / Text / PDF Quick Look preview
                            Column {
                                visible: !spPreviewPane.isCard && spPreviewPane.item !== null
                                anchors.fill: parent; anchors.margins: 6
                                spacing: 6
                                Image {
                                    visible: spPreviewPane.isImage
                                    width: parent.width
                                    height: Math.max(90, parent.height - 68)
                                    source: spPreviewPane.isImage ? FileUrl.fromPath(spPreviewPane.item.preview || spPreviewPane.item.filePath) : ""
                                    sourceSize: Qt.size(512, 512)
                                    fillMode: Image.PreserveAspectFit
                                    asynchronous: true; smooth: true
                                }
                                Rectangle {
                                    visible: !spPreviewPane.isImage && spPreviewPane.previewData && spPreviewPane.previewData.text && spPreviewPane.previewData.text !== ""
                                    width: parent.width
                                    height: Math.max(90, parent.height - 68)
                                    radius: 8
                                    color: barCtx.panelDarkMode ? Qt.rgba(0, 0, 0, 0.28) : Qt.rgba(0, 0, 0, 0.05)
                                    clip: true
                                    Text {
                                        anchors.fill: parent; anchors.margins: 8
                                        textFormat: Text.PlainText
                                        text: (spPreviewPane.previewData && spPreviewPane.previewData.text) ? spPreviewPane.previewData.text : ""
                                        color: panelPalCtx.fg
                                        font.family: "monospace"; font.pixelSize: 10
                                        wrapMode: Text.WrapAtWordBoundaryOrAnywhere; elide: Text.ElideRight
                                    }
                                    Rectangle {
                                        visible: spPreviewPane.truncatedHintVisible
                                        z: 2
                                        anchors.right: parent.right; anchors.bottom: parent.bottom; anchors.margins: 6
                                        height: 18; radius: 5; width: spTruncatedLabel.implicitWidth + 10
                                        color: barCtx.panelDarkMode ? Qt.rgba(0, 0, 0, 0.72) : Qt.rgba(1, 1, 1, 0.9)
                                        Text {
                                            id: spTruncatedLabel
                                            anchors.centerIn: parent
                                            textFormat: Text.PlainText
                                            text: spPreviewPane.truncatedHintText
                                            color: panelPalCtx.fg
                                            font.family: Fonts.forWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 9
                                        }
                                    }
                                }
                                Text {
                                    width: parent.width; elide: Text.ElideMiddle
                                    textFormat: Text.PlainText
                                    text: spPreviewPane.item ? String(spPreviewPane.item.title || "") : ""
                                    color: panelPalCtx.fg
                                    font.family: Fonts.forWeight(Font.DemiBold, barCtx.boldFontFamily); font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Text {
                                    width: parent.width; elide: Text.ElideMiddle
                                    textFormat: Text.PlainText
                                    text: {
                                        if (!spPreviewPane.item) return "";
                                        var sz = spPreviewPane.item.sizeBytes ? Units.size(spPreviewPane.item.sizeBytes, Qt.locale().decimalPoint) : (spPreviewPane.previewData && spPreviewPane.previewData.size ? Units.size(spPreviewPane.previewData.size, Qt.locale().decimalPoint) : "");
                                        return (sz ? sz + " \u00b7 " : "") + (spPreviewPane.item.filePath || "");
                                    }
                                    color: spotRoot.hintInk
                                    font.family: Fonts.forWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 10
                                }
                                Row {
                                    spacing: 6
                                    visible: !!(spPreviewPane.item && spPreviewPane.item.filePath)
                                    Rectangle {
                                        height: 22; radius: 6; width: qlOpenT.implicitWidth + 14
                                        color: qlOpenMa.containsMouse ? barCtx.accent : panelPalCtx.btnOff
                                        Text { id: qlOpenT; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Open"); color: qlOpenMa.containsMouse ? "white" : panelPalCtx.fg; font.pixelSize: 11 }
                                        MouseArea { id: qlOpenMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { var bar = barCtx; var p = spPreviewPane.item.filePath; uiCtx.pop = ""; if (bar) bar.openPath(p); } }
                                    }
                                    Rectangle {
                                        height: 22; radius: 6; width: qlCopyT.implicitWidth + 14
                                        color: qlCopyMa.containsMouse ? barCtx.accent : panelPalCtx.btnOff
                                        Text { id: qlCopyT; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Copy Path"); color: qlCopyMa.containsMouse ? "white" : panelPalCtx.fg; font.pixelSize: 11 }
                                        MouseArea { id: qlCopyMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { Quickshell.execDetached(["wl-copy", "--", spPreviewPane.item.filePath]); uiCtx.pop = ""; } }
                                    }
                                    Rectangle {
                                        height: 22; radius: 6; width: qlFullT.implicitWidth + 14
                                        color: qlFullMa.containsMouse ? barCtx.accent : panelPalCtx.btnOff
                                        Text { id: qlFullT; anchors.centerIn: parent; textFormat: Text.PlainText; text: I18n.tr("Quick Look"); color: qlFullMa.containsMouse ? "white" : panelPalCtx.fg; font.pixelSize: 11 }
                                        MouseArea { id: qlFullMa; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: { var bar = barCtx; var p = spPreviewPane.item.filePath; uiCtx.pop = ""; if (bar && bar.hub && bar.hub.quickLook) bar.hub.quickLook.openPath(p); } }
                                    }
                                }
                            }
                        }

                        // Hover preview of a screenshot result, as in Blink: resting the pointer on a row for 350 ms shows the image
                        // larger beside the results, on the side with more room. After a keystroke it stays hidden until the pointer
                        // really moves, so rows rebuilt under a resting pointer do not pop it up while typing.
                        Item {
                            id: shotPeek
                            z: 40
                            property Item owner: null
                            property string want: ""
                            property string src: ""
                            property bool parking: false             // next pointer event only records where the pointer rests
                            property point parked: Qt.point(0, 0)
                            property bool hasParked: false
                            property rect anchorR: Qt.rect(0, 0, 0, 0)
                            property int probeGen: 0
                            readonly property int edge: 16
                            function probePathFor(url) {
                                if (!url) return "";
                                if (url.charAt(0) === "/") return url;
                                if (url.indexOf("file://") !== 0) return "";
                                var p = url.slice(7).replace(/[?#].*$/, "");
                                try { return decodeURIComponent(p); } catch (e) { return ""; }
                            }
                            function requestPeek(url) {
                                probeGen++;
                                peekHeaderProc.pendingPath = ""; peekHeaderProc.pendingGen = 0;
                                var p = probePathFor(url);
                                if (p !== "") startPeekProbe(probeGen, p);
                            }
                            function startPeekProbe(gen, url) {
                                if (!url || gen !== probeGen) return;
                                if (peekHeaderProc.running) {
                                    peekHeaderProc.pendingPath = url;
                                    peekHeaderProc.pendingGen = gen;
                                    return;
                                }
                                peekHeaderProc.probePath = url;
                                peekHeaderProc.probeGen = gen;
                                peekHeaderProc.running = true;
                            }
                            function applyPeekHeader(gen, hex) {
                                if (!gen || gen !== probeGen || src !== "" || want === "") return;
                                if (Spotlight.isPicture(hex)) src = want;
                                else dismiss();
                            }
                            Process {
                                id: peekHeaderProc
                                property string probePath: ""
                                property int probeGen: 0
                                property string pendingPath: ""
                                property int pendingGen: 0
                                command: probePath !== "" ? ["od", "-An", "-tx1", "-N16", "--", probePath] : []
                                stdout: StdioCollector {
                                    onStreamFinished: shotPeek.applyPeekHeader(peekHeaderProc.probeGen, text)
                                }
                                onExited: (exitCode, exitStatus) => {
                                    var p = pendingPath, g = pendingGen;
                                    pendingPath = ""; pendingGen = 0;
                                    if (p !== "" && g === shotPeek.probeGen) {
                                        Qt.callLater(function() { shotPeek.startPeekProbe(g, p); });
                                        return;
                                    }
                                    var endedGen = probeGen;
                                    Qt.callLater(function() {
                                        if (endedGen !== 0 && endedGen === shotPeek.probeGen && shotPeek.want !== "")
                                            shotPeek.applyPeekHeader(endedGen, "");
                                    });
                                }
                            }
                            function hover(row, p) {
                                if (parking) { parking = false; hasParked = true; parked = p; return; }
                                if (hasParked) {
                                    if (Math.hypot(p.x - parked.x, p.y - parked.y) < 5) return;
                                    hasParked = false;
                                }
                                var url = row.modelData && row.modelData.preview ? String(row.modelData.preview) : "";
                                if (url === "") { dismiss(); return; }
                                if (owner === row && want === url) return;
                                dismiss();
                                owner = row; want = url;
                                peekDelay.restart();
                            }
                            function leave(row) { if (owner === row) dismiss(); }
                            function park() { parking = true; hasParked = false; dismiss(); }
                            function dismiss() {
                                peekDelay.stop(); owner = null; want = ""; src = "";
                                probeGen++;
                                peekHeaderProc.pendingPath = ""; peekHeaderProc.pendingGen = 0;
                            }
                            onOwnerChanged: if (!owner && src !== "") dismiss()      // its row was rebuilt or removed
                            Timer {
                                id: peekDelay
                                interval: 350
                                onTriggered: {
                                    var o = shotPeek.owner;
                                    if (!o) return;
                                    var r = o.mapToItem(spotRoot, 0, 0, o.width, o.height);
                                    var pr = resPanel.mapToItem(spotRoot, 0, 0, resPanel.width, resPanel.height);
                                    shotPeek.anchorR = Qt.rect(pr.x, r.y, pr.width, r.height);
                                    shotPeek.requestPeek(shotPeek.want);
                                }
                            }
                            Connections {
                                target: uiCtx
                                function onSpQueryChanged() { shotPeek.park(); }
                                function onPopChanged() { shotPeek.dismiss(); }
                                function onSpModeChanged() { shotPeek.dismiss(); }
                            }
                            readonly property real sideR: spotRoot.width - edge - (anchorR.x + anchorR.width + 12)
                            readonly property real sideL: anchorR.x - 12 - edge
                            readonly property bool onRight: sideR + 40 >= sideL      // right unless the left has clearly more room
                            readonly property real maxW: Math.min(960, Math.max(sideL, sideR))
                            readonly property real maxH: Math.min(720, spotRoot.height - 2 * edge)
                            readonly property real k: peekImg.implicitWidth > 0 && peekImg.implicitHeight > 0
                                ? Math.min((maxW - 16) / peekImg.implicitWidth, (maxH - 16) / peekImg.implicitHeight, 1) : 0
                            width: Math.round(peekImg.implicitWidth * k + 16)
                            height: Math.round(peekImg.implicitHeight * k + 16)
                            x: onRight ? anchorR.x + anchorR.width + 12 : anchorR.x - width - 12
                            y: Math.max(edge, Math.min(spotRoot.height - edge - height, anchorR.y + anchorR.height / 2 - height / 2))
                            readonly property bool shown: src !== "" && peekImg.status === Image.Ready && maxW > 40 && maxH > 40
                            opacity: 0
                            visible: opacity > 0
                            // fades in, disappears at once (as Blink's panel does)
                            onShownChanged: { if (shown) peekFade.restart(); else { peekFade.stop(); opacity = 0; } }
                            NumberAnimation { id: peekFade; target: shotPeek; property: "opacity"; from: 0; to: 1; duration: barCtx.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic }
                            Rectangle {
                                anchors.fill: parent; radius: 14
                                color: barCtx.panelDarkMode ? Qt.rgba(0.16, 0.16, 0.18, 0.94) : Qt.rgba(0.97, 0.97, 0.98, 0.96)
                                border.width: 1; border.color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
                            }
                            Image {
                                id: peekImg
                                anchors.fill: parent; anchors.margins: 8
                                source: shotPeek.src !== "" ? FileUrl.fromPath(shotPeek.src) : ""
                                sourceSize: Qt.size(Math.max(1, Math.ceil(960 * Math.max(1, Screen.devicePixelRatio))),
                                                    Math.max(1, Math.ceil(720 * Math.max(1, Screen.devicePixelRatio))))
                                fillMode: Image.PreserveAspectFit
                                asynchronous: true; cache: false; smooth: true; mipmap: true
                            }
                        }

                        // Backdrop capture + blur for Spotlight's glass. Deliberately NOT inside `spot`: as children they inherited
                        // spot's opacity while it faded, so the glass refracted a half-transparent backdrop and turned into a milky
                        // blob mid-fade (the fade looked broken). Out here they always produce the real backdrop.
                        // (the conversation grows inside one capture of its final size, so no frame of that reallocates the texture)
                        readonly property bool agentUp: uiCtx.spMode === "ask" || agentPanel.visible
                        readonly property rect spCapLocal: agentUp
                            ? Qt.rect(Math.round((width - agentPanel.fullW) / 2) - 128, Math.round(height * 0.4 - agentPanel.fullH / 2) - 128, agentPanel.fullW + 256, agentPanel.fullH + 256)
                            : Qt.rect(spot.x - 128, spot.y - 128, spot.width + 256, 684)
                        readonly property real spCapS: spot.uiS
                        readonly property rect spCapScreen: {
                            var cx = spot.x + spot.width / 2, cy = spot.y + spot.height / 2, k = spCapS, l = spCapLocal;
                            return Qt.rect(cx + (l.x - cx) * k, cy + (l.y - cy) * k, l.width * k, l.height * k);
                        }
                        // a Gaussian blur of 8 px or more doesn't need full resolution: blurring at half size is visually identical
                        // and costs a quarter of the GPU work and VRAM (same rule as the bar/dock backdrops and the widgets)
                        readonly property real ds: spg.blur * spg.blurMul >= 8 ? 0.5 : 1.0
                        ShaderEffectSource {
                            id: spSrc
                            sourceItem: spotBackdropCtx.item     // wallpaper + live windows, captured inside this layer
                            hideSource: true
                            live: spotWinCtx.openish
                            textureSize: Qt.size(Math.max(1, Math.round(sourceRect.width * spotRoot.ds)), Math.max(1, Math.round(sourceRect.height * spotRoot.ds)))
                            visible: false
                            // The Spotlight is drawn scaled by the UI scale around its centre, but the glass shaders map pixels in its UNSCALED
                            // coordinates (spg.srcRect = spCapLocal). So the capture (spCapScreen) is where that same region really is on screen.
                            sourceRect: spotRoot.spCapScreen
                        }
                        MultiEffect {
                            id: spBlurFx
                            source: spSrc
                            width: spSrc.sourceRect.width * spotRoot.ds; height: spSrc.sourceRect.height * spotRoot.ds
                            blurEnabled: true
                            blurMax: 64                              // same single-pass blur the Control Center / popovers use
                            blur: Math.min(1.0, (spg.blur * spg.blurMul) * spotRoot.ds * 1.4 / 64.0)
                            autoPaddingEnabled: false
                            visible: false
                        }
                        ShaderEffectSource {
                            id: spBlur
                            sourceItem: spBlurFx
                            live: spotWinCtx.openish
                            mipmap: true                    // liquidglass.frag samples this with textureLod(): it needs mip levels (see its header)
                            visible: false
                        }
                        GlassCtx {
                            id: spg
                            src: spBlur
                            srcRect: spotRoot.spCapLocal
                            frame: spotRoot
                            liquid: barCtx.liquidActive
                            shaderUrl: barCtx.glassShaderUrl
                            dark: barCtx.panelDarkMode
                            intensity: barCtx.glassIntensity
                            veil: barCtx.panelDarkMode ? 0.6 : 0
                            tint: barCtx.rtTint(barCtx.panelDarkMode, barCtx.glassOpacity)
                            strength: barCtx.glassLiquid * 0.6         // gentler refraction: a flatter, less 3D pane
                            rim: barCtx.glassRim * 0.35                // softer rim
                            rimTint: 1
                            ringW: 0.35
                            whiteEdge: false
                            grain: barCtx.glassGrain
                            blur: 15                                // Spotlight has its own blur: it ignores the global blur slider
                            blurMul: 7.0                   // strong smooth blur (two stacked Gaussian passes); lower to see more refraction, raise to frost more
                            debug: barCtx.glassDebug
                            onFailed: barCtx.glassState = "failed"
                        }

                        // ═════════ Spotlight (Liquid Glass) ═════════
                        Item {
                            id: spot
                            z: 10
                            width: uiCtx.spMode === "ask" ? agentPanel.width : 640
                            readonly property var curPanel: uiCtx.spMode === "ask" ? agentPanel : uiCtx.spMode === "apps" ? appsPanel : (uiCtx.spMode === "clip" ? clipPanel : emojiPanel)
                            readonly property var curInput: uiCtx.spMode === "ask" ? agentPanel.input : uiCtx.spMode === "apps" ? appsInput : (uiCtx.spMode === "clip" ? clipInput : (uiCtx.spMode === "emoji" ? emojiInput : spInput))
                            height: uiCtx.spFull ? curPanel.height : (resPanel.visible ? resPanel.y + resPanel.height : (spotFooter.visible ? spotFooter.height + 10 : spRow.height))
                            x: Math.round((spotRoot.width - width) / 2)
                            // the search pill sits a little above the vertical centre of the screen (0.4 of the height; 0.5 = dead centre); the Applications panel centres itself instead
                            y: Math.round(spotRoot.height * 0.4 - (uiCtx.spFull ? curPanel.height / 2 : pillH / 2))
                            // a click on the glass between the controls is not a click outside
                            MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }
                            readonly property int pillH: 52             // macOS 27: a near-capsule search pill (radius = h / 2)
                            Behavior on y { enabled: spot.vis > 0.99 && !spotRoot.agentUp; NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
                            // opens with a springy pop; dismiss: quick fade + shrink
                            property real vis: 0
                            // true from the start of the opening animation to the end of the closing one. `vis` cannot tell: when the state is
                            // left it jumps to 0 for a moment before the closing animation starts, which would unmap and remap the window.
                            property bool shown: false
                            // fully closed (fade finished, not reopening): reset to the home layout and stop search clients
                            onVisChanged: if (vis <= 0.001 && uiCtx.pop !== "spot") {
                                uiCtx.spResetClosed();
                                if (barCtx && barCtx.spotContent && typeof barCtx.spotContent.onPanelClosed === "function")
                                    barCtx.spotContent.onPanelClosed();
                            }
                            opacity: vis
                            visible: vis > 0.001
                            // Settings → Menu Bar → UI scale, bounded by the viewport so at TV scale the pill/results
                            // (top-origin) and full panels (centre-origin) never cross the screen edges.
                            readonly property real fitScale: {
                                var base = barCtx.barPopupScale;
                                var W = spotRoot.width, H = spotRoot.height;
                                if (!(W > 0 && H > 0)) return base;
                                return uiCtx.spFull ? TvMode.fitCenteredScale(base, width, height, H * 0.4, W, H)
                                                    : TvMode.fitPopupScale(base, width, height, y, W, H);
                            }
                            readonly property real uiS: fitScale
                            scale: uiS * (uiCtx.spCalm ? 0.98 : 0.97)
                            // search view scales from the top: with a UI scale != 1 a centre origin would push the pill up and
                            // down as the results panel under it grows and shrinks
                            transformOrigin: uiCtx.spFull ? Item.Center : Item.Top
                            states: State {
                                name: "open"
                                when: uiCtx.pop === "spot"
                                PropertyChanges { spot.vis: 1; spot.scale: spot.uiS }
                            }
                            transitions: [
                                Transition {
                                    from: ""; to: "open"
                                    ParallelAnimation {
                                        ScriptAction { script: spot.shown = true }
                                        // opening: 220 ms OutCubic, opacity 0 -> 1 and scale 0.97 -> 1 (no bounce: the surface is revealed, it doesn't fly in)
                                        NumberAnimation { property: "vis"; duration: barCtx.reduceMotion ? 0 : 220; easing.type: Easing.OutCubic }
                                        NumberAnimation { property: "scale"; duration: barCtx.reduceMotion ? 0 : 220; easing.type: Easing.OutCubic }
                                    }
                                },
                                Transition {
                                    from: "open"; to: ""
                                    SequentialAnimation {
                                        ParallelAnimation {
                                            // closing: faster than opening (160 ms InCubic), opacity 1 -> 0 and scale 1 -> 0.98
                                            NumberAnimation { property: "vis"; duration: barCtx.reduceMotion ? 0 : 160; easing.type: Easing.InCubic }
                                            NumberAnimation { property: "scale"; to: spot.uiS * 0.98; duration: barCtx.reduceMotion ? 0 : 160; easing.type: Easing.InCubic }
                                        }
                                        ScriptAction { script: spot.shown = false }
                                    }
                                }
                            ]

                            // the pill is smoked glass (also in light mode), translucent like the results card under it: just enough
                            // smoke for crisp white text, following the glass opacity the user chose within a light band
                            readonly property real smokeLow: Math.max(0.38, Math.min(0.62, spg.tint * (barCtx.panelDarkMode ? 1 : 0.55)))

                            // ── search pill (full width, centred; the modes are reached by hot words, see barCtx.spHotWord) ──
                            Item {
                                id: spRow
                                z: 2                                    // above the results card that wraps it
                                width: spot.width; height: spot.pillH
                                opacity: !uiCtx.spFull ? 1 : 0
                                visible: opacity > 0
                                Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }

                                Item {
                                    id: spPill
                                    anchors.fill: parent
                                    // the selected result (the top hit until arrows move): Return opens it, Tab / Right takes its name
                                    readonly property var hit: {
                                        var it = resPanel.selectedItem;
                                        return (it && !it.hint && !it.ask && it.title) ? it : null;
                                    }
                                    // search pill uses the same glass parameters as the results panel; the smoke gradient keeps white text crisp in both themes
                                    GGlass { anchors.fill: parent; gx: spg; cornerR: height / 2; thickness: 30; strengthMul: 1.0; shadowAmt: 0.14 }
                                    Rectangle {                                     // smoke: a little denser on top, translucent towards the bottom
                                        anchors.fill: parent; radius: height / 2
                                        gradient: Gradient {
                                            GradientStop { position: 0.0; color: barCtx.panelDarkMode ? Qt.rgba(0, 0, 0, spot.smokeLow + 0.12) : Qt.rgba(1, 1, 1, 0.62) }
                                            GradientStop { position: 0.45; color: barCtx.panelDarkMode ? Qt.rgba(0, 0, 0, spot.smokeLow + 0.06) : Qt.rgba(1, 1, 1, 0.54) }
                                            GradientStop { position: 1.0; color: barCtx.panelDarkMode ? Qt.rgba(0, 0, 0, spot.smokeLow) : Qt.rgba(1, 1, 1, 0.46) }
                                        }
                                    }
                                    Item {                                          // light rim along the upper edge only
                                        width: parent.width; height: parent.height / 2
                                        clip: true
                                        Rectangle { width: spPill.width; height: spPill.height; radius: height / 2; color: "transparent"; border.width: 1; border.color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.16) : Qt.rgba(1, 1, 1, 0.7) }
                                    }
                                    MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: height / 2; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }
                                    Glyph {
                                        x: 19; anchors.verticalCenter: parent.verticalCenter
                                        width: 18; height: 18
                                        kind: "search"; color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.78) : "#1D1D1F"
                                    }
                                    // Files / Actions hot-word mode: a small tag in front of the field (Backspace on an empty field or Esc leaves it)
                                    Rectangle {
                                        id: spTag
                                        readonly property bool files: uiCtx.spMode === "files"
                                        visible: files || uiCtx.spMode === "actions"
                                        x: 44; anchors.verticalCenter: parent.verticalCenter
                                        width: tagRow.implicitWidth + 18; height: 28; radius: 14
                                        color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.08)
                                        Row {
                                            id: tagRow
                                            anchors.centerIn: parent
                                            spacing: 6
                                            Glyph { anchors.verticalCenter: parent.verticalCenter; width: 14; height: 14; kind: spTag.files ? "folder" : "layers"; color: barCtx.panelDarkMode ? "white" : "#1D1D1F" }
                                            Text {
                                                anchors.verticalCenter: parent.verticalCenter
                                                textFormat: Text.PlainText
                                                text: I18n.tr(spTag.files ? "Files" : "Actions")
                                                color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.85) : "#1D1D1F"
                                                font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam); font.pixelSize: 14
                                            }
                                        }
                                    }
                                    // placeholder: blur-morphs between "Search or Ask" and "Search" (in a hot-word mode)
                                    MorphText {
                                        x: spInput.x + 3
                                        width: spInput.width
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: spInput.text === ""
                                        animateWidth: false
                                        duration: 460
                                        blurMax: 48
                                        text: I18n.tr(spTag.visible ? "Search" : "Search, or just type a sentence")
                                        color: spotRoot.hintInk
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 17
                                        elide: Text.ElideRight
                                    }
                                    TextInput {
                                        id: spInput
                                        x: spTag.visible ? spTag.x + spTag.width + 8 : 46
                                        width: parent.width - x - 84          // constant width while typing (right: hit icon + clear)
                                        anchors.verticalCenter: parent.verticalCenter
                                        clip: true
                                        color: barCtx.panelDarkMode ? "white" : "#1D1D1F"
                                        selectionColor: barCtx.accent
                                        selectedTextColor: "white"
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 17
                                        horizontalAlignment: /[\u0590-\u08ff]/.test(text) ? Text.AlignRight : Text.AlignLeft
                                        onTextChanged: {
                                            // a hot word ("apps ", "clip ", …) switches the mode; what follows it becomes the filter there
                                            var hw = uiCtx.spMode === "home" ? barCtx.spHotWord(text) : null;
                                            if (hw) {
                                                uiCtx.spSetMode(hw.mode);
                                                spot.curInput.text = hw.rest;
                                                return;
                                            }
                                            // keys typed while an Apps / Clipboard / Emoji panel takes over (before its field has focus) move along
                                            if (uiCtx.spFull && text !== "") { var mv = text; text = ""; spot.curInput.insert(spot.curInput.length, mv); return; }
                                            if (!uiCtx.spFull) { uiCtx.spQuery = text; uiCtx.spSel = 0; uiCtx.armed = ""; if (/^(file|find)\s+/i.test(text)) { var fq0 = text.replace(/^(file|find)\s+/i, "").trim(); if (fq0 === "") barCtx.loadRecents(); else barCtx.updateFileSearch(fq0); } } }
                                        Keys.onPressed: event => {
                                            // Tab, or Right with the caret at the end, takes the inline completion's name into the field
                                            var plain = !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.ShiftModifier | Qt.MetaModifier));
                                            if (plain && spComp.shown && (event.key === Qt.Key_Tab || (event.key === Qt.Key_Right && cursorPosition === text.length && selectedText === ""))) {
                                                text = spPill.hit.title; cursorPosition = text.length;
                                                event.accepted = true;
                                                return;
                                            }
                                            uiCtx.spKey(event);
                                        }
                                    }
                                    // inline completion: "— <name of the selected hit>" on a soft chip right behind the typed text
                                    Rectangle {
                                        id: spComp
                                        readonly property real room: spInput.x + spInput.width - x
                                        readonly property bool shown: spPill.hit !== null && !uiCtx.spFull && spInput.text.trim() !== ""
                                            && spInput.text.trim().toLowerCase() !== String(spPill.hit.title).toLowerCase()      // accepted: nothing left to complete
                                            && spInput.horizontalAlignment === Text.AlignLeft && room >= 56
                                        x: spInput.x + Math.ceil(spInput.contentWidth) + 4
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: Math.min(compText.implicitWidth + 12, room)
                                        height: compText.implicitHeight + 4
                                        radius: 8
                                        color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06)
                                        visible: shown
                                        Text {
                                            id: compText
                                            x: 6; anchors.verticalCenter: parent.verticalCenter
                                            width: parent.width - 12
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: spPill.hit ? "\u2014 " + spPill.hit.title : ""
                                            color: spotRoot.hintInk
                                            font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 17
                                        }
                                    }
                                    // the selected hit's icon at the right end of the pill
                                    Item {
                                        id: spHitIcon
                                        anchors.right: parent.right; anchors.rightMargin: 16
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 30; height: 30
                                        readonly property string ico: (spPill.hit && spPill.hit.icon) ? String(spPill.hit.icon) : ""
                                        opacity: spPill.hit !== null && !uiCtx.spFull ? 1 : 0
                                        visible: opacity > 0
                                        Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 140; easing.type: Easing.OutCubic } }
                                        Image {
                                            visible: spHitIcon.ico !== ""
                                            anchors.fill: parent
                                            source: spHitIcon.ico
                                            sourceSize: Qt.size(64, 64)
                                            fillMode: Image.PreserveAspectFit
                                            asynchronous: true
                                            smooth: true
                                        }
                                        Rectangle {                                 // glyph results (settings, actions, files) get a small glass tile
                                            visible: spHitIcon.ico === ""
                                            anchors.fill: parent; radius: 8
                                            color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(0, 0, 0, 0.07)
                                            Glyph { anchors.centerIn: parent; width: 18; height: 18; kind: (spPill.hit && spPill.hit.glyph) ? spPill.hit.glyph : ""; color: barCtx.panelDarkMode ? "white" : "#1D1D1F" }
                                        }
                                    }
                                    // clear button: appears once there is a query; keeps focus in the field
                                    Item {
                                        id: spClear
                                        anchors.right: parent.right; anchors.rightMargin: spHitIcon.visible ? 16 + 30 + 10 : 14
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 22; height: 22
                                        opacity: spInput.text !== "" && !uiCtx.spFull ? 1 : 0
                                        visible: opacity > 0
                                        scale: 0.8 + 0.2 * opacity
                                        Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 140; easing.type: Easing.OutCubic } }
                                        Rectangle {
                                            anchors.fill: parent; radius: 11
                                            color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, clearMa.containsMouse ? 0.24 : 0.14) : Qt.rgba(0, 0, 0, clearMa.containsMouse ? 0.14 : 0.08)
                                            Behavior on color { ColorAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }
                                        }
                                        Glyph { anchors.centerIn: parent; width: 14; height: 14; kind: "close"; color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.62) : Qt.rgba(29 / 255, 29 / 255, 31 / 255, 0.62) }
                                        MouseArea {
                                            id: clearMa
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            onClicked: { spInput.text = ""; spInput.forceActiveFocus(); }
                                        }
                                    }
                                }
                            }

                            // ── results under the pill ──
                            Item {
                                id: resPanel
                                // macOS 27: its own panel, set apart 20 px under the pill (own glass, radius and border), with a row of
                                // scope chips on top in the home search. The pill never moves.
                                readonly property int pad: 8
                                readonly property bool chips: uiCtx.spMode === "home"
                                readonly property int listTop: chips ? 10 + 28 + 6 : pad
                                x: 0; y: spRow.height + 20
                                width: spot.width
                                readonly property var items: uiCtx.spFull ? [] : uiCtx.spResults      // clipboard / emoji / apps have their own panels
                                readonly property var selectedItem: (items.length > 0 && selIdx >= 0 && selIdx < items.length) ? items[selIdx] : null
                                // the selected row's own preview: an image, a card or data already read for this path (a plain row used to reserve the split for a still-loading preview)
                                readonly property bool previewReady: !!(selectedItem && (selectedItem.preview || selectedItem.card
                                    || (selectedItem.filePath && barCtx.spPreviewData && barCtx.spPreviewPath === String(selectedItem.filePath))))
                                readonly property bool showSplitPreview: !uiCtx.spFull && selectedItem !== null && (!!selectedItem.filePath || !!selectedItem.card || !!selectedItem.preview)
                                // while the file preview is still read, the side pane would only show an empty box: list rows stay narrow until it lands
                                readonly property bool splitShown: showSplitPreview && previewReady
                                onSelectedItemChanged: {
                                    var sel = selectedItem;
                                    var fp = sel && sel.filePath ? String(sel.filePath) : "";
                                    spPreviewPane.probeImageHeader(fp, !!(sel && (sel.preview || sel.fileKind === "image")));
                                    if (sel && sel.filePath) barCtx.requestSpotPreview(sel.filePath);
                                    else barCtx.requestSpotPreview("");
                                }
                                property int keep: 1                         // last non-empty row count, so the panel shrinks while it fades out
                                // keyed ListModel diff keeps delegates (and loaded async Image textures) alive
                                // across keystrokes, async provider landings and AI stream tokens instead of rebuilding every row.
                                ListModel { id: resModel }
                                function resRowKey(it) {
                                    if (!it) return "";
                                    if (it.card && it.card.kind) return "card:" + String(it.card.kind);
                                    if (it.filePath) return "fp:" + String(it.filePath);
                                    if (it.path) return "p:" + String(it.path);
                                    return "t:" + String(it.glyph || "") + "|" + String(it.icon || "") + "|" + String(it.title || "");
                                }
                                function syncResModel() {
                                    var src = items || [];
                                    var n = src.length;
                                    if (n === 0) {
                                        if (resModel.count > 0) resModel.clear();
                                        return;
                                    }
                                    for (var i = 0; i < n; i++) {
                                        var it = src[i];
                                        var key = resRowKey(it);
                                        var ttl = it ? String(it.title || "") : "";
                                        var sub = it ? String(it.sub || "") : "";
                                        var ico = (it && it.icon) ? String(it.icon) : "";
                                        var gly = (it && it.glyph) ? String(it.glyph) : "";
                                        var tl = !!(it && it.path);
                                        var cf = !!(it && it.confirm === true);
                                        var pv = (it && it.preview) ? String(it.preview) : "";
                                        var hit = -1;
                                        for (var j = i; j < resModel.count; j++) {
                                            if (resModel.get(j).rowKey === key) { hit = j; break; }
                                        }
                                        if (hit >= 0) {
                                            if (hit !== i) resModel.move(hit, i, 1);
                                            var cur = resModel.get(i);
                                            if (cur.rowTitle !== ttl) resModel.setProperty(i, "rowTitle", ttl);
                                            if (cur.rowSub !== sub) resModel.setProperty(i, "rowSub", sub);
                                            if (cur.rowIcon !== ico) resModel.setProperty(i, "rowIcon", ico);
                                            if (cur.rowGlyph !== gly) resModel.setProperty(i, "rowGlyph", gly);
                                            if (cur.rowTwoLine !== tl) resModel.setProperty(i, "rowTwoLine", tl);
                                            if (cur.rowConfirm !== cf) resModel.setProperty(i, "rowConfirm", cf);
                                            if (cur.rowPreview !== pv) resModel.setProperty(i, "rowPreview", pv);
                                        } else if (i < resModel.count) {
                                            var old = resModel.get(i);
                                            if (old.rowKey !== key) resModel.setProperty(i, "rowKey", key);
                                            if (old.rowTitle !== ttl) resModel.setProperty(i, "rowTitle", ttl);
                                            if (old.rowSub !== sub) resModel.setProperty(i, "rowSub", sub);
                                            if (old.rowIcon !== ico) resModel.setProperty(i, "rowIcon", ico);
                                            if (old.rowGlyph !== gly) resModel.setProperty(i, "rowGlyph", gly);
                                            if (old.rowTwoLine !== tl) resModel.setProperty(i, "rowTwoLine", tl);
                                            if (old.rowConfirm !== cf) resModel.setProperty(i, "rowConfirm", cf);
                                            if (old.rowPreview !== pv) resModel.setProperty(i, "rowPreview", pv);
                                        } else {
                                            resModel.append({
                                                rowKey: key, rowTitle: ttl, rowSub: sub, rowIcon: ico,
                                                rowGlyph: gly, rowTwoLine: tl, rowConfirm: cf, rowPreview: pv
                                            });
                                        }
                                    }
                                    if (resModel.count > n) resModel.remove(n, resModel.count - n);
                                }
                                Component.onCompleted: syncResModel()
                                onItemsChanged: { if (items.length > 0) keep = items.length; syncResModel(); }
                                onSelIdxChanged: {
                                    // keep the selected row inside the 5-row window (pointer hover must not scroll)
                                    if (uiCtx.spHover) { uiCtx.spHover = false; return; }
                                    var top = selIdx * 46, vh = resFlick.height;
                                    if (top < resFlick.contentY) resFlick.contentY = top;
                                    else if (top + 46 > resFlick.contentY + vh) resFlick.contentY = top + 46 - vh;
                                }
                                readonly property int selIdx: Math.max(0, Math.min(uiCtx.spSel, items.length - 1))
                                opacity: (!uiCtx.spFull && items.length > 0) ? 1 : 0
                                visible: opacity > 0 && uiCtx.spMode !== "ask"        // its rows are gone at once: no empty list under the growing conversation
                                // the hits stand in the frame they arrive in; only leaving fades
                                Behavior on opacity { enabled: resPanel.items.length === 0; NumberAnimation { duration: barCtx.reduceMotion ? 0 : 90 } }
                                // file search shows 5 rows at a time, the other scopes 8 (Apps / Settings list up to 12); more results scroll
                                readonly property int maxRows: uiCtx.spScopeEff === "files" ? 5 : 8
                                // expands / contracts downward only: the pill above never moves. No spring: it kept the hits moving for 150+ ms per key
                                height: resPanel.listTop + Math.max(resPanel.splitShown ? 230 : 0, Math.min(resPanel.items.length > 0 ? resPanel.items.length : resPanel.keep, resPanel.maxRows) * 46) + resPanel.pad
                                GGlass { anchors.fill: parent; gx: spg; cornerR: 28; thickness: 30; strengthMul: 1.0; shadowAmt: 0.14 }
                                MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 28; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }
                                SpChipRow { barCtx: spotRoot.barCtx; panelPalCtx: spotRoot.panelPalCtx;
                                    visible: resPanel.chips
                                    x: 12; y: 10
                                    width: parent.width - 24
                                    chips: [{ id: "all", label: I18n.tr("All") }, { id: "apps", label: I18n.tr("Apps") }, { id: "files", label: I18n.tr("Files") },
                                            { id: "semantic", label: I18n.tr("Semantic") },
                                            { id: "settings", label: I18n.tr("Settings") }, { id: "actions", label: I18n.tr("Actions") }]
                                    current: uiCtx.spScopeEff
                                    onPick: id => { spotRoot.setScope(id); spInput.forceActiveFocus(); }
                                }
                                Item {
                                    x: 8; y: resPanel.listTop
                                    width: resPanel.splitShown ? Math.round((parent.width - 16) * 0.54) : (parent.width - 16)
                                    height: parent.height - resPanel.listTop - resPanel.pad
                                    clip: true
                                Flickable {
                                    id: resFlick
                                    anchors.fill: parent
                                    contentWidth: width
                                    contentHeight: resPanel.items.length * 46
                                    boundsBehavior: Flickable.StopAtBounds
                                    interactive: contentHeight > height
                                    flickableDirection: Flickable.VerticalFlick
                                    onContentYChanged: shotPeek.dismiss()      // the preview would point at a row that moved
                                    Behavior on contentY { enabled: !resFlick.moving && !resFlick.dragging; NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic } }
                                    Rectangle {
                                        y: resPanel.selIdx * 46
                                        width: parent.width; height: 46; radius: 20      // concentric with the panel (28 - 8 inset)
                                        color: (resPanel.items[resPanel.selIdx] && resPanel.items[resPanel.selIdx].confirm === true
                                                && uiCtx.armed === resPanel.items[resPanel.selIdx].title) ? "#FF453A" : barCtx.accent
                                        Behavior on y { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic } }
                                        Behavior on color { ColorAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }
                                    }
                                Column {
                                    width: parent.width
                                    Repeater {
                                        model: resModel
                                        delegate: Item {
                                            id: rr
                                            required property int index
                                            required property string rowTitle
                                            required property string rowSub
                                            required property string rowIcon
                                            required property string rowGlyph
                                            required property bool rowTwoLine
                                            required property bool rowConfirm
                                            required property string rowPreview
                                            readonly property var modelData: (index >= 0 && index < resPanel.items.length) ? resPanel.items[index] : null
                                            readonly property string ico: rowIcon
                                            readonly property bool twoLine: rowTwoLine
                                            readonly property bool sel: index === Math.min(uiCtx.spSel, resPanel.items.length - 1)
                                            readonly property bool armedNow: rowConfirm && uiCtx.armed === rowTitle
                                            readonly property bool isLiveAiRow: !!(modelData && modelData.card && modelData.card.kind === "ai" && modelData.card.live === true && barCtx && barCtx.spotContent)
                                            width: parent.width
                                            height: 46
                                            // Entrance: fade + rise 4 px, 16 ms stagger. Plays only while the results panel itself is still
                                            // (almost) invisible, i.e. when results first appear.
                                            property real enterY: 0
                                            transform: Translate { y: rr.enterY }
                                            Component.onCompleted: {
                                                if (!barCtx.reduceMotion && spot.vis < 0.99 && resPanel.opacity < 0.5) { rr.opacity = 0; rr.enterY = 4; rowEnter.start(); }
                                            }
                                            SequentialAnimation {
                                                id: rowEnter
                                                PauseAnimation { duration: Math.max(0, Math.min(rr.index, 7)) * 16 }
                                                ParallelAnimation {
                                                    NumberAnimation { target: rr; property: "opacity"; to: 1; duration: 90; easing.type: Easing.OutCubic }
                                                    NumberAnimation { target: rr; property: "enterY"; to: 0; duration: 90; easing.type: Easing.OutCubic }
                                                }
                                            }
                                            Item {
                                                x: 15
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: 24; height: 24
                                                Image {
                                                    visible: rr.ico !== ""
                                                    anchors.fill: parent
                                                    source: rr.ico
                                                    sourceSize: Qt.size(64, 64)
                                                    fillMode: Image.PreserveAspectFit
                                                    asynchronous: true
                                                    smooth: true
                                                }
                                                Glyph {
                                                    visible: rr.ico === ""
                                                    anchors.centerIn: parent
                                                    width: 20; height: 20
                                                    kind: rr.rowGlyph
                                                    color: rr.sel ? "white" : panelPalCtx.fg
                                                }
                                            }
                                            Text {
                                                id: rowMain
                                                x: 50
                                                anchors.verticalCenter: parent.verticalCenter
                                                anchors.verticalCenterOffset: rr.twoLine ? -8 : 0
                                                width: rr.twoLine ? parent.width - 50 - 16
                                                       : parent.width - 50 - 16 - rowSub.width - 12
                                                elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: rr.armedNow ? I18n.tr("Press Return again to confirm")
                                                    : (rr.isLiveAiRow && barCtx.spotContent.streamFirstLine.length > 0 ? barCtx.spotContent.streamFirstLine : rr.rowTitle)
                                                color: rr.sel ? "white" : panelPalCtx.fg
                                                font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 14
                                            }
                                            // Natural widths via TextMetrics break the rowMain.width ↔ rowSub.width binding cycle.
                                            TextMetrics { id: rowMainNatural; font: rowMain.font; text: rowMain.text }
                                            TextMetrics { id: rowSubNatural; font: rowSub.font; text: rowSub.text }
                                            Text {
                                                id: rowSub
                                                // file results: the path sits on its own line under the name, so long names/paths never overlap
                                                x: rr.twoLine ? 50 : parent.width - 16 - width
                                                anchors.verticalCenter: parent.verticalCenter
                                                anchors.verticalCenterOffset: rr.twoLine ? 9 : 0
                                                width: rr.twoLine ? parent.width - 50 - 16
                                                       : Math.min(rowSubNatural.advanceWidth, Math.max(parent.width * 0.28, parent.width - 50 - 16 - 12 - rowMainNatural.advanceWidth))   // the title goes first
                                                elide: rr.twoLine ? Text.ElideMiddle : Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: rr.rowSub
                                                // over frosted glass fg2 alone washes out: the foreground, slightly muted, keeps paths readable
                                                color: rr.sel ? Qt.rgba(1, 1, 1, 0.86) : spotRoot.hintInk
                                                font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: rr.twoLine ? 11 : 12
                                            }
                                            MouseArea {
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                acceptedButtons: Qt.LeftButton | Qt.RightButton
                                                onEntered: spotRoot.hoverSelect(mapToItem(spotRoot, mouseX, mouseY), rr.index)
                                                onPositionChanged: (mouse) => {
                                                    var p = mapToItem(spotRoot, mouse.x, mouse.y);
                                                    spotRoot.hoverSelect(p, rr.index);
                                                    shotPeek.hover(rr, p);
                                                }
                                                onExited: shotPeek.leave(rr)
                                                onClicked: (mouse) => {
                                                    if (mouse.button === Qt.RightButton) {
                                                        if (uiCtx.spSel !== rr.index) uiCtx.spSel = rr.index;
                                                        uiCtx.spOpenActions();
                                                    } else uiCtx.spActivate(rr.index);
                                                }
                                            }
                                        }
                                    }
                                }
                                }
                                LiquidScrollBar { flick: resFlick; compact: true; alwaysVisible: true; anchors.right: parent.right; anchors.rightMargin: 2; anchors.top: parent.top; anchors.topMargin: resPanel.listTop + 4; anchors.bottom: parent.bottom; anchors.bottomMargin: 6; dark: barCtx.panelDarkMode }
                                }
                            }

                            // ── Clipboard history panel (macOS Tahoe style) ──
                            Item {
                                id: clipPanel
                                opacity: uiCtx.spMode === "clip" ? 1 : 0
                                visible: opacity > 0
                                Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }     // tab switch = 120 ms crossfade
                                width: spot.width
                                readonly property var items: uiCtx.spMode === "clip" ? uiCtx.spResults : []
                                readonly property int rowH: 56
                                readonly property int shown: Math.min(items.length, 7)
                                readonly property string emptyTitle: barCtx.clipState === "missing" ? "Clipboard history isn't set up"
                                    : (!barCtx.clipHistory ? "Clipboard history is off"
                                    : (barCtx.clipLoading && barCtx.clipEntries.length === 0 ? "Loading\u2026"
                                    : (uiCtx.spQuery.trim() !== "" ? I18n.tr("No Results") : "Nothing copied yet")))
                                readonly property string emptySub: barCtx.clipState === "missing" ? "Install cliphist and wl-clipboard, then open this tab again"
                                    : (!barCtx.clipHistory ? "Turn it on in System Settings \u2192 Menu Bar"
                                    : (uiCtx.spQuery.trim() === "" && !barCtx.clipLoading ? "Copy some text or an image and it will show up here" : ""))
                                height: clipHS.value
                                Spring { id: clipHS; target: 64 + (clipPanel.items.length > 0 ? clipPanel.shown * clipPanel.rowH + 14 : 118); response: 0.22; epsilon: 0.25; animated: !barCtx.reduceMotion }
                                GGlass { anchors.fill: parent; gx: spg; cornerR: 32; thickness: 34; strengthMul: 1.0; shadowAmt: 0.22 }
                                MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 32; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }

                                Item {
                                    id: clipHeader
                                    x: 20
                                    width: parent.width - 40
                                    height: 64
                                    Rectangle {
                                        id: clipChip
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 34; height: 34; radius: 10
                                        color: barCtx.accent
                                        Glyph { anchors.centerIn: parent; width: 20; height: 20; kind: "clipboard"; color: "white" }
                                    }
                                    Text {
                                        id: clipLabel
                                        x: 46
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Clipboard")
                                        color: panelPalCtx.fg
                                        font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam); font.pixelSize: 24; font.weight: Font.Medium
                                    }
                                    Text {
                                        x: clipInput.x + 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: clipInput.text === ""
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Search")
                                        color: spotRoot.hintInk
                                        font: clipInput.font
                                    }
                                    TextInput {
                                        id: clipInput
                                        x: clipLabel.x + clipLabel.width + 14
                                        width: parent.width - x - 48
                                        anchors.verticalCenter: parent.verticalCenter
                                        clip: true
                                        color: panelPalCtx.fg
                                        selectionColor: barCtx.accent
                                        selectedTextColor: "white"
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 24
                                        onTextChanged: { if (uiCtx.spMode === "clip") { uiCtx.spQuery = text; uiCtx.spSel = 0; } }
                                        Keys.onPressed: event => uiCtx.spKey(event)
                                    }
                                    CCBtn { barCtx: spotRoot.barCtx;
                                        t: palCtx; gx: spg
                                        d: 34
                                        bounce: true
                                        anchors.right: parent.right
                                        anchors.verticalCenter: parent.verticalCenter
                                        kind: "dots"
                                        bare: true
                                        on: uiCtx.clipMenu
                                        onClicked: uiCtx.clipMenu = !uiCtx.clipMenu
                                    }
                                }

                                ListView {
                                    id: clipListView
                                    x: 8; y: 64
                                    width: parent.width - 16
                                    height: clipPanel.shown * clipPanel.rowH
                                    visible: clipPanel.items.length > 0
                                    clip: true
                                    boundsBehavior: Flickable.StopAtBounds
                                    model: clipPanel.items
                                    Connections {
                                        target: uiCtx
                                        function onSpSelChanged() {
                                            if (uiCtx.spHover) { uiCtx.spHover = false; return; }
                                            if (uiCtx.spMode === "clip" && clipPanel.items.length > 0)
                                                clipListView.positionViewAtIndex(Math.min(uiCtx.spSel, clipPanel.items.length - 1), ListView.Contain);
                                        }
                                    }
                                    delegate: Item {
                                        id: cr
                                        required property var modelData
                                        required property int index
                                        readonly property bool sel: index === Math.min(uiCtx.spSel, clipPanel.items.length - 1)
                                        width: ListView.view.width
                                        height: clipPanel.rowH
                                        Rectangle {
                                            anchors.fill: parent
                                            anchors.topMargin: 2; anchors.bottomMargin: 2
                                            radius: 16
                                            color: barCtx.accent
                                            opacity: cr.sel ? 1 : 0
                                            Behavior on opacity { NumberAnimation { duration: 90 } }
                                        }
                                        Item {
                                            x: 14
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 36; height: 36
                                            Rectangle {
                                                visible: cr.modelData.kind === "text" || cr.modelData.kind === "url"
                                                anchors.fill: parent
                                                radius: 10
                                                color: cr.sel ? Qt.rgba(1, 1, 1, 0.22) : (barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06))
                                                Glyph {
                                                    anchors.centerIn: parent
                                                    width: 20; height: 20
                                                    kind: cr.modelData.kind === "url" ? "link" : "doc"
                                                    color: cr.sel ? "white" : panelPalCtx.fg2
                                                }
                                            }
                                            Rectangle {
                                                visible: cr.modelData.kind === "color"
                                                anchors.fill: parent
                                                radius: 10
                                                color: cr.modelData.kind === "color" ? cr.modelData.color : "transparent"
                                                border.width: 1; border.color: Qt.rgba(0, 0, 0, 0.25)
                                            }
                                            Item {
                                                visible: cr.modelData.kind === "image"
                                                anchors.fill: parent
                                                Rectangle { anchors.fill: parent; radius: 10; color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.06) }
                                                Image {
                                                    anchors.fill: parent
                                                    source: cr.modelData.kind === "image" ? FileUrl.fromPath(cr.modelData.thumb) : ""
                                                    sourceSize: Qt.size(72, 72)
                                                    fillMode: Image.PreserveAspectCrop
                                                    asynchronous: true
                                                    layer.enabled: true
                                                    layer.effect: MultiEffect {
                                                        maskEnabled: true
                                                        maskSource: thMask
                                                        maskThresholdMin: 0.5
                                                        maskSpreadAtMin: 1.0
                                                    }
                                                }
                                                Item {
                                                    id: thMask
                                                    anchors.fill: parent
                                                    visible: false
                                                    layer.enabled: true
                                                    Rectangle { anchors.fill: parent; radius: 10; color: "black" }
                                                }
                                            }
                                        }
                                        Text {
                                            x: 62; y: 9
                                            width: parent.width - 62 - 56
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: cr.modelData ? cr.modelData.title : ""
                                            color: cr.sel ? "white" : panelPalCtx.fg
                                            font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 14
                                        }
                                        Text {
                                            x: 62; y: 31
                                            width: parent.width - 62 - 56
                                            elide: Text.ElideRight
                                            textFormat: Text.PlainText
                                            text: cr.modelData ? cr.modelData.sub : ""
                                            color: cr.sel ? Qt.rgba(1, 1, 1, 0.8) : spotRoot.hintInk
                                            font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                        }
                                        Glyph {
                                            visible: cr.sel
                                            anchors.right: parent.right
                                            anchors.rightMargin: 18
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 18; height: 18
                                            kind: "return"; color: "white"
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            property point press: Qt.point(0, 0)
                                            property bool dragged: false
                                            onEntered: spotRoot.hoverSelect(mapToItem(spotRoot, mouseX, mouseY), cr.index)
                                            onPressed: mouse => { press = mapToItem(spotRoot, mouse.x, mouse.y); dragged = false; }
                                            onPositionChanged: mouse => {
                                                var p = mapToItem(spotRoot, mouse.x, mouse.y);
                                                if (!pressed) { spotRoot.hoverSelect(p, cr.index); return; }
                                                if (!dragged && Math.abs(p.x - press.x) + Math.abs(p.y - press.y) > 14) { dragged = true; clipGhost.start(cr.modelData); }
                                                if (dragged) { clipGhost.px = p.x; clipGhost.py = p.y; }
                                            }
                                            onReleased: mouse => {
                                                if (!dragged) return;
                                                // map into spot's local coords so uiS scaling and transformOrigin are handled accurately.
                                                var s = mapToItem(spot, mouse.x, mouse.y);
                                                // outside Spotlight = on the desktop → open it; inside → it flies back
                                                var out = s.x < 0 || s.x > spot.width || s.y < 0 || s.y > spot.height;
                                                clipGhost.drop(out);
                                            }
                                            // the row vanished mid-drag (list refilled, Spotlight closed): stop the ghost's infinite wiggle
                                            onCanceled: if (dragged) { dragged = false; clipGhost.drop(false); }
                                            Component.onDestruction: if (dragged) clipGhost.drop(false);
                                            acceptedButtons: Qt.LeftButton | Qt.RightButton
                                            onClicked: (mouse) => {
                                                if (dragged) return;
                                                if (mouse.button === Qt.RightButton) { if (uiCtx.spSel !== cr.index) uiCtx.spSel = cr.index; uiCtx.spOpenActions(); }
                                                else uiCtx.spActivate(cr.index);
                                            }
                                        }
                                    }
                                }

                                Column {
                                    visible: clipPanel.items.length === 0
                                    x: 20; y: 64
                                    width: parent.width - 40
                                    height: 118
                                    spacing: 6
                                    topPadding: 30
                                    Text {
                                        width: parent.width
                                        horizontalAlignment: Text.AlignHCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr(clipPanel.emptyTitle)
                                        color: panelPalCtx.fg
                                        font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam); font.pixelSize: 15; font.weight: Font.Medium
                                    }
                                    Text {
                                        width: parent.width
                                        horizontalAlignment: Text.AlignHCenter
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        text: I18n.tr(clipPanel.emptySub)
                                        color: spotRoot.hintInk
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                    }
                                }

                                // the round "..." menu
                                MouseArea { anchors.fill: parent; z: 4; visible: uiCtx.clipMenu; onClicked: uiCtx.clipMenu = false }
                                Item {
                                    id: clipMenuPop
                                    z: 5
                                    visible: uiCtx.clipMenu
                                    x: parent.width - width - 20
                                    y: 58
                                    width: 250
                                    height: 3 * 40 + 12
                                    GGlass { anchors.fill: parent; gx: spg; cornerR: 20; thickness: 26; strengthMul: 1.0; shadowAmt: 0.26 }
                                    MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 20; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }
                                    Column {
                                        x: 6; y: 6
                                        width: parent.width - 12
                                        Repeater {
                                            model: ["auto", "del", "clear"]
                                            delegate: Item {
                                                id: cm
                                                required property string modelData
                                                width: parent.width; height: 40
                                                readonly property bool armedNow: modelData === "clear" && uiCtx.armed === "clipclear"
                                                Rectangle {
                                                    anchors.fill: parent
                                                    radius: 14
                                                    color: cm.armedNow ? "#FF453A" : barCtx.accent
                                                    opacity: cmMa.containsMouse ? 1 : 0
                                                }
                                                Glyph {
                                                    visible: cm.modelData === "auto" && barCtx.clipAutoPaste
                                                    x: 12; anchors.verticalCenter: parent.verticalCenter
                                                    width: 16; height: 16
                                                    kind: "check"; color: cmMa.containsMouse ? "white" : panelPalCtx.fg
                                                }
                                                Text {
                                                    x: 38
                                                    anchors.verticalCenter: parent.verticalCenter
                                                    textFormat: Text.PlainText
                                                    text: cm.modelData === "auto" ? I18n.tr("Paste Automatically")
                                                          : (cm.modelData === "del" ? I18n.tr("Delete Selected")
                                                          : (cm.armedNow ? I18n.tr("Click again to confirm") : I18n.tr("Clear History")))
                                                    color: cmMa.containsMouse ? "white" : ((cm.modelData === "clear") ? "#FF453A" : panelPalCtx.fg)
                                                    font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 14
                                                }
                                                MouseArea {
                                                    id: cmMa
                                                    anchors.fill: parent
                                                    hoverEnabled: true
                                                    onClicked: {
                                                        if (cm.modelData === "auto") barCtx.clipAutoPaste = !barCtx.clipAutoPaste;
                                                        else if (cm.modelData === "del") {
                                                            var n = clipPanel.items.length;
                                                            if (n > 0) barCtx.clipDelete(clipPanel.items[Math.min(uiCtx.spSel, n - 1)]);
                                                            uiCtx.clipMenu = false;
                                                        } else {
                                                            if (uiCtx.armed === "clipclear") { uiCtx.armed = ""; barCtx.clipClear(); uiCtx.clipMenu = false; }
                                                            else uiCtx.armed = "clipclear";
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }

                            // ── Emoji panel ──
                            Item {
                                id: emojiPanel
                                opacity: uiCtx.spMode === "emoji" ? 1 : 0
                                visible: opacity > 0
                                Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }     // tab switch = 120 ms crossfade
                                width: spot.width
                                readonly property int cell: 50
                                readonly property int gridRows: 6
                                readonly property var items: uiCtx.spMode === "emoji" ? uiCtx.spResults : []
                                readonly property var cur: items[Math.min(uiCtx.spSel, items.length - 1)]
                                height: 64 + 42 + gridRows * cell + 46
                                GGlass { anchors.fill: parent; gx: spg; cornerR: 32; thickness: 34; strengthMul: 1.0; shadowAmt: 0.22 }
                                MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 32; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }

                                Item {
                                    x: 20
                                    width: parent.width - 40
                                    height: 64
                                    Rectangle {
                                        id: emojiChip
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 34; height: 34; radius: 10
                                        color: barCtx.accent
                                        Glyph { anchors.centerIn: parent; width: 20; height: 20; kind: "smile"; color: "white" }
                                    }
                                    Text {
                                        id: emojiLabel
                                        x: 46
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Emoji")
                                        color: panelPalCtx.fg
                                        font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam); font.pixelSize: 24; font.weight: Font.Medium
                                    }
                                    Text {
                                        x: emojiInput.x + 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: emojiInput.text === ""
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Search")
                                        color: spotRoot.hintInk
                                        font: emojiInput.font
                                    }
                                    TextInput {
                                        id: emojiInput
                                        x: emojiLabel.x + emojiLabel.width + 14
                                        width: parent.width - x
                                        anchors.verticalCenter: parent.verticalCenter
                                        clip: true
                                        color: panelPalCtx.fg
                                        selectionColor: barCtx.accent
                                        selectedTextColor: "white"
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 24
                                        onTextChanged: { if (uiCtx.spMode === "emoji") { uiCtx.spQuery = text; uiCtx.spSel = 0; } }
                                        Keys.onPressed: event => uiCtx.spKey(event)
                                    }
                                }

                                // category tabs
                                Row {
                                    x: 20; y: 64
                                    opacity: uiCtx.spQuery.trim() === "" ? 1 : 0.35
                                    Repeater {
                                        model: ["\uD83D\uDD58", "\uD83D\uDE00", "\uD83E\uDDD1", "\uD83D\uDC3B", "\uD83C\uDF54", "\u2708\uFE0F", "\u26BD", "\uD83D\uDCA1", "\uD83D\uDD23", "\uD83C\uDFF3\uFE0F"]
                                        delegate: Item {
                                            id: tab
                                            required property string modelData
                                            required property int index
                                            width: 60; height: 36
                                            Rectangle {
                                                anchors.centerIn: parent
                                                width: 48; height: 32; radius: 12
                                                color: barCtx.accent
                                                opacity: (uiCtx.emCat === tab.index && uiCtx.spQuery.trim() === "") ? 0.9 : (tabMa.containsMouse ? 0.25 : 0)
                                                Behavior on opacity { NumberAnimation { duration: 100 } }
                                            }
                                            Text {
                                                anchors.centerIn: parent
                                                textFormat: Text.PlainText
                                                text: tab.modelData
                                                font.family: barCtx.emojiFont; font.pixelSize: 22
                                            }
                                            MouseArea {
                                                id: tabMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                onClicked: {
                                                    emojiInput.text = "";
                                                    uiCtx.emCat = tab.index; uiCtx.spSel = 0;
                                                    emojiInput.forceActiveFocus();
                                                }
                                            }
                                        }
                                    }
                                }

                                GridView {
                                    id: emojiGrid
                                    x: 20; y: 64 + 42
                                    width: uiCtx.emCols * emojiPanel.cell
                                    height: emojiPanel.gridRows * emojiPanel.cell
                                    cellWidth: emojiPanel.cell
                                    cellHeight: emojiPanel.cell
                                    clip: true
                                    boundsBehavior: Flickable.StopAtBounds
                                    model: emojiPanel.items
                                    Connections {
                                        target: uiCtx
                                        function onSpSelChanged() {
                                            if (uiCtx.spHover) { uiCtx.spHover = false; return; }
                                            if (uiCtx.spMode === "emoji" && emojiPanel.items.length > 0)
                                                emojiGrid.positionViewAtIndex(Math.min(uiCtx.spSel, emojiPanel.items.length - 1), GridView.Contain);
                                        }
                                    }
                                    delegate: Item {
                                        id: ec
                                        required property var modelData
                                        required property int index
                                        readonly property bool sel: index === Math.min(uiCtx.spSel, emojiPanel.items.length - 1)
                                        width: emojiPanel.cell; height: emojiPanel.cell
                                        Rectangle {
                                            anchors.centerIn: parent
                                            width: parent.width - 4; height: parent.height - 4
                                            radius: 14
                                            color: barCtx.accent
                                            opacity: ec.sel ? 1 : 0
                                        }
                                        Text {
                                            id: emoGlyph
                                            anchors.centerIn: parent
                                            textFormat: Text.PlainText
                                            text: ec.modelData ? ec.modelData[0] : ""
                                            font.family: barCtx.emojiFont; font.pixelSize: 36
                                        }
                                        MouseArea {
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            onEntered: spotRoot.hoverSelect(mapToItem(spotRoot, mouseX, mouseY), ec.index)
                                            onPositionChanged: mouse => spotRoot.hoverSelect(mapToItem(spotRoot, mouse.x, mouse.y), ec.index)
                                            acceptedButtons: Qt.LeftButton | Qt.RightButton
                                            onClicked: (mouse) => {
                                                if (mouse.button === Qt.RightButton) { if (uiCtx.spSel !== ec.index) uiCtx.spSel = ec.index; uiCtx.spEmojiForActions = ec.modelData; uiCtx.spOpenActions(); }
                                                else { var bar = barCtx; var em = ec.modelData; uiCtx.pop = ""; if (bar) bar.emojiPick(em); }
                                            }
                                        }
                                    }
                                }
                                Text {
                                    visible: emojiPanel.items.length === 0
                                    x: 20; y: 64 + 42
                                    width: parent.width - 40
                                    height: emojiPanel.gridRows * emojiPanel.cell
                                    horizontalAlignment: Text.AlignHCenter
                                    verticalAlignment: Text.AlignVCenter
                                    textFormat: Text.PlainText
                                    text: uiCtx.spQuery.trim() !== "" ? I18n.tr("No Results") : I18n.tr("No recently used emoji")
                                    color: spotRoot.hintInk
                                    font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 14
                                }

                                // footer: name of the highlighted emoji
                                Item {
                                    x: 20; y: parent.height - 46
                                    width: parent.width - 40; height: 46
                                    Rectangle { width: parent.width; height: 1; color: panelPalCtx.sep }
                                    Text {
                                        x: 4
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: parent.width - 180
                                        elide: Text.ElideRight
                                        textFormat: Text.PlainText
                                        text: emojiPanel.cur ? (emojiPanel.cur[0] + "  " + emojiPanel.cur[1]) : ""
                                        color: spotRoot.hintInk
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 13
                                    }
                                    Text {
                                        anchors.right: parent.right
                                        anchors.rightMargin: 4
                                        anchors.verticalCenter: parent.verticalCenter
                                        textFormat: Text.PlainText
                                        text: barCtx.clipAutoPaste ? I18n.tr("Return to insert") : I18n.tr("Return to copy")
                                        color: spotRoot.hintInk
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                    }
                                }
                            }

                            // ── Applications panel ──
                            Item {
                                id: appsPanel
                                opacity: uiCtx.spMode === "apps" ? 1 : 0
                                visible: opacity > 0
                                Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120 } }     // tab switch = 120 ms crossfade
                                // morph blur: the panel comes into focus as it fades in (a touch slower than the fade, so the blur is
                                // still resolving as the panel lands) and softens again as it leaves. The layer only exists while this
                                // runs, so the open panel is drawn directly: crisp text, no extra render pass. "Reduce motion" skips it.
                                property real focusT: uiCtx.spMode === "apps" ? 1 : 0
                                Behavior on focusT {
                                    NumberAnimation {
                                        duration: barCtx.reduceMotion ? 0 : (uiCtx.spMode === "apps" ? 380 : 200)
                                        easing.type: uiCtx.spMode === "apps" ? Easing.OutCubic : Easing.InQuad
                                    }
                                }
                                readonly property real blurAmt: Math.pow(Math.max(0, 1 - focusT), 1.5)
                                readonly property bool morphing: !barCtx.reduceMotion && focusT > 0.002 && focusT < 0.998
                                layer.enabled: morphing
                                layer.smooth: true
                                layer.effect: MultiEffect {
                                    blurEnabled: true
                                    blurMax: 48
                                    blur: appsPanel.blurAmt * 0.9
                                    autoPaddingEnabled: true
                                }
                                width: spot.width
                                // macOS 27 category chips under the field (only while it is empty); a picked chip shows just that category
                                readonly property bool catChips: uiCtx.spQuery.trim() === "" && barCtx.appCatNames.length > 0
                                readonly property int listY: catChips ? 64 + 28 + 8 : 64
                                // the app Return launches; the arrows walk the grid from section to section
                                property int selSec: 0
                                property int selApp: 0
                                function resetSel() { selSec = 0; selApp = 0; appsFlick.contentY = 0; }
                                function secAt(s: int): var { return appsRep.itemAt(s); }
                                function moveSel(dx, dy) {
                                    var n = appsRep.count;
                                    if (n === 0) return;
                                    var s = Math.min(selSec, n - 1), len = secAt(s).shown, i = Math.min(selApp, len - 1), col = i % 5;
                                    if (dx !== 0) i += dx;
                                    else if (dy > 0) i = i - col + 5 < len ? Math.min(i + 5, len - 1) : len;
                                    else i -= 5;
                                    if (i >= len) { s = (s + 1) % n; i = dx !== 0 ? 0 : Math.min(col, secAt(s).shown - 1); }
                                    else if (i < 0) {
                                        s = (s + n - 1) % n; len = secAt(s).shown;
                                        i = dx !== 0 ? len - 1 : Math.min(len - 1, len - 1 - (len - 1) % 5 + col);
                                    }
                                    selSec = s; selApp = i;
                                }
                                function reveal(top, bottom) {
                                    if (top < appsFlick.contentY) appsFlick.contentY = Math.max(0, top);
                                    else if (bottom > appsFlick.contentY + appsFlick.height) appsFlick.contentY = bottom - appsFlick.height;
                                }
                                function key(ev) {
                                    var k = ev.key, ret = k === Qt.Key_Return || k === Qt.Key_Enter;
                                    if (uiCtx.spActionOpen || (ev.modifiers & (ret ? Qt.AltModifier : (Qt.ShiftModifier | Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)))) { uiCtx.spKey(ev); return; }
                                    // while a query is edited, Left / Right move its cursor; only from the end of the text do they walk the hits
                                    if ((k === Qt.Key_Left || k === Qt.Key_Right) && appsInput.text !== ""
                                        && (appsRep.count === 0 || appsInput.cursorPosition < appsInput.length || appsInput.selectedText !== ""
                                            || (k === Qt.Key_Left && selSec === 0 && selApp === 0))) return;
                                    if (k === Qt.Key_Down || k === Qt.Key_Up) moveSel(0, k === Qt.Key_Down ? 1 : -1);
                                    else if (k === Qt.Key_Right || k === Qt.Key_Left) moveSel(k === Qt.Key_Right ? 1 : -1, 0);
                                    else if (ret && !ev.isAutoRepeat && appsRep.count > 0) {
                                        var sc = secAt(Math.min(selSec, appsRep.count - 1));
                                        var bar = barCtx, app = sc.modelData.apps[Math.min(selApp, sc.shown - 1)];
                                        uiCtx.pop = "";
                                        if (bar && app) bar.launchApp(app);
                                    } else { uiCtx.spKey(ev); return; }
                                    ev.accepted = true;
                                }
                                Connections {
                                    target: uiCtx
                                    function onSpQueryChanged() { appsPanel.resetSel(); }
                                    function onSpAppCatChanged() { appsPanel.resetSel(); }
                                    function onSpModeChanged() { appsPanel.resetSel(); }
                                }
                                height: Math.min(listY + appsCol.height + 14, 520)
                                GGlass { anchors.fill: parent; gx: spg; cornerR: 32; thickness: 34; strengthMul: 1.0; shadowAmt: 0.22 }
                                MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 32; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }

                                Item {
                                    id: appsHeader
                                    x: 24
                                    width: parent.width - 48
                                    height: 64
                                    Glyph {
                                        anchors.verticalCenter: parent.verticalCenter
                                        width: 24; height: 24
                                        kind: "appstore"; color: panelPalCtx.fg2
                                    }
                                    Text {
                                        x: 40 + 3
                                        anchors.verticalCenter: parent.verticalCenter
                                        visible: appsInput.text === ""
                                        textFormat: Text.PlainText
                                        text: I18n.tr("Applications")
                                        color: spotRoot.hintInk
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 24
                                    }
                                    TextInput {
                                        id: appsInput
                                        x: 40
                                        width: parent.width - 40
                                        anchors.verticalCenter: parent.verticalCenter
                                        clip: true
                                        color: panelPalCtx.fg
                                        selectionColor: barCtx.accent
                                        selectedTextColor: "white"
                                        font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 24
                                        onTextChanged: { if (uiCtx.spMode === "apps") { uiCtx.spQuery = text; uiCtx.spSel = 0; } }
                                        Keys.onPressed: event => appsPanel.key(event)
                                    }
                                }

                                SpChipRow { barCtx: spotRoot.barCtx; panelPalCtx: spotRoot.panelPalCtx;
                                    visible: appsPanel.catChips
                                    x: 24; y: 64
                                    width: parent.width - 48
                                    chips: barCtx.appCatNames.map(function (n) { return { id: n, label: I18n.tr(n) }; })
                                    current: uiCtx.spAppCat
                                    onPick: id => { uiCtx.spAppCat = uiCtx.spAppCat === id ? "" : id; appsInput.forceActiveFocus(); }
                                }

                                Flickable {
                                    id: appsFlick
                                    y: appsPanel.listY
                                    width: parent.width
                                    height: parent.height - appsPanel.listY - 6
                                    contentWidth: width
                                    contentHeight: appsCol.height + 8
                                    clip: true
                                    boundsBehavior: Flickable.StopAtBounds

                                    Column {
                                        id: appsCol
                                        x: 24
                                        width: appsFlick.width - 48

                                        Repeater {
                                            id: appsRep
                                            // built only while the panel shows: every desktop-entry rescan re-creates all app cells
                                            model: !appsPanel.visible ? [] : uiCtx.spQuery.trim() !== "" ? barCtx.appSearchSection(uiCtx.spQuery)
                                                   : uiCtx.spAppCat === "" ? barCtx.appSections
                                                   : barCtx.appSections.filter(function (s) { return s.name === uiCtx.spAppCat; })
                                            delegate: Column {
                                                id: sec
                                                required property var modelData
                                                required property int index
                                                readonly property bool searching: uiCtx.spQuery.trim() !== ""
                                                readonly property bool picked: !searching && uiCtx.spAppCat !== ""        // a category chip shows its whole section
                                                readonly property bool expanded: searching || picked || uiCtx.spExpanded[modelData.name] === true
                                                readonly property int shown: expanded ? modelData.apps.length : Math.min(5, modelData.apps.length)
                                                width: appsCol.width

                                                // no line above the first section (it sat right under the search field)
                                                Rectangle { visible: sec.index > 0; width: parent.width; height: sec.index > 0 ? 1 : 0; color: panelPalCtx.sep }
                                                Item {
                                                    width: parent.width
                                                    height: 38
                                                    Text {
                                                        anchors.verticalCenter: parent.verticalCenter
                                                        textFormat: Text.PlainText
                                                        text: I18n.tr(sec.modelData.name)
                                                        color: panelPalCtx.fg
                                                        font.family: barCtx.fontForWeight(Font.Bold, panelPalCtx.fam); font.pixelSize: 13; font.weight: Font.Bold
                                                    }
                                                    Text {
                                                        visible: !sec.searching && !sec.picked && sec.modelData.apps.length > 5
                                                        anchors.right: parent.right
                                                        anchors.verticalCenter: parent.verticalCenter
                                                        textFormat: Text.PlainText
                                                        text: sec.expanded ? I18n.tr("Show Less") : I18n.tr("Show More")
                                                        color: spotRoot.hintInk
                                                        font.family: barCtx.fontForWeight(Font.Bold, panelPalCtx.fam); font.pixelSize: 12; font.weight: Font.Bold
                                                        MouseArea {
                                                            anchors.fill: parent
                                                            anchors.margins: -6
                                                            onClicked: uiCtx.spToggleSection(sec.modelData.name)
                                                        }
                                                    }
                                                }
                                                Grid {
                                                    columns: 5
                                                    Repeater {
                                                        model: sec.shown
                                                        delegate: Item {
                                                            id: cell
                                                            required property int index
                                                            readonly property var e: sec.modelData.apps[index]
                                                            width: appsCol.width / 5
                                                            height: 96
                                                            readonly property bool sel: sec.index === Math.min(appsPanel.selSec, appsRep.count - 1) && index === Math.min(appsPanel.selApp, sec.shown - 1)
                                                            onSelChanged: if (sel) {
                                                                var top = mapToItem(appsCol, 0, 0).y;
                                                                appsPanel.reveal(index < 5 ? top - 38 : top, top + height);      // the first row brings its heading along
                                                            }
                                                            Rectangle {
                                                                anchors.fill: parent
                                                                anchors.margins: 2
                                                                radius: 16
                                                                color: cell.sel ? barCtx.accent : (cma.containsMouse ? panelPalCtx.hover : "transparent")
                                                            }
                                                            Image {
                                                                anchors.horizontalCenter: parent.horizontalCenter
                                                                y: 10
                                                                width: 56; height: 56
                                                                source: barCtx.iconSrc(cell.e.icon)
                                                                sourceSize: Qt.size(128, 128)
                                                                fillMode: Image.PreserveAspectFit
                                                                asynchronous: true
                                                                smooth: true
                                                            }
                                                            Text {
                                                                y: 72
                                                                width: parent.width - 8
                                                                x: 4
                                                                horizontalAlignment: Text.AlignHCenter
                                                                elide: Text.ElideRight
                                                                textFormat: Text.PlainText
                                                                text: cell.e.name
                                                                color: cell.sel ? "white" : panelPalCtx.fg
                                                                font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                                            }
                                                            MouseArea {
                                                                id: cma
                                                                anchors.fill: parent
                                                                hoverEnabled: true
                                                                onClicked: { var bar = barCtx; var app = cell.e; uiCtx.pop = ""; if (bar && app) bar.launchApp(app); }
                                                            }
                                                        }
                                                    }
                                                }
                                                Item { width: 1; height: 10 }
                                            }
                                        }
                                        Text {
                                            visible: uiCtx.spQuery.trim() !== "" && appsRep.count === 0
                                            width: parent.width
                                            height: 90
                                            horizontalAlignment: Text.AlignHCenter
                                            verticalAlignment: Text.AlignVCenter
                                            textFormat: Text.PlainText
                                            text: I18n.tr("No Results")
                                            color: spotRoot.hintInk
                                            font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 14
                                        }
                                    }
                                }
                            }

                            // ── Action panel (Ctrl+K / Alt+Return / right click / Tab): Raycast-style actions for the selected row ──
                            // Opens beside the results (right of them when there is room, else over them) and never changes the
                            // search layout: the list below stays exactly where it was. Up/Down walk it, Return runs, Esc/Ctrl+K close.
                            Item {
                                id: actionPanel
                                z: 30
                                visible: opacity > 0
                                opacity: uiCtx.spActionOpen ? 1 : 0
                                Behavior on opacity { NumberAnimation { duration: barCtx.reduceMotion ? 0 : 120; easing.type: Easing.OutCubic } }
                                readonly property var items: uiCtx.spActionItems
                                readonly property int selIdx: Math.max(0, Math.min(uiCtx.spActionSel, items.length - 1))
                                x: Math.max(8, spot.width - width - 30)          // inside the search column, over the right edge of the list
                                // anchored on the selected row, kept inside the results card
                                y: resPanel.y + Math.max(resPanel.listTop, Math.min(resPanel.listTop + resPanel.selIdx * 46 - resFlick.contentY,
                                                                                          resPanel.height - height - 8))
                                width: 252
                                height: Math.min(Math.max(items.length, 1) * 38 + 52, 340)
                                MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons }      // the rows below stay out of reach
                                GGlass { anchors.fill: parent; gx: spg; cornerR: 18; thickness: 22; strengthMul: 1.0; shadowAmt: 0.24 }
                                Rectangle {
                                    anchors.fill: parent; radius: 18
                                    color: barCtx.panelDarkMode ? Qt.rgba(0.07, 0.07, 0.09, 0.52) : Qt.rgba(0.98, 0.98, 1.0, 0.60)
                                }
                                MenuBorder { amount: 0.3; anchors.fill: parent; cornerR: 18; dark: barCtx.panelDarkMode; tint: barCtx.menuBorderColor }
                                Text {
                                    x: 14; y: 12
                                    textFormat: Text.PlainText
                                    text: I18n.tr("Actions")
                                    color: spotRoot.hintInk
                                    font.family: barCtx.fontForWeight(Font.DemiBold, panelPalCtx.fam); font.pixelSize: 11; font.weight: Font.DemiBold
                                    font.letterSpacing: 0.6
                                }
                                Text {
                                    anchors.right: parent.right; anchors.rightMargin: 14; y: 12
                                    textFormat: Text.PlainText
                                    text: actionPanel.items.length > 0 ? (actionPanel.selIdx + 1) + "/" + actionPanel.items.length : ""
                                    color: spotRoot.hintInk
                                    font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 11
                                }
                                Column {
                                    id: actionCol
                                    x: 6; y: 32
                                    width: parent.width - 12
                                    Repeater {
                                        model: actionPanel.items
                                        delegate: Item {
                                            id: ar
                                            required property var modelData
                                            required property int index
                                            readonly property bool sel: index === actionPanel.selIdx
                                            readonly property bool armedNow: modelData.destructive === true && uiCtx.spActionArmed === modelData.id
                                            readonly property bool lit: sel || armedNow      // sits on accent or red: white text
                                            width: actionCol.width; height: 38
                                            Rectangle {
                                                anchors.fill: parent
                                                anchors.topMargin: 1; anchors.bottomMargin: 1
                                                radius: 12
                                                color: ar.armedNow ? "#FF453A" : (ar.sel ? barCtx.accent : (arMa.containsMouse ? panelPalCtx.hover : "transparent"))
                                                Behavior on color { ColorAnimation { duration: barCtx.reduceMotion ? 0 : 90 } }
                                            }
                                            Glyph {
                                                x: 12
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: 17; height: 17
                                                kind: ar.modelData.glyph || ""
                                                color: ar.lit ? "white" : panelPalCtx.fg
                                            }
                                            Text {
                                                x: 40
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: parent.width - 40 - 14
                                                elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: ar.armedNow ? I18n.tr("Press Return again to confirm") : I18n.tr(String(ar.modelData.label || ""))
                                                color: ar.lit ? "white" : (ar.modelData.destructive ? (barCtx.panelDarkMode ? "#FF7B72" : "#B8000F") : panelPalCtx.fg)
                                                font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 13
                                            }
                                            MouseArea {
                                                id: arMa
                                                anchors.fill: parent
                                                hoverEnabled: true
                                                cursorShape: Qt.PointingHandCursor
                                                function pick() { if (spotRoot.pointerPicks(mapToItem(spotRoot, mouseX, mouseY))) uiCtx.spActionSel = ar.index; }
                                                onEntered: pick()
                                                onPositionChanged: pick()
                                                onClicked: uiCtx.spRunAction(ar.index)
                                            }
                                        }
                                    }
                                }
                                Text {
                                    visible: actionPanel.items.length === 0
                                    x: 14; y: 34
                                    textFormat: Text.PlainText
                                    text: I18n.tr("No actions for this result")
                                    color: spotRoot.hintInk
                                    font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam); font.pixelSize: 12
                                }
                            }

                            // ── Shell AI conversation: grows out of the pill around the pill's own centre ──
                            SpotlightAgentPanel {
                                id: agentPanel
                                barCtx: spotRoot.barCtx; uiCtx: spotRoot.uiCtx; panelPalCtx: spotRoot.panelPalCtx; gx: spg
                                open: uiCtx.spMode === "ask"
                                screenW: spotRoot.width / barCtx.barPopupScale; screenH: spotRoot.height / barCtx.barPopupScale
                                x: (spot.width - width) / 2
                                y: open ? 0 : (spot.pillH - height) / 2
                            }

                            // ── footer: the key hints of what is on screen (macOS Spotlight shows them under the field) ──
                            Item {
                                id: spotFooter
                                width: spot.width
                                height: 26
                                y: resPanel.visible ? resPanel.y + resPanel.height + 10 : spRow.height + 10
                                visible: spot.vis > 0.5 && !uiCtx.spFull
                                readonly property var hints: uiCtx.spFooterHints
                                Rectangle {
                                    anchors.centerIn: footerRow
                                    width: footerRow.implicitWidth + 20
                                    height: 26
                                    radius: 13
                                    visible: spotFooter.hints.length > 0
                                    color: barCtx.panelDarkMode ? Qt.rgba(0.06, 0.06, 0.08, 0.72) : Qt.rgba(0.96, 0.96, 0.98, 0.84)
                                    border.width: 1
                                    border.color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(0, 0, 0, 0.12)
                                }
                                Row {
                                    id: footerRow
                                    anchors.centerIn: parent
                                    spacing: 14
                                    Repeater {
                                        model: spotFooter.hints
                                        delegate: Row {
                                            required property var modelData
                                            spacing: 5
                                            Rectangle {
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: keyT.implicitWidth + 10; height: 18; radius: 5
                                                color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.10)
                                                border.width: 1
                                                border.color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.16)
                                                Text {
                                                    id: keyT
                                                    anchors.centerIn: parent
                                                    textFormat: Text.PlainText
                                                    text: modelData.k
                                                    color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.95) : Qt.rgba(0.08, 0.08, 0.10, 0.95)
                                                    font.family: barCtx.fontForWeight(Font.Medium, panelPalCtx.fam)
                                                    font.pixelSize: 10
                                                }
                                            }
                                            Text {
                                                anchors.verticalCenter: parent.verticalCenter
                                                textFormat: Text.PlainText
                                                text: modelData.l
                                                color: barCtx.panelDarkMode ? Qt.rgba(1, 1, 1, 0.88) : Qt.rgba(0.10, 0.10, 0.12, 0.88)
                                                font.family: barCtx.fontForWeight(Font.Normal, panelPalCtx.fam)
                                                font.pixelSize: 11
                                            }
                                        }
                                    }
                                }
                            }
                        }

                    
}
