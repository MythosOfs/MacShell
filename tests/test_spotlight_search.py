import importlib.util
import os
import pathlib
import shutil
import tempfile
import unittest
from unittest import mock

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
        import json
        import subprocess
        import sys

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
        import json
        import subprocess
        import sys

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


if __name__ == "__main__":
    unittest.main()
