#!/usr/bin/env python3
# The stream mode lives as long as a System Monitor widget is on screen, so this file imports only what a sample
# needs: glob, shutil, tempfile and pathlib cost about 2 MB of resident memory for one listdir, statvfs and rename.
import json
import math
import os
import time

STATE_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("XDG_CACHE_HOME")
                         or os.path.join(os.path.expanduser("~"), ".cache"), "macshell")
STATE_FILE = os.path.join(STATE_DIR, "sysmon.json")

MIN_DELTA = 0.5       # one-shot: a state file this fresh is another widget's twin sample, not a baseline
MAX_DELTA = 10.0      # an older baseline would hide a suspend/resume in the averages
SAMPLE_SLEEP = 0.05   # length of the fallback measurement when there is no usable baseline
GAUGE_ERRORS = (OSError, ValueError, ZeroDivisionError)


def _entries(directory, prefix):
    """Paths in `directory` whose name starts with `prefix` (glob's "prefix*"), in listing order."""
    try:
        return [os.path.join(directory, n) for n in os.listdir(directory) if n.startswith(prefix)]
    except OSError:
        return []


def _usage(now, idle, total, net, rc6, prev_time, prev_idle, prev_total, prev_net, prev_rc6):
    """CPU %, network bytes/s and GPU % (from the rc6 idle counter) between two counter samples."""
    dt = now - prev_time
    d_total = total - prev_total
    cpu_pct = round(max(0.0, min(100.0, (1.0 - (idle - prev_idle) / d_total) * 100))) if d_total > 0 else 0
    net_bytes_sec = max(0, net - prev_net) / max(0.01, dt)
    gpu_pct = 0
    if rc6 >= 0 and prev_rc6 >= 0:
        d_rc6 = rc6 - prev_rc6
        dt_ms = dt * 1000
        if dt_ms > 0 and d_rc6 >= 0:
            gpu_pct = max(0, min(100, round(100 - (d_rc6 / dt_ms) * 100)))
    return cpu_pct, net_bytes_sec, gpu_pct


def get_current_counters(clock=time.time):
    """(timestamp, cpu idle jiffies, cpu total jiffies, network bytes, rc6 ms) from /proc and /sys."""
    # CPU
    i, t = 0, 1
    try:
        with open('/proc/stat') as f:
            fields = [float(x) for x in f.readline().strip().split()[1:9]]
        if len(fields) >= 5:
            i, t = fields[3] + fields[4], sum(fields)
    except GAUGE_ERRORS:
        pass

    # Network
    net_bytes = 0
    try:
        with open('/proc/net/dev') as f:
            for line in f:
                if ':' not in line or line.split(':', 1)[0].strip() == 'lo':
                    continue
                parts = line.split(':', 1)[1].split()
                if len(parts) < 9:
                    continue
                try:
                    rx, tx = int(parts[0]), int(parts[8])
                except ValueError:
                    continue
                if rx >= 0 and tx >= 0:
                    net_bytes += rx + tx
    except OSError:
        pass

    # GPU
    gpu_rc6 = -1
    for p in ['/sys/class/drm/card1/power/rc6_residency_ms', '/sys/class/drm/card0/power/rc6_residency_ms']:
        try:
            with open(p) as f:
                gpu_rc6 = int(f.read().strip())
            break
        except GAUGE_ERRORS:
            continue

    return clock(), i, t, net_bytes, gpu_rc6


def _prev_from_state():
    """Previous counters published by another sampler, or None (missing, foreign or unparsable file)."""
    try:
        with open(STATE_FILE, "r") as f:
            state = json.load(f)
        return (float(state["time"]), float(state["idle"]), float(state["total"]),
                float(state["net"]), float(state.get("gpu_rc6", -1)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # No state yet, or not ours: a broken or foreign file must never stop the reader.
        return None


def _publish_state(counters):
    """Hand this sample to the other widgets and screens sampling at the same time (atomic, 0600, no symlinks)."""
    tmp_path = f"{os.fspath(STATE_FILE)}.{os.getpid()}.tmp"
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"time": counters[0], "idle": counters[1], "total": counters[2],
                       "net": counters[3], "gpu_rc6": counters[4]}, f)
        os.replace(tmp_path, STATE_FILE)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _delta(prev, min_delta, clock):
    """(cpu %, net bytes/s, gpu %) since `prev` plus the fresh counters. Without a usable baseline the delta is
    measured over SAMPLE_SLEEP instead."""
    curr = get_current_counters(clock)
    if prev is None or not (min_delta <= curr[0] - prev[0] <= MAX_DELTA):
        time.sleep(SAMPLE_SLEEP)
        prev, curr = curr, get_current_counters(clock)
    return _usage(curr[0], curr[1], curr[2], curr[3], curr[4], *prev), curr


def _read_gpu_busy(caches):
    """GPU busy percentage from the first readable DRM card, caching the discovered path when `caches` is given."""
    path = caches.get("gpu_busy") if caches is not None else None
    if path:
        try:
            with open(path) as f:
                return max(0, min(100, int(f.read())))
        except GAUGE_ERRORS:
            path = None        # cached path vanished/rotted: rediscover below
    for card in _entries("/sys/class/drm", "card"):
        cand = os.path.join(card, "device", "gpu_busy_percent")
        try:
            with open(cand) as f:
                value = max(0, min(100, int(f.read())))
        except GAUGE_ERRORS:
            continue
        if caches is not None:
            caches["gpu_busy"] = cand
        return value
    if caches is not None:
        caches["gpu_busy"] = None
    return None


def _discover_thermal_paths():
    return [os.path.join(z, "temp") for z in _entries("/sys/class/thermal", "thermal_zone")]


def _discover_hwmon_paths():
    return [t for h in _entries("/sys/class/hwmon", "hwmon") for t in _entries(h, "temp")
            if t.endswith("_input")]


def _read_temps(paths, thermal):
    temps = []
    oserror = False
    for p in paths:
        try:
            with open(p) as f:
                v = int(f.read().strip())
            if thermal:
                if v > 1000:
                    v /= 1000
            else:
                v /= 1000
            if 20 <= v <= 115:
                temps.append(v)
        except OSError:
            oserror = True
        except ValueError:
            pass
    return temps, oserror


def _read_temperature(caches):
    """Average temperature (C) from thermal zones, falling back to hwmon when none are usable."""
    def cached_paths(kind):
        if caches is None:
            return None
        return caches.get(kind)

    def store(kind, paths):
        if caches is not None:
            caches[kind] = paths or None

    thermal_paths = cached_paths("thermal")
    if thermal_paths is None:
        thermal_paths = _discover_thermal_paths()
        store("thermal", thermal_paths)
    temps, oserror = _read_temps(thermal_paths, True)
    if oserror and thermal_paths:
        thermal_paths = _discover_thermal_paths()
        store("thermal", thermal_paths)
        temps, _ = _read_temps(thermal_paths, True)

    if not temps:
        hwmon_paths = cached_paths("hwmon")
        if hwmon_paths is None:
            hwmon_paths = _discover_hwmon_paths()
            store("hwmon", hwmon_paths)
        temps, oserror = _read_temps(hwmon_paths, False)
        if oserror and hwmon_paths:
            hwmon_paths = _discover_hwmon_paths()
            store("hwmon", hwmon_paths)
            temps, _ = _read_temps(hwmon_paths, False)
    if not temps:
        return 0
    return round(sum(temps) / len(temps))


def _snapshot(prev, clock, min_delta, publish, caches=None):
    """One full snapshot dict plus the counters that this snapshot measured from."""
    (cpu_pct, net_bytes_sec, gpu_pct), counters = _delta(prev, min_delta, clock)
    if publish:
        _publish_state(counters)

    busy = _read_gpu_busy(caches)
    if busy is not None:
        gpu_pct = busy

    if net_bytes_sec >= 1024 * 1024:
        net_str = f"{net_bytes_sec / (1024 * 1024):.1f} MB/s"
    elif net_bytes_sec >= 1024:
        net_str = f"{net_bytes_sec / 1024:.0f} KB/s"
    else:
        net_str = f"{int(net_bytes_sec)} B/s"

    # RAM
    mem = {}
    try:
        with open('/proc/meminfo') as f:
            for line in f:
                parts = line.split(':')
                if len(parts) == 2:
                    mem[parts[0].strip()] = int(parts[1].split()[0])
    except (OSError, ValueError, IndexError):
        mem = {}
    total_kb = mem.get('MemTotal', 0)
    if total_kb > 0:
        avail_kb = mem.get('MemAvailable', mem.get('MemFree', 0))
        used_kb = max(0, total_kb - avail_kb)
        ram_pct = round((used_kb / total_kb) * 100)
        ram_used_gb = round(used_kb / (1024 * 1024), 1)
        ram_total_gb = round(total_kb / (1024 * 1024), 1)
    else:
        ram_pct, ram_used_gb, ram_total_gb = 0, 0, 0

    # Disk
    try:
        st = os.statvfs('/')
        du_total = st.f_blocks * st.f_frsize
        du_used = (st.f_blocks - st.f_bfree) * st.f_frsize
        du_free = st.f_bavail * st.f_frsize
    except GAUGE_ERRORS:
        du_total = du_used = du_free = 0
    if du_total > 0:
        disk_pct = round((du_used / du_total) * 100)
        disk_used_gb = round(du_used / (1024**3), 1)
        disk_free_gb = round(du_free / (1024**3), 1)
        disk_total_gb = round(du_total / (1024**3), 1)
    else:
        disk_pct, disk_used_gb, disk_free_gb, disk_total_gb = 0, 0, 0, 0

    # Temperature
    try:
        temp_c = _read_temperature(caches)
    except (OSError, ValueError):
        temp_c = 0

    return {
        "cpu": cpu_pct,
        "gpu": gpu_pct,
        "ram": ram_pct,
        "ram_used": ram_used_gb,
        "ram_total": ram_total_gb,
        "disk": disk_pct,
        "disk_used": disk_used_gb,
        "disk_free": disk_free_gb,
        "disk_total": disk_total_gb,
        "temp": temp_c,
        "net": net_str,
    }, counters


def get_sysmon():
    """One snapshot for the one-shot CLI: the baseline comes from (and is written back to) the shared state file,
    so separately spawned samplers still see a real delta."""
    return _snapshot(_prev_from_state(), time.time, MIN_DELTA, publish=True)[0]


def stream(interval):
    """Print one JSON snapshot per line forever, so a widget keeps one process instead of spawning a fresh
    interpreter every few seconds. The baseline stays in memory (time.monotonic), so the resident reader writes
    no state file at all (0 disk writes/min) and cannot race another widget for it."""
    if not math.isfinite(interval):
        raise ValueError("stream interval must be finite")
    interval = max(0.1, interval)
    prev = None
    caches = {}
    while True:
        data, prev = _snapshot(prev, time.monotonic, 0.0, publish=False, caches=caches)
        print(json.dumps(data), flush=True)
        time.sleep(interval)


if __name__ == '__main__':
    import sys
    args = sys.argv[1:]
    if args and args[0] == '--stream':
        try:
            interval = float(args[1]) if len(args) > 1 else 2.0
        except ValueError:
            interval = 2.0
        if not math.isfinite(interval):
            sys.stderr.write("sysmon_reader: --stream interval must be finite\n")
            raise SystemExit(2)
        try:
            stream(max(0.1, interval))
        except (KeyboardInterrupt, BrokenPipeError):
            pass
    else:
        print(json.dumps(get_sysmon()))
