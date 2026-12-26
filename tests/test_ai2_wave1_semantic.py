"""Item 548 AI2-Wave 1: P0 gpu.lock ownership for the CPU embedding server (AI2-BUG-001), daemon readiness
(AI2-BUG-003), timeout-free cold search + background embeddings (AI2-BUG-004), the pid<=0 ownership guard
(AI2-BUG-008) and the in-RAM vector cache / client NDJSON contract (AI2-PERF-005).

Every daemon runs in its own temp dir/socket; no live gpu.lock, llama-server, qs or desktop state is touched.
"""
import importlib.util
import json
import os
import pathlib
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEM = ASSETS / "semantic-search.py"
AI_CORE = ASSETS / "ai_core.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sem = load("semantic_search_ai2w1", SEM)
ai_core = load("ai_core_ai2w1", AI_CORE)


def closed_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def sock_call(path, req, timeout=10.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall(json.dumps(req, separators=(",", ":")).encode() + b"\n")
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        if not buf:
            raise AssertionError("daemon closed the connection without a reply")
        return json.loads(buf.split(b"\n", 1)[0])
    finally:
        s.close()


def peer_pid(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    try:
        s.connect(str(path))
        return struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
    finally:
        s.close()


def pid_alive(pid):
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.t = pathlib.Path(self.tmp.name)
        self.home = t / "home"
        self.cache = t / "cache"
        self.cfg = t / "cfg"
        self.run = t / "run"
        self.bin = t / "bin"
        self.notes = self.home / "Notes"
        for d in (self.notes, self.cache, self.cfg / "macbar", self.run, self.bin):
            d.mkdir(parents=True, exist_ok=True)
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(self.notes)]}), encoding="utf-8")
        self.env = {"HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache),
                    "XDG_CONFIG_HOME": str(self.cfg), "XDG_RUNTIME_DIR": str(self.run),
                    "PATH": f"{self.bin}:/usr/bin:/bin", "TMPDIR": "/tmp",
                    "MACSHELL_XERJ_URL": closed_url(), "MACSHELL_XERJ_BIN": "",
                    "MACSHELL_EMBED_URL": "off", "MACSHELL_EMBED_MODEL": "",
                    "MACSHELL_SEMANTIC_DAEMON_IDLE": "0.6"}
        self._sockets = []
        self.addCleanup(self._cleanup)
        self._patches = [unittest.mock.patch.object(sem, "clipboard_documents", return_value=[])]
        for patch in self._patches:
            patch.start()
        self._outer = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def _cleanup(self):
        for patch in self._patches:
            patch.stop()
        for path in self._sockets:
            try:
                if os.path.exists(path):
                    pid = peer_pid(path)
                    try:
                        sock_call(path, {"op": "stop"}, timeout=2)
                    except Exception:
                        pass
                    end = time.monotonic() + 3
                    while pid_alive(pid) and time.monotonic() < end:
                        time.sleep(0.02)
                    if pid_alive(pid):
                        try:
                            os.kill(pid, 9)
                        except OSError:
                            pass
            except Exception:
                pass
        sem._stop_local_embedding()
        for key, value in self._outer.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def track(self, path):
        self._sockets.append(str(path))
        return str(path)

    def sock(self):
        return self.track(self.cache / "macbar" / "run" / "semantic-search.sock")

    def cli(self, args, extra=None, timeout=60):
        env = dict(os.environ)
        env.update(extra or {})
        return subprocess.run([sys.executable, "-B", str(SEM), *args], capture_output=True, text=True,
                              env=env, timeout=timeout)

    def write(self, name, text):
        path = self.notes / name
        path.write_text(text, encoding="utf-8")
        return path


# ── AI2-BUG-001: the CPU embedding server never claims the GPU lock ──────────────────────────────────────────

class CpuEmbeddingServerNeverTakesGpuLock(Base):
    def test_argv_is_cpu_only_and_keyed(self):
        argv = sem._embed_server_argv(["/usr/bin/llama-server"], "/m/jina.gguf",
                                      ["--embedding", "-ngl", "99", "--device", "cuda0", "--pooling", "mean"],
                                      8123, "/tmp/key")
        self.assertEqual(argv[0], "/usr/bin/llama-server")
        self.assertNotIn("99", argv)
        self.assertNotIn("cuda0", argv)
        self.assertEqual(argv.count("--device"), 1)
        self.assertEqual(argv[argv.index("--device") + 1], "none")
        self.assertEqual(argv[argv.index("-ngl") + 1], "0")
        self.assertEqual(argv[argv.index("--api-key-file") + 1], "/tmp/key")
        self.assertNotIn("gpu-job", " ".join(argv))

    def test_prefix_refuses_the_gpu_job_path_wrapper(self):
        wrapper = self.bin / "llama-server"
        wrapper.write_text("#!/bin/sh\nexec gpu-job /usr/bin/llama-server \"$@\"\n", encoding="utf-8")
        wrapper.chmod(0o755)
        real_which = sem._shutil().which
        with unittest.mock.patch.object(sem._shutil(), "which", side_effect=real_which):
            prefix = sem._cpu_server_prefix()
        self.assertNotIn(str(wrapper), prefix)
        self.assertTrue(prefix)
        self.assertTrue(os.path.isabs(prefix[0]))

    def test_a_bare_path_name_is_never_used_as_the_executable(self):
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_LLAMA_SERVER": "llama-server"}, clear=False):
            self.assertEqual(sem._cpu_server_prefix(), [])

    def test_start_uses_the_system_binary_and_zero_gpu_job_calls(self):
        model = self.t / "jina.gguf"
        model.write_bytes(b"gguf")
        log = self.t / "argv.log"
        fake = self.t / "llama-server"
        fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$0\" \"$@\" >> {log}\nexit 1\n", encoding="utf-8")
        fake.chmod(0o755)
        runtime = unittest.mock.Mock()
        runtime.default_model_path.return_value = str(model)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_LLAMA_SERVER": str(fake)}, clear=False), \
                unittest.mock.patch.object(sem, "_embedding_runtime",
                                           return_value=(runtime, ["--embedding", "--device", "none"])), \
                unittest.mock.patch.dict(os.environ, {"MACSHELL_EMBED_START_TIMEOUT": "1"}, clear=False):
            self.assertEqual(sem._start_local_embedding(), "")
        recorded = log.read_text(encoding="utf-8").split()
        self.assertEqual(recorded[0], str(fake))
        self.assertNotIn("gpu-job", recorded)
        self.assertEqual(recorded[recorded.index("--device") + 1], "none")
        self.assertEqual(recorded[recorded.index("-ngl") + 1], "0")
        self.assertIn("--api-key-file", recorded)
        key = self.cache / "macbar" / "semantic-index" / "embed.api-key"
        self.assertTrue(key.is_file())
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        # P1 (AI2-Wave 1B): llama-server receives the PATH of the 0600 key file, never the raw hex token as a filename
        key_arg = recorded[recorded.index("--api-key-file") + 1]
        self.assertTrue(os.path.isfile(key_arg), f"--api-key-file is not a file: {key_arg!r}")
        self.assertEqual(os.path.realpath(key_arg), os.path.realpath(str(key)))
        self.assertEqual(os.stat(key_arg).st_mode & 0o777, 0o600, "key file must stay 0600")
        self.assertEqual(os.stat(os.path.dirname(key_arg)).st_mode & 0o777, 0o700, "key dir must stay 0700")
        with open(key_arg, encoding="utf-8") as fh:
            token = fh.read().strip()
        self.assertTrue(token and all(c in "0123456789abcdef" for c in token), f"token is not hex: {token!r}")
        self.assertEqual(token, sem._embed_api_key(create=False), "the bearer token must be the file content")
        self.assertNotIn(token, [os.path.basename(key_arg)], "the raw token must never be passed as a path")

    def test_embedding_url_never_starts_a_server_on_the_request_path(self):
        with unittest.mock.patch.object(sem, "_start_local_embedding_locked",
                                        side_effect=AssertionError("must not start on the request path")):
            self.assertEqual(sem.embedding_url(start_local=False), ("", ""))


# ── AI2-BUG-008: pid <= 0 can never own a port ──────────────────────────────────────────────────────────────

class OwnershipGuard(Base):
    def test_non_positive_pids_never_own_anything(self):
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen(4)
        for pid in (0, -1, -4711, True, False, "1234", 1.5, None):
            with self.subTest(pid=pid):
                self.assertFalse(ai_core.port_owned_by_process_group(port, pid))

    def test_a_real_process_tree_still_owns_its_port(self):
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        port = listener.getsockname()[1]
        self.assertTrue(ai_core.port_owned_by_process_group(port, os.getpid()))


# ── AI2-BUG-003: the socket is ready before it is published, and stop answers first ─────────────────────────

class DaemonReadiness(Base):
    def test_twenty_parallel_auto_starts_get_a_valid_reply(self):
        self.write("vulkan.md", "# Vulkan\nPipeline cache und Shader.\n")
        self.assertEqual(self.cli(["index"]).returncode, 0)
        sock = self.sock()
        env = dict(os.environ)
        procs = [subprocess.Popen([sys.executable, "-B", str(SEM), "search", "vulkan", "--limit", "5"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                 for _ in range(20)]
        failures = []
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            try:
                parsed = json.loads(out)
            except ValueError as error:
                failures.append(f"exit={proc.returncode} stdout={out!r} stderr={err!r} ({error})")
                continue
            if not isinstance(parsed, list) or not parsed:
                failures.append(f"empty reply: {out!r} {err!r}")
                continue
            if parsed[0].get("title") != "vulkan.md":
                failures.append(f"wrong hit: {out!r}")
        self.assertEqual(failures, [], "\n".join(failures))
        self.assertEqual(os.stat(sock).st_mode & 0o777, 0o600)

    def test_stop_reply_arrives_before_the_daemon_exits(self):
        self.write("vulkan.md", "Pipeline cache\n")
        idle = {"MACSHELL_SEMANTIC_DAEMON_IDLE": "30"}
        self.cli(["index"], idle)
        sock = self.sock()
        self.cli(["search", "pipeline"], idle)
        pid = peer_pid(sock)
        for _ in range(5):
            reply = sock_call(sock, {"op": "stop"})
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["result"]["stopped"])
            end = time.monotonic() + 5
            while pid_alive(pid) and time.monotonic() < end:
                time.sleep(0.01)
            self.cli(["search", "pipeline"], idle)     # the next round auto-starts a fresh daemon
            pid, end = None, time.monotonic() + 5
            while pid is None and time.monotonic() < end:
                try:
                    pid = peer_pid(sock)
                except OSError:
                    time.sleep(0.02)
            self.assertIsNotNone(pid, "no daemon after auto-start")


# ── AI2-BUG-004 / AI2-PERF-005: cold search never waits, vectors warm in the background ─────────────────────

class SemanticEmbeddingServer(BaseHTTPRequestHandler):
    """Deterministic 3-dim embeddings: 'welpe' -> e0, 'docker' -> e1, 'hund' -> e0, everything else -> e2."""

    seen = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
        if self.seen is not None:
            self.seen.append(len(inputs))
        data = []
        for index, text in enumerate(inputs):
            low = str(text).lower()
            if "welpe" in low or "hund" in low:
                vec = [0.99, 0.01, 0.0]
            elif "docker" in low or "compose" in low:
                vec = [0.01, 0.99, 0.0]
            else:
                vec = [0.0, 0.0, 1.0]
            data.append({"index": index, "embedding": vec})
        raw = json.dumps({"data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class ColdSearchAndBackgroundVectors(Base):
    def setUp(self):
        super().setUp()
        self.seen = []
        handler = type("Handler", (SemanticEmbeddingServer,), {"seen": self.seen})
        self.srv = HTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.embed_env = {"MACSHELL_EMBED_URL": f"http://127.0.0.1:{self.srv.server_port}"}
        os.environ.update(self.embed_env)
        self.docs = [{"id": "file:/n/haustier.md", "kind": "file", "title": "haustier.md",
                      "text": "Welpe bellt am Zaun", "path": "/n/haustier.md", "mtime": 2.0},
                     {"id": "file:/n/docker.md", "kind": "file", "title": "docker.md",
                      "text": "Docker Compose Netzwerk", "path": "/n/docker.md", "mtime": 1.0}]
        for index in range(298):
            self.docs.append({"id": f"file:/n/note{index}.md", "kind": "file", "title": f"note{index}.md",
                              "text": f"notiz nummer {index} ueber dies und das", "path": f"/n/note{index}.md",
                              "mtime": 0.0})
        sem.materialize(self.docs)

    def test_cold_search_answers_immediately_and_embeds_in_the_background(self):
        sock = self.sock()
        # first call starts the daemon; the cold-vector latencies are measured on the persistent socket
        self.cli(["search", "haustier"])
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(30)
            conn.connect(sock)
            f = conn.makefile("rwb")
            cold = []
            for _ in range(5):
                started = time.perf_counter()
                f.write(b'{"op":"search","query":"haustier welpe","limit":5}\n')
                f.flush()
                f.readline()
                cold.append((time.perf_counter() - started) * 1000)
        if STRICT_TIMING:
            self.assertLess(statistics.median(cold), 10.0, f"cold search must not block: {cold}")

        deadline = time.monotonic() + 60
        embeddings = sem._embed_cache_path()
        rows = 0
        while time.monotonic() < deadline:
            if embeddings.is_file():
                try:
                    db = sqlite3.connect(f"file:{embeddings}?mode=ro", uri=True)
                    try:
                        rows = db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
                    finally:
                        db.close()
                except sqlite3.Error:
                    rows = 0
            if rows >= len(self.docs):
                break
            time.sleep(0.05)
        self.assertGreaterEqual(rows, len(self.docs), f"background embedding incomplete: {rows}")
        # and the very same daemon now ranks semantically
        hits = sock_call(sock, {"op": "search", "query": "Hund", "limit": 5})["result"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "haustier.md")

    def test_warm_lexical_socket_median_is_below_one_millisecond(self):
        """Without a loaded embedding model the daemon answers purely from its RAM snapshot + FTS5 cache."""
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_EMBED_URL": "off"}, clear=False):
            sock = self.sock()
            self.cli(["search", "notiz 3 dies"])
            queries = [f'{{"op":"search","query":"notiz {i} dies","limit":10}}' for i in range(40)]
            timings = self._socket_timings(sock, queries)
            median = statistics.median(timings)
            if STRICT_TIMING:
                self.assertLess(median, 2.0, f"warm socket median {median:.3f} ms: {timings}")

            cli = []
            for _ in range(3):
                started = time.perf_counter()
                self.cli(["search", "notiz 3 dies"])
                cli.append((time.perf_counter() - started) * 1000)
        if STRICT_TIMING:
            self.assertGreater(statistics.median(cli) / max(median, 1e-6), 5.0,
                               f"socket {median:.3f} ms vs spawn {statistics.median(cli):.3f} ms")

    def test_warm_semantic_socket_stays_fast_and_repeats_hit_the_ram_query_cache(self):
        sock = self.sock()
        self.cli(["search", "haustier"])
        deadline = time.monotonic() + 90
        vectors = 0
        while time.monotonic() < deadline:
            try:
                db = sqlite3.connect(f"file:{sem._embed_cache_path()}?mode=ro", uri=True)
                try:
                    vectors = db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0]
                finally:
                    db.close()
            except sqlite3.Error:
                vectors = 0
            if vectors >= len(self.docs):
                break
            time.sleep(0.05)
        self.assertGreaterEqual(vectors, len(self.docs), "vectors never warmed up")
        hits = sock_call(sock, {"op": "search", "query": "Hund", "limit": 5})["result"]
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "haustier.md")
        distinct = self._socket_timings(
            sock, [f'{{"op":"search","query":"Hund welpe {i}","limit":5}}' for i in range(20)])
        if STRICT_TIMING:
            self.assertLess(statistics.median(distinct), 5.0, f"semantic warm median {distinct}")
        repeated = self._socket_timings(sock, ['{"op":"search","query":"Hund","limit":5}'] * 20)
        if STRICT_TIMING:
            self.assertLess(statistics.median(repeated), 0.5, f"repeated query median {repeated}")

    def _socket_timings(self, sock, queries):
        timings = []
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(30)
            conn.connect(sock)
            f = conn.makefile("rwb")
            f.write(b'{"op":"ping"}\n')
            f.flush()
            f.readline()
            for line in queries:
                started = time.perf_counter()
                f.write(line.encode() + b"\n")
                f.flush()
                reply = json.loads(f.readline())
                timings.append((time.perf_counter() - started) * 1000)
                self.assertTrue(reply["ok"])
        return timings


# ── AI2-PERF-005: the persistent client NDJSON contract (AI2-Wave 5 `SpotlightContent.qml`) ─────────────────

class ClientNdjson(Base):
    """The exact wire contract of SpotlightContent.qml (AI2-Wave 5): ready line, `result` array, EOF exit."""

    def start_client(self):
        self.write("vulkan.md", "# Vulkan\nPipeline cache und Shader.\n")
        self.cli(["index"])
        # exactly how MacShell/SpotlightContent.qml starts it: python3 -S -I <script> client, stdin enabled
        proc = subprocess.Popen([sys.executable, "-S", "-I", str(SEM), "client"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(os.environ))
        self.addCleanup(proc.kill)
        self.addCleanup(proc.stdin.close)
        return proc

    def test_first_line_is_ready_and_queries_sent_before_it_are_answered(self):
        proc = self.start_client()
        # QML writes the pending query into stdin the moment the process starts, before it has seen `ready`
        proc.stdin.write(json.dumps({"id": 7, "op": "search", "query": "vulkan", "limit": 12}) + "\n")
        proc.stdin.flush()
        ready = json.loads(proc.stdout.readline())
        self.assertEqual(ready, {"type": "ready"})
        reply = json.loads(proc.stdout.readline())
        self.assertEqual(reply["id"], 7)
        self.assertTrue(reply["ok"], reply)
        self.assertIsInstance(reply["result"], list)
        self.assertEqual(reply["result"][0]["title"], "vulkan.md")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)      # EOF on stdin: clean exit, no hang

    def test_every_qml_request_shape_gets_exactly_one_result_line(self):
        proc = self.start_client()
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        requests = [
            {"id": 1, "op": "ping"},
            {"id": 2, "op": "search", "query": "vulkan", "limit": 12},
            {"id": 3, "op": "search", "query": "pipeline", "dirs": [str(self.notes)], "limit": 12},
            {"id": 4, "op": "status"},
            {"id": 5, "op": "search", "query": "gibtsnicht", "limit": 12},
        ]
        for req in requests:
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            self.assertTrue(line.strip(), f"no reply for {req}")
            reply = json.loads(line)
            self.assertEqual(reply["id"], req["id"])
            self.assertTrue(reply["ok"], reply)
            self.assertIn("result", reply)
            if req["op"] == "search":
                self.assertIsInstance(reply["result"], list)
        # a malformed line is answered (never swallowed) and the client keeps serving
        proc.stdin.write("{not json\n")
        proc.stdin.flush()
        self.assertFalse(json.loads(proc.stdout.readline())["ok"])
        proc.stdin.write(json.dumps({"id": 6, "op": "search", "query": "vulkan", "limit": 12}) + "\n")
        proc.stdin.flush()
        self.assertTrue(json.loads(proc.stdout.readline())["ok"])
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)

    def test_stop_is_answered_and_the_next_query_auto_starts_a_daemon_again(self):
        proc = self.start_client()
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        proc.stdin.write(json.dumps({"id": 1, "op": "stop"}) + "\n")
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline())
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["result"], {"stopped": True})
        proc.stdin.write(json.dumps({"id": 2, "op": "search", "query": "vulkan", "limit": 12}) + "\n")
        proc.stdin.flush()
        again = json.loads(proc.stdout.readline())
        self.assertEqual(again["id"], 2)
        self.assertTrue(again["ok"], again)
        self.assertEqual(again["result"][0]["title"], "vulkan.md")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)

    def test_a_bad_request_that_still_carries_an_id_mirrors_it_back(self):
        proc = self.start_client()
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        # a JSON object with "id" but an unusable payload: QML must get its id back instead of timing out
        for ident, line in ((42, '{"id": 42, "op": "search", "query": "vulkan"'),
                            (43, '{"id": 43, "limit": }'),
                            ("abc", '{"id": "abc", "op": ')):
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            self.assertEqual(reply.get("id"), ident, f"id not mirrored for {line!r}: {reply}")
            self.assertFalse(reply["ok"], reply)
            self.assertIn("error", reply)
        proc.stdin.write(json.dumps({"id": 45, "op": "search", "query": "vulkan", "limit": 12}) + "\n")
        proc.stdin.flush()
        self.assertTrue(json.loads(proc.stdout.readline())["ok"], "client must survive bad requests")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)

    def test_the_client_never_leaves_bytecode_in_the_assets_dir(self):
        assets = SEM.parent
        before = set(assets.glob("__pycache__/*"))
        proc = self.start_client()
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        proc.stdin.write(json.dumps({"id": 1, "op": "search", "query": "vulkan", "limit": 12}) + "\n")
        proc.stdin.flush()
        self.assertTrue(json.loads(proc.stdout.readline())["ok"])
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)
        self.assertEqual(set(assets.glob("__pycache__/*")) - before, set(),
                         "client/search must not write .pyc files next to the shipped scripts")

    def test_one_persistent_process_for_twenty_queries(self):
        proc = self.start_client()
        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
        started = time.perf_counter()
        for index in range(20):
            proc.stdin.write(json.dumps({"id": 100 + index, "op": "search", "query": "vulkan",
                                         "limit": 12}) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            self.assertTrue(reply["ok"])
            self.assertIsInstance(reply["result"], list)
        if STRICT_TIMING:
            self.assertLess((time.perf_counter() - started) / 20, 0.05)
        self.assertTrue(os.path.exists(self.sock()))
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=30), 0)


if __name__ == "__main__":
    unittest.main()
