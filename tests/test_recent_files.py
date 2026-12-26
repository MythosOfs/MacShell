"""Golden test for MacShell/assets/recent-files.sh: the recently-used.xbel part (one `date` for all bookmarks)."""
import pathlib
import subprocess
import tempfile
import time
import unittest
from urllib.parse import quote

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "MacShell" / "assets" / "recent-files.sh"


class RecentFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.proj = self.home / "proj"
        (self.proj / "dir").mkdir(parents=True)
        for name in ("a b.txt", "old.txt", "nots.txt", "tab\tname.txt", "line\nbreak.txt"):
            (self.proj / name).write_text("x", encoding="utf-8")
        (self.home / "data").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, bookmarks):
        rows = "".join(f'<bookmark href="file://{quote(str(self.proj / name))}"{attrs}>\n' for name, attrs in bookmarks)
        (self.home / "data" / "recently-used.xbel").write_text("<xbel>\n" + rows + "</xbel>\n", encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "XDG_DATA_HOME": str(self.home / "data"), "TZ": "UTC"}
        out = subprocess.run(["bash", str(SCRIPT), "40"], env=env, capture_output=True, text=True, timeout=30,
                             check=True).stdout
        hits = {}
        for line in out.splitlines():
            epoch, kind, path = line.split("\t")              # exactly three fields: nothing was injected
            if path.startswith(str(self.proj) + "/"):
                hits[path[len(str(self.proj)) + 1:]] = (int(epoch), kind)
        return hits

    def test_bookmarks_keep_their_own_timestamp_and_kind(self):
        midnight_before = int(time.time()) // 86400 * 86400
        hits = self.run_script([
            ("a b.txt", ' visited="2026-01-02T03:04:05Z"'),
            ("missing.txt", ' visited="2026-01-02T03:04:06Z"'),
            ("tab\tname.txt", ' visited="2026-01-02T03:04:07Z"'),
            ("line\nbreak.txt", ' visited="2026-01-02T03:04:08Z"'),
            ("nots.txt", ""),
            ("dir", ' added="2026-01-01T00:00:00Z" modified="2026-01-03T00:00:00Z"'),
        ])
        midnight_after = int(time.time()) // 86400 * 86400
        nots = hits.pop("nots.txt")
        self.assertIn(nots, {(midnight_before, "f"), (midnight_after, "f")})
        self.assertEqual(hits, {"a b.txt": (1767323045, "f"), "dir": (1767398400, "d")})

    def test_a_rejected_date_drops_only_its_own_bookmark(self):
        hits = self.run_script([
            ("a b.txt", ' visited="2026-01-02T03:04:05Z"'),
            ("old.txt", ' modified="not-a-date"'),
            ("dir", ' modified="2026-01-03T00:00:00Z"'),
        ])
        self.assertEqual(hits, {"a b.txt": (1767323045, "f"), "dir": (1767398400, "d")})


if __name__ == "__main__":
    unittest.main()
