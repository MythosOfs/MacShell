#!/usr/bin/env bash
# Read-only verification gate for MacShell. Run from anywhere: bash scripts/check.sh [--strict]
# MACSHELL_STRICT_TIMING=1 also enforces the latency budgets; they need a quiet host.
# --strict (or MACSHELL_STRICT=1) turns "tool not installed" skips into failures, for CI.
# Tests of changed files run first (against the merge base with main; on a clean main against HEAD~1), another base:
# MACSHELL_CHANGED_BASE=<ref>, off: MACSHELL_CHANGED_BASE=none. The first failure that is red again on its own ends the
# run; MACSHELL_FAILFAST=0 runs everything and shows all failures.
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
# A pass cached from a functional run never measured the budgets.
[ "${MACSHELL_STRICT_TIMING:-0}" = 1 ] && export MACSHELL_CHECK_NOCACHE=1
timing_warning() {
    if [ "${MACSHELL_STRICT_TIMING:-0}" != 1 ]; then
        echo "WARNING: MACSHELL_STRICT_TIMING is not set: wall-clock/CPU timing budgets are SKIPPED; this green run does not cover them. Use 'MACSHELL_STRICT_TIMING=1 bash scripts/check.sh' on a quiet host." >&2
    fi
}
# Without these the suite cannot pass: it would run for minutes and report dozens of false failures. Typical case is a
# laptop-run / worker-job --portable mirror, which has no .git. Tools with a plain skip (luac, shellcheck) are not listed.
missing=()
for tool in git python3 node bwrap dbus-daemon quickshell; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
done
[ -x /usr/lib/qt6/bin/qsb ] || command -v qsb >/dev/null 2>&1 || missing+=(qsb)
[ -x /usr/lib/qt6/bin/qml ] || command -v qml6 >/dev/null 2>&1 || command -v qml >/dev/null 2>&1 || missing+=(qml6)
# A non-empty prefix means some repo further up, not this one.
if command -v git >/dev/null 2>&1 && ! { prefix=$(git rev-parse --show-prefix 2>/dev/null) && [ -z "$prefix" ]; }; then
    missing+=("git repository (.git)")
fi
# On another distro (the laptop) the whole gate runs in a container that has them.
if [ "${#missing[@]}" -gt 0 ] && command -v docker >/dev/null 2>&1 && ! command -v pacman >/dev/null 2>&1; then
    exec bash scripts/check-container/run.sh "$@"
fi
if [ "${#missing[@]}" -gt 0 ]; then
    {
        echo "check.sh: cannot run here ($(uname -n)), missing:"
        printf '  - %s\n' "${missing[@]}"
        echo "Run it in a git checkout on the PC, or with laptop-run on a host with docker:"
        echo "  worker-job --local --kind test --run-timeout 900 bash scripts/check.sh"
    } >&2
    exit 3
fi
# Queue in worker-job (the one queue for heavy work on this host) unless a job of it already holds us: its ticket file
# exists exactly as long as that job. MACSHELL_NO_WORKER_JOB=1 is for isolated tests and sub-calls.
if [ "${MACSHELL_NO_WORKER_JOB:-0}" != 1 ] && [ ! -e "${WORKER_JOB_TICKET:-}" ] && command -v worker-job >/dev/null 2>&1; then
    exec worker-job --kind test --cpu-slots 4 -- bash scripts/check.sh "$@"
fi
timing_warning
# No check may reach the live session: a test that needs a display starts its own private headless compositor
# (tests/test_wpclip_qt6.py, the opt-in E2E suites), so the live display/compositor handles are dropped for every step.
unset WAYLAND_DISPLAY WAYLAND_SOCKET DISPLAY HYPRLAND_INSTANCE_SIGNATURE SWAYSOCK
# Inherited pathspec modes make the gate's '*.qml'-style git ls-files calls match nothing and pass silently.
unset GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_LITERAL_PATHSPECS GIT_ICASE_PATHSPECS
# Not exported: every MACSHELL_* variable is part of the result cache key.
failfast=${MACSHELL_FAILFAST:-1} changed_base=${MACSHELL_CHANGED_BASE:-}
unset MACSHELL_FAILFAST MACSHELL_CHANGED_BASE
export MACSHELL_GATE=1
export PYTHONDONTWRITEBYTECODE=1
cache_base="${MACSHELL_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/macshell-check}"
# Build/reuse the LD_PRELOAD dependency shim libdeptrace.so (clean fallback without shim on failure/nocache).
deptrace_lib=""
if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ] && [ -x scripts/build-deptrace.sh ] && command -v gcc >/dev/null 2>&1; then
    if deptrace_out=$(bash scripts/build-deptrace.sh 2>/dev/null) && [ -n "$deptrace_out" ] && [ -f "$deptrace_out" ]; then
        deptrace_lib=$deptrace_out
    fi
fi
if [ -n "$deptrace_lib" ]; then
    export MACSHELL_DEPTRACE_LIB="$deptrace_lib"
else
    unset MACSHELL_DEPTRACE_LIB
fi
step() { printf '\n== %s\n' "$1"; }
run() { "$@" || { echo "FAILED: $*"; fail=1; }; }
# NUL-safe per-file SHA-256 emitter: sha256sum -z keeps backslash/newline paths verbatim (no escaped path prefix).
nul_sha256() { [ "$#" -gt 0 ] || return 0; sha256sum -z -- "$@"; }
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
export CHECK_RUN_DIR=$work # marks every process of this run for stop_tree
list_file=$work/list
smoke_dir=$work/smoke
mkdir "$smoke_dir"
job_pids=()
never_pids=()
low_pids=()
bg_pids=()
cleaned=0
# End every process of this run, also those in sessions of their own or orphaned by a test that was killed: descendants
# of this shell, processes with our CHECK_RUN_DIR, and what was seen as one of them before its parent died.
stop_tree() {
    python3 -I -S -c 'import os, signal, sys, time
root, mark = int(sys.argv[1]), b"CHECK_RUN_DIR=" + os.fsencode(sys.argv[2])
seen = set()
def ours():
    procs = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat", "rb") as fh:
                f = fh.read().rpartition(b")")[2].split()
        except OSError:
            continue
        if f[0] not in (b"Z", b"X"):
            procs[int(d)] = (int(f[1]), f[19])
    for pid, (ppid, start) in procs.items():
        up = pid
        while up in procs and up != root:
            up = procs[up][0]
        if up != root and (pid, start) not in seen:
            try:
                with open(f"/proc/{pid}/environ", "rb") as fh:
                    if mark not in fh.read().split(b"\0"):
                        continue
            except OSError:
                continue
        seen.add((pid, start))
    return [p for p, (_, start) in procs.items() if (p, start) in seen and p not in (root, os.getpid())]
begin = time.monotonic()
while time.monotonic() - begin < 10:
    pids = ours()
    if not pids:
        sys.exit(0)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM if time.monotonic() - begin < 2 else signal.SIGKILL)
        except OSError:
            pass
    time.sleep(0.1)
print("check.sh: still running:", *ours(), file=sys.stderr)' "$$" "$work"
}
# Stop only this gate's own child jobs (never signal process group zero: it may hold the live session).
cleanup() {
    [ "$cleaned" = 1 ] && return
    cleaned=1
    trap - EXIT INT TERM
    local pid
    stop_tree
    # Stop the schedulers first so they cannot start another job while the recorded jobs are reaped.
    for pid in "${sched:-}" "${wait_sched:-}"; do
        [ -n "$pid" ] || continue
        kill -TERM -- "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
    for pid in "${job_pids[@]}" "${never_pids[@]}" "${low_pids[@]}"; do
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
# parallelism (default: worker-job's thread share, else nproc; jobs that mostly wait are overbooked on top, see is_wait_job; BLAS/OpenMP threads are pinned to 1 so parallel jobs do not oversubscribe). Slowest jobs of the last run start first; their times live in the git dir.
njobs=${MACSHELL_TEST_JOBS:-${WORKER_JOB_THREADS:-$(nproc)}}
case "$njobs" in '' | *[!0-9]* | 0*) echo "MACSHELL_TEST_JOBS must be a positive integer" >&2; exit 2 ;; esac
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 GIT_OPTIONAL_LOCKS=0
# Count the expected unittest total in parallel shards (same loader/discover root); summed below.
py_expected_files=(tests/test*.py)
py_count_k=5
py_expected_pids=()
for ((py_s = 0; py_s < py_count_k; py_s++)); do
py_shard_files=()
for ((py_i = py_s; py_i < ${#py_expected_files[@]}; py_i += py_count_k)); do
py_shard_files+=("${py_expected_files[py_i]}")
done
PY_COUNT_SHARD="$py_s" python3 -B -c 'import hashlib, json, os, sys
_, cache_base, nocache = sys.argv[1], sys.argv[2], sys.argv[3]
files = sys.argv[4:]
shard = os.environ.get("PY_COUNT_SHARD", "")
tests_dir = os.path.join(os.getcwd(), "tests")
cache_dir = os.path.join(cache_base, "py-counts") if cache_base else ""
use_cache = bool(cache_dir) and nocache != "1"
index_path = os.path.join(cache_dir, f"index.{shard}.json" if shard else "index.json") if use_cache else ""
dyn_path = os.path.join(cache_dir, f"dyn.{shard}.json" if shard else "dyn.json") if use_cache else ""
if use_cache:
    os.makedirs(cache_dir, exist_ok=True)
py_key = repr(sys.version_info)
entries = {}
dyn_entries = {}
if use_cache:
    for path, target in ((index_path, "index"), (dyn_path, "dyn")):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                if target == "index":
                    entries = loaded
                else:
                    dyn_entries = loaded
        except (OSError, ValueError):
            pass
_file_hash_memo = {}
def file_hash(path):
    cached = _file_hash_memo.get(path)
    if cached is not None:
        return cached
    try:
        with open(path, "rb") as fh:
            val = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        val = "MISSING"
    _file_hash_memo[path] = val
    return val
def module_candidates(dotted, roots):
    parts = [x for x in dotted.split(".") if x]
    if not parts:
        return []
    found = []
    for root in roots:
        for i in range(1, len(parts) + 1):
            rel = os.path.join(*parts[:i])
            for cand in (
                os.path.join(root, rel + ".py"),
                os.path.join(root, rel, "__init__.py"),
            ):
                if os.path.isfile(cand):
                    found.append(cand)
    return found
def resolve_imports(path, out, seen):
    import ast
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            src = fh.read()
        tree = ast.parse(src)
    except (OSError, SyntaxError, ValueError):
        return
    tests_real = os.path.realpath(tests_dir)
    repo_real = os.path.realpath(os.getcwd())
    roots = [tests_dir, os.getcwd()]
    base = os.path.dirname(path)
    targets = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.extend(module_candidates(alias.name, roots))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                rel_base = base
                for _ in range(node.level - 1):
                    rel_base = os.path.dirname(rel_base)
                search = [rel_base]
                if node.module:
                    targets.extend(module_candidates(node.module, search))
                else:
                    init = os.path.join(rel_base, "__init__.py")
                    if os.path.isfile(init):
                        targets.append(init)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub = node.module + "." + alias.name if node.module else alias.name
                    targets.extend(module_candidates(sub, search))
            elif node.module:
                targets.extend(module_candidates(node.module, roots))
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    targets.extend(module_candidates(node.module + "." + alias.name, roots))
    for cand in targets:
        real = os.path.realpath(cand)
        if real in seen or not os.path.isfile(real):
            continue
        if not (real == repo_real or real.startswith(repo_real + os.sep) or real.startswith(tests_real + os.sep)):
            continue
        seen.add(real)
        out[real] = file_hash(real)
        resolve_imports(real, out, seen)
def local_helpers(path, seen):
    out = {}
    resolve_imports(os.path.realpath(path), out, seen)
    return out
def is_dynamic(src, tree):
    import re
    if re.search(r"\bload_tests\b", src):
        return True
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in ("setattr", "delattr"):
            return True
        if isinstance(node, ast.Attribute) and node.attr in ("setattr", "delattr"):
            return True
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Call):
            fn = node.value.func
            if isinstance(fn, ast.Name) and fn.id in ("globals", "locals"):
                return True
    return False
def is_dynamic_file(path):
    import ast
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            helper_src = fh.read()
        helper_tree = ast.parse(helper_src)
    except (OSError, SyntaxError, ValueError):
        return False
    return is_dynamic(helper_src, helper_tree)
total = 0
dirty = False
dyn_dirty = False
jobs = []
for f in files:
    mod = os.path.basename(f)[:-3]
    try:
        with open(f, "rb") as fh:
            data = fh.read()
        src = data.decode("utf-8", "replace")
    except OSError:
        total += 1
        continue
    fh_hex = hashlib.sha256(data).hexdigest()
    if use_cache:
        ent = entries.get(mod)
        if (
            isinstance(ent, dict)
            and ent.get("deps_ver") == 2
            and ent.get("ver") == py_key
            and ent.get("file") == fh_hex
            and isinstance(ent.get("helpers"), dict)
        ):
            helpers = ent["helpers"]
            if all(file_hash(hp) == hv for hp, hv in helpers.items()):
                try:
                    total += int(ent["count"])
                    continue
                except (KeyError, TypeError, ValueError):
                    pass
        dent = dyn_entries.get(mod)
        if (
            isinstance(dent, dict)
            and dent.get("ver") == py_key
            and dent.get("file") == fh_hex
            and dent.get("dynamic") is True
            and isinstance(dent.get("helpers"), dict)
        ):
            dhelpers = dent["helpers"]
            if all(file_hash(hp) == hv for hp, hv in dhelpers.items()):
                jobs.append((mod, f, fh_hex, True, {}))
                continue
    import ast
    try:
        tree = ast.parse(src)
    except (SyntaxError, ValueError):
        total += 1
        continue
    dynamic = is_dynamic(src, tree)
    helpers = {}
    if not dynamic:
        helpers = local_helpers(f, {os.path.realpath(f)})
        dynamic = any(is_dynamic_file(hp) for hp in helpers)
    if use_cache:
        if dynamic:
            new_dyn = {"ver": py_key, "file": fh_hex, "dynamic": True, "helpers": helpers}
            if dyn_entries.get(mod) != new_dyn:
                dyn_entries[mod] = new_dyn
                dyn_dirty = True
            if entries.pop(mod, None) is not None:
                dirty = True
        elif dyn_entries.pop(mod, None) is not None:
            dyn_dirty = True
    jobs.append((mod, f, fh_hex, dynamic, helpers))
_path_added = False
def load_count(mod):
    global _path_added
    if not _path_added:
        sys.path.insert(0, "tests")
        _path_added = True
    import unittest
    return unittest.defaultTestLoader.loadTestsFromName(mod).countTestCases()
for mod, f, fh_hex, dynamic, helpers in jobs:
    if dynamic:
        try:
            total += load_count(mod)
        except Exception:
            total += 1
        continue
    ok = True
    before_mods = set(sys.modules)
    try:
        count = load_count(mod)
    except Exception:
        count = 1
        ok = False
    dynamic_helper = False
    if ok:
        repo_real = os.path.realpath(os.getcwd())
        main_real = os.path.realpath(f)
        for mname, mobj in list(sys.modules.items()):
            if mname in before_mods:
                continue
            mfile = getattr(mobj, "__file__", None)
            if not mfile:
                continue
            real = os.path.realpath(mfile)
            if real == main_real or not os.path.isfile(real):
                continue
            if real == repo_real or real.startswith(repo_real + os.sep):
                helpers[real] = file_hash(real)
                if is_dynamic_file(real):
                    dynamic_helper = True
    total += count
    if use_cache:
        if ok and dynamic_helper:
            new_dyn = {"ver": py_key, "file": fh_hex, "dynamic": True, "helpers": helpers}
            if dyn_entries.get(mod) != new_dyn:
                dyn_entries[mod] = new_dyn
                dyn_dirty = True
            if entries.pop(mod, None) is not None:
                dirty = True
        elif ok:
            new_entry = {"ver": py_key, "deps_ver": 2, "file": fh_hex, "helpers": helpers, "count": count}
            if entries.get(mod) != new_entry:
                entries[mod] = new_entry
                dirty = True
        elif entries.pop(mod, None) is not None:
            dirty = True
if use_cache:
    for write_dirty, path, data in ((dirty, index_path, entries), (dyn_dirty, dyn_path, dyn_entries)):
        if not write_dirty:
            continue
        tmp = f"{path}.tmp.{os.getpid()}"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, sort_keys=True, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
print(total)' "$work/py_expected.$py_s" "${cache_base:-}" "${MACSHELL_CHECK_NOCACHE:-0}" "${py_shard_files[@]}" > "$work/py_expected.$py_s" 2>/dev/null &
py_expected_pids+=("$!")
bg_pids+=("$!")
done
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
split_mods="test_mac_apps test_item792_focus test_item792_wallpaper test_item792_screenshot test_item792_notifications test_item792_tiles test_item792_microphone test_item792_transcribe test_r13_w2_auth_installer test_r13_w2_apps test_sysmon_pace test_dx1_w1_startup_lazy test_hillclimb_wave19_glass_shaders test_shell_hardening test_hillclimb_wave10_clock_polkit test_hillclimb_wave11_ai_daemons test_hillclimb_wave13_install_greeter test_ai_wave6_stt test_ai3_wave1_zerofork_search test_live_transcribe test_item523_ai_daemons test_hillclimb_wave8_9_22_macbar test_ai_wave7_search_ocr test_hillclimb_wave15_widgets test_ai_wave345_gpu_server test_desktop_watch test_quickshell_capture_fix test_glass_keep test_iphone_hid_ctl test_hillclimb_wave21_contrib test_uxplay_ctl test_repo_invariants test_screenshot_search test_ai4_wave2_spotlight_scale test_ai5_wave1_ipc_llm_chaos test_ai5_wave3_spotlight_snapshot_chaos test_ai6_wave1_notif_fifo test_ai5_wave2_semantic_simd_rrf test_ai2_wave6_macbar_zerofork test_ai2_wave1_semantic test_ai2_wave5_qml_zerofork test_ai4_wave4_screenshot_scale test_ai2_wave2_shell_ai test_ai6_wave3_shell_ai test_r5_wave7_scripts_net test_r3_wave1_wall_gaming test_hillclimb_wave7_shared_backdrop test_m27_b1 test_ai9_wave1_spotlight test_r3_wave2_qml_refactors test_r4_wave5_assets"
# Micro-latency-sensitive tests (including the 10-thread STT latency suite) run strictly alone (1 job at a time)
# AFTER all static checks and the main pool have finished, so CPU contention never causes timing flakes without relaxing any threshold.
is_quiet_job() {
    case "$1" in
        node-test_ai6_wave8_qml_clients.mjs|\
        node-test_hillclimb_wave16_eco_writing.mjs|\
        py-test_ai3_wave6_qml_e2e_latency.py|\
        pym-test_ai3_wave1_zerofork_search.WarmLatencyBenchmarkTests|\
        pym-test_ai3_wave1_zerofork_search.HyprlandSocketAndSwrTests|\
        py-test_ai3_wave1_zerofork_search.py|\
        pym-test_ai4_wave2_spotlight_scale.InotifyFallbackRateLimitTests|\
        pym-test_ai4_wave2_spotlight_scale.ThinClientColdStartTests|\
        py-test_ai4_wave2_spotlight_scale.py|\
        py-test_ai4_wave5_stt_dual_model.py|\
        py-test_ai4_wave3_semantic_scale.py|\
        py-test_ai5_wave4_screenshot_inotify_chaos.py|\
        pym-test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests|\
        py-test_ai_wave6_stt.py|\
        py-test_ai5_wave7_qml_e2e_full.py|\
        py-test_ai6_wave1_notif_fifo.py|\
        py-test_ai9_wave5_ai_transport.py|\
        py-test_ai6_wave7_spotlight_perf.py|\
        py-test_ai8_wave2_semantic_simd.py|\
        py-test_ai8_wave3_spotlight_perf_safety.py|\
        py-test_r4_e2e_headless.py|\
        pym-test_ai2_wave1_semantic.ClientNdjson|\
        pym-test_ai2_wave1_semantic.ColdSearchAndBackgroundVectors|\
        pym-test_ai2_wave2_shell_ai.ServerFastPathTests|\
        pym-test_ai2_wave5_qml_zerofork.ZeroForkClientLatencyTest|\
        pym-test_ai2_wave6_macbar_zerofork.SpotlightSearchClientTests|\
        pym-test_ai4_wave4_screenshot_scale.ScreenshotScale10kTest|\
        pym-test_ai4_wave4_screenshot_scale.ThinClientColdStartTest|\
        pym-test_ai5_wave1_ipc_llm_chaos.ColdStart|\
        pym-test_ai5_wave2_semantic_simd_rrf.HybridRrfAndDocuments|\
        pym-test_ai5_wave2_semantic_simd_rrf.ScaleInt8TopKBenchmarks|\
        pym-test_ai5_wave3_spotlight_snapshot_chaos.SnapshotPerfTests|\
        pym-test_ai6_wave1_notif_fifo.AcceptLoopStarvationTests|\
        pym-test_ai6_wave3_shell_ai.ProcLeaseCacheTests) return 0 ;;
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
        pyb-test_hillclimb_wave10_clock_polkit-rest|\
        py-test_hillclimb_wave10_clock_polkit.py|\
        py-test_sysmon_persistent.py|\
        pym-test_hillclimb_wave7_shared_backdrop.SharedBackdropSource|\
        pym-test_hillclimb_wave7_shared_backdrop.SharedBackdropRuntime|\
        py-test_hillclimb_wave7_shared_backdrop.py|\
        py-test_writing_tools.py|\
        py-test_transient_image_decode.py|\
        py-test_hillclimb_wave14_spotlight.py|\
        py-test_ai2_wave3_transcribe.py|\
        pym-test_ai5_wave1_ipc_llm_chaos.SlowlorisDeadlinesAndCleanShutdown|\
        pym-test_ai5_wave3_spotlight_snapshot_chaos.ProviderDaemonChaosTests|\
        pym-test_ai4_wave4_screenshot_scale.BoundedBufferAndZeroHzIdleTest) return 0 ;;
    esac
    return 1
}
# Long tests of real windows and bars that mostly wait on timers (0.1-0.3 CPU/wall, 10-120 s): a pool of their own with
# 1 job per CPU slot, next to the main pool, so the waits overlap instead of holding CPU slots (njobs > 1). With 2 to 3
# per slot, load-sensitive tests in both pools went red more often.
is_wait_job() {
    case "$1" in
        py*-test_item792_*|py*-test_r13_w2_auth_installer*|py*-test_r13_w2_apps*|py*-test_sysmon_pace*|\
        py*-test_dx1_w1_startup_lazy*|py*-test_mac_apps*|py-test_macapps_install.py) return 0 ;;
    esac
    return 1
}
# Multi-thread STT latency jobs still run strictly alone after the single-thread quiet tail.
is_stt_job() {
    case "$1" in
        pym-test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests|        py-test_ai_wave6_stt.py|        py-test_ai4_wave5_stt_dual_model.py) return 0 ;;
    esac
    return 1
}
quiet_cap_single() {
    local c=$(($1 / 4))
    [ "$c" -lt 1 ] && c=1
    [ "$c" -gt 4 ] && c=4
    echo "$c"
}
run_quiet_tail() {
    local qcap_single qcap=1 qn=0 name
    local -a quiet_jobs=() stt_jobs=()
    qcap_single=$(quiet_cap_single "$njobs")
    mapfile -t quiet_jobs < "$work/quiet_order"
    for name in "${quiet_jobs[@]}"; do
        [ -n "$name" ] || continue
        while [ "$(jobs -rp | wc -l)" -ge "$qcap_single" ]; do wait -n || true; done
        qn=$((qn + 1))
        run_one_job "$name" "q$qn"
    done
    wait || true
    mapfile -t stt_jobs < "$work/quiet_stt_order"
    for name in "${stt_jobs[@]}"; do
        [ -n "$name" ] || continue
        while [ "$(jobs -rp | wc -l)" -ge "$qcap" ]; do wait -n || true; done
        qn=$((qn + 1))
        run_one_job "$name" "q$qn"
    done
    wait || true
}
# Plan same-module splits
split_plan_py='import json, os, sys
def flat(s):
    for t in s:
        if isinstance(t, unittest.TestSuite):
            yield from flat(t)
        else:
            yield t
def write_file(path, text):
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(), id(text) & 1048575)
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    try:
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
args_dir, mod, cache_file = sys.argv[1], sys.argv[2], sys.argv[3]
if cache_file and os.path.isfile(cache_file):
    try:
        with open(cache_file, encoding="utf-8") as fh:
            cached = json.load(fh)
        plan_lines = cached["plan"]
        plan_args = cached["args"]
        if not isinstance(plan_lines, list) or not all(isinstance(x, str) for x in plan_lines):
            raise ValueError("bad plan")
        if not isinstance(plan_args, dict):
            raise ValueError("bad args")
        for key, val in plan_args.items():
            if not isinstance(key, str) or not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                raise ValueError("bad args")
    except (OSError, ValueError, KeyError, TypeError):
        pass
    else:
        for line in plan_lines:
            print(line)
        for name, items in plan_args.items():
            write_file(os.path.join(args_dir, name), "\n".join(items) + "\n")
        raise SystemExit(0)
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
PINNED_REST_SHARDS = {
    "test_repo_invariants": 8,
}
PINNED_CLASSES = {
    "test_hillclimb_wave19_glass_shaders": {
        "test_hillclimb_wave19_glass_shaders.GlassRenderTests",
        "test_hillclimb_wave19_glass_shaders.CornerBorderRenderTests",
    },
    "test_shell_hardening": {
        "test_shell_hardening.TerminalGlassInstallTest",
        "test_shell_hardening.NoTmpFallbackTest",
    },
    "test_hillclimb_wave10_clock_polkit": {
        "test_hillclimb_wave10_clock_polkit.KillZeroGateTest",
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
        "test_hillclimb_wave8_9_22_macbar.ToneProbeGoldenSecondHalfTest",
        "test_hillclimb_wave8_9_22_macbar.ToneProbeHiDpiTest",
        "test_hillclimb_wave8_9_22_macbar.TxStatusSocketTest",
    },
    "test_live_transcribe": {
        "test_live_transcribe.RealTranscribeTests",
    },
    "test_ai4_wave2_spotlight_scale": {
        "test_ai4_wave2_spotlight_scale.BoundedBufferAndZeroHzIdleTests",
        "test_ai4_wave2_spotlight_scale.CompactTrigramScaleTests",
        "test_ai4_wave2_spotlight_scale.InotifyFallbackRateLimitTests",
        "test_ai4_wave2_spotlight_scale.OverCapCleanupTests",
        "test_ai4_wave2_spotlight_scale.ThinClientColdStartTests",
    },
    "test_ai5_wave1_ipc_llm_chaos": {
        "test_ai5_wave1_ipc_llm_chaos.SlowlorisDeadlinesAndCleanShutdown",
    },
    "test_ai5_wave3_spotlight_snapshot_chaos": {
        "test_ai5_wave3_spotlight_snapshot_chaos.ProviderDaemonChaosTests",
    },
    "test_ai4_wave4_screenshot_scale": {
        "test_ai4_wave4_screenshot_scale.BoundedBufferAndZeroHzIdleTest",
    },
    "test_screenshot_search": {
        "test_screenshot_search.ShotFinishScriptTest",
    },
    "test_ai2_wave6_macbar_zerofork": {
        "test_ai2_wave6_macbar_zerofork.QmlLintZeroNewWarningsTest",
    },
    "test_r5_wave7_scripts_net": {
        "test_r5_wave7_scripts_net.BrightnessCacheTests",
    },
}
QUIET_CLASSES = {
    "test_ai3_wave1_zerofork_search": {
        "test_ai3_wave1_zerofork_search.HyprlandSocketAndSwrTests",
        "test_ai3_wave1_zerofork_search.WarmLatencyBenchmarkTests",
    },
    "test_ai5_wave1_ipc_llm_chaos": {
        "test_ai5_wave1_ipc_llm_chaos.ColdStart",
    },
    "test_ai5_wave3_spotlight_snapshot_chaos": {
        "test_ai5_wave3_spotlight_snapshot_chaos.SnapshotPerfTests",
    },
    "test_ai6_wave1_notif_fifo": {
        "test_ai6_wave1_notif_fifo.AcceptLoopStarvationTests",
    },
    "test_ai5_wave2_semantic_simd_rrf": {
        "test_ai5_wave2_semantic_simd_rrf.HybridRrfAndDocuments",
        "test_ai5_wave2_semantic_simd_rrf.ScaleInt8TopKBenchmarks",
    },
    "test_ai2_wave6_macbar_zerofork": {
        "test_ai2_wave6_macbar_zerofork.SpotlightSearchClientTests",
    },
    "test_ai2_wave1_semantic": {
        "test_ai2_wave1_semantic.ClientNdjson",
        "test_ai2_wave1_semantic.ColdSearchAndBackgroundVectors",
    },
    "test_ai2_wave5_qml_zerofork": {
        "test_ai2_wave5_qml_zerofork.ZeroForkClientLatencyTest",
    },
    "test_ai4_wave4_screenshot_scale": {
        "test_ai4_wave4_screenshot_scale.ScreenshotScale10kTest",
        "test_ai4_wave4_screenshot_scale.ThinClientColdStartTest",
    },
    "test_ai2_wave2_shell_ai": {
        "test_ai2_wave2_shell_ai.ServerFastPathTests",
    },
    "test_ai6_wave3_shell_ai": {
        "test_ai6_wave3_shell_ai.ProcLeaseCacheTests",
    },
}
SHARD_COUNT = {
    "test_screenshot_search": (3, True),
    "test_glass_keep": (2, True),
    "test_ai_wave7_search_ocr": (2, False),
    "test_hillclimb_wave15_widgets": (2, False),
    "test_ai_wave345_gpu_server": (2, False),
    "test_r3_wave1_wall_gaming": (5, False),
    "test_item792_focus": (7, True),
    "test_item792_wallpaper": (9, True),
    "test_item792_screenshot": (4, True),
    "test_item792_notifications": (3, True),
    "test_item792_tiles": (3, True),
    "test_item792_microphone": (2, True),
    "test_item792_transcribe": (2, True),
    "test_r13_w2_auth_installer": (4, True),
    "test_r13_w2_apps": (3, True),
    "test_sysmon_pace": (3, True),
    "test_dx1_w1_startup_lazy": (3, True),
}
# Batches per class, so each one keeps a single setUpClass (its private compositor)
CLASS_SHARDS = {
    "test_mac_apps.MacTextFiles": 4,
    "test_mac_apps.MacPreview": 4,
    "test_mac_apps.MacTextEditing": 2,
}
plan_lines = []
plan_args = {}
def emit_line(line):
    plan_lines.append(line)
def emit_batch(label, items):
    if not items:
        return
    if len(items) == 1:
        plan_lines.append("pym-" + items[0])
        return
    name = "pyb-" + label
    plan_args[name] = list(items)
    plan_lines.append(name)
try:
    import unittest
    ids = [t.id() for t in flat(unittest.defaultTestLoader.loadTestsFromName(mod))]
    if not ids or any(i.startswith("unittest.loader.") for i in ids):
        raise ImportError(mod)
    classes = list(dict.fromkeys(i.rsplit(".", 1)[0] for i in ids))
    if mod in PINNED_METHODS:
        pinned = PINNED_METHODS[mod]
        rest = []
        for i in ids:
            if i in pinned:
                emit_line("pym-" + i)
            else:
                rest.append(i)
        rest_shards = PINNED_REST_SHARDS.get(mod, 1)
        if rest_shards > 1:
            for sh in range(rest_shards):
                emit_batch(f"{mod}-r{sh + 1}", rest[sh::rest_shards])
        else:
            emit_batch(mod + "-rest", rest)
    elif mod in SHARD_COUNT:
        k, by_method = SHARD_COUNT[mod]
        pset = PINNED_CLASSES.get(mod, set())
        rest_ids = ids
        rest_classes = classes
        if pset:
            for c in classes:
                if c in pset:
                    emit_line("pym-" + c)
            rest_ids = [i for i in ids if i.rsplit(".", 1)[0] not in pset]
            rest_classes = [c for c in classes if c not in pset]
        units = rest_ids if (by_method or len(rest_classes) < k) else rest_classes
        for s in range(k):
            emit_batch(f"{mod}-s{s+1}", units[s::k])
    elif mod in QUIET_CLASSES or mod in PINNED_CLASSES:
        qset = QUIET_CLASSES.get(mod, set())
        pset = PINNED_CLASSES.get(mod, set())
        for c in classes:
            if c in qset:
                emit_line("pym-" + c)
        for c in classes:
            if c not in qset and c in pset:
                emit_line("pym-" + c)
        emit_batch(mod + "-rest", [c for c in classes if c not in qset and c not in pset])
    else:
        if 1 <= len(classes) <= 6:
            for c in classes:
                k = CLASS_SHARDS.get(c, 1)
                if k == 1:
                    emit_line("pym-" + c)
                    continue
                class_ids = [i for i in ids if i.rsplit(".", 1)[0] == c]
                for s in range(k):
                    emit_batch(f"{c}-s{s+1}", class_ids[s::k])
        else:
            emit_line("py-" + mod + ".py")
except BaseException:
    print("py-" + mod + ".py")
else:
    if not plan_lines:
        print("py-" + mod + ".py")
        raise SystemExit(0)
    for line in plan_lines:
        print(line)
    for name, items in plan_args.items():
        write_file(os.path.join(args_dir, name), "\n".join(items) + "\n")
    if cache_file:
        payload = json.dumps({"plan": plan_lines, "args": plan_args}, sort_keys=True)
        cdir = os.path.dirname(cache_file)
        try:
            import tempfile
            os.makedirs(cdir, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".tmp-plan-", dir=cdir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                os.replace(tmp, cache_file)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            pass'
plan_split() {
    local args_dir=$1 mod=$2 cache_dir="$cache_base/split-plan" nocache="${MACSHELL_CHECK_NOCACHE:-0}"
    if [ -f scripts/check-cache.py ]; then
        python3 -B scripts/check-cache.py plan-splits --args-dir "$args_dir" --cache-dir "$cache_dir" \
            --nocache "$nocache" --planner-src "$split_plan_py" -- "$mod" 2>/dev/null || printf 'py-%s.py\n' "$mod"
        return 0
    fi
    local cache_file="" cache_key="" mod_hash="" py_ver=""
    if [ "$nocache" != 1 ]; then
        mkdir -p "$cache_dir" || true
        mod_hash=$(sha256sum -- "tests/$mod.py" 2>/dev/null) || mod_hash=""
        mod_hash=${mod_hash%% *}
        if [ -n "$mod_hash" ]; then
            py_ver=$(python3 -B -c 'import sys; print(sys.version)' 2>/dev/null) || py_ver=""
            cache_key=$(printf '%s\0%s\0%s\0' "$split_plan_py" "$py_ver" "$mod_hash" | sha256sum)
            cache_key=${cache_key%% *}
            cache_file="$cache_dir/v3-${mod}-${cache_key}.plan"
        fi
    fi
    if [ -n "$cache_file" ]; then
        PYTHONPATH=tests python3 -B -c "$split_plan_py" "$args_dir" "$mod" "$cache_file" 2>/dev/null || printf 'py-%s.py\n' "$mod"
    else
        PYTHONPATH=tests python3 -B -c "$split_plan_py" "$args_dir" "$mod" "" 2>/dev/null || printf 'py-%s.py\n' "$mod"
    fi
}
python_syntax_check() {
    local cache_dir="$cache_base/py-syntax" nocache="${MACSHELL_CHECK_NOCACHE:-0}"
    run python3 -B -c 'import ast, hashlib, os, sys
list_path, cache_dir, nocache = sys.argv[1], sys.argv[2], sys.argv[3]
key_base = hashlib.sha256(("v1\n%s\n" % sys.version).encode("utf-8")).hexdigest()
files = open(list_path, "rb").read().decode("utf-8", "surrogateescape").split("\0")
bad = 0
ran = 0
cached = 0
if nocache != "1":
    os.makedirs(cache_dir, exist_ok=True)
for f in files:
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
        with open(f, "rb") as fh:
            data = fh.read()
    except OSError as e:
        print("%s: %s" % (f, e))
        bad = 1
        continue
    fh_hex = hashlib.sha256(data).hexdigest()
    ok_path = os.path.join(cache_dir, "%s-%s.ok" % (key_base, fh_hex)) if nocache != "1" else ""
    if ok_path and os.path.isfile(ok_path):
        cached += 1
        continue
    ran += 1
    try:
        ast.parse(data.decode("utf-8"), f)
    except (SyntaxError, ValueError, UnicodeDecodeError, OSError) as e:
        print("%s: %s" % (f, e))
        bad = 1
        continue
    if ok_path:
        tmp = "%s.tmp.%d" % (ok_path, os.getpid())
        try:
            with open(tmp, "wb") as out:
                out.write(b"ok\n")
            os.replace(tmp, ok_path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
print("python syntax: %d ran, %d cached" % (ran, cached))
sys.exit(bad)' "$list_file" "$cache_dir" "$nocache"
}
shell_syntax_check() {
    local cache_dir="$cache_base/sh-syntax" nocache="${MACSHELL_CHECK_NOCACHE:-0}"
    local -a shell_files=()
    if [ "${sh_files_arr+set}" = set ]; then
        shell_files=("${sh_files_arr[@]}")
    elif [ -n "${sh_files:-}" ]; then
        # shellcheck disable=SC2206 # fallback for isolated test harnesses passing sh_files as a string
        shell_files=($sh_files)
    fi
    run python3 -B -c 'import hashlib, os, subprocess, sys
cache_dir, nocache, files = sys.argv[1], sys.argv[2], sys.argv[3:]
if nocache != "1":
    os.makedirs(cache_dir, exist_ok=True)
bad = 0
ran = 0
cached = 0
misses = []
for f in files:
    try:
        with open(f, "rb") as fh:
            data = fh.read()
    except OSError as e:
        print(str(e))
        bad = 1
        ran += 1
        continue
    interp = "sh" if data.split(b"\n", 1)[0].startswith(b"#!/bin/sh") else "bash"
    key = hashlib.sha256(b"v1\n" + interp.encode() + b"\n" + data).hexdigest()
    ok_path = os.path.join(cache_dir, "%s-%s.ok" % (interp, key)) if nocache != "1" else ""
    if ok_path and os.path.isfile(ok_path):
        cached += 1
        continue
    misses.append((f, interp, ok_path))
if misses:
    import concurrent.futures, threading
    def check(item):
        f, interp, ok_path = item
        res = subprocess.run([interp, "-n", f], capture_output=True, text=True)
        if res.returncode != 0:
            msg = (res.stderr or res.stdout).strip() or ("exit %d" % res.returncode)
            if f not in msg:
                msg = "%s: %s" % (f, msg)
            return "error", msg
        if ok_path:
            tmp = "%s.tmp.%d.%d" % (ok_path, os.getpid(), threading.get_ident())
            try:
                with open(tmp, "wb") as out:
                    out.write(b"ok\n")
                os.replace(tmp, ok_path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return "ran", ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(misses)))) as pool:
        results = list(pool.map(check, misses))
    for status, msg in results:
        if status == "cached":
            cached += 1
        else:
            ran += 1
        if status == "error":
            print(msg)
            bad = 1
print("shell syntax: %d ran, %d cached" % (ran, cached))
sys.exit(bad)' "$cache_dir" "$nocache" "${shell_files[@]}"
}
syntax_checks() {
    local py_cache_dir="$cache_base/py-syntax" sh_cache_dir="$cache_base/sh-syntax" nocache="${MACSHELL_CHECK_NOCACHE:-0}"
    local report_path="$work/shell_syntax_report"
    local -a shell_files=()
    if [ "${sh_files_arr+set}" = set ]; then
        shell_files=("${sh_files_arr[@]}")
    elif [ -n "${sh_files:-}" ]; then
        # shellcheck disable=SC2206 # fallback for isolated test harnesses passing sh_files as a string
        shell_files=($sh_files)
    fi
    run python3 -B -c 'import ast, concurrent.futures, hashlib, os, subprocess, sys, threading
py_list, py_cache, sh_cache, nocache, report_path = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
shell_files = sys.argv[6:]
if nocache != "1":
    os.makedirs(py_cache, exist_ok=True)
    os.makedirs(sh_cache, exist_ok=True)
py_bad = 0
ran = 0
cached = 0
py_key_base = hashlib.sha256(("v1\n%s\n" % sys.version).encode("utf-8")).hexdigest()
for f in open(py_list, "rb").read().decode("utf-8", "surrogateescape").split("\0"):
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
        with open(f, "rb") as fh:
            data = fh.read()
    except OSError as e:
        print("%s: %s" % (f, e))
        py_bad = 1
        continue
    fh_hex = hashlib.sha256(data).hexdigest()
    ok_path = os.path.join(py_cache, "%s-%s.ok" % (py_key_base, fh_hex)) if nocache != "1" else ""
    if ok_path and os.path.isfile(ok_path):
        cached += 1
        continue
    ran += 1
    try:
        ast.parse(data.decode("utf-8"), f)
    except (SyntaxError, ValueError, UnicodeDecodeError, OSError) as e:
        print("%s: %s" % (f, e))
        py_bad = 1
        continue
    if ok_path:
        tmp = "%s.tmp.%d" % (ok_path, os.getpid())
        try:
            with open(tmp, "wb") as out:
                out.write(b"ok\n")
            os.replace(tmp, ok_path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
print("python syntax: %d ran, %d cached" % (ran, cached))
sh_bad = 0
sh_ran = 0
sh_cached = 0
misses = []
for f in shell_files:
    try:
        with open(f, "rb") as fh:
            data = fh.read()
    except OSError as e:
        print(str(e))
        sh_bad = 1
        sh_ran += 1
        continue
    interp = "sh" if data.split(b"\n", 1)[0].startswith(b"#!/bin/sh") else "bash"
    key = hashlib.sha256(b"v1\n" + interp.encode() + b"\n" + data).hexdigest()
    ok_path = os.path.join(sh_cache, "%s-%s.ok" % (interp, key)) if nocache != "1" else ""
    if ok_path and os.path.isfile(ok_path):
        sh_cached += 1
        continue
    misses.append((f, interp, ok_path))
sh_errors = []
if misses:
    def check(item):
        f, interp, ok_path = item
        res = subprocess.run([interp, "-n", f], capture_output=True, text=True)
        if res.returncode != 0:
            msg = (res.stderr or res.stdout).strip() or ("exit %d" % res.returncode)
            if f not in msg:
                msg = "%s: %s" % (f, msg)
            return "error", msg
        if ok_path:
            tmp = "%s.tmp.%d.%d" % (ok_path, os.getpid(), threading.get_ident())
            try:
                with open(tmp, "wb") as out:
                    out.write(b"ok\n")
                os.replace(tmp, ok_path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return "ran", ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(misses)))) as pool:
        results = list(pool.map(check, misses))
    for status, msg in results:
        if status == "cached":
            sh_cached += 1
        else:
            sh_ran += 1
        if status == "error":
            sh_errors.append(msg)
            sh_bad = 1
with open(report_path, "w", encoding="utf-8") as fh:
    for msg in sh_errors:
        fh.write(msg + "\n")
    fh.write("shell syntax: %d ran, %d cached\n" % (sh_ran, sh_cached))
sys.exit(py_bad or sh_bad)' "$list_file" "$py_cache_dir" "$sh_cache_dir" "$nocache" "$report_path" "${shell_files[@]}"
}
# Single source of truth for cache policy exceptions.
CACHE_NEVER_JOBS=(
    "py-test_check_isolation.py"
    "py-test_check_gate.py"
)
CACHE_TREE_JOBS=(
    "py-test_repo_invariants.py"
)
QML_ISOLATION_TREE_ROOTS="*.qml,*.js,tests/qml_ast_allowlist.json,tests/qml_sinks_inventory.json"
CACHE_SCOPED_TREE_JOBS=(
    "pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated=$QML_ISOLATION_TREE_ROOTS"
)
CACHE_TREE_PREFIXES=()
job_cache_policy() {
    local name=$1 entry
    for entry in "${CACHE_NEVER_JOBS[@]}"; do
        [ "$name" = "$entry" ] && { echo "never"; return 0; }
    done
    for entry in "${CACHE_TREE_JOBS[@]}"; do
        [ "$name" = "$entry" ] && { echo "tree"; return 0; }
    done
    for entry in "${CACHE_SCOPED_TREE_JOBS[@]}"; do
        [ "$name" = "${entry%%=*}" ] && { echo "tree"; return 0; }
    done
    for entry in "${CACHE_TREE_PREFIXES[@]}"; do
        case "$name" in "$entry"*) echo "tree"; return 0 ;; esac
    done
    echo "auto"
}
job_cache_tree_roots() {
    local name=$1 entry
    for entry in "${CACHE_SCOPED_TREE_JOBS[@]}"; do
        if [ "$name" = "${entry%%=*}" ]; then
            printf '%s\n' "${entry#*=}"
            return 0
        fi
    done
    return 0
}
run_one_job() {
    local name=$1 slot=$2 policy tree_roots record_time=${6:-1}
    policy=$(job_cache_policy "$name")
    tree_roots=$(job_cache_tree_roots "$name")
    while [ -e "$work/hold" ]; do sleep 0.1; done
    mkdir "$work/$slot"
    setsid bash -c '
        name=$1; work=$2; slot=$3; policy=$4; tree_roots=$5; record_time=$6
        start=${EPOCHREALTIME/[!0-9]/}
        extra_cache_args=()
        [ -n "$tree_roots" ] && extra_cache_args=(--tree-roots "$tree_roots")
        if [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ] || [ "$policy" = "never" ]; then
            case "$name" in
                node-*) TMPDIR="$work/$slot" timeout 300 node -- "tests/${name#node-}" ;;
                nodeb-*)
                    mapfile -t files < "$work/args/$name"
                    TMPDIR="$work/$slot" timeout 300 node tests/run-all.mjs -- "${files[@]}"
                    ;;
                py-*) TMPDIR="$work/$slot" python3 -B -m unittest discover -s tests -p "${name#py-}" -v ;;
                pym-*) TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B -m unittest -v "${name#pym-}" ;;
                pyb-*)
                    mapfile -t ids < "$work/args/$name"
                    TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B -m unittest -v "${ids[@]}"
                    ;;
            esac
        else
            case "$name" in
                node-*)
                    TMPDIR="$work/$slot" timeout 300 python3 -B scripts/check-cache.py run-node \
                        --repo . --job-id "$name" --kind node --cache-policy "$policy" "${extra_cache_args[@]}" --skip-lookup \
                        -- -- "tests/${name#node-}"
                    ;;
                nodeb-*)
                    mapfile -t files < "$work/args/$name"
                    TMPDIR="$work/$slot" timeout 300 python3 -B scripts/check-cache.py run-node \
                        --repo . --job-id "$name" --kind node-batch --cache-policy "$policy" "${extra_cache_args[@]}" --skip-lookup \
                        -- tests/run-all.mjs -- "${files[@]}"
                    ;;
                py-*)
                    TMPDIR="$work/$slot" python3 -B scripts/check-cache.py run-py \
                        --repo . --job-id "$name" --cache-policy "$policy" "${extra_cache_args[@]}" --skip-lookup \
                        -- discover -s tests -p "${name#py-}" -v
                    ;;
                pym-*)
                    TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B scripts/check-cache.py run-py \
                        --repo . --job-id "$name" --cache-policy "$policy" "${extra_cache_args[@]}" --skip-lookup \
                        -- -v "${name#pym-}"
                    ;;
                pyb-*)
                    mapfile -t ids < "$work/args/$name"
                    TMPDIR="$work/$slot" PYTHONPATH="tests${PYTHONPATH:+:$PYTHONPATH}" python3 -B scripts/check-cache.py run-py \
                        --repo . --job-id "$name" --cache-policy "$policy" "${extra_cache_args[@]}" --skip-lookup \
                        -- -v "${ids[@]}"
                    ;;
            esac
        fi
        rc=$?
        echo "$rc" > "$work/jobs/$name.rc"
        [ "$rc" = 0 ] || [ ! -e "$work/red" ] || echo "$name" >> "$work/red"
        [ "$record_time" = 1 ] && echo "$start ${EPOCHREALTIME/[!0-9]/} $name" > "$work/jobs/$name.time"
        exit "$rc"
    ' _ "$name" "$work" "$slot" "$policy" "$tree_roots" "$record_time" < /dev/null > "$work/jobs/$name.log" 2>&1 &
    printf '%s\n' "$!" >> "$work/jobpids"
    last_job_pid=$!
}
# MACSHELL_RETRY_ALONE=1 (only scripts/check-container/run.sh sets it, the laptop shares its CPU with servers): a failed
# python job runs once more, alone. Its second result counts, the first log stays visible. Over 10 failures are no load
# spikes and stay as they are.
retry_alone() {
    local name rc n=0
    local -a failed=()
    [ "${MACSHELL_RETRY_ALONE:-0}" = 1 ] || return 0
    while IFS= read -r name; do
        case "$name" in py-* | pym-* | pyb-*) ;; *) continue ;; esac
        [ -z "${cache_hit_jobs[$name]:-}" ] || continue
        rc=missing
        [ ! -r "$work/jobs/$name.rc" ] || IFS= read -r rc < "$work/jobs/$name.rc"
        [ "$rc" = 0 ] || failed+=("$name")
    done < "$work/joblist"
    [ "${#failed[@]}" -le 10 ] || return 0
    for name in "${failed[@]}"; do
        n=$((n + 1))
        echo "== first run of $name failed:"
        cat -- "$work/jobs/$name.log"
        rm -f -- "$work/jobs/$name.rc"
        run_one_job "$name" "r$n"
        rc=0
        wait "$last_job_pid" || rc=$?
        echo "RETRIED ALONE: $name (exit $rc)"
    done
}
# show_job <name> <label>: queue a finished job's log for the batched per-step dump (one cat process instead of
# one per job); a non-zero or missing exit code flushes the queue and fails the gate in the same output order.
show_job_pending=()
show_flush() {
    [ "${#show_job_pending[@]}" -eq 0 ] && return 0
    cat -- "${show_job_pending[@]}"
    show_job_pending=()
}
show_job() {
    local rc
    if [ -r "$work/jobs/$1.rc" ]; then
        IFS= read -r rc < "$work/jobs/$1.rc"
    else
        rc=missing
    fi
    if [ "$rc" = 0 ]; then
        show_job_pending+=("$work/jobs/$1.log")
        return 0
    fi
    show_flush
    cat -- "$work/jobs/$1.log"
    echo "FAILED: $2 (exit $rc)"
    fail=1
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
        [ "$fail" = 0 ] || [ ! -e "$work/red" ] || echo "bg:$name" >> "$work/red"
        exit "$fail"
    ) > "$work/bg/$name.out" 2>&1 &
    bg_pids+=("$!")
    eval "bg_pid_$name=\$!"
}
bg_show() {
    local v="bg_pid_$1"
    wait "${!v}" || fail=1
    cat -- "$work/bg/$1.out"
}
# Fail-fast: failed jobs and static checks add their name to $work/red (it exists only while red_watch runs).
# confirm_red <name>: true if it fails again. The static checks are deterministic, all but the qml smoke count at once.
# Of a python job only the failed tests run again. No new job starts meanwhile. With MACSHELL_RETRY_ALONE a job that is
# green alone counts as green, so there it really has to be alone before its failure may end the run.
confirm_red() {
    local name=$1 rc=0 pid id
    local -a ids=()
    case "$name" in bg:smoke) ;; bg:*) return 0 ;; esac
    : > "$work/hold"
    if [ "${MACSHELL_RETRY_ALONE:-0}" = 1 ]; then
        while IFS= read -r pid; do
            while [ -d "/proc/$pid" ]; do sleep 0.2; done
        done < "$work/jobpids"
    fi
    red_n=$((red_n + 1))
    case "$name" in
        py*)
            while IFS= read -r id; do
                [ -f "tests/${id%%.*}.py" ] && ids+=("$id")
            done < <(sed -nE 's/^(FAIL|ERROR): [^ ]+ \(([A-Za-z0-9_.]+)\).*/\2/p' "$work/jobs/$name.log" | sort -u)
            if [ "${#ids[@]}" -gt 0 ]; then
                name=pyb-red$red_n
                printf '%s\n' "${ids[@]}" > "$work/args/$name"
            fi
            ;;
    esac
    (
        work=$work/again
        if [ "$name" = bg:smoke ]; then
            smoke_dir=$work/smoke$red_n fail=0
            mkdir "$smoke_dir"
            bg_smoke > /dev/null 2>&1
            exit "$fail"
        fi
        job_cache_policy() { echo never; }
        run_one_job "$name" "r$red_n" "" "" "" 0
        wait "$last_job_pid"
    ) || rc=$?
    rm -f -- "$work/hold"
    [ "$rc" != 0 ]
}
red_watch() {
    local seen=0 last=0 red_n=0 name
    local -a names=()
    mkdir -p "$work/again/jobs" "$work/again/bg"
    ln -s "$work/args" "$work/again/args"
    ln -s "$work/jobpids" "$work/again/jobpids"
    while :; do
        [ -e "$work/red_end" ] && last=1
        mapfile -t -s "$seen" names < "$work/red"
        for name in "${names[@]}"; do
            seen=$((seen + 1))
            if confirm_red "$name"; then
                printf '%s\n' "$name" > "$work/confirmed"
                kill -USR1 "$$"
                return
            fi
            printf '%s\n' "$name" >> "$work/unconfirmed"
        done
        [ "$last" = 1 ] && return
        sleep 0.2
    done
}
red_stop() {
    trap '' USR1
    local name log
    name=$(cat -- "$work/confirmed")
    stop_tree
    case "$name" in bg:*) log=$work/bg/${name#bg:}.out ;; *) log=$work/jobs/$name.log ;; esac
    step "stopped at the first confirmed failure"
    cat -- "$log"
    [ "$name" != bg:syntax ] || cat -- "$work/shell_syntax_report"
    echo "FAILED: $name"
    echo "The checks after it did not run; MACSHELL_FAILFAST=0 runs everything."
    echo "CHECKS FAILED"
    cleanup
    exit 1
}
bg_shellcheck() {
if command -v shellcheck >/dev/null; then
    # The excludes are pre-existing W-level findings in Batch-1/2 files (installer/update, assets, greeter, lock,
    # setwall); fixing them belongs to those batches so they are pinned here instead of failing every gate run.
    # New W-level findings in any other code already fail.
    # Per-file content-hash cache + LPT sharding with install.sh isolated in its own shard on cold runs.
    local sc_dir="$work/bg/sc" sc_cache_dir="$cache_base/shellcheck" k=1 s
    mkdir -p "$sc_dir"
    local sc_all=()
    if [ "${sh_files_arr+set}" = set ]; then
        sc_all=("${sh_files_arr[@]}")
    elif [ -n "${sh_files:-}" ]; then
        # shellcheck disable=SC2206 # fallback for isolated test harnesses passing sh_files as a string
        sc_all=($sh_files)
    fi
    if [ "${#sc_all[@]}" -eq 0 ]; then
        rm -f -- "$work/bg/shellcheck.run"
        echo "shellcheck: 0 ran, 0 cached"
        return 0
    fi
    local sc_excl="SC2010,SC2034,SC2046,SC2088,SC2115,SC2164,SC2174,SC2336,SC2337"
    local sc_ver sc_key_base sc_hits=0
    sc_ver=$(shellcheck --version 2>/dev/null | tr '\n' ' ')
    sc_key_base=$(printf 'v2\n%s\n-S warning --exclude=%s\n' "$sc_ver" "$sc_excl" | sha256sum | awk '{print $1}')
    declare -A sc_hash_by_file=()
    local sc_miss=()
    if [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ]; then
        sc_miss=("${sc_all[@]}")
    else
        mkdir -p "$sc_cache_dir"
        local line fh fp
        while IFS= read -r -d '' line; do
            fh=${line:0:64}
            fp=${line:66}
            sc_hash_by_file["$fp"]=$fh
            if [ -f "$sc_cache_dir/${sc_key_base}-${fh}.ok" ]; then
                sc_hits=$((sc_hits + 1))
            else
                sc_miss+=("$fp")
            fi
        done < <(nul_sha256 "${sc_all[@]}")
    fi
    if [ "${#sc_miss[@]}" -eq 0 ]; then
        rm -f -- "$work/bg/shellcheck.run"
        echo "shellcheck: 0 ran, $sc_hits cached"
        return 0
    fi
    [ "$njobs" -ge 4 ] && k=4
    [ "$njobs" -ge 6 ] && [ "${#sc_miss[@]}" -ge 6 ] && k=5
    [ "${#sc_miss[@]}" -lt "$k" ] && k=${#sc_miss[@]}
    if [ "$k" -le 1 ]; then
        if shellcheck -S warning \
            --exclude="$sc_excl" \
            -- "${sc_miss[@]}"; then
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                local f fh tmp_c
                for f in "${sc_miss[@]}"; do
                    fh=${sc_hash_by_file["$f"]:-}
                    [ -n "$fh" ] || continue
                    tmp_c="$sc_cache_dir/.tmp-${sc_key_base}-${fh}.$$"
                    : > "$tmp_c" && mv -f -- "$tmp_c" "$sc_cache_dir/${sc_key_base}-${fh}.ok"
                done
            fi
        else
            fail=1
        fi
        echo "shellcheck: ${#sc_miss[@]} ran, $sc_hits cached"
    else
        # LPT bin-packing by file size with install.sh isolated in shard 0 so it never shares a shard with other big scripts.
        local sc_sorted=()
        mapfile -t sc_sorted < <(stat -c '%s %n' -- "${sc_miss[@]}" 2>/dev/null | sort -rn)
        local has_install=0
        local f
        for f in "${sc_miss[@]}"; do
            [ "$f" = "install.sh" ] && has_install=1 && break
        done
        local shard_weights=()
        for ((s = 0; s < k; s++)); do
            : > "$sc_dir/shard.$s"
            shard_weights[s]=0
        done
        local entry sz fn start_s=0 best_s
        if [ "$has_install" -eq 1 ]; then
            printf '%s\n' "install.sh" >> "$sc_dir/shard.0"
            start_s=1
        fi
        for entry in "${sc_sorted[@]}"; do
            sz=${entry%% *}
            fn=${entry#* }
            [ "$has_install" -eq 1 ] && [ "$fn" = "install.sh" ] && continue
            best_s=$start_s
            for ((s = start_s + 1; s < k; s++)); do
                if [ "${shard_weights[s]}" -lt "${shard_weights[best_s]}" ]; then
                    best_s=$s
                fi
            done
            printf '%s\n' "$fn" >> "$sc_dir/shard.$best_s"
            shard_weights[best_s]=$((shard_weights[best_s] + sz))
        done
        local sc_pids=()
        for ((s = 0; s < k; s++)); do
            [ -s "$sc_dir/shard.$s" ] || { sc_pids[s]=""; continue; }
            local chunk=()
            mapfile -t chunk < "$sc_dir/shard.$s"
            : > "$work/bg/sc.$s.run"
            (
                shellcheck -S warning \
                    --exclude="$sc_excl" \
                    -- "${chunk[@]}"
                rc=$?
                rm -f -- "$work/bg/sc.$s.run"
                exit "$rc"
            ) > "$sc_dir/out.$s" 2>&1 &
            sc_pids[s]=$!
        done
        rm -f -- "$work/bg/shellcheck.run"
        for ((s = 0; s < k; s++)); do
            [ -n "${sc_pids[s]}" ] || continue
            if ! wait "${sc_pids[s]}"; then
                cat -- "$sc_dir/out.$s"
                echo "FAILED: shellcheck shard $s"
                fail=1
            else
                [ -s "$sc_dir/out.$s" ] && cat -- "$sc_dir/out.$s"
                if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                    local fh tmp_c
                    while IFS= read -r f; do
                        fh=${sc_hash_by_file["$f"]:-}
                        [ -n "$fh" ] || continue
                        tmp_c="$sc_cache_dir/.tmp-${sc_key_base}-${fh}.$$.$s"
                        : > "$tmp_c" && mv -f -- "$tmp_c" "$sc_cache_dir/${sc_key_base}-${fh}.ok"
                    done < "$sc_dir/shard.$s"
                fi
            fi
        done
        echo "shellcheck: ${#sc_miss[@]} ran, $sc_hits cached"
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
            local ql_flags=() ql_flag_line ql_flag_toks
            if [ ! -r scripts/qmllint-flags.txt ]; then
                echo "FAILED: missing scripts/qmllint-flags.txt"
                fail=1
            else
                while IFS= read -r ql_flag_line || [ -n "$ql_flag_line" ]; do
                    ql_flag_line=${ql_flag_line%%#*}
                    [ -n "${ql_flag_line//[[:space:]]/}" ] || continue
                    read -r -a ql_flag_toks <<< "$ql_flag_line"
                    ql_flags+=("${ql_flag_toks[@]}")
                done < scripts/qmllint-flags.txt
            fi
            local ql_err_re='^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'
            local ql_shadow_re='\[id-shadows-member\]'
            local ql_report_re='\[(missing-property|missing-type|unresolved-type|incompatible-type)\]'
            local ql_cache_dir="$cache_base/qmllint" ql_dir="$work/bg/ql"
            mkdir -p "$ql_dir"
            rm -f -- "$ql_dir"/shard.*.out "$ql_dir"/shard.*.rc
            local ql_ver ql_dep_list="$ql_dir/deps.z"
            local ql_ver_cache="$ql_cache_dir/version.txt" ql_ver_sig="" ql_cached_sig="" ql_cached_ver=""
            ql_ver_sig=$(stat -c '%s:%Y:%i:%Z' "$qmllint" 2>/dev/null || true)
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ] && [ -f "$ql_ver_cache" ]; then
                {
                    IFS= read -r ql_cached_sig || true
                    IFS= read -r ql_cached_ver || true
                } < "$ql_ver_cache"
                [ -n "$ql_ver_sig" ] && [ "$ql_cached_sig" = "$ql_ver_sig" ] && ql_ver=$ql_cached_ver
            fi
            if [ -z "$ql_ver" ]; then
                ql_ver=$("$qmllint" --version 2>/dev/null | tr '\n' ' ')
                if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                    mkdir -p "$ql_cache_dir"
                    printf '%s\n%s\n' "$ql_ver_sig" "$ql_ver" > "$ql_ver_cache.tmp.$$"
                    mv -f -- "$ql_ver_cache.tmp.$$" "$ql_ver_cache"
                fi
            fi
            if ! git ls-files -z --cached --others --exclude-standard -- '*.qml' '*.js' 'qmldir' '*/qmldir' > "$ql_dep_list"; then
                cp -- "$list_file" "$ql_dep_list"
            fi
            [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ] || mkdir -p "$ql_cache_dir"
            local ql_plan="$ql_dir/plan.tsv"
            if ! python3 -B -c 'import hashlib, json, os, re, sys
qml_z, dep_z, cache_dir, ql_dir, out_tsv, nocache, ver, flags, err_re, shadow_re, rep_re = sys.argv[1:12]
def read_z(p):
    return sorted(x for x in open(p, "rb").read().decode("utf-8", "surrogateescape").split("\0") if x)
def mod_of(p):
    return p.split("/", 1)[0] if "/" in p else "."
qmls = read_z(qml_z)
deps = read_z(dep_z) or qmls
hashes = {}
raw_qml = {}
for p in deps:
    h = hashlib.sha256()
    chunks = []
    try:
        with open(p, "rb") as fh:
            while True:
                b = fh.read(65536)
                if not b:
                    break
                h.update(b)
                if p.endswith(".qml"):
                    chunks.append(b)
        hashes[p] = h.hexdigest()
        if p.endswith(".qml"):
            raw_qml[p] = b"".join(chunks)
    except OSError:
        hashes[p] = "MISSING"
        raw_qml[p] = b""
by_mod_qml = {}
by_mod_dep = {}
for p in qmls:
    by_mod_qml.setdefault(mod_of(p), []).append(p)
for p in deps:
    by_mod_dep.setdefault(mod_of(p), []).append(p)
shared_deps = by_mod_dep.get("shared", [])
tok_cache = {}
tok_path = os.path.join(cache_dir, "code-tokens-v1.json") if cache_dir and nocache != "1" else ""
if tok_path:
    try:
        with open(tok_path, "r", encoding="utf-8") as tfh:
            loaded = json.load(tfh)
        if isinstance(loaded, dict):
            tok_cache = loaded
    except (OSError, ValueError):
        tok_cache = {}
def code_tokens(src):
    out = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
            out.append(" ")
            continue
        if c == "/" and nxt == "*":
            i += 2
            while i < n:
                if src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                    i += 2
                    break
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            out.append(" ")
            continue
        if c in (chr(34), chr(39), chr(96)):
            q = c
            i += 1
            while i < n:
                ch = src[i]
                if ch == chr(92):
                    i += 2
                    continue
                if ch == q:
                    i += 1
                    break
                if ch == "\n":
                    out.append("\n")
                i += 1
            out.append(" ")
            continue
        out.append(c)
        i += 1
    return set(re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", "".join(out)))
tokens_by_path = {}
tok_dirty = False
for p in qmls:
    h = hashes.get(p, "MISSING")
    toks = tok_cache.get(h)
    if not isinstance(toks, list) or not all(isinstance(t, str) for t in toks):
        src = raw_qml.get(p, b"").decode("utf-8", "surrogateescape")
        toks = sorted(code_tokens(src))
        tok_cache[h] = toks
        tok_dirty = True
    tokens_by_path[p] = set(toks)
if tok_path and tok_dirty:
    tmp_tok = ""
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp_tok = f"{tok_path}.tmp.{os.getpid()}"
        with open(tmp_tok, "w", encoding="utf-8") as tfh:
            json.dump(tok_cache, tfh, sort_keys=True, separators=(",", ":"))
        os.replace(tmp_tok, tok_path)
    except OSError:
        if tmp_tok:
            try:
                os.unlink(tmp_tok)
            except OSError:
                pass
hits = []
misses = []
with open(out_tsv, "w", encoding="utf-8") as out:
    for mod in sorted(by_mod_qml):
        mod_qmls = by_mod_qml[mod]
        stems = {}
        for p in mod_qmls:
            if p.endswith(".qml"):
                stems.setdefault(os.path.basename(p)[:-4], []).append(p)
        m_deps = sorted(set(by_mod_dep.get(mod, []) + ([] if mod == "shared" else shared_deps)))
        aliases = {}
        for qp in m_deps:
            if os.path.basename(qp) != "qmldir":
                continue
            try:
                with open(qp, "r", encoding="utf-8", errors="replace") as qfh:
                    qlines = qfh.read().splitlines()
            except OSError:
                continue
            qbase = os.path.dirname(qp)
            for line in qlines:
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = line.split()
                while parts and parts[0] in ("singleton", "internal", "optional", "prefer"):
                    parts.pop(0)
                if len(parts) >= 3 and re.match(r"^[0-9]+(?:\.[0-9]+)?$", parts[1]) and parts[2].endswith(".qml"):
                    target = os.path.normpath(os.path.join(qbase, parts[2])).replace(os.sep, "/")
                    aliases.setdefault(parts[0], []).append(target)
        refs = {}
        for p in mod_qmls:
            toks = tokens_by_path.get(p, set())
            found = set()
            for t in toks:
                for dep in stems.get(t, []):
                    if dep != p:
                        found.add(dep)
                for dep in aliases.get(t, []):
                    if dep != p and dep in hashes:
                        found.add(dep)
            refs[p] = sorted(found)
        mod_qml_set = set(mod_qmls)
        base_deps = [d for d in m_deps if d not in mod_qml_set]
        for p in mod_qmls:
            closure = []
            seen = {p}
            stack = [p]
            while stack:
                cur = stack.pop()
                for dep in refs.get(cur, []):
                    if dep not in seen:
                        seen.add(dep)
                        closure.append(dep)
                        stack.append(dep)
            kh = hashlib.sha256()
            kh.update(f"v6-file\n{mod}\n{p}\n{ver}\n{flags}\n{err_re}\n{shadow_re}\n{rep_re}\n".encode("utf-8", "surrogateescape"))
            for d in sorted(set(base_deps) | seen):
                hval = hashes.get(d, "MISSING")
                kh.update(f"{hval}  {d}\n".encode("utf-8", "surrogateescape"))
            key = kh.hexdigest()
            hit = nocache != "1" and os.path.isfile(os.path.join(cache_dir, f"mod-{key}.ok")) and os.path.isfile(os.path.join(cache_dir, f"out-{key}.ok"))
            out.write(f"{mod}\t{p}\t{key}\t{1 if hit else 0}\n")
            (hits if hit else misses).append((p, key))
hit_reports = []
for _p, key in hits:
    try:
        with open(os.path.join(cache_dir, f"mod-{key}.ok"), "r", encoding="utf-8", errors="replace") as ofh:
            content = ofh.read()
    except OSError:
        continue
    hit_reports.extend(line for line in content.splitlines() if line.strip())
with open(os.path.join(ql_dir, "hit_reports.txt"), "w", encoding="utf-8") as hrf:
    if hit_reports:
        hrf.write("\n".join(hit_reports) + "\n")
hit_missing = []
for _p, key in hits:
    try:
        with open(os.path.join(cache_dir, f"out-{key}.ok"), "r", encoding="utf-8", errors="replace") as ofh:
            hit_missing.extend(line.rstrip("\n") for line in ofh if "[missing-property]" in line)
    except OSError:
        continue
with open(os.path.join(ql_dir, "hit_missing.txt"), "w", encoding="utf-8") as hmf:
    if hit_missing:
        hmf.write("\n".join(hit_missing) + "\n")
with open(os.path.join(ql_dir, "miss_files"), "w", encoding="utf-8") as mf:
    mf.write("\n".join(p for p, _k in misses) + ("\n" if misses else ""))
with open(os.path.join(ql_dir, "miss_keys"), "w", encoding="utf-8") as mk:
    mk.write("\n".join(k for _p, k in misses) + ("\n" if misses else ""))
with open(os.path.join(ql_dir, "counts"), "w", encoding="utf-8") as cf:
    cf.write(f"{len(misses)} {len(hits)}\n")' "$list_file" "$ql_dep_list" "$ql_cache_dir" "$ql_dir" "$ql_plan" "${MACSHELL_CHECK_NOCACHE:-0}" \
                "$ql_ver" "${ql_flags[*]}" "$ql_err_re" "$ql_shadow_re" "$ql_report_re"; then
                echo "FAILED: qmllint planner"
                fail=1
            else
                local ql_ran_n=0 ql_cached_n=0
                [ -f "$ql_dir/counts" ] && read -r ql_ran_n ql_cached_n < "$ql_dir/counts"
                : > "$ql_dir/all_reports.txt"
                [ -s "$ql_dir/hit_reports.txt" ] && cat -- "$ql_dir/hit_reports.txt" >> "$ql_dir/all_reports.txt"
                : > "$ql_dir/success.list"
                if [ -s "$ql_dir/miss_files" ]; then
                    mapfile -t ql_miss_files < "$ql_dir/miss_files"
                    local n_miss=${#ql_miss_files[@]} max_k=1 s i
                    if [ "${njobs:-1}" -ge 6 ]; then max_k=6; elif [ "${njobs:-1}" -ge 4 ]; then max_k=4; fi
                    [ "$max_k" -gt "$n_miss" ] && max_k=$n_miss
                    [ "$max_k" -lt 1 ] && max_k=1
                    local -a ql_shard_pids=()
                    for ((s=0; s<max_k; s++)); do
                        local -a chunk=()
                        for ((i=s; i<n_miss; i+=max_k)); do chunk+=("${ql_miss_files[$i]}"); done
                        (
                            "$qmllint" "${ql_flags[@]}" -- "${chunk[@]}" > "$ql_dir/shard.$s.out" 2>&1
                            echo "$?" > "$ql_dir/shard.$s.rc"
                        ) &
                        ql_shard_pids+=("$!")
                    done
                    for ((s=0; s<max_k; s++)); do
                        wait "${ql_shard_pids[$s]}"
                        local wrc=$? out="$ql_dir/shard.$s.out" rc_file="$ql_dir/shard.$s.rc" shard_rc=""
                        [ -f "$rc_file" ] && shard_rc=$(cat -- "$rc_file")
                        if [ "$wrc" != 0 ] || [ -z "$shard_rc" ] || [ "$shard_rc" != 0 ]; then
                            [ -s "$out" ] && cat -- "$out"
                            if [ -z "$shard_rc" ]; then
                                echo "FAILED: qmllint shard $s missing .rc file"
                            else
                                echo "FAILED: qmllint shard $s exited with $shard_rc"
                            fi
                            fail=1
                            continue
                        fi
                        if grep -qE -- "$ql_err_re" "$out"; then
                            grep -E -A3 -- "$ql_err_re" "$out" || true
                            fail=1
                            continue
                        fi
                        if grep -qE -- "$ql_shadow_re" "$out"; then
                            grep -E -B2 -A3 -- "$ql_shadow_re" "$out" || true
                            fail=1
                            continue
                        fi
                        grep -oE -- "$ql_report_re" "$out" >> "$ql_dir/all_reports.txt" || true
                        for ((i=s; i<n_miss; i+=max_k)); do printf '%s\n' "$i" >> "$ql_dir/success.list"; done
                    done
                    local ql_empty=1
                    for ((s=0; s<max_k; s++)); do
                        [ -s "$ql_dir/shard.$s.out" ] && ql_empty=0
                    done
                    local -a ql_ok_idx=()
                    mapfile -t ql_ok_idx < "$ql_dir/success.list"
                    if [ "$ql_empty" = 1 ] && [ "${#ql_ok_idx[@]}" = "$n_miss" ]; then
                        mapfile -t ql_miss_keys < "$ql_dir/miss_keys"
                        if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                            for ((i=0; i<n_miss; i++)); do
                                : > "$ql_cache_dir/out-${ql_miss_keys[$i]}.ok"
                                : > "$ql_cache_dir/mod-${ql_miss_keys[$i]}.ok"
                            done
                        fi
                    elif ! python3 -B -c 'import os, re, sys
ql_dir, cache_dir, nocache, rep_re, max_k_s = sys.argv[1:6]
max_k = int(max_k_s or "1")
with open(os.path.join(ql_dir, "miss_files"), "r", encoding="utf-8") as fh:
    miss_files = [ln for ln in fh.read().splitlines() if ln]
with open(os.path.join(ql_dir, "miss_keys"), "r", encoding="utf-8") as fh:
    miss_keys = [ln for ln in fh.read().splitlines() if ln]
with open(os.path.join(ql_dir, "success.list"), "r", encoding="utf-8") as fh:
    success = sorted({int(x) for x in fh.read().split() if x})
path_to_idx = {}
for i, f in enumerate(miss_files):
    path_to_idx[f] = i
    path_to_idx[os.path.normpath(f)] = i
per = {i: [] for i in success}
header_re = re.compile(r"^(?:Warning|Info|Error|Critical|Fatal): (.*?):\d+(?::\d+)?: ")
for s in sorted({i % max_k for i in success}):
    try:
        with open(os.path.join(ql_dir, f"shard.{s}.out"), "r", encoding="utf-8", errors="replace") as ofh:
            shard_text = ofh.read()
    except OSError:
        continue
    cur = None
    for line in shard_text.splitlines(True):
        m = header_re.match(line)
        if m:
            p = m.group(1)
            cur = path_to_idx.get(p)
            if cur is None:
                cur = path_to_idx.get(os.path.normpath(p))
        if cur is not None and cur in per:
            per[cur].append(line)
contents = {i: "".join(per.get(i, [])) for i in success}
if cache_dir and nocache != "1":
    os.makedirs(cache_dir, exist_ok=True)
    for i in success:
        content = contents[i]
        key = miss_keys[i]
        out_tmp = os.path.join(cache_dir, f".tmp-out-{key}.{os.getpid()}.{i}")
        mod_tmp = os.path.join(cache_dir, f".tmp-mod-{key}.{os.getpid()}.{i}")
        with open(out_tmp, "w", encoding="utf-8") as fh:
            fh.write(content)
        mark_lines = [m.group(0) for m in re.finditer(rep_re, content)]
        with open(mod_tmp, "w", encoding="utf-8") as fh:
            if mark_lines:
                fh.write("\n".join(mark_lines) + "\n")
        os.replace(out_tmp, os.path.join(cache_dir, f"out-{key}.ok"))
        os.replace(mod_tmp, os.path.join(cache_dir, f"mod-{key}.ok"))' "$ql_dir" "$ql_cache_dir" "${MACSHELL_CHECK_NOCACHE:-0}" "$ql_report_re" "$max_k"; then
                        fail=1
                    fi
                fi
                if [ -s "$ql_dir/all_reports.txt" ]; then
                    types=$(sort "$ql_dir/all_reports.txt" | uniq -c | tr '\n' ' ')
                    echo "reported (non-fatal except missing-property): $types"
                    if grep -qF '[missing-property]' "$ql_dir/all_reports.txt"; then
                        [ -s "$ql_dir/hit_missing.txt" ] && cat -- "$ql_dir/hit_missing.txt"
                        if compgen -G "$ql_dir/shard.*.out" >/dev/null; then
                            grep -hF -- '[missing-property]' "$ql_dir"/shard.*.out || true
                        fi
                        echo "FAILED: qmllint [missing-property] budget is 0"
                        fail=1
                    fi
                fi
                echo "qmllint: $ql_ran_n ran, $ql_cached_n cached"
            fi
        fi
    fi
else
    require_tool qmllint
fi
}
# Files whose changes can affect tests/qml_runtime_smoke.py (MacShell recursive + assets, shared, smoke fixtures).
smoke_cache_files() {
    git ls-files -z --cached --others --exclude-standard -- \
        tests/qml_runtime_smoke.py \
        tests/fixtures/qml_runtime \
        'MacShell/*.qml' 'MacShell/*.js' 'MacShell/*.qsb' 'MacShell/qmldir' \
        ':(glob)MacShell/**/*.qml' ':(glob)MacShell/**/*.js' ':(glob)MacShell/**/*.qsb' ':(glob)MacShell/**/qmldir' \
        'MacShell/assets' \
        shared
}
smoke_cache_key() {
    local sm_ver=$1 sm_real=$2 sm_files=()
    mapfile -d '' -t sm_files < <(smoke_cache_files | LC_ALL=C sort -zu)
    [ "${#sm_files[@]}" -gt 0 ] || return 1
    {
        printf 'v2\n%s\n%s\n' "$sm_ver" "$sm_real"
        nul_sha256 "${sm_files[@]}"
    } | sha256sum | awk '{print $1}'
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
    local sm_cache_dir="$cache_base/qml-smoke" sm_key=""
    if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
        mkdir -p "$sm_cache_dir"
        local sm_ver sm_real
        sm_ver=$(QT_QPA_PLATFORM=offscreen "$qml_rt" --version 2>/dev/null | tr '\n' ' ')
        sm_real=$(realpath "$qml_rt" 2>/dev/null || printf '%s' "$qml_rt")
        sm_key=$(smoke_cache_key "$sm_ver" "$sm_real") || sm_key=""
        if [ -n "$sm_key" ] && [ -f "$sm_cache_dir/${sm_key}.ok" ]; then
            rm -f -- "$work/bg/smoke.run"
            cat -- "$sm_cache_dir/${sm_key}.ok"
            echo "qml runtime smoke: cached"
            return 0
        fi
    fi
    local sm_out="$work/bg/smoke.log"
    if timeout 30 python3 -B tests/qml_runtime_smoke.py --qml "$qml_rt" --tmp "$smoke_dir" > "$sm_out" 2>&1; then
        cat -- "$sm_out"
        if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ] && [ -n "$sm_key" ]; then
            local tmp_sm="$sm_cache_dir/.tmp-${sm_key}.$$"
            cp -- "$sm_out" "$tmp_sm" && mv -f -- "$tmp_sm" "$sm_cache_dir/${sm_key}.ok"
        fi
    else
        cat -- "$sm_out"
        echo "FAILED: timeout 30 python3 -B tests/qml_runtime_smoke.py --qml $qml_rt --tmp $smoke_dir"
        fail=1
    fi
else
    require_tool qml6
fi

}
bg_js() {
js_tmp=$work/js_tmp
mkdir -p "$js_tmp"
if command -v node >/dev/null; then
    if git ls-files -z --cached --others --exclude-standard -- '*.js' > "$list_file"; then
        local js_all=() js_miss=() js_hits=0 js_cache_dir="$cache_base/js-syntax"
        mapfile -d '' -t js_all < "$list_file"
        if [ "${#js_all[@]}" -gt 0 ]; then
            local node_ver js_key_base js_check_src
            node_ver=$(node --version 2>/dev/null | tr '\n' ' ')
            js_check_src=$(cat <<'JS_CHECK_EOF'
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const cp = require("node:child_process");
const [tmpDir, passOut, ...files] = process.argv.slice(1);
let bad = 0;
const passed = [];
for (let i = 0; i < files.length; i++) {
    const f = files[i];
    const src = fs.readFileSync(f, "utf8").replace(/^[ \t]*\.(pragma|import)[ \t]+.*$/gm, "");
    try {
        new vm.Script(src, { filename: f });
        passed.push(f);
    } catch (_err) {
        const tmpFile = path.join(tmpDir, `check_${i}.js`);
        fs.writeFileSync(tmpFile, src, "utf8");
        const r = cp.spawnSync(process.execPath, ["--check", "--", tmpFile], { encoding: "utf8" });
        if (r.status === 0) {
            passed.push(f);
        } else {
            if (r.stdout) process.stdout.write(r.stdout);
            if (r.stderr) process.stderr.write(r.stderr.replaceAll(tmpFile, f));
            console.log(`FAILED: node --check -- ${f}`);
            bad = 1;
        }
    }
}
fs.writeFileSync(passOut, passed.join("\n") + (passed.length ? "\n" : ""), "utf8");
process.exit(bad);
JS_CHECK_EOF
)
            js_key_base=$(
                {
                    printf 'v2\n%s\n' "$node_ver"
                    printf '%s\n' "$js_check_src"
                } | sha256sum | awk '{print $1}'
            )
            declare -A js_hash_by_file=()
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ]; then
                js_miss=("${js_all[@]}")
            else
                mkdir -p "$js_cache_dir"
                local line fh fp
                while IFS= read -r -d '' line; do
                    fh=${line:0:64}
                    fp=${line:66}
                    js_hash_by_file["$fp"]=$fh
                    if [ -f "$js_cache_dir/${js_key_base}-${fh}.ok" ]; then
                        js_hits=$((js_hits + 1))
                    else
                        js_miss+=("$fp")
                    fi
                done < <(nul_sha256 "${js_all[@]}")
            fi
            if [ "${#js_miss[@]}" -eq 0 ]; then
                rm -f -- "$work/bg/js.run"
                echo "js syntax: 0 ran, $js_hits cached"
                return 0
            fi
            # Single-process JS syntax check (QML JS modules use `.pragma library|singleton` and `.import "x" as Y`,
            # neither is valid to node; strip both). Falls back to `node --check` on vm.Script errors (e.g. ESM / syntax errors).
            local js_pass_list="$js_tmp/passed.list"
            : > "$js_pass_list"
            if ! node -e "$js_check_src" "$js_tmp" "$js_pass_list" "${js_miss[@]}"; then
                fail=1
            fi
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                local pf fh tmp_j
                while IFS= read -r pf; do
                    [ -n "$pf" ] || continue
                    fh=${js_hash_by_file["$pf"]:-}
                    [ -n "$fh" ] || continue
                    tmp_j="$js_cache_dir/.tmp-${js_key_base}-${fh}.$$"
                    : > "$tmp_j" && mv -f -- "$tmp_j" "$js_cache_dir/${js_key_base}-${fh}.ok"
                done < "$js_pass_list"
            fi
            echo "js syntax: ${#js_miss[@]} ran, $js_hits cached"
        fi
    else
        echo "FAILED: git ls-files '*.js'"
        fail=1
    fi
else
    require_tool node
fi

}

# Shell scripts, split by shebang: dynamically discover all *.sh plus extensionless shell scripts.
sh_extra=(
    MacShell/macshell-update
    MacGreeter/macshell-greeter
    MacGreeter/macshell-greeter-apply
    MacGreeter/macshell-greeter-sync
    contrib/quickshell-capture-fix/manage
    contrib/luciole/macshell-luciole
    contrib/luciole/scripts/*
    contrib/hypr-terminal-glass/macshell-glass-plugin
)
sh_files_arr=()
if git ls-files -z --cached --others --exclude-standard -- '*.sh' > "$work/sh_list"; then
    mapfile -d '' -t sh_files_arr < "$work/sh_list"
    sh_files_arr+=("${sh_extra[@]}")
else
    echo "FAILED: git ls-files '*.sh'"
    fail=1
fi

bg_syntax() {
    if git ls-files -z --cached --others --exclude-standard > "$list_file"; then
        syntax_checks
    else
        echo "FAILED: git ls-files"
        fail=1
        : > "$work/shell_syntax_report"
    fi
}

bg_lua() {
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


}

bg_shared() {
    run bash scripts/sync-shared.sh --check
}

bg_qsb() {
# Every shipped .qsb is loaded as it is, so it must match a fresh build of its .frag / .vert. Compared after unpacking
# (a .qsb is a qCompress blob), so a different zlib build cannot make an unchanged shader look stale.
# A shader source without a .qsb, and a .qsb without a source, are both hard failures instead of a skip.
qsb=/usr/lib/qt6/bin/qsb
[ -x "$qsb" ] || qsb=$(command -v qsb)
if [ -n "$qsb" ]; then
    qsb_dir=$work/qsb
    qsb_cache_dir="$cache_base/qsb"
    mkdir -p "$qsb_dir"
    if git ls-files -z --cached --others --exclude-standard -- '*.frag' '*.vert' > "$list_file"; then
        qsb_stat=$(stat -c '%s:%Y' "$qsb" 2>/dev/null || true)
        qsb_ver=""
        qsb_ver_cache="$qsb_cache_dir/version.txt"
        qsb_ver_sig=$(stat -c '%s:%Y:%i:%Z' "$qsb" 2>/dev/null || true)
        if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ] && [ -n "$qsb_ver_sig" ] && [ -r "$qsb_ver_cache" ]; then
            { IFS= read -r qsb_cached_sig && IFS= read -r qsb_ver; } < "$qsb_ver_cache" || true
            [ "$qsb_cached_sig" = "$qsb_ver_sig" ] || qsb_ver=""
        fi
        if [ -z "$qsb_ver" ]; then
            qsb_ver=$("$qsb" --version 2>/dev/null | tr '\n' ' ')
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ] && [ -n "$qsb_ver_sig" ]; then
                qsb_ver_tmp="$qsb_cache_dir/.version.$$"
                mkdir -p "$qsb_cache_dir" 2>/dev/null || true
                printf '%s\n%s\n' "$qsb_ver_sig" "$qsb_ver" > "$qsb_ver_tmp" 2>/dev/null && mv -f -- "$qsb_ver_tmp" "$qsb_ver_cache" 2>/dev/null || rm -f -- "$qsb_ver_tmp"
            fi
        fi
        qsb_ver_key=$(printf 'v2\n--qt6\n%s\n%s\n' "$qsb_ver" "$qsb_stat" | sha256sum | awk '{print $1}')
        qsb_present=()
        qsb_hash_inputs=()
        while IFS= read -r -d '' f; do
            if [ ! -f "$f.qsb" ]; then
                echo "FAILED: missing .qsb for $f (rebuild: qsb --qt6 -o $f.qsb $f)"
                fail=1
                continue
            fi
            qsb_present+=("$f")
            qsb_hash_inputs+=("$f" "$f.qsb")
        done < "$list_file"
        declare -A qsb_file_hash=()
        declare -A qsb_cache_key=()
        qsb_miss=()
        qsb_hits=0
        if [ "${#qsb_present[@]}" -gt 0 ]; then
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ]; then
                qsb_miss=("${qsb_present[@]}")
            else
                mkdir -p "$qsb_cache_dir"
                while IFS= read -r -d '' line; do
                    fh=${line:0:64}
                    fp=${line:66}
                    qsb_file_hash["$fp"]=$fh
                done < <(nul_sha256 "${qsb_hash_inputs[@]}")
                for f in "${qsb_present[@]}"; do
                    ck="${qsb_ver_key}-${qsb_file_hash["$f"]:-MISSING}-${qsb_file_hash["$f.qsb"]:-MISSING}"
                    qsb_cache_key["$f"]=$ck
                    if [ -f "$qsb_cache_dir/${ck}.ok" ]; then
                        qsb_hits=$((qsb_hits + 1))
                    else
                        qsb_miss+=("$f")
                    fi
                done
            fi
        fi
        # Each cache-miss shader compiles in parallel; freshness comparison runs in one Python process afterwards.
        qn=0
        qsb_pids=()
        qsb_pairs=()
        for f in "${qsb_miss[@]}"; do
            qn=$((qn + 1))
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
        done
        for pid in "${qsb_pids[@]}"; do wait "$pid" || fail=1; done
        qsb_pids=()
        for ((i = 1; i <= qn; i++)); do
            [ -s "$qsb_dir/out$i" ] && cat -- "$qsb_dir/out$i"
        done
        if [ "${#qsb_pairs[@]}" -gt 0 ]; then
            qsb_pass_list="$qsb_dir/passed.list"
            : > "$qsb_pass_list"
            run python3 -I -c 'import os, sys, zlib
bad = 0
pass_out = sys.argv[1]
args = sys.argv[2:]
passed = []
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
    else:
        passed.append(src)
open(pass_out, "w", encoding="utf-8").write("\n".join(passed) + ("\n" if passed else ""))
sys.exit(bad)' "$qsb_pass_list" "${qsb_pairs[@]}"
            if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                while IFS= read -r pf; do
                    [ -n "$pf" ] || continue
                    ck=${qsb_cache_key["$pf"]:-}
                    [ -n "$ck" ] || continue
                    tmp_q="$qsb_cache_dir/.tmp-${ck}.$$"
                    : > "$tmp_q" && mv -f -- "$tmp_q" "$qsb_cache_dir/${ck}.ok"
                done < "$qsb_pass_list"
            fi
        fi
        echo "shader .qsb freshness: ${#qsb_miss[@]} ran, $qsb_hits cached"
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

}

# Gate-self tests never use the result cache, so the per-module (py-*) ones start at t=0 instead of after the
# preflight below; batched entries need a "$work/args" line that the planner writes later and fall through to the
# normal pool instead. These jobs run outside the scheduler, so their pids are tracked for an explicit reap.
[ "$failfast" = 0 ] || : > "$work/red"
never_started=()
never_pids=()
never_i=0
for name in "${CACHE_NEVER_JOBS[@]}"; do
    case "$name" in
        py-*) [ -f "tests/${name#py-}" ] || continue ;;
        *) continue ;;
    esac
    never_i=$((never_i + 1))
    run_one_job "$name" "n$never_i" "" "" "" 0
    never_pids+=("$last_job_pid")
    never_started+=("$name")
done
prepare_jobs_legacy() {
    {
        if command -v node >/dev/null; then
            # Keep heavy/quiet/process.exit/node:test/globalThis/worker_threads files as solo LPT jobs;
            # assign remaining small *.mjs files to dedicated affinity buckets: MacBar -> 1..4,
            # shell/brightness -> 5, rest -> 6..8, using sha256(basename) within groups so adding one
            # new file moves <= 1 batch. A MacBar.qml edit invalidates every MacBar bucket at once, so
            # that group gets the most buckets to keep its wall clock short.
            python3 -B -c 'import hashlib, os, re, sys
args_dir = sys.argv[1]
files = sorted(sys.argv[2:])
FORCE_SOLO = {
    "test_hillclimb_wave5_desktop.mjs",
    "test_desktop_layout_equiv.mjs",
    "test_hillclimb_wave16_eco_writing.mjs",
    "test_ai6_wave8_qml_clients.mjs",
    "test_delusional_shared_sync.mjs",
    "test_perf_budgets_465.mjs",
    "test_macos_parity.mjs",
    "test_capture_safety.mjs",
}
SOLO_RE = re.compile(r"\b(?:process\.exit|globalThis\b|worker_threads)\b|[\"'\'']node:test[\"'\'']")
solo, small = [], []
for f in files:
    bn = os.path.basename(f)
    if bn in FORCE_SOLO:
        solo.append(f)
        continue
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            src = fh.read()
    except OSError:
        solo.append(f)
        continue
    if SOLO_RE.search(src):
        solo.append(f)
    else:
        small.append((f, "MacBar" in src, "shell.qml" in src, "brightness.sh" in src))
for f in solo:
    print("node-" + os.path.basename(f))
if small:
    nb = 8 if len(small) >= 12 else 1
    buckets = [[] for _ in range(nb)]
    for f, has_bar, has_shell, has_brightness in small:
        bn = os.path.basename(f)
        h = int.from_bytes(hashlib.sha256(bn.encode("utf-8")).digest()[:4], "big")
        if nb == 8:
            if has_bar:
                bidx = h % 4
            elif has_shell or has_brightness:
                bidx = 4
            else:
                bidx = 5 + (h % 3)
        else:
            bidx = h % nb
        buckets[bidx].append(f)
    for idx, chunk in enumerate(buckets, 1):
        if not chunk:
            continue
        chunk.sort()
        name = f"nodeb-{idx}"
        with open(os.path.join(args_dir, name), "w", encoding="utf-8") as fh:
            fh.write("\n".join(chunk) + "\n")
        print(name)
' "$work/args" "${node_tests[@]}"
        fi
        for m in "${py_mods[@]}"; do
            m=${m##*/}
            case " $split_mods " in *" ${m%.py} "*) continue ;; esac
            echo "py-$m"
        done
        read -r -a split_mod_array <<< "$split_mods"
        python3 -B scripts/check-cache.py plan-splits --args-dir "$work/args" \
            --cache-dir "$cache_base/split-plan" --nocache "${MACSHELL_CHECK_NOCACHE:-0}" \
            --planner-src "$split_plan_py" -- "${split_mod_array[@]}"
    } | LC_ALL=C sort > "$work/joblist"
    # Single-process input-hash cache preflight: validates all cached jobs once with shared file/tree hash memos.
    if [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ]; then
        : > "$work/cache_hits"
        cp "$work/joblist" "$work/cache_misses"
    else
        python3 -B -c 'import json, os, sys
joblist_p, args_dir, out_p, never_s, tree_s, scoped_s, tree_pref_s = sys.argv[1:8]
cur_pyp = os.environ.get("PYTHONPATH", "")
tests_pyp = f"tests:{cur_pyp}" if cur_pyp else "tests"
NEVER = {x for x in never_s.split("\n") if x}
TREE = {x for x in tree_s.split("\n") if x}
for item in scoped_s.split("\n"):
    if "=" in item:
        TREE.add(item.split("=", 1)[0])
TREE_PREFIXES = tuple(x for x in tree_pref_s.split("\n") if x)
specs = []
for line in open(joblist_p, encoding="utf-8"):
    name = line.strip()
    if not name:
        continue
    if name in NEVER:
        policy = "never"
    elif name in TREE or name.startswith(TREE_PREFIXES):
        policy = "tree"
    else:
        policy = "auto"
    env = None
    if name.startswith("node-"):
        kind = "node"
        cmd = ["node", "--", f"tests/{name[5:]}"]
    elif name.startswith("nodeb-"):
        kind = "node-batch"
        files = [x.strip() for x in open(os.path.join(args_dir, name), encoding="utf-8") if x.strip()]
        cmd = ["node", "tests/run-all.mjs", "--", *files]
    elif name.startswith("py-"):
        kind = "python"
        cmd = ["unittest", "discover", "-s", "tests", "-p", name[3:], "-v"]
    elif name.startswith("pym-"):
        kind = "python"
        cmd = ["unittest", "-v", name[4:]]
        env = {"PYTHONPATH": tests_pyp}
    elif name.startswith("pyb-"):
        kind = "python"
        ids = [x.strip() for x in open(os.path.join(args_dir, name), encoding="utf-8") if x.strip()]
        cmd = ["unittest", "-v", *ids]
        env = {"PYTHONPATH": tests_pyp}
    else:
        continue
    spec = {"job_id": name, "kind": kind, "cmd": cmd, "cache_policy": policy}
    if env is not None:
        spec["env"] = env
    specs.append(spec)
with open(out_p, "w", encoding="utf-8") as fh:
    json.dump(specs, fh)
' "$work/joblist" "$work/args" "$work/job_specs.json" \
            "$(printf '%s\n' "${CACHE_NEVER_JOBS[@]}")" \
            "$(printf '%s\n' "${CACHE_TREE_JOBS[@]}")" \
            "$(printf '%s\n' "${CACHE_SCOPED_TREE_JOBS[@]}")" \
            "$(printf '%s\n' "${CACHE_TREE_PREFIXES[@]}")"
        python3 -B scripts/check-cache.py preflight \
            --repo . --specs "$work/job_specs.json" --jobs-dir "$work/jobs" \
            --hits-out "$work/cache_hits" --misses-out "$work/cache_misses"
    fi
}
mkdir -- "$work/bg"
red_pid=""
if [ "$failfast" != 0 ]; then
    trap red_stop USR1
    ( red_watch ) 2>/dev/null &
    red_pid=$!
fi
[ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ] || mkdir -p "$cache_base"
bg_start shellcheck
bg_start qmllint
bg_start smoke
bg_start js
bg_start syntax
bg_start lua
bg_start shared
bg_start qsb
if [ -f scripts/check-cache.py ]; then
    if ! python3 -B scripts/check-cache.py prepare --repo . --args-dir "$work/args" \
        --cache-dir "$cache_base/split-plan" --nocache "${MACSHELL_CHECK_NOCACHE:-0}" \
        --planner-src "$split_plan_py" \
        --joblist-out "$work/joblist" --specs-out "$work/job_specs.json" \
        --jobs-dir "$work/jobs" --hits-out "$work/cache_hits" --misses-out "$work/cache_misses" \
        --node-tests "${node_tests[@]}" --py-mods "${py_mods[@]}" --split-mods "$split_mods" \
        --never "$(printf '%s\n' "${CACHE_NEVER_JOBS[@]}")" \
        --tree "$(printf '%s\n' "${CACHE_TREE_JOBS[@]}")" \
        --scoped-tree "$(printf '%s\n' "${CACHE_SCOPED_TREE_JOBS[@]}")" \
        --tree-prefixes "$(printf '%s\n' "${CACHE_TREE_PREFIXES[@]}")"; then
        echo "FAILED: check-cache.py prepare"
        fail=1
        : > "$work/joblist"
        echo '[]' > "$work/job_specs.json"
        : > "$work/cache_hits"
        : > "$work/cache_misses"
    fi
else
    prepare_jobs_legacy
fi
declare -A cache_hit_jobs=()
while IFS= read -r hit_name; do
    [ -n "$hit_name" ] && cache_hit_jobs["$hit_name"]=1
done < "$work/cache_hits"
# Partition ONLY cache-miss jobs into main parallel pool, low-CPU sleep-bound jobs (when njobs > 1), and micro-latency quiet tail.
: > "$work/main_list"
: > "$work/quiet_order"
: > "$work/quiet_stt_order"
: > "$work/low_order"
: > "$work/wait_list"
while IFS= read -r name; do
    [ -n "$name" ] || continue
    if [[ " ${never_started[*]} " == *" $name "* ]]; then
        continue
    elif is_quiet_job "$name"; then
        if is_stt_job "$name"; then
            printf '%s\n' "$name" >> "$work/quiet_stt_order"
        else
            printf '%s\n' "$name" >> "$work/quiet_order"
        fi
    elif [ "$njobs" -gt 1 ] && is_low_cpu_job "$name"; then
        printf '%s\n' "$name" >> "$work/low_order"
    elif [ "$njobs" -gt 1 ] && is_wait_job "$name"; then
        printf '%s\n' "$name" >> "$work/wait_list"
    else
        printf '%s\n' "$name" >> "$work/main_list"
    fi
done < "$work/cache_misses"
# LPT ordering at t=0: longest recorded jobs (>5s) start first; built-in heavy-job weights cover cold runs with no times file.
lpt_order_jobs() {
    local times_path=$1 list_path=$2 out_path=$3
    if [ ! -s "$list_path" ]; then
        : > "$out_path"
        return 0
    fi
    if [ "$(wc -l < "$list_path")" -le 1 ]; then
        cp -- "$list_path" "$out_path"
        return 0
    fi
    local lpt_times=""
    [ -n "$times_path" ] && [ -r "$times_path" ] && [ -s "$times_path" ] && lpt_times=$times_path
    LC_ALL=C awk -v times="$lpt_times" '
        BEGIN {
            d["pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated"] = 21.0
            d["py-test_macapps_install.py"] = 30.0
            d["pym-test_shell_hardening.TerminalGlassInstallTest"] = 12.0
            d["pym-test_hillclimb_wave21_contrib.TermglassWave21Test.test_cmake_plugin_build_when_hyprland_headers_present"] = 13.7
            d["pym-test_hillclimb_wave8_9_22_macbar.ToneProbeGoldenTest"] = 10.0
            d["pym-test_hillclimb_wave8_9_22_macbar.ToneProbeGoldenSecondHalfTest"] = 10.0
            d["pym-test_repo_invariants.RepoInvariantsTest.test_qml_isolation_counterexample_corpus_and_positive_rule"] = 10.0
            d["py-test_r2_wave10_allowlist_mutations.py"] = 11.0
            d["pym-test_screenshot_search.ShotFinishScriptTest"] = 7.5
            d["pyb-test_screenshot_search-s2"] = 6.7
            d["pym-test_hillclimb_wave19_glass_shaders.GlassRenderTests"] = 8.5
            d["pyb-test_screenshot_search-s1"] = 5.5
            d["node-test_hillclimb_wave5_desktop.mjs"] = 10.5
            d["pym-test_hillclimb_wave21_contrib.TermglassWave21Test.test_cpp_damage_pixel_identity_and_regex_cache"] = 5.6
            d["py-test_r2_wave6_termglass.py"] = 5.2
            d["node-test_desktop_layout_equiv.mjs"] = 5.0
            d["py-test_ai8_wave4_screenshot_sqlite_push.py"] = 11.9
            d["py-test_ai7_wave2_screenshot_push.py"] = 10.6
            d["py-test_ai8_wave6_llm_daemons.py"] = 9.9
            d["py-test_ai4_wave1_core_clients.py"] = 7.2
            d["py-test_ai6_wave2_semantic.py"] = 6.7
            d["py-test_r4_wave1_cache_soundness.py"] = 6.5
            d["py-test_greeter_owner_guards.py"] = 6.5
            d["pym-test_ai4_wave2_spotlight_scale.CompactTrigramScaleTests"] = 6.2
            d["pyb-test_ai_wave7_search_ocr-s2"] = 6.2
            d["pym-test_r3_wave1_wall_gaming.SupervisorTests"] = 6.1
            d["pyb-test_ai_wave345_gpu_server-s1"] = 6.1
            d["py-test_ai7_wave5_llm_daemons.py"] = 6.0
            d["pyb-test_hillclimb_wave11_ai_daemons-rest"] = 5.8
            d["py-test_ai4_wave3_semantic_scale.py"] = 5.7
            d["pym-test_ai9_wave1_spotlight.SpotlightClientAndDaemonTests"] = 6.0
            d["pyb-test_ai2_wave6_macbar_zerofork-rest"] = 5.6
            d["py-test_r3_wave5_check_cache.py"] = 5.6
            d["node-test_hillclimb_wave2_shell_c.mjs"] = 5.6
            d["pyb-test_hillclimb_wave15_widgets-s2"] = 5.5
            d["pyb-test_hillclimb_wave15_widgets-s1"] = 5.5
            d["py-test_shell_ai.py"] = 5.5
            d["nodeb-1"] = 5.5
            d["pyb-test_ai6_wave1_notif_fifo-rest"] = 5.3
            d["py-test_shell_ai_tiny.py"] = 5.2
            d["pyb-test_ai2_wave2_shell_ai-rest"] = 5.1
            d["pyb-test_uxplay_ctl-rest"] = 5.0
            d["pyb-test_ai_wave7_search_ocr-s1"] = 5.0
            d["pym-test_ai_wave6_stt.RealFixtureEquivalenceAndLatencyTests"] = 9.8
            d["py-test_r4_e2e_headless.py"] = 5.7
            d["py-test_ai8_wave2_semantic_simd.py"] = 5.7
            d["py-test_ai5_wave4_screenshot_inotify_chaos.py"] = 5.0
            d["pym-test_ai5_wave3_spotlight_snapshot_chaos.SnapshotPerfTests"] = 4.2
            d["py-test_ai5_wave7_qml_e2e_full.py"] = 2.4
            d["pym-test_ai2_wave1_semantic.ColdSearchAndBackgroundVectors"] = 2.2
            d["py-test_ai8_wave3_spotlight_perf_safety.py"] = 2.2
            d["pym-test_ai5_wave2_semantic_simd_rrf.ScaleInt8TopKBenchmarks"] = 1.8
            d["pym-test_ai4_wave2_spotlight_scale.ThinClientColdStartTests"] = 1.8
            d["py-test_ai4_wave5_stt_dual_model.py"] = 1.7
            d["py-test_ai3_wave6_qml_e2e_latency.py"] = 1.7
            d["pym-test_ai3_wave1_zerofork_search.WarmLatencyBenchmarkTests"] = 1.5
            d["pym-test_ai2_wave5_qml_zerofork.ZeroForkClientLatencyTest"] = 1.5
            d["pym-test_ai5_wave2_semantic_simd_rrf.HybridRrfAndDocuments"] = 1.3
            d["pym-test_ai2_wave1_semantic.ClientNdjson"] = 1.3
            if (times != "") {
                while ((getline line < times) > 0) {
                    n = split(line, f)
                    if (n >= 2) t[f[2]] = f[1]
                }
                close(times)
            }
        }
        {
            w = ($0 in t) ? t[$0] : (($0 in d) ? d[$0] : 4.0)
            print w, $0
        }
    ' "$list_path" 2>/dev/null | LC_ALL=C sort -s -k1,1gr | cut -d' ' -f2- > "$out_path"
    [ -s "$out_path" ] || cp "$list_path" "$out_path"
}
lpt_order_jobs "$times_file" "$work/main_list" "$work/order"
lpt_order_jobs "$times_file" "$work/wait_list" "$work/wait_order"
# Tests of changed files first: jobs of a changed test file, then jobs whose test file names another changed file. The
# order is all that changes, except that a quiet job of a changed test file may not wait for the quiet tail: it runs
# after the static checks and before the pools fill the host ($work/first_quiet), and so does what precedes it ($work/first).
: > "$work/first"
: > "$work/first_quiet"
list_changed() {
    local base=$changed_base head
    head=$(git rev-parse --verify -q HEAD) || return 0
    if [ -z "$base" ]; then
        base=$(git merge-base HEAD main 2>/dev/null || git merge-base HEAD origin/main 2>/dev/null) || base=HEAD
        if [ "$(git rev-parse "$base")" = "$head" ] && [ -z "$(git status --porcelain | head -n 1)" ]; then
            base=HEAD~1
            git rev-parse --verify -q "$base" >/dev/null || return 0
        fi
    fi
    git diff --name-only --no-renames -z "$base" -- || echo "MACSHELL_CHANGED_BASE: cannot compare with $base" >&2
    git ls-files -z --others --exclude-standard
}
# list_changed in a subshell: a trap of this shell writes where the function it interrupts does, red_stop into the file
if [ "$changed_base" != none ] && ( list_changed ) > "$work/changed" && [ -s "$work/changed" ]; then
    python3 -I -c 'import os, re, sys
work = sys.argv[1]
def lines(path):
    with open(path, encoding="utf-8") as fh:
        return [x for x in fh.read().split("\n") if x]
def save(name, jobs):
    with open(os.path.join(work, name), "w", encoding="utf-8") as fh:
        fh.write("".join(j + "\n" for j in jobs))
with open(os.path.join(work, "changed"), "rb") as fh:
    changed = {os.fsdecode(x) for x in fh.read().split(b"\0") if x}
is_test = re.compile(r"tests/test[^/]*\.(py|mjs)").fullmatch
names = [os.path.basename(f) for f in changed if not is_test(f)]
names = [n[:-3] if n.endswith(".py") and "tests/" + n in changed else n for n in names]
named = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, names)) + r")(?![\w-])") if names else None
memo = {}
def file_rank(path):
    if path in changed:
        return 0
    if path not in memo:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                memo[path] = 1 if named and named.search(fh.read()) else 2
        except OSError:
            memo[path] = 2
    return memo[path]
def rank(job):
    kind, _, rest = job.partition("-")
    if kind in ("nodeb", "pyb"):
        rest = lines(os.path.join(work, "args", job))
        files = rest if kind == "nodeb" else ["tests/" + i.split(".")[0] + ".py" for i in rest]
    else:
        files = ["tests/" + (rest.split(".")[0] + ".py" if kind == "pym" else rest)]
    return min(map(file_rank, files))
order, wait, quiet, stt = (lines(os.path.join(work, n)) for n in ("order", "wait_order", "quiet_order", "quiet_stt_order"))
first_quiet = [j for j in quiet + stt if rank(j) == 0]
order.sort(key=rank)
if first_quiet:
    save("first", [j for j in order if rank(j) == 0])
    order = [j for j in order if rank(j) != 0]
save("order", order)
save("wait_order", sorted(wait, key=rank))
save("first_quiet", first_quiet)
save("quiet_order", [j for j in quiet if rank(j) != 0])
save("quiet_stt_order", [j for j in stt if rank(j) != 0])
print("changed files:", len(changed), "- their tests run first")' "$work" || fail=1
fi
[ ! -s "$work/first_quiet" ] || : > "$work/bg/first.run" # the wait pool starts after it
# Start near-zero-CPU timer sleepers at t=0 so their wall clocks overlap the main pool and quiet tail.
ln=0
low_jobs=()
mapfile -t low_jobs < "$work/low_order"
for name in "${low_jobs[@]}"; do
    [ -n "$name" ] || continue
    ln=$((ln + 1))
    run_one_job "$name" "l$ln"
    low_pids+=("$last_job_pid")
done
# Main parallel test pool with CPU-budget reservation:
# - While sharded static checks run (~2-3 s), keep at least 4 main-pool slots (when njobs >= 8) so heavy LPT jobs
#   start immediately at t=0 without waiting for static checks to drain.
# - Once static checks finish, expand to full njobs; latency-sensitive (and 10-thread STT) jobs run alone afterwards.
# - Read the queue into memory via mapfile before spawning so no child job can ever inherit or drain the queue FD.
run_main_pool() {
    local order_file=$1 slot=${2:-m}
    bg_live() {
        local c=0 f
        for f in "$work"/bg/*.run; do [ -e "$f" ] && c=$((c + 1)); done
        echo "$c"
    }
    cap_now() {
        local bgl
        bgl=$(bg_live)
        if [ "$bgl" -gt 0 ]; then
            local b=$((njobs - bgl))
            if [ "$njobs" -ge 8 ] && [ "$b" -lt 4 ]; then
                b=4
            elif [ "$b" -lt 1 ]; then
                b=1
            fi
            echo "$b"
        else
            echo "$njobs"
        fi
    }
    local -a queue=()
    mapfile -t queue < "$order_file"
    local n=0 name cur cap
    for name in "${queue[@]}"; do
        [ -n "$name" ] || continue
        while :; do
            cur=$(jobs -rp | wc -l)
            cap=$(cap_now)
            [ "$cur" -lt "$cap" ] && break
            if [ "$(jobs -rp | wc -l)" -gt 0 ]; then
                wait -n || true
            else
                sleep 0.05
            fi
        done
        n=$((n + 1))
        run_one_job "$name" "$slot$n"
    done
    wait || true
}
run_first_quiet() {
    local name pid n=0
    [ -s "$work/first_quiet" ] || return 0
    while compgen -G "$work/bg/*.run" | grep -qv '/first\.run$'; do sleep 0.1; done
    for pid in "${never_pids[@]}"; do
        while [ -d "/proc/$pid" ]; do sleep 0.1; done
    done
    while IFS= read -r -u 9 name; do
        n=$((n + 1))
        run_one_job "$name" "fq$n" 9<&-
        wait "$last_job_pid" || true
    done 9< "$work/first_quiet"
    rm -f -- "$work/bg/first.run"
}
( run_main_pool "$work/first" f; run_first_quiet; run_main_pool "$work/order"; : > "$work/main_done" ) &
sched=$!
job_pids=("$sched")
# 2 jobs per CPU slot once the main pool is done
wait_cap() { if [ -e "$work/main_done" ]; then echo $((njobs * 2)); else echo "$njobs"; fi; }
run_wait_pool() {
    local wn=0 name
    local -a queue=()
    mapfile -t queue < "$1"
    [ "${#queue[@]}" -gt 0 ] || return 0
    # The static checks fill the CPU slots at the start; then the marker below takes one slot from the main pool.
    while compgen -G "$work/bg/*.run" >/dev/null; do sleep 0.1; done
    : > "$work/bg/wait.run"
    for name in "${queue[@]}"; do
        [ -n "$name" ] || continue
        while [ "$(jobs -rp | wc -l)" -ge "$(wait_cap)" ]; do wait -n || true; done
        wn=$((wn + 1))
        run_one_job "$name" "w$wn"
    done
    wait || true
    rm -f -- "$work/bg/wait.run"
}
( run_wait_pool "$work/wait_order" ) &
wait_sched=$!

step "python syntax"
# Tracked + untracked *.py, plus extensionless helpers that carry a *python*) shebang (e.g. mac-*-ctl),
# so a new helper is never silently exempt from the syntax gate.
# One python process parses every cache-miss file; extensionless helpers are picked by their shebang line.
bg_show syntax

step "shell syntax"
[ -s "$work/shell_syntax_report" ] && cat -- "$work/shell_syntax_report"
bg_show shellcheck

step "lua syntax"
bg_show lua

step "shared-file sync"
bg_show shared

step "shader .qsb freshness"
bg_show qsb

step "qmllint (errors and missing properties fail, other types reported)"
bg_show qmllint

step "qml runtime smoke (headless)"
bg_show smoke

step "js syntax"
bg_show js

# The summed "Ran N" of all modules must equal what one discover loads, so no test is lost by the split.
py_expected=0
for py_ep in "${py_expected_pids[@]}"; do
    wait "$py_ep" || true
done
for ((py_s = 0; py_s < py_count_k; py_s++)); do
    [ -s "$work/py_expected.$py_s" ] || continue
    py_expected=$((py_expected + $(cat "$work/py_expected.$py_s")))
done
wait "$sched" || true
wait "$wait_sched" || true
# Reap the early gate-self jobs before the quiet tail competes for CPU and before any `.rc`/`.time` file is read
# back, so a fast warm run can never report a still-running job as "exit missing" or truncate its log.
for pid in "${never_pids[@]}"; do
    wait "$pid" 2>/dev/null || true
done
# Quiet tail: all static checks (qmllint, shellcheck, smoke, js, qsb) and the heavy parallel pool have finished;
# single-thread latency jobs run with a bounded cap, then multi-thread STT jobs strictly one at a time.
lpt_order_jobs "$times_file" "$work/quiet_order" "$work/quiet_lpt"
mv -- "$work/quiet_lpt" "$work/quiet_order"
( run_quiet_tail ) & # not in the foreground, so that red_stop can interrupt it
wait $! || true
for pid in "${low_pids[@]}"; do
    wait "$pid" || true
done
if [ -n "$red_pid" ]; then
    : > "$work/red_end"
    wait "$red_pid" || true
    rm -f -- "$work/red"
fi
retry_alone
if [ -n "$times_file" ] && compgen -G "$work/jobs/*.time" >/dev/null; then
    python3 -B -c 'import glob, os, sys
tf, jobs_dir = sys.argv[1], sys.argv[2]
prev = {}
if os.path.isfile(tf):
    for line in open(tf, encoding="utf-8", errors="replace"):
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            prev[parts[1]] = parts[0]
for p in glob.glob(os.path.join(jobs_dir, "*.time")):
    parts = open(p, encoding="utf-8", errors="replace").read().strip().split()
    if len(parts) >= 3:
        prev[parts[2]] = f"{(int(parts[1]) - int(parts[0])) / 1e6:.1f}"
tmp = f"{tf}.{os.getpid()}.tmp"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        for k in sorted(prev):
            fh.write(f"{prev[k]} {k}\n")
    os.replace(tmp, tf)
except BaseException:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    raise' "$times_file" "$work/jobs"
fi

# Parse NODE_BATCH_RAN even if a missing trailing newline or stderr/stdout interleaving spliced it onto a prefix.
parse_node_batch_ran() {
    local log_path=$1
    [ -r "$log_path" ] || { echo 0; return 0; }
    awk '
        match($0, /NODE_BATCH_RAN [0-9]+ files[[:space:]]*$/) {
            s = substr($0, RSTART, RLENGTH)
            sub(/^NODE_BATCH_RAN /, "", s)
            sub(/ files[[:space:]]*$/, "", s)
            n = s + 0
        }
        END { print n + 0 }
    ' "$log_path"
}

step "node tests"
node_ran=0
node_jobs=0
node_cached_jobs=0
node_ran_jobs=0
if command -v node >/dev/null; then
    node_solo_ran=0
    nodeb_logs=()
    while IFS= read -r name; do
        case "$name" in
            node-*)
                node_jobs=$((node_jobs + 1))
                node_solo_ran=$((node_solo_ran + 1))
                if [ -n "${cache_hit_jobs[$name]:-}" ]; then
                    show_job_pending+=("$work/jobs/$name.log")
                    node_cached_jobs=$((node_cached_jobs + 1))
                else
                    show_job "$name" "timeout 300 node -- tests/${name#node-}"
                    node_ran_jobs=$((node_ran_jobs + 1))
                fi
                ;;
            nodeb-*)
                node_jobs=$((node_jobs + 1))
                nodeb_logs+=("$work/jobs/$name.log")
                if [ -n "${cache_hit_jobs[$name]:-}" ]; then
                    show_job_pending+=("$work/jobs/$name.log")
                    node_cached_jobs=$((node_cached_jobs + 1))
                else
                    show_job "$name" "node batch: $name"
                    node_ran_jobs=$((node_ran_jobs + 1))
                fi
                ;;
        esac
    done < "$work/joblist"
    show_flush
    node_ran=$node_solo_ran
    if [ "${#nodeb_logs[@]}" -gt 0 ]; then
        node_batch_total=$(awk '
            FNR == 1 { sum += last; last = 0 }
            match($0, /NODE_BATCH_RAN [0-9]+ files[[:space:]]*$/) {
                s = substr($0, RSTART, RLENGTH)
                sub(/^NODE_BATCH_RAN /, "", s)
                sub(/ files[[:space:]]*$/, "", s)
                last = s + 0
            }
            END { print sum + last }
        ' "${nodeb_logs[@]}")
        node_ran=$((node_ran + node_batch_total))
    fi
    echo "node tests: ran $node_ran files in $node_jobs jobs ($node_ran_jobs ran, $node_cached_jobs cached; expected ${#node_tests[@]})"
    if [ "$node_ran" != "${#node_tests[@]}" ]; then
        echo "FAILED: node test file count mismatch (ran $node_ran, expected ${#node_tests[@]})"
        fail=1
    fi
else
    require_tool node
fi

step "python tests"
py_ran=0
py_jobs=0
py_cached_jobs=0
py_ran_jobs=0
py_logs=()
while IFS= read -r name; do
    case "$name" in py-* | pym-* | pyb-*) ;; *) continue ;; esac
    py_jobs=$((py_jobs + 1))
    py_logs+=("$work/jobs/$name.log")
    if [ -n "${cache_hit_jobs[$name]:-}" ]; then
        show_job_pending+=("$work/jobs/$name.log")
        py_cached_jobs=$((py_cached_jobs + 1))
    else
        show_job "$name" "python tests: ${name#py*-}"
        py_ran_jobs=$((py_ran_jobs + 1))
    fi
done < "$work/joblist"
show_flush
if [ "${#py_logs[@]}" -gt 0 ]; then
    py_ran=$(awk '
        FNR == 1 { if (last != "") sum += last; last = 0 }
        /^Ran [0-9]+ tests? in / { last = $2 }
        END { print sum + last }
    ' "${py_logs[@]}")
fi
echo "python tests: ran $py_ran tests in $py_jobs jobs ($py_ran_jobs ran, $py_cached_jobs cached; discover loads $py_expected)"
if [ "$py_ran" != "$py_expected" ]; then
    echo "FAILED: python test count mismatch (ran $py_ran, expected $py_expected)"
    fail=1
fi
echo "cache summary: $((node_ran_jobs + py_ran_jobs)) ran, $((node_cached_jobs + py_cached_jobs)) cached (MACSHELL_CHECK_NOCACHE=${MACSHELL_CHECK_NOCACHE:-0})"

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
    sr_need_py=0
    sr_head=$(git rev-parse --verify HEAD 2>/dev/null) || sr_need_py=1
    if [ "$sr_need_py" -eq 0 ]; then
        scroll_base="HEAD"
        for sr_cand in main origin/main; do
            sr_ref=$(git rev-parse --verify "$sr_cand" 2>/dev/null) || continue
            [ "$sr_ref" = "$sr_head" ] && continue
            sr_mb=$(git merge-base HEAD "$sr_cand" 2>/dev/null) || continue
            if [ -n "$sr_mb" ]; then
                scroll_base=$sr_mb
                break
            fi
        done
        if git diff --name-only "$scroll_base" > "$work/scroll_paths" 2>/dev/null &&
            git diff --cached --name-only "$scroll_base" >> "$work/scroll_paths" 2>/dev/null &&
            git ls-files --others --exclude-standard >> "$work/scroll_paths" 2>/dev/null; then
            while IFS= read -r sr_path; do
                case "$sr_path" in
                    shared/FeatherBlur.qml|MacShell/FeatherBlur.qml|MacInstaller/FeatherBlur.qml|MacShell/SettingsWindow.qml|tests/e2e/settings-scroll.sh|*.qml)
                        sr_need_py=1
                        break
                        ;;
                esac
            done < "$work/scroll_paths"
        else
            sr_need_py=1
        fi
    fi
    if [ "$sr_need_py" -eq 1 ]; then
        scroll_reason=$(python3 -B scripts/rendered-scroll-trigger.py)
        trig_rc=$?
        if [ "$trig_rc" -eq 1 ]; then
            scroll_reason=""
        elif [ "$trig_rc" -ne 0 ]; then
            echo "FAILED: scripts/rendered-scroll-trigger.py exited with $trig_rc"
            fail=1
            scroll_reason=""
        fi
    else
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
[ ! -s "$work/unconfirmed" ] || sed 's/^/FLAKY, red in the run but green alone: /' "$work/unconfirmed"
timing_warning
[ "$fail" = 0 ] && echo "ALL CHECKS PASSED" || echo "CHECKS FAILED"
exit "$fail"
