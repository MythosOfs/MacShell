import QtQuick
import QtQuick.Effects
import "shared/I18n.js" as I18n

Item {
    property var barCtx: null

        id: nb
        property var t
        property string app: ""
        property string summary: ""
        property string body: ""
        property string icon: ""
        property string iconAlt: ""
        property int urgency: 1
        property real stamp: 0
        property real nowMs: 0
        property bool showClose: false
        property bool showTime: false
        property string actionsJson: "[]"
        property bool hasReply: false
        property string replyPlaceholder: ""
        property bool replying: false
        property var suggestions: []          // smart-reply chips (Notification AI), only in the toast
        signal closeClicked()
        signal actionClicked(string actionId)
        signal replyRequested(bool open)
        signal replySubmitted(string text)
        signal replyChipClicked(string text)
        readonly property var actionList: {
            try { var a = JSON.parse(actionsJson || "[]"); return Array.isArray(a) ? a : []; } catch (e) { return []; }
        }
        readonly property bool hasExtras: actionList.length > 0 || hasReply || (suggestions && suggestions.length > 0)
        width: parent ? parent.width : 340
        height: hasExtras ? Math.max(74, extrasWrap.y + extrasWrap.height + 12) : Math.max(74, textCol.height + 30)

        readonly property string agoText: {
            var now = Number(nb.nowMs), stamp = Number(nb.stamp);
            if (!isFinite(now) || !isFinite(stamp)) return I18n.tr("now");
            var m = Math.floor((now - stamp) / 60000);
            if (!isFinite(m) || m < 1) return I18n.tr("now");
            return m < 60 ? m + I18n.tr("m ago") : (m < 1440 ? Math.floor(m / 60) + I18n.tr("h ago") : Math.floor(m / 1440) + I18n.tr("d ago"));
        }

        // without a loadable icon the tile still tells apps apart: a glyph and colour picked from the app name
        readonly property var fallbackIcons: [
            { m: ["message", "telegram", "signal", "whatsapp", "element", "chat"], g: "smile", c: "#30D158" },
            { m: ["mail", "thunderbird", "evolution", "geary"], g: "mail", c: "#0A84FF" },
            { m: ["calendar", "event"], g: "clock", c: "#FF453A" },
            { m: ["reminder", "todo", "task"], g: "check", c: "#FF9F0A" },
            { m: ["alarm", "timer", "clock"], g: "clock", c: "#FF9F0A" },
            { m: ["terminal", "ghostty", "kitty", "alacritty", "konsole", "foot", "wezterm"], g: "cpu", c: "#3A3A3C" },
            { m: ["music", "spotify", "player", "rhythmbox", "audio"], g: "note", c: "#FF375F" },
            { m: ["discord", "steam", "game"], g: "gamepad", c: "#5865F2" },
            { m: ["slack", "teams", "zoom"], g: "briefcase", c: "#7D3C8C" },
            { m: ["firefox", "chrom", "brave", "browser", "zen", "vivaldi", "web"], g: "globe", c: "#0A84FF" },
            { m: ["download", "file", "nautilus", "dolphin", "thunar"], g: "folder", c: "#40C8E0" },
            { m: ["screenshot", "camera", "screen"], g: "camera", c: "#636366" },
            { m: ["battery", "power", "upower"], g: "bolt", c: "#30D158" },
            { m: ["network", "wifi", "vpn"], g: "wifi", c: "#0A84FF" },
            { m: ["bluetooth"], g: "bluetooth", c: "#0A84FF" },
            { m: ["update", "pacman", "yay", "package"], g: "arch", c: "#1793D1" },
            { m: ["system", "setting", "macshell"], g: "gear", c: "#8E8E93" }
        ]
        readonly property var fallbackIcon: {
            var a = String(nb.app || "").toLowerCase();
            for (var i = 0; a !== "" && i < fallbackIcons.length; i++)
                for (var j = 0; j < fallbackIcons[i].m.length; j++)
                    if (a.indexOf(fallbackIcons[i].m[j]) >= 0) return fallbackIcons[i];
            return null;
        }
        Item {
            x: 14; y: 15; width: 44; height: 44
            Rectangle {
                anchors.fill: parent; radius: 10
                visible: nimg.status !== Image.Ready
                color: nb.fallbackIcon ? nb.fallbackIcon.c : nb.t.accent
                Glyph { anchors.centerIn: parent; width: 24; height: 24; kind: nb.fallbackIcon ? nb.fallbackIcon.g : "bell"; color: "white" }
            }
            Image {
                id: nimg
                anchors.fill: parent
                visible: status === Image.Ready
                // a file icon that does not load falls back once to the next candidate (notifIconChoices), then the bell
                property bool primaryFailed: false
                Connections { target: nb; function onIconChanged() { nimg.primaryFailed = false; } }
                onStatusChanged: if (status === Image.Error && !primaryFailed && nb.iconAlt !== "") primaryFailed = true
                source: primaryFailed ? nb.iconAlt : nb.icon
                sourceSize.width: 96; sourceSize.height: 96
                fillMode: Image.PreserveAspectFit
                asynchronous: true; smooth: true
            }
        }
        Column {
            id: textCol
            // a notification updated in place (same id, new text): blur out, refocus on the new wording
            property real refocus: 0
            layer.enabled: refocus > 0.001
            layer.effect: MultiEffect { blurEnabled: true; blurMax: 32; blur: textCol.refocus; autoPaddingEnabled: true }
            opacity: 1 - 0.5 * refocus
            NumberAnimation { id: refocusAnim; target: textCol; property: "refocus"; from: 1; to: 0; duration: 460; easing.type: Easing.OutQuint }
            Connections {
                target: nb
                function onSummaryChanged() { refocusAnim.restart(); }
                function onBodyChanged() { refocusAnim.restart(); }
            }
            x: 70; y: 14
            width: parent.width - 70 - 44
            spacing: 1
            // the first line shares its row with the time stamp
            readonly property real firstLineWidth: nb.showTime ? Math.min(width, nb.width - x - agoLabel.implicitWidth - 14 - 8) : width
            Text {
                id: appLabel
                width: textCol.firstLineWidth
                text: nb.urgency === 2 ? I18n.tr("TIME SENSITIVE") : nb.app
                textFormat: Text.PlainText
                horizontalAlignment: /[\u0590-\u08ff]/.test(text) ? Text.AlignRight : Text.AlignLeft
                visible: text !== ""
                color: nb.urgency === 2 ? nb.t.fg2 : nb.t.fg
                font.family: barCtx.fontForWeight(Font.DemiBold, nb.t.fam); font.pixelSize: nb.urgency === 2 ? 12 : 14
                font.weight: Font.DemiBold
                font.letterSpacing: nb.urgency === 2 ? 0.4 : 0
                elide: Text.ElideRight
            }
            Text {
                width: appLabel.text === "" ? textCol.firstLineWidth : parent.width
                text: nb.summary
                textFormat: Text.PlainText
                horizontalAlignment: /[\u0590-\u08ff]/.test(text) ? Text.AlignRight : Text.AlignLeft
                visible: text !== ""
                color: nb.t.fg
                font.family: barCtx.fontForWeight(Font.Bold, nb.t.fam); font.pixelSize: 14; font.weight: Font.Bold
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
            }
            Text {
                width: parent.width
                text: nb.body
                textFormat: Text.PlainText
                horizontalAlignment: /[\u0590-\u08ff]/.test(text) ? Text.AlignRight : Text.AlignLeft
                visible: text !== ""
                color: nb.t.fg
                font.family: barCtx.fontForWeight(Font.Normal, nb.t.fam); font.pixelSize: 13
                wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight
            }
        }
        Item {
            id: extrasWrap
            visible: nb.hasExtras
            x: 70
            y: Math.max(62, textCol.y + textCol.height + 8)
            width: parent.width - 70 - 14
            height: extrasCol.height
            MouseArea { anchors.fill: parent }   // keep stray clicks between buttons from triggering the card's default action
        Column {
            id: extrasCol
            width: parent.width
            spacing: 6
            Flow {
                id: chipRow
                visible: nb.suggestions && nb.suggestions.length > 0 && !nb.replying
                width: parent.width
                spacing: 6
                Repeater {
                    model: nb.suggestions
                    delegate: Rectangle {
                        id: chipBtn
                        required property string modelData
                        width: Math.min(extrasCol.width, chipLbl.implicitWidth + 18)
                        height: 24
                        radius: 12
                        color: chipMa.containsMouse ? nb.t.btnHover : nb.t.accentSoft !== undefined ? nb.t.accentSoft : nb.t.btnOff
                        Text {
                            id: chipLbl
                            anchors.centerIn: parent
                            width: Math.min(implicitWidth, parent.width - 14)
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            text: chipBtn.modelData
                            color: nb.t.fg
                            font.family: barCtx.fontForWeight(Font.Medium, nb.t.fam); font.pixelSize: 12; font.weight: Font.Medium
                        }
                        MouseArea {
                            id: chipMa
                            anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: nb.replyChipClicked(chipBtn.modelData)
                        }
                    }
                }
            }
            Flow {
                visible: nb.actionList.length > 0 || (nb.hasReply && !nb.replying)
                width: parent.width
                spacing: 6
                Repeater {
                    model: nb.actionList
                    delegate: Rectangle {
                        id: actBtn
                        required property var modelData
                        width: Math.min(extrasCol.width, actLbl.implicitWidth + 18)
                        height: 24
                        radius: 8
                        color: actMa.containsMouse ? nb.t.btnHover : nb.t.btnOff
                        Text {
                            id: actLbl
                            anchors.centerIn: parent
                            width: Math.min(implicitWidth, parent.width - 14)
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            text: actBtn.modelData.text
                            color: nb.t.fg
                            font.family: barCtx.fontForWeight(Font.Medium, nb.t.fam); font.pixelSize: 12; font.weight: Font.Medium
                        }
                        MouseArea {
                            id: actMa
                            anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                            onClicked: nb.actionClicked(actBtn.modelData.id)
                        }
                    }
                }
                Rectangle {
                    visible: nb.hasReply && !nb.replying
                    width: Math.min(extrasCol.width, repLbl.implicitWidth + 18)
                    height: 24
                    radius: 8
                    color: repMa.containsMouse ? nb.t.btnHover : nb.t.btnOff
                    Text {
                        id: repLbl
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: I18n.tr("Reply")
                        color: nb.t.fg
                        font.family: barCtx.fontForWeight(Font.Medium, nb.t.fam); font.pixelSize: 12; font.weight: Font.Medium
                    }
                    MouseArea {
                        id: repMa
                        anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                        onClicked: nb.replyRequested(true)
                    }
                }
            }
            Item {
                visible: nb.hasReply && nb.replying
                width: parent.width
                height: 28
                Rectangle {
                    anchors.left: parent.left; anchors.right: sendBtn.left; anchors.rightMargin: 6
                    height: parent.height; radius: 8
                    color: nb.t.btnOff
                    border.width: 1
                    border.color: replyInput.activeFocus ? nb.t.accent : nb.t.sep
                    Text {
                        visible: replyInput.text === ""
                        x: 8; width: parent.width - 16; anchors.verticalCenter: parent.verticalCenter
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: nb.replyPlaceholder !== "" ? nb.replyPlaceholder : I18n.tr("Reply\u2026")
                        color: nb.t.fg2
                        font.family: barCtx.fontForWeight(Font.Normal, nb.t.fam); font.pixelSize: 12
                    }
                    TextInput {
                        id: replyInput
                        x: 8; width: parent.width - 16; anchors.verticalCenter: parent.verticalCenter
                        clip: true; selectByMouse: true
                        color: nb.t.fg; selectionColor: nb.t.accent; selectedTextColor: "white"
                        font.family: barCtx.fontForWeight(Font.Normal, nb.t.fam); font.pixelSize: 12
                        onAccepted: {
                            var txt = text.trim();
                            if (txt !== "") { text = ""; nb.replySubmitted(txt); }
                        }
                        Keys.onEscapePressed: { text = ""; nb.replyRequested(false); }
                    }
                    Connections {
                        target: nb
                        function onReplyingChanged() {
                            if (nb.replying) replyFocusT.restart();
                            else replyInput.text = "";
                        }
                    }
                    Timer { id: replyFocusT; interval: 30; onTriggered: if (nb.replying) replyInput.forceActiveFocus() }
                }
                Rectangle {
                    id: sendBtn
                    anchors.right: parent.right; width: sendLbl.implicitWidth + 16; height: parent.height; radius: 8
                    color: replyInput.text.trim() !== "" ? nb.t.accent : nb.t.btnOff
                    Text {
                        id: sendLbl
                        anchors.centerIn: parent
                        textFormat: Text.PlainText
                        text: I18n.tr("Send")
                        color: replyInput.text.trim() !== "" ? "white" : nb.t.fg2
                        font.family: barCtx.fontForWeight(Font.Medium, nb.t.fam); font.pixelSize: 12; font.weight: Font.Medium
                    }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: {
                            var txt = replyInput.text.trim();
                            if (txt !== "") { replyInput.text = ""; nb.replySubmitted(txt); }
                        }
                    }
                }
            }
        }
        }
        Text {
            id: agoLabel
            visible: nb.showTime && !nb.showClose
            anchors.right: parent.right; anchors.rightMargin: 14
            y: 15
            textFormat: Text.PlainText
            text: nb.agoText
            color: nb.t.fg2
            font.family: barCtx.fontForWeight(Font.Normal, nb.t.fam); font.pixelSize: 12
        }
        Rectangle {
            id: xbtn
            visible: nb.showClose
            anchors.right: parent.right; anchors.rightMargin: 10
            y: 10
            width: 22; height: 22; radius: 11
            color: xma.containsMouse ? nb.t.btnHover : nb.t.btnOff
            Glyph { anchors.centerIn: parent; width: 12; height: 12; kind: "close"; color: nb.t.fg }
            MouseArea { id: xma; anchors.fill: parent; hoverEnabled: true; onClicked: nb.closeClicked() }
        }
    
}
