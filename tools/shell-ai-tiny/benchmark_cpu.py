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
import http.client
import importlib.util
import json
import os
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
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


def _load_ai_core():
    """Load MacShell/assets/ai_core.py without writing bytecode next to installed assets."""
    path = os.path.abspath(os.path.join(HERE, "..", "..", "MacShell", "assets", "ai_core.py"))
    spec = importlib.util.spec_from_file_location("macshell_ai_core_bench", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


AI_CORE = _load_ai_core()


def build_server_cmd(model: str, port: int, ctx: int, threads: int,
                     grammar_path: str | None = None,
                     ai_core_mod=None) -> list[str]:
    """Build a strict CPU-only llama-server command (real binary, never the gpu-job wrapper)."""
    core = ai_core_mod if ai_core_mod is not None else AI_CORE
    cmd = [*core.cpu_llama_prefix(), "-m", model,
           "--host", "127.0.0.1", "--port", str(port),
           "-ngl", "0", "--device", "none",
           "-c", str(ctx), "-t", str(threads), "-np", "1", "--no-warmup",
           "-fa", "on", "--jinja", "--no-webui"]
    if grammar_path is not None:
        cmd += ["--grammar-file", grammar_path]
    return cmd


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


def chat(conn: http.client.HTTPConnection, user: str, max_tokens: int,
         timeout: float) -> str:
    """Send one prompt over an existing keep-alive HTTPConnection."""
    body = {
        "model": "x",
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                     {"role": "user", "content": user}],
    }
    payload = json.dumps(body).encode("utf-8")
    conn.timeout = timeout
    if conn.sock is not None:
        conn.sock.settimeout(timeout)
    conn.request("POST", "/v1/chat/completions", body=payload,
                 headers={"Content-Type": "application/json"})
    resp = conn.getresponse()
    raw = resp.read()
    if resp.status != 200:
        raise RuntimeError(f"chat HTTP {resp.status}: {raw[:200]!r}")
    data = json.loads(raw)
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
    grammar_arg = None if args.no_server_grammar else args.grammar
    cmd = build_server_cmd(args.model, port, args.ctx, args.threads, grammar_arg)
    sys.stderr.write("starting: " + " ".join(cmd) + "\n")
    log = tempfile.NamedTemporaryFile(prefix="macshell-tiny-bench-", suffix=".log", delete=True)
    proc = None
    conn = None
    try:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        wait_health(port, proc)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)

        def _request(user: str, max_tokens: int) -> str:
            nonlocal conn
            assert conn is not None
            try:
                return chat(conn, user, max_tokens, 60)
            except Exception:
                conn.close()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                raise

        # warm-up (prefix cache)
        for _ in range(2):
            try:
                _request("hallo", 8)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"  warmup: {e}\n")

        results, lat = [], []
        for i, item in enumerate(items, 1):
            t0 = time.perf_counter()
            try:
                pred = _request(item["input"], args.max_tokens)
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
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        if conn is not None:
            conn.close()
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
