#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <regex>
#include <string>
#include <unordered_map>

namespace termglass {

struct RectI {
  int x0 = 0, y0 = 0, x1 = 0, y1 = 0;
  int width() const { return std::max(0, x1 - x0); }
  int height() const { return std::max(0, y1 - y0); }
  bool empty() const { return x1 <= x0 || y1 <= y0; }
  int64_t area() const { return empty() ? 0 : (int64_t)width() * (int64_t)height(); }
};

struct SnapBounds {
  int x0 = 0, y0 = 0, x1 = 0, y1 = 0;
  int tw = 0, th = 0, ds = 1;
  // Source extent matching exactly tw * ds (when the window is at least ds px wide/tall)
  // so partial blits and full blits sample identical ds x ds framebuffer blocks.
  int srcX1() const { return (x1 - x0 >= ds) ? (x0 + tw * ds) : x1; }
  int srcY1() const { return (y1 - y0 >= ds) ? (y0 + th * ds) : y1; }
  bool empty() const { return tw <= 0 || th <= 0 || x1 <= x0 || y1 <= y0; }
};

inline SnapBounds computeSnapBounds(double bx, double by, double bw, double bh, int fbW, int fbH, int ds) {
  ds = std::clamp(ds, 1, 4);
  int x0 = std::max(0, (int)std::floor(bx));
  int y0 = std::max(0, (int)std::floor(by));
  int x1 = std::min(fbW, (int)std::ceil(bx + bw));
  int y1 = std::min(fbH, (int)std::ceil(by + bh));
  if (x1 <= x0 || y1 <= y0) return {0, 0, 0, 0, 0, 0, ds};
  int tw = std::max(1, (x1 - x0) / ds);
  int th = std::max(1, (y1 - y0) / ds);
  return {x0, y0, x1, y1, tw, th, ds};
}

// Conservative radius (framebuffer px) around a changed backdrop pixel that the 16-tap
// mipmapped frost blur can sample from. Matches FS blurred():
//   lod = log2(max(R * 0.443 / ds, 1.0)) + 0.35
// The mip-level term accounts for the bilinear 2x2 tap footprint (~1.5 texels) on level L.
inline int blurPadPx(float blurPx, int ds) {
  ds = std::clamp(ds, 1, 4);
  if (!std::isfinite(blurPx) || blurPx < 0.5f) return ds;
  double lod = std::log2(std::max((double)blurPx * 0.443 / (double)ds, 1.0)) + 0.35;
  int mipLevel = std::isfinite(lod)
      ? std::clamp((int)std::ceil(lod), 0, 10)
      : 10;
  double mipFootprint = std::ceil(1.5 * (double)((1 << mipLevel) * ds));
  double base = std::ceil((double)blurPx);
  double total = base + mipFootprint;
  if (total >= (double)std::numeric_limits<int>::max()) return std::numeric_limits<int>::max();
  return (int)total;
}

// Conservative extra radius (framebuffer px) for the refracting rim ring + chromatic dispersion.
inline int ringPadPx(float ringPx, float disp) {
  if (!std::isfinite(ringPx) || ringPx <= 0.f) return 0;
  double spread = 0.0;
  if (std::isfinite(disp)) spread = std::max(0.0, (double)disp);
  else if (disp > 0.f) spread = (double)std::numeric_limits<int>::max();
  double total = std::ceil((double)ringPx * (1.0 + spread)) + 2.0;
  if (!std::isfinite(total) || total >= (double)std::numeric_limits<int>::max())
    return std::numeric_limits<int>::max();
  return (int)total;
}

// Guaranteed-discarded interior rectangle of the rim ring pass (mode 1):
// every pixel strictly inside this box has -sd > max(ringPx, radiusPx) + 2 > uRing.
inline RectI ringInteriorRect(const SnapBounds& b, float ringPx, float radiusPx) {
  if (b.empty()) return {};
  const float vals[2] = {ringPx, radiusPx};
  double m = 0.0;
  for (float px : vals) {
    if (std::isnan(px) || px <= 0.f) continue;
    if (!std::isfinite(px)) return {};
    m = std::max(m, (double)px);
  }
  double insetD = std::ceil(m) + 2.0;
  if (insetD >= (double)std::numeric_limits<int>::max()) return {};
  int inset = (int)insetD;
  int64_t x0 = (int64_t)b.x0 + inset, y0 = (int64_t)b.y0 + inset;
  int64_t x1 = (int64_t)b.x1 - inset, y1 = (int64_t)b.y1 - inset;
  if (x1 <= x0 || y1 <= y0) return {};
  return {(int)x0, (int)y0, (int)x1, (int)y1};
}

// Expands a damaged rect inside the window by the exact blur (+ ring if near the edge) padding,
// clamped to the window bounds and aligned outward to the snapshot downscale grid.
inline RectI expandAndAlignDamageRect(RectI hit, const SnapBounds& b, float blurPx, float ringPx, float disp) {
  if (hit.empty() || b.empty() || b.ds <= 0) return {};
  int hx0 = std::max(b.x0, hit.x0);
  int hy0 = std::max(b.y0, hit.y0);
  int hx1 = std::min(b.x1, hit.x1);
  int hy1 = std::min(b.y1, hit.y1);
  if (hx1 <= hx0 || hy1 <= hy0) return {};

  int64_t bPad = blurPadPx(blurPx, b.ds);
  int64_t rPad = ringPadPx(ringPx, disp);
  int64_t edgeMargin = bPad + rPad;
  const bool nearEdge = (hx0 - (int64_t)b.x0 < edgeMargin) || ((int64_t)b.x1 - hx1 < edgeMargin) ||
                        (hy0 - (int64_t)b.y0 < edgeMargin) || ((int64_t)b.y1 - hy1 < edgeMargin);
  int64_t pad = nearEdge ? edgeMargin : bPad;

  int64_t ex0 = std::max<int64_t>(b.x0, hx0 - pad);
  int64_t ey0 = std::max<int64_t>(b.y0, hy0 - pad);
  int64_t ex1 = std::min<int64_t>(b.x1, hx1 + pad);
  int64_t ey1 = std::min<int64_t>(b.y1, hy1 + pad);

  int64_t grid = b.ds;
  int64_t ax0 = b.x0 + ((ex0 - b.x0) / grid) * grid;
  int64_t ay0 = b.y0 + ((ey0 - b.y0) / grid) * grid;
  int64_t ax1 = std::min<int64_t>(b.x1, b.x0 + ((ex1 - b.x0 + grid - 1) / grid) * grid);
  int64_t ay1 = std::min<int64_t>(b.y1, b.y0 + ((ey1 - b.y0 + grid - 1) / grid) * grid);
  if (ax1 >= b.srcX1()) ax1 = b.x1;
  if (ay1 >= b.srcY1()) ay1 = b.y1;
  return {(int)ax0, (int)ay0, (int)ax1, (int)ay1};
}

struct BlitOp {
  int sx0 = 0, sy0 = 0, sx1 = 0, sy1 = 0;
  int dx0 = 0, dy0 = 0, dx1 = 0, dy1 = 0;
  bool empty() const { return dx1 <= dx0 || dy1 <= dy0 || sx1 <= sx0 || sy1 <= sy0; }
};

// Maps a damaged framebuffer rectangle to exact source/dest rects for glBlitFramebuffer.
// Snaps inward to the downscale grid so partial blits never read pixels outside the frame's damage.
inline BlitOp damageRectToBlit(RectI dmg, const SnapBounds& b) {
  if (b.empty() || dmg.empty() || b.ds <= 0) return {};
  if (b.x1 - b.x0 < b.ds || b.y1 - b.y0 < b.ds) {
    int cx0 = std::max(b.x0, dmg.x0), cy0 = std::max(b.y0, dmg.y0);
    int cx1 = std::min(b.x1, dmg.x1), cy1 = std::min(b.y1, dmg.y1);
    if (cx1 <= cx0 || cy1 <= cy0) return {};
    return {b.x0, b.y0, b.x1, b.y1, 0, 0, b.tw, b.th};
  }
  int cx0 = std::max(b.x0, dmg.x0);
  int cy0 = std::max(b.y0, dmg.y0);
  int cx1 = std::min(b.srcX1(), dmg.x1);
  int cy1 = std::min(b.srcY1(), dmg.y1);
  if (cx1 <= cx0 || cy1 <= cy0) return {};

  int tx0 = (cx0 - b.x0 + b.ds - 1) / b.ds;
  int ty0 = (cy0 - b.y0 + b.ds - 1) / b.ds;
  int tx1 = (cx1 - b.x0) / b.ds;
  int ty1 = (cy1 - b.y0) / b.ds;
  tx0 = std::clamp(tx0, 0, b.tw);
  ty0 = std::clamp(ty0, 0, b.th);
  tx1 = std::clamp(tx1, 0, b.tw);
  ty1 = std::clamp(ty1, 0, b.th);
  if (tx1 <= tx0 || ty1 <= ty0) return {};
  return {b.x0 + tx0 * b.ds, b.y0 + ty0 * b.ds, b.x0 + tx1 * b.ds, b.y0 + ty1 * b.ds,
          tx0, ty0, tx1, ty1};
}

// Per-window cached class-regex matcher (PERF-123): avoids running std::regex_search on every draw call.
struct SMatchEntry {
  uint64_t    gen = 0;
  std::string appID;
  bool        matched = false;
};

class CClassMatcher {
 public:
  uint64_t regexSearchCount() const { return m_searchCount; }
  uint64_t regexCompileCount() const { return m_compileCount; }
  uint64_t generation() const { return m_gen; }
  size_t   cacheSize() const { return m_cache.size(); }

  void setPattern(const std::string& pattern) {
    // Cache both valid and invalid patterns: an invalid config regex must not be
    // recompiled (or throw/log) on every draw call.
    if (pattern == m_lastPattern) return;
    m_lastPattern = pattern;
    m_cache.clear();
    ++m_gen;
    ++m_compileCount;
    try {
      m_re = std::regex(pattern);
      m_reOk = !pattern.empty();
    } catch (...) {
      m_reOk = false;
      std::fprintf(stderr, "termglass: invalid class regex ignored: %s\n", pattern.c_str());
    }
  }

  bool matches(const void* winKey, const std::string& appID, SMatchEntry* inlineCache = nullptr) {
    if (!winKey || !m_reOk) return false;
    if (inlineCache && inlineCache->gen == m_gen && inlineCache->appID == appID)
      return inlineCache->matched;
    auto it = m_cache.find(winKey);
    if (it != m_cache.end() && it->second.gen == m_gen && it->second.appID == appID) {
      if (inlineCache) *inlineCache = it->second;
      return it->second.matched;
    }
    ++m_searchCount;
    bool ok = std::regex_search(appID, m_re);
    SMatchEntry entry{m_gen, appID, ok};
    m_cache[winKey] = entry;
    if (inlineCache) *inlineCache = entry;
    return ok;
  }

  void invalidate(const void* winKey) { m_cache.erase(winKey); }
  void clear() { m_cache.clear(); }

 private:
  std::string                                  m_lastPattern;
  std::regex                                   m_re;
  bool                                         m_reOk = false;
  uint64_t                                     m_gen = 1;
  uint64_t                                     m_compileCount = 0;
  uint64_t                                     m_searchCount = 0;
  std::unordered_map<const void*, SMatchEntry> m_cache;
};

} // namespace termglass
