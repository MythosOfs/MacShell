import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import "shared/I18n.js" as I18n
import "shared/FileUrl.js" as FileUrl

Scope {
    property var barCtx: null
    readonly property string shotFinishScript: [
        "d=\"$1\"; sv=\"$2\"; cl=\"$3\"; nt=\"$4\"; tmp=\"$5\"; g=\"$6\"; dk=\"$7\"; ss=\"$8\"; wm=\"$9\"; wa=\"${10}\"; wb=\"${11}\"; wc=\"${12}\"",
        "mkdir -p -m 700 -- \"$(dirname \"$tmp\")\" 2>/dev/null || true",
        "if [ \"$g\" = '@' ]; then :; elif [ -n \"$g\" ]; then timeout 10 grim -g \"$g\" \"$tmp\"; else timeout 10 grim \"$tmp\"; fi || exit 1",
        "[ -s \"$tmp\" ] || exit 1",
        "f=\"$tmp\"",
        "store() {",
        "  d=\"$1\"",
        "  b=\"$d/Screenshot-$(date +%F_%H-%M-%S)\"; n=\"$b.png\"; i=2",
        "  while [ -e \"$n\" ]; do",
        "    [ \"$i\" -le 1000 ] || return 1",
        "    n=\"$b-$i.png\"; i=$((i + 1))",
        "  done",
        "  stage=\"$d/.macshot-$$.png.part\"",
        "  if mkdir -p -- \"$d\"; then",
        "    if mv -f -- \"$tmp\" \"$stage\" && [ -s \"$stage\" ] && [ ! -e \"$tmp\" ]; then",
        "      f=\"$stage\"",
        "    elif [ -s \"$tmp\" ]; then",
        "      [ -e \"$stage\" ] && [ ! -s \"$stage\" ] && rm -f -- \"$stage\"",
        "      f=\"$tmp\"",
        "    elif [ -s \"$stage\" ]; then",
        "      f=\"$stage\"",
        "    fi",
        "    if [ \"$f\" = \"$stage\" ]; then",
        "      [ -n \"$ss\" ] && [ -n \"$wm\" ] && python3 -S -B \"$ss\" tag -- \"$stage\" \"$wm\" \"$wa\" \"$wb\" \"$wc\" 2>/dev/null || true",
        "      if mv -f -- \"$stage\" \"$n\" && [ -s \"$n\" ] && [ ! -e \"$stage\" ]; then",
        "        f=\"$n\"",
        "      elif [ -s \"$stage\" ]; then",
        "        f=\"$stage\"",
        "      elif [ -s \"$n\" ]; then",
        "        f=\"$n\"",
        "      fi",
        "    fi",
        "  fi",
        "}",
        "pics() {",
        "  p=\"$(xdg-user-dir PICTURES 2>/dev/null)\"",
        "  { [ -z \"$p\" ] || [ \"$p\" = \"$HOME\" ]; } && p=\"$HOME/Pictures\"",
        "  printf '%s/Screenshots\\n' \"${p%/}\"",
        "}",
        "if [ \"$sv\" = 1 ]; then",
        "  if [ \"$dk\" = 1 ]; then",
        "    d=\"$(xdg-user-dir DESKTOP 2>/dev/null)\"",
        "    { [ -z \"$d\" ] || [ \"$d\" = \"$HOME\" ]; } && d=\"$HOME/Desktop\"",
        "  else",
        "    { [ -z \"$d\" ] || [ \"$d\" = \"$HOME\" ]; } && d=\"$(pics)\"",
        "  fi",
        "  case \"$d\" in '~') d=\"$HOME\";; '~/'*) d=\"$HOME/${d#'~/'}\";; esac",
        "  store \"$d\"",
        "fi",
        "[ -s \"$f\" ] || exit 1",
        "copied=0",
        "if [ \"$cl\" = 1 ] && timeout 10 wl-copy --type image/png < \"$f\"; then copied=1; fi",
        "if [ \"$sv\" != 1 ] && [ \"$copied\" = 1 ]; then",
        "  [ \"$nt\" = 1 ] && notify-send -a macbar \"${13}\" \"${14}\"",
        "  rm -f -- \"$tmp\"",
        "else",
        "  # tmp is gone after a logout: use the default folder instead, and never call a file in tmp saved",
        "  if [ \"$f\" = \"$tmp\" ]; then nt=1; store \"$(pics)\"; fi",
        "  if [ \"$f\" = \"$tmp\" ]; then notify-send -a macbar \"${16}\" \"$f${17}\"",
        "  elif [ \"$cl\" = 1 ] && [ \"$copied\" = 0 ]; then notify-send -a macbar \"${15}\" \"$f${18}\"",
        "  elif [ \"$nt\" = 1 ]; then notify-send -a macbar \"${15}\" \"$f\"; fi",
        "  printf 'SAVED:%s\\n' \"$f\"",
        "fi",
        "true"
    ].join("\n")
    function shotFinish(geom, tmpPath, meta) {
        barCtx.playSound("shutter", 0.8);
        var tmp = tmpPath || (barCtx.shotTmp + "/macshot-out-" + Date.now() + ".png");
        var save = barCtx.screenshotSave || !barCtx.screenshotClipboard;          // never end up with nowhere to put it
        var wm = meta && meta.mode ? String(meta.mode) : (geom === "" ? "screen" : (geom === "@" ? "" : "geom"));
        var wa = meta && meta.arg1 !== undefined ? String(meta.arg1) : (wm === "geom" ? String(geom) : "");
        var wb = meta && meta.arg2 !== undefined ? String(meta.arg2) : "";
        var wc = meta && meta.arg3 !== undefined ? String(meta.arg3) : "";
        barCtx.shotQueue = barCtx.shotQueue.concat([["sh", "-c", shotFinishScript, "sh", barCtx.screenshotDir, save ? "1" : "0", barCtx.screenshotClipboard ? "1" : "0",
                        barCtx.screenshotNotify ? "1" : "0", tmp, geom, barCtx.screenshotDesktop ? "1" : "0",
                        barCtx.screenshotSearch.script, wm, wa, wb, wc,
                        I18n.tr("Screenshot copied"), I18n.tr("Copied to the clipboard"), I18n.tr("Screenshot saved"), I18n.tr("Screenshot failed"),
                        I18n.tr(" (only temporary, no folder is writable)"), I18n.tr(" (could not copy it to the clipboard)")]]);
        barCtx.shotRunNext();
    }
    function shotFailed() { Quickshell.execDetached(["notify-send", "-a", "macbar", I18n.tr("Screenshot failed"), I18n.tr("The screen could not be captured")]); }
    property var shotReady: []          // the outputs whose snapshot is ready
    property var shotNames: []          // the outputs that show their picker, each as soon as its own snapshot is ready
    property bool shotHold: false       // an area is being selected: a new picker would take the pointer and end the drag
    onShotHoldChanged: if (!shotHold) shotNames = shotReady
    property var shotSnaps: []          // the grims still running, one per output
    function shotStart() {
        if (barCtx.shotOpen) { shotClose(); return; }
        if (barCtx.shotBusy) return;
        var scr = Quickshell.screens, snaps = [];
        if (scr.length === 0) return;
        barCtx.shotBusy = true;
        barCtx.shotId++;
        shotReady = [];
        shotHold = false;
        shotNames = [];
        for (var i = 0; i < scr.length; i++)
            snaps.push(shotSnap.createObject(barCtx, { output: scr[i].name, shot: barCtx.shotId }));
        shotSnaps = snaps;
    }
    function shotClose() {
        var late = shotSnaps;
        shotSnaps = [];                  // whatever these still report is stale
        late.forEach(p => p.running = false);
        barCtx.shotOpen = false;
        barCtx.shotBusy = false;
        // only this shot's files: the next one may already be writing its own
        Quickshell.execDetached(["sh", "-c", "rm -f -- \"$1/macshot-$2-\"*.ppm", "sh", barCtx.shotTmp, String(barCtx.shotId)]);
    }
    function shotSnapDone(p, ok) {
        if (shotSnaps.indexOf(p) < 0) {  // closed meanwhile: it may have written its file after shotClose cleaned up
            Quickshell.execDetached(["rm", "-f", "--", p.ppm]);
            return;
        }
        shotSnaps = shotSnaps.filter(o => o !== p);
        if (ok) {
            shotReady = shotReady.concat([p.output]);
            if (!shotHold) shotNames = shotReady;
            barCtx.shotBusy = false;
            barCtx.shotOpen = true;
        } else if (shotSnaps.length === 0 && !barCtx.shotOpen) { shotClose(); shotFailed(); }
    }
    Component {
        id: shotSnap
        Process {
            id: snapProc
            property string output
            property int shot
            readonly property string ppm: barCtx.shotTmp + "/macshot-" + shot + "-" + output + ".ppm"
            // the rm drops what a crashed shell left behind for this output; exec, so that stopping it reaches timeout and grim
            command: ["sh", "-c", "mkdir -p -m 700 -- \"$1\" && rm -f -- \"$1\"/macshot-[0-9]*-\"$2\".ppm; exec timeout -k 1 2 grim -t ppm -o \"$2\" \"$3\"",
                "sh", barCtx.shotTmp, output, ppm]
            running: true
            onExited: code => { shotSnapDone(snapProc, code === 0); snapProc.destroy(); }
        }
    }
    // the region picker: every output frozen and dimmed, a drag selects the area
    Variants {
        model: barCtx && barCtx.shotOpen ? Quickshell.screens.filter(s => shotNames.indexOf(s.name) >= 0) : []
        PanelWindow {
            id: shw
            required property var modelData
            screen: modelData
            anchors { left: true; right: true; top: true; bottom: true }
            color: "transparent"
            exclusionMode: ExclusionMode.Ignore

            WlrLayershell.namespace: "macshot"
            WlrLayershell.layer: WlrLayer.Overlay
            WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive

            readonly property string snap: FileUrl.fromPath(barCtx.shotTmp + "/macshot-" + barCtx.shotId + "-" + modelData.name + ".ppm")
            readonly property real k: frozen.implicitWidth > 0 ? frozen.implicitWidth / width : 1     // snapshot pixels per logical pixel
            property real ax: 0
            property real ay: 0
            property real px: 0
            property real py: 0
            property real selX: 0
            property real selY: 0
            property real selW: 0
            property real selH: 0
            property bool dragging: false
            property bool grabbing: false
            readonly property bool hasSel: selW > 1 && selH > 1
            readonly property bool selecting: dragging || grabbing
            onSelectingChanged: shotHold = selecting

            function capture(x, y, w, h) {
                if (grabbing) return;
                grabbing = true;
                selX = Math.round(x); selY = Math.round(y); selW = Math.round(w); selH = Math.round(h);
                grabTimer.restart();
            }
            Timer {
                id: grabTimer
                interval: 40                         // let the cut-out settle at its final size before it is grabbed
                onTriggered: {
                    if (frozen.status === Image.Loading) { grabTimer.restart(); return; }
                    if (frozen.status !== Image.Ready || !cutLoader.item) { barCtx.shotClose(); shotFailed(); return; }
                    var out = barCtx.shotTmp + "/macshot-out-" + Date.now() + ".png";
                    var kk = shw.k;
                    var meta = {
                        mode: "region",
                        arg1: shw.modelData ? (shw.modelData.name || "") : "",
                        arg2: String(Math.round(shw.selX + shw.selW / 2)),
                        arg3: String(Math.round(shw.selY + shw.selH / 2))
                    };
                    var ok = cut.grabToImage(function (res) {
                        var saved = res.saveToFile(out);
                        barCtx.shotClose();
                        if (saved) barCtx.shotFinish("@", out, meta);
                        else shotFailed();
                    }, Qt.size(Math.max(1, Math.round(shw.selW * kk)), Math.max(1, Math.round(shw.selH * kk))));
                    if (!ok) { barCtx.shotClose(); shotFailed(); }
                }
            }

            Item {
                id: sroot
                anchors.fill: parent
                focus: true
                Component.onCompleted: forceActiveFocus()
                NumberAnimation on opacity { from: 0; to: 1; duration: 120 }
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_Escape) { barCtx.shotClose(); event.accepted = true; }
                    else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
                        shw.capture(0, 0, shw.width, shw.height);
                        event.accepted = true;
                    }
                }

                Image {
                    id: frozen; anchors.fill: parent; source: FileUrl.fromPath(shw.snap); fillMode: Image.Stretch; smooth: true; asynchronous: true; cache: false
                    sourceSize.width: 7680    // cap: k follows implicitWidth, so the crop stays exact even if a snapshot is ever larger
                    onStatusChanged: if (status === Image.Ready && shw.grabbing) grabTimer.restart()
                }
                // Dim everything outside the selection (avoids a second full-screen Image copy of shw.snap)
                Rectangle { visible: !shw.hasSel; anchors.fill: parent; color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: 0; width: shw.width; height: Math.max(0, shw.selY); color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: shw.selY + shw.selH; width: shw.width; height: Math.max(0, shw.height - (shw.selY + shw.selH)); color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: 0; y: shw.selY; width: Math.max(0, shw.selX); height: shw.selH; color: "black"; opacity: 0.42 }
                Rectangle { visible: shw.hasSel; x: shw.selX + shw.selW; y: shw.selY; width: Math.max(0, shw.width - (shw.selX + shw.selW)); height: shw.selH; color: "black"; opacity: 0.42 }

                // the selected area, undimmed. Only populates a crop-sized ShaderEffectSource while grabbing so grabToImage captures native pixels without a second full-screen Image decode
                Item {
                    id: cut
                    visible: shw.hasSel
                    x: shw.selX; y: shw.selY; width: shw.selW; height: shw.selH
                    clip: true
                    Loader {
                        id: cutLoader
                        active: shw.grabbing && shw.hasSel && frozen.status === Image.Ready
                        anchors.fill: parent
                        sourceComponent: ShaderEffectSource {
                            sourceItem: frozen
                            sourceRect: Qt.rect(cut.x, cut.y, cut.width, cut.height)
                            textureSize: Qt.size(Math.max(1, Math.round(cut.width * shw.k)), Math.max(1, Math.round(cut.height * shw.k)))
                            live: false
                            smooth: true
                        }
                    }
                }
                Rectangle {
                    visible: shw.hasSel && !shw.grabbing
                    x: cut.x - 1; y: cut.y - 1; width: cut.width + 2; height: cut.height + 2
                    color: "transparent"
                    border.width: 1.5
                    border.color: "white"
                }

                // size badge follows the pointer while selecting
                Rectangle {
                    visible: shw.hasSel && !shw.grabbing
                    x: Math.max(8, Math.min(shw.width - width - 8, shw.px + 14))
                    y: Math.max(8, Math.min(shw.height - height - 8, shw.py + 18))
                    width: sizeTxt.implicitWidth + 18; height: 24; radius: 12
                    color: Qt.rgba(0, 0, 0, 0.72)
                    Text {
                        id: sizeTxt
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: Math.round(shw.selW * shw.k) + " \u00D7 " + Math.round(shw.selH * shw.k)
                        color: "white"
                        font.family: barCtx.fontForWeight(Font.Medium, barCtx.fontFamily); font.pixelSize: 12; font.weight: Font.Medium
                    }
                }
                Rectangle {
                    visible: !shw.hasSel && !shw.grabbing
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 56
                    width: hintTxt.implicitWidth + 28; height: 32; radius: 16
                    color: Qt.rgba(0, 0, 0, 0.72)
                    Text {
                        id: hintTxt
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: I18n.tr("Drag to select an area   \u2022   Return: whole screen   \u2022   Esc: cancel")
                        color: "white"
                        font.family: barCtx.fontForWeight(Font.Normal, barCtx.fontFamily); font.pixelSize: 13
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    acceptedButtons: Qt.LeftButton | Qt.RightButton
                    cursorShape: Qt.CrossCursor
                    onPressed: m => {
                        if (m.button === Qt.RightButton) { barCtx.shotClose(); return; }
                        if (shw.grabbing) return;
                        shw.dragging = true;
                        shw.ax = m.x; shw.ay = m.y; shw.px = m.x; shw.py = m.y;
                        shw.selX = m.x; shw.selY = m.y; shw.selW = 0; shw.selH = 0;
                    }
                    onPositionChanged: m => {
                        shw.px = m.x; shw.py = m.y;
                        if (!shw.dragging) return;
                        var x2 = Math.max(0, Math.min(shw.width, m.x)), y2 = Math.max(0, Math.min(shw.height, m.y));
                        shw.selX = Math.min(shw.ax, x2); shw.selY = Math.min(shw.ay, y2);
                        shw.selW = Math.abs(x2 - shw.ax); shw.selH = Math.abs(y2 - shw.ay);
                    }
                    onReleased: m => {
                        if (!shw.dragging) return;
                        if (shw.selW >= 4 && shw.selH >= 4) shw.capture(shw.selX, shw.selY, shw.selW, shw.selH);
                        else { shw.selW = 0; shw.selH = 0; }
                        shw.dragging = false;
                    }
                }
            }
        }
    }
}
