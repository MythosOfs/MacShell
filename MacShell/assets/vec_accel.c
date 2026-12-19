/*
 * AI5-PERF-001 / AI5-BUG-006: CPU-only C99 vector engine for semantic-search.
 *
 * Built by scripts/build-vec-accel.sh into libvec_accel.so (with libvec_dot.so symlink) and loaded
 * via stdlib ctypes so it runs under `python3 -S -I -B` with zero external dependencies.
 * Compiled without -ffast-math (-fno-math-errno -fno-trapping-math) so IEEE-754 isfinite() checks
 * stay strictly conformant.
 */

#include <float.h>
#include <limits.h>
#include <math.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __AVX2__
#include <immintrin.h>
#endif

#define VEC_ACCEL_ABI_VERSION 2u

uint32_t vec_accel_abi_version(void) {
    return VEC_ACCEL_ABI_VERSION;
}

static int size_mul_ok(size_t a, size_t b, size_t elem_size) {
    if (a == 0 || b == 0) {
        return 0;
    }
    if (a > SIZE_MAX / b) {
        return 0;
    }
    if (elem_size > 1 && (a * b) > SIZE_MAX / elem_size) {
        return 0;
    }
    return 1;
}

#ifdef __AVX2__
static inline float hsum256_ps(__m256 v) {
    __m128 lo = _mm256_castps256_ps128(v);
    __m128 hi = _mm256_extractf128_ps(v, 1);
    __m128 s = _mm_add_ps(lo, hi);
    __m128 shuf = _mm_movehdup_ps(s);
    __m128 sums = _mm_add_ps(s, shuf);
    shuf = _mm_movehl_ps(shuf, sums);
    sums = _mm_add_ss(sums, shuf);
    return _mm_cvtss_f32(sums);
}

static inline int32_t hsum256_epi32(__m256i v) {
    __m128i lo = _mm256_castsi256_si128(v);
    __m128i hi = _mm256_extracti128_si256(v, 1);
    __m128i s = _mm_add_epi32(lo, hi);
    __m128i hi64 = _mm_unpackhi_epi64(s, s);
    __m128i sum64 = _mm_add_epi32(s, hi64);
    __m128i hi32 = _mm_shuffle_epi32(sum64, _MM_SHUFFLE(2, 3, 0, 1));
    return _mm_cvtsi128_si32(_mm_add_epi32(sum64, hi32));
}

static inline int32_t dot_i8_row_avx2_no_min128(const int8_t *row, const int8_t *q, size_t dim) {
    const __m256i ones = _mm256_set1_epi16(1);
    __m256i acc0 = _mm256_setzero_si256();
    __m256i acc1 = _mm256_setzero_si256();
    size_t j = 0;

    for (; j + 64 <= dim; j += 64) {
        __m256i r0 = _mm256_loadu_si256((const __m256i *)(row + j));
        __m256i q0 = _mm256_loadu_si256((const __m256i *)(q + j));
        __m256i a0 = _mm256_abs_epi8(r0);
        __m256i s0 = _mm256_sign_epi8(q0, r0);
        __m256i p0 = _mm256_maddubs_epi16(a0, s0);
        acc0 = _mm256_add_epi32(acc0, _mm256_madd_epi16(p0, ones));

        __m256i r1 = _mm256_loadu_si256((const __m256i *)(row + j + 32));
        __m256i q1 = _mm256_loadu_si256((const __m256i *)(q + j + 32));
        __m256i a1 = _mm256_abs_epi8(r1);
        __m256i s1 = _mm256_sign_epi8(q1, r1);
        __m256i p1 = _mm256_maddubs_epi16(a1, s1);
        acc1 = _mm256_add_epi32(acc1, _mm256_madd_epi16(p1, ones));
    }
    for (; j + 32 <= dim; j += 32) {
        __m256i r0 = _mm256_loadu_si256((const __m256i *)(row + j));
        __m256i q0 = _mm256_loadu_si256((const __m256i *)(q + j));
        __m256i a0 = _mm256_abs_epi8(r0);
        __m256i s0 = _mm256_sign_epi8(q0, r0);
        __m256i p0 = _mm256_maddubs_epi16(a0, s0);
        acc0 = _mm256_add_epi32(acc0, _mm256_madd_epi16(p0, ones));
    }
    int32_t total = hsum256_epi32(_mm256_add_epi32(acc0, acc1));
    for (; j < dim; ++j) {
        total += (int32_t)row[j] * (int32_t)q[j];
    }
    return total;
}
#endif

static inline int32_t dot_i8_row_scalar(const int8_t *row, const int8_t *q, size_t dim) {
    int32_t s0 = 0, s1 = 0, s2 = 0, s3 = 0;
    size_t j = 0;
    for (; j + 4 <= dim; j += 4) {
        s0 += (int32_t)row[j] * (int32_t)q[j];
        s1 += (int32_t)row[j + 1] * (int32_t)q[j + 1];
        s2 += (int32_t)row[j + 2] * (int32_t)q[j + 2];
        s3 += (int32_t)row[j + 3] * (int32_t)q[j + 3];
    }
    for (; j < dim; ++j) {
        s0 += (int32_t)row[j] * (int32_t)q[j];
    }
    return (s0 + s1) + (s2 + s3);
}

#ifdef __AVX2__
static int query_has_min128(const int8_t *q, size_t dim) {
    for (size_t j = 0; j < dim; ++j) {
        if (q[j] == INT8_MIN) {
            return 1;
        }
    }
    return 0;
}
#endif

void dot_f32_batch(const float *mat, const float *q, int n, int dim, float *out) {
    if (!mat || !q || !out || n <= 0 || dim <= 0) {
        return;
    }
    size_t sn = (size_t)n;
    size_t sdim = (size_t)dim;
    if (!size_mul_ok(sn, sdim, sizeof(float))) {
        return;
    }
    for (size_t j = 0; j < sdim; ++j) {
        if (!isfinite(q[j])) {
            for (size_t i = 0; i < sn; ++i) {
                out[i] = -2.0f;
            }
            return;
        }
    }
    for (size_t i = 0; i < sn; ++i) {
        const float *row = mat + i * sdim;
        float acc = 0.0f;
#ifdef __AVX2__
        __m256 a0 = _mm256_setzero_ps();
        __m256 a1 = _mm256_setzero_ps();
        __m256 a2 = _mm256_setzero_ps();
        __m256 a3 = _mm256_setzero_ps();
        size_t j = 0;
        for (; j + 32 <= sdim; j += 32) {
            __m256 r0 = _mm256_loadu_ps(row + j);
            __m256 q0 = _mm256_loadu_ps(q + j);
            __m256 r1 = _mm256_loadu_ps(row + j + 8);
            __m256 q1 = _mm256_loadu_ps(q + j + 8);
            __m256 r2 = _mm256_loadu_ps(row + j + 16);
            __m256 q2 = _mm256_loadu_ps(q + j + 16);
            __m256 r3 = _mm256_loadu_ps(row + j + 24);
            __m256 q3 = _mm256_loadu_ps(q + j + 24);
#ifdef __FMA__
            a0 = _mm256_fmadd_ps(r0, q0, a0);
            a1 = _mm256_fmadd_ps(r1, q1, a1);
            a2 = _mm256_fmadd_ps(r2, q2, a2);
            a3 = _mm256_fmadd_ps(r3, q3, a3);
#else
            a0 = _mm256_add_ps(a0, _mm256_mul_ps(r0, q0));
            a1 = _mm256_add_ps(a1, _mm256_mul_ps(r1, q1));
            a2 = _mm256_add_ps(a2, _mm256_mul_ps(r2, q2));
            a3 = _mm256_add_ps(a3, _mm256_mul_ps(r3, q3));
#endif
        }
        for (; j + 8 <= sdim; j += 8) {
            __m256 r0 = _mm256_loadu_ps(row + j);
            __m256 q0 = _mm256_loadu_ps(q + j);
#ifdef __FMA__
            a0 = _mm256_fmadd_ps(r0, q0, a0);
#else
            a0 = _mm256_add_ps(a0, _mm256_mul_ps(r0, q0));
#endif
        }
        acc = hsum256_ps(_mm256_add_ps(_mm256_add_ps(a0, a1), _mm256_add_ps(a2, a3)));
        for (; j < sdim; ++j) {
            acc += row[j] * q[j];
        }
#else
        float s0 = 0.0f, s1 = 0.0f, s2 = 0.0f, s3 = 0.0f;
        size_t j = 0;
        for (; j + 4 <= sdim; j += 4) {
            s0 += row[j] * q[j];
            s1 += row[j + 1] * q[j + 1];
            s2 += row[j + 2] * q[j + 2];
            s3 += row[j + 3] * q[j + 3];
        }
        for (; j < sdim; ++j) {
            s0 += row[j] * q[j];
        }
        acc = (s0 + s1) + (s2 + s3);
#endif
        out[i] = isfinite(acc) ? acc : -2.0f;
    }
}

void dot_i8_batch(const int8_t *mat, const int8_t *q, int n, int dim, int32_t *out) {
    if (!mat || !q || !out || n <= 0 || dim <= 0) {
        return;
    }
    size_t sn = (size_t)n;
    size_t sdim = (size_t)dim;
    if (!size_mul_ok(sn, sdim, sizeof(int8_t))) {
        return;
    }
#ifdef __AVX2__
    if (!query_has_min128(q, sdim)) {
        for (size_t i = 0; i < sn; ++i) {
            out[i] = dot_i8_row_avx2_no_min128(mat + i * sdim, q, sdim);
        }
        return;
    }
#endif
    for (size_t i = 0; i < sn; ++i) {
        out[i] = dot_i8_row_scalar(mat + i * sdim, q, sdim);
    }
}

/* Min-heap order: root holds the worst entry currently kept (lowest score, or larger index on ties). */
static inline int entry_worse(float s_a, int32_t i_a, float s_b, int32_t i_b) {
    return (s_a < s_b) || (s_a == s_b && i_a > i_b);
}

static inline void heap_sift_up(float *scores, int32_t *indices, size_t pos) {
    float s = scores[pos];
    int32_t idx = indices[pos];
    while (pos > 0) {
        size_t parent = (pos - 1) >> 1;
        if (!entry_worse(s, idx, scores[parent], indices[parent])) {
            break;
        }
        scores[pos] = scores[parent];
        indices[pos] = indices[parent];
        pos = parent;
    }
    scores[pos] = s;
    indices[pos] = idx;
}

static inline void heap_sift_down(float *scores, int32_t *indices, size_t size, size_t pos) {
    float s = scores[pos];
    int32_t idx = indices[pos];
    for (;;) {
        size_t left = (pos << 1) + 1;
        if (left >= size) {
            break;
        }
        size_t worst = left;
        size_t right = left + 1;
        if (right < size && entry_worse(scores[right], indices[right], scores[left], indices[left])) {
            worst = right;
        }
        if (!entry_worse(scores[worst], indices[worst], s, idx)) {
            break;
        }
        scores[pos] = scores[worst];
        indices[pos] = indices[worst];
        pos = worst;
    }
    scores[pos] = s;
    indices[pos] = idx;
}

/*
 * Batch float32 -> symmetric int8 quantization with per-row scale (max_abs / 127.0f).
 * Any row containing NaN/Inf is quarantined with out_scales[i] = NAN and zeroed bytes so
 * dot_i8_scaled_topk() discards it cleanly.
 */
#ifndef __AVX2__
static void quantize_row_scalar(const float *row, int8_t *dst, size_t dim, float *scale_out) {
    float max_abs = 0.0f;
    for (size_t j = 0; j < dim; ++j) {
        float v = row[j];
        if (!isfinite(v)) {
            *scale_out = (float)NAN;
            for (size_t j2 = 0; j2 < dim; ++j2) {
                dst[j2] = 0;
            }
            return;
        }
        float a = v < 0.0f ? -v : v;
        if (a > max_abs) {
            max_abs = a;
        }
    }
    if (max_abs == 0.0f) {
        *scale_out = 0.0f;
        for (size_t j = 0; j < dim; ++j) {
            dst[j] = 0;
        }
        return;
    }
    float inv = 127.0f / max_abs;
    *scale_out = max_abs / 127.0f;
    for (size_t j = 0; j < dim; ++j) {
        float scaled = row[j] * inv;
        int q = (int)(scaled >= 0.0f ? (scaled + 0.5f) : (scaled - 0.5f));
        if (q > 127) {
            q = 127;
        } else if (q < -127) {
            q = -127;
        }
        dst[j] = (int8_t)q;
    }
}
#endif

#ifdef __AVX2__
static float max_abs_row_avx2(const float *row, size_t dim, int *nonfinite) {
    const __m256 sign_mask = _mm256_set1_ps(-0.0f);
    const __m256 limit = _mm256_set1_ps(FLT_MAX);
    __m256 vmax = _mm256_setzero_ps();
    __m256 bad = _mm256_setzero_ps();
    size_t j = 0;
    for (; j + 8 <= dim; j += 8) {
        __m256 v = _mm256_loadu_ps(row + j);
        __m256 a = _mm256_andnot_ps(sign_mask, v);
        /* _CMP_NLE_UQ is true for NaN or values > FLT_MAX (incl. +/-Inf). */
        bad = _mm256_or_ps(bad, _mm256_cmp_ps(a, limit, _CMP_NLE_UQ));
        vmax = _mm256_max_ps(vmax, a);
    }
    __m128 lo = _mm256_castps256_ps128(vmax);
    __m128 hi = _mm256_extractf128_ps(vmax, 1);
    __m128 mx = _mm_max_ps(lo, hi);
    mx = _mm_max_ps(mx, _mm_movehl_ps(mx, mx));
    mx = _mm_max_ss(mx, _mm_shuffle_ps(mx, mx, 1));
    float max_abs = _mm_cvtss_f32(mx);
    int bad_bits = _mm256_movemask_ps(bad);
    for (; j < dim; ++j) {
        float v = row[j];
        if (!isfinite(v)) {
            *nonfinite = 1;
            return 0.0f;
        }
        float a = v < 0.0f ? -v : v;
        if (a > max_abs) {
            max_abs = a;
        }
    }
    if (bad_bits) {
        *nonfinite = 1;
        return 0.0f;
    }
    return max_abs;
}

static inline __m256i quantize8_avx2(__m256 v, __m256 vinv, __m256 half, __m256 sign_mask,
                                     __m256i vmin, __m256i vmax) {
    __m256 scaled = _mm256_mul_ps(v, vinv);
    __m256 sign = _mm256_and_ps(scaled, sign_mask);
    __m256 adj = _mm256_or_ps(half, sign);
    __m256i qi = _mm256_cvttps_epi32(_mm256_add_ps(scaled, adj));
    return _mm256_min_epi32(_mm256_max_epi32(qi, vmin), vmax);
}

static inline void pack32_avx2(__m256i q0, __m256i q1, __m256i q2, __m256i q3,
                               __m256i perm, int8_t *dst) {
    __m256i p01 = _mm256_packs_epi32(q0, q1);
    __m256i p23 = _mm256_packs_epi32(q2, q3);
    __m256i packed = _mm256_packs_epi16(p01, p23);
    packed = _mm256_permutevar8x32_epi32(packed, perm);
    _mm256_storeu_si256((__m256i *)dst, packed);
}

static void quantize_row_avx2(const float *row, int8_t *dst, size_t dim, float *scale_out) {
    int nonfinite = 0;
    float max_abs = max_abs_row_avx2(row, dim, &nonfinite);
    if (nonfinite) {
        *scale_out = (float)NAN;
        for (size_t j = 0; j < dim; ++j) {
            dst[j] = 0;
        }
        return;
    }
    if (max_abs == 0.0f) {
        *scale_out = 0.0f;
        for (size_t j = 0; j < dim; ++j) {
            dst[j] = 0;
        }
        return;
    }
    float inv = 127.0f / max_abs;
    *scale_out = max_abs / 127.0f;
    const __m256 vinv = _mm256_set1_ps(inv);
    const __m256 half = _mm256_set1_ps(0.5f);
    const __m256 sign_mask = _mm256_set1_ps(-0.0f);
    const __m256i vmax = _mm256_set1_epi32(127);
    const __m256i vmin = _mm256_set1_epi32(-127);
    const __m256i perm = _mm256_setr_epi32(0, 4, 1, 5, 2, 6, 3, 7);
    size_t j = 0;
    for (; j + 64 <= dim; j += 64) {
        __m256i q0 = quantize8_avx2(_mm256_loadu_ps(row + j), vinv, half, sign_mask, vmin, vmax);
        __m256i q1 = quantize8_avx2(_mm256_loadu_ps(row + j + 8), vinv, half, sign_mask, vmin, vmax);
        __m256i q2 = quantize8_avx2(_mm256_loadu_ps(row + j + 16), vinv, half, sign_mask, vmin, vmax);
        __m256i q3 = quantize8_avx2(_mm256_loadu_ps(row + j + 24), vinv, half, sign_mask, vmin, vmax);
        pack32_avx2(q0, q1, q2, q3, perm, dst + j);
        __m256i q4 = quantize8_avx2(_mm256_loadu_ps(row + j + 32), vinv, half, sign_mask, vmin, vmax);
        __m256i q5 = quantize8_avx2(_mm256_loadu_ps(row + j + 40), vinv, half, sign_mask, vmin, vmax);
        __m256i q6 = quantize8_avx2(_mm256_loadu_ps(row + j + 48), vinv, half, sign_mask, vmin, vmax);
        __m256i q7 = quantize8_avx2(_mm256_loadu_ps(row + j + 56), vinv, half, sign_mask, vmin, vmax);
        pack32_avx2(q4, q5, q6, q7, perm, dst + j + 32);
    }
    for (; j + 32 <= dim; j += 32) {
        __m256i q0 = quantize8_avx2(_mm256_loadu_ps(row + j), vinv, half, sign_mask, vmin, vmax);
        __m256i q1 = quantize8_avx2(_mm256_loadu_ps(row + j + 8), vinv, half, sign_mask, vmin, vmax);
        __m256i q2 = quantize8_avx2(_mm256_loadu_ps(row + j + 16), vinv, half, sign_mask, vmin, vmax);
        __m256i q3 = quantize8_avx2(_mm256_loadu_ps(row + j + 24), vinv, half, sign_mask, vmin, vmax);
        pack32_avx2(q0, q1, q2, q3, perm, dst + j);
    }
    for (; j + 8 <= dim; j += 8) {
        __m256i qi = quantize8_avx2(_mm256_loadu_ps(row + j), vinv, half, sign_mask, vmin, vmax);
        __m128i lo = _mm256_castsi256_si128(qi);
        __m128i hi = _mm256_extracti128_si256(qi, 1);
        __m128i p16 = _mm_packs_epi32(lo, hi);
        __m128i p8 = _mm_packs_epi16(p16, p16);
        _mm_storel_epi64((__m128i *)(dst + j), p8);
    }
    for (; j < dim; ++j) {
        float scaled = row[j] * inv;
        int qv = (int)(scaled >= 0.0f ? (scaled + 0.5f) : (scaled - 0.5f));
        if (qv > 127) {
            qv = 127;
        } else if (qv < -127) {
            qv = -127;
        }
        dst[j] = (int8_t)qv;
    }
}
#endif

void quantize_f32_to_i8_batch(const float *mat,
                              size_t n,
                              size_t dim,
                              int8_t *out_i8,
                              float *out_scales) {
    if (!mat || !out_i8 || !out_scales || n == 0 || dim == 0) {
        return;
    }
    if (!size_mul_ok(n, dim, sizeof(float))) {
        return;
    }
    for (size_t i = 0; i < n; ++i) {
#ifdef __AVX2__
        quantize_row_avx2(mat + i * dim, out_i8 + i * dim, dim, &out_scales[i]);
#else
        quantize_row_scalar(mat + i * dim, out_i8 + i * dim, dim, &out_scales[i]);
#endif
    }
}

/*
 * Fused int8 scaled dot-product + exact tie-stable Top-K selection.
 * Writes up to `k` finite results in descending score order (ascending row index on ties)
 * into `out_idx` and `out_scores`, returning the number of written entries.
 */
size_t dot_i8_scaled_topk(const int8_t *mat,
                          const float *row_scales,
                          const int8_t *q,
                          float q_scale,
                          size_t n,
                          size_t dim,
                          size_t k,
                          int32_t *out_idx,
                          float *out_scores) {
    if (!mat || !row_scales || !q || !out_idx || !out_scores || n == 0 || dim == 0 || k == 0) {
        return 0;
    }
    if (!size_mul_ok(n, dim, sizeof(int8_t))) {
        return 0;
    }
    if (n > (size_t)INT32_MAX || !isfinite(q_scale)) {
        return 0;
    }

    size_t eff_k = k < n ? k : n;
    size_t count = 0;
    double dq_scale = (double)q_scale;
#ifdef __AVX2__
    int use_avx2 = !query_has_min128(q, dim);
#endif

    for (size_t i = 0; i < n; ++i) {
        float r_scale = row_scales[i];
        if (!isfinite(r_scale)) {
            continue;
        }
        const int8_t *row = mat + i * dim;
#ifdef __AVX2__
        int32_t dot = use_avx2 ? dot_i8_row_avx2_no_min128(row, q, dim)
                               : dot_i8_row_scalar(row, q, dim);
#else
        int32_t dot = dot_i8_row_scalar(row, q, dim);
#endif
        float score = (float)((double)dot * (double)r_scale * dq_scale);
        if (!isfinite(score)) {
            continue;
        }
        int32_t row_idx = (int32_t)i;
        if (count < eff_k) {
            out_scores[count] = score;
            out_idx[count] = row_idx;
            heap_sift_up(out_scores, out_idx, count);
            ++count;
        } else if (entry_worse(out_scores[0], out_idx[0], score, row_idx)) {
            out_scores[0] = score;
            out_idx[0] = row_idx;
            heap_sift_down(out_scores, out_idx, eff_k, 0);
        }
    }

    /* Sort the min-heap in-place into descending score (ascending index on ties) order. */
    for (size_t end = count; end > 1; --end) {
        size_t last = end - 1;
        float tmp_s = out_scores[0];
        int32_t tmp_i = out_idx[0];
        out_scores[0] = out_scores[last];
        out_idx[0] = out_idx[last];
        out_scores[last] = tmp_s;
        out_idx[last] = tmp_i;
        heap_sift_down(out_scores, out_idx, last, 0);
    }
    return count;
}
