#!/usr/bin/env python3
"""Item 546 wave 11 perf benchmark for the Python AI daemons (not part of check.sh).

  python3 -B tests/bench_hillclimb_wave11.py [--assets DIR] [--runs N]

DIR defaults to this checkout's MacShell/assets; point it at another checkout's assets (e.g. a `git worktree` of
main) for the before numbers. Prints one JSON object of medians. Everything runs on local fakes in a temp dir:
a fake llama-server, a private XDG_RUNTIME_DIR, a synthetic Zipf corpus, a closed loopback port as xerj URL.
"""
import argparse
import importlib.util
import json
import os
import pathlib
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent

FAKE_LLAMA = r'''
import os, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
time.sleep(float(os.environ.get("FAKE_LOAD_SEC", "0")))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = b'{"status":"ok"}'
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", port), H)
with open(os.environ["FAKE_READY"], "w") as f:
    f.write(repr(time.time()))
srv.serve_forever()
'''


def load(assets, name, file):
    spec = importlib.util.spec_from_file_location(name, assets / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def sandbox(t):
    (t / "run").mkdir(mode=0o700)
    (t / "cfg" / "macbar").mkdir(parents=True)
    llama = t / "llama-server"
    llama.write_text("#!" + sys.executable + " -I\n" + FAKE_LLAMA, encoding="utf-8")
    llama.chmod(0o755)
    (t / "model.gguf").write_bytes(b"GGUF" * 8)
    return {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"),
            "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache"),
            "MACSHELL_MODELS_DIR": str(t / "models"), "MACSHELL_LLAMA_SERVER": str(llama),
            "MACSHELL_XERJ_URL": f"http://127.0.0.1:{closed_port()}",
            "FAKE_READY": str(t / "ready"), "FAKE_LOAD_SEC": "0.6"}


def ctxt_switches(pid):
    total = 0
    for task in pathlib.Path(f"/proc/{pid}/task").iterdir():
        try:
            for line in (task / "status").read_text().splitlines():
                if line.startswith(("voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")):
                    total += int(line.split()[1])
        except OSError:
            pass
    return total


def bench_semantic(assets, env, runs):
    """PERF-106: fallback search over a 1500-document Zipf corpus, in-process and through the CLI."""
    os.environ.update(env)
    sem = load(assets, "bench_sem", "semantic-search.py")
    rnd = random.Random(11)
    letters = "abcdefghijklmnopqrstuvwxyzäöüß"
    vocab = list(dict.fromkeys("".join(rnd.choice(letters) for _ in range(rnd.randint(3, 11))) for _ in range(30000)))
    weights = [1 / (r + 1) for r in range(len(vocab))]
    docs = []
    for i in range(1500):
        words = rnd.choices(vocab, weights, k=rnd.randint(80, 700))
        docs.append({"id": f"file:/n/{i}", "kind": "file", "title": f"{words[0].title()} {i}.md",
                     "text": " ".join(words)[:4000], "path": f"/n/{i}.md", "mtime": 0.0})
    sem.materialize(docs)
    queries = [" ".join(rnd.choice(vocab[50:3000]) for _ in range(rnd.randint(1, 3))) for _ in range(30)]
    queries += [vocab[0], vocab[3] + " " + vocab[9], "zz"]
    per_query = []
    for q in queries:
        times = []
        for _ in range(runs):
            t0 = time.perf_counter()
            sem.fallback_search(q, 8)
            times.append(time.perf_counter() - t0)
        per_query.append(statistics.median(times) * 1000)
    cli = []
    for q in queries[:runs]:
        t0 = time.perf_counter()
        subprocess.run([sys.executable, "-I", "-B", str(assets / "semantic-search.py"), "search", q],
                       env=env, capture_output=True, check=True, timeout=30)
        cli.append((time.perf_counter() - t0) * 1000)
    return {"search_ms_median": round(statistics.median(per_query), 2),
            "cli_search_ms_median": round(statistics.median(cli), 1)}


def bench_idle(assets, env, runs):
    """PERF-110: context switches of the idle shell-ai daemon over 2 s, and stop-to-exit latency."""
    woke, stop = [], []
    env = dict(env, MACSHELL_SHELL_AI_IDLE="60")
    sock = pathlib.Path(env["XDG_RUNTIME_DIR"]) / "macshell-shell-ai.sock"
    for _ in range(runs):
        p = subprocess.Popen([sys.executable, "-I", "-B", str(assets / "shell-ai.py"), "serve"], env=env)
        try:
            end = time.monotonic() + 10
            while not sock.exists() and time.monotonic() < end:
                time.sleep(0.02)
            time.sleep(0.5)
            before = ctxt_switches(p.pid)
            time.sleep(2.0)
            woke.append(ctxt_switches(p.pid) - before)
            t0 = time.monotonic()
            s = socket.socket(socket.AF_UNIX)
            s.settimeout(5)
            s.connect(str(sock))
            s.sendall(b'{"op":"stop"}\n')
            s.recv(4096)
            s.close()
            p.wait(timeout=5)
            stop.append((time.monotonic() - t0) * 1000)
        finally:
            p.kill()
            p.wait()
    return {"idle_wakeups_per_2s_median": statistics.median(woke), "stop_exit_ms_median": round(statistics.median(stop), 1)}


def bench_model_start(assets, env, runs):
    """PERF-111: /proc/net/tcp parses per model start and the delay from 'listening' to ensure_llama returning."""
    os.environ.update(env)
    host = load(assets, "bench_shell_ai", "shell-ai.py")
    core = host._core()
    real = core._core.listening_inodes
    calls, lag = [], []
    for _ in range(runs):
        n = [0]

        def counting(port):
            n[0] += 1
            return real(port)

        core._core.listening_inodes = counting
        slot = core.LlamaSlot()
        try:
            err = slot.ensure_llama(str(pathlib.Path(env["HOME"]) / "model.gguf"), tiny=True)
            done = time.time()
        finally:
            slot.stop_llama()
            core._core.listening_inodes = real
        if err:
            raise RuntimeError(err)
        calls.append(n[0])
        lag.append((done - float(pathlib.Path(env["FAKE_READY"]).read_text())) * 1000)
    return {"proc_net_parses_median": statistics.median(calls), "ready_lag_ms_median": round(statistics.median(lag), 1)}


def bench_runtime(assets, env, runs):
    """PERF-112: file opens and wall time per text_server_flags() call with an ai-runtime.json present."""
    cfg = pathlib.Path(env["XDG_CONFIG_HOME"]) / "macbar" / "ai-runtime.json"
    cfg.write_text(json.dumps({"textCtx": 4096, "textThreads": 4}), encoding="utf-8")
    os.environ.update(env)
    os.environ["MACSHELL_AI_CONFIG"] = str(cfg)
    rt = load(assets, "bench_rt", "ai_runtime.py")
    opens = [0]
    real_open = open

    def counting_open(*a, **k):
        opens[0] += 1
        return real_open(*a, **k)

    rt.open = counting_open
    rt.text_server_flags()
    opens[0] = 0
    rt.text_server_flags()
    per_call = opens[0]
    del rt.open
    us = []
    for _ in range(runs):
        t0 = time.perf_counter()
        for _ in range(1000):
            rt.text_server_flags()
        us.append((time.perf_counter() - t0) * 1000)          # ms per 1000 calls = µs per call
    return {"opens_per_flags_call": per_call, "flags_call_us_median": round(statistics.median(us), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default=str(ROOT / "MacShell" / "assets"))
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    assets = pathlib.Path(a.assets).resolve()
    out = {"assets": str(assets), "runs": a.runs}
    saved = dict(os.environ)
    for name, fn in (("perf106", bench_semantic), ("perf110", bench_idle), ("perf111", bench_model_start),
                     ("perf112", bench_runtime)):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                out[name] = fn(assets, sandbox(pathlib.Path(tmp)), a.runs)
            finally:
                os.environ.clear()
                os.environ.update(saved)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
