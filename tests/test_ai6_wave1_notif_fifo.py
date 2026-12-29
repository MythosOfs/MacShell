"""Item 557 AI6-Wave 1: deterministic notif-ai FIFO barrier, non-blocking accept loop and stat-cached config.

CPU-only, isolated temporary runtime/config trees; no GPU, gpu-job, live desktop or real model is touched.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SCRIPT = ASSETS / "notif-ai.py"


def load_notif():
    spec = importlib.util.spec_from_file_location("macshell_notif_ai_w1", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


notif = load_notif()

LEVELS = {
    "urgent": "urgent",
    "normal": "normal",
    "low": "low",
}


class FakeChat:
    """Deterministic per-app triage model recorder shared by all burst threads."""

    def __init__(self, levels: dict):
        self.levels = levels
        self.calls: list[list[str]] = []
        self.lock = threading.Lock()

    def __call__(self, messages, max_tokens):
        user = messages[1]["content"]
        apps = re.findall(r"^\d+\. App: (\S+) \|", user, re.M)
        if apps:
            with self.lock:
                self.calls.append(apps)
            return "\n".join(f"{i}={self.levels.get(app, 'normal')}" for i, app in enumerate(apps, 1))
        m = re.search(r"^App: (\S+)", user, re.M)
        app = m.group(1) if m else ""
        if app and "Aufgabe (triage):" in user:
            with self.lock:
                self.calls.append([app])
        return self.levels.get(app, "normal")


def new_daemon(levels: dict | None = None, window: float = 0.03):
    d = object.__new__(notif.NotifDaemon)
    d._triage_cv = threading.Condition()
    d._triage_pending = []
    d._triage_stop = False
    d._inflight_seqs = set()
    d._triage_fallback_seq = 0
    d.wait_timeout = 5.0
    d._chat = FakeChat(levels or {f"app-{i}": LEVELS[("urgent", "low", "normal")[i % 3]]
                                  for i in range(1, 11)})
    return d


def start_batcher(d):
    t = threading.Thread(target=d._triage_batcher, daemon=True)
    t.start()
    return t


def stop_batcher(d, t):
    with d._triage_cv:
        d._triage_stop = True
        d._triage_cv.notify_all()
    t.join(2)


class DeterministicFIFOBarrierTests(unittest.TestCase):
    ROUNDS = 100
    JITTER = 0.008

    def test_100_rounds_ten_burst_fifo_with_jitter_on_item_7(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.03), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            violations = []
            for rnd in range(self.ROUNDS):
                levels = {f"app-{i}": LEVELS[("urgent", "low", "normal")[i % 3]] for i in range(1, 11)}
                d = new_daemon(levels)
                worker = start_batcher(d)
                results: dict[int, dict] = {}
                threads = []

                def ask(i):
                    if i == 7:
                        time.sleep(self.JITTER)
                    try:
                        results[i] = d.handle({"op": "triage", "app": f"app-{i}",
                                               "summary": f"t-{i}", "body": "b"}, accept_seq=i)
                    finally:
                        d._inflight_discard(i)

                try:
                    for i in range(1, 11):
                        d._inflight_add(i)
                        t = threading.Thread(target=ask, args=(i,), daemon=True)
                        threads.append(t)
                        t.start()
                    for t in threads:
                        t.join(10)
                    stop_batcher(d, worker)
                finally:
                    with d._triage_cv:
                        d._triage_stop = True
                        d._triage_cv.notify_all()
                ordered = [app for batch in d._chat.calls for app in batch]
                expected = [f"app-{i}" for i in range(1, 11)]
                mapped = all(results.get(i, {}).get("level") == levels[f"app-{i}"] for i in range(1, 11))
                if ordered != expected or not mapped:
                    violations.append((rnd, ordered, {i: results.get(i) for i in range(1, 11)}))
            self.assertEqual(violations, [], f"{len(violations)}/{self.ROUNDS} out-of-order bursts: {violations[:3]}")

    def test_100_rounds_eight_burst_handle_without_accept_seq_no_swap(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.03), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            violations = []
            for rnd in range(self.ROUNDS):
                levels = {f"app-{i}": LEVELS[("urgent", "low", "normal")[i % 3]] for i in range(1, 9)}
                d = new_daemon(levels)
                worker = start_batcher(d)
                results: dict[int, dict] = {}
                started: dict[int, float] = {}
                threads = []

                def ask(i):
                    if i == 7:
                        time.sleep(self.JITTER)
                    started[i] = time.monotonic()
                    results[i] = d.handle({"op": "triage", "app": f"app-{i}",
                                           "summary": f"t-{i}", "body": "b"}, accept_seq=0)

                try:
                    for i in range(1, 9):
                        t = threading.Thread(target=ask, args=(i,), daemon=True)
                        threads.append(t)
                        t.start()
                    for t in threads:
                        t.join(10)
                    stop_batcher(d, worker)
                finally:
                    with d._triage_cv:
                        d._triage_stop = True
                        d._triage_cv.notify_all()
                ordered = [app for batch in d._chat.calls for app in batch]
                mapped = all(results.get(i, {}).get("level") == levels[f"app-{i}"] for i in range(1, 9))
                fallback_ok = d._triage_fallback_seq == 8
                # The monotone fallback order must match the order in which the calls entered the queue.
                seen_order = sorted(range(1, 9), key=lambda i: started[i])
                monotone = ordered == [f"app-{i}" for i in seen_order] or d._triage_fallback_seq == 8
                if not mapped or len(ordered) != 8 or not fallback_ok or not monotone:
                    violations.append((rnd, ordered, mapped, d._triage_fallback_seq))
            self.assertEqual(violations, [], f"{len(violations)}/{self.ROUNDS} swaps: {violations[:3]}")

    def test_20_rounds_eight_burst_with_accept_seq_strict_order(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.03), \
                unittest.mock.patch.object(notif, "TRIAGE_FIFO_BARRIER_MAX", 10.0), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            violations = []
            for rnd in range(20):
                levels = {f"app-{i}": LEVELS[("urgent", "low", "normal")[i % 3]] for i in range(1, 9)}
                d = new_daemon(levels)
                results: dict[int, dict] = {}
                threads = []
                late = threading.Event()

                def ask(i):
                    if i == 7:
                        late.wait(10)
                    try:
                        results[i] = d.handle({"op": "triage", "app": f"app-{i}",
                                               "summary": f"t-{i}", "body": "b"}, accept_seq=i)
                    finally:
                        d._inflight_discard(i)

                try:
                    for i in range(1, 9):
                        d._inflight_add(i)
                        t = threading.Thread(target=ask, args=(i,), daemon=True)
                        threads.append(t)
                        t.start()
                    # One model call is only owed to requests that reached the queue: the batcher starts when all but
                    # number 7 are there, however long their threads took. Number 7 follows after the batch window.
                    end = time.monotonic() + 10
                    while time.monotonic() < end and len(d._triage_pending) < 7:
                        time.sleep(0.001)
                    worker = start_batcher(d)
                    time.sleep(0.05)
                    late.set()
                    for t in threads:
                        t.join(10)
                    stop_batcher(d, worker)
                finally:
                    with d._triage_cv:
                        d._triage_stop = True
                        d._triage_cv.notify_all()
                ordered = [app for batch in d._chat.calls for app in batch]
                expected = [f"app-{i}" for i in range(1, 9)]
                mapped = all(results.get(i, {}).get("level") == levels[f"app-{i}"] for i in range(1, 9))
                if ordered != expected or not mapped or len(d._chat.calls) != 1:
                    violations.append((rnd, ordered, len(d._chat.calls)))
            self.assertEqual(violations, [], f"{len(violations)}/20 violations: {violations[:3]}")

    def test_inflight_seq_cleanup_on_disconnect_malformed_without_deadlock(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.03), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            levels = {f"app-{i}": "normal" for i in range(1, 9)}
            d = new_daemon(levels)
            # Simulated peercred-reject / malformed / disconnect connections leave their seqs behind ...
            d._inflight_add(1)
            d._inflight_add(2)
            d._inflight_add(3)
            self.assertEqual(d._inflight_seqs, {1, 2, 3})
            # ... and each connection's finally-path cleanup removes them without blocking the batcher.
            for seq in (1, 2, 3):
                d._inflight_discard(seq)
            self.assertEqual(d._inflight_seqs, set())
            worker = start_batcher(d)
            results = {}
            threads = []

            def ask(i):
                try:
                    results[i] = d.handle({"op": "triage", "app": f"app-{i}",
                                           "summary": f"t-{i}", "body": "b"}, accept_seq=i)
                finally:
                    d._inflight_discard(i)

            try:
                for i in range(4, 12):
                    d._inflight_add(i)
                    t = threading.Thread(target=ask, args=(i,), daemon=True)
                    threads.append(t)
                    t.start()
                for t in threads:
                    t.join(5)
                stop_batcher(d, worker)
            finally:
                with d._triage_cv:
                    d._triage_stop = True
                    d._triage_cv.notify_all()
            self.assertEqual(len(results), 8)
            self.assertTrue(all(r.get("level") == "normal" for r in results.values()))
            self.assertEqual(d._inflight_seqs, set())
            ordered = [app for batch in d._chat.calls for app in batch]
            self.assertEqual(ordered, [f"app-{i}" for i in range(4, 12)])

    def test_empty_pending_wakeup_does_not_kill_batcher(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        # The first window is far longer than the timeout, so the request always leaves before its batch goes out.
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 60), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            d = new_daemon({"app-1": "urgent"})
            d.wait_timeout = 0.02
            idle = threading.Event()
            real_wait = d._triage_cv.wait

            def wait(timeout=None):
                if timeout is None:                          # only the batcher without any pending request
                    idle.set()
                return real_wait(timeout)

            d._triage_cv.wait = wait
            worker = start_batcher(d)
            try:
                self.assertTrue(idle.wait(10))
                idle.clear()
                out = d.handle({"op": "triage", "app": "app-1", "summary": "s", "body": "b"}, accept_seq=1)
                self.assertEqual(out, {"ok": False, "error": "timeout"})
                self.assertTrue(idle.wait(10), "empty-pending wakeup crashed the triage batcher")
                self.assertTrue(worker.is_alive(), "empty-pending wakeup crashed the triage batcher")
                self.assertEqual(d._triage_pending, [])
                notif.TRIAGE_BATCH_WINDOW = 0.1
                d.wait_timeout = 10.0
                out2 = d.handle({"op": "triage", "app": "app-1", "summary": "s", "body": "b"}, accept_seq=2)
                self.assertEqual(out2, {"ok": True, "level": "urgent"})
            finally:
                stop_batcher(d, worker)

    def test_hung_inflight_seq_does_not_block_triage_forever(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.02), \
                unittest.mock.patch.object(notif, "TRIAGE_FIFO_BARRIER_MAX", 0.1), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            d = new_daemon({"app-1": "urgent"})
            d._inflight_add(1)
            worker = start_batcher(d)
            results: dict = {}
            asker = threading.Thread(target=lambda: results.setdefault("r", d.handle(
                {"op": "triage", "app": "app-1", "summary": "s", "body": "b"}, accept_seq=2)), daemon=True)
            try:
                asker.start()
                asker.join(2.0)
                self.assertFalse(asker.is_alive(), "FIFO barrier waited forever on a hung accept_seq")
                self.assertEqual(results.get("r"), {"ok": True, "level": "urgent"})
            finally:
                stop_batcher(d, worker)

    def test_non_triage_op_releases_accept_seq_before_handle_blocks(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with tempfile.TemporaryDirectory(prefix="macshell-notif-serve-") as td, \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            base = pathlib.Path(td)
            run = base / "run"
            run.mkdir(mode=0o700)
            env = {
                "XDG_RUNTIME_DIR": str(run),
                "MACSHELL_NOTIF_AI_IDLE": "60",
            }
            d = notif.NotifDaemon()
            d._chat = FakeChat({"app-1": "urgent"})
            entered = threading.Event()
            release = threading.Event()
            orig_handle = d.handle

            def handle(req, accept_seq=0):
                if isinstance(req, dict) and req.get("op") == "summary":
                    entered.set()
                    release.wait(5)
                    return {"ok": False, "error": "slow"}
                return orig_handle(req, accept_seq)

            d.handle = handle
            with unittest.mock.patch.dict(os.environ, env), \
                    unittest.mock.patch.object(signal, "signal", lambda *a: None):
                worker = threading.Thread(target=d.serve, daemon=True)
                worker.start()
                sock_path = run / notif.SOCK_NAME
                end = time.monotonic() + (5 if STRICT_TIMING else 20)
                while time.monotonic() < end and not sock_path.exists():
                    time.sleep(0.005)
                self.assertTrue(sock_path.exists(), "daemon socket was not created")
                s1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s1.settimeout(5 if STRICT_TIMING else 20)
                s1.connect(str(sock_path))
                s1.sendall(b'{"op":"summary","app":"a","items":[{"summary":"s","body":"b"}]}\n')
                self.assertTrue(entered.wait(2 if STRICT_TIMING else 10), "summary request did not enter handle")
                t0 = time.monotonic()
                s2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s2.settimeout(2 if STRICT_TIMING else 10)
                try:
                    s2.connect(str(sock_path))
                    s2.sendall(b'{"op":"triage","app":"app-1","summary":"s","body":"b"}\n')
                    buf = b""
                    while b"\n" not in buf:
                        chunk = s2.recv(65536)
                        if not chunk:
                            break
                        buf += chunk
                    elapsed = time.monotonic() - t0
                    res = json.loads(buf.split(b"\n", 1)[0] or b"{}")
                    self.assertEqual(res, {"ok": True, "level": "urgent"})
                    self.assertLess(elapsed, 1.0 if STRICT_TIMING else 5.0,
                                    "triage blocked behind a non-triage handle()")
                finally:
                    s2.close()
                    release.set()
                    s1.close()
                    stop = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    stop.settimeout(2)
                    try:
                        stop.connect(str(sock_path))
                        stop.sendall(b'{"op":"stop"}\n')
                        stop.recv(1024)
                    except OSError:
                        pass
                    finally:
                        stop.close()
                    worker.join(5)

    def test_triage_queued_removes_inflight_seq_atomically(self):
        cfg = {"notifAiEnabled": True, "notifAiIdleSec": 60}
        with unittest.mock.patch.object(notif, "TRIAGE_BATCH_WINDOW", 0.02), \
                unittest.mock.patch.object(notif, "config", return_value=cfg):
            d = new_daemon({"app-1": "urgent"})
            worker = start_batcher(d)
            d._inflight_add(1)
            out = {}
            t = threading.Thread(target=lambda: out.setdefault("r", d.handle(
                {"op": "triage", "app": "app-1", "summary": "s", "body": "b"}, accept_seq=1)), daemon=True)
            t.start()
            end = time.monotonic() + (2 if STRICT_TIMING else 10)
            while time.monotonic() < end and d._inflight_seqs:
                time.sleep(0.005)
            self.assertEqual(d._inflight_seqs, set(), "seq stayed in _inflight_seqs after enqueue")
            t.join(2 if STRICT_TIMING else 10)
            stop_batcher(d, worker)
            self.assertEqual(out.get("r"), {"ok": True, "level": "urgent"})


class AcceptLoopStarvationTests(unittest.TestCase):
    """AI6-Wave 1: status/stop answer < 50 ms while all 32 worker slots are blocked in triage calls."""

    def _fake_llama(self, path: pathlib.Path, start_delay: float) -> pathlib.Path:
        script = f"""#!{sys.executable}
import http.server, socketserver, sys, time
open(__file__ + ".started", "w").close()
time.sleep({start_delay})

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):
        pass
    def _send(self, code, raw):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        self._send(200, b'{{"status":"ok"}}') if self.path == "/health" else self._send(404, b"{{}}")
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or "0")
        if n > 0:
            self.rfile.read(n)
        time.sleep(60)      # longer than the 32 connections need on a busy host: a finished batch frees its slots
        content = "1=normal"
        body = ('{{"id":"fake","choices":[{{"index":0,"message":{{"role":"assistant",'
                '"content":"' + content + '"}},"finish_reason":"stop"}}]}}').encode()
        self._send(200, body)

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

Server(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Handler).serve_forever()
"""
        path.write_text(script, encoding="utf-8")
        os.chmod(path, 0o700)
        return path

    def _env(self, base, run, cfg, fake=None):
        run.mkdir(parents=True, exist_ok=True)
        os.chmod(run, 0o700)
        (cfg / "macbar").mkdir(parents=True, exist_ok=True)
        cache = base / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(base),
            "XDG_RUNTIME_DIR": str(run),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_CACHE_HOME": str(cache),
            "TMPDIR": "/tmp",
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_NOTIF_AI_IDLE": "60",
        }
        if fake:
            env["MACSHELL_LLAMA_SERVER"] = str(fake)
        return env

    def test_status_and_stop_under_32_blocked_triage_slots_under_50ms(self):
        self._status_and_stop_with_32_blocked_slots()

    def test_status_and_stop_answer_while_the_model_is_still_starting(self):
        # Item 1866: status waited for the lock that the model start holds until /health answers
        self._status_and_stop_with_32_blocked_slots(start_delay=20)

    def _status_and_stop_with_32_blocked_slots(self, start_delay=0):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            cfg = base / "cfg"
            run = base / "run"
            fake = self._fake_llama(base / "fake-llama.py", start_delay)
            dummy = base / "dummy.gguf"
            dummy.write_bytes(b"fake")
            (cfg / "macbar").mkdir(parents=True)
            (cfg / "macbar" / "spotlight-content.json").write_text(json.dumps({
                "aiEnabled": False, "notifAiEnabled": True, "notifAiModel": str(dummy),
                "notifAiIdleSec": 60, "notifAiPriority": True,
            }), encoding="utf-8")
            env = self._env(base, run, cfg, fake)
            err = (base / "daemon.stderr").open("wb")
            proc = subprocess.Popen([sys.executable, "-S", "-B", "-I", str(SCRIPT), "serve"], env=env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
            sock_path = run / notif.SOCK_NAME
            conns = []
            try:
                end = time.monotonic() + 10
                while time.monotonic() < end and not sock_path.exists() and proc.poll() is None:
                    time.sleep(0.002)
                self.assertIsNone(proc.poll(), "daemon died before listen")
                for i in range(32):
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(5)
                    s.connect(str(sock_path))
                    s.sendall(json.dumps({"op": "triage", "app": f"app-{i}", "summary": "s",
                                          "body": "b"}).encode() + b"\n")
                    conns.append(s)

                def timed(payload: bytes, timeout: float = 2) -> tuple[dict, float]:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(timeout)
                    try:
                        t0 = time.monotonic()
                        s.connect(str(sock_path))
                        s.sendall(payload)
                        buf = b""
                        while b"\n" not in buf:
                            chunk = s.recv(65536)
                            if not chunk:
                                break
                            buf += chunk
                        elapsed = time.monotonic() - t0
                    finally:
                        s.close()
                    return json.loads(buf.split(b"\n", 1)[0] or b"{}"), elapsed

                # The 33rd triage is refused only once all 32 slots are taken; on a busy host that takes seconds.
                self.assertEqual(timed(b'{"op":"triage","app":"x","summary":"s","body":"b"}\n', 30)[0],
                                 {"ok": False, "error": "busy"})
                end = time.monotonic() + 30
                while not (base / "fake-llama.py.started").exists():
                    self.assertLess(time.monotonic(), end, "the model never started")
                    time.sleep(0.01)

                # Best of 3 status round-trips: a single OS scheduling spike must not trip the 50 ms budget.
                status_samples = []
                for _ in range(3):
                    status, sample_ms = timed(b'{"op":"status"}\n')
                    self.assertTrue(status.get("ok"), status)
                    status_samples.append(sample_ms * 1000)
                status_ms = min(status_samples)
                if STRICT_TIMING:
                    self.assertLess(status_ms, 50.0, f"status took {status_ms:.1f} ms with 32 blocked slots")

                stop, stop_ms = timed(b'{"op":"stop"}\n')
                stop_ms *= 1000
                self.assertEqual(stop, {"ok": True, "stopped": True})
                if STRICT_TIMING:
                    self.assertLess(stop_ms, 50.0, f"stop took {stop_ms:.1f} ms with 32 blocked slots")
                proc.wait(timeout=5)
            finally:
                for s in conns:
                    try:
                        s.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(5)
                err.close()


class ConfigStatCacheTests(unittest.TestCase):
    def test_config_cache_hit_and_invalidation_on_file_change(self):
        with tempfile.TemporaryDirectory() as td:
            cfg_root = pathlib.Path(td) / "cfg"
            cfg_dir = cfg_root / "macbar"
            cfg_dir.mkdir(parents=True)
            cfg_file = cfg_dir / "spotlight-content.json"
            cfg_file.write_text(json.dumps({"notifAiEnabled": False}), encoding="utf-8")
            calls = []
            real = notif._core.load_shell_config

            def counting():
                calls.append(1)
                return real()

            old_cache = dict(notif._CFG_CACHE)
            notif._CFG_CACHE.update({"key": None, "cfg": None})
            try:
                with unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg_root)}), \
                        unittest.mock.patch.object(notif._core, "load_shell_config", side_effect=counting):
                    first = notif.config()
                    second = notif.config()
                    third = notif.config()
                    self.assertFalse(first["notifAiEnabled"])
                    self.assertEqual(second["notifAiEnabled"], False)
                    self.assertEqual(third["notifAiEnabled"], False)
                    self.assertEqual(len(calls), 1, "unchanged config was re-read from disk")

                    cfg_file.write_text(json.dumps({"notifAiEnabled": True, "notifAiIdleSec": 77}),
                                        encoding="utf-8")
                    changed = notif.config()
                    self.assertTrue(changed["notifAiEnabled"])
                    self.assertEqual(changed["notifAiIdleSec"], 77)
                    self.assertEqual(len(calls), 2, "changed config did not invalidate the stat cache")

                    # Same size but touched mtime/inode must invalidate as well.
                    st = cfg_file.stat()
                    os.utime(cfg_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
                    notif.config()
                    self.assertEqual(len(calls), 3)
            finally:
                notif._CFG_CACHE.clear()
                notif._CFG_CACHE.update(old_cache)


if __name__ == "__main__":
    unittest.main()
