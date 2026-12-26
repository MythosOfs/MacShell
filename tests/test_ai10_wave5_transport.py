"""Transport regression tests: chunked stdin buffering, delta fast path and targeted proc ownership."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import select
import socket
import subprocess
import sys
import time
import unittest
import unittest.mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
sys.path.insert(0, str(ASSETS))
import ai_core


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ASSETS / filename)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


ndjson_client = _load("ndjson_client_ai10w5", "ndjson_client.py")


class _FakePoller:
    def __init__(self):
        self.ready = True

    def register(self, *_args):
        pass

    def unregister(self, *_args):
        pass

    def poll(self, _timeout):
        return [(0, select.POLLIN)] if self.ready else []


def _run_chunks(chunks, handle):
    box = [list(chunks), 0]

    def fake_read(_fd, _n):
        if box[1] < len(box[0]):
            chunk = box[0][box[1]]
            box[1] += 1
            return chunk
        return b""

    client = ndjson_client.NdjsonClient()
    with unittest.mock.patch.object(ndjson_client.os, "read", side_effect=fake_read), \
            unittest.mock.patch.object(select, "poll", lambda: _FakePoller()):
        rc = client.run(handle, idle=5.0, announce=False)
    return client, rc


class StdinChunkBufferTests(unittest.TestCase):
    def test_one_mib_line_across_256_chunks_is_parsed_and_linear(self):
        total = 1024 * 1024
        payload_len = total - len(b'{"x":"') - len(b'"}\n')
        line = b'{"x":"' + b"a" * payload_len + b'"}\n'
        chunks = [line[i:i + 4096] for i in range(0, len(line), 4096)]
        self.assertEqual(len(chunks), 256)
        seen = []

        def handle(req, _client):
            seen.append((len(req["x"]), req["x"] == "a" * payload_len))

        t0 = time.perf_counter()
        _, rc = _run_chunks(chunks, handle)
        elapsed = time.perf_counter() - t0

        t0 = time.perf_counter()
        pending = b""
        for chunk in chunks:
            combined = pending + chunk
            *lines, pending = combined.split(b"\n")
        naive = time.perf_counter() - t0

        print(f"stdin 1 MiB in 256 chunks: bytearray run {elapsed * 1000:.3f} ms, "
              f"naive concat/split {naive * 1000:.3f} ms, {naive / elapsed:.1f}x")
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [(payload_len, True)])
        if STRICT_TIMING:
            self.assertLess(elapsed, 0.5, f"1 MiB chunked stdin took {elapsed * 1000:.1f} ms")
        if STRICT_TIMING:
            self.assertLess(elapsed, naive, "bytearray buffering must beat quadratic concat/split")

    def test_lines_split_across_chunks_keep_order(self):
        chunks = [b'{"a":1}\n{"b":', b'2}\n{"c":3}\n{"d":4', b"}\n"]
        seen = []
        _, rc = _run_chunks(chunks, lambda req, _c: seen.append(req))
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [{"a": 1}, {"b": 2}, {"c": 3}, {"d": 4}])


class _ChunkSock:
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.closed = False

    def recv(self, _n):
        return self.chunks.pop(0) if self.chunks else b""

    def fileno(self):
        return -1 if self.closed else 7

    def close(self):
        self.closed = True


class DeltaFastPathTests(unittest.TestCase):
    def _pump(self, chunks, req_id=11):
        sock = _ChunkSock(chunks)
        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, req_id, "done", {"ok": False, "error": "eof"}, 5.0)
            for _ in chunks:
                if sock in client._streams:
                    client._pump(sock)
        return client, sock, out.getvalue()

    def test_canonical_ascii_deltas_never_call_json_loads(self):
        texts = ["hello", "braces { } inside", "spaces  and -_ 123", ""]
        lines = []
        for i in range(400):
            text = f"{i}:{texts[i % len(texts)]}"
            lines.append(json.dumps({"type": "delta", "delta": text}, separators=(",", ":")))
        chunk = ("\n".join(lines) + "\n").encode()
        real_json = json

        class _NoLoads:
            def loads(self, *_a, **_k):
                raise AssertionError("canonical ASCII delta took the json.loads fallback")

            def dumps(self, *a, **k):
                return real_json.dumps(*a, **k)

        sock = _ChunkSock([chunk])
        out = io.StringIO()
        with unittest.mock.patch.object(ndjson_client.sys, "stdout", out), \
                unittest.mock.patch.object(ndjson_client, "_json", lambda: _NoLoads()):
            client = ndjson_client.NdjsonClient()
            client.open(lambda: sock, 17, "done", {"ok": False, "error": "eof"}, 5.0)
            client._pump(sock)
        events = [json.loads(x) for x in out.getvalue().splitlines()]
        deltas = [e for e in events if e.get("type") == "delta"]
        self.assertEqual(len(deltas), 400)
        self.assertTrue(all(e["id"] == 17 for e in deltas))

    def test_extra_fields_and_escaped_or_unicode_deltas_round_trip(self):
        lines = [
            b'{"type":"delta","delta":"plain"}',
            b'{"type":"delta","delta":"extra","x":1}',
            b'{"type":"delta","delta":"quote \\" slash \\\\ newline \\n \\u00e4"}',
            '{"type":"delta","delta":"raw äöü"}'.encode("utf-8"),
            b'{"type":"delta","delta":"emoji \\ud83d\\ude00"}',
        ]
        chunk = b"\n".join(lines) + b"\n"
        _, _, out = self._pump([chunk], req_id="req-7")
        events = [json.loads(x) for x in out.splitlines()]
        deltas = [e for e in events if e.get("type") == "delta"]
        self.assertEqual([e["delta"] for e in deltas],
                         ["plain", "extra", 'quote " slash \\ newline \n ä', "raw äöü", "emoji 😀"])
        self.assertEqual(deltas[0]["id"], "req-7")
        self.assertEqual(deltas[1]["x"], 1)

    def test_broken_escapes_and_invalid_utf8_never_leak_bad_frames(self):
        bad_lines = [
            b'{"type":"delta","delta":"bad \\x41"}\n',
            b'{"type":"delta","delta":"bad \\u12"}\n',
            b'{"type":"delta","delta":"trunc \\' + b"\n",
            b'{"type":"delta","delta":"\xff\xfe"}\n',
            b'{"type":"delta","delta":"control \x01"}\n',
            b'{"type":"delta","delta":"trailing"}x\n',
        ]
        for bad in bad_lines:
            with self.subTest(bad=bad):
                _, sock, out = self._pump([bad], req_id=3)
                self.assertTrue(sock.closed)
                events = [json.loads(x) for x in out.splitlines()]
                self.assertEqual(events, [{"ok": False, "error": "eof", "type": "done", "id": 3}])

    def test_canonical_delta_split_across_chunks(self):
        line = b'{"type":"delta","delta":"split across chunks"}'
        chunks = [line[:10], line[10:25], line[25:] + b"\n"]
        _, _, out = self._pump(chunks, req_id=21)
        events = [json.loads(x) for x in out.splitlines()]
        self.assertEqual(events[0], {"type": "delta", "delta": "split across chunks", "id": 21})

    def test_ascii_delta_stream_performance(self):
        lines = [json.dumps({"type": "delta", "delta": f"token {i} plain ascii"},
                            separators=(",", ":")).encode() for i in range(4000)]
        self.assertTrue(all(ndjson_client._fast_delta_line(x, b"1") for x in lines))
        chunk = b"\n".join(lines) + b"\n"
        t0 = time.perf_counter()
        _, _, out = self._pump([chunk], req_id=1)
        fast = time.perf_counter() - t0
        t0 = time.perf_counter()
        for line in lines:
            obj = json.loads(line)
            obj["id"] = 1
            json.dumps(obj, separators=(",", ":")).encode()
        plain = time.perf_counter() - t0
        self.assertEqual(len(out.splitlines()), 4000)
        print(f"ndjson 4000 ASCII deltas: fast path {fast * 1000:.2f} ms, json round trip "
              f"{plain * 1000:.2f} ms, {plain / fast:.2f}x")
        if STRICT_TIMING:
            self.assertLess(fast, plain, "the byte-slice fast path must beat json.loads + json.dumps")


LISTENER_CODE = (
    "import socket,sys,time\n"
    "s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)\n"
    "s.bind(('127.0.0.1',int(sys.argv[1])))\n"
    "s.listen()\n"
    "time.sleep(60)\n"
)
IDLE_CODE = "import time\ntime.sleep(60)\n"


def _wait_listening(port, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if ai_core.listening_inodes(port, host="127.0.0.1"):
            return
        time.sleep(0.02)
    raise AssertionError("listener did not become visible before timeout")


class TargetedProcOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.procs = []
        ai_core._PROC_OWNED_CACHE.clear()
        ai_core._PROC_START_CACHE.clear()

    def tearDown(self):
        for proc in self.procs:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(5)
            except Exception:
                pass
        ai_core._PROC_OWNED_CACHE.clear()

    def _spawn(self, code, *args):
        proc = subprocess.Popen([sys.executable, "-I", "-B", "-c", code, *args],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        return proc

    def _listener(self, port):
        return self._spawn(LISTENER_CODE, str(port))

    def _count_proc_scans(self):
        real_listdir = os.listdir
        scans = []

        def counting(path):
            if path == "/proc":
                scans.append(path)
            return real_listdir(path)

        return scans, unittest.mock.patch.object(ai_core.os, "listdir", side_effect=counting)

    def test_own_process_skips_full_proc_scan(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        try:
            scans, patcher = self._count_proc_scans()
            with patcher:
                self.assertTrue(ai_core.port_owned_by_process_group(port, os.getpid(), host="127.0.0.1"))
            self.assertEqual(scans, [])
        finally:
            srv.close()

    def test_child_process_listener_skips_full_proc_scan(self):
        port = ai_core.free_port()
        self._listener(port)
        _wait_listening(port)
        scans, patcher = self._count_proc_scans()
        with patcher:
            self.assertTrue(ai_core.port_owned_by_process_group(port, os.getpid(), host="127.0.0.1"))
        self.assertEqual(scans, [])

    def test_sibling_pgid_holder_falls_back_to_full_proc_scan(self):
        port = ai_core.free_port()
        target = self._spawn(IDLE_CODE)
        sibling = self._listener(port)
        _wait_listening(port)
        self.assertEqual(os.getpgid(target.pid), os.getpgid(sibling.pid))
        scans, patcher = self._count_proc_scans()
        with patcher:
            self.assertTrue(ai_core.port_owned_by_process_group(port, target.pid, host="127.0.0.1"))
        self.assertTrue(scans, "a sibling PGID holder must trigger the full /proc fallback")


if __name__ == "__main__":
    unittest.main()
