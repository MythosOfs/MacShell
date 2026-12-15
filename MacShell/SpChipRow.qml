import QtQuick

Flickable {
    property var barCtx: null
    property var panelPalCtx: null
    function repItem(rep, i) { return rep ? rep.itemAt(i) : null; }

        id: cr
        property var chips: []              // [{ id, label }]
        property string current: ""
        signal pick(string id)
        height: 28
        contentWidth: crRow.width; contentHeight: 28
        flickableDirection: Flickable.HorizontalFlick
        boundsBehavior: Flickable.StopAtBounds
        interactive: contentWidth > width
        clip: true
        onCurrentChanged: {
            for (var i = 0; i < crRep.count; i++) {
                var c = repItem(crRep, i);
                if (!c || !c.on) continue;
                if (c.x < contentX) contentX = c.x;
                else if (c.x + c.width > contentX + width) contentX = c.x + c.width - width;
            }
            if (current === "" || current === (chips.length > 0 ? chips[0].id : "")) contentX = 0;
        }
        Row {
            id: crRow
            spacing: 6
            Repeater {
                id: crRep
                model: cr.chips
                delegate: SpChip { barCtx: cr.barCtx; panelPalCtx: cr.panelPalCtx;
                    required property var modelData
                    label: modelData.label
                    on: modelData.id === cr.current
                    onPicked: cr.pick(modelData.id)
                }
            }
        }
    
}
