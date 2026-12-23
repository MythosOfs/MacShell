// The video decoder of LiveWall, created by it only while an animated wallpaper plays. A file of its own so that QtMultimedia
// is not loaded before that.
import QtQuick
import QtMultimedia
import "shared/FileUrl.js" as FileUrl

Item {
    id: box
    property var wall: null          // the LiveWall this decoder belongs to
    readonly property bool run: !!wall && !wall.paused
    function resumeFrom() { if (wall.resumePos > 0) mp.position = wall.resumePos; }
    onRunChanged: {
        if (run) { resumeFrom(); mp.play(); }
        else { wall.resumePos = mp.position; mp.pause(); }
    }
    MediaPlayer {
        id: mp
        source: wall ? FileUrl.fromPath(wall.video) : ""
        loops: MediaPlayer.Infinite
        videoOutput: vo
        onErrorOccurred: function (error, errorString) { console.warn("[livewall] cannot play", wall.video, error, errorString); }
        // a seek before the video is loaded is dropped, so a decoder created again after a pause seeks here
        onMediaStatusChanged: if (mediaStatus === MediaPlayer.LoadedMedia) box.resumeFrom()
        Component.onCompleted: { if (box.run) play(); }
    }
    VideoOutput {
        id: vo
        anchors.fill: parent
        fillMode: VideoOutput.PreserveAspectCrop
        // nothing is drawn until the first frame has arrived, so the still picture underneath never flashes
        visible: mp.playbackState !== MediaPlayer.StoppedState && mp.hasVideo
    }
}
