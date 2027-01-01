#!/usr/bin/env bash
# Build the native Spotlight walk helper (C99, libc only) as libspotlight_walk.so.
# Usage: scripts/build-spotlight-walk.sh [--prefix <dir>] [--src <file>] [--cc <compiler>]
# Default prefix: ~/.local/lib/macshell-ai (same directory as libvec_accel.so).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SRC="$ROOT/MacShell/assets/spotlight_walk.c"
PREFIX="${HOME:-/tmp}/.local/lib/macshell-ai"
CC_BIN="${CC:-}"
BUILD_DIR=""
AUTO_BUILD_DIR=0
STAGE=""
LOCK_FILE="${XDG_RUNTIME_DIR:-${TMPDIR:-/tmp}}/macshell-spotlight-walk-build-$(id -u).lock"

usage() {
    cat <<'USAGE'
Usage: scripts/build-spotlight-walk.sh [--prefix <dir>] [--src <file>] [--cc <compiler>]

Builds MacShell/assets/spotlight_walk.c with -std=c99 -O2 -Wall -Wextra -Werror into
<prefix>/libspotlight_walk.so (default: ~/.local/lib/macshell-ai). The helper is optional:
spotlight_search_core.py falls back to its pure-Python walk when the library is absent.
USAGE
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --prefix)
            [[ $# -ge 2 ]] || { echo "error: --prefix needs a directory" >&2; exit 2; }
            PREFIX="$2"; shift 2 ;;
        --src)
            [[ $# -ge 2 ]] || { echo "error: --src needs a file" >&2; exit 2; }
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
if [[ -z "$CC_BIN" ]] || ! command -v "$CC_BIN" >/dev/null 2>&1; then
    echo "error: no C compiler found (set CC or install cc/gcc/clang)" >&2
    exit 2
fi
[[ -f "$SRC" ]] || { echo "error: spotlight_walk.c not found: $SRC" >&2; exit 2; }
SRC="$(cd "$(dirname "$SRC")" && pwd -P)/$(basename "$SRC")"

mkdir -p "$PREFIX"
PREFIX="$(cd "$PREFIX" && pwd -P)"
OUT="$PREFIX/libspotlight_walk.so"

cleanup() {
    local rc=$?
    if [[ -n "${STAGE:-}" && -e "${STAGE:-}" ]]; then
        rm -f "$STAGE" 2>/dev/null || true
    fi
    if [[ "$AUTO_BUILD_DIR" -eq 1 && -n "${BUILD_DIR:-}" && -d "${BUILD_DIR:-}" ]]; then
        rm -rf "$BUILD_DIR" 2>/dev/null || true
    fi
    return "$rc"
}
trap cleanup EXIT

if [[ -z "$BUILD_DIR" ]]; then
    BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/macshell-spotlight-walk-build.XXXXXX")"
    AUTO_BUILD_DIR=1
else
    mkdir -p "$BUILD_DIR"
    BUILD_DIR="$(cd "$BUILD_DIR" && pwd -P)"
fi

if command -v flock >/dev/null 2>&1; then
    mkdir -p "$(dirname "$LOCK_FILE")"
    if [[ -L "$LOCK_FILE" ]]; then
        echo "error: refusing symlinked build lock: $LOCK_FILE" >&2
        exit 4
    fi
    exec 9>"$LOCK_FILE"
    if ! flock -w 30 9; then
        echo "error: timed out waiting for build lock: $LOCK_FILE" >&2
        exit 3
    fi
fi

SO_TMP="$BUILD_DIR/libspotlight_walk.so"
"$CC_BIN" -std=c99 -O2 -Wall -Wextra -Werror -shared -fPIC -o "$SO_TMP" "$SRC"

STAGE="$(mktemp "$PREFIX/.libspotlight_walk.so.XXXXXX")"
install -m 0755 "$SO_TMP" "$STAGE"
mv -f "$STAGE" "$OUT"
STAGE=""
echo "built native Spotlight walk helper: $OUT"
