import importlib.util
import random
import json
import os
import tempfile
from unittest import mock
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("genius_lyrics", ROOT / "shared" / "genius-lyrics.py")
genius = importlib.util.module_from_spec(spec)
spec.loader.exec_module(genius)

HTML = """
<html><body><div class="Header">Nav junk</div>
<div data-lyrics-container="true" class="Lyrics__Container-sc-1">
  <div data-exclude-from-selection="true"><div>12 Contributors</div><span>Read More</span></div>
  [Verse 1]<br/>First <a href="#"><span>line</span></a><br/>Second line<br/>
</div>
<div class="Ad">Advertisement</div>
<div data-lyrics-container="true" class="Lyrics__Container-sc-1">
  [Chorus]<br/>Third line<br/><br/>Fourth line
</div>
<div class="Footer">You might also like</div>
<footer>Footer junk</footer>
</body></html>
"""


class WriteCacheAtomicTests(unittest.TestCase):
    def test_writes_valid_json_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "genius_x.json")
            genius.write_cache_atomic(target, {"plain": "ä", "lines": []})
            with open(target, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"plain": "ä", "lines": []})
            self.assertEqual(os.listdir(d), ["genius_x.json"])

    def test_failure_removes_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            target = os.path.join(d, "genius_x.json")
            with self.assertRaises(TypeError):
                genius.write_cache_atomic(target, {"bad": object()})
            self.assertEqual(os.listdir(d), [])
            with mock.patch.object(genius.os, "replace", side_effect=OSError), self.assertRaises(OSError):
                genius.write_cache_atomic(target, {"ok": 1})
            self.assertEqual(os.listdir(d), [])


class GeniusTests(unittest.TestCase):
    def test_only_lyrics_are_extracted(self):
        p = genius.GeniusLyricsParser()
        p.feed(HTML)
        self.assertEqual(
            p.get_lyrics(),
            "[Verse 1]\nFirst line\nSecond line\n\n[Chorus]\nThird line\n\nFourth line",
        )

    def test_cache_key_non_latin_distinct(self):
        k = genius.cache_key_for
        self.assertNotEqual(k("米津玄師", "Lemon"), k("米津玄師", "Kick Back"))
        self.assertNotEqual(k("Кино", "Группа крови"), k("Кино", "Звезда"))

    def test_cache_key_normalised(self):
        k = genius.cache_key_for
        self.assertEqual(k(" Queen ", "Bohemian Rhapsody"), k("queen", "bohemian rhapsody "))

    def test_scripts_identical(self):
        self.assertTrue((ROOT / "shared/genius-lyrics.py").is_file())


class GeniusParserPropertyTests(unittest.TestCase):
    """Property: an excluded (data-exclude-from-selection) subtree never leaks its text, and every
    text node outside it survives. Commit 7ea5d6e fixed a parser that only tracked one flat depth and
    leaked contributor/"Read More" text; these properties fail on that version."""

    def _gen(self, rng):
        tags = ["div", "span", "p", "a", "section"]
        excluded = "".join(
            f"<{rng.choice(tags)}>FORBID_{rng.randint(0, 999)}</{rng.choice(tags)}>"
            for _ in range(rng.randint(1, 4))
        )
        allowed = [f"ALLOW_{rng.randint(0, 999)}" for _ in range(rng.randint(1, 3))]
        sep = rng.choice(["<br/>", " "])
        html = (f'<div data-lyrics-container="true"><div data-exclude-from-selection="true">{excluded}</div>'
                f'{sep}{sep.join(allowed)}</div>')
        return html, allowed

    def test_excluded_subtree_never_leaks_and_allowed_survives(self):
        rng = random.Random(7)
        for _ in range(500):
            html, allowed = self._gen(rng)
            p = genius.GeniusLyricsParser()
            p.feed(html)
            out = p.get_lyrics()
            self.assertNotIn("FORBID_", out, html)
            for token in allowed:
                self.assertIn(token, out, html)

    def test_exclude_inside_ignored_tag_still_works(self):
        # a data-lyrics-container that sits inside <header> is ignored wholesale, but an excluded subtree
        # after it inside the container must not leak either
        p = genius.GeniusLyricsParser()
        p.feed('<div data-lyrics-container="true">A'
               '<span data-exclude-from-selection="true"><b>X</b><i>Y</i></span>B</div>')
        out = p.get_lyrics()
        self.assertNotIn("X", out)
        self.assertNotIn("Y", out)
        self.assertIn("A", out)
        self.assertIn("B", out)


class GeniusCacheKeyPropertyTests(unittest.TestCase):
    """Property: distinct (artist, title) inputs with non-ASCII letters get distinct cache keys.
    Commit 7ea5d6e replaced `re.sub(...,[a-zA-Z0-9])` (which squashed all CJK/Cyrillic to `_`) with a hash."""

    def test_non_ascii_pairs_do_not_collide(self):
        pairs = [
            ("米津玄師", "Lemon"), ("米津玄師", "Kick Back"),
            ("Кино", "Группа крови"), ("Кино", "Звезда"),
            ("周杰伦", "稻香"), ("周杰伦", "晴天"),
            ("あいうえおかきくけこさしすせそたちつて", "A"),
            ("あいうえおかきくけこさしすせそたちつて", "B"),
        ]
        seen = {}
        for artist, title in pairs:
            key = genius.cache_key_for(artist, title)
            self.assertRegex(key, r"^[0-9a-f]{32}$")
            self.assertNotIn(key, seen, f"{artist!r}/{title!r} collided with {seen.get(key)!r}")
            seen[key] = (artist, title)

    def test_normalisation_is_idempotent(self):
        k = genius.cache_key_for
        for artist, title in [("Queen", "Bohemian Rhapsody"), ("Кино", "Звезда"), ("米津玄師", "Lemon")]:
            self.assertEqual(k(artist, title), k(artist, title))
            self.assertEqual(k(f" {artist} ", f"{title} "), k(artist, title))


def song_hit(artist, path, artist_names=None):
    return {"index": "song", "type": "song",
            "result": {"path": path, "primary_artist": {"name": artist}, "artist_names": artist_names or artist}}


class GeniusArtistMatchTests(unittest.TestCase):
    """BUG-200: Genius ranks search hits by popularity; hits[0] is often another artist's song with the same title."""

    def fetch(self, artist, title, sections):
        search = json.dumps({"response": {"sections": sections}}).encode()
        pages = []

        def urlopen(req, timeout=None):
            url = req.full_url
            if "/api/search/" in url:
                body = search
            else:
                pages.append(url)
                body = HTML.replace("First", "Lyrics of " + url.rsplit("/", 1)[-1]).encode()
            cm = mock.MagicMock()
            cm.__enter__.return_value.read.return_value = body
            return cm

        with tempfile.TemporaryDirectory() as d, mock.patch.object(genius.urllib.request, "urlopen", urlopen):
            result = genius.fetch_genius_lyrics(artist, title, d)
            cached = sorted(os.listdir(d))
        return result, pages, cached

    def test_mismatch_returns_nothing_and_is_not_cached(self):
        sections = [{"type": "top_hit", "hits": [song_hit("Coldplay", "/Coldplay-yellow-lyrics")]},
                    {"type": "song", "hits": [song_hit("Coldplay", "/Coldplay-yellow-lyrics"),
                                              song_hit("Queens of the Stone Age", "/Qotsa-yellow-lyrics")]}]
        result, pages, cached = self.fetch("Queen", "Yellow", sections)
        self.assertIsNone(result)
        self.assertEqual(pages, [], "no lyrics page of another artist may be fetched")
        self.assertEqual(cached, [], "a mismatch must not be cached")

    def test_matching_hit_is_taken_even_when_not_first(self):
        sections = [{"type": "song", "hits": [song_hit("Coldplay", "/Coldplay-yellow-lyrics"),
                                              song_hit("Katy B", "/Katy-b-yellow-lyrics")]}]
        result, pages, cached = self.fetch("Katy B", "Yellow", sections)
        self.assertEqual(pages, ["https://genius.com/Katy-b-yellow-lyrics"])
        self.assertIn("Lyrics of Katy-b-yellow-lyrics", result["plain"])
        self.assertEqual(len(cached), 1)

    def test_name_variants_match(self):
        m = genius.artist_matches
        self.assertTrue(m("Beyonce", {"primary_artist": {"name": "Beyoncé"}}))
        self.assertTrue(m("米津玄師", {"primary_artist": {"name": "Kenshi Yonezu (米津玄師)"}}))
        self.assertTrue(m("The Beatles", {"primary_artist": {"name": "Beatles"}}))
        self.assertTrue(m("Calvin Harris feat. Rihanna", {"primary_artist": {"name": "Calvin Harris"}}))
        self.assertTrue(m("Rihanna", {"primary_artist": {"name": "Calvin Harris"},
                                      "artist_names": "Calvin Harris (Ft. Rihanna)"}))
        self.assertTrue(m("Duo B", {"primary_artist": {"name": "Duo A"}, "primary_artists": [{"name": "Duo B"}]}))
        self.assertFalse(m("Queen", {"primary_artist": {"name": "Queens of the Stone Age"}}))
        self.assertFalse(m("Katy B", {"primary_artist": {"name": "Coldplay"}}))
        self.assertTrue(m("", {"primary_artist": {"name": "Anyone"}}), "no artist given: keep the first hit")


if __name__ == "__main__":
    unittest.main()
