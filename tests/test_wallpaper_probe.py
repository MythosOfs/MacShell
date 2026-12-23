"""The shared wallpaper probe in shell.qml (Item 297, R4-5).

The bar used to run its own awww/swww query next to the shell's; now shell.qml's wpProc is the single probe and
publishes `wallpaper.live` (awww first, then swww) next to the existing Noctalia/`wallpaper.default` keys.
This runs the real extracted shell command with stubbed tools and checks the paths and the number of calls.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHELL_QML = ROOT / "MacShell" / "ShellMain.qml"


def _extract_command(marker: str) -> str:
    src = SHELL_QML.read_text(encoding="utf-8")
    at = src.index(marker)
    at = src.index('command: ["sh", "-c",', at)
    start = at + len('command: ["sh", "-c",')
    end = src.index("\n            ]", start)
    parts = re.findall(r'"((?:[^"\\]|\\.)*)"', src[start:end])
    raw = "".join(parts)
    out: list[str] = []
    i = 0
    while i < len(raw):
        c = raw[i]
        if c == "\\" and i + 1 < len(raw):
            n = raw[i + 1]
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\"}.get(n, "\\" + n))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


class WallpaperProbeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.base = Path(self.td.name)
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.calls = self.base / "calls"
        self.home.mkdir()
        self.bin.mkdir()
        # only the tools the command really needs, so a missing stub cannot fall through to a real awww/swww
        for tool in ("sed", "head", "tr", "grep", "awk"):
            (self.bin / tool).symlink_to(Path("/usr/bin") / tool)
        (self.bin / "sh").symlink_to("/bin/sh")

    def stub(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + f'echo "{name} $*" >> "$CALLS"\n' + body + "\n")
        p.chmod(0o755)

    def run_probe(self, env_extra: dict | None = None) -> dict[str, str]:
        if self.calls.exists():
            self.calls.unlink()
        env = {"HOME": str(self.home), "PATH": str(self.bin), "CALLS": str(self.calls)}
        env.update(env_extra or {})
        r = subprocess.run(["/bin/sh", "-c", _extract_command("id: wpProc")], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        out: dict[str, str] = {}
        for line in r.stdout.splitlines():
            if "\t" not in line:
                continue
            k, v = line.split("\t", 1)
            out.setdefault(k.strip(), v.strip())
        return out

    def calls_made(self) -> list[str]:
        if not self.calls.exists():
            return []
        return self.calls.read_text().splitlines()

    def test_single_probe_keeps_both_preferences(self) -> None:
        self.stub("awww", "echo 'Screen : image: /wall/awww.png'")
        self.stub("swww", "echo 'Screen : image: /wall/swww.png'")
        self.stub("hyprctl", "exit 1")
        out = self.run_probe()
        self.assertEqual(out.get("wallpaper.default"), "/wall/swww.png")  # shell's old order: swww first
        self.assertEqual(out.get("wallpaper.live"), "/wall/awww.png")     # bar's old accent order: awww first
        calls = self.calls_made()
        self.assertEqual(sum(c.startswith("awww ") for c in calls), 1, calls)
        self.assertEqual(sum(c.startswith("swww ") for c in calls), 1, calls)

    def test_noctalia_path_wins_for_default_but_live_stays_awww(self) -> None:
        noct = self.home / ".config" / "noctalia"
        noct.mkdir(parents=True)
        (noct / "settings.toml").write_text('[wallpaper.default]\npath = "/wall/ns.png"\n', encoding="utf-8")
        self.stub("awww", "echo 'Screen : image: /wall/awww.png'")
        self.stub("swww", "echo 'Screen : image: /wall/swww.png'")
        self.stub("hyprctl", "exit 1")
        out = self.run_probe()
        self.assertEqual(out.get("wallpaper.default"), "/wall/ns.png")
        self.assertEqual(out.get("wallpaper.live"), "/wall/awww.png")
        calls = self.calls_made()
        self.assertEqual(sum(c.startswith("awww ") for c in calls), 1, calls)
        self.assertEqual(sum(c.startswith("swww ") for c in calls), 0, calls)  # no second query after awww

    def test_live_falls_back_to_swww(self) -> None:
        noct = self.home / ".config" / "noctalia"
        noct.mkdir(parents=True)
        (noct / "settings.toml").write_text('[wallpaper.default]\npath = "/wall/ns.png"\n', encoding="utf-8")
        self.stub("awww", "exit 1")
        self.stub("swww", "echo 'Screen : image: /wall/swww.png'")
        self.stub("hyprctl", "exit 1")
        out = self.run_probe()
        self.assertEqual(out.get("wallpaper.default"), "/wall/ns.png")
        self.assertEqual(out.get("wallpaper.live"), "/wall/swww.png")

    def test_hyprpaper_fallback_does_not_set_live(self) -> None:
        # B1: `live` is only what awww/swww reported; the bar then falls back to wallpaperFor() (override + ~ expansion).
        self.stub("awww", "exit 1")
        self.stub("swww", "exit 1")
        self.stub("hyprctl", "echo 'DP-1 = /wall/hp.png'")
        out = self.run_probe()
        self.assertEqual(out.get("wallpaper.default"), "/wall/hp.png")
        self.assertNotIn("wallpaper.live", out)

    def test_no_probe_result_means_no_live_key(self) -> None:
        self.stub("awww", "exit 1")
        self.stub("swww", "exit 1")
        self.stub("hyprctl", "exit 1")
        out = self.run_probe()
        self.assertNotIn("wallpaper.live", out)
        self.assertNotIn("wallpaper.default", out)


if __name__ == "__main__":
    unittest.main()
