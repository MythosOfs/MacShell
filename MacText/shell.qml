import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Hyprland
import "i18n.js" as I18n
import "shared/Fonts.js" as Fonts
import "docmodel.js" as Doc
import "shared"

Scope {
    id: root

    readonly property string home: Quickshell.env("HOME") || ""
    readonly property string helper: Quickshell.shellDir + "/file-io.py"
    readonly property int defaultWidth: 760
    readonly property int defaultHeight: 620
    readonly property string prefsPath: home + "/.config/macshell/mactext.json"
    readonly property string settingsPath: home + "/.config/macbar/settings.json"
    readonly property string shaderUrl: Qt.resolvedUrl("shared/liquidglass.frag.qsb")

    property bool darkMode: true
    property color accent: "#0A84FF"
    property string fam: "Open Runde"
    property string monoFam: "monospace"
    property bool glassOk: true

    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Regular.otf") }
    FontLoader { source: Qt.resolvedUrl("shared/fonts/OpenRunde-Semibold.otf") }

    function fw(weight) { return Fonts.forWeight(weight, root.fam); }

    component SmallButton: Rectangle {
        id: sb
        property string label: ""
        property bool primary: false
        signal clicked()
        width: Math.max(64, lbl.implicitWidth + 20)
        height: 26
        radius: 10
        color: sb.primary ? root.pal.accent : (sbMa.pressed ? root.pal.buttonPressed : root.pal.button)
        border.width: sb.primary ? 0 : 1
        border.color: root.pal.border
        Text {
            id: lbl
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: sb.label
            color: sb.primary ? root.pal.onAccent : root.pal.text
            font.family: root.fam
            font.pixelSize: 12
        }
        MouseArea { id: sbMa; anchors.fill: parent; onClicked: sb.clicked() }
    }

    readonly property var pal: {
        var dark = root.darkMode;
        var acc = root.accent;
        var syn = dark ? {
            k: "#C792EA", s: "#98C379", n: "#D19A66", c: "#6F7B8A", p: "#ABB2BF",
            f: "#61AFEF", t: "#E5C07B", v: "#E06C75", h: "#61AFEF", m: "#C678DD",
            l: "#56B6C2", e: "#D19A66"
        } : {
            k: "#9B2393", s: "#C41A16", n: "#1C00CF", c: "#5D6C79", p: "#3F4A54",
            f: "#0B4F9C", t: "#7A5A00", v: "#B02525", h: "#0B4F9C", m: "#7B2D8E",
            l: "#0A6E7A", e: "#1C00CF"
        };
        return {
            dark: dark,
            accent: acc,
            onAccent: "#FFFFFF",
            bg: dark ? Qt.rgba(30 / 255, 30 / 255, 32 / 255, 0.80) : Qt.rgba(250 / 255, 250 / 255, 250 / 255, 0.82),
            glassBase: dark ? "#26262A" : "#F2F2F4",
            glassBorder: "#8A9AB5",
            rim: Qt.rgba(1, 1, 1, 0.46),
            rimInner: dark ? Qt.rgba(1, 1, 1, 0.14) : Qt.rgba(1, 1, 1, 0.65),
            text: dark ? "#F5F5F7" : "#1D1D1F",
            text2: dark ? Qt.rgba(1, 1, 1, 0.56) : Qt.rgba(0, 0, 0, 0.52),
            text3: dark ? Qt.rgba(1, 1, 1, 0.32) : Qt.rgba(0, 0, 0, 0.30),
            field: dark ? Qt.rgba(1, 1, 1, 0.09) : Qt.rgba(0, 0, 0, 0.06),
            hover: dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.06),
            button: dark ? Qt.rgba(1, 1, 1, 0.12) : Qt.rgba(1, 1, 1, 0.80),
            buttonPressed: dark ? Qt.rgba(1, 1, 1, 0.22) : Qt.rgba(0, 0, 0, 0.10),
            border: dark ? Qt.rgba(1, 1, 1, 0.10) : Qt.rgba(0, 0, 0, 0.14),
            selection: dark ? Qt.rgba(0.04, 0.52, 1.0, 0.42) : Qt.rgba(0.04, 0.52, 1.0, 0.26),
            findMatch: Qt.rgba(1.0, 0.82, 0.16, 0.42),
            findActive: Qt.rgba(1.0, 0.56, 0.0, 0.60),
            gutterBg: dark ? Qt.rgba(0, 0, 0, 0.14) : Qt.rgba(0, 0, 0, 0.035),
            gutterSep: dark ? Qt.rgba(1, 1, 1, 0.08) : Qt.rgba(0, 0, 0, 0.08),
            lineNumber: dark ? Qt.rgba(1, 1, 1, 0.30) : Qt.rgba(0, 0, 0, 0.32),
            card: dark ? "#2B2B2E" : "#FFFFFF",
            scrim: dark ? Qt.rgba(0, 0, 0, 0.45) : Qt.rgba(0, 0, 0, 0.25),
            danger: "#FF453A",
            warn: dark ? "#FF9F0A" : "#9A5200",
            good: "#30D158",
            tlClose: "#FF5F57",
            tlMin: "#FEBC2E",
            tlMax: "#28C840",
            tlOff: dark ? Qt.rgba(1, 1, 1, 0.20) : Qt.rgba(0, 0, 0, 0.15),
            syntax: syn
        };
    }

    function applyTheme(t) {
        try {
            var o = JSON.parse(t);
            if (o.darkMode !== undefined) root.darkMode = !!o.darkMode;
            if (o.accent) root.accent = String(o.accent);
            if (o.fontFamily) root.fam = String(o.fontFamily);
        } catch (e) { }
    }

    FileView {
        id: settingsView
        path: root.settingsPath
        printErrors: false
        watchChanges: true
        onFileChanged: reload()
        onLoaded: root.applyTheme(text())
    }

    // ───────────── preferences ─────────────
    property int fontSize: 13
    property bool wrap: false
    property bool lineNumbers: true
    property bool mono: true
    property bool prefsLoaded: false
    property bool prefsReady: false

    Process {
        id: prefsDirProc
        command: ["mkdir", "-p", root.home + "/.config/macshell"]
        onExited: (code, status) => {
            root.prefsReady = true;
            if (!root.prefsLoaded) prefsView.reload();
        }
    }

    FileView {
        id: prefsView
        path: root.prefsPath
        printErrors: false
        atomicWrites: true
        preload: false
        onLoaded: {
            try {
                var o = JSON.parse(text());
                if (o.fontSize !== undefined) root.fontSize = Math.max(8, Math.min(48, o.fontSize | 0));
                if (o.wrap !== undefined) root.wrap = !!o.wrap;
                if (o.lineNumbers !== undefined) root.lineNumbers = !!o.lineNumbers;
                if (o.mono !== undefined) root.mono = !!o.mono;
            } catch (e) { }
            root.prefsLoaded = true;
        }
        onLoadFailed: { root.prefsLoaded = true; }
    }

    Timer {
        id: prefsSaveTimer
        interval: 250
        onTriggered: {
            if (!root.prefsReady) return;
            prefsView.setText(JSON.stringify({
                fontSize: root.fontSize,
                wrap: root.wrap,
                lineNumbers: root.lineNumbers,
                mono: root.mono
            }, null, 2) + "\n");
        }
    }

    onFontSizeChanged: if (prefsLoaded) prefsSaveTimer.restart()
    onWrapChanged: if (prefsLoaded) prefsSaveTimer.restart()
    onLineNumbersChanged: if (prefsLoaded) prefsSaveTimer.restart()
    onMonoChanged: if (prefsLoaded) prefsSaveTimer.restart()

    // ───────────── document state ─────────────
    property string docPath: ""
    property string docName: I18n.tr("Untitled")
    property string savedText: ""
    readonly property bool dirty: ed.text !== savedText
    property string encoding: "UTF-8"
    property string eol: "LF"
    property string fileMode: "edit"
    property string fileReason: ""
    property bool truncated: false
    property int fileSize: 0
    property double loadedMtimeNs: 0
    property string syntaxLang: "plain"
    property string syntaxLabel: "Plain Text"
    property bool highlightEnabled: true
    property bool loading: false
    property bool saving: false
    property bool forceClose: false
    property bool closeConfirm: false
    property string pendingPurpose: ""
    property bool externalChanged: false
    property bool errorOpen: false
    property string errorText: ""
    property bool errorIsBinary: false
    property bool findOpen: false
    property bool replaceMode: false
    property string query: ""
    property string replacement: ""
    property bool caseSensitive: false
    property bool wholeWord: false
    property bool regexMode: false
    property var matches: []
    property int activeMatch: -1
    property string regexError: ""
    property int curLine: 1
    property int curCol: 1
    property string menuKind: ""
    property string tipText: ""
    function hlx(expr) { Quickshell.execDetached(["hyprctl", "dispatch", expr]); }
    // Hyprland window selector for a title: regex-escape the title (RE2), then escape it for the Lua string it is pasted into.
    function titleSelector(title) {
        var re = String(title).replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
        var lua = re.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n").replace(/\r/g, "\\r");
        return 'window = "title:^(' + lua + ')$"';
    }
    function showTip(t) { root.tipText = t || ""; tipTimer.restart(); }
    function hideTip() { root.tipText = ""; }
    Timer { id: tipTimer; interval: 1800; onTriggered: root.tipText = "" }
    property double ignoreWatchUntil: 0
    property string saveText: ""

    readonly property bool readOnly: fileMode === "readonly"
    readonly property bool guardVisible: root.fileMode === "readonly" && !root.errorOpen
    readonly property int bannerTop: 56
    readonly property int bannerStep: 44
    readonly property int bannerCount: (root.externalChanged ? 1 : 0) + (root.guardVisible ? 1 : 0)
    readonly property int editorTopOffset: 60 + root.bannerCount * root.bannerStep
    readonly property string windowTitle: (root.dirty ? "• " : "") + root.docName + " — MacText"

    function baseName(p) {
        var s = String(p || "");
        var parts = s.split("/");
        return parts[parts.length - 1] || s;
    }

    function statusText() { return root.docName; }

    function applyPrefs() {
        ed.fontSize = root.fontSize;
        ed.wrap = root.wrap;
        ed.lineNumbers = root.lineNumbers;
        ed.mono = root.mono;
    }

    function setFontSize(n) {
        root.fontSize = Math.max(8, Math.min(48, n | 0));
        applyPrefs();
    }

    function toggleWrap() {
        root.wrap = !root.wrap;
        applyPrefs();
    }

    function toggleLineNumbers() {
        root.lineNumbers = !root.lineNumbers;
        applyPrefs();
    }

    function toggleMono() {
        root.mono = !root.mono;
        applyPrefs();
    }

    // ───────────── file read/write ─────────────
    function parseJsonLine(buf) {
        var lines = String(buf || "").trim().split("\n");
        for (var i = lines.length - 1; i >= 0; i--) {
            var l = lines[i].trim();
            if (l.charAt(0) === "{") {
                try { return JSON.parse(l); } catch (e) { }
            }
        }
        return null;
    }

    Process {
        id: readProc
        property string buf: ""
        stdout: SplitParser { onRead: d => readProc.buf += d + "\n" }
        stderr: SplitParser { onRead: d => console.log("[mactext] read stderr:", d) }
        onExited: (code, status) => {
            var o = root.parseJsonLine(readProc.buf);
            readProc.buf = "";
            root.handleRead(o);
        }
    }

    function loadFile(path, isReload) {
        if (!path) return;
        root.loading = true;
        root.errorOpen = false;
        readProc.buf = "";
        readProc.command = ["python3", "-B", "-I", root.helper, "read", path];
        readProc.running = true;
    }

    function handleRead(o) {
        root.loading = false;
        if (!o) {
            root.errorOpen = true;
            root.errorIsBinary = false;
            root.errorText = I18n.tr("Couldn't read the file.");
            return;
        }
        if (!o.ok) {
            root.docPath = o.path || root.docPath;
            root.docName = root.baseName(o.path || root.docPath);
            root.fileMode = "reject";
            root.errorOpen = true;
            console.log("[mactext] error=" + String(o.error || "read"));
            root.errorIsBinary = o.error === "binary";
            if (o.error === "binary") root.errorText = I18n.tr("Binary file – can't be shown as text.");
            else if (o.error === "too-large") root.errorText = I18n.tr("File is larger than 200 MiB.");
            else root.errorText = I18n.tr("Couldn't open the file.") + " (" + String(o.error || "") + ")";
            return;
        }
        root.errorOpen = false;
        root.docPath = o.path;
        root.docName = root.baseName(o.path);
        root.encoding = o.encoding || "UTF-8";
        root.eol = o.eol || "LF";
        root.fileSize = o.size || 0;
        root.fileMode = o.mode || "edit";
        root.fileReason = o.reason || "";
        root.truncated = !!o.truncated;
        root.loadedMtimeNs = o.mtime_ns || 0;
        var syn = Doc.syntaxForPath(o.path);
        root.syntaxLang = syn.lang;
        root.syntaxLabel = syn.label;
        root.highlightEnabled = !root.truncated && root.fileSize <= Doc.HIGHLIGHT_LIMIT;
        root.externalChanged = false;
        console.log("[mactext] loaded mode=" + root.fileMode + " reason=" + root.fileReason + " size=" + root.fileSize + " enc=" + root.encoding);
        root.closeConfirm = false;
        root.pendingPurpose = "";
        ed.suppressEdits = true;
        // The editor's document normalises CRLF to LF; comparing the file's raw bytes with the buffer marked every CRLF
        // file as changed the moment it was opened. Compare like with like, and restore root.eol's style when saving.
        ed.text = Doc.normalizeEol(o.content || "", "LF");
        root.savedText = ed.text;
        ed.suppressEdits = false;
        ed.recomputeLineStarts();
        ed.scrollToTop();
        ed.selectRange(0, 0, false);
        ed.refreshVisible(true);
        ed.updateCursorInfo();
        root.recomputeMatches(false);
        if (!root.closeConfirm) ed.focusEditor();
    }

    Process {
        id: writeProc
        property string buf: ""
        property string payload: ""
        stdinEnabled: true
        stdout: SplitParser { onRead: d => writeProc.buf += d + "\n" }
        stderr: SplitParser { onRead: d => console.log("[mactext] write stderr:", d) }
        onStarted: {
            try {
                write(payload);
                stdinEnabled = false;
            } catch (e) {
                root.saving = false;
                root.errorText = I18n.tr("Saving failed.");
                root.errorOpen = true;
                root.errorIsBinary = false;
            }
        }
        onExited: (code, status) => {
            var o = root.parseJsonLine(writeProc.buf);
            writeProc.buf = "";
            root.saving = false;
            if (o && o.ok) {
                root.savedText = root.saveText;
                root.loadedMtimeNs = o.mtime_ns || 0;
                root.ignoreWatchUntil = Date.now() + 800;
                root.externalChanged = false;
                root.fileMode = "edit";
                root.fileReason = "";
                root.fileSize = o.size || root.fileSize;
                if (root.pendingPurpose !== "") {
                    var purpose = root.pendingPurpose;
                    root.pendingPurpose = "";
                    root.closeConfirm = false;
                    root.runPurpose(purpose);
                }
            } else {
                root.errorOpen = true;
                root.errorIsBinary = false;
                root.errorText = I18n.tr("Saving failed:") + " " + String(o && o.error ? o.error : "error");
            }
        }
    }

    function save() {
        if (root.fileMode === "reject") return;
        if (root.readOnly || root.truncated) { root.saveAs(); return; }
        if (root.docPath === "") { root.saveAs(); return; }
        if (root.saving) return;
        root.saving = true;
        root.saveText = ed.text;
        writeProc.payload = JSON.stringify({ content: root.saveText, encoding: root.encoding, eol: root.eol });
        writeProc.buf = "";
        writeProc.command = ["python3", "-B", "-I", root.helper, "write", root.docPath];
        writeProc.stdinEnabled = true;
        writeProc.running = true;
    }

    Process {
        id: dialogProc
        property string mode: "open"
        property string out: ""
        stdout: SplitParser { onRead: d => dialogProc.out += d + "\n" }
        stderr: SplitParser { onRead: d => console.log("[mactext] dialog stderr:", d) }
        onExited: (code, status) => {
            var path = dialogProc.out.trim().split("\n")[0] || "";
            dialogProc.out = "";
            if (code !== 0 || path === "") return;
            if (dialogProc.mode === "open") {
                root.loadFile(path, false);
            } else {
                root.docPath = path;
                root.docName = root.baseName(path);
                var syn = Doc.syntaxForPath(path);
                root.syntaxLang = syn.lang;
                root.syntaxLabel = syn.label;
                root.fileMode = "edit";
                root.fileReason = "";
                root.save();
            }
        }
    }

    function openDialog() {
        dialogProc.mode = "open";
        dialogProc.out = "";
        var start = root.docPath !== "" ? root.docPath : (root.home + "/");
        dialogProc.command = ["zenity", "--file-selection", "--title", I18n.tr("Open File"), "--filename", start];
        dialogProc.running = true;
    }

    function saveAs() {
        dialogProc.mode = "save";
        dialogProc.out = "";
        var start = root.docPath !== "" ? root.docPath : (root.home + "/" + (root.docName || "Untitled.txt"));
        dialogProc.command = ["zenity", "--file-selection", "--save", "--confirm-overwrite",
                              "--title", I18n.tr("Save As"), "--filename", start];
        dialogProc.running = true;
    }

    Process {
        id: statProc
        property string buf: ""
        stdout: SplitParser { onRead: d => statProc.buf += d + "\n" }
        stderr: SplitParser { onRead: d => { } }
        onExited: (code, status) => {
            var o = root.parseJsonLine(statProc.buf);
            statProc.buf = "";
            if (!o || !o.ok) return;
            if (o.exists && o.mtime_ns !== root.loadedMtimeNs) {
                if (!root.externalChanged) console.log("[mactext] external change detected");
                root.externalChanged = true;
            }
        }
    }

    function checkExternal() {
        if (root.docPath === "" || root.loading || root.saving || Date.now() < root.ignoreWatchUntil) return;
        statProc.buf = "";
        statProc.command = ["python3", "-B", "-I", root.helper, "stat", root.docPath];
        statProc.running = true;
    }

    FileView {
        id: docWatch
        path: root.docPath
        printErrors: false
        watchChanges: true
        preload: false
        blockAllReads: true
        onFileChanged: root.checkExternal()
    }

    function reloadFromDisk() {
        if (root.docPath === "") return;
        root.externalChanged = false;
        root.loadFile(root.docPath, true);
    }

    function keepOnDisk() {
        root.externalChanged = false;
        statProc.buf = "";
        statProc.command = ["python3", "-B", "-I", root.helper, "stat", root.docPath];
        statProc.running = true;
    }

    // ───────────── window actions ─────────────
    function requestClose() {
        if (root.dirty) {
            root.pendingPurpose = "close";
            root.closeConfirm = true;
        } else {
            root.forceClose = true;
            Qt.quit();
        }
    }

    function requestOpen() {
        if (root.dirty) {
            root.pendingPurpose = "open";
            root.closeConfirm = true;
        } else root.openDialog();
    }

    function requestNewWindow() {
        if (root.dirty) {
            root.pendingPurpose = "new";
            root.closeConfirm = true;
        } else root.newWindow();
    }

    function newWindow() {
        Quickshell.execDetached(["sh", "-c", "unset MACTEXT_FILE; exec qs -p \"$1\"", "sh", Quickshell.shellDir]);
    }

    function runPurpose(purpose) {
        if (purpose === "close") {
            root.forceClose = true;
            Qt.quit();
        } else if (purpose === "open") {
            root.openDialog();
        } else if (purpose === "new") {
            root.newWindow();
        }
    }

    function confirmSave() {
        if (!root.closeConfirm) return;
        root.closeConfirm = false;
        if (root.docPath !== "" && !root.readOnly) {
            root.save();
        } else {
            root.saveAs();
        }
    }

    function confirmDiscard() {
        var purpose = root.pendingPurpose;
        root.pendingPurpose = "";
        root.closeConfirm = false;
        root.runPurpose(purpose);
    }

    function confirmCancel() {
        root.closeConfirm = false;
        root.pendingPurpose = "";
        ed.focusEditor();
    }

    function allowEditLarge() {
        root.fileMode = "edit";
        root.fileReason = "";
        root.highlightEnabled = false;
        ed.focusEditor();
    }

    // ───────────── find & replace ─────────────
    function findOpts() {
        return { caseSensitive: root.caseSensitive, wholeWord: root.wholeWord, regex: root.regexMode };
    }

    function recomputeMatches(selectFirst) {
        root.regexError = "";
        if (!root.findOpen || root.query === "") {
            root.matches = [];
            root.activeMatch = -1;
            ed.matchRanges = [];
            ed.activeMatch = -1;
            return;
        }
        var b = Doc.buildRegex(root.query, root.findOpts());
        if (!b.regex) {
            root.regexError = b.error || "error";
            root.matches = [];
            root.activeMatch = -1;
            ed.matchRanges = [];
            return;
        }
        var ms = Doc.findAll(ed.text, root.query, root.findOpts(), 5000);
        root.matches = ms;
        ed.matchRanges = ms;
        if (ms.length === 0) {
            root.activeMatch = -1;
            ed.activeMatch = -1;
            return;
        }
        var idx = root.activeMatch;
        if (idx < 0 || idx >= ms.length) idx = 0;
        root.activeMatch = idx;
        ed.activeMatch = idx;
        if (selectFirst) selectMatch(idx);
    }

    function selectMatch(i) {
        if (i < 0 || i >= root.matches.length) return;
        root.activeMatch = i;
        ed.activeMatch = i;
        var m = root.matches[i];
        ed.selectRange(m.start, m.end, true);
    }

    function openFind(withReplace) {
        root.findOpen = true;
        root.replaceMode = !!withReplace;
        var sel = ed.selectedText;
        if (sel !== "" && sel.indexOf("\n") < 0 && sel.length < 200) root.query = sel;
        root.recomputeMatches(false);
        Qt.callLater(function () { findBar.focusQuery(); });
    }

    function closeFind() {
        root.findOpen = false;
        root.replaceMode = false;
        root.matches = [];
        root.activeMatch = -1;
        root.regexError = "";
        ed.matchRanges = [];
        ed.activeMatch = -1;
        ed.focusEditor();
    }

    function findNext() {
        if (!root.findOpen) { root.openFind(false); return; }
        root.recomputeMatches(false);
        if (root.matches.length === 0) return;
        var next = (root.activeMatch + 1) % root.matches.length;
        selectMatch(next);
    }

    function findPrev() {
        if (!root.findOpen) { root.openFind(false); return; }
        root.recomputeMatches(false);
        if (root.matches.length === 0) return;
        var prev = (root.activeMatch - 1 + root.matches.length) % root.matches.length;
        selectMatch(prev);
    }

    function replaceOne() {
        if (root.matches.length === 0) return;
        root.recomputeMatches(false);
        if (root.activeMatch < 0 || root.activeMatch >= root.matches.length) return;
        var m = root.matches[root.activeMatch];
        var rep = Doc.replacementText(m, root.replacement, root.findOpts());
        ed.replaceRange(m.start, m.end, rep);
        root.recomputeMatches(false);
        if (root.matches.length > 0) {
            var idx = Math.min(root.activeMatch, root.matches.length - 1);
            selectMatch(idx);
        }
    }

    function replaceAll() {
        if (root.query === "" || root.matches.length === 0) return;
        var r = Doc.replaceAll(ed.text, root.query, root.replacement, root.findOpts());
        if (r.count === 0) return;
        ed.text = r.text;
        root.recomputeMatches(false);
    }

    // ───────────── status menu ─────────────
    readonly property var menuOptions: {
        if (root.menuKind === "encoding") return ["UTF-8", "Latin-1", "UTF-16LE", "UTF-16BE"];
        if (root.menuKind === "eol") return ["LF", "CRLF"];
        if (root.menuKind === "syntax") return [
            { lang: "plain", label: "Plain Text" }, { lang: "json", label: "JSON" },
            { lang: "markdown", label: "Markdown" }, { lang: "shell", label: "Shell" },
            { lang: "python", label: "Python" }, { lang: "qml", label: "QML" },
            { lang: "js", label: "JavaScript" }, { lang: "ini", label: "INI" },
            { lang: "toml", label: "TOML" }, { lang: "yaml", label: "YAML" }
        ];
        return [];
    }

    function pickMenuOption(opt) {
        if (root.menuKind === "encoding") root.encoding = String(opt);
        else if (root.menuKind === "eol") root.eol = String(opt);
        else if (root.menuKind === "syntax") {
            root.syntaxLang = opt.lang;
            root.syntaxLabel = opt.label;
        }
        root.menuKind = "";
        ed.refreshVisible(true);
    }

    // ───────────── lifecycle ─────────────
    Component.onCompleted: {
        var fams = [];
        try { fams = Qt.fontFamilies(); } catch (e) { }
        root.monoFam = fams.indexOf("JetBrains Mono") >= 0 ? "JetBrains Mono" : "monospace";
        applyPrefs();
        prefsDirProc.running = true;
        var p = Quickshell.env("MACTEXT_FILE") || "";
        if (p !== "") loadFile(p, false);
        else ed.focusEditor();
    }

    // ───────────── window ─────────────
    Window {
        id: win
        title: root.windowTitle
        width: root.defaultWidth
        height: root.defaultHeight
        minimumWidth: 420
        minimumHeight: 300
        visible: true
        color: "transparent"
        flags: Qt.Window | Qt.FramelessWindowHint
        onClosing: function (close) {
            if (!root.forceClose) {
                close.accepted = false;
                root.requestClose();
            }
        }

        property int floatTries: 0
        onVisibleChanged: if (visible) { floatTries = 0; floatTimer.restart(); }
        Timer {
            id: floatTimer
            interval: 60
            repeat: true
            onTriggered: {
                var sel = root.titleSelector(win.title);
                try {
                    root.hlx('hl.dsp.window.float({ action = "enable", ' + sel + ' })');
                    root.hlx('hl.dsp.window.fullscreen({ mode = "maximized", action = "unset", ' + sel + ' })');
                    root.hlx('hl.dsp.window.set_prop({ prop = "border_size", value = "0", ' + sel + ' })');
                    root.hlx('hl.dsp.window.set_prop({ prop = "rounding", value = "18", ' + sel + ' })');
                    if (win.floatTries >= 2) {
                        root.hlx('hl.dsp.window.resize({ x = ' + root.defaultWidth + ', y = ' + root.defaultHeight + ', "exact", ' + sel + ' })');
                        root.hlx('hl.dsp.window.center({ ' + sel + ' })');
                    }
                } catch (e) { }
                if (++win.floatTries >= 12) stop();
            }
        }

        Shortcut { sequences: ["Ctrl+O"]; onActivated: root.requestOpen() }
        Shortcut { sequences: ["Ctrl+S"]; onActivated: root.save() }
        Shortcut { sequences: ["Ctrl+Shift+S"]; onActivated: root.saveAs() }
        Shortcut { sequences: ["Ctrl+N"]; onActivated: root.requestNewWindow() }
        Shortcut { sequences: ["Ctrl+W", "Ctrl+Q"]; onActivated: root.requestClose() }
        Shortcut { sequences: ["Ctrl+F"]; onActivated: root.openFind(false) }
        Shortcut { sequences: ["Ctrl+H"]; onActivated: root.openFind(true) }
        Shortcut { sequences: ["F3"]; onActivated: root.findNext() }
        Shortcut { sequences: ["Shift+F3"]; onActivated: root.findPrev() }
        Shortcut { sequences: ["Ctrl+Z"]; enabled: !root.closeConfirm; onActivated: ed.undo() }
        Shortcut { sequences: ["Ctrl+Shift+Z", "Ctrl+Y"]; enabled: !root.closeConfirm; onActivated: ed.redo() }
        Shortcut { sequences: ["Ctrl+="]; onActivated: root.setFontSize(root.fontSize + 1) }
        Shortcut { sequences: ["Ctrl+-"]; onActivated: root.setFontSize(root.fontSize - 1) }
        Shortcut { sequences: ["Ctrl+0"]; onActivated: root.setFontSize(13) }
        Shortcut { sequences: ["Alt+Z"]; onActivated: root.toggleWrap() }
        Shortcut {
            sequences: ["Escape"]
            onActivated: {
                if (root.closeConfirm) root.confirmCancel();
                else if (root.menuKind !== "") root.menuKind = "";
                else if (root.findOpen) root.closeFind();
            }
        }
        Shortcut {
            enabled: root.closeConfirm
            sequences: ["Return", "Enter"]
            onActivated: root.confirmSave()
        }

        Rectangle {
            id: frame
            anchors.fill: parent
            radius: 18
            color: root.pal.bg
            border.width: 1
            border.color: root.pal.rim
            clip: true

            Rectangle {
                anchors.fill: parent
                anchors.margins: 1
                radius: 17
                color: "transparent"
                border.width: 1
                border.color: root.pal.rimInner
                z: 900
            }

            Editor {
                id: ed
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: statusBar.top
                anchors.leftMargin: 0
                anchors.rightMargin: 0
                anchors.topMargin: root.editorTopOffset
                anchors.bottomMargin: 10
                visible: !root.errorOpen
                pal: root.pal
                uiFont: root.fam
                monoFont: root.monoFam
                fontSize: root.fontSize
                wrap: root.wrap
                mono: root.mono
                lineNumbers: root.lineNumbers
                syntaxLang: root.syntaxLang
                highlightEnabled: root.highlightEnabled
                truncated: root.truncated
                readOnly: root.readOnly || root.errorOpen
                onEdited: {
                    if (root.findOpen) root.recomputeMatches(false);
                }
                onCursorMoved: function (line, col) { root.curLine = line; root.curCol = col; }
            }

            // toolbar
            Item {
                id: toolbar
                x: 10
                y: 10
                width: parent.width - 20
                height: 40
                z: 20

                GlassSlab {
                    anchors.fill: parent
                    cornerR: 14
                    baseColor: root.pal.glassBase
                    dark: root.pal.dark
                    glass: root.glassOk
                    shaderUrl: root.shaderUrl
                    liquid: 1.0
                    rim: 0.45
                    grain: 0.03
                    tint: 0.42
                    onFailed: root.glassOk = false
                }

                DragHandler {
                    target: null
                    onActiveChanged: if (active) win.startSystemMove()
                }

                Item {
                    id: lights
                    x: 14
                    width: 55
                    height: 13
                    anchors.verticalCenter: parent.verticalCenter
                    Row {
                        spacing: 8
                        Repeater {
                            model: [
                                { key: "close", c: root.pal.tlClose, g: "×" },
                                { key: "min", c: root.pal.tlMin, g: "−" },
                                { key: "max", c: root.pal.tlMax, g: "↗" }
                            ]
                            delegate: Rectangle {
                                required property var modelData
                                width: 13
                                height: 13
                                radius: 6.5
                                color: (win.active || lightsMa.containsMouse) ? modelData.c : root.pal.tlOff
                                border.width: 1
                                border.color: (win.active || lightsMa.containsMouse) ? Qt.darker(modelData.c, 1.12) : "transparent"
                                TLGlyph {
                                    anchors.fill: parent
                                    kind: parent.modelData.g
                                    opacity: lightsMa.containsMouse ? 1 : 0
                                }
                            }
                        }
                    }
                    MouseArea {
                        id: lightsMa
                        anchors.fill: parent
                        hoverEnabled: true
                        onClicked: function (mouse) {
                            if (mouse.x < 21) root.requestClose();
                            else if (mouse.x < 42) win.visibility = Window.Minimized;
                        }
                    }
                }

                Rectangle {
                    id: dirtyDot
                    x: lights.x + lights.width + 14
                    anchors.verticalCenter: parent.verticalCenter
                    width: 8
                    height: 8
                    radius: 4
                    visible: root.dirty
                    color: root.pal.accent
                    MouseArea {
                        id: dotMa
                        anchors.fill: parent
                        anchors.margins: -6
                        hoverEnabled: true
                        onEntered: root.showTip(I18n.tr("Edited"))
                        onExited: root.hideTip()
                    }
                }

                Text {
                    id: fileName
                    x: lights.x + lights.width + 28
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(40, toggleRow.x - x - 12)
                    textFormat: Text.PlainText
                    text: root.docName
                    color: root.pal.text
                    font.family: root.fw(Font.DemiBold)
                    font.pixelSize: 13
                    elide: Text.ElideMiddle
                }

                Text {
                    visible: root.readOnly
                    anchors.right: toggleRow.left
                    anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    text: "🔒"
                    font.pixelSize: 12
                }

                Row {
                    id: toggleRow
                    anchors.right: parent.right
                    anchors.rightMargin: 10
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4
                    component ToolGlyph: Rectangle {
                        id: tb
                        property string glyph: ""
                        property bool active: false
                        property string tip: ""
                        signal clicked()
                        width: 32
                        height: 32
                        radius: 10
                        color: tb.active ? Qt.rgba(root.pal.accent.r, root.pal.accent.g, root.pal.accent.b, 0.24)
                                         : (tbMa.pressed ? root.pal.buttonPressed : (tbMa.containsMouse ? root.pal.hover : "transparent"))
                        border.width: 1
                        border.color: tb.active ? Qt.rgba(root.pal.accent.r, root.pal.accent.g, root.pal.accent.b, 0.55) : "transparent"
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: tb.glyph
                            color: tb.active ? root.pal.accent : root.pal.text2
                            font.family: root.monoFam
                            font.pixelSize: 13
                        }
                        MouseArea {
                            id: tbMa
                            anchors.fill: parent
                            hoverEnabled: true
                            onClicked: tb.clicked()
                            onEntered: root.showTip(tb.tip)
                            onExited: root.hideTip()
                        }
                    }
                    ToolGlyph { glyph: "↵"; active: root.wrap; tip: I18n.tr("Wrap Lines (Alt+Z)"); onClicked: root.toggleWrap() }
                    ToolGlyph { glyph: "#"; active: root.lineNumbers; tip: I18n.tr("Line Numbers"); onClicked: root.toggleLineNumbers() }
                    ToolGlyph { glyph: "Aa"; active: !root.mono; tip: I18n.tr("Monospace / Proportional"); onClicked: root.toggleMono() }
                    ToolGlyph { glyph: "⌕"; active: root.findOpen; tip: I18n.tr("Find (Ctrl+F)"); onClicked: root.findOpen ? root.closeFind() : root.openFind(false) }
                }
            }

            Rectangle {
                visible: root.tipText !== ""
                z: 500
                anchors.horizontalCenter: parent.horizontalCenter
                y: 54
                width: tipLbl.implicitWidth + 18
                height: 24
                radius: 10
                color: root.pal.card
                border.width: 1
                border.color: root.pal.border
                Text {
                    id: tipLbl
                    anchors.centerIn: parent
                    textFormat: Text.PlainText
                    text: root.tipText
                    color: root.pal.text
                    font.family: root.fam
                    font.pixelSize: 11
                }
            }

            // external change banner
            Rectangle {
                id: externalBanner
                visible: root.externalChanged
                x: 10
                y: root.bannerTop
                width: parent.width - 20
                height: 36
                radius: 12
                color: root.pal.card
                border.width: 1
                border.color: root.pal.border
                z: 25
                Text {
                    x: 14
                    anchors.verticalCenter: parent.verticalCenter
                    textFormat: Text.PlainText
                    text: I18n.tr("File changed on disk")
                    color: root.pal.text
                    font.family: root.fw(Font.DemiBold)
                    font.pixelSize: 12
                }
                Row {
                    anchors.right: parent.right
                    anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6
                    SmallButton { label: I18n.tr("Keep"); onClicked: root.keepOnDisk() }
                    SmallButton { label: I18n.tr("Reload"); primary: true; onClicked: root.reloadFromDisk() }
                }
            }

            // read-only / large-file banner
            Rectangle {
                id: guardBanner
                visible: root.guardVisible
                x: 10
                y: root.bannerTop + (root.externalChanged ? root.bannerStep : 0)
                width: parent.width - 20
                height: 36
                radius: 12
                color: root.pal.card
                border.width: 1
                border.color: root.pal.border
                z: 24
                Text {
                    x: 14
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.max(60, parent.width - actions.width - 28)
                    textFormat: Text.PlainText
                    text: root.fileReason === "large"
                        ? I18n.tr("Large file – opened read-only")
                        : I18n.tr("Read-only – no write permission")
                    color: root.pal.text
                    font.family: root.fw(Font.DemiBold)
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
                Row {
                    id: actions
                    anchors.right: parent.right
                    anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6
                    SmallButton {
                        visible: root.fileReason === "large"
                        label: I18n.tr("Edit Anyway")
                        onClicked: root.allowEditLarge()
                    }
                    SmallButton { label: I18n.tr("Save a Copy"); primary: true; onClicked: root.saveAs() }
                }
            }

            // find / replace bar
            FindBar {
                id: findBar
                visible: root.findOpen || opacity > 0.01
                opacity: root.findOpen ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
                x: (parent.width - width) / 2
                y: root.editorTopOffset - 4
                Behavior on y { NumberAnimation { duration: 160; easing.type: Easing.OutCubic } }
                z: 30
                pal: root.pal
                fontFamily: root.fam
                dark: root.pal.dark
                glassOk: root.glassOk
                shaderUrl: root.shaderUrl
                replaceMode: root.replaceMode
                query: root.query
                replacement: root.replacement
                caseSensitive: root.caseSensitive
                wholeWord: root.wholeWord
                regex: root.regexMode
                matchLabel: (root.activeMatch >= 0 ? root.activeMatch + 1 : 0) + "/" + root.matches.length
                regexError: root.regexError
                onQueryEdited: function (text) {
                    root.query = text;
                    root.activeMatch = 0;
                    root.recomputeMatches(true);
                }
                onReplacementEdited: function (text) { root.replacement = text; }
                onCaseToggled: { root.caseSensitive = !root.caseSensitive; root.recomputeMatches(true); }
                onWordToggled: { root.wholeWord = !root.wholeWord; root.recomputeMatches(true); }
                onRegexToggled: { root.regexMode = !root.regexMode; root.recomputeMatches(true); }
                onNextRequested: root.findNext()
                onPrevRequested: root.findPrev()
                onReplaceOneRequested: root.replaceOne()
                onReplaceAllRequested: root.replaceAll()
                onCloseRequested: root.closeFind()
                onGlassFailed: root.glassOk = false
            }

            // status bar
            StatusBar {
                id: statusBar
                x: 10
                y: parent.height - 34
                width: parent.width - 20
                height: 24
                z: 20
                pal: root.pal
                fontFamily: root.fam
                monoFont: root.monoFam
                dark: root.pal.dark
                glassOk: root.glassOk
                shaderUrl: root.shaderUrl
                line: root.curLine
                col: root.curCol
                charCount: Doc.countChars(ed.text)
                encoding: root.encoding
                eol: root.eol
                syntaxLabel: root.syntaxLabel
                readOnly: root.readOnly
                truncated: root.truncated
                onEncodingClicked: root.menuKind = root.menuKind === "encoding" ? "" : "encoding"
                onEolClicked: root.menuKind = root.menuKind === "eol" ? "" : "eol"
                onSyntaxClicked: root.menuKind = root.menuKind === "syntax" ? "" : "syntax"
            }

            // status menu
            Rectangle {
                visible: root.menuKind !== ""
                z: 40
                x: parent.width - width - 10
                y: statusBar.y - height - 6
                width: 190
                height: Math.min(280, menuCol.implicitHeight + 12)
                radius: 12
                color: root.pal.card
                border.width: 1
                border.color: root.pal.border
                Column {
                    id: menuCol
                    x: 6
                    y: 6
                    width: parent.width - 12
                    Repeater {
                        model: root.menuOptions
                        delegate: Rectangle {
                            required property var modelData
                            width: menuCol.width
                            height: 26
                            radius: 8
                            color: menuMa.containsMouse ? root.pal.hover : "transparent"
                            readonly property string key: typeof modelData === "object" ? modelData.label : String(modelData)
                            readonly property string value: typeof modelData === "object" ? modelData.lang : String(modelData)
                            Text {
                                x: 8
                                anchors.verticalCenter: parent.verticalCenter
                                textFormat: Text.PlainText
                                text: parent.key
                                color: root.pal.text
                                font.family: root.fam
                                font.pixelSize: 12
                            }
                            MouseArea {
                                id: menuMa
                                anchors.fill: parent
                                hoverEnabled: true
                                onClicked: root.pickMenuOption(modelData)
                            }
                        }
                    }
                }
            }

            // error card
            Rectangle {
                visible: root.errorOpen
                z: 60
                anchors.fill: parent
                radius: 18
                color: root.pal.scrim
                MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }
                Rectangle {
                    anchors.centerIn: parent
                    width: 340
                    height: 176
                    radius: 14
                    color: root.pal.card
                    border.width: 1
                    border.color: root.pal.border
                    Text {
                        x: 0
                        y: 28
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Can't open file")
                        color: root.pal.text
                        font.family: root.fw(Font.DemiBold)
                        font.pixelSize: 16
                    }
                    Text {
                        x: 24
                        y: 66
                        width: parent.width - 48
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: root.errorText
                        color: root.pal.text2
                        font.family: root.fam
                        font.pixelSize: 13
                    }
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 18
                        width: 96
                        height: 28
                        radius: 10
                        color: root.pal.accent
                        Text {
                            anchors.centerIn: parent
                            textFormat: Text.PlainText
                            text: I18n.tr("Close")
                            color: root.pal.onAccent
                            font.family: root.fw(Font.DemiBold)
                            font.pixelSize: 13
                        }
                        MouseArea { anchors.fill: parent; onClicked: { root.forceClose = true; Qt.quit(); } }
                    }
                }
            }

            // close confirmation
            Rectangle {
                visible: root.closeConfirm
                z: 1000
                anchors.fill: parent
                radius: 18
                color: root.pal.scrim
                MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }
                Rectangle {
                    anchors.centerIn: parent
                    width: 372
                    height: 192
                    radius: 14
                    color: root.pal.card
                    border.width: 1
                    border.color: root.pal.border
                    Text {
                        x: 0
                        y: 26
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        textFormat: Text.PlainText
                        text: I18n.tr("Save changes?")
                        color: root.pal.text
                        font.family: root.fw(Font.DemiBold)
                        font.pixelSize: 16
                    }
                    Text {
                        x: 24
                        y: 62
                        width: parent.width - 48
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: I18n.tr("“%1” has unsaved changes.").replace("%1", root.docName)
                        color: root.pal.text2
                        font.family: root.fam
                        font.pixelSize: 13
                    }
                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        anchors.bottomMargin: 18
                        spacing: 8
                        component DialogButton: Rectangle {
                            id: db
                            property string label: ""
                            property bool primary: false
                            signal clicked()
                            width: Math.max(84, lbl.implicitWidth + 24)
                            height: 30
                            radius: 10
                            color: db.primary ? root.pal.accent : (dbMa.pressed ? root.pal.buttonPressed : root.pal.button)
                            border.width: db.primary ? 0 : 1
                            border.color: root.pal.border
                            Text {
                                id: lbl
                                anchors.centerIn: parent
                                textFormat: Text.PlainText
                                text: db.label
                                color: db.primary ? root.pal.onAccent : root.pal.text
                                font.family: root.fw(db.primary ? Font.DemiBold : Font.Normal)
                                font.pixelSize: 13
                            }
                            MouseArea { id: dbMa; anchors.fill: parent; onClicked: db.clicked() }
                        }
                        DialogButton { label: I18n.tr("Cancel"); onClicked: root.confirmCancel() }
                        DialogButton { label: I18n.tr("Don't Save"); onClicked: root.confirmDiscard() }
                        DialogButton { label: I18n.tr("Save"); primary: true; onClicked: root.confirmSave() }
                    }
                }
            }
        }
    }
}
