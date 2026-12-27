#!/usr/bin/env python3
"""Item 498 benchmark helper: measures the Python AI helpers and their hot functions.

  python3 -I tools/bench_item498.py [--rev DIR] [--repeat N] [--json FILE]

Measures CLI cold-start wall time (median of N runs) and in-process function cost for
assets/shell-ai.py, assets/notif-ai.py, assets/live-transcribe.py and assets/writing-tools.py.
Run it on two revisions (or before/after an edit) and compare the same keys.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import importlib.util
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def assets_dir(rev: str | None) -> Path:
    return Path(rev).resolve() / "MacShell" / "assets" if rev else REPO / "MacShell" / "assets"


def bench_cmd(cmd: list[str], repeat: int) -> dict:
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                       env={**os.environ, "HOME": os.environ.get("HOME", "/tmp")})
        times.append((time.perf_counter() - t0) * 1000.0)
    return {"median_ms": round(statistics.median(times), 2), "min_ms": round(min(times), 2),
            "runs_ms": [round(t, 1) for t in times]}


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def bench_fn(fn, repeat: int = 200) -> float:
    fn()
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        times.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(times), 4)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rev", default="")
    ap.add_argument("--repeat", type=int, default=12)
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv[1:])
    if args.repeat < 1:
        ap.error("--repeat must be at least 1")
    A = assets_dir(args.rev or None)
    if not A.is_dir():
        ap.error(f"--rev assets directory not found: {A}")
    out: dict = {"assets": str(A), "cmd": {}, "fn": {}}
    for name, sub in (("shell-ai", "config"), ("shell-ai-status", "status"),
                      ("notif-ai", "status"), ("writing-tools", "config"),
                      ("live-transcribe", "status")):
        script = A / ("shell-ai.py" if name.startswith("shell-ai") else f"{name}.py")
        if script.is_file():
            out["cmd"][name] = bench_cmd([sys.executable, "-I", str(script), sub], args.repeat)
    if (A / "shell-ai.py").is_file():
        m = load_module(A / "shell-ai.py", "i498_shellai")
        out["fn"]["load_config"] = bench_fn(m.load_config)
        out["fn"]["find_models"] = bench_fn(m.find_models, 50)
        qs = ["set_volume percent=40", "open_app name=\"firefox\"", "chat"]
        out["fn"]["parse_wire"] = bench_fn(lambda: [m.parse_wire(q) for q in qs], 300)
        out["fn"]["validate_action"] = bench_fn(lambda: m.validate_action("set_volume", {"percent": 40}), 2000)
        out["fn"]["build_llama_cmd"] = bench_fn(
            lambda: m.build_llama_cmd("/tmp/m.gguf", 1234, Path("/tmp/k"), server="/tmp/s"), 1000)
        out["fn"]["resolve_tiny_model"] = bench_fn(m.resolve_tiny_model, 500)
    if (A / "notif-ai.py").is_file():
        n = load_module(A / "notif-ai.py", "i498_notifai")
        samples = {"parse_summary": "Summary: 3 new messages: tonight, file on its way, thanks",
                   "parse_triage": "PRIORITY: urgent", "parse_replies": "Yes, see you later\nIn 10 minutes\nThanks"}
        for fn_name, sample in samples.items():
            fn = getattr(n, fn_name, None)
            if fn:
                out["fn"][f"notif.{fn_name}"] = bench_fn(lambda f=fn, t=sample: f(t), 1500)
    text = json.dumps(out, indent=2)
    print(text)
    if args.json:
        Path(args.json).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
