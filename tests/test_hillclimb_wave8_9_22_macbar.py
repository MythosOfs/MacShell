"""Item 546 Hillclimb Waves 8 / 9 / 22 (MacBar.qml) — the QML side, run offscreen.

PERF-001  ToneProbe (extracted from MacBar.qml) on a flattened backdrop texture vs MacShell/assets/tone.sh (grim stub +
          ImageMagick) on 20 synthetic wallpapers x 3 areas: brightness within +-0.02, the same pickTone() decision for every
          case whose tone.sh decision is stable within that tolerance, all 60 answered in-process (0 tone.sh runs);
          on scaled outputs (dpr 1.5 / 2, RHI on a private headless sway) the whole area is still sampled
PERF-002  the live-activity Repeater on the keyed ListModel (syncLiveActs) creates 0 delegates over 30 stopwatch ticks
          (the plain array model it replaced recreates every pill per tick: shown as the before number)
PERF-103  TxStatusClient (extracted) against a fake transcribe daemon socket: status read without a process, failed()
          when no daemon answers
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from strict_timing import STRICT_TIMING

ROOT = pathlib.Path(__file__).resolve().parents[1]
BAR = ROOT / "MacShell" / "MacBar.qml"
TONE_PROBE = ROOT / "MacShell" / "ToneProbe.qml"
TONE_BACKEND = ROOT / "MacShell" / "MacBarToneBackend.qml"
MENUBAR_JS = ROOT / "MacShell" / "MenuBar.js"
TONE_SH = ROOT / "MacShell" / "assets" / "tone.sh"

# grim stand-in: crops $TONE_FIXTURE like `grim -t ppm -s S -g "X,Y WxH" out` grabs the screen (box-filtered scale).
# Reuses pre-cropped PPMs produced in the same ImageMagick pass as $TONE_FIXTURE when present (byte-identical pixels,
# zero extra magick/awk spawns per tone.sh call), falling back to live magick for any other scale/geometry.
GRIM_STUB = r"""#!/bin/bash
s=1; g=; while [ $# -gt 1 ]; do case "$1" in -s) s=$2; shift 2;; -g) g=$2; shift 2;; -t) shift 2;; *) shift;; esac; done
out=$1; xy=${g% *}; wh=${g#* }; x=${xy%,*}; y=${xy#*,}; w=${wh%x*}; h=${wh#*x}
pre="${TONE_FIXTURE%.ppm}.s${s}.${x}_${y}_${w}x${h}.ppm"
if [ -f "$pre" ]; then exec cp -- "$pre" "$out"; fi
gw=$(awk -v a="$w" -v s="$s" 'BEGIN{v=int(a*s+0.5); print v<1?1:v}'); gh=$(awk -v a="$h" -v s="$s" 'BEGIN{v=int(a*s+0.5); print v<1?1:v}')
exec magick "$TONE_FIXTURE" -crop "${w}x${h}+${x}+${y}" +repage -scale "${gw}x${gh}!" -depth 8 "ppm:$out"
"""

# 20 wallpapers spanning brightness / contrast: solids, gradients, checkerboard, hard splits, plasma, noise, stripes, radial
S = ["-size", "1920x1080"]
WALLS = [
    S + ["xc:#ffffff"], S + ["xc:#0a0a0a"], S + ["xc:#7f7f7f"], S + ["xc:#c8b48c"], S + ["xc:#1e3a6e"],
    S + ["gradient:white-black"], S + ["gradient:#203040-#f0e0c0"],
    ["-size", "1080x1920", "gradient:white-black", "-rotate", "90"],
    S + ["pattern:checkerboard", "-auto-level"],
    S + ["xc:#202020", "-fill", "#e0e0e0", "-draw", "rectangle 0,0 960,1080"],
    S + ["xc:#e8e8e8", "-fill", "#101010", "-draw", "rectangle 0,540 1920,1080"],
    ["-seed", "1"] + S + ["plasma:fractal", "-blur", "0x8"],
    ["-seed", "2"] + S + ["plasma:#102030-#405060", "-blur", "0x4"],
    ["-seed", "3"] + S + ["plasma:#d0d0c0-#fffff0"],
    ["-seed", "4"] + S + ["xc:gray50", "+noise", "Random", "-colorspace", "Gray"],
    S + ["xc:#f4f4f4", "-fill", "#202020", "-draw", "rectangle 400,0 440,1080 rectangle 900,0 960,1080 rectangle 1300,0 1310,1080"],
    S + ["radial-gradient:white-black"], S + ["radial-gradient:#000000-#ffffff"],
    ["-size", "64x36", "pattern:gray50", "-scale", "1920x1080!", "-fill", "#3060c0", "-colorize", "40"],
    ["-seed", "5", "-size", "192x108", "xc:gray60", "+noise", "Gaussian", "-scale", "1920x1080!"],
]
# a popover with its own rect left out, a thin strip, an area without an inner rect
AREAS = [((600, 140, 720, 620), (760, 300, 400, 300)), ((640, 400, 640, 60), None), ((1400, 40, 400, 500), None)]


def _find_qml() -> str | None:
    for c in (shutil.which("qml6"), "/usr/lib/qt6/bin/qml", shutil.which("qml")):
        if c and os.access(c, os.X_OK):
            return c
    return None


def _headless_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_FORCE_STDERR_LOGGING"] = "1"
    if extra:
        env.update(extra)
    return env


def _block(src: str, marker: str) -> str:
    """The {...} block that follows marker."""
    a = src.index(marker)
    i = src.index("{", a)
    depth = 0
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise AssertionError(f"unbalanced: {marker}")


def _function(src: str, name: str) -> str:
    a = src.index(f"function {name}(")
    return src[a:src.index(")", a) + 1] + " " + _block(src[a:], f"function {name}(")


GOLDEN_WALLS_A = [0, 1, 2, 3, 4, 5, 6, 7, 11, 12]
GOLDEN_WALLS_B = [8, 9, 10, 13, 14, 15, 16, 17, 18, 19]
TOL_V, TOL_SD = 0.02, 0.005
JITTER = [(dv, ds) for dv in (-TOL_V, 0, TOL_V) for ds in (-TOL_SD, 0, TOL_SD)]


def _tone_golden_key(magick: str) -> str:
    ver = subprocess.run([magick, "--version"], capture_output=True, text=True, timeout=30 if STRICT_TIMING else 90).stdout
    h = hashlib.sha256()
    for chunk in (
        json.dumps(WALLS, sort_keys=True, separators=(",", ":")).encode(),
        json.dumps(AREAS, sort_keys=True, separators=(",", ":")).encode(),
        GRIM_STUB.encode(),
        TONE_SH.read_bytes(),
        ver.encode(),
    ):
        h.update(chunk)
        h.update(b"\0")
    return h.hexdigest()


def _tone_golden_valid(d: pathlib.Path) -> bool:
    try:
        data = json.loads((d / "refs.json").read_text(encoding="utf-8"))
        if len(data.get("refs") or []) != len(WALLS) * len(AREAS):
            return False
    except (OSError, ValueError, AttributeError):
        return False
    for i in range(len(WALLS)):
        base = d / f"w{i + 1:02d}"
        if not pathlib.Path(f"{base}.ppm").is_file():
            return False
        for (x, y, w, h), _inner in AREAS:
            if not pathlib.Path(f"{base}.s0.1.{x}_{y}_{w}x{h}.ppm").is_file():
                return False
    return True


def _build_tone_golden(dest: pathlib.Path, magick: str) -> None:
    (dest / "bin").mkdir(parents=True, exist_ok=True)
    grim = dest / "bin" / "grim"
    grim.write_text(GRIM_STUB, encoding="utf-8")
    grim.chmod(0o755)
    walls = [dest / f"w{i + 1:02d}.ppm" for i in range(len(WALLS))]

    def gen(i: int) -> None:
        cmd = [magick, *WALLS[i], "-depth", "8"]
        base = str(walls[i])[:-4]
        for (x, y, w, h), _inner in AREAS:
            gw = max(1, int(w * 0.1 + 0.5))
            gh = max(1, int(h * 0.1 + 0.5))
            pre = f"{base}.s0.1.{x}_{y}_{w}x{h}.ppm"
            cmd.extend([
                "(", "+clone", "-crop", f"{w}x{h}+{x}+{y}", "+repage",
                "-scale", f"{gw}x{gh}!", "-depth", "8", "-write", f"ppm:{pre}", "+delete", ")",
            ])
        cmd.append(f"ppm:{walls[i]}")
        subprocess.run(cmd, check=True, timeout=120 if STRICT_TIMING else 360, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as ex:
        list(ex.map(gen, range(len(walls))))

    def tone(case: tuple[int, int]) -> list[float]:
        wi, ai = case
        (x, y, w, h), inner = AREAS[ai]
        args = ["0.1", x, y, w, h] + (list(inner) if inner else [])
        env = dict(os.environ, TONE_FIXTURE=str(walls[wi]), PATH=f"{dest / 'bin'}:{os.environ.get('PATH', '/usr/bin')}",
                   XDG_RUNTIME_DIR=str(dest))
        out = subprocess.run(["sh", str(TONE_SH), *map(str, args)], env=env, capture_output=True, text=True,
                             timeout=60 if STRICT_TIMING else 180).stdout.split()
        return [float(out[0]), float(out[1])]

    cases = [(wi, ai) for wi in range(len(WALLS)) for ai in range(len(AREAS))]
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as ex:
        refs = list(ex.map(tone, cases))
    (dest / "refs.json").write_text(json.dumps({"refs": refs}), encoding="utf-8")


def _load_tone_golden(d: pathlib.Path) -> tuple[list[pathlib.Path], dict[tuple[int, int], tuple[float, float]]]:
    walls = [d / f"w{i + 1:02d}.ppm" for i in range(len(WALLS))]
    refs_list = json.loads((d / "refs.json").read_text(encoding="utf-8"))["refs"]
    cases = [(wi, ai) for wi in range(len(WALLS)) for ai in range(len(AREAS))]
    refs = {c: (float(r[0]), float(r[1])) for c, r in zip(cases, refs_list)}
    return walls, refs


def _ensure_tone_golden(td: pathlib.Path, magick: str) -> tuple[list[pathlib.Path], dict[tuple[int, int], tuple[float, float]]]:
    if os.environ.get("MACSHELL_CHECK_NOCACHE") == "1":
        dest = td / "tone-golden-nocache"
        _build_tone_golden(dest, magick)
        return _load_tone_golden(dest)
    cache_root = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or (pathlib.Path.home() / ".cache")) / "macshell-check" / "tone-golden-v1"
    final = cache_root / _tone_golden_key(magick)
    if _tone_golden_valid(final):
        return _load_tone_golden(final)
    cache_root.mkdir(parents=True, exist_ok=True)
    tmp = cache_root / f".tmp-{os.getpid()}"
    try:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        _build_tone_golden(tmp, magick)
        try:
            os.replace(tmp, final)
        except OSError:
            if not _tone_golden_valid(final):
                raise
            shutil.rmtree(tmp, ignore_errors=True)
        if not _tone_golden_valid(final):
            raise RuntimeError(f"tone golden cache incomplete: {final}")
        return _load_tone_golden(final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


class ToneProbeGoldenTest(unittest.TestCase):
    """PERF-001: the in-process measurement matches tone.sh (wallpapers 1-8, 12-13)."""

    def test_probe_matches_tone_sh_on_10_wallpapers(self):
        _run_tone_probe_golden(self, GOLDEN_WALLS_A)


class ToneProbeGoldenSecondHalfTest(unittest.TestCase):
    """PERF-001: the in-process measurement matches tone.sh (wallpapers 9-11, 14-20)."""

    def test_probe_matches_tone_sh_on_other_10_wallpapers(self):
        _run_tone_probe_golden(self, GOLDEN_WALLS_B)


def _run_tone_probe_golden(self, wall_indices):
    """PERF-001: the in-process measurement matches tone.sh for the given wallpapers."""
    qml, magick = _find_qml(), shutil.which("magick")
    if not qml or not magick:
        self.skipTest("qml runtime or ImageMagick missing")
    tone = TONE_BACKEND.read_text(encoding="utf-8").replace("barCtx.", "")
    td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w8tone-"))
    self.addCleanup(shutil.rmtree, td, True)

    walls_all, refs_all = _ensure_tone_golden(td, magick)
    walls = [walls_all[i] for i in wall_indices]
    self.assertEqual(len(walls), len(wall_indices))
    cases = [(wi, ai) for wi in range(len(walls)) for ai in range(len(AREAS))]
    ref = {c: refs_all[(wall_indices[c[0]], c[1])] for c in cases}
    sh_pairs = [list(ref[c]) for c in cases]

    # the driver: MacBar's ToneProbe on a flattened texture laid out like Backdrop.qml's (an opacity-0 root holding
    # a half-size ShaderEffectSource of the wallpaper), MacBar's pickTone for probe/tone.sh/jitter decisions
    (td / "ToneProbe.qml").write_text(TONE_PROBE.read_text(encoding="utf-8"), encoding="utf-8")
    areas = json.dumps([{"r": list(r), "i": list(i) if i else None} for r, i in AREAS])
    (td / "main.qml").write_text(f"""import QtQuick
Window {{
id: w
width: 1920; height: 1080; visible: true
property bool darkMode: false
property var walls: {json.dumps([str(p) for p in walls])}
property var areas: {areas}
property var shPairs: {json.dumps(sh_pairs)}
property var jitter: {json.dumps(JITTER)}
property var probePairs: []
property int wi: 0
property int ai: 0
{_function(tone, "pickTone")}
Item {{
    opacity: 0; width: 1920; height: 1080
    Rectangle {{ anchors.fill: parent; color: "black" }}
    ShaderEffectSource {{ id: flat; anchors.fill: parent; sourceItem: bd; live: true; hideSource: false; textureSize: Qt.size(960, 540) }}
}}
Item {{ id: bd; opacity: 0; width: 1920; height: 1080
    Image {{ id: img; anchors.fill: parent; sourceSize.width: 960; asynchronous: false; onStatusChanged: if (status === Image.Ready) kick.restart() }}
}}
ToneProbe {{ id: probe; tex: flat; screen: ({{ x: 0, y: 0, width: 1920, height: 1080 }}) }}
Timer {{ id: kick; interval: 1; onTriggered: w.next() }}
function rect(a) {{ return a ? Qt.rect(a[0], a[1], a[2], a[3]) : null; }}
function decidePairs(pairs) {{
    var out = [], d;
    for (var i = 0; i < pairs.length; i++) {{
        var v = pairs[i][0], sd = pairs[i][1];
        d = [];
        darkMode = false; d.push(pickTone(0, v, sd, true));
        darkMode = true; d.push(pickTone(0, v, sd, true));
        d.push(pickTone(1, v, sd, false)); d.push(pickTone(-1, v, sd, false));
        out.push(d);
    }}
    return out;
}}
function finishAll() {{
    var jit = [];
    for (var i = 0; i < probePairs.length; i++) {{
        for (var j = 0; j < jitter.length; j++) {{
            jit.push([shPairs[i][0] + jitter[j][0], Math.max(0, shPairs[i][1] + jitter[j][1])]);
        }}
    }}
    var all = decidePairs(probePairs).concat(decidePairs(shPairs), decidePairs(jit));
    console.log("DEC " + JSON.stringify(all));
    console.log("DONE " + probe.runs);
    Qt.quit();
}}
function next() {{
    if (ai >= areas.length) {{
        ai = 0; wi++;
        if (wi >= walls.length) {{ finishAll(); return; }}
        img.source = "file://" + walls[wi]; return;
    }}
    var t0 = Date.now();
    if (!probe.measure(rect(areas[ai].r), rect(areas[ai].i), function (res) {{
        console.log("RES " + JSON.stringify({{ w: wi, a: ai, v: res ? res.v : null, sd: res ? res.sd : null, ms: Date.now() - t0 }}));
        probePairs.push(res ? [res.v, res.sd] : null);
        ai++; kick.restart();
    }})) {{ console.log("NOTREADY"); Qt.quit(); }}
}}
Component.onCompleted: img.source = "file://" + walls[0]
Timer {{ interval: 90000; running: true; onTriggered: {{ console.log("TIMEOUT"); Qt.quit(); }} }}
}}
""", encoding="utf-8")
    qml_r = subprocess.run([qml, str(td / "main.qml")], cwd=td, env=_headless_env(), capture_output=True, text=True, timeout=180 if STRICT_TIMING else 540)
    log = qml_r.stdout + qml_r.stderr
    self.assertIn(f"DONE {len(cases)}", log, log[-3000:])
    got = {}
    for m in re.finditer(r"RES (\{.*\})", log):
        o = json.loads(m.group(1))
        self.assertIsNotNone(o["v"], f"probe failed on w{o['w'] + 1:02d} a{o['a']}")
        got[(o["w"], o["a"])] = (o["v"], o["sd"])
    self.assertEqual(set(got), set(cases))

    dec_m = re.search(r"DEC (\[.*\])", log)
    self.assertIsNotNone(dec_m, log[-3000:])
    all_dec = json.loads(dec_m.group(1))
    n_cases = len(cases)
    probe_dec = all_dec[:n_cases]
    sh_dec = all_dec[n_cases:2 * n_cases]
    sh_jit = all_dec[2 * n_cases:]
    worst_v = worst_sd = 0.0
    checked, knife = 0, []
    for n, c in enumerate(cases):
        (sv, ssd), (pv, psd) = ref[c], got[c]
        worst_v, worst_sd = max(worst_v, abs(sv - pv)), max(worst_sd, abs(ssd - psd))
        self.assertLessEqual(abs(sv - pv), TOL_V, f"w{wall_indices[c[0]] + 1:02d} a{c[1]}: tone.sh {sv:.4f} vs probe {pv:.4f}")
        jit = sh_jit[n * len(JITTER):(n + 1) * len(JITTER)]
        for k in range(4):
            if all(d[k] == sh_dec[n][k] for d in jit):
                checked += 1
                self.assertEqual(probe_dec[n][k], sh_dec[n][k], f"w{wall_indices[c[0]] + 1:02d} a{c[1]} variant {k}: decision differs "
                                                                f"(tone.sh {sv:.4f}/{ssd:.4f}, probe {pv:.4f}/{psd:.4f})")
            else:
                knife.append(f"w{wall_indices[c[0]] + 1:02d}a{c[1]}v{k}")
    self.assertGreaterEqual(checked, 90, f"too few stable decisions to judge: knife-edge {knife}")
    print(f"\n  ToneProbe vs tone.sh: {len(cases)} cases, max |dv| {worst_v:.4f}, max |dsd| {worst_sd:.4f}, "
          f"{checked}/{len(cases) * 4} decisions compared and equal (on the tie band within the tolerance: {len(knife)})")




class ToneProbeHiDpiTest(unittest.TestCase):
    """PERF-001 review: on a scaled output (dpr > 1) the grab is width*dpr pixels and must be drawn back at the canvas
    size; drawn at its own size only the top-left 1/dpr of the area was sampled (dpr 2: 0.997 instead of 0.25).
    The offscreen QPA's software renderer grabs every ShaderEffectSource black at dpr > 1, so this runs the real RHI
    path: a private headless sway (pixman) with Qt on llvmpipe GL, nothing of the live session, no GPU."""

    def test_full_area_sampled_at_every_scale(self):
        qml, sway = _find_qml(), shutil.which("sway")
        if not qml or not sway:
            self.skipTest("qml runtime or sway missing")
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w8dpr-"))
        self.addCleanup(shutil.rmtree, td, True)
        td.chmod(0o700)
        (td / "ToneProbe.qml").write_text(TONE_PROBE.read_text(encoding="utf-8"),
                                          encoding="utf-8")
        # 400x400 black with a white top-left quarter; the whole square (v 0.25) and an off-centre square over its
        # corner (1/9 white), whose top-left part alone would be 4/9 white at dpr 2
        (td / "main.qml").write_text("""import QtQuick
Window {
    id: w; width: 400; height: 400; visible: true
    Item { opacity: 0; width: 400; height: 400
        ShaderEffectSource { id: flat; anchors.fill: parent; sourceItem: bd; live: true; hideSource: false; textureSize: Qt.size(200, 200) }
    }
    Item { id: bd; opacity: 0; width: 400; height: 400
        Rectangle { anchors.fill: parent; color: "black" }
        Rectangle { width: 200; height: 200; color: "white" }
    }
    ToneProbe { id: probe; tex: flat; screen: ({ x: 0, y: 0, width: 400, height: 400 }) }
    property var areas: [Qt.rect(0, 0, 400, 400), Qt.rect(100, 100, 300, 300)]
    property int ai: 0
    function next() {
        if (ai >= areas.length) { console.log("DONE " + w.devicePixelRatio); Qt.quit(); return; }
        if (!probe.measure(areas[ai], null, function (r) {
            console.log("RES " + JSON.stringify({ a: ai, v: r ? r.v : null, sd: r ? r.sd : null })); ai++; kick.restart();
        })) { console.log("NOTREADY"); Qt.quit(); }
    }
    Timer { id: kick; interval: 300; running: true; onTriggered: w.next() }
    Timer { interval: 20000; running: true; onTriggered: { console.log("TIMEOUT"); Qt.quit(); } }
}
""", encoding="utf-8")
        (td / "sway.cfg").write_text("xwayland disable\noutput * mode 1280x720\n")
        senv = {"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": str(td), "XDG_RUNTIME_DIR": str(td),
                "WLR_BACKENDS": "headless", "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "pixman"}
        with open(td / "sway.log", "w") as log:
            sp = subprocess.Popen([sway, "-c", str(td / "sway.cfg")], stdout=log, stderr=subprocess.STDOUT, env=senv)

        def stop() -> None:
            sp.kill()
            sp.wait()
        self.addCleanup(stop)
        sock = None
        deadline = time.monotonic() + (15 if STRICT_TIMING else 45)
        while time.monotonic() < deadline and sp.poll() is None and not sock:
            sock = next((p.name for p in td.glob("wayland-*") if p.is_socket()), None)
            time.sleep(0.05)
        self.assertTrue(sock, (td / "sway.log").read_text(errors="replace")[-2000:])
        want = [(0.25, 0.433), (1 / 9, 0.314)]
        scales = ("1", "1.5", "2")
        procs = []
        logs: dict[str, str] = {}
        try:
            # All three scale clients run in parallel against the one headless sway instance.
            for scale in scales:
                env = _headless_env({"QT_QPA_PLATFORM": "wayland", "WAYLAND_DISPLAY": sock, "XDG_RUNTIME_DIR": str(td),
                                     "LIBGL_ALWAYS_SOFTWARE": "1", "QT_SCALE_FACTOR": scale})
                procs.append((scale, subprocess.Popen(
                    [qml, str(td / "main.qml")], cwd=td, env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )))
            for scale, proc in procs:
                out, err = proc.communicate(timeout=60 if STRICT_TIMING else 180)
                logs[scale] = out + err
        finally:
            for _scale, proc in procs:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        for scale in scales:
            log = logs[scale]
            self.assertIn(f"DONE {scale}", log, log[-3000:])
            res = [json.loads(m.group(1)) for m in re.finditer(r"RES (\{.*\})", log)]
            self.assertEqual(len(res), 2, log[-3000:])
            for o, (v, sd) in zip(res, want):
                self.assertIsNotNone(o["v"], f"dpr {scale} area {o['a']}: probe failed")
                self.assertAlmostEqual(o["v"], v, delta=0.02, msg=f"dpr {scale} area {o['a']}: brightness {o['v']:.3f}")
                self.assertAlmostEqual(o["sd"], sd, delta=0.02, msg=f"dpr {scale} area {o['a']}: spread {o['sd']:.3f}")


class LiveActivityDelegateTest(unittest.TestCase):
    """PERF-002: a running stopwatch updates its pill in place."""

    def test_keyed_model_creates_no_delegates_per_tick(self):
        qml = _find_qml()
        if not qml:
            self.skipTest("qml runtime missing")
        bar = BAR.read_text(encoding="utf-8")
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w8acts-"))
        self.addCleanup(shutil.rmtree, td, True)
        shutil.copy2(MENUBAR_JS, td / "MenuBar.js")
        (td / "main.qml").write_text(f"""import QtQuick
import "MenuBar.js" as MenuBar
Item {{
    id: root
    {_function(bar, "syncLiveActs")}
    property int t: 0
    readonly property var activities: MenuBar.buildLiveActivities({{ stopwatchRunning: true, clockWinVisible: false,
        stopwatchMs: t * 1000, recording: true, recSecs: t }})
    property int made: 0
    property int gone: 0
    property int madeArr: 0
    ListModel {{ id: liveActModel }}
    onActivitiesChanged: root.syncLiveActs(liveActModel, activities)
    Component.onCompleted: {{
        root.syncLiveActs(liveActModel, activities);
        var a0 = made, b0 = madeArr;
        for (var i = 1; i <= 30; i++) t = i;
        var txt = rep.itemAt(0) ? rep.itemAt(0).txt : "";
        console.log("ACTS " + JSON.stringify({{ first: a0, made: made - a0, gone: gone, arrFirst: b0, arrMade: madeArr - b0,
            count: rep.count, text0: txt, want0: String(activities[0].text) }}));
        Qt.quit();
    }}
    Row {{
        Repeater {{
            id: rep
            model: liveActModel
            delegate: Text {{
                required property string actText
                property string txt: actText
                text: actText
                Component.onCompleted: root.made++
                Component.onDestruction: root.gone++
            }}
        }}
        // the model this replaced: the activities array itself
        Repeater {{
            model: root.activities
            delegate: Text {{ text: modelData.text; Component.onCompleted: root.madeArr++ }}
        }}
    }}
}}
""", encoding="utf-8")
        r = subprocess.run([qml, str(td / "main.qml")], cwd=td, env=_headless_env(), capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180)
        m = re.search(r"ACTS (\{.*\})", r.stdout + r.stderr)
        self.assertIsNotNone(m, (r.stdout + r.stderr)[-2000:])
        o = json.loads(m.group(1))
        self.assertEqual(o["first"], 2, o)
        self.assertEqual((o["made"], o["gone"]), (0, 0), f"30 ticks must create / destroy 0 delegates: {o}")
        self.assertEqual(o["text0"], o["want0"], o)
        self.assertEqual(o["arrMade"], 60, f"before: the array model recreated both pills per tick: {o}")
        print(f"\n  live activities, 30 ticks: delegates created {o['made']} (array model: {o['arrMade']})")


class TxStatusSocketTest(unittest.TestCase):
    """PERF-103: the transcribe status comes from the daemon socket, one JSON line per poll, no process."""

    def _run_cases(self, cases: list[tuple[str, int]]) -> list[dict]:
        qs = shutil.which("qs") or shutil.which("quickshell")
        if not qs:
            self.skipTest("quickshell missing")
        backend = (BAR.parent / "MacBarTranscribeBackend.qml").read_text(encoding="utf-8")
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w8tx-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, td, True)
        run = td / "r"
        run.mkdir(mode=0o700)
        (td / "TxStatusClient.qml").write_text(
            "import QtQuick\nimport Quickshell\nimport Quickshell.Io\nSocket " + _block(backend, "component TxStatusClient: Socket"),
            encoding="utf-8")
        case_json = json.dumps([{"path": p, "polls": n} for p, n in cases])
        (td / "shell.qml").write_text(f"""import QtQuick
import Quickshell
Scope {{
    id: s
    property var cases: {case_json}
    property int ci: 0
    property int left: 0
    property var got: []
    property int fails: 0
    property int refused: 0
    property var results: []
    property string curPath: ""
    TxStatusClient {{
        id: c
        path: s.curPath
        onStatus: o => {{ s.got.push(o); Qt.callLater(s.next); }}
        onFailed: {{ s.fails++; Qt.callLater(s.next); }}
    }}
    function next() {{
        if (left-- <= 0) {{
            results.push({{ got: got, fails: fails, refused: refused }});
            ci++;
            startCase();
            return;
        }}
        if (!c.poll()) refused++, Qt.callLater(s.next);
    }}
    function startCase() {{
        if (ci >= cases.length) {{ console.log("TX " + JSON.stringify(results)); Qt.quit(); return; }}
        curPath = cases[ci].path;
        left = cases[ci].polls;
        got = []; fails = 0; refused = 0;
        Qt.callLater(s.next);
    }}
    Component.onCompleted: startCase()
    Timer {{ interval: 15000; running: true; onTriggered: {{ console.log("TIMEOUT"); Qt.quit(); }} }}
}}
""", encoding="utf-8")
        env = _headless_env({"XDG_RUNTIME_DIR": str(run), "HOME": str(td), "XDG_CACHE_HOME": str(td / "c"),
                             "XDG_STATE_HOME": str(td / "s"), "XDG_CONFIG_HOME": str(td / "cfg")})
        r = subprocess.run([qs, "-p", str(td / "shell.qml")], cwd=td, env=env, capture_output=True, text=True, timeout=60 if STRICT_TIMING else 180)
        m = re.search(r"TX (\[.*\])", r.stdout + r.stderr)
        self.assertIsNotNone(m, (r.stdout + r.stderr)[-2000:])
        return json.loads(m.group(1))

    def _run(self, sock_path: str, polls: int) -> dict:
        return self._run_cases([(sock_path, polls)])[0]

    def test_status_from_daemon_socket(self):
        td = pathlib.Path(tempfile.mkdtemp(prefix="msh-w8d-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, td, True)
        path = str(td / "live-transcribe.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(8)
        srv.settimeout(20 if STRICT_TIMING else 60)
        requests: list[str] = []

        def serve() -> None:
            try:
                for n in range(5):
                    conn, _ = srv.accept()
                    with conn:
                        buf = b""
                        while not buf.endswith(b"\n"):
                            part = conn.recv(4096)
                            if not part:
                                break
                            buf += part
                        requests.append(buf.decode())
                        conn.sendall((json.dumps({"ok": True, "state": "recording", "seconds": n + 1}) + "\n").encode())
            except OSError:
                pass

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        self.addCleanup(srv.close)
        o = self._run(path, 5)
        th.join(5 if STRICT_TIMING else 15)
        self.assertEqual(requests, ['{"cmd":"status"}\n'] * 5)
        self.assertEqual([g["seconds"] for g in o["got"]], [1, 2, 3, 4, 5])
        self.assertTrue(all(g["running"] is True and g["state"] == "recording" for g in o["got"]), o)
        self.assertEqual(o["fails"], 0, o)

    def test_no_daemon_fails_over(self):
        results = self._run_cases([("/tmp/msh-w8-no-such-dir/live-transcribe.sock", 2), ("", 1)])
        self.assertEqual(len(results), 2, results)
        o, empty = results
        self.assertEqual((o["got"], o["fails"]), ([], 2), o)
        self.assertEqual((empty["fails"], empty["refused"]), (0, 1), "no socket path: poll() refuses, the caller runs the helper")


if __name__ == "__main__":
    unittest.main()
