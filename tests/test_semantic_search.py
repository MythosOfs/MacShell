"""Tests for MacShell/assets/semantic-search.py: incremental index, xerj client, offline fallback."""
import importlib.util
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "MacShell" / "assets" / "semantic-search.py"
spec = importlib.util.spec_from_file_location("semantic_search", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
REAL_CLIPBOARD_DOCUMENTS = mod.clipboard_documents


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.home = t / "home"
        self.cfg = t / "cfg"
        self.cache = t / "cache"
        self.notes = self.home / "Notes"
        self.notes.mkdir(parents=True)
        (self.cfg / "macbar").mkdir(parents=True)
        (self.cfg / "macbar" / "spotlight-content.json").write_text(
            json.dumps({"contentDirs": [str(self.notes)]}), encoding="utf-8")
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.cfg), "XDG_CACHE_HOME": str(self.cache)}
        self._old = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self._patches = [unittest.mock.patch.object(mod, "clipboard_documents", return_value=[])]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    def write(self, name, text):
        p = self.notes / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class IncrementalIndex(Base):
    def test_first_pass_writes_and_second_pass_writes_nothing(self):
        self.write("vulkan.md", "# Vulkan\nPipeline cache und Shader.")
        self.write("groceries.txt", "milk eggs bread")

        first = mod.materialize(mod.collect_documents())
        self.assertEqual(first["changed"], 2)
        self.assertTrue(first["state_written"])
        state_before = mod.state_path().read_text(encoding="utf-8")
        snap_before = mod.snapshot_path().read_text(encoding="utf-8")
        st_before = (mod.state_path().stat().st_mtime_ns, mod.snapshot_path().stat().st_mtime_ns)

        second = mod.materialize(mod.collect_documents())
        self.assertEqual(second["changed"], 0)
        self.assertFalse(second["state_written"])
        self.assertEqual(mod.state_path().read_text(encoding="utf-8"), state_before)
        self.assertEqual(mod.snapshot_path().read_text(encoding="utf-8"), snap_before)
        self.assertEqual((mod.state_path().stat().st_mtime_ns, mod.snapshot_path().stat().st_mtime_ns), st_before)

    def test_changed_doc_is_rewritten_and_removed_doc_is_deleted(self):
        a = self.write("a.md", "alpha")
        b = self.write("b.md", "beta")
        mod.materialize(mod.collect_documents())
        files_after_first = {p.name for p in mod.docs_dir().glob("*.txt")}
        self.assertEqual(len(files_after_first), 2)

        a.write_text("alpha changed with a new body", encoding="utf-8")
        b.unlink()
        result = mod.materialize(mod.collect_documents())
        self.assertEqual(result["changed"], 1)
        files_after_second = {p.name for p in mod.docs_dir().glob("*.txt")}
        self.assertEqual(len(files_after_second), 1)
        self.assertNotEqual(files_after_first, files_after_second)

    def test_index_reports_unchanged_without_calling_autoindex(self):
        self.write("a.md", "alpha")
        with unittest.mock.patch.object(mod, "xerj_available", return_value=True), \
             unittest.mock.patch.object(mod, "run_autoindex", return_value="ok") as runner:
            first = mod.index()
            self.assertEqual(first["xerj"], "ok")
            runner.assert_called_once()
            runner.reset_mock()
            second = mod.index()
            self.assertEqual(second["xerj"], "unchanged")
            runner.assert_not_called()

    def test_offline_index_never_attempts_autoindex(self):
        self.write("a.md", "alpha")
        with unittest.mock.patch.object(mod, "xerj_available", return_value=False), \
             unittest.mock.patch.object(mod, "run_autoindex", side_effect=AssertionError("must not run")) as runner:
            result = mod.index()
        self.assertEqual(result["xerj"], "offline")
        runner.assert_not_called()


class FallbackAndClient(Base):
    def test_local_fallback_ranks_token_overlap(self):
        self.write("vulkan.md", "# Vulkan\nPipeline cache und Shader.")
        self.write("groceries.txt", "milk eggs bread")
        mod.materialize(mod.collect_documents())
        hits = mod.fallback_search("vulkan pipeline cache", 5)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "vulkan.md")
        self.assertGreater(hits[0]["score"], 0)
        self.assertEqual(mod.fallback_search("zzzz-nothing", 5), [])

    def test_search_uses_fallback_when_xerj_is_down(self):
        self.write("vulkan.md", "Pipeline cache")
        mod.materialize(mod.collect_documents())
        with unittest.mock.patch.object(mod, "xerj_available", return_value=False), \
             unittest.mock.patch.object(mod, "xerj_search", side_effect=AssertionError("no network")):
            hits = mod.search("pipeline cache", 5)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "vulkan.md")

    def test_xerj_client_maps_es_hits_back_to_documents(self):
        self.write("vulkan.md", "# Vulkan\nPipeline cache und Shader.")
        mod.materialize(mod.collect_documents())
        state = json.loads(mod.state_path().read_text(encoding="utf-8"))
        rel = next(v["file"] for v in state.values())
        fake = {"hits": {"hits": [{"_score": 9.5, "_source": {"ax_path": rel, "title": "vulkan"},
                                   "fields": {"_passage": [{"text": "Pipeline cache passages"}]}}]}}
        with unittest.mock.patch.object(mod, "_http_json", return_value=fake):
            hits = mod.xerj_search("pipeline", 3)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["title"], "vulkan.md")
        self.assertEqual(hits[0]["score"], 9.5)
        self.assertIn("Pipeline cache", hits[0]["sub"])

    def test_search_prefers_xerj_and_falls_back_on_empty_result(self):
        with unittest.mock.patch.object(mod, "xerj_available", return_value=True), \
             unittest.mock.patch.object(mod, "xerj_search", return_value=[{"title": "from-xerj"}]) as client, \
             unittest.mock.patch.object(mod, "fallback_search", return_value=[{"title": "local"}]):
            self.assertEqual(mod.search("q", 3)[0]["title"], "from-xerj")
            client.return_value = []
            self.assertEqual(mod.search("q", 3)[0]["title"], "local")

    def test_xerj_client_rejects_malformed_payload(self):
        with unittest.mock.patch.object(mod, "_http_json", return_value={"hits": {"hits": "nope"}}):
            self.assertEqual(mod.xerj_search("q", 3), [])

    def test_no_node_is_noticed_without_loading_the_http_client(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            closed_port = probe.getsockname()[1]
        code = ("import importlib.util as u, sys; s = u.spec_from_file_location('sem', sys.argv[1]); "
                "m = u.module_from_spec(s); s.loader.exec_module(m); "
                "print(m.xerj_available(sys.argv[2]), 'http.client' in sys.modules)")
        out = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(SCRIPT), f"http://127.0.0.1:{closed_port}"],
                             capture_output=True, text=True, timeout=30, check=True).stdout.split()
        self.assertEqual(out, ["False", "False"])

    def test_a_running_node_is_still_asked_over_http(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer

        class Ok(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200 if self.server.healthy else 503)
                self.send_header("Content-Length", "0")
                self.end_headers()

        srv = HTTPServer(("127.0.0.1", 0), Ok)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}"
            srv.healthy = True
            self.assertTrue(mod.xerj_available(url, timeout=2))
            srv.healthy = False
            self.assertFalse(mod.xerj_available(url, timeout=2))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_available_probe_never_raises(self):
        with unittest.mock.patch.object(mod.http.client, "HTTPConnection", side_effect=OSError("down")):
            self.assertFalse(mod.xerj_available("http://127.0.0.1:9200"))


class Documents(Base):
    def test_screenshot_metadata_is_collected_from_the_search_db(self):
        shot = self.home / "Screenshot-test.png"
        shot.write_bytes(b"\x89PNG")
        db_dir = self.cache / "macbar" / "screenshot-search"
        db_dir.mkdir(parents=True)
        db = sqlite3.connect(db_dir / "index.sqlite3")
        db.execute("CREATE TABLE shots(path TEXT, title TEXT, description TEXT, tags TEXT, ocr TEXT, modified INTEGER)")
        db.execute("INSERT INTO shots VALUES (?,?,?,?,?,?)",
                   (str(shot), "Displays panel", "Monitor arrangement", "settings", "Main monitor", 1700000000000000000))
        db.commit()
        db.close()
        docs = mod.collect_documents()
        shots = [d for d in docs if d["kind"] == "screenshot"]
        self.assertEqual(len(shots), 1)
        self.assertIn("Displays panel", shots[0]["text"])
        self.assertEqual(shots[0]["path"], str(shot))

    def test_clipboard_documents_skip_binary_entries(self):
        text = "123\tsome copied text\n124\t[[ binary data 1KiB png ]]\n"
        with unittest.mock.patch.object(mod.shutil, "which", return_value="/usr/bin/cliphist"), \
             unittest.mock.patch.object(mod, "_run_text", return_value=text):
            docs = REAL_CLIPBOARD_DOCUMENTS()
        self.assertEqual([d["title"] for d in docs], ["some copied text"])


if __name__ == "__main__":
    unittest.main()
