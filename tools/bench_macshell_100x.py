#!/usr/bin/env python3
"""Reproducible 5-dimension benchmark for MacShell (item 483).

Measures a source tree (the working tree, or any git revision extracted to a temp
dir) on the paths that actually run in the shell:

  speed      node microbenchmarks of the QML JS hot paths (SearchCore, SettingsNav,
             WindowMgmt, MenuBar, Spotlight)
  cpu        static process/timer inventory (QML Process{}, repeating Timers)
  ram/vram   offscreen-loader, image and texture inventory (Image/AnimatedImage,
             sourceSize, layer.enabled)
  storage    disk-write hot spots (settings writes, unbounded cache hints)
  bandwidth  every http(s) endpoint literal

Live CPU/RAM/VRAM/IO/spawn counters are sampled from a running `qs -c MacShell`
through /proc only when --live is given (never stopped or restarted).

usage:
  python3 -I tools/bench_macshell_100x.py [--rev REV] [--json FILE]
                                          [--baseline FILE] [--repeat N] [--live]
Exit: 0 ok, 2 bad usage.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
HARNESS = os.path.join(HERE, "bench_macshell_100x.mjs")

QML_DIRS = ("MacShell", "shared", "MacLock")

# extension buckets for the storage metric: files the shell rewrites on a timer
STORAGE_HINTS = (
    (r"FileView\s*\{", "fileviews"),
    (r"writeAdapter|savePrefs|writeFile|\.write\(", "write_sites"),
)


def tree_files(root):
    for d in QML_DIRS:
        base = os.path.join(root, d)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirs, names in os.walk(base):
            for n in names:
                if n.endswith(".qml"):
                    yield os.path.join(dirpath, n)


def brace_block(s, start):
    i = s.find("{", start)
    if i < 0:
        return ""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i:j + 1]
    return s[i:]


def static_metrics(root):
    st = dict(
        qml_files=0, timers=0, repeat_timers=0, repeat_ungated=0, short_repeat_timers=0,
        processes=0, images=0, images_no_sourceSize=0, animated_images=0,
        layer_enabled_true=0, network_endpoints=0, fileviews=0, write_sites=0,
        unbounded_cache_hints=0, noop_write_guards=0,
    )
    for f in tree_files(root):
        st["qml_files"] += 1
        s = open(f, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r"\bTimer\s*\{", s):
            st["timers"] += 1
            b = brace_block(s, m.start())
            if re.search(r"repeat:\s*true", b):
                st["repeat_timers"] += 1
                if "running:" not in b:
                    st["repeat_ungated"] += 1
                iv = re.search(r"interval:\s*(\d+)", b)
                if iv and int(iv.group(1)) < 100:
                    st["short_repeat_timers"] += 1
        st["processes"] += len(re.findall(r"\bProcess\s*\{", s))
        for m in re.finditer(r"\b(AnimatedImage|Image)\s*\{", s):
            st["images"] += 1
            b = brace_block(s, m.start())
            if m.group(1) == "AnimatedImage":
                st["animated_images"] += 1
            if "sourceSize" not in b:
                st["images_no_sourceSize"] += 1
        st["layer_enabled_true"] += len(re.findall(r"layer\.enabled:\s*true", s))
        for line in s.splitlines():
            for u in re.findall(r"https?://[^\s\"'`)]+", line):
                if re.match(r"https?://(localhost|127\.0\.0\.1)", u):
                    continue
                if re.search(r"(w3\.org|qt\.io|example\.com|schema|xmlns)", u):
                    continue
                st["network_endpoints"] += 1
        for pat, key in STORAGE_HINTS:
            st[key] += len(re.findall(pat, s))
        # a JS map/array module-level cache assigned once and only ever grown
        st["unbounded_cache_hints"] += len(re.findall(r"^\s*var\s+\w*(?:cache|Cache|seen|Seen|history)\w*\s*=\s*\{\}", s, re.M))
        st["noop_write_guards"] += len(re.findall(r"if \(s === lastSavedSettings\) return;", s))
    return st


def micro_metrics(root, repeat):
    out = subprocess.run(
        ["node", HARNESS, root, "--repeat", str(repeat)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(out.stdout)


def live_metrics(seconds=20):
    pid = subprocess.run(["pgrep", "-f", r"qs .*-c MacShell"], capture_output=True, text=True).stdout.split()
    if not pid:
        return {}
    pid = int(pid[0])
    base = f"/proc/{pid}"

    def status():
        d = {}
        for line in open(os.path.join(base, "status")):
            k, _, v = line.partition(":")
            d[k] = v.strip()
        return d

    def ticks():
        p = open(os.path.join(base, "stat")).read().split()
        return int(p[13]) + int(p[14])

    def io():
        d = {}
        for line in open(os.path.join(base, "io")):
            k, _, v = line.partition(":")
            d[k] = int(v)
        return d

    hz = os.sysconf("SC_CLK_TCK")
    st0, t0, io0 = status(), ticks(), io()
    import time
    time.sleep(seconds)
    st1, t1, io1 = status(), ticks(), io()
    return dict(
        cpu_percent=round((t1 - t0) / hz / seconds * 100.0, 3),
        rss_kb=int(st1.get("VmRSS", "0 kB").split()[0]),
        threads=int(st1.get("Threads", 0)),
        fds=len(os.listdir(os.path.join(base, "fd"))),
        disk_write_bytes=io1["write_bytes"] - io0["write_bytes"],
        disk_read_bytes=io1["read_bytes"] - io0["read_bytes"],
        syscalls_read=io1["syscr"] - io0["syscr"],
        syscalls_write=io1["syscw"] - io0["syscw"],
    )


def materialize(rev, tmp):
    archive = subprocess.run(
        ["git", "archive", "--format=tar", rev], cwd=REPO, check=True, stdout=subprocess.PIPE,
    )
    subprocess.run(["tar", "-x", "-C", tmp], input=archive.stdout, check=True)
    return tmp


def flatten(d, p=""):
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out.update(flatten(v, p + k + "."))
        else:
            out[p + k] = v
    return out


def main():
    ap = argparse.ArgumentParser(description="MacShell 5-dimension benchmark")
    ap.add_argument("--rev", help="measure this git revision instead of the working tree")
    ap.add_argument("--compare", metavar="REV", help="paired benchmark of REV against the working tree (interleaved, noise-proof)")
    ap.add_argument("--json", help="write the raw metrics JSON here")
    ap.add_argument("--baseline", help="compare against an earlier --json snapshot")
    ap.add_argument("--repeat", type=int, default=3, help="best-of N for each microbenchmark")
    ap.add_argument("--live", action="store_true", help="also sample a running qs -c MacShell via /proc")
    args = ap.parse_args()
    if args.repeat < 1:
        ap.error("--repeat must be at least 1")

    if args.compare:
        tmp = tempfile.mkdtemp(prefix="macshell-bench-")
        try:
            base = materialize(args.compare, tmp)
            out = subprocess.run(["node", HARNESS, base, REPO, "--repeat", str(args.repeat)],
                                 check=True, capture_output=True, text=True).stdout
            pair = json.loads(out)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        ca, cb = pair["a"]["calibration.spin"], pair["b"]["calibration.spin"]
        print(f"paired benchmark: {args.compare} (baseline) vs working tree, calibration {ca:.1f} / {cb:.1f} ms")
        print(f"{'metric':38} {'baseline':>12} {'now':>12} {'factor':>8}")
        for k in pair["a"]:
            if k == "calibration.spin":
                continue
            na, nb = pair["a"][k] / ca, pair["b"][k] / cb
            print(f"{k:38} {pair['a'][k]:>12.3f} {pair['b'][k]:>12.3f} {na / nb:>7.2f}x")
        return 0

    tmp = None
    try:
        if args.rev:
            tmp = tempfile.mkdtemp(prefix="macshell-bench-")
            root = materialize(args.rev, tmp)
        else:
            root = REPO
        doc = dict(
            rev=args.rev or "worktree",
            static=static_metrics(root),
            micro=micro_metrics(root, args.repeat),
        )
        if args.live:
            doc["live"] = live_metrics()
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)

    text = json.dumps(doc, indent=2)
    if args.json:
        open(args.json, "w").write(text + "\n")
    print(text)

    if args.baseline:
        a = flatten(json.load(open(args.baseline)))
        b = flatten(doc)
        print("\nmetric                          baseline          now      delta   factor")
        for k in sorted(set(a) | set(b)):
            va, vb = a.get(k), b.get(k)
            if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
                continue
            d = vb - va
            pct = f"{d / va * 100:+.1f}%" if va else "n/a"
            factor = f"{va / vb:.2f}x" if vb else "-"
            print(f"{k:30} {va:>12} {vb:>12} {pct:>10} {factor:>7}")
        # Microbenchmarks are normalised by the calibration loop of their own run so a
        # different CPU state cannot fake a speedup.
        ca, cb = a.get("micro.calibration.spin"), b.get("micro.calibration.spin")
        if ca and cb:
            print("\nmicro (normalised by calibration.spin)")
            for k in sorted(set(a) | set(b)):
                if not k.startswith("micro.") or k == "micro.calibration.spin":
                    continue
                va, vb = a.get(k), b.get(k)
                if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)):
                    continue
                na, nb = va / ca, vb / cb
                factor = f"{na / nb:.2f}x" if nb else "-"
                print(f"{k:38} {na:>10.5f} {nb:>10.5f} {factor:>7}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
