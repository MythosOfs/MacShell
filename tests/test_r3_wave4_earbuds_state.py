"""R3-Wave 4 regression tests for MacShell/assets/mac-earbuds-ctl:
- R3-BUG-007: Daemon unix socket client timeout and FD cleanup on silent clients
- R3-BUG-008: Exclusive flock locking around load -> modify -> atomic save via save_state_merged
"""
import importlib.machinery
import importlib.util
import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "mac-earbuds-ctl"
sys.dont_write_bytecode = True


def load_earbuds():
    loader = importlib.machinery.SourceFileLoader("mac_earbuds_ctl_w4", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


earbuds = load_earbuds()


class _StopDaemon(BaseException):
    pass


class _FakeRfcommSocket:
    def __init__(self, read_fd):
        self._read_fd = read_fd
        self.sent = []
        self.closed = False

    def fileno(self):
        return self._read_fd

    def settimeout(self, _timeout):
        pass

    def setblocking(self, _flag):
        pass

    def connect(self, _addr):
        pass

    def sendall(self, data):
        self.sent.append(bytes(data))

    def recv(self, _bufsize):
        return b""

    def close(self):
        self.closed = True


class DaemonSocketTimeoutTests(unittest.TestCase):
    def test_silent_client_times_out_and_next_client_succeeds(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sock_path = os.path.join(tmp.name, "earbuds.sock")
        state_path = os.path.join(tmp.name, "earbuds-state.json")
        stop_event = threading.Event()
        ready_event = threading.Event()
        errors = []

        pipe_r, pipe_w = os.pipe()
        self.addCleanup(lambda: os.close(pipe_r))
        self.addCleanup(lambda: os.close(pipe_w))

        fake_rfcomm = _FakeRfcommSocket(pipe_r)
        real_socket = socket.socket
        real_select = select.select
        opened_unix = []
        fake_bt = [{
            "mac": "AA:BB:CC:DD:EE:FF",
            "name": "Galaxy Buds2 Pro",
            "connected": True,
            "paired": True,
            "battery": 85,
        }]

        def socket_factory(family=-1, type=-1, proto=-1, fileno=None):
            if family == getattr(socket, "AF_BLUETOOTH", 31):
                return fake_rfcomm
            sock = real_socket(family, type, proto, fileno)
            if family == socket.AF_UNIX:
                opened_unix.append(sock)
            return sock

        def controlled_select(rlist, wlist, xlist, timeout=None):
            ready_event.set()
            if stop_event.is_set():
                raise _StopDaemon()
            res = real_select(rlist, wlist, xlist, min(timeout or 0.1, 0.1))
            if stop_event.is_set():
                raise _StopDaemon()
            return res

        def run():
            try:
                earbuds.run_daemon()
            except _StopDaemon:
                pass
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(earbuds, "RUNTIME_DIR", tmp.name), \
                mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                mock.patch.object(earbuds, "STATE_PATH", state_path), \
                mock.patch.object(earbuds, "get_bt_audio_devices", return_value=fake_bt), \
                mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                mock.patch.object(earbuds.socket, "BTPROTO_RFCOMM", 3, create=True), \
                mock.patch.object(earbuds.socket, "socket", side_effect=socket_factory), \
                mock.patch.object(earbuds.select, "select", side_effect=controlled_select), \
                mock.patch.object(earbuds.signal, "signal"):
            t = threading.Thread(target=run, daemon=True)
            t.start()

            self.assertTrue(ready_event.wait(timeout=3.0), "daemon did not reach listen/select loop")

            # Wait until fake RFCOMM handshake was sent so daemon is in the request loop.
            deadline = time.monotonic() + 3.0
            while not fake_rfcomm.sent and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(fake_rfcomm.sent, "daemon did not complete fake RFCOMM handshake")
            fake_rfcomm.sent.clear()

            try:
                # 1. Silent client connects and sends zero bytes.
                silent = real_socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    silent.settimeout(3.0)
                    silent.connect(sock_path)
                    start = time.monotonic()
                    eof = silent.recv(16)
                    elapsed = time.monotonic() - start
                finally:
                    silent.close()

                self.assertEqual(eof, b"", "daemon should close silent client on timeout")
                self.assertGreaterEqual(elapsed, 0.8, "daemon closed silent client before timeout")
                self.assertLess(elapsed, 2.5, "daemon hung past client timeout")

                # 2. Next valid client is serviced immediately and receives OK.
                good = real_socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    good.settimeout(2.0)
                    good.connect(sock_path)
                    start = time.monotonic()
                    good.sendall(b'{"action":"noise","val":"anc"}\n')
                    ack = good.recv(32)
                    elapsed_good = time.monotonic() - start
                finally:
                    good.close()

                self.assertEqual(ack.strip(), b"OK")
                self.assertLess(elapsed_good, 1.0)
                self.assertEqual(len(fake_rfcomm.sent), 1)
                self.assertEqual(
                    fake_rfcomm.sent[0],
                    earbuds.build_samsung_spp_packet(0x78, bytes([0x01])),
                )
            finally:
                stop_event.set()
                t.join(timeout=3.0)
                for sock in opened_unix:
                    sock.close()

        self.assertFalse(t.is_alive(), "daemon thread did not exit cleanly")
        self.assertEqual(errors, [])

    def test_no_device_branch_sets_timeout_and_closes_socket(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sock_path = os.path.join(tmp.name, "earbuds.sock")
        state_path = os.path.join(tmp.name, "earbuds-state.json")
        stop_event = threading.Event()
        ready_event = threading.Event()
        errors = []
        real_socket = socket.socket
        real_select = select.select
        opened_unix = []

        def socket_factory(family=-1, type=-1, proto=-1, fileno=None):
            sock = real_socket(family, type, proto, fileno)
            if family == socket.AF_UNIX:
                opened_unix.append(sock)
            return sock

        def controlled_select(rlist, wlist, xlist, timeout=None):
            ready_event.set()
            if stop_event.is_set():
                raise _StopDaemon()
            res = real_select(rlist, wlist, xlist, min(timeout or 0.1, 0.1))
            if stop_event.is_set():
                raise _StopDaemon()
            return res

        def run():
            try:
                earbuds.run_daemon()
            except _StopDaemon:
                pass
            except BaseException as exc:
                errors.append(exc)

        with mock.patch.object(earbuds, "RUNTIME_DIR", tmp.name), \
                mock.patch.object(earbuds, "UNIX_SOCK_PATH", sock_path), \
                mock.patch.object(earbuds, "STATE_PATH", state_path), \
                mock.patch.object(earbuds, "get_bt_audio_devices", return_value=[]), \
                mock.patch.object(earbuds.socket, "AF_BLUETOOTH", 31, create=True), \
                mock.patch.object(earbuds.socket, "socket", side_effect=socket_factory), \
                mock.patch.object(earbuds.select, "select", side_effect=controlled_select), \
                mock.patch.object(earbuds.signal, "signal"):
            t = threading.Thread(target=run, daemon=True)
            t.start()
            self.assertTrue(ready_event.wait(timeout=3.0), "daemon did not reach listen/select loop")
            try:
                cli = real_socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    cli.settimeout(2.0)
                    cli.connect(sock_path)
                    resp = cli.recv(16)
                    eof = cli.recv(16)
                finally:
                    cli.close()
                self.assertEqual(resp, b"ERR\n")
                self.assertEqual(eof, b"")
            finally:
                stop_event.set()
                t.join(timeout=3.0)
                for sock in opened_unix:
                    sock.close()

        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])


class StateLockingTests(unittest.TestCase):
    def test_concurrent_threads_preserve_all_updates_over_25_rounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "earbuds-state.json")
            lock_path = os.path.join(tmp, "earbuds-state.lock")
            with mock.patch.object(earbuds, "STATE_PATH", state_path):
                for i in range(25):
                    earbuds.save_state(dict(earbuds.DEFAULT_STATE))
                    barrier = threading.Barrier(3)
                    eq_val = f"EQ-{i}"
                    mode_val = f"mode-{i}"

                    def writer(changes):
                        barrier.wait()
                        earbuds.save_state_merged(changes)

                    threads = [
                        threading.Thread(target=writer, args=({"spatial360": True},)),
                        threading.Thread(target=writer, args=({"eqPreset": eq_val},)),
                        threading.Thread(target=writer, args=({"noiseControl": mode_val},)),
                    ]
                    for th in threads:
                        th.start()
                    for th in threads:
                        th.join(timeout=5.0)
                        self.assertFalse(th.is_alive())

                    final = earbuds.load_state()
                    self.assertTrue(final["spatial360"], f"round {i}: lost spatial360")
                    self.assertEqual(final["eqPreset"], eq_val, f"round {i}: lost eqPreset")
                    self.assertEqual(final["noiseControl"], mode_val, f"round {i}: lost noiseControl")

            self.assertTrue(os.path.exists(lock_path), "earbuds-state.lock must live in state dir")

    def test_concurrent_cli_subprocesses_preserve_disjoint_keys_over_20_rounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = os.path.join(tmp, "cfg")
            rt_dir = os.path.join(tmp, "rt")
            empty_bin = os.path.join(tmp, "empty-bin")
            state_dir = os.path.join(cfg_dir, "macshell")
            os.makedirs(state_dir, exist_ok=True)
            os.makedirs(rt_dir, exist_ok=True)
            os.makedirs(empty_bin, exist_ok=True)
            state_path = os.path.join(state_dir, "earbuds-state.json")
            lock_path = os.path.join(state_dir, "earbuds-state.lock")

            env = {
                "PATH": empty_bin,
                "HOME": tmp,
                "XDG_CONFIG_HOME": cfg_dir,
                "XDG_RUNTIME_DIR": rt_dir,
                "PYTHONDONTWRITEBYTECODE": "1",
            }

            for i in range(20):
                with open(state_path, "w", encoding="utf-8") as f:
                    json.dump(dict(earbuds.DEFAULT_STATE), f)
                eq_val = f"Custom-{i}"
                p1 = subprocess.Popen(
                    [sys.executable, "-I", "-B", str(SCRIPT_PATH), "toggle-360", "on"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    text=True,
                )
                p2 = subprocess.Popen(
                    [sys.executable, "-I", "-B", str(SCRIPT_PATH), "set-eq", eq_val],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    text=True,
                )
                p3 = subprocess.Popen(
                    [sys.executable, "-I", "-B", str(SCRIPT_PATH), "set-mode", f"ambient-{i}"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    text=True,
                )
                for proc in (p1, p2, p3):
                    out, err = proc.communicate(timeout=10.0)
                    self.assertEqual(proc.returncode, 0, f"round {i} failed: {out} {err}")

                with open(state_path, "r", encoding="utf-8") as f:
                    final = json.load(f)
                self.assertTrue(final["spatial360"], f"round {i}: lost spatial360")
                self.assertEqual(final["eqPreset"], eq_val, f"round {i}: lost eqPreset")
                self.assertEqual(final["noiseControl"], f"ambient-{i}", f"round {i}: lost noiseControl")

            self.assertTrue(os.path.exists(lock_path), "earbuds-state.lock must exist in state dir")

    def test_state_lock_closes_fd_on_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "earbuds-state.json")
            with mock.patch.object(earbuds, "STATE_PATH", state_path):
                before = set(os.listdir("/proc/self/fd"))
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    with earbuds._state_lock():
                        raise RuntimeError("boom")
                after = set(os.listdir("/proc/self/fd"))
                self.assertEqual(before, after, "_state_lock leaked a file descriptor")

    def test_callable_merge_toggles_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_path = os.path.join(tmp, "earbuds-state.json")
            with mock.patch.object(earbuds, "STATE_PATH", state_path):
                earbuds.save_state(dict(earbuds.DEFAULT_STATE))
                st1 = earbuds.save_state_merged(lambda cur: {"touchLock": not cur.get("touchLock", False)})
                self.assertTrue(st1["touchLock"])
                st2 = earbuds.save_state_merged(lambda cur: {"touchLock": not cur.get("touchLock", False)})
                self.assertFalse(st2["touchLock"])

    def test_no_raw_save_state_outside_save_state_merged(self):
        src = SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertEqual(src.count("save_state("), 2, "only def save_state and save_state_merged should call save_state(")


if __name__ == "__main__":
    unittest.main()
