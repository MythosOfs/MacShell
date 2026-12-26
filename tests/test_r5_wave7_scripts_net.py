"""R5-Wave 7: non-AI shell scripts, updater and network fetchers.

Black-box and source-level regressions for:
1. brightness.sh DDC cache kept on success, invalidated on setvcp failure, atomic write
2. recent-files.sh single find pass, XML entity decode + literal backslash handling
3. open-path.sh ``--`` before paths for gio (xdg-open knows no ``--``) and ``--no-markup`` for zenity
4. record.sh empty path guard, ``dirname --`` and numeric pid validation
5. check-update.sh semver comparison (1.0.0-rc1 < 1.0.0) and JSON escaping
6. macshell-update token via pipe fd (not disk), single-quoted trap with global _UPDATE_TMP
7. spotify-canvas.py / genius-lyrics.py redirect allowlist, byte caps, cache pruning
8. macshell-wallsupervisor.sh .paused cleanup, MAX_EVENT_LINE cap, quoted input-ipc-server
"""
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
BRIGHT = ASSETS / "brightness.sh"
RECENT = ASSETS / "recent-files.sh"
OPEN_PATH = ASSETS / "open-path.sh"
RECORD = ASSETS / "record.sh"
CHECK_UPDATE = ASSETS / "check-update.sh"
UPDATE = ROOT / "MacShell" / "macshell-update"
SPOTIFY = ROOT / "MacLock" / "spotify-canvas.py"
GENIUS = ROOT / "shared" / "genius-lyrics.py"
WALLSUP = ROOT / "hypr-macshell" / "scripts" / "macshell-wallsupervisor.sh"

BASE_PATH = "/usr/bin:/bin"


def write_exe(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def load_module(name, path):
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="r5w7-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.run_dir = self.tmp / "run"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        for d in (self.home, self.run_dir, self.bin, self.logs):
            d.mkdir(parents=True)

    def env(self, **extra):
        e = {
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CONFIG_HOME": str(self.tmp / "config"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "TMPDIR": str(self.tmp / "tmp"),
            "PATH": f"{self.bin}:{BASE_PATH}",
            "LOG": str(self.logs),
        }
        (self.tmp / "tmp").mkdir(exist_ok=True)
        e.update(extra)
        return e


class BrightnessCacheTests(Base):
    def setUp(self):
        super().setUp()
        # Make sure a real brightnessctl can never leak into the test.
        write_exe(self.bin / "brightnessctl", "#!/bin/sh\nexit 1\n")
        write_exe(self.bin / "ddcutil", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/ddcutil.log"
case "$*" in
    *detect*) printf 'Display 1\\nDisplay 2\\n' ;;
    *setvcp*) [ -n "${FAIL_SET:-}" ] && exit 1; exit 0 ;;
    *getvcp*) printf 'VCP 10 C 50 100\\n' ;;
esac
exit 0
""")
        self.cache = self.run_dir / "macshell-ddc-displays"

    def run_bright(self, *args, **extra):
        return subprocess.run(["/bin/sh", str(BRIGHT), *args], env=self.env(**extra),
                              capture_output=True, text=True, timeout=20)

    def test_cache_is_kept_when_all_setvcp_succeed(self):
        self.cache.write_text("1\n2\n", encoding="utf-8")
        r = self.run_bright("set", "50")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.cache.exists(), "successful setvcp must not invalidate the DDC cache")
        self.assertEqual(self.cache.read_text(encoding="utf-8"), "1\n2\n")
        log = (self.logs / "ddcutil.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("setvcp 10 50"), 2, log)

    def test_cache_is_invalidated_when_a_setvcp_fails(self):
        self.cache.write_text("1\n2\n", encoding="utf-8")
        r = self.run_bright("set", "50", FAIL_SET="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.cache.exists(), "failed setvcp must drop the DDC cache")

    def test_detect_result_is_cached_atomically_and_reused(self):
        r = self.run_bright("get")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "ddc 50")
        self.assertEqual(self.cache.read_text(encoding="utf-8"), "1\n2\n")
        leftovers = [p.name for p in self.run_dir.iterdir() if ".tmp." in p.name]
        self.assertEqual(leftovers, [])
        r = self.run_bright("get")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "ddcutil.log").read_text(encoding="utf-8")
        self.assertEqual(log.count("detect --brief"), 1, "second get must reuse the cache")
        src = BRIGHT.read_text(encoding="utf-8")
        self.assertIn("mv -f -- \"$tmp\" \"$cache\"", src)


class RecentFilesTests(Base):
    def test_xml_entities_and_literal_backslash_paths_are_found(self):
        dl = self.home / "Downloads"
        dl.mkdir()
        # Keep these outside every directory find traverses, so only the XBEL decode can report them.
        outside = self.tmp / "outside"
        outside.mkdir()
        amp = outside / "Tom & Jerry.txt"
        slash = outside / "back\\slash.txt"
        for p in (amp, slash):
            p.write_text("x", encoding="utf-8")
        data = self.tmp / "data"
        data.mkdir()
        # XML attribute form uses &amp; for the ampersand; backslash is a literal path character.
        href_amp = str(amp).replace("&", "&amp;")
        xbel = (
            "<xbel>\n"
            f'<bookmark href="file://{href_amp}" visited="2026-01-02T03:04:05Z">\n'
            f'<bookmark href="file://{slash}" visited="2026-01-02T03:04:06Z">\n'
            "</xbel>\n"
        )
        (data / "recently-used.xbel").write_text(xbel, encoding="utf-8")
        r = subprocess.run(["bash", str(RECENT), "40"],
                           env=self.env(XDG_DATA_HOME=str(data)), capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        paths = [line.split("\t", 2)[2] for line in r.stdout.splitlines() if line.count("\t") == 2]
        self.assertIn(str(amp), paths)
        self.assertIn(str(slash), paths)

    def test_single_find_pass_per_directory(self):
        (self.home / "Downloads").mkdir()
        (self.home / "Downloads" / "x.txt").write_text("x", encoding="utf-8")
        find_log = self.logs / "find.log"
        write_exe(self.bin / "find", f"""#!/bin/sh
printf '%s\\n' "$*" >> "{find_log}"
exec /usr/bin/find "$@"
""")
        r = subprocess.run(["bash", str(RECENT), "20"],
                           env=self.env(FIND_LOG=str(find_log)), capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = [l for l in find_log.read_text(encoding="utf-8").splitlines() if "Downloads" in l]
        self.assertEqual(len(calls), 1, calls)
        src = RECENT.read_text(encoding="utf-8")
        self.assertNotIn("-type f -printf '%T@\\t%C@\\tf\\t%p\\n' 2>/dev/null\n        find", src)
        self.assertNotIn(str(self.home / "Downloads") + "\t", r.stdout,
                         "the scanned directory itself must not be reported as one of its children")


class OpenPathTests(Base):
    def test_xdg_open_gets_the_bare_path_and_gio_open_a_double_dash(self):
        target = self.tmp / "file.txt"
        target.write_text("x", encoding="utf-8")
        write_exe(self.bin / "xdg-mime", "#!/bin/sh\n[ \"$2\" = default ] && echo viewer.desktop || echo text/plain\n")
        apps = self.tmp / "data" / "applications"
        apps.mkdir(parents=True)
        (apps / "viewer.desktop").write_text("[Desktop Entry]\nExec=true %f\n", encoding="utf-8")
        write_exe(self.bin / "xdg-open", """#!/bin/sh
printf 'xdg-open %s\\n' "$*" >> "$LOG/open.log"
exit 0
""")
        write_exe(self.bin / "gio", """#!/bin/sh
[ "$1" = info ] && { echo "  standard::content-type: text/plain"; exit 0; }
printf 'gio %s\\n' "$*" >> "$LOG/open.log"
exit 1
""")
        r = subprocess.run(["bash", str(OPEN_PATH), str(target)], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.logs / "open.log").read_text(encoding="utf-8").strip(),
                         f"xdg-open {target}")

        # xdg-open fails -> gio open -- <path>
        write_exe(self.bin / "xdg-open", "#!/bin/sh\nexit 1\n")
        write_exe(self.bin / "gio", """#!/bin/sh
[ "$1" = info ] && { echo "  standard::content-type: text/plain"; exit 0; }
printf 'gio %s\\n' "$*" >> "$LOG/open.log"
[ "$1" = open ] && exit 0
exit 1
""")
        (self.logs / "open.log").write_text("", encoding="utf-8")
        r = subprocess.run(["bash", str(OPEN_PATH), str(target)], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.logs / "open.log").read_text(encoding="utf-8").strip(),
                         f"gio open -- {target}")

    def test_zenity_gets_no_markup_and_gio_launch_gets_double_dash(self):
        dl = self.home / "Downloads"
        dl.mkdir()
        app = dl / "evil.AppImage"
        app.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        app.chmod(0o755)
        write_exe(self.bin / "zenity", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/zenity.log"
exit 1
""")
        r = subprocess.run(["bash", str(OPEN_PATH), str(app)], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)
        zlog = (self.logs / "zenity.log").read_text(encoding="utf-8")
        self.assertIn("--no-markup", zlog)
        self.assertIn(str(app), zlog)

        apps = self.home / "Applications"
        apps.mkdir()
        desktop = apps / "ok.desktop"
        desktop.write_text("[Desktop Entry]\nType=Application\nExec=true\n", encoding="utf-8")
        write_exe(self.bin / "gio", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/gio.log"
exit 0
""")
        r = subprocess.run(["bash", str(OPEN_PATH), str(desktop)], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        glog = (self.logs / "gio.log").read_text(encoding="utf-8")
        self.assertEqual(glog.strip(), f"launch -- {desktop}")


class RecordScriptTests(Base):
    def test_empty_output_path_is_rejected_before_recording(self):
        r = subprocess.run(["/bin/sh", str(RECORD), "", "", "", "0"], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)
        src = RECORD.read_text(encoding="utf-8")
        self.assertIn('[ -n "$f" ] || exit 1', src)
        self.assertIn('mkdir -p "$(dirname -- "$f")"', src)
        self.assertIn("*[!0-9]*)", src)


    def test_symlinked_run_dir_is_rejected_before_chmod(self):
        src = RECORD.read_text(encoding="utf-8")
        self.assertIn('[ ! -L "$run" ] && chmod 700 "$run"', src)
        state_home = self.tmp / "state"
        state_home.mkdir()
        target = self.tmp / "target"
        target.mkdir()
        (state_home / "macshell").symlink_to(target)
        env = self.env(XDG_RUNTIME_DIR=str(self.tmp / "missing-runtime"))
        out = self.home / "rec.mp4"
        r = subprocess.run(["/bin/sh", str(RECORD), str(out), "", "", "0"], env=env,
                           capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((target / "macbar-recorder.pid").exists())
        self.assertNotEqual(target.stat().st_mode & 0o777, 0o700)

    def test_stuck_recorder_is_polled_up_to_two_seconds(self):
        src = RECORD.read_text(encoding="utf-8")
        self.assertNotIn("sleep 0.6", src)
        self.assertIn('while [ "$i" -lt 20 ] && kill -0 "$op"', src)
        proc_dir = self.tmp / "procs"
        proc_dir.mkdir()
        stuck_bin = proc_dir / "wf-recorder"
        shutil.copy2("/bin/bash", stuck_bin)
        stuck = subprocess.Popen([str(stuck_bin), "-c", 'trap "" INT; sleep 5; :'], start_new_session=True)
        self.addCleanup(self._kill, stuck)
        deadline = time.time() + (3 if STRICT_TIMING else 15)
        while time.time() < deadline and pathlib.Path(f"/proc/{stuck.pid}/comm").read_text().strip() != "wf-recorder":
            time.sleep(0.05)
        self.assertEqual(pathlib.Path(f"/proc/{stuck.pid}/comm").read_text().strip(), "wf-recorder")
        (self.run_dir / "macbar-recorder.pid").write_text(f"{stuck.pid}\n", encoding="utf-8")
        write_exe(self.bin / "wf-recorder", "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$LOG/wf.log\"\nexit 0\n")
        out = self.home / "rec.mp4"
        start = time.time()
        r = subprocess.run(["/bin/sh", str(RECORD), str(out), "", "", "0"], env=self.env(),
                           capture_output=True, text=True, timeout=20)
        elapsed = time.time() - start
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreaterEqual(elapsed, 1.8, "must wait in 0.1s polls up to ~2s for SIGINT to take effect")
        self.assertLess(elapsed, 15.0, "the recorder must not hang after the SIGINT polls")
        if STRICT_TIMING:
            self.assertLess(elapsed, 5.0)
        self.assertIn("-f", (self.logs / "wf.log").read_text(encoding="utf-8"))

    def _kill(self, proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            pass


class CheckUpdateSemverTests(Base):
    def setUp(self):
        super().setUp()
        self.root = self.tmp / "MacShell"
        assets = self.root / "assets"
        assets.mkdir(parents=True)
        self.script = assets / "check-update.sh"
        shutil.copy2(CHECK_UPDATE, self.script)
        write_exe(self.bin / "curl", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/curl.args"
case "$*" in
    *releases/latest*) printf 'https://github.com/0-ss/MacShell/releases/tag/%s\\n' "$FAKE_TAG" ;;
esac
exit 0
""")

    def run_check(self, current, latest):
        (self.root / "VERSION").write_text(current + "\n", encoding="utf-8")
        r = subprocess.run(["/bin/sh", str(self.script)], env=self.env(FAKE_TAG=latest),
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip())

    def test_curl_uses_connect_and_global_timeouts(self):
        src = CHECK_UPDATE.read_text(encoding="utf-8")
        self.assertIn("--connect-timeout 5", src)
        self.assertIn("--max-time 10", src)
        self.assertNotIn("--max-time 15", src)

    def test_connect_dns_timeout_on_releases_latest_fails_fast(self):
        (self.root / "VERSION").write_text("1.0.0\n", encoding="utf-8")
        write_exe(self.bin / "curl", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/curl.args"
case "$*" in
    *releases/latest*) exit "${CURL_RC:-28}" ;;
esac
exit 0
""")
        for rc in (6, 7, 28):
            arglog = self.logs / "curl.args"
            if arglog.exists():
                arglog.unlink()
            r = subprocess.run(["/bin/sh", str(self.script)], env=self.env(CURL_RC=str(rc)),
                               capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout.strip())
            self.assertEqual(data["status"], "error", data)
            calls = arglog.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 1, f"curl exit {rc} must fail fast: {calls}")
            self.assertIn("releases/latest", calls[0])
            self.assertFalse(any("raw.githubusercontent.com" in c for c in calls))

    def test_prerelease_is_older_than_release(self):
        data = self.run_check("1.0.0", "1.0.0-rc1")
        self.assertEqual(data["status"], "uptodate", data)
        data = self.run_check("1.0.0-rc1", "1.0.0")
        self.assertEqual(data["status"], "available", data)
        self.assertEqual(data["latest"], "1.0.0")

    def test_json_escaping_of_out_values(self):
        src = CHECK_UPDATE.read_text(encoding="utf-8")
        start = src.index("json_esc() {")
        end = src.index("\n}\n", start) + 3
        func = src[start:end]
        raw = 'a"b\\c'
        r = subprocess.run(["/bin/sh", "-c", func + '\njson_esc "$1"', "sh", raw],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads('"' + r.stdout + '"'), raw)


class MacShellUpdateTests(Base):
    def test_token_header_goes_through_pipe_fd_and_never_into_argv(self):
        write_exe(self.bin / "curl", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/curl.args"
for a in "$@"; do
    case "$a" in
        @*) cat "${a#@}" >> "$LOG/headers" 2>/dev/null || printf 'MISSING\\n' >> "$LOG/headers" ;;
    esac
done
case "$*" in *releases/latest*) echo "https://github.com/0-ss/MacShell/releases/tag/1.0.0" ;; esac
exit 0
""")
        env = self.env(GITHUB_TOKEN="topsecret-token")
        subprocess.run(["bash", str(UPDATE), "check", "--json"], env=env,
                       capture_output=True, text=True, timeout=20)
        headers = (self.logs / "headers").read_text(encoding="utf-8")
        self.assertIn("Authorization: Bearer topsecret-token", headers)
        args = (self.logs / "curl.args").read_text(encoding="utf-8")
        self.assertNotIn("topsecret-token", args)
        leftovers = [p.name for p in (self.tmp / "tmp").iterdir()]
        self.assertEqual(leftovers, [], "token header must not create a temp file")
        src = UPDATE.read_text(encoding="utf-8")
        self.assertIn("-H @<(printf 'Authorization: Bearer %s\\n' \"$GITHUB_TOKEN\")", src)

    def test_sigterm_cleans_update_temp_and_trap_is_single_quoted(self):
        started = self.tmp / "curl-started"
        write_exe(self.bin / "curl", f"#!/bin/sh\n: > '{started}'\nexec /bin/sleep 30\n")
        env = self.env()
        proc = subprocess.Popen(["bash", str(UPDATE), "update", "--yes", "--force", "--ref", "1.2.3"],
                                env=env, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            tmp_root = self.tmp / "tmp"
            deadline = time.time() + 60
            while time.time() < deadline and not started.exists():
                time.sleep(0.05)
            self.assertTrue(started.exists(), "update did not reach the download step")
            self.assertTrue(any(p.is_dir() for p in tmp_root.iterdir()))
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=3)
        remaining = list((self.tmp / "tmp").iterdir())
        self.assertEqual(remaining, [], f"temp directory leaked after SIGTERM: {remaining}")
        src = UPDATE.read_text(encoding="utf-8")
        self.assertIn('_UPDATE_TMP="$tmp"', src)
        self.assertIn("trap 'rm -rf -- \"$_UPDATE_TMP\"; _UPDATE_TMP=\"\"' EXIT", src)
        self.assertNotIn('trap "rm -rf -- \'$tmp\'"', src)


class FakeResponse:
    def __init__(self, body, url="https://example.invalid/"):
        self._body = body
        self._url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        if n is None or n < 0:
            return self._body
        return self._body[:n]

    def geturl(self):
        return self._url


class NetworkFetcherTests(Base):
    def test_spotify_and_genius_constants_and_redirect_rejection(self):
        spot = load_module("spotify_canvas_r5w7", SPOTIFY)
        gen = load_module("genius_lyrics_r5w7", GENIUS)
        self.assertEqual(spot.MAX_TOKEN_BYTES, 256 * 1024)
        self.assertEqual(gen.MAX_JSON_BYTES, 2 * 1024 * 1024)
        self.assertEqual(gen.MAX_HTML_BYTES, 4 * 1024 * 1024)
        self.assertEqual(gen.MAX_LYRICS_FILES, 256)
        for mod, good in ((spot, "https://cdn.scdn.co/x"), (gen, "https://genius.com/song")):
            handler = mod._AllowedRedirectHandler()
            req = urllib.request.Request(good)
            allowed = handler.redirect_request(req, None, 302, "Found", {}, good)
            self.assertIsNotNone(allowed)
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")
            ctx.exception.close()
            self.assertFalse(mod._host_allowed("evil.example"))

    def test_spotify_token_reply_is_byte_capped(self):
        spot = load_module("spotify_canvas_r5w7b", SPOTIFY)
        oversized = b"x" * (spot.MAX_TOKEN_BYTES + 1)
        env = unittest.mock.patch.dict(os.environ, {"SP_DC": "cookie"})
        env.start()
        self.addCleanup(env.stop)
        with unittest.mock.patch.object(spot.urllib.request, "urlopen",
                                        lambda *a, **k: FakeResponse(oversized)):
            self.assertIsNone(spot.get_token(str(self.tmp), "ua"))
        log = (self.tmp / "last-error.log").read_text(encoding="utf-8")
        self.assertIn("size limit", log)

    def test_genius_json_and_html_are_byte_capped(self):
        gen = load_module("genius_lyrics_r5w7b", GENIUS)
        oversized = b"x" * (gen.MAX_JSON_BYTES + 1)

        def urlopen_json(req, timeout=None):
            return FakeResponse(oversized)

        cache = self.tmp / "lyrics-json"
        with unittest.mock.patch.object(gen.urllib.request, "urlopen", urlopen_json):
            self.assertIsNone(gen.fetch_genius_lyrics("A", "B", str(cache)))
        self.assertEqual(list(cache.iterdir()), [])

        search = json.dumps({"response": {"sections": [{"type": "song", "hits": [
            {"result": {"path": "/song", "primary_artist": {"name": "A"}}}]}]}}).encode()

        def urlopen_html(req, timeout=None):
            if "/api/search/" in req.full_url:
                return FakeResponse(search)
            return FakeResponse(b"x" * (gen.MAX_HTML_BYTES + 1))

        cache2 = self.tmp / "lyrics-html"
        with unittest.mock.patch.object(gen.urllib.request, "urlopen", urlopen_html):
            self.assertIsNone(gen.fetch_genius_lyrics("A", "B", str(cache2)))
        self.assertEqual(list(cache2.iterdir()), [])

    def test_genius_cache_pruning_keeps_newest_limit(self):
        gen = load_module("genius_lyrics_r5w7c", GENIUS)
        cache = self.tmp / "lyrics-prune"
        cache.mkdir()
        now = time.time()
        for i in range(260):
            p = cache / f"genius_{i:04d}.json"
            p.write_text("{}", encoding="utf-8")
            os.utime(p, (now - (1000 - i), now - (1000 - i)))
        gen.prune_lyrics_cache(str(cache), limit=gen.MAX_LYRICS_FILES)
        remain = sorted(p.name for p in cache.glob("genius_*.json"))
        self.assertEqual(len(remain), 256)
        self.assertNotIn("genius_0000.json", remain)
        self.assertIn("genius_0259.json", remain)

    def test_genius_write_cache_ignores_unlink_oserror(self):
        gen = load_module("genius_lyrics_r5w7d", GENIUS)
        d = self.tmp / "lyrics-unlink"
        d.mkdir()
        target = str(d / "genius_x.json")
        with unittest.mock.patch.object(gen.json, "dump", side_effect=TypeError("bad")), \
                unittest.mock.patch.object(gen.os, "unlink", side_effect=OSError("gone")):
            with self.assertRaises(TypeError):
                gen.write_cache_atomic(target, {"ok": 1})


class WallSupervisorTests(Base):
    def test_reconcile_removes_paused_marker_on_monitor_disconnect(self):
        state = self.home / "wallpaper-video"
        state.write_text("/v/a.mp4\n", encoding="utf-8")
        monitors = self.tmp / "monitors.json"
        monitors.write_text('[{"name":"DP-1"},{"name":"DP-2"}]\n', encoding="utf-8")
        write_exe(self.bin / "hyprctl", f"""#!/bin/sh
case "$*" in *monitors*) cat "{monitors}" ;; esac
""")
        write_exe(self.bin / "mpvpaper", """#!/bin/sh
printf '%s %s\\n' "$$" "$*" >> "$LOG/mpvpaper.log"
trap 'exit 0' TERM INT
while :; do /bin/sleep 0.2; done
""")
        write_exe(self.bin / "sleep", "#!/bin/sh\nexec /bin/sleep 0.05\n")
        # socat is not needed without HYPRLAND_INSTANCE_SIGNATURE; keep it unavailable to force polling.
        write_exe(self.bin / "socat", "#!/bin/sh\nexit 1\n")
        supfile = self.tmp / "wallsup.pid"
        proc = subprocess.Popen(
            ["sh", str(WALLSUP), "/v/a.mp4", "/v/play.mp4", str(state), "opts", str(supfile),
             str(self.run_dir), str(self.logs / "sup.log"), "DP-1", "DP-2"],
            env=self.env(), start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self._kill_group, proc)
        deadline = time.time() + (8 if STRICT_TIMING else 30)
        while time.time() < deadline:
            if (self.run_dir / "macshell-mpv-DP-2.sup.pid").exists():
                break
            time.sleep(0.05)
        self.assertTrue((self.run_dir / "macshell-mpv-DP-2.sup.pid").exists())
        paused = self.run_dir / "macshell-mpv-DP-2.paused"
        paused.write_text("true\n", encoding="utf-8")
        (self.run_dir / "macshell-mpv-DP-2.sock").write_text("", encoding="utf-8")
        monitors.write_text('[{"name":"DP-1"}]\n', encoding="utf-8")
        deadline = time.time() + (8 if STRICT_TIMING else 30)
        while time.time() < deadline:
            if not paused.exists() and not (self.run_dir / "macshell-mpv-DP-2.sup.pid").exists():
                break
            time.sleep(0.05)
        self.assertFalse(paused.exists(), ".paused marker must be removed when the monitor disconnects")
        self.assertFalse((self.run_dir / "macshell-mpv-DP-2.sup.pid").exists())

    def _kill_group(self, proc):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=3)
        except Exception:
            pass

    def test_paused_marker_read_is_fork_free(self):
        src = WALLSUP.read_text(encoding="utf-8")
        self.assertNotIn('$(cat "$run/macshell-mpv-$out.paused"', src)
        self.assertIn('IFS= read -r paused < "$run/macshell-mpv-$out.paused"', src)

    def test_wallsup_log_rotation_and_tmp_socket_owner_check(self):
        src = WALLSUP.read_text(encoding="utf-8")
        self.assertIn("-gt 65536", src)
        self.assertIn("tail -n 200", src)
        self.assertIn('mv -f "$_lt" "$log"', src)
        self.assertIn('[ "$d" = "/tmp" ] && [ "$(stat -c \'%u\' -- "$_s" 2>/dev/null)" != "$_uid" ]', src)

    def test_python_fallback_caps_event_line_and_ipc_server_is_quoted(self):
        src = WALLSUP.read_text(encoding="utf-8")
        self.assertIn("MAX_EVENT_LINE = 65536", src)
        self.assertIn("line[:MAX_EVENT_LINE]", src)
        self.assertIn('input-ipc-server=\\"$run/macshell-mpv-$out.sock\\"', src)
        self.assertIn('"$run/macshell-mpv-$o.paused"', src)


if __name__ == "__main__":
    unittest.main()
