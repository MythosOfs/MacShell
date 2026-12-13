// LiveWall — the animated wallpaper (video) for the Liquid Glass backdrops. The glass of the Dock, the menus, the widgets and the
// Settings window refracts a picture of the wallpaper; for an animated wallpaper this item plays a video (muted) on top of that
// picture, so the glass shows the wallpaper moving in real time.
// `video` is what the shell hands in as bar.glassVideo: "" while "Animated wallpaper in glass" is off (the default), otherwise a small
// 720 px / 30 fps copy of the wallpaper. With `video` empty, `live` false, or the wallpaper a still picture again, the Loader is inactive
// and no decoder exists at all. `paused` keeps the decoder idle (desktop covered by windows, Game Mode) without tearing it down.
import QtQuick
import QtMultimedia
import "LiveWallRegistry.js" as LiveWallRegistry
import "shared/FileUrl.js" as FileUrl

Item {
    id: lw
    property string video: ""        // absolute path of the video wallpaper, "" = a still picture
    property string role: ""         // host role ("bar", "dock", "widgets", "desktop", "settings") for per-role multi-monitor dedup
    property bool live: false        // real-time glass switched on
    property bool paused: false      // e.g. the desktop is completely covered by windows
    property bool keepVisible: false // true when drawn directly (e.g. MacBar) and also sampled by WallCrops
    property int priority: 0         // higher wins the per-(role, video) decoder lease across monitors
    property bool preferred: false   // tie-breaker (e.g. primary/focused monitor)
    property bool ownsDecoder: false // managed by LiveWallRegistry: at most one MediaPlayer per (role, video)
    readonly property bool active: live && video !== "" && (!userGated || users > 0)
    property bool userGated: false   // when true, the decoder only exists while a WallCrop still uses the wall
    property int users: 0            // MacWidgets' shared wall: number of WallCrops showing it
    property int unloadAfterMs: 5000
    property bool unloaded: false
    property real resumePos: 0       // last playback position, so a resume after the pause-unload does not jump to frame 0
    property string _regKey: ""

    function _syncLease() {
        var next = lw.active ? LiveWallRegistry.makeKey(lw.role, lw.video) : "";
        LiveWallRegistry.sync(lw, lw._regKey, next);
        lw._regKey = next;
    }

    Component.onCompleted: _syncLease()
    Component.onDestruction: { LiveWallRegistry.unregister(lw, lw._regKey); lw._regKey = ""; }
    onActiveChanged: { if (!active) unloaded = false; _syncLease(); }
    onVideoChanged: _syncLease()
    onRoleChanged: _syncLease()
    onUsersChanged: _syncLease()
    onPausedChanged: {
        if (!paused) {
            pauseUnloadT.stop();
            unloaded = false;
        }
        _syncLease();
    }
    onUnloadedChanged: _syncLease()
    onPriorityChanged: _syncLease()
    onPreferredChanged: _syncLease()
    Timer {
        id: pauseUnloadT
        interval: lw.unloadAfterMs
        running: lw.active && lw.paused && !lw.unloaded
        onTriggered: lw.unloaded = true
    }

    Loader {
        id: wallLoader
        anchors.fill: parent
        active: lw.active && !lw.unloaded && lw.ownsDecoder
        sourceComponent: Item {
            id: box
            readonly property bool run: !lw.paused
            function resumeFrom() { if (lw.resumePos > 0) mp.position = lw.resumePos; }
            onRunChanged: {
                if (run) { resumeFrom(); mp.play(); }
                else { lw.resumePos = mp.position; mp.pause(); }
            }
            MediaPlayer {
                id: mp
                source: FileUrl.fromPath(lw.video)
                loops: MediaPlayer.Infinite
                videoOutput: vo
                onErrorOccurred: function (error, errorString) { console.warn("[livewall] cannot play", lw.video, error, errorString); }
                Component.onCompleted: { if (box.run) { box.resumeFrom(); play(); } }
            }
            VideoOutput {
                id: vo
                anchors.fill: parent
                fillMode: VideoOutput.PreserveAspectCrop
                // nothing is drawn until the first frame has arrived, so the still picture underneath never flashes
                visible: mp.playbackState !== MediaPlayer.StoppedState && mp.hasVideo
            }
        }
    }
}
