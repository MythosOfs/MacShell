import importlib.util
import json
import os
import pathlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("spotlight_search", ROOT / "MacShell" / "assets" / "spotlight-search.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class SpotlightSearchTests(unittest.TestCase):
    def test_search_matches_filename_and_fulltext_content(self):
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            (docs / "roadmap-notes.md").write_text("# Plan\nUniqueTokenAlpha123 in body\n", encoding="utf-8")
            (docs / "other.txt").write_text("just plain text\n", encoding="utf-8")
            hits_name = mod.search_files("roadmap", d)
            self.assertTrue(any(h["path"].endswith("roadmap-notes.md") for h in hits_name))
            hits_body = mod.search_files("UniqueTokenAlpha123", d)
            if shutil.which("rg"):
                self.assertTrue(any("UniqueTokenAlpha123" in h["snippet"] for h in hits_body))

    def test_search_files_overlaps_rg_on_a_long_name_walk(self):
        if not shutil.which("rg"):
            self.skipTest("rg missing")
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            for i in range(300):
                (docs / f"plain-{i:03}.txt").write_text("no match here\n", encoding="utf-8")
            (docs / "zz-late.md").write_text("body UniqueOverlapToken in a file\n", encoding="utf-8")
            with mock.patch.object(mod, "RG_OVERLAP_DELAY_S", 0.0):
                hits = mod.search_files("UniqueOverlapToken", d)
            self.assertTrue(any("UniqueOverlapToken" in h["snippet"] for h in hits),
                            "content hit from the concurrently started rg must be merged after the walk")

    def test_literal_match_keeps_case_insensitive_prefix_score(self):
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            (docs / "Mac macOS.txt").write_text("notes\n", encoding="utf-8")
            hits = mod.search_files("mac", d)
            hit = next(h for h in hits if h["path"].endswith("Mac macOS.txt"))
            self.assertEqual(hit["score"], 95, "prefix boost must be case-insensitive like main")

    def test_name_scan_stops_listing_below_depth_four(self):
        with tempfile.TemporaryDirectory() as d:
            deep = pathlib.Path(d) / "Documents" / "a" / "b" / "c" / "d"
            (deep / "zqxdeep-dir" / "inner").mkdir(parents=True)
            (deep / "zqxdeep-file.txt").write_text("")
            (deep / "zqxdeep-dir" / "zqxdeep-hidden.txt").write_text("")
            scanned = []
            real_scandir = os.scandir

            def spy(path=None):
                scanned.append(os.fspath(path))
                return real_scandir(path)

            with mock.patch.object(os, "scandir", spy):
                hits = {pathlib.Path(h["path"]).name for h in mod.search_files("zqxdeep", d)}
            # a depth-5 folder is still found by name, files inside it are not, and it is never listed
            self.assertEqual(hits, {"zqxdeep-dir", "zqxdeep-file.txt"})
            self.assertNotIn(str(deep / "zqxdeep-dir"), scanned)
            self.assertIn(str(deep), scanned)

    def test_a_linked_folder_is_found_by_name_but_never_entered(self):
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            (docs / "real").mkdir(parents=True)
            (docs / "real" / "zqxlink-inside.txt").write_text("")
            outside = pathlib.Path(d) / "outside"
            outside.mkdir()
            (outside / "zqxlink-secret.txt").write_text("")
            (docs / "zqxlink-dir").symlink_to(outside, target_is_directory=True)
            hits = {pathlib.Path(h["path"]).name: h["isDir"] for h in mod.search_files("zqxlink", d)}
        self.assertEqual(hits, {"zqxlink-dir": True, "zqxlink-inside.txt": False})

    def test_hidden_and_skipped_folders_stay_out_and_the_list_is_capped(self):
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            for sub in ("node_modules", ".git", "ok"):
                (docs / sub).mkdir(parents=True)
                (docs / sub / "zqxcap-in.txt").write_text("")
            (docs / ".zqxcap-hidden.txt").write_text("")
            for i in range(60):
                (docs / f"zqxcap-{i:02}.txt").write_text("")
            hits = mod.search_files("zqxcap", d)
            self.assertEqual(len(hits), 40)
            self.assertTrue(all(h["score"] == 95 for h in hits), "prefix matches rank first")
            names = {os.path.relpath(h["path"], docs) for h in mod.search_files("zqxcap-in", d)}
        self.assertEqual(names, {os.path.join("ok", "zqxcap-in.txt")})

    def test_native_walk_matches_python_walk_and_falls_back_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="msh-walklib-", dir="/tmp") as td:
            prefix = pathlib.Path(td) / "lib"
            script = ROOT / "scripts" / "build-spotlight-walk.sh"
            res = subprocess.run(["bash", str(script), "--prefix", str(prefix)], capture_output=True, text=True)
            if res.returncode != 0:
                self.skipTest("C compiler unavailable for spotlight walk helper")
            lib = prefix / "libspotlight_walk.so"
            root = pathlib.Path(td) / "tree"
            for i in range(600):
                d = root / f"d{i % 7}" / f"s{i % 5}"
                d.mkdir(parents=True, exist_ok=True)
                (d / ("zqxnative-%03d.txt" % i if i % 50 == 0 else "plain-%03d.txt" % i)).write_text(
                    "body text\n" if i != 7 else "UniqueWalkNeedle here\n", encoding="utf-8")
            (root / "build").mkdir()
            (root / "build" / "zqxnative-skip.txt").write_text("x", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "zqxnative-mod.txt").write_text("x", encoding="utf-8")
            (root / "zqxnative-link").symlink_to(root / "build", target_is_directory=True)
            (root / ".zqxnative-hidden.txt").write_text("x", encoding="utf-8")
            deep = root / "a" / "b" / "c" / "d" / "e"
            deep.mkdir(parents=True)
            (root / "a" / "b" / "c" / "d" / "zqxnative-d4.txt").write_text("", encoding="utf-8")
            (deep / "zqxnative-d5.txt").write_text("", encoding="utf-8")
            queries = ("zqxnative", "UniqueWalkNeedle", "zzqx")
            env = {"MACSHELL_SPOTLIGHT_WALK_LIB": str(lib)}
            try:
                with mock.patch.dict(os.environ, env, clear=False), \
                        mock.patch.object(mod, "WALK_PROBE_LIMIT", 32):
                    mod._walk_accel_reset()
                    self.assertIsNotNone(mod._walk_accel(), "native walk helper must load from override path")
                    native = {q: mod.search_files(q, str(root)) for q in queries}
                with mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_WALK_LIB": str(pathlib.Path(td) / "missing.so")},
                                     clear=False), \
                        mock.patch.object(mod, "WALK_PROBE_LIMIT", 32):
                    mod._walk_accel_reset()
                    self.assertIsNone(mod._walk_accel(), "missing helper must fall back to Python")
                    pure = {q: mod.search_files(q, str(root)) for q in queries}
                self.assertEqual(native, pure)
                names = {os.path.basename(h["path"]) for h in native["zqxnative"]}
                self.assertIn("zqxnative-000.txt", names)
                self.assertIn("zqxnative-d4.txt", names)
                self.assertIn("zqxnative-link", names)
                self.assertNotIn("zqxnative-d5.txt", names)
                self.assertNotIn("zqxnative-skip.txt", names)
                self.assertNotIn("zqxnative-mod.txt", names)
                self.assertNotIn(".zqxnative-hidden.txt", names)
                self.assertTrue(any("UniqueWalkNeedle" in h["snippet"] for h in native["UniqueWalkNeedle"]))
            finally:
                mod._walk_accel_reset()

    def test_native_walk_honors_scan_roots_and_depth_reset(self):
        with tempfile.TemporaryDirectory(prefix="msh-walkroots-", dir="/tmp") as td:
            prefix = pathlib.Path(td) / "lib"
            script = ROOT / "scripts" / "build-spotlight-walk.sh"
            res = subprocess.run(["bash", str(script), "--prefix", str(prefix)], capture_output=True, text=True)
            if res.returncode != 0:
                self.skipTest("C compiler unavailable for spotlight walk helper")
            lib = prefix / "libspotlight_walk.so"
            root = pathlib.Path(td) / "home"
            docs = root / "Documents"
            for i in range(200):
                d = docs / f"d{i % 4}"
                d.mkdir(parents=True, exist_ok=True)
                (d / f"plain-{i:03}.txt").write_text("x\n", encoding="utf-8")
            deep = docs / "a" / "b" / "c" / "d"
            deep.mkdir(parents=True)
            (deep / "zqxdocs-deep4.txt").write_text("", encoding="utf-8")
            outside = root / "Musik" / "x"
            outside.mkdir(parents=True)
            (outside / "zqxdocs-outside.txt").write_text("body UniqueDocsNeedle\n", encoding="utf-8")
            queries = ("zqxdocs", "UniqueDocsNeedle")
            try:
                with mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_WALK_LIB": str(lib)}, clear=False), \
                        mock.patch.object(mod, "WALK_PROBE_LIMIT", 32):
                    mod._walk_accel_reset()
                    self.assertIsNotNone(mod._walk_accel())
                    native = {q: mod.search_files(q, str(root)) for q in queries}
                with mock.patch.dict(os.environ, {"MACSHELL_SPOTLIGHT_WALK_LIB": str(pathlib.Path(td) / "missing.so")},
                                     clear=False), \
                        mock.patch.object(mod, "WALK_PROBE_LIMIT", 32):
                    mod._walk_accel_reset()
                    pure = {q: mod.search_files(q, str(root)) for q in queries}
                self.assertEqual(native, pure)
                self.assertTrue(any(h["path"].endswith("zqxdocs-deep4.txt") for h in native["zqxdocs"]))
                self.assertFalse(any("zqxdocs-outside.txt" in h["path"] for h in native["zqxdocs"]))
                self.assertFalse(any("UniqueDocsNeedle" in h["snippet"] for h in native["UniqueDocsNeedle"]))
            finally:
                mod._walk_accel_reset()

    def test_output_is_the_same_text_json_dumps_wrote(self):
        import json
        rows = [{"path": "/tmp/ä \"q\" \\ \n\t\x01 \U0001f600 \udcff", "isDir": False, "snippet": "L3: x", "size": 0,
                 "mtime": 1767323045.25, "score": 95}, {"ok": True, "count": 3, "text": ""}]
        self.assertEqual(mod.dumps(rows), json.dumps(rows, separators=(",", ":")))
        self.assertEqual(mod.dumps([]), "[]")

    def test_read_preview_text_and_directory(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "hello.py"
            p.write_text("print('hi')\n", encoding="utf-8")
            res = mod.read_preview(str(p))
            self.assertTrue(res["ok"])
            self.assertEqual(res["kind"], "text")
            self.assertIn("print('hi')", res["text"])
            dres = mod.read_preview(d)
            self.assertTrue(dres["ok"])
            self.assertEqual(dres["kind"], "dir")
            self.assertIn("hello.py", dres["text"])

    def test_read_preview_keeps_more_than_2400_chars_and_marks_truncation(self):
        with tempfile.TemporaryDirectory() as d:
            long = pathlib.Path(d) / "long.md"
            long.write_text("x" * 3000, encoding="utf-8")
            res = mod.read_preview(str(long))
            self.assertTrue(res["ok"])
            self.assertEqual(len(res["text"]), 3000, "a 3000-char file must not be cut at 2400 any more")
            self.assertFalse(res["truncated"])
            cut = mod.read_preview(str(long), max_chars=2600)
            self.assertEqual(len(cut["text"]), 2600)
            self.assertTrue(cut["truncated"], "a real cut must be marked")
            big = pathlib.Path(d) / "big.txt"
            big.write_text("y" * 30000, encoding="utf-8")
            reply = mod._handle_client_request({"id": 1, "op": "preview", "path": str(big)})[0]
            self.assertEqual(len(reply["result"]["text"]), mod.PREVIEW_DEFAULT_CHARS)
            self.assertGreater(len(reply["result"]["text"]), 2400)
            self.assertTrue(reply["result"]["truncated"])
            bad = mod._handle_client_request({"id": 2, "op": "preview", "path": str(big), "maxChars": "bad"})[0]
            self.assertEqual(len(bad["result"]["text"]), mod.PREVIEW_DEFAULT_CHARS,
                             "malformed maxChars falls back to the new default, not 2400")

    def test_read_preview_reads_only_a_head_of_a_huge_log(self):
        import resource

        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "huge.log"
            # a sparse file: the whole point is that read_preview must not pull its size into RAM
            with open(p, "wb") as fh:
                fh.write(b"head line\n" * 1000)
                fh.seek(2 * 1024 * 1024 * 1024)
                fh.write(b"tail\n")
            before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            res = mod.read_preview(str(p))
            after = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            self.assertTrue(res["ok"])
            self.assertEqual(res["kind"], "text")
            # growth well below the file size (a few MB of read + decode is fine, 2 GB is not)
            self.assertLess((after - before) * 1024, 200 * 1024 * 1024)

    def test_persistent_client_search_preview_batch_and_eof(self):
        script = str(ROOT / "MacShell" / "assets" / "spotlight-search.py")
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            note = docs / "wave6-notes.md"
            note.write_text("# Wave 6\nPersistent client body line\n", encoding="utf-8")
            env = dict(os.environ, MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE="5")
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", script, "client"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            ) as proc:
                try:
                    ready = json.loads(proc.stdout.readline())
                    self.assertEqual(ready, {"type": "ready"})
                    # Batch multiple requests in one write (including malformed + unknown op recovery)
                    batch = [
                        json.dumps({"id": 1, "op": "ping"}),
                        json.dumps({"id": 2, "op": "search", "query": "wave6", "root": d, "limit": 10}),
                        json.dumps({"id": 3, "op": "preview", "path": str(note)}),
                        "not-valid-json",
                        json.dumps({"id": 4, "op": "bogus"}),
                        json.dumps({"id": 5, "op": "preview", "path": str(docs)}),
                    ]
                    proc.stdin.write("\n".join(batch) + "\n")
                    proc.stdin.flush()
                    replies = [json.loads(proc.stdout.readline()) for _ in range(len(batch))]
                    self.assertEqual(replies[0]["id"], 1)
                    self.assertTrue(replies[0]["ok"])
                    self.assertEqual(replies[0]["pid"], proc.pid)
                    self.assertEqual(replies[1]["id"], 2)
                    self.assertTrue(replies[1]["ok"])
                    self.assertTrue(any(h["path"].endswith("wave6-notes.md") for h in replies[1]["result"]))
                    self.assertEqual(replies[2]["id"], 3)
                    self.assertTrue(replies[2]["ok"])
                    self.assertEqual(replies[2]["result"]["kind"], "text")
                    self.assertIn("Persistent client body line", replies[2]["result"]["text"])
                    self.assertFalse(replies[3]["ok"])
                    self.assertIsNone(replies[3]["id"])
                    self.assertEqual(replies[4]["id"], 4)
                    self.assertFalse(replies[4]["ok"])
                    self.assertEqual(replies[5]["id"], 5)
                    self.assertTrue(replies[5]["ok"])
                    self.assertEqual(replies[5]["result"]["kind"], "dir")
                    self.assertIn("wave6-notes.md", replies[5]["result"]["text"])
                    # EOF exits cleanly with code 0
                    proc.stdin.close()
                    self.assertEqual(proc.wait(timeout=5), 0)
                    self.assertEqual(proc.stderr.read().strip(), "")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)

    def test_persistent_client_idle_exit_and_cli_compat(self):
        script = str(ROOT / "MacShell" / "assets" / "spotlight-search.py")
        with tempfile.TemporaryDirectory() as d:
            docs = pathlib.Path(d) / "Documents"
            docs.mkdir()
            note = docs / "compat-check.txt"
            note.write_text("hello compat\n", encoding="utf-8")
            # CLI subcommands remain 100% backwards-compatible
            r_search = subprocess.run(
                [sys.executable, "-S", "-I", "-B", script, "search", "compat-check", d],
                capture_output=True, text=True, timeout=10, check=True,
            )
            hits = json.loads(r_search.stdout)
            self.assertTrue(any(h["path"].endswith("compat-check.txt") for h in hits))
            r_prev = subprocess.run(
                [sys.executable, "-S", "-I", "-B", script, "preview", str(note)],
                capture_output=True, text=True, timeout=10, check=True,
            )
            prev = json.loads(r_prev.stdout)
            self.assertTrue(prev["ok"])
            self.assertIn("hello compat", prev["text"])
            # Idle timeout exits cleanly
            env = dict(os.environ, MACSHELL_SPOTLIGHT_SEARCH_CLIENT_IDLE="0.15")
            with subprocess.Popen(
                [sys.executable, "-S", "-I", "-B", script, "client"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            ) as proc:
                try:
                    self.assertEqual(json.loads(proc.stdout.readline()), {"type": "ready"})
                    self.assertEqual(proc.wait(timeout=5), 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)


class _Client:
    """The real client on a temporary HOME; replies are read line by line with their arrival time."""

    def __init__(self, home, **env):
        self.proc = subprocess.Popen(
            [sys.executable, "-S", "-I", "-B", str(ROOT / "MacShell" / "assets" / "spotlight-search.py"), "client"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            env=dict(os.environ, HOME=str(home), XDG_CACHE_HOME=str(home / ".cache"), **env))
        self.replies = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        assert self.replies.get(timeout=5)[1] == {"type": "ready"}

    def _read(self):
        for line in self.proc.stdout:
            self.replies.put((time.monotonic(), json.loads(line)))

    def send(self, req_id, op="search", **req):
        self.proc.stdin.write(json.dumps({"id": req_id, "op": op, **req}) + "\n")
        self.proc.stdin.flush()
        return time.monotonic()

    def until(self, wanted, timeout=5.0):
        """All replies up to the first one that fits."""
        got, end = [], time.monotonic() + timeout
        while not got or not wanted(got[-1][1]):
            got.append(self.replies.get(timeout=max(0.01, end - time.monotonic())))
        return got

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()


def _names(reply):
    return [os.path.basename(h["path"]) for h in reply["result"]]


class IndexRebuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.docs = self.home / "Documents"
        for d in range(25):
            (self.docs / f"d{d:02}").mkdir(parents=True)
            for f in range(100):
                (self.docs / f"d{d:02}" / f"file{f:03}.bin").touch()
        (self.docs / "d20" / "needle.bin").touch()

    def client(self, **env):
        c = _Client(self.home, **env)
        self.addCleanup(c.close)
        return c

    def warm(self, c):
        """Wait until the index answers completely."""
        for _ in range(50):
            c.send(1, query="needle")
            if _names(c.until(lambda m: not m.get("partial"))[-1][1]):
                return
            time.sleep(0.1)
        self.fail("the index never became ready")

    def test_search_right_after_the_start_gets_its_hit_without_another_key(self):
        c = self.client()
        c.send(1, query="needle")
        got = c.until(lambda m: not m.get("partial"), timeout=2)
        self.assertEqual(_names(got[-1][1]), ["needle.bin"])
        self.assertEqual({m["id"] for _t, m in got}, {1})

    def test_first_answer_after_a_new_folder_has_the_hit(self):
        c = self.client()
        self.warm(c)
        (self.docs / "d01" / "new").mkdir()
        (self.docs / "d01" / "new" / "needle2.bin").touch()
        time.sleep(0.05)
        c.send(2, query="needle")
        got = c.until(lambda m: not m.get("partial"))
        self.assertIn("needle.bin", _names(got[0][1]))
        self.assertEqual(sorted(_names(got[-1][1])), ["needle.bin", "needle2.bin"])

    def test_deleted_file_is_not_offered_from_the_old_index(self):
        c = self.client()
        self.warm(c)
        (self.docs / "d01" / "new").mkdir()
        (self.docs / "d20" / "needle.bin").unlink()
        c.send(2, query="needle")
        for _t, m in c.until(lambda m: not m.get("partial")):
            self.assertEqual(_names(m), [])

    def slow_content_client(self, seconds):
        """A client over its text cap, so content hits come from an ``rg`` that takes ``seconds``."""
        tool = self.home / "bin" / "rg"
        tool.parent.mkdir()
        tool.write_text(f"#!/bin/sh\nsleep {seconds}\nprintf '%s\\0001:needle text\\n' '{self.docs}/d02/file001.bin'\n")
        tool.chmod(0o755)
        shim = self.home / "client.py"
        core = ROOT / "MacShell" / "assets" / "spotlight-search.py"
        shim.write_text("import importlib.util, sys\n"
                        f"spec = importlib.util.spec_from_file_location('ss', {str(core)!r})\n"
                        "ss = importlib.util.module_from_spec(spec); spec.loader.exec_module(ss)\n"
                        "ss.INDEX_MAX_RAM_BYTES = 0\nraise SystemExit(ss.client_loop())\n")
        (self.docs / "note.md").write_text("over the text cap\n")
        popen = subprocess.Popen
        with mock.patch.object(subprocess, "Popen", lambda argv, **kw: popen([sys.executable, str(shim)], **kw)):
            c = self.client(PATH=f"{tool.parent}:{os.environ['PATH']}")
        self.warm(c)
        return c

    def test_slow_content_search_gives_way_to_the_next_request(self):
        c = self.slow_content_client(1)
        c.send(2, query="needle")
        time.sleep(0.1)
        sent = c.send(3, op="preview", path=str(self.docs / "note.md"))
        got = c.until(lambda m: m["id"] == 3)
        if STRICT_TIMING:
            self.assertLess(got[-1][0] - sent, 0.3)
        self.assertEqual([(m["id"], _names(m)) for _t, m in got[:-1]], [(2, ["needle.bin"])])
        # the interrupted search still completes, as nothing newer replaced it
        got = c.until(lambda m: m["id"] == 2 and not m.get("partial"))
        self.assertEqual(sorted(_names(got[-1][1])), ["file001.bin", "needle.bin"])

    def test_a_preview_for_every_early_answer_does_not_restart_the_search_forever(self):
        # The panel previews the selected row whenever the list changes, so each early answer brings a preview request.
        c = self.slow_content_client(0.3)
        c.send(7, query="needle")
        partials, end = 0, time.monotonic() + 3
        while time.monotonic() < end:
            msg = c.replies.get(timeout=3)[1]
            if msg["id"] != 7:
                continue
            if not msg.get("partial"):
                break
            partials += 1
            c.send(8, op="preview", path=str(self.docs / "d20" / "needle.bin"))
        else:
            self.fail(f"no complete answer, {partials} early ones")
        self.assertEqual(partials, 1)
        self.assertEqual(sorted(_names(msg)), ["file001.bin", "needle.bin"])

    def test_capped_index_walks_only_what_it_left_out(self):
        ss = mod
        self.addCleanup(ss._close_all_root_indexes)
        (self.home / "src").mkdir()
        (self.home / "src" / "main_needle.c").touch()
        with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / ".cache")}), \
                mock.patch.object(ss, "INDEX_MAX_ENTRIES", 1500), mock.patch.object(ss, "_INDEX_ENABLED", True):
            idx = ss._ROOT_INDEXES[str(self.home)] = ss._build_root_index(str(self.home))
            self.assertTrue(idx["over_entry_cap"])
            self.assertIn(str(self.home / "src" / "main_needle.c"), idx["entry_by_path"])
            scanned = []
            real = os.scandir
            with mock.patch.object(ss.os, "scandir", lambda p: scanned.append(p) or real(p)):
                hits = ss.search_files("needle", str(self.home))
            self.assertEqual(sorted(os.path.basename(h["path"]) for h in hits), ["main_needle.c", "needle.bin"])
            self.assertLess(len(scanned), 14)


if __name__ == "__main__":
    unittest.main()
