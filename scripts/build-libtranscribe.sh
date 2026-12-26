#!/usr/bin/env bash
# AI3-PERF-004: opt-in CPU-only shared build of libtranscribe.so (+ libggml*.so) for native in-process STT.
# Never touches the GPU: Vulkan/CUDA/HIP/Metal are explicitly disabled and verified with ldd.
set -euo pipefail

DEFAULT_SRC="${HOME}/models/macshell-ai-bench/tools/transcribe.cpp"
DEFAULT_PREFIX="${HOME}/.local/lib/macshell-stt"
SRC="$DEFAULT_SRC"
PREFIX="$DEFAULT_PREFIX"
BUILD_DIR=""
STAGE_DIR=""
AUTO_BUILD_DIR=0
JOBS="${MACSHELL_LIBTRANSCRIBE_JOBS:-8}"

usage() {
    cat <<'USAGE'
Usage: scripts/build-libtranscribe.sh [--src <dir>] [--build-dir <dir>] [--prefix <dir>]

Builds CPU-only shared libtranscribe.so + libggml*.so from transcribe.cpp and installs them directly into
<prefix> with an $ORIGIN rpath. Fails if any Vulkan/CUDA/HIP library is linked (ldd guard).
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --src)
            [[ $# -ge 2 ]] || { echo "error: --src needs a directory" >&2; exit 2; }
            SRC="$2"; shift 2 ;;
        --build-dir)
            [[ $# -ge 2 ]] || { echo "error: --build-dir needs a directory" >&2; exit 2; }
            BUILD_DIR="$2"; shift 2 ;;
        --prefix)
            [[ $# -ge 2 ]] || { echo "error: --prefix needs a directory" >&2; exit 2; }
            PREFIX="$2"; shift 2 ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            echo "error: unknown argument: $1" >&2
            usage >&2
            exit 2 ;;
    esac
done

if ! [[ "$JOBS" =~ ^[0-9]+$ ]] || [[ "$JOBS" -lt 1 ]]; then
    JOBS=8
fi
if [[ "$JOBS" -gt 8 ]]; then
    JOBS=8
fi

[[ -d "$SRC" ]] || { echo "error: transcribe.cpp source not found: $SRC" >&2; exit 2; }
[[ -f "$SRC/CMakeLists.txt" ]] || { echo "error: $SRC/CMakeLists.txt not found" >&2; exit 2; }
command -v cmake >/dev/null 2>&1 || { echo "error: cmake not found" >&2; exit 2; }

SRC="$(cd "$SRC" && pwd -P)"
mkdir -p "$PREFIX"
PREFIX="$(cd "$PREFIX" && pwd -P)"
if [[ -z "$BUILD_DIR" ]]; then
    BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/macshell-libtranscribe-build.XXXXXX")"
    AUTO_BUILD_DIR=1
else
    mkdir -p "$BUILD_DIR"
    BUILD_DIR="$(cd "$BUILD_DIR" && pwd -P)"
fi
LIBDIR="$PREFIX"
cleanup() {
    local rc=$?
    if [[ "$AUTO_BUILD_DIR" -eq 1 && -n "$BUILD_DIR" && -d "$BUILD_DIR" ]]; then
        rm -rf "$BUILD_DIR"
    fi
    # AI5-BUG-017: NEVER unlink LOCK_FILE here; removing a flock lock file opens an inode race with concurrent builds.
    if [[ -n "$STAGE_DIR" && -d "$STAGE_DIR" ]]; then
        rm -rf "$STAGE_DIR"
    fi
    return "$rc"
}
trap cleanup EXIT
STAGE_DIR="$(mktemp -d "$PREFIX/.libtranscribe-stage.XXXXXX")"

LOCK_FILE="${TMPDIR:-/tmp}/macshell-libtranscribe-build.lock"
mkdir -p "$(dirname "$LOCK_FILE")"
if command -v flock >/dev/null 2>&1; then
    if [[ -L "$LOCK_FILE" ]]; then
        echo "error: refusing symlinked build lock: $LOCK_FILE" >&2
        exit 4
    fi
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        echo "error: another libtranscribe build is already running ($LOCK_FILE)" >&2
        exit 3
    fi
fi

GEN_ARGS=()
if command -v ninja >/dev/null 2>&1; then
    GEN_ARGS=(-G Ninja)
fi

cmake -S "$SRC" -B "$BUILD_DIR" "${GEN_ARGS[@]}" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_INSTALL_LIBDIR=. \
    -DTRANSCRIBE_BUILD_SHARED=ON \
    -DTRANSCRIBE_VULKAN=OFF \
    -DTRANSCRIBE_METAL=OFF \
    -DTRANSCRIBE_CUDA=OFF \
    -DTRANSCRIBE_HIP=OFF \
    -DTRANSCRIBE_BUILD_TESTS=OFF \
    -DTRANSCRIBE_BUILD_EXAMPLES=OFF \
    -DTRANSCRIBE_INSTALL=ON \
    -DGGML_NATIVE=ON \
    -DGGML_VULKAN=OFF \
    -DGGML_CUDA=OFF \
    -DGGML_HIP=OFF \
    -DGGML_METAL=OFF

cmake --build "$BUILD_DIR" --target transcribe ggml ggml-base --parallel "$JOBS"
# AI5-BUG-017: stage-install first, then atomically rename each shared library into $PREFIX so an active
# daemon never sees a truncated/overwritten .so (SIGBUS-free live updates).
cmake --install "$BUILD_DIR" --prefix "$STAGE_DIR"
shopt -s nullglob
STAGE_SOS=("$STAGE_DIR"/lib*.so*)
shopt -u nullglob
[[ "${#STAGE_SOS[@]}" -gt 0 ]] || { echo "error: no shared libraries staged in $STAGE_DIR" >&2; exit 4; }
for so in "${STAGE_SOS[@]}"; do
    mv -f "$so" "$PREFIX/$(basename "$so")"
done

TRANSCRIBE_SO="$LIBDIR/libtranscribe.so"
[[ -e "$TRANSCRIBE_SO" ]] || { echo "error: $TRANSCRIBE_SO was not installed" >&2; exit 4; }

# Hard gate: the installed libraries must stay 100% CPU-only (no Vulkan/CUDA/HIP linkage).
shopt -s nullglob
SO_FILES=("$LIBDIR"/lib*.so*)
shopt -u nullglob
[[ "${#SO_FILES[@]}" -gt 0 ]] || { echo "error: no shared libraries installed in $LIBDIR" >&2; exit 4; }
FORBIDDEN_RE='libggml-vulkan|libggml-cuda|libggml-hip|libvulkan|libcuda|libcudart|libhip|libamdhip|librocblas|libvulkan_lvp|libOpenCL'
for so in "${SO_FILES[@]}"; do
    [[ -e "$so" ]] || continue
    if ! LDD_OUT="$(ldd "$so" 2>&1)"; then
        echo "error: ldd failed for $so" >&2
        echo "$LDD_OUT" >&2
        exit 5
    fi
    if grep -Eiq "$FORBIDDEN_RE" <<<"$LDD_OUT"; then
        echo "error: forbidden GPU library linked into $so:" >&2
        grep -Ei "$FORBIDDEN_RE" <<<"$LDD_OUT" >&2 || true
        exit 5
    fi
    if grep -Eq 'not found' <<<"$LDD_OUT"; then
        echo "error: unresolved shared library dependency for $so:" >&2
        grep -E 'not found' <<<"$LDD_OUT" >&2 || true
        exit 5
    fi
done
echo "verified CPU-only shared libraries in $LIBDIR:"
printf '  %s\n' "${SO_FILES[@]}"
echo "ldd gate: PASS (no libggml-vulkan/libvulkan/libcuda/libhip)"
echo "installed libtranscribe: $TRANSCRIBE_SO"
