#!/usr/bin/env python3
"""VPN exceptions for single Steam games (System Settings → Network). Steam itself always stays in the VPN.

  steam-vpn.py list              JSON: installed games, which are exceptions, which are running
  steam-vpn.py set APPID on|off  saves the choice and turns the watcher service on or off, then prints the same JSON
  steam-vpn.py watch             the watcher (macshell-steam-vpn.service, only enabled while there are exceptions)

No Steam file is ever written. Steam starts every game as `… reaper SteamLaunch AppId=N -- …`; when that process appears
for a chosen game, the watcher asks the systemd user manager to move its process tree into a scope in vpnbypass.slice,
the cgroup that `vpn-bypass` uses and whose traffic the firewall routes past the VPN. Children (pressure-vessel, Proton,
the game) inherit the cgroup. This works while Steam is running and leaves the launch options alone. If the watcher is
not running, the game simply stays in the VPN.
"""
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(os.environ.get("HOME") or os.path.expanduser("~"))
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
STORE = CONFIG / "macshell" / "steam-vpn.json"      # {"games": {"730": "Counter-Strike 2"}}
SERVICE = "macshell-steam-vpn.service"
UNIT = CONFIG / "systemd" / "user" / SERVICE
SLICE = "vpnbypass.slice"
SLICE_SERVICE = "vpnbypass-slice.service"           # keeps the slice's cgroup alive and its firewall rule loaded
TICK = 0.25                                         # how often the watcher looks for new processes while Steam runs
IDLE_TICK = 2.0                                     # … and while it does not
FOLLOW_TICKS = 20                                   # keep collecting stragglers of a new game for this many ticks

LAUNCH = re.compile(r"/reaper'? SteamLaunch AppId=(\d+) ")
STEAM_CLIENT = {"steam", "steamwebhelper"}
TOOL_IDS = {"228980"}                               # Steamworks Common Redistributables
TOOL_NAME = re.compile(r"^(Proton (\d|Experimental|Hotfix|Next|EasyAntiCheat|BattlEye|Voice)|Steam Linux Runtime|Steamworks Common)")


# ── Steam library (read only) ──
_TOKEN = re.compile(r'//[^\n]*|"((?:[^"\\]|\\.)*)"|([{}])|([^\s"{}]+)', re.S)
_ESCAPES = {"n": "\n", "t": "\t"}


def parse_vdf(text):
    """Valve's KeyValues text as nested dicts with lower-case keys. ValueError when it is cut off or malformed."""
    root = {}
    stack, key = [root], None
    for m in _TOKEN.finditer(text):
        quoted, brace, bare = m.groups()
        if brace == "{":
            if key is None:
                raise ValueError("block without a name")
            child = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if key is not None or len(stack) == 1:
                raise ValueError("unexpected }")
            stack.pop()
        elif quoted is not None or bare is not None:
            tok = bare if quoted is None else re.sub(r"\\(.)", lambda e: _ESCAPES.get(e[1], e[1]), quoted, flags=re.S)
            if key is None:
                key = tok.lower()
            else:
                stack[-1][key] = tok
                key = None
    if len(stack) != 1 or key is not None:
        raise ValueError("unexpected end")
    return root


def read_vdf(path, top):
    try:
        block = parse_vdf(path.read_text("utf-8", "replace")).get(top)
    except (OSError, ValueError):
        return {}
    return block if isinstance(block, dict) else {}


def steam_root():
    for p in (HOME / ".local/share/Steam", HOME / ".steam/steam", HOME / ".steam/root"):
        if (p / "steamapps").is_dir():
            return p
    return None


def libraries(root):
    paths = [root]
    for lib in read_vdf(root / "steamapps/libraryfolders.vdf", "libraryfolders").values():
        p = lib.get("path") if isinstance(lib, dict) else lib       # old format: "1" "/path"
        if isinstance(p, str) and p.startswith("/"):
            paths.append(Path(p))
    return list({os.path.realpath(p): p for p in reversed(paths)}.values())[::-1]


def game_icon(root, appid):
    # librarycache/<appid>/<sha1>.jpg is the small square icon; the other files there have readable names
    try:
        for f in sorted(os.listdir(root / "appcache/librarycache" / appid)):
            if re.fullmatch(r"[0-9a-f]{40}\.(jpg|png)", f):
                return str(root / "appcache/librarycache" / appid / f)
    except OSError:
        pass
    return ""


def installed_games(root):
    games = {}
    for lib in libraries(root):
        try:
            manifests = sorted((lib / "steamapps").glob("appmanifest_*.acf"))
        except OSError:
            continue
        for path in manifests:
            app = read_vdf(path, "appstate")
            appid, name, folder = (str(app.get(k) or "") for k in ("appid", "name", "installdir"))
            if not appid.isdecimal() or appid in games or appid in TOOL_IDS or TOOL_NAME.match(name):
                continue
            where = lib / "steamapps/common" / folder
            if folder and (where / "toolmanifest.vdf").exists():    # Proton, runtimes and other compatibility tools
                continue
            games[appid] = {"appid": appid, "name": name or "App " + appid, "path": str(where), "installed": True,
                            "icon": game_icon(root, appid)}
    return games


# ── saved choice ──
def read_state_text(path, limit=1024 * 1024):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if (st.st_mode & 0o170000) != 0o100000 or st.st_size > limit:
            raise OSError("not a regular state file")
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise OSError("state file too large")
            chunks.append(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks).decode("utf-8")


def load():
    """{appid: name}. A missing or damaged file means no exceptions: every game stays in the VPN."""
    try:
        games = json.loads(read_state_text(STORE))["games"]
        return {k: str(v) for k, v in games.items() if k.isdecimal()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def save(games):
    write_atomic(STORE, json.dumps({"games": games}, ensure_ascii=False, indent=2) + "\n")


# ── watcher service ──
def systemctl(*args):
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


def unit_text():
    def quote(s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'
    script = os.path.abspath(__file__)
    return f"""# written by MacShell (System Settings → Network → VPN exceptions for Steam games)
[Unit]
Description=MacShell: route chosen Steam games past the VPN
Wants={SLICE_SERVICE}
After={SLICE_SERVICE}
ConditionPathExists={script.replace("%", "%%")}

[Service]
ExecStart={quote(sys.executable)} -I -S -B {quote(script)} watch
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
"""


def sync_service(wanted):
    """Runs the watcher exactly while there are exceptions. Returns an error text or ""."""
    if not wanted:
        if UNIT.exists():
            r = systemctl("disable", "--now", SERVICE)
            if r.returncode:
                return r.stderr.strip() or "systemctl disable failed"
            UNIT.unlink()
            systemctl("daemon-reload")
        return ""
    text = unit_text()
    try:
        current = read_state_text(UNIT, limit=256 * 1024)
    except OSError:
        current = None
    if current == text and systemctl("is-active", "--quiet", SERVICE).returncode == 0:
        return ""
    if current != text:
        write_atomic(UNIT, text)
        systemctl("daemon-reload")
    for args in (("enable", SERVICE), ("restart", SERVICE)):
        r = systemctl(*args)
        if r.returncode:
            return r.stderr.strip() or "systemctl " + args[0] + " failed"
    return ""


def bypass_available():
    return bool(shutil.which("vpn-bypass")) and systemctl("cat", SLICE_SERVICE).returncode == 0


# ── processes ──
def read_proc(pid, name):
    try:
        with open(f"/proc/{pid}/{name}", "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def pids():
    return {int(d) for d in os.listdir("/proc") if d.isdecimal()}


def launched_app(pid):
    """The AppID when `pid` is part of a Steam game launch, else ""."""
    m = LAUNCH.search(read_proc(pid, "cmdline").replace("\0", " "))
    return m[1] if m else ""


def in_slice(pid):
    return f"/{SLICE}/" in read_proc(pid, "cgroup")


def outside_slice(roots):
    """The processes of these trees that are not in the slice yet; never the Steam client or anything below it."""
    children, comm, dead = {}, {}, set()
    for pid in pids():
        head, _, tail = read_proc(pid, "stat").rpartition(")")
        if tail:
            comm[pid] = head.partition("(")[2]
            state, parent = tail.split()[:2]
            children.setdefault(int(parent), []).append(pid)
            if state in "ZX":
                dead.add(pid)           # a zombie cannot be moved
    out, todo, done = [], list(roots), set()
    while todo:
        pid = todo.pop()
        if pid in done or comm.get(pid, "steam") in STEAM_CLIENT:
            continue
        done.add(pid)
        todo += children.get(pid, [])
        if not in_slice(pid) and pid not in dead:
            out.append(pid)
    return sorted(out)


def move(appid, tree):
    """Same call as `systemd-run --scope --slice=vpnbypass.slice`, for processes that already run."""
    scope = f"macshell-steam-{appid}-{tree[0]}-{time.monotonic_ns()}.scope"
    r = subprocess.run(["busctl", "--user", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                        "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))", scope, "fail", "4",
                        "Description", "s", f"Steam game {appid} (VPN exception)", "Slice", "s", SLICE,
                        "CollectMode", "s", "inactive-or-failed", "PIDs", "au", str(len(tree)), *map(str, tree), "0"],
                       capture_output=True, text=True, timeout=10)
    if r.returncode:
        print(f"app {appid}: could not move {tree}: {r.stderr.strip()}", file=sys.stderr, flush=True)
    else:
        print(f"app {appid}: moved {len(tree)} process(es) out of the VPN", flush=True)


def steam_running():
    try:
        return read_proc(int((HOME / ".steam/steam.pid").read_text()), "comm").strip() in STEAM_CLIENT
    except (OSError, ValueError):
        return False


def watch():
    # Games that already run keep their connection: changing the address in the middle of a match would drop it.
    known = pids()
    young = {}          # pid -> ticks left to look at it again (right after fork it still shows its parent's command line)
    follow = {}         # root pid of a chosen game -> [appid, ticks left]
    while True:
        now = pids()
        for pid in now - known:
            young[pid] = 3
        known = now
        chosen = load() if young else {}
        for pid in list(young):
            appid = launched_app(pid)
            if appid in chosen:
                follow[pid] = [appid, FOLLOW_TICKS]
            young[pid] -= 1
            if appid or not young[pid]:
                del young[pid]
        for appid in {a for a, _ in follow.values()}:
            for _ in range(5):
                tree = outside_slice([p for p, f in follow.items() if f[0] == appid])
                if not tree:
                    break
                try:
                    move(appid, tree)
                except (OSError, subprocess.TimeoutExpired) as e:
                    print(f"app {appid}: {e}", file=sys.stderr, flush=True)
                time.sleep(0.02)
        for pid in list(follow):
            follow[pid][1] -= 1
            if follow[pid][1] <= 0 or pid not in now:
                del follow[pid]
        time.sleep(TICK if follow or steam_running() else IDLE_TICK)


# ── commands ──
def running_games():
    """{appid: True when it runs past the VPN}"""
    out = {}
    for pid in pids():
        appid = launched_app(pid)
        if appid:
            out[appid] = out.get(appid, False) or in_slice(pid)
    return out


def listing(error="", detail=""):
    root = steam_root()
    chosen = load()
    games = installed_games(root) if root else {}
    for appid, name in chosen.items():
        games.setdefault(appid, {"appid": appid, "name": name, "path": "", "installed": False, "icon": ""})
    running = running_games() if games else {}
    for appid, g in games.items():
        g["enabled"] = appid in chosen
        g["running"] = appid in running
        g["restart"] = appid in running and running[appid] != g["enabled"]
    if not error:
        if not root:
            error = "no-steam"
        elif not bypass_available():
            error = "no-bypass"
        elif chosen:
            detail = sync_service(True)
            error = "service" if detail else ""
    return {"error": error, "detail": detail,
            "games": sorted(games.values(), key=lambda g: (not g["enabled"], g["name"].casefold(), g["appid"]))}


def set_game(appid, on):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    from inotify_core import open_lock_file
    with open_lock_file(STORE.parent / "steam-vpn.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = load()
        after = dict(before)
        if on:
            root = steam_root()
            game = installed_games(root).get(appid) if root else None
            if not game:
                return listing("unknown-game", appid)
            if not bypass_available():
                return listing("no-bypass")
            after[appid] = game["name"]
        else:
            after.pop(appid, None)
        if after != before:
            save(after)
        detail = sync_service(bool(after))
        if detail and on:
            save(before)            # the exception would not work, so do not show it as active
            sync_service(bool(before))
            return listing("service", detail)
    return listing()


def main(argv):
    if argv == ["list"]:
        result = listing()
    elif len(argv) == 3 and argv[0] == "set" and argv[1].isdecimal() and argv[2] in ("on", "off"):
        result = set_game(argv[1], argv[2] == "on")
    elif argv == ["watch"]:
        return watch()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(130)
