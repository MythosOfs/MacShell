.pragma library

// Outline of the Dock's label / context-menu bubble (macOS Tahoe): a rounded rectangle with continuous-looking corners and,
// optionally, a small pointer tail under its bottom edge. The tail is one smooth wedge: concave "fillets" where it leaves the
// body and a rounded tip, exactly like the real thing.
//
//   ox, oy   where the body's top-left corner lies on the canvas
//   W, H     body size (the tail hangs BELOW H and is not part of it)
//   r        corner radius
//   tx       x of the tail's centre, relative to the body's left edge
//   tw, th   tail width at the body edge (fillets included) and its depth; th <= 0 = no tail
//   tr       radius of the tail tip
//
// outline() draws it on anything with the Canvas path methods: build() passes a Canvas 2D context (the caller fills / strokes /
// clips it), svg() a writer for an SVG path string (for a QtQuick.Shapes PathSvg). It runs per frame while the bubble resizes,
// so no list of commands is built in between.
function outline(p, ox, oy, W, H, r, tx, tw, th, tr) {
    var c = Math.max(0.5, Math.min(r * 1.12, W / 2, H / 2));      // corner length: a little longer than r = flatter, Apple-like corner
    var ck = c * 0.66;                                               // bezier handle length (0.5523 would be a plain circular arc)
    p.moveTo(ox + c, oy);
    p.lineTo(ox + W - c, oy);
    p.bezierCurveTo(ox + W - c + ck, oy, ox + W, oy + c - ck, ox + W, oy + c);
    p.lineTo(ox + W, oy + H - c);
    p.bezierCurveTo(ox + W, oy + H - c + ck, ox + W - c + ck, oy + H, ox + W - c, oy + H);

    var hb = tw / 2;
    var maxHb = Math.max(0, (W - 2 * c) / 2);
    if (hb > maxHb) hb = maxHb;
    if (th > 0 && tw > 0 && hb > 0) {
        // The tail is a flat V with a rounded tip, blended into the body edge by a small fillet on each side:
        //   hb   half of the base, fillets included          hw0  where the straight sides would meet the body edge
        //   g    length of the tip rounding along a side     thA  depth of the (sharp) apex; the rounded tip ends up exactly th deep
        var hw0 = hb * 0.68;
        var f = hb - hw0;
        var g = Math.max(tr, 0.5) * 1.5;
        var thA = th, L = 1, ux = 0, uy = 1;
        for (var it = 0; it < 4; it++) {
            L = Math.sqrt(hw0 * hw0 + thA * thA);
            uy = thA / L;
            thA = th + 0.5 * g * uy;
        }
        L = Math.sqrt(hw0 * hw0 + thA * thA);
        ux = hw0 / L;
        uy = thA / L;
        var cx = ox + Math.max(c + hb, Math.min(W - c - hb, tx));    // never closer to a corner than the corner itself
        var by = oy + H;
        p.lineTo(cx + hb, by);
        p.quadraticCurveTo(cx + hw0, by, cx + hw0 - ux * f, by + uy * f);
        p.lineTo(cx + ux * g, by + thA - uy * g);
        p.quadraticCurveTo(cx, by + thA, cx - ux * g, by + thA - uy * g);
        p.lineTo(cx - hw0 + ux * f, by + uy * f);
        p.quadraticCurveTo(cx - hw0, by, cx - hb, by);
    }

    p.lineTo(ox + c, oy + H);
    p.bezierCurveTo(ox + c - ck, oy + H, ox, oy + H - c + ck, ox, oy + H - c);
    p.lineTo(ox, oy + c);
    p.bezierCurveTo(ox, oy + c - ck, ox + c - ck, oy, ox + c, oy);
    p.closePath();
}

function build(ctx, ox, oy, W, H, r, tx, tw, th, tr) {
    ctx.beginPath();
    outline(ctx, ox, oy, W, H, r, tx, tw, th, tr);
}

var svgPath = {
    d: "",
    moveTo: function (x, y) { this.d += "M" + x.toFixed(2) + " " + y.toFixed(2) + " "; },
    lineTo: function (x, y) { this.d += "L" + x.toFixed(2) + " " + y.toFixed(2) + " "; },
    bezierCurveTo: function (x1, y1, x2, y2, x, y) {
        this.d += "C" + x1.toFixed(2) + " " + y1.toFixed(2) + " " + x2.toFixed(2) + " " + y2.toFixed(2) + " " + x.toFixed(2) + " " + y.toFixed(2) + " ";
    },
    quadraticCurveTo: function (x1, y1, x, y) { this.d += "Q" + x1.toFixed(2) + " " + y1.toFixed(2) + " " + x.toFixed(2) + " " + y.toFixed(2) + " "; },
    closePath: function () { this.d += "Z "; }
};

function svg(ox, oy, W, H, r, tx, tw, th, tr) {
    svgPath.d = "";
    outline(svgPath, ox, oy, W, H, r, tx, tw, th, tr);
    return svgPath.d;
}
