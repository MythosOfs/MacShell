"""MacLock spotify-canvas: the canvaz-cache metadata reply must be bounded (#359).

The track-canvas lookup POSTed to spclient answers with a small protobuf. Before the fix it used a bare
resp.read(), so a misbehaving/malicious endpoint could make the lock screen buffer an unbounded body.
"""
import importlib.util
import pathlib
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODULE = ROOT / "MacLock" / "spotify-canvas.py"


def load():
    spec = importlib.util.spec_from_file_location("spotify_canvas_item503", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeResponse:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]

    def geturl(self):
        return "https://spclient.wg.spotify.com/canvaz-cache/v0/canvases"


class CanvasMetadataLimitTest(unittest.TestCase):
    def test_oversized_metadata_reply_is_refused(self):
        mod = load()
        with tempfile.TemporaryDirectory() as d:
            oversized = b"x" * (mod.MAX_CANVAZ_BYTES + 1)
            with unittest.mock.patch.object(mod, "get_token", lambda *a, **k: "token"), \
                    unittest.mock.patch.object(mod.urllib.request, "urlopen", lambda *a, **k: FakeResponse(oversized)):
                self.assertIsNone(mod.fetch_canvas("track123", d))
            # it must fail cleanly, not cache a bogus "no canvas" marker
            self.assertFalse((pathlib.Path(d) / "track123.none").exists())

    def test_metadata_read_is_bounded_at_the_call_site(self):
        src = MODULE.read_text(encoding="utf-8")
        self.assertIn("resp.read(MAX_CANVAZ_BYTES + 1)", src)
        self.assertIn("canvaz metadata exceeded the size limit", src)


if __name__ == "__main__":
    unittest.main()
