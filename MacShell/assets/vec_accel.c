/*
 * CPU-only C99 vector engine for semantic-search.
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

#if defined(__AVX2__) && (defined(__AVXVNNI__) || (defined(__AVX512VNNI__) && defined(__AVX512VL__)))
#define VEC_ACCEL_HAS_VNNI 1
#endif

#define VEC_ACCEL_ABI_VERSION 3u

uint32_t vec_accel_abi_version(void) {
    return VEC_ACCEL_ABI_VERSION;
}

uint32_t vec_accel_isa_flags(void) {
    uint32_t flags = 0;
#ifdef __AVX2__
    flags |= 1u;
#endif
#ifdef __FMA__
    flags |= 2u;
#endif
#ifdef __AVXVNNI__
    flags |= 4u;
#endif
#ifdef __AVX512VNNI__
    flags |= 8u;
#endif
    return flags;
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

#ifndef VEC_ACCEL_HAS_VNNI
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

static inline __m256i dot32_avx2_step(__m256i acc, const int8_t *row, __m256i qv, __m256i ones) {
    __m256i rv = _mm256_loadu_si256((const __m256i *)row);
    __m256i av = _mm256_abs_epi8(rv);
    __m256i sv = _mm256_sign_epi8(qv, rv);
    __m256i pv = _mm256_maddubs_epi16(av, sv);
    return _mm256_add_epi32(acc, _mm256_madd_epi16(pv, ones));
}

/* 4-row register tiling: each query YMM is loaded once and reused against four matrix rows. */
static void dot_i8_4rows_avx2_no_min128(const int8_t *r0, const int8_t *r1,
                                        const int8_t *r2, const int8_t *r3,
                                        const int8_t *q, size_t dim, int32_t *out) {
    const __m256i ones = _mm256_set1_epi16(1);
    __m256i a0 = _mm256_setzero_si256();
    __m256i a1 = _mm256_setzero_si256();
    __m256i a2 = _mm256_setzero_si256();
    __m256i a3 = _mm256_setzero_si256();
    __m256i b0 = _mm256_setzero_si256();
    __m256i b1 = _mm256_setzero_si256();
    __m256i b2 = _mm256_setzero_si256();
    __m256i b3 = _mm256_setzero_si256();
    size_t j = 0;
    for (; j + 64 <= dim; j += 64) {
        __m256i qv0 = _mm256_loadu_si256((const __m256i *)(q + j));
        __m256i qv1 = _mm256_loadu_si256((const __m256i *)(q + j + 32));
        a0 = dot32_avx2_step(a0, r0 + j, qv0, ones);
        a1 = dot32_avx2_step(a1, r1 + j, qv0, ones);
        a2 = dot32_avx2_step(a2, r2 + j, qv0, ones);
        a3 = dot32_avx2_step(a3, r3 + j, qv0, ones);
        b0 = dot32_avx2_step(b0, r0 + j + 32, qv1, ones);
        b1 = dot32_avx2_step(b1, r1 + j + 32, qv1, ones);
        b2 = dot32_avx2_step(b2, r2 + j + 32, qv1, ones);
        b3 = dot32_avx2_step(b3, r3 + j + 32, qv1, ones);
    }
    for (; j + 32 <= dim; j += 32) {
        __m256i qv = _mm256_loadu_si256((const __m256i *)(q + j));
        a0 = dot32_avx2_step(a0, r0 + j, qv, ones);
        a1 = dot32_avx2_step(a1, r1 + j, qv, ones);
        a2 = dot32_avx2_step(a2, r2 + j, qv, ones);
        a3 = dot32_avx2_step(a3, r3 + j, qv, ones);
    }
    int32_t t0 = hsum256_epi32(_mm256_add_epi32(a0, b0));
    int32_t t1 = hsum256_epi32(_mm256_add_epi32(a1, b1));
    int32_t t2 = hsum256_epi32(_mm256_add_epi32(a2, b2));
    int32_t t3 = hsum256_epi32(_mm256_add_epi32(a3, b3));
    for (; j < dim; ++j) {
        int32_t qj = (int32_t)q[j];
        t0 += (int32_t)r0[j] * qj;
        t1 += (int32_t)r1[j] * qj;
        t2 += (int32_t)r2[j] * qj;
        t3 += (int32_t)r3[j] * qj;
    }
    out[0] = t0;
    out[1] = t1;
    out[2] = t2;
    out[3] = t3;
}

#else

static inline __m256i dot32_vnni_step(__m256i acc, const int8_t *row, __m256i qv, __m256i flip) {
    __m256i rv = _mm256_loadu_si256((const __m256i *)row);
    /* dpbusd takes u8 * i8: xor 0x80 maps signed r -> (r + 128) unsigned; subtract 128*sum(q) later. */
    __m256i uv = _mm256_xor_si256(rv, flip);
    return _mm256_dpbusd_epi32(acc, uv, qv);
}

static void dot_i8_4rows_vnni(const int8_t *r0, const int8_t *r1,
                              const int8_t *r2, const int8_t *r3,
                              const int8_t *q, size_t dim, int64_t correction, int32_t *out) {
    const __m256i flip = _mm256_set1_epi8((char)0x80);
    __m256i a0 = _mm256_setzero_si256();
    __m256i a1 = _mm256_setzero_si256();
    __m256i a2 = _mm256_setzero_si256();
    __m256i a3 = _mm256_setzero_si256();
    __m256i b0 = _mm256_setzero_si256();
    __m256i b1 = _mm256_setzero_si256();
    __m256i b2 = _mm256_setzero_si256();
    __m256i b3 = _mm256_setzero_si256();
    size_t j = 0;
    for (; j + 64 <= dim; j += 64) {
        __m256i qv0 = _mm256_loadu_si256((const __m256i *)(q + j));
        __m256i qv1 = _mm256_loadu_si256((const __m256i *)(q + j + 32));
        a0 = dot32_vnni_step(a0, r0 + j, qv0, flip);
        a1 = dot32_vnni_step(a1, r1 + j, qv0, flip);
        a2 = dot32_vnni_step(a2, r2 + j, qv0, flip);
        a3 = dot32_vnni_step(a3, r3 + j, qv0, flip);
        b0 = dot32_vnni_step(b0, r0 + j + 32, qv1, flip);
        b1 = dot32_vnni_step(b1, r1 + j + 32, qv1, flip);
        b2 = dot32_vnni_step(b2, r2 + j + 32, qv1, flip);
        b3 = dot32_vnni_step(b3, r3 + j + 32, qv1, flip);
    }
    for (; j + 32 <= dim; j += 32) {
        __m256i qv = _mm256_loadu_si256((const __m256i *)(q + j));
        a0 = dot32_vnni_step(a0, r0 + j, qv, flip);
        a1 = dot32_vnni_step(a1, r1 + j, qv, flip);
        a2 = dot32_vnni_step(a2, r2 + j, qv, flip);
        a3 = dot32_vnni_step(a3, r3 + j, qv, flip);
    }
    int64_t t0 = (int64_t)hsum256_epi32(_mm256_add_epi32(a0, b0)) - correction;
    int64_t t1 = (int64_t)hsum256_epi32(_mm256_add_epi32(a1, b1)) - correction;
    int64_t t2 = (int64_t)hsum256_epi32(_mm256_add_epi32(a2, b2)) - correction;
    int64_t t3 = (int64_t)hsum256_epi32(_mm256_add_epi32(a3, b3)) - correction;
    for (; j < dim; ++j) {
        int32_t qj = (int32_t)q[j];
        t0 += (int32_t)r0[j] * qj;
        t1 += (int32_t)r1[j] * qj;
        t2 += (int32_t)r2[j] * qj;
        t3 += (int32_t)r3[j] * qj;
    }
    out[0] = (int32_t)t0;
    out[1] = (int32_t)t1;
    out[2] = (int32_t)t2;
    out[3] = (int32_t)t3;
}

static inline int64_t vnni_correction(const int8_t *q, size_t dim) {
    size_t vec_end = dim & ~(size_t)31;
    int64_t sum = 0;
    for (size_t j = 0; j < vec_end; ++j) {
        sum += (int32_t)q[j];
    }
    return sum * 128;
}
#endif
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

#if defined(__AVX2__) && !defined(VEC_ACCEL_HAS_VNNI)
static int query_has_min128(const int8_t *q, size_t dim) {
    for (size_t j = 0; j < dim; ++j) {
        if (q[j] == INT8_MIN) {
            return 1;
        }
    }
    return 0;
}
#endif

#ifdef __AVX2__
/* 4-row register tiling: one query load serves four matrix rows; per-row lanes keep the scalar tail exact. */
static void dot_f32_4rows_avx2(const float *r0, const float *r1, const float *r2, const float *r3,
                               const float *q, size_t dim, float *out) {
    __m256 a0 = _mm256_setzero_ps();
    __m256 a1 = _mm256_setzero_ps();
    __m256 b0 = _mm256_setzero_ps();
    __m256 b1 = _mm256_setzero_ps();
    __m256 c0 = _mm256_setzero_ps();
    __m256 c1 = _mm256_setzero_ps();
    __m256 d0 = _mm256_setzero_ps();
    __m256 d1 = _mm256_setzero_ps();
    size_t j = 0;
    for (; j + 16 <= dim; j += 16) {
        __m256 q0 = _mm256_loadu_ps(q + j);
        __m256 q1 = _mm256_loadu_ps(q + j + 8);
#ifdef __FMA__
        a0 = _mm256_fmadd_ps(_mm256_loadu_ps(r0 + j), q0, a0);
        a1 = _mm256_fmadd_ps(_mm256_loadu_ps(r0 + j + 8), q1, a1);
        b0 = _mm256_fmadd_ps(_mm256_loadu_ps(r1 + j), q0, b0);
        b1 = _mm256_fmadd_ps(_mm256_loadu_ps(r1 + j + 8), q1, b1);
        c0 = _mm256_fmadd_ps(_mm256_loadu_ps(r2 + j), q0, c0);
        c1 = _mm256_fmadd_ps(_mm256_loadu_ps(r2 + j + 8), q1, c1);
        d0 = _mm256_fmadd_ps(_mm256_loadu_ps(r3 + j), q0, d0);
        d1 = _mm256_fmadd_ps(_mm256_loadu_ps(r3 + j + 8), q1, d1);
#else
        a0 = _mm256_add_ps(a0, _mm256_mul_ps(_mm256_loadu_ps(r0 + j), q0));
        a1 = _mm256_add_ps(a1, _mm256_mul_ps(_mm256_loadu_ps(r0 + j + 8), q1));
        b0 = _mm256_add_ps(b0, _mm256_mul_ps(_mm256_loadu_ps(r1 + j), q0));
        b1 = _mm256_add_ps(b1, _mm256_mul_ps(_mm256_loadu_ps(r1 + j + 8), q1));
        c0 = _mm256_add_ps(c0, _mm256_mul_ps(_mm256_loadu_ps(r2 + j), q0));
        c1 = _mm256_add_ps(c1, _mm256_mul_ps(_mm256_loadu_ps(r2 + j + 8), q1));
        d0 = _mm256_add_ps(d0, _mm256_mul_ps(_mm256_loadu_ps(r3 + j), q0));
        d1 = _mm256_add_ps(d1, _mm256_mul_ps(_mm256_loadu_ps(r3 + j + 8), q1));
#endif
    }
    for (; j + 8 <= dim; j += 8) {
        __m256 q0 = _mm256_loadu_ps(q + j);
#ifdef __FMA__
        a0 = _mm256_fmadd_ps(_mm256_loadu_ps(r0 + j), q0, a0);
        b0 = _mm256_fmadd_ps(_mm256_loadu_ps(r1 + j), q0, b0);
        c0 = _mm256_fmadd_ps(_mm256_loadu_ps(r2 + j), q0, c0);
        d0 = _mm256_fmadd_ps(_mm256_loadu_ps(r3 + j), q0, d0);
#else
        a0 = _mm256_add_ps(a0, _mm256_mul_ps(_mm256_loadu_ps(r0 + j), q0));
        b0 = _mm256_add_ps(b0, _mm256_mul_ps(_mm256_loadu_ps(r1 + j), q0));
        c0 = _mm256_add_ps(c0, _mm256_mul_ps(_mm256_loadu_ps(r2 + j), q0));
        d0 = _mm256_add_ps(d0, _mm256_mul_ps(_mm256_loadu_ps(r3 + j), q0));
#endif
    }
    float t0 = hsum256_ps(_mm256_add_ps(a0, a1));
    float t1 = hsum256_ps(_mm256_add_ps(b0, b1));
    float t2 = hsum256_ps(_mm256_add_ps(c0, c1));
    float t3 = hsum256_ps(_mm256_add_ps(d0, d1));
    for (; j < dim; ++j) {
        float qj = q[j];
        t0 += r0[j] * qj;
        t1 += r1[j] * qj;
        t2 += r2[j] * qj;
        t3 += r3[j] * qj;
    }
    out[0] = isfinite(t0) ? t0 : -2.0f;
    out[1] = isfinite(t1) ? t1 : -2.0f;
    out[2] = isfinite(t2) ? t2 : -2.0f;
    out[3] = isfinite(t3) ? t3 : -2.0f;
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
    size_t i = 0;
#ifdef __AVX2__
    for (; i + 4 <= sn; i += 4) {
        const float *base = mat + i * sdim;
        dot_f32_4rows_avx2(base, base + sdim, base + 2 * sdim, base + 3 * sdim, q, sdim, out + i);
    }
#endif
    for (; i < sn; ++i) {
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
#ifdef VEC_ACCEL_HAS_VNNI
    {
        int64_t corr = vnni_correction(q, sdim);
        size_t i = 0;
        for (; i + 4 <= sn; i += 4) {
            if (i + 4 < sn) {
                _mm_prefetch((const char *)(mat + (i + 4) * sdim), _MM_HINT_T0);
            }
            const int8_t *base = mat + i * sdim;
            dot_i8_4rows_vnni(base, base + sdim, base + 2 * sdim, base + 3 * sdim,
                              q, sdim, corr, out + i);
        }
        for (; i < sn; ++i) {
            out[i] = dot_i8_row_scalar(mat + i * sdim, q, sdim);
        }
        return;
    }
#else
    if (!query_has_min128(q, sdim)) {
        size_t i = 0;
        for (; i + 4 <= sn; i += 4) {
            if (i + 4 < sn) {
                _mm_prefetch((const char *)(mat + (i + 4) * sdim), _MM_HINT_T0);
            }
            const int8_t *base = mat + i * sdim;
            dot_i8_4rows_avx2_no_min128(base, base + sdim, base + 2 * sdim, base + 3 * sdim,
                                        q, sdim, out + i);
        }
        for (; i < sn; ++i) {
            out[i] = dot_i8_row_avx2_no_min128(mat + i * sdim, q, sdim);
        }
        return;
    }
#endif
#endif
    for (size_t i = 0; i < sn; ++i) {
        out[i] = dot_i8_row_scalar(mat + i * sdim, q, sdim);
    }
}

void dot_i8_scaled_batch(const int8_t *mat,
                         const float *row_scales,
                         const int8_t *q,
                         float q_scale,
                         size_t n,
                         size_t dim,
                         float *out) {
    if (!mat || !row_scales || !q || !out || n == 0 || dim == 0) {
        return;
    }
    if (!size_mul_ok(n, dim, sizeof(int8_t))) {
        return;
    }
    if (!isfinite(q_scale)) {
        for (size_t i = 0; i < n; ++i) {
            out[i] = -2.0f;
        }
        return;
    }
    double dq_scale = (double)q_scale;
#ifdef __AVX2__
#ifdef VEC_ACCEL_HAS_VNNI
    {
        int64_t corr = vnni_correction(q, dim);
        size_t i = 0;
        for (; i + 4 <= n; i += 4) {
            if (i + 4 < n) {
                _mm_prefetch((const char *)(mat + (i + 4) * dim), _MM_HINT_T0);
            }
            int32_t dots[4];
            const int8_t *base = mat + i * dim;
            dot_i8_4rows_vnni(base, base + dim, base + 2 * dim, base + 3 * dim, q, dim, corr, dots);
            for (size_t r = 0; r < 4; ++r) {
                float rs = row_scales[i + r];
                float score = -2.0f;
                if (isfinite(rs)) {
                    float s = (float)((double)dots[r] * (double)rs * dq_scale);
                    score = isfinite(s) ? s : -2.0f;
                }
                out[i + r] = score;
            }
        }
        for (; i < n; ++i) {
            float rs = row_scales[i];
            float score = -2.0f;
            if (isfinite(rs)) {
                int32_t dot = dot_i8_row_scalar(mat + i * dim, q, dim);
                float s = (float)((double)dot * (double)rs * dq_scale);
                score = isfinite(s) ? s : -2.0f;
            }
            out[i] = score;
        }
        return;
    }
#else
    if (!query_has_min128(q, dim)) {
        size_t i = 0;
        for (; i + 4 <= n; i += 4) {
            if (i + 4 < n) {
                _mm_prefetch((const char *)(mat + (i + 4) * dim), _MM_HINT_T0);
            }
            int32_t dots[4];
            const int8_t *base = mat + i * dim;
            dot_i8_4rows_avx2_no_min128(base, base + dim, base + 2 * dim, base + 3 * dim,
                                        q, dim, dots);
            for (size_t r = 0; r < 4; ++r) {
                float rs = row_scales[i + r];
                float score = -2.0f;
                if (isfinite(rs)) {
                    float s = (float)((double)dots[r] * (double)rs * dq_scale);
                    score = isfinite(s) ? s : -2.0f;
                }
                out[i + r] = score;
            }
        }
        for (; i < n; ++i) {
            float rs = row_scales[i];
            float score = -2.0f;
            if (isfinite(rs)) {
                int32_t dot = dot_i8_row_avx2_no_min128(mat + i * dim, q, dim);
                float s = (float)((double)dot * (double)rs * dq_scale);
                score = isfinite(s) ? s : -2.0f;
            }
            out[i] = score;
        }
        return;
    }
#endif
#endif
    for (size_t i = 0; i < n; ++i) {
        float rs = row_scales[i];
        float score = -2.0f;
        if (isfinite(rs)) {
            int32_t dot = dot_i8_row_scalar(mat + i * dim, q, dim);
            float s = (float)((double)dot * (double)rs * dq_scale);
            score = isfinite(s) ? s : -2.0f;
        }
        out[i] = score;
    }
}

void s16le_to_f32(const int16_t *src, size_t n, float *dst) {
    if (!src || !dst || n == 0) {
        return;
    }
    const float inv_scale = 1.0f / 32768.0f;
    size_t j = 0;
#ifdef __AVX2__
    const __m256 vinv = _mm256_set1_ps(inv_scale);
    for (; j + 32 <= n; j += 32) {
        __m256 f0 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(
            _mm_loadu_si128((const __m128i *)(src + j)))), vinv);
        __m256 f1 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(
            _mm_loadu_si128((const __m128i *)(src + j + 8)))), vinv);
        __m256 f2 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(
            _mm_loadu_si128((const __m128i *)(src + j + 16)))), vinv);
        __m256 f3 = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi16_epi32(
            _mm_loadu_si128((const __m128i *)(src + j + 24)))), vinv);
        _mm256_storeu_ps(dst + j, f0);
        _mm256_storeu_ps(dst + j + 8, f1);
        _mm256_storeu_ps(dst + j + 16, f2);
        _mm256_storeu_ps(dst + j + 24, f3);
    }
    for (; j + 8 <= n; j += 8) {
        __m128i v16 = _mm_loadu_si128((const __m128i *)(src + j));
        __m256i v32 = _mm256_cvtepi16_epi32(v16);
        __m256 vf = _mm256_mul_ps(_mm256_cvtepi32_ps(v32), vinv);
        _mm256_storeu_ps(dst + j, vf);
    }
#endif
    for (; j < n; ++j) {
        dst[j] = (float)src[j] * inv_scale;
    }
}

size_t frames_rms_s16le(const int16_t *samples, size_t n_samples, size_t frame_samples, float *out_rms) {
    if (!samples || !out_rms || frame_samples == 0 || n_samples < frame_samples) {
        return 0;
    }
    if (frame_samples > (size_t)(UINT64_MAX / 1073741824ULL)) {
        return 0;
    }
    size_t n_frames = n_samples / frame_samples;
    for (size_t f = 0; f < n_frames; ++f) {
        const int16_t *seg = samples + f * frame_samples;
        uint64_t acc = 0;
        size_t j = 0;
#ifdef __AVX2__
        __m256i a0 = _mm256_setzero_si256();
        __m256i a1 = _mm256_setzero_si256();
        for (; j + 16 <= frame_samples; j += 16) {
            __m256i x0 = _mm256_cvtepi16_epi32(_mm_loadu_si128((const __m128i *)(seg + j)));
            __m256i x1 = _mm256_cvtepi16_epi32(_mm_loadu_si128((const __m128i *)(seg + j + 8)));
            a0 = _mm256_add_epi64(a0, _mm256_mul_epi32(x0, x0));
            a1 = _mm256_add_epi64(a1, _mm256_mul_epi32(x1, x1));
            __m256i x0h = _mm256_srli_epi64(x0, 32);
            __m256i x1h = _mm256_srli_epi64(x1, 32);
            a0 = _mm256_add_epi64(a0, _mm256_mul_epi32(x0h, x0h));
            a1 = _mm256_add_epi64(a1, _mm256_mul_epi32(x1h, x1h));
        }
        uint64_t lanes[4];
        _mm256_storeu_si256((__m256i *)lanes, _mm256_add_epi64(a0, a1));
        acc = lanes[0] + lanes[1] + lanes[2] + lanes[3];
#endif
        for (; j < frame_samples; ++j) {
            int64_t v = (int64_t)seg[j];
            acc += (uint64_t)(v * v);
        }
        out_rms[f] = (float)sqrt((double)acc / (double)frame_samples);
    }
    return n_frames;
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

static inline void topk_push(float *out_scores, int32_t *out_idx, size_t eff_k, size_t *count,
                             float *min_score, float score, int32_t row_idx) {
    if (!isfinite(score)) {
        return;
    }
    if (*count == eff_k && score < *min_score) {
        return;
    }
    if (*count < eff_k) {
        out_scores[*count] = score;
        out_idx[*count] = row_idx;
        heap_sift_up(out_scores, out_idx, *count);
        ++(*count);
        if (*count == eff_k) {
            *min_score = out_scores[0];
        }
    } else if (entry_worse(out_scores[0], out_idx[0], score, row_idx)) {
        out_scores[0] = score;
        out_idx[0] = row_idx;
        heap_sift_down(out_scores, out_idx, eff_k, 0);
        *min_score = out_scores[0];
    }
}

/*
 * Fused int8 scaled dot-product + exact tie-stable Top-K selection.
 * Writes up to `k` finite results in descending score order (ascending row index on ties)
 * into `out_idx` and `out_scores`, returning the number of written entries.
 */
#ifdef __AVX2__
/* Bounded-stride lookahead: warm the next rows while the 4-row kernel runs. */
static inline void prefetch_i8_rows(const int8_t *mat, size_t n, size_t dim, size_t i) {
    for (size_t ahead = 4; ahead < 8; ++ahead) {
        if (i + ahead >= n) {
            return;
        }
        _mm_prefetch((const char *)(mat + (i + ahead) * dim), _MM_HINT_T0);
    }
}
#endif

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
    float min_score = -FLT_MAX;
    double dq_scale = (double)q_scale;
#ifdef __AVX2__
#ifdef VEC_ACCEL_HAS_VNNI
    {
        int64_t corr = vnni_correction(q, dim);
        size_t i = 0;
        for (; i + 4 <= n; i += 4) {
            prefetch_i8_rows(mat, n, dim, i);
            int32_t dots[4];
            const int8_t *base = mat + i * dim;
            dot_i8_4rows_vnni(base, base + dim, base + 2 * dim, base + 3 * dim, q, dim, corr, dots);
            for (size_t r = 0; r < 4; ++r) {
                float r_scale = row_scales[i + r];
                if (!isfinite(r_scale)) {
                    continue;
                }
                float score = (float)((double)dots[r] * (double)r_scale * dq_scale);
                topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)(i + r));
            }
        }
        for (; i < n; ++i) {
            float r_scale = row_scales[i];
            if (!isfinite(r_scale)) {
                continue;
            }
            int32_t dot = dot_i8_row_scalar(mat + i * dim, q, dim);
            float score = (float)((double)dot * (double)r_scale * dq_scale);
            topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)i);
        }
    }
#else
    if (!query_has_min128(q, dim)) {
        size_t i = 0;
        for (; i + 4 <= n; i += 4) {
            prefetch_i8_rows(mat, n, dim, i);
            int32_t dots[4];
            const int8_t *base = mat + i * dim;
            dot_i8_4rows_avx2_no_min128(base, base + dim, base + 2 * dim, base + 3 * dim,
                                        q, dim, dots);
            for (size_t r = 0; r < 4; ++r) {
                float r_scale = row_scales[i + r];
                if (!isfinite(r_scale)) {
                    continue;
                }
                float score = (float)((double)dots[r] * (double)r_scale * dq_scale);
                topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)(i + r));
            }
        }
        for (; i < n; ++i) {
            float r_scale = row_scales[i];
            if (!isfinite(r_scale)) {
                continue;
            }
            int32_t dot = dot_i8_row_avx2_no_min128(mat + i * dim, q, dim);
            float score = (float)((double)dot * (double)r_scale * dq_scale);
            topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)i);
        }
    } else {
        for (size_t i = 0; i < n; ++i) {
            float r_scale = row_scales[i];
            if (!isfinite(r_scale)) {
                continue;
            }
            int32_t dot = dot_i8_row_scalar(mat + i * dim, q, dim);
            float score = (float)((double)dot * (double)r_scale * dq_scale);
            topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)i);
        }
    }
#endif
#else
    for (size_t i = 0; i < n; ++i) {
        float r_scale = row_scales[i];
        if (!isfinite(r_scale)) {
            continue;
        }
        int32_t dot = dot_i8_row_scalar(mat + i * dim, q, dim);
        float score = (float)((double)dot * (double)r_scale * dq_scale);
        topk_push(out_scores, out_idx, eff_k, &count, &min_score, score, (int32_t)i);
    }
#endif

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
