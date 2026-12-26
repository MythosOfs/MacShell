// The Widgets page of System Settings. SettingsWindow loads it by URL into its content Loader.
import QtQuick
import "shared/I18n.js" as I18n

Column {
    property var ctx                        // the SettingsWindow (set by setSource)
    property string paneId                  // which page of this file to show
    readonly property var prefsWindow: ctx
    readonly property var root: ctx ? ctx.dock : null
    readonly property var pal: ctx ? ctx.settingsPal : null
    id: wgPane
    spacing: 10
    readonly property var wdg: root.hub ? root.hub.widgets : null
    readonly property int total: (wdg && wdg.rev >= 0) ? wdg.widgetCount : 0
    readonly property bool editing: wdg ? wdg.editing : false
    // every widget type with its styles ([key, label]); the add list and the placed rows' style picker share it
    readonly property var widgetTypes: [
        { type: "weather",  name: I18n.tr("Weather"),  hint: I18n.tr("Current conditions, hourly and daily forecast"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "calendar", name: I18n.tr("Calendar"), hint: I18n.tr("Today's date and the month"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "clock",    name: I18n.tr("Clock"),    hint: I18n.tr("Analog clock face"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["light", I18n.tr("Light")], ["dark", I18n.tr("Dark")]] },
        { type: "player",   name: I18n.tr("Player"),   hint: I18n.tr("Now Playing with controls and lyrics"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["light", I18n.tr("Light")], ["dark", I18n.tr("Dark")]] },
        { type: "image",    name: I18n.tr("Image"),    hint: I18n.tr("Your own picture (you choose the file)"), styles: [["normal", I18n.tr("Photo")]] },
        { type: "gif",      name: I18n.tr("GIF"),      hint: I18n.tr("Animated GIF or WebP loop"), styles: [["normal", I18n.tr("Loop")]] },
        { type: "sysmon",    name: I18n.tr("System Monitor"), hint: I18n.tr("Live CPU, RAM, Disk, Thermal and Network"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "reminders", name: I18n.tr("Reminders"),      hint: I18n.tr("To-do list and checklist"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "batteries", name: I18n.tr("Batteries"),      hint: I18n.tr("Laptop and Bluetooth device battery levels"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "notes",     name: I18n.tr("Notes"),          hint: I18n.tr("Quick notes from ~/.config/macwidgets/notes.md"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "photos",    name: I18n.tr("Photos"),         hint: I18n.tr("Featured pictures from ~/Pictures"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "alarms",    name: I18n.tr("Alarms"),         hint: I18n.tr("Alarms, active timer and stopwatch"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] },
        { type: "stocks",    name: I18n.tr("Stocks"),         hint: I18n.tr("Watchlist quotes and sparklines"), styles: [["liquid", I18n.tr("Liquid Glass")], ["tinted", I18n.tr("Tinted")], ["normal", I18n.tr("Normal")]] }
    ]
    function stylesOf(type) {
        for (var i = 0; i < widgetTypes.length; i++) if (widgetTypes[i].type === type) return widgetTypes[i].styles;
        return [];
    }
    function removeAll() {
        if (!wdg) return;
        var ids = [];
        for (var i = 0; i < wdg.model.count; i++) ids.push(wdg.model.get(i).wid);
        for (var k = 0; k < ids.length; k++) wdg.removeWidget(ids[k]);
    }
    function removeOne(type) {
        if (!wdg) return;
        for (var i = wdg.model.count - 1; i >= 0; i--)
            if (wdg.model.get(i).wtype === type) { wdg.removeWidget(wdg.model.get(i).wid); return; }
    }

    // ── Layout ──
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Arrange widgets")
            subtitle: wgPane.editing
                      ? I18n.tr("Editing is on: drag a widget to move it, drag the knob on its corner to resize it, use the \u2212 badge to remove it, then click Stop Editing.")
                      : I18n.tr("Drag a widget to move it (it snaps to the grid). Use the \u2212 badge on a widget to remove it.")
            SettingsControls.SButton {
                t: pal
                text: wgPane.editing ? I18n.tr("Stop Editing") : I18n.tr("Edit on Desktop")
                onClicked: { if (wgPane.wdg) wgPane.wdg.editing = !wgPane.wdg.editing; }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Widget size")
            subtitle: I18n.tr("Makes every desktop widget smaller or larger (") + Math.round((wgPane.wdg ? wgPane.wdg.widgetScale : 1) * 100) + "%)"
            SettingsControls.SSlider {
                t: pal
                from: 0.6; to: 1.5; stepSize: 0.05
                value: wgPane.wdg ? wgPane.wdg.widgetScale : 1
                leftLabel: I18n.tr("Small"); rightLabel: I18n.tr("Large")
                resetValue: 1.0
                onMoved: v => { if (wgPane.wdg) wgPane.wdg.widgetScale = Math.round(v * 100) / 100; }
            }
        }
    }

    // ── Add ──
    // One tidy block per widget: name + hint on top, then   Style · Size · Add   on one line that wraps on a narrow window.
    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Add a Widget") }
    SettingsControls.SCard {
        t: pal
        Repeater {
            model: wgPane.widgetTypes
            delegate: Item {
                id: addRow
                required property var modelData
                required property int index
                property int styleIdx: 0
                property int sizeIdx: 1
                readonly property var sizeKeys: ["small", "medium", "large"]
                readonly property int onDesktop: (wgPane.wdg && wgPane.wdg.rev >= 0) ? wgPane.wdg.count(modelData.type) : 0
                width: parent ? parent.width : 0
                height: 12 + head.height + 10 + ctl.height + 14

                Rectangle { visible: addRow.index > 0; x: 14; width: parent.width - 14; height: 1; color: pal.sep }

                // name, hint and how many are already on the desktop
                Item {
                    id: head
                    x: 14; y: 12
                    width: parent.width - 28
                    height: Math.max(nameCol.height, badge.height)
                    Column {
                        id: nameCol
                        width: parent.width - badge.width - 12
                        spacing: 2
                        Text { width: parent.width; textFormat: Text.PlainText; text: addRow.modelData.name; elide: Text.ElideRight; color: pal.text; font.family: root.fontForWeight(Font.DemiBold, pal.fam); font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text { width: parent.width; textFormat: Text.PlainText; text: addRow.modelData.hint; wrapMode: Text.WordWrap; color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12 }
                    }
                    Row {
                        id: badge
                        anchors.right: parent.right
                        anchors.top: parent.top
                        spacing: 8
                        visible: addRow.onDesktop > 0
                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            textFormat: Text.PlainText
                            text: addRow.onDesktop + I18n.tr(" on desktop")
                            color: pal.text2; font.family: root.fontForWeight(Font.Normal, pal.fam); font.pixelSize: 12
                        }
                        SettingsControls.SButton { t: pal; text: "\u2212"; onClicked: wgPane.removeOne(addRow.modelData.type) }
                    }
                }

                // style · size · add
                Flow {
                    id: ctl
                    x: 14; y: 12 + head.height + 10
                    width: parent.width - 28
                    spacing: 10
                    SettingsControls.SSegmented {
                        t: pal
                        visible: addRow.modelData.styles.length > 1
                        model: addRow.modelData.styles.map(function (s) { return s[1]; })
                        segWidth: 88
                        current: addRow.styleIdx
                        onPicked: i => addRow.styleIdx = i
                    }
                    SettingsControls.SSegmented {
                        t: pal
                        model: [I18n.tr("Small"), I18n.tr("Medium"), I18n.tr("Large")]
                        segWidth: 64
                        current: addRow.sizeIdx
                        onPicked: i => addRow.sizeIdx = i
                    }
                    SettingsControls.SButton {
                        t: pal
                        text: "+ " + I18n.tr("Add")
                        onClicked: {
                            if (!wgPane.wdg) return;
                            var sz = addRow.sizeKeys[addRow.sizeIdx];
                            if (addRow.modelData.type === "image") wgPane.wdg.pickImage("", sz);
                            else if (addRow.modelData.type === "gif") wgPane.wdg.pickGif("", sz);
                            else wgPane.wdg.addWidget(addRow.modelData.type, addRow.modelData.styles[addRow.styleIdx][0], sz);
                        }
                    }
                }
            }
        }
    }
    SettingsControls.SLabel {
        t: pal
        visible: wgPane.wdg && wgPane.wdg.pickError !== ""
        text: wgPane.wdg ? wgPane.wdg.pickError : ""
        color: pal.danger
    }
    SettingsControls.SLabel {
        t: pal
        text: I18n.tr("Image widgets open a file picker (needs zenity, kdialog or yad). To change a picture later, use Edit on Desktop and press Choose Image on the widget.")
    }

    // ── On the desktop now ──
    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("On Your Desktop") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            visible: wgPane.total === 0
            title: I18n.tr("No widgets yet")
            subtitle: I18n.tr("Add one above and it appears on the desktop.")
        }
        Repeater {
            model: wgPane.wdg ? wgPane.wdg.model : null
            delegate: SettingsControls.SRow {
                id: placedRow
                required property string wid
                required property string wtype
                required property string wstyle
                required property string wsize
                t: pal
                title: (wgPane.wdg ? (wgPane.wdg.typeNames[wtype] || wtype) : wtype)
                subtitle: (wgPane.wdg ? (wgPane.wdg.sizeNames[wsize] || wsize) : wsize) + "  \u00B7  " + (wgPane.wdg ? (wgPane.wdg.styleNames[wstyle] || wstyle) : wstyle)
                readonly property var styles: wgPane.stylesOf(wtype)
                Row {
                    spacing: 10
                    SettingsControls.SSegmented {
                        anchors.verticalCenter: parent.verticalCenter
                        t: pal
                        visible: placedRow.styles.length > 1
                        model: placedRow.styles.map(function (s) { return s[1]; })
                        segWidth: 88
                        current: Math.max(0, placedRow.styles.findIndex(function (s) { return s[0] === placedRow.wstyle; }))
                        onPicked: i => { if (wgPane.wdg) wgPane.wdg.setStyle(placedRow.wid, placedRow.styles[i][0]); }
                    }
                    SettingsControls.SButton { t: pal; text: I18n.tr("Remove"); onClicked: { if (wgPane.wdg) wgPane.wdg.removeWidget(placedRow.wid); } }
                }
            }
        }
        SettingsControls.SRow {
            t: pal
            visible: wgPane.total > 1
            title: I18n.tr("Remove all widgets")
            SettingsControls.SButton { t: pal; text: I18n.tr("Remove All"); onClicked: wgPane.removeAll() }
        }
    }

    // ── Weather ──
    SettingsControls.SLabel { t: pal; header: true; text: I18n.tr("Weather") }
    SettingsControls.SCard {
        t: pal
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Temperature unit")
            subtitle: I18n.tr("Used by the Weather widget")
            SettingsControls.SSegmented {
                t: pal
                model: ["\u00B0C", "\u00B0F"]
                segWidth: 56
                current: wgPane.wdg && wgPane.wdg.tempUnit === "F" ? 1 : 0
                onPicked: i => { if (wgPane.wdg) wgPane.wdg.tempUnit = (i === 1 ? "F" : "C"); }
            }
        }
        SettingsControls.SRow {
            t: pal
            title: I18n.tr("Location")
            subtitle: I18n.tr("Automatic uses your IP address; or type a city name")
            SettingsControls.SSegmented {
                t: pal
                model: ["Automatic", "City"]
                segWidth: 80
                current: wgPane.wdg && wgPane.wdg.locMode === "city" ? 1 : 0
                onPicked: i => { if (wgPane.wdg) wgPane.wdg.locMode = (i === 1 ? "city" : "auto"); }
            }
        }
        SettingsControls.SRow {
            id: cityRow
            t: pal
            visible: wgPane.wdg && wgPane.wdg.locMode === "city"
            title: I18n.tr("City")
            subtitle: I18n.tr("For example: Riyadh, Dubai, London")
            onVisibleChanged: if (!visible) {
                cityInput.sync();
                if (cityInput.activeFocus && pal && pal.frame) pal.frame.forceActiveFocus();
            }
            Rectangle {
                width: 210; height: 26; radius: 6
                color: pal.ctrl
                border.width: 1
                border.color: pal.cardBorder
                TextInput {
                    id: cityInput
                    anchors.fill: parent
                    anchors.leftMargin: 8; anchors.rightMargin: 8
                    verticalAlignment: TextInput.AlignVCenter
                    clip: true
                    selectByMouse: true
                    color: pal.text
                    selectionColor: pal.accent
                    font.family: root.fontForWeight(Font.Normal, pal.fam)
                    font.pixelSize: 12
                    text: wgPane.wdg ? wgPane.wdg.cityName : ""
                    function sync() { text = Qt.binding(function () { return wgPane.wdg ? wgPane.wdg.cityName : ""; }); }
                    onEditingFinished: {
                        if (!cityRow.visible) { cityInput.sync(); return; }
                        if (wgPane.wdg && wgPane.wdg.cityName !== text) wgPane.wdg.cityName = text;
                        cityInput.sync();
                    }
                    Connections {
                        target: wgPane.wdg
                        function onCityNameChanged() { cityInput.sync(); }
                    }
                }
            }
        }
    }
}
