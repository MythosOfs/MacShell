"""One line of memory figures of the process argv[1]: VRAM MiB, RSS + swap of it and of its children, GTT, threads."""
import glob
import os
import sys

UNIT = {"B": 1 / 1048576, "KiB": 1 / 1024, "MiB": 1, "GiB": 1024}


def rss(pid):
    """Resident plus swapped out: under memory pressure RSS alone shrinks without anything being freed."""
    try:
        return sum(int(line.split()[1]) for line in open(f"/proc/{pid}/status") if line.startswith(("VmRSS", "VmSwap"))) / 1024
    except OSError:
        return 0.0


def drm(root, key):
    """The sum over the DRM clients of the process (several fds may name one client)."""
    clients = {}
    for fd in glob.glob(f"/proc/{root}/fdinfo/*"):
        try:
            d = {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in open(fd, errors="ignore"))}
        except OSError:
            continue
        if "drm-client-id" in d:
            n, u = (d.get(key, "0").split() + ["B"])[:2]
            clients[d["drm-client-id"]] = max(clients.get(d["drm-client-id"], 0), float(n) * UNIT[u])
    return sum(clients.values())


def main():
    if len(sys.argv) != 2 or not sys.argv[1].isascii() or not sys.argv[1].isdigit() or int(sys.argv[1]) <= 0:
        print("usage: mem.py PID", file=sys.stderr)
        sys.exit(2)
    root = int(sys.argv[1])
    parents = {}
    for d in glob.glob("/proc/[0-9]*"):
        try:
            parents[int(d[6:])] = int(open(d + "/stat").read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError):
            pass
    kids, todo = [], [root]
    while todo:
        at = todo.pop()
        for child, parent in parents.items():
            if parent == at:
                kids.append(child)
                todo.append(child)
    try:
        nthreads = len(os.listdir(f"/proc/{root}/task"))
    except OSError:
        nthreads = 0
    print("%.2f rss_qs=%.2f rss_children=%.2f nchildren=%d gtt=%.2f threads=%d" % (
        drm(root, "drm-total-vram"), rss(root), sum(map(rss, kids)), len(kids), drm(root, "drm-total-gtt"), nthreads))


if __name__ == "__main__":
    main()
