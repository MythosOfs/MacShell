#!/usr/bin/env python3
# The stream mode lives as long as a System Monitor widget is on screen, so this file imports only what a sample
# needs: glob, shutil, tempfile and pathlib cost about 2 MB of resident memory for one listdir, statvfs and rename.
import json
import os
import time

STATE_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("XDG_CACHE_HOME")
                         or os.path.join(os.path.expanduser("~"), ".cache"), "macshell")
STATE_FILE = os.path.join(STATE_DIR, "sysmon.json")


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

def get_current_counters():
    # CPU
    i, t = 0, 1
    try:
        with open('/proc/stat') as f:
            fields = [float(x) for x in f.readline().strip().split()[1:8]]
        i, t = fields[3] + fields[4], sum(fields)
    except:
        pass

    # Network
    net_bytes = 0
    try:
        with open('/proc/net/dev') as f:
            for line in f:
                if ':' in line and line.split(':', 1)[0].strip() != 'lo':
                    parts = line.split(':')[1].split()
                    if len(parts) >= 9:
                        net_bytes += int(parts[0]) + int(parts[8])
    except:
        pass

    # GPU
    gpu_rc6 = -1
    for p in ['/sys/class/drm/card1/power/rc6_residency_ms', '/sys/class/drm/card0/power/rc6_residency_ms']:
        if os.path.exists(p):
            try:
                with open(p) as f:
                    gpu_rc6 = int(f.read().strip())
                break
            except:
                pass

    return time.time(), i, t, net_bytes, gpu_rc6

def get_sysmon():
    now, curr_idle, curr_total, curr_net, curr_gpu_rc6 = get_current_counters()

    prev_state = None
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                prev_state = json.load(f)
        except:
            pass

    try:
        prev = (prev_state["time"], prev_state["idle"], prev_state["total"], prev_state["net"],
                prev_state.get("gpu_rc6", -1))
        usable = 0.5 <= now - prev[0] <= 10.0
    except (KeyError, TypeError, AttributeError):       # no state yet, or not ours: it must not stop the reader
        usable = False
    if usable:
        cpu_pct, net_bytes_sec, gpu_pct = _usage(now, curr_idle, curr_total, curr_net, curr_gpu_rc6, *prev)
    else:
        # No sample to compare with (first run), or one that is too fresh or too old: measure over 50 ms.
        time.sleep(0.05)
        cpu_pct, net_bytes_sec, gpu_pct = _usage(*get_current_counters(), now, curr_idle, curr_total, curr_net,
                                                 curr_gpu_rc6)

    # Other widgets and screens can sample at the same time.
    tmp_path = f"{os.fspath(STATE_FILE)}.{os.getpid()}.tmp"
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"time": now, "idle": curr_idle, "total": curr_total, "net": curr_net, "gpu_rc6": curr_gpu_rc6}, f)
        os.replace(tmp_path, STATE_FILE)
    except OSError:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    for card in _entries("/sys/class/drm", "card"):
        try:
            with open(os.path.join(card, "device", "gpu_busy_percent")) as f:
                gpu_pct = max(0, min(100, int(f.read())))
            break
        except (OSError, ValueError):
            continue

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
        total_kb = mem.get('MemTotal', 1)
        avail_kb = mem.get('MemAvailable', mem.get('MemFree', 0))
        used_kb = max(0, total_kb - avail_kb)
        ram_pct = round((used_kb / total_kb) * 100)
        ram_used_gb = round(used_kb / (1024 * 1024), 1)
        ram_total_gb = round(total_kb / (1024 * 1024), 1)
    except:
        ram_pct, ram_used_gb, ram_total_gb = 0, 0, 0

    # Disk
    try:
        st = os.statvfs('/')
        du_total, du_used, du_free = st.f_blocks * st.f_frsize, (st.f_blocks - st.f_bfree) * st.f_frsize, st.f_bavail * st.f_frsize
        disk_pct = round((du_used / du_total) * 100)
        disk_used_gb = round(du_used / (1024**3), 1)
        disk_free_gb = round(du_free / (1024**3), 1)
        disk_total_gb = round(du_total / (1024**3), 1)
    except:
        disk_pct, disk_used_gb, disk_free_gb, disk_total_gb = 0, 0, 0, 0

    # Temperature
    temp_c = 0
    try:
        temps = []
        for p in (os.path.join(z, 'temp') for z in _entries('/sys/class/thermal', 'thermal_zone')):
            try:
                with open(p) as f:
                    v = int(f.read().strip())
                    if v > 1000: v /= 1000
                    if 20 <= v <= 115:
                        temps.append(v)
            except:
                pass
        if temps:
            temp_c = round(sum(temps) / len(temps))
        else:
            for p in (t for h in _entries('/sys/class/hwmon', 'hwmon') for t in _entries(h, 'temp') if t.endswith('_input')):
                try:
                    with open(p) as f:
                        v = int(f.read().strip()) / 1000
                        if 20 <= v <= 115:
                            temps.append(v)
                except:
                    pass
            if temps:
                temp_c = round(sum(temps) / len(temps))
    except:
        pass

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
        "net": net_str
    }

def stream(interval):
    """Print one JSON snapshot per line forever, so a widget keeps one process instead of
    spawning a fresh interpreter every few seconds. Each snapshot still shares the state
    file with other samplers, exactly like the one-shot mode."""
    while True:
        print(json.dumps(get_sysmon()), flush=True)
        time.sleep(interval)

if __name__ == '__main__':
    import sys
    args = sys.argv[1:]
    if args and args[0] == '--stream':
        try:
            interval = float(args[1]) if len(args) > 1 else 2.0
        except ValueError:
            interval = 2.0
        try:
            stream(max(0.1, interval))
        except (KeyboardInterrupt, BrokenPipeError):
            pass
    else:
        print(json.dumps(get_sysmon()))
