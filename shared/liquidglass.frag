#version 440
// Liquid Glass for the macdock Dock.
//
// Build:  qsb --qt6 -o liquidglass.frag.qsb liquidglass.frag
// (shell.qml runs this automatically on first use and caches the result in ~/.config/macdock/)
//
// The shader treats the Dock as a slab of curved glass sitting on top of a live backdrop texture:
//   * a rounded-rect signed distance field gives the distance to the edge and the edge direction
//   * a convex "squircle" bezel profile turns that into a surface normal
//   * Snell's law (refract) turns the normal into a lateral shift of the sampled backdrop
//   * the backdrop is sampled per colour channel (dispersion) through a small disk blur
//   * saturation / tint / milky lift, then specular rim, inner depth shading and a soft drop shadow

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
    float blurPx;       // backdrop blur radius, px
    float tintMix;      // 0..1 amount of flat tint (the "translucency" slider)
    float saturation;   // backdrop saturation boost
    float dark;         // 0 = light mode, 1 = dark mode
    float debug;        // 1 = show the raw backdrop texture (magenta = texture is empty)
    float rim;          // specular edge highlight strength (1 = original strength)
    float grain;        // fine noise amplitude over the whole glass
    float magnify;      // vertical lens magnification of the whole slab
    float shadowAmt;    // drop-shadow strength (1 = original, 0 = none) - appended last so older layouts stay compatible
    float rimTint;      // 0 = white rim (Dock / Menu Bar), 1 = rim + border take a brighter shade of the glass's own colour (widgets)
    float ringW;        // width in px of a thin border line along the very edge (0 = none)
    float flatInner;    // 1 = no inner edge shading (the darker inner rim); 0 = original. Appended last, unset = 0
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

// Natural blur, no "duplicated background" ghosts:
//  * every tap reads a pre-blurred mip level sized to the gap between taps, so the taps overlap into one
//    smooth surface instead of showing as separate copies of the content
//  * Gaussian weights give a soft falloff instead of a hard disk edge
//  * the tap pattern is rotated per pixel (interleaved gradient noise), so any leftover gaps turn into
//    fine grain instead of repeating ghost lines
//  * one shared pattern for all three colour channels (dispersion only shifts the centre)
// Needs `mipmap: true` on the ShaderEffectSource (set in MacBar.qml / MacDock.qml).
// The backdrop's alpha is carried through: a semi-transparent backdrop (a flat colour with alpha,
// like the Settings back / forward pill) makes the glass itself semi-transparent; opaque backdrops
// are unchanged.
// Mirror-address the backdrop at its edges instead of clamping (which smeared the edge row/column outward).
// This replaces the four per-edge ShaderEffectSource mirror FBOs that used to pad the backdrop around every
// screen edge, so a bar/dock backdrop costs one texture instead of five.
vec2 mirrorUV(vec2 uv)
{
    uv = abs(uv);
    uv = mod(uv, 2.0);
    uv = 1.0 - abs(uv - 1.0);
    return clamp(uv, vec2(0.001), vec2(0.999));
}

vec4 backdropLod(vec2 pItem, float lod)
{
    vec2 uv = (pItem + srcOffset) / srcSize;
    return textureLod(src, mirrorUV(uv), lod);
}

// Every glass caller except the Settings / installer pills (blurPx 6) passes blurPx 1.0-1.5 on a backdrop that MultiEffect
// already blurred by >= 8 px, where the 24-tap disk adds almost nothing but costs 73 fetches per pixel with dispersion on.
// Up to this radius blurredDisp takes 3-4 fetches instead: one trilinear mip fetch per channel. Within that range the disk
// is a Gaussian of sigma ~0.45 R on mip level ~0.4, and a trilinear fetch at level L has a variance of ~L px^2 for L <= 1
// and ~1 + 3 (L - 1) above, which `0.45 * R + 0.1` matches for R = 0.75..3 (offscreen diff < 1/255, see
// tests/test_hillclimb_wave19_glass_shaders.py).
const float CHEAP_RAD = 2.0;

float ign(vec2 p)
{
    return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715))));
}

vec4 blurredDisp(vec2 pItem, vec2 disp, float disperse, float rad)
{
    vec2  baseG = pItem + disp;
    vec2  baseR = pItem + disp * (1.0 + disperse);
    vec2  baseB = pItem + disp * (1.0 - disperse);
    // no refraction or no dispersion: all three channels sample the same spot, so one fetch per tap gives the same pixels as three
    bool  mono = (disp == vec2(0.0)) || (abs(disperse) < 1e-4);
    float R   = max(rad, 0.5) * 1.5;                       // Gaussian reaches further than a flat disk
    if (rad <= CHEAP_RAD) {                                // one fetch per channel (+ alpha) instead of the 24-tap disk
        // rad 0 (refraction only) keeps the disk's base mip level; a small blur reads the mip level whose trilinear
        // footprint has the variance of the disk's Gaussian plus its base level (see CHEAP_RAD)
        float lc = rad <= 0.01 ? clamp(log2(max(R * GAP_K, 1.0)) + 0.35, 0.0, 6.0) : clamp(0.45 * R + 0.1, 0.0, 6.0);
        vec3 c;
        if (mono) {
            c = backdropLod(baseG, lc).rgb;
        } else {
            c.r = backdropLod(baseR, lc).r;
            c.g = backdropLod(baseG, lc).g;
            c.b = backdropLod(baseB, lc).b;
        }
        return vec4(c, backdropLod(pItem, lc).a);
    }
    float gap = R * GAP_K;                                 // spacing between neighbouring taps, px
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
            c = backdropLod(baseG + o, lod).rgb;
        } else {
            c.r = backdropLod(baseR + o, lod).r;
            c.g = backdropLod(baseG + o, lod).g;
            c.b = backdropLod(baseB + o, lod).b;
        }
        acc += c * tap.z;
    }
    // alpha from one extra tap at the centre (backdrops are smooth, so sampling it per tap would not change anything)
    float alpha = backdropLod(pItem, lod).a;
    return vec4(acc, alpha);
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
        vec4 s = texture(src, mirrorUV((p + srcOffset) / srcSize));
        fragColor = (s.a < 0.01 ? vec4(1.0, 0.0, 1.0, 1.0) : vec4(s.rgb / max(s.a, 1e-3), 1.0)) * cov * qt_Opacity;
        return;
    }

    // ── soft drop shadow (only visible outside the glass) ──
    float shadow = 0.0;
    if (shadowAmt > 0.001) {
        float sds = roundBox(q - vec2(0.0, 3.0), hs, r);
        shadow = 0.30 * shadowAmt * (1.0 - smoothstep(-2.0, 9.0, sds));
    }
    if (sd > 1.0) {
        fragColor = vec4(0.0, 0.0, 0.0, shadow) * qt_Opacity;
        return;
    }

    // ── distance to edge + outward edge direction ──
    float t = max(-sd, 0.0);
    vec2 d2 = abs(q) - (hs - r);
    vec2 sg = vec2(q.x >= 0.0 ? 1.0 : -1.0, q.y >= 0.0 ? 1.0 : -1.0);
    vec2 m  = max(d2, 0.0);
    vec2 g  = (length(m) > 1e-4) ? normalize(m) * sg
                                 : ((d2.x > d2.y) ? vec2(sg.x, 0.0) : vec2(0.0, sg.y));

    // ── convex squircle bezel → surface normal ──
    float bz   = max(bezel, 1.0) * 1.45;           // wider bezel: the glass reads thicker
    float u    = clamp(t / bz, 0.0, 1.0);
    float om   = 1.0 - u;
    float om4  = om * om * om * om;
    float slope = (om * om * om) / pow(max(1.0 - om4, 1e-3), 0.75);
    slope = min(slope, 7.0);
    vec3 n = normalize(vec3(g * slope, 1.0));

    // ── refraction: glass n≈1.5, ray enters straight down ──
    vec3 rd   = refract(vec3(0.0, 0.0, -1.0), n, 1.0 / 1.5);
    vec2 disp = rd.xy / max(-rd.z, 0.2) * thickness * 1.35;

    // the whole slab acts as a gentle vertical lens; blur is crisper right at the curved rim
    vec2 ps = vec2(p.x, (p.y - pad - hs.y) * (1.0 - magnify * 1.5) + pad + hs.y);
    float rad = blurPx * mix(0.45, 1.0, smoothstep(0.0, bz, t));

    // alpha of the backdrop decides how see-through the glass is; rgb comes back straight
    // (divided through by alpha), so opaque backdrops (alpha 1) behave exactly as before
    vec4 b4    = blurredDisp(ps, disp, dispersion * 0.6, rad);
    float aBase = clamp(b4.a, 0.0, 1.0);
    vec3 col = b4.rgb / max(aBase, 1e-3);

    // ── colour grading: vibrancy, tint, milky lift ──
    float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(vec3(l), col, saturation);
    vec3 tintC = mix(vec3(1.0), vec3(0.09, 0.09, 0.10), dark);
    col = mix(col, tintC, tintMix);
    col += mix(0.055, 0.020, dark);

    // ── depth: soft top sheen, darker lower inner edge ──
    float ty = clamp((q.y + hs.y) / glassSize.y, 0.0, 1.0);
    col += (1.0 - ty) * mix(0.040, 0.030, dark);
    float innerK = 1.0 - clamp(flatInner, 0.0, 1.0);
    col *= 1.0 - 0.12 * exp(-t / 6.0) * clamp(g.y, 0.0, 1.0) * innerK;
    col *= 1.0 - 0.10 * exp(-t / (bz * 0.45)) * innerK;          // thick glass absorbs light toward the edge (heavier feel)

    // colour of the rim / border: white, or (rimTint) a brighter shade of what the glass looks like at this spot
    vec3 rimCol = mix(vec3(0.96, 0.98, 1.0), clamp(col * 1.5 + 0.12, 0.0, 1.0), rimTint);

    // ── specular rim, light from the top-left ──
    vec2  L      = normalize(vec2(-0.55, -0.83));
    float facing = dot(g, L);
    float spec   = pow(max(facing, 0.0), 1.6) + 0.55 * pow(max(-facing, 0.0), 2.2);
    float hair   = exp(-t / 1.1);
    float wide   = exp(-t / 5.0);
    float edgeHi = hair * (0.18 + 0.78 * spec) + wide * 0.10 * (0.30 + spec);
    edgeHi *= rim * mix(0.85, 1.0, dark);
    col += edgeHi * rimCol;

    // meniscus: a soft second highlight inside the rim, like surface tension pulling the liquid together
    float mx  = (t - bz * 0.5) / (bz * 0.2 + 1.0);
    float men = exp(-mx * mx);
    col += men * 0.07 * (0.35 + spec) * rim * rimCol;

    // thin border line right at the edge (anti-aliased), brighter on the lit side
    if (ringW > 0.0) {
        float ring = 1.0 - smoothstep(ringW * 0.5, ringW * 0.5 + 1.0, t);
        col = mix(col, rimCol, ring * (0.55 + 0.35 * clamp(facing * 0.5 + 0.5, 0.0, 1.0)));
    }

    // ringW < 0: "corner light" border. A line (|ringW| px) that runs all the way round the glass and fades out only at the
    // top-right and bottom-left corners, and takes a bright shade of the backdrop colour at that spot (dynamic: it follows what
    // is behind the glass). Used by the Control Center; everything else keeps ringW >= 0 and is unchanged.
    if (ringW < 0.0) {
        float rw   = -ringW;
        float ring = 1.0 - smoothstep(rw * 0.5, rw * 0.5 + 1.0, t);
        float glow = exp(-t / (rw * 2.2)) * 0.30;
        float fall = max(r * 3.0, 26.0), fsq = fall * fall;
        vec2  dTR = q - vec2( hs.x, -hs.y), dBL = q - vec2(-hs.x, hs.y);
        float nTR = dot(dTR, dTR), nBL = dot(dBL, dBL);
        float wTR = nTR >= fsq ? 0.0 : pow(clamp(1.0 - sqrt(nTR) / fall, 0.0, 1.0), 1.2);
        float wBL = nBL >= fsq ? 0.0 : pow(clamp(1.0 - sqrt(nBL) / fall, 0.0, 1.0), 1.2);
        float cw   = 1.0 - max(wTR, wBL);
        vec3  ringCol = clamp(col * 2.0 + 0.18, 0.0, 1.0);
        col = mix(col, ringCol, clamp((ring + glow) * cw, 0.0, 1.0) * 0.95);
    }

    // fine triangular-distribution grain, same on every channel so it reads as texture, not colour noise
    float gn = hash12(gl_FragCoord.xy) + hash12(gl_FragCoord.xy * 1.7 + 17.0) - 1.0;
    col += gn * grain;

    col = clamp(col, 0.0, 1.0);

    float aGlass = cov * aBase;                    // the backdrop's transparency becomes the glass's
    float a = aGlass + shadow * (1.0 - aGlass);
    fragColor = vec4(col * aGlass, a) * qt_Opacity;   // premultiplied alpha
}
