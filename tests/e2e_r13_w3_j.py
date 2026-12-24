#!/usr/bin/env python3
"""Contrast of the popover glass in all four theme / wallpaper combinations (R13 wave 3, package J: F2 veil, F3 warning colours).

Runs one private headless stack (mutter --headless -> nested Hyprland, own bus and HOME, the harness of
e2e_interactive_hyprland.py); the live session is never touched. The sandbox copy of the shell, never the repo, gets a probe
that opens a popover, pins the sensor values and lists every visible text with its colour and place. Each popover is captured
with its texts and once more with them hidden, so the WCAG contrast of a text is measured against the pixels really behind it.

  python3 -I tests/e2e_r13_w3_j.py --out DIR [--src OTHER/MacShell] [--no-assert]
Exit: 0 every main, warning and download text has at least 4.5:1, 1 one has less, 77 prerequisites missing, 2 harness error.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("e2e_interactive_hyprland", HERE / "e2e_interactive_hyprland.py")
E = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = E
_spec.loader.exec_module(E)
E.__file__ = str(Path(__file__).resolve())      # run_stack starts "its own file" with --inner: that is this script

NEED = 4.5
COMBOS = [("light", "dark"), ("dark", "light"), ("light", "light"), ("dark", "dark")]       # theme, wallpaper
POPS = [("apple", 20), ("cal", 2540), ("kb", 1900), ("sys", 1500), ("vol", 1800), ("weather", 1500), ("transcribe", 1300),
        ("bat", 2000), ("wifi", 2100), ("bt", 2100)]

PROBE_UI = r"""
                    Item {
                        id: r13Probe
                        property var hidden: []
                        Component.onCompleted: if (barRef.r13Ui === null) barRef.r13Ui = r13Probe
                        function open(name, x) { if (ui.pop !== "") ui.pop = ""; if (name !== "") ui.openPop(name, x); }
                        function target(name) {
                            if (name === "bar") return rightRow;
                            var l = ({ apple: menuPopL, cal: calL, kb: kbPopL, sys: sysPopL, vol: volPopL, weather: wxPopL,
                                       transcribe: txPopL, bat: batPopL, wifi: wifiPopL, bt: btPopL })[name];
                            return l ? l.item : null;
                        }
                        function accentBehind(it) {      // text on an accent-filled button or day is not text on glass
                            for (var n = 0; it && it.parent && n < 4; n++, it = it.parent) {
                                var c = [it.parent].concat(Array.from(it.parent.children));
                                for (var i = 0; i < c.length; i++)
                                    if (c[i] !== it && c[i].visible && c[i].radius !== undefined && c[i].color !== undefined
                                        && c[i].width >= it.width && Qt.colorEqual(c[i].color, barRef.accent)) return true;
                            }
                            return false;
                        }
                        function walk(it, op, out) {
                            if (!it || !it.visible || it.opacity <= 0) return;
                            op *= it.opacity;
                            var text = it.paintedWidth !== undefined && it.textFormat !== undefined && it.text !== undefined;
                            var glyph = it.kind !== undefined && it.requestPaint !== undefined && it.color !== undefined;
                            var fill = it.radius === 2 && it.parent && it.parent.radius === 3.5;      // the battery's charge
                            if (((text && String(it.text).trim() !== "") || (glyph && it.kind !== "") || fill) && it.color !== undefined) {
                                var w = text ? it.paintedWidth : it.width, h = text ? it.paintedHeight : it.height, x = 0, y = 0;
                                if (text && it.horizontalAlignment === Text.AlignRight) x = it.width - w;
                                if (text && it.horizontalAlignment === Text.AlignHCenter) x = (it.width - w) / 2;
                                if (text && it.verticalAlignment === Text.AlignVCenter) y = (it.height - h) / 2;
                                var a = it.mapToItem(ui, x, y), b = it.mapToItem(ui, x + w, y + h), c = Qt.color(it.color);
                                out.push({ kind: text ? "text" : glyph ? "glyph" : "fill", text: String(text ? it.text : glyph ? it.kind : "charge"),
                                           rect: [a.x, a.y, b.x, b.y], rgba: [c.r, c.g, c.b, c.a], opacity: op, onAccent: accentBehind(it) });
                                hidden.push([it, it.opacity]);
                            }
                            for (var i = 0; i < it.children.length; i++) walk(it.children[i], op, out);
                        }
                        function dump(name) {
                            var t = target(name), out = [];
                            hidden = [];
                            if (!t) return JSON.stringify({ missing: name });
                            walk(t, 1, out);
                            var a = t.mapToItem(ui, 0, 0), b = t.mapToItem(ui, t.width, t.height);
                            return JSON.stringify({ rect: [a.x, a.y, b.x, b.y], items: out, barDark: barBpal.dark, accent: String(barRef.accent) });
                        }
                        function hold(it, on) {        // a slider knob as it looks while it is dragged
                            if (it.pressT !== undefined && it.hoverT !== undefined) { it.hoverT = on ? 1 : 0; it.pressT = on ? 1 : 0; }
                            for (var i = 0; i < it.children.length; i++) hold(it.children[i], on);
                        }
                        function hide() { hidden.forEach(function (h) { h[0].opacity = 0; }); }
                        function show() { hidden.forEach(function (h) { h[0].opacity = h[1]; }); hidden = []; }
                    }
"""
PROBE_ROOT = r"""
    property var r13Ui: null
    IpcHandler {
        target: "r13probe"
        function open(name: string, x: int): void { root.r13Ui.open(name, x); }
        function dump(name: string): string { return root.r13Ui.dump(name); }
        function hold(name: string, on: bool): void { root.r13Ui.hold(root.r13Ui.target(name), on); }
        function hideTexts(): void { root.r13Ui.hide(); }
        function showTexts(): void { root.r13Ui.show(); }      // not `show`: qs reads that as its own subcommand
        function values(): void {
            root.hasTemp = true; root.hasGpu = true;
            root.cpuUsage = 70; root.cpuTemp = 85; root.ramUsage = 90; root.gpuUsage = 40; root.diskUsage = 79;
            root.ramUsedGb = 28.4; root.ramTotalGb = 32; root.diskFreeGb = 212; root.netDownSpeed = "1.2 MB/s"; root.netUpSpeed = "84 KB/s";
            root.showCpu = root.showRam = root.showDisk = root.showTemp = true;
            root.kbLayouts = [{ code: "de", name: "German" }, { code: "us", name: "English (US)" }];
        }
    }
"""


def instrument(shell: Path) -> None:
    """Adds the probe to the sandbox copy; an anchor that is gone fails loudly."""
    for name, anchor, new in (
            ("MacBarScreen.qml", "                    id: ui\n", "                    id: ui\n" + PROBE_UI),
            ("MacBar.qml", '    IpcHandler {\n        target: "tvmode"\n', PROBE_ROOT + '    IpcHandler {\n        target: "tvmode"\n'),
            ("MacBar.qml", 'running: root.barEnabled && root.barWidgetEnabled("cpuRam") && !root.gaming', "running: false")):
        f = shell / name
        text = f.read_text()
        if text.count(anchor) != 1:
            raise RuntimeError(f"probe anchor {anchor.strip()!r} is {text.count(anchor)}x in {name}")
        f.write_text(text.replace(anchor, new))


def wallpapers(work: Path) -> dict:
    """A nearly white and a nearly black picture with faint soft colour, the two extremes behind the glass."""
    import numpy as np
    from PIL import Image
    y, x = np.mgrid[0:E.SH, 0:E.SW].astype(np.float32)
    out = {}
    for name, base, amp in (("light", (246, 247, 250), -26), ("dark", (9, 10, 14), 26)):
        img = np.empty((E.SH, E.SW, 3), dtype=np.float32)
        for c, (cx, cy) in enumerate(((500, 300), (1500, 250), (2200, 500))):
            img[..., c] = base[c] + amp * np.exp(-(((x - cx) / 420) ** 2 + ((y - cy) / 320) ** 2))
        out[name] = str(work / f"wall-{name}-r13.png")
        Image.fromarray(img.clip(0, 255).astype("uint8")).save(out[name])
    return out


def luminance(rgb):
    import numpy as np
    c = np.asarray(rgb, dtype=np.float64)
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return c @ np.array([0.2126, 0.7152, 0.0722])


def contrast(item: dict, bare) -> dict | None:
    """WCAG ratio of a text colour against each pixel behind it: the 5th percentile (worst area) and the median."""
    import numpy as np
    x0, y0, x1, y1 = (int(round(v)) for v in item["rect"])
    px = np.asarray(bare, dtype=np.float64)[max(0, y0):y1, max(0, x0):x1].reshape(-1, 3) / 255
    if not len(px):
        return None
    alpha = item["rgba"][3] * item["opacity"]
    fg = np.array(item["rgba"][:3]) * alpha + px * (1 - alpha)
    a, b = luminance(fg), luminance(px)
    ratio = (np.maximum(a, b) + 0.05) / (np.minimum(a, b) + 0.05)
    return {"p5": round(float(np.percentile(ratio, 5)), 2), "median": round(float(np.median(ratio)), 2),
            "bg": [int(v) for v in np.median(px, axis=0) * 255]}


def role(item: dict) -> str:
    """main and warn must reach 4.5:1; secondary (translucent), off (disabled) and accent-filled ones are only listed."""
    if item["onAccent"]:
        return "on-accent"
    if item["opacity"] < 0.99:
        return "off"
    if item["text"].startswith("↓"):
        return "download"
    r, g, b, a = item["rgba"]
    if a < 0.99:
        return "secondary"
    return "warn" if max(r, g, b) - min(r, g, b) > 0.12 else "main"


def inner(work: Path) -> int:
    args = json.loads((work / "inner-args.json").read_text())
    ctx = E.Ctx(work, args)
    res: dict = {"combos": {}, "errors": []}
    rc = 0
    try:
        instrument(work / "home/.config/quickshell/MacShell")
        walls = wallpapers(work)
        cfg = Path(os.environ["XDG_CONFIG_HOME"])
        (cfg / "macwidgets").mkdir()
        (cfg / "macwidgets/settings.json").write_text('{"tempUnit": "C", "widgets": []}')
        hours = [{"h": "Now", "t": 7, "k": "cloud"}] + [{"h": f"{h}PM", "t": 9 - h, "k": "sun"} for h in range(3, 8)]
        days = [{"d": d, "lo": 2, "hi": 8, "k": "sun"} for d in ("Today", "Fri", "Sat", "Sun", "Mon")]
        (cfg / "macwidgets/weather-cache.json").write_text(json.dumps(
            {"city": "Berlin", "temp": 7, "hi": 9, "lo": 3, "code": 3, "day": True, "unit": "C", "hourly": hours, "daily": days,
             "at": int(time.time() * 1000)}))
        bar = json.loads((cfg / "macbar/settings.json").read_text())
        bar.update(accent="#0a84ff", energyModeShow="active", showBatteryPercent=True, barWidgets=[
            "appleMenu", "appMenus", "volume", "keyboard", "battery", "cpuRam", "wifi", "bluetooth", "controlCenter", "clock", "weather"])
        (cfg / "macbar/settings.json").write_text(json.dumps(bar))
        ctx.start_compositor()
        mock = E.Proc([sys.executable, "-I", str(HERE / "e2e/mock_power_tray.py")], ctx.L / "mock.log")
        ctx.children.append(mock.p)
        mock.wait_line(lambda ln: "ready" in ln, 0, 10)
        ctx.inp = E.Input(ctx.bin("vinput"), ctx.sock, ctx.L / "vinput.log")
        ctx.inp.move(1280, 1000)
        ctx.spawn(["awww-daemon"], "awww.log")
        ctx.wait(lambda: subprocess.run(["awww", "query"], capture_output=True).returncode == 0, 10, 0.2)

        def probe(fn, *a):
            code, out, _ = ctx.ipc("r13probe", fn, *a)
            if code != 0:
                raise RuntimeError(f"probe {fn} {a}: {out[:300]}")
            return out

        def measure(tag, name, region):
            got = json.loads(probe("dump", name))
            if "missing" in got or not got["items"]:
                res["errors"].append(f"{tag} {name}: nothing to measure")
                return None
            x0, y0, x1, y1 = got["rect"] if name != "bar" else region
            box = (max(0, int(x0) - 24), max(0, int(y0) - 24), min(E.SW, int(x1) + 24), min(E.SH, int(y1) + 24))
            ctx.grab().crop(box).save(ctx.S / f"{tag}-{name}.png")
            probe("hideTexts")
            time.sleep(0.5)
            bare = ctx.grab()
            probe("showTexts")
            rows = []
            for it in got["items"]:
                c = contrast(it, bare)
                if c:
                    rows.append({"role": role(it), "kind": it["kind"], "text": it["text"][:40],
                                 "color": "#" + "".join(f"{round(v * 255):02x}" for v in it["rgba"][:3]), **c})
            return rows

        for theme, wall in COMBOS:
            tag = f"{theme}-on-{wall}"
            ctx.stop_shell()
            E.set_appearance(theme == "dark", walls[wall])
            subprocess.run(["awww", "img", "--transition-type", "none", walls[wall]], capture_output=True, timeout=20)
            mock.send("battery 12 2 0 3000 1")
            subprocess.run(["powerprofilesctl", "set", "performance"], capture_output=True, timeout=10)
            ctx.start_shell()
            time.sleep(5)
            subprocess.run(["hyprctl", "dismissnotify"], capture_output=True)
            probe("values")
            time.sleep(1)
            combo = res["combos"][tag] = {}
            strip = (1200, 0, E.SW, 30)
            combo["bar"] = measure(tag, "bar", strip)
            for name, x in POPS:
                probe("open", name, x)
                time.sleep(1.2)
                probe("values")
                time.sleep(0.4)
                combo[name] = measure(tag, name, None)
                if name == "vol":
                    probe("hold", name, "true")
                    time.sleep(1)
                    x0, y0, x1, y1 = json.loads(probe("dump", name))["rect"]
                    ctx.grab().crop((int(x0) - 24, int(y0) - 24, int(x1) + 24, int(y1) + 24)).save(ctx.S / f"{tag}-vol-held.png")
                    probe("hold", name, "false")
                probe("open", "", 0)
                time.sleep(0.4)
            mock.send("battery 80 1 1800 0 0")
            subprocess.run(["powerprofilesctl", "set", "power-saver"], capture_output=True, timeout=10)
            time.sleep(1.5)
            combo["bar-saver"] = measure(tag + "-saver", "bar", strip)
            ctx.ipc("hardware", "brightnessUp")
            osd, _ = ctx.wait(lambda: ctx.layer("macosd"), 3, 0.05)
            time.sleep(0.4)
            if osd:
                img = ctx.grab((osd["x"], osd["y"], osd["w"], osd["h"]))
                img.save(ctx.S / f"{tag}-osd.png")
                small = img.crop((osd["w"] // 4, osd["h"] // 4, 3 * osd["w"] // 4, 3 * osd["h"] // 4)).resize((1, 1))
                res.setdefault("osd_mean", {})[tag] = small.getpixel((0, 0))
            else:
                res["errors"].append(f"{tag}: no OSD")
        faults = [ln for ln in ctx.log_since(0) if re.search(r"TypeError|ReferenceError|Binding loop", ln)]
        res["qml_faults"] = faults[:20]
    except Exception:  # noqa: BLE001 - reported through results.json
        import traceback
        res["errors"].append(traceback.format_exc()[-3000:])
        rc = 2
    finally:
        (work / "results.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
        E.teardown(ctx)
    return rc


def report(res: dict) -> list:
    bad = []
    for tag, scenes in res.get("combos", {}).items():
        for scene, rows in scenes.items():
            worst: dict = {}
            for r in rows or []:
                need = NEED if r["kind"] == "text" else 3.0        # WCAG 1.4.11: graphics need 3:1
                # the bar has no veil and picks its own tone: its rows are listed, its warning colours are judged below
                if r["role"] in ("main", "warn", "download") and r["p5"] < need and not scene.startswith("bar"):
                    bad.append((tag, scene, r))
                if r["role"] not in worst or r["p5"] < worst[r["role"]]["p5"]:
                    worst[r["role"]] = r
            print(f"{tag:15} {scene:10} " + "  ".join(f"{k} {v['p5']}/{v['median']} ({v['text'][:14]})" for k, v in worst.items()))
        # the light palette must hold on a bright and on a dark bar: the bar does not measure what is behind it
        for r in (scenes.get("bar") or []) + (scenes.get("bar-saver") or []) if tag.startswith("light") else []:
            if r["role"] == "warn" and r["median"] < 2.95:
                bad.append((tag, "bar", r))
    return bad


def outer(a) -> int:
    missing = [t for t in E.TOOLS + ["powerprofilesctl"] if not shutil.which(t)]
    if missing:
        print("missing:", ", ".join(missing))
        return 77
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    E.reap_stale()
    pre = E.safety_snapshot()
    opts = E.build_parser().parse_args(["--timeout", "700"])
    work = Path(tempfile.mkdtemp(prefix=E.PREFIX, dir=Path.home() / ".cache"))
    rt = Path(tempfile.mkdtemp(prefix=E.PREFIX, dir="/tmp"))
    try:
        E.build_helpers(work)
        gradient = work / "gradient.png"
        E.make_wallpaper(gradient)
        with E.keep_fresh([work, rt]):
            st = E.run_stack(opts, Path(a.src).resolve(), gradient, [], work, rt, threading.Event())
        for f in (work / "shots").glob("*.png"):
            shutil.copy2(f, out / f.name)
        shutil.copytree(work / "log", out / "log", dirs_exist_ok=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(rt, ignore_errors=True)
    res = st["results"]
    res["isolation"] = E.compare_safety(pre, E.safety_snapshot(), (work.name, rt.name))
    (out / "contrast.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    bad = report(res)
    for tag, scene, r in bad:
        print(f"LOW {tag} {scene} {r['role']} {r['kind']} {r['text']!r} {r['color']} on {r['bg']}: {r['p5']}")
    for e in res.get("errors", []) + res.get("qml_faults", []):
        print("ERROR", e)
    print("isolation:", res["isolation"], "leftovers:", st["leftovers"])
    if st["rc"] != 0 or res.get("errors") or res.get("qml_faults") or not res["isolation"]["all_ok"] or len(res["combos"]) != len(COMBOS):
        return 2
    return 1 if bad and not a.no_assert else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=str(HERE.parent / "MacShell"))
    ap.add_argument("--out", default="")
    ap.add_argument("--no-assert", action="store_true", help="only measure (a baseline)")
    ap.add_argument("--inner", default="", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.inner:
        return inner(Path(a.inner))
    if not a.out:
        ap.error("--out is required")
    if not os.environ.get("GPU_JOB_SUPERVISOR"):
        wj = shutil.which("worker-job")
        if not wj:
            print("skipped: needs worker-job / gpu-job (GPU guard + own cgroup)")
            return 77
        os.execv(wj, [wj, "--kind", "test", "--gpu", "shared", "--class", "light", "--run-timeout", "900", "--label", "item913-contrast", "--",
                      sys.executable, "-I", str(Path(__file__).resolve()), *sys.argv[1:]])
    signal.signal(signal.SIGTERM, E.on_sigterm)
    return outer(a)


if __name__ == "__main__":
    sys.exit(main())
