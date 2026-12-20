"""Regression tests for symlink-safe lock files, daemon reaping, and batched inotify SQLite writes."""

from __future__ import annotations

from contextlib import closing, redirect_stderr
import errno
import importlib.util
import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
SHOT = ROOT / "MacShell" / "assets" / "screenshot-search.py"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SHOT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="shot-w3b-")
        self.addCleanup(self._tmp.cleanup)
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.cache = self.t / "cache"
        self.config = self.t / "config"
        self.desktop = self.home / "Desktop"
        self.folder = self.home / "Pictures" / "Screenshots"
        for directory in (self.home, self.cache, self.config, self.desktop, self.folder):
            directory.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_CONFIG_HOME": str(self.config),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MACSHELL_SCREENSHOT_VISION_PORT": "0",
        }
        self.env_patch = unittest.mock.patch.dict(os.environ, self.env, clear=False)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.mod = _load("w3b_shot")
        self.core = self.mod._core()
        self.addCleanup(self.core._close_db_cache)
        self.addCleanup(self.core._close_all_inotify_states)

    def make_victim_and_link(self, link: Path, victim: Path) -> None:
        victim.write_text("do not follow", encoding="utf-8")
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(victim, link)

    def assert_victim_intact(self, victim: Path) -> None:
        self.assertEqual(victim.read_text(encoding="utf-8"), "do not follow")


class SymlinkLockTest(Base):
    def storage(self) -> Path:
        path = self.cache / "macbar" / "screenshot-search"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def test_open_lock_fd_rejects_symlink_and_uses_0600(self):
        lock = self.t / "plain.lock"
        fd = self.core._open_lock_fd(str(lock))
        try:
            info = os.fstat(fd)
            self.assertTrue(stat.S_ISREG(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        finally:
            os.close(fd)
        victim = self.t / "victim.txt"
        link = self.t / "link.lock"
        self.make_victim_and_link(link, victim)
        with self.assertRaises(OSError) as caught:
            self.core._open_lock_fd(str(link))
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        self.assert_victim_intact(victim)

    def test_daemon_connect_lock_rejects_symlink(self):
        sock = self.t / "shot.sock"
        victim = self.t / "victim-connect.txt"
        self.make_victim_and_link(Path(str(sock) + ".lock"), victim)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_DAEMON_SOCKET": str(sock)}):
            with self.assertRaises(OSError) as caught:
                self.core._daemon_connect(timeout=0.05)
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        self.assert_victim_intact(victim)

    def test_daemon_index_request_lock_rejects_symlink(self):
        victim = self.t / "victim-index-request.txt"
        lock = self.storage() / "index.lock"
        self.make_victim_and_link(lock, victim)
        result = self.core._daemon_index_request(
            {"folder": str(self.folder), "port": 0, "rename_since_ms": 0})
        self.assertFalse(result["ok"])
        self.assert_victim_intact(victim)

    def test_serve_bind_lock_rejects_symlink(self):
        sock = self.t / "serve.sock"
        victim = self.t / "victim-serve.txt"
        self.make_victim_and_link(Path(str(sock) + ".bind.lock"), victim)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_DAEMON_SOCKET": str(sock)}):
            with self.assertRaises(OSError) as caught:
                self.core.serve()
        self.assertEqual(caught.exception.errno, errno.ELOOP)
        self.assert_victim_intact(victim)

    def test_cli_index_lock_rejects_symlink(self):
        victim = self.t / "victim-cli.txt"
        lock = self.storage() / "index.lock"
        self.make_victim_and_link(lock, victim)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_DAEMON_SOCKET": str(self.t / "none.sock")}):
            with redirect_stderr(io.StringIO()) as err:
                code = self.core.main_cli(["index", "--folder", str(self.folder)])
        self.assertEqual(code, 1)
        self.assertIn("Too many levels of symbolic links", err.getvalue())
        self.assert_victim_intact(victim)


class SpawnedDaemonReapingTest(Base):
    def test_reap_spawned_daemons_polls_and_drops_finished_handles(self):
        class FakeProc:
            def __init__(self, alive):
                self.alive = alive
                self.polls = 0

            def poll(self):
                self.polls += 1
                return None if self.alive else 0

        dead, alive = FakeProc(False), FakeProc(True)
        self.core._SPAWNED_DAEMONS[:] = [dead, alive]
        self.addCleanup(self.core._SPAWNED_DAEMONS.clear)
        self.core._reap_spawned_daemons()
        self.assertEqual(dead.polls, 1)
        self.assertEqual(self.core._SPAWNED_DAEMONS, [alive])
        alive.alive = False
        self.core._reap_spawned_daemons()
        self.assertEqual(alive.polls, 2)
        self.assertEqual(self.core._SPAWNED_DAEMONS, [])

    def test_daemon_connect_tracks_spawned_process(self):
        sock = self.t / "track.sock"
        spawned = []

        class FakeProc:
            def __init__(self, *_args, **_kwargs):
                self.polls = 0
                spawned.append(self)

            def poll(self):
                self.polls += 1
                return None

        self.core._SPAWNED_DAEMONS.clear()
        self.addCleanup(self.core._SPAWNED_DAEMONS.clear)
        with unittest.mock.patch.dict(os.environ, {"MACSHELL_SCREENSHOT_DAEMON_SOCKET": str(sock)}), \
                unittest.mock.patch.object(self.core._mod("subprocess"), "Popen", FakeProc), \
                unittest.mock.patch.object(self.core.time, "monotonic", side_effect=[0.0, 6.0, 6.0]), \
                unittest.mock.patch.object(self.core, "_reap_spawned_daemons",
                                           wraps=self.core._reap_spawned_daemons) as reap:
            with self.assertRaises(OSError):
                self.core._daemon_connect(timeout=0.01)
        self.assertGreaterEqual(reap.call_count, 1)
        self.assertEqual(len(spawned), 1)
        self.assertEqual(self.core._SPAWNED_DAEMONS, spawned)


class InotifyBatchTest(Base):
    def state(self, watches=None):
        return {
            "watches": watches if watches is not None else {1: str(self.folder)},
            "desktop_dir": str(self.desktop),
            "home_dir": str(self.home),
        }

    def db_path(self) -> Path:
        path = self.cache / "macbar" / "screenshot-search" / "index.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_burst_over_500_files_inserts_updates_and_deletes_in_chunks(self):
        count = 620
        names = [f"Screenshot-burst-{i:04d}.png" for i in range(count)]
        payload = b"\x89PNG\r\n\x1a\n"
        for name in names:
            (self.folder / name).write_bytes(payload)
        events = [(1, self.core._IN_CREATE, name.encode()) for name in names]
        with closing(self.core.open_index_db(self.db_path())) as db:
            self.assertTrue(self.core._apply_inotify_events(db, self.state(), events))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], count)
            before = dict(db.execute("SELECT path, stamp FROM shots_meta").fetchall())
            self.assertEqual(set(before), {str(self.folder / name) for name in names})

            for name in names:
                (self.folder / name).write_bytes(payload + b"modified")
            modify = [(1, self.core._IN_MODIFY, name.encode()) for name in names]
            self.assertTrue(self.core._apply_inotify_events(db, self.state(), modify))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], count)
            after = dict(db.execute("SELECT path, stamp FROM shots_meta").fetchall())
            self.assertEqual(set(after), set(before))
            self.assertTrue(all(after[path] != before[path] for path in before))

            for name in names:
                (self.folder / name).unlink()
            delete = [(1, self.core._IN_DELETE, name.encode()) for name in names]
            self.assertTrue(self.core._apply_inotify_events(db, self.state(), delete))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM shots_meta").fetchone()[0], 0)

    def test_delete_create_modify_order_dedup_and_filters(self):
        a = self.folder / "Screenshot-a.png"
        b = self.folder / "Screenshot-b.png"
        c = self.folder / "Screenshot-c.png"
        a.write_bytes(b"\x89PNG\r\n\x1a\nA")
        b.write_bytes(b"\x89PNG\r\n\x1a\nB")
        ignored_suffix = self.folder / "notes.txt"
        ignored_suffix.write_text("not an image", encoding="utf-8")
        desktop_ignored = self.desktop / "random.png"
        desktop_ignored.write_bytes(b"\x89PNG\r\n\x1a\nR")
        desktop_kept = self.desktop / "Screenshot-desk.png"
        desktop_kept.write_bytes(b"\x89PNG\r\n\x1a\nD")
        watches = {1: str(self.folder), 2: str(self.desktop), 3: str(self.home)}
        with closing(self.core.open_index_db(self.db_path())) as db:
            initial = [
                (1, self.core._IN_CREATE, b"Screenshot-a.png"),
                (1, self.core._IN_CREATE, b"Screenshot-b.png"),
                (1, self.core._IN_CREATE, b"notes.txt"),
                (2, self.core._IN_CREATE, b"random.png"),
                (2, self.core._IN_CREATE, b"Screenshot-desk.png"),
            ]
            self.assertTrue(self.core._apply_inotify_events(db, self.state(watches), initial))
            paths = {row[0] for row in db.execute("SELECT path FROM shots_meta").fetchall()}
            self.assertEqual(paths, {str(a), str(b), str(desktop_kept)})
            old_a_stamp = db.execute("SELECT stamp FROM shots_meta WHERE path=?", (str(a),)).fetchone()[0]

            a.write_bytes(b"\x89PNG\r\n\x1a\nA-changed")
            b.unlink()
            c.write_bytes(b"\x89PNG\r\n\x1a\nC")
            events = [
                (1, self.core._IN_DELETE, b"Screenshot-b.png"),
                (1, self.core._IN_CREATE, b"Screenshot-c.png"),
                (1, self.core._IN_MODIFY, b"Screenshot-a.png"),
                (1, self.core._IN_CREATE, b"Screenshot-c.png"),
                (1, self.core._IN_MODIFY, b"notes.txt"),
                (3, self.core._IN_CREATE, b"home-random.png"),
            ]
            self.assertTrue(self.core._apply_inotify_events(db, self.state(watches), events))
            rows = db.execute("SELECT path, stamp FROM shots_meta ORDER BY path").fetchall()
            self.assertEqual({path for path, _stamp in rows}, {str(a), str(c), str(desktop_kept)})
            self.assertEqual(len(rows), 3)
            new_a_stamp = db.execute("SELECT stamp FROM shots_meta WHERE path=?", (str(a),)).fetchone()[0]
            self.assertNotEqual(new_a_stamp, old_a_stamp)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM shots_meta WHERE path=?", (str(c),)).fetchone()[0], 1)

    def test_unchanged_existing_rows_produce_no_changes(self):
        files = [self.folder / f"Screenshot-u{i}.png" for i in range(40)]
        for path in files:
            path.write_bytes(b"\x89PNG\r\n\x1a\n")
        events = [(1, self.core._IN_MODIFY, path.name.encode()) for path in files]
        with closing(self.core.open_index_db(self.db_path())) as db:
            self.assertTrue(self.core._apply_inotify_events(db, self.state(), events))
            before = db.total_changes
            self.assertTrue(self.core._apply_inotify_events(db, self.state(), events))
            self.assertEqual(db.total_changes, before)


if __name__ == "__main__":
    unittest.main()
