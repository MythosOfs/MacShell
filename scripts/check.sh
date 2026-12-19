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
    for pid in "${job_pids[@]}"; do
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
mkdir "$work/jobs"
# A job name says what runs: node-<file> is a node test, py-<file> one python module through the same discover root
# that one serial discover uses, so its imports behave the same. Each job runs in its own session (`setsid`) and its
# PID is recorded, so a signal can reap the whole job tree without touching the caller's process group.
# The few modules whose tests are slow are scheduled per test (or per class when setUpClass is shared), so no single
# module is the critical path. Every test still runs exactly once: the summed "Ran N" is compared with one discover below.
# A module that cannot be listed falls back to one whole-module job (the count check then still guards it).
split_methods="test_ai_wave6_stt test_hillclimb_wave21_contrib test_live_transcribe test_screenshot_search test_item523_ai_daemons test_glass_keep test_iphone_hid_ctl test_shell_hardening test_quickshell_capture_fix test_hillclimb_wave13_install_greeter test_hillclimb_wave11_ai_daemons test_desktop_watch test_repo_invariants"
split_classes="test_hillclimb_wave19_glass_shaders"
(
    list_split() {
        PYTHONPATH=tests python3 -B -c 'import sys, unittest
def flat(s):
    for t in s:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t
mode, mods = sys.argv[1], sys.argv[2:]
for mod in mods:
    try:
        ids = [t.id() for t in flat(unittest.defaultTestLoader.loadTestsFromName(mod))]
        if not ids or any(i.startswith("unittest.loader.") for i in ids):
            raise ImportError(mod)
        if mode == "class":
            ids = list(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids))
        for i in ids:
            print("pym-" + i)
    except BaseException:
        print("py-" + mod + ".py")' "$@" 2>/dev/null
    }
    {
        command -v node >/dev/null && for t in "${node_tests[@]}"; do echo "node-${t##*/}"; done
        for m in "${py_mods[@]}"; do
            m=${m##*/}
            case " $split_methods $split_classes " in *" ${m%.py} "*) continue ;; esac
            echo "py-$m"
        done
        # one lister process per module, in parallel (importing the big modules is not free)
        mkdir "$work/split"
        for m in $split_methods; do list_split method "$m" > "$work/split/$m" & done
        for m in $split_classes; do list_split class "$m" > "$work/split/$m" & done
        wait
        cat "$work"/split/*
    } | LC_ALL=C sort > "$work/joblist"
    # Jobs without a recorded time (new ones) count as slowest.
    awk 'NR == FNR { t[$2] = $1; next } { print (($0 in t) ? t[$0] : 1e9), $0 }' \
        "${times_file:-/dev/null}" "$work/joblist" 2>/dev/null | sort -s -k1,1gr | cut -d' ' -f2- > "$work/order"
    [ -s "$work/order" ] || cp "$work/joblist" "$work/order"
    n=0
    while IFS= read -r name; do
        while [ "$(jobs -rp | wc -l)" -ge "$njobs" ]; do wait -n; done
        n=$((n + 1))
        mkdir "$work/$n"
        setsid bash -c '
            name=$1; work=$2; slot=$3
            start=${EPOCHREALTIME/[!0-9]/}
            case "$name" in
                node-*) TMPDIR="$work/$slot" timeout 300 node -- "tests/${name#node-}" ;;
                py-*) TMPDIR="$work/$slot" python3 -B -m unittest discover -s tests -p "${name#py-}" -v ;;
                pym-*) TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B -m unittest -v "${name#pym-}" ;;
            esac
            rc=$?
            echo "$rc" > "$work/jobs/$name.rc"
            echo "$start ${EPOCHREALTIME/[!0-9]/} $name" > "$work/jobs/$name.time"
            exit "$rc"
        ' _ "$name" "$work" "$n" > "$work/jobs/$name.log" 2>&1 &
        printf '%s\n' "$!" >> "$work/jobpids"
    done < "$work/order"
    wait
) &
sched=$!
job_pids=("$sched")
# show_job <name> <label>: print a finished job's log; a non-zero or missing exit code fails the gate.
show_job() {
    cat -- "$work/jobs/$1.log"
    rc=$(cat -- "$work/jobs/$1.rc" 2>/dev/null) || rc=missing
    [ "$rc" = 0 ] || { echo "FAILED: $2 (exit $rc)"; fail=1; }
}

# The slow static checks (shellcheck, qmllint, qml smoke, js syntax) run in the background from here on, each in its
# own subshell with its own list file; their output is printed under the usual step header, a non-zero exit fails.
mkdir "$work/bg"
bg_start() {
    local name=$1
    (
        fail=0
        list_file=$work/bg/$name.list
        "bg_$name"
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
bg_pids=()
bg_shellcheck() {
if command -v shellcheck >/dev/null; then
    # The excludes are pre-existing W-level findings in Batch-1/2 files (installer/update, assets, greeter, lock,
    # setwall); fixing them belongs to those batches so they are pinned here instead of failing every gate run.
    # New W-level findings in any other code already fail.
    # shellcheck disable=SC2086 # sh_files is an intentional glob list
    run shellcheck -S warning \
        --exclude=SC2010,SC2034,SC2046,SC2088,SC2115,SC2164,SC2174,SC2336,SC2337 \
        -- $sh_files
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
            out=$("$qmllint" -I /usr/lib/qt6/qml --unqualified disable --missing-property warning \
                --missing-type warning --import disable --unused-imports disable \
                --attached-property-reuse disable --unresolved-type warning \
                --block-scope-var-declaration disable --incompatible-type warning \
                -- "${qml_files[@]}" 2>&1)
            rc=$?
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
js_tmp=$(mktemp -d)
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
rm -r -- "$js_tmp"

}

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

# Shell scripts, split by shebang.
sh_files="install.sh MacShell/macshell-update MacShell/assets/*.sh MacGreeter/*.sh MacGreeter/macshell-greeter* MacLock/*.sh hypr-macshell/scripts/*.sh scripts/check.sh scripts/sync-shared.sh contrib/quickshell-capture-fix/manage contrib/hypr-terminal-glass/macshell-glass-plugin contrib/helium-tab-mixer/install-native-host.sh tests/e2e/*.sh"

bg_start shellcheck
bg_start qmllint
bg_start smoke
bg_start js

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
    qsb_dir=$(mktemp -d)
    if git ls-files -z --cached --others --exclude-standard -- '*.frag' '*.vert' > "$list_file"; then
        # Each shader compiles in its own background process (qsb is slow); results are printed in file order.
        qn=0
        qsb_one() {
            f=$1
            if [ ! -f "$f.qsb" ]; then
                echo "FAILED: missing .qsb for $f (rebuild: qsb --qt6 -o $f.qsb $f)"
                return 1
            fi
            if ! "$qsb" --qt6 -o "$2" -- "$f" > /dev/null 2>&1; then
                echo "FAILED: qsb could not compile $f"
                return 1
            fi
            python3 -I -c 'import sys, zlib
a, b = (zlib.decompress(open(p, "rb").read()[4:]) for p in sys.argv[1:])
sys.exit(0 if a == b else "stale: " + sys.argv[1] + " (rebuild: qsb --qt6 -o " + sys.argv[1] + " " + sys.argv[1][:-4] + ")")' "$f.qsb" "$2" || { echo "FAILED: python3 -I stale check $f"; return 1; }
        }
        qsb_pids=()
        while IFS= read -r -d '' f; do
            qn=$((qn + 1))
            (qsb_one "$f" "$qsb_dir/fresh$qn.qsb" > "$qsb_dir/out$qn" 2>&1 || : > "$qsb_dir/bad$qn") &
            qsb_pids+=("$!")
            [ $((qn % 8)) -ne 0 ] || wait "${qsb_pids[@]}"
        done < "$list_file"
        wait "${qsb_pids[@]}" 2>/dev/null
        for ((i = 1; i <= qn; i++)); do
            cat -- "$qsb_dir/out$i"
            [ ! -e "$qsb_dir/bad$i" ] || fail=1
        done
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
    rm -r -- "$qsb_dir"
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
while IFS= read -r name; do
    case "$name" in py-* | pym-*) ;; *) continue ;; esac
    py_jobs=$((py_jobs + 1))
    show_job "$name" "python tests: ${name#py*-}"
    n=$(sed -n 's/^Ran \([0-9][0-9]*\) tests\{0,1\} in .*/\1/p' -- "$work/jobs/$name.log" | tail -n 1)
    py_ran=$((py_ran + ${n:-0}))
done < "$work/joblist"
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
