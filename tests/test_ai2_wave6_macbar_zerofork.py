"""AI2-Wave 6 regression tests: spotlight-search.py persistent NDJSON client, live-transcribe.py push client,
and qmllint zero-new-warnings check on MacBar.qml + LiveTranscribePopover.qml.

Runs completely isolated (no live Wayland/Hyprland/qs session).
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from strict_timing import STRICT_TIMING, TIME_FACTOR

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEARCH_PY = ROOT / "MacShell" / "assets" / "spotlight-search.py"
TRANSCRIBE_PY = ROOT / "MacShell" / "assets" / "live-transcribe.py"
MACBAR_QML = ROOT / "MacShell" / "MacBar.qml"
TXPOP_QML = ROOT / "MacShell" / "LiveTranscribePopover.qml"


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")
    }
    env["QT_FORCE_STDERR_LOGGING"] = "1"
    if extra:
        env.update(extra)
    return env


class SpotlightSearchClientTests(unittest.TestCase):
    def test_client_search_preview_security_fifo_and_quit(self):
        with tempfile.TemporaryDirectory(prefix="msh-w6-ss-") as td:
            root = pathlib.Path(td)
            docs = root / "Documents"
            docs.mkdir()
            note = docs / "alpha-wave6.md"
            note.write_text("# Heading\nWave6TokenUnique body\n", encoding="utf-8")
            ssh = root / ".ssh"
            ssh.mkdir()
            secret = ssh / "id_rsa"
            secret.write_text("SECRET_KEY\n", encoding="utf-8")
            link = docs / "link-to-note.md"
            link.symlink_to(note)
            fifo = docs / "hang.txt"
            os.mkfifo(fifo)

            env = _clean_env({"MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE": "10"})
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(SEARCH_PY), "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env,
            ) as proc:
                try:
                    self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})

                    def call(obj: dict) -> dict:
                        proc.stdin.write(json.dumps(obj) + "\n")
                        proc.stdin.flush()
                        while True:
                            answer = json.loads(proc.stdout.readline())
                            # Until the index of a new root is built, a search answers early and incomplete, then again.
                            if not answer.get("partial"):
                                return answer

                    # Generation / sequential request IDs + same PID (0 forks!)
                    r1 = call({"id": 10, "op": "search", "query": "alpha-wave6", "root": td})
                    self.assertEqual(r1["id"], 10)
                    self.assertTrue(r1["ok"])
                    self.assertTrue(any(h["path"].endswith("alpha-wave6.md") for h in r1["result"]))

                    r2 = call({"id": 11, "op": "preview", "path": str(note)})
                    self.assertEqual(r2["id"], 11)
                    self.assertTrue(r2["ok"])
                    self.assertEqual(r2["result"]["kind"], "text")
                    self.assertIn("Wave6TokenUnique", r2["result"]["text"])

                    # Security invariants stay enforced in persistent client mode: .ssh forbidden, symlink forbidden
                    r_ssh = call({"id": 12, "op": "preview", "path": str(secret)})
                    self.assertEqual(r_ssh["id"], 12)
                    self.assertTrue(r_ssh["ok"])
                    self.assertEqual(r_ssh["result"], {"ok": False, "error": "forbidden"})

                    r_lnk = call({"id": 13, "op": "preview", "path": str(link)})
                    self.assertEqual(r_lnk["result"], {"ok": False, "error": "forbidden"})

                    # BUG-109 FIFO never hangs persistent client
                    t0 = time.monotonic()
                    r_fifo = call({"id": 14, "op": "preview", "path": str(fifo)})
                    self.assertLess(time.monotonic() - t0, 1.0 if STRICT_TIMING else 5.0)
                    self.assertTrue(r_fifo["ok"])
                    self.assertEqual(r_fifo["result"]["text"], "")

                    # Client stays alive after FIFO & forbidden requests and answers ping with same pid
                    r_ping = call({"id": 15, "op": "ping"})
                    self.assertEqual(r_ping["pid"], proc.pid)

                    # Clean quit op
                    r_quit = call({"id": 16, "op": "quit"})
                    self.assertEqual(r_quit["id"], 16)
                    self.assertTrue(r_quit["ok"])
                    self.assertEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(proc.stderr.read().strip(), "")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

    def test_warm_client_is_much_faster_than_cli_fork(self):
        with tempfile.TemporaryDirectory(prefix="msh-w6-bench-") as td:
            docs = pathlib.Path(td) / "Documents"
            docs.mkdir()
            for i in range(25):
                (docs / f"doc-{i:02d}.txt").write_text(f"sample line {i}\n", encoding="utf-8")
            target = docs / "doc-12.txt"

            env = _clean_env({"MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE": "10"})
            cli_prev_ms = []
            for _ in range(5):
                t0 = time.perf_counter()
                subprocess.run(
                    [sys.executable, "-S", "-I", "-B", str(SEARCH_PY), "preview", str(target)],
                    capture_output=True, text=True, check=True, env=env, timeout=10 * TIME_FACTOR,
                )
                cli_prev_ms.append((time.perf_counter() - t0) * 1000.0)

            warm_prev_ms = []
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(SEARCH_PY), "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, env=env,
            ) as proc:
                try:
                    self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                    # Warm up once
                    proc.stdin.write(json.dumps({"id": 0, "op": "preview", "path": str(target)}) + "\n")
                    proc.stdin.flush()
                    json.loads(proc.stdout.readline())
                    for i in range(1, 16):
                        t0 = time.perf_counter()
                        proc.stdin.write(json.dumps({"id": i, "op": "preview", "path": str(target)}) + "\n")
                        proc.stdin.flush()
                        resp = json.loads(proc.stdout.readline())
                        warm_prev_ms.append((time.perf_counter() - t0) * 1000.0)
                        self.assertTrue(resp["ok"])
                    proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=5), 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

            med_cli = statistics.median(cli_prev_ms)
            med_warm = statistics.median(warm_prev_ms)
            if STRICT_TIMING:
                self.assertLess(med_warm, med_cli / 5.0,
                                f"warm preview ({med_warm:.2f} ms) should be >=5x faster than CLI ({med_cli:.2f} ms)")
            if STRICT_TIMING:
                self.assertLess(med_warm, 5.0, f"warm preview median too slow: {med_warm:.2f} ms")


class LiveTranscribePushClientTests(unittest.TestCase):
    def test_push_events_live_partials_and_nonblocking_stop(self):
        """AI2-BUG-005: persistent live-transcribe.py client pushes live partials & handles stop without dropping."""
        with tempfile.TemporaryDirectory(prefix="msh-w6-tx-", dir="/tmp") as td:
            sock_path = os.path.join(td, "live-transcribe.sock")
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(sock_path)
            srv.listen(8)
            srv.settimeout(10.0)
            sub_ready = threading.Event()
            stop_seen = threading.Event()
            done_evt = threading.Event()
            cmds_seen: list[str] = []

            def handle_conn(conn: socket.socket) -> None:
                with conn:
                    buf = b""
                    while b"\n" not in buf:
                        part = conn.recv(4096)
                        if not part:
                            return
                        buf += part
                    req = json.loads(buf.split(b"\n", 1)[0].decode())
                    cmd = req.get("cmd", "")
                    cmds_seen.append(cmd)
                    if cmd == "subscribe":
                        conn.sendall((json.dumps({"type": "event", "ok": True, "state": "recording", "seconds": 1, "transcript": "Hello"}) + "\n").encode())
                        conn.sendall((json.dumps({"type": "event", "ok": True, "state": "recording", "seconds": 2, "transcript": "Hello live partial"}) + "\n").encode())
                        sub_ready.set()
                        stop_seen.wait(timeout=5.0)
                        conn.sendall((json.dumps({"type": "event", "ok": True, "state": "idle", "seconds": 2, "transcript": "Hello live partial final"}) + "\n").encode())
                        done_evt.wait(timeout=5.0)
                    elif cmd == "stop":
                        conn.sendall((json.dumps({"ok": True, "state": "transcribing", "seconds": 2}) + "\n").encode())
                        stop_seen.set()
                    elif cmd == "status":
                        conn.sendall((json.dumps({"ok": True, "state": "recording", "seconds": 1}) + "\n").encode())

            def accept_loop() -> None:
                try:
                    while not done_evt.is_set():
                        try:
                            c, _ = srv.accept()
                        except socket.timeout:
                            continue
                        threading.Thread(target=handle_conn, args=(c,), daemon=True).start()
                except OSError:
                    pass

            th = threading.Thread(target=accept_loop, daemon=True)
            th.start()
            try:
                env = _clean_env({"MACSHELL_TRANSCRIBE_SOCKET": sock_path, "MACSHELL_CLIENT_IDLE": "10"})
                with subprocess.Popen(
                    [sys.executable, "-S", "-I", "-B", str(TRANSCRIBE_PY), "client"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env,
                ) as proc:
                    try:
                        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                        proc.stdin.write(json.dumps({"id": 1, "cmd": "subscribe"}) + "\n")
                        proc.stdin.flush()
                        ev1 = json.loads(proc.stdout.readline())
                        ev2 = json.loads(proc.stdout.readline())
                        self.assertEqual(ev1["type"], "event")
                        self.assertEqual(ev1["transcript"], "Hello")
                        self.assertEqual(ev2["type"], "event")
                        self.assertEqual(ev2["transcript"], "Hello live partial")
                        self.assertTrue(sub_ready.wait(timeout=3.0))

                        # Send stop while subscribe stream is actively open — must NOT block or drop!
                        proc.stdin.write(json.dumps({"id": 2, "cmd": "stop"}) + "\n")
                        proc.stdin.flush()
                        got = [json.loads(proc.stdout.readline()), json.loads(proc.stdout.readline())]
                        by_type = {m["type"]: m for m in got}
                        self.assertIn("done", by_type)
                        self.assertEqual(by_type["done"]["id"], 2)
                        self.assertEqual(by_type["done"]["state"], "transcribing")
                        self.assertIn("event", by_type)
                        self.assertEqual(by_type["event"]["state"], "idle")
                        self.assertEqual(by_type["event"]["transcript"], "Hello live partial final")

                        done_evt.set()
                        proc.stdin.close()
                        self.assertEqual(proc.wait(timeout=5), 0)
                        self.assertEqual(proc.stderr.read().strip(), "")
                    finally:
                        done_evt.set()
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)
            finally:
                done_evt.set()
                srv.close()
                th.join(timeout=2.0)
            self.assertIn("subscribe", cmds_seen)
            self.assertIn("stop", cmds_seen)


class QmlLintZeroNewWarningsTest(unittest.TestCase):
    def test_qmllint_zero_new_warnings_in_wave6_files(self):
        qmllint = "/usr/lib/qt6/bin/qmllint"
        if not os.access(qmllint, os.X_OK):
            qmllint = shutil.which("qmllint") or ""
        if not qmllint:
            self.skipTest("qmllint missing")
        r = subprocess.run(
            [
                qmllint, "-I", "/usr/lib/qt6/qml",
                "--unqualified", "disable", "--missing-property", "warning",
                "--missing-type", "warning", "--import", "disable",
                "--unused-imports", "disable", "--attached-property-reuse", "disable",
                "--unresolved-type", "warning", "--block-scope-var-declaration", "disable",
                "--incompatible-type", "warning",
                "--", str(MACBAR_QML), str(TXPOP_QML),
            ],
            capture_output=True, text=True, env=_clean_env(), timeout=60 * TIME_FACTOR,
        )
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        self.assertNotIn("[id-shadows-member]", out)
        # LiveTranscribePopover.qml must have 0 warnings total
        self.assertNotIn("LiveTranscribePopover.qml", out, out)
        # MacBar.qml Wave-6 section (txClientProc / fileSearchProc / spPreviewProc) must have 0 warnings
        src = MACBAR_QML.read_text(encoding="utf-8")
        lines = src.splitlines()
        start_line = next(i + 1 for i, l in enumerate(lines) if "property bool txClientFallback:" in l)
        end_line = next(i + 1 for i, l in enumerate(lines) if "function ensureFxRates()" in l)
        for m in re.finditer(r"Warning: .*MacBar\.qml:(\d+):", out):
            ln = int(m.group(1))
            self.assertFalse(start_line <= ln <= end_line, f"New qmllint warning at MacBar.qml:{ln}:\n{out}")


class QmlLintSiblingCacheTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which("gcc"):
            raise unittest.SkipTest("gcc not installed")
        cls._td = tempfile.TemporaryDirectory(prefix="msh-w6-qml-cache-")
        cls.cache = pathlib.Path(cls._td.name) / "cache"
        env = cls._cache_env(cls.cache, None)
        r = subprocess.run(
            ["bash", str(ROOT / "scripts" / "build-deptrace.sh")],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30 * TIME_FACTOR,
        )
        if r.returncode != 0 or not r.stdout.strip() or not os.path.isfile(r.stdout.strip()):
            cls._td.cleanup()
            raise unittest.SkipTest(f"deptrace shim unavailable: {r.stdout} {r.stderr}")
        cls.so = r.stdout.strip()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._td.cleanup()

    @staticmethod
    def _cache_env(cache: pathlib.Path, so: str | None) -> dict[str, str]:
        env = _clean_env({"MACSHELL_CACHE_DIR": str(cache)})
        for k in (
            "MACSHELL_CHECK_NOCACHE", "LD_PRELOAD", "MACSHELL_DEPTRACE_DIR",
            "MACSHELL_DEPTRACE_MIRROR_DIR", "MACSHELL_DEPTRACE_MIRROR_NESTED",
        ):
            env.pop(k, None)
        if so:
            env["MACSHELL_DEPTRACE_LIB"] = so
        else:
            env.pop("MACSHELL_DEPTRACE_LIB", None)
        return env

    def _run_lint_job(self, repo: pathlib.Path, job_id: str) -> tuple[subprocess.CompletedProcess[str], bool]:
        hit = self.cache / f"{job_id}.hit"
        if hit.exists():
            hit.unlink()
        env = self._cache_env(self.cache, self.so)
        r = subprocess.run(
            [
                sys.executable, "-B", str(ROOT / "scripts" / "check-cache.py"), "run-py",
                "--repo", str(repo), "--job-id", job_id, "--cache-policy", "auto",
                "--hit-marker", str(hit),
                "--", "discover", "-s", "tests", "-p", "test_qml_consumer.py", "-v",
            ],
            cwd=str(repo), env=env, capture_output=True, text=True, timeout=60 * TIME_FACTOR,
        )
        return r, hit.exists()

    def test_sibling_qml_edit_invalidates_cache_and_is_detected(self) -> None:
        if not os.access("/usr/lib/qt6/bin/qmllint", os.X_OK) and not shutil.which("qmllint"):
            self.skipTest("qmllint missing")
        self.assertNotIn("CHECK_BG_QMLLINT_DIR", (ROOT / "scripts" / "check.sh").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="msh-w6-qml-repo-") as td:
            repo = pathlib.Path(td) / "repo"
            (repo / "MacShell").mkdir(parents=True)
            (repo / "tests").mkdir()
            (repo / "MacShell" / "qmldir").write_text(
                "module MacShell\nMenuBorder 1.0 MenuBorder.qml\n", encoding="utf-8"
            )
            sibling = repo / "MacShell" / "MenuBorder.qml"
            sibling.write_text(
                "import QtQuick\nItem {\n    property int cornerR: 0\n}\n", encoding="utf-8"
            )
            (repo / "MacShell" / "Consumer.qml").write_text(
                "import QtQuick\nItem {\n    MenuBorder { cornerR: 4 }\n}\n", encoding="utf-8"
            )
            (repo / "tests" / "test_qml_consumer.py").write_text(
                "import os, shutil, subprocess, unittest\n\n"
                "class ConsumerQmlLint(unittest.TestCase):\n"
                "    def test_lint_clean(self):\n"
                "        qmllint = '/usr/lib/qt6/bin/qmllint'\n"
                "        if not os.access(qmllint, os.X_OK):\n"
                "            qmllint = shutil.which('qmllint') or ''\n"
                "        if not qmllint:\n"
                "            self.skipTest('qmllint missing')\n"
                "        r = subprocess.run([qmllint, '-I', '/usr/lib/qt6/qml',\n"
                "            '--unqualified', 'disable', '--missing-property', 'warning',\n"
                "            '--missing-type', 'warning', '--import', 'disable',\n"
                "            '--unused-imports', 'disable', '--attached-property-reuse', 'disable',\n"
                "            '--unresolved-type', 'warning', '--block-scope-var-declaration', 'disable',\n"
                "            '--incompatible-type', 'warning', '--', 'MacShell/Consumer.qml'],\n"
                "            capture_output=True, text=True, timeout=60)\n"
                "        out = r.stdout + r.stderr\n"
                "        self.assertEqual(r.returncode, 0, out)\n"
                "        self.assertNotIn('Consumer.qml', out)\n",
                encoding="utf-8",
            )
            r1, hit1 = self._run_lint_job(repo, "py-test_qml_consumer.py")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertFalse(hit1)
            rdir = self.cache / "results-v1"
            entries = sorted(rdir.glob("*.json"))
            self.assertEqual(len(entries), 1, f"expected one cache entry, found {entries}")
            entry = json.loads(entries[0].read_text(encoding="utf-8"))
            deps = entry.get("repo_files", [])
            if isinstance(deps, dict):
                deps = list(deps)
            self.assertIn("MacShell/MenuBorder.qml", deps)
            self.assertIn("MacShell/Consumer.qml", deps)
            self.assertIn("MacShell/qmldir", deps)

            r2, hit2 = self._run_lint_job(repo, "py-test_qml_consumer.py")
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue(hit2, "unchanged qmllint job should hit the cache")

            sibling.write_text("import QtQuick\nItem {\n    property int cornerR: 0\n", encoding="utf-8")
            r3, hit3 = self._run_lint_job(repo, "py-test_qml_consumer.py")
            self.assertNotEqual(r3.returncode, 0, "broken sibling QML must not report a green cache hit")
            self.assertFalse(hit3)
            out3 = r3.stdout + r3.stderr
            self.assertIn("Consumer.qml", out3)
            self.assertIn("unresolved-type", out3)


if __name__ == "__main__":
    unittest.main()
