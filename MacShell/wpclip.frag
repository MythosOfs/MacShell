#version 440

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec2 itemSize;
    float radius;
    float texAspect;
};

layout(binding = 1) uniform sampler2D source;

void main()
{
    vec2 hs = itemSize * 0.5;
    vec2 p = qt_TexCoord0 * itemSize;
    vec2 q = abs(p - hs) - (hs - vec2(radius));
    float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - radius;
    float px = max(fwidth(d), 1e-4);
    float a = 1.0 - smoothstep(-0.6 * px, 0.6 * px, d);
    if (a <= 0.0) { fragColor = vec4(0.0); return; }

    // PreserveAspectCrop: sample the texture with the centered crop the pinned tile would show.
    float ia = itemSize.x / max(itemSize.y, 1.0);
    float ta = max(texAspect, 1e-4);
    vec2 uv = qt_TexCoord0;
    if (ia > ta) uv.y = 0.5 + (qt_TexCoord0.y - 0.5) * (ta / ia);
    else         uv.x = 0.5 + (qt_TexCoord0.x - 0.5) * (ia / ta);

    vec4 c = texture(source, uv);
    fragColor = vec4(c.rgb * a, c.a * a) * qt_Opacity;
}
