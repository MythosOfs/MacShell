"""Item 550 AI3-Wave 6 (AI3-PERF-007): Fully automated headless `qs -p` QML-to-Daemon E2E latency suite.

Runs completely isolated (0 GPU, 0 gpu-job, 0 Wayland/Hyprland compositor) using Qt6 offscreen software
rendering against the REAL QML components in MacShell/ and REAL Python daemon/client scripts:
  1. SpotlightContent.qml -> spotlight-providers.py client (Warm Search over 300 files + AI3-BUG-008 signal order)
  2. SpotlightContent.qml -> shell-ai.py client -> local mock SSE server (6-token 33-ms coalescing)
  3. WritingTools.qml     -> writing-tools.py client -> mid-stream {"type":"reset"} (AI3-BUG-004 E2E)
  4. NotifAi.qml          -> notif-ai.py client -> NotifDaemon 5-notification burst -> 1 triage_batch HTTP request
"""
from __future__ import annotations

import http.server
import json
import os
import pathlib
import shutil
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

STREAM_TOKENS = ["MacShell ", "runs ", "fast ", "on ", "local ", "hardware."]
EXPECTED_STREAM_ANSWER = "".join(STREAM_TOKENS)
EXPECTED_NOTIF_LEVELS = ["urgent", "urgent", "normal", "low", "normal"]
EXPECTED_WT_RETRY = "Clean CPU retry!"


class _MockBackendServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr):
        super().__init__(addr, _MockBackendHandler)
        self.lock = threading.Lock()
        self.shell_ai_requests: list[dict] = []
        self.notif_requests: list[dict] = []


class _MockBackendHandler(http.server.BaseHTTPRequestHandler):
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

        if self.path == "/notif-chat":
            with self.server.lock:
                self.server.notif_requests.append(req)
            content = "\n".join(f"{i + 1}. {lvl}" for i, lvl in enumerate(EXPECTED_NOTIF_LEVELS))
            payload = json.dumps({
                "id": "mock-notif",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if self.path == "/v1/chat/completions":
            with self.server.lock:
                self.server.shell_ai_requests.append(req)
            if req.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                for idx, tok in enumerate(STREAM_TOKENS):
                    chunk = json.dumps({"choices": [{"index": 0, "delta": {"content": tok}}]})
                    self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    if idx < len(STREAM_TOKENS) - 1:
                        time.sleep(0.002)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                self.close_connection = True
                return
            payload = json.dumps({
                "id": "mock-shell-ai",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": EXPECTED_STREAM_ANSWER}, "finish_reason": "stop"}],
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


class _WritingToolsResetSocketServer:
    """Unix socket stub for `macshell-writing-tools.sock` used by the real `writing-tools.py client`.

    Streams initial deltas -> brief pause -> `{"type":"reset"}` -> clean retry deltas -> `done`
    to verify AI3-BUG-004 end-to-end through `writing-tools.py client` -> `WritingTools.qml`.
    """

    def __init__(self, sock_path: pathlib.Path) -> None:
        self.sock_path = sock_path
        self.stop_evt = threading.Event()
        self.requests: list[dict] = []
        self._lock = threading.Lock()
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            self._srv.bind(str(sock_path))
        finally:
            os.umask(old)
        self._srv.listen(4)
        self._srv.settimeout(0.1)
        self._thread = threading.Thread(target=self._serve, name="wt-reset-sock", daemon=True)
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
            with self._lock:
                self.requests.append(req)
            op = req.get("op")
            if op in ("stop", "cancel"):
                conn.sendall(b'{"ok":true}\n')
                return
            if op == "rewrite":
                def send(obj: dict) -> None:
                    conn.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

                send({"type": "delta", "delta": "GPU stale "})
                send({"type": "delta", "delta": "prefix..."})
                # Give QML time to flush the first delta into streamText before reset arrives.
                time.sleep(0.020)
                send({"type": "reset"})
                time.sleep(0.015)
                send({"type": "delta", "delta": "Clean "})
                send({"type": "delta", "delta": "CPU "})
                send({"type": "delta", "delta": "retry!"})
                send({"type": "done", "ok": True, "text": EXPECTED_WT_RETRY, "mode": req.get("mode", "concise")})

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


def _write_fake_llama_server(path: pathlib.Path, upstream_port: int, pid_file: pathlib.Path) -> None:
    """Minimal CPU-only fake llama-server used by NotifDaemon; forwards completions to the test HTTP server."""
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


def _build_harness_qml() -> str:
    return r"""
import QtQuick
import Quickshell

ShellRoot {
    id: harness

    property var metrics: ({
        spotlight: {},
        shellAi: {},
        writingTools: {},
        notifAi: {},
        errors: []
    })

    // 1 + 2: Real SpotlightContent.qml (providers + Shell AI streaming)
    SpotlightContent {
        id: sc
        aiEnabled: true
    }

    // 3: Real WritingTools.qml (lazy WritingToolsWindow.qml, offscreen safe!)
    WritingTools {
        id: wt
    }

    // 4: Real NotifAi.qml (triage burst -> NotifDaemon triage_batch)
    NotifAi {
        id: nai
    }

    // ── Phase 1 state: SpotlightContent -> spotlight-providers.py warm search ──
    property int p1Stage: 0          // 0=warmup1, 1=waitIndex, 2=warmup2, 3=measuring, 4=done
    property int p1Idx: 0
    property var p1Queries: [
        "orchid_unique_alpha",
        "zephyr_unique_beta",
        "orchid_unique_alpha",
        "zephyr_unique_beta",
        "orchid_unique_alpha",
        "zephyr_unique_beta",
        "orchid_unique_alpha",
        "zephyr_unique_beta"
    ]
    property string p1ExpectedQ: ""
    property double p1QueryT0: 0
    property double p1BatchT0: 0
    property var p1WarmMs: []
    property bool p1OrderOk: true
    property int p1HitsOk: 0

    // ── Phase 2 state: SpotlightContent -> shell-ai.py SSE streaming + coalescing ──
    property bool p2Active: false
    property double p2T0: 0
    property double p2FirstRenderMs: -1
    property int p2CoalescedUpdates: 0
    property string p2LastNonEmptyStream: ""

    // ── Phase 3 state: WritingTools -> writing-tools.py mid-stream reset ──
    property bool p3Active: false
    property double p3T0: 0
    property bool p3SawStale: false
    property bool p3SawResetClear: false

    // ── Phase 4 state: NotifAi -> notif-ai.py 5-notification burst ──
    property bool p4Active: false
    property double p4T0: 0
    property var p4Results: [null, null, null, null, null]
    property int p4DoneCount: 0

    function fail(msg) {
        metrics.errors.push(String(msg));
        finish();
    }

    function finish() {
        safetyTimer.stop();
        try { sc.onPanelClosed(); } catch (e) {}
        try { nai.stopClient(); } catch (e) {}
        console.log("E2E_METRICS:" + JSON.stringify(metrics));
        quitTimer.start();
    }

    Timer {
        id: quitTimer
        interval: 20
        repeat: false
        onTriggered: Qt.quit()
    }

    Timer {
        id: safetyTimer
        interval: 12000
        running: true
        repeat: false
        onTriggered: harness.fail("timeout waiting for E2E phases (p1=" + p1Stage + ", p2=" + p2Active + ", p3=" + p3Active + ", p4=" + p4Active + ")")
    }

    Timer {
        id: indexWaitTimer
        interval: 90
        repeat: false
        onTriggered: {
            harness.p1Stage = 2;
            harness.p1ExpectedQ = "zephyr_unique_beta";
            sc.query = "zephyr_unique_beta";
            sc.sendProviderQuery("zephyr_unique_beta");
        }
    }

    function startNextWarmQuery() {
        if (p1Idx >= p1Queries.length) {
            var batchMs = Date.now() - p1BatchT0;
            p1Stage = 4;
            metrics.spotlight = {
                warmMs: p1WarmMs,
                batchMs: batchMs,
                count: p1Queries.length,
                hitsOk: p1HitsOk,
                orderOk: p1OrderOk
            };
            startPhase2();
            return;
        }
        var q = p1Queries[p1Idx];
        p1ExpectedQ = q;
        sc.query = q;
        p1QueryT0 = Date.now();
        sc.sendProviderQuery(q);
    }

    function startPhase2() {
        p2Active = true;
        p2FirstRenderMs = -1;
        p2CoalescedUpdates = 0;
        p2LastNonEmptyStream = "";
        p2T0 = Date.now();
        sc.ask("explain local latency", "");
    }

    function startPhase3() {
        p3Active = true;
        p3SawStale = false;
        p3SawResetClear = false;
        p3T0 = Date.now();
        wt.sourceText = "Original draft text for reset verification.";
        wt.mode = "concise";
        wt.startRewrite();
    }

    function startPhase4() {
        p4Active = true;
        p4Results = [null, null, null, null, null];
        p4DoneCount = 0;
        nai.aiEnabled = true;
        p4T0 = Date.now();
        var items = [
            { app: "PagerDuty", summary: "Production outage", body: "API latency exceeded SLA" },
            { app: "Security", summary: "Login alert", body: "New SSH key added to server" },
            { app: "Slack", summary: "Standup", body: "Sync starts in 10 minutes" },
            { app: "Newsletter", summary: "Weekly digest", body: "Top articles from this week" },
            { app: "Calendar", summary: "Design review", body: "Room B at 15:00" }
        ];
        for (var i = 0; i < items.length; i++) {
            (function(idx, item) {
                nai.triage(item, function(res) {
                    if (!harness.p4Active) return;
                    harness.p4Results[idx] = res;
                    harness.p4DoneCount++;
                    if (harness.p4DoneCount === 5) {
                        harness.p4Active = false;
                        var levels = [];
                        var allOk = true;
                        for (var j = 0; j < 5; j++) {
                            var r = harness.p4Results[j];
                            if (!r || r.ok !== true) allOk = false;
                            levels.push(r ? String(r.level || "") : "");
                        }
                        harness.metrics.notifAi = {
                            burstMs: Date.now() - harness.p4T0,
                            allOk: allOk,
                            levels: levels
                        };
                        harness.finish();
                    }
                });
            })(i, items[i]);
        }
    }

    Connections {
        target: sc

        function onRowsChanged() {
            if (harness.p1Stage === 4) return;
            // AI3-BUG-008 invariant: resultsFor MUST already match before rowsChanged fires!
            if (sc.resultsFor !== harness.p1ExpectedQ) {
                harness.p1OrderOk = false;
            }
            if (harness.p1Stage === 0) {
                if (sc.resultsFor === harness.p1ExpectedQ) {
                    harness.p1Stage = 1;
                    indexWaitTimer.start();
                }
                return;
            }
            if (harness.p1Stage === 2) {
                if (sc.resultsFor === harness.p1ExpectedQ) {
                    harness.p1Stage = 3;
                    harness.p1Idx = 0;
                    harness.p1WarmMs = [];
                    harness.p1HitsOk = 0;
                    harness.p1BatchT0 = Date.now();
                    harness.startNextWarmQuery();
                }
                return;
            }
            if (harness.p1Stage === 3) {
                var dt = Date.now() - harness.p1QueryT0;
                harness.p1WarmMs.push(dt);
                if (sc.rows.length >= 1 && sc.rows[0].kind === "content") {
                    harness.p1HitsOk++;
                }
                harness.p1Idx++;
                harness.startNextWarmQuery();
            }
        }

        function onStreamBodyTextChanged() {
            if (!harness.p2Active || !sc.asking) return;
            if (sc.streamBodyText.length > 0) {
                if (harness.p2FirstRenderMs < 0) harness.p2FirstRenderMs = Date.now() - harness.p2T0;
                harness.p2CoalescedUpdates++;
                harness.p2LastNonEmptyStream = sc.streamBodyText;
            }
        }

        function onAskingChanged() {
            if (harness.p2Active && !sc.asking) {
                harness.p2Active = false;
                harness.metrics.shellAi = {
                    firstRenderMs: harness.p2FirstRenderMs,
                    doneMs: Date.now() - harness.p2T0,
                    coalescedUpdates: harness.p2CoalescedUpdates,
                    lastStream: harness.p2LastNonEmptyStream,
                    ok: !!(sc.reply && sc.reply.ok === true),
                    answer: sc.reply ? String(sc.reply.answer || "") : ""
                };
                harness.startPhase3();
            }
        }
    }

    Connections {
        target: wt

        function onStreamTextChanged() {
            if (!harness.p3Active) return;
            if (wt.streamText.indexOf("GPU stale") >= 0) {
                harness.p3SawStale = true;
            } else if (harness.p3SawStale && wt.streamText === "") {
                harness.p3SawResetClear = true;
            }
        }

        function onBusyChanged() {
            if (harness.p3Active && !wt.busy) {
                harness.p3Active = false;
                var doneMs = Date.now() - harness.p3T0;
                Qt.callLater(function() {
                    harness.metrics.writingTools = {
                        doneMs: doneMs,
                        sawStale: harness.p3SawStale,
                        sawResetClear: harness.p3SawResetClear,
                        resultText: wt.resultText,
                        streamText: wt.streamText,
                        previewPlain: wt.previewPlain,
                        errorText: wt.errorText
                    };
                    harness.startPhase4();
                });
            }
        }
    }

    Component.onCompleted: {
        // Kick off Phase 1: warmup query (starts spotlight-providers.py client + daemon + 300-file index)
        p1Stage = 0;
        p1ExpectedQ = "orchid_unique_alpha";
        sc.query = "orchid_unique_alpha";
        sc.dispatchProviderQuery();
    }
}
"""


class HeadlessQmlE2ELatencyTests(unittest.TestCase):
    def test_all_four_qml_to_daemon_paths_headless(self):
        qs_bin = shutil.which("qs")
        if not qs_bin:
            self.skipTest("qs (Quickshell) not installed")

        t_suite_start = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="msh-w6-e2e-", dir="/tmp") as td_str:
            td = pathlib.Path(td_str)
            home = td / "h"
            cfg = td / "c"
            cache = home / ".cache"
            state = home / ".local" / "state"
            run_dir = td / "r"
            models_dir = td / "models"
            content_dir = td / "docs"
            proj_dir = td / "proj"

            for d in (home, cfg / "macbar", cache / "macshell", state, models_dir, content_dir, proj_dir):
                d.mkdir(parents=True, exist_ok=True)
            run_dir.mkdir(mode=0o700, exist_ok=True)

            # 1. Populate 300 content files for spotlight-providers.py Trigram content index
            for i in range(298):
                (content_dir / f"note_{i:03d}.md").write_text(
                    f"# Note {i}\nRoutine workspace entry number {i} for index sizing.\n",
                    encoding="utf-8",
                )
            (content_dir / "orchid_notes.md").write_text(
                "# Orchid\norchid_unique_alpha milestone verified in headless QML.\n",
                encoding="utf-8",
            )
            (content_dir / "zephyr_notes.md").write_text(
                "# Zephyr\nzephyr_unique_beta second query target for warm loop.\n",
                encoding="utf-8",
            )

            # Dummy model file (never loaded by real llama-server; fake-llama-server handles NotifDaemon)
            dummy_gguf = models_dir / "dummy-notif.gguf"
            dummy_gguf.write_bytes(b"GGUF\x03\x00\x00\x00")

            # Start local mock HTTP server (serves Shell AI SSE stream + NotifDaemon triage_batch)
            http_srv = _MockBackendServer(("127.0.0.1", 0))
            mock_port = http_srv.server_address[1]
            http_thread = threading.Thread(target=http_srv.serve_forever, name="mock-http", daemon=True)
            http_thread.start()

            fake_llama = td / "fake-llama-server"
            fake_llama_pid = td / "fake-llama.pid"
            _write_fake_llama_server(fake_llama, mock_port, fake_llama_pid)

            # Start Unix socket stub for WritingTools mid-stream reset E2E
            wt_sock_path = run_dir / "macshell-writing-tools.sock"
            wt_sock_srv = _WritingToolsResetSocketServer(wt_sock_path)

            prov_sock_path = run_dir / "spotlight-providers.sock"
            shell_ai_sock_path = run_dir / "macshell-shell-ai.sock"
            notif_sock_path = run_dir / "macshell-notif-ai.sock"

            # Configs for SpotlightContent / Shell AI / NotifAi / WritingTools
            (cfg / "macbar" / "spotlight-content.json").write_text(json.dumps({
                "aiEnabled": True,
                "aiEndpoint": f"http://127.0.0.1:{mock_port}",
                "aiModel": "",
                "aiTinyEnabled": False,
                "contentDirs": [str(content_dir)],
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

            # Link real MacShell QML/JS/assets into proj_dir + write test ShellRoot harness
            for name in (
                "assets",
                "shared",
                "SpotlightContent.qml",
                "ShellAiFastPath.js",
                "SearchCore.js",
                "WritingTools.qml",
                "WritingToolsWindow.qml",
                "WritingTools.js",
                "NotifAi.qml",
                "ScreenGlass.qml",
                "SafeCapture.qml",
                "CaptureGate.js",
            ):
                (proj_dir / name).symlink_to(MACSHELL_DIR / name)
            (proj_dir / "shell.qml").write_text(_build_harness_qml(), encoding="utf-8")

            env = {
                k: v for k, v in os.environ.items()
                if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK")
            }
            env.update({
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_CACHE_HOME": str(cache),
                "XDG_STATE_HOME": str(state),
                "XDG_RUNTIME_DIR": str(run_dir),
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QUICK_BACKEND": "software",
                "QT_FORCE_STDERR_LOGGING": "1",
                "MACSHELL_MODELS_DIR": str(models_dir),
                "MACSHELL_LLAMA_SERVER": str(fake_llama),
                "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(content_dir),
                "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": str(prov_sock_path),
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "15",
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "15",
                "MACSHELL_SHELL_AI_IDLE": "15",
                "MACSHELL_NOTIF_AI_IDLE": "15",
                "MACSHELL_NOTIF_AI_MODEL": str(dummy_gguf),
            })

            qs_proc = None
            try:
                qs_proc = subprocess.Popen(
                    [qs_bin, "-p", str(proj_dir)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                stdout, stderr = qs_proc.communicate(timeout=20)
                returncode = qs_proc.returncode
            finally:
                if qs_proc is not None and qs_proc.poll() is None:
                    qs_proc.terminate()
                    try:
                        qs_proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        qs_proc.kill()
                        qs_proc.wait(timeout=3)
                # 100% clean teardown of every daemon & mock server (0 leaked processes/sockets)
                _stop_unix_daemon(prov_sock_path, {"op": "stop"})
                _stop_unix_daemon(shell_ai_sock_path, {"op": "stop"})
                _stop_unix_daemon(notif_sock_path, {"op": "stop"})
                if fake_llama_pid.is_file():
                    try:
                        pid = int(fake_llama_pid.read_text(encoding="utf-8").strip())
                        if pid > 1:
                            os.kill(pid, 15)
                    except (ValueError, OSError):
                        pass
                wt_sock_srv.close()
                http_srv.shutdown()
                http_srv.server_close()
                http_thread.join(timeout=2.0)

            combined = f"{stdout}\n{stderr}"
            self.assertEqual(returncode, 0, f"headless qs -p failed (rc={returncode}):\n{combined}")
            self.assertNotRegex(
                combined,
                r"No PanelWindow backend loaded|TypeError:|ReferenceError:",
                f"unexpected QML runtime error:\n{combined}",
            )

            marker_line = None
            for line in combined.splitlines():
                idx = line.find("E2E_METRICS:")
                if idx >= 0:
                    marker_line = line[idx + len("E2E_METRICS:"):].strip()
            self.assertIsNotNone(marker_line, f"missing E2E_METRICS marker in qs output:\n{combined}")
            metrics = json.loads(marker_line)
            self.assertEqual(metrics.get("errors"), [], f"QML harness reported errors: {metrics}")

            # ── 1. SpotlightContent.qml -> spotlight-providers.py client (Warm Search) ──
            sp = metrics["spotlight"]
            warm_ms = sp["warmMs"]
            self.assertGreaterEqual(len(warm_ms), 6, f"expected >=6 warm queries: {sp}")
            self.assertTrue(sp["orderOk"], f"AI3-BUG-008 violated: resultsFor not set before rowsChanged: {sp}")
            self.assertEqual(sp["hitsOk"], sp["count"], f"not all warm queries returned content hits: {sp}")
            warm_median = statistics.median(warm_ms)
            warm_mean = sp["batchMs"] / float(sp["count"])
            # Tight < 2.0 ms ceiling at quiet load; slightly wider < 5.0 ms when running in parallel under check.sh.
            max_median = 5.0 if os.environ.get("MACSHELL_GATE") == "1" else 2.0
            if STRICT_TIMING:
                self.assertLess(
                    warm_median,
                    max_median,
                    f"Spotlight warm QML-to-Daemon median too high: {warm_median:.2f} ms (samples={warm_ms}, limit={max_median} ms)",
                )

            # ── 2. SpotlightContent.qml -> shell-ai.py client -> Streaming-Coalescing ──
            ai = metrics["shellAi"]
            self.assertTrue(ai["ok"], f"Shell AI ask failed: {ai}")
            self.assertEqual(ai["answer"], EXPECTED_STREAM_ANSWER, f"incomplete streamed answer: {ai}")
            self.assertGreaterEqual(ai["firstRenderMs"], 0, f"streamBodyTextChanged never fired: {ai}")
            self.assertGreaterEqual(ai["coalescedUpdates"], 1, f"no stream updates observed: {ai}")
            self.assertLessEqual(
                ai["coalescedUpdates"],
                4,
                f"33-ms coalescing failed: {ai['coalescedUpdates']} updates for {len(STREAM_TOKENS)} tokens ({ai})",
            )
            self.assertEqual(len(http_srv.shell_ai_requests), 1, "expected exactly 1 Shell AI HTTP completion request")

            # ── 3. WritingTools.qml -> writing-tools.py client Mid-Stream reset (AI3-BUG-004) ──
            wt = metrics["writingTools"]
            self.assertEqual(wt["errorText"], "", f"WritingTools reported error: {wt}")
            self.assertTrue(wt["sawStale"], f"WritingTools did not receive initial pre-reset delta: {wt}")
            self.assertTrue(wt["sawResetClear"], f"WritingTools did not clear streamText on reset event: {wt}")
            self.assertEqual(wt["resultText"], EXPECTED_WT_RETRY, f"WritingTools resultText mismatch (duplication?): {wt}")
            self.assertEqual(wt["streamText"], EXPECTED_WT_RETRY, f"WritingTools streamText mismatch: {wt}")
            self.assertEqual(wt["previewPlain"], EXPECTED_WT_RETRY, f"WritingTools previewPlain mismatch: {wt}")
            self.assertNotIn("GPU stale", wt["resultText"])
            self.assertNotIn("GPU stale", wt["streamText"])
            self.assertGreaterEqual(len(wt_sock_srv.requests), 1)

            # ── 4. NotifAi.qml -> notif-ai.py client -> NotifDaemon 5-Notification Burst ──
            na = metrics["notifAi"]
            self.assertTrue(na["allOk"], f"not all 5 triage callbacks succeeded: {na}")
            self.assertEqual(na["levels"], EXPECTED_NOTIF_LEVELS, f"unexpected triage levels: {na}")
            self.assertEqual(
                len(http_srv.notif_requests),
                1,
                f"5-notification burst must coalesce into exactly 1 triage_batch HTTP request, got {len(http_srv.notif_requests)}",
            )
            notif_prompt = json.dumps(http_srv.notif_requests[0])
            self.assertIn("triage_batch", notif_prompt, "single HTTP request must be a triage_batch call")
            self.assertIn("Production outage", notif_prompt)
            self.assertIn("Design review", notif_prompt)

            total_s = time.perf_counter() - t_suite_start
            print(
                f"\n[AI3-PERF-007] Headless qs E2E ({total_s:.2f}s): "
                f"spotlight_warm_median={warm_median:.2f}ms (mean={warm_mean:.2f}ms, samples={warm_ms}) | "
                f"shell_ai_first_render={ai['firstRenderMs']}ms (done={ai['doneMs']}ms, coalesced={ai['coalescedUpdates']}/{len(STREAM_TOKENS)}) | "
                f"writing_tools_reset=PASS ({wt['doneMs']}ms) | "
                f"notif_burst={na['burstMs']}ms (http_reqs={len(http_srv.notif_requests)}, levels={na['levels']})",
                flush=True,
            )


if __name__ == "__main__":
    unittest.main()
