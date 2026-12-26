#!/usr/bin/env python3
"""
Genius Lyrics Fetcher for MacShell and MacLock
Fetches lyrics from Genius token-free, caches results in JSON.
Output format: {"plain": str, "lines": [{"t": -1, "text": str}], "source": "genius"}
"""

import sys
import os
import re
import json
import stat
import hashlib
import tempfile
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_HTML_BYTES = 4 * 1024 * 1024
MAX_LYRICS_FILES = 256
TOTAL_BUDGET = 10.0                 # whole lookup in seconds; urlopen's timeout only bounds each single read
ALLOWED_HOST_SUFFIXES = ("genius.com",)


def _host_allowed(host):
    host = (host or "").lower().rstrip(".")
    return bool(host) and any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES)


class _AllowedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that leave genius.com (no cookie/auth leak to a third-party host)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or not _host_allowed(target.hostname):
            raise urllib.error.HTTPError(newurl, code, "redirect to a host outside the allowlist", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


urllib.request.install_opener(urllib.request.build_opener(_AllowedRedirectHandler()))

class GeniusLyricsParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.container_depth = 0
        self.skip_depth = 0
        self.lyrics_parts = []
        self.ignore_tags = {"script", "style", "header", "nav", "footer"}
        self.current_ignore = 0

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        if tag in self.ignore_tags:
            self.current_ignore += 1
            return
        if self.container_depth == 0:
            if tag not in VOID_TAGS and (attr_dict.get("data-lyrics-container") == "true"
                                         or "Lyrics__Container" in (attr_dict.get("class") or "")):
                self.container_depth = 1
                if self.lyrics_parts:
                    self.lyrics_parts.append("\n")
            return
        if tag == "br":
            if self.skip_depth == 0:
                self.lyrics_parts.append("\n")
            return
        if tag in VOID_TAGS:
            return
        self.container_depth += 1
        # Genius embeds a header (contributors, "Read More") inside the lyrics container
        if self.skip_depth > 0 or attr_dict.get("data-exclude-from-selection") == "true":
            self.skip_depth += 1
        elif tag in ("p", "div"):
            self.lyrics_parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.ignore_tags:
            self.current_ignore = max(0, self.current_ignore - 1)
            return
        if tag in VOID_TAGS or self.container_depth == 0:
            return
        if self.skip_depth > 0:
            self.skip_depth -= 1
        elif tag in ("p", "div"):
            self.lyrics_parts.append("\n")
        self.container_depth -= 1

    def handle_data(self, data):
        if self.current_ignore == 0 and self.container_depth > 0 and self.skip_depth == 0:
            self.lyrics_parts.append(data)

    def get_lyrics(self):
        text = "".join(self.lyrics_parts)
        # Normalize whitespace and excessive newlines
        lines = [line.strip() for line in text.split("\n")]
        # Remove consecutive blank lines
        cleaned = []
        for line in lines:
            if line:
                cleaned.append(line)
            elif cleaned and cleaned[-1] != "":
                cleaned.append("")
        return "\n".join(cleaned).strip()

def clean_title(title):
    # Remove (feat. X), [Remastered], etc., including nested groups.
    t = title
    while True:
        updated = re.sub(r'\([^()]*\)|\[[^\[\]]*\]', '', t)
        if updated == t:
            break
        t = updated
    t = re.sub(r' - .*$', '', t)
    return t.strip()

def cache_key_for(artist, title):
    # hashed so non-Latin titles (Japanese, Cyrillic, ...) do not collapse onto one file
    raw = f"{artist.strip().casefold()}\0{title.strip().casefold()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

def write_cache_atomic(cache_file, result):
    """Write the cache through a temp file; the temp file never outlives a failed write."""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(cache_file) or ".", prefix=".genius-", delete=False) as f:
            tmp_path = f.name
            json.dump(result, f, ensure_ascii=False)
        os.replace(tmp_path, cache_file)
        tmp_path = None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def prune_lyrics_cache(cache_dir, limit=MAX_LYRICS_FILES):
    """Keep the newest lyrics cache files so an endless stream of tracks cannot fill the disk."""
    try:
        entries = []
        for name in os.listdir(cache_dir):
            if not (name.startswith("genius_") and name.endswith(".json")):
                continue
            path = os.path.join(cache_dir, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            entries.append((st.st_mtime, path))
        entries.sort(key=lambda e: e[0], reverse=True)
        for _, path in entries[limit:]:
            try:
                os.unlink(path)
            except OSError:
                pass
    except OSError:
        pass

ARTIST_SPLIT = re.compile(r"\s*(?:,|&|;|/|\+|\bfeat\.?|\bft\.?|\bfeaturing\b|\bwith\b|\bx\b)\s*", re.IGNORECASE)

def artist_tokens(name):
    """Words of a name, case- and accent-folded ("Beyoncé" -> ["beyonce"])."""
    s = unicodedata.normalize("NFKD", str(name or "")).casefold()
    return re.findall(r"\w+", "".join(ch for ch in s if not unicodedata.combining(ch)))

def _contains(seq, sub):
    return bool(sub) and any(seq[i:i + len(sub)] == sub for i in range(len(seq) - len(sub) + 1))

def artist_matches(requested, result):
    """True if a Genius search hit is by the requested artist. Genius ranks by popularity, so hits[0] for a less
    known artist is often another artist's song with the same title. An empty request accepts the first hit."""
    wanted = [artist_tokens(p) for p in [requested] + ARTIST_SPLIT.split(requested or "")]
    wanted = [w for w in wanted if w]
    if not wanted:
        return True
    names = [(result.get("primary_artist") or {}).get("name"), result.get("artist_names")]
    names += [a.get("name") for a in result.get("primary_artists") or [] if isinstance(a, dict)]
    have = [artist_tokens(n) for n in names if isinstance(n, str)]
    # whole words in order, either way round: "Beatles" ~ "The Beatles", "米津玄師" ~ "Kenshi Yonezu (米津玄師)",
    # but "Queen" !~ "Queens of the Stone Age"
    return any(_contains(h, w) or _contains(w, h) for w in wanted for h in have)

def fetch_genius_lyrics(artist, title, cache_dir):
    os.makedirs(cache_dir, exist_ok=True)
    cache_key = cache_key_for(artist, title)
    cache_file = os.path.join(cache_dir, f"genius_{cache_key}.json")

    if os.path.exists(cache_file) and os.path.getsize(cache_file) > 10:
        try:
            with open(cache_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    headers = {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    }

    query = f"{artist} {clean_title(title)}".strip()
    search_url = "https://genius.com/api/search/multi?q=" + urllib.parse.quote(query)

    try:
        req = urllib.request.Request(search_url, headers=headers)
        with urllib.request.urlopen(req, timeout=7) as resp:
            raw_json = resp.read(MAX_JSON_BYTES + 1)
        if len(raw_json) > MAX_JSON_BYTES:
            return None
        data = json.loads(raw_json.decode("utf-8", "ignore"))

        song_path = None
        sections = data.get("response", {}).get("sections", [])
        for sec in sections:
            if sec.get("type") == "song":
                for hit in sec.get("hits", []):
                    res = hit.get("result", {})
                    if artist_matches(artist, res):
                        song_path = res.get("path")
                        break
                if song_path:
                    break

        if not (isinstance(song_path, str) and song_path.startswith("/") and not song_path.startswith("//")):
            return None

        song_url = f"https://genius.com{song_path}"
        req_page = urllib.request.Request(song_url, headers=headers)
        with urllib.request.urlopen(req_page, timeout=8) as page_resp:
            raw_html = page_resp.read(MAX_HTML_BYTES + 1)
        if len(raw_html) > MAX_HTML_BYTES:
            return None
        html = raw_html.decode("utf-8", "ignore")

        parser = GeniusLyricsParser()
        parser.feed(html)
        lyrics_text = parser.get_lyrics()

        if not lyrics_text or len(lyrics_text) < 20:
            # Fallback regex extraction if class structure slightly differed
            containers = re.findall(r'<div[^>]*data-lyrics-container="true"[^>]*>(.*?)</div>', html, re.DOTALL)
            if containers:
                raw = "\n".join(containers)
                raw = re.sub(r'<br\s*/?>', '\n', raw)
                raw = re.sub(r'<[^>]+>', '', raw)
                lyrics_text = raw.strip()

        if lyrics_text and len(lyrics_text) >= 20:
            lines_data = []
            for l in lyrics_text.split("\n"):
                s = l.strip()
                if s:
                    lines_data.append({"t": -1, "text": s})

            result = {
                "plain": lyrics_text,
                "lines": lines_data,
                "source": "genius"
            }
            write_cache_atomic(cache_file, result)
            prune_lyrics_cache(cache_dir)
            return result
    except Exception as e:
        pass

    return None

def main():
    if len(sys.argv) < 3:
        print(json.dumps({}))
        return

    artist = sys.argv[1].strip()
    title = sys.argv[2].strip()
    cache_dir = sys.argv[3].strip() if len(sys.argv) > 3 else os.path.expanduser("~/.cache/macshell/lyrics")

    found = []
    worker = threading.Thread(target=lambda: found.append(fetch_genius_lyrics(artist, title, cache_dir)), daemon=True)
    worker.start()
    worker.join(TOTAL_BUDGET)
    print(json.dumps((found and found[0]) or {}, ensure_ascii=False), flush=True)
    if worker.is_alive():
        os._exit(0)                         # a stuck DNS lookup or a trickling server must not hold the process

if __name__ == "__main__":
    main()
