"""AI4-Wave 2 tests: compact array('I') trigram postings, real RAM accounting, over_cap cleanup (AI4-BUG-006),
inotify fallback rate-limiting (AI4-BUG-007), <10 ms thin-client cold-start (AI4-PERF-002),
bounded NDJSON buffers (AI4-BUG-011), and 0-Hz idle wakeups (AI4-PERF-006).

100% isolated, CPU-only, temporary directories only.
"""
from __future__ import annotations

import array
import importlib.util
import json
import os
import pathlib
import random
import select
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from strict_timing import STRICT_TIMING
from daemon_ready import wait_ready

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROVIDERS_PY = ROOT / "MacShell" / "assets" / "spotlight-providers.py"
SEARCH_PY = ROOT / "MacShell" / "assets" / "spotlight-search.py"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(mod)
    return mod


def _rss_mib() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        pass
    return 0.0


# Deterministic synthetic vocabulary (Cross-Audit #1): no dependency on scanning MacShell/*.qml.
# Realistic code/desktop terms so the 4,000-doc scale corpus stays representative (~10 MiB) and
# the test no longer puts QML edits on an ~12 s critical path.
_REALISTIC_VOCAB = (
    "acceleration", "account", "activate", "address", "administration", "afternoon", "annotation", "appearance",
    "architecture", "argument", "artifact", "attachment", "attribute", "authorization", "background", "balance",
    "battery", "benchmark", "bookmark", "borderless", "brightness", "browser", "buffer", "button",
    "callback", "campaign", "capacity", "category", "challenge", "character", "clipboard", "cluster",
    "color", "command", "communication", "compatibility", "component", "computer", "configuration", "connection",
    "constraint", "content", "continue", "control", "coordinate", "correction", "counter", "creative",
    "critical", "current", "customization", "database", "debugger", "decision", "decoration", "default",
    "delegate", "dependency", "description", "destination", "developer", "device", "dialog", "difference",
    "directory", "disconnect", "display", "distribution", "documentation", "dragging", "dynamic", "editor",
    "element", "empty", "encoding", "endpoint", "engine", "equalizer", "estimation", "exception",
    "exercise", "expansion", "experiment", "expression", "external", "factory", "fallback", "feedback",
    "filename", "final", "fingerprint", "firmware", "focus", "foreground", "formula", "frequency",
    "gallery", "gesture", "graphics", "guidance", "hardware", "height", "highlight", "holiday",
    "horizontal", "hotkey", "identity", "image", "import", "incoming", "index", "infinite",
    "infrastructure", "injection", "input", "installation", "instruction", "integration", "interaction", "internal",
    "interval", "inventory", "invocation", "iteration", "keyboard", "keyword", "launcher", "library",
    "lifecycle", "limitation", "listing", "location", "logging", "lookup", "maintenance", "mapping",
    "marker", "matching", "maximum", "mechanism", "memory", "message", "method", "microphone",
    "millisecond", "mirror", "modifier", "monitoring", "movement", "namespace", "network", "number",
    "observation", "offset", "online", "operation", "optimization", "organization", "original", "overlay",
    "package", "pagination", "parent", "partition", "pasteboard", "path", "pause", "pending",
    "permission", "personal", "physical", "picture", "pixel", "placement", "player", "plugin",
    "policy", "position", "prefix", "preparation", "preview", "privacy", "probability", "process",
    "production", "program", "project", "prompt", "protocol", "provisioning", "publication", "purchase",
    "quantity", "queue", "random", "ranking", "ratio", "readability", "reboot", "recognition",
    "recording", "rectangle", "reduction", "refresh", "register", "regular", "release", "reminder",
    "rendering", "repeat", "reply", "report", "requirement", "reset", "resolution", "response",
    "restore", "result", "retention", "reveal", "reward", "routine", "runtime", "samples",
    "saturation", "scaling", "schedule", "science", "script", "search", "security", "selector",
    "sensor", "serialization", "service", "setting", "shader", "sharing", "sidebar", "signature",
    "simulation", "single", "skipping", "snapshot", "software", "sorted", "spacing", "speaker",
    "specification", "speed", "spinner", "sponsor", "stack", "startup", "static", "status",
    "stream", "stretch", "structure", "subscription", "suggestion", "sunrise", "supervisor", "surface",
    "symbol", "syntax", "system", "tagging", "task", "template", "terminal", "texture",
    "thinking", "thumbnail", "timeout", "timezone", "toolbar", "tracking", "trailing", "transcript",
    "transform", "translation", "transport", "trimming", "truncation", "typography", "understanding", "unique",
    "unlock", "upgrade", "upside", "usage", "validation", "variable", "vector", "vendor",
    "version", "visibility", "visual", "voucher", "walkthrough", "watchdog", "weather", "website",
    "welcome", "window", "workspace", "wrapper", "zoom",
)

def _build_realistic_vocab() -> list[str]:
    return list(_REALISTIC_VOCAB)

def _populate_4k_corpus(base: pathlib.Path, *, count: int = 4000) -> tuple[pathlib.Path, int]:
    docs = base / "Documents"
    docs.mkdir(parents=True, exist_ok=True)
    vocab = _build_realistic_vocab()
    rng = random.Random(20261219)
    raw_total = 0
    for i in range(count):
        sub = docs / f"dir_{i // 100:02d}"
        sub.mkdir(exist_ok=True)
        chosen = [rng.choice(vocab) for _ in range(280)]
        body = f"# Note {i}\n" + " ".join(chosen) + "\n"
        if i == 2345:
            body += "ai4_wave2_unique_marker_2345\n"
        data = body.encode("utf-8")
        (sub / f"doc_{i:04d}.md").write_bytes(data)
        raw_total += len(data)
    return docs, raw_total


def _is_strictly_sorted(arr: array.array) -> bool:
    return all(arr[i] < arr[i + 1] for i in range(len(arr) - 1))


def _measure_cold_start(script: pathlib.Path, n: int = 15) -> tuple[float, float, float]:
    samples: list[float] = []
    for _ in range(n):
        t0 = time.perf_counter()
        with subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(script), "client"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                ready = proc.stdout.readline()
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if json.loads(ready) != {"type": "ready"}:
                    raise AssertionError(f"unexpected ready line from {script.name}: {ready!r}")
                samples.append(dt_ms)
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.wait(timeout=5)
    s = sorted(samples)
    p95 = s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]
    return statistics.median(s), p95, s[0]


def _wait_until(pred, timeout: float = 3.0, step: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


class CompactTrigramScaleTests(unittest.TestCase):
    """AI4-PERF-003: sorted array('I') postings, <60 MiB trigram RAM on 4k files, real RAM accounting."""

    def test_4k_compact_trigrams_and_real_ram_accounting_providers_and_search(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-4k-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs, raw_total = _populate_4k_corpus(base, count=4000)

            # 1. spotlight-providers.py (run in clean child for accurate VmRSS delta)
            probe_code = """
import array, importlib.util, json, os, sys, time
from unittest import mock

def rss_mib():
    for ln in open('/proc/self/status', encoding='utf-8'):
        if ln.startswith('VmRSS:'):
            return int(ln.split()[1]) / 1024.0
    return 0.0

spec = importlib.util.spec_from_file_location('sp_4k', sys.argv[1])
sp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sp)
docs = sys.argv[2]
r0 = rss_mib()
t0 = time.perf_counter()
st = sp._build_content_index((docs,))
build_ms = (time.perf_counter() - t0) * 1000.0
r1 = rss_mib()
tg = st['trigrams']
actual_tg = sys.getsizeof(tg) + sum(sys.getsizeof(k) + sys.getsizeof(v) for k, v in tg.items())
actual_txt = sum(sys.getsizeof(e[3]) + (0 if e[4] is e[3] else sys.getsizeof(e[4])) for e in st['files'] if e is not None)
all_arr = all(isinstance(v, array.array) and v.typecode == 'I' for v in tg.values())
sample_keys = list(tg.keys())[:25]
all_sorted = all(all(tg[k][i] < tg[k][i + 1] for i in range(len(tg[k]) - 1)) for k in sample_keys)
sp._install_content_state((docs,), st)
with mock.patch.dict(os.environ, {'MACSHELL_SPOTLIGHT_CONTENT_DIRS': docs}, clear=False):
    hits = sp.search('ai4_wave2_unique_marker_2345', ['content'])
    assert len(hits) == 1 and hits[0]['title'] == 'doc_2345.md', hits
sp._close_caches()
print(json.dumps({
    'files': len(st['path_to_idx']),
    'over_cap': st['over_cap'],
    'all_array_I': all_arr,
    'all_sorted': all_sorted,
    'unique_trigrams': len(tg),
    'postings': st['posting_count'],
    'actual_trigram_mib': actual_tg / 1048576.0,
    'actual_text_mib': actual_txt / 1048576.0,
    'accounted_ram_mib': st['ram_bytes'] / 1048576.0,
    'rss_delta_mib': r1 - r0,
    'build_ms': build_ms,
}))
"""
            r = subprocess.run(
                [sys.executable, "-S", "-I", "-B", "-c", probe_code, str(PROVIDERS_PY), str(docs.resolve())],
                capture_output=True, text=True, check=True, timeout=60,
            )
            stats = json.loads(r.stdout.strip())
            print("\nAI4-WAVE2-4K-PROVIDERS:", json.dumps(stats, indent=2), flush=True)
            self.assertEqual(stats["files"], 4000)
            self.assertFalse(stats["over_cap"])
            self.assertTrue(stats["all_array_I"])
            self.assertTrue(stats["all_sorted"])
            self.assertLess(stats["actual_trigram_mib"], 60.0)
            self.assertLess(stats["rss_delta_mib"], 95.0)
            actual_total = stats["actual_trigram_mib"] + stats["actual_text_mib"]
            ratio = stats["accounted_ram_mib"] / max(0.01, actual_total)
            self.assertGreater(ratio, 0.75, f"accounting underestimated: {ratio:.2f}x")
            self.assertLess(ratio, 1.35, f"accounting overestimated: {ratio:.2f}x")
            # Confirm raw text was realistic (~10+ MiB, not tiny fixture)
            self.assertGreater(raw_total, 8 * 1024 * 1024)

            # 2. spotlight-search.py also uses compact sorted array('I') & accurate accounting
            ss_probe = """
import array, importlib.util, json, sys
spec = importlib.util.spec_from_file_location('ss_4k', sys.argv[1])
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
idx = ss._build_root_index(sys.argv[2])
tg = idx['trigrams']
actual_tg = sys.getsizeof(tg) + sum(sys.getsizeof(k) + sys.getsizeof(v) for k, v in tg.items())
all_arr = all(isinstance(v, array.array) and v.typecode == 'I' for v in tg.values())
ss._close_root_inotify(idx)
print(json.dumps({
    'files': len(idx['text_by_path']),
    'over_text_cap': idx['over_text_cap'],
    'all_array_I': all_arr,
    'actual_trigram_mib': actual_tg / 1048576.0,
    'accounted_ram_mib': idx['ram_bytes'] / 1048576.0,
}))
"""
            r2 = subprocess.run(
                [sys.executable, "-S", "-I", "-B", "-c", ss_probe, str(SEARCH_PY), str(base.resolve())],
                capture_output=True, text=True, check=True, timeout=60,
            )
            ss_stats = json.loads(r2.stdout.strip())
            print("AI4-WAVE2-4K-SEARCH:", json.dumps(ss_stats, indent=2), flush=True)
            self.assertEqual(ss_stats["files"], 4000)
            self.assertFalse(ss_stats["over_text_cap"])
            self.assertTrue(ss_stats["all_array_I"])
            self.assertLess(ss_stats["actual_trigram_mib"], 60.0)

    def test_incremental_upsert_remove_keeps_sorted_unique_and_exact_accounting(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-inc-", dir="/tmp") as td:
            notes = pathlib.Path(td) / "Notes"
            notes.mkdir()
            for i in range(6):
                (notes / f"f{i}.md").write_text(f"common_tok alpha_{i} body_{i}\n", encoding="utf-8")
            sp = _load("sp_ai4_inc", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)
            st = sp._build_content_index((str(notes.resolve()),))
            # Delete index 1 (creates free slot 1), then insert new file reusing slot 1 (smaller than max idx 5!)
            (notes / "f1.md").unlink()
            self.assertTrue(sp._content_upsert_path(st, str(notes / "f1.md")))
            new_f = notes / "f_reused.md"
            new_f.write_text("common_tok reused_slot_token alpha_1\n", encoding="utf-8")
            self.assertTrue(sp._content_upsert_path(st, str(new_f)))
            # Update existing file twice (duplicates must never appear)
            new_f.write_text("common_tok reused_slot_token updated_v2\n", encoding="utf-8")
            self.assertTrue(sp._content_upsert_path(st, str(new_f)))
            # Verify every trigram bucket is array('I'), strictly sorted, and posting_count matches sum(len)
            total_postings = 0
            for tg, bucket in st["trigrams"].items():
                self.assertIsInstance(bucket, array.array, tg)
                self.assertEqual(bucket.typecode, "I", tg)
                self.assertTrue(_is_strictly_sorted(bucket), f"unsorted or dup bucket for {tg!r}: {bucket!r}")
                total_postings += len(bucket)
            self.assertEqual(st["posting_count"], total_postings)
            self.assertEqual(
                st["ram_bytes"],
                sp._total_ram_bytes(st["text_bytes"], st["posting_count"], len(st["trigrams"])),
            )
            # Verify adaptive intersection matches set intersection
            rng = random.Random(7)
            for _ in range(20):
                b1 = array.array("I", sorted(rng.sample(range(500), rng.choice([3, 15, 200]))))
                b2 = array.array("I", sorted(rng.sample(range(500), rng.choice([10, 250, 450]))))
                b3 = array.array("I", sorted(rng.sample(range(500), rng.choice([5, 180, 400]))))
                got = list(sp._intersect_sorted_arrays([b1, b2, b3]))
                want = sorted(set(b1) & set(b2) & set(b3))
                self.assertEqual(got, want)
            self.assertEqual(list(sp._intersect_sorted_arrays([array.array("I", [1, 3, 5])])), [1, 3, 5])


class OverCapCleanupTests(unittest.TestCase):
    """AI4-BUG-006: over_cap immediately clears files, path_to_idx, trigrams, and ram_bytes."""

    def test_providers_over_cap_clears_index_on_file_and_ram_limits(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-cap-", dir="/tmp") as td:
            notes = pathlib.Path(td) / "Notes"
            notes.mkdir()
            for i in range(12):
                (notes / f"n{i:02d}.md").write_text(f"# Heading {i}\nContent word_{i} shared_body.\n" * 20, encoding="utf-8")
            sp = _load("sp_ai4_cap", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)

            # File count cap
            with mock.patch.object(sp, "CONTENT_MAX_FILES", 5):
                st = sp._build_content_index((str(notes.resolve()),))
            self.assertTrue(st["over_cap"])
            self.assertEqual(st["files"], [])
            self.assertEqual(st["path_to_idx"], {})
            self.assertEqual(st["trigrams"], {})
            self.assertEqual(st["text_bytes"], 0)
            self.assertEqual(st["posting_count"], 0)
            self.assertEqual(st["ram_bytes"], 0)
            self.assertEqual(st["inotify_fd"], -1)

            # Real RAM cap (triggers even when file count is below CONTENT_MAX_FILES)
            with mock.patch.object(sp, "CONTENT_MAX_RAM_BYTES", 8 * 1024):
                st2 = sp._build_content_index((str(notes.resolve()),))
            self.assertTrue(st2["over_cap"])
            self.assertEqual(st2["files"], [])
            self.assertEqual(st2["path_to_idx"], {})
            self.assertEqual(st2["trigrams"], {})
            self.assertEqual(st2["ram_bytes"], 0)
            self.assertEqual(st2["inotify_fd"], -1)

    def test_search_over_text_cap_clears_text_and_trigrams(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-sscap-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(10):
                (docs / f"s{i:02d}.md").write_text(f"body_{i} " * 40, encoding="utf-8")
            ss = _load("ss_ai4_cap", SEARCH_PY)
            self.addCleanup(ss._close_all_root_indexes)
            with mock.patch.object(ss, "INDEX_MAX_RAM_BYTES", 4 * 1024):
                idx = ss._build_root_index(str(base.resolve()))
            self.assertTrue(idx["over_text_cap"])
            self.assertEqual(idx["text_files"], [])
            self.assertEqual(idx["text_by_path"], {})
            self.assertEqual(idx["trigrams"], {})
            self.assertEqual(idx["text_bytes"], 0)
            self.assertEqual(idx["posting_count"], 0)
            self.assertEqual(idx["ram_bytes"], 0)
            ss._close_root_inotify(idx)


class InotifyFallbackRateLimitTests(unittest.TestCase):
    """AI4-BUG-007: rate-limit lstat storm on large corpora when inotify is unavailable."""

    def test_providers_and_search_fallback_rate_limited(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-fb-", dir="/tmp") as td:
            base = pathlib.Path(td)
            docs = base / "Documents"
            docs.mkdir()
            for i in range(200):
                body = f"# Doc {i}\nstandard line {i}\n"
                if i == 150:
                    body += "fb_needle_initial\n"
                (docs / f"d{i:03d}.md").write_text(body, encoding="utf-8")

            # spotlight-providers.py
            sp = _load("sp_ai4_fb", PROVIDERS_PY)
            self.addCleanup(sp._close_caches)
            with mock.patch.object(sp, "_inotify_init", return_value=-1), \
                 mock.patch.dict(os.environ, {"HOME": str(base), "MACSHELL_SPOTLIGHT_CONTENT_DIRS": str(docs)}, clear=False):
                sp.search("fb_needle_initial", ["content"])
                self.assertTrue(_wait_until(lambda: sp._CONTENT_IDX["state"] is not None, timeout=3.0))
                st = sp._CONTENT_IDX["state"]
                self.assertEqual(st["inotify_fd"], -1)
                st["last_check"] = time.monotonic()

                with mock.patch.object(sp, "_content_mtimes_stale", side_effect=AssertionError("unthrottled fallback")):
                    samples = []
                    for _ in range(30):
                        t0 = time.perf_counter()
                        hits = sp.search("fb_needle_initial", ["content"])
                        samples.append((time.perf_counter() - t0) * 1000.0)
                        self.assertEqual(len(hits), 1)
                    med = statistics.median(samples)
                    print(f"\nAI4-WAVE2-FALLBACK-PROVIDERS (200 files): median={med:.4f} ms", flush=True)
                    self.assertLess(med, 50.0, f"providers fallback search stalled: median={med:.4f} ms")
                    if STRICT_TIMING:
                        self.assertLess(med, 0.5)

                # Once interval elapses, in-place edit is detected and rebuilt
                target = docs / "d150.md"
                with open(target, "a", encoding="utf-8") as fh:
                    fh.write("fb_needle_after_interval\n")
                st["last_check"] = time.monotonic() - (sp.INOTIFY_FALLBACK_INTERVAL + 0.5)
                hits2 = sp.search("fb_needle_after_interval", ["content"])
                self.assertEqual([h["title"] for h in hits2], ["d150.md"])

            # spotlight-search.py
            ss = _load("ss_ai4_fb", SEARCH_PY)
            ss._INDEX_ENABLED = True
            ss._INDEX_LOCK = threading.Lock()
            ss._INDEX_STOP = False
            try:
                with mock.patch.object(ss, "_inotify_init", return_value=-1):
                    ss.search_files("fb_needle_initial", str(base))
                    self.assertTrue(_wait_until(lambda: str(base) in ss._ROOT_INDEXES, timeout=3.0))
                    idx = ss._ROOT_INDEXES[str(base)]
                    self.assertEqual(idx["inotify_fd"], -1)
                    idx["last_check"] = time.monotonic()

                    with mock.patch.object(ss, "_index_mtimes_stale", side_effect=AssertionError("unthrottled fallback")):
                        samples_s = []
                        for _ in range(30):
                            t0 = time.perf_counter()
                            hits = ss.search_files("fb_needle_initial", str(base))
                            samples_s.append((time.perf_counter() - t0) * 1000.0)
                            self.assertEqual(len(hits), 1)
                        med_s = statistics.median(samples_s)
                        print(f"AI4-WAVE2-FALLBACK-SEARCH (200 files): median={med_s:.4f} ms", flush=True)
                        self.assertLess(med_s, 50.0, f"search fallback stalled: median={med_s:.4f} ms")
                        if STRICT_TIMING:
                            self.assertLess(med_s, 0.5)

                    with open(docs / "d150.md", "a", encoding="utf-8") as fh:
                        fh.write("fb_search_after_interval\n")
                    idx["last_check"] = time.monotonic() - (ss.INOTIFY_FALLBACK_INTERVAL + 0.5)
                    hits_s2 = ss.search_files("fb_search_after_interval", str(base))
                    self.assertEqual(len(hits_s2), 1)
                    self.assertTrue(hits_s2[0]["path"].endswith("d150.md"))
            finally:
                ss._INDEX_STOP = True
                ss._INDEX_ENABLED = False
                ss._close_all_root_indexes()


class ThinClientColdStartTests(unittest.TestCase):
    """AI4-PERF-002: <10-12 ms thin-client cold-start, -S -I -B daemon spawn, and importlib compat."""

    def test_cold_start_under_12ms_both_clients(self):
        p_med, p_p95, p_min = _measure_cold_start(PROVIDERS_PY, n=15)
        s_med, s_p95, s_min = _measure_cold_start(SEARCH_PY, n=15)
        print(
            f"\nAI4-WAVE2-COLDSTART: providers med={p_med:.2f}ms p95={p_p95:.2f}ms min={p_min:.2f}ms | "
            f"search med={s_med:.2f}ms p95={s_p95:.2f}ms min={s_min:.2f}ms",
            flush=True,
        )
        if STRICT_TIMING:
            self.assertLess(p_med, 12.0, f"spotlight-providers cold-start median {p_med:.2f} ms >= 12 ms")
        if STRICT_TIMING:
            self.assertLess(s_med, 12.0, f"spotlight-search cold-start median {s_med:.2f} ms >= 12 ms")

    def test_daemon_spawn_uses_S_I_B_and_wrappers_expose_getattr(self):
        prov_src = PROVIDERS_PY.read_text(encoding="utf-8")
        prov_core_src = (ROOT / "MacShell" / "assets" / "spotlight_providers_core.py").read_text(encoding="utf-8")
        srch_src = SEARCH_PY.read_text(encoding="utf-8")
        self.assertIn('def __getattr__', prov_src)
        self.assertIn('def __getattr__', srch_src)
        self.assertIn('"-S", "-I", "-B"', prov_core_src)


class BoundedBufferAndZeroHzIdleTests(unittest.TestCase):
    """AI4-BUG-011 & AI4-PERF-006: bounded NDJSON line buffers and 0-Hz idle wakeups."""

    def test_client_bounded_ndjson_buffer_rejects_oversized_line_and_recovers(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-buf-", dir="/tmp") as td:
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "XDG_CONFIG_HOME": td,
                "XDG_RUNTIME_DIR": td,
                "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": str(pathlib.Path(td) / "sp.sock"),
                "MACSHELL_SPOTLIGHT_CLIENT_IDLE": "5",
                "MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE": "5",
            }
            oversized = b"x" * (1024 * 1024 + 4096) + b"\n"
            for script, stop_op in ((PROVIDERS_PY, "stop"), (SEARCH_PY, "quit")):
                with subprocess.Popen(
                    [sys.executable, "-S", "-I", "-B", str(script), "client"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env=env,
                ) as proc:
                    try:
                        self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                        proc.stdin.write(oversized)
                        proc.stdin.flush()
                        err = json.loads(proc.stdout.readline())
                        self.assertFalse(err["ok"], f"{script.name}: expected error for oversized line")
                        self.assertIn("large", err["error"])
                        # Next normal request must recover cleanly
                        proc.stdin.write(b'{"id":7,"op":"ping"}\n')
                        proc.stdin.flush()
                        ok = json.loads(proc.stdout.readline())
                        self.assertTrue(ok["ok"])
                        self.assertEqual(ok["id"], 7)
                        proc.stdin.write(json.dumps({"id": 8, "op": stop_op}).encode() + b"\n")
                        proc.stdin.flush()
                        proc.stdout.readline()
                        proc.stdin.close()
                        self.assertEqual(proc.wait(timeout=5), 0)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)

    def test_daemon_bounded_ndjson_buffer_rejects_oversized_line(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-dbuf-", dir="/tmp") as td:
            sock_path = str(pathlib.Path(td) / "sp.sock")
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": td,
                "XDG_CONFIG_HOME": td,
                "XDG_RUNTIME_DIR": td,
                "MACSHELL_SPOTLIGHT_DAEMON_SOCKET": sock_path,
                "MACSHELL_SPOTLIGHT_DAEMON_IDLE": "10",
            }
            daemon = subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", str(PROVIDERS_PY), "serve"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env=env,
            )
            try:
                wait_ready(daemon, sock_path, hang=3.0 if STRICT_TIMING else 60.0)
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(5.0)
                    s.connect(sock_path)
                    # Send > 4 MiB without newline
                    chunk = b"a" * 65536
                    sent = 0
                    while sent <= 4 * 1024 * 1024 + 65536:
                        try:
                            s.sendall(chunk)
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            break
                        sent += len(chunk)
                    resp = s.recv(4096)
                    self.assertTrue(b"too large" in resp or resp == b"", f"unexpected daemon reply: {resp!r}")
                # Daemon must still serve subsequent clean requests
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s2:
                    s2.settimeout(2.0)
                    s2.connect(sock_path)
                    s2.sendall(b'{"op":"stop"}\n')
                    reply = json.loads(s2.recv(4096).decode("utf-8"))
                    self.assertTrue(reply["ok"])
                self.assertEqual(daemon.wait(timeout=5), 0)
            finally:
                if daemon.poll() is None:
                    daemon.kill()
                    daemon.wait(timeout=5)

    def test_hypr_watcher_and_serve_have_zero_hz_idle_wakeups(self):
        with tempfile.TemporaryDirectory(prefix="msh-ai4w2-idle-", dir="/tmp") as td:
            rt = pathlib.Path(td)
            hypr_dir = rt / "hypr" / "sig-idle"
            hypr_dir.mkdir(parents=True)
            cmd_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            cmd_srv.bind(str(hypr_dir / ".socket.sock"))
            cmd_srv.listen(4)
            evt_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            evt_srv.bind(str(hypr_dir / ".socket2.sock"))
            evt_srv.listen(4)
            evt_conns: list[socket.socket] = []

            def accept_cmd():
                while True:
                    try:
                        c, _ = cmd_srv.accept()
                    except OSError:
                        break
                    try:
                        c.recv(1024)
                        c.sendall(b"[]")
                    except OSError:
                        pass
                    finally:
                        c.close()

            def accept_evt():
                while True:
                    try:
                        c, _ = evt_srv.accept()
                    except OSError:
                        break
                    evt_conns.append(c)

            t1 = threading.Thread(target=accept_cmd, daemon=True)
            t2 = threading.Thread(target=accept_evt, daemon=True)
            t1.start()
            t2.start()

            sp = _load("sp_ai4_idle", PROVIDERS_PY)
            fd_before = len(os.listdir("/proc/self/fd"))
            real_select = select.select
            watcher_timeouts: list = []

            def spy_select(rlist, wlist, xlist, *args):
                # Hypr watcher passes exactly 2 readable fds (evt_sock + wake_r)
                if len(rlist) == 2:
                    watcher_timeouts.append(args[0] if args else None)
                return real_select(rlist, wlist, xlist, *args)

            try:
                with mock.patch.dict(os.environ, {
                    "XDG_RUNTIME_DIR": str(rt),
                    "HYPRLAND_INSTANCE_SIGNATURE": "sig-idle",
                }, clear=False), mock.patch.object(sp.select, "select", side_effect=spy_select):
                    sp.provide_windows("term", time.monotonic() + 1.0)
                    self.assertTrue(_wait_until(lambda: bool(watcher_timeouts), timeout=2.0))
                    # Must block indefinitely (timeout=None), zero 4-Hz polling: wait long enough to catch a 250 ms poll.
                    deadline = time.monotonic() + 1.0
                    while time.monotonic() < deadline and len(watcher_timeouts) == 1:
                        time.sleep(0.02)
                    self.assertEqual(watcher_timeouts, [None], f"unexpected wakeups/timeouts: {watcher_timeouts!r}")
                    t_stop = time.monotonic()
                    sp._close_caches()
                    stop_s = time.monotonic() - t_stop
                    self.assertLess(stop_s, 2.0, f"_close_caches blocked for {stop_s:.2f}s")
                    if STRICT_TIMING:
                        self.assertLess(stop_s, 0.5)
                # Close server-side accepted sockets before verifying the watcher itself leaked 0 FDs.
                for c in list(evt_conns):
                    try:
                        c.close()
                    except OSError:
                        pass
                evt_conns.clear()
                self.assertEqual(len(os.listdir("/proc/self/fd")), fd_before)
            finally:
                sp._close_caches()
                for c in evt_conns:
                    try:
                        c.close()
                    except OSError:
                        pass
                cmd_srv.close()
                evt_srv.close()
                t1.join(timeout=1.0)
                t2.join(timeout=1.0)

        # Verify serve() waits for full idle remaining window (no 1 Hz clamp)
        sp_core_src = (ROOT / "MacShell" / "assets" / "spotlight_providers_core.py").read_text(encoding="utf-8")
        self.assertNotIn("min(1.0, remaining)", sp_core_src)
        self.assertIn("os.pipe2", sp_core_src)


if __name__ == "__main__":
    unittest.main()
