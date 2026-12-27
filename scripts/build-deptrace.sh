#!/usr/bin/env bash
# R4-PERF-003: Build and content-addressably cache libdeptrace.so (LD_PRELOAD dependency shim).
# Prints the absolute path to the built .so on stdout.
set -euo pipefail

if [[ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ]]; then
    exit 0
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
src="$root/scripts/deptrace/deptrace.c"
[[ -f "$src" ]] || { echo "error: deptrace source not found: $src" >&2; exit 1; }

if ! command -v gcc >/dev/null 2>&1; then
    echo "error: gcc not found" >&2
    exit 1
fi

cache_base="${MACSHELL_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/macshell-check}"
out_dir="$cache_base/deptrace"
gcc_ver="$(gcc --version 2>/dev/null | head -n 1 || true)"
src_hash="$({ cat -- "$src"; printf '\n%s\n' "$gcc_ver"; cat -- "${BASH_SOURCE[0]}"; } | sha256sum | awk '{print $1}')"
out_so="$out_dir/libdeptrace-${src_hash}.so"

if [[ -L "$out_so" ]]; then
    echo "error: refusing symlinked cache entry: $out_so" >&2
    exit 4
fi

if [[ -f "$out_so" ]]; then
    printf '%s\n' "$out_so"
    exit 0
fi

mkdir -p "$out_dir"
lock_file="$out_dir/.build-${src_hash}.lock"
tmp_so="$out_dir/.tmp-libdeptrace-${src_hash}.$$.so"

cleanup() {
    local rc=$?
    rm -f -- "$tmp_so"
    return "$rc"
}
trap cleanup EXIT

if command -v flock >/dev/null 2>&1; then
    if [[ -L "$lock_file" ]]; then
        echo "error: refusing symlinked build lock: $lock_file" >&2
        exit 4
    fi
    exec 9>"$lock_file"
    flock 9
fi

# Re-check cache after acquiring lock so concurrent callers do not rebuild.
if [[ -L "$out_so" ]]; then
    echo "error: refusing symlinked cache entry: $out_so" >&2
    exit 4
fi
if [[ -f "$out_so" ]]; then
    printf '%s\n' "$out_so"
    exit 0
fi

gcc -O2 -shared -fPIC -Wall -Wextra -Wstack-usage=1024 -Werror=stack-usage=1024 -o "$tmp_so" "$src" -ldl -pthread
chmod 0755 "$tmp_so"
mv -f -- "$tmp_so" "$out_so"

printf '%s\n' "$out_so"
