// Weather item in the menu bar: symbol + temperature from the desktop widget's data; a click opens the forecast popover.
// Built while it is shown (MacBarScreen.qml).
import QtQuick

Item {
    id: wxBtn
    property var barRef: null
    property var ui: null
    property var barBpal: null
    readonly property var wx: barRef.hub && barRef.hub.widgets ? barRef.hub.widgets : null
    width: wxRow.implicitWidth + 14; height: 28
    Rectangle {
        anchors.centerIn: parent
        width: parent.width - 2; height: parent.height - 6; radius: 6
        color: ui.pop === "weather" ? barBpal.hover : "transparent"
    }
    Row {
        id: wxRow
        anchors.centerIn: parent
        spacing: 4
        WeatherIcon { anchors.verticalCenter: parent.verticalCenter; size: 17; kind: wxBtn.wx && wxBtn.wx.wxReady && wxBtn.wx.wxInfo ? wxBtn.wx.wxInfo.k : "cloud" }
        Text {
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: wxBtn.wx ? (wxBtn.wx.wxReady ? Math.round(wxBtn.wx.wxTemp) + "\u00b0" : "\u2014\u00b0") : ""
            color: barBpal.fg
            font.family: barRef.fontForWeight(Font.DemiBold, barBpal.fam); font.pixelSize: 13; font.weight: Font.DemiBold
            font.features: { "tnum": 1 }
        }
    }
    MouseArea { anchors.fill: parent; onClicked: ui.openPop("weather", wxBtn.mapToItem(ui, 0, 0).x + wxBtn.width / 2) }
}
