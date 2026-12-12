// WallCrop — a glass widget's piece of the animated wallpaper. MacWidgets keeps one screen-sized LiveWall per desktop window
// (`wall`, at the screen origin); each widget shows the part behind its backdrop through this texture instead of running its own
// LiveWall, so N widgets share one video decoder. Same picture as the old per-widget LiveWall: the crop rectangle is the widget's
// backdrop in screen coordinates, and the area outside the screen stays transparent. The wall only plays while a WallCrop uses it.
import QtQuick

ShaderEffectSource {
    id: crop
    property Item wall: null
    property Item counted: null         // the wall this crop is registered with (QML clears it if that wall is destroyed)
    function track() {
        if (counted) counted.users--;
        counted = wall;
        if (counted) counted.users++;
    }
    onWallChanged: track()
    Component.onCompleted: track()
    Component.onDestruction: { if (counted) counted.users--; }
    sourceItem: visible ? wall : null
    hideSource: wall !== null && !wall.keepVisible // hide standalone widget wall; keep shared backdrop walls visible
    visible: wall !== null && wall.active && wall.ownsDecoder && !wall.unloaded
    live: visible
}
