#!/usr/bin/env python3
"""Black-box check in a private nested Hyprland (the isolated stack of tests/e2e_maclock_hyprland.py, never the live
session): the snapshot textures go back to the GPU driver once the last glass window closed or lost its class.

  gpu-job --shared --class light --run-timeout 120 python3 -I contrib/hypr-terminal-glass/test/vram-release.py termglass.so
"""
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("e2e_maclock", ROOT / "tests/e2e_maclock_hyprland.py")
lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lock)
base = lock.base
WINDOWS = 3   # floating 2400x1300, about 16 MiB of snapshot each at downscale 1


def vram_mib(pid: int) -> float:
    """VRAM of the process, each DRM client counted once (several fds can share one)."""
    clients = {}
    try:
        for f in Path(f"/proc/{pid}/fdinfo").iterdir():
            try:
                text = f.read_text()
            except OSError:
                continue
            cid = re.search(r"^drm-client-id:\s*(\d+)", text, re.M)
            mem = re.search(r"^drm-(?:memory|total)-vram\d*:\s*(\d+) KiB", text, re.M)
            if cid and mem:
                clients[cid[1]] = int(mem[1]) / 1024
    except OSError:
        pass
    return sum(clients.values())


def inner(work: Path, so: str) -> int:
    ctx = base.Ctx(work, {})
    result = {}
    try:
        ctx.start_compositor()
        pid = next(c.pid for c in ctx.children if c.args[0] == "Hyprland")
        loaded = subprocess.run(["hyprctl", "plugin", "load", so], capture_output=True, text=True, timeout=20).stdout
        assert "termglass" in subprocess.run(["hyprctl", "plugin", "list"], capture_output=True, text=True).stdout, loaded
        ctx.hl("hl.config({ plugin = { termglass = { classes = '^(glass)$', downscale = 1 } } })")
        ctx.hl('hl.window_rule({ name = "f", match = { class = ".*" }, float = true })')
        other = base.FakeWin(ctx, "other", "other", "336699", (300, 200))   # keeps the compositor drawing frames

        def settled() -> float:
            for i in range(20):
                other.proc.send(f"color {i % 2 * 0x101010 + 0x336699:06x}")
                time.sleep(0.1)
            return vram_mib(pid)

        def round_(leave) -> tuple:
            wins = [base.FakeWin(ctx, "glass", f"g{i}", "994433", (2400, 1300)) for i in range(WINDOWS)]
            time.sleep(1)
            for w in wins:
                w.proc.send("color 445566")
            shown = settled()
            for w in wins:
                w.proc.send(leave)
            time.sleep(1)
            return shown, settled(), wins

        plain = settled()
        shown, closed, _ = round_("quit")
        result = {"before": plain, "shown": shown, "all closed": closed}
        _, renamed, wins = round_("appid other")
        for w in wins:
            result["decorations after the class change"] = subprocess.run(
                ["hyprctl", "decorations", f"pid:{w.pid}"], capture_output=True, text=True).stdout.count("TermGlass")
            w.proc.send("quit")
        result["alive"] = bool(ctx.hypr("j/monitors"))
    finally:
        (work / "result.json").write_text(json.dumps(result))
        base.teardown(ctx)
    return 0


def main() -> int:
    if sys.argv[1] == "--inner":
        return inner(Path(sys.argv[2]), sys.argv[3])
    work = Path(tempfile.mkdtemp(prefix=base.PREFIX, dir=Path.home() / ".cache"))
    rt = Path(tempfile.mkdtemp(prefix=base.PREFIX, dir="/tmp"))
    try:
        base.build_helpers(work)
        lock.prepare(work, ROOT / "MacLock", "")
        so = shutil.copy(Path(sys.argv[1]).resolve(), work / "termglass.so")
        with open(work / "log/inner.log", "ab") as log:
            subprocess.run(["dbus-run-session", f"--config-file={work}/bus.conf", "--", sys.executable, "-I", __file__,
                            "--inner", str(work), str(so)], env=base.clean_env(work, rt, "en_US.UTF-8"), stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, timeout=100)
        r = json.loads((work / "result.json").read_text())
        if not r:
            print((work / "log/inner.log").read_text()[-2000:])
            return 2
        print(json.dumps(r))
        # half a snapshot of slack for whatever else the compositor allocates
        ok = r["alive"] and r["all closed"] - r["before"] < 8 and r["decorations after the class change"] == 0
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        base.kill_private(str(rt))
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(rt, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
