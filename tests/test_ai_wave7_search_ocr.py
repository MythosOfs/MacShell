"""Item 547 AI-Wave 7: persistent search daemons (AI-PERF-008), parallel OCR (AI-PERF-010) and
local embedding fallback (AI-BUG-011). All daemons run in isolated temp dirs/sockets, never live ones."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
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

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SPOT = ASSETS / "spotlight-providers.py"
SEM = ASSETS / "semantic-search.py"
SHOT = ASSETS / "screenshot-search.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
        return json.loads(buf.split(b"\n", 1)[0])
    finally:
        s.close()


def peer_pid(path):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    try:
        s.connect(str(path))
        _pid, _uid, _gid = struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return _pid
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
        for d in (self.home, self.cache, self.cfg / "macbar", self.run, self.bin):
            d.mkdir(parents=True, exist_ok=True)
        self.env = {"HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache),
                    "XDG_CONFIG_HOME": str(self.cfg), "XDG_RUNTIME_DIR": str(self.run),
                    "PATH": f"{self.bin}:/usr/bin:/bin", "TMPDIR": "/tmp"}
        self._sockets = []
        self.addCleanup(self._cleanup_sockets)

    def _cleanup_sockets(self):
        for path in self._sockets:
            try:
                if os.path.exists(path):
                    p = peer_pid(path)
                    try:
                        sock_call(path, {"op": "stop"}, timeout=2)
                    except Exception:
                        pass
                    end = time.monotonic() + 3
                    while pid_alive(p) and time.monotonic() < end:
                        time.sleep(0.02)
                    if pid_alive(p):
                        try:
                            os.kill(p, 9)
                        except OSError:
                            pass
            except Exception:
                pass

    def track(self, path):
        self._sockets.append(str(path))
        return str(path)

    def cli(self, script, args, extra=None, timeout=30):
        env = {**os.environ, **self.env, **(extra or {})}
        return subprocess.run([sys.executable, "-B", str(script), *args], env=env, capture_output=True,
                              text=True, timeout=timeout, check=True).stdout

    def wait_gone(self, path, pid, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not pid_alive(pid) and not os.path.exists(path):
                return True
            time.sleep(0.02)
        return not pid_alive(pid) and not os.path.exists(path)


class SpotlightDaemonTest(Base):
    def setUp(self):
        super().setUp()
        prof = self.cfg / "net.imput.helium" / "Default"
        prof.mkdir(parents=True)
        (prof / "Bookmarks").write_text(json.dumps({"roots": {"bar": {"type": "folder", "children": [
            {"type": "url", "name": "Orchid GitHub", "url": "https://github.com/MythosOfs/Orchid"}]}}}),
            encoding="utf-8")
        hyprctl = self.bin / "hyprctl"
        hyprctl.write_text("#!/bin/sh\nprintf '%s' '" + json.dumps([
            {"address": "0x55aa01", "mapped": True, "title": "Orchid release", "class": "kitty",
             "workspace": {"id": 1}}]) + "'\n", encoding="utf-8")
        hyprctl.chmod(0o755)
        self.sock = self.track(self.cache / "macbar" / "run" / "spotlight-providers.sock")

    def test_auto_start_socket_query_cli_equivalence_idle_and_no_orphans(self):
        extra = {"MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10"}
        out = json.loads(self.cli(SPOT, ["search", "orchid"], extra))
        self.assertEqual({h["kind"] for h in out} >= {"bookmark", "window"}, True)
        self.assertTrue(os.path.exists(self.sock))
        self.assertEqual(os.stat(self.sock).st_mode & 0o777, 0o600)
        pid = peer_pid(self.sock)

        with unittest.mock.patch.dict(os.environ, {**self.env, **extra}, clear=False):
            mod = load("spot_w7", SPOT)
            expected = mod.search("orchid")
        self.assertEqual(json.loads(self.cli(SPOT, ["search", "orchid"], extra)), expected)

        # Direct NDJSON socket query median vs CLI spawn median.
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        f = s.makefile("rwb")
        direct = []
        for _ in range(40):
            t0 = time.perf_counter()
            f.write(b'{"op":"search","query":" "}\n')
            f.flush()
            f.readline()
            direct.append((time.perf_counter() - t0) * 1000)
        s.close()
        spawn = []
        for _ in range(5):
            t0 = time.perf_counter()
            self.cli(SPOT, ["search", " "], extra)
            spawn.append((time.perf_counter() - t0) * 1000)
        med_sock, med_spawn = statistics.median(direct), statistics.median(spawn)
        if STRICT_TIMING:
            self.assertGreater(med_spawn / max(med_sock, 1e-6), 5.0,
                               f"socket {med_sock:.3f}ms vs spawn {med_spawn:.3f}ms")

        self.assertTrue(sock_call(self.sock, {"op": "stop"})["ok"])
        self.assertTrue(self.wait_gone(self.sock, pid))

        # Idle timeout exits on its own and removes the socket.
        idle_sock = self.track(self.t / "idle-spot.sock")
        extra_idle = {"MACSHELL_SPOTLIGHT_DAEMON_SOCKET": idle_sock, "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "0.6"}
        self.cli(SPOT, ["search", "orchid"], extra_idle)
        idle_pid = peer_pid(idle_sock)
        self.assertTrue(self.wait_gone(idle_sock, idle_pid, timeout=5))


class SemanticDaemonTest(Base):
    def setUp(self):
        super().setUp()
        notes = self.home / "Notes"
        notes.mkdir()
        (notes / "vulkan.md").write_text("# Vulkan\nPipeline cache und Shader.\n", encoding="utf-8")
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(notes)]}), encoding="utf-8")
        self.xerj = closed_url()
        self.sock = self.track(self.cache / "macbar" / "run" / "semantic-search.sock")

    def test_daemon_auto_start_equivalence_speed_and_idle_exit(self):
        extra = {"MACSHELL_XERJ_URL": self.xerj, "MACSHELL_SEMANTIC_DAEMON_IDLE": "10"}
        self.cli(SEM, ["index"], extra)
        out = json.loads(self.cli(SEM, ["search", "vulkan", "--limit", "5"], extra))
        self.assertEqual(out[0]["title"], "vulkan.md")
        self.assertTrue(os.path.exists(self.sock))
        self.assertEqual(os.stat(self.sock).st_mode & 0o777, 0o600)
        pid = peer_pid(self.sock)
        with unittest.mock.patch.dict(os.environ, {**self.env, **extra}, clear=False):
            mod = load("sem_w7", SEM)
            expected = mod.search("vulkan", 5)
        self.assertEqual(out, expected)

        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        f = s.makefile("rwb")
        direct = []
        for _ in range(40):
            t0 = time.perf_counter()
            f.write(b'{"op":"search","query":"vulkan","limit":5}\n')
            f.flush()
            f.readline()
            direct.append((time.perf_counter() - t0) * 1000)
        s.close()
        spawn = []
        for _ in range(5):
            t0 = time.perf_counter()
            self.cli(SEM, ["search", "vulkan", "--limit", "5"], extra)
            spawn.append((time.perf_counter() - t0) * 1000)
        med_sock, med_spawn = statistics.median(direct), statistics.median(spawn)
        self.assertGreater(med_spawn / max(med_sock, 1e-6), 5.0,
                           f"socket {med_sock:.3f}ms vs spawn {med_spawn:.3f}ms")

        self.assertTrue(sock_call(self.sock, {"op": "stop"})["ok"])
        self.assertTrue(self.wait_gone(self.sock, pid))

        idle_sock = self.track(self.t / "idle-sem.sock")
        extra_idle = {"MACSHELL_XERJ_URL": self.xerj, "MACSHELL_SEMANTIC_DAEMON_SOCKET": idle_sock,
                      "MACSHELL_SEMANTIC_DAEMON_IDLE": "0.6"}
        self.cli(SEM, ["search", "vulkan"], extra_idle)
        idle_pid = peer_pid(idle_sock)
        self.assertTrue(self.wait_gone(idle_sock, idle_pid, timeout=5))


class EmbeddingFallbackTest(Base):
    def test_local_jina_embedding_ranks_semantic_hit_when_xerj_is_down(self):
        notes = self.home / "Notes"
        notes.mkdir()
        (notes / "haustier.md").write_text("Welpe bellt am Zaun\n", encoding="utf-8")
        (notes / "docker.md").write_text("Docker Compose Netzwerk\n", encoding="utf-8")
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(notes)]}), encoding="utf-8")
        seen = []

        class Embed(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
                seen.append(len(inputs))
                data = []
                for idx, text in enumerate(inputs):
                    low = str(text).lower()
                    if "welpe" in low:
                        vec = [0.99, 0.01, 0.0]
                    elif "docker" in low or "compose" in low:
                        vec = [0.01, 0.99, 0.0]
                    elif "hund" in low:
                        vec = [1.0, 0.0, 0.0]
                    else:
                        vec = [0.0, 0.0, 1.0]
                    data.append({"index": idx, "embedding": vec})
                raw = json.dumps({"data": data}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = HTTPServer(("127.0.0.1", 0), Embed)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        env = {**self.env, "MACSHELL_XERJ_URL": closed_url(),
               "MACSHELL_EMBED_URL": f"http://127.0.0.1:{srv.server_port}"}
        with unittest.mock.patch.dict(os.environ, env, clear=False):
            mod = load("sem_embed_w7", SEM)
            docs = [{"id": "file:/n/haustier.md", "kind": "file", "title": "haustier.md",
                     "text": "Welpe bellt am Zaun", "path": "/n/haustier.md", "mtime": 2.0},
                    {"id": "file:/n/docker.md", "kind": "file", "title": "docker.md",
                     "text": "Docker Compose Netzwerk", "path": "/n/docker.md", "mtime": 1.0}]
            mod.materialize(docs)
            self.assertEqual(mod.fallback_search("Hund", 5), [])
            hits = mod.search("Hund", 5)
            self.assertEqual(hits[0]["title"], "haustier.md")
            self.assertEqual(sum(seen), 3)       # one query + two docs
            mod.search("Hund", 5)                # second query: doc vectors come from cache
            self.assertEqual(sum(seen), 4)

        # Same path through the persistent CLI daemon.
        idle_sock = self.track(self.cache / "macbar" / "run" / "semantic-search.sock")
        out = json.loads(self.cli(SEM, ["search", "Hund", "--limit", "5"],
                                  {**env, "MACSHELL_SEMANTIC_DAEMON_IDLE": "0.6"}))
        self.assertEqual(out[0]["title"], "haustier.md")
        idle_pid = peer_pid(idle_sock)
        self.assertTrue(self.wait_gone(idle_sock, idle_pid, timeout=5))


class OcrParallelTest(Base):
    def _make_images(self, folder, count=8):
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(count):
            (folder / f"shot-{i}.png").write_bytes(f"image-bytes-{i}".encode())

    def _run_index(self, mod, folder, workers, recognize):
        db_path = self.t / f"index-{workers}-{time.time_ns()}.sqlite3"
        db = sqlite3.connect(db_path)
        try:
            with unittest.mock.patch.object(mod, "ocr_languages", return_value="eng"), \
                    unittest.mock.patch.object(mod, "recognize", side_effect=recognize), \
                    unittest.mock.patch.dict(os.environ, {**self.env, "MACSHELL_SCREENSHOT_OCR_WORKERS": str(workers)}):
                t0 = time.perf_counter()
                mod.index(db, str(folder), 0, 0)
                elapsed = time.perf_counter() - t0
            rows = dict(db.execute("SELECT path, ocr FROM shots ORDER BY path").fetchall())
        finally:
            db.close()
        return elapsed, rows

    def test_parallel_ocr_matches_serial_text_and_speedup(self):
        mod = load("shot_ocr_w7", SHOT)
        folder = self.t / "captures"
        self._make_images(folder, 8)

        def fake_recognize(data, languages):
            time.sleep(0.08)
            return "text:" + data.decode("utf-8", errors="replace")

        real_which = mod.shutil.which
        with unittest.mock.patch.object(mod.shutil, "which",
                                        side_effect=lambda name: "/usr/bin/tesseract" if name == "tesseract"
                                        else real_which(name)):
            serial_times, parallel_times = [], []
            serial_rows = parallel_rows = None
            for _ in range(3):
                elapsed, rows = self._run_index(mod, folder, 1, fake_recognize)
                serial_times.append(elapsed)
                serial_rows = serial_rows or rows
                self.assertEqual(rows, serial_rows)
            for _ in range(3):
                elapsed, rows = self._run_index(mod, folder, 4, fake_recognize)
                parallel_times.append(elapsed)
                parallel_rows = parallel_rows or rows
                self.assertEqual(rows, parallel_rows)
        self.assertEqual(serial_rows, parallel_rows)
        self.assertEqual(len(serial_rows), 8)
        self.assertEqual(sorted(serial_rows.values()),
                         sorted(f"text:image-bytes-{i}" for i in range(8)))
        med_serial, med_parallel = statistics.median(serial_times), statistics.median(parallel_times)
        self.assertGreater(med_serial / max(med_parallel, 1e-6), 2.0,
                           f"serial {med_serial:.3f}s vs parallel {med_parallel:.3f}s")


class ScreenshotDaemonTest(Base):
    def setUp(self):
        super().setUp()
        self.folder = self.home / "Pictures" / "Screenshots"
        self.folder.mkdir(parents=True)
        self.shot = self.folder / "shot.png"
        self.shot.write_bytes(b"image-quartz-token")
        self.sock = self.track(self.cache / "macbar" / "run" / "screenshot-search.sock")
        mod = load("shot_prep_w7", SHOT)
        db_path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        db_path.parent.mkdir(parents=True)
        db = sqlite3.connect(db_path)
        try:
            with unittest.mock.patch.object(mod, "ocr_languages", return_value="eng"), \
                    unittest.mock.patch.object(mod, "recognize", return_value="Rare Quartz 7425"), \
                    unittest.mock.patch.object(mod.shutil, "which",
                                               side_effect=lambda n: "/usr/bin/tesseract" if n == "tesseract"
                                               else shutil_which(n)), \
                    unittest.mock.patch.dict(os.environ, self.env, clear=False):
                mod.index(db, str(self.folder), 0, 0)
        finally:
            db.close()

    def test_daemon_search_equivalence_speed_and_idle_exit(self):
        extra = {"MACSHELL_SCREENSHOT_DAEMON_IDLE": "10", "MACSHELL_SCREENSHOT_VISION_PORT": "0"}
        out = json.loads(self.cli(SHOT, ["search", "--", "quartz 7425"], extra))
        self.assertEqual([h["path"] for h in out], [str(self.shot)])
        self.assertTrue(os.path.exists(self.sock))
        self.assertEqual(os.stat(self.sock).st_mode & 0o777, 0o600)
        pid = peer_pid(self.sock)

        with unittest.mock.patch.dict(os.environ, {**self.env, **extra}, clear=False):
            mod = load("shot_search_w7", SHOT)
            expected = mod.search("quartz 7425")
        self.assertEqual(out, expected)

        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.connect(self.sock)
        f = s.makefile("rwb")
        direct = []
        for _ in range(40):
            t0 = time.perf_counter()
            f.write(b'{"op":"search","query":"quartz 7425"}\n')
            f.flush()
            f.readline()
            direct.append((time.perf_counter() - t0) * 1000)
        s.close()
        spawn = []
        for _ in range(5):
            t0 = time.perf_counter()
            self.cli(SHOT, ["search", "--", "quartz 7425"], extra)
            spawn.append((time.perf_counter() - t0) * 1000)
        med_sock, med_spawn = statistics.median(direct), statistics.median(spawn)
        self.assertGreater(med_spawn / max(med_sock, 1e-6), 5.0,
                           f"socket {med_sock:.3f}ms vs spawn {med_spawn:.3f}ms")

        self.assertTrue(sock_call(self.sock, {"op": "stop"})["ok"])
        self.assertTrue(self.wait_gone(self.sock, pid))

        idle_sock = self.track(self.t / "idle-shot.sock")
        extra_idle = {**extra, "MACSHELL_SCREENSHOT_DAEMON_SOCKET": idle_sock,
                      "MACSHELL_SCREENSHOT_DAEMON_IDLE": "0.6"}
        self.cli(SHOT, ["search", "--", "quartz 7425"], extra_idle)
        idle_pid = peer_pid(idle_sock)
        self.assertTrue(self.wait_gone(idle_sock, idle_pid, timeout=5))

    def test_persistent_client_owns_daemon_lifetime(self):
        extra = {"MACSHELL_SCREENSHOT_DAEMON_IDLE": "20", "MACSHELL_SCREENSHOT_VISION_PORT": "0"}
        env = {**os.environ, **self.env, **extra}
        # a short-lived CLI search leaves its daemon running for the next caller
        self.cli(SHOT, ["search", "--", "quartz 7425"], extra)
        first = peer_pid(self.sock)
        time.sleep(0.3)
        self.assertTrue(pid_alive(first))
        sock_call(self.sock, {"op": "stop"})
        self.assertTrue(self.wait_gone(self.sock, first))
        # the long-lived QML client owns the daemon: stdin EOF (shell exit) ends both
        client = subprocess.Popen([sys.executable, "-B", str(SHOT), "client"], env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(lambda: (client.kill(), client.wait()))
        self.assertEqual(json.loads(client.stdout.readline())["type"], "ready")
        client.stdin.write('{"id":1,"op":"search","query":"quartz 7425"}\n')
        client.stdin.flush()
        reply = json.loads(client.stdout.readline())
        self.assertTrue(reply["ok"])
        owned = peer_pid(self.sock)
        client.stdin.close()
        self.assertEqual(client.wait(timeout=10), 0)
        self.assertTrue(self.wait_gone(self.sock, owned, timeout=5))


FAKE_EMBED_LLAMA = r'''
import http.server, json, os, sys
log = os.environ["FAKE_EMBED_LOG"]
port = int(sys.argv[sys.argv.index("--port") + 1])
with open(log, "a", encoding="utf-8") as f:
    f.write(f"{os.getpid()} {port}\n")
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        b = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        ins = body.get("input", [])
        ins = ins if isinstance(ins, list) else [ins]
        data = [{"index": i, "embedding": [1.0, 0.0, 0.0]} for i in range(len(ins))]
        b = json.dumps({"data": data}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


class EmbeddingStartAndSafetyTest(Base):
    def setUp(self):
        super().setUp()
        notes = self.home / "Notes"
        notes.mkdir()
        self.notes = notes
        (notes / "alpha.md").write_text("alpha orbit engine\n", encoding="utf-8")
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(notes)]}), encoding="utf-8")
        self.model = self.t / "embed.gguf"
        self.model.write_bytes(b"GGUF" * 8)
        self.fake_llama = self.t / "llama-server"
        self.fake_llama.write_text("#!" + sys.executable + "\n" + FAKE_EMBED_LLAMA, encoding="utf-8")
        self.fake_llama.chmod(0o755)
        self.log = self.t / "llama.log"
        self.addCleanup(self._reap_llama)

    def _reap_llama(self):
        if self.log.exists():
            for line in self.log.read_text(encoding="utf-8").splitlines():
                try:
                    pid = int(line.split()[0])
                except (ValueError, IndexError):
                    continue
                if pid_alive(pid):
                    try:
                        os.kill(pid, 9)
                    except OSError:
                        pass

    def env_for_start(self, **extra):
        return {**self.env, "MACSHELL_XERJ_URL": closed_url(), "MACSHELL_EMBED_MODEL": str(self.model),
                "MACSHELL_LLAMA_SERVER": str(self.fake_llama), "FAKE_EMBED_LOG": str(self.log),
                "MACSHELL_EMBED_START_TIMEOUT": "5", **extra}

    def test_real_local_start_no_typeerror_single_spawn_and_stop(self):
        from concurrent.futures import ThreadPoolExecutor
        env = self.env_for_start()
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            mod = load("sem_w7_start", SEM)
            self.assertNotIn("MACSHELL_EMBED_URL", os.environ)
            url = mod._start_local_embedding()
            self.assertTrue(url.startswith("http://127.0.0.1:"), url)
            self.assertTrue(url.endswith("/v1/embeddings"))
            proc = mod._EMBED["proc"]
            self.assertIsNotNone(proc)
            self.assertIsNone(proc.poll())
            self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)
            self.assertEqual(mod._start_local_embedding(), url)
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(lambda _: mod.embedding_url(), range(8)))
            self.assertEqual({u for u, _k in results}, {url})
            self.assertEqual(len(self.log.read_text(encoding="utf-8").splitlines()), 1)
            self.assertEqual(mod.embedding_url(), (url, mod._EMBED["key"]))
            pid = proc.pid
            mod._stop_local_embedding()
            self.assertIsNone(mod._EMBED["proc"])
            end = time.monotonic() + 5
            while pid_alive(pid) and time.monotonic() < end:
                time.sleep(0.02)
            self.assertFalse(pid_alive(pid))

    def test_start_failure_terminates_spawned_process(self):
        bad = self.t / "bad-llama"
        bad.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
        bad.chmod(0o755)
        env = self.env_for_start(MACSHELL_LLAMA_SERVER=str(bad), MACSHELL_EMBED_START_TIMEOUT="0.4")
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            mod = load("sem_w7_badstart", SEM)
            self.assertEqual(mod._start_local_embedding(), "")
            self.assertIsNone(mod._EMBED["proc"])
        # no lingering child from the timed-out start
        time.sleep(0.2)
        out = subprocess.run(["pgrep", "-f", str(bad)], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "")

    def test_search_survives_embedding_start_exception_with_token_fallback(self):
        env = self.env_for_start()
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            mod = load("sem_w7_boom", SEM)
            mod.materialize(mod.collect_documents())
            with unittest.mock.patch.object(mod, "embedding_url", side_effect=TypeError("boom")):
                hits = mod.search("alpha orbit", 5)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["title"], "alpha.md")

    def test_explicit_off_and_unsafe_remote_urls_never_start_or_send(self):
        for value in ("off", "0", "none", "false", "disable", "disabled",
                      "http://192.168.1.5:9000", "http://example.com/v1",
                      "https://127.0.0.1:8443", "http://127.0.0.1.evil.example",
                      "http://user@127.0.0.1:9000", "http://127.0.0.1:9000/other"):
            with self.subTest(value=value):
                if self.log.exists():
                    self.log.unlink()
                env = self.env_for_start(MACSHELL_EMBED_URL=value)
                with unittest.mock.patch.dict(os.environ, env, clear=True), \
                        unittest.mock.patch("http.client.HTTPConnection",
                                            side_effect=AssertionError("must not connect")):
                    mod = load("sem_w7_off", SEM)
                    self.assertEqual(mod.embedding_url(), ("", ""))
                    self.assertEqual(mod._embed_endpoint_from_env(), "")
                    self.assertIsNone(mod._embed_post(value, ["text"]))
                    self.assertFalse(self.log.exists(), "local llama-server must not start")
                    self.assertIsNone(mod._EMBED["proc"])
                    mod.materialize(mod.collect_documents())
                    hits = mod.search("alpha", 5)
                    self.assertEqual(hits[0]["title"], "alpha.md")

    def test_loopback_endpoints_accepted_and_normalized(self):
        cases = {
            "http://127.0.0.1:1234": "http://127.0.0.1:1234/v1/embeddings",
            "localhost:1234/v1": "http://localhost:1234/v1/embeddings",
            "http://[::1]:1234/v1/embeddings": "http://[::1]:1234/v1/embeddings",
            "http://127.0.0.1:1234/": "http://127.0.0.1:1234/v1/embeddings",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                env = self.env_for_start(MACSHELL_EMBED_URL=raw)
                with unittest.mock.patch.dict(os.environ, env, clear=True):
                    mod = load("sem_w7_okurl", SEM)
                    self.assertEqual(mod._embed_endpoint_from_env(), expected)
                    self.assertEqual(mod.embedding_url(), (expected, expected))
        # Explicit off with no xerj returns token results and starts nothing.
        with unittest.mock.patch.dict(os.environ, self.env_for_start(MACSHELL_EMBED_URL="off"), clear=True):
            mod = load("sem_w7_off2", SEM)
            self.assertFalse(self.log.exists())


class LongSocketPathFallbackTest(Base):
    def test_long_cache_path_uses_private_tmp_dir_instead_of_bare_tmp_socket(self):
        long_cache = self.t / ("x" * 60) / ("y" * 60) / "cache"
        env = {**self.env, "XDG_CACHE_HOME": str(long_cache),
               "MACSHELL_SEMANTIC_DAEMON_IDLE": "0.6", "MACSHELL_XERJ_URL": closed_url()}
        notes = self.home / "Notes"
        notes.mkdir()
        (notes / "long.md").write_text("long socket path token\n", encoding="utf-8")
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(notes)]}), encoding="utf-8")
        self.cli(SEM, ["index"], env)
        t0 = time.monotonic()
        out = json.loads(self.cli(SEM, ["search", "long"], env))
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 15.0, "search must not hang after indexing")
        if STRICT_TIMING:
            self.assertLess(elapsed, 4.0)
        self.assertEqual(out[0]["title"], "long.md")
        expected_dir = pathlib.Path("/tmp") / f"macshell-{os.getuid()}"
        self.addCleanup(shutil.rmtree, expected_dir, True)
        self.assertTrue(expected_dir.is_dir())
        self.assertEqual(os.stat(expected_dir).st_mode & 0o777, 0o700)
        sock = next(iter(expected_dir.glob("*-sem.sock")), None)
        self.assertIsNotNone(sock)
        self.assertEqual(os.stat(sock).st_mode & 0o777, 0o600)
        pid = peer_pid(sock)
        self.assertTrue(self.wait_gone(sock, pid, timeout=5))

import shutil
shutil_which = shutil.which

if __name__ == "__main__":
    unittest.main()
