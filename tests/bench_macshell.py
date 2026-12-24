#!/usr/bin/env python3
"""Reproducible MacShell performance baseline (Item 546, Phase 1B).

One call measures every hot path and writes median / p95 / min / max per metric:
    python3 -I tests/bench_macshell.py          (results: ~/.cache/macshell-bench/<worktree>/baseline-metrics.json)
Later hill-climb waves re-run the same line with another --json and compare:
    python3 -I tests/bench_macshell.py --json /tmp/new.json --compare ~/.cache/macshell-bench/<worktree>/baseline-metrics.json
(speedup = baseline median / new median, > 1 is faster).

Sections (--only a,b,...; all by default):
  static   source-tree metrics from scripts/bench-macshell.sh --no-live (timers, processes, images, ...)
  qml      headless QML runtime smoke (tests/qml_runtime_smoke.py): wall time + objects/timers exercised
  js       JS hot paths through node (tests/bench_js_hotpaths.mjs): Spotlight search/calculator, menus, Dock,
           Mission Control layout, Settings search, i18n, notifications, ... on small and large inputs
  py       Python/shell helpers the shell spawns (spotlight-search.py per keystroke on a 300 / 20000 file corpus,
           spotlight-providers.py, image-dims.py, recent-files.sh, about-info.sh) as subprocess wall time, plus the
           in-process file search, all with a throw-away HOME/runtime dir and no session variables
  ui       the isolated headless Hyprland stack (tests/e2e_interactive_hyprland.py --bench-ui): MacBar / Spotlight /
           Control Center / Dock / Mission Control latencies, shell cold start, idle CPU / wakeups / RSS
           (needs gpu-job; --no-ui skips it)
Nothing here touches the running desktop: no live qs, Hyprland, Wayland or X11 socket is read for input or written.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"

# R2-PERF-013 steady-state idle measurement contract (30-68 s window, threads sampled at >= 45 s)
DEFAULT_IDLE_WARMUP_S = 30.0
DEFAULT_IDLE_WINDOW_S = 38.0
DEFAULT_THREADS_SAMPLE_AT_S = 45.0


def detect_active_gpu_jobs(proc_root: Path = Path("/proc"), self_pid: int | None = None) -> dict:
    """Read-only check for active `gpu-job` processes belonging to the current UID."""
    uid = os.getuid()
    me = os.getpid() if self_pid is None else self_pid
    ancestors = {me}
    cur = me
    for _ in range(32):
        try:
            ppid = int((proc_root / str(cur) / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            break
        if ppid <= 1 or ppid in ancestors:
            break
        ancestors.add(ppid)
        cur = ppid
    pids: list[int] = []
    other_pids: list[int] = []
    try:
        entries = os.listdir(proc_root)
    except OSError:
        entries = []
    for d in entries:
        if not d.isdigit():
            continue
        p = proc_root / d
        try:
            if p.stat().st_uid != uid:
                continue
            parts = [c.decode(errors="replace") for c in (p / "cmdline").read_bytes().split(b"\0") if c]
        except OSError:
            continue
        if not parts:
            continue
        if any(os.path.basename(arg) == "gpu-job" for arg in parts[:2]):
            pid_i = int(d)
            pids.append(pid_i)
            if pid_i not in ancestors:
                other_pids.append(pid_i)
    pids.sort()
    other_pids.sort()
    return {
        "active_count": len(pids),
        "other_count": len(other_pids),
        "pids": pids,
        "other_pids": other_pids,
        "self_under_gpu_job": bool(os.environ.get("GPU_JOB_SUPERVISOR")),
    }


def stats(samples: list[float], unit: str) -> dict:
    s = sorted(x for x in samples if x is not None)
    if not s:
        return {"unit": unit, "n": 0}
    p95 = s[max(0, math.ceil(0.95 * len(s)) - 1)]
    return {"unit": unit, "n": len(s), "median": round(statistics.median(s), 4), "p95": round(p95, 4),
            "min": round(s[0], 4), "max": round(s[-1], 4), "mean": round(statistics.fmean(s), 4),
            "samples": [round(x, 4) for x in samples if x is not None]}


def sandbox_env(tmp: Path) -> dict:
    """A throw-away HOME/runtime dir without any session variables: helpers cannot reach the live desktop."""
    home = tmp / "home"
    rt = tmp / "run"
    for d in (home, rt, home / ".config", home / ".cache", home / ".local/share", home / ".local/state"):
        d.mkdir(parents=True, exist_ok=True)
    rt.chmod(0o700)
    return {"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "XDG_RUNTIME_DIR": str(rt),
            "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_DATA_HOME": str(home / ".local/share"), "XDG_STATE_HOME": str(home / ".local/state"),
            "PYTHONDONTWRITEBYTECODE": "1"}


def time_cmd(argv, env, runs: int, cwd=None, timeout=60) -> list[float]:
    out = []
    subprocess.run(argv, env=env, cwd=cwd, capture_output=True, timeout=timeout)       # warm the page cache
    for _ in range(runs):
        t0 = time.perf_counter()
        subprocess.run(argv, env=env, cwd=cwd, capture_output=True, timeout=timeout)
        out.append((time.perf_counter() - t0) * 1000)
    return out


def make_corpus(root: Path, n: int) -> None:
    words = "report invoice photo notes draft budget meeting summary project plan design todo backup music video".split()
    exts = ["txt", "md", "pdf", "png", "jpg", "odt", "py", "json"]
    for i in range(n):
        d = root / f"dir{i % 37}" / f"sub{i % 11}" / (f"deep{i % 5}" if i % 3 == 0 else "")
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{words[i % len(words)]}-{words[(i * 7) % len(words)]}-{i}.{exts[i % len(exts)]}"
        p.write_text(f"{words[i % len(words)]} line {i}\n" * (1 + i % 5))


# ───────────────────────────── sections ─────────────────────────────
def sec_static(runs: int, tmp: Path) -> dict:
    out = tmp / "static.json"
    subprocess.run(["bash", str(ROOT / "scripts/bench-macshell.sh"), "--no-live", "--json", str(out)], capture_output=True,
                   timeout=120)
    res = {}
    if out.exists():
        data = json.loads(out.read_text())
        for k, v in (data.get("static") or data).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                res[f"static.{k}"] = stats([float(v)], "count")
    return res


def sec_qml(runs: int, tmp: Path) -> dict:
    qml = shutil.which("qml6") or ("/usr/lib/qt6/bin/qml" if Path("/usr/lib/qt6/bin/qml").exists() else shutil.which("qml"))
    if not qml:
        return {"qml.skipped": {"unit": "", "n": 0, "note": "no qml6 runtime"}}
    times, seen, timers = [], [], []
    env = dict(os.environ)
    for k in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
        env.pop(k, None)
    for i in range(runs):
        t0 = time.perf_counter()
        r = subprocess.run([sys.executable, "-B", str(ROOT / "tests/qml_runtime_smoke.py"), "--qml", qml, "--tmp",
                            str(tmp / f"qml{i}")], capture_output=True, text=True, timeout=120, env=env)
        times.append((time.perf_counter() - t0) * 1000)
        for ln in r.stdout.splitlines():
            if ln.startswith("ok:"):
                parts = ln.split()[1:4]
                seen.append(float(parts[0]))
                timers.append(float(parts[1]))
    res = {"qml.runtime_smoke_wall_ms": stats(times, "ms")}
    if seen:
        res["qml.smoke_objects_walked"] = stats(seen, "count")
        res["qml.smoke_timers_found"] = stats(timers, "count")
    return res


def sec_js(runs: int, tmp: Path) -> dict:
    if not shutil.which("node"):
        return {}
    r = subprocess.run(["node", str(ROOT / "tests/bench_js_hotpaths.mjs"), "--runs", str(runs)], capture_output=True,
                       text=True, timeout=1200)
    data = json.loads(r.stdout or "{}")
    res = {}
    for k, v in data.items():
        if "error" in v:
            res[f"js.{k}"] = {"unit": "us/call", "n": 0, "error": v["error"]}
        else:
            res[f"js.{k}"] = dict(stats(v["samples"], "us/call"), iters=v["iters"])
    return res


def sec_py(runs: int, tmp: Path) -> dict:
    env = sandbox_env(tmp / "sb")
    home = Path(env["HOME"])
    py = [sys.executable, "-I"]
    res = {}
    res["py.interpreter_floor_ms"] = stats(time_cmd(py + ["-c", "pass"], env, runs), "ms")
    small, large = tmp / "corpus-small", tmp / "corpus-large"
    make_corpus(small, 300)
    make_corpus(large, 20000)
    ss = str(ASSETS / "spotlight-search.py")
    for name, root in (("300", small), ("20000", large)):
        for q in ("report", "zzqx"):
            res[f"py.spotlight_search.{name}files.{q}_ms"] = stats(time_cmd(py + [ss, "search", q, str(root)], env, runs), "ms")
    txt = next(small.rglob("*.txt"))
    res["py.spotlight_preview_ms"] = stats(time_cmd(py + [ss, "preview", str(txt)], env, runs), "ms")
    # in-process: the search itself without interpreter start
    import importlib.util
    spec = importlib.util.spec_from_file_location("spotlight_search", ss)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True        # no __pycache__ in MacShell/assets (repo invariant)
    spec.loader.exec_module(mod)
    for name, root in (("300", small), ("20000", large)):
        for q in ("report", "zzqx"):          # many hits (stops at the 40-result limit) / no hit (full walk)
            t = []
            mod.search_files(q, str(root))
            for _ in range(runs):
                t0 = time.perf_counter()
                mod.search_files(q, str(root))
                t.append((time.perf_counter() - t0) * 1000)
            res[f"py.search_files_inproc.{name}files.{q}_ms"] = stats(t, "ms")
    res["py.spotlight_providers.kit_ms"] = stats(
        time_cmd(py + [str(ASSETS / "spotlight-providers.py"), "search", "kit"], env, runs), "ms")
    png = tmp / "img.png"
    try:
        from PIL import Image
        Image.new("RGB", (640, 480), (40, 90, 200)).save(png)
        res["py.image_dims_ms"] = stats(time_cmd(py + [str(ASSETS / "image-dims.py"), str(png)], env, runs), "ms")
    except ImportError:
        pass
    # recent files: a populated fake HOME (Downloads/Documents/... + recently-used.xbel with 120 bookmarks)
    for d in ("Downloads", "Documents", "Desktop", "Pictures"):
        make_corpus(home / d, 500)
    xbel = home / ".local/share/recently-used.xbel"
    items = "".join(f'<bookmark href="file://{home}/Documents/file%20{i}.txt" added="2026-12-0{1 + i % 9}T10:00:00Z" '
                    f'modified="2026-12-0{1 + i % 9}T10:00:00Z" visited="2026-12-0{1 + i % 9}T10:00:00Z"/>\n' for i in range(120))
    xbel.write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n<xbel version="1.0">\n{items}</xbel>\n')
    res["sh.recent_files_2000files_ms"] = stats(time_cmd(["bash", str(ASSETS / "recent-files.sh"), "40"], env, runs), "ms")
    res["sh.about_info_ms"] = stats(time_cmd(["sh", str(ASSETS / "about-info.sh")], env, runs), "ms")
    return res


UI_METRIC_UNITS = {
    "cpu_ms_per_s": "ms/s",
    "wakeups_per_s": "1/s",
    "rss_mb": "MB",
    "pss_mb": "MB",
    "threads": "count",
    "_failed": "count",
    "_within_400ms": "count",
}


def build_ui_cmd(runs: int, out: Path, gpu_mode: str, idle_seconds: float,
                 idle_warmup: float = DEFAULT_IDLE_WARMUP_S,
                 threads_sample_at: float = DEFAULT_THREADS_SAMPLE_AT_S,
                 include_overlap: bool = True,
                 measure_warm_start: bool = True) -> list[str]:
    return [
        sys.executable, "-I", str(ROOT / "tests/e2e_interactive_hyprland.py"),
        "--bench-ui", str(runs),
        "--json", str(out),
        "--gpu-mode", gpu_mode,
        "--idle-warmup", str(idle_warmup),
        "--idle-seconds", str(idle_seconds),
        "--threads-sample-at", str(threads_sample_at),
        "--include-overlap" if include_overlap else "--no-include-overlap",
        "--measure-warm-start" if measure_warm_start else "--no-measure-warm-start",
    ]


def format_ui_metrics(data: dict) -> dict:
    """Map raw e2e_interactive_hyprland --bench-ui JSON into the bench_macshell metrics schema."""
    res = {}
    bench = data.get("bench_ui") or {}
    for k, v in bench.items():
        unit = next((u for s, u in UI_METRIC_UNITS.items() if k.endswith(s)), "ms")
        res[f"ui.{k}"] = stats(v, unit)
    res["ui._safety_all_ok"] = {"unit": "bool", "n": 1, "value": data.get("safety", {}).get("verdict", {}).get("all_ok")}
    res["ui._startup"] = {"unit": "", "n": 1, "value": data.get("startup")}
    if "bench_ui_meta" in data:
        res["ui._idle_meta"] = {"unit": "", "n": len(data.get("bench_ui_meta") or []), "value": data.get("bench_ui_meta")}
    return res


def sec_ui(runs: int, tmp: Path, gpu_mode: str, idle_seconds: float,
           idle_warmup: float = DEFAULT_IDLE_WARMUP_S,
           threads_sample_at: float = DEFAULT_THREADS_SAMPLE_AT_S,
           include_overlap: bool = True,
           measure_warm_start: bool = True) -> dict:
    out = tmp / "ui.json"
    cmd = build_ui_cmd(
        runs=runs, out=out, gpu_mode=gpu_mode, idle_seconds=idle_seconds,
        idle_warmup=idle_warmup, threads_sample_at=threads_sample_at,
        include_overlap=include_overlap, measure_warm_start=measure_warm_start,
    )
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    if not out.exists():
        return {"ui.error": {"unit": "", "n": 0, "error": f"exit {r.returncode}: {(r.stdout + r.stderr)[-600:]}"}}
    data = json.loads(out.read_text())
    return format_ui_metrics(data)


SECTIONS = ["static", "qml", "js", "py", "ui"]


def table(metrics: dict, base: dict | None) -> str:
    rows = ["| metric | unit | median | p95 | min | max | n |" + (" baseline | speedup |" if base else ""),
            "|---|---|---:|---:|---:|---:|---:|" + ("---:|---:|" if base else "")]
    for k, v in metrics.items():
        if "median" not in v:
            continue
        line = f"| `{k}` | {v['unit']} | {v['median']:g} | {v['p95']:g} | {v['min']:g} | {v['max']:g} | {v['n']} |"
        if base:
            b = (base.get(k) or {}).get("median")
            sp = (b / v["median"]) if b and v["median"] else None
            line += f" {b:g} | {sp:.2f}x |" if b is not None and sp else " – | – |"
        rows.append(line)
    return "\n".join(rows)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=7, help="repetitions per metric (median/p95 over these)")
    ap.add_argument("--ui-runs", type=int, default=7)
    # outside the worktree: a new entry in the repo root fails KillZeroGateTest of a check.sh running next to this
    ap.add_argument("--json", default=str(Path.home() / ".cache" / "macshell-bench" / ROOT.name / "baseline-metrics.json"),
                    help="results file (default %(default)s)")
    ap.add_argument("--md", default="", help="also write the Markdown table here")
    ap.add_argument("--only", default="", help="comma-separated sections: " + ",".join(SECTIONS))
    ap.add_argument("--no-ui", action="store_true", help="skip the headless Hyprland section")
    ap.add_argument("--gpu-mode", choices=["shared", "exclusive"], default="shared",
                    help="gpu-job class for the ui section (exclusive gives the quietest timings)")
    ap.add_argument("--idle-warmup", type=float, default=DEFAULT_IDLE_WARMUP_S,
                    help="seconds after shell start before steady-state idle sampling begins (default 30.0)")
    ap.add_argument("--idle-seconds", type=float, default=DEFAULT_IDLE_WINDOW_S,
                    help="steady-state idle sampling window in seconds (default 38.0 -> 30-68 s)")
    ap.add_argument("--threads-sample-at", type=float, default=DEFAULT_THREADS_SAMPLE_AT_S,
                    help="minimum shell age in seconds for thread-count sample (default 45.0, post-QThreadPool expiry)")
    ap.add_argument("--include-overlap", action=argparse.BooleanOptionalAction, default=True,
                    help="also measure the overlap idle layout (static window overlapping the Dock, R2-PERF-001 B)")
    ap.add_argument("--measure-warm-start", action=argparse.BooleanOptionalAction, default=True,
                    help="also measure warm-cache startup (shell_layers_ready_warm_ms, R2-PERF-007)")
    ap.add_argument("--compare", default="", help="baseline JSON: print speedup = baseline median / new median")
    return ap


def main() -> int:
    a = build_parser().parse_args()
    only = [s for s in (a.only.split(",") if a.only else SECTIONS) if s]
    if a.no_ui and "ui" in only:
        only.remove("ui")
    metrics: dict = {}
    t0 = time.time()
    load0 = list(os.getloadavg())
    gj0 = detect_active_gpu_jobs()
    with tempfile.TemporaryDirectory(prefix="msh-bench.") as d:
        tmp = Path(d)
        for sec in only:
            ts = time.time()
            print(f"== {sec}", file=sys.stderr, flush=True)
            fn = {"static": sec_static, "qml": sec_qml, "js": sec_js, "py": sec_py}.get(sec)
            if fn:
                metrics.update(fn(a.runs, tmp))
            elif sec == "ui":
                metrics.update(sec_ui(
                    a.ui_runs, tmp, a.gpu_mode, a.idle_seconds,
                    idle_warmup=a.idle_warmup,
                    threads_sample_at=a.threads_sample_at,
                    include_overlap=a.include_overlap,
                    measure_warm_start=a.measure_warm_start,
                ))
            print(f"   {sec} done in {time.time() - ts:.1f}s", file=sys.stderr, flush=True)
    gj1 = detect_active_gpu_jobs()
    meta = {
        "script": "tests/bench_macshell.py",
        "argv": sys.argv[1:],
        "runs": a.runs,
        "ui_runs": a.ui_runs,
        "gpu_mode": a.gpu_mode,
        "sections": only,
        "duration_s": round(time.time() - t0, 1),
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "git_head": subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
        "host": platform.node(),
        "cpu": next((ln.split(":", 1)[1].strip() for ln in open("/proc/cpuinfo") if ln.startswith("model name")), ""),
        "python": platform.python_version(),
        "node": subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip() if shutil.which("node") else "",
        "loadavg_start": load0,
        "loadavg_end": list(os.getloadavg()),
        "active_gpu_jobs_start": gj0,
        "active_gpu_jobs_end": gj1,
        "idle_profile": {
            "warmup_s": a.idle_warmup,
            "window_s": a.idle_seconds,
            "window_end_s": round(a.idle_warmup + a.idle_seconds, 1),
            "threads_sample_at_s": a.threads_sample_at,
            "include_overlap": a.include_overlap,
            "measure_warm_start": a.measure_warm_start,
        },
    }
    base = None
    if a.compare:
        base = json.loads(Path(a.compare).read_text()).get("metrics", {})
    out = Path(a.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"meta": meta, "metrics": metrics}, indent=1, ensure_ascii=False))
    md = table(metrics, base)
    if a.md:
        Path(a.md).write_text(md + "\n")
    print(md)
    errs = {k: v["error"] for k, v in metrics.items() if "error" in v}
    if errs:
        print("\nerrors:", json.dumps(errs, indent=1), file=sys.stderr)
    print(f"\nwrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
