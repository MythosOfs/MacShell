import QtQuick
import "docmodel.js" as Doc
import "Highlight.js" as Highlight

Item {
    id: ed

    property alias text: edit.text
    property alias cursorPosition: edit.cursorPosition
    property alias selectionStart: edit.selectionStart
    property alias selectionEnd: edit.selectionEnd
    property alias selectedText: edit.selectedText
    property alias lineCount: edit.lineCount
    property bool wrap: false
    property bool mono: true
    property int fontSize: 12
    property string uiFont: "Open Runde"
    property string monoFont: "monospace"
    property bool readOnly: false
    property bool lineNumbers: true
    property string syntaxLang: "plain"
    property bool highlightEnabled: true
    property bool truncated: false
    property var pal: ({})
    property var matchRanges: []
    property int activeMatch: -1
    property bool suppressEdits: false
    property var lineStarts: [0]
    property var matchRects: []
    property var overlayRange: [-1, -1]
    property var matchRange: [-1, -1]
    property var overlayLines: []
    property var overlayTokens: []

    readonly property real padLeft: 20
    readonly property real padRight: 20
    readonly property real padTop: 16
    readonly property real padBottom: 24
    readonly property string editorFont: mono ? monoFont : uiFont
    readonly property bool overlayActive: highlightEnabled && !wrap && syntaxLang !== "plain" && !truncated && text.length <= Doc.HIGHLIGHT_LIMIT
    readonly property int digits: Math.max(2, String(Math.max(1, lineCount)).length)
    readonly property real gutterWidth: lineNumbers ? Math.max(42, digits * 9 + 20) : 0

    signal edited()
    signal cursorMoved(int line, int col)

    function focusEditor() { edit.forceActiveFocus(); }
    function scrollToTop() { scroll.contentY = 0; scroll.contentX = 0; refreshVisible(true); }
    function undo() { try { edit.undo(); } catch (e) { } }
    function redo() { try { edit.redo(); } catch (e) { } }

    function recomputeLineStarts() {
        var s = edit.text;
        var starts = [0];
        for (var i = 0; i < s.length; i++) {
            if (s.charCodeAt(i) === 10) starts.push(i + 1);
        }
        lineStarts = starts;
    }

    function lineAtOffset(pos) {
        var starts = lineStarts;
        var lo = 0, hi = starts.length - 1, ans = 0;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            if (starts[mid] <= pos) { ans = mid; lo = mid + 1; }
            else hi = mid - 1;
        }
        return ans;
    }

    function updateCursorInfo() {
        var pos = Math.max(0, Math.min(edit.length, edit.cursorPosition));
        var li = lineAtOffset(pos);
        var col = pos - lineStarts[li] + 1;
        cursorMoved(li + 1, col);
    }

    function firstVisibleLine() {
        var starts = lineStarts;
        if (!starts || starts.length === 0) return 0;
        var top = scroll.contentY - edit.y;
        var lo = 0, hi = starts.length - 1, ans = 0;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            var r = edit.positionToRectangle(starts[mid]);
            if (r.y + r.height >= top) { ans = mid; hi = mid - 1; }
            else lo = mid + 1;
        }
        return ans;
    }

    function lastVisibleLine(first) {
        var starts = lineStarts;
        if (!starts || starts.length === 0) return 0;
        var bottom = scroll.contentY + scroll.height - edit.y;
        var lo = first, hi = starts.length - 1, ans = first;
        while (lo <= hi) {
            var mid = (lo + hi) >> 1;
            var r = edit.positionToRectangle(starts[mid]);
            if (r.y <= bottom) { ans = mid; lo = mid + 1; }
            else hi = mid - 1;
        }
        return Math.min(starts.length - 1, ans + 1);
    }

    function refreshOverlay(force) {
        if (!overlayActive) {
            overlayLines = [];
            overlayTokens = [];
            overlayRange = [-1, -1];
            return;
        }
        var first = firstVisibleLine();
        var last = lastVisibleLine(first);
        if (!force && overlayRange[0] === first && overlayRange[1] === last) return;
        overlayRange = [first, last];
        var all = Highlight.highlightLineTokens(edit.text, syntaxLang, first, last);
        if (all === null) {
            overlayLines = [];
            overlayTokens = [];
            return;
        }
        var starts = lineStarts;
        var plain = [];
        var colored = [];
        var syn = pal.syntax || {};
        for (var i = 0; i < all.length; i++) {
            var li = first + i;
            if (li >= starts.length) break;
            var lineStart = starts[li];
            var lineEnd = li + 1 < starts.length ? starts[li + 1] - 1 : edit.text.length;
            if (lineEnd > lineStart && edit.text.charCodeAt(lineEnd - 1) === 13) lineEnd--;
            var lineText = edit.text.slice(lineStart, lineEnd);
            var rect = edit.positionToRectangle(lineStart);
            plain.push({ x: edit.x + rect.x, y: edit.y + rect.y, text: lineText });
            var off = lineStart;
            var toks = all[i];
            for (var k = 0; k < toks.length; k++) {
                var tk = toks[k];
                if (tk.c && syn[tk.c]) {
                    var tr = edit.positionToRectangle(off);
                    colored.push({ x: edit.x + tr.x, y: edit.y + tr.y, t: tk.t, color: syn[tk.c] });
                }
                off += tk.t.length;
            }
        }
        overlayLines = plain;
        overlayTokens = colored;
    }

    function refreshMatches(force) {
        if (!matchRanges || matchRanges.length === 0) {
            matchRects = [];
            matchRange = [-1, -1];
            return;
        }
        var first = firstVisibleLine();
        var last = lastVisibleLine(first);
        if (!force && matchRange[0] === first && matchRange[1] === last) return;
        matchRange = [first, last];
        var starts = lineStarts;
        var visStart = starts[Math.max(0, first)] || 0;
        var visEnd = (starts[Math.min(starts.length - 1, last + 1)] || edit.length);
        var out = [];
        for (var i = 0; i < matchRanges.length; i++) {
            var mr = matchRanges[i];
            if (mr.end < visStart) continue;
            if (mr.start > visEnd) break;
            var s = mr.start, e = mr.end;
            var li = lineAtOffset(s);
            while (s < e && li < starts.length) {
                var lineStart = starts[li];
                var lineEnd = li + 1 < starts.length ? starts[li + 1] - 1 : edit.length;
                if (lineEnd > lineStart && edit.text.charCodeAt(lineEnd - 1) === 13) lineEnd--;
                var segStart = Math.max(s, lineStart);
                var segEnd = Math.min(e, lineEnd);
                if (segEnd > segStart) {
                    var r1 = edit.positionToRectangle(segStart);
                    var r2 = edit.positionToRectangle(segEnd);
                    if (Math.abs(r2.y - r1.y) < 1) {
                        out.push({ x: edit.x + r1.x, y: edit.y + r1.y, w: Math.max(2, r2.x - r1.x), h: r1.height, active: i === activeMatch });
                    } else {
                        out.push({ x: edit.x + r1.x, y: edit.y + r1.y, w: Math.max(2, edit.width - r1.x), h: r1.height, active: i === activeMatch });
                    }
                }
                s = Math.max(segEnd, lineEnd + 1);
                li++;
            }
        }
        matchRects = out;
    }

    function refreshVisible(force) {
        if (force) {
            overlayRange = [-1, -1];
            matchRange = [-1, -1];
        }
        refreshOverlay(force);
        refreshMatches(force);
    }

    function ensureVisible(offset) {
        var r = edit.positionToRectangle(offset);
        var margin = 48;
        if (r.y < scroll.contentY + margin) scroll.contentY = Math.max(0, r.y - margin);
        else if (r.y + r.height > scroll.contentY + scroll.height - margin) {
            scroll.contentY = Math.max(0, Math.min(scroll.contentHeight - scroll.height, r.y + r.height - scroll.height + margin));
        }
        var leftEdge = edit.x + r.x;
        if (leftEdge < scroll.contentX + margin) scroll.contentX = Math.max(0, leftEdge - margin);
        else if (leftEdge > scroll.contentX + scroll.width - margin) {
            scroll.contentX = Math.max(0, Math.min(scroll.contentWidth - scroll.width, leftEdge - scroll.width + margin));
        }
    }

    function selectRange(start, end, scroll) {
        var s = Math.max(0, Math.min(edit.length, start));
        var e = Math.max(s, Math.min(edit.length, end));
        edit.select(s, e);
        edit.cursorPosition = e;
        if (scroll !== false) ensureVisible(s);
    }

    function replaceRange(start, end, replacement) {
        edit.remove(start, end);
        edit.insert(start, replacement);
        edit.cursorPosition = start + replacement.length;
    }

    function lineBounds(lineIndex) {
        var starts = lineStarts;
        var li = Math.max(0, Math.min(starts.length - 1, lineIndex));
        var start = starts[li];
        var end = li + 1 < starts.length ? starts[li + 1] - 1 : edit.length;
        if (end > start && edit.text.charCodeAt(end - 1) === 13) end--;
        return { start: start, end: end, line: li };
    }

    function indentSelection(unindent) {
        if (ed.readOnly) return;
        var selS = edit.selectionStart;
        var selE = edit.selectionEnd;
        if (selS === selE) {
            if (unindent) {
                var b = lineBounds(lineAtOffset(edit.cursorPosition));
                var lineText = edit.text.slice(b.start, b.end);
                var lead = /^ {1,4}/.exec(lineText);
                if (lead) {
                    var rm = Math.min(lead[0].length, edit.cursorPosition - b.start);
                    if (rm > 0) replaceRange(edit.cursorPosition - rm, edit.cursorPosition, "");
                }
            } else {
                replaceRange(selS, selE, "    ");
            }
            return;
        }
        var firstLine = lineAtOffset(selS);
        var lastLine = lineAtOffset(selE > selS ? selE - 1 : selS);
        var startPos = lineStarts[firstLine];
        var endPos = lastLine + 1 < lineStarts.length ? lineStarts[lastLine + 1] - 1 : edit.text.length;
        var chunk = edit.text.slice(startPos, endPos);
        var lines = chunk.split("\n");
        var out = [];
        for (var i = 0; i < lines.length; i++) {
            if (unindent) out.push(lines[i].replace(/^ {1,4}/, ""));
            else out.push("    " + lines[i]);
        }
        var newChunk = out.join("\n");
        var newS = selS, newE = selE;
        if (selS === startPos) newS = startPos + (unindent ? Math.max(0, lines[0].length - out[0].length) : 4);
        newE = selE + (newChunk.length - chunk.length);
        edit.text = edit.text.slice(0, startPos) + newChunk + edit.text.slice(endPos);
        ed.selectRange(newS, Math.max(newS, newE), false);
    }

    function autoIndent() {
        if (ed.readOnly) return;
        var pos = edit.cursorPosition;
        if (edit.selectionStart !== edit.selectionEnd) {
            edit.remove(edit.selectionStart, edit.selectionEnd);
            pos = edit.selectionStart;
        }
        var b = lineBounds(lineAtOffset(pos));
        var before = edit.text.slice(b.start, pos);
        var indent = (/^[ \t]*/.exec(before) || [""])[0];
        var extra = "";
        var trimmed = before.replace(/\s+$/, "");
        var lastCh = trimmed.charAt(trimmed.length - 1);
        if (lastCh === "{" || lastCh === "[" || lastCh === "(") extra = "    ";
        else if (lastCh === ":" && (ed.syntaxLang === "python" || ed.syntaxLang === "yaml")) extra = "    ";
        var ins = "\n" + indent + extra;
        edit.insert(pos, ins);
        edit.cursorPosition = pos + ins.length;
        edit.selectionStart = edit.cursorPosition;
        edit.selectionEnd = edit.cursorPosition;
    }

    function toggleComment() {
        if (ed.readOnly) return;
        var prefix = "";
        if (ed.syntaxLang === "shell" || ed.syntaxLang === "python" || ed.syntaxLang === "yaml" || ed.syntaxLang === "ini" || ed.syntaxLang === "toml") prefix = "# ";
        else if (ed.syntaxLang === "qml" || ed.syntaxLang === "js") prefix = "// ";
        else return;
        var selS = edit.selectionStart;
        var selE = edit.selectionEnd;
        var pos = selS === selE ? edit.cursorPosition : selS;
        var firstLine = lineAtOffset(selS === selE ? pos : selS);
        var lastLine = lineAtOffset(selE > selS ? selE - 1 : pos);
        var startPos = lineStarts[firstLine];
        var endPos = lastLine + 1 < lineStarts.length ? lineStarts[lastLine + 1] - 1 : edit.text.length;
        var chunk = edit.text.slice(startPos, endPos);
        var lines = chunk.split("\n");
        var bare = prefix.replace(/\s+$/, "");
        var allCommented = true;
        for (var i = 0; i < lines.length; i++) {
            if (lines[i].trim() === "") continue;
            var t = lines[i].replace(/^\s+/, "");
            if (t.indexOf(bare) !== 0) { allCommented = false; break; }
        }
        var out = [];
        for (var j = 0; j < lines.length; j++) {
            if (lines[j].trim() === "") { out.push(lines[j]); continue; }
            if (allCommented) {
                out.push(lines[j].replace(new RegExp("^(\\s*)" + bare.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + " ?"), "$1"));
            } else {
                out.push(lines[j].replace(/^(\s*)/, "$1" + prefix));
            }
        }
        var newChunk = out.join("\n");
        var delta = newChunk.length - chunk.length;
        var newPos = Math.max(startPos, Math.min(startPos + newChunk.length, pos + (selS === selE ? delta : 0)));
        edit.text = edit.text.slice(0, startPos) + newChunk + edit.text.slice(endPos);
        if (selS === selE) {
            edit.cursorPosition = newPos;
        } else {
            ed.selectRange(selS, Math.max(selS, selE + delta), false);
        }
    }

    onOverlayActiveChanged: refreshVisible(true)
    onSyntaxLangChanged: refreshVisible(true)
    onPalChanged: refreshVisible(true)
    onFontSizeChanged: refreshVisible(true)
    onMonoChanged: refreshVisible(true)
    onWrapChanged: refreshVisible(true)
    onHighlightEnabledChanged: refreshVisible(true)
    onTruncatedChanged: refreshVisible(true)
    onMatchRangesChanged: refreshVisible(true)
    onActiveMatchChanged: refreshVisible(true)

    Rectangle {
        anchors.fill: parent
        color: "transparent"
    }

    Gutter {
        id: gutter
        x: 0
        y: 0
        width: ed.gutterWidth
        height: ed.height
        visible: ed.lineNumbers
        editor: edit
        flick: scroll
        lineStarts: ed.lineStarts
        fontSize: Math.max(8, ed.fontSize - 1)
        fontFamily: ed.monoFont
        textColor: ed.pal.lineNumber || ed.pal.text3
        bgColor: ed.pal.gutterBg || "transparent"
        sepColor: ed.pal.gutterSep || "transparent"
    }

    Flickable {
        id: scroll
        x: ed.gutterWidth
        y: 0
        width: Math.max(1, ed.width - ed.gutterWidth)
        height: ed.height
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.AutoFlickIfNeeded
        contentWidth: Math.max(width, edit.x + (ed.wrap ? edit.width : edit.contentWidth) + ed.padRight)
        contentHeight: Math.max(height, edit.y + edit.contentHeight + ed.padBottom)
        onContentYChanged: ed.refreshVisible(false)
        onHeightChanged: ed.refreshVisible(true)
        onWidthChanged: ed.refreshVisible(true)

        Repeater {
            model: ed.overlayActive ? ed.overlayLines : []
            delegate: Text {
                required property var modelData
                z: 0
                x: modelData.x
                y: modelData.y
                text: modelData.text
                textFormat: Text.PlainText
                wrapMode: Text.NoWrap
                color: ed.pal.text
                font.family: ed.editorFont
                font.pixelSize: ed.fontSize
            }
        }

        Repeater {
            model: ed.overlayActive ? ed.overlayTokens : []
            delegate: Text {
                required property var modelData
                z: 2
                x: modelData.x
                y: modelData.y
                text: modelData.t
                textFormat: Text.PlainText
                wrapMode: Text.NoWrap
                color: modelData.color
                font.family: ed.editorFont
                font.pixelSize: ed.fontSize
            }
        }

        Repeater {
            model: ed.matchRects
            delegate: Rectangle {
                required property var modelData
                z: 2
                x: modelData.x
                y: modelData.y
                width: modelData.w
                height: modelData.h
                radius: 2
                color: modelData.active ? (ed.pal.findActive || ed.pal.accent) : (ed.pal.findMatch || ed.pal.accent)
                opacity: modelData.active ? 0.55 : 0.32
            }
        }

        TextEdit {
            id: edit
            x: ed.padLeft
            y: ed.padTop
            width: ed.wrap ? Math.max(40, scroll.width - ed.padLeft - ed.padRight) : 100000
            height: Math.max(ed.fontSize * 1.4, contentHeight)
            textFormat: TextEdit.PlainText
            wrapMode: ed.wrap ? TextEdit.Wrap : TextEdit.NoWrap
            selectByMouse: true
            persistentSelection: true
            readOnly: ed.readOnly
            cursorVisible: !ed.readOnly
            activeFocusOnPress: true
            color: ed.overlayActive ? "transparent" : ed.pal.text
            selectionColor: ed.pal.selection
            selectedTextColor: ed.overlayActive ? "transparent" : ed.pal.text
            font.family: ed.editorFont
            font.pixelSize: ed.fontSize
            z: 3
            onTextChanged: {
                ed.recomputeLineStarts();
                ed.refreshVisible(true);
                ed.updateCursorInfo();
                if (!ed.suppressEdits) ed.edited();
            }
            onCursorPositionChanged: {
                ed.updateCursorInfo();
                if (ed.overlayActive) Qt.callLater(function () { ed.refreshVisible(false); });
            }
            onActiveFocusChanged: if (activeFocus) ed.overlayActive && Qt.callLater(function () { ed.refreshVisible(false); });
            Keys.onPressed: function (event) {
                if (event.key === Qt.Key_Tab) {
                    ed.indentSelection(event.modifiers & Qt.ShiftModifier);
                    event.accepted = true;
                } else if (event.key === Qt.Key_Backtab) {
                    ed.indentSelection(true);
                    event.accepted = true;
                } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                    if (!ed.readOnly) {
                        ed.autoIndent();
                        event.accepted = true;
                    }
                } else if (event.key === Qt.Key_Slash && (event.modifiers & Qt.ControlModifier)) {
                    ed.toggleComment();
                    event.accepted = true;
                } else if (event.key === Qt.Key_A && (event.modifiers & Qt.ControlModifier)) {
                    edit.selectAll();
                    event.accepted = true;
                }
            }
        }

        Rectangle {
            id: scrollThumb
            visible: scroll.contentHeight > scroll.height
            x: scroll.width - 8
            y: scroll.contentY + Math.max(0, scroll.height * (scroll.contentY / Math.max(1, scroll.contentHeight)))
            width: 4
            height: Math.max(28, scroll.height * (scroll.height / Math.max(1, scroll.contentHeight)))
            radius: 2
            color: ed.pal.text3
            opacity: 0.45
            z: 4
        }
    }

    Component.onCompleted: {
        recomputeLineStarts();
        Qt.callLater(function () { refreshVisible(true); updateCursorInfo(); });
    }
}
