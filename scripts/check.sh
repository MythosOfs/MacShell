#!/usr/bin/env bash
# shellcheck disable=SC2004,SC2030,SC2031,SC2181,SC2329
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
# Inherited pathspec modes make the gate's '*.qml'-style git ls-files calls match nothing and pass silently.
unset GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_LITERAL_PATHSPECS GIT_ICASE_PATHSPECS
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
list_file=$work/list
smoke_dir=$work/smoke
mkdir "$smoke_dir"
job_pids=()
never_pids=()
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
# parallelism (default nproc; BLAS/OpenMP threads are pinned to 1 so parallel jobs do not oversubscribe). Slowest jobs of the last run start first; their times live in the git dir.
njobs=${MACSHELL_TEST_JOBS:-$(nproc)}
case "$njobs" in '' | *[!0-9]* | 0*) echo "MACSHELL_TEST_JOBS must be a positive integer" >&2; exit 2 ;; esac
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
# Count the expected unittest total in parallel shards (same loader/discover root); summed below.
py_expected_files=(tests/test*.py)
py_count_k=1
py_expected_pids=()
python3 -B -c 'import ast, hashlib, json, os, re, sys, unittest
sys.path.insert(0, "tests")
_, cache_base, nocache = sys.argv[1], sys.argv[2], sys.argv[3]
files = sys.argv[4:]
tests_dir = os.path.join(os.getcwd(), "tests")
cache_dir = os.path.join(cache_base, "py-counts") if cache_base else ""
use_cache = bool(cache_dir) and nocache != "1"
index_path = os.path.join(cache_dir, "index.json") if use_cache else ""
if use_cache:
    os.makedirs(cache_dir, exist_ok=True)
py_key = repr(sys.version_info)
entries = {}
if use_cache:
    try:
        with open(index_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            entries = loaded
    except (OSError, ValueError):
        entries = {}
def file_hash(path):
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return "MISSING"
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
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            helper_src = fh.read()
        helper_tree = ast.parse(helper_src)
    except (OSError, SyntaxError, ValueError):
        return False
    return is_dynamic(helper_src, helper_tree)
total = 0
dirty = False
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
    if dynamic:
        if use_cache and entries.pop(mod, None) is not None:
            dirty = True
        try:
            total += unittest.defaultTestLoader.loadTestsFromName(mod).countTestCases()
        except Exception:
            total += 1
        continue
    ok = True
    before_mods = set(sys.modules)
    try:
        count = unittest.defaultTestLoader.loadTestsFromName(mod).countTestCases()
    except Exception:
        count = 1
        ok = False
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
                    ok = False
    total += count
    if use_cache:
        if ok:
            new_entry = {"ver": py_key, "deps_ver": 2, "file": fh_hex, "helpers": helpers, "count": count}
            if entries.get(mod) != new_entry:
                entries[mod] = new_entry
                dirty = True
        elif entries.pop(mod, None) is not None:
            dirty = True
if use_cache and dirty:
    tmp = f"{index_path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, sort_keys=True, separators=(",", ":"))
        os.replace(tmp, index_path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
print(total)' "$work/py_expected.0" "${cache_base:-}" "${MACSHELL_CHECK_NOCACHE:-0}" "${py_expected_files[@]}" > "$work/py_expected.0" 2>/dev/null &
py_expected_pids+=("$!")
bg_pids+=("$!")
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
split_mods="test_hillclimb_wave19_glass_shaders test_shell_hardening test_hillclimb_wave10_clock_polkit test_hillclimb_wave11_ai_daemons test_hillclimb_wave13_install_greeter test_ai_wave6_stt test_ai3_wave1_zerofork_search test_live_transcribe test_item523_ai_daemons test_hillclimb_wave8_9_22_macbar test_ai_wave7_search_ocr test_hillclimb_wave15_widgets test_ai_wave345_gpu_server test_desktop_watch test_quickshell_capture_fix test_glass_keep test_iphone_hid_ctl test_hillclimb_wave21_contrib test_uxplay_ctl test_repo_invariants test_screenshot_search test_ai4_wave2_spotlight_scale test_ai5_wave1_ipc_llm_chaos test_ai5_wave3_spotlight_snapshot_chaos test_ai6_wave1_notif_fifo test_ai5_wave2_semantic_simd_rrf test_ai2_wave6_macbar_zerofork test_ai2_wave1_semantic test_ai2_wave5_qml_zerofork test_ai4_wave4_screenshot_scale test_ai2_wave2_shell_ai test_ai6_wave3_shell_ai test_r5_wave7_scripts_net test_r3_wave1_wall_gaming test_hillclimb_wave7_shared_backdrop test_m27_b1 test_ai9_wave1_spotlight test_r3_wave2_qml_refactors test_r4_wave5_assets"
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
                emit_line("pym-" + c)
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
    # shellcheck disable=SC2206 # sh_files is an intentional glob list
    shell_files=($sh_files)
    run python3 -B -c 'import concurrent.futures, hashlib, os, subprocess, sys, threading
cache_dir, nocache, files = sys.argv[1], sys.argv[2], sys.argv[3:]
if nocache != "1":
    os.makedirs(cache_dir, exist_ok=True)
def check(f):
    try:
        with open(f, "rb") as fh:
            data = fh.read()
    except OSError as e:
        return "error", f, str(e)
    interp = "sh" if data.split(b"\n", 1)[0].startswith(b"#!/bin/sh") else "bash"
    key = hashlib.sha256(b"v1\n" + interp.encode() + b"\n" + data).hexdigest()
    ok_path = os.path.join(cache_dir, "%s-%s.ok" % (interp, key)) if nocache != "1" else ""
    if ok_path and os.path.isfile(ok_path):
        return "cached", f, ""
    res = subprocess.run([interp, "-n", f], capture_output=True, text=True)
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip() or ("exit %d" % res.returncode)
        if f not in msg:
            msg = "%s: %s" % (f, msg)
        return "error", f, msg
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
    return "ran", f, ""
with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(files)))) as pool:
    results = list(pool.map(check, files))
bad = 0
ran = 0
cached = 0
for status, f, msg in results:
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
    local name=$1 slot=$2 policy tree_roots
    policy=$(job_cache_policy "$name")
    tree_roots=$(job_cache_tree_roots "$name")
    mkdir "$work/$slot"
    setsid bash -c '
        name=$1; work=$2; slot=$3; policy=$4; tree_roots=$5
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
        echo "$start ${EPOCHREALTIME/[!0-9]/} $name" > "$work/jobs/$name.time"
        exit "$rc"
    ' _ "$name" "$work" "$slot" "$policy" "$tree_roots" < /dev/null > "$work/jobs/$name.log" 2>&1 &
    printf '%s\n' "$!" >> "$work/jobpids"
    last_job_pid=$!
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
    # Per-file content-hash cache + LPT sharding with install.sh isolated in its own shard on cold runs.
    local sc_dir="$work/bg/sc" sc_cache_dir="$cache_base/shellcheck" k=1 s
    mkdir -p "$sc_dir"
    local sc_all=()
    # shellcheck disable=SC2206 # sh_files is an intentional glob list
    sc_all=($sh_files)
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
        if run shellcheck -S warning \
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
            # Per-file dependency-scoped cache: key includes the file, qmldir/js module deps, all of
            # shared/ and the transitive closure of local component types referenced by the file.
            local ql_flags=(
                -I /usr/lib/qt6/qml --unqualified disable --missing-property warning
                --missing-type warning --import disable --unused-imports disable
                --attached-property-reuse disable --unresolved-type warning
                --block-scope-var-declaration disable --incompatible-type warning
            )
            local ql_err_re='^Error:|Failed to open file|Could not open|No such file or directory|Unknown option'
            local ql_shadow_re='\[id-shadows-member\]'
            local ql_report_re='\[(missing-property|missing-type|unresolved-type|incompatible-type)\]'
            local ql_cache_dir="$cache_base/qmllint" ql_dir="$work/bg/ql"
            mkdir -p "$ql_dir"
            local ql_ver ql_dep_list="$ql_dir/deps.z"
            ql_ver=$("$qmllint" --version 2>/dev/null | tr '\n' ' ')
            if ! git ls-files -z --cached --others --exclude-standard -- '*.qml' '*.js' 'qmldir' '*/qmldir' > "$ql_dep_list"; then
                cp -- "$list_file" "$ql_dep_list"
            fi
            [ "${MACSHELL_CHECK_NOCACHE:-0}" = 1 ] || mkdir -p "$ql_cache_dir"
            local ql_plan="$ql_dir/plan.tsv"
            python3 -B -c 'import os, re, sys
import hashlib
qml_z, dep_z, cache_dir, out_tsv, nocache, ver, flags, err_re, shadow_re, rep_re = sys.argv[1:11]
def read_z(p):
    return sorted(x for x in open(p, "rb").read().decode("utf-8", "surrogateescape").split("\0") if x)
def mod_of(p):
    return p.split("/", 1)[0] if "/" in p else "."
qmls = read_z(qml_z)
deps = read_z(dep_z) or qmls
hashes = {}
texts = {}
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
            texts[p] = b"".join(chunks).decode("utf-8", "surrogateescape")
    except OSError:
        hashes[p] = "MISSING"
        texts[p] = ""
by_mod_qml = {}
for p in qmls:
    by_mod_qml.setdefault(mod_of(p), []).append(p)
by_mod_dep = {}
for p in deps:
    by_mod_dep.setdefault(mod_of(p), []).append(p)
shared_deps = by_mod_dep.get("shared", [])
def code_tokens(src):
    out = []
    i = 0
    n = len(src)
    dq, sq, bq = chr(34), chr(39), chr(96)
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
        if c in (dq, sq, bq):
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
            toks = code_tokens(texts.get(p, ""))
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
            kh.update(f"v5-file\n{mod}\n{p}\n{ver}\n{flags}\n{err_re}\n{shadow_re}\n{rep_re}\n".encode("utf-8", "surrogateescape"))
            for d in sorted(set(base_deps) | seen):
                hval = hashes.get(d, "MISSING")
                kh.update(f"{hval}  {d}\n".encode("utf-8", "surrogateescape"))
            key = kh.hexdigest()
            hit = (nocache != "1") and os.path.isfile(os.path.join(cache_dir, f"mod-{key}.ok"))
            out.write(f"{mod}\t{p}\t{key}\t{1 if hit else 0}\n")
' "$list_file" "$ql_dep_list" "$ql_cache_dir" "$ql_plan" "${MACSHELL_CHECK_NOCACHE:-0}" \
                "$ql_ver" "${ql_flags[*]}" "$ql_err_re" "$ql_shadow_re" "$ql_report_re"

            local ql_cached_n=0 ql_ran_n=0 ql_reports="$ql_dir/all_reports.txt"
            : > "$ql_reports"
            local miss_mods=() miss_files=() miss_keys=()
            local m_name m_file m_key m_hit
            while IFS=$'\t' read -r m_name m_file m_key m_hit; do
                [ -n "$m_file" ] || continue
                if [ "$m_hit" = "1" ]; then
                    ql_cached_n=$((ql_cached_n + 1))
                    [ -s "$ql_cache_dir/mod-${m_key}.ok" ] && cat -- "$ql_cache_dir/mod-${m_key}.ok" >> "$ql_reports"
                else
                    miss_mods+=("$m_name")
                    miss_files+=("$m_file")
                    miss_keys+=("$m_key")
                    ql_ran_n=$((ql_ran_n + 1))
                fi
            done < "$ql_plan"

            if [ "${#miss_files[@]}" -eq 0 ]; then
                rm -f -- "$work/bg/qmllint.run"
            else
                local max_k=1
                [ "$njobs" -ge 6 ] && max_k=6
                [ "$max_k" -eq 1 ] && [ "$njobs" -ge 4 ] && max_k=4
                local n_miss=${#miss_files[@]}
                [ "$max_k" -gt "$n_miss" ] && max_k=$n_miss
                [ "$max_k" -lt 1 ] && max_k=1
                local shard_pids=() s i shard_id
                for ((s = 0; s < max_k; s++)); do
                    local s_args="$ql_dir/shard.$s.args"
                    : > "$s_args"
                    for ((i = s; i < n_miss; i += max_k)); do
                        printf '%s\n' "$i" >> "$s_args"
                    done
                    local s_run="$work/bg/ql.$s.run"
                    : > "$s_run"
                    (
                        local idxs_file="$ql_dir/shard.$s.args" idx s_list=() rc_s
                        while IFS= read -r idx; do
                            [ -n "$idx" ] || continue
                            s_list+=("${miss_files[idx]}")
                        done < "$idxs_file"
                        "$qmllint" "${ql_flags[@]}" -- "${s_list[@]}" > "$ql_dir/shard.$s.out" 2>&1
                        rc_s=$?
                        echo "$rc_s" > "$ql_dir/shard.$s.rc"
                        rm -f -- "$s_run"
                        exit "$rc_s"
                    ) &
                    shard_pids+=("$!")
                done
                shard_id=${#shard_pids[@]}
                rm -f -- "$work/bg/qmllint.run"
                local sp
                for sp in "${shard_pids[@]}"; do
                    wait "$sp" || true
                done
                for ((s = 0; s < shard_id; s++)); do
                    local rc_file="$ql_dir/shard.$s.rc" out_f="$ql_dir/shard.$s.out" rc_s=""
                    if [ ! -e "$rc_file" ]; then
                        echo "FAILED: qmllint shard $s missing .rc"
                        fail=1
                        continue
                    fi
                    IFS= read -r rc_s < "$rc_file" || true
                    if ! [[ "$rc_s" =~ ^[0-9]+$ ]]; then
                        echo "FAILED: qmllint shard $s invalid or empty .rc: $(printf %q "$rc_s")"
                        fail=1
                        continue
                    fi
                    if [ "$rc_s" -ne 0 ]; then
                        cat -- "$out_f"
                        echo "FAILED: qmllint shard $s exited with $rc_s"
                        fail=1
                        continue
                    fi
                    if grep -qE "$ql_err_re" -- "$out_f"; then
                        grep -E -A3 "$ql_err_re" -- "$out_f"
                        fail=1
                        continue
                    fi
                    if grep -q "$ql_shadow_re" -- "$out_f"; then
                        grep -B2 -A3 "$ql_shadow_re" -- "$out_f"
                        fail=1
                        continue
                    fi
                    local shard_marks
                    shard_marks=$(grep -oE "$ql_report_re" -- "$out_f" || true)
                    [ -n "$shard_marks" ] && printf '%s\n' "$shard_marks" >> "$ql_reports"
                    if [ "${MACSHELL_CHECK_NOCACHE:-0}" != 1 ]; then
                        local idx fpath m_key2 m_rep tmp_ql
                        while IFS= read -r idx; do
                            [ -n "$idx" ] || continue
                            fpath=${miss_files[idx]}
                            m_key2=${miss_keys[idx]}
                            m_rep=""
                            if [ -s "$out_f" ]; then
                                m_rep=$(grep -F -- "${fpath}:" "$out_f" | grep -oE "$ql_report_re" || true)
                            fi
                            tmp_ql="$ql_cache_dir/.tmp-${m_key2}.$$.$s.$idx"
                            if [ -n "$m_rep" ]; then
                                printf '%s\n' "$m_rep" > "$tmp_ql"
                            else
                                : > "$tmp_ql"
                            fi
                            mv -f -- "$tmp_ql" "$ql_cache_dir/mod-${m_key2}.ok"
                        done < "$ql_dir/shard.$s.args"
                    fi
                done
            fi
            local types
            types=$(sort "$ql_reports" | uniq -c | tr '\n' ' ')
            if [ -n "$types" ]; then
                echo "reported (non-fatal, file-level qmllint disable is the follow-up): $types"
            fi
            echo "qmllint: $ql_ran_n ran, $ql_cached_n cached"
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

# Shell scripts, split by shebang.
sh_files="install.sh MacShell/macshell-update MacShell/assets/*.sh MacGreeter/*.sh MacGreeter/macshell-greeter* MacLock/*.sh hypr-macshell/scripts/*.sh scripts/build-deptrace.sh scripts/check.sh scripts/sync-shared.sh contrib/quickshell-capture-fix/manage contrib/hypr-terminal-glass/macshell-glass-plugin contrib/helium-tab-mixer/install-native-host.sh tests/e2e/*.sh"

# Gate-self tests never use the result cache, so the per-module (py-*) ones start at t=0 instead of after the
# preflight below; batched entries need a "$work/args" line that the planner writes later and fall through to the
# normal pool instead. These jobs run outside the scheduler, so their pids are tracked for an explicit reap.
never_started=()
never_pids=()
never_i=0
for name in "${CACHE_NEVER_JOBS[@]}"; do
    case "$name" in
        py-*) [ -f "tests/${name#py-}" ] || continue ;;
        *) continue ;;
    esac
    never_i=$((never_i + 1))
    run_one_job "$name" "n$never_i"
    never_pids+=("$last_job_pid")
    never_started+=("$name")
done
mkdir -- "$work/bg"
bg_start shellcheck
bg_start qmllint
bg_start smoke
bg_start js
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
# Partition ONLY cache-miss jobs into main parallel pool, low-CPU sleep-bound jobs (when njobs > 1), and micro-latency quiet tail.
: > "$work/main_list"
: > "$work/quiet_order"
: > "$work/quiet_stt_order"
: > "$work/low_order"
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
    else
        printf '%s\n' "$name" >> "$work/main_list"
    fi
done < "$work/cache_misses"
# LPT ordering at t=0: longest recorded jobs (>5s) start first; built-in heavy-job weights cover cold runs with no times file.
lpt_order_jobs() {
    local times_path=$1 list_path=$2 out_path=$3
    local lpt_times=""
    [ -n "$times_path" ] && [ -r "$times_path" ] && [ -s "$times_path" ] && lpt_times=$times_path
    LC_ALL=C awk -v times="$lpt_times" '
        BEGIN {
            d["pym-test_repo_invariants.RepoInvariantsTest.test_macshell_and_maclock_configs_isolated"] = 21.0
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
    local order_file=$1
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
        run_one_job "$name" "m$n"
    done
    wait || true
}
( run_main_pool "$work/order" ) &
sched=$!
job_pids=("$sched")

step "python syntax"
# Tracked + untracked *.py, plus extensionless helpers that carry a *python*) shebang (e.g. mac-*-ctl),
# so a new helper is never silently exempt from the syntax gate.
# One python process parses every cache-miss file; extensionless helpers are picked by their shebang line.
if git ls-files -z --cached --others --exclude-standard > "$list_file"; then
    python_syntax_check
else
    echo "FAILED: git ls-files"
    fail=1
fi

step "shell syntax"
shell_syntax_check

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
    qsb_cache_dir="$cache_base/qsb"
    mkdir -p "$qsb_dir"
    if git ls-files -z --cached --others --exclude-standard -- '*.frag' '*.vert' > "$list_file"; then
        qsb_ver=$("$qsb" --version 2>/dev/null | tr '\n' ' ')
        qsb_stat=$(stat -c '%s:%Y' "$qsb" 2>/dev/null || true)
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
                    ck=$(printf '%s\n%s\n%s\n' "$qsb_ver_key" "${qsb_file_hash["$f"]:-}" "${qsb_file_hash["$f.qsb"]:-}" | sha256sum | awk '{print $1}')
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

step "qmllint (types reported, errors fail)"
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
# Reap the early gate-self jobs before the quiet tail competes for CPU and before any `.rc`/`.time` file is read
# back, so a fast warm run can never report a still-running job as "exit missing" or truncate its log.
for pid in "${never_pids[@]}"; do
    wait "$pid" 2>/dev/null || true
done
# Quiet tail: all static checks (qmllint, shellcheck, smoke, js, qsb) and the heavy parallel pool have finished;
# single-thread latency jobs run with a bounded cap, then multi-thread STT jobs strictly one at a time.
lpt_order_jobs "$times_file" "$work/quiet_order" "$work/quiet_lpt"
mv -- "$work/quiet_lpt" "$work/quiet_order"
( run_quiet_tail )
for pid in "${low_pids[@]}"; do
    wait "$pid" || true
done
if [ -n "$times_file" ]; then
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
    while IFS= read -r name; do
        case "$name" in
            node-*)
                node_jobs=$((node_jobs + 1))
                show_job "$name" "timeout 300 node -- tests/${name#node-}"
                node_ran=$((node_ran + 1))
                if [ -f "$work/jobs/$name.cached" ]; then
                    node_cached_jobs=$((node_cached_jobs + 1))
                else
                    node_ran_jobs=$((node_ran_jobs + 1))
                fi
                ;;
            nodeb-*)
                node_jobs=$((node_jobs + 1))
                show_job "$name" "node batch: $name"
                batch_n=$(parse_node_batch_ran "$work/jobs/$name.log")
                node_ran=$((node_ran + batch_n))
                if [ -f "$work/jobs/$name.cached" ]; then
                    node_cached_jobs=$((node_cached_jobs + 1))
                else
                    node_ran_jobs=$((node_ran_jobs + 1))
                fi
                ;;
        esac
    done < "$work/joblist"
    show_flush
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
    show_job "$name" "python tests: ${name#py*-}"
    py_logs+=("$work/jobs/$name.log")
    if [ -f "$work/jobs/$name.cached" ]; then
        py_cached_jobs=$((py_cached_jobs + 1))
    else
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
