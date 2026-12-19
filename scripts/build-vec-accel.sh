#!/usr/bin/env bash
# AI5-PERF-001 / AI5-BUG-006: build the CPU-only C99 AVX2 vector helper libvec_accel.so
# (with atomic compat symlink libvec_dot.so -> libvec_accel.so).
# 0 external dependencies beyond libc/compiler runtime, 0 GPU libraries (verified with ldd).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SRC="$ROOT/MacShell/assets/vec_accel.c"
PREFIX="${HOME:-/tmp}/.local/lib/macshell-ai"
CC_BIN="${CC:-}"
BUILD_DIR=""
AUTO_BUILD_DIR=0
STAGE=""
LINK_STAGE=""
LOCK_FILE="${TMPDIR:-/tmp}/macshell-vec-accel-build.lock"

usage() {
    cat <<'USAGE'
Usage: scripts/build-vec-accel.sh [--prefix <dir>] [--src <file>] [--cc <compiler>]

Builds MacShell/assets/vec_accel.c with -O3 -march=native -fno-math-errno -fno-trapping-math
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
        --src)
            [[ $# -ge 2 ]] || { echo "error: --src needs a C source file" >&2; exit 2; }
            SRC="$2"; shift 2 ;;
        --cc)
            [[ $# -ge 2 ]] || { echo "error: --cc needs a compiler" >&2; exit 2; }
            CC_BIN="$2"; shift 2 ;;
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
SRC="$(cd "$(dirname "$SRC")" && pwd -P)/$(basename "$SRC")"

mkdir -p "$PREFIX"
PREFIX="$(cd "$PREFIX" && pwd -P)"
LIB_OUT="$PREFIX/libvec_accel.so"
COMPAT_LINK="$PREFIX/libvec_dot.so"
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
    flock 9
fi

cleanup() {
    local rc=$?
    if [[ -n "$STAGE" && -e "$STAGE" ]]; then
        rm -f "$STAGE" 2>/dev/null || true
    fi
    if [[ -n "$LINK_STAGE" && ( -e "$LINK_STAGE" || -L "$LINK_STAGE" ) ]]; then
        rm -f "$LINK_STAGE" 2>/dev/null || true
    fi
    if [[ "$AUTO_BUILD_DIR" -eq 1 && -n "$BUILD_DIR" && -d "$BUILD_DIR" ]]; then
        rm -rf "$BUILD_DIR"
    fi
    # AI5-BUG-006: never unlink LOCK_FILE while/after holding flock(9) (avoids inode unlink race).
    return "$rc"
}
trap cleanup EXIT

SO_TMP="$BUILD_DIR/libvec_accel.so"
"$CC_BIN" -std=c99 -O3 -march=native -fno-math-errno -fno-trapping-math -shared -fPIC -Wall -Wextra \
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
