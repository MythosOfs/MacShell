"""Item 2224: Spotlight search client cold-start keeps entry trigrams in the snapshot and reuses compiled core bytecode."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
SEARCH_PY = ASSETS / "spotlight-search.py"
SEARCH_CORE = ASSETS / "spotlight_search_core.py"


def _load(name: str, path: pathlib.Path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class SnapshotEntryTrigramTest(unittest.TestCase):
    def test_cold_snapshot_reload_serves_name_query_without_rebuilding_trigrams(self) -> None:
        with tempfile.TemporaryDirectory(prefix="item2224-snap-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(300):
                (docs / f"doc_{i:03d}_report.txt").write_text(f"body tok{i:03d}x\n", encoding="utf-8")
            env = {"HOME": str(base), "XDG_CACHE_HOME": str(base / "cache")}
            with mock.patch.dict(os.environ, env, clear=False):
                ss = _load("ss_item2224_snap", SEARCH_CORE)
                self.addCleanup(ss._close_all_root_indexes)
                ss._INDEX_STOP = False
                ss._INDEX_LOCK = threading.Lock()
                ss._INDEX_ENABLED = True
                ev = ss._start_index_build(str(base))
                self.assertTrue(ev is not None)
                self.assertTrue(ev.wait(10.0))
                idx = ss._ROOT_INDEXES[str(base)]
                self.assertIsNotNone(idx.get("entry_trigrams"))
                ss._close_root_inotify(idx)
                calls = [0]
                orig = ss._index_name_trigrams

                def spy(*args):
                    calls[0] += 1
                    return orig(*args)

                with mock.patch.object(ss, "_index_name_trigrams", side_effect=spy), \
                        mock.patch.object(ss, "_start_entry_trigram_warm", lambda idx: None):
                    reloaded = ss._build_root_index(str(base))
                try:
                    self.assertEqual(calls[0], 0)
                    self.assertIsNotNone(reloaded.get("entry_trigrams"))
                    with mock.patch.object(ss, "_index_name_trigrams", side_effect=spy):
                        hits = ss._search_indexed(reloaded, "report", "report", 10)
                    self.assertEqual(calls[0], 0)
                    self.assertEqual(len(hits), 10)
                    self.assertTrue(all("report" in h["path"] for h in hits))
                finally:
                    ss._close_root_inotify(reloaded)


class LauncherBytecodeCacheTest(unittest.TestCase):
    def test_client_uses_cached_core_bytecode_without_reading_source(self) -> None:
        import shutil
        with tempfile.TemporaryDirectory(prefix="item2224-pyc-", dir="/tmp") as td:
            assets = pathlib.Path(td) / "assets"
            assets.mkdir()
            launcher = assets / "spotlight-search.py"
            core = assets / "spotlight_search_core.py"
            shutil.copyfile(SEARCH_PY, launcher)
            shutil.copyfile(SEARCH_CORE, core)
            shutil.copyfile(SEARCH_PY.with_name("_launcher_boot.py"), assets / "_launcher_boot.py")
            env = {k: v for k, v in os.environ.items() if not k.startswith("MACSHELL_")}
            env.update({"HOME": td, "XDG_CACHE_HOME": str(pathlib.Path(td) / "cache"),
                        "PYTHONDONTWRITEBYTECODE": "1"})

            def ping():
                proc = subprocess.run(
                    [sys.executable, "-S", "-I", "-B", str(launcher), "client"],
                    input='{"id":1,"op":"ping"}\n', text=True, capture_output=True,
                    env=env, timeout=30, cwd=td)
                return proc

            first = ping()
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn('"op":"ping"', first.stdout)
            cache_dir = pathlib.Path(td) / "cache" / "macshell" / "spotlight"
            self.assertTrue(list(cache_dir.glob("core-*.pyc")), "core bytecode cache missing")

            st = core.stat()
            poison = b"raise ImportError('source-read')\n"
            core.write_bytes(poison + b"#" * (st.st_size - len(poison)))
            os.utime(core, ns=(st.st_atime_ns, st.st_mtime_ns))
            second = ping()
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn('"op":"ping"', second.stdout)
            self.assertNotIn("source-read", second.stderr)


if __name__ == "__main__":
    unittest.main()
