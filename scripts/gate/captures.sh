#!/bin/bash
# The UI / FBO stacks of one gate phase, WIDTH at a time, inside the caller's gpu-job (all in one worker-job ticket).
# usage: captures.sh OUT BASEDIR WIDTH MEASURE NAME:MODE:new|base:LIGHT:RT ...
set -u
if [ "$#" -lt 4 ]; then
    echo "usage: ${0##*/} OUT BASEDIR WIDTH MEASURE NAME:MODE:new|base:LIGHT:RT ..." >&2
    exit 2
fi
case "$3" in
    ''|*[!0-9]*|0*) echo "${0##*/}: WIDTH must be a positive integer" >&2; exit 2 ;;
esac
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
OUT=$1 BASE=$2 WIDTH=$3 MEASURE=$4; shift 4
declare -A PIDS=()
rc=0
# SIGTERM: every stack cleans up after itself (awww first), wait for that
trap 'trap "" TERM INT HUP; kill -TERM "${!PIDS[@]}" 2> /dev/null; wait; exit 143' TERM INT HUP
reap() {
    local pid status
    wait -n -p pid "${!PIDS[@]}"; status=$?
    echo "${PIDS[$pid]} exit $status"
    [ "$status" = 0 ] || rc=1
    unset "PIDS[$pid]"
}
for spec in "$@"; do
    IFS=: read -r name mode rev light rt extra <<< "$spec"
    case "$name" in
        ''|.|..|*[!A-Za-z0-9_.-]*) echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2 ;;
    esac
    case "$mode" in ui|fbo) ;; *) echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2 ;; esac
    case "$rev" in new|base) ;; *) echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2 ;; esac
    case "$light" in 0|1) ;; *) echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2 ;; esac
    case "$rt" in true|false) ;; *) echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2 ;; esac
    [ -z "$extra" ] || { echo "${0##*/}: invalid capture spec: $spec" >&2; exit 2; }
    while [ "${#PIDS[@]}" -ge "$WIDTH" ]; do reap; done
    src=$ROOT/MacShell; [ "$rev" = new ] || src=$BASE/MacShell
    mkdir -p "$OUT/$name"
    GATE_MODE=$mode GATE_OUT=$OUT/$name GATE_MEASURE=$MEASURE LIGHT=$light FBO_RT=$rt \
        "$HERE/stack.sh" "$src" > "$OUT/$name.log" 2>&1 &
    PIDS[$!]=$name
done
while [ "${#PIDS[@]}" -gt 0 ]; do reap; done
exit $rc
