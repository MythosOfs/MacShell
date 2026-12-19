#!/usr/bin/env python3
"""
Spotify Canvas Fetcher for MacLock Animated Lock Screen
Downloads looping canvas video for supported Spotify music and caches in ~/.cache/maclock/canvas/
Outputs the local .mp4 path to stdout if found.
"""

import sys
import os
import re
import json
import stat
import urllib.error
import urllib.parse
import urllib.request
import subprocess
import tempfile
import time

MAX_TOKEN_BYTES = 256 * 1024
MAX_CANVAS_BYTES = 20 * 1024 * 1024
MAX_CANVAZ_BYTES = 2 * 1024 * 1024     # the canvaz-cache reply is a small protobuf; never buffer an unbounded body
MAX_CANVAS_FILES = 16
MAX_CANVAS_CACHE_BYTES = 64 * 1024 * 1024
ERROR_LOG_MAX_BYTES = 64 * 1024
ALLOWED_HOST_SUFFIXES = ("scdn.co", "spotifycdn.com", "spotify.com")


def _host_allowed(host):
    host = (host or "").lower().rstrip(".")
    return bool(host) and any(host == s or host.endswith("." + s) for s in ALLOWED_HOST_SUFFIXES)


class _AllowedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that would carry Cookie/Authorization headers to an untrusted host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or not _host_allowed(target.hostname):
            raise urllib.error.HTTPError(newurl, code, "redirect to a host outside the allowlist", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


urllib.request.install_opener(urllib.request.build_opener(_AllowedRedirectHandler()))

def get_track_id(raw):
    raw = raw.strip()
    # If format is spotify:track:XXX
    m = re.search(r'spotify:track:([a-zA-Z0-9]{22})', raw)
    if m:
        return m.group(1)
    # If standard 22-char base62
    if re.match(r'^[a-zA-Z0-9]{22}$', raw):
        return raw
    # If URL
    m = re.search(r'track/([a-zA-Z0-9]{22})', raw)   # open.spotify.com/track/ID and /com/spotify/track/ID
    if m:
        return m.group(1)
    return None

def discover_spotify_track_id():
    """Read Spotify's standard MPRIS URL if Quickshell exposed only a generic track ID."""
    try:
        players = subprocess.run(["playerctl", "-l"], capture_output=True, text=True, timeout=3, check=False)
        for player in players.stdout.splitlines():
            if "spotify" not in player.lower():
                continue
            result = subprocess.run(
                ["playerctl", "-p", player, "metadata", "xesam:url"],
                capture_output=True, text=True, timeout=3, check=False
            )
            track_id = get_track_id(result.stdout)
            if track_id:
                return track_id
    except (OSError, subprocess.SubprocessError):
        pass
    return None

def _atomic_write_bytes(target_path, data):
    directory = os.path.dirname(os.path.abspath(target_path)) or "."
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".tmp-", delete=False) as f:
            tmp_path = f.name
            f.write(data)
        os.replace(tmp_path, target_path)
        tmp_path = None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def log_err(cache_dir, msg):
    """Keep the last failure reason in <cache>/last-error.log so a missing Canvas can be diagnosed."""
    try:
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, "last-error.log")
        with open(path, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
        # Rotate/truncate the diagnostic log so a persistently failing provider cannot grow it without bound.
        try:
            if os.path.getsize(path) > ERROR_LOG_MAX_BYTES:
                with open(path, "rb") as f:
                    f.seek(max(0, os.path.getsize(path) - ERROR_LOG_MAX_BYTES // 2))
                    tail = f.read()
                nl = tail.find(b"\n")
                if nl >= 0:
                    tail = tail[nl + 1:]
                _atomic_write_bytes(path, tail)
        except OSError:
            pass
    except OSError:
        pass


def prune(cache_dir, count, limit, min_age=0, suffixes=(".mp4",)):
    """Keep the newest cached canvases within count/byte limits; negative markers are handled separately."""
    now = time.time()
    entries = []
    for name in os.listdir(cache_dir):
        if name.startswith(".") or not name.endswith(suffixes):
            continue
        path = os.path.join(cache_dir, name)
        try:
            st = os.stat(path)
            if not stat.S_ISREG(st.st_mode):
                continue
        except OSError:
            continue
        entries.append((st.st_mtime, st.st_size, path))
    entries.sort(key=lambda e: e[0], reverse=True)
    total = 0
    for i, (mtime, size, path) in enumerate(entries):
        total += size
        if (i >= count or total > limit) and (min_age <= 0 or now - mtime >= min_age):
            try:
                os.unlink(path)
            except OSError:
                pass

def read_sp_dc():
    """Optional Spotify web-player cookie (sp_dc). Put it in ~/.config/maclock/sp_dc or $SP_DC."""
    v = os.environ.get("SP_DC", "").strip()
    if v:
        return v
    path = os.path.expanduser("~/.config/maclock/sp_dc")
    try:
        info = os.lstat(path)
    except OSError:
        return ""
    # A cookie file must be a private, user-owned regular file: never read through a symlink or a world-readable file.
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or (stat.S_IMODE(info.st_mode) & 0o077)):
        return ""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            return os.read(fd, 4096).decode("utf-8", errors="replace").strip()
        finally:
            os.close(fd)
    except OSError:
        return ""

def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)

def ld(tag, payload):
    """Length-delimited protobuf field (handles lengths above 127)."""
    return bytes([(tag << 3) | 2]) + varint(len(payload)) + payload

def get_token(cache_dir, ua):
    sp_dc = read_sp_dc()
    # The anonymous web-player token endpoint now answers 403 "URL Blocked". A personal sp_dc cookie is the
    # supported opt-in; without it, fail locally instead of hammering a blocked endpoint for every track.
    if not sp_dc:
        log_err(cache_dir, "token unavailable: Spotify Canvas needs a personal sp_dc cookie (~/.config/maclock/sp_dc or $SP_DC)")
        return None
    urls = ["https://open.spotify.com/get_access_token?reason=transport&productType=web_player"]
    for url in urls:
        hdr = {"User-Agent": ua, "App-Platform": "WebPlayer", "Accept": "application/json", "Cookie": "sp_dc=" + sp_dc}
        try:
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw = resp.read(MAX_TOKEN_BYTES + 1)
            if len(raw) > MAX_TOKEN_BYTES:
                log_err(cache_dir, "token response exceeded the size limit")
                return None
            data = json.loads(raw.decode("utf-8", "ignore"))
            if data.get("accessToken"):
                return data["accessToken"]
            log_err(cache_dir, "token: no accessToken in response")
        except Exception as e:
            log_err(cache_dir, "token request failed: %r (sp_dc %s)" % (e, "set" if sp_dc else "not set"))
    return None

def fetch_canvas(track_id, cache_dir):
    os.makedirs(cache_dir, exist_ok=True)
    video_path = os.path.join(cache_dir, f"{track_id}.mp4")
    if os.path.exists(video_path) and os.path.getsize(video_path) > 1000:
        return video_path
    # tracks with no Canvas are remembered, so they are not asked for again every time
    miss = os.path.join(cache_dir, f"{track_id}.none")
    if os.path.exists(miss) and (time.time() - os.path.getmtime(miss)) < 7 * 86400:
        return None

    ua = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    token = get_token(cache_dir, ua)
    if not token:
        return None

    # EntityCanvazRequest { repeated Entity entities = 1 }  Entity { string entity_uri = 1 }
    entity = ld(1, f"spotify:track:{track_id}".encode("utf-8"))
    payload = ld(1, entity)
    hdr = {
        "User-Agent": "Spotify/8.9.0 Android/34 (Pixel 8)",
        "Content-Type": "application/x-protobuf",
        "Accept": "application/protobuf",
        "Authorization": f"Bearer {token}",
    }
    canvas_url = None
    try:
        req = urllib.request.Request("https://spclient.wg.spotify.com/canvaz-cache/v0/canvases",
                                     data=payload, headers=hdr, method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = resp.read(MAX_CANVAZ_BYTES + 1)
        if len(body) > MAX_CANVAZ_BYTES:
            log_err(cache_dir, "canvaz metadata exceeded the size limit")
            return None
        m = re.search(rb'https?://[a-zA-Z0-9\.\-\/_]+\.mp4', body)
        if m:
            canvas_url = m.group(0).decode("utf-8", "ignore")
        else:
            open(miss, "w").close()          # answered, but this track has no Canvas
            return None
    except Exception as e:
        log_err(cache_dir, "canvaz request failed: %r" % (e,))
        return None

    if not canvas_url or urllib.parse.urlsplit(canvas_url).scheme != "https" or not _host_allowed(urllib.parse.urlsplit(canvas_url).hostname):
        return None
    try:
        req_dl = urllib.request.Request(canvas_url, headers={"User-Agent": ua})
        with urllib.request.urlopen(req_dl, timeout=15) as resp:
            final = urllib.parse.urlsplit(resp.geturl())
            if final.scheme != "https" or not _host_allowed(final.hostname):
                log_err(cache_dir, "canvas redirect left the allowed hosts")
                return None
            content = resp.read(MAX_CANVAS_BYTES + 1)
        if len(content) > MAX_CANVAS_BYTES:
            log_err(cache_dir, "canvas exceeded the size limit")
            return None
        if len(content) > 1000:
            _atomic_write_bytes(video_path, content)
            prune(cache_dir, MAX_CANVAS_FILES, MAX_CANVAS_CACHE_BYTES, min_age=60)
            return video_path
    except Exception as e:
        log_err(cache_dir, "canvas download failed: %r" % (e,))
    return None

def main():
    if len(sys.argv) < 2:
        return

    raw = sys.argv[1].strip()
    track_id = get_track_id(raw)
    if not track_id:
        track_id = discover_spotify_track_id()
    default_cache = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "maclock", "canvas")
    cache_dir = sys.argv[2].strip() if len(sys.argv) > 2 else default_cache

    if not track_id:
        return

    video_path = fetch_canvas(track_id, cache_dir)
    if video_path and os.path.exists(video_path):
        print(video_path)

if __name__ == "__main__":
    main()
