"""Item 547 AI-Wave 1: model-server ownership behind a setsid launcher (AI-BUG-001), router fallback (AI-BUG-002),
CPU-only servers without gpu-job and with fixed router threads (AI-BUG-003/008, AI-PERF-005).

The launchers here behave like gpu-job since 2026-12-11: the real server runs as their child in a new session, so it
has its own process group. Nothing touches the GPU or a live llama-server: every server is a stdlib fake.
"""
import importlib.util
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

from py_helpers import import_from
from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
ai_core = import_from(ASSETS, "ai_core")


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


shell_ai = load("shell_ai_wave1", "shell-ai.py")
writing = load("writing_tools_wave1", "writing-tools.py")
notif = load("notif_ai_wave1", "notif-ai.py")

# Fake llama-server: /health, one non-streamed chat answer; records its pid. The router alias fails when asked to.
FAKE_LLAMA = r'''
import json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
if os.environ.get("FAKE_ROUTER_FAILS") and "macshell-shell-ai-tiny" in sys.argv:
    sys.exit(3)
port = int(sys.argv[sys.argv.index("--port") + 1])
key = open(sys.argv[sys.argv.index("--api-key-file") + 1]).read().strip()
if os.environ.get("FAKE_LLAMA_PIDS"):
    with open(os.environ["FAKE_LLAMA_PIDS"], "a") as f:
        f.write(f"{os.getpid()}\n")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self.reply(200, {"status": "ok"})
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Authorization") != "Bearer " + key:
            return self.reply(401, {})
        self.reply(200, {"choices": [{"message": {"content": "Weil Licht gestreut wird."}}]})
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''

# gpu-job's shape: the payload is a child in its own session; SIGTERM to the launcher is passed on to it.
SETSID_LAUNCHER = r'''
import signal, subprocess, sys
child = subprocess.Popen([sys.executable, "-I", PAYLOAD, *sys.argv[1:]], start_new_session=True)
signal.signal(signal.SIGTERM, lambda *_: child.terminate())
sys.exit(child.wait())
'''

# A plain TCP listener on argv[1]; argv[2] == "reuse" sets SO_REUSEPORT so two processes can share the port.
LISTENER = r'''
import socket, sys, time
s = socket.socket()
if sys.argv[2:] == ["reuse"]:
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
s.bind(("127.0.0.1", int(sys.argv[1])))
s.listen()
time.sleep(60)
'''


def write_script(path: pathlib.Path, body: str, **consts) -> pathlib.Path:
    head = "".join(f"{k} = {v!r}\n" for k, v in consts.items())
    path.write_text("#!" + sys.executable + " -I\n" + head + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def wait_listening(port: int, n: int = 1, timeout: float = 10.0 if STRICT_TIMING else 30.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if len(ai_core.listening_inodes(port)) >= n:
            return
        time.sleep(0.02)
    raise AssertionError(f"nothing listens on {port}")


class Procs:
    """Starts processes in their own sessions and kills every one of them (and their sessions) on close."""

    def __init__(self):
        self.procs = []
        self.extra_pids = []

    def start(self, argv, **kw):
        p = subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        self.procs.append(p)
        return p

    def close(self):
        for pid in self.extra_pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait(10 if STRICT_TIMING else 30)


class OwnershipBehindSetsid(unittest.TestCase):
    """AI-BUG-001: the listener of a setsid'd child is ours; any other listener on the port is not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = pathlib.Path(self.tmp.name)
        self.procs = Procs()
        self.listener = write_script(self.t / "listener.py", LISTENER)
        self.port = ai_core.free_port()

    def tearDown(self):
        self.procs.close()
        self.tmp.cleanup()

    def launcher(self):
        return write_script(self.t / "launcher.py", SETSID_LAUNCHER, PAYLOAD=str(self.listener))

    def test_child_in_a_new_session_is_ours(self):
        p = self.procs.start([str(self.launcher()), str(self.port)])
        wait_listening(self.port)
        child = int(pathlib.Path(f"/proc/{p.pid}/task/{p.pid}/children").read_text().split()[0])
        self.assertNotEqual(os.getpgid(child), os.getpgid(p.pid))     # the case the pgid-only check rejected
        self.assertTrue(ai_core.port_owned_by_process_group(self.port, p.pid))

    def test_child_of_the_setsid_binary_is_ours(self):
        sh = self.t / "wrap.sh"
        sh.write_text(f'#!/bin/sh\nsetsid -w {sys.executable} -I {self.listener} "$@"\n', encoding="utf-8")
        sh.chmod(0o755)
        p = self.procs.start([str(sh), str(self.port)])
        wait_listening(self.port)
        child = int(pathlib.Path(f"/proc/{p.pid}/task/{p.pid}/children").read_text().split()[0])
        self.procs.extra_pids.append(child)                          # its own session: killpg of the sh misses it
        self.assertNotEqual(os.getpgid(child), os.getpgid(p.pid))
        self.assertTrue(ai_core.port_owned_by_process_group(self.port, p.pid))

    def test_foreign_listener_on_the_port_is_rejected(self):
        self.procs.start([sys.executable, "-I", str(self.listener), str(self.port)])
        wait_listening(self.port)
        ours = self.procs.start([str(self.launcher()), str(ai_core.free_port())])
        self.assertFalse(ai_core.port_owned_by_process_group(self.port, ours.pid))

    def test_foreign_listener_next_to_ours_is_rejected(self):
        ours = self.procs.start([str(self.launcher()), str(self.port), "reuse"])
        wait_listening(self.port)
        self.assertTrue(ai_core.port_owned_by_process_group(self.port, ours.pid))
        self.procs.start([sys.executable, "-I", str(self.listener), str(self.port), "reuse"])
        wait_listening(self.port, 2)
        self.assertFalse(ai_core.port_owned_by_process_group(self.port, ours.pid))

    def test_unrelated_process_is_not_an_owner(self):
        self.procs.start([str(self.launcher()), str(self.port)])
        wait_listening(self.port)
        bystander = self.procs.start([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
        self.assertFalse(ai_core.port_owned_by_process_group(self.port, bystander.pid))


class DaemonsStartBehindSetsid(unittest.TestCase):
    """AI-BUG-001 end to end: each daemon starts its model through a gpu-job-shaped launcher and the server is
    gone again after stop."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.t = pathlib.Path(self.tmp.name)
        (t / "run").mkdir(mode=0o700)
        (t / "cfg" / "macbar").mkdir(parents=True)
        self.model = t / "model.gguf"
        self.model.write_bytes(b"GGUF")
        fake = write_script(t / "fake-llama.py", FAKE_LLAMA)
        launcher = write_script(t / "gpu-job-like", SETSID_LAUNCHER, PAYLOAD=str(fake))
        self.pids = t / "llama.pids"
        env = {"HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"), "XDG_CONFIG_HOME": str(t / "cfg"),
               "XDG_CACHE_HOME": str(t / "cache"), "MACSHELL_LLAMA_SERVER": str(launcher),
               "FAKE_LLAMA_PIDS": str(self.pids)}
        patcher = unittest.mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for pid in self.server_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.tmp.cleanup()

    def server_pids(self):
        return [int(x) for x in self.pids.read_text().split()] if self.pids.exists() else []

    def gone(self, pid, timeout=10.0 if STRICT_TIMING else 30.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                with open(f"/proc/{pid}/stat") as f:
                    if f.read().split(") ", 1)[1][0] == "Z":
                        return True
            except OSError:
                return True
            time.sleep(0.05)
        return False

    def check(self, slot, err):
        self.assertEqual(err, "")
        [pid] = self.server_pids()
        self.assertNotEqual(os.getpgid(pid), os.getpgid(slot.proc.pid))
        slot.stop_llama()
        self.assertTrue(self.gone(pid), "server outlived stop_llama")

    def test_shell_ai_chat_slot(self):
        slot = shell_ai.LlamaSlot()
        self.check(slot, slot.ensure_llama(str(self.model)))

    def test_shell_ai_router_slot(self):
        slot = shell_ai.LlamaSlot()
        self.check(slot, slot.ensure_llama(str(self.model), tiny=True))

    def test_writing_tools(self):
        d = writing.Daemon()
        self.check(d, d.ensure_llama(str(self.model)))

    def test_notif_ai(self):
        d = notif.NotifDaemon()
        self.check(d, d.ensure_llama(str(self.model)))


class RouterFailureFallsBackToChat(unittest.TestCase):
    """AI-BUG-002: a router that does not start must not take Shell AI down; the chat model answers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        (t / "run").mkdir(mode=0o700)
        (t / "cfg" / "macbar").mkdir(parents=True)
        model, tiny = t / "chat.gguf", t / "tiny.gguf"
        model.write_bytes(b"GGUF")
        tiny.write_bytes(b"GGUF")
        (t / "cfg" / "macbar" / "spotlight-content.json").write_text(json.dumps(
            {"aiEnabled": True, "aiModel": str(model), "aiTinyEnabled": True, "aiTinyModel": str(tiny)}))
        fake = write_script(t / "llama-server", FAKE_LLAMA)
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(t), "XDG_RUNTIME_DIR": str(t / "run"),
                    "XDG_CONFIG_HOME": str(t / "cfg"), "XDG_CACHE_HOME": str(t / "cache"),
                    "MACSHELL_LLAMA_SERVER": str(fake), "FAKE_ROUTER_FAILS": "1"}

    def tearDown(self):
        subprocess.run([sys.executable, "-I", str(ASSETS / "shell-ai.py"), "stop"], env=self.env,
                       capture_output=True, timeout=20 if STRICT_TIMING else 60)
        self.tmp.cleanup()

    def test_ask_is_answered_by_the_chat_model(self):
        out = subprocess.run([sys.executable, "-I", str(ASSETS / "shell-ai.py"), "ask", "warum ist der himmel blau"],
                             env=self.env, capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180, check=True).stdout
        r = json.loads(out)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["answer"], "Weil Licht gestreut wird.")


class CpuServersSkipGpuJob(unittest.TestCase):
    """AI-BUG-003/008, AI-PERF-005: CPU-only servers run the real binary directly (no gpu-job admission, no GPU
    lock, no Vulkan init); the GPU chat server stays under `gpu-job --shared`."""

    def setUp(self):
        patcher = unittest.mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("MACSHELL_LLAMA_SERVER", None)

    def test_prefix_prefers_the_system_binary_over_the_path_wrapper(self):
        with tempfile.TemporaryDirectory() as td:
            real = pathlib.Path(td) / "llama-server"
            real.write_text("#!/bin/sh\n")
            real.chmod(0o755)
            self.assertEqual(ai_core.cpu_llama_prefix(system_llama=str(real)), [str(real)])
            self.assertEqual(ai_core.cpu_llama_prefix(system_llama=str(real) + ".missing"), ["llama-server"])
            self.assertEqual(ai_core.cpu_llama_prefix("/my/llama", system_llama=str(real)), ["/my/llama"])
            os.environ["MACSHELL_LLAMA_SERVER"] = "/env/llama"
            self.assertEqual(ai_core.cpu_llama_prefix(system_llama=str(real)), ["/env/llama"])

    def cpu_commands(self, key):
        return {
            "router": shell_ai.build_tiny_cmd("/m.gguf", 1, key),
            "vision": shell_ai.build_vision_cmd("/m.gguf", "/mm.gguf", 1, key),
            "writing": writing.build_llama_cmd("/m.gguf", 1, key),
            "notif": notif.build_cmd("/m.gguf", 1, key),
        }

    def test_cpu_servers_never_go_through_gpu_job(self):
        for name, cmd in self.cpu_commands(pathlib.Path("/k")).items():
            with self.subTest(name):
                self.assertEqual(cmd[:1], ai_core.cpu_llama_prefix())
                self.assertFalse(any("gpu-job" in a for a in cmd), cmd)
                self.assertEqual(cmd[cmd.index("-ngl") + 1], "0")
                self.assertEqual(cmd[cmd.index("--device") + 1], "none")

    def test_router_has_fixed_threads(self):
        cmd = shell_ai.build_tiny_cmd("/m.gguf", 1, pathlib.Path("/k"))
        self.assertEqual(int(cmd[cmd.index("-t") + 1]), min(4, os.cpu_count()))
        self.assertEqual(int(cmd[cmd.index("-tb") + 1]), min(8, os.cpu_count()))

    def test_gpu_chat_server_stays_under_shared_gpu_job(self):
        with tempfile.TemporaryDirectory() as td:
            gj, real = pathlib.Path(td) / "gpu-job", pathlib.Path(td) / "llama-server"
            for p in (gj, real):
                p.write_text("#!/bin/sh\n")
                p.chmod(0o755)
            prefix = shell_ai.resolve_llama_prefix(server_override="", gpu_job_path=str(gj), system_llama=str(real))
            self.assertEqual(prefix, [str(gj), "--shared", str(real)])


if __name__ == "__main__":
    unittest.main()
