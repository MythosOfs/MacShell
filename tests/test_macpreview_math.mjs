import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const Z = require("../MacPreview/zoom_math.js");
const F = require("../MacPreview/folder_images.js");

test("zoomAt keeps the image point under the cursor fixed", () => {
    const vw = 1000, vh = 700, cx = 250, cy = 500;
    const oldZoom = 1, panX = 20, panY = -30;
    const newZoom = 4;
    const r = Z.zoomAt(vw, vh, cx, cy, oldZoom, newZoom, panX, panY);
    const beforeX = (cx - vw / 2 - panX) / oldZoom;
    const beforeY = (cy - vh / 2 - panY) / oldZoom;
    const afterX = (cx - vw / 2 - r.panX) / r.zoom;
    const afterY = (cy - vh / 2 - r.panY) / r.zoom;
    assert.ok(Math.abs(beforeX - afterX) < 1e-9);
    assert.ok(Math.abs(beforeY - afterY) < 1e-9);
});

test("zoomAt is a no-op for invalid zooms", () => {
    const r = Z.zoomAt(800, 600, 10, 20, 0, 2, 5, 6);
    assert.deepEqual(r, { zoom: 0, panX: 5, panY: 6 });
});

test("zoomFactor matches exp(-delta * 0.0015)", () => {
    assert.ok(Math.abs(Z.zoomFactor(-120) - Math.exp(0.18)) < 1e-12);
    assert.ok(Math.abs(Z.zoomFactor(120) - Math.exp(-0.18)) < 1e-12);
});

test("fitZoom fits inside the viewport, swaps for 90/270 and caps at 100%", () => {
    assert.equal(Z.fitZoom(1000, 500, 800, 600, 0, 0), 0.8);
    assert.equal(Z.fitZoom(1000, 500, 800, 600, 0, 32), 0.768);
    assert.ok(Math.abs(Z.fitZoom(1000, 500, 800, 600, 90, 0) - 0.6) < 1e-12);
    assert.ok(Math.abs(Z.fitZoom(1000, 500, 800, 600, 270, 0) - 0.6) < 1e-12);
    assert.equal(Z.fitZoom(100, 100, 800, 600, 0, 0), 1);
    assert.equal(Z.fitZoom(0, 100, 800, 600, 0, 0), 1);
});

test("clampZoom uses fit * 0.1 as minimum and 32x as maximum", () => {
    const fit = 0.5;
    assert.equal(Z.zoomLimits(fit).min, 0.05);
    assert.equal(Z.zoomLimits(fit).max, 32);
    assert.equal(Z.clampZoom(0.001, fit), 0.05);
    assert.equal(Z.clampZoom(99, fit), 32);
    assert.equal(Z.clampZoom(2, fit), 2);
});

test("panBounds centers small images and clamps large ones", () => {
    const small = Z.panBounds(1, 400, 300, 1000, 700, 0);
    assert.deepEqual(small, { maxX: 0, maxY: 0 });
    const large = Z.panBounds(2, 1000, 800, 1000, 700, 0);
    assert.deepEqual(large, { maxX: 500, maxY: 450 });
    const rot = Z.panBounds(1, 1000, 400, 1000, 700, 90);
    assert.deepEqual(rot, { maxX: 0, maxY: 150 });
    assert.deepEqual(Z.clampPan(900, -900, 500, 450), { x: 500, y: -450 });
    assert.deepEqual(Z.clampPan(10, -10, 0, 0), { x: 0, y: 0 });
});

test("rubberBand resists beyond the bounds and leaves inside values untouched", () => {
    assert.equal(Z.rubberBand(120, -500, 500, 1000), 120);
    const over = Z.rubberBand(700, -500, 500, 1000);
    assert.ok(over > 500 && over < 700);
    const under = Z.rubberBand(-700, -500, 500, 1000);
    assert.ok(under < -500 && under > -700);
    assert.equal(Z.rubberBand(600, 0, 0, 0), 0);
});

test("projectMomentum projects forward and nextIndex does not wrap", () => {
    assert.ok(Z.projectMomentum(1000) > 0);
    assert.equal(Z.projectMomentum(-1000) < 0, true);
    assert.equal(Z.nextIndex(0, -1, 3), -1);
    assert.equal(Z.nextIndex(2, 1, 3), -1);
    assert.equal(Z.nextIndex(1, 1, 3), 2);
    assert.equal(Z.nextIndex(0, 1, 0), -1);
});

test("naturalCompare / naturalSort sort numeric names naturally", () => {
    const names = ["img10.png", "Img2.png", "img1.png", "img02.png", "a.png"];
    const sorted = Z.naturalSort(names);
    assert.deepEqual(sorted.slice(0, 2), ["a.png", "img1.png"]);
    assert.equal(sorted[2], "Img2.png");
    assert.equal(sorted[3], "img02.png");
    assert.equal(sorted[4], "img10.png");
    assert.equal(Z.naturalCompare("2", "10") < 0, true);
    assert.equal(Z.naturalCompare("a", "A"), 0);
    assert.equal(Z.naturalCompare("a1", "a"), 1);
});

test("folder_images filters images, sorts naturally and navigates without wrap", () => {
    assert.equal(F.isImageFile("x.PNG"), true);
    assert.equal(F.isImageFile("x.txt"), false);
    assert.equal(F.folderOf("/a/b/c.png"), "/a/b");
    assert.equal(F.fileName("/a/b/c.png"), "c.png");
    assert.equal(F.baseName("/a/b/c.png"), "c");
    assert.equal(F.joinPath("/a/b", "c.png"), "/a/b/c.png");
    assert.equal(F.joinPath("/", "c.png"), "/c.png");
    const out = "z10.png\na2.jpg\nreadme.txt\nA1.png\n";
    const files = F.listFromOutput(out, "/pics");
    assert.deepEqual(files, ["/pics/A1.png", "/pics/a2.jpg", "/pics/z10.png"]);
    assert.equal(F.indexOfPath(files, "/pics/a2.jpg"), 1);
    assert.equal(F.neighbor(files, "/pics/A1.png", -1), "");
    assert.equal(F.neighbor(files, "/pics/z10.png", 1), "");
    assert.equal(F.neighbor(files, "/pics/A1.png", 1), "/pics/a2.jpg");
    assert.equal(F.urlToPath("file:///a/b%20c%23d.png"), "/a/b c#d.png");
    assert.equal(F.pathToUrl("/a/b c#d?e.png"), "file:///a/b%20c%23d%3Fe.png");
    assert.equal(F.pathToUrl("relative.png"), "");
});
