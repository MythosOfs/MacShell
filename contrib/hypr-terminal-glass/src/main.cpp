// MacShell terminal glass: Liquid Glass rim as a Hyprland window decoration, without decoration:blur.
//
// Two decorations per matching window share one snapshot texture:
//  - UNDER: copies the already rendered scene behind the window (blit from the current framebuffer), builds its mipmaps and
//           draws the frosted (blurred) copy into the window box, under the translucent window
//  - OVER:  draws the rim ring from that copy (SDF, monotonic edge lens, dispersion, tint, light edge)
// Pass order is Z order, so windows and layer surfaces above the terminal cover the ring correctly.
// Parameters: hl.config({ plugin = { termglass = { ... } } }), see README.md.
#include <GLES3/gl32.h>
#include <lua.hpp>
#include <algorithm>
#include <cmath>
#include <vector>
#include "termglass_logic.hpp"
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowPresentation.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/output/Damage.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/render/OpenGL.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/render/decorations/IHyprWindowDecoration.hpp>
#include <hyprland/src/render/pass/PassElement.hpp>
#include <hyprland/src/config/values/types/FloatValue.hpp>
#include <hyprland/src/config/values/types/IntValue.hpp>
#include <hyprland/src/config/values/types/StringValue.hpp>

inline HANDLE PHANDLE = nullptr;

namespace {

struct SConfig {
  SP<Config::Values::CStringValue> classes;
  SP<Config::Values::CFloatValue>  radius, ring, thickness, dispersion, tint, rim, dark, blur;
  SP<Config::Values::CIntValue>    downscale;
} cfg;

// GL objects can only be freed with the render context current: queue them, free at the end of the next frame.
std::vector<GLuint> g_deadTex, g_deadFbo;

struct SShared {
  GLuint                tex = 0, fbo = 0;
  int                   tw = 0, th = 0;       // texture size (px)
  int                   ox = 0, oy = 0;       // origin of the copied region in the framebuffer (px)
  int                   x1 = 0, y1 = 0;       // exclusive end of the copied region in the framebuffer (px)
  int                   fbW = 0, fbH = 0;     // framebuffer dimensions when captured
  int                   ds = 1;               // framebuffer px per texture px
  PHLMONITORREF         mon;                  // monitor this snapshot belongs to
  bool                  initialized = false;  // full backdrop captured for (mon, ox, oy, x1, y1, fbW, fbH, ds)
  bool                  hasMips = false;      // mipmaps match current tex contents
  bool                  mipFilter = false;    // GL_TEXTURE_MIN_FILTER is GL_LINEAR_MIPMAP_LINEAR
  bool                  valid = false;
  termglass::SMatchEntry matchCache;          // PERF-123: O(1) inline class regex match cache
  ~SShared() {
    if (tex) g_deadTex.push_back(tex);
    if (fbo) g_deadFbo.push_back(fbo);
  }
};

void reapGL() {
  if (!g_deadTex.empty()) { glDeleteTextures((GLsizei)g_deadTex.size(), g_deadTex.data()); g_deadTex.clear(); }
  if (!g_deadFbo.empty()) { glDeleteFramebuffers((GLsizei)g_deadFbo.size(), g_deadFbo.data()); g_deadFbo.clear(); }
}

bool canReuseSnapshot(const SShared& sh, PHLMONITOR mon, const termglass::SnapBounds& b, int fbW, int fbH, const Render::CRenderContext& ctx) {
  if (!sh.initialized || !sh.tex || !sh.fbo) return false;
  if (ctx.m_gl.fakeFrame || ctx.m_renderingSnapshot || ctx.m_renderingCapture) return false;
  if (sh.mon.lock() != mon) return false;
  return sh.ox == b.x0 && sh.oy == b.y0 && sh.x1 == b.x1 && sh.y1 == b.y1 &&
         sh.fbW == fbW && sh.fbH == fbH && sh.ds == b.ds &&
         sh.tw == b.tw && sh.th == b.th;
}

GLuint g_prog = 0, g_vao = 0;
struct { GLint src, rect, fb, region, texSize, radius, ring, thick, disp, tint, rim, dark, alpha, blur, mode; } U;

const char* VS = R"(#version 300 es
uniform vec4 uRect; // x,y,w,h in framebuffer px (top-down, GL y == screen y)
uniform vec2 uFB;
void main() {
  vec2 c = vec2(float(gl_VertexID & 1), float((gl_VertexID >> 1) & 1));
  vec2 p = uRect.xy + c * uRect.zw;
  gl_Position = vec4(p / uFB * 2.0 - 1.0, 0.0, 1.0);
})";

// Rim colour and light edge from MacShell/liquidglass.frag; the frost blur samples the snapshot's mipmaps like its blurredDisp.
// uMode 0 = frost over the whole box (drawn under the window), 1 = rim ring (drawn over the window).
const char* FS = R"(#version 300 es
precision highp float;
uniform sampler2D src;
uniform vec4 uRect;
uniform vec4 uRegion;   // x,y: snapshot origin in framebuffer px, z: texture px per framebuffer px
uniform vec2 uTexSize;  // snapshot size in framebuffer px
uniform float uRadius, uRing, uThick, uDisp, uTint, uRim, uDark, uAlpha, uBlur;
uniform int uMode;
out vec4 fragColor;

// Taps stay inside the window box: past its edge lies the window's own shadow, which would darken the frost along the edge.
vec3 tap(vec2 fragPx, float lod) {
  vec2 p = clamp(fragPx, uRect.xy + 1.0, uRect.xy + uRect.zw - 1.0);
  return textureLod(src, (p - uRegion.xy) / uTexSize, lod).rgb;
}
float ign(vec2 p) { return fract(52.9829189 * fract(dot(p, vec2(0.06711056, 0.00583715)))); }
// Gaussian-weighted golden-angle disk of radius R (framebuffer px); every tap reads the mip level sized to the gap between
// taps, so the taps overlap into one smooth surface. R < 0.5: the sharp copy.
vec3 blurred(vec2 p, float R) {
  if (R < 0.5) return tap(p, 0.0);
  const int TAPS = 16;
  float lod = log2(max(R * 0.443 * uRegion.z, 1.0)) + 0.35;   // 0.443 = sqrt(pi / TAPS): tap spacing / R
  float rot = ign(gl_FragCoord.xy) * 6.2831853;
  vec3 acc = vec3(0.0);
  float ws = 0.0;
  for (int i = 0; i < TAPS; ++i) {
    float fi = float(i) + 0.5, r = sqrt(fi / float(TAPS)), a = fi * 2.39996323 + rot, w = exp(-2.2 * r * r);
    acc += tap(p + vec2(cos(a), sin(a)) * r * R, lod) * w;
    ws += w;
  }
  return acc / ws;
}
float roundBox(vec2 q, vec2 hs, float r) {
  vec2 d = abs(q) - (hs - r);
  return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - r;
}
void main() {
  vec2 hs = uRect.zw * 0.5;
  vec2 fp = gl_FragCoord.xy;
  vec2 q = fp - (uRect.xy + hs);
  float r = min(uRadius, min(hs.x, hs.y));
  float sd = roundBox(q, hs, r);
  float cov = clamp(0.5 - sd, 0.0, 1.0);
  if (cov <= 0.0) discard;
  if (uMode == 0) {
    fragColor = vec4(blurred(fp, uBlur), 1.0) * cov * uAlpha;
    return;
  }
  float t = max(-sd, 0.0);
  if (t > uRing) discard;
  vec2 d2 = abs(q) - (hs - r);
  vec2 sg = vec2(q.x >= 0.0 ? 1.0 : -1.0, q.y >= 0.0 ? 1.0 : -1.0);
  vec2 m = max(d2, 0.0);
  vec2 g = (length(m) > 1e-4) ? normalize(m) * sg : ((d2.x > d2.y) ? vec2(sg.x, 0.0) : vec2(0.0, sg.y));
  // Edge lens: the pixel at depth t shows the backdrop at depth bz * u^p (u = t / bz). That runs from the window edge (0) to the
  // ring's inner end (bz) and never turns back, so the ring shows exactly the strip behind it, squeezed toward the edge, never
  // mirrored and never a strip from elsewhere. thickness only sets how strongly it squeezes (p < 1).
  float bz = max(uRing, 1.0);
  float u = clamp(t / bz, 0.0, 1.0);
  float pw = bz / (bz + uThick), om = 1.0 - u;
  vec2 disp = -g * bz * (pow(u, pw) - u);
  vec3 col = vec3(0.0);
  bool noDisp = abs(uDisp) < 1e-4;
  if (uBlur < 0.5) {
    if (noDisp) {
      col = tap(fp + disp, 0.0);
    } else {
      col.r = tap(fp + disp * (1.0 + uDisp), 0.0).r;
      col.g = tap(fp + disp, 0.0).g;
      col.b = tap(fp + disp * (1.0 - uDisp), 0.0).b;
    }
  } else {
    // One shared golden-angle disk for R, G and B: the trig/rotation/offsets are identical for all three channels.
    // With zero dispersion this is exactly one 16-tap blur instead of three.
    const int TAPS = 16;
    float lod = log2(max(uBlur * 0.443 * uRegion.z, 1.0)) + 0.35;
    float rot = ign(gl_FragCoord.xy) * 6.2831853;
    vec3 acc = vec3(0.0);
    float ws = 0.0;
    for (int i = 0; i < TAPS; ++i) {
      float fi = float(i) + 0.5, r = sqrt(fi / float(TAPS));
      float a = fi * 2.39996323 + rot, w = exp(-2.2 * r * r);
      vec2 o = vec2(cos(a), sin(a)) * r * uBlur;
      vec2 p = fp + disp + o;
      if (noDisp) {
        acc += tap(p, lod) * w;
      } else {
        acc.r += tap(p + disp * uDisp, lod).r * w;
        acc.g += tap(p, lod).g * w;
        acc.b += tap(p - disp * uDisp, lod).b * w;
      }
      ws += w;
    }
    col = acc / ws;
  }
  float l = dot(col, vec3(0.2126, 0.7152, 0.0722));
  float lw = smoothstep(0.30, 0.80, l);
  float adapt = mix(0.78, 1.28, mix(1.0 - lw, lw, uDark));
  vec3 tintC = mix(vec3(1.0), vec3(0.09, 0.09, 0.10), uDark);
  col = mix(col, tintC, clamp(uTint * adapt, 0.0, 1.0));
  col += mix(0.055, 0.020, uDark);
  // GL y is screen y (top-down): g.y < 0 is the top edge
  float aY = pow(abs(g.y), 1.5);
  float wT = smoothstep(-0.3, 0.3, g.y);
  float lineA = 0.025 + aY * mix(0.275, 0.155, wT);
  float poolA = aY * mix(0.10, 0.055, wT);
  float kk = (t - 0.7) / 0.55;
  float fE = (lineA * exp(-(kk*kk)) + poolA * exp(-t / mix(3.0, 4.5, wT))) * uRim;
  col = clamp(col * (1.0 + fE) + vec3(fE * 0.10), 0.0, 1.0);
  float a = cov * 0.55 * om * om * uAlpha;   // fades in from the inside, no plateau: the edge reads as thicker glass, not a band
  fragColor = vec4(col * a, a);
})";

GLuint compile(GLenum type, const char* s) {
  GLuint sh = glCreateShader(type);
  glShaderSource(sh, 1, &s, nullptr);
  glCompileShader(sh);
  GLint ok = 0;
  glGetShaderiv(sh, GL_COMPILE_STATUS, &ok);
  if (!ok) { glDeleteShader(sh); return 0; }
  return sh;
}

bool g_progFailed = false;
bool ensureProg() {
  if (g_prog) return true;
  if (g_progFailed) return false;
  GLuint v = compile(GL_VERTEX_SHADER, VS), f = compile(GL_FRAGMENT_SHADER, FS);
  if (!v || !f) {
    if (v) glDeleteShader(v);
    if (f) glDeleteShader(f);
    g_progFailed = true;
    return false;
  }
  GLuint p = glCreateProgram();
  glAttachShader(p, v); glAttachShader(p, f); glLinkProgram(p);
  glDeleteShader(v); glDeleteShader(f);
  GLint ok = 0;
  glGetProgramiv(p, GL_LINK_STATUS, &ok);
  if (!ok) { glDeleteProgram(p); g_progFailed = true; return false; }
  g_prog = p;
  glGenVertexArrays(1, &g_vao);
  auto loc = [&](const char* n) { return glGetUniformLocation(p, n); };
  U = {loc("src"), loc("uRect"), loc("uFB"), loc("uRegion"), loc("uTexSize"), loc("uRadius"), loc("uRing"),
       loc("uThick"), loc("uDisp"), loc("uTint"), loc("uRim"), loc("uDark"), loc("uAlpha"), loc("uBlur"), loc("uMode")};
  return true;
}

struct SGeo { CBox box; float scale = 1.f; Vector2D fb; bool ok = false; };

SGeo geoOf(PHLWINDOW w, PHLMONITOR mon, const Render::SWindowRenderPresentation& pres, Render::CRenderContext& ctx) {
  SGeo g;
  if (!w || !mon || !ctx.m_data.currentFB) return g;
  Vector2D pos = w->position(Desktop::View::IGeometric::GEOMETRIC_CURRENT) - mon->m_position + pres.workspaceOffset + pres.floatingOffset;
  Vector2D sz  = w->size(Desktop::View::IGeometric::GEOMETRIC_CURRENT);
  g.scale = mon->m_scale;
  g.box   = CBox{pos.x * g.scale, pos.y * g.scale, sz.x * g.scale, sz.y * g.scale};
  g.fb    = ctx.m_data.currentFB->m_size;
  // a window that covers the whole monitor (fullscreen) has no glass edge
  g.ok = g.box.w > 1 && g.box.h > 1 && !(g.box.w >= g.fb.x - 1 && g.box.h >= g.fb.y - 1);
  return g;
}

float blurPx(const SGeo& g) { return cfg.blur->value() * g.scale; }

// Draws the glass quad over the window box into the current framebuffer, clipped to the frame's damage. mode 0 = frost, 1 = ring.
void drawGlass(Render::CRenderContext& ctx, const SGeo& g, const SShared& sh, int mode, float a) {
  CRegion clip(ctx.m_data.damage);
  clip.intersect(g.box.x, g.box.y, g.box.w, g.box.h);
  if (mode == 1) {
    const auto b = termglass::computeSnapBounds(g.box.x, g.box.y, g.box.w, g.box.h, (int)g.fb.x, (int)g.fb.y, sh.ds);
    const auto inner = termglass::ringInteriorRect(b, cfg.ring->value() * g.scale, cfg.radius->value() * g.scale);
    if (!inner.empty()) clip.subtract(CRegion(inner.x0, inner.y0, inner.width(), inner.height()));
  }
  if (clip.empty()) return;
  if (!ensureProg()) return;
  GLint prog = 0, vao = 0, prevTex = 0, actTex = 0, bsf = 0, bdf = 0, bsfa = 0, bdfa = 0;
  glGetIntegerv(GL_CURRENT_PROGRAM, &prog);
  glGetIntegerv(GL_VERTEX_ARRAY_BINDING, &vao);
  glGetIntegerv(GL_ACTIVE_TEXTURE, &actTex);
  glActiveTexture(GL_TEXTURE0);
  glGetIntegerv(GL_TEXTURE_BINDING_2D, &prevTex);
  glGetIntegerv(GL_BLEND_SRC_RGB, &bsf); glGetIntegerv(GL_BLEND_DST_RGB, &bdf);
  glGetIntegerv(GL_BLEND_SRC_ALPHA, &bsfa); glGetIntegerv(GL_BLEND_DST_ALPHA, &bdfa);
  const GLboolean blendOn = glIsEnabled(GL_BLEND);
  glUseProgram(g_prog);
  glBindVertexArray(g_vao);
  glBindTexture(GL_TEXTURE_2D, sh.tex);
  glEnable(GL_BLEND);
  glBlendFuncSeparate(GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
  const float s = g.scale;
  glUniform1i(U.src, 0);
  glUniform1i(U.mode, mode);
  glUniform4f(U.rect, g.box.x, g.box.y, g.box.w, g.box.h);
  glUniform2f(U.fb, g.fb.x, g.fb.y);
  glUniform4f(U.region, (float)sh.ox, (float)sh.oy, 1.f / sh.ds, 0.f);
  glUniform2f(U.texSize, (float)sh.tw * sh.ds, (float)sh.th * sh.ds);
  glUniform1f(U.radius, cfg.radius->value() * s);
  glUniform1f(U.ring, cfg.ring->value() * s);
  glUniform1f(U.thick, cfg.thickness->value() * s);
  glUniform1f(U.disp, cfg.dispersion->value());
  glUniform1f(U.tint, cfg.tint->value());
  glUniform1f(U.rim, cfg.rim->value());
  glUniform1f(U.dark, cfg.dark->value());
  glUniform1f(U.blur, blurPx(g));
  glUniform1f(U.alpha, std::clamp(a, 0.f, 1.f));
  // the scissor has to be set per damage rectangle, otherwise the previous element's scissor applies
  for (auto& r : clip.getRects()) {
    Render::GL::gl()->scissor(ctx, &r);
    glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
  }
  glBindTexture(GL_TEXTURE_2D, prevTex);
  glActiveTexture(actTex);
  glBlendFuncSeparate(bsf, bdf, bsfa, bdfa);
  if (!blendOn) glDisable(GL_BLEND);
  glBindVertexArray(vao);
  glUseProgram(prog);
}

class CSnapElement : public IPassElement {
 public:
  PHLWINDOWREF w; PHLMONITORREF mon; SP<SShared> sh; Render::SWindowRenderPresentation pres; float a = 1.f;
  std::vector<UP<IPassElement>> draw(Render::CRenderContext& ctx) override {
    auto m = mon.lock();
    auto g = geoOf(w.lock(), m, pres, ctx);
    if (!g.ok || !sh) {
      if (sh) { sh->valid = false; sh->initialized = false; }
      return {};
    }
    const int ds = std::clamp((int)cfg.downscale->value(), 1, 4);
    const auto b = termglass::computeSnapBounds(g.box.x, g.box.y, g.box.w, g.box.h, (int)g.fb.x, (int)g.fb.y, ds);
    if (b.empty()) {
      sh->valid = false;
      sh->initialized = false;
      return {};
    }
    CRegion hit(ctx.m_data.damage);
    hit.intersect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0);
    const bool reuse = canReuseSnapshot(*sh, m, b, (int)g.fb.x, (int)g.fb.y, ctx);
    if (hit.empty()) {
      // Nothing inside this window is damaged in this frame: keep persistent snapshot, skip blit/mipmap/frost.
      sh->valid = reuse;
      return {};
    }
    const bool isEphemeral = ctx.m_gl.fakeFrame || ctx.m_renderingSnapshot || ctx.m_renderingCapture;
    const bool fullCapture = !reuse;
    const bool wantBlur = blurPx(g) >= 0.5f;

    GLint prevRead = 0, prevDraw = 0, prevTex = 0, actTex = 0, sc[4];
    glGetIntegerv(GL_READ_FRAMEBUFFER_BINDING, &prevRead);
    glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, &prevDraw);
    glGetIntegerv(GL_ACTIVE_TEXTURE, &actTex);
    glActiveTexture(GL_TEXTURE0);
    glGetIntegerv(GL_TEXTURE_BINDING_2D, &prevTex);
    glGetIntegerv(GL_SCISSOR_BOX, sc);
    const GLboolean scOn = glIsEnabled(GL_SCISSOR_TEST);
    if (!sh->tex) { glGenTextures(1, &sh->tex); glGenFramebuffers(1, &sh->fbo); }
    const bool resized = (b.tw != sh->tw || b.th != sh->th);
    if (resized) {
      glBindTexture(GL_TEXTURE_2D, sh->tex);
      glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, b.tw, b.th, 0, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, wantBlur ? GL_LINEAR_MIPMAP_LINEAR : GL_LINEAR);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
      glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
      glBindFramebuffer(GL_DRAW_FRAMEBUFFER, sh->fbo);
      glFramebufferTexture2D(GL_DRAW_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, sh->tex, 0);
      sh->tw = b.tw; sh->th = b.th;
      sh->hasMips = false;
      sh->mipFilter = wantBlur;
    }
    glBindFramebuffer(GL_READ_FRAMEBUFFER, prevDraw);   // read = the render target, draw = the snapshot
    glBindFramebuffer(GL_DRAW_FRAMEBUFFER, sh->fbo);
    glDisable(GL_SCISSOR_TEST);
    // Hyprland's framebuffer is top-down: GL y == screen y
    bool blitted = false;
    const GLenum filter = ds > 1 ? GL_LINEAR : GL_NEAREST;
    if (fullCapture || resized) {
      glBlitFramebuffer(b.x0, b.y0, b.srcX1(), b.srcY1(), 0, 0, b.tw, b.th, GL_COLOR_BUFFER_BIT, filter);
      blitted = true;
    } else {
      for (const auto& r : hit.getRects()) {
        const auto op = termglass::damageRectToBlit({r.x1, r.y1, r.x2, r.y2}, b);
        if (op.empty()) continue;
        glBlitFramebuffer(op.sx0, op.sy0, op.sx1, op.sy1, op.dx0, op.dy0, op.dx1, op.dy1, GL_COLOR_BUFFER_BIT, filter);
        blitted = true;
      }
    }
    glBindFramebuffer(GL_READ_FRAMEBUFFER, prevRead);
    glBindFramebuffer(GL_DRAW_FRAMEBUFFER, prevDraw);
    if (scOn) glEnable(GL_SCISSOR_TEST);
    glScissor(sc[0], sc[1], sc[2], sc[3]);
    if (blitted) sh->hasMips = false;
    if (sh->mipFilter != wantBlur || (wantBlur && !sh->hasMips)) {
      glBindTexture(GL_TEXTURE_2D, sh->tex);
      if (sh->mipFilter != wantBlur) {
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, wantBlur ? GL_LINEAR_MIPMAP_LINEAR : GL_LINEAR);
        sh->mipFilter = wantBlur;
      }
      if (wantBlur && !sh->hasMips) {
        glGenerateMipmap(GL_TEXTURE_2D);   // the blur reads coarse levels instead of many taps
        sh->hasMips = true;
      }
      glBindTexture(GL_TEXTURE_2D, prevTex);
    } else if (resized) {
      glBindTexture(GL_TEXTURE_2D, prevTex);
    }
    glActiveTexture(actTex);
    sh->ox = b.x0; sh->oy = b.y0; sh->x1 = b.x1; sh->y1 = b.y1;
    sh->fbW = (int)g.fb.x; sh->fbH = (int)g.fb.y; sh->ds = ds;
    sh->mon = m;
    sh->valid = true;
    sh->initialized = !isEphemeral;
    if (a > 0.f && wantBlur) drawGlass(ctx, g, *sh, 0, a);   // frost under the translucent window
    return {};
  }
  bool needsLiveBlur(Render::CRenderContext&) override { return false; }
  bool needsPrecomputeBlur(Render::CRenderContext&) override { return false; }
  const char* passName() override { return "CTermGlassSnap"; }
  ePassElementType type() override { return EK_CUSTOM; }
  std::optional<CBox> boundingBox(Render::CRenderContext&) override { return std::nullopt; }
  bool disableSimplification(Render::CRenderContext&) override { return true; }
};

class CRingElement : public IPassElement {
 public:
  PHLWINDOWREF w; PHLMONITORREF mon; SP<SShared> sh; Render::SWindowRenderPresentation pres; float a = 1.f;
  std::vector<UP<IPassElement>> draw(Render::CRenderContext& ctx) override {
    auto g = geoOf(w.lock(), mon.lock(), pres, ctx);
    if (!g.ok || !sh || !sh->valid || a <= 0.f) return {};
    drawGlass(ctx, g, *sh, 1, a);
    return {};
  }
  bool needsLiveBlur(Render::CRenderContext&) override { return false; }
  bool needsPrecomputeBlur(Render::CRenderContext&) override { return false; }
  const char* passName() override { return "CTermGlassRing"; }
  ePassElementType type() override { return EK_CUSTOM; }
  std::optional<CBox> boundingBox(Render::CRenderContext&) override { return std::nullopt; }
  bool disableSimplification(Render::CRenderContext&) override { return true; }
};

termglass::CClassMatcher g_matcher;

void refreshRegex() {
  g_matcher.setPattern(cfg.classes->value());
}
bool matches(PHLWINDOW w, SShared* sh = nullptr) {
  refreshRegex();
  return w && g_matcher.matches(w.get(), w->metadata().appID(), sh ? &sh->matchCache : nullptr);
}

class CGlassDeco : public IHyprWindowDecoration {
 public:
  CGlassDeco(PHLWINDOW w, SP<SShared> sh, bool over) : IHyprWindowDecoration(w), m_win(w), m_sh(sh), m_over(over) {}
  SDecorationPositioningInfo getPositioningInfo() override {
    SDecorationPositioningInfo i; i.policy = DECORATION_POSITION_ABSOLUTE; i.edges = 0; i.priority = 1; i.reserved = false; return i;
  }
  void onPositioningReply(const SDecorationPositioningReply&) override {}
  void draw(Render::CRenderContext& ctx, PHLMONITOR mon, float const& a, const Render::SWindowRenderPresentation& pres) override {
    auto win = m_win.lock();
    if (!win || !matches(win, m_sh.get())) return;
    if (!m_over) {
      auto g = geoOf(win, mon, pres, ctx);
      if (!g.ok) {
        if (m_sh) { m_sh->valid = false; m_sh->initialized = false; }
        return;
      }
      const int ds = std::clamp((int)cfg.downscale->value(), 1, 4);
      const auto b = termglass::computeSnapBounds(g.box.x, g.box.y, g.box.w, g.box.h, (int)g.fb.x, (int)g.fb.y, ds);
      if (b.empty()) {
        if (m_sh) { m_sh->valid = false; m_sh->initialized = false; }
        return;
      }
      CRegion hit(ctx.m_data.damage);
      hit.intersect(g.box.x, g.box.y, g.box.w, g.box.h);
      const bool reuse = m_sh && canReuseSnapshot(*m_sh, mon, b, (int)g.fb.x, (int)g.fb.y, ctx);
      if (!reuse) {
        if (!hit.empty() || !m_sh || !m_sh->initialized) {
          ctx.m_data.damage.add(g.box);
          ctx.m_data.finalDamage.add(g.box);
        }
      } else if (!hit.empty()) {
        // PERF-105: keep the persistent backdrop snapshot and expand only the damaged cells
        // by the blur + mip + ring padding, aligned to the snapshot downscale grid.
        CRegion expanded;
        const float bPx = blurPx(g);
        const float rPx = cfg.ring->value() * g.scale;
        const float disp = cfg.dispersion->value();
        for (const auto& r : hit.getRects()) {
          const auto er = termglass::expandAndAlignDamageRect({r.x1, r.y1, r.x2, r.y2}, b, bPx, rPx, disp);
          if (!er.empty()) expanded.add(er.x0, er.y0, er.width(), er.height());
        }
        if (!expanded.empty()) {
          ctx.m_data.damage.add(expanded);
          ctx.m_data.finalDamage.add(expanded);
        }
      }
    }
    auto& pass = ctx.m_currentPass ? *ctx.m_currentPass : ctx.m_pass;
    if (m_over) {
      auto e = makeUnique<CRingElement>(); e->w = m_win; e->mon = mon; e->sh = m_sh; e->pres = pres; e->a = a; pass.add(std::move(e));
    } else {
      auto e = makeUnique<CSnapElement>(); e->w = m_win; e->mon = mon; e->sh = m_sh; e->pres = pres; e->a = a; pass.add(std::move(e));
    }
  }
  eDecorationType getDecorationType() override { return DECORATION_CUSTOM; }
  void updateWindow(PHLWINDOW) override {}
  void damageEntire() override {
    if (m_sh) m_sh->initialized = false;
    if (auto w = m_win.lock()) Monitor::Damage::window(w, true);
  }
  eDecorationLayer getDecorationLayer() override { return m_over ? DECORATION_LAYER_OVER : DECORATION_LAYER_UNDER; }
  uint64_t getDecorationFlags() override { return DECORATION_NON_SOLID; }
  std::string getDisplayName() override { return m_over ? "TermGlassRing" : "TermGlassSnap"; }
 private:
  PHLWINDOWREF m_win; SP<SShared> m_sh; bool m_over;
};

// Registering a Lua function creates the hl.plugin.termglass table, which macshell.lua tests to see that the plugin is loaded.
int luaVersion(lua_State* L) { lua_pushinteger(L, 1); return 1; }

CHyprSignalListener g_lOpen, g_lClass, g_lClose, g_lDestroy, g_lReload, g_lStage;

void cleanupGL() {
  if (Render::GL::gl()) {
    Render::GL::gl()->makeEGLCurrent();
    reapGL();
    if (g_vao) { glDeleteVertexArrays(1, &g_vao); g_vao = 0; }
    if (g_prog) { glDeleteProgram(g_prog); g_prog = 0; }
  } else {
    g_deadTex.clear();
    g_deadFbo.clear();
    g_vao = 0;
    g_prog = 0;
  }
  g_progFailed = false;
}

void collectDecos(PHLWINDOW w, std::vector<IHyprWindowDecoration*>& out) {
  for (auto& d : w->presentation().decorations()) {
    const auto name = d->getDisplayName();
    if (name == "TermGlassSnap" || name == "TermGlassRing") out.push_back(d.get());
  }
}

void removeDecos(const std::vector<IHyprWindowDecoration*>& decos) {
  for (auto* d : decos) HyprlandAPI::removeWindowDecoration(PHANDLE, d);
}

// Gives a matching window its decorations and takes them (and the snapshot texture they own) from any other.
void attach(PHLWINDOW w) {
  if (!w) return;
  if (!matches(w)) {
    std::vector<IHyprWindowDecoration*> decos;
    collectDecos(w, decos);
    removeDecos(decos);
    return;
  }
  for (auto& d : w->presentation().decorations())
    if (d->getDisplayName() == "TermGlassRing") return;
  auto sh = makeShared<SShared>();
  HyprlandAPI::addWindowDecoration(PHANDLE, w, makeShared<CGlassDeco>(w, sh, false));
  HyprlandAPI::addWindowDecoration(PHANDLE, w, makeShared<CGlassDeco>(w, sh, true));
}

void attachAll() {
  for (auto& w : Desktop::windowState()->windows())
    if (w->mapped()) attach(w);
}

// Config reload can remove windows from plugin:termglass:classes. Their shared snapshot texture/FBO is owned by the
// decorations, so detach those decorations; freeing them releases the VRAM instead of leaking it for the session.
void reconcileAll() {
  if (!Desktop::windowState()) return;
  refreshRegex();
  std::vector<IHyprWindowDecoration*> toRemove;
  for (auto& w : Desktop::windowState()->windows()) {
    if (!matches(w)) collectDecos(w, toRemove);
  }
  removeDecos(toRemove);
}

} // namespace

// A plugin built for another Hyprland build can crash the whole session, so refuse to load at all:
// the loader treats a differing API version string as a clean load failure.
APICALL EXPORT std::string PLUGIN_API_VERSION() {
  if (std::string(__hyprland_api_get_hash()) != std::string(__hyprland_api_get_client_hash())) return "termglass: built for another Hyprland build";
  return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
  PHANDLE = handle;
  if (std::string(__hyprland_api_get_hash()) != std::string(__hyprland_api_get_client_hash())) {
    HyprlandAPI::addNotification(handle, "[termglass] Hyprland build changed, rebuild the plugin (macshell-glass-plugin build)", CHyprColor{1.F, 0.2F, 0.2F, 1.F}, 6000);
    throw std::runtime_error("termglass: runtime ABI does not match build ABI");
  }
  using namespace Config::Values;
  auto f = [&](const char* n, const char* d, float def, float lo, float hi) {
    auto v = makeShared<CFloatValue>(n, d, def, SFloatValueOptions{.min = lo, .max = hi});
    HyprlandAPI::addConfigValueV2(handle, v);
    return v;
  };
  cfg.classes = makeShared<CStringValue>("plugin:termglass:classes", "window classes (regex) that get the glass edge", "^(kitty|dev\\.noctalia\\.luciole)$");
  HyprlandAPI::addConfigValueV2(handle, cfg.classes);
  cfg.radius     = f("plugin:termglass:radius", "corner radius in logical px (match the window rounding)", 18.F, 0.F, 100.F);
  cfg.ring       = f("plugin:termglass:ring", "width of the refracting edge in logical px", 12.F, 2.F, 80.F);
  cfg.thickness  = f("plugin:termglass:thickness", "how strongly the edge lens squeezes the backdrop toward the edge, logical px", 14.F, 0.F, 200.F);
  cfg.dispersion = f("plugin:termglass:dispersion", "colour dispersion at the edge", 0.025F, 0.F, 0.2F);
  cfg.tint       = f("plugin:termglass:tint", "edge tint amount", 0.4F, 0.F, 1.F);
  cfg.rim        = f("plugin:termglass:rim", "brightness of the light edge", 0.35F, 0.F, 2.F);
  cfg.dark       = f("plugin:termglass:dark", "0 = light glass, 1 = dark acrylic tint", 1.F, 0.F, 1.F);
  cfg.blur       = f("plugin:termglass:blur", "frost blur radius over the whole window in logical px (0 = none, sharp edge lens)", 40.F, 0.F, 200.F);
  cfg.downscale  = makeShared<CIntValue>("plugin:termglass:downscale", "snapshot downscale factor (1 = full resolution, 2 = a quarter of the VRAM)", 2, SIntValueOptions{.min = 1, .max = 4});
  HyprlandAPI::addConfigValueV2(handle, cfg.downscale);

  if (!HyprlandAPI::addLuaFunction(handle, "termglass", "version", luaVersion)) throw std::runtime_error("termglass: failed to register the Lua namespace");

  g_lOpen    = Event::bus()->m_events.window.openLate.listen([](PHLWINDOW w) { attach(w); });
  g_lClass   = Event::bus()->m_events.window.class_.listen([](PHLWINDOW w) {
    if (w) g_matcher.invalidate(w.get());
    attach(w);
  });
  g_lClose   = Event::bus()->m_events.window.close.listen([](PHLWINDOW w) {
    if (w) g_matcher.invalidate(w.get());
  });
  g_lDestroy = Event::bus()->m_events.window.destroy.listen([](PHLWINDOWREF w) {
    if (auto p = w.lock()) g_matcher.invalidate(p.get());
  });
  g_lReload  = Event::bus()->m_events.config.reloaded.listen([]() {
    refreshRegex();
    reconcileAll();
    attachAll();
  });
  // not in the glass draw: after the last glass window closed there is none, and its texture would stay in VRAM
  g_lStage   = Event::bus()->m_events.render.stage.listen([](const Event::SRenderStageEvent& e) {
    if (e.stage == RENDER_LAST_MOMENT) reapGL();
  });
  HyprlandAPI::reloadConfig();   // the values above exist now: apply the user's hl.config settings
  refreshRegex();
  reconcileAll();
  attachAll();
  return {"termglass", "MacShell terminal liquid glass edge without blur", "MacShell", "1.0"};
}

APICALL EXPORT void PLUGIN_EXIT() {
  g_lOpen.reset();
  g_lClass.reset();
  g_lClose.reset();
  g_lDestroy.reset();
  g_lReload.reset();
  g_lStage.reset();
  g_matcher.clear();
  if (Desktop::windowState()) {
    std::vector<IHyprWindowDecoration*> toRemove;
    for (auto& w : Desktop::windowState()->windows()) collectDecos(w, toRemove);
    removeDecos(toRemove);
  }
  cleanupGL();
}
