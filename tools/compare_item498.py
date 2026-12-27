#!/usr/bin/env python3
"""Paired A/B runner for Item 498: alternates a base tree and the working tree in one process.

  python3 -I tools/compare_item498.py --base /tmp/item498-base --repeat 9 [--json FILE]

A separate-process benchmark drifts with machine load; alternating base/candidate pairs and
reporting the per-pair ratio (candidate_ms / base_ms) keeps that drift in both arms.
Only the CLI cold-start commands and the pure helper functions are compared.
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
CMDS = (("shell-ai", "config"), ("shell-ai-status", "status"),
        ("notif-ai", "status"), ("writing-tools", "config"), ("live-transcribe", "status"))


def script_for(root: Path, name: str) -> Path:
    base = "shell-ai" if name.startswith("shell-ai") else name
    return root / "MacShell" / "assets" / f"{base}.py"


def one(cmd: list[str]) -> float:
    t0 = time.perf_counter()
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return (time.perf_counter() - t0) * 1000.0


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--repeat", type=int, default=9)
    ap.add_argument("--json", default="")
    a = ap.parse_args(argv[1:])
    if a.repeat < 1:
        ap.error("--repeat must be at least 1")
    base = Path(a.base).resolve()
    if not base.is_dir():
        ap.error(f"--base directory not found: {base}")
    if not script_for(base, "shell-ai").is_file():
        ap.error(f"--base has no MacShell/assets/shell-ai.py: {base}")
    out: dict = {"repeat": a.repeat, "cmd": {}, "fn": {}}
    for name, sub in CMDS:
        b_script, c_script = script_for(base, name), script_for(REPO, name)
        if not b_script.is_file() or not c_script.is_file():
            continue
        bcmd = [sys.executable, "-I", str(b_script), sub]
        ccmd = [sys.executable, "-I", str(c_script), sub]
        bms, cms = [], []
        for _ in range(a.repeat):
            bms.append(one(bcmd)); cms.append(one(ccmd))
        out["cmd"][name] = {"base_ms": round(statistics.median(bms), 2),
                            "cand_ms": round(statistics.median(cms), 2),
                            "ratio": round(statistics.median(cms) / statistics.median(bms), 3),
                            "pairs": [[round(x, 1), round(y, 1)] for x, y in zip(bms, cms)]}
    mb = load(script_for(base, "shell-ai"), "cmp_base_shellai")
    mc = load(script_for(REPO, "shell-ai"), "cmp_cand_shellai")
    fn_cases = {
        "load_config": (lambda m: m.load_config(), 300),
        "find_models": (lambda m: m.find_models(), 40),
        "validate_action": (lambda m: m.validate_action("set_volume", {"percent": 40}), 3000),
        "build_llama_cmd": (lambda m: m.build_llama_cmd("/tmp/m.gguf", 1, Path("/tmp/k"), server="/tmp/s"), 1000),
        "resolve_tiny_model": (lambda m: m.resolve_tiny_model(), 1000),
    }
    for key, (fn, n) in fn_cases.items():
        bt, ct = [], []
        for _ in range(n):
            t0 = time.perf_counter(); fn(mb); bt.append((time.perf_counter() - t0) * 1e6)
            t0 = time.perf_counter(); fn(mc); ct.append((time.perf_counter() - t0) * 1e6)
        out["fn"][key] = {"base_us": round(statistics.median(bt), 3), "cand_us": round(statistics.median(ct), 3),
                          "ratio": round(statistics.median(ct) / statistics.median(bt), 3)}
    text = json.dumps(out, indent=2)
    print(text)
    if a.json:
        Path(a.json).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
