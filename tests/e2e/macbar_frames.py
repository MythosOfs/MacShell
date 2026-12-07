"""Item 232 evaluation: finds frames of a lossless recording whose menu bar strip is empty.
The bar window is transparent over the always-there bar background window ("macbarbg"), so a frame without the bar scene shows the
background but none of the bar's content. Crop: the left part of the strip (Apple logo and menus; no clock, tray or Control Center
icon, which change by themselves). Reference = the most common crop of the recording. A hit is a frame whose crop is flat where the
reference is not (empty), or differs from the reference by more than the glyph noise in any other way ("other": the bar squashed to 1 px, stretched, grey).
Usage: python3 -B macbar_frames.py <rec.mkv> <steps.txt> [hit dir]   exit 0 = no hit, 1 = hits or unusable recording"""
import collections
import os
import subprocess
import sys

import numpy as np
from PIL import Image

CROP_W, CROP_H = 560, 24        # px of the output (2560 wide at scale 1): menus only, inside the 28 px bar
DIFF = 40                        # mean RGB change (sum over channels) from the reference that counts as a different frame


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip().split(",")
    return int(out[0]), int(out[1])


def main():
    rec, steps, hitdir = sys.argv[1], sys.argv[2], (sys.argv[3] if len(sys.argv) > 3 else None)
    w, h = probe(rec)
    pts = [float(x.rstrip(",")) for x in subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "frame=pts_time",
                                                         "-of", "csv=p=0", rec], capture_output=True, text=True).stdout.split()]
    cw, ch = min(CROP_W, w), CROP_H
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", rec, "-vf", f"crop={cw}:{ch}:0:0", "-fps_mode", "passthrough", "-f", "rawvideo",
                          "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = cw * ch * 3
    crops = []
    while True:
        b = p.stdout.read(n)
        if len(b) < n:
            break
        crops.append(np.frombuffer(b, np.uint8).reshape(ch, cw, 3).astype(np.int16))
    p.wait()
    if len(crops) < 50:
        print(f"FAIL only {len(crops)} frames recorded")
        return 1
    cnt = collections.Counter(c.tobytes() for c in crops)
    ref = np.frombuffer(cnt.most_common(1)[0][0], np.int16).reshape(ch, cw, 3)
    refstd = float(ref.std())
    if refstd < 8:
        print(f"FAIL the reference bar strip is flat (std {refstd:.1f}): no bar content to compare")
        return 1
    hits = []
    for i, c in enumerate(crops):
        d = float(np.abs(c - ref).sum(axis=2).mean())
        if d > DIFF:
            hits.append((i, d, float(c.std())))
    rows = [l.split() for l in open(steps)]
    t0 = pts[0]
    print(f"frames {len(crops)} ({pts[-1] - pts[0]:.0f} s), rounds {sum(1 for r in rows if r[1] == 'cc-open')}, "
          f"resizes (cc, notification centre, toast) {sum(1 for r in rows if r[1] in ('cc-open', 'np-open', 'toast'))}, reference std {refstd:.0f}")
    empty = [x for x in hits if x[2] < refstd * 0.3]
    print(f"hits {len(hits)} (empty {len(empty)}, other {len(hits) - len(empty)})")
    if hitdir and hits:
        os.makedirs(hitdir, exist_ok=True)
        for i, d, s in hits[:40]:
            Image.fromarray(crops[i].astype(np.uint8)).save(f"{hitdir}/hit-{i:05d}-t{pts[i] - t0:.2f}.png")
    for i, d, s in hits[:15]:
        print(f"  frame {i} t={pts[i] - t0:.2f}s diff {d:.0f} std {s:.0f}")
    print("FAIL" if hits else "PASS")
    return 1 if hits else 0


sys.exit(main())
