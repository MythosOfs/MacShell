"""Item 741: backends that lost or changed user data without saying so.

MS2-1 Writing Tools cut long text, MS2-2 a failed transcription deleted the recording, and the P2 findings
MS2-3/4/5/6/8/11/15/22/23/27 of the item 731 audit. Everything runs in temporary directories with stubs.
"""
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"
INSTALL = ROOT / "install.sh"


def load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(ASSETS / file))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


wt = load("item741_writing", "writing_tools_core.py")
lt = load("item741_transcribe", "live_transcribe_core.py")
hid = load("item741_hid", "mac-iphone-hid")
shots = load("item741_shots", "screenshot_search_core.py")


def wait_until(check, seconds=5.0 if STRICT_TIMING else 20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


# ── MS2-1: Writing Tools ──────────────────────────────────────────────────────

def chunk(text, finish=None):
    choice = {"delta": {"content": text}, "finish_reason": finish}
    return b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n\n"


class FakeResponse:
    status = 200

    def __init__(self, body, ctype):
        self.body, self.ctype = body, ctype

    def getheader(self, name, default=None):
        return self.ctype if name.lower() == "content-type" else default

    def read(self, n=-1):
        n = len(self.body) if n is None or n < 0 else n
        part, self.body = self.body[:n], self.body[n:]
        return part

    read1 = read

    def isclosed(self):
        return not self.body


def rewrite_with(body, ctype="text/event-stream", text="Hallo Welt."):
    """Daemon.rewrite against one canned model answer."""
    sock = types.SimpleNamespace(shutdown=lambda *_: None, close=lambda: None, settimeout=lambda *_: None)
    conn = types.SimpleNamespace(sock=sock, connect=lambda: None, request=lambda *a, **k: None,
                                 getresponse=lambda: FakeResponse(body, ctype), close=lambda: None)
    fake = types.SimpleNamespace(HTTPConnection=lambda *a, **k: conn, HTTPException=http.client.HTTPException)
    daemon = wt.Daemon()
    with mock.patch.object(wt, "_http", lambda: fake), \
            mock.patch.object(daemon, "backend", return_value=(None, ("127.0.0.1", 1, "k", None))):
        return daemon.rewrite("grammar" if "grammar" in wt.MODES else "concise", text, "")


class WritingToolsKeepLongText(unittest.TestCase):
    LONG = "Satz mit Inhalt. " * 1000          # 17000 characters

    def test_text_over_the_limit_is_refused_not_cut(self):
        with self.assertRaises(wt.RewriteError):
            wt.build_messages("concise", self.LONG)
        self.assertIn("x" * wt.MAX_TEXT, wt.build_messages("concise", "x" * wt.MAX_TEXT)[1]["content"])

    def test_every_way_into_a_rewrite_refuses_over_long_text(self):
        with mock.patch.object(wt, "_with_daemon", side_effect=lambda fn: fn()), \
                mock.patch.object(wt, "load_config", return_value={"enabled": True, "endpoint": ""}), \
                mock.patch.object(wt, "request", return_value={"ok": True, "text": "gekürzt"}):
            reply = wt.rewrite("concise", self.LONG)
        self.assertFalse(reply["ok"], reply)
        self.assertTrue(reply["message"])

        client = mock.Mock()
        with mock.patch.object(wt, "load_config", return_value={"enabled": True, "endpoint": ""}):
            wt._client_request({"op": "rewrite", "id": 1, "mode": "concise", "text": self.LONG}, client)
        client.open.assert_not_called()
        self.assertFalse(client.write.call_args[0][0]["ok"])

        daemon = wt.Daemon()
        sent = []
        with mock.patch.object(daemon, "_send", side_effect=lambda _c, reply: sent.append(reply)), \
                mock.patch.object(daemon, "backend", side_effect=AssertionError("model asked for cut text")):
            daemon._run_generation(None, {"mode": "concise", "text": self.LONG}, daemon._gate.supersede())
        self.assertFalse(sent[-1]["ok"], sent)

    def test_an_answer_cut_at_the_token_limit_is_an_error(self):
        reply = rewrite_with(chunk("Halber ") + chunk("Satz", "length") + b"data: [DONE]\n\n")
        self.assertEqual((reply["ok"], reply["error"], reply["text"]), (False, "truncated", ""))
        self.assertTrue(reply["message"])
        whole = {"choices": [{"message": {"content": "Halber Satz"}, "finish_reason": "length"}]}
        reply = rewrite_with(json.dumps(whole).encode(), "application/json")
        self.assertEqual((reply["ok"], reply["error"]), (False, "truncated"))

    def test_a_stream_that_just_ends_is_an_error(self):
        reply = rewrite_with(chunk("Halber Satz"))
        self.assertEqual((reply["ok"], reply["error"]), (False, "truncated"))

    def test_complete_answers_still_work(self):
        self.assertEqual(rewrite_with(chunk("Ganzer Satz.", "stop"))["text"], "Ganzer Satz.")
        self.assertEqual(rewrite_with(chunk("Ganzer Satz.") + b"data: [DONE]\n\n")["text"], "Ganzer Satz.")
        whole = {"choices": [{"message": {"content": "Ganzer Satz."}, "finish_reason": "stop"}]}
        self.assertEqual(rewrite_with(json.dumps(whole).encode(), "application/json")["text"], "Ganzer Satz.")

    def test_a_long_answer_is_not_cut_afterwards(self):
        answer = "y" * (2 * wt.MAX_TEXT + 500)
        self.assertEqual(rewrite_with(chunk(answer, "stop"))["text"], answer)

    def test_the_token_budget_grows_with_the_text(self):
        def budget(text):
            return wt.build_chat_body(wt.build_messages("concise", text), True)["max_tokens"]
        self.assertEqual(budget("Kurz."), 1024)
        self.assertGreaterEqual(budget("ä" * 8000), 8000 // 3)

    def test_an_over_long_selection_is_reported(self):
        run = mock.Mock(return_value=types.SimpleNamespace(returncode=0, stdout=self.LONG))
        reply = wt.read_selection(run)
        self.assertEqual((reply["text"], reply["error"]), ("", "too-long"))

    def test_a_binary_clipboard_does_not_break_the_client(self):       # MS2-15
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "wl-paste"
            stub.write_text("#!/bin/sh\nprintf '\\211PNG\\377\\376'\n")
            stub.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": tmp + ":" + os.environ["PATH"]}):
                self.assertEqual(wt.read_selection()["text"], "")


# ── MS2-2, MS2-6, MS2-8, MS2-27: recording and transcription ──────────────────

WAV = b"RIFF" + bytes(40) + b"\x10\x27" * 16000


class FakeRecorder:
    last = None

    def __init__(self, source, device="", recorder="auto", monitor=""):
        self.tmpdir = tempfile.mkdtemp(prefix="item741-")
        self.path = os.path.join(self.tmpdir, "recording.wav")
        Path(self.path).write_bytes(WAV)
        FakeRecorder.last = self

    def start(self):
        pass

    def seconds(self):
        return 3

    def stop(self, timeout=10):
        return 0

    def cleanup(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)


class Transcription(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "transcripts"
        avail = {"available": True, "bin": "/bin/true", "model": "/m", "summaryAvailable": False,
                 "summaryBin": "", "summaryModel": "", "nanoModel": ""}
        for name, value in (("TRANSCRIPT_DIR", self.dir), ("Recorder", FakeRecorder),
                            ("availability", lambda: avail), ("copy_to_clipboard", lambda _t: True),
                            ("_spawn_summary_prewarm", lambda: None)):
            p = mock.patch.object(lt, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(lambda: FakeRecorder.last and FakeRecorder.last.cleanup())

    def daemon(self, transcribe):
        return lt.Daemon(transcribe=transcribe, streaming=False)

    def kept(self):
        return list(Path(self.tmp.name).rglob("*.wav"))

    def assert_kept(self, status):
        files = self.kept()
        self.assertEqual(len(files), 1, "the recording is gone")
        self.assertEqual(files[0].read_bytes(), WAV)
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(files[0].parent.stat().st_mode), 0o700)
        self.assertIn(str(files[0]), status["error"])
        self.assertEqual(status["state"], "idle")
        self.assertFalse(os.path.exists(FakeRecorder.last.tmpdir))

    def test_a_failed_transcription_keeps_the_recording(self):
        def boom(*_a, **_k):
            raise RuntimeError("transcription timed out")
        daemon = self.daemon(boom)
        daemon.start()
        status = daemon.stop()
        self.assertIn("transcription timed out", status["error"])
        self.assert_kept(status)

    def test_an_empty_transcript_keeps_the_recording(self):
        daemon = self.daemon(lambda *a, **k: {"text": " "})
        daemon.start()
        self.assert_kept(daemon.stop())

    def test_an_unwritable_transcript_keeps_the_recording(self):
        daemon = self.daemon(lambda *a, **k: {"text": "Text"})
        daemon.start()
        with mock.patch.object(lt, "write_transcript", side_effect=OSError(28, "No space left on device")):
            self.assert_kept(daemon.stop())

    def test_a_recording_that_cannot_be_moved_stays_where_it_is(self):
        self.dir.write_text("not a folder")
        daemon = self.daemon(lambda *a, **k: {"text": ""})
        daemon.start()
        status = daemon.stop()
        self.assertEqual(Path(FakeRecorder.last.path).read_bytes(), WAV)
        self.assertIn(FakeRecorder.last.path, status["error"])

    def test_two_failures_in_a_row_keep_both_recordings(self):
        daemon = self.daemon(lambda *a, **k: {"text": ""})
        for _ in range(2):
            daemon.start()
            daemon.stop()
        self.assertEqual(len(self.kept()), 2)

    def test_nothing_is_kept_after_success_or_without_audio(self):
        daemon = self.daemon(lambda *a, **k: {"text": "Text"})
        daemon.start()
        self.assertEqual(daemon.stop()["error"], "")
        self.assertEqual(self.kept(), [])
        daemon = self.daemon(lambda *a, **k: {"text": ""})
        daemon.start()
        Path(FakeRecorder.last.path).write_bytes(WAV[:44])
        self.assertEqual(daemon.stop()["error"], "empty transcript")
        self.assertEqual(self.kept(), [])

    def test_a_daemon_shutdown_keeps_a_running_recording(self):
        daemon = self.daemon(lambda *a, **k: {"text": "Text"})
        daemon.start()
        daemon.cleanup()
        self.assertEqual([f.read_bytes() for f in self.kept()], [WAV])

    def test_a_daemon_shutdown_keeps_a_recording_that_is_being_transcribed(self):
        go, entered = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def slow(*_a, **_k):
            entered.set()
            go.wait(10 if STRICT_TIMING else 30)
            return {"text": "Text"}
        daemon = self.daemon(slow)
        daemon.start()
        daemon.stop(background=True)
        self.assertTrue(entered.wait(5 if STRICT_TIMING else 15))
        daemon.cleanup()
        self.assertEqual([f.read_bytes() for f in self.kept()], [WAV])

    def test_system_sound_without_a_monitor_never_records_the_microphone(self):       # MS2-6
        FakeRecorder.last = None
        daemon = self.daemon(lambda *a, **k: {"text": "Text"})
        with mock.patch.object(lt, "system_monitor", return_value=""):
            status = daemon.start(source="system")
        self.assertIsNone(FakeRecorder.last, "a recorder without a device records the default microphone")
        self.assertEqual(status["state"], "idle")
        self.assertTrue(status["error"])

    def test_a_recorder_that_dies_ends_the_recording(self):       # MS2-8
        class Dying(FakeRecorder):
            def start(self):
                self.proc = subprocess.Popen(["sh", "-c", "exit 3"])

            def stop(self, timeout=10):
                return self.proc.wait(timeout)
        with mock.patch.object(lt, "Recorder", Dying):
            daemon = self.daemon(lambda *a, **k: {"text": "Bis hierhin."})
            daemon.start()
            self.assertTrue(wait_until(lambda: daemon.status()["state"] == "idle"), daemon.status())
        status = daemon.status()
        self.assertEqual(status["transcript"], "Bis hierhin.")
        self.assertIn("3", status["error"])


class Clipboard(unittest.TestCase):       # MS2-27
    def copy(self, text, rc=0):
        with tempfile.TemporaryDirectory() as tmp:
            stub = Path(tmp) / "wl-copy"
            stub.write_text(f'#!/bin/sh\n[ $# -eq 0 ] || {{ printf %s "$*" > "{tmp}/args"; exit 1; }}\n'
                            f'cat > "{tmp}/out"\nexit {rc}\n')
            stub.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": tmp + ":" + os.environ["PATH"]}):
                ok = lt.copy_to_clipboard(text)
            out = Path(tmp) / "out"
            return ok, out.read_text() if out.exists() else None

    def test_any_transcript_reaches_the_clipboard(self):
        for text in ("-n test", "Grüße\n", "x" * 200000):
            self.assertEqual(self.copy(text), (True, text))

    def test_a_failed_copy_is_not_reported_as_done(self):
        self.assertFalse(self.copy("Text", rc=1)[0])


# ── MS2-3, MS2-4: Discord ─────────────────────────────────────────────────────

class Discord(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "bin").mkdir()
        self.state = self.dir / "cache" / "macshell-discord-state.json"
        self.state.parent.mkdir()
        self.stub("hyprctl", "echo '[]'")
        self.stub("pgrep", "exit 1")
        self.stub("pw-dump", "echo '[]'")

    def stub(self, name, body):
        path = self.dir / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def wpctl(self, set_rc, muted):
        flag = self.dir / "muted"
        flag.write_text("1" if muted else "0")
        self.stub("wpctl", f'''echo "$*" >> "{self.dir}/calls"
if [ "$1" = set-mute ]; then [ {set_rc} -eq 0 ] && echo "$3" > "{flag}"; exit {set_rc}; fi
[ "$(cat "{flag}")" = 1 ] && echo "Volume: 0.50 [MUTED]" || echo "Volume: 0.50"''')

    def ctl(self, *args):
        env = {"PATH": f"{self.dir}/bin:/usr/bin:/bin", "XDG_CACHE_HOME": str(self.state.parent), "HOME": str(self.dir)}
        out = subprocess.run([sys.executable, "-I", "-B", str(ASSETS / "mac-discord-ctl"), *args], env=env,
                             capture_output=True, text=True, timeout=20).stdout
        return json.loads(out)

    def saved(self):
        return json.loads(self.state.read_text()) if self.state.exists() else {}

    def test_a_failed_mute_is_not_reported_or_remembered_as_muted(self):
        self.wpctl(1, muted=False)
        for cmd in ("toggle-mute", "toggle-deaf"):
            reply = self.ctl(cmd, "1")
            self.assertFalse(reply["ok"], (cmd, reply))
            self.assertFalse(self.saved().get("muted", False), cmd)
            self.assertFalse(self.saved().get("deafened", False), cmd)

    def test_mute_and_deafen_still_work(self):
        self.wpctl(0, muted=False)
        self.assertEqual(self.ctl("toggle-mute", "1"), {"ok": True, "muted": True})
        self.assertEqual(self.ctl("toggle-mute", "0"), {"ok": True, "muted": False})
        self.assertEqual(self.ctl("toggle-deaf", "1"), {"ok": True, "deafened": True})
        self.assertEqual((self.dir / "muted").read_text().strip(), "1")
        self.assertEqual(self.ctl("toggle-deaf", "0"), {"ok": True, "deafened": False})
        self.assertEqual((self.dir / "muted").read_text().strip(), "0")

    def test_deafen_works_without_a_microphone(self):
        self.wpctl(0, muted=False)
        (self.dir / "bin/wpctl").write_text('#!/bin/sh\ncase "$*" in *SOURCE*) exit 1;; esac\necho "Volume: 0.50"\n')
        self.assertEqual(self.ctl("toggle-deaf", "1"), {"ok": True, "deafened": True})

    def test_undeafen_without_a_remembered_state_never_opens_the_microphone(self):
        self.wpctl(0, muted=True)
        self.state.write_text(json.dumps({"muted": True, "deafened": True}))
        self.assertTrue(self.ctl("toggle-deaf", "0")["ok"])
        self.assertEqual((self.dir / "muted").read_text().strip(), "1", "the muted microphone was opened")
        self.assertTrue(self.saved()["muted"])

    # Item 1866: wpctl that is only slow (busy host) is not wpctl that failed
    def slow_wpctl(self, call, rc=0, muted=False):
        self.wpctl(rc, muted=muted)
        path = self.dir / "bin/wpctl"
        body = path.read_text().removeprefix("#!/bin/sh\n")
        self.stub("wpctl", f'case "$*" in {call}) sleep 1.2;; esac\n{body}')

    def mic(self):
        return (self.dir / "muted").read_text().strip()

    def test_a_slow_set_mute_does_not_lose_the_click(self):
        self.slow_wpctl('"set-mute @DEFAULT_AUDIO_SOURCE@"*')
        self.assertEqual(self.ctl("toggle-deaf", "1", "0"), {"ok": True, "deafened": True})
        self.assertEqual(self.mic(), "1", "deafened, but the microphone is open")
        self.assertEqual(self.ctl("toggle-deaf", "0"), {"ok": True, "deafened": False})
        self.assertEqual(self.mic(), "0")

    def test_a_slow_readout_does_not_open_a_muted_microphone(self):
        self.slow_wpctl('"get-volume @DEFAULT_AUDIO_SOURCE@"', muted=True)
        self.state.write_text(json.dumps({"muted": True, "deafened": False}))
        self.assertTrue(self.ctl("toggle-deaf", "1")["ok"])      # queued click: the bar passes no state from before it
        self.assertTrue(self.ctl("toggle-deaf", "0")["ok"])
        self.assertEqual(self.mic(), "1", "the muted microphone was opened")

    def test_a_failed_mute_with_a_slow_readout_is_not_reported_as_muted(self):
        self.slow_wpctl('"get-volume @DEFAULT_AUDIO_SOURCE@"', rc=1)
        self.assertFalse(self.ctl("toggle-mute", "1")["ok"])

    def test_a_state_left_over_from_a_failed_undeafen_does_not_open_the_microphone(self):
        self.wpctl(0, muted=False)
        self.assertTrue(self.ctl("toggle-deaf", "1", "0")["ok"])
        self.wpctl(1, muted=True)
        self.assertFalse(self.ctl("toggle-deaf", "0")["ok"])
        self.wpctl(0, muted=True)                                # muted by the user after that undeafen
        self.assertTrue(self.ctl("toggle-deaf", "1", "1")["ok"])
        self.assertTrue(self.ctl("toggle-deaf", "0")["ok"])
        self.assertEqual(self.mic(), "1", "the muted microphone was opened")

    def test_a_repeated_deafen_keeps_the_microphone_state_from_before_the_first(self):
        self.wpctl(0, muted=False)
        self.assertTrue(self.ctl("toggle-deaf", "1", "0")["ok"])
        self.assertTrue(self.ctl("toggle-deaf", "1", "1")["ok"])  # a restarted bar does not know "deafened" yet
        self.assertTrue(self.ctl("toggle-deaf", "0")["ok"])
        self.assertEqual(self.mic(), "0", "the open microphone stayed muted")

    # the real wpctl without a default device: this message, set-mute exits 3, get-volume exits 0
    def lost_wpctl(self, call, times):
        self.wpctl(0, muted=False)
        body = (self.dir / "bin/wpctl").read_text().removeprefix("#!/bin/sh\n")
        self.stub("wpctl", f'''case "$*" in {call}) if [ "$(cat "{self.dir}/lost" 2>/dev/null | wc -l)" -lt {times} ]; then
echo x >> "{self.dir}/lost"; echo "Translate ID error: '-1' is not a valid ID (returned by default-nodes-api)" >&2
[ "$1" = get-volume ]; exit $(($? * 3)); fi;; esac
{body}''')

    def test_a_click_is_not_lost_when_wpctl_misses_the_default_device_once(self):
        self.lost_wpctl('"set-mute @DEFAULT_AUDIO_SOURCE@"*', 1)
        self.assertEqual(self.ctl("toggle-deaf", "1", "0"), {"ok": True, "deafened": True})
        self.assertEqual(self.mic(), "1", "deafened, but the microphone is open")

    def test_deafen_works_when_the_real_wpctl_finds_no_microphone(self):
        self.lost_wpctl("*SOURCE*", 99)
        self.assertEqual(self.ctl("toggle-deaf", "1"), {"ok": True, "deafened": True})

    def test_a_hung_sound_server_still_ends_with_a_failure(self):
        self.stub("wpctl", "exec sleep 60")
        self.assertFalse(self.ctl("toggle-mute", "1")["ok"])


# ── MS2-5: iPhone keyboard and mouse ──────────────────────────────────────────

class IphoneCapture(unittest.TestCase):
    def test_a_device_unplugged_while_waiting_does_not_block_the_next_take(self):
        class Dev:
            def __init__(self, fd, answers):
                self.fd, self.answers, self.grabbed, self.closed = fd, answers, False, False

            def active_keys(self):
                answer = self.answers.pop(0) if self.answers else []
                if isinstance(answer, OSError):
                    raise answer
                return answer

            def grab(self):
                if self.closed or self.fd == 3:
                    raise OSError(19, "No such device")
                self.grabbed = True

            def ungrab(self):
                self.grabbed = False

            def close(self):
                self.closed = True

        gone = Dev(3, [[28], OSError(19, "No such device")])
        sets, timers = [[gone], [Dev(4, [])]], []
        fw = types.SimpleNamespace(feed=lambda *_: None, release_all=lambda: None)
        cap = hid.Capture(lambda: sets.pop(0), fw, lambda _ms, fn: timers.append(fn), lambda fd, _fn: fd,
                          lambda _h: None, lambda: None, lambda _t: None)
        cap.take()
        timers[0]()
        self.assertTrue(gone.closed)
        self.assertFalse(cap.busy)
        cap.take()
        self.assertTrue(cap.active)


# ── MS2-11: screenshot index ──────────────────────────────────────────────────

class ScreenshotIndex(unittest.TestCase):
    def test_an_unreadable_folder_keeps_its_texts(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "shots"
            folder.mkdir()
            image = folder / "a.png"
            image.write_bytes(b"\x89PNG")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            with mock.patch.dict(os.environ, {"HOME": tmp}), \
                    mock.patch.object(shots, "_screenshot_source_dirs", lambda _f: (None, None, [folder])), \
                    mock.patch.object(shots, "_compute_languages", lambda _db: ""), \
                    mock.patch.object(shots, "_process_media", lambda *a: ("off", 0)):
                shots.ensure_schema(db)
                shots._full_index(db, folder, 0, 0)
                count = lambda: db.execute("SELECT count(*) FROM shots_meta").fetchone()[0]
                self.assertEqual(count(), 1)
                folder.chmod(0)
                try:
                    shots._full_index(db, folder, 0, 0)
                finally:
                    folder.chmod(0o700)
                self.assertEqual(count(), 1, "texts of an unreadable folder were deleted")
                image.unlink()
                shots._full_index(db, folder, 0, 0)
                self.assertEqual(count(), 0)


# ── MS2-22, MS2-23: installer ─────────────────────────────────────────────────

class Installer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.hypr = self.home / ".config" / "hypr"
        self.hypr.mkdir(parents=True)

    def sh(self, script):
        """Runs `script` with every function and variable of install.sh, without its main."""
        lib = self.home / "lib.sh"
        lib.write_text(f"export MACSHELL_INSTALL_LIB_ONLY=1\nset --\nsource '{INSTALL}'\nset +e\n{script}\n")
        env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "XDG_CONFIG_HOME": str(self.home / ".config")}
        return subprocess.run(["bash", str(lib)], env=env, capture_output=True, text=True, timeout=60,
                              stdin=subprocess.DEVNULL)

    def marks(self, *names):
        return self.sh("printf '%s\\n' " + " ".join(f'"${n}"' for n in names)).stdout.splitlines()

    def test_a_block_without_its_end_line_leaves_the_user_config_alone(self):
        begin, end, cbegin, cend = self.marks("MARK_BEGIN", "MARK_END", "CONF_BEGIN", "CONF_END")
        for name, b, e in (("hyprland.lua", begin, end), ("hyprland.conf", cbegin, cend)):
            for body in (f"before\n{b}\nours\nuser line\n", f"{e}\nbefore\n{b}\nours\nuser line\n"):
                for call in ("add_autostart", "remove_hypr_blocks"):
                    for old in self.hypr.iterdir():
                        old.unlink()
                    conf = self.hypr / name
                    conf.write_text(body)
                    out = self.sh(call)
                    self.assertEqual(conf.read_text(), body, (name, call, out.stdout))
                    self.assertIn(name, out.stderr, (name, call))

    def test_a_complete_block_is_still_refreshed_and_removed(self):
        begin, end = self.marks("MARK_BEGIN", "MARK_END")
        conf = self.hypr / "hyprland.lua"
        conf.write_text(f"before\n{begin}\nstale\n{end}\nafter\n")
        self.sh("add_autostart")
        text = conf.read_text()
        self.assertEqual((text.count(begin), text.count(end), "stale" in text), (1, 1, False))
        self.assertTrue("before" in text and "after" in text)
        self.sh("remove_hypr_blocks")
        self.assertNotIn(begin, conf.read_text())
        self.assertIn("after", conf.read_text())

    def test_unreadable_settings_are_not_replaced(self):
        for broken in ('{"dockSize": 64, "pinned": ["a"', '["list"]'):
            conf = self.home / "settings.json"
            conf.write_text(broken)
            out = self.sh(f"json_merge '{conf}' '{{\"x\": 1}}' || echo FAILED")
            self.assertIn("FAILED", out.stdout)
            self.assertEqual(conf.read_text(), broken)

    def test_settings_merge_keeps_links_and_other_keys(self):
        real = self.home / "real.json"
        real.write_text('{"name": "Grün", "x": 0}')
        real.chmod(0o600)
        link = self.home / "settings.json"
        link.symlink_to(real)
        self.sh(f"json_merge '{link}' '{{\"x\": 1}}'")
        self.assertTrue(link.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"name": "Grün", "x": 1})
        self.assertEqual(stat.S_IMODE(real.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
