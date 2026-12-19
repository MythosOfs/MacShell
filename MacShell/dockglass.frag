#version 440
// Liquid Glass for the Dock, tuned toward macOS Tahoe.
//
// Build:  qsb --qt6 -o dockglass.frag.qsb dockglass.frag
// (MacDock.qml runs this automatically and caches the result in ~/.config/macdock/. If the build fails the Dock keeps
//  using the shared liquidglass.frag, so nothing else in the shell depends on this file.)
//
// This is liquidglass.frag's refraction model (rounded-rect SDF -> convex bezel -> Snell's law -> dispersion) with the
// parts that make the Dock read as Tahoe glass reworked:
//   * edge: a crisp ~1 px specular line that is strong where the edge faces the light (top-left) and weaker on the far side,
//           a soft pooled glow just inside it, and a ~1 px dark line hugging the OUTSIDE of the edge so the glass stays
//           separated from bright wallpapers. Replaces the QML Canvas border, which repainted every frame while icons magnified.
//   * tint: adaptive - bright backdrops get more dark tint (so white icons / labels stay legible), dark backdrops get less,
//           instead of one flat tint amount.
//   * depth: the heavy dark inner edge is gone (Tahoe glass is clear, not smoked); only a faint absorption toward the edge stays.
//   * shadow: a wide ambient layer plus a tight contact layer, offset down, instead of one short 9 px falloff.
//
// Item padding (`pad`) must be >= 30 px so the ambient shadow is not clipped.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;      // whole shader item in px (glass + pad on every side)
    vec2 glassSize;     // the Dock rectangle in px
    vec2 srcSize;       // backdrop texture size in px
    vec2 srcOffset;     // where the item's top-left sits inside the backdrop texture, px
    float pad;          // item padding around the glass (room for the drop shadow)
    float radius;       // corner radius, px
    float bezel;        // width of the refracting rim, px
    float thickness;    // how far the rim shifts the backdrop, px
    float dispersion;   // chromatic split (0 = none)
    float blurPx;       // residual backdrop smoothing, px
    float tintMix;      // 0..1 base amount of flat tint (adapted to the backdrop below)
    float saturation;   // backdrop saturation boost
    float dark;         // 0 = light mode, 1 = dark mode
    float debug;        // 1 = show the raw backdrop texture (magenta = texture is empty)
    float rim;          // specular edge highlight strength
    float grain;        // fine noise amplitude over the whole glass
    float magnify;      // vertical lens magnification of the whole slab
    float shadowAmt;    // drop-shadow strength (1 = default, 0 = none)
    vec4 edgeTint;      // rgb = wallpaper's dominant colour (leans the edge light toward it), a = how strongly
};

layout(binding = 1) uniform sampler2D src;

const int   TAPS  = 24;
const float GAP_K = 0.36180063; // sqrt(PI / TAPS)
// Precomputed Vogel-disk tap offsets (cos(fi*GOLDEN)*r, sin(fi*GOLDEN)*r) and normalized Gaussian weights (exp(-2.2*r^2) / wsum),
// where fi = i + 0.5, r = sqrt(fi / 24), GOLDEN = 2.39996323. Avoids 96 transcendentals per fragment with identical optics.
const vec3 TAP_LUT[TAPS] = vec3[TAPS](
    vec3(+0.05230431, +0.13452729, 0.09850548),
    vec3(-0.22419571, -0.11061775, 0.08987731),
    vec3(+0.30988534, -0.09020945, 0.08200489),
    vec3(-0.19826463, +0.32638087, 0.07482202),
    vec3(-0.08421760, -0.42474392, 0.06826830),
    vec3(+0.38584489, +0.28335559, 0.06228863),
    vec3(-0.51737302, +0.05620043, 0.05683272),
    vec3(+0.36901247, -0.41991641, 0.05185470),
    vec3(+0.01229714, +0.59499197, 0.04731271),
    vec3(-0.43448200, -0.45503706, 0.04316855),
    vec3(+0.65995942, +0.04419916, 0.03938738),
    vec3(-0.54052513, +0.43243410, 0.03593741),
    vec3(+0.11099365, -0.71310150, 0.03278963),
    vec3(+0.41553618, +0.62436342, 0.02991756),
    vec3(-0.75464184, -0.18623200, 0.02729706),
    vec3(+0.70538088, -0.38505992, 0.02490609),
    vec3(-0.26827837, +0.78455511, 0.02272454),
    vec3(-0.34205602, -0.78240932, 0.02073408),
    vec3(+0.80272810, +0.35561345, 0.01891797),
    vec3(-0.85431392, +0.28748517, 0.01726093),
    vec3(+0.44678447, -0.80904283, 0.01574903),
    vec3(+0.22228662, +0.92001195, 0.01436956),
    vec3(-0.80342314, -0.54038066, 0.01311092),
    vec3(+0.97848629, -0.14741524, 0.01196253)
);

// Same natural blur as liquidglass.frag: every tap reads a pre-blurred mip level sized to the gap between taps, Gaussian
// weights, and a per-pixel rotated pattern so leftover gaps turn into grain rather than ghost copies.
// Needs `mipmap: true` on the ShaderEffectSource.
vec3 backdropLod(vec2 pItem, float lod)
{
    vec2 uv = (pItem + srcOffset) / srcSize;
    return textureLod(src, clamp(uv, vec2(0.001), vec2(0.999)), lod).rgb;
}

float ign(vec2 p)
{
    return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715))));
}

// The Dock passes blurPx 1.5 on the MultiEffect-blurred capture: up to this radius one trilinear mip fetch per channel
// replaces the 24-tap disk (73 -> 3 fetches per pixel), with the mip level matched to the disk's blur (see liquidglass.frag).
const float CHEAP_RAD = 2.0;

vec3 blurredDisp(vec2 pItem, vec2 disp, float disperse, float rad)
{
    float R   = max(rad, 0.5) * 1.5;
    vec2  baseG = pItem + disp;
    vec2  baseR = pItem + disp * (1.0 + disperse);
    vec2  baseB = pItem + disp * (1.0 - disperse);
    // disp == 0 or disperse == 0: one fetch per tap, same pixels as three (see liquidglass.frag)
    bool  mono = (disp == vec2(0.0)) || (abs(disperse) < 1e-4);
    if (rad <= CHEAP_RAD) {
        float lc = clamp(0.45 * R + 0.1, 0.0, 6.0);
        if (mono) return backdropLod(baseG, lc);
        return vec3(backdropLod(baseR, lc).r, backdropLod(baseG, lc).g, backdropLod(baseB, lc).b);
    }
    float gap = R * GAP_K;
    float lod = clamp(log2(max(gap, 1.0)) + 0.35, 0.0, 6.0);
    float rot = ign(gl_FragCoord.xy) * 6.2831853;
    float cr  = cos(rot);
    float sr  = sin(rot);
    mat2  rotR = mat2(cr, sr, -sr, cr) * R;
    vec3  acc = vec3(0.0);
    for (int i = 0; i < TAPS; ++i) {
        vec3 tap = TAP_LUT[i];
        vec2 o   = rotR * tap.xy;
        vec3 c;
        if (mono) {
            c = backdropLod(baseG + o, lod);
        } else {
            c.r = backdropLod(baseR + o, lod).r;
            c.g = backdropLod(baseG + o, lod).g;
            c.b = backdropLod(baseB + o, lod).b;
        }
        acc += c * tap.z;
    }
    return acc;
}

float hash12(vec2 p)
{
    vec3 p3 = fract(vec3(p.xyx) * 0.1031);
    p3 += dot(p3, p3.yzx + 33.33);
    return fract((p3.x + p3.y) * p3.z);
}

float roundBox(vec2 q, vec2 hs, float r)
{
    vec2 d = abs(q) - (hs - r);
    return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - r;
}

void main()
{
    vec2 p  = qt_TexCoord0 * itemSize;
    vec2 hs = glassSize * 0.5;
    vec2 q  = p - vec2(pad) - hs;
    float r = min(radius, min(hs.x, hs.y));

    float sd  = roundBox(q, hs, r);               // < 0 inside the glass
    float cov = clamp(0.5 - sd, 0.0, 1.0);        // anti-aliased coverage

    if (debug > 0.5) {
        vec4 s = texture(src, clamp((p + srcOffset) / srcSize, vec2(0.001), vec2(0.999)));
        fragColor = (s.a < 0.01 ? vec4(1.0, 0.0, 1.0, 1.0) : vec4(s.rgb / max(s.a, 1e-3), 1.0)) * cov * qt_Opacity;
        return;
    }

    // ── outside the glass: nothing at all (no shadow, no dark outline) ──
    if (cov <= 0.0) {
        fragColor = vec4(0.0);
        return;
    }

    // ── distance to edge + outward edge direction ──
    float t = max(-sd, 0.0);
    vec2 d2 = abs(q) - (hs - r);
    vec2 sg = vec2(q.x >= 0.0 ? 1.0 : -1.0, q.y >= 0.0 ? 1.0 : -1.0);
    vec2 m  = max(d2, 0.0);
    vec2 g  = (length(m) > 1e-4) ? normalize(m) * sg
                                 : ((d2.x > d2.y) ? vec2(sg.x, 0.0) : vec2(0.0, sg.y));

    // ── convex squircle bezel -> surface normal ──
    float bz   = max(bezel, 1.0) * 1.45;
    float u    = clamp(t / bz, 0.0, 1.0);
    float om   = 1.0 - u;
    float om4  = om * om * om * om;
    float slope = (om * om * om) / pow(max(1.0 - om4, 1e-3), 0.75);
    slope = min(slope, 7.0);
    vec3 n = normalize(vec3(g * slope, 1.0));

    // ── refraction: glass n~1.5, ray enters straight down ──
    vec3 rd   = refract(vec3(0.0, 0.0, -1.0), n, 1.0 / 1.5);
    vec2 disp = rd.xy / max(-rd.z, 0.2) * thickness * 1.35;

    vec2 ps = vec2(p.x, (p.y - pad - hs.y) * (1.0 - magnify * 1.5) + pad + hs.y);
    float rad = blurPx * mix(0.45, 1.0, smoothstep(0.0, bz, t));

    vec3 col = blurredDisp(ps, disp, dispersion * 0.6, rad);

    // ── colour: vibrancy, then an ADAPTIVE tint ──
    float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(vec3(l), col, saturation);
    float lw    = smoothstep(0.30, 0.80, l);
    float adapt = mix(0.78, 1.28, mix(1.0 - lw, lw, dark));       // more tint where the backdrop would fight the icons
    vec3 tintC  = mix(vec3(1.0), vec3(0.09, 0.09, 0.10), dark);
    col = mix(col, tintC, clamp(tintMix * adapt, 0.0, 1.0));
    col += mix(0.055, 0.020, dark);

    // ── depth: soft light from above, faint absorption toward the edge (clear glass, not smoked) ──
    float ty = clamp((q.y + hs.y) / glassSize.y, 0.0, 1.0);
    col += (1.0 - ty) * mix(0.040, 0.034, dark);

    // ── edge light, measured from the real macOS Dock ──
    // a thin bright line along the top (+18%) and bottom (+30%) that fades out around the corners, only a whisper on the straight
    // sides (+2.5%), and a short glow just inside the top / bottom edge. All of it scales from the glass's own colour (which is the
    // blurred wallpaper behind the Dock), so the border takes the colour of what is behind it. The dark hairline on the sides is
    // drawn by the QML Canvas around the Dock (the shader draws nothing outside the glass).
    // the light lives only in a narrow band at the edge; skip the exp()s for the whole interior
    if (t < bz * 1.5) {
        float rs    = clamp(rim * 11.111111, 0.0, 3.0);             // 1.0 at the default glass rim (0.45 * 0.20)
        float aY    = pow(abs(g.y), 1.5);                           // 0 on the sides, 1 on the top / bottom
        float wT    = smoothstep(-0.3, 0.3, -g.y);                  // 1 on the top, 0 on the bottom
        float lineA = 0.025 + aY * mix(0.275, 0.155, wT);
        float poolA = aY * mix(0.10, 0.055, wT);
        float kk    = (t - 0.7) / 0.55;
        float fE    = (lineA * exp(-(kk * kk)) + poolA * exp(-t / mix(3.0, 4.5, wT))) * rs;
        col = col * (1.0 + fE) + vec3(fE * 0.10);
    }

    // fine triangular-distribution grain, same on every channel so it reads as texture, not colour noise
    float gn = hash12(gl_FragCoord.xy) + hash12(gl_FragCoord.xy * 1.7 + 17.0) - 1.0;
    col += gn * grain;

    col = clamp(col, 0.0, 1.0);

    // premultiplied: the glass over its own outer line / shadow (they only differ from zero in the 1 px anti-aliased band)
    fragColor = vec4(col * cov, cov) * qt_Opacity;
}
