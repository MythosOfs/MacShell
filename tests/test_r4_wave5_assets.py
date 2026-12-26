"""R4-Wave 5: asset shell scripts (R4-BUG-020, 021, 024, 028).

Black-box tests with isolated HOME / XDG dirs and fake binaries first in PATH.
No live desktop, recorder, display, brightness or network device is touched.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "MacShell" / "assets"
RECENT = ASSETS / "recent-files.sh"
BRIGHT = ASSETS / "brightness.sh"
RECORD = ASSETS / "record.sh"
ABOUT = ASSETS / "about-info.sh"
SETWALL = ROOT / "hypr-macshell" / "scripts" / "macshell-setwall.sh"

BASE_PATH = "/usr/local/bin:/usr/bin:/bin"
TOOLS = ["sh", "bash", "tr", "sed", "awk", "cut", "cat", "head", "tee", "mkdir",
         "chmod", "rm", "grep", "sleep", "dirname", "stat", "md5sum", "readlink",
         "flock", "find", "sort", "xargs", "date", "nproc", "lscpu", "uname",
         "df", "paste", "wc", "nice", "ionice", "env"]


def write_exe(path, body):
    path.write_text(body)
    path.chmod(0o755)


def link_tools(bin_dir, skip=()):
    for name in TOOLS:
        if name in skip or (bin_dir / name).exists():
            continue
        p = shutil.which(name)
        if p:
            (bin_dir / name).symlink_to(p)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="r4w5-"))
        self.home = self.tmp / "home"
        self.run_dir = self.tmp / "run"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        for d in (self.home, self.run_dir, self.bin, self.logs):
            d.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, path=None, **extra):
        e = {
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.run_dir),
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "PATH": path or f"{self.bin}:{BASE_PATH}",
            "TMPDIR": "/tmp",
            "LOG": str(self.logs),
        }
        e.update(extra)
        return e

    def run_script(self, script, *args, env=None, timeout=25):
        return subprocess.run(["/bin/sh", str(script), *args], env=env or self.env(),
                              capture_output=True, text=True, timeout=timeout)


class RecentFilesInjectionTests(TmpCase):
    def test_newline_and_tab_injection_is_ignored(self):
        write_exe(self.bin / "xdg-user-dir", '#!/bin/sh\necho "$HOME/none-$1"\n')
        dl = self.home / "Downloads"
        dl.mkdir()
        # A directory whose name injects a fake TSV row plus a path continuation ("...\td\t/etc/passwd")
        evil = dl / "a\n9999999999.0\t9999999999.0\td\t"
        (evil / "etc").mkdir(parents=True)
        (evil / "etc" / "passwd").write_text("x")
        # A plain tab-only filename and a normal file that must still be reported completely
        (dl / "tab\tname.txt").write_text("x")
        (dl / "ok.txt").write_text("x")
        now = time.time()
        for p in (evil / "etc" / "passwd", dl / "tab\tname.txt", dl / "ok.txt"):
            os.utime(p, (now, now))

        r = subprocess.run(["bash", str(RECENT), "40"], env=self.env(),
                           capture_output=True, text=True, timeout=25)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        joined = "\n".join(lines)
        self.assertNotIn("9999999999", joined)
        self.assertNotIn("/etc/passwd", joined)
        self.assertFalse(any(l.count("\t") != 2 for l in lines), lines)
        ok = [l for l in lines if l.endswith("/Downloads/ok.txt")]
        self.assertEqual(len(ok), 1, lines)
        self.assertEqual(len(ok[0].split("\t")), 3, ok)


class BrightnessTests(TmpCase):
    def test_clamps_huge_and_negative_values(self):
        write_exe(self.bin / "brightnessctl", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/brightnessctl.log"
case "$*" in
    *"-m "*) echo "backlight,white,10,50%" ;;
esac
exit 0
""")
        r = self.run_script(BRIGHT, "set", "99999999999999999999", env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_script(BRIGHT, "set", "-5", env=self.env())
        self.assertEqual(r.returncode, 0, r.stderr)
        log = (self.logs / "brightnessctl.log").read_text().splitlines()
        self.assertTrue(any(l.endswith("set 100%") for l in log), log)
        self.assertTrue(any(l.endswith("set 1%") for l in log), log)
        self.assertFalse(any("99999999999999999999" in l for l in log), log)

    def test_ddc_cache_invalidated_after_set(self):
        # Restricted PATH: only our fake ddcutil, never the real brightnessctl/ddcutil.
        link_tools(self.bin)
        write_exe(self.bin / "ddcutil", """#!/bin/sh
printf '%s\\n' "$*" >> "$LOG/ddcutil.log"
case "$*" in
    *detect*) printf 'Display 1\\n' ;;
    *setvcp*) [ -n "${DDC_FAIL:-}" ] && exit 1; exit 0 ;;
esac
exit 0
""")
        restricted = f"{self.bin}"
        env = self.env(path=restricted)
        cache = self.run_dir / "macshell-ddc-displays"
        cache.write_text("1\n")
        r = self.run_script(BRIGHT, "set", "50", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(cache.exists(), "DDC display cache must be kept after a successful set")
        self.assertEqual(cache.read_text(), "1\n")
        log = (self.logs / "ddcutil.log").read_text()
        self.assertIn("setvcp 10 50", log)

        env_fail = self.env(path=restricted, DDC_FAIL="1")
        r = self.run_script(BRIGHT, "set", "50", env=env_fail)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(cache.exists(), "DDC display cache must be invalidated when setvcp fails")


class SetwallAtomicThumbTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.fail_marker = self.tmp / "ffmpeg.fail"
        write_exe(self.bin / "ffmpeg", """#!/bin/sh
last=""
for a in "$@"; do last="$a"; done
printf '%s\n' "$*" >> "$LOG/ffmpeg.log"
printf '0123456789' > "$last"
if [ -f "$FAIL_MARKER" ]; then exit 1; fi
exit 0
""")
        write_exe(self.bin / "ffprobe", "#!/bin/sh\necho video\n")
        write_exe(self.bin / "hyprctl", """#!/bin/sh
echo '[{"name":"DP-1","width":1920,"height":1080,"transform":0}]'
""")
        write_exe(self.bin / "awww", "#!/bin/sh\nexit 0\n")

    def test_failed_thumbnail_never_published_and_retry_succeeds(self):
        video = self.tmp / "clip.mp4"
        video.write_text("not really a video")
        self.fail_marker.write_text("fail")
        env = self.env(FAIL_MARKER=str(self.fail_marker))
        r = subprocess.run(["/bin/sh", str(SETWALL), "--prepare", str(video)],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        frames = pathlib.Path(env["XDG_CACHE_HOME"]) / "macshell" / "frames"
        leftovers = [p for p in frames.iterdir()] if frames.exists() else []
        self.assertEqual(leftovers, [], f"partial thumbnail leaked: {leftovers}")

        self.fail_marker.unlink()
        r = subprocess.run(["/bin/sh", str(SETWALL), "--prepare", str(video)],
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        pngs = list(frames.glob("*.png"))
        self.assertEqual(len(pngs), 1, list(frames.iterdir()))
        self.assertGreater(pngs[0].stat().st_size, 0)
        self.assertEqual([p for p in frames.iterdir() if ".tmp" in p.name], [])
        log = (self.logs / "ffmpeg.log").read_text().splitlines()
        frame_calls = [l for l in log if "/frames/" in l]
        self.assertTrue(frame_calls, log)
        for line in frame_calls:
            args = line.split()
            self.assertTrue(args[-1].endswith(".png"), f"frame temp output must end in .png: {line}")
            self.assertIn("-f image2", f" {line} ", f"frame call must set -f image2: {line}")


class RecordAndAboutTests(TmpCase):
    def test_two_parallel_record_starts_run_exactly_one_recorder(self):
        link_tools(self.bin)
        write_exe(self.bin / "wf-recorder", """#!/bin/sh
case "$1" in
    --help) echo "usage: wf-recorder --framerate"; exit 0 ;;
esac
printf '%s\\n' "$$" >> "$LOG/wf-recorder.log"
/bin/sleep 5
""")
        env = self.env()
        p1 = subprocess.Popen(["/bin/sh", str(RECORD), str(self.tmp / "a.mp4"), "", "", "0"],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        p2 = subprocess.Popen(["/bin/sh", str(RECORD), str(self.tmp / "b.mp4"), "", "", "0"],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            log = self.logs / "wf-recorder.log"
            deadline = time.monotonic() + (1.0 if STRICT_TIMING else 5.0)
            while time.monotonic() < deadline:
                count = len(log.read_text().splitlines()) if log.exists() else 0
                if count >= 1 and (p1.poll() is not None or p2.poll() is not None):
                    break
                time.sleep(0.02)
            count = len(log.read_text().splitlines()) if log.exists() else 0
            self.assertEqual(count, 1, f"expected exactly one recorder, got {count}")
        finally:
            for p in (p1, p2):
                try:
                    p.terminate()
                except OSError:
                    pass
            for p in (p1, p2):
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()

    def test_about_info_sanitizes_os_release_and_dmi_newlines_tabs(self):
        src = ABOUT.read_text()
        osrel = self.tmp / "os-release"
        osrel.write_text(
            'NAME="Test\nDistro"\n'
            'VERSION="1.0\tBeta"\n'
            'PRETTY_NAME="Test\nOS"\n'
            'ID="test\nid"\n'
            'HOME_URL="https://example.com\n/x"\n'
            'LOGO="logo\tname"\n'
        )
        dmi_dir = self.tmp / "dmi"
        dmi_dir.mkdir()
        # DMI lookup uses /sys/class/dmi/id/<field>; create matching files under dmi_dir
        for name, val in {
            "sys_vendor": "Acme\nCorp",
            "product_name": "Think\nPad\tX1",
            "product_version": "v1\t2",
            "board_vendor": "Acme",
            "board_name": "Board",
        }.items():
            (dmi_dir / name).write_text(val + "\n")
        patched = src.replace('/etc/os-release', str(osrel)) \
                     .replace('/usr/lib/os-release', str(osrel)) \
                     .replace('"/sys/class/dmi/id/$1"', f'"{dmi_dir}/$1"')
        self.assertNotEqual(patched, src)
        script = self.tmp / "about-info.sh"
        script.write_text(patched)
        env = self.env()
        r = self.run_script(script, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertTrue(all("=" in line for line in lines), lines)
        self.assertEqual([l for l in lines if l.startswith("model=")], ["model=ThinkPadX1"])
        self.assertEqual([l for l in lines if l.startswith("osname=")], ["osname=TestDistro"])
        self.assertEqual([l for l in lines if l.startswith("pretty=")], ["pretty=TestOS"])
        self.assertEqual([l for l in lines if l.startswith("osid=")], ["osid=testid"])
        self.assertEqual([l for l in lines if l.startswith("home=")], ["home=https://example.com/x"])
        self.assertEqual([l for l in lines if l.startswith("logo=")], ["logo=logoname"])


class StaticTests(unittest.TestCase):
    def test_bash_syntax_and_shellcheck_warning_clean(self):
        files = [str(p) for p in (RECENT, BRIGHT, RECORD, ABOUT, SETWALL)]
        for f in files:
            for sh in ("bash", "sh"):
                r = subprocess.run([sh, "-n", f], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{sh} -n {f}: {r.stderr}")
        if shutil.which("shellcheck"):
            r = subprocess.run(["shellcheck", "-S", "warning", *files],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
