import QtQuick
import "shared/Fonts.js" as Fonts
import "shared/I18n.js" as I18n

Column {
    id: hc
    required property var info
    required property var wd
    property real colW: 40
    width: colW
    spacing: 3 * hc.wd.s
    Text {
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
        text: hc.info.h === "Now" ? I18n.tr("Now") : hc.info.h
        color: hc.wd.fgHour
        font.family: Fonts.forWeight(Font.DemiBold, hc.wd.fam)
        font.pixelSize: 12 * hc.wd.s
        font.weight: Font.DemiBold
    }
    Item {
        width: parent.width
        height: 20 * hc.wd.s
        WeatherIcon {
            visible: hc.wd.showIcon(hc.info.k)
            anchors.centerIn: parent
            kind: hc.info.k
            size: 18 * hc.wd.s
        }
    }
    Text {
        width: parent.width
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
        text: (hc.info.t === null || hc.info.t === undefined || String(hc.info.t).trim() === "" || !isFinite(Number(hc.info.t))) ? "\u2014" : Math.round(Number(hc.info.t)) + hc.wd.unitSuffix
        color: hc.wd.fg
        font.family: Fonts.forWeight(Font.DemiBold, hc.wd.fam)
        font.pixelSize: 15 * hc.wd.s
        font.weight: Font.DemiBold
    }
}
