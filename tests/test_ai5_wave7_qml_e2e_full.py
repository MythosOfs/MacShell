"""Item 552 AI5-Wave 7 (AI5-E2E-001): Full 6-Flow 0-GPU Headless `qs -p` AI E2E Suite.

Runs 100% CPU-only & isolated (0 GPU, 0 gpu-job, 0 Wayland/Display/Hyprland compositor) using Qt6
offscreen software rendering against the REAL QML components in MacShell/ and REAL Python AI
daemons/clients:
  1. Semantic-Search Hybrid RRF: SpotlightContent.qml (~ query) -> semantic-search.py client
     -> Int8 + FTS5 over 100 docs (exact code ERR_EPIPE_4291 + cross-lingual synonym) -> Rank-1 + <50 ms warm.
  2. Screenshot-Search Client + Inotify-Delta: ScreenshotSearch.qml -> screenshot-search.py client
     + PNG drop in temp dir -> incremental daemon op="index" (no full scan) -> immediate hit.
  3. Live-Transcribe Hybrid-Partials (AI5-BUG-023): LiveTranscribePopover.qml offscreen with null refs
     + mock barRef driven by real live-transcribe.py client subscribe stream (Nano partials + Q4 final)
     -> 0 exceptions, 0 Text-binding updates while closed, Final text adopted when visible.
  4. WritingTools Cancel/Reset-Storm (AI5-BUG-022): WritingTools.qml -> writing-tools.py client
     -> closePanel() before delayed selection + 5x rapid applyMode + 2x mid-stream reset + untagged-ID drop
     -> busy===false, 0 leaked rewrites, clean final state.
  5. Notif-AI Deterministic 10-Burst (AI5-BUG-002 + AI5-PERF-006): NotifAi.qml -> notif-ai.py client
     -> NotifDaemon 10-notification burst x 3 runs -> 100% exact FIFO ordering & <=2 HTTP batches
     (MAX_TRIAGE_BATCH=8), plus O(1) Map pending & sendQueue cap (32).
  6. Spotlight Debounce-Cancellation (AI5-BUG-021): SpotlightContent.qml with delayed provider/semantic
     mocks for "ab" + immediate request("") -> rows.length===0 & semRows.length===0 even after delayed
     replies arrive, plus onPanelClosed() -> cancelAsk() purging buffered ask from pendingClientMsgs.
"""
from __future__ import annotations

import atexit
import hashlib
import http.server
import json
import math
import os
import pathlib
import re
import shutil
import signal
import socket
import socketserver
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
MACSHELL_DIR = ROOT / "MacShell"
ASSETS_DIR = MACSHELL_DIR / "assets"

TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d494844520000000200000002080600000072b60d24"
    "0000000e49444154789c636040060000140001c78f8d5a0000000049454e44ae426082"
)

EXACT_CODE = "ERR_EPIPE_4291"
EXACT_DOC_NAME = "err_epipe.md"
SYNONYM_DOC_NAME = "synonym_budget.md"
SYNONYM_QUERY = "annual tax refund receipt"

BURST10_EXPECTED_LEVELS = [
    "urgent", "normal", "low", "urgent", "low",
    "normal", "urgent", "normal", "low", "urgent",
]
WT_DOUBLE_RESET_FINAL = "Double reset clean result!"
TX_FINAL_TEXT = "Final Q4 refined transcript."

_CLEANUP_PROCS: list[subprocess.Popen] = []
_CLEANUP_SOCKS: list[tuple[pathlib.Path, dict]] = []
_CLEANUP_DIRS: list[pathlib.Path] = []


def _stop_unix_daemon(sock_path: pathlib.Path, payload: dict) -> None:
    if not sock_path.exists():
        return
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(1.5)
        s.connect(str(sock_path))
        s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        try:
            s.recv(4096)
        except OSError:
            pass
    except OSError:
        pass
    finally:
        try:
            s.close()
        except OSError:
            pass


def _kill_proc(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass


def _atexit_cleanup() -> None:
    for sock_path, payload in list(_CLEANUP_SOCKS):
        _stop_unix_daemon(sock_path, payload)
    _CLEANUP_SOCKS.clear()
    for p in list(_CLEANUP_PROCS):
        _kill_proc(p)
    _CLEANUP_PROCS.clear()
    for d in list(_CLEANUP_DIRS):
        shutil.rmtree(d, ignore_errors=True)
    _CLEANUP_DIRS.clear()


atexit.register(_atexit_cleanup)


def _deterministic_embed(text: str, dim: int = 64) -> list[float]:
    """64-dim unit vector: synonym doc & query share a strong semantic cluster; exact-code doc has
    only modest semantic similarity (behind a semantic distractor) so Hybrid RRF (Int8 + FTS5) decides Rank-1."""
    low = text.lower()
    vec = [0.0] * dim
    is_tax_synonym = (
        ("jahresabschluss" in low and "steuerbeleg" in low)
        or ("annual tax refund receipt" in low)
    )
    if is_tax_synonym:
        # Strong cluster on dimensions 0..3; zero overlap with filler or exact-code vectors.
        vec[0], vec[1], vec[2], vec[3] = 0.70, 0.50, 0.40, 0.31
    else:
        # Hash-derived quasi-orthogonal vector in dimensions 6..63.
        digest = hashlib.sha256(low.encode("utf-8", errors="replace")).digest()
        for i in range(6, dim):
            b = digest[(i * 7) % len(digest)]
            vec[i] = ((b / 127.5) - 1.0) * 0.25
        # Exact-code query & doc have modest shared signal on dim 4 (cosine ~0.45), while routine
        # note 000..003 have a slightly higher dim 4+5 signal so pure semantic alone would rank them
        # ahead of err_epipe.md, and FTS5 BM25 + RRF lifts err_epipe.md strictly to Rank-1!
        if EXACT_CODE.lower() in low:
            vec[4] = 0.55 if "pipe failure" in low else 0.90
            vec[5] = 0.10 if "pipe failure" in low else 0.35
        elif "routine note 0\n" in low or "routine note 1\n" in low:
            vec[4] = 0.75
            vec[5] = 0.30
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


class _MockAiHttpServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr):
        super().__init__(addr, _MockAiHttpHandler)
        self.lock = threading.Lock()
        self.embed_calls: int = 0
        self.embed_texts: int = 0
        self.notif_batches: list[list[str]] = []
        self.notif_batch_sizes: list[int] = []
        self._notif_cursor: int = 0

    def reset_notif_cursor(self) -> None:
        with self.lock:
            self._notif_cursor = 0


class _MockAiHttpHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == "/health":
            body = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            req = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            req = {}

        if self.path == "/v1/embeddings":
            texts = req.get("input")
            if isinstance(texts, str):
                texts = [texts]
            if not isinstance(texts, list):
                texts = []
            rows = [{"index": i, "embedding": _deterministic_embed(str(t))} for i, t in enumerate(texts)]
            with self.server.lock:
                self.server.embed_calls += 1
                self.server.embed_texts += len(texts)
            payload = json.dumps({"object": "list", "data": rows}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if self.path == "/notif-chat":
            user_prompt = ""
            for m in req.get("messages") or []:
                if isinstance(m, dict) and m.get("role") == "user":
                    user_prompt += "\n" + str(m.get("content") or "")
            # Extract exact item tokens (e.g. R0_N00 .. R2_N09) in the order NotifDaemon packed them!
            markers = re.findall(r"R\d+_N\d{2}", user_prompt)
            count = len(markers) if markers else 1
            with self.server.lock:
                self.server.notif_batches.append(markers)
                self.server.notif_batch_sizes.append(count)
                start_idx = self.server._notif_cursor
                self.server._notif_cursor = (start_idx + count) % len(BURST10_EXPECTED_LEVELS)
            # Return positional FIFO levels (NOT keyed by marker!) so any out-of-order batch fails QML checks.
            if count == 1:
                content = BURST10_EXPECTED_LEVELS[start_idx % len(BURST10_EXPECTED_LEVELS)]
            else:
                lines = []
                for i in range(count):
                    lvl = BURST10_EXPECTED_LEVELS[(start_idx + i) % len(BURST10_EXPECTED_LEVELS)]
                    lines.append(f"{i + 1}. {lvl}")
                content = "\n".join(lines)
            payload = json.dumps({
                "id": "mock-notif-burst",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


class _WritingToolsStormSocketServer:
    """Unix socket stub for Flow 4: delayed selection + double mid-stream reset + cancel tracking."""

    def __init__(self, sock_path: pathlib.Path) -> None:
        self.sock_path = sock_path
        self.stop_evt = threading.Event()
        self.lock = threading.Lock()
        self.ops: list[tuple[str, str]] = []
        self.rewrite_modes: list[str] = []
        self.selection_sent = threading.Event()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            self._srv.bind(str(sock_path))
        finally:
            os.umask(old)
        self._srv.listen(16)
        self._srv.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, name="wt-storm-sock", daemon=True)
        self._thread.start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(2.0)
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                part = conn.recv(4096)
                if not part:
                    break
                buf += part
            if not buf:
                return
            try:
                req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
            except ValueError:
                return
            op = str(req.get("op") or "")
            mode = str(req.get("mode") or "")
            with self.lock:
                self.ops.append((op, mode))
            if op in ("stop", "cancel"):
                conn.sendall(b'{"ok":true}\n')
                return
            if op == "selection":
                # Delay 45 ms so QML closePanel() finishes BEFORE selection arrives!
                time.sleep(0.045)
                try:
                    conn.sendall(
                        (json.dumps({
                            "ok": True,
                            "source": "selection",
                            "text": "Late selection text that must NOT trigger rewrite after close",
                        }) + "\n").encode("utf-8")
                    )
                except OSError:
                    pass
                self.selection_sent.set()
                return
            if op == "rewrite":
                with self.lock:
                    self.rewrite_modes.append(mode)

                def send(obj: dict) -> None:
                    conn.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

                try:
                    if mode != "summary":
                        # Earlier modes in the 5x applyMode storm stall slightly so the latest mode wins.
                        time.sleep(0.030)
                        send({"type": "delta", "delta": f"STALE_MODE_{mode} "})
                        send({"type": "done", "ok": True, "text": f"STALE_MODE_{mode}", "mode": mode})
                        return
                    # Active final mode ("summary"): emit 2x mid-stream resets before clean output!
                    send({"type": "delta", "delta": "BAD_TRY_1 "})
                    time.sleep(0.012)
                    send({"type": "reset"})
                    send({"type": "delta", "delta": "BAD_TRY_2 "})
                    time.sleep(0.012)
                    send({"type": "reset"})
                    time.sleep(0.010)
                    send({"type": "delta", "delta": "Double "})
                    send({"type": "delta", "delta": "reset "})
                    send({"type": "delta", "delta": "clean result!"})
                    send({"type": "done", "ok": True, "text": WT_DOUBLE_RESET_FINAL, "mode": mode})
                except OSError:
                    return

    def _serve(self) -> None:
        while not self.stop_evt.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def close(self) -> None:
        self.stop_evt.set()
        try:
            self._srv.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)
        try:
            self.sock_path.unlink()
        except FileNotFoundError:
            pass


class _LiveTranscribeMockSocketServer:
    """Unix socket stub for Flow 3: real live-transcribe.py client subscribe stream (Nano partials -> Q4 final)."""

    def __init__(self, sock_path: pathlib.Path) -> None:
        self.sock_path = sock_path
        self.stop_evt = threading.Event()
        self.release_final = threading.Event()
        self.cmds_seen: list[str] = []
        self.lock = threading.Lock()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            self._srv.bind(str(sock_path))
        finally:
            os.umask(old)
        self._srv.listen(16)
        self._srv.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, name="tx-mock-sock", daemon=True)
        self._thread.start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(2.0)
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                part = conn.recv(4096)
                if not part:
                    break
                buf += part
            if not buf:
                return
            try:
                req = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
            except ValueError:
                return
            cmd = str(req.get("cmd") or req.get("op") or "")
            with self.lock:
                self.cmds_seen.append(cmd)
            if cmd == "subscribe":
                try:
                    # Emit 3 Nano partials while LiveTranscribePopover is CLOSED!
                    for idx, partial in enumerate((
                        "nano partial one",
                        "nano partial one two",
                        "nano partial one two three",
                    ), start=1):
                        ev = {
                            "type": "event", "ok": True, "state": "recording",
                            "seconds": idx, "transcript": partial,
                            "sttProfile": "hybrid", "hybrid": True, "nano": True,
                        }
                        conn.sendall((json.dumps(ev, separators=(",", ":")) + "\n").encode("utf-8"))
                        time.sleep(0.010)
                    # Wait until QML opens the popover and triggers `stop` -> then emit Q4 final!
                    self.release_final.wait(timeout=6.0)
                    if not self.stop_evt.is_set():
                        final_ev = {
                            "type": "event", "ok": True, "state": "idle",
                            "seconds": 4, "transcript": TX_FINAL_TEXT,
                            "sttProfile": "hybrid", "hybrid": True, "nano": False,
                        }
                        conn.sendall((json.dumps(final_ev, separators=(",", ":")) + "\n").encode("utf-8"))
                    self.stop_evt.wait(timeout=3.0)
                except OSError:
                    return
            elif cmd == "stop":
                self.release_final.set()
                try:
                    conn.sendall((json.dumps({"ok": True, "state": "transcribing", "seconds": 4}) + "\n").encode("utf-8"))
                except OSError:
                    pass
            else:
                try:
                    conn.sendall(b'{"ok":true,"state":"idle"}\n')
                except OSError:
                    pass

    def _serve(self) -> None:
        while not self.stop_evt.is_set():
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def close(self) -> None:
        self.stop_evt.set()
        self.release_final.set()
        try:
            self._srv.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)
        try:
            self.sock_path.unlink()
        except FileNotFoundError:
            pass


def _write_fake_llama_server(path: pathlib.Path, upstream_port: int, pid_file: pathlib.Path) -> None:
    script = f"""#!{sys.executable} -I
import http.server, json, os, signal, socketserver, sys, urllib.request

with open({str(pid_file)!r}, "w", encoding="utf-8") as _pf:
    _pf.write(str(os.getpid()))

port = 0
keyfile = ""
argv = sys.argv[1:]
for i, a in enumerate(argv):
    if a == "--port" and i + 1 < len(argv):
        port = int(argv[i + 1])
    elif a == "--api-key-file" and i + 1 < len(argv):
        keyfile = argv[i + 1]

expected_key = ""
if keyfile and os.path.isfile(keyfile):
    expected_key = open(keyfile, encoding="utf-8").read().strip()

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return
    def _auth_ok(self):
        if not expected_key:
            return True
        return self.headers.get("Authorization") == "Bearer " + expected_key
    def do_GET(self):
        if self.path == "/health":
            body = b'{{"status":"ok"}}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()
    def do_POST(self):
        if not self._auth_ok():
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        n = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(n) if n > 0 else b"{{}}"
        req = urllib.request.Request(
            "http://127.0.0.1:{upstream_port}/notif-chat",
            data=raw,
            headers={{"Content-Type": "application/json"}},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            out = resp.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

srv = Server(("127.0.0.1", port), Handler)
signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
signal.signal(signal.SIGINT, lambda *_: os._exit(0))
srv.serve_forever()
"""
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)


def _daemon_call(sock_path: pathlib.Path, payload: dict, timeout: float = 5.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(timeout)
        s.connect(str(sock_path))
        s.sendall((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf and len(buf) < 4 * 1024 * 1024:
            part = s.recv(65536)
            if not part:
                break
            buf += part
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="replace"))
    finally:
        try:
            s.close()
        except OSError:
            pass


def _wait_for_socket(sock_path: pathlib.Path, proc: subprocess.Popen, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"daemon exited prematurely with rc={proc.returncode}")
        if sock_path.exists():
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.settimeout(0.2)
                s.connect(str(sock_path))
                s.close()
                return
            except OSError:
                s.close()
        time.sleep(0.01)
    raise TimeoutError(f"daemon socket did not appear: {sock_path}")


def _clean_offscreen_env(base: dict[str, str]) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")
    }
    env.update({
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "QT_FORCE_STDERR_LOGGING": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    env.update(base)
    return env


def _build_main_5flow_qml(shots_dir: str, shot_sock: str, drop_helper: str) -> str:
    return f"""
import QtQuick
import QtQuick.Window
import Quickshell
import Quickshell.Io

ShellRoot {{
    id: harness

    property var metrics: ({{
        semantic: {{}},
        screenshot: {{}},
        transcribe: {{}},
        writingTools: {{}},
        notifAi: {{}},
        errors: []
    }})

    // Flow 1: Real SpotlightContent.qml -> semantic-search.py client (Int8 + FTS5 Hybrid RRF)
    SpotlightContent {{
        id: sc
        aiEnabled: false
    }}

    // Flow 2: Real ScreenshotSearch.qml -> screenshot-search.py client + daemon inotify delta
    ScreenshotSearch {{
        id: ss
        paused: true
        folder: {json.dumps(shots_dir)}
        enabled: false
    }}

    // Flow 3a & 3b: Offscreen software Window so QtQuick Item.visible reflects real opacity/latchOn state!
    Window {{
        id: txHostWin
        width: 1280
        height: 720
        visible: true
        color: "transparent"

        // Flow 3a: Real LiveTranscribePopover.qml with NULL refs (AI5-BUG-023 null-guard check!)
        LiveTranscribePopover {{
            id: txPopNull
            barRef: null
            uiRef: null
            palRef: null
        }}

        // Flow 3b: Real LiveTranscribePopover.qml with mock barRef/uiRef/palRef + real live-transcribe.py client
        LiveTranscribePopover {{
            id: txPop
            barRef: mockBar
            uiRef: mockUi
            palRef: mockPal
        }}
    }}

    QtObject {{
        id: mockBar
        property string txState: "idle"
        property string txTranscript: ""
        property string txSummary: ""
        property string txError: ""
        property string txFile: ""
        property string txSource: "mic"
        property string txMode: "note"
        property string txLanguage: "auto"
        property int txSecs: 0
        property bool txAvailable: true
        property bool txSummaryAvailable: true
        property bool txPopOpen: false
        property real barPopupScale: 1.0
        property real barH: 28
        property bool effDark: true
        property bool reduceMotion: true
        property bool reduceTransparency: false
        property bool gaming: false
        property bool liquidActive: false
        property url glassShaderUrl: ""
        property real glassOpacity: 0.3
        property real glassLiquid: 0
        property real glassRim: 0
        property real glassGrain: 0
        property bool glassDebug: false
        property string glassState: "ok"
        property color menuBorderColor: "#8A9AB5"
        function fontForWeight(w, fam) {{ return fam || "Open Runde"; }}
        function txStart() {{}}
        function txStop() {{}}
        function txSummarize() {{}}
        function txCopy() {{}}
    }}
    QtObject {{
        id: mockUi
        property string pop: ""
        property real menuX: 400
        property real width: 1280
        property var glassSrc: null
    }}
    QtObject {{
        id: mockPal
        property color fg: "#FFFFFF"
        property color fg2: Qt.rgba(1, 1, 1, 0.65)
        property color fg3: Qt.rgba(1, 1, 1, 0.40)
        property color tile: Qt.rgba(1, 1, 1, 0.08)
        property color tileBorder: Qt.rgba(1, 1, 1, 0.14)
        property color accent: "#0A84FF"
        property color btnHover: Qt.rgba(1, 1, 1, 0.16)
        property string fam: "Open Runde"
    }}

    // Flow 4: Real WritingTools.qml -> writing-tools.py client (Cancel/Reset Storm, AI5-BUG-022)
    WritingTools {{
        id: wt
    }}

    // Flow 5: Real NotifAi.qml -> notif-ai.py client -> NotifDaemon 10-burst x 3 (AI5-BUG-002)
    NotifAi {{
        id: nai
    }}

    // ── Flow 1 (Semantic RRF) state ──
    property int f1Stage: 0      // 0=exact, 1=synonym, 2=warm_loop, 3=done
    property int f1WarmIdx: 0
    property var f1WarmQueries: [
        {json.dumps(EXACT_CODE)},
        {json.dumps(SYNONYM_QUERY)},
        {json.dumps(EXACT_CODE)},
        {json.dumps(SYNONYM_QUERY)},
        {json.dumps(EXACT_CODE)},
        {json.dumps(SYNONYM_QUERY)}
    ]
    property string f1ExpectedQ: ""
    property double f1T0: 0
    property var f1WarmMs: []
    property bool f1OrderOk: true
    property string f1ExactRank1: ""
    property string f1SynonymRank1: ""

    // ── Flow 2 (Screenshot Inotify-Delta) state ──
    property int f2Stage: 0      // 0=idle, 1=check_initial, 2=check_absent, 3=dropping, 4=check_delta, 5=done
    property int f2InitialHits: 0
    property int f2BeforeDropHits: -1
    property int f2AfterDropHits: 0
    property string f2DeltaFile: ""
    property double f2DeltaIndexMs: -1
    property double f2NoopIndexMs: -1

    // ── Flow 3 (LiveTranscribePopover Hybrid Partials) state ──
    property bool f3Active: false
    property int f3PartialsSeen: 0
    property int f3ClosedTextUpdates: 0
    property string f3ClosedTextSample: ""
    property int f3OpenTextUpdates: 0
    property string f3FinalText: ""
    property var f3TxTextItem: null

    function findTranscriptText(node) {{
        if (!node) return null;
        var kids = node.children || [];
        for (var i = 0; i < kids.length; i++) {{
            var c = kids[i];
            if (c && typeof c.contentItem === "object" && c.contentItem) {{
                var inner = c.contentItem.children || [];
                for (var j = 0; j < inner.length; j++) {{
                    var t = inner[j];
                    if (t && typeof t.text === "string" && typeof t.wrapMode === "number") return t;
                }}
            }}
            var found = findTranscriptText(c);
            if (found) return found;
        }}
        return null;
    }}

    Process {{
        id: txClientProc
        running: false
        command: ["python3", "-S", "-B", "-I", decodeURIComponent(String(Qt.resolvedUrl("assets/live-transcribe.py")).replace(/^file:\\/\\//, "")), "client"]
        stdinEnabled: true
        stdout: SplitParser {{
            onRead: line => {{
                var s = String(line || "").trim();
                if (!s) return;
                var msg = null;
                try {{ msg = JSON.parse(s); }} catch (e) {{ return; }}
                if (!msg || typeof msg !== "object") return;
                if (msg.type === "ready") {{
                    txClientProc.write(JSON.stringify({{ id: 1, cmd: "subscribe" }}) + "\\n");
                    return;
                }}
                if (msg.type === "event") {{
                    mockBar.txState = String(msg.state || "idle");
                    mockBar.txSecs = Number(msg.seconds || 0);
                    mockBar.txTranscript = String(msg.transcript || "");
                    if (msg.state === "recording") {{
                        harness.f3PartialsSeen++;
                        if (harness.f3PartialsSeen === 3) {{
                            // Record closed text state after all 3 Nano partials, then open popover and stop!
                            harness.f3ClosedTextSample = harness.f3TxTextItem ? harness.f3TxTextItem.text : "<missing>";
                            mockUi.pop = "transcribe";
                            txOpenReleaseTimer.start();
                        }}
                    }} else if (msg.state === "idle" && harness.f3Active && mockUi.pop === "transcribe") {{
                        Qt.callLater(function() {{
                            harness.f3Active = false;
                            harness.f3FinalText = harness.f3TxTextItem ? harness.f3TxTextItem.text : "";
                            harness.metrics.transcribe = {{
                                partialsSeen: harness.f3PartialsSeen,
                                closedTextUpdates: harness.f3ClosedTextUpdates,
                                closedTextSample: harness.f3ClosedTextSample,
                                openTextUpdates: harness.f3OpenTextUpdates,
                                visibleWhenOpen: txPop.visible,
                                statusWhenDone: txPop.statusText,
                                finalText: harness.f3FinalText,
                                nullPopSafe: txPopNull.visible === false && txPopNull.statusText === ""
                            }};
                            txClientProc.running = false;
                            harness.startFlow4();
                        }});
                    }}
                }}
            }}
        }}
    }}

    Timer {{
        id: txOpenReleaseTimer
        interval: 25
        repeat: false
        onTriggered: {{
            // Ensure popover is visibly open (opacity animation > 0) before releasing Q4 final event.
            txClientProc.write(JSON.stringify({{ id: 2, cmd: "stop" }}) + "\\n");
        }}
    }}

    Connections {{
        target: harness.f3TxTextItem
        function onTextChanged() {{
            if (!harness.f3Active) return;
            if (!txPop.visible) harness.f3ClosedTextUpdates++;
            else harness.f3OpenTextUpdates++;
        }}
    }}

    // ── Flow 4 (WritingTools Cancel/Reset Storm) state ──
    property int f4Stage: 0      // 0=idle, 1=wait_ready_inflight_sel, 2=wait_late_selection, 3=apply_storm, 4=done
    property int f4ResetClears: 0
    property bool f4SawBad1: false
    property bool f4SawBad2: false
    property bool f4PreReadyPurgeClean: false
    property bool f4PreSelectionClean: false

    Timer {{
        id: f4CloseInFlightTimer
        interval: 15
        repeat: false
        onTriggered: {{
            // Close panel while `selection` is genuinely IN-FLIGHT on the socket (45 ms delay on stub)!
            wt.closePanel();
            f4LateSelectionWait.start();
        }}
    }}

    Timer {{
        id: f4LateSelectionWait
        interval: 90
        repeat: false
        onTriggered: {{
            harness.f4PreSelectionClean = (!wt.open && !wt.busy && wt.sourceText === "" && wt.activeId === 0 && wt.selectionId === 0 && wt.resultText === "");
            // Part C: 5x rapid applyMode storm + 2x mid-stream resets on final mode ("summary")
            harness.f4Stage = 3;
            harness.f4ResetClears = 0;
            wt.open = true;
            wt.sourceText = "Draft paragraph for cancel and double reset storm.";
            wt.applyMode("concise");
            wt.applyMode("professional");
            wt.applyMode("casual");
            wt.applyMode("proofread");
            wt.applyMode("summary");
        }}
    }}

    // ── Flow 5 (NotifAi 10-Burst x 3) state ──
    property bool f5Active: false
    property int f5Run: 0
    property var f5RunResults: []
    property var f5CurrentSlots: []
    property int f5DoneInRun: 0
    property bool f5PendingIsMap: false
    property int f5MaxSendQueue: 0
    property bool f5CapDropOk: false

    // ── Flow 2 helper Process (drops PNG + calls daemon op="index" + measures no-op/delta) ──
    Process {{
        id: dropProc
        running: false
        command: ["python3", "-S", "-B", "-I", {json.dumps(drop_helper)}, {json.dumps(shots_dir)}, {json.dumps(shot_sock)}]
        stdout: StdioCollector {{
            onStreamFinished: {{
                var info = null;
                try {{ info = JSON.parse(text.trim()); }} catch (e) {{ info = null; }}
                if (!info || info.ok !== true) {{
                    harness.fail("Flow 2 drop/index helper failed: " + text);
                    return;
                }}
                harness.f2NoopIndexMs = Number(info.noopMs || -1);
                harness.f2DeltaIndexMs = Number(info.deltaMs || -1);
                harness.f2Stage = 4;
                ss.request = "";
                ss.request = "img:delta_zephyr_7742";
            }}
        }}
    }}

    function fail(msg) {{
        metrics.errors.push(String(msg));
        finish();
    }}

    function finish() {{
        safetyTimer.stop();
        try {{ sc.onPanelClosed(); }} catch (e) {{}}
        try {{ ss.enabled = false; }} catch (e) {{}}
        try {{ txClientProc.running = false; }} catch (e) {{}}
        try {{ wt.closePanel(); }} catch (e) {{}}
        try {{ nai.stopClient(); }} catch (e) {{}}
        console.log("AI5_E2E_METRICS:" + JSON.stringify(metrics));
        quitTimer.start();
    }}

    Timer {{ id: quitTimer; interval: 20; repeat: false; onTriggered: Qt.quit() }}
    Timer {{
        id: safetyTimer
        interval: 14000
        running: true
        repeat: false
        onTriggered: harness.fail("timeout (f1=" + f1Stage + ", f2=" + f2Stage + ", f3=" + f3Active + ", f4=" + f4Stage + ", f5=" + f5Active + "/" + f5Run + ")")
    }}

    // ── Flow 1 runners ──
    function startFlow1() {{
        f1Stage = 0;
        var raw = "~ " + {json.dumps(EXACT_CODE)};
        if (!sc.semanticWanted(raw)) {{ fail("semanticWanted false for " + raw); return; }}
        f1ExpectedQ = sc.semanticQueryOf(raw);
        sc.requestSemantic(f1ExpectedQ, false);
    }}

    function startNextF1Warm() {{
        if (f1WarmIdx >= f1WarmQueries.length) {{
            f1Stage = 3;
            metrics.semantic = {{
                exactRank1: f1ExactRank1,
                synonymRank1: f1SynonymRank1,
                warmMs: f1WarmMs,
                orderOk: f1OrderOk,
                semUseClient: sc.semUseClient
            }};
            startFlow2();
            return;
        }}
        var q = f1WarmQueries[f1WarmIdx];
        f1ExpectedQ = q;
        sc.semQuery = q;
        f1T0 = Date.now();
        sc.sendSemanticQuery(q);
    }}

    // ── Flow 2 runner ──
    function startFlow2() {{
        f2Stage = 1;
        ss.enabled = true;
        ss.request = "img:initial_shot_101";
    }}

    // ── Flow 3 runner ──
    function startFlow3() {{
        f3TxTextItem = findTranscriptText(txPop);
        if (!f3TxTextItem) {{ fail("could not locate txText inside LiveTranscribePopover"); return; }}
        f3Active = true;
        f3PartialsSeen = 0;
        f3ClosedTextUpdates = 0;
        f3OpenTextUpdates = 0;
        mockUi.pop = "";
        txClientProc.running = true;
    }}

    // ── Flow 4 runner ──
    function startFlow4() {{
        // Part A: pre-ready openPanel() + immediate closePanel() purges pendingMsgs
        wt.openPanel();
        wt.closePanel();
        var selLeft = 0;
        for (var i = 0; i < wt.pendingMsgs.length; i++) {{
            if (wt.pendingMsgs[i] && wt.pendingMsgs[i].op === "selection") selLeft++;
        }}
        f4PreReadyPurgeClean = (selLeft === 0 && wt.selectionId === 0 && !wt.open);

        // Part B: reopen -> wait for clientReady so selection is genuinely IN-FLIGHT -> closePanel() before 45 ms reply!
        f4Stage = 1;
        wt.openPanel();
        if (wt.clientReady) {{
            f4Stage = 2;
            f4CloseInFlightTimer.start();
        }}
    }}

    // ── Flow 5 runner ──
    function startFlow5() {{
        f5PendingIsMap = (nai.pending instanceof Map);
        f5MaxSendQueue = nai.maxSendQueue;
        // Verify sendQueue cap (32) cleanly drops oldest with queue_full before starting live client
        var capDropped = 0;
        nai.aiEnabled = true;
        nai.stopping = true; // hold in sendQueue without spawning yet
        for (var c = 0; c < 36; c++) {{
            nai.triage({{ app: "CapTest", summary: "CAP_" + c, body: "cap body" }}, function(res) {{
                if (res && res.ok === false && res.error === "queue_full") capDropped++;
            }});
        }}
        var capLen = nai.sendQueue.length;
        nai.stopClient();
        nai.stopping = false;
        f5CapDropOk = (capLen === 32 && capDropped === 4);

        f5Active = true;
        f5Run = 0;
        f5RunResults = [];
        nai.aiEnabled = true;
        runNotifBurst();
    }}

    function runNotifBurst() {{
        f5CurrentSlots = [];
        for (var z = 0; z < 10; z++) f5CurrentSlots.push(null);
        f5DoneInRun = 0;
        var runIdx = f5Run;
        for (var i = 0; i < 10; i++) {{
            (function(idx) {{
                var tag = "R" + runIdx + "_N" + (idx < 10 ? "0" : "") + idx;
                nai.triage({{ app: "App" + idx, summary: tag + " event", body: "Burst item body" }}, function(res) {{
                    if (!harness.f5Active) return;
                    harness.f5CurrentSlots[idx] = res;
                    harness.f5DoneInRun++;
                    if (harness.f5DoneInRun === 10) {{
                        var lvls = [];
                        var allOk = true;
                        for (var k = 0; k < 10; k++) {{
                            var r = harness.f5CurrentSlots[k];
                            if (!r || r.ok !== true) allOk = false;
                            lvls.push(r ? String(r.level || "") : "");
                        }}
                        harness.f5RunResults.push({{ allOk: allOk, levels: lvls }});
                        harness.f5Run++;
                        if (harness.f5Run < 3) {{
                            harness.runNotifBurst();
                        }} else {{
                            harness.f5Active = false;
                            harness.metrics.notifAi = {{
                                runs: harness.f5RunResults,
                                pendingIsMap: harness.f5PendingIsMap,
                                maxSendQueue: harness.f5MaxSendQueue,
                                capDropOk: harness.f5CapDropOk
                            }};
                            harness.finish();
                        }}
                    }}
                }});
            }})(i);
        }}
    }}

    // ── Signal wiring ──
    Connections {{
        target: sc
        function onSemRowsChanged() {{
            if (harness.f1Stage >= 3) return;
            if (sc.semResultsFor !== harness.f1ExpectedQ) harness.f1OrderOk = false;
            if (harness.f1Stage === 0) {{
                if (sc.semResultsFor === harness.f1ExpectedQ && sc.semRows.length > 0) {{
                    harness.f1ExactRank1 = sc.semRows[0].title;
                    harness.f1Stage = 1;
                    var raw2 = "~ " + {json.dumps(SYNONYM_QUERY)};
                    harness.f1ExpectedQ = sc.semanticQueryOf(raw2);
                    sc.requestSemantic(harness.f1ExpectedQ, false);
                }}
                return;
            }}
            if (harness.f1Stage === 1) {{
                if (sc.semResultsFor === harness.f1ExpectedQ && sc.semRows.length > 0) {{
                    harness.f1SynonymRank1 = sc.semRows[0].title;
                    harness.f1Stage = 2;
                    harness.f1WarmIdx = 0;
                    harness.f1WarmMs = [];
                    harness.startNextF1Warm();
                }}
                return;
            }}
            if (harness.f1Stage === 2) {{
                harness.f1WarmMs.push(Date.now() - harness.f1T0);
                harness.f1WarmIdx++;
                harness.startNextF1Warm();
            }}
        }}
    }}

    Connections {{
        target: ss
        function onPendingChanged() {{
            if (ss.pending) return;
            Qt.callLater(function() {{
                if (ss.pending) return;
                if (harness.f2Stage === 1 && ss.request === "img:initial_shot_101") {{
                    harness.f2InitialHits = ss.hits.length;
                    harness.f2Stage = 2;
                    ss.request = "img:delta_zephyr_7742";
                    return;
                }}
                if (harness.f2Stage === 2 && ss.request === "img:delta_zephyr_7742") {{
                    harness.f2BeforeDropHits = ss.hits.length;
                    harness.f2Stage = 3;
                    dropProc.running = true;
                    return;
                }}
                if (harness.f2Stage === 4 && ss.request === "img:delta_zephyr_7742") {{
                    harness.f2AfterDropHits = ss.hits.length;
                    harness.f2DeltaFile = ss.hits.length > 0 ? String(ss.hits[0].path || ss.hits[0].file || ss.hits[0].title || "") : "";
                    harness.f2Stage = 5;
                    harness.metrics.screenshot = {{
                        initialHits: harness.f2InitialHits,
                        beforeDropHits: harness.f2BeforeDropHits,
                        afterDropHits: harness.f2AfterDropHits,
                        deltaFile: harness.f2DeltaFile,
                        noopIndexMs: harness.f2NoopIndexMs,
                        deltaIndexMs: harness.f2DeltaIndexMs
                    }};
                    ss.enabled = false;
                    harness.startFlow3();
                }}
            }});
        }}
    }}

    Connections {{
        target: wt
        function onClientReadyChanged() {{
            if (harness.f4Stage === 1 && wt.clientReady) {{
                harness.f4Stage = 2;
                f4CloseInFlightTimer.start();
            }}
        }}
        function onStreamTextChanged() {{
            if (harness.f4Stage !== 3) return;
            if (wt.streamText.indexOf("BAD_TRY_1") >= 0) harness.f4SawBad1 = true;
            else if (wt.streamText.indexOf("BAD_TRY_2") >= 0) harness.f4SawBad2 = true;
            else if (wt.streamText === "" && (harness.f4SawBad1 || harness.f4SawBad2)) harness.f4ResetClears++;
        }}
        function onBusyChanged() {{
            if (harness.f4Stage === 3 && !wt.busy) {{
                harness.f4Stage = 4;
                // Inject untagged delta/done (AI5-BUG-022): must be strictly ignored!
                wt.handleLine(JSON.stringify({{ type: "delta", delta: "UNTAGGED_LEAK" }}));
                wt.handleLine(JSON.stringify({{ type: "done", ok: true, text: "UNTAGGED_LEAK" }}));
                Qt.callLater(function() {{
                    harness.metrics.writingTools = {{
                        preReadyPurgeClean: harness.f4PreReadyPurgeClean,
                        preSelectionClean: harness.f4PreSelectionClean,
                        busy: wt.busy,
                        mode: wt.mode,
                        resetClears: harness.f4ResetClears,
                        sawBad1: harness.f4SawBad1,
                        sawBad2: harness.f4SawBad2,
                        resultText: wt.resultText,
                        streamText: wt.streamText,
                        errorText: wt.errorText
                    }};
                    wt.closePanel();
                    harness.startFlow5();
                }});
            }}
        }}
    }}

    Component.onCompleted: startFlow1()
}}
"""


def _build_flow6_cancel_qml() -> str:
    return r"""
import QtQuick
import Quickshell

ShellRoot {
    id: harness

    property var metrics: ({
        provRowsImmediate: -1,
        semRowsImmediate: -1,
        provRowsAfterLate: -1,
        semRowsAfterLate: -1,
        provResultsFor: "",
        semResultsFor: "",
        askCancelledClean: false,
        pendingAskCountAfterClose: -1,
        errors: []
    })

    SpotlightContent {
        id: sc
        aiEnabled: true
    }

    property bool f6Cancelled: false

    function maybeCancelInFlight() {
        if (harness.f6Cancelled) return;
        if (sc.providerActiveReqId < 1 || sc.semActiveReqId < 1) return;
        harness.f6Cancelled = true;
        f6SafetyTimer.stop();
        sc.request("", false);
        sc.requestSemantic("", false);
        harness.metrics.provRowsImmediate = sc.rows.length;
        harness.metrics.semRowsImmediate = sc.semRows.length;
        // Trigger cancelAsk() while ask is still buffered pre-ready
        sc.cancelAsk();
        var askLeft = 0;
        for (var i = 0; i < sc.pendingClientMsgs.length; i++) {
            if (sc.pendingClientMsgs[i] && sc.pendingClientMsgs[i].op === "ask") askLeft++;
        }
        harness.metrics.askCancelledClean = (!sc.asking && sc.reply === null);
        harness.metrics.pendingAskCountAfterClose = askLeft;
        afterLateRepliesTimer.start();
    }

    // 1. Trigger "ab" on both provider + semantic (debounce 25/30 ms)
    Component.onCompleted: {
        sc.request("ab", false);
        sc.requestSemantic("ab", false);
        // Also test AI5-BUG-021: buffer an ask while clientReady===false, then close panel!
        sc.ask("slow buffered question", "");
        maybeCancelInFlight();
    }

    // 2. Deterministically wait until BOTH "ab" requests have been written to stdin
    // (avoiding startup-latency races under parallel CPU load) before cancelling with "".
    Connections {
        target: sc
        function onProviderActiveReqIdChanged() { Qt.callLater(harness.maybeCancelInFlight); }
        function onSemActiveReqIdChanged() { Qt.callLater(harness.maybeCancelInFlight); }
    }

    Timer {
        id: f6SafetyTimer
        interval: 6000
        running: true
        repeat: false
        onTriggered: {
            harness.metrics.errors.push(
                "timed out waiting for in-flight ab requests (prov="
                + sc.providerActiveReqId + ", sem=" + sc.semActiveReqId + ")"
            );
            sc.onPanelClosed();
            console.log("AI5_FLOW6_METRICS:" + JSON.stringify(harness.metrics));
            Qt.quit();
        }
    }

    // 3. Wait 260 ms (past the 150 ms delayed mock replies) and verify rows/semRows stay empty!
    Timer {
        id: afterLateRepliesTimer
        interval: 260
        repeat: false
        onTriggered: {
            harness.metrics.provRowsAfterLate = sc.rows.length;
            harness.metrics.semRowsAfterLate = sc.semRows.length;
            harness.metrics.provResultsFor = sc.resultsFor;
            harness.metrics.semResultsFor = sc.semResultsFor;
            sc.onPanelClosed();
            console.log("AI5_FLOW6_METRICS:" + JSON.stringify(harness.metrics));
            Qt.quit();
        }
    }
}
"""


class FullSixFlowHeadlessQmlE2ETests(unittest.TestCase):
    def test_all_six_zero_gpu_headless_qml_ai_flows(self):
        qs_bin = shutil.which("qs")
        if not qs_bin:
            self.skipTest("qs (Quickshell) not installed")

        t_total_start = time.perf_counter()
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-ai5w7-e2e-", dir="/tmp"))
        _CLEANUP_DIRS.append(td)

        home = td / "h"
        cfg = td / "c"
        cache = home / ".cache"
        state = home / ".local" / "state"
        run_dir = td / "r"
        models_dir = td / "models"
        sem_docs_dir = td / "sem_docs"
        shots_dir = td / "shots"
        desktop_dir = home / "Desktop"
        proj_main = td / "proj_main"
        proj_f6 = td / "proj_f6"
        bin_dir = td / "bin"

        for d in (home, cfg / "macbar", cache / "macshell", state, models_dir,
                  sem_docs_dir, shots_dir, desktop_dir, proj_main, proj_f6, bin_dir):
            d.mkdir(parents=True, exist_ok=True)
        run_dir.mkdir(mode=0o700, exist_ok=True)

        # Ensure user-dirs points Desktop to isolated temp Desktop
        (cfg / "user-dirs.dirs").write_text(
            f'XDG_DESKTOP_DIR="{desktop_dir}"\n', encoding="utf-8"
        )

        # ── Flow 1 corpus: 100 docs (98 filler + exact-code ERR_EPIPE_4291 + cross-lingual synonym) ──
        for i in range(98):
            (sem_docs_dir / f"doc_{i:03d}.md").write_text(
                f"# Routine Note {i}\nStandard engineering log entry number {i} for hybrid retrieval corpus.\n",
                encoding="utf-8",
            )
        (sem_docs_dir / EXACT_DOC_NAME).write_text(
            f"# Pipe Failure\nSocket transport aborted with {EXACT_CODE} during upstream flush.\n",
            encoding="utf-8",
        )
        (sem_docs_dir / SYNONYM_DOC_NAME).write_text(
            "# Finanzbericht\nJahresabschluss Steuerbeleg Rückerstattung für das Geschäftsjahr.\n",
            encoding="utf-8",
        )

        # ── Flow 2 corpus: 5 baseline PNGs + initial_shot_101.png (<= OCR batch -> pending=False on 1st pass) ──
        for i in range(5):
            (shots_dir / f"baseline_{i:03d}.png").write_bytes(TINY_PNG)
        (shots_dir / "initial_shot_101.png").write_bytes(TINY_PNG)

        # Dummy GGUF for NotifDaemon (handled by fake-llama-server)
        dummy_gguf = models_dir / "dummy-notif.gguf"
        dummy_gguf.write_bytes(b"GGUF\x03\x00\x00\x00")

        # Start local HTTP server serving /v1/embeddings (Flow 1) & /notif-chat (Flow 5)
        http_srv = _MockAiHttpServer(("127.0.0.1", 0))
        mock_port = http_srv.server_address[1]
        http_thread = threading.Thread(target=http_srv.serve_forever, name="ai5w7-http", daemon=True)
        http_thread.start()

        fake_llama = td / "fake-llama-server"
        fake_llama_pid = td / "fake-llama.pid"
        _write_fake_llama_server(fake_llama, mock_port, fake_llama_pid)

        # Sockets
        sem_sock = run_dir / "semantic-search.sock"
        shot_sock = run_dir / "screenshot-search.sock"
        wt_sock = run_dir / "macshell-writing-tools.sock"
        tx_sock = run_dir / "live-transcribe.sock"
        notif_sock = run_dir / "macshell-notif-ai.sock"

        # Register daemons for atexit cleanup
        for sp in (sem_sock, shot_sock, notif_sock):
            _CLEANUP_SOCKS.append((sp, {"op": "stop"}))

        wt_srv = _WritingToolsStormSocketServer(wt_sock)
        tx_srv = _LiveTranscribeMockSocketServer(tx_sock)

        # Configs
        (cfg / "macbar" / "spotlight-content.json").write_text(json.dumps({
            "aiEnabled": False,
            "contentDirs": [str(sem_docs_dir)],
            "notifAiEnabled": True,
            "notifAiSummary": True,
            "notifAiPriority": True,
            "notifAiReplies": True,
            "notifAiModel": str(dummy_gguf),
        }), encoding="utf-8")
        (cfg / "macbar" / "writing-tools.json").write_text(json.dumps({
            "enabled": True,
            "model": "",
            "endpoint": "",
            "idleSec": 15,
        }), encoding="utf-8")

        # Build a clean PATH without tesseract so Flow 2 indexes 100 PNGs in ~10 ms (pure filename/inotify E2E)
        clean_path_parts = []
        for entry in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
            if entry:
                clean_path_parts.append(entry)
        # Instant no-op tesseract stub so OCR completes in <1 ms with pending=False (pure inotify-delta E2E)
        fake_tess = bin_dir / "tesseract"
        fake_tess.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_tess.chmod(0o755)

        # Delayed wl-paste stub for Flow 4 (AI5-BUG-022): returns selection text 45 ms AFTER closePanel()!
        wl_paste_log = td / "wl_paste.log"
        fake_wl_paste = bin_dir / "wl-paste"
        fake_wl_paste.write_text(
            f"#!/bin/sh\nprintf 'hit\\n' >> {str(wl_paste_log)!r}\nsleep 0.045\n"
            "printf 'Late selection text that must NOT trigger rewrite after close'\n",
            encoding="utf-8",
        )
        fake_wl_paste.chmod(0o755)
        test_path = str(bin_dir) + os.pathsep + os.pathsep.join(clean_path_parts)

        env = _clean_offscreen_env({
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PATH": test_path,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg),
            "XDG_CACHE_HOME": str(cache),
            "XDG_STATE_HOME": str(state),
            "XDG_RUNTIME_DIR": str(run_dir),
            "MACSHELL_MODELS_DIR": str(models_dir),
            "MACSHELL_LLAMA_SERVER": str(fake_llama),
            "MACSHELL_EMBED_URL": f"http://127.0.0.1:{mock_port}/v1/embeddings",
            "MACSHELL_SEMANTIC_EMBED_SYNC_MAX": "128",
            "MACSHELL_SEMANTIC_EMBED_ASYNC": "0",
            "MACSHELL_SEMANTIC_DAEMON_SOCKET": str(sem_sock),
            "MACSHELL_SEMANTIC_DAEMON_IDLE": "15",
            "MACSHELL_SEMANTIC_CLIENT_IDLE": "15",
            "MACSHELL_XERJ_BIN": "/nonexistent-xerj",
            "MACSHELL_SCREENSHOT_DAEMON_SOCKET": str(shot_sock),
            "MACSHELL_SCREENSHOT_DAEMON_IDLE": "15",
            "MACSHELL_SCREENSHOT_CLIENT_IDLE": "15",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
            "MACSHELL_TRANSCRIBE_SOCKET": str(tx_sock),
            "MACSHELL_TRANSCRIBE_IDLE": "15",
            "MACSHELL_NOTIF_AI_IDLE": "15",
            "MACSHELL_NOTIF_AI_MODEL": str(dummy_gguf),
        })

        # Helper script invoked by Flow 2 inside qs -p: runs no-op op="index", drops new PNG, runs delta op="index"
        drop_helper = td / "drop_and_index.py"
        drop_helper.write_text(f"""#!{sys.executable} -S -B -I
import json, pathlib, socket, sys, time

shots_dir = pathlib.Path(sys.argv[1])
sock_path = sys.argv[2]

def call(payload):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5.0)
    s.connect(sock_path)
    s.sendall((json.dumps(payload) + "\\n").encode("utf-8"))
    buf = b""
    while b"\\n" not in buf:
        p = s.recv(65536)
        if not p:
            break
        buf += p
    s.close()
    return json.loads(buf.split(b"\\n", 1)[0].decode("utf-8"))

def call_index(folder):
    for _ in range(30):
        t0 = time.perf_counter()
        r = call({{"op": "index", "folder": str(folder), "port": 0}})
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if not (isinstance(r.get("result"), dict) and r["result"].get("busy")):
            return r, dt_ms
        time.sleep(0.015)
    return r, dt_ms

# 1. No-op index (inotify EAGAIN fast path)
r_noop, noop_ms = call_index(shots_dir)

# 2. Drop brand-new PNG and trigger incremental daemon op="index"
(shots_dir / "delta_zephyr_7742.png").write_bytes(bytes.fromhex({TINY_PNG.hex()!r}))
r_delta, delta_ms = call_index(shots_dir)

print(json.dumps({{
    "ok": bool(r_noop.get("ok") and r_delta.get("ok")),
    "noopMs": round(noop_ms, 3),
    "deltaMs": round(delta_ms, 3),
}}))
""", encoding="utf-8")
        drop_helper.chmod(0o755)

        f6_prov_reqs: list[dict] = []
        f6_sem_reqs: list[dict] = []
        f6_ai_reqs: list[dict] = []
        wl_paste_hits = 0
        sem_daemon = None
        shot_daemon = None
        qs_main = None
        qs_f6 = None
        try:
            # Start real semantic-search & screenshot-search daemons in parallel so both warm up simultaneously
            sem_daemon = subprocess.Popen(
                [sys.executable, "-S", "-B", "-I", str(ASSETS_DIR / "semantic-search.py"), "serve"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            shot_daemon = subprocess.Popen(
                [sys.executable, "-S", "-B", "-I", str(ASSETS_DIR / "screenshot-search.py"), "serve"],
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            _CLEANUP_PROCS.extend([sem_daemon, shot_daemon])
            _wait_for_socket(sem_sock, sem_daemon)
            _wait_for_socket(shot_sock, shot_daemon)

            # Prime both indexes via daemon op="index" (all 100 semantic docs -> Int8+FTS5; 101 PNGs -> inotify armed)
            sem_idx_resp = _daemon_call(sem_sock, {"op": "index", "force": True}, timeout=8.0)
            self.assertTrue(sem_idx_resp.get("ok"), f"semantic index failed: {sem_idx_resp}")
            shot_idx_resp = _daemon_call(shot_sock, {"op": "index", "folder": str(shots_dir), "port": 0}, timeout=8.0)
            self.assertTrue(shot_idx_resp.get("ok"), f"screenshot initial index failed: {shot_idx_resp}")
            self.assertFalse(shot_idx_resp.get("result", {}).get("pending"), f"initial shot index left pending: {shot_idx_resp}")

            # ── Build Main 5-Flow qs -p Project ──
            for name in (
                "assets",
                "shared",
                "SpotlightContent.qml",
                "ShellAiFastPath.js",
                "SearchCore.js",
                "ScreenshotSearch.qml",
                "LiveTranscribePopover.qml",
                "LGlass.qml",
                "MenuBorder.qml",
                "WritingTools.qml",
                "WritingToolsWindow.qml",
                "WritingTools.js",
                "NotifAi.qml",
                "ScreenGlass.qml",
                "SafeCapture.qml",
                "CaptureGate.js",
            ):
                (proj_main / name).symlink_to(MACSHELL_DIR / name)
            (proj_main / "shell.qml").write_text(
                _build_main_5flow_qml(str(shots_dir), str(shot_sock), str(drop_helper)),
                encoding="utf-8",
            )

            # ── Build Flow 6 (Debounce-Cancellation + Pre-ready CancelAsk) qs -p Project ──
            f6_assets = proj_f6 / "assets"
            f6_assets.mkdir(parents=True, exist_ok=True)
            for name in ("shared", "SpotlightContent.qml", "ShellAiFastPath.js", "SearchCore.js"):
                (proj_f6 / name).symlink_to(MACSHELL_DIR / name)

            f6_prov_log = td / "f6_prov.log"
            f6_sem_log = td / "f6_sem.log"
            f6_ai_log = td / "f6_ai.log"

            (f6_assets / "spotlight-providers.py").write_text(
                "import json, pathlib, sys, time\n"
                f"log = pathlib.Path({str(f6_prov_log)!r})\n"
                "sys.stdout.write('{\"type\":\"ready\"}\\n'); sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    with log.open('a', encoding='utf-8') as fh:\n"
                "        fh.write(json.dumps(req) + '\\n'); fh.flush()\n"
                "    time.sleep(0.15)\n"
                "    res = [{'kind':'bookmark','title':'STALE_AB_PROV','sub':'late','score':100,'action':{'type':'url','url':'https://example.com'}}]\n"
                "    sys.stdout.write(json.dumps({'id': req.get('id', 0), 'ok': True, 'result': res}) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            (f6_assets / "semantic-search.py").write_text(
                "import json, pathlib, sys, time\n"
                f"log = pathlib.Path({str(f6_sem_log)!r})\n"
                "sys.stdout.write('{\"type\":\"ready\"}\\n'); sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    with log.open('a', encoding='utf-8') as fh:\n"
                "        fh.write(json.dumps(req) + '\\n'); fh.flush()\n"
                "    time.sleep(0.15)\n"
                "    res = [{'kind':'file','title':'STALE_AB_SEM','sub':'late','path':'/tmp/stale.md'}]\n"
                "    sys.stdout.write(json.dumps({'id': req.get('id', 0), 'ok': True, 'result': res}) + '\\n')\n"
                "    sys.stdout.flush()\n",
                encoding="utf-8",
            )
            # Delayed ready on shell-ai.py so sc.ask() buffers in pendingClientMsgs before cancelAsk() runs!
            (f6_assets / "shell-ai.py").write_text(
                "import json, pathlib, sys, time\n"
                f"log = pathlib.Path({str(f6_ai_log)!r})\n"
                "time.sleep(0.50)\n"
                "sys.stdout.write('{\"type\":\"ready\"}\\n'); sys.stdout.flush()\n"
                "for line in sys.stdin:\n"
                "    req = json.loads(line)\n"
                "    with log.open('a', encoding='utf-8') as fh:\n"
                "        fh.write(json.dumps(req) + '\\n'); fh.flush()\n"
                "    if req.get('op') == 'ask':\n"
                "        sys.stdout.write(json.dumps({'type':'done','id':req.get('id',0),'ok':True,'answer':'LEAKED_ASK'}) + '\\n')\n"
                "        sys.stdout.flush()\n",
                encoding="utf-8",
            )
            (proj_f6 / "shell.qml").write_text(_build_flow6_cancel_qml(), encoding="utf-8")

            # Run BOTH qs -p processes in parallel to keep total wall-clock time well under 4 s!
            qs_main = subprocess.Popen(
                [qs_bin, "-p", str(proj_main)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True,
            )
            qs_f6 = subprocess.Popen(
                [qs_bin, "-p", str(proj_f6)],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                start_new_session=True,
            )
            _CLEANUP_PROCS.extend([qs_main, qs_f6])

            out_main, err_main = qs_main.communicate(timeout=20)
            rc_main = qs_main.returncode
            out_f6, err_f6 = qs_f6.communicate(timeout=15)
            rc_f6 = qs_f6.returncode
            for log_p, dst in ((f6_prov_log, f6_prov_reqs), (f6_sem_log, f6_sem_reqs), (f6_ai_log, f6_ai_reqs)):
                if log_p.is_file():
                    for ln in log_p.read_text(encoding="utf-8").splitlines():
                        if ln.strip():
                            dst.append(json.loads(ln))
            if wl_paste_log.is_file():
                wl_paste_hits = len([ln for ln in wl_paste_log.read_text(encoding="utf-8").splitlines() if ln.strip()])

        finally:
            _kill_proc(qs_main)
            _kill_proc(qs_f6)
            _stop_unix_daemon(sem_sock, {"op": "stop"})
            _stop_unix_daemon(shot_sock, {"op": "stop"})
            _stop_unix_daemon(notif_sock, {"op": "stop"})
            _kill_proc(sem_daemon)
            _kill_proc(shot_daemon)
            if fake_llama_pid.is_file():
                try:
                    pid = int(fake_llama_pid.read_text(encoding="utf-8").strip())
                    if pid > 1:
                        os.kill(pid, signal.SIGTERM)
                except (ValueError, OSError):
                    pass
            wt_srv.close()
            tx_srv.close()
            http_srv.shutdown()
            http_srv.server_close()
            http_thread.join(timeout=2.0)
            shutil.rmtree(td, ignore_errors=True)
            if td in _CLEANUP_DIRS:
                _CLEANUP_DIRS.remove(td)

        # ── Assert clean execution (0 QML runtime exceptions in BOTH harnesses) ──
        comb_main = f"{out_main}\n{err_main}"
        comb_f6 = f"{out_f6}\n{err_f6}"
        self.assertEqual(rc_main, 0, f"Main 5-flow qs -p failed (rc={rc_main}):\n{comb_main}")
        self.assertEqual(rc_f6, 0, f"Flow 6 qs -p failed (rc={rc_f6}):\n{comb_f6}")
        for label, log_txt in (("main", comb_main), ("flow6", comb_f6)):
            self.assertNotRegex(
                log_txt,
                r"No PanelWindow backend loaded|TypeError:|ReferenceError:",
                f"unexpected QML runtime error in {label}:\n{log_txt}",
            )

        main_marker = None
        for line in comb_main.splitlines():
            idx = line.find("AI5_E2E_METRICS:")
            if idx >= 0:
                main_marker = line[idx + len("AI5_E2E_METRICS:"):].strip()
        self.assertIsNotNone(main_marker, f"missing AI5_E2E_METRICS:\n{comb_main}")
        m = json.loads(main_marker)
        self.assertEqual(m.get("errors"), [], f"Main harness errors: {m}")

        f6_marker = None
        for line in comb_f6.splitlines():
            idx = line.find("AI5_FLOW6_METRICS:")
            if idx >= 0:
                f6_marker = line[idx + len("AI5_FLOW6_METRICS:"):].strip()
        self.assertIsNotNone(f6_marker, f"missing AI5_FLOW6_METRICS:\n{comb_f6}")
        f6 = json.loads(f6_marker)
        self.assertEqual(f6.get("errors"), [], f"Flow 6 harness errors: {f6}")

        # ── Flow 1: Semantic-Search Hybrid RRF (Exact-Code + Synonym Rank-1 + <50 ms Warm) ──
        sem = m["semantic"]
        self.assertTrue(sem["semUseClient"], f"semantic-search fell back from persistent client: {sem}")
        self.assertTrue(sem["orderOk"], f"semResultsFor not updated before semRowsChanged: {sem}")
        self.assertEqual(sem["exactRank1"], EXACT_DOC_NAME, f"Exact code {EXACT_CODE} not Rank-1: {sem}")
        self.assertEqual(sem["synonymRank1"], SYNONYM_DOC_NAME, f"Synonym query not Rank-1: {sem}")
        self.assertGreaterEqual(len(sem["warmMs"]), 6, f"expected >=6 warm semantic queries: {sem}")
        sem_warm_med = statistics.median(sem["warmMs"])
        if STRICT_TIMING:
            self.assertLess(sem_warm_med, 50.0, f"Semantic warm median too high: {sem_warm_med:.2f} ms ({sem})")
        self.assertGreaterEqual(http_srv.embed_texts, 100, "mock embed endpoint was not exercised for 100 docs")

        # ── Flow 2: Screenshot-Search Client + Inotify-Delta ──
        shot = m["screenshot"]
        self.assertGreaterEqual(shot["initialHits"], 1, f"initial screenshot not found: {shot}")
        self.assertEqual(shot["beforeDropHits"], 0, f"delta screenshot existed before drop: {shot}")
        self.assertGreaterEqual(shot["afterDropHits"], 1, f"dropped PNG did not appear via inotify delta: {shot}")
        self.assertIn("delta_zephyr_7742.png", shot["deltaFile"], f"wrong delta hit: {shot}")
        if STRICT_TIMING:
            self.assertLess(shot["noopIndexMs"], 50.0, f"no-op inotify index too slow: {shot}")
        if STRICT_TIMING:
            self.assertLess(shot["deltaIndexMs"], 150.0, f"1-file delta index too slow: {shot}")

        # ── Flow 3: Live-Transcribe Hybrid-Partials (AI5-BUG-023) ──
        tx = m["transcribe"]
        self.assertTrue(tx["nullPopSafe"], f"null-ref LiveTranscribePopover failed: {tx}")
        self.assertEqual(tx["partialsSeen"], 3, f"expected 3 Nano partials via live-transcribe.py client: {tx}")
        self.assertEqual(tx["closedTextUpdates"], 0, f"closed popover must trigger 0 txText updates: {tx}")
        self.assertEqual(tx["closedTextSample"], "", f"closed popover txText must stay empty: {tx}")
        self.assertTrue(tx["visibleWhenOpen"], f"popover did not become visible: {tx}")
        self.assertEqual(tx["finalText"], TX_FINAL_TEXT, f"Q4 final transcript not adopted when visible: {tx}")
        self.assertEqual(tx["statusWhenDone"], "Ready", f"unexpected status after final: {tx}")
        self.assertIn("subscribe", tx_srv.cmds_seen)
        self.assertIn("stop", tx_srv.cmds_seen)

        # ── Flow 4: WritingTools Cancel/Reset-Storm (AI5-BUG-022) ──
        wt = m["writingTools"]
        self.assertTrue(wt["preReadyPurgeClean"], f"pre-ready closePanel() did not purge pendingMsgs: {wt}")
        self.assertTrue(wt["preSelectionClean"], f"closePanel() before selection leaked state/rewrite: {wt}")
        self.assertFalse(wt["busy"], f"WritingTools stuck busy after storm: {wt}")
        self.assertEqual(wt["mode"], "summary", f"final mode mismatch: {wt}")
        self.assertEqual(wt["errorText"], "", f"unexpected WritingTools error: {wt}")
        self.assertGreaterEqual(wt["resetClears"], 2, f"expected 2 mid-stream reset clears: {wt}")
        self.assertEqual(wt["resultText"], WT_DOUBLE_RESET_FINAL, f"resultText mismatch / untagged leak: {wt}")
        self.assertEqual(wt["streamText"], WT_DOUBLE_RESET_FINAL, f"streamText mismatch / untagged leak: {wt}")
        self.assertNotIn("BAD_TRY_", wt["resultText"])
        self.assertNotIn("UNTAGGED_LEAK", wt["resultText"])
        self.assertNotIn("STALE_MODE_", wt["resultText"])
        # Verify delayed wl-paste selection fired in Part B while Part A was purged pre-ready (0 leaked rewrites!)
        self.assertGreaterEqual(wl_paste_hits, 1, f"delayed wl-paste selection did not run in Part B: {wl_paste_hits}")
        # Exactly 5 rewrites from Part C's 5x applyMode storm (0 leaked from Part A/B!)
        self.assertCountEqual(     # one handler thread per connection: the stub's arrival order is not the send order
            wt_srv.rewrite_modes,
            ["concise", "professional", "casual", "proofread", "summary"],
            f"unexpected rewrite_modes (leaked from closed selection?): {wt_srv.rewrite_modes}",
        )

        # ── Flow 5: Notif-AI Deterministic 10-Burst x 3 (AI5-BUG-002 + AI5-PERF-006) ──
        nai = m["notifAi"]
        self.assertTrue(nai["pendingIsMap"], f"NotifAi pending must use O(1) Map: {nai}")
        self.assertEqual(nai["maxSendQueue"], 32, f"NotifAi sendQueue cap must be 32: {nai}")
        self.assertTrue(nai["capDropOk"], f"NotifAi sendQueue cap(32) drop check failed: {nai}")
        self.assertEqual(len(nai["runs"]), 3, f"expected 3 burst runs: {nai}")
        for r_idx, run_res in enumerate(nai["runs"]):
            self.assertTrue(run_res["allOk"], f"Notif burst run {r_idx} failed: {run_res}")
            self.assertEqual(
                run_res["levels"],
                BURST10_EXPECTED_LEVELS,
                f"AI5-BUG-002 FIFO ordering violated on run {r_idx}: {run_res['levels']}",
            )
        # Across 3 runs x 10 items: <= 6 HTTP batches total (<= 2 per 10-burst, MAX_TRIAGE_BATCH=8)
        self.assertLessEqual(
            len(http_srv.notif_batches),
            6,
            f"expected <= 2 HTTP batches per 10-burst (<=6 total), got {len(http_srv.notif_batches)}: {http_srv.notif_batch_sizes}",
        )
        self.assertTrue(all(sz <= 8 for sz in http_srv.notif_batch_sizes), f"batch exceeded MAX_TRIAGE_BATCH=8: {http_srv.notif_batch_sizes}")
        # Verify exact global FIFO marker order R0_N00..R0_N09, R1_N00..R1_N09, R2_N00..R2_N09
        flat_markers = [tok for batch in http_srv.notif_batches for tok in batch]
        expected_markers = [f"R{r}_N{i:02d}" for r in range(3) for i in range(10)]
        self.assertEqual(flat_markers, expected_markers, f"NotifDaemon FIFO marker order mismatch: {flat_markers}")

        # ── Flow 6: Spotlight Debounce-Cancellation (AI5-BUG-021) ──
        self.assertTrue(
            any(r.get("query") == "ab" for r in f6_prov_reqs),
            f"delayed provider mock did not receive in-flight 'ab' query: {f6_prov_reqs}",
        )
        self.assertTrue(
            any(r.get("query") == "ab" for r in f6_sem_reqs),
            f"delayed semantic mock did not receive in-flight 'ab' query: {f6_sem_reqs}",
        )
        self.assertEqual(
            [r for r in f6_ai_reqs if r.get("op") == "ask"],
            [],
            f"cancelled pre-ready ask leaked to shell-ai mock: {f6_ai_reqs}",
        )
        self.assertEqual(f6["provRowsImmediate"], 0, f"provider rows not cleared immediately: {f6}")
        self.assertEqual(f6["semRowsImmediate"], 0, f"semantic rows not cleared immediately: {f6}")
        self.assertEqual(f6["provRowsAfterLate"], 0, f"delayed provider reply overwrote cleared rows: {f6}")
        self.assertEqual(f6["semRowsAfterLate"], 0, f"delayed semantic reply overwrote cleared semRows: {f6}")
        self.assertEqual(f6["provResultsFor"], "", f"stale provResultsFor: {f6}")
        self.assertEqual(f6["semResultsFor"], "", f"stale semResultsFor: {f6}")
        self.assertTrue(f6["askCancelledClean"], f"cancelAsk() did not reset asking/reply cleanly: {f6}")
        self.assertEqual(f6["pendingAskCountAfterClose"], 0, f"buffered ask remained in pendingClientMsgs: {f6}")

        total_s = time.perf_counter() - t_total_start
        print(
            f"\n[AI5-E2E-001] 6/6 Headless 0-GPU qs E2E ({total_s:.2f}s): "
            f"sem_rrf=PASS (warm_med={sem_warm_med:.1f}ms, exact={sem['exactRank1']}, syn={sem['synonymRank1']}) | "
            f"shot_inotify=PASS (noop={shot['noopIndexMs']:.2f}ms, delta={shot['deltaIndexMs']:.2f}ms) | "
            f"tx_pop=PASS (closed_updates={tx['closedTextUpdates']}, partials={tx['partialsSeen']}) | "
            f"wt_storm=PASS (resets={wt['resetClears']}) | "
            f"notif_10x3=PASS (batches={http_srv.notif_batch_sizes}) | "
            f"spot_cancel=PASS"
        )
        # Sanity ceiling (< 4s target locally; slight margin under parallel CI gate)
        max_total_s = 8.0 if os.environ.get("MACSHELL_GATE") == "1" else 4.0
        if STRICT_TIMING:
            self.assertLess(total_s, max_total_s, f"6-flow E2E exceeded {max_total_s}s target: {total_s:.2f}s")


if __name__ == "__main__":
    unittest.main()
