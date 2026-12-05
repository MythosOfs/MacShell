import QtQuick
import QtQuick.Controls
import Quickshell
Item {
    property string pluginPage: Quickshell.env("HOME") + "/.config/macshell/Plugin.qml"
    ListModel { id: entries; ListElement { title: "General"; page: "" } }
    ListView {
        anchors.fill: parent
        model: entries
        delegate: ItemDelegate { text: model.title; onClicked: StackView.view.push(model.page) }
    }
    function openPage(page) { StackView.view.push(page) }
    Timer { interval: 200; running: true; onTriggered: openPage(pluginPage) }
}
