"""Item 746: open P2 findings of the item 731 audit that a user notices.

MS2-7 the recorder outlived a killed daemon, MS2-9 the daemon stopped answering while it stopped a recorder or typed,
MS2-10 broken images held up the image descriptions, MS2-13 folders beyond the inotify limit kept an old index,
MS2-14 a search waited for the embedding server to start, MS2-20 a rolled-back update stayed noted as installed.
Everything runs in temporary directories with stubs.
"""
import importlib.machinery
import importlib.util
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from strict_timing import STRICT_TIMING

ASSETS = Path(__file__).resolve().parents[1] / "MacShell" / "assets"
STATUS_ANSWER_TIMEOUT_S = 1.0 if STRICT_TIMING else 5.0
SEARCH_ANSWER_TIMEOUT_S = 1.0 if STRICT_TIMING else 5.0


def load(name, file):
    loader = importlib.machinery.SourceFileLoader(name, str(ASSETS / file))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module
    loader.exec_module(module)
    return module


lt = load("item746_transcribe", "live_transcribe_core.py")
shots = load("item746_shots", "screenshot_search_core.py")
sem = load("item746_semantic", "semantic_search_core.py")


def wait_until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class RecorderLifetime(unittest.TestCase):       # MS2-7
    OWNER = """
import importlib.util, os, sys, threading, time
spec = importlib.util.spec_from_file_location("core", sys.argv[1]); lt = importlib.util.module_from_spec(spec)
sys.modules["core"] = lt; spec.loader.exec_module(lt)
rec = lt.Recorder("mic"); rec.cmd = ["sleep", "60"]
t = threading.Thread(target=rec.start); t.start(); t.join()      # the daemon starts it from a request thread that ends
time.sleep(0.3)
print(rec.proc.pid, rec.proc.poll(), rec.tmpdir, flush=True)
time.sleep(60)
"""

    def test_the_recorder_ends_with_a_killed_daemon_but_not_with_the_request(self):
        owner = subprocess.Popen([sys.executable, "-c", self.OWNER, str(ASSETS / "live_transcribe_core.py")],
                                 stdout=subprocess.PIPE, text=True)
        pid, code, tmpdir = owner.stdout.readline().split(maxsplit=2)
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", tmpdir.strip()], check=False))
        self.addCleanup(owner.stdout.close)
        self.addCleanup(lambda: running(int(pid)) and os.kill(int(pid), signal.SIGKILL))
        self.assertEqual(code, "None", "the recorder ended with the thread that started it")
        self.assertTrue(running(int(pid)))
        owner.kill()
        owner.wait()
        self.assertTrue(wait_until(lambda: not running(int(pid))), "the recorder still runs without its daemon")

    def test_a_missing_recorder_is_still_reported(self):
        rec = lt.Recorder("mic")
        self.addCleanup(rec.cleanup)
        rec.cmd = ["/nonexistent/recorder"]
        with self.assertRaises(OSError):
            rec.start()


class DaemonAnswers(unittest.TestCase):       # MS2-9
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="item746-")
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", self.dir], check=False))
        self.go = threading.Event()
        self.addCleanup(self.go.set)
        go = self.go

        class SlowRecorder:
            tmpdir = self.dir
            path = os.path.join(self.dir, "recording.wav")
            proc = None
            slow = False

            def __init__(self, *_a, **_k): pass
            def start(self): Path(self.path).write_bytes(b"RIFF" + b"\0" * 400)
            def seconds(self): return 3
            def stop(self, timeout=10.0):
                if type(self).slow:
                    go.wait(10)
                return 0
            def cleanup(self): pass

        self.Recorder = SlowRecorder
        avail = {"available": True, "bin": "/bin/true", "model": "/m", "summaryAvailable": False, "summaryBin": "",
                 "summaryModel": "", "nanoModel": ""}
        for name, value in (("TRANSCRIPT_DIR", self.dir), ("Recorder", SlowRecorder), ("availability", lambda: avail),
                            ("_spawn_summary_prewarm", lambda: None)):
            p = mock.patch.object(lt, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.daemon = lt.Daemon(transcribe=lambda *a, **k: {"text": "hallo"}, use_worker=False, streaming=False)

    def answers(self):
        t = time.monotonic()
        got = []
        th = threading.Thread(target=lambda: got.append(self.daemon.status()), daemon=True)
        th.start()
        th.join(STATUS_ANSWER_TIMEOUT_S)
        self.assertTrue(got, "status did not answer within a second")
        return got[0], time.monotonic() - t

    def test_status_answers_while_the_recorder_stops(self):
        self.Recorder.slow = True
        self.daemon.start(source="mic")
        threading.Thread(target=lambda: self.daemon.stop(background=True), daemon=True).start()
        time.sleep(0.1)
        self.assertEqual(self.answers()[0]["state"], "transcribing")
        self.go.set()
        self.assertTrue(wait_until(lambda: self.daemon.status()["state"] == "idle"))
        self.assertEqual(self.daemon.status()["transcript"], "hallo")

    def test_status_answers_while_dictation_is_typed(self):
        typing = threading.Event()

        def slow_paste(_text):
            typing.set()
            self.go.wait(10)

        with mock.patch.object(lt, "copy_to_clipboard", lambda _t: True), mock.patch.object(lt, "paste_text", slow_paste):
            self.daemon.start(source="mic", mode="dictation", auto_paste=True)
            threading.Thread(target=lambda: self.daemon.stop(background=True), daemon=True).start()
            self.assertTrue(typing.wait(5))
            self.assertEqual(self.answers()[0]["transcript"], "hallo")
            self.go.set()
            self.assertTrue(wait_until(lambda: self.daemon.status()["state"] == "idle"))


class SearchDuringEmbeddingStart(unittest.TestCase):       # MS2-14
    def test_a_search_does_not_wait_for_the_server(self):
        release, started = threading.Event(), threading.Event()

        def slow_start():
            started.set()
            release.wait(10)
            return ""

        with mock.patch.object(sem, "_start_local_embedding_locked", slow_start), \
                mock.patch.dict(os.environ, {"MACSHELL_EMBED_URL": ""}):
            th = threading.Thread(target=lambda: sem.embedding_url(start_local=True), daemon=True)
            th.start()
            self.assertTrue(started.wait(5))
            box = []
            asker = threading.Thread(target=lambda: box.append(sem.embedding_url(start_local=False)), daemon=True)
            asker.start()
            asker.join(SEARCH_ANSWER_TIMEOUT_S)
            answered = list(box)
            release.set()
            th.join(5)
            asker.join(5)
        self.assertEqual(answered, [("", "")], "the search waited for the starting server")


class VisionQueue(unittest.TestCase):       # MS2-10
    def test_broken_answers_do_not_hold_up_the_other_images(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        shots.ensure_schema(db)
        with db:
            for i in range(9):
                db.execute("INSERT INTO shots_meta(path, name, stamp, modified) VALUES (?, ?, 's', ?)",
                           (f"/x/{i}.png", f"{i}.png", i))

        def describe(data, *_a, **_k):
            if data != b"/x/0.png":
                raise ValueError("no JSON")
            return ("Titel", "Text", "tag")

        with mock.patch.object(shots, "_port_owned_by_current_uid", lambda _p: True), \
                mock.patch.object(shots, "read_image", lambda path, _s: path.encode()), \
                mock.patch.object(shots, "read_window_xattrs", lambda _p: ("", "")), \
                mock.patch.object(shots, "rename_capture", lambda path, stamp, *_a: (path, stamp)), \
                mock.patch.object(shots, "describe", describe):
            for _ in range(6):
                pending = shots._process_media(db, 1, 0, "")[1]
        self.assertEqual(db.execute("SELECT title FROM shots_meta WHERE path='/x/0.png'").fetchone()[0], "Titel")
        self.assertFalse(pending, "given-up images keep the indexer awake")


class FoldersBeyondTheWatchLimit(unittest.TestCase):       # MS2-13
    def test_a_change_in_an_unwatched_folder_is_found(self):
        with tempfile.TemporaryDirectory(prefix="item746-") as home:
            folder = Path(home, "Documents", "projekt")
            folder.mkdir(parents=True)
            Path(home, "Documents", "a.md").write_text("eins")
            Path(folder, "b.md").write_text("alt")
            real = sem._inotify_watch
            limited = lambda fd, path, mask: -1 if path == str(folder) else real(fd, path, mask)      # ENOSPC
            with mock.patch.object(sem, "_inotify_watch", limited), \
                    mock.patch.object(sem, "configured_dirs", lambda: [str(folder.parent)]):
                self.assertIn("alt", " ".join(str(d) for d in sem.file_documents()))
                Path(folder, "b.md").write_text("ganz neu")
                self.assertIn("ganz neu", " ".join(str(d) for d in sem.file_documents()))


class RolledBackUpdate(unittest.TestCase):       # MS2-20
    def test_state_and_keybinds_belong_to_the_version_that_runs_again(self):
        with tempfile.TemporaryDirectory(prefix="item746-") as home:
            script = (f"export MACSHELL_INSTALL_LIB_ONLY=1 HOME='{home}' XDG_DATA_HOME='{home}/data' XDG_CONFIG_HOME='{home}/cfg'\n"
                      f"set --\nsource '{ASSETS.parents[1] / 'install.sh'}'\nset +e\n"
                      'mkdir -p "$STATE_DIR"; printf "installed=alt\\nchannel=branch\\n" > "$STATE_DIR/state.env"\n'
                      "RESOLVED_ID=kaputt; RESOLVED_TYPE=branch; BACKUP_TS=20260101-000000\n"
                      'mkdir -p "$HYPR_DIR"; echo "-- alte Tasten" > "$HYPR_DIR/macshell.lua"; write_macshell_lua > /dev/null\n'
                      'grep -c "alte Tasten" "$HYPR_DIR/macshell.lua"\n'
                      "write_state; state_get installed; update_rollback; cat \"$STATE_DIR/state.env\" \"$HYPR_DIR/macshell.lua\"\n")
            env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": home, "LC_ALL": "C"}
            out = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=60,
                                 stdin=subprocess.DEVNULL)
            self.assertEqual(out.stdout.split(), ["0", "kaputt", "installed=alt", "channel=branch", "--", "alte", "Tasten"], out.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
