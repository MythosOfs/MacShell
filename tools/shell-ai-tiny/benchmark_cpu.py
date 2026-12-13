#!/usr/bin/env python3
"""Reiner CPU-Benchmark für das shell-ai tiny modell (Ryzen 7 5800X3D, 0 MB VRAM).

Startet llama-server (CPU, mit GBNF-Grammatik) und schickt alle Eval-Fälle durch das
Chat-Endpoint. Misst Accuracy (semantic/route/multi/chat), p50/p95-Latenz und Peak-RSS.

    python3 -I benchmark_cpu.py --model M.gguf --name Q8_0 --out result.json
    python3 -I benchmark_cpu.py --model M.gguf --name Q4_K_M --limit 20   # smoke

Die Grammatik (`--grammar-file`) gilt global für alle Generierungen, das Chat-Template
kommt aus dem GGUF (Gemma-Template, wie im Training). Das System-Prompt ist exakt das
Trainings-Prompt aus train_colab.SYSTEM_PROMPT, damit Inference == Training.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import eval as eval_mod  # noqa: E402
import gbnf  # noqa: E402
import train_colab  # noqa: E402

EVAL_SET = os.path.join(HERE, "eval_set.jsonl")
GRAMMAR = os.path.join(HERE, "shell_ai.gbnf")
SYSTEM_PROMPT = train_colab.SYSTEM_PROMPT


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_health(port: int, proc: subprocess.Popen, timeout: float = 180.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit(f"llama-server exited early (code {proc.returncode})")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.05)
    raise SystemExit("llama-server did not become healthy")


def chat(port: int, user: str, max_tokens: int, timeout: float) -> str:
    body = {
        "model": "x",
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user}],
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"].get("content") or ""


def peak_rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True)
    ap.add_argument("--name", default="model")
    ap.add_argument("--eval-set", default=EVAL_SET)
    ap.add_argument("--grammar", default=GRAMMAR)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--ctx", type=int, default=512)
    ap.add_argument("--max-tokens", type=int, default=64)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-server-grammar", action="store_true", help="do not pass GBNF to llama-server; validate offline")
    args = ap.parse_args(argv[1:])

    items = eval_mod.load_eval(args.eval_set)
    if args.limit:
        items = items[:args.limit]
    grammar = gbnf.load(args.grammar)

    port = free_port()
    cmd = ["llama-server", "-m", args.model, "--host", "127.0.0.1", "--port", str(port),
           "-c", str(args.ctx), "-t", str(args.threads), "-np", "1", "--no-warmup",
           "-fa", "on", "--jinja", "--no-webui"]
    if not args.no_server_grammar:
        cmd += ["--grammar-file", args.grammar]
    sys.stderr.write("starting: " + " ".join(cmd) + "\n")
    log = open(os.path.join("/tmp", f"bench-{args.name}.log"), "wb")
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)

    try:
        wait_health(port, proc)
        # warm-up (prefix cache)
        for _ in range(2):
            try:
                chat(port, "hallo", 8, 60)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"  warmup: {e}\n")

        results, lat = [], []
        for i, item in enumerate(items, 1):
            t0 = time.perf_counter()
            try:
                pred = chat(port, item["input"], args.max_tokens, 60)
            except Exception as e:  # noqa: BLE001
                pred = ""
                sys.stderr.write(f"  {item['id']}: {e}\n")
            dt = (time.perf_counter() - t0) * 1000.0
            lat.append(dt)
            r = eval_mod.score_item(item, pred, grammar)
            r["latency_ms"] = round(dt, 1)
            r["pred"] = pred
            results.append(r)
            if i % 25 == 0:
                sys.stderr.write(f"  {i}/{len(items)}\n")

        rss = peak_rss_mb(proc.pid)
        summary = eval_mod.summarize(results)
        valid = sorted(lat)
        summary["latency_ms"] = {
            "mean": round(statistics.fmean(lat), 1) if lat else None,
            "p50": round(valid[len(valid) // 2], 1) if valid else None,
            "p95": round(valid[min(len(valid) - 1, int(len(valid) * 0.95))], 1) if valid else None,
            "max": round(max(valid), 1) if valid else None,
        }
        summary["rss_mb"] = round(rss, 1)
        summary["model"] = args.model
        summary["name"] = args.name
        # keep the per-item predictions so error analysis never needs a re-run
        summary["items"] = results
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(summary, f, indent=2)
        print(json.dumps({k: summary[k] for k in
                          ("name", "n", "grammar_ok", "route_ok", "semantic_ok",
                           "exact_seq_ok", "latency_ms", "rss_mb")}, indent=2))
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
