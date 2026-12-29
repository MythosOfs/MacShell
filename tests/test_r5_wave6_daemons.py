"""R5-Wave 6 regression tests for the non-AI daemons and their IPC paths.

  - MacShell/assets/mac-earbuds-ctl: event-driven BlueZ monitoring with >=60 s fallback reconcile instead of a
    30/min busctl storm, umask 0177 + S_ISSOCK-guarded socket removal, atomic SPATIAL_PID_FILE, 0700 RUNTIME_DIR
  - MacShell/assets/appmenu-bridge.py: bounded xprop thread pool, per-window query-map cleanup, registered-menu-only
    activate/aboutToShow, BrokenPipe-safe emit
  - MacShell/sysmon_reader.py: 0 disk writes in --stream, narrowed excepts, du_total > 0 guard
  - contrib/helium-tab-mixer/helium-audio-bridge.py: non-blocking browser stdout, epoll fd released on cleanup,
    bytearray frame buffer (Ladybird bridge keeps its subclass contract)
"""
import contextlib
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import select
import selectors
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from strict_timing import STRICT_TIMING
from unittest import mock

sys.dont_write_bytecode = True


def budget(strict):
    return strict if STRICT_TIMING else max(strict * 5.0, 30.0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
EARBUDS = ASSETS / "mac-earbuds-ctl"
APPMENU = ASSETS / "appmenu-bridge.py"
SYSMON = ROOT / "MacShell" / "sysmon_reader.py"
HELIUM = ROOT / "contrib" / "helium-tab-mixer" / "helium-audio-bridge.py"


def load_module(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


earbuds = load_module("mac_earbuds_ctl_r5w6", EARBUDS)
appmenu = load_module("appmenu_bridge_r5w6", APPMENU)
helium = load_module("helium_audio_bridge_r5w6", HELIUM)
sysmon = load_module("sysmon_reader_r5w6", SYSMON)


class _StopDaemon(BaseException):
    pass


# ── mac-earbuds-ctl ────────────────────────────────────────────────────────────────────────────────────────────
class _NoBlueZMonitor:
    proc = None

    def start(self):
        return True

    def fileno(self):
        return None

    def drain(self):
        return False

    def close(self):
        pass


class EarbudsIdleBackoffTests(unittest.TestCase):
    """Without a matching pair attached the daemon must not fork busctl/bluetoothctl periodically."""

    SIM_SECONDS = 300.0

    def test_idle_bt_reconciles_only_at_the_conservative_fallback_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "earbuds.sock")
            state_path = os.path.join(tmp, "earbuds-state.json")
            clock = {"t": 1000.0}
            polls = []
            errors = []

            def clock_now():
                return clock["t"]

            def fake_devices():
                polls.append(clock["t"])
                return []

            def fake_select(rlist, wlist, xlist, timeout=None):
                clock["t"] += timeout if timeout else 0.1
                if clock["t"] - 1000.0 > self.SIM_SECONDS:
                    raise _StopDaemon()
                return [], [], []

            def run():
                try:
                    earbuds.run_daemon()
                except _StopDaemon:
                    pass
                except BaseException as exc:        # noqa: BLE001 - the daemon loop must not die silently
                    errors.append(exc)

            with mock.patch.object(earbuds, "RUNTIME_DIR", tmp), \
                    mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                    mock.patch.object(earbuds, "STATE_PATH", state_path), \
                    mock.patch.object(earbuds, "BlueZMonitor", _NoBlueZMonitor), \
                    mock.patch.object(earbuds, "get_bt_audio_devices", side_effect=fake_devices), \
                    mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                    mock.patch.object(earbuds.select, "select", side_effect=fake_select), \
                    mock.patch.object(earbuds.time, "monotonic", side_effect=clock_now), \
                    mock.patch.object(earbuds.signal, "signal"):
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                thread.join(timeout=budget(30.0))

            self.assertFalse(thread.is_alive(), "daemon loop did not return")
            self.assertEqual(errors, [])
            self.assertGreaterEqual(len(polls), 5, f"too few polls to judge: {polls}")

            gaps = [b - a for a, b in zip(polls, polls[1:])]
            for gap in gaps:
                self.assertGreaterEqual(gap, 59.0, f"fallback poll every {gap}s is below the 60 s floor: {polls}")
            forked_per_minute = 60.0 / min(gaps)
            self.assertLessEqual(forked_per_minute, 1.0, f"{forked_per_minute:.1f} forks/min: {polls}")

    def test_unix_request_resets_the_fallback_window_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "earbuds.sock")
            state_path = os.path.join(tmp, "earbuds-state.json")
            clock = {"t": 1000.0}
            polls = []
            waits = []
            answered = []
            errors = []

            def fake_devices():
                polls.append(clock["t"])
                return []

            clients = []

            def fake_select(rlist, wlist, xlist, timeout=None):
                waits.append(timeout)
                if len(waits) == 1:
                    # A UI request arrives during the 60 s fallback wait: it must be answered and
                    # trigger an immediate reconcile instead of waiting out the full window.
                    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    client.settimeout(budget(3.0))
                    client.connect(sock_path)
                    clients.append(client)
                    return list(rlist), [], []
                clock["t"] += timeout if timeout else 0.1
                if len(waits) > 3:
                    raise _StopDaemon()
                return [], [], []

            def run():
                try:
                    earbuds.run_daemon()
                except _StopDaemon:
                    pass
                except BaseException as exc:        # noqa: BLE001
                    errors.append(exc)

            with mock.patch.object(earbuds, "RUNTIME_DIR", tmp), \
                    mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                    mock.patch.object(earbuds, "STATE_PATH", state_path), \
                    mock.patch.object(earbuds, "BlueZMonitor", _NoBlueZMonitor), \
                    mock.patch.object(earbuds, "get_bt_audio_devices", side_effect=fake_devices), \
                    mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                    mock.patch.object(earbuds.select, "select", side_effect=fake_select), \
                    mock.patch.object(earbuds.time, "monotonic", lambda: clock["t"]), \
                    mock.patch.object(earbuds.signal, "signal"):
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                thread.join(timeout=budget(30.0))

            try:
                self.assertFalse(thread.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(len(clients), 1, "no UI request was made during the idle wait")
                answered.extend(client.recv(16) for client in clients)
            finally:
                for client in clients:
                    client.close()
            self.assertEqual(answered, [b"ERR\n"], "UI request was not answered from the idle branch")
            self.assertEqual(waits[0], 60.0)
            self.assertEqual(polls[0], 1000.0, "first poll must happen at start-up")
            self.assertEqual(polls[1], 1000.0, "UI request did not trigger an immediate reconcile")


class EarbudsSocketHygieneTests(unittest.TestCase):
    def test_daemon_socket_is_0600_and_runtime_dir_is_0700(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = os.path.join(tmp, "rt")
            cfg = os.path.join(tmp, "cfg")
            empty_bin = os.path.join(tmp, "bin")
            for d in (cfg, empty_bin):
                os.makedirs(d)
            env = {
                "PATH": empty_bin,
                "HOME": tmp,
                "XDG_RUNTIME_DIR": rt,
                "XDG_CONFIG_HOME": cfg,
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            proc = subprocess.Popen(
                [sys.executable, "-I", "-B", str(EARBUDS), "daemon"],
                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            )
            sock_path = os.path.join(rt, "macshell-earbuds.sock")
            try:
                deadline = time.monotonic() + budget(8.0)
                while time.monotonic() < deadline and not os.path.exists(sock_path):
                    if proc.poll() is not None:
                        self.fail("daemon exited before binding: " + proc.stderr.read())
                    time.sleep(0.02)
                self.assertTrue(os.path.exists(sock_path), "daemon did not bind its socket")
                st = os.lstat(sock_path)
                self.assertTrue(stat.S_ISSOCK(st.st_mode))
                self.assertEqual(stat.S_IMODE(st.st_mode), 0o600, "socket was world-readable/writable")
                self.assertEqual(stat.S_IMODE(os.stat(rt).st_mode), 0o700, "RUNTIME_DIR must be private")
            finally:
                proc.terminate()
                proc.wait(timeout=budget(8.0))
                proc.stderr.close()

    def test_foreign_file_is_never_replaced_by_the_socket(self):
        with tempfile.TemporaryDirectory() as tmp:
            rt = os.path.join(tmp, "rt")
            cfg = os.path.join(tmp, "cfg")
            empty_bin = os.path.join(tmp, "bin")
            for d in (rt, cfg, empty_bin):
                os.makedirs(d)
            sock_path = os.path.join(rt, "macshell-earbuds.sock")
            pathlib.Path(sock_path).write_text("keep me", encoding="utf-8")
            env = {
                "PATH": empty_bin,
                "HOME": tmp,
                "XDG_RUNTIME_DIR": rt,
                "XDG_CONFIG_HOME": cfg,
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(EARBUDS), "daemon"],
                env=env, capture_output=True, text=True, timeout=budget(10.0),
            )
            self.assertNotEqual(proc.returncode, 0, "daemon must refuse a non-socket at the socket path")
            self.assertEqual(pathlib.Path(sock_path).read_text(encoding="utf-8"), "keep me")

    def test_locks_no_follow_dynamic_select_and_cleanup_markers(self):
        src = EARBUDS.read_text(encoding="utf-8")
        self.assertIn("os.O_NOFOLLOW", src, "lock/pid helper must use O_NOFOLLOW")
        self.assertGreaterEqual(src.count("open_lock_fd("), 2, "both lock files must use canonical open_lock_fd")
        self.assertNotIn("select.select(read_socks, [], [], 2.5)", src,
                         "connected wait must be derived from next_bt_check, not fixed 2.5 s")
        self.assertIn("cleanup_rfcomm()", src.split("finally:", 1)[-1], "finally must clean up RFCOMM")

    def test_write_pid_atomic_publishes_0600_without_following_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = os.path.join(tmp, "rt-new")
            pid_file = os.path.join(runtime, "spatial360.pid")
            target = os.path.join(tmp, "target.txt")
            pathlib.Path(target).write_text("untouched", encoding="utf-8")
            earbuds.write_pid_atomic(pid_file, 4321)
            self.assertEqual(stat.S_IMODE(os.stat(runtime).st_mode), 0o700)
            self.assertEqual(pathlib.Path(pid_file).read_text(encoding="utf-8"), "4321")
            self.assertEqual(stat.S_IMODE(os.stat(pid_file).st_mode), 0o600)
            self.assertEqual(sorted(os.listdir(runtime)), ["spatial360.pid"], "temporary file left behind")

            # A symlinked PID path is replaced, never written through.
            os.unlink(pid_file)
            os.symlink(target, pid_file)
            earbuds.write_pid_atomic(pid_file, 99)
            self.assertFalse(os.path.islink(pid_file))
            self.assertEqual(pathlib.Path(pid_file).read_text(encoding="utf-8"), "99")
            self.assertEqual(pathlib.Path(target).read_text(encoding="utf-8"), "untouched")


# ── appmenu-bridge.py ─────────────────────────────────────────────────────────────────────────────────────────
class AppMenuPureHelperTests(unittest.TestCase):
    def test_emit_swallows_a_broken_pipe(self):
        class DeadPipe:
            def write(self, _data):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        with mock.patch.object(appmenu.sys, "stdout", DeadPipe()):
            appmenu.emit({"type": "menu", "menus": []})     # must not raise

    def test_emit_swallows_a_closed_stdout(self):
        class ClosedPipe:
            def write(self, _data):
                raise ValueError("I/O operation on closed file")

            def flush(self):
                raise ValueError("I/O operation on closed file")

        with mock.patch.object(appmenu.sys, "stdout", ClosedPipe()):
            appmenu.emit({"type": "changed", "pids": []})

    def test_forget_window_queries_drops_every_generation_of_that_window(self):
        seq = {(11, "org.a", "/menu/a"): 3, (11, "org.a", "/menu/b"): 1, (22, "org.b", "/menu/c"): 2}
        appmenu.forget_window_queries(seq, 11)
        self.assertEqual(seq, {(22, "org.b", "/menu/c"): 2})
        appmenu.forget_window_queries(seq, 999)
        self.assertEqual(seq, {(22, "org.b", "/menu/c"): 2})

    def test_valid_menu_target_rejects_traversal_and_relative_paths(self):
        self.assertTrue(appmenu.valid_menu_target(":1.42", "/menu/one"))
        for service, path in (("", "/menu/one"), (":1.42", "menu/one"), (":1.42", "/menu/../etc"),
                              (":1.42", ""), (":1.42", "/../x")):
            self.assertFalse(appmenu.valid_menu_target(service, path), f"{service!r} {path!r}")

    def test_window_owner_pid_async_is_bounded_by_two_workers(self):
        """Twelve simultaneous RegisterWindow calls must never run more than two xprop processes at once."""
        if not (shutil.which("dbus-daemon") and shutil.which("dbus-send")):
            self.skipTest("dbus-daemon/dbus-send not available")
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = os.path.join(tmp, "bin")
            os.makedirs(bin_dir)
            log = os.path.join(tmp, "xprop.log")
            shim = pathlib.Path(bin_dir) / "xprop"
            shim.write_text(
                "#!/bin/sh\n"
                'echo start >> "$FAKE_XPROP_LOG"\n'
                "sleep 0.25\n"
                'echo "_NET_WM_PID(CARDINAL) = 1"\n',
                encoding="utf-8",
            )
            shim.chmod(0o755)
            with _session_bus() as addr:
                if not addr:
                    self.skipTest("no session bus")
                env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=addr, PATH=bin_dir + os.pathsep + os.environ["PATH"],
                           FAKE_XPROP_LOG=log, PYTHONDONTWRITEBYTECODE="1")
                bridge = subprocess.Popen([sys.executable, "-I", "-B", str(APPMENU), "watch"],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          env=env)
                try:
                    ready = _read_json_line(bridge.stdout, timeout=budget(10.0))
                    self.assertIsNotNone(ready, "bridge did not become ready")
                    procs = []
                    for i in range(12):
                        procs.append(subprocess.Popen(
                            ["dbus-send", "--session", "--print-reply",
                             "--dest=com.canonical.AppMenu.Registrar",
                             "/com/canonical/AppMenu/Registrar",
                             "com.canonical.AppMenu.Registrar.RegisterWindow",
                             f"uint32:{700 + i}", f"objpath:/menu/w{700 + i}"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
                        ))
                    deadline = time.monotonic() + budget(30.0)
                    peak = 0
                    before = set()
                    while time.monotonic() < deadline:
                        now = _shim_processes(bridge.pid, bin_dir)
                        # ps reads one process after the other, so one list can hold an xprop that has just ended and its
                        # successor. Processes that are in two lists in a row did run at the same time.
                        peak = max(peak, len(now & before))
                        before = now
                        if _starts(log) >= 12 and not now:
                            break
                        time.sleep(0.02)
                    for p in procs:
                        try:
                            p.wait(timeout=budget(10.0))
                        except subprocess.TimeoutExpired:
                            p.kill()
                    self.assertIsNone(bridge.poll(), "bridge died under RegisterWindow pressure")
                finally:
                    _terminate(bridge)
            self.assertGreaterEqual(_starts(log), 12, "xprop shim was not exercised")
            self.assertLessEqual(peak, 2, f"{peak} xprop workers ran at once (executor cap is 2)")


def _starts(log_path):
    try:
        lines = pathlib.Path(log_path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    return sum(1 for line in lines if line.startswith("start"))


def _shim_processes(bridge_pid, bin_dir):
    """The fake xprops the bridge has started and that are alive right now, as PIDs.

    Only its own children: a shim that forks `sleep` is there twice with the same command line until the exec.
    """
    out = subprocess.run(["ps", "-o", "pid=,args=", "--ppid", str(bridge_pid)], capture_output=True, text=True).stdout
    return {int(line.split()[0]) for line in out.splitlines()
            if bin_dir in line and line.rstrip().endswith("_NET_WM_PID")}


@contextlib.contextmanager
def _session_bus():
    if not shutil.which("dbus-daemon"):
        yield None
        return
    out = subprocess.check_output(
        ["dbus-daemon", "--session", "--print-address=1", "--print-pid=1", "--fork"], text=True,
    ).splitlines()
    addr, pid = out[0].strip(), int(out[1].strip())
    try:
        yield addr
    finally:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass


def _read_json_line(stream, timeout=None):
    if timeout is None:
        timeout = budget(5.0)
    end = time.monotonic() + timeout
    buf = b""
    while b"\n" not in buf:
        remaining = end - time.monotonic()
        if remaining <= 0:
            return None
        ready, _, _ = select.select([stream.fileno()], [], [], remaining)
        if not ready:
            return None
        chunk = os.read(stream.fileno(), 4096)
        if not chunk:
            return None
        buf += chunk
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8", "replace"))


def _terminate(proc):
    try:
        if proc.stdin:
            proc.stdin.close()
    except OSError:
        pass
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=budget(10.0))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=budget(5.0))
    for stream in (proc.stdout, proc.stderr):
        try:
            if stream:
                stream.close()
        except OSError:
            pass


# ── sysmon_reader.py ─────────────────────────────────────────────────────────────────────────────────────────
class SysmonStreamTests(unittest.TestCase):
    @staticmethod
    def _read_stream_lines(proc, count, timeout=None):
        """Read JSON lines straight from the pipe (no TextIOWrapper buffering: it would hide ready lines)."""
        if timeout is None:
            timeout = budget(15.0)
        fd = proc.stdout.fileno()
        buf = b""
        lines = []
        end = time.monotonic() + timeout
        while len(lines) < count:
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                break
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf and len(lines) < count:
                line, buf = buf.split(b"\n", 1)
                lines.append(line.decode("utf-8", "replace"))
        return lines

    def test_stream_mode_writes_no_state_file_at_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = os.path.join(tmp, "rt")
            os.makedirs(runtime)
            env = dict(os.environ, XDG_RUNTIME_DIR=runtime, PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.Popen([sys.executable, "-B", "-I", str(SYSMON), "--stream", "0.15"],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                lines = self._read_stream_lines(proc, 6)
                if len(lines) != 6:
                    returncode = proc.poll()
                    self.fail(f"stream stopped early (rc={returncode}): "
                              f"{proc.stderr.read() if returncode is not None else 'still running'}")
                snapshots = [json.loads(line) for line in lines]
                for snap in snapshots:
                    for key in ("cpu", "ram", "disk"):
                        self.assertTrue(0 <= snap[key] <= 100, (key, snap))
            finally:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=budget(10.0))
                proc.stdout.close()
                proc.stderr.close()
            state = pathlib.Path(runtime) / "macshell"
            self.assertFalse(state.exists(), f"stream mode wrote {list(state.iterdir()) if state.exists() else ''}")

    def test_stream_keeps_its_in_memory_baseline(self):
        """Six samples in a row must all come from the resident process (no state file, no spawns)."""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp, PYTHONDONTWRITEBYTECODE="1")
            proc = subprocess.Popen([sys.executable, "-B", "-I", str(SYSMON), "--stream", "0.15"],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertEqual(len(self._read_stream_lines(proc, 4)), 4)
                self.assertIsNone(proc.poll(), "stream exited while the widget is alive")
                children = subprocess.run(["ps", "-o", "pid=", "--ppid", str(proc.pid)],
                                          capture_output=True, text=True).stdout.split()
                self.assertEqual(children, [], "stream forked a helper")
            finally:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=budget(10.0))
                proc.stdout.close()
                proc.stderr.close()

    def test_one_shot_still_publishes_the_state_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, XDG_RUNTIME_DIR=tmp, PYTHONDONTWRITEBYTECODE="1")
            out = subprocess.run([sys.executable, "-B", "-I", str(SYSMON)], env=env,
                                 capture_output=True, text=True, timeout=budget(30.0))
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("cpu", json.loads(out.stdout))
            state_file = pathlib.Path(tmp) / "macshell" / "sysmon.json"
            self.assertTrue(state_file.exists(), "one-shot mode must keep publishing the shared baseline")
            self.assertEqual(stat.S_IMODE(os.stat(state_file).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(state_file.parent).st_mode), 0o700)


class SysmonExceptionTests(unittest.TestCase):
    def test_no_bare_except_left(self):
        source = SYSMON.read_text(encoding="utf-8")
        offenders = [line for line in source.splitlines() if re.match(r"^\s*except\s*:\s*(#.*)?$", line)]
        self.assertEqual(offenders, [], "bare excepts swallow KeyboardInterrupt/SystemExit")

    def test_keyboard_interrupt_and_system_exit_propagate(self):
        for exc in (KeyboardInterrupt, SystemExit):
            with mock.patch("builtins.open", side_effect=exc):
                with self.assertRaises(exc):
                    sysmon.get_current_counters()

    def test_zero_total_disk_sizes_are_guarded(self):
        fake_stat = mock.Mock(f_blocks=0, f_frsize=4096, f_bfree=0, f_bavail=0)
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = pathlib.Path(tmp) / "macshell"
            with mock.patch.object(sysmon.os, "statvfs", return_value=fake_stat), \
                    mock.patch.object(sysmon, "STATE_DIR", state_dir), \
                    mock.patch.object(sysmon, "STATE_FILE", state_dir / "sysmon.json"):
                snap = sysmon.get_sysmon()
        for key in ("disk", "disk_used", "disk_free", "disk_total"):
            self.assertEqual(snap[key], 0, f"{key} must be 0 when statvfs reports no blocks")


# ── helium-audio-bridge.py ───────────────────────────────────────────────────────────────────────────────────
class FrameDecoderTests(unittest.TestCase):
    def test_buffer_is_a_bytearray_and_split_frames_decode(self):
        decoder = helium.FrameDecoder()
        self.assertIsInstance(decoder.buf, bytearray)
        frames = [helium.encode_frame({"type": "tabs", "tabs": [{"id": i, "title": "t" * 200}]})
                  for i in range(6)]
        out = []
        for frame in frames:
            for byte in frame:                      # one byte per feed: the buffer must not concat O(N^2)
                out.extend(decoder.feed(bytes([byte])))
        self.assertEqual([msg["tabs"][0]["id"] for msg in out], list(range(6)))
        self.assertEqual(len(decoder.buf), 0, "consumed bytes are still buffered")

    def test_oversized_frame_is_still_rejected(self):
        decoder = helium.FrameDecoder(limit=16)
        with self.assertRaises(ValueError):
            decoder.feed(b"\xff\x00\x00\x00")


class BrowserBackpressureTests(unittest.TestCase):
    def test_to_browser_never_blocks_on_a_full_browser_pipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.sock")
            fin_r, fin_w = os.pipe()
            fout_r, fout_w = os.pipe()
            self.addCleanup(os.close, fin_r)
            self.addCleanup(os.close, fin_w)
            self.addCleanup(os.close, fout_w)
            bridge = helium.Bridge(path, fin_r, fout_w)
            os.set_blocking(fout_w, False)
            try:
                filled = 0
                while True:
                    try:
                        filled += os.write(fout_w, b"x" * 65536)
                    except BlockingIOError:
                        break
                self.assertGreater(filled, 0, "browser pipe could not be filled")

                done = threading.Event()

                def send():
                    bridge.to_browser({"type": "set_volume", "tabId": 1, "volume": 42})
                    done.set()

                thread = threading.Thread(target=send, daemon=True)
                thread.start()
                self.assertTrue(done.wait(budget(3.0)), "to_browser blocked on a full browser pipe")
                self.assertTrue(bridge.browser_outbuf, "partial frame was dropped instead of buffered")

                os.set_blocking(fout_r, False)
                while True:                         # drain the backlog
                    try:
                        if not os.read(fout_r, 1 << 16):
                            break
                    except BlockingIOError:
                        break
                bridge._flush_browser()
                self.assertEqual(len(bridge.browser_outbuf), 0, "buffered frame was not flushed on EVENT_WRITE")
                payload = b""
                while True:
                    try:
                        chunk = os.read(fout_r, 1 << 16)
                    except BlockingIOError:
                        break
                    if not chunk:
                        break
                    payload += chunk
                self.assertTrue(payload.endswith(b'{"type":"set_volume","tabId":1,"volume":42}'), payload[-80:])
            finally:
                bridge.cleanup()
                os.close(fout_r)

    def test_listen_cleanup_cycles_do_not_leak_descriptors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.sock")
            fin_r, fin_w = os.pipe()
            fout_r, fout_w = os.pipe()
            os.set_blocking(fout_w, False)
            baseline = len(os.listdir("/proc/self/fd"))
            for _ in range(5):
                bridge = helium.Bridge(path, fin_r, fout_w)
                bridge.listen()
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
                bridge.to_browser({"type": "pong"})
                bridge.cleanup()
                self.assertFalse(os.path.exists(path), "cleanup left the socket behind")
            after = len(os.listdir("/proc/self/fd"))
            for fd in (fin_r, fin_w, fout_r, fout_w):
                os.close(fd)
            self.assertLessEqual(after, baseline, "each Bridge instance leaked an epoll/socket descriptor")

    def test_cleanup_closes_the_selector(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.sock")
            fin_r, fin_w = os.pipe()
            fout_r, fout_w = os.pipe()
            bridge = helium.Bridge(path, fin_r, fout_w)
            bridge.listen()
            bridge.cleanup()
            for fd in (fin_r, fin_w, fout_r, fout_w):
                os.close(fd)
            with self.assertRaises((KeyError, ValueError, OSError)):
                bridge.sel.register(fout_w, selectors.EVENT_READ, "x")


if __name__ == "__main__":
    unittest.main()
