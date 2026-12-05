"""Frame-by-frame check of Mission Control's open/close morph, from the lossless recordings mission-control-inner.sh leaves.

Every test window is one solid colour. Per output and frame the colour's bounding box is matched against the straight path
between a real place R (hyprctl at/size, monitor offset and scale applied) and a tile T (bounding box in the steady-state
screenshots). A fading card blends with what is behind it and is not seen at all, so fades count as "not seen" (N).
Scene times come from steps.log (uptime); a recording's first changed frame is its "sync" step (a dim flash).
Prints one "ok"/"FAIL" line per check, exit 1 on a failure. Usage: python3 -B mc_frames.py <profile dir>"""
import glob
import json
import os
import subprocess
import sys

import numpy as np
from PIL import Image

COLOURS = {"mcA": "8b1e1e", "mcB": "1e5a8b", "mcC": "1e8b3a", "mcD": "6a1e8b", "mcE": "8b4a1e",
           "mcF": "8b6d1e", "mcG": "1e7f8b", "mcH": "5a8b1e", "mcI": "8b1e6d"}
REC_W = 1280        # wf-recorder scales every output to this width
TOL = 6             # px in the recording: rounding, scaling and the card's rounded corners
SYNC = 12           # mean RGB change (sum) against the first frame that marks the sync flash
POP = 120           # mean RGB distance (sum) to the window colour one frame before a late snapshot is fully there: a hard pop is ~180, a blend at 15-25 fps ~90
PS = np.linspace(0, 1, 201)


def rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.int16)


def bbox(img, col, minpx=4):
    m = np.abs(img - col).sum(axis=2) <= 9
    rows, cols = np.nonzero(m.sum(axis=1) >= minpx)[0], np.nonzero(m.sum(axis=0) >= minpx)[0]
    if len(rows) < 3 or len(cols) < 3:
        return None
    return np.array([cols[0], rows[0], cols[-1] + 1, rows[-1] + 1], float)


def frames(path, w, h):
    pts = [float(x.rstrip(",")) for x in subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "frame=pts_time",
                                             "-of", "csv=p=0", path], capture_output=True, text=True).stdout.split()]
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    n = w * h * 3
    for t in pts:
        b = p.stdout.read(n)
        if len(b) < n:
            break
        yield t, np.frombuffer(b, np.uint8).reshape(h, w, 3).astype(np.int16)
    p.stdout.close()
    p.wait()


def fit(r, pairs, lim, shrink=0.25):
    """Best place on any R->T path: (outside px, p). outside = how far the box leaves the path's rect; shrinking costs `shrink` per px
    (0: the least outside over the whole path). The card flies as a whole rect (R may reach past the output) that the output, [0, 0, lim],
    cuts off per frame."""
    best = None
    for R, T in pairs:
        d = r[None, :] - np.clip(R[None, :] + PS[:, None] * (T - R)[None, :], 0, lim)
        out = np.maximum.reduce([-d[:, 0], -d[:, 1], d[:, 2], d[:, 3], np.zeros(len(PS))])
        ins = np.maximum.reduce([d[:, 0], d[:, 1], -d[:, 2], -d[:, 3], np.zeros(len(PS))])
        i = int(np.argmin(out + shrink * ins))
        if best is None or out[i] + shrink * ins[i] < best[0]:
            best = (out[i] + shrink * ins[i], out[i], PS[i], R, T)
    return best[1:]


def behind_fullscreen(snap, cls):
    me = next((c for c in snap if c["class"] == cls), None)
    return me is not None and any(c is not me and c["workspace"]["id"] == me["workspace"]["id"] and c.get("fullscreen", 0) > 0 for c in snap)


def under_float(snap, cls, real, sc):
    """cls tiled below a floating window that overlaps its new place: only part of the window is seen, which may be the old place"""
    me = next((c for c in snap if c["class"] == cls), None)
    a = real[cls].get(sc)
    return me is not None and a is not None and not me["floating"] and any(
        c["floating"] and (b := real.get(c["class"], {}).get(sc)) is not None and b[0] < a[2] and a[0] < b[2] and b[1] < a[3] and a[1] < b[3]
        for c in snap if c is not me)


def main(d):
    mons = {m["name"]: m for m in json.load(open(os.path.join(d, "monitors.json")))}
    snaps = {os.path.basename(f)[8:-5]: json.load(open(f)) for f in glob.glob(os.path.join(d, "clients-*.json"))}
    steps = {}
    for line in open(os.path.join(d, "steps.log")):
        t, name = line.split(" ", 1)
        steps[name.strip()] = float(t)      # a retried step (s4early) counts from its last, successful try
    ev = os.path.join(d, "events.log")
    events = [float(l.split(" ", 1)[0]) for l in open(ev)] if os.path.exists(ev) else []
    rec0 = steps["rec"]
    end = max(steps.values()) + 3
    fails = []

    def check(name, good, info=""):
        print(("ok   " if good else "FAIL ") + name + (f" ({info})" if info else ""))
        if not good:
            fails.append(name)

    def span(a, b):
        return steps.get(a, end), steps.get(b, end)

    g = next((c for c in snaps.get("s3", []) if c["class"] == "mcG"), None)     # s4 needs G where it was picked
    check("s4: G on an output after the pick (clients-s3)", g is not None)
    for name, m in sorted(mons.items()):
        rec = os.path.join(d, f"rec-{name}.mkv")
        if not os.path.exists(rec):
            check(f"{name}: recording", False, "missing")
            continue
        f = REC_W / m["width"]
        rh = int(round(m["height"] * f / 2) * 2)

        lim = np.array([REC_W, rh, REC_W, rh], float)

        def rect(c):     # the whole window in recording px, also a part past the output's edge (the path flies the whole rect)
            x, y = c["at"][0] - m["x"], c["at"][1] - m["y"]
            return np.round(np.array([x, y, x + c["size"][0], y + c["size"][1]], float) * m["scale"] * f, 1)

        def vis(r):     # what of it the output shows
            return np.clip(r, 0, lim)

        pairs, real = {}, {}
        for cls, hexc in COLOURS.items():
            real[cls] = {s: rect(c) for s, cs in snaps.items() for c in cs if c["class"] == cls and c["monitor"] == m["id"]}
            Rs = {tuple(r) for r in real[cls].values()}
            Ts = set()
            for shot in glob.glob(os.path.join(d, f"shot-*-{name}.png")):
                b = bbox(np.asarray(Image.open(shot).convert("RGB")).astype(np.int16), rgb(hexc))
                if b is not None:
                    Ts.add(tuple(np.round(b * f, 1)))
            if Rs and Ts:
                pairs[cls] = (rgb(hexc), [(np.array(R), np.array(T)) for R in Rs for T in Ts])
        # per colour, per frame: (pts, state, p, box). R/T = at an end, M = between, X = off every path, N = not seen
        track = {cls: [] for cls in pairs}
        late = []       # mcH coming into view: (pts, distance to its colour one frame before)
        first = prev = None
        sync = None
        for t, img in frames(rec, REC_W, rh):
            if first is None:
                first = img
            elif sync is None and np.abs(img - first).sum(axis=2).mean() > SYNC:
                sync = t
            for cls, (col, ps) in pairs.items():
                b = bbox(img, col)
                if b is None:
                    track[cls].append((t, "N", None, None, 0))
                    continue
                out, p, R, T = fit(b, ps, lim)
                st = "X" if out > TOL else "R" if p <= 0.02 else "T" if p >= 0.98 else "M"
                tr = track[cls]
                if cls == "mcH" and prev is not None and tr and tr[-1][1] == "N" and st in "MT":
                    w, h = (b[2] - b[0]) / 4, (b[3] - b[1]) / 4
                    x0, y0, x1, y1 = int(b[0] + w), int(b[1] + h), int(b[2] - w), int(b[3] - h)
                    late.append((t, float(np.abs(prev[y0:y1, x0:x1] - col).sum(axis=2).mean())))
                tr.append((t, st, p, b, float(np.abs(T - R).max())))
            prev = img
        check(f"{name}: sync mark seen", sync is not None and "sync" in steps)
        off = steps["sync"] - sync if sync is not None and "sync" in steps else rec0
        track = {cls: [(t + off, *x) for t, *x in tr] for cls, tr in track.items()}
        # a late snapshot (s5): how far from its colour the card was one frame before it is first fully there
        pop = {"mcH": x} if (x := next(((t + off, dist) for t, dist in late
                                        if steps.get("s5 open", end) <= t + off < steps.get("s5 close", end)), None)) else {}

        def during(tr, a, b):
            return [x for x in tr if a <= x[0] < b]

        # every colour gets one entry per frame: a card whose box touches another card's box may be partly or wholly behind it
        def hidden(cls, i):
            b = track[cls][i][3]
            return b is not None and any(o != cls and (c := track[o][i][3]) is not None and c[0] <= b[2] + TOL and b[0] <= c[2] + TOL
                                         and c[1] <= b[3] + TOL and b[1] <= c[3] + TOL for o in track)

        def flight(cls, a, b, start, want):
            """One leg [a, b): at `start` in the last frame before it, >=2 frames between, at `want` in its last frame, on one path."""
            if cls not in track:
                return False, "never seen at both ends"
            tr = track[cls]
            before, seg = [x for x in tr if x[0] < a][-1:], during(tr, a, b)
            if not before or before[0][1] != start or not seg or seg[-1][1] != want:
                return False, f"{before[0][1] if before else '-'} before, ends {seg[-1][1] if seg else '-'}"
            ends = (before[0][3], seg[-1][3]) if start == "R" else (seg[-1][3], before[0][3])
            n, off = sum(1 for x in seg if x[1] == "M"), on_one_path(cls, seg, *ends)
            return n >= 2 and not off, f"{n} moving frames, {len(off)} off the path, first at t={off[0][0] - rec0:.3f}" if off else f"{n} moving frames"

        def on_one_path(cls, seg, R0, T0):
            """frames seen off the one stored real-place->tile path whose ends are nearest R0/T0 (R0 None: by its tile only)"""
            R, T = min(pairs[cls][1], key=lambda rt: max(0 if R0 is None else np.abs(vis(rt[0]) - R0).max(), np.abs(rt[1] - T0).max()))
            idx = {id(x): i for i, x in enumerate(track[cls])}  # a card partly behind another fits a wrong p: skip those frames
            return [x for x in seg if x[1] != "N" and not hidden(cls, idx[id(x)]) and fit(x[3], [(R, T)], lim)[0] > TOL]

        moving = []
        for cls, tr in track.items():
            # a real window re-lays out right after a Hyprland event (restore from float/fullscreen): its rect is mid-change there. A box
            # wholly inside some frame of a path is on it: under a fading dim or a workspace crossfade only a strip keeps the exact colour
            xs = [x for i, x in enumerate(tr) if x[1] == "X" and not hidden(cls, i) and not any(-0.1 <= x[0] - t < 0.3 for t in events)
                  and fit(x[3], pairs[cls][1], lim, 0)[0] > TOL]
            check(f"{name} {cls}: every frame on its real-place->tile path", not xs,
                  f"{len(xs)} of {len(tr)} off, first t={xs[0][0] - rec0:.3f} box={xs[0][3].astype(int).tolist()}" if xs else f"{len(tr)} frames")
            # vanishing mid-flight and coming back (a card rebuilt or popping) vs fading out for good. A lone M right after R is the
            # resting window's strip under the starting dim, not a card in flight
            back, jumps = [], []
            for i in range(1, len(tr) - 1):
                if tr[i][1] == "N" and tr[i - 1][1] == "M" and not hidden(cls, i - 1) and not (i >= 2 and tr[i - 2][1] == "R"):
                    j = i
                    while j < len(tr) and tr[j][1] == "N":
                        j += 1
                    if j < len(tr) and tr[j][1] == "M" and tr[j][0] - tr[i][0] < 0.3:
                        back.append(f"t={tr[i][0] - rec0:.3f}")
            # the spring (omega 22, critically damped) covers at most 22/e = 8.1 of its path per second: more between two frames is a jump,
            # also off or onto an end. The recorder stamps frames up to ~40 ms late (bursts 20 ms apart after a 100 ms gap); a card partly
            # behind another is no jump, nor is the last strip of a window a workspace switch slides away (M right before N, or right after)
            gone = lambda k: 0 <= k < len(tr) and tr[k][1] == "N"
            for i, (a, b) in enumerate(zip(tr, tr[1:])):
                if b[1] == "M" and gone(i + 2) or a[1] == "M" and gone(i - 1):
                    continue
                if a[1] in "RMT" and b[1] in "RMT" and "M" in (a[1], b[1]) and not hidden(cls, i) and not hidden(cls, i + 1):
                    sz = max(1.0, float(np.abs(a[3][2:] - a[3][:2]).max()))
                    if np.abs(b[3] - a[3]).max() > 0.12 * sz + 9 * (b[0] - a[0] + 0.04) * max(a[4], b[4]) + TOL:
                        jumps.append(f"t={b[0] - rec0:.3f} p {a[2]:.2f}->{b[2]:.2f}")
            check(f"{name} {cls}: never vanishes mid-flight and pops back", not back, ", ".join(back[:3]))
            check(f"{name} {cls}: no jumps while moving", not jumps, ", ".join(jumps[:3]))
            if any(x[1] == "M" for x in tr):
                moving.append(cls)
            # 6. a window closed (s6), made fullscreen or floating (s6b) once the close flight runs: every card whose window it moved, re-tiled
            # or hid is seen flying before the change and never lands on the place its window had (it fades instead)
            for sc, change, stop in (("s6", "s6 closewin", "s6 reopen"), ("s6b", "s6b change", "s6b restore")):
                if sc + "pre" not in real[cls] or change not in steps:
                    continue
                old, new = vis(real[cls][sc + "pre"]), real[cls].get(sc)
                new = None if new is None else vis(new)
                hid = behind_fullscreen(snaps.get(sc, []), cls)
                if not (new is None or hid or np.abs(old - new).max() > TOL) or under_float(snaps.get(sc, []), cls, real, sc):
                    continue
                a = steps.get(f"{sc} closing", end)     # a card partly behind another is off its path (X) but flying all the same
                fly = [x for i, x in enumerate(tr) if a <= x[0] < steps[change] + 0.04 and (x[1] == "M" or x[1] == "X" and hidden(cls, i))]
                check(f"{name} {cls}: {sc} card seen mid-flight when its window changes", bool(fly),
                      f"p={fly[-1][2]:.2f}" if fly else "no moving frame between the close and the change")
                # from the window event the change sent (its last within 0.5 s), plus the recorder's late stamps (up to 40 ms) and one
                # qs frame to react, to a frame's sync error (~0.1 s) before the next step undoes it. The bug lands 150+ ms after the event
                t0 = max([t for t in events if steps[change] <= t < steps[change] + 0.5], default=steps[change]) + 0.1
                stale = [x for x in during(tr, t0, steps.get(stop, end) - 0.1) if x[1] != "N" and np.abs(x[3] - old).max() <= TOL
                         and (new is None or hid or np.abs(x[3] - new).max() > TOL)]
                check(f"{name} {cls}: {sc} its card does not land on the old place", not stale,
                      f"{len(stale)} frames at the old place, first t={stale[0][0] - rec0:.3f}" if stale else "")
            # 7. behind a fullscreen window: never flies out of a place nobody can see
            if cls == "mcI":
                a, b = span("s7 open", "s7 close")
                hid = [x for x in during(tr, a, b + 1.5) if x[1] in "RM"]
                check(f"{name} mcI: s7 hidden behind fullscreen F, its card fades instead of flying", not hid,
                      f"{len(hid)} frames at/near its hidden place" if hid else "")
        check(f"{name}: windows morph at all", bool(moving), ", ".join(moving))
        # 6c. a window event right before / early in / late in the close flight: every card on this output whose window it moved, re-tiled,
        # closed or hid never flies opaque the last half of its old path (real place -> its tile in the cell's screenshot) once qs had the
        # event (+0.1 s: recorder stamps and one qs frame). The flight's first half is the fade's: opacity follows p, and is not seen
        for cid in sorted(k[:-len(" change")] for k in steps if k.startswith("m-") and k.endswith(" change")):
            pre, post = snaps.get(cid + "pre", []), snaps.get(cid, [])
            shot = os.path.join(d, f"shot-{cid}-{name}.png")
            img = np.asarray(Image.open(shot).convert("RGB")).astype(np.int16) if os.path.exists(shot) else None
            t0 = max([t for t in events if steps[cid + " change"] - 0.1 <= t < steps[cid + " change"] + 0.5], default=steps[cid + " change"]) + 0.1
            t1 = steps.get(cid + " end", end) - 0.1
            for me in pre:
                cls = me["class"]
                if cls not in COLOURS or me["monitor"] != m["id"] or me["workspace"]["id"] != m["activeWorkspace"]["id"]:
                    continue
                now = next((c for c in post if c["address"] == me["address"]), None)
                hid = behind_fullscreen(post, cls)
                old = rect(me)
                if not (now is None or now["workspace"]["id"] != me["workspace"]["id"] or hid or np.abs(rect(now) - old).max() > TOL):
                    continue
                new = None if now is None or now["workspace"]["id"] != me["workspace"]["id"] or hid or now["monitor"] != m["id"] else vis(rect(now))
                T = bbox(img, rgb(COLOURS[cls])) if img is not None else None
                if T is None:
                    check(f"{name} {cls}: {cid} its tile in the screenshot", False, "not seen")
                    continue
                T = np.round(T * f, 1)
                stale = []
                # a card partly behind another shows only a strip, which fits anywhere inside its path: no place to judge. Near the old
                # place, where a landing would show, tiled cards no longer overlap
                for i, x in enumerate(track.get(cls, [])):
                    if not t0 <= x[0] < t1 or x[1] == "N" or hidden(cls, i):
                        continue
                    out, p = fit(x[3], [(old, T)], lim)[:2]
                    if out <= TOL and p <= 0.5 and (new is None or np.abs(x[3] - new).max() > TOL):
                        stale.append((x[0], p))
                check(f"{name} {cls}: {cid} its card does not fly on to the old place", not stale,
                      f"{len(stale)} frames, first t={stale[0][0] - rec0:.3f} p={stale[0][1]:.2f}" if stale else f"{len(during(track.get(cls, []), t0, t1))} frames")
        # 1. a settled desktop: every window of the shown workspace flies from its real place to its tile and back, each leg seen from its
        # start, on one path. A window never seen where a leg starts is a failure, not a skip
        for cls in sorted(c["class"] for c in snaps.get("s1", []) if c["monitor"] == m["id"] and c["workspace"]["id"] == m["activeWorkspace"]["id"]):
            for leg, (a, b), start, want in (("open", span("s1 open", "s1 close"), "R", "T"), ("close", span("s1 close", "s2 open"), "T", "R")):
                good, info = flight(cls, a, b, start, want)
                check(f"{name} {cls}: s1 {leg} morphs ({start} before, >=2 frames on one path, ends {want})", good, info)
        # 4. Return on a picked workspace, then SUPER+Up before (early) / after (late) the pick's workspace switch (55 ms, 100 in the E2E): G flies home and turns round on its
        # one path, seen in every frame, never reaching its real place
        # G is required on the output it was picked on (clients-s3), and qs's turn (steps "s4<v> turn") with a frame flying home before it
        # and one flying out again after it, on G's path
        if g is not None and g["monitor"] == m["id"]:
            for v in ("early", "late"):
                a, b = span(f"s4{v} return", f"s4{v} close")
                seg = during(track.get("mcG", []), a, b)
                gone = [x for x in seg if x[1] in "NXR"]
                n = sum(1 for x in seg if x[1] == "M")
                # the path from its real place after the pick: later cells leave G more stored places with the same tile
                off = on_one_path("mcG", seg, vis(rect(g)), seg[-1][3]) if seg and seg[-1][1] == "T" else seg
                check(f"{name} mcG: s4{v} flies home and turns round on one path (>=1 frame between, never N/X/R, ends T)",
                      "mcG" in track and seg and not gone and not off and n >= 1 and seg[-1][1] == "T",
                      f"{n} moving, {len(gone)} N/X/R, {len(off)} off the path, ends {seg[-1][1] if seg else '-'}" if "mcG" in track else "G not seen")
                tt = steps.get(f"s4{v} turn")
                ps = [x for x in seg if x[1] in "MT"]
                ps = [x for i, x in enumerate(ps) if i == 0 or x[2] != ps[i - 1][2]]     # the recorder repeats frames
                down = tt is not None and any(q[2] < o[2] and q[0] <= tt + 0.1 for o, q in zip(ps, ps[1:]))
                up = tt is not None and any(q[2] > o[2] and o[0] >= tt - 0.1 for o, q in zip(ps, ps[1:]))
                check(f"{name} mcG: s4{v} seen flying home before qs's turn and out again after it", down and up,
                      "no turn marker" if tt is None else f"down {down}, up {up}, turn at t={tt - rec0:.3f}")
        # 8b. the storm's mid-flight closes: cards really are flying when the overlay goes
        if track:
            a, b = span("s8b", "s8 end")
            fl = [cls for cls in track if any(x[1] == "M" for x in during(track[cls], a, b))]
            check(f"{name}: s8b cards seen mid-flight in the storm", bool(fl), ", ".join(fl))
        # 2. SUPER+Up mid-open turns round from where it is: the highest p of the open before the turn
        a, b = span("s2 toggle1", "s2 close")
        turns = []
        for cls in track:
            seg = [x for x in during(track[cls], steps.get("s2 open", end), b) if x[1] in "RM"]     # R (p 0) before a peak in the first M frame
            seg = [x for i, x in enumerate(seg) if i == 0 or x[2] != seg[i - 1][2]]     # the recorder repeats frames: a flat top is still a turn
            for k in range(1, len(seg) - 1):
                if seg[k][1] == "M" and seg[k][0] >= a and seg[k][2] > seg[k - 1][2] and seg[k][2] > seg[k + 1][2] + 0.01:
                    turns.append(seg[k][2])
                    break
        if track:
            check(f"{name}: s2 open turned round mid-way", any(0.05 < x < 0.95 for x in turns),
                  "turn at p=" + ", ".join(f"{x:.2f}" for x in turns) if turns else "no turn seen")
        if "mcH" in track:
            t, dist = pop.get("mcH", (None, None))
            check(f"{name} mcH: s5 late snapshot blends in (one frame before: distance {dist if dist is None else round(dist)} <= {POP})",
                  dist is not None and dist <= POP, f"at t={t - rec0:.3f}" if t else "never seen opaque")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
