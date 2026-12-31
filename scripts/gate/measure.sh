#!/bin/bash
# Every timing figure of a gate, run inside ONE quiet worker-job ticket (gate.sh starts it).
# usage: measure.sh OUT BASEDIR BASEREF
set -u
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
OUT=$1 BASE=$2 REF=$3
export MACSHELL_STRICT_TIMING=1
rc=0 CHILD=""
trap 'trap "" TERM INT HUP; [ -z "$CHILD" ] || { kill -TERM "$CHILD" 2> /dev/null; wait "$CHILD"; }; exit 143' TERM INT HUP
run() { "$@" & CHILD=$!; wait "$CHILD"; local s=$?; CHILD=""; [ "$s" = 0 ] || { echo "FAILED ($s): $*"; rc=1; }; }
run_to() {
    local out=$1 log=$2; shift 2
    "$@" > "$out" 2> "$log" & CHILD=$!
    wait "$CHILD"; local s=$?; CHILD=""
    [ "$s" = 0 ] || { echo "FAILED ($s): $*"; rc=1; }
}

mkdir -p "$OUT/bench" "$OUT/measure"
run python3 -I "$ROOT/tests/e2e_interactive_hyprland.py" --bench-ui 7 --compare-baseline "$REF" \
    --out "$OUT/bench" --json "$OUT/bench/bench.json"
for i in 1 2 3; do
    for rev in new base; do
        tree=$ROOT; [ "$rev" = new ] || tree=$BASE
        run_to "$OUT/bench/backend-$rev-$i.json" "$OUT/bench/backend-$rev-$i.log" \
            python3 -I -B "$HERE/backend.py" "$tree"
    done
done
run "$HERE/captures.sh" "$OUT/measure" "$BASE" 1 1 \
    fbo-new-off:fbo:new:0:false fbo-new-rt:fbo:new:0:true fbo-base-off:fbo:base:0:false fbo-base-rt:fbo:base:0:true \
    ui-new-dark:ui:new:0:false ui-base-dark:ui:base:0:false
exit $rc
