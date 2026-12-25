"""Shared by the tests of mac-preview and mac-text: builds apps/ once per source state and drives the programs
in a private headless sway with a virtual keyboard and pointer (tests/e2e/vinput.c), never on the live desktop."""
import fcntl
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
E2E = ROOT / "tests/e2e"
CACHE = Path(os.environ.get("MACSHELL_CACHE_DIR") or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "macshell-check")
BUILD_TOOLS = ("cmake", "g++")
DESK_TOOLS = (*BUILD_TOOLS, "sway", "swaymsg", "grim", "gcc", "wayland-scanner", "pkg-config", "wl-copy", "wl-paste")


def missing(tools) -> list:
    return [t for t in tools if not shutil.which(t)]


def binaries() -> Path:
    """The folder with mac-preview, mac-text and vinput, built from this checkout."""
    h = hashlib.sha256()
    files = [p for d in ("apps", "shared/fonts", "shared/lang") for p in (ROOT / d).rglob("*") if p.is_file()]
    for p in sorted([*files, E2E / "vinput.c", Path(__file__)]):
        h.update(str(p.relative_to(ROOT)).encode() + b"\0" + p.read_bytes())
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / f"mac-apps-{h.hexdigest()[:16]}"
    with open(CACHE / "mac-apps.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if out.is_dir():
            os.utime(out)
            return out
        for old in sorted(CACHE.glob("mac-apps-*/"), key=lambda p: p.stat().st_mtime)[:-3]:
            shutil.rmtree(old, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix="mac-apps.", dir=CACHE) as tmp:
            b, stage = Path(tmp) / "build", Path(tmp) / "stage"
            stage.mkdir()

            def run(*cmd):
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError(f"{cmd[0]}: {(r.stdout + r.stderr)[-4000:]}")
                return r.stdout
            log = run("cmake", "-S", str(ROOT / "apps"), "-B", str(b))
            log += run("cmake", "--build", str(b), "--parallel", os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL", "4"))
            (stage / "build.log").write_text(log)
            for f in ("mac-preview", "mac-text"):
                shutil.copy2(b / f, stage / f)
            if not missing(DESK_TOOLS):
                build_vinput(Path(tmp), stage / "vinput", run)
            stage.rename(out)
    return out


def build_vinput(tmp: Path, target: Path, run):
    for name, xml in (("vp", "wlr-virtual-pointer-unstable-v1.xml"), ("vk", "virtual-keyboard-unstable-v1.xml")):
        run("wayland-scanner", "client-header", str(E2E / "protocols" / xml), str(tmp / f"{name}.h"))
        run("wayland-scanner", "private-code", str(E2E / "protocols" / xml), str(tmp / f"{name}.c"))
    libs = run("pkg-config", "--cflags", "--libs", "wayland-client", "xkbcommon").split()
    run("gcc", "-O2", f"-I{tmp}", "-o", str(target), str(E2E / "vinput.c"), str(tmp / "vp.c"), str(tmp / "vk.c"), *libs)


def until(cond, timeout: float = 5.0):
    """The first true value of cond(), or its last value after the timeout."""
    end = time.monotonic() + timeout
    while True:
        v = cond()
        if v or time.monotonic() > end:
            return v
        time.sleep(0.03)


class Desk:
    def __init__(self, dark: bool = True, size=(1100, 800), scale: float = 1, lang: str = "C.UTF-8"):
        self.bin = binaries()
        self.dir = Path(tempfile.mkdtemp(prefix="macapps."))      # 0700, also the runtime dir
        self.home = self.dir / "home"
        (self.home / ".config/macbar").mkdir(parents=True)
        self.files = self.home / "files"
        self.files.mkdir()
        self.theme(dark)
        zenity = self.home / "bin/zenity"       # the file dialog: open until pick() answers
        zenity.parent.mkdir()
        zenity.write_text('#!/bin/sh\ntouch "$HOME/dialog"\nuntil [ -e "$HOME/answer" ]; do sleep 0.05; done\n'
                          'cat "$HOME/answer"\n[ -s "$HOME/answer" ]; r=$?\nrm "$HOME/answer" "$HOME/dialog"\nexit $r\n')
        zenity.chmod(0o755)
        (self.dir / "sway.conf").write_text(
            f"output HEADLESS-1 resolution {size[0]}x{size[1]} scale {scale}\ndefault_border none\nxwayland disable\n"
            'for_window [title=".*"] floating enable\n')
        live = ("DISPLAY", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "SWAYSOCK", "DBUS_SESSION_BUS_ADDRESS")
        self.env = {k: v for k, v in os.environ.items() if k not in live} | {
            "XDG_RUNTIME_DIR": str(self.dir), "WLR_BACKENDS": "headless", "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "pixman",
            "SWAYSOCK": str(self.dir / "sway.sock"), "QT_QPA_PLATFORM": "wayland", "HOME": str(self.home), "PATH": f"{zenity.parent}:{os.environ['PATH']}", "LANG": lang, "LC_ALL": lang,
            "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"), "VINPUT_ROOT": str(self.dir)}
        self.proc = None
        self.vinput = None
        with open(self.dir / "sway.log", "w") as log:
            self.sway = subprocess.Popen(["sway", "-c", str(self.dir / "sway.conf")], env=self.env, start_new_session=True,
                                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            sock = until(lambda: (self.dir / "sway.sock").exists() and [p for p in self.dir.glob("wayland-*") if p.suffix != ".lock"], 15)
            if not sock:
                raise RuntimeError("sway did not start: " + (self.dir / "sway.log").read_text()[-800:])
            self.env["WAYLAND_DISPLAY"] = str(sock[0])
            self.vinput = subprocess.Popen([str(self.bin / "vinput"), *(str(int(v / scale)) for v in size)], env=self.env, text=True,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if "ready" not in self.vinput.stdout.readline():
                raise RuntimeError("vinput did not start")
        except BaseException:
            self.close()
            raise

    def close(self):
        for p in (self.proc, self.vinput):
            if p and p.poll() is None:
                p.kill()
            if p:
                p.wait()
        if self.vinput:
            self.vinput.stdin.close()
            self.vinput.stdout.close()
        if self.sway.poll() is None:
            os.killpg(self.sway.pid, signal.SIGTERM)
        self.sway.wait()
        shutil.rmtree(self.dir, ignore_errors=True)

    # ---- desktop ----
    def theme(self, dark: bool):
        f = self.home / ".config/macbar/settings.json"
        tmp = f.with_suffix(".new")
        tmp.write_text(json.dumps({"darkMode": dark, "accent": "#0a84ff"}))
        tmp.rename(f)

    def msg(self, *args) -> str:
        return subprocess.run(["swaymsg", *args], env=self.env, capture_output=True, text=True).stdout

    def window(self) -> dict | None:
        def walk(n):
            if n.get("pid") == self.proc.pid and n.get("type") in ("con", "floating_con"):
                yield n
            for c in (*n.get("nodes", ()), *n.get("floating_nodes", ())):
                yield from walk(c)
        return next(walk(json.loads(self.msg("-t", "get_tree") or "{}")), None)

    @property
    def title(self) -> str:
        return (self.window() or {}).get("name") or ""

    def resize(self, w: int, h: int):
        self.msg(f"[title=.*] resize set {w} {h}")
        time.sleep(0.4)

    # ---- program ----
    def start(self, app: str, *args, stdin=subprocess.DEVNULL):
        self.stop()
        with open(self.dir / "app.log", "w") as log:
            self.proc = subprocess.Popen([str(self.bin / app), *map(str, args)], env=self.env, stdin=stdin, stdout=log, stderr=subprocess.STDOUT)
        if not until(self.window, 10):
            raise RuntimeError(f"{app} shows no window: {self.output()}")
        time.sleep(0.35)       # focus and the first pictures

    def stop(self):
        if self.alive():
            self.proc.kill()
        if self.proc:
            self.proc.wait()

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ended(self) -> bool:
        return until(lambda: not self.alive(), 3) and self.proc.returncode == 0

    def output(self) -> str:
        return (self.dir / "app.log").read_text()

    def dialog(self) -> bool:
        return (self.home / "dialog").exists()

    def pick(self, path=""):
        """Answers the open file dialog; nothing means cancel."""
        if not until(self.dialog, 3):
            raise RuntimeError("no file dialog is open")
        tmp = self.home / "answer.new"
        tmp.write_text(f"{path}\n" if path else "")
        tmp.rename(self.home / "answer")
        until(lambda: not self.dialog(), 3)
        time.sleep(0.3)

    # ---- input ----
    def send(self, line: str):
        self.vinput.stdin.write(line + "\n")
        self.vinput.stdin.flush()
        r = self.vinput.stdout.readline()
        if not r.startswith("ok"):
            raise RuntimeError(f"vinput: {line!r}: {r!r}")

    def key(self, *keys):
        for k in keys:
            self.send("key " + k)
            time.sleep(0.06)

    def type(self, text: str):
        self.send("type " + text)
        time.sleep(0.06)

    def move(self, x: int, y: int):
        r = self.window()["rect"]
        self.send(f"move {r['x'] + x} {r['y'] + y}")
        time.sleep(0.06)

    def click(self, x: int, y: int, button: str = "l"):
        self.move(x, y)
        self.send("click " + button)
        time.sleep(0.06)

    def wheel(self, notches: int):
        """Positive is down."""
        for _ in range(abs(notches)):
            self.send(f"scroll {1 if notches > 0 else -1}")

    # ---- output ----
    def shot(self, file=None):
        """The window as a PIL image, in device pixels."""
        from PIL import Image
        r = self.window()["rect"]
        png = subprocess.run(["grim", "-g", f"{r['x']},{r['y']} {r['width']}x{r['height']}", "-"], env=self.env, capture_output=True, check=True).stdout
        im = Image.open(io.BytesIO(png)).convert("RGB")
        if file:
            im.save(file)
        return im
