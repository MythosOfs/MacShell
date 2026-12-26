#!/usr/bin/env bash
# Reproducible, read-only performance snapshot for MacShell (item 465).
# Static metrics come from the source tree; live metrics are sampled from a running
# `qs -c MacShell` process through /proc only (never stopped, restarted or written to).
#
# usage: bash scripts/bench-macshell.sh [options]
#   --pid PID            profile this process (default: auto-detect `qs -c MacShell`)
#   --seconds N          live sample window (default 20)
#   --json FILE          write the raw metrics as JSON
#   --baseline FILE      compare against an earlier --json snapshot and print deltas
#   --no-live            static metrics only
# Exit: 0 ok, 2 bad usage, 3 no live process (static metrics are still printed).
cd "$(dirname "$0")/.." || exit 1
src=.
pid=""
seconds=20
json_out=""
baseline=""
live=1
need_value() {
    [ "$#" -ge 2 ] || { echo "error: $1 needs a value" >&2; exit 2; }
}
while [ $# -gt 0 ]; do
    case "$1" in
        --pid) need_value "$@"; pid=$2; shift 2 ;;
        --seconds) need_value "$@"; seconds=$2; shift 2 ;;
        --json) need_value "$@"; json_out=$2; shift 2 ;;
        --baseline) need_value "$@"; baseline=$2; shift 2 ;;
        --no-live) live=0; shift ;;
        -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done
if [ -n "$pid" ]; then
    case "$pid" in *[!0-9]*) echo "error: --pid must be numeric" >&2; exit 2 ;; esac
fi
case "$seconds" in
    ''|*[!0-9]*|0) echo "error: --seconds must be a positive integer" >&2; exit 2 ;;
esac
if [ "$live" = 1 ] && [ -z "$pid" ]; then
    pid=$(pgrep -f -- 'qs .*-c MacShell' 2>/dev/null | head -n1)
fi
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
python3 -B - "$src" "$pid" "$seconds" "$tmp" <<'PY' || { echo "error: failed to collect metrics" >&2; exit 1; }
import json, os, re, subprocess, sys, time, glob
src, pid, seconds, out = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
pid = int(pid) if pid.isdigit() else None

def blocks(s, pat):
    for m in re.finditer(pat, s):
        i = m.end() - 1
        d = 0
        for j in range(i, len(s)):
            if s[j] == "{": d += 1
            elif s[j] == "}":
                d -= 1
                if d == 0:
                    yield m, s[i:j + 1]
                    break

files = (glob.glob(f"{src}/MacShell/**/*.qml", recursive=True)
         + glob.glob(f"{src}/shared/**/*.qml", recursive=True)
         + glob.glob(f"{src}/MacLock/**/*.qml", recursive=True))
st = dict(files=len(files), timers=0, repeat_timers=0, repeat_ungated=0,
          processes=0, images=0, images_no_sourceSize=0,
          animated_images=0, animated_images_no_sourceSize=0,
          layer_enabled_true=0, network_endpoints=0, short_repeat_timers=0,
          hot_path_unbatched_probes=0, batched_hyprctl_probes=0)
for f in files:
    s = open(f, encoding="utf-8").read()
    for _, b in blocks(s, r"\bTimer\s*\{"):
        st["timers"] += 1
        if "repeat: true" in b:
            st["repeat_timers"] += 1
            if "running:" not in b:
                st["repeat_ungated"] += 1
            m = re.search(r"interval:\s*(\d+)", b)
            if m and int(m.group(1)) < 100:
                st["short_repeat_timers"] += 1
    st["processes"] += len(re.findall(r"\bProcess\s*\{", s))
    for m, b in blocks(s, r"\b(AnimatedImage|Image)\s*\{"):
        st["images"] += 1
        anim = m.group(1) == "AnimatedImage"
        if anim:
            st["animated_images"] += 1
        if "sourceSize" not in b:
            st["images_no_sourceSize"] += 1
            if anim:
                st["animated_images_no_sourceSize"] += 1
    st["layer_enabled_true"] += len(re.findall(r"layer\.enabled:\s*true", s))
    st["network_endpoints"] += len(re.findall(r"https?://", s))
    fallback = ""
    for _, b in blocks(s, r"\bProcess\s*\{"):
        if re.search(r"id:\s*\w*Legacy", b):
            fallback += b
    st["hot_path_unbatched_probes"] += s.count("hyprctl -j monitors") - fallback.count("hyprctl -j monitors")
    st["batched_hyprctl_probes"] += len(re.findall(r"hyprctl\", \"--batch\"", s))

live = {}
if pid and os.path.isdir(f"/proc/{pid}"):
    def status():
        d = {}
        for line in open(f"/proc/{pid}/status"):
            k, _, v = line.partition(":")
            d[k] = v.strip()
        return d
    def ticks():
        p = open(f"/proc/{pid}/stat").read().split()
        return int(p[13]) + int(p[14])
    def io():
        d = {}
        for line in open(f"/proc/{pid}/io"):
            k, _, v = line.partition(":")
            d[k] = int(v)
        return d
    def vram():
        clients = {}
        for fd in glob.glob(f"/proc/{pid}/fdinfo/*"):
            cur = {}
            for line in open(fd, errors="ignore"):
                k, _, v = line.partition(":")
                if k.strip() in ("drm-client-id", "drm-total-vram", "drm-total-gtt", "drm-total-cpu"):
                    cur[k.strip()] = v.strip()
            cid = cur.get("drm-client-id")
            if cid is None:
                continue
            agg = clients.setdefault(cid, {})
            for k in ("drm-total-vram", "drm-total-gtt", "drm-total-cpu"):
                if k in cur:
                    agg[k] = max(agg.get(k, 0), int(cur[k].split()[0]))
        tot = {}
        for agg in clients.values():
            for k, v in agg.items():
                tot[k] = tot.get(k, 0) + v
        return clients, tot
    def children():
        seen = set()
        for t in glob.glob(f"/proc/{pid}/task/*/children"):
            try:
                for c in open(t).read().split():
                    seen.add(c)
            except OSError:
                pass
        return seen
    st0, t0, io0 = status(), ticks(), io()
    hz = os.sysconf("SC_CLK_TCK")
    initial = children()
    spawn = set()
    end = time.time() + seconds
    while time.time() < end:
        spawn |= (children() - initial)
        time.sleep(0.2)
    st1, t1, io1 = status(), ticks(), io()
    clients, vram_tot = vram()
    pss = rss = 0
    try:
        for line in open(f"/proc/{pid}/smaps_rollup"):
            if line.startswith("Pss:"):
                pss = int(line.split()[1])
            elif line.startswith("Rss:"):
                rss = int(line.split()[1])
    except OSError:
        pass
    cpu = (t1 - t0) / hz / seconds * 100.0
    live = dict(pid=pid, seconds=seconds, cpu_percent=round(cpu, 3),
                rss_kb=int(st1.get("VmRSS", "0 kB").split()[0]),
                pss_kb=pss, threads=int(st1.get("Threads", 0)),
                fds=len(glob.glob(f"/proc/{pid}/fd/*")),
                disk_write_bytes=io1["write_bytes"] - io0["write_bytes"],
                disk_read_bytes=io1["read_bytes"] - io0["read_bytes"],
                syscalls_read=io1["syscr"] - io0["syscr"],
                syscalls_write=io1["syscw"] - io0["syscw"],
                spawns=len(spawn), spawns_per_min=round(len(spawn) * 60.0 / seconds, 1),
                vram_clients=len(clients), vram_total_kb=vram_tot.get("drm-total-vram", 0),
                gtt_total_kb=vram_tot.get("drm-total-gtt", 0))

doc = dict(static=st, live=live)
json.dump(doc, open(out, "w"), indent=2)
PY
cat "$tmp"
if [ -n "$json_out" ]; then
    cp "$tmp" "$json_out" || { echo "error: cannot write $json_out" >&2; exit 1; }
    echo "wrote $json_out"
fi
if [ -n "$baseline" ]; then
    python3 -B - "$baseline" "$tmp" <<'PY' || { echo "error: baseline comparison failed" >&2; exit 1; }
import json, sys
a = json.load(open(sys.argv[1]))
b = json.load(open(sys.argv[2]))
def flat(d, p=""):
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(flat(v, f"{p}{k}."))
        else:
            out[f"{p}{k}"] = v
    return out
fa, fb = flat(a), flat(b)
print("\nmetric                          baseline      now     delta")
for k in sorted(set(fa) | set(fb)):
    va, vb = fa.get(k), fb.get(k)
    if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
        d = vb - va
        pct = f"{d / va * 100:+.1f}%" if va else "n/a"
        print(f"{k:30} {va:>10} {vb:>8} {d:>+9} {pct}")
PY
fi
[ -n "$pid" ] && [ -d "/proc/$pid" ] && exit 0
[ "$live" = 1 ] && exit 3
exit 0
