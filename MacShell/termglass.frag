#version 440
// Liquid Glass rim for a terminal window (TermGlass.qml): the refraction model of dockglass.frag (rounded-rect SDF -> convex
// bezel -> Snell's law -> dispersion) but ONLY on a narrow ring along the window edge, with NO blur. Inside the ring the item is
// fully transparent, so the terminal shows through untouched. The backdrop (wallpaper + the windows behind the terminal) is read
// from a plain texture; each ring pixel takes 3 samples (one per colour channel).
//
// Build:  qsb --qt6 -o termglass.frag.qsb termglass.frag   (TermGlass.qml builds it on demand, like dockglass.frag)

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;      // the ring item = the terminal window, px
    vec2 srcSize;       // backdrop texture size, px
    vec2 srcOffset;     // where the item's top-left sits inside the backdrop texture, px
    float radius;       // corner radius, px (the window's own rounding)
    float ringW;        // width of the glass ring, px
    float thickness;    // how far the rim shifts the backdrop, px
    float dispersion;   // chromatic split (0 = none)
    float tintMix;      // 0..1 amount of tint over the refracted picture
    float saturation;
    float dark;         // 0 = light mode, 1 = dark mode
    float rim;          // specular edge highlight strength (1 = Dock strength)
    float debug;        // 1 = whole item shows the raw backdrop texture
};

layout(binding = 1) uniform sampler2D src;

vec3 backdrop(vec2 pItem)
{
    vec2 uv = (pItem + srcOffset) / srcSize;
    return texture(src, clamp(uv, vec2(0.001), vec2(0.999))).rgb;
}

float roundBox(vec2 q, vec2 hs, float r)
{
    vec2 d = abs(q) - (hs - r);
    return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - r;
}

void main()
{
    vec2 p  = qt_TexCoord0 * itemSize;
    vec2 hs = itemSize * 0.5;
    vec2 q  = p - hs;
    float r = min(radius, min(hs.x, hs.y));

    float sd  = roundBox(q, hs, r);
    float cov = clamp(0.5 - sd, 0.0, 1.0);
    float t   = max(-sd, 0.0);

    if (debug > 0.5) { fragColor = vec4(backdrop(p), 1.0) * cov * qt_Opacity; return; }
    if (cov <= 0.0 || t > ringW) { fragColor = vec4(0.0); return; }      // outside, and the whole inside: nothing (and no texture reads)

    vec2 d2 = abs(q) - (hs - r);
    vec2 sg = vec2(q.x >= 0.0 ? 1.0 : -1.0, q.y >= 0.0 ? 1.0 : -1.0);
    vec2 m  = max(d2, 0.0);
    vec2 g  = (length(m) > 1e-4) ? normalize(m) * sg
                                 : ((d2.x > d2.y) ? vec2(sg.x, 0.0) : vec2(0.0, sg.y));

    // convex squircle bezel -> surface normal -> Snell refraction (glass n ~ 1.5)
    float bz    = max(ringW, 1.0);
    float u     = clamp(t / bz, 0.0, 1.0);
    float om    = 1.0 - u;
    float om4   = om * om * om * om;
    float slope = min((om * om * om) / pow(max(1.0 - om4, 1e-3), 0.75), 7.0);
    vec3 n      = normalize(vec3(g * slope, 1.0));
    vec3 rd     = refract(vec3(0.0, 0.0, -1.0), n, 1.0 / 1.5);
    vec2 disp   = rd.xy / max(-rd.z, 0.2) * thickness;

    vec3 col;
    col.r = backdrop(p + disp * (1.0 + dispersion)).r;
    col.g = backdrop(p + disp).g;
    col.b = backdrop(p + disp * (1.0 - dispersion)).b;

    float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
    col = mix(vec3(l), col, saturation);
    float lw   = smoothstep(0.30, 0.80, l);
    float adapt = mix(0.78, 1.28, mix(1.0 - lw, lw, dark));
    vec3 tintC = mix(vec3(1.0), vec3(0.09, 0.09, 0.10), dark);
    col = mix(col, tintC, clamp(tintMix * adapt, 0.0, 1.0));
    col += mix(0.055, 0.020, dark);

    // Dock-style edge light: crisp line on the edge, strongest at top / bottom, whisper on the sides, plus a short glow inside
    float aY   = pow(abs(g.y), 1.5);
    float wT   = smoothstep(-0.3, 0.3, -g.y);
    float lineA = 0.025 + aY * mix(0.275, 0.155, wT);
    float poolA = aY * mix(0.10, 0.055, wT);
    float kk   = (t - 0.7) / 0.55;
    float fE   = (lineA * exp(-(kk * kk)) + poolA * exp(-t / mix(3.0, 4.5, wT))) * rim;
    col = clamp(col * (1.0 + fE) + vec3(fE * 0.10), 0.0, 1.0);

    // strongest at the very edge, gone at the inner side of the ring, so the terminal text underneath is not covered
    float a = cov * (1.0 - smoothstep(ringW * 0.25, ringW, t)) * qt_Opacity;
    fragColor = vec4(col * a, a);
}
