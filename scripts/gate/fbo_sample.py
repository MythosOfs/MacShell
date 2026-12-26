"""Dock glass FBO check inside a private stack (stack.sh, fbo mode).

usage: fbo_sample.py SHOTS LOGDIR QSPID FIFO_FD WINDOW_Y MEASURE
Moves the colour window behind the Dock, recolours it and follows the glass above it. Every wait is for an event (window
mapped, glass stopped changing, FBO quiet); only the idle window of MEASURE=1 is a fixed measurement window. Exit 1 if a
colour change does not reach the glass, 2 on a timeout."""
import io
import json
import os
import re
import subprocess
import sys
import time

from PIL import Image, ImageStat

USAGE = "usage: fbo_sample.py SHOTS LOGDIR QSPID FIFO_FD WINDOW_Y MEASURE"
if len(sys.argv) != 7 or not all(sys.argv[i] for i in (1, 2, 3)):
    print(USAGE, file=sys.stderr)
    sys.exit(2)
try:
    FD, Y = int(sys.argv[4]), int(sys.argv[5])
except ValueError:
    print(USAGE, file=sys.stderr)
    sys.exit(2)
if FD < 0 or sys.argv[6] not in ("0", "1"):
    print(USAGE, file=sys.stderr)
    sys.exit(2)
SHOTS, LOG, PID, MEASURE = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[6] == "1"
X = 830
CROP = "880,1372 800x66"


def wait(what, pred, timeout=20.0, every=0.1):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = pred()
        if got:
            return got
        time.sleep(every)
    print(f"timeout waiting for {what}", file=sys.stderr)
    sys.exit(2)


def window():
    try:
        r = subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return None
        clients = json.loads((r.stdout or "").strip() or "[]")
        if not isinstance(clients, list):
            return None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return next((c for c in clients if isinstance(c, dict) and c.get("class") == "fw-col"), None)


def crop():
    return Image.open(io.BytesIO(subprocess.check_output(["grim", "-g", CROP, "-"]))).convert("RGB")


def mean(im):
    return [round(v, 1) for v in ImageStat.Stat(im).mean]


def events():
    try:
        with open(LOG + "/qs.log", "r", encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
    except OSError:
        return []
    return [(int(s), int(t)) for s, t in re.findall(r"FBOLIVE (\d) (\d+)", text)]


def settle(quiet_fbo=1.0, still=1.0):
    """Wait until the glass crop has not changed for `still` s and no FBO on/off edge happened for `quiet_fbo` s."""
    state = {"mean": None, "since": time.monotonic(), "n": -1, "nsince": time.monotonic()}

    def done():
        now, m, n = time.monotonic(), mean(crop()), len(events())
        if state["mean"] is None or max(abs(a - b) for a, b in zip(m, state["mean"])) > 0.5:
            state.update(mean=m, since=now)
        if n != state["n"]:
            state.update(n=n, nsince=now)
        return now - state["since"] >= still and now - state["nsince"] >= quiet_fbo

    wait("a still glass", done, 30.0)


def grim(name):
    subprocess.run(["grim", f"{SHOTS}/{name}.png"], check=True)


def threads():
    out = {}
    for t in os.listdir(f"/proc/{PID}/task"):
        b = f"/proc/{PID}/task/{t}"
        try:
            c = open(b + "/comm").read().strip()
            n = sum(int(line.split()[1]) for line in open(b + "/status") if "ctxt_switches" in line)
            st = open(b + "/stat").read().rsplit(")", 1)[1].split()
            cpu = (int(st[11]) + int(st[12])) * 1000 / os.sysconf("SC_CLK_TCK")
        except OSError:
            continue
        a = out.setdefault(c, [0, 0.0])
        a[0] += n
        a[1] += cpu
    return out


wait("the colour window", window)
subprocess.run(["hyprctl", "eval", f'hl.dispatch(hl.dsp.window.move({{ x = {X}, y = {Y}, window = "class:^fw-col$" }}))'],
               check=True, capture_output=True)
placed = wait("the window behind the Dock", lambda: (w := window()) and w["at"] == [X, Y] and w)
print(f"fw-col at {placed['at']} size {placed['size']} floating {placed['floating']}")
settle()
grim("before")

res, bad = {"changes": []}, []
for i, (col, ch) in enumerate([("20c020", 1), ("2020c0", 2), ("c02020", 0), ("20c020", 1)]):
    settle()
    base = mean(crop())
    t0 = time.monotonic()
    os.write(FD, ("color %s\n" % col).encode())
    series, last = [], [base, t0]

    def followed():
        now, m = time.monotonic(), mean(crop())
        series.append([round(now - t0, 2), m])
        if max(abs(a - b) for a, b in zip(m, last[0])) > 0.5:
            last[:] = [m, now]
        return m[ch] - base[ch] > 10 and now - last[1] >= 1.0

    end_time = time.monotonic() + 8.0
    while time.monotonic() < end_time and not followed():
        time.sleep(0.1)
    end = series[-1][1]
    delta = end[ch] - base[ch]
    lat = next((t for t, m in series if delta > 3 and m[ch] - base[ch] >= 0.9 * delta), None)
    crop().save(f"{SHOTS}/fbo-{i}-{col}.png")
    res["changes"].append({"color": col, "base": base, "end": end, "channel_delta": round(delta, 1), "latency_s": lat})
    if delta <= 10:
        bad.append(f"{col}: channel delta {delta:.1f}")

if MEASURE:
    settle(quiet_fbo=3.0, still=3.0)
    n0, a, t0 = len(events()), threads(), time.time()
    time.sleep(25)  # the idle measurement window itself
    b, dt = threads(), time.time() - t0
    zero = [0, 0]
    res["static"] = {
        "wakeups_per_s": round(sum(b[k][0] - a.get(k, zero)[0] for k in b) / dt, 1),
        "cpu_ms_per_s": round(sum(b[k][1] - a.get(k, zero)[1] for k in b) / dt, 2),
        "fbolive_transitions_per_s": round((len(events()) - n0) / dt, 2),
        "per_thread": {k: round((b[k][0] - a.get(k, zero)[0]) / dt, 1) for k in b if b[k][0] - a.get(k, zero)[0] > 5}}
ev = events()
last = ev[-200:]
on = sorted(t2 - t1 for (s1, t1), (s2, t2) in zip(last, last[1:]) if s1 == 1)
res["fbolive_events"] = len(ev)
res["fbolive_duty_tail"] = round(sum(on) / max(1, last[-1][1] - last[0][1]), 3) if len(last) > 1 else None
res["fbolive_on_ms_median_tail"] = on[len(on) // 2] if on else None
grim("after")
print("FBO " + json.dumps(res))
for b_ in bad:
    print("FAIL glass did not follow " + b_)
sys.exit(1 if bad else 0)
