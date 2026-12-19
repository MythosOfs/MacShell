/*
 * AI4-PERF-001: minimal CPU-only C99 batch dot-product helper for the semantic vector engine.
 *
 * Built by scripts/build-vec-accel.sh into libvec_dot.so and loaded through Python's stdlib ctypes,
 * so it works under `python3 -S -I -B` without site-packages, NumPy or any external dependency.
 * No threading, no SIMD intrinsics (the compiler auto-vectorises for -march=native) and no GPU/network code.
 */

#include <stddef.h>
#include <stdint.h>

void dot_f32_batch(const float *mat, const float *q, int n, int dim, float *out) {
    if (!mat || !q || !out || n <= 0 || dim <= 0) {
        return;
    }
    for (int i = 0; i < n; ++i) {
        const float *row = mat + (size_t)i * (size_t)dim;
        float s0 = 0.0f, s1 = 0.0f, s2 = 0.0f, s3 = 0.0f;
        int j = 0;
        for (; j + 4 <= dim; j += 4) {
            s0 += row[j] * q[j];
            s1 += row[j + 1] * q[j + 1];
            s2 += row[j + 2] * q[j + 2];
            s3 += row[j + 3] * q[j + 3];
        }
        for (; j < dim; ++j) {
            s0 += row[j] * q[j];
        }
        out[i] = (s0 + s1) + (s2 + s3);
    }
}

/* Optional int8 path: exact int32 dot products of contiguous 8-bit quantised rows. */
void dot_i8_batch(const int8_t *mat, const int8_t *q, int n, int dim, int32_t *out) {
    if (!mat || !q || !out || n <= 0 || dim <= 0) {
        return;
    }
    for (int i = 0; i < n; ++i) {
        const int8_t *row = mat + (size_t)i * (size_t)dim;
        int32_t acc = 0;
        for (int j = 0; j < dim; ++j) {
            acc += (int32_t)row[j] * (int32_t)q[j];
        }
        out[i] = acc;
    }
}
