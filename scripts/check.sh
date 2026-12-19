#!/usr/bin/env bash
# Read-only verification gate for MacShell. Run from anywhere: bash scripts/check.sh [--strict]
# --strict (or MACSHELL_STRICT=1) turns "tool not installed" skips into failures, for CI.
cd "$(dirname "$0")/.." || exit 1
fail=0
strict=0
for arg in "$@"; do
    case "$arg" in
        --strict) strict=1 ;;
        -h | --help)
            echo "usage: ${0##*/} [--strict]"
            exit 0
            ;;
        *)
            echo "unknown argument: $arg" >&2
            echo "usage: ${0##*/} [--strict]" >&2
            exit 2
            ;;
    esac
done
[ "${MACSHELL_STRICT:-0}" = 1 ] && strict=1
# No check may reach the live session: a test that needs a display starts its own private headless compositor
# (tests/test_wpclip_qt6.py, the opt-in E2E suites), so the live display/compositor handles are dropped for every step.
unset WAYLAND_DISPLAY DISPLAY HYPRLAND_INSTANCE_SIGNATURE SWAYSOCK
export MACSHELL_GATE=1
step() { printf '\n== %s\n' "$1"; }
run() { "$@" || { echo "FAILED: $*"; fail=1; }; }
# A missing tool is a visible local skip, but a hard failure under --strict.
require_tool() {
    if [ "$strict" = 1 ]; then
        echo "FAILED: required tool missing: $1 (strict mode)"
        fail=1
    else
        echo "skipped: $1 not installed (use --strict / MACSHELL_STRICT=1 to require it)"
    fi
}
work=$(mktemp -d)
list_file=$work/list
smoke_dir=$work/smoke
mkdir "$smoke_dir"
job_pids=()
low_pids=()
bg_pids=()
cleaned=0
# Stop only this gate's own child jobs (never signal process group zero: it may hold the live session).
cleanup() {
    [ "$cleaned" = 1 ] && return
    cleaned=1
    trap - EXIT INT TERM
    local pid
    # Stop the scheduler first so it cannot start another job while the recorded jobs are reaped.
    if [ -n "${sched:-}" ]; then
        kill -TERM -- "$sched" 2>/dev/null || true
        wait "$sched" 2>/dev/null || true
    fi
    for pid in "${job_pids[@]}" "${low_pids[@]}"; do
        [ -n "$pid" ] && [ "$pid" != "${sched:-}" ] || continue
        kill -TERM -- "-$pid" 2>/dev/null || kill -TERM -- "$pid" 2>/dev/null || true
    done
    if [ -f "$work/jobpids" ]; then
        while IFS= read -r pid; do
            [ -n "$pid" ] || continue
            kill -TERM -- "-$pid" 2>/dev/null || kill -TERM -- "$pid" 2>/dev/null || true
        done < "$work/jobpids"
    fi
    for pid in "${bg_pids[@]}"; do
        kill -TERM -- "$pid" 2>/dev/null || true
    done
    wait 2>/dev/null || true
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

# Node tests and python test modules run as parallel jobs from the start, next to the static checks below; their logs
# are printed in a fixed order in the "node tests" / "python tests" steps. Each job gets its own short TMPDIR (tests put
# Wayland sockets below it; test_desktop_watch's sway stack fails from ~50 chars on). MACSHELL_TEST_JOBS caps the
# parallelism (default nproc; BLAS/OpenMP threads are pinned to 1 so parallel jobs do not oversubscribe). Slowest jobs of the last run start first; their times live in the git dir.
njobs=${MACSHELL_TEST_JOBS:-$(nproc)}
case "$njobs" in '' | *[!0-9]* | 0*) echo "MACSHELL_TEST_JOBS must be a positive integer" >&2; exit 2 ;; esac
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
node_tests=(tests/test_*.mjs)
py_mods=(tests/test*.py)
times_file=$(git rev-parse --git-path macshell-check-times 2>/dev/null)
mkdir "$work/jobs" "$work/args"
# A job name says what runs: node-<file> is a node test, py-<file> one python module through the same discover root
# that one serial discover uses, so its imports behave the same, pym-<id> one class/method, pyb-<label> a same-module
# batch of fast tests (args in $work/args/<name>) so fast methods do not pay dozens of extra Python startups.
# Each job runs in its own session (`setsid`) and its PID is recorded, so a signal can reap the whole job tree without
# touching the caller's process group. Every test still runs exactly once: the summed "Ran N" is checked against one
# discover below. A module that cannot be listed falls back to one whole-module job.
split_mods="test_hillclimb_wave19_glass_shaders test_shell_hardening test_hillclimb_wave11_ai_daemons test_hillclimb_wave13_install_greeter test_ai_wave6_stt test_ai3_wave1_zerofork_search test_live_transcribe test_item523_ai_daemons test_hillclimb_wave8_9_22_macbar test_ai_wave7_search_ocr test_hillclimb_wave15_widgets test_ai_wave345_gpu_server test_desktop_watch test_quickshell_capture_fix test_glass_keep test_iphone_hid_ctl test_hillclimb_wave21_contrib test_uxplay_ctl test_repo_invariants test_screenshot_search"
# Micro-latency-sensitive tests run strictly alone (1 job at a time) AFTER all static checks, the main pool, and STT
# have finished, so CPU contention never causes timing flakes without relaxing any threshold.
is_quiet_job() {
    case "$1" in
        node-test_hillclimb_wave16_eco_writing.mjs|\
        pym-test_ai3_wave1_zerofork_search.WarmLatencyBenchmarkTests|\
        pym-test_ai3_wave1_zerofork_search.HyprlandSocketAndSwrTests|\
        py-test_ai3_wave1_zerofork_search.py) return 0 ;;
    esac
    return 1
}
# Multi-threaded STT latency test (10-thread transcribe-cli) starts only once all static checks finish and the main
# pool has drained to <=3 active stragglers (<=13 threads on 16-thread CPUs; 0 stragglers on <=4-core hosts), so its
# Stop->Text p95 < 2 s phase runs on an uncontested CPU.
is_stt_job() {
    case "$1" in
        pym-test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests|\
        py-test_ai_wave6_stt.py) return 0 ;;
    esac
    return 1
}
# Near-zero-CPU sleep-bound tests (waiting on timers, poll intervals or lock timeouts; <=0.20 CPU/wall) start at t=0
# when njobs > 1 so they do not hold CPU worker slots idle in the main pool.
is_low_cpu_job() {
    case "$1" in
        pym-test_desktop_watch.DesktopWatchTests.test_watcher_retry_backs_off_and_stops_when_inactive|\
        pym-test_desktop_watch.DesktopWatchTests.test_watcher_comes_back_after_desktop_folder_is_deleted|\
        pym-test_quickshell_capture_fix.LauncherTest.test_readiness_matrix|\
        pym-test_quickshell_capture_fix.LauncherTest.test_rebuilds_when_packaged_qs_is_for_other_qt|\
        pym-test_hillclimb_wave13_install_greeter.StartAndVerifyTest|\
        pym-test_hillclimb_wave13_install_greeter.WallSupervisorEventTest|\
        pym-test_iphone_hid_ctl.IphoneHidCtl.test_busy_lock_still_reports_the_state|\
        pym-test_iphone_hid_ctl.IphoneHidCtl.test_bridge_that_never_gets_ready_is_stopped|\
        pym-test_uxplay_ctl.UxplayCtl.test_busy_lock_still_reports_the_state|\
        pyb-test_glass_keep-s1|\
        pyb-test_glass_keep-s2|\
        py-test_glass_keep.py|\
        pym-test_item523_ai_daemons.ClientIdleExit|\
        pym-test_item523_ai_daemons.ShellAiClient|\
        pym-test_hillclimb_wave11_ai_daemons.ShellAiIdleWakeups|\
        pym-test_hillclimb_wave11_ai_daemons.SSEFirstTokenTimeout|\
        py-test_hillclimb_wave10_clock_polkit.py|\
        py-test_sysmon_persistent.py|\
        py-test_hillclimb_wave7_shared_backdrop.py|\
        py-test_writing_tools.py|\
        py-test_transient_image_decode.py|\
        py-test_hillclimb_wave14_spotlight.py|\
        py-test_ai2_wave3_transcribe.py) return 0 ;;
    esac
    return 1
}
# Plan same-module splits into individual slow/pinned jobs + batched fast remainders (zero cross-module mixing).
plan_split() {
    PYTHONPATH=tests python3 -B -c 'import os, sys, unittest
def flat(s):
    for t in s:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t
args_dir, mod = sys.argv[1], sys.argv[2]
PINNED_METHODS = {
    "test_desktop_watch": {
        "test_desktop_watch.DesktopWatchTests.test_watcher_retry_backs_off_and_stops_when_inactive",
        "test_desktop_watch.DesktopWatchTests.test_watcher_comes_back_after_desktop_folder_is_deleted",
    },
    "test_quickshell_capture_fix": {
        "test_quickshell_capture_fix.LauncherTest.test_readiness_matrix",
        "test_quickshell_capture_fix.LauncherTest.test_rebuilds_when_packaged_qs_is_for_other_qt",
    },
    "test_iphone_hid_ctl": {
        "test_iphone_hid_ctl.IphoneHidCtl.test_busy_lock_still_reports_the_state",
        "test_iphone_hid_ctl.IphoneHidCtl.test_bridge_that_never_gets_ready_is_stopped",
    },
    "test_uxplay_ctl": {
        "test_uxplay_ctl.UxplayCtl.test_busy_lock_still_reports_the_state",
    },
    "test_hillclimb_wave21_contrib": {
        "test_hillclimb_wave21_contrib.TermglassWave21Test.test_cmake_plugin_build_when_hyprland_headers_present",
        "test_hillclimb_wave21_contrib.TermglassWave21Test.test_cpp_damage_pixel_identity_and_regex_cache",
    },
    "test_repo_invariants": {
        "test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated",
        "test_repo_invariants.RepoInvariantsTest.test_qml_isolation_counterexample_corpus_and_positive_rule",
    },
}
PINNED_CLASSES = {
    "test_hillclimb_wave19_glass_shaders": {
        "test_hillclimb_wave19_glass_shaders.GlassRenderTests",
        "test_hillclimb_wave19_glass_shaders.CornerBorderRenderTests",
    },
    "test_shell_hardening": {
        "test_shell_hardening.TerminalGlassInstallTest",
    },
    "test_hillclimb_wave11_ai_daemons": {
        "test_hillclimb_wave11_ai_daemons.ShellAiIdleWakeups",
        "test_hillclimb_wave11_ai_daemons.SSEFirstTokenTimeout",
    },
    "test_hillclimb_wave13_install_greeter": {
        "test_hillclimb_wave13_install_greeter.StartAndVerifyTest",
        "test_hillclimb_wave13_install_greeter.WallSupervisorEventTest",
    },
    "test_ai_wave6_stt": {
        "test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests",
    },
    "test_item523_ai_daemons": {
        "test_item523_ai_daemons.ClientIdleExit",
        "test_item523_ai_daemons.ShellAiClient",
    },
    "test_hillclimb_wave8_9_22_macbar": {
        "test_hillclimb_wave8_9_22_macbar.ToneProbeGoldenTest",
    },
    "test_live_transcribe": {
        "test_live_transcribe.RealTranscribeTests",
    },
}
QUIET_CLASSES = {
    "test_ai3_wave1_zerofork_search": {
        "test_ai3_wave1_zerofork_search.HyprlandSocketAndSwrTests",
        "test_ai3_wave1_zerofork_search.WarmLatencyBenchmarkTests",
    },
}
SHARD_COUNT = {
    "test_screenshot_search": (3, True),
    "test_glass_keep": (2, True),
    "test_ai_wave7_search_ocr": (2, False),
    "test_hillclimb_wave15_widgets": (2, False),
    "test_ai_wave345_gpu_server": (2, False),
}
def emit_batch(label, items):
    if not items:
        return
    if len(items) == 1:
        print("pym-" + items[0])
        return
    name = "pyb-" + label
    with open(os.path.join(args_dir, name), "w") as fh:
        fh.write("\n".join(items) + "\n")
    print(name)
try:
    ids = [t.id() for t in flat(unittest.defaultTestLoader.loadTestsFromName(mod))]
    if not ids or any(i.startswith("unittest.loader.") for i in ids):
        raise ImportError(mod)
    if mod in PINNED_METHODS:
        pinned = PINNED_METHODS[mod]
        rest = []
        for i in ids:
            if i in pinned:
                print("pym-" + i)
            else:
                rest.append(i)
        emit_batch(mod + "-rest", rest)
    elif mod in QUIET_CLASSES:
        qset = QUIET_CLASSES[mod]
        classes = list(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids))
        for c in classes:
            if c in qset:
                print("pym-" + c)
        emit_batch(mod + "-rest", [c for c in classes if c not in qset])
    elif mod in PINNED_CLASSES:
        pset = PINNED_CLASSES[mod]
        classes = list(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids))
        rest = []
        for c in classes:
            if c in pset:
                print("pym-" + c)
            else:
                rest.append(c)
        emit_batch(mod + "-rest", rest)
    elif mod in SHARD_COUNT:
        k, by_method = SHARD_COUNT[mod]
        classes = list(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids))
        units = ids if (by_method or len(classes) < k) else classes
        for s in range(k):
            emit_batch(f"{mod}-s{s+1}", units[s::k])
    else:
        print("py-" + mod + ".py")
except BaseException:
    print("py-" + mod + ".py")' "$@" 2>/dev/null
}
run_one_job() {
    local name=$1 slot=$2
    mkdir "$work/$slot"
    setsid bash -c '
        name=$1; work=$2; slot=$3
        start=${EPOCHREALTIME/[!0-9]/}
        case "$name" in
            node-*) TMPDIR="$work/$slot" timeout 300 node -- "tests/${name#node-}" ;;
            py-*) TMPDIR="$work/$slot" python3 -B -m unittest discover -s tests -p "${name#py-}" -v ;;
            pym-*) TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B -m unittest -v "${name#pym-}" ;;
            pyb-*)
                mapfile -t ids < "$work/args/$name"
                TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B -m unittest -v "${ids[@]}"
                ;;
        esac
        rc=$?
        echo "$rc" > "$work/jobs/$name.rc"
        echo "$start ${EPOCHREALTIME/[!0-9]/} $name" > "$work/jobs/$name.time"
        exit "$rc"
    ' _ "$name" "$work" "$slot" > "$work/jobs/$name.log" 2>&1 &
    printf '%s\n' "$!" >> "$work/jobpids"
    last_job_pid=$!
}
{
    command -v node >/dev/null && for t in "${node_tests[@]}"; do echo "node-${t##*/}"; done
    for m in "${py_mods[@]}"; do
        m=${m##*/}
        case " $split_mods " in *" ${m%.py} "*) continue ;; esac
        echo "py-$m"
    done
    # one lister process per module, in parallel (importing the big modules is not free)
    mkdir "$work/split"
    for m in $split_mods; do plan_split "$work/args" "$m" > "$work/split/$m" & done
    wait
    cat "$work"/split/*
} | LC_ALL=C sort > "$work/joblist"
# Partition into main parallel pool, low-CPU sleep-bound jobs (when njobs > 1), STT drain job, and micro-latency quiet tail.
: > "$work/main_list"
: > "$work/quiet_order"
: > "$work/stt_order"
: > "$work/low_order"
while IFS= read -r name; do
    if is_quiet_job "$name"; then
        printf '%s\n' "$name" >> "$work/quiet_order"
    elif is_stt_job "$name"; then
        printf '%s\n' "$name" >> "$work/stt_order"
    elif [ "$njobs" -gt 1 ] && is_low_cpu_job "$name"; then
        printf '%s\n' "$name" >> "$work/low_order"
    else
        printf '%s\n' "$name" >> "$work/main_list"
    fi
done < "$work/joblist"
# Jobs without a recorded time (new ones) count as slowest.
awk 'NR == FNR { t[$2] = $1; next } { print (($0 in t) ? t[$0] : 1e9), $0 }' \
    "${times_file:-/dev/null}" "$work/main_list" 2>/dev/null | sort -s -k1,1gr | cut -d' ' -f2- > "$work/order"
[ -s "$work/order" ] || cp "$work/main_list" "$work/order"
# Start near-zero-CPU timer sleepers at t=0 so their wall clocks overlap the main pool and quiet tail.
ln=0
while IFS= read -r name; do
    [ -n "$name" ] || continue
    ln=$((ln + 1))
    run_one_job "$name" "l$ln"
    low_pids+=("$last_job_pid")
done < "$work/low_order"
mkdir "$work/bg"
# show_job <name> <label>: print a finished job's log; a non-zero or missing exit code fails the gate.
show_job() {
    cat -- "$work/jobs/$1.log"
    if [ -r "$work/jobs/$1.rc" ]; then
        IFS= read -r rc < "$work/jobs/$1.rc"
    else
        rc=missing
    fi
    [ "$rc" = 0 ] || { echo "FAILED: $2 (exit $rc)"; fail=1; }
}

# The slow static checks (shellcheck, qmllint, qml smoke, js syntax) run in the background from here on, each in its
# own subshell with its own list file; their output is printed under the usual step header, a non-zero exit fails.
bg_start() {
    local name=$1
    : > "$work/bg/$name.run"
    (
        fail=0
        list_file=$work/bg/$name.list
        "bg_$name"
        rm -f -- "$work/bg/$name.run"
        exit "$fail"
    ) > "$work/bg/$name.out" 2>&1 &
    bg_pids+=("$!")
    eval "bg_pid_$name=\$!"
}
bg_show() {
    local v="bg_pid_$1"
    wait "${!v}"
    [ "$?" = 0 ] || fail=1
    cat -- "$work/bg/$1.out"
}
bg_shellcheck() {
if command -v shellcheck >/dev/null; then
    # The excludes are pre-existing W-level findings in Batch-1/2 files (installer/update, assets, greeter, lock,
    # setwall); fixing them belongs to those batches so they are pinned here instead of failing every gate run.
    # New W-level findings in any other code already fail.
    # Round-robin shard across up to 4 workers when njobs >= 4 so shellcheck finishes in ~2.5 s instead of ~7.4 s.
    local sc_dir="$work/bg/sc" k=1 i=0 s
    mkdir -p "$sc_dir"
    [ "$njobs" -ge 4 ] && k=4
    local sc_all=()
    # shellcheck disable=SC2206 # sh_files is an intentional glob list
    sc_all=($sh_files)
    if [ "$k" -eq 1 ] || [ "${#sc_all[@]}" -lt "$k" ]; then
        run shellcheck -S warning \
            --exclude=SC2010,SC2034,SC2046,SC2088,SC2115,SC2164,SC2174,SC2336,SC2337 \
            -- "${sc_all[@]}"
    else
        local sc_pids=()
        for ((s = 0; s < k; s++)); do
            local chunk=()
            for ((i = s; i < ${#sc_all[@]}; i += k)); do
                chunk+=("${sc_all[i]}")
            done
            : > "$work/bg/sc.$s.run"
            (
                shellcheck -S warning \
                    --exclude=SC2010,SC2034,SC2046,SC2088,SC2115,SC2164,SC2174,SC2336,SC2337 \
                    -- "${chunk[@]}"
                rc=$?
                rm -f -- "$work/bg/sc.$s.run"
                exit "$rc"
            ) > "$sc_dir/out.$s" 2>&1 &
            sc_pids+=("$!")
        done
        rm -f -- "$work/bg/shellcheck.run"
        for ((s = 0; s < k; s++)); do
            if ! wait "${sc_pids[s]}"; then
                cat -- "$sc_dir/out.$s"
                echo "FAILED: shellcheck shard $s"
                fail=1
            else
                [ -s "$sc_dir/out.$s" ] && cat -- "$sc_dir/out.$s"
            fi
        done
    fi
else
    require_tool shellcheck
fi

}
bg_qmllint() {
qmllint=/usr/lib/qt6/bin/qmllint
[ -x "$qmllint" ] || qmllint=$(command -v qmllint)
if [ -n "$qmllint" ]; then
    if ! git ls-files -z --cached --others --exclude-standard -- '*.qml' > "$list_file"; then
        echo "FAILED: git ls-files '*.qml'"
        fail=1
    else
        mapfile -d '' -t qml_files < "$list_file"
        if [ "${#qml_files[@]}" -gt 0 ]; then
            for f in "${qml_files[@]}"; do
                if [ ! -r "$f" ]; then
                    echo "FAILED: unreadable QML file: $f"
                    fail=1
                fi
            done
            # Type categories are reported instead of disabled (missing-property/incompatible-type used to slip through
            # silently). Remaining hits are listed; hard errors and id-shadows-member still fail the gate.
            # Sort QML files largest-first (MacBar.qml, MacDock.qml, ...) and deal round-robin across shards for balance.
            local ql_dir="$work/bg/ql" k=1 s i rc=0 out=""
            mkdir -p "$ql_dir"
            [ "$njobs" -ge 6 ] && [ "${#qml_files[@]}" -ge 6 ] && k=6
            [ "$k" -eq 1 ] && [ "$njobs" -ge 4 ] && [ "${#qml_files[@]}" -ge 4 ] && k=4
            local qml_sorted=()
            mapfile -t qml_sorted < <(stat -c '%s %n' -- "${qml_files[@]}" 2>/dev/null | sort -rn | cut -d' ' -f2-)
            [ "${#qml_sorted[@]}" -eq "${#qml_files[@]}" ] || qml_sorted=("${qml_files[@]}")
            local ql_pids=()
            for ((s = 0; s < k; s++)); do
                local chunk=()
                for ((i = s; i < ${#qml_sorted[@]}; i += k)); do
                    chunk+=("${qml_sorted[i]}")
                done
                : > "$work/bg/ql.$s.run"
                (
                    "$qmllint" -I /usr/lib/qt6/qml --unqualified disable --missing-property warning \
                        --missing-type warning --import disable --unused-imports disable \
                        --attached-property-reuse disable --unresolved-type warning \
                        --block-scope-var-declaration disable --incompatible-type warning \
                        -- "${chunk[@]}"
                    rc=$?
                    rm -f -- "$work/bg/ql.$s.run"
                    exit "$rc"
                ) > "$ql_dir/out.$s" 2>&1 &
                ql_pids+=("$!")
            done
            rm -f -- "$work/bg/qmllint.run"
            for ((s = 0; s < k; s++)); do
                if ! wait "${ql_pids[s]}"; then
                    rc=$?
                fi
            done
            out=$(cat -- "$ql_dir"/out.*)
            if [ "$rc" -ne 0 ]; then
                printf '%s\n' "$out"
                echo "FAILED: qmllint exited with $rc"
                fail=1
            elif printf '%s\n' "$out" | grep -qE '^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'; then
                printf '%s\n' "$out" | grep -E -A3 '^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'
                fail=1
            fi
            # Plan 002 fixed the only id-shadows-member; keep it locked out.
            if printf '%s\n' "$out" | grep -q '\[id-shadows-member\]'; then
                printf '%s\n' "$out" | grep -B2 -A3 '\[id-shadows-member\]'
                fail=1
            fi
            types=$(printf '%s\n' "$out" | grep -oE '\[(missing-property|missing-type|unresolved-type|incompatible-type)\]' | sort | uniq -c | tr '\n' ' ')
            [ -n "$types" ] && echo "reported (non-fatal, file-level qmllint disable is the follow-up): $types"
        fi
    fi
else
    require_tool qmllint
fi

}
bg_smoke() {
qml_rt=""
if command -v qml6 >/dev/null 2>&1; then
    qml_rt=$(command -v qml6)
elif [ -x /usr/lib/qt6/bin/qml ]; then
    qml_rt=/usr/lib/qt6/bin/qml
elif command -v qml >/dev/null 2>&1; then
    qml_rt=$(command -v qml)
fi
if [ -n "$qml_rt" ]; then
    run timeout 30 python3 -B tests/qml_runtime_smoke.py --qml "$qml_rt" --tmp "$smoke_dir"
else
    require_tool qml6
fi

}
bg_js() {
js_tmp=$work/js_tmp
mkdir -p "$js_tmp"
if command -v node >/dev/null; then
    if git ls-files -z --cached --others --exclude-standard -- '*.js' > "$list_file"; then
        while IFS= read -r -d '' f; do
            # QML JS modules use `.pragma library|singleton` and `.import "x" as Y`, neither is valid to node; strip both.
            sed -E 's/^[[:space:]]*\.(pragma|import)[[:space:]]+.*$//' -- "$f" > "$js_tmp/check.js"
            run node --check -- "$js_tmp/check.js"
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.js'"
        fail=1
    fi
else
    require_tool node
fi

}

# Shell scripts, split by shebang.
sh_files="install.sh MacShell/macshell-update MacShell/assets/*.sh MacGreeter/*.sh MacGreeter/macshell-greeter* MacLock/*.sh hypr-macshell/scripts/*.sh scripts/check.sh scripts/sync-shared.sh contrib/quickshell-capture-fix/manage contrib/hypr-terminal-glass/macshell-glass-plugin contrib/helium-tab-mixer/install-native-host.sh tests/e2e/*.sh"

bg_start shellcheck
bg_start qmllint
bg_start smoke
bg_start js
# Main parallel test pool with CPU-budget reservation:
# - While sharded static checks (qmllint x4, shellcheck x4, smoke, js) run (~3-4 s), main pool caps to stt_allow
#   (njobs - 10 = 6 on 16-thread hosts) so static checks + top 6 longest jobs fill all 16 threads without oversubscribing.
# - On >=12-thread hosts, the instant static checks finish, the 10-thread STT suite launches right alongside those
#   stt_allow (6) jobs (10 + 6 = 16 == njobs, exact thread-budget match), then expands to full njobs once STT finishes.
# - On smaller hosts (<12 threads), STT runs strictly alone after the main pool drains.
(
    bg_live() {
        local c=0 f
        for f in "$work"/bg/*.run; do [ -e "$f" ] && c=$((c + 1)); done
        echo "$c"
    }
    stt_allow=0
    if [ "$njobs" -ge 12 ]; then
        stt_allow=$((njobs - 10))
        [ "$stt_allow" -lt 2 ] && stt_allow=2
    fi
    stt_started=0
    stt_pid=""
    stt_name=""
    stt_done=0
    [ -s "$work/stt_order" ] || stt_done=1
    maybe_start_stt() {
        [ "$stt_done" = 1 ] && return 0
        if [ "$stt_started" = 1 ]; then
            if [ -f "$work/jobs/$stt_name.rc" ]; then
                wait "$stt_pid" 2>/dev/null || true
                stt_done=1
            fi
            return 0
        fi
        [ "$stt_allow" -gt 0 ] || return 0
        [ "$(bg_live)" -eq 0 ] || return 0
        local cur_jobs
        cur_jobs=$(jobs -rp | wc -l)
        [ "$cur_jobs" -le "$stt_allow" ] || return 0
        IFS= read -r stt_name < "$work/stt_order"
        [ -n "$stt_name" ] || { stt_done=1; return 0; }
        run_one_job "$stt_name" "s1"
        stt_pid=$last_job_pid
        stt_started=1
    }
    cap_now() {
        local bgl
        bgl=$(bg_live)
        if [ "$bgl" -gt 0 ]; then
            local b=$((njobs - bgl))
            [ "$b" -lt 1 ] && b=1
            echo "$b"
        elif [ "$stt_allow" -gt 0 ] && [ "$stt_done" = 0 ]; then
            echo "$stt_allow"
        else
            echo "$njobs"
        fi
    }
    n=0
    while IFS= read -r name; do
        [ -n "$name" ] || continue
        while :; do
            maybe_start_stt
            cur=$(jobs -rp | wc -l)
            # When stt_pid is running inside this subshell, exclude it from main-pool worker count.
            [ "$stt_started" = 1 ] && [ "$stt_done" = 0 ] && cur=$((cur - 1))
            cap=$(cap_now)
            [ "$cur" -lt "$cap" ] && break
            if [ "$stt_started" = 0 ] && [ "$stt_allow" -gt 0 ]; then
                sleep 0.1
            elif [ "$(jobs -rp | wc -l)" -gt 0 ]; then
                wait -n
            else
                sleep 0.05
            fi
        done
        n=$((n + 1))
        run_one_job "$name" "m$n"
    done < "$work/order"
    if [ "$stt_started" = 0 ] && [ "$stt_done" = 0 ]; then
        while [ "$(bg_live)" -gt 0 ] || [ "$(jobs -rp | wc -l)" -gt 0 ]; do
            if [ "$(jobs -rp | wc -l)" -gt 0 ]; then wait -n; else sleep 0.05; fi
        done
        sn=0
        while IFS= read -r name; do
            [ -n "$name" ] || continue
            sn=$((sn + 1))
            run_one_job "$name" "s$sn"
            wait "$last_job_pid" || true
        done < "$work/stt_order"
    fi
    wait
) &
sched=$!
job_pids=("$sched")

step "python syntax"
# Tracked + untracked *.py, plus extensionless helpers that carry a python shebang (e.g. mac-*-ctl),
# so a new helper is never silently exempt from the syntax gate.
# One python process parses every file (a fork per file was ~120 interpreter starts). Extensionless helpers are
# picked by their shebang line, the same test as `case $first in *python*)` had.
if git ls-files -z --cached --others --exclude-standard > "$list_file"; then
    run python3 -B -c 'import ast, os, sys
bad = 0
for f in open(sys.argv[1], "rb").read().decode("utf-8", "surrogateescape").split("\0"):
    if not f:
        continue
    if not f.endswith(".py"):
        if "." in os.path.basename(f) or not os.path.isfile(f):
            continue
        try:
            with open(f, "rb") as fh:
                first = fh.readline().decode("utf-8", "replace")
        except OSError:
            continue
        if "python" not in first:
            continue
    try:
        with open(f, encoding="utf-8") as fh:
            ast.parse(fh.read(), f)
    except (SyntaxError, ValueError, UnicodeDecodeError, OSError) as e:
        print("%s: %s" % (f, e))
        bad = 1
sys.exit(bad)' "$list_file"
else
    echo "FAILED: git ls-files"
    fail=1
fi

step "shell syntax"
for f in $sh_files; do
    case $(head -n 1 -- "$f") in
        '#!/bin/sh'*) run sh -n -- "$f" ;;
        *) run bash -n -- "$f" ;;
    esac
done

step "shellcheck (warnings and above)"
bg_show shellcheck

step "lua syntax"
if command -v luac >/dev/null; then
    if git ls-files -z --cached --others --exclude-standard -- '*.lua' > "$list_file"; then
        while IFS= read -r -d '' f; do
            run luac -p -- "$f"
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.lua'"
        fail=1
    fi
    if git ls-files -z --cached --others --exclude-standard -- '*.lua.in' > "$list_file"; then
        while IFS= read -r -d '' f; do
            run bash -c 'set -o pipefail; sed "s/@[A-Z0-9_]*@/stub/g" -- "$1" | luac -p -' _ "$f"
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.lua.in'"
        fail=1
    fi
else
    require_tool luac
fi

step "shared-file sync"
run bash scripts/sync-shared.sh --check

step "shader .qsb freshness"
# Every shipped .qsb is loaded as it is, so it must match a fresh build of its .frag / .vert. Compared after unpacking
# (a .qsb is a qCompress blob), so a different zlib build cannot make an unchanged shader look stale.
# A shader source without a .qsb, and a .qsb without a source, are both hard failures instead of a skip.
qsb=/usr/lib/qt6/bin/qsb
[ -x "$qsb" ] || qsb=$(command -v qsb)
if [ -n "$qsb" ]; then
    qsb_dir=$work/qsb
    mkdir -p "$qsb_dir"
    if git ls-files -z --cached --others --exclude-standard -- '*.frag' '*.vert' > "$list_file"; then
        # Each shader compiles in parallel; freshness comparison runs in one Python process afterwards.
        qn=0
        qsb_pids=()
        qsb_pairs=()
        while IFS= read -r -d '' f; do
            qn=$((qn + 1))
            if [ ! -f "$f.qsb" ]; then
                echo "FAILED: missing .qsb for $f (rebuild: qsb --qt6 -o $f.qsb $f)"
                fail=1
                continue
            fi
            fresh="$qsb_dir/fresh$qn.qsb"
            qsb_pairs+=("$f" "$fresh")
            (
                if ! "$qsb" --qt6 -o "$fresh" -- "$f" > /dev/null 2>&1; then
                    echo "FAILED: qsb could not compile $f"
                    exit 1
                fi
            ) > "$qsb_dir/out$qn" 2>&1 &
            qsb_pids+=("$!")
            if [ $((qn % 8)) -eq 0 ]; then
                for pid in "${qsb_pids[@]}"; do wait "$pid" || fail=1; done
                qsb_pids=()
            fi
        done < "$list_file"
        for pid in "${qsb_pids[@]}"; do wait "$pid" || fail=1; done
        qsb_pids=()
        for ((i = 1; i <= qn; i++)); do
            [ -s "$qsb_dir/out$i" ] && cat -- "$qsb_dir/out$i"
        done
        if [ "${#qsb_pairs[@]}" -gt 0 ]; then
            run python3 -I -c 'import os, sys, zlib
bad = 0
args = sys.argv[1:]
for i in range(0, len(args), 2):
    src, fresh = args[i], args[i + 1]
    shipped = src + ".qsb"
    if not os.path.isfile(fresh):
        bad = 1
        continue
    a = zlib.decompress(open(shipped, "rb").read()[4:])
    b = zlib.decompress(open(fresh, "rb").read()[4:])
    if a != b:
        print(f"stale: {shipped} (rebuild: qsb --qt6 -o {shipped} {src})")
        bad = 1
sys.exit(bad)' "${qsb_pairs[@]}"
        fi
    else
        echo "FAILED: git ls-files '*.frag' '*.vert'"
        fail=1
    fi
    # Orphaned .qsb (source renamed or removed) must not stay shipped silently.
    if git ls-files -z --cached --others --exclude-standard -- '*.qsb' > "$list_file"; then
        while IFS= read -r -d '' q; do
            [ -f "${q%.qsb}" ] || { echo "FAILED: orphaned .qsb without source: $q"; fail=1; }
        done < "$list_file"
    else
        echo "FAILED: git ls-files '*.qsb'"
        fail=1
    fi
else
    require_tool qsb
fi

step "qmllint (types reported, errors fail)"
bg_show qmllint

step "qml runtime smoke (headless)"
bg_show smoke

step "js syntax"
bg_show js

# The summed "Ran N" of all modules must equal what one discover loads, so no test is lost by the split.
py_expected=$(python3 -B -c 'import sys, unittest; print(unittest.defaultTestLoader.discover(sys.argv[1]).countTestCases())' tests 2>&1)
wait "$sched"
# Quiet tail: all static checks (qmllint, shellcheck, smoke, js, qsb), the heavy parallel pool, and STT have finished;
# run the micro-latency-sensitive jobs with at most 2 concurrent jobs (1 on njobs == 1) on an otherwise idle CPU.
(
    qcap=1
    [ "$njobs" -gt 1 ] && qcap=2
    qn=0
    while IFS= read -r name; do
        [ -n "$name" ] || continue
        while [ "$(jobs -rp | wc -l)" -ge "$qcap" ]; do wait -n; done
        qn=$((qn + 1))
        run_one_job "$name" "q$qn"
    done < "$work/quiet_order"
    wait
)
for pid in "${low_pids[@]}"; do
    wait "$pid" || true
done
[ -n "$times_file" ] && cat "$work"/jobs/*.time 2>/dev/null | awk '{ printf "%.1f %s\n", ($2 - $1) / 1e6, $3 }' > "$times_file.tmp" &&
    mv -f -- "$times_file.tmp" "$times_file"

step "node tests"
if command -v node >/dev/null; then
    for t in "${node_tests[@]}"; do
        show_job "node-${t##*/}" "timeout 300 node -- $t"
    done
else
    require_tool node
fi

step "python tests"
py_ran=0
py_jobs=0
py_logs=()
while IFS= read -r name; do
    case "$name" in py-* | pym-* | pyb-*) ;; *) continue ;; esac
    py_jobs=$((py_jobs + 1))
    show_job "$name" "python tests: ${name#py*-}"
    py_logs+=("$work/jobs/$name.log")
done < "$work/joblist"
if [ "${#py_logs[@]}" -gt 0 ]; then
    py_ran=$(awk '
        FNR == 1 { if (last != "") sum += last; last = 0 }
        /^Ran [0-9]+ tests? in / { last = $2 }
        END { print sum + last }
    ' "${py_logs[@]}")
fi
echo "python tests: ran $py_ran tests in $py_jobs jobs (discover loads $py_expected)"
if [ "$py_ran" != "$py_expected" ]; then
    echo "FAILED: python test count mismatch (ran $py_ran, expected $py_expected)"
    fail=1
fi

step "e2e (compositor)"
# The compositor suites need gpu-job and a private display, so they stay opt-in locally but are never a silent skip:
# MACSHELL_E2E=1 runs every tests/e2e/*.sh (helpers and the already-wired settings-scroll excluded); a missing gpu-job
# is an explicit FAILED there, and a visible SKIPPED line otherwise.
if [ "${MACSHELL_E2E:-0}" = 1 ]; then
    if ! command -v gpu-job >/dev/null && [ -z "${GPU_JOB_SUPERVISOR:-}" ]; then
        echo "FAILED: MACSHELL_E2E=1 but gpu-job is not installed"
        fail=1
    else
        for t in tests/e2e/*.sh; do
            case "$t" in
                *-inner.sh | tests/e2e/settings-scroll.sh) continue ;;
            esac
            case "$t" in
                tests/e2e/mission-control.sh) job=(gpu-job) ;;
                *) job=(gpu-job --shared) ;;
            esac
            if [ -n "${GPU_JOB_SUPERVISOR:-}" ]; then
                timeout 1800 bash "$t"
                rc=$?
            else
                timeout 1800 "${job[@]}" "$t"
                rc=$?
            fi
            if [ "$rc" -eq 77 ]; then
                echo "skipped: $t (prerequisites missing, exit 77)"
            elif [ "$rc" -ne 0 ]; then
                echo "FAILED: $t (exit $rc)"
                fail=1
            fi
        done
    fi
else
    echo "SKIPPED (not enabled): compositor E2E suite did not run; set MACSHELL_E2E=1 with gpu-job"
fi

step "rendered scroll/visibility check"
scroll_mode="${MACSHELL_RENDERED_SCROLL:-auto}"
[ "${MACSHELL_E2E:-0}" = 1 ] && [ "$scroll_mode" = auto ] && scroll_mode=1
scroll_reason=""
if [ "$scroll_mode" = 0 ]; then
    echo "skipped: disabled via MACSHELL_RENDERED_SCROLL=0"
elif [ "$scroll_mode" = 1 ]; then
    scroll_reason="forced via env"
else
    scroll_reason=$(python3 -B scripts/rendered-scroll-trigger.py)
    trig_rc=$?
    if [ "$trig_rc" -eq 1 ]; then
        scroll_reason=""
    elif [ "$trig_rc" -ne 0 ]; then
        echo "FAILED: scripts/rendered-scroll-trigger.py exited with $trig_rc"
        fail=1
        scroll_reason=""
    fi
fi
if [ -n "$scroll_reason" ]; then
    echo "triggered: $scroll_reason"
    if [ -n "${GPU_JOB_SUPERVISOR:-}" ]; then
        bash tests/e2e/settings-scroll.sh
        rc=$?
    elif command -v gpu-job >/dev/null; then
        gpu-job --shared tests/e2e/settings-scroll.sh
        rc=$?
    else
        echo "skipped: gpu-job not installed"
        rc=0
    fi
    if [ "$rc" -eq 77 ]; then
        echo "skipped: rendered scroll check prerequisites missing (exit 77)"
    elif [ "$rc" -ne 0 ]; then
        echo "FAILED: rendered scroll/visibility check (exit $rc)"
        fail=1
    fi
elif [ "$scroll_mode" != 0 ]; then
    echo "skipped: no FeatherBlur/ShaderEffectSource/layer.enabled changes (set MACSHELL_RENDERED_SCROLL=1 to force)"
fi

echo
[ "$fail" = 0 ] && echo "ALL CHECKS PASSED" || echo "CHECKS FAILED"
exit "$fail"
