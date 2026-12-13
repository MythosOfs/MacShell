import QtQuick
import QtQuick.Effects

// ScreenGlass — the Liquid Glass background of a panel in a shell window that has no glass backdrop of its own
// (Force Quit, Activity Monitor, the password prompt, Quick Look). It is the same GlassCtx / GGlass / liquidglass shader
// and the same settings as the Control Center and Spotlight, plus the menu-bar menus' MenuBorder.
//
// Backdrop: ONE still picture of the screen, taken when the window opens (and again on each screen it follows the focus to).
// Until that picture is in, the owner keeps its whole window at opacity 0 (bind it to `ready`), so the picture shows what is
// behind the window and never the window itself.
// The owner's dimming scrim is laid over that picture too (`scrim`), so the glass refracts exactly what is around it.
// Only the panel's surroundings are blurred (half size), once: the picture is still, nothing re-renders while it is open.
//
// Cost: nothing while the dialog is closed (it lives inside the dialog's Loader). The owner keeps the Loader alive
// `graceMs` after closing, so a capture frame still in flight never lands on a destroyed object (see SafeCapture.qml).
// No liquid glass (the bar style is not "liquid", the shader failed, gaming mode) or no picture within `waitMs`: a plain
// opaque pane in the old colours, so the dialog is readable on any background.
//
// Put it as the first child of the panel, anchors.fill: parent; the panel itself draws no background.
// A window that does not cover the whole output passes its top-left corner on the screen as `origin`.
// `backdrop`: an item of the same window that already draws what is behind the panel (Mission Control's dimmed wallpaper):
// the glass refracts that item instead of a screen picture (no capture, no wait). It must not contain the panel.
Item {
    id: sg

    property var bar: null              // MacBar (hub.bar): glass settings and shader
    property var screen: null           // the ShellScreen the window is on
    property bool dark: true
    property real cornerR: 18
    property real scrim: 0              // alpha of the black scrim the owner draws over the screen
    property real veil: dark ? 0.6 : 0  // dark mode: Spotlight's dark layer; a panel without a scrim needs more over a bright backdrop
    property int waitMs: 600
    property point origin: Qt.point(0, 0) // the window's top-left corner on the screen
    property Item backdrop: null

    readonly property real m: 64        // backdrop margin around the panel (room for the blur and the refraction)
    readonly property bool wantGlass: !!bar && bar.liquidActive === true
    readonly property bool liquid: wantGlass && (!!backdrop || (cap.hasContent === true && cap.held === cap.want))
    readonly property bool ready: !wantGlass || liquid || waitT.triggeredOnce
    readonly property alias ctx: gctx

    // where the panel is on the screen (or in `backdrop`)
    property point sp: Qt.point(0, 0)
    function syncPos() {
        var p = sg.mapToItem(sg.backdrop, 0, 0);
        if (!sg.backdrop) p = Qt.point(p.x + sg.origin.x, p.y + sg.origin.y);
        if (Math.abs(p.x - sp.x) > 0.01 || Math.abs(p.y - sp.y) > 0.01) sp = p;
    }
    onWidthChanged: { syncPos(); refreshGlass(); }
    onOriginChanged: syncPos()
    onHeightChanged: { syncPos(); refreshGlass(); }
    Component.onCompleted: { syncPos(); refreshGlass(); }
    Connections {
        target: sg.Window.window
        function onAfterAnimating() { sg.syncPos(); }
    }

    Timer {
        id: waitT
        property bool triggeredOnce: false
        interval: sg.waitMs
        running: true
        onTriggered: triggeredOnce = true
    }
    // The dialog follows the focused monitor (the owner binds `screen` to it): the new screen needs its own picture, and until
    // that is in, the window hides again, or the capture would show the dialog itself instead of what is behind it.
    onScreenChanged: { waitT.triggeredOnce = false; waitT.restart(); refreshGlass(); }

    // ── backdrop: the screen picture + the owner's scrim, in screen coordinates (never drawn: a ShaderEffectSource ignores
    // its source's own opacity, the same idiom the menu bar's backdrop uses) ──
    Item {
        id: shot
        x: -sg.sp.x; y: -sg.sp.y
        width: sg.screen ? sg.screen.width : 1
        height: sg.screen ? sg.screen.height : 1
        opacity: 0
        SafeCapture {
            id: cap
            anchors.fill: parent
            want: sg.wantGlass && !sg.backdrop ? sg.screen : null
            wantLive: false
            stagger: false
            healOnResize: false
            graceMs: 250
            paintCursor: false
            tag: "screenglass"
        }
        Rectangle { anchors.fill: parent; color: "black"; opacity: sg.scrim }
    }
    readonly property rect capRect: Qt.rect(sg.sp.x - m, sg.sp.y - m, width + 2 * m, height + 2 * m)
    // The picture is still (SafeCapture grabs one frame, the dialog does not move while open), so the two texture
    // sources render once on demand instead of every frame. refreshGlass() schedules that one update whenever the
    // content, the panel position or the backdrop changes. The blur pass is refreshed in Window.afterRendering —
    // i.e. after the shot capture actually landed in this frame — instead of on a fixed 24 ms timer that froze on
    // a stale/black FBO whenever a frame took longer than 24 ms.
    property bool refreshPending: false
    function refreshGlass() {
        if (shotSrc) shotSrc.scheduleUpdate();
        refreshPending = true;
    }
    Connections {
        target: sg.Window.window
        function onAfterRendering() {
            if (!sg.refreshPending) return;
            sg.refreshPending = false;
            if (blurSrc) blurSrc.scheduleUpdate();
        }
    }
    onLiquidChanged: refreshGlass()
    onSpChanged: refreshGlass()
    onBackdropChanged: refreshGlass()
    Connections {
        target: cap
        function onHasContentChanged() { sg.refreshGlass(); }
    }
    ShaderEffectSource {
        id: shotSrc
        sourceItem: sg.liquid ? (sg.backdrop ? sg.backdrop : shot) : null
        sourceRect: sg.capRect
        textureSize: Qt.size(Math.max(1, Math.round(sg.capRect.width * 0.5)), Math.max(1, Math.round(sg.capRect.height * 0.5)))
        live: false
        visible: false
    }
    MultiEffect {
        id: blurFx
        source: shotSrc
        width: shotSrc.textureSize.width; height: shotSrc.textureSize.height
        blurEnabled: true
        blurMax: 64                     // Spotlight's strong frost: text-heavy panels stay readable over anything
        blur: 1.0
        autoPaddingEnabled: false
        visible: false
    }
    ShaderEffectSource {
        id: blurSrc
        sourceItem: sg.liquid ? blurFx : null
        mipmap: true                    // liquidglass.frag samples with textureLod(): it needs mip levels
        live: false
        visible: false
    }
    GlassCtx {
        id: gctx
        showBorders: sg.bar ? sg.bar.showBorders : false
        contrastBoost: sg.bar && sg.bar.increaseContrast ? 0.25 : 0
        src: blurSrc
        srcRect: Qt.rect(-sg.m, -sg.m, sg.width + 2 * sg.m, sg.height + 2 * sg.m)
        frame: sg
        liquid: sg.liquid
        shaderUrl: sg.bar ? sg.bar.glassShaderUrl : ""
        dark: sg.dark
        veil: sg.veil                   // white text stays readable over a bright backdrop
        lightVeil: 1.0                  // light mode: the frosted-white layer keeps dark text readable over a dark backdrop
        tint: sg.bar ? sg.bar.glassOpacity : 0.42
        // dialogs and alerts follow the slider only towards Tinted: at Clear their text fell to 2.8:1 over a bright wallpaper
        intensity: sg.bar ? Math.max(1, sg.bar.glassIntensity) : 1
        strength: (sg.bar ? sg.bar.glassLiquid : 1) * 0.6     // Spotlight's gentle refraction: a big flat pane, not a lens
        rim: (sg.bar ? sg.bar.glassRim : 0.45) * 0.35
        rimTint: 1
        ringW: 0.35
        whiteEdge: false
        grain: sg.bar ? sg.bar.glassGrain : 0.015
        magnifyMul: 0
        onFailed: if (sg.bar) sg.bar.glassState = "failed"
    }

    // ── fallback: plain opaque pane ──
    Rectangle {
        visible: !sg.liquid
        anchors.fill: parent
        radius: sg.cornerR
        color: sg.dark ? "#1A1A1E" : "#F5F5F7"
        border.width: 1
        border.color: sg.dark ? Qt.rgba(1, 1, 1, 0.18) : Qt.rgba(0, 0, 0, 0.12)
    }
    GGlass {
        visible: sg.liquid
        anchors.fill: parent
        gx: gctx
        cornerR: sg.cornerR
        thickness: 26
        shadowAmt: 0.22
    }
    MenuBorder {
        visible: sg.liquid
        anchors.fill: parent
        cornerR: sg.cornerR
        dark: sg.dark
        tint: sg.bar ? sg.bar.menuBorderColor : "#8A9AB5"
        amount: 1
    }
}
