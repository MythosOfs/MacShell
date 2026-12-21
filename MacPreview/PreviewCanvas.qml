import QtQuick
import "zoom_math.js" as ZoomMath

Item {
    id: canvas
    clip: true

    property var pal
    property url source
    property string filePath: ""
    property bool animated: false
    property bool paused: false
    property real imageW: 0
    property real imageH: 0
    property int rotation: 0
    property real zoom: 1
    property real panX: 0
    property real panY: 0
    property bool fitMode: true
    property bool animateZoom: true
    property real prevZoom: 1
    property point anchor: Qt.point(width / 2, height / 2)
    property bool dragging: false
    property bool panAnimating: false
    property real dragVX: 0
    property real dragVY: 0
    property double lastDragTime: 0
    property bool showChecker: false

    readonly property real fitZoom: ZoomMath.fitZoom(imageW, imageH, width, height, rotation, 32)
    readonly property real zoomPercent: Math.round(zoom * 100)
    readonly property bool nearest: zoom > 8
    readonly property bool hasImage: imageW > 0 && imageH > 0
    readonly property bool canPan: hasImage && (imageW * zoom > width || imageH * zoom > height)

    signal loaded(real w, real h)
    signal failed()

    Behavior on zoom {
        enabled: canvas.animateZoom
        SpringAnimation { spring: 3; damping: 1.0; mass: 1; epsilon: 0.0005 }
    }

    NumberAnimation { id: panAnimX; target: canvas; property: "panX"; duration: 280; easing.type: Easing.OutCubic }
    NumberAnimation { id: panAnimY; target: canvas; property: "panY"; duration: 280; easing.type: Easing.OutCubic }

    onZoomChanged: {
        if (prevZoom > 0 && zoom > 0 && prevZoom !== zoom) {
            var res = ZoomMath.zoomAt(width, height, anchor.x, anchor.y, prevZoom, zoom, panX, panY);
            panX = res.panX;
            panY = res.panY;
            clampPanNow();
        }
        prevZoom = zoom;
    }
    onWidthChanged: if (fitMode) applyFit(false); else clampPanNow()
    onHeightChanged: if (fitMode) applyFit(false); else clampPanNow()
    onRotationChanged: if (hasImage) {
        if (fitMode) applyFit(false);
        else { zoom = ZoomMath.clampZoom(zoom, fitZoom); clampPanNow(); }
    }
    onImageWChanged: if (hasImage) resetForImage()
    onImageHChanged: if (hasImage) resetForImage()

    function clampPanNow() {
        if (!hasImage) { panX = 0; panY = 0; return; }
        var b = ZoomMath.panBounds(zoom, imageW, imageH, width, height, rotation);
        var p = ZoomMath.clampPan(panX, panY, b.maxX, b.maxY);
        panX = p.x;
        panY = p.y;
    }

    function resetForImage() {
        fitMode = true;
        rotation = 0;
        panX = 0;
        panY = 0;
        animateZoom = false;
        zoom = fitZoom;
        prevZoom = zoom;
        animateZoom = true;
        clampPanNow();
    }

    function applyFit(animate) {
        if (!hasImage) return;
        fitMode = true;
        anchor = Qt.point(width / 2, height / 2);
        panAnimX.stop();
        panAnimY.stop();
        panX = 0;
        panY = 0;
        var target = fitZoom;
        if (animate === false) {
            animateZoom = false;
            zoom = target;
            prevZoom = zoom;
            animateZoom = true;
        } else {
            zoom = target;
        }
        clampPanNow();
    }

    function setZoomAt(z, ax, ay, animate) {
        if (!hasImage) return;
        fitMode = false;
        var target = ZoomMath.clampZoom(z, fitZoom);
        anchor = Qt.point(ax, ay);
        panAnimX.stop();
        panAnimY.stop();
        if (animate === false) {
            var res = ZoomMath.zoomAt(width, height, ax, ay, zoom, target, panX, panY);
            animateZoom = false;
            zoom = target;
            panX = res.panX;
            panY = res.panY;
            prevZoom = zoom;
            animateZoom = true;
            clampPanNow();
        } else {
            zoom = target;
        }
    }

    function setZoomPercent(percent, ax, ay) {
        var x = ax === undefined ? width / 2 : ax;
        var y = ay === undefined ? height / 2 : ay;
        setZoomAt(percent / 100, x, y, true);
    }

    function zoomBy(factor, ax, ay) {
        var x = ax === undefined ? width / 2 : ax;
        var y = ay === undefined ? height / 2 : ay;
        setZoomAt(zoom * factor, x, y, true);
    }

    function toggleAt(x, y) {
        if (!hasImage) return;
        if (fitMode || Math.abs(zoom - fitZoom) < 0.01) setZoomAt(1.0, x, y, true);
        else applyFit(true);
    }

    function rotateBy(delta) {
        if (!hasImage) return;
        var next = ((rotation + delta) % 360 + 360) % 360;
        var wasFit = fitMode;
        rotation = next;
        if (wasFit) applyFit(true);
    }

    function setPan(px, py) {
        panX = px;
        panY = py;
    }

    function applyPanBounds() {
        clampPanNow();
    }

    // ── background: subtle alpha checkerboard ──
    Canvas {
        id: checker
        anchors.fill: parent
        visible: canvas.showChecker
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        property var palWatch: canvas.pal
        onPalWatchChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()
        onPaint: {
            var ctx = getContext("2d");
            ctx.reset();
            var s = 14;
            var c1 = canvas.pal ? canvas.pal.checkerA : Qt.rgba(1, 1, 1, 0.03);
            var c2 = canvas.pal ? canvas.pal.checkerB : Qt.rgba(0, 0, 0, 0.03);
            for (var y = 0; y < height; y += s) {
                for (var x = 0; x < width; x += s) {
                    ctx.fillStyle = (((x / s) + (y / s)) % 2 === 0) ? c1 : c2;
                    ctx.fillRect(x, y, s, s);
                }
            }
        }
    }

    // ── image ──
    Item {
        id: imgBox
        visible: canvas.hasImage
        x: canvas.width / 2 + canvas.panX - width / 2
        y: canvas.height / 2 + canvas.panY - height / 2
        width: Math.max(1, canvas.imageW * canvas.zoom)
        height: Math.max(1, canvas.imageH * canvas.zoom)
        rotation: canvas.rotation
        transformOrigin: Item.Center

        Rectangle {
            anchors.fill: parent
            anchors.margins: -1
            color: "transparent"
            border.width: 1
            border.color: canvas.pal ? canvas.pal.imageOutline : Qt.rgba(0, 0, 0, 0.1)
        }

        Loader {
            anchors.fill: parent
            sourceComponent: canvas.animated ? animatedComp : imageComp
        }
    }

    Component {
        id: imageComp
        Image {
            id: img
            anchors.fill: parent
            source: canvas.source
            asynchronous: true
            autoTransform: true
            cache: false
            mipmap: true
            smooth: !canvas.nearest
            fillMode: Image.Stretch
            sourceSize: Qt.size(8192, 8192)
            onStatusChanged: {
                if (status === Image.Ready) canvas.loaded(implicitWidth, implicitHeight);
                else if (status === Image.Error) canvas.failed();
            }
        }
    }

    Component {
        id: animatedComp
        AnimatedImage {
            id: anim
            anchors.fill: parent
            source: canvas.source
            cache: false
            smooth: !canvas.nearest
            fillMode: Image.Stretch
            paused: canvas.paused
            onStatusChanged: {
                if (status === Image.Ready) canvas.loaded(implicitWidth, implicitHeight);
                else if (status === Image.Error) canvas.failed();
            }
            Component.onCompleted: if (status === Image.Ready) canvas.loaded(implicitWidth, implicitHeight)
        }
    }

    // ── input ──
    WheelHandler {
        id: wheel
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            if (!canvas.hasImage) return;
            var dx = event.pixelDelta.x;
            var dy = event.pixelDelta.y;
            var delta = dy !== 0 ? -dy : (dx !== 0 ? -dx : -event.angleDelta.y);
            var f = ZoomMath.zoomFactor(delta);
            canvas.zoomBy(f, event.x, event.y);
            event.accepted = true;
        }
    }

    PinchHandler {
        id: pinch
        target: null
        property real startZoom: 1
        property real startPanX: 0
        property real startPanY: 0
        property point startCentroid: Qt.point(0, 0)
        onActiveChanged: {
            if (active) {
                startZoom = canvas.zoom;
                startPanX = canvas.panX;
                startPanY = canvas.panY;
                startCentroid = pinch.centroid.position;
                canvas.animateZoom = false;
                canvas.fitMode = false;
                panAnimX.stop();
                panAnimY.stop();
            } else {
                canvas.animateZoom = true;
                canvas.prevZoom = canvas.zoom;
                canvas.clampPanNow();
            }
        }
        onActiveScaleChanged: {
            if (!active || !canvas.hasImage) return;
            var z = ZoomMath.clampZoom(startZoom * pinch.activeScale, canvas.fitZoom);
            var res = ZoomMath.zoomAt(canvas.width, canvas.height, startCentroid.x, startCentroid.y, startZoom, z, startPanX, startPanY);
            var dx = pinch.centroid.position.x - startCentroid.x;
            var dy = pinch.centroid.position.y - startCentroid.y;
            canvas.prevZoom = canvas.zoom;
            canvas.zoom = z;
            canvas.panX = res.panX + dx;
            canvas.panY = res.panY + dy;
            canvas.prevZoom = canvas.zoom;
            canvas.clampPanNow();
        }
    }

    DragHandler {
        id: drag
        target: null
        acceptedButtons: Qt.LeftButton
        property point startPoint: Qt.point(0, 0)
        property real startPanX: 0
        property real startPanY: 0
        property real lastX: 0
        property real lastY: 0
        onActiveChanged: {
            if (active) {
                if (!canvas.hasImage) return;
                canvas.dragging = true;
                panAnimX.stop();
                panAnimY.stop();
                startPoint = drag.centroid.position;
                startPanX = canvas.panX;
                startPanY = canvas.panY;
                lastX = startPoint.x;
                lastY = startPoint.y;
                canvas.lastDragTime = Date.now();
                canvas.dragVX = 0;
                canvas.dragVY = 0;
            } else if (canvas.dragging) {
                canvas.dragging = false;
                canvas.releaseDrag();
            }
        }
        onCentroidChanged: {
            if (!active || !canvas.dragging || !canvas.hasImage) return;
            var p = drag.centroid.position;
            var rawX = startPanX + (p.x - startPoint.x);
            var rawY = startPanY + (p.y - startPoint.y);
            var b = ZoomMath.panBounds(canvas.zoom, canvas.imageW, canvas.imageH, canvas.width, canvas.height, canvas.rotation);
            if (b.maxX <= 0 && b.maxY <= 0) {
                canvas.panX = 0;
                canvas.panY = 0;
                return;
            }
            canvas.panX = ZoomMath.rubberBand(rawX, -b.maxX, b.maxX, canvas.width);
            canvas.panY = ZoomMath.rubberBand(rawY, -b.maxY, b.maxY, canvas.height);
            var now = Date.now();
            var dt = now - canvas.lastDragTime;
            if (dt > 0) {
                var vx = (p.x - lastX) / dt * 1000;
                var vy = (p.y - lastY) / dt * 1000;
                canvas.dragVX = canvas.dragVX * 0.65 + vx * 0.35;
                canvas.dragVY = canvas.dragVY * 0.65 + vy * 0.35;
                canvas.lastDragTime = now;
            }
            lastX = p.x;
            lastY = p.y;
        }
    }

    TapHandler {
        acceptedButtons: Qt.LeftButton
        onDoubleTapped: (eventPoint, button) => {
            if (!canvas.hasImage) return;
            canvas.toggleAt(eventPoint.position.x, eventPoint.position.y);
        }
    }

    function releaseDrag() {
        if (!hasImage) return;
        var b = ZoomMath.panBounds(zoom, imageW, imageH, width, height, rotation);
        if (b.maxX <= 0 && b.maxY <= 0) {
            panX = 0;
            panY = 0;
            return;
        }
        var projX = panX + ZoomMath.projectMomentum(dragVX);
        var projY = panY + ZoomMath.projectMomentum(dragVY);
        var target = ZoomMath.clampPan(projX, projY, b.maxX, b.maxY);
        if (Math.abs(target.x - panX) < 0.5 && Math.abs(target.y - panY) < 0.5) return;
        panAnimX.to = target.x;
        panAnimY.to = target.y;
        panAnimX.restart();
        panAnimY.restart();
    }
}
