"""Background helpers stay asleep while nothing concerns them and give up on a peer that stops answering."""
import http.server
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
BRIDGE = ASSETS / "appmenu-bridge.py"
REGISTRAR = "com.canonical.AppMenu.Registrar"
REGISTRAR_PATH = "/com/canonical/AppMenu/Registrar"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def wait_until(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


def context_switches(pid):
    """Voluntary context switches of all threads: how often the process went back to sleep."""
    total = 0
    for task in pathlib.Path(f"/proc/{pid}/task").iterdir():
        for line in (task / "status").read_text().splitlines():
            if line.startswith("voluntary_ctxt_switches"):
                total += int(line.split()[1])
    return total


def bus_scenario():
    """Runs inside a private session bus: unrelated clients come and go, then a menu owner registers and leaves."""
    from gi.repository import Gio, GLib

    address = os.environ["DBUS_SESSION_BUS_ADDRESS"]

    def connect():
        return Gio.DBusConnection.new_for_address_sync(
            address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)

    def call(conn, method, args, reply=None):
        return conn.call_sync(REGISTRAR, REGISTRAR_PATH, REGISTRAR, method, args, reply,
                              Gio.DBusCallFlags.NONE, 3000, None)

    bridge = subprocess.Popen([sys.executable, "-I", "-B", str(BRIDGE), "watch"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        ready = json.loads(bridge.stdout.readline())
        observer = connect()

        def menu_of(xid):
            return call(observer, "GetMenuForWindow", GLib.Variant("(u)", (xid,)),
                        GLib.VariantType("(so)")).unpack()[0]

        menu_of(1)
        before = context_switches(bridge.pid)
        for _ in range(100):
            connect().close_sync(None)
        menu_of(1)                  # answered after everything the bus queued for the bridge before
        wakeups = context_switches(bridge.pid) - before

        owner = connect()
        call(owner, "RegisterWindow", GLib.Variant("(uo)", (4242, "/menu")))
        registered = menu_of(4242) == owner.get_unique_name()
        owner.close_sync(None)
        released = wait_until(lambda: menu_of(4242) == "")
        print(json.dumps({"ready": ready["registrar"], "wakeups": wakeups,
                          "registered": registered, "released": released}))
    finally:
        bridge.stdin.close()
        bridge.wait(timeout=5)


class AppmenuBridgeIdleTests(unittest.TestCase):
    def test_foreign_bus_clients_do_not_wake_the_bridge(self):
        if not shutil.which("dbus-run-session") or importlib.util.find_spec("gi") is None:
            self.skipTest("needs dbus-run-session and PyGObject")
        run = subprocess.run(["dbus-run-session", "--", sys.executable, "-B", __file__, "--bus-scenario"],
                             capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        got = json.loads(run.stdout.splitlines()[-1])
        self.assertTrue(got["ready"])
        self.assertTrue(got["registered"], "a menu owner must still be able to register")
        self.assertTrue(got["released"], "the menu of an owner that left the bus must go away")
        self.assertLess(got["wakeups"], 40, "100 unrelated clients must not wake the bridge")


class FakeHyprland:
    def __init__(self, runtime):
        base = pathlib.Path(runtime) / "hypr" / "sig"
        base.mkdir(parents=True)
        self.title = "first"
        self.fetches = 0
        self.hang = False
        self.events = None
        self.on_fetch = None
        self.servers = []
        for name, handler in ((".socket.sock", self._command), (".socket2.sock", self._event)):
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(base / name))
            server.listen(16)
            self.servers.append(server)
            threading.Thread(target=self._serve, args=(server, handler), daemon=True).start()

    def _serve(self, server, handler):
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            handler(conn)

    def _command(self, conn):
        conn.recv(64)
        self.fetches += 1
        body = json.dumps([{"address": "0xa1", "mapped": True, "title": self.title, "class": "term",
                            "workspace": {"id": 1}}]).encode()
        if self.on_fetch:
            self.on_fetch()
        if self.hang:
            self.kept = conn
            return
        conn.sendall(body)
        conn.close()

    def _event(self, conn):
        self.events = conn

    def retitle(self, title):
        self.title = title
        self.events.sendall(f"windowtitle>>a1\nwindowtitlev2>>a1,{title}\n".encode())

    def close(self):
        for server in self.servers:
            server.close()


class SpotlightWindowWatcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.hypr = FakeHyprland(tmp.name)
        self.addCleanup(self.hypr.close)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp.name, "HYPRLAND_INSTANCE_SIGNATURE": "sig"})
        env.start()
        self.addCleanup(env.stop)
        self.sp = load("spotlight_providers_background", ASSETS / "spotlight_providers_core.py")
        self.addCleanup(self.sp._close_caches)
        self.search()
        self.assertTrue(wait_until(lambda: self.hypr.events is not None))
        # One fetch by the first query, one before and one after the watcher subscribes.
        self.assertTrue(wait_until(lambda: self.hypr.fetches == 3 and self.sp._HYPR_STATE["ready"]))

    def search(self, query="term"):
        return [hit["title"] for hit in self.sp.provide_windows(query, time.monotonic() + 1.0)]

    def retitle(self, title):
        seen = self.sp._HYPR_STATE.get("gen")
        self.hypr.retitle(title)
        self.assertTrue(wait_until(lambda: self.sp._HYPR_STATE.get("gen") != seen), "the event was not noticed")

    def test_window_events_cost_no_ipc_until_the_next_query(self):
        before = self.hypr.fetches
        for i in range(50):
            self.hypr.retitle(f"spinner {i}")
            time.sleep(0.004)
        self.assertTrue(wait_until(lambda: self.search() == ["spinner 49"]))
        self.assertLessEqual(self.hypr.fetches - before, 3, "an animated title must not refetch the window list")
        settled = self.hypr.fetches
        self.search()
        self.assertEqual(self.hypr.fetches, settled, "without a new event the list comes from RAM")

    def test_event_during_a_fetch_is_not_lost(self):
        self.retitle("second")
        seen = self.sp._HYPR_STATE["gen"]

        def overtake():
            self.hypr.on_fetch = None
            self.hypr.retitle("third")
            wait_until(lambda: self.sp._HYPR_STATE["gen"] != seen)

        self.hypr.on_fetch = overtake
        self.assertEqual(self.search(), ["second"])
        self.assertEqual(self.search(), ["third"])

    def test_hanging_compositor_yields_the_last_known_windows(self):
        self.retitle("second")
        self.hypr.hang = True
        started = time.monotonic()
        self.assertEqual(self.search(), ["first"])
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0, "the query must not use up its whole deadline")
        if STRICT_TIMING:
            self.assertLess(elapsed, 0.8, "the query must not use up its whole deadline")


class EmbeddingTimeoutTests(unittest.TestCase):
    def test_reused_connection_takes_the_timeout_of_the_current_request(self):
        release = threading.Event()

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            calls = 0

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                Handler.calls += 1
                if Handler.calls == 2:
                    release.wait(5)
                body = json.dumps({"data": [{"index": 0, "embedding": [1.0, 0.0]}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(release.set)
        semantic = load("semantic_search_background", ASSETS / "semantic_search_core.py")
        self.addCleanup(lambda: semantic._EMBED_HTTP.conn and semantic._EMBED_HTTP.conn.close())
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/embeddings"
        self.assertEqual(semantic._embed_post(url, ["index"], timeout=60.0), [[1.0, 0.0]])
        started = time.monotonic()
        self.assertIsNone(semantic._embed_post(url, ["query"], timeout=0.3))
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 10.0)
        if STRICT_TIMING:
            self.assertLess(elapsed, 3.0)


class GeniusBudgetTests(unittest.TestCase):
    def test_trickling_server_ends_with_an_empty_answer(self):
        driver = (
            "import importlib.util, io, sys, time\n"
            "spec = importlib.util.spec_from_file_location('genius', sys.argv[1])\n"
            "g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)\n"
            "class Trickle(io.BytesIO):\n"
            "    def read(self, *_):\n"
            "        while True: time.sleep(0.05)\n"         # every single read is in time, the body never ends
            "g.urllib.request.urlopen = lambda *a, **k: Trickle()\n"
            "g.TOTAL_BUDGET = 0.3\n"
            "sys.argv = ['genius', 'Artist', 'Title', sys.argv[2]]\n"
            "g.main()\n"
        )
        with tempfile.TemporaryDirectory() as cache:
            try:
                run = subprocess.run([sys.executable, "-I", "-B", "-c", driver,
                                      str(ROOT / "shared" / "genius-lyrics.py"), cache],
                                     capture_output=True, text=True, timeout=5, check=False)
            except subprocess.TimeoutExpired:
                self.fail("the lyrics helper hangs as long as the server keeps trickling")
        self.assertEqual((run.returncode, run.stdout.strip()), (0, "{}"), run.stderr)


if __name__ == "__main__":
    if sys.argv[1:] == ["--bus-scenario"]:
        bus_scenario()
    else:
        unittest.main()
