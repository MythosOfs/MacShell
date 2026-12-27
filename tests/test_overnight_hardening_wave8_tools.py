"""Wave 8 hardening: edge cases in previously untouched tools and helper scripts.

Every script runs in a private temp HOME/PATH with stubbed system tools; nothing touches the live
desktop, Hyprland, greetd or /var/lib.
"""
from __future__ import annotations

import getpass
import json
import os
import pathlib
import shlex
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SETWALL = ROOT / "hypr-macshell" / "scripts" / "macshell-setwall.sh"
SYNC = ROOT / "MacGreeter" / "macshell-greeter-sync"
LIST_SH = ROOT / "MacGreeter" / "list.sh"
VISION_UNIT = ROOT / "contrib" / "macshell-vision" / "macshell-vision-model.service"
BENCH = ROOT / "tools" / "bench_item498.py"
COMPARE = ROOT / "tools" / "compare_item498.py"


def write_exe(path: pathlib.Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class SetwallShortVideoTest(unittest.TestCase):
    """A video shorter than one second has no frame at -ss 1; the preview must fall back to the first frame."""

    def test_prepare_builds_thumbnail_for_short_video(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave8-setwall-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            cache = base / "cache"
            run = base / "run"
            bin_dir = base / "bin"
            for d in (home, cache, run, bin_dir):
                d.mkdir()
            clip = home / "short.mp4"
            clip.write_bytes(b"not-a-real-video")

            write_exe(bin_dir / "ffmpeg", """#!/bin/sh
prev=""; seek1=0; last=""
for a in "$@"; do
    [ "$prev" = "-ss" ] && [ "$a" = "1" ] && seek1=1
    prev="$a"; last="$a"
done
[ "$seek1" = 1 ] && exit 1
printf data > "$last"
""")
            write_exe(bin_dir / "ffprobe", "#!/bin/sh\necho video\n")
            write_exe(bin_dir / "hyprctl", "#!/bin/sh\necho '[{\"name\":\"DP-1\",\"width\":1920,\"height\":1080,\"transform\":0}]'\n")
            write_exe(bin_dir / "nice", "#!/bin/sh\nshift 2\nexec \"$@\"\n")
            write_exe(bin_dir / "ionice", "#!/bin/sh\nshift\nexec \"$@\"\n")
            env = {
                "HOME": str(home), "XDG_CACHE_HOME": str(cache), "XDG_RUNTIME_DIR": str(run),
                "PATH": f"{bin_dir}:/usr/bin:/bin", "LC_ALL": "C",
            }
            r = subprocess.run(["sh", str(SETWALL), "--prepare", str(clip)], env=env,
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            thumbs = cache / "macshell" / "thumbs"
            jpgs = list(thumbs.glob("*.jpg"))
            self.assertEqual(len(jpgs), 1, f"short video preview missing: {list(thumbs.iterdir())}")
            self.assertTrue(jpgs[0].stat().st_size > 0)
            self.assertFalse(any(".tmp." in p.name for p in thumbs.iterdir()))


class VisionUnitMissingSysfsTest(unittest.TestCase):
    """A GPU sysfs path that is absent (different PCI address) must fall back to the CPU model, not abort."""

    def test_missing_gpu_sysfs_still_starts_cpu_model(self) -> None:
        unit = VISION_UNIT.read_text(encoding="utf-8")
        line = unit.replace("\\\n", "").split("\nExecStart=", 1)[1].split("\n", 1)[0]
        with tempfile.TemporaryDirectory(prefix="wave8-vision-") as td:
            t = pathlib.Path(td)
            log = t / "log"
            llama = t / "llama-server"
            write_exe(llama, f"#!/bin/sh\necho \"llama-server $*\" >> {log}\n")
            for old, new in (("/sys/bus/pci/devices/0000:2d:00.0", str(t / "missing-gpu")),
                             ("/usr/bin/llama-server", str(llama)), ("%h", td), ("$$", "$")):
                line = line.replace(old, new)
            r = subprocess.run(shlex.split(line), capture_output=True, text=True, timeout=10)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            calls = log.read_text().splitlines() if log.exists() else []
            self.assertEqual(len(calls), 1, calls)
            self.assertIn("Qwen3VL-2B", calls[0])
            self.assertIn("-ngl 0", calls[0])


class GreeterListProfileTypesTest(unittest.TestCase):
    """list.sh must not forward attacker-controlled JSON types into the QML profile fields."""

    def test_tampered_profile_types_are_normalised(self) -> None:
        me = getpass.getuser()
        with tempfile.TemporaryDirectory(prefix="wave8-list-") as td:
            root = pathlib.Path(td) / "greeter"
            user_dir = root / "users" / me
            user_dir.mkdir(parents=True)
            (root / "state").mkdir()
            (user_dir / "profile.json").write_text(json.dumps({
                "name": 123,
                "avatar": ["/etc/passwd"],
                "wallpaper": {"x": 1},
                "use24h": "false",
                "language": 7,
                "clock": "not-an-object",
                "extra": "ignored",
            }), encoding="utf-8")
            r = subprocess.run(["sh", str(LIST_SH), str(root)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            entry = next(u for u in data["users"] if u["user"] == me)
            self.assertEqual(entry["name"], me)
            self.assertEqual(entry["avatar"], "")
            self.assertEqual(entry["wallpaper"], "")
            self.assertIs(entry["use24h"], True)
            self.assertEqual(entry["language"], "auto")
            self.assertEqual(entry["clock"], {})
            self.assertEqual(sorted(entry), ["avatar", "clock", "language", "name", "use24h", "user", "wallpaper"])


class GreeterSyncAvatarVideoTest(unittest.TestCase):
    """A video file symlinked as ~/.face must never become the greeter avatar (Image cannot decode it)."""

    def test_video_dotface_is_not_copied_as_avatar(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wave8-sync-") as td:
            base = pathlib.Path(td)
            home = base / "home"
            home.mkdir()
            groot = base / "greeter"
            (groot / "users").mkdir(parents=True)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            write_exe(bin_dir / "id", "#!/bin/sh\n[ \"${1:-}\" = -un ] && echo fakeuser || exec /usr/bin/id \"$@\"\n")
            write_exe(bin_dir / "stat", "#!/bin/sh\ncase \"$*\" in *-c*%U*) echo fakeuser;; *) exec /usr/bin/stat \"$@\";; esac\n")
            write_exe(bin_dir / "hyprctl", "#!/bin/sh\nexit 0\n")
            clip = home / "clip.mp4"
            clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 32)
            (home / ".face").symlink_to(clip)
            env = {
                "HOME": str(home), "MACSHELL_GREETER_ROOT": str(groot),
                "XDG_CONFIG_HOME": str(home / ".config"), "PATH": f"{bin_dir}:/usr/bin:/bin",
                "LC_ALL": "C",
            }
            r = subprocess.run(["sh", str(SYNC), "--quiet"], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            user_dir = groot / "users" / "fakeuser"
            self.assertTrue((user_dir / "profile.json").is_file())
            self.assertFalse((user_dir / "avatar").exists(), "a video must not be copied as avatar")


class BenchmarkRepeatValidationTest(unittest.TestCase):
    """--repeat <= 0 must be rejected cleanly instead of crashing on median([])."""

    def run_tool(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(["python3", "-I", *args], env=env, capture_output=True, text=True, timeout=45)

    def test_bench_and_compare_reject_non_positive_repeat(self) -> None:
        for repeat in ("0", "-1"):
            with self.subTest(tool="bench", repeat=repeat):
                r = self.run_tool(str(BENCH), "--repeat", repeat)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("repeat", r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)
            with self.subTest(tool="compare", repeat=repeat):
                r = self.run_tool(str(COMPARE), "--base", str(ROOT), "--repeat", repeat)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("repeat", r.stderr.lower())
                self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
