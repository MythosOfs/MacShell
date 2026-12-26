"""Spotlight backend: background start build, heap trim and snapshot cache GC (CPU only, isolated temp dirs)."""
from __future__ import annotations

import io
import marshal
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "MacShell" / "assets"


def _load(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ASSETS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


class _IsolatedEnv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="w5-spot-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = pathlib.Path(self._tmp.name).resolve()
        self.home = self.tmp / "home"
        self.cache = self.tmp / "cache"
        self.home.mkdir()
        self.cache.mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache)})
        env.start()
        self.addCleanup(env.stop)
        self.ss = _load("spotlight_search_core")
        self.pc = _load("spotlight_providers_core")


class StartupBuildTests(_IsolatedEnv):
    def _run_client(self):
        r, w = os.pipe()
        os.close(w)
        fake_in = mock.Mock()
        fake_in.fileno.return_value = r
        self.addCleanup(os.close, r)
        with mock.patch.object(sys, "stdin", fake_in), mock.patch.object(sys, "stdout", io.StringIO()):
            return self.ss.client_loop()

    def test_client_loop_starts_home_build_in_background(self):
        with mock.patch.object(self.ss, "_start_index_build") as start:
            self.assertEqual(self._run_client(), 0)
        start.assert_called_once_with(str(self.home))

    def test_first_query_does_not_block_on_running_build(self):
        (self.home / "note.txt").write_text("x\n")
        ss = self.ss
        ss._INDEX_ENABLED = True
        ss._INDEX_LOCK = threading.Lock()
        self.addCleanup(setattr, ss, "_INDEX_ENABLED", False)
        self.assertLessEqual(ss.INDEX_BUILD_WAIT, 0.08)
        release = threading.Event()
        orig = ss._build_root_index
        started = threading.Event()

        def slow(root):
            started.set()
            release.wait(5.0)
            return orig(root)

        with mock.patch.object(ss, "_build_root_index", side_effect=slow):
            ev = ss._start_index_build(str(self.home))
            self.assertTrue(started.wait(1.0))
            t0 = time.monotonic()
            hits = ss.search_files("note", str(self.home), 5)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 3.0, "search must not wait for the blocked build")
            if STRICT_TIMING:
                self.assertLess(elapsed, 0.5)
            self.assertTrue(any(h["path"].endswith("note.txt") for h in hits), hits)
            release.set()
            self.assertTrue(ev.wait(3.0))

    def test_fresh_build_warms_entry_trigrams(self):
        (self.home / "alpha.txt").write_text("a\n")
        ss = self.ss
        ss._INDEX_ENABLED = True
        ss._INDEX_STOP = False
        ss._INDEX_LOCK = threading.Lock()
        self.addCleanup(setattr, ss, "_INDEX_ENABLED", False)
        self.addCleanup(ss._close_all_root_indexes)
        self.addCleanup(setattr, ss, "_INDEX_STOP", True)
        ev = ss._start_index_build(str(self.home))
        self.assertTrue(ev.wait(5.0))
        idx = ss._ROOT_INDEXES[str(self.home)]
        deadline = time.monotonic() + 3.0
        while idx.get("entry_trigrams") is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(idx.get("entry_trigrams"))

    def test_close_while_warm_thread_starts_never_joins_an_unstarted_thread(self):
        # The startup build warms trigrams while a quick "quit" closes the index: the close must never see
        # the warm thread before it was started (RuntimeError "cannot join thread before it is started", exit 1).
        ss = self.ss
        ss._INDEX_STOP = False
        self.addCleanup(setattr, ss, "_INDEX_STOP", True)
        idx = {"entries": [], "entry_version": 0}
        real_start = threading.Thread.start

        def close_then_start(thread):
            if thread.name == "spotlight-entry-trigrams":
                ss._stop_entry_trigram_warm(idx)
            real_start(thread)

        with mock.patch.object(threading.Thread, "start", close_then_start):
            ss._start_entry_trigram_warm(idx)
        idx["_warm_thread"].join(2.0)
        self.assertFalse(idx["_warm_thread"].is_alive())


class TrimHeapTests(_IsolatedEnv):
    def test_trim_is_safe_without_libc(self):
        for mod in (self.ss, self.pc):
            mod._trim_heap()
            with mock.patch("ctypes.CDLL", side_effect=OSError("no libc")):
                mod._trim_heap()
            fake = mock.Mock()
            del fake.malloc_trim
            with mock.patch("ctypes.CDLL", return_value=fake):
                mod._trim_heap()


class SnapshotGcTests(_IsolatedEnv):
    def _snap(self, mod, directory, name, head, age_days=0.0, size=0):
        payload = marshal.dumps((head, 1, 2), 4)
        data = mod._SNAP_HEADER.pack(mod._SNAP_MAGIC, mod._SNAP_VERSION, 0, len(payload)) + payload
        path = pathlib.Path(directory) / name
        path.write_bytes(data + b"\0" * size)
        t = time.time() - age_days * 86400
        os.utime(path, (t, t))
        return path

    def test_gc_removes_old_orphaned_and_over_cap_but_keeps_current(self):
        for mod, head_for in ((self.ss, lambda p: str(p)), (self.pc, lambda p: (str(p),))):
            d = self.tmp / ("snaps-" + mod.__name__)
            d.mkdir()
            live = self.tmp / ("live-" + mod.__name__)
            live.mkdir()
            fresh = self._snap(mod, d, "fresh.snap", head_for(live))
            old = self._snap(mod, d, "old.snap", head_for(live), age_days=15)
            orphan = self._snap(mod, d, "orphan.snap", head_for(self.tmp / "gone-root"))
            current = self._snap(mod, d, "current.snap", head_for(self.tmp / "gone-root"))
            other = d / "notes.txt"
            other.write_text("keep")
            mod._snapshot_gc(str(d), str(current))
            self.assertTrue(fresh.exists())
            self.assertFalse(old.exists())
            self.assertFalse(orphan.exists())
            self.assertTrue(current.exists(), "the snapshot just written is never removed")
            self.assertTrue(other.exists())

            with mock.patch.object(mod._index_core(), "SNAP_CACHE_CAP_BYTES", 5000):
                a = self._snap(mod, d, "a.snap", head_for(live), age_days=3, size=3000)
                b = self._snap(mod, d, "b.snap", head_for(live), age_days=2, size=3000)
                mod._snapshot_gc(str(d), str(current))
            self.assertFalse(a.exists(), "oldest file goes first")
            self.assertTrue(b.exists(), "newer file survives once the cap is met")
            self.assertTrue(current.exists())
            total = sum(p.stat().st_size for p in d.glob("*.snap"))
            self.assertLessEqual(total, 5000)

    def test_gc_does_not_follow_symlinks(self):
        for mod in (self.ss, self.pc):
            d = self.tmp / ("sym-" + mod.__name__)
            d.mkdir()
            outside = self.tmp / ("outside-" + mod.__name__)
            outside.mkdir()
            target = self._snap(mod, outside, "victim.snap", str(self.tmp / "gone"), age_days=30)
            link = d / "link.snap"
            link.symlink_to(target)
            keep = self._snap(mod, d, "keep.snap", str(self.tmp))
            mod._snapshot_gc(str(d), str(keep))
            self.assertTrue(target.exists())
            self.assertTrue(link.is_symlink())

    def test_head_decoder_survives_corrupt_and_special_files(self):
        for mod in (self.ss, self.pc):
            d = self.tmp / ("bad-" + mod.__name__)
            d.mkdir()
            hdr = mod._SNAP_HEADER.pack(mod._SNAP_MAGIC, mod._SNAP_VERSION, 0, 0)
            bodies = [b"", b"\x29", b"\x28", b"\x28\x01\x00", b"\x29\x01", b"\x29\x01\x75\x04\x00\x00\x00\xff\xfe\xfd\xfc",
                      b"\x29\x01\x7a", b"\x28\xff\xff\xff\xff\x7a\x01a", b"\x29\x02\x7a\x01a", b"junk"]
            paths = []
            for n, body in enumerate(bodies):
                p = d / f"c{n}.snap"
                p.write_bytes(hdr + body)
                paths.append(p)
            for p in paths:
                mod._snapshot_marshal_head_paths(str(p))
            fifo = d / "fifo.snap"
            os.mkfifo(fifo)
            link = d / "link.snap"
            link.symlink_to(paths[0])
            keep = d / "keep.snap"
            keep.write_bytes(hdr)
            done = []
            t = threading.Thread(target=lambda: (mod._snapshot_gc(str(d), str(keep)), done.append(1)), daemon=True)
            t.start()
            t.join(3.0)
            self.assertTrue(done, "gc hung on a FIFO")
            self.assertIsNone(mod._snapshot_marshal_head_paths(str(fifo)))
            self.assertIsNone(mod._snapshot_marshal_head_paths(str(link)))
            self.assertTrue(link.is_symlink() and paths[0].exists())

    def test_gc_cleans_foreign_core_snapshots(self):
        orphan = self._snap(self.ss, self.tmp, "x.snap", str(self.tmp / "gone"))
        self.assertEqual(self.pc._snapshot_marshal_head_paths(str(orphan)), [str(self.tmp / "gone")])
        theirs = self._snap(self.pc, self.tmp, "y.snap", (str(self.tmp / "gone"),))
        self.assertEqual(self.ss._snapshot_marshal_head_paths(str(theirs)), [str(self.tmp / "gone")])

    def test_gc_survives_file_vanishing_during_scan(self):
        d = self.tmp / "vanish"
        d.mkdir()
        keep = self._snap(self.ss, d, "keep.snap", str(self.tmp))
        gone = self._snap(self.ss, d, "gone.snap", str(self.tmp))
        real_scandir = os.scandir

        def racing(path):
            it = real_scandir(path)
            os.unlink(gone)
            return it

        other = self._snap(self.ss, d, "other.snap", str(self.tmp / "missing"))
        with mock.patch.object(self.ss.os, "scandir", side_effect=racing):
            self.ss._snapshot_gc(str(d), str(keep))
        self.assertTrue(keep.exists())
        self.assertFalse(other.exists(), "later entries are still processed")

    def test_save_triggers_gc_and_survives_gc_failure(self):
        d = pathlib.Path(self.cache) / "macshell" / "spotlight"
        d.mkdir(parents=True)
        orphan = self._snap(self.ss, d, "search-orphan.snap", str(self.tmp / "gone"))
        (self.home / "f.txt").write_text("hello\n")
        idx = self.ss._build_root_index(str(self.home))
        self.addCleanup(self.ss._close_root_inotify, idx)
        self.assertFalse(orphan.exists())
        self.assertTrue(list(d.glob("search-*.snap")))
        with mock.patch.object(self.ss.os, "scandir", side_effect=OSError("boom")):
            self.ss._snapshot_gc(str(d), "x")


if __name__ == "__main__":
    unittest.main()
