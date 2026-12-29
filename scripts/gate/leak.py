"""VRAM over many open/close rounds of every surface. Runs inside the private stack (stack.sh, GATE_MODE=leak).

usage: leak.py SHOTS QSPID ROUNDS SURFACES     (SURFACES: comma-separated names, or "all")
Every opening is proven on the screen: a downscaled picture has to differ from the closed desktop, and be the closed desktop
again after closing. The first round leaves one screenshot per surface, the last round another.
VRAM is read before the first use, after the first round and after the last one, each time once the shell has settled (its
idle timers drop popovers 45 s and Mission Control 60 s after they closed). Exit 1: a surface did not open or close, the first
use kept more than WARMUP_MIB, or the rounds after it added more than STEADY_MIB.
"""
import json
import os
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True      # the repo allows no __pycache__ (test_repo_invariants)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mem  # noqa: E402  (-I leaves the script's directory out)

SETTLE_S = 65           # longer than the longest idle timer (Mission Control, 60 s)
WARMUP_MIB = 18.0       # kept once by the driver after the first use (PROJECT_GOALS.md)
STEADY_MIB = 5.0        # all later rounds together: anything above is a leak
SCALE = 0.125           # 320x180 of the 2560x1440 output
CLOSED = 1280, 900      # an empty spot: neither bar, Dock nor a popover


def ipc(*args):
    subprocess.run(["qs", "-c", "MacShell", "ipc", "call", *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)


def vp(line):
    os.write(7, (line + "\n").encode())       # the stack's virtual pointer


def click(x, y):
    vp(f"move {x} {y}")
    time.sleep(0.05)
    vp("click")


def by_ipc(target, opened="open", closed="close"):
    return (lambda: ipc(target, *opened.split())), (lambda: ipc(target, *closed.split()))


def by_click(x):
    return (lambda: click(x, 15)), (lambda: click(*CLOSED))


SURFACES = {
    "controlcenter": by_ipc("controlcenter"),
    "spotlight": by_ipc("spotlight", "toggle", "toggle"),
    "notifications": by_ipc("notifications"),
    "hub": by_ipc("hub"),
    "wifi": by_click(2363),
    "bluetooth": by_click(2184),
    "missioncontrol": by_ipc("missioncontrol"),
    "settings": by_ipc("settings", "open", "toggle"),
    "wallpapers": by_ipc("wallpapers"),
    "about": by_ipc("about"),
    "quicknote": by_ipc("quicknote"),
    "activity": by_ipc("activity"),
    "forcequit": by_ipc("forcequit"),
    "continuity": by_ipc("continuity"),
    "timemachine": by_ipc("timemachine"),
    "writingtools": by_ipc("writingtools"),
    "quicklook": by_ipc("quicklook", "open " + os.path.dirname(os.environ["HOME"]) + "/wall2.png"),
}


def picture():
    return subprocess.run(["grim", "-t", "ppm", "-s", str(SCALE), "-"], stdout=subprocess.PIPE, check=True, timeout=20).stdout[-320 * 180 * 3:]


def changed(a, b):
    """How many of the picture's bytes differ clearly."""
    return sum(abs(x - y) > 12 for x, y in zip(a, b))


def over_limits(first, after1, last):
    """What is wrong with the VRAM before the first use, after round 1 and after the last round."""
    steps = ("the first use kept", after1 - first, WARMUP_MIB), ("the rounds after the first added", last - after1, STEADY_MIB)
    return [f"FAIL {what} {grown:.2f} MiB VRAM, limit {limit:g}" for what, grown, limit in steps if grown > limit]


def main():
    shots, pid, rounds, names = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    names = list(SURFACES) if names == "all" else names.split(",")

    def vram():
        # what the kernel moved to system memory under pressure is not freed
        return mem.drm(pid, "drm-total-vram") + mem.drm(pid, "amd-evicted-vram")

    peak, now, done = {}, ["idle"], threading.Event()

    def watch():
        while not done.wait(0.02):
            v = vram()
            peak[now[0]] = max(peak.get(now[0], 0), v)

    def settled(label, wait=SETTLE_S):
        now[0] = label
        time.sleep(wait)
        v, rss = vram(), mem.rss(pid)
        print(f"LEAK {label} vram={v:.2f} own={v - mem.drm(pid, 'drm-shared-vram'):.2f} rss={rss:.1f}", flush=True)
        return v

    def until(want_open, limit=5.0):
        """Wait until the screen shows (or no longer shows) the surface; the number of differing bytes, or None."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            n = changed(picture(), closed)
            if (n > 1500) == want_open:
                return n
            time.sleep(0.03)
        return None

    threading.Thread(target=watch, daemon=True).start()
    fails = 0
    first = settled("before", 20)
    if first <= 0:
        fails += 1
        print("FAIL this driver reports no VRAM in fdinfo, nothing was measured", flush=True)
    closed = picture()
    after1 = first
    for r in range(1, rounds + 1):
        for name in names:
            now[0] = name
            SURFACES[name][0]()
            if until(True) is None:
                fails += 1
                print(f"FAIL round {r}: {name} did not open", flush=True)
            if r in (1, rounds):
                time.sleep(0.8)          # the opening animation
                subprocess.run(["grim", f"{shots}/{name}-round{r}.png"], check=True, timeout=20)
            SURFACES[name][1]()
            if until(False) is None:
                fails += 1
                print(f"FAIL round {r}: {name} did not close", flush=True)
                subprocess.run(["grim", f"{shots}/{name}-stuck{r}.png"], check=True, timeout=20)
                closed = picture()
        if r == 1:
            after1 = settled("round1")
            closed = picture()
        elif r % 10 == 0:
            print(f"LEAK progress{r} vram={vram():.2f} rss={mem.rss(pid):.1f}", flush=True)
    last = settled(f"round{rounds}") if rounds > 1 else after1
    done.set()
    print("LEAK peaks " + json.dumps({k: round(v, 1) for k, v in peak.items()}))
    print(f"LEAK growth first-use={after1 - first:.2f} rounds={last - after1:.2f} total={last - first:.2f} MiB over {rounds} rounds of {len(names)} surfaces")
    for line in over_limits(first, after1, last):
        fails += 1
        print(line)
    sys.exit(fails > 0)


if __name__ == "__main__":
    main()
