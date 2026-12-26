// System Settings → Network: which Steam games may use the direct connection instead of the VPN.
// The work is done by assets/steam-vpn.py (`list` and `set`); it never writes a Steam file, and Steam itself stays in the VPN.
import QtQuick
import Quickshell
import Quickshell.Io
import "shared/FileUrl.js" as FileUrl
import "shared/I18n.js" as I18n

Column {
    id: pane
    required property var t                 // SettingsWindow's palette (see SettingsControls.qml)
    spacing: 10

    readonly property string helper: decodeURIComponent(String(Qt.resolvedUrl("assets/steam-vpn.py")).replace(/^file:\/\//, ""))
    property bool loaded: false
    property var games: []                  // row order: exceptions first, then by name; held still while the page is open
    property var info: ({})                 // appid -> game, always current
    property string error: ""
    property string detail: ""
    property bool switchFailed: false       // `error` is the answer to a switch, not to a refresh
    property var queue: []                  // switches flipped while the helper was busy: [[appid, on], …]
    readonly property int activeCount: { var n = 0; for (var k in info) if (info[k].enabled) n++; return n; }
    readonly property bool usable: error !== "no-steam" && error !== "no-bypass" && error !== "helper"
    readonly property string query: search.text.trim().toLowerCase()
    readonly property int hits: games.filter(function (g) { return matches(g); }).length

    function matches(g) { return !!g && (query === "" || (typeof g.name === "string" && g.name.toLowerCase().indexOf(query) >= 0) || g.appid === query); }
    function errorText() {
        switch (error) {
        case "": return "";
        case "no-steam": return I18n.tr("Steam was not found on this computer");
        case "no-bypass": return I18n.tr("The vpn-bypass command is not set up, so games cannot leave the VPN");
        case "unknown-game": return I18n.tr("This game is no longer installed");
        case "service": return I18n.tr("The background service could not be started; chosen games stay in the VPN") + (detail !== "" ? ": " + detail : "");
        default: return I18n.tr("The list of Steam games could not be read");
        }
    }
    function stateText(g) {
        var s = g.enabled ? I18n.tr("Direct connection (real IP)") : I18n.tr("In the VPN");
        if (g.restart) return s + " · " + I18n.tr("Restart the game to apply");
        if (!g.installed) return s + " · " + I18n.tr("Not installed");
        return s;
    }
    function run(args) { proc.command = ["python3", "-I", "-S", "-B", helper].concat(args); proc.running = true; }
    function refresh() { if (!proc.running) run(["list"]); }
    function setGame(appid, on) {
        var next = Object.assign({}, info);
        next[appid] = Object.assign({}, next[appid], { enabled: on, restart: false });
        info = next;
        queue = queue.concat([[appid, on]]);
        pump();
    }
    function pump() {
        if (proc.running || queue.length === 0) return;
        var job = queue[0];
        queue = queue.slice(1);
        run(["set", job[0], job[1] ? "on" : "off"]);
    }
    function apply(text) {
        if (queue.length > 0) return;       // a newer choice is waiting: its answer is the one to show
        var d = null;
        try { d = JSON.parse(text); } catch (e) {}
        loaded = true;
        if (!d || !Array.isArray(d.games)) { error = "helper"; switchFailed = false; return; }
        for (var gi = 0; gi < d.games.length; gi++) {
            var g0 = d.games[gi];
            if (!g0 || typeof g0 !== "object" || g0.appid === undefined || g0.appid === null || String(g0.appid) === "" || typeof g0.name !== "string") {
                error = "helper"; detail = ""; switchFailed = false; return;
            }
        }
        var byId = Object.create(null);
        d.games.forEach(function (g) { byId[g.appid] = g; });
        var same = d.games.length === games.length && games.every(function (g) { return byId[g.appid] !== undefined; });
        info = byId;
        if (!same) games = d.games;
        // a failed switch stays readable until the next one; the refresh in between would report no error
        var isSwitch = proc.command.indexOf("set") >= 0;
        if (isSwitch || d.error !== "" || !switchFailed) {
            error = d.error;
            detail = d.detail;
            switchFailed = isSwitch && d.error !== "" && usable;    // the others hide the switches, so a good refresh must clear them
        }
    }

    Component.onCompleted: refresh()
    Timer { interval: 8000; repeat: true; running: pane.t.win.visible; onTriggered: pane.refresh() }     // games start and quit
    Process {
        id: proc
        stdout: StdioCollector { id: out }
        onExited: { pane.apply(out.text); Qt.callLater(pane.pump); }
    }

    SettingsControls.SLabel {
        t: pane.t
        text: I18n.tr("Steam always stays in the VPN. Games you turn on here use the direct connection: lower ping, but they see your real IP address.")
    }

    Item {
        visible: pane.loaded && pane.usable && pane.games.length > 0
        width: parent.width
        height: 28
        Rectangle {
            id: field
            width: parent.width - badge.width - 10
            height: 28
            radius: 8
            color: pane.t.ctrl
            border.width: 1
            border.color: search.activeFocus ? pane.t.accent : pane.t.cardBorder
            Item {                          // magnifier
                x: 9; width: 12; height: 12
                anchors.verticalCenter: parent.verticalCenter
                Rectangle { width: 9; height: 9; radius: 4.5; color: "transparent"; border.width: 1.4; border.color: pane.t.text2 }
                Rectangle { x: 7; y: 8.6; width: 5; height: 1.4; radius: 0.7; rotation: 45; color: pane.t.text2 }
            }
            TextInput {
                id: search
                objectName: "steamVpnSearch"
                anchors.fill: parent
                anchors.leftMargin: 28; anchors.rightMargin: 28
                verticalAlignment: TextInput.AlignVCenter
                clip: true
                selectByMouse: true
                color: pane.t.text
                selectionColor: pane.t.accent
                font.family: pane.t.dock.fontForWeight(Font.Normal, pane.t.fam)
                font.pixelSize: 13
                Accessible.name: I18n.tr("Search games")
                Keys.onEscapePressed: ev => { if (text !== "") clear(); else pane.t.frame.forceActiveFocus(); ev.accepted = true; }
            }
            Text {
                visible: search.text === ""
                x: 28; width: parent.width - 36
                anchors.verticalCenter: parent.verticalCenter
                elide: Text.ElideRight
                textFormat: Text.PlainText
                text: I18n.tr("Search games")
                color: pane.t.text2
                font: search.font
            }
            Text {
                visible: search.text !== ""
                anchors.right: parent.right; anchors.rightMargin: 10
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                text: "✕"
                color: pane.t.text2
                font.pixelSize: 12
                MouseArea { anchors.fill: parent; anchors.margins: -8; onClicked: { search.clear(); search.forceActiveFocus(); } }
            }
        }
        Rectangle {
            id: badge
            anchors.right: parent.right
            width: count.implicitWidth + 20
            height: 28
            radius: 14
            color: pane.activeCount > 0 ? Qt.rgba(0.19, 0.82, 0.35, pane.t.dark ? 0.22 : 0.18) : pane.t.ctrl
            Text {
                id: count
                anchors.centerIn: parent
                textFormat: Text.PlainText
                text: pane.activeCount === 1 ? I18n.tr("1 exception active") : I18n.tr("%1 exceptions active").arg(pane.activeCount)
                color: pane.activeCount > 0 ? pane.t.text : pane.t.text2
                font.family: pane.t.dock.fontForWeight(Font.Medium, pane.t.fam)
                font.pixelSize: 12
            }
        }
    }

    SettingsControls.SCard {
        t: pane.t
        SettingsControls.SRow {
            t: pane.t
            visible: !pane.loaded
            title: I18n.tr("Looking for Steam games…")
        }
        SettingsControls.SRow {
            t: pane.t
            visible: pane.loaded && !pane.usable
            title: I18n.tr("VPN exceptions are not available")
            subtitle: pane.errorText()
            SettingsControls.SButton { t: pane.t; text: I18n.tr("Check Again"); onClicked: pane.refresh() }
        }
        SettingsControls.SRow {
            t: pane.t
            visible: pane.loaded && pane.usable && pane.hits === 0
            title: pane.games.length === 0 ? I18n.tr("No Steam games installed") : I18n.tr("No matching games")
            subtitle: pane.games.length === 0 ? I18n.tr("Games you install in Steam show up here") : ""
        }
        Repeater {
            model: pane.usable ? pane.games : []
            delegate: SettingsControls.SRow {
                id: row
                required property var modelData
                readonly property var game: pane.info[modelData.appid] || modelData
                t: pane.t
                visible: pane.matches(modelData)
                title: modelData.name
                subtitle: pane.stateText(game)
                iconSource: modelData.icon !== "" ? FileUrl.fromPath(modelData.icon) : Quickshell.iconPath("applications-games", true)
                SettingsControls.SSwitch {
                    t: pane.t
                    checked: row.game.enabled
                    Accessible.role: Accessible.CheckBox
                    Accessible.name: row.modelData.name
                    Accessible.checked: checked
                    onToggled: v => pane.setGame(row.modelData.appid, v)
                }
            }
        }
    }
    SettingsControls.SLabel { t: pane.t; visible: pane.usable && text !== ""; text: pane.errorText(); color: pane.t.danger }
    SettingsControls.SLabel {
        t: pane.t
        visible: pane.loaded && pane.usable && pane.games.length > 0
        text: I18n.tr("Takes effect the next time the game starts. Steam does not need to restart, and your launch options stay as they are.")
    }
}
