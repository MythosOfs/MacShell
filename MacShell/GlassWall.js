.pragma library

// The file a glass surface decodes to `width` pixels: the hub's small copy of the wallpaper (GlassWallpaper.qml), or the picture itself
// without a hub. Every glass surface asks here, so they all share one decoded picture.
function file(hub, path, width) {
    return hub && hub.glassWall ? hub.glassWall.file(path, width) : path;
}
