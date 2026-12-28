"""Typing right after the Spotlight hotkey, on the private compositor of tests/e2e_interactive_hyprland.py: every letter
reaches either the search field or, before the Spotlight surface exists, the window behind it. None may vanish.

  tests/e2e/spotlight-focus.sh                                                    short check (about two minutes)
  python3 -I tests/e2e/spotlight-focus.py --only WARM,IDLE1,IDLE2 --out DIR [--src OTHER/MacShell]    full measurement
  the same with --only SURFACE                                                    surface timing, on a quiet host"""
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("e2e_interactive_hyprland", TESTS / "e2e_interactive_hyprland.py")
e2e = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = e2e
_spec.loader.exec_module(e2e)
e2e.__file__ = __file__                 # the harness starts itself again inside the private session

TEXT = "kalender"
GAP_MS = 60
IDLE_S = 50                             # MacBarScreen drops the Spotlight window 45 s after it closed
BINDS = {"exec": 'hl.dsp.exec_cmd("qs -c MacShell ipc call spotlight toggle")',
         "event": 'hl.dsp.event("macshell spotlight toggle")'}


def bind(ctx, name):
    ctx.hl(f'hl.unbind("SUPER + Space"); hl.bind("SUPER + Space", {BINDS[name]})')
    time.sleep(0.3)


def close(ctx):
    for _ in range(5):
        if ctx.layer("macspot") is None:
            return
        ctx.inp.key("Escape")
        ctx.wait(lambda: ctx.layer("macspot") is None, 0.6)


def field_text(ctx):
    """What the focused search field holds, read through its own copy shortcut."""
    env = dict(os.environ, WAYLAND_DISPLAY=ctx.sock)
    subprocess.run(["wl-copy", "--", "<empty>"], env=env, check=True, timeout=10,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctx.inp.key("ctrl+a")
    ctx.inp.key("ctrl+c")
    time.sleep(0.15)
    got = subprocess.run(["wl-paste", "-n"], env=env, capture_output=True, text=True, timeout=10).stdout
    return "" if got == "<empty>" else got


def type_after_hotkey(ctx, delay_ms):
    a = ctx.wins["A"]
    ctx.focus(e2e.WIN["A"][0])
    time.sleep(0.3)
    mark, t0 = a.mark(), e2e.now()
    ctx.inp.key("super+space")
    time.sleep(max(0.0, delay_ms / 1000 - (e2e.now() - t0)))
    start = e2e.ms_since(t0)
    ctx.inp.type(TEXT, GAP_MS)
    time.sleep(0.5)
    lines = [ln.split(" ") for _, ln in a.proc.lines[mark:]]
    leave = next((i for i, ln in enumerate(lines) if ln[1] == "kbleave"), len(lines))
    downs = [i for i, ln in enumerate(lines) if ln[1] == "key" and ln[3] == "1" and ln[2] not in ("125", "57")]
    field = field_text(ctx)
    close(ctx)
    return {"delay": delay_ms, "first_key_ms": round(start), "window": len(downs), "field": field,
            "vanished": len(TEXT) - len(downs) - len(field),
            "ok": field == TEXT[len(downs):] and all(i < leave for i in downs), "load": round(os.getloadavg()[0], 1)}


def surface_ms(ctx):
    ctx.focus(e2e.WIN["A"][0])
    time.sleep(0.3)
    t0 = e2e.now()
    ctx.inp.key("super+space")
    ok, _ = ctx.wait(lambda: ctx.layer("macspot") is not None, 3.0, 0.002)
    ms = round(e2e.ms_since(t0), 1) if ok else None
    time.sleep(0.4)
    close(ctx)
    time.sleep(0.3)
    return ms


def measure(ctx, sc, delays, runs, idle):
    ctx.move_neutral()
    for name in BINDS:
        bind(ctx, name)
        type_after_hotkey(ctx, 600)
        for delay in delays:
            rows = []
            for _ in range(runs):
                if idle:
                    time.sleep(IDLE_S)
                rows.append(type_after_hotkey(ctx, delay))
            sc.info[f"{name}_{'idle' if idle else 'warm'}_{delay}"] = rows
            sc.check(f"{name} {'after idle' if idle else 'warm'} {delay} ms: every letter is in the field or the old window",
                     all(r["ok"] for r in rows), [r for r in rows if not r["ok"]][:3])


def surface(ctx, sc):
    ctx.move_neutral()
    for name in BINDS:
        bind(ctx, name)
        surface_ms(ctx)
        sc.info[f"{name}_surface_ms"] = [surface_ms(ctx) for _ in range(20)]


def modes(ctx, sc):
    """The field of every mode takes the keys at once, whether the mode opens directly or by its hot word."""
    ctx.move_neutral()
    bind(ctx, "event")
    for idle in (True, False):          # the first round builds the window
        if idle:
            ctx.stop_shell()
            ctx.start_shell()
            time.sleep(4)
        for mode in ("clipboard", "emoji"):
            ctx.focus(e2e.WIN["A"][0])
            left = ctx.wins["A"].mark()
            ctx.ipc("spotlight", mode)
            ctx.wins["A"].wait_event(left, "kbleave", 3.0)
            ctx.inp.type(TEXT, 5)
            time.sleep(0.4)
            got = field_text(ctx)
            sc.check(f"{mode} opened directly ({'new' if idle else 'kept'} window) takes every key", got == TEXT, got)
            close(ctx)
            time.sleep(0.3)
    for word in ("apps", "clip", "emoji"):
        ctx.focus(e2e.WIN["A"][0])
        left = ctx.wins["A"].mark()
        ctx.inp.key("super+space")
        ctx.wins["A"].wait_event(left, "kbleave", 3.0)
        ctx.inp.type(f"{word} {TEXT}", 5)
        time.sleep(0.4)
        got = field_text(ctx)
        sc.check(f"hot word {word} keeps the keys typed after it", got == TEXT, got)
        close(ctx)
        time.sleep(0.3)


def short(ctx, sc):
    mark = ctx.log_mark()
    measure(ctx, sc, (75, 100), 5, False)
    modes(ctx, sc)
    lost = [ln for ln in ctx.log_since(mark) if "qt.qpa.wayland.textinput" in ln]
    sc.check("the text input follows the focus into and out of every window", not lost, lost[:3])


e2e.SCENARIOS = [
    ("SHORT", "typing after the hotkey, short", short),
    ("SURFACE", "time from the hotkey to the Spotlight surface, window kept", surface),
    ("WARM", "typing after the hotkey, window kept", lambda ctx, sc: measure(ctx, sc, (50, 75, 100), 20, False)),
    ("IDLE1", "typing 100 ms after the hotkey, window dropped", lambda ctx, sc: measure(ctx, sc, (100,), 10, True)),
    ("IDLE2", "typing 150 ms after the hotkey, window dropped", lambda ctx, sc: measure(ctx, sc, (150,), 10, True)),
]
e2e.SHARDS = [[sid] for sid, _, _ in e2e.SCENARIOS]
e2e.PARTS = {}

if __name__ == "__main__":
    sys.exit(e2e.main())
