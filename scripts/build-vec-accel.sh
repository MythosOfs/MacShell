#!/usr/bin/env bash
# Build the CPU-only C99 AVX2 vector helper libvec_accel.so
# (with atomic compat symlink libvec_dot.so -> libvec_accel.so).
# 0 external dependencies beyond libc/compiler runtime, 0 GPU libraries (verified with ldd).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SRC="$ROOT/MacShell/assets/vec_accel.c"
PREFIX="${HOME:-/tmp}/.local/lib/macshell-ai"
OUT=""
CC_BIN="${CC:-}"
MARCH="${MACSHELL_VEC_ACCEL_MARCH:-native}"
BUILD_DIR=""
AUTO_BUILD_DIR=0
STAGE=""
LINK_STAGE=""
LOCK_FILE="${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/macshell-vec-accel-build-$(id -u).lock"

usage() {
    cat <<'USAGE'
Usage: scripts/build-vec-accel.sh [--prefix <dir>] [--out <file>] [--src <file>] [--cc <compiler>] [--march <target>]

Builds MacShell/assets/vec_accel.c with -O3 -march=<target> -fno-math-errno -fno-trapping-math
-shared -fPIC and installs libvec_accel.so into <prefix> (default: ~/.local/lib/macshell-ai),
plus an atomic compatibility symlink libvec_dot.so -> libvec_accel.so. The ldd gate fails if any
Vulkan/CUDA/HIP/OpenCL library or unresolved dependency is linked.
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --prefix)
            [[ $# -ge 2 ]] || { echo "error: --prefix needs a directory" >&2; exit 2; }
            PREFIX="$2"; shift 2 ;;
        --out)
            [[ $# -ge 2 ]] || { echo "error: --out needs a file path" >&2; exit 2; }
            OUT="$2"; shift 2 ;;
        --src)
            [[ $# -ge 2 ]] || { echo "error: --src needs a C source file" >&2; exit 2; }
            SRC="$2"; shift 2 ;;
        --cc)
            [[ $# -ge 2 ]] || { echo "error: --cc needs a compiler" >&2; exit 2; }
            CC_BIN="$2"; shift 2 ;;
        --march)
            [[ $# -ge 2 ]] || { echo "error: --march needs a target" >&2; exit 2; }
            MARCH="$2"; shift 2 ;;
        -h | --help)
            usage; exit 0 ;;
        *)
            echo "error: unknown argument: $1" >&2
            usage >&2
            exit 2 ;;
    esac
done

if [[ -z "$CC_BIN" ]]; then
    for candidate in cc gcc clang; do
        if command -v "$candidate" >/dev/null 2>&1; then
            CC_BIN="$candidate"
            break
        fi
    done
fi
[[ -n "$CC_BIN" ]] && command -v "$CC_BIN" >/dev/null 2>&1 || {
    echo "error: no C compiler found (set CC or install cc/gcc/clang)" >&2
    exit 2
}
[[ -f "$SRC" ]] || { echo "error: vec_accel.c not found: $SRC" >&2; exit 2; }
[[ "$MARCH" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "error: invalid --march target: $MARCH" >&2; exit 2; }
SRC="$(cd "$(dirname "$SRC")" && pwd -P)/$(basename "$SRC")"

if [[ -n "$OUT" ]]; then
    mkdir -p "$(dirname "$OUT")"
    PREFIX="$(cd "$(dirname "$OUT")" && pwd -P)"
    LIB_OUT="$PREFIX/$(basename "$OUT")"
else
    mkdir -p "$PREFIX"
    PREFIX="$(cd "$PREFIX" && pwd -P)"
    LIB_OUT="$PREFIX/libvec_accel.so"
fi
COMPAT_LINK="$PREFIX/libvec_dot.so"

cleanup() {
    local rc=$?
    if [[ -n "${STAGE:-}" && -e "${STAGE:-}" ]]; then
        rm -f "$STAGE" 2>/dev/null || true
    fi
    if [[ -n "${LINK_STAGE:-}" && ( -e "${LINK_STAGE:-}" || -L "${LINK_STAGE:-}" ) ]]; then
        rm -f "$LINK_STAGE" 2>/dev/null || true
    fi
    if [[ "$AUTO_BUILD_DIR" -eq 1 && -n "${BUILD_DIR:-}" && -d "${BUILD_DIR:-}" ]]; then
        rm -rf "$BUILD_DIR" 2>/dev/null || true
    fi
    # Never unlink LOCK_FILE while/after holding flock(9) (avoids inode unlink race).
    return "$rc"
}
trap cleanup EXIT

if [[ -z "$BUILD_DIR" ]]; then
    BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/macshell-vec-build.XXXXXX")"
    AUTO_BUILD_DIR=1
else
    mkdir -p "$BUILD_DIR"
    BUILD_DIR="$(cd "$BUILD_DIR" && pwd -P)"
fi

if command -v flock >/dev/null 2>&1; then
    mkdir -p "$(dirname "$LOCK_FILE")"
    exec 9>"$LOCK_FILE"
    if ! flock -w 30 9; then
        echo "error: timed out waiting for build lock: $LOCK_FILE" >&2
        exit 3
    fi
fi

SO_TMP="$BUILD_DIR/libvec_accel.so"
"$CC_BIN" -std=c99 -O3 -march="$MARCH" -fno-math-errno -fno-trapping-math -shared -fPIC -Wall -Wextra \
    -o "$SO_TMP" "$SRC"

# Hard gate: CPU-only and self-contained (no Vulkan/CUDA/HIP/OpenCL or unresolved libraries).
LDD_OUT="$(ldd "$SO_TMP" 2>&1 || true)"
FORBIDDEN_RE='libvulkan|libcuda|libhip|libamdhip|librocblas|libvulkan_lvp|libggml-vulkan|libcudart|libOpenCL'
if grep -Eiq "$FORBIDDEN_RE" <<<"$LDD_OUT"; then
    echo "error: forbidden GPU library linked into libvec_accel.so:" >&2
    grep -Ei "$FORBIDDEN_RE" <<<"$LDD_OUT" >&2 || true
    exit 5
fi
if grep -Eq 'not found' <<<"$LDD_OUT"; then
    echo "error: unresolved shared library dependency for libvec_accel.so:" >&2
    grep -E 'not found' <<<"$LDD_OUT" >&2 || true
    exit 5
fi

# Pre-install ABI v4 smoke gate: never publish a .so that fails basic symbol/behavior checks.
if ! python3 -S -I -B - "$SO_TMP" <<'PY'
import ctypes
import sys

lib = ctypes.CDLL(sys.argv[1])
lib.vec_accel_abi_version.restype = ctypes.c_uint32
assert int(lib.vec_accel_abi_version()) == 4, "unexpected ABI version"

dim = 36
rows = 4
i8 = ctypes.c_int8 * (rows * dim)
mat = i8(*([1] * (rows * dim)))
q = i8(*([1] * dim))
f = ctypes.c_float * rows
scales = f(1.0, 1.0, 1.0, 1.0)
out = f(0.0, 0.0, 0.0, 0.0)
batch = lib.dot_i8_scaled_batch
batch.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float,
                  ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p]
batch.restype = None
batch(ctypes.cast(mat, ctypes.c_void_p), ctypes.cast(scales, ctypes.c_void_p),
      ctypes.cast(q, ctypes.c_void_p), 1.0, rows, dim, ctypes.cast(out, ctypes.c_void_p))
assert abs(out[0] - 36.0) < 1e-6, out[0]

idx = (ctypes.c_int32 * 2)()
scores = f(0.0, 0.0)
topk = lib.dot_i8_scaled_topk
topk.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float,
                 ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                 ctypes.c_void_p, ctypes.c_void_p]
topk.restype = ctypes.c_size_t
count = int(topk(ctypes.cast(mat, ctypes.c_void_p), ctypes.cast(scales, ctypes.c_void_p),
                 ctypes.cast(q, ctypes.c_void_p), 1.0, rows, dim, 2,
                 ctypes.cast(idx, ctypes.c_void_p), ctypes.cast(scores, ctypes.c_void_p)))
assert count == 2 and int(idx[0]) == 0 and int(idx[1]) == 1, (count, list(idx))

src = (ctypes.c_int16 * 4)(-32768, 0, 32767, 16384)
dst = f(9.0, 9.0, 9.0, 9.0)
conv = lib.s16le_to_f32
conv.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]
conv.restype = None
conv(ctypes.cast(src, ctypes.c_void_p), 4, ctypes.cast(dst, ctypes.c_void_p))
assert abs(dst[0] + 1.0) < 1e-6 and abs(dst[1]) < 1e-6, list(dst)
assert abs(dst[2] - 32767.0 / 32768.0) < 1e-5, dst[2]
PY
then
    echo "error: ABI v4 smoke gate failed for $SO_TMP" >&2
    exit 6
fi

STAGE="$(mktemp "$PREFIX/.libvec_accel.so.XXXXXX")"
install -m 0755 "$SO_TMP" "$STAGE"
mv -f "$STAGE" "$LIB_OUT"
STAGE=""

LINK_STAGE="$(mktemp "$PREFIX/.libvec_dot.so.XXXXXX")"
ln -sf "libvec_accel.so" "$LINK_STAGE"
mv -Tf "$LINK_STAGE" "$COMPAT_LINK"
LINK_STAGE=""

echo "verified CPU-only vector helper:"
echo "  $LIB_OUT"
echo "  $COMPAT_LINK -> libvec_accel.so"
echo "ldd gate: PASS (no Vulkan/CUDA/HIP/OpenCL dependencies)"
ldd "$LIB_OUT" 2>&1 | sed 's/^/  /' || true
echo "built libvec_accel: $LIB_OUT"
