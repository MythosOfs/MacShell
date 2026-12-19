#version 440
// CornerBorder line (see CornerBorder.qml): a rounded-rect stroke of width lineW, inset by lineW/2 like a Canvas stroke,
// with a diagonal alpha gradient (top-right end -> bottom-left end) that fades out at those two corners.
// GPU SDF instead of a CPU Canvas: size/tint/radius changes only update uniforms, nothing re-rasterises.
// Build:  /usr/lib/qt6/bin/qsb --qt6 -o cornerborder.frag.qsb cornerborder.frag

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;      // this item in px
    float cornerR;      // outer corner radius
    float lineW;        // stroke width, px
    float fade;         // 1 = fade out at top-right / bottom-left, 0 = even all the way round
    vec4 col;           // straight (not premultiplied) rgb + line alpha
};

float sdRoundRect(vec2 p, vec2 halfSize, float r)
{
    vec2 q = abs(p) - halfSize + r;
    return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r;
}

void main()
{
    vec2 p = qt_TexCoord0 * itemSize;
    vec2 c = itemSize * 0.5;
    vec2 hs = (itemSize - lineW) * 0.5;                                  // the stroke's centre line
    float r = max(0.0, min(cornerR - lineW * 0.5, min(hs.x, hs.y)));
    float sd = sdRoundRect(p - c, hs, r);
    float hw = lineW * 0.5;
    float cover = clamp(min(sd + 0.5, hw) - max(sd - 0.5, -hw), 0.0, 1.0);   // 1-px box filter over the stroke band
    // the old QPainter Canvas covered sub-pixel strokes less than their area (measured: w*(1+w)/2 instead of w);
    // keep that look so a 0.35-0.8 px border stays as faint as before
    cover *= lineW < 1.0 ? (1.0 + lineW) * 0.5 : 1.0;

    // linear gradient from (cx+d, cy-d) to (cx-d, cy+d), d = (w+h)/4, with the Canvas colour stops
    float d = (itemSize.x + itemSize.y) * 0.25;
    vec2 g0 = c + vec2(d, -d);
    vec2 dir = vec2(-2.0 * d, 2.0 * d);
    float t = clamp(dot(p - g0, dir) / dot(dir, dir), 0.0, 1.0);
    float e = min(t, 1.0 - t);                                           // the stops are symmetric around 0.5
    float ramp = e < 0.12 ? e / 0.12 * 0.25 : (e < 0.32 ? mix(0.25, 1.0, (e - 0.12) / 0.20) : 1.0);
    float a = col.a * mix(1.0, ramp, fade) * cover * qt_Opacity;

    fragColor = vec4(col.rgb * a, a);
}
