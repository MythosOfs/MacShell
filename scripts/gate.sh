#!/bin/bash
# The MacShell release gate. Functional jobs run side by side, then every timing figure in one quiet ticket.
# usage: scripts/gate.sh --out DIR [--baseline-ref REF (default main)] [--e2e-runs 1|2 (2 if the E2E harness changed)]
# GATE_MEASURE_KIND=e2e: the timing series takes normal slots instead of a quiet host (timings are then only good against the baseline).
# Every job queues itself in worker-job, so do not wrap this script in worker-job. Exit 0 = all green.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd); G=$ROOT/scripts/gate
usage() { echo "usage: scripts/gate.sh --out DIR [--baseline-ref REF] [--e2e-runs 1|2]" >&2; exit 2; }
OUT="" REF=main E2E_RUNS=1
while [ $# -gt 0 ]; do
    case "$1" in
        --out) [ $# -ge 2 ] || usage; OUT=$2; shift 2 ;;
        --baseline-ref) [ $# -ge 2 ] || usage; REF=$2; shift 2 ;;
        --e2e-runs) [ $# -ge 2 ] || usage; E2E_RUNS=$2; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$OUT" ] || usage
case "$E2E_RUNS" in 1 | 2) ;; *) usage ;; esac
export MACSHELL_STRICT_TIMING=1
[ ! -e "${WORKER_JOB_TICKET:-}" ] || { echo "gate.sh queues its own jobs, do not run it inside worker-job" >&2; exit 2; }
command -v worker-job > /dev/null || { echo "missing: worker-job" >&2; exit 2; }
REF=$(git -C "$ROOT" rev-parse --verify "$REF^{commit}") || exit 2
mkdir -p "$OUT" && OUT=$(cd "$OUT" && pwd) || exit 2
[ -z "$(ls -A "$OUT")" ] || { echo "--out must be empty: $OUT" >&2; exit 2; }

# the comparison tree lives until the very end, also when the run is interrupted
BASE=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/msh-gate-base.XXXXXX") || exit 2
PIDS=()
cleanup() {
    trap '' TERM INT HUP      # a second signal must not cut the cleanup short
    if [ "${#PIDS[@]}" -gt 0 ]; then kill -TERM "${PIDS[@]}" 2> /dev/null; wait 2> /dev/null; fi
    rm -rf "$BASE"
}
trap cleanup EXIT
trap 'trap "" TERM INT HUP; exit 143' TERM INT HUP
git -C "$ROOT" archive "$REF" -- install.sh MacShell shared MacLock | tar -x -C "$BASE" || exit 2

T0=$SECONDS rc=0
note() { echo "[$(date +%T) +$((SECONDS - T0))s load=$(cut -d' ' -f1 /proc/loadavg)] $*" | tee -a "$OUT/progress.txt"; }
declare -A NAME=()
start() { # name command...
    local name=$1; shift
    (cd "$ROOT" && exec "$@") > "$OUT/$name.log" 2>&1 &
    PIDS+=($!); NAME[$!]=$name; note "start $name"
}
collect() {
    local pid status
    while [ "${#PIDS[@]}" -gt 0 ]; do
        wait -n -p pid "${PIDS[@]}"; status=$?
        note "done ${NAME[$pid]} exit $status"
        [ "$status" = 0 ] || rc=1
        local left=() p
        for p in "${PIDS[@]}"; do [ "$p" = "$pid" ] || left+=("$p"); done
        PIDS=(${left[@]+"${left[@]}"})
    done
}

# 1) functional: check.sh, E2E and the screenshot stacks next to each other, never quiet
room=$(gpu-job status --json | python3 -I -c 'import json,sys; print(json.load(sys.stdin)["gpu"]["vram_room_gib"])') || room=0
WIDTH=$(python3 -I -c 'import sys; print(max(1, min(6, int(float(sys.argv[1]) / 0.6))))' "$room")
[ "$WIDTH" = 6 ] || note "WARNING: throttled to $WIDTH of 6 capture stacks, only $room GiB VRAM free for them"
VRAM=$(python3 -I -c 'import sys; print(f"{int(sys.argv[1]) * 0.6:g}")' "$WIDTH")
start check bash scripts/check.sh
for i in $(seq "$E2E_RUNS"); do
    start "e2e-run$i" python3 -I tests/e2e_interactive_hyprland.py --out "$OUT/e2e-out$i" --keep "$OUT/e2e-run$i" --json "$OUT/e2e-run$i.json"
done
start captures worker-job --kind e2e --gpu shared --class light --vram-gib "$VRAM" --cpu-slots 4 --label macshell-gate-captures --wait 7200 -- \
    "$G/captures.sh" "$OUT/captures" "$BASE" "$WIDTH" 0 \
    ui-new-dark:ui:new:0:false ui-new-light:ui:new:1:false ui-base-dark:ui:base:0:false ui-base-light:ui:base:1:false \
    fbo-new-off:fbo:new:0:false fbo-new-rt:fbo:new:0:true fbo-base-off:fbo:base:0:false fbo-base-rt:fbo:base:0:true
collect
if command -v chief-preflight > /dev/null; then
    start reward-scan chief-preflight reward-scan --repo "$ROOT" --base "$REF"
    collect
fi

# 2) measurements: one quiet ticket for the whole series; pointless if something above is broken
if [ "$rc" = 0 ]; then
    start measure worker-job --kind "${GATE_MEASURE_KIND:-bench}" --gpu shared --class light --vram-gib 2 --label macshell-gate-measure --wait 7200 --run-timeout 7200 -- \
        "$G/measure.sh" "$OUT" "$BASE" "$REF"
    collect
else
    note "functional phase failed: measurements skipped"
fi

# 3) the names every gate has to produce
missing=0
while read -r kind file; do
    case "$kind" in
        e2e) dirs="e2e-out1/screenshots" ;;
        ui) dirs="captures/ui-new-dark captures/ui-new-light captures/ui-base-dark captures/ui-base-light" ;;
        fbo) dirs="captures/fbo-new-off captures/fbo-new-rt captures/fbo-base-off captures/fbo-base-rt" ;;
    esac
    for d in $dirs; do [ -e "$OUT/$d/$file" ] || { echo "missing artifact: $d/$file" >> "$OUT/missing.txt"; missing=$((missing + 1)); }; done
done < "$G/artifacts.txt"
[ "$missing" = 0 ] || { note "$missing artifacts missing, see missing.txt"; rc=1; }
note "GATE $([ "$rc" = 0 ] && echo PASS || echo FAIL) after $((SECONDS - T0)) s"
exit $rc
