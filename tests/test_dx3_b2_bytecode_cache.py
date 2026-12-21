"""Shared marshal bytecode cache for the MacShell core loaders."""
from __future__ import annotations

import builtins
import concurrent.futures
import marshal
import os
from pathlib import Path
import stat
import tempfile
import types
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parent.parent
BOOT = ROOT / "MacShell" / "assets" / "_launcher_boot.py"


def load_launcher_boot() -> types.ModuleType:
    module = types.ModuleType("macshell_launcher_boot_test")
    module.__file__ = str(BOOT)
    module.__package__ = None
    source = BOOT.read_bytes()
    exec(compile(source, str(BOOT), "exec"), module.__dict__)
    return module


boot = load_launcher_boot()


class BytecodeCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache_root = self.root / "cache"
        patcher = unittest.mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.cache_root)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.src = self.root / "sample_core.py"
        self.cache_dir = self.cache_root / "macbar" / "pyc"

    def write_source(self, text: str, mtime_ns: int | None = None) -> None:
        self.src.write_text(text, encoding="utf-8")
        if mtime_ns is not None:
            os.utime(self.src, ns=(mtime_ns, mtime_ns))

    def cache_files(self) -> list[Path]:
        return sorted(self.cache_dir.iterdir())

    def test_cold_creates_private_cache_and_warm_hit_uses_marshal_loads(self):
        self.write_source("VALUE = 1\n")
        module = boot.load_core_module("sample_core", str(self.src))
        self.assertEqual(module.VALUE, 1)
        self.assertTrue(self.cache_dir.is_dir())
        self.assertEqual(stat.S_IMODE(os.stat(self.cache_dir).st_mode), 0o700)
        files = self.cache_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].suffix, ".pyc")
        self.assertEqual(stat.S_IMODE(os.stat(files[0]).st_mode), 0o600)
        real_loads = marshal.loads
        with unittest.mock.patch.object(marshal, "loads", wraps=real_loads) as loads, \
                unittest.mock.patch.object(builtins, "compile", side_effect=AssertionError("compiled warm cache")):
            warm = boot.load_core_module("sample_core", str(self.src))
        self.assertEqual(warm.VALUE, 1)
        self.assertEqual(loads.call_count, 1)

    def test_mtime_invalidation_recompiles_and_rewrites_cache(self):
        self.write_source("VALUE = 1\n")
        stamp = os.stat(self.src).st_mtime_ns
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        self.write_source("VALUE = 2\n", stamp + 5_000_000)
        real_compile = builtins.compile
        with unittest.mock.patch.object(builtins, "compile", wraps=real_compile) as compile_spy:
            module = boot.load_core_module("sample_core", str(self.src))
        self.assertEqual(module.VALUE, 2)
        self.assertEqual(compile_spy.call_count, 1)
        with unittest.mock.patch.object(builtins, "compile", side_effect=AssertionError("cache not rewritten")):
            self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 2)
        self.assertEqual(len(self.cache_files()), 1)

    def test_size_invalidation_recompiles(self):
        self.write_source("VALUE = 1\n")
        stamp = os.stat(self.src).st_mtime_ns
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        self.write_source("VALUE = 11\n", stamp)
        with unittest.mock.patch.object(builtins, "compile", wraps=builtins.compile) as compile_spy:
            module = boot.load_core_module("sample_core", str(self.src))
        self.assertEqual(module.VALUE, 11)
        self.assertEqual(compile_spy.call_count, 1)

    def test_same_size_and_mtime_content_change_invalidates_by_source_hash(self):
        self.write_source("VALUE = 1\n")
        stamp = os.stat(self.src).st_mtime_ns
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        self.write_source("VALUE = 9\n", stamp)
        with unittest.mock.patch.object(builtins, "compile", wraps=builtins.compile) as compile_spy:
            module = boot.load_core_module("sample_core", str(self.src))
        self.assertEqual(module.VALUE, 9)
        self.assertEqual(compile_spy.call_count, 1)

    def test_corrupt_and_truncated_cache_fall_back_and_repair(self):
        self.write_source("VALUE = 1\n")
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        cache_file = self.cache_files()[0]
        for damaged in (b"not a bytecode cache", cache_file.read_bytes()[:24],
                        cache_file.read_bytes()[:-7]):
            with self.subTest(damaged=damaged[:16]):
                cache_file.write_bytes(damaged)
                with unittest.mock.patch.object(builtins, "compile", wraps=builtins.compile) as compile_spy:
                    module = boot.load_core_module("sample_core", str(self.src))
                self.assertEqual(module.VALUE, 1)
                self.assertEqual(compile_spy.call_count, 1)
                with unittest.mock.patch.object(builtins, "compile", side_effect=AssertionError("cache not repaired")):
                    self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)

    def test_tampered_payload_digest_falls_back(self):
        self.write_source("VALUE = 1\n")
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        cache_file = self.cache_files()[0]
        raw = bytearray(cache_file.read_bytes())
        raw[-1] ^= 0xFF
        cache_file.write_bytes(bytes(raw))
        with unittest.mock.patch.object(builtins, "compile", wraps=builtins.compile) as compile_spy:
            self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        self.assertEqual(compile_spy.call_count, 1)

    def test_read_only_cache_dir_falls_back_without_crashing(self):
        if os.geteuid() == 0:
            self.skipTest("root bypasses directory write permissions")
        self.write_source("VALUE = 1\n")
        self.cache_dir.mkdir(parents=True, mode=0o700)
        os.chmod(self.cache_dir, 0o500)
        self.addCleanup(lambda: os.chmod(self.cache_dir, 0o700))
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        self.assertEqual(self.cache_files(), [])
        self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)

    def test_permissions_are_tightened_even_with_open_umask(self):
        self.write_source("VALUE = 1\n")
        self.cache_dir.mkdir(parents=True, mode=0o755)
        os.chmod(self.cache_dir, 0o755)
        old_umask = os.umask(0)
        try:
            self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)
        finally:
            os.umask(old_umask)
        self.assertEqual(stat.S_IMODE(os.stat(self.cache_dir).st_mode), 0o700)
        files = self.cache_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(stat.S_IMODE(os.stat(files[0]).st_mode), 0o600)

    def test_parallel_cold_loads_leave_one_atomic_cache_file(self):
        self.write_source("VALUE = 1\n")
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            values = list(pool.map(
                lambda _: boot.load_core_module("sample_core", str(self.src)).VALUE, range(16)))
        self.assertEqual(values, [1] * 16)
        files = self.cache_files()
        self.assertEqual(len(files), 1)
        self.assertFalse(any(f.name.startswith(".tmp-") for f in files))
        with unittest.mock.patch.object(builtins, "compile", side_effect=AssertionError("parallel cache invalid")):
            self.assertEqual(boot.load_core_module("sample_core", str(self.src)).VALUE, 1)

    def test_namespace_mode_preserves_caller_metadata(self):
        self.write_source("NAME = __name__\nFILE = __file__\n")
        namespace = {"__name__": "host_mod", "__file__": "/tmp/host_mod.py", "__package__": None}
        result = boot.load_core_module("sample_core", str(self.src), namespace, filename="/tmp/host_mod.py")
        self.assertIs(result, namespace)
        self.assertEqual(namespace["NAME"], "host_mod")
        self.assertEqual(namespace["FILE"], "/tmp/host_mod.py")


if __name__ == "__main__":
    unittest.main()
