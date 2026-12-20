#!/usr/bin/env python3
"""Index saved screenshots and serve ranked Spotlight results as JSON.

Thin entry-point (<10 ms NDJSON client cold-start); --help, tag and the client handshake are
answered here, and heavy indexing, schema migration, FTS5 search, and daemon logic live in
screenshot_search_core.py.
"""

import posix  # the cold paths use posix (a builtin module): importing os costs ~1.7 ms here
import sys

_CORE = None
# --help and tag are answered here with the exact argparse text and the core's tagging logic, so a
# popover launch never compiles the 141 KiB module; everything else falls through to it.
_HELP_BODY = (
    "Index saved screenshots and serve ranked Spotlight results as JSON. Thin\n"
    "entry-point (<10 ms NDJSON client cold-start); --help, tag and the client\n"
    "handshake are answered here, and heavy indexing, schema migration, FTS5\n"
    "search, and daemon logic live in screenshot_search_core.py.\n\n"
    "positional arguments:\n  {index,search,tag}\n\n"
    "options:\n  -h, --help          show this help message and exit\n"
)
_MODES = ("screen", "window", "region", "geom")
_ATTRS = ("user.macshell.window_class", "user.macshell.window_title")
_GEOM = r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)\s*$"


def _core():
    global _CORE
    if _CORE is None:
        import importlib.util
        import os
        script_path = os.path.abspath(__file__)
        core_path = os.path.join(os.path.dirname(script_path), "screenshot_search_core.py")
        mod_name = "macshell_screenshot_search_core" if __name__ == "__main__" else f"macshell_screenshot_search_core_{__name__}"
        spec = importlib.util.spec_from_file_location(mod_name, core_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("screenshot_search_core.py not found next to screenshot-search.py")
        mod = importlib.util.module_from_spec(spec)
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = old
        mod.bind(globals(), script_path)
        _CORE = mod
    return _CORE


def __getattr__(name: str):
    return getattr(_core(), name)


def _help_text():
    """argparse's `--help` for the default 80 columns, or None when the core has to wrap it."""
    if sys.stdout.isatty():
        return None
    try:
        width = max(int(posix.environ[b"COLUMNS"]) - 2, 11)
    except (KeyError, ValueError):
        width = 78
    usage = "usage: %s [-h] {index,search,tag} ...\n\n" % (sys.argv[0] or "").rsplit("/", 1)[-1]
    return usage + _HELP_BODY if width == 78 and len(usage) - 2 <= width else None


def _clean(value, limit=240):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _child_env():
    """posix.environ is the live environment with bytes keys; posix_spawnp wants str keys."""
    return {(k.decode("utf-8", "surrogateescape")): (v or b"").decode("utf-8", "surrogateescape")
            for k, v in posix.environ.items()}


def _hyprctl(command):
    """screenshot_search_core.hyprctl_json() using posix_spawn: importing subprocess costs 8 ms here."""
    import select
    import time
    out_r, out_w = posix.pipe()
    try:
        pid = posix.posix_spawnp("hyprctl", ["hyprctl", "-j", command], _child_env(), file_actions=[
            (posix.POSIX_SPAWN_OPEN, 2, "/dev/null", posix.O_WRONLY, 0),
            (posix.POSIX_SPAWN_DUP2, out_w, 1),
        ])
    except OSError:
        posix.close(out_r)
        posix.close(out_w)
        return None
    posix.close(out_w)
    deadline = time.monotonic() + 2.0
    chunks, completed, status = [], False, None
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                ready = select.select([out_r], [], [], remaining)[0]
            except OSError:
                break
            if not ready:
                break
            try:
                chunk = posix.read(out_r, 65536)
            except OSError:
                break
            if not chunk:
                completed = True
                break
            chunks.append(chunk)
    finally:
        posix.close(out_r)
        if not completed:
            try:
                posix.kill(pid, 9)
            except OSError:
                pass
        while status is None:
            try:
                status = posix.waitpid(pid, 0)[1]
            except InterruptedError:
                continue
            except OSError:
                break
    text = b"".join(chunks).strip()
    if not completed or status is None or not text or posix.waitstatus_to_exitcode(status) != 0:
        return None
    try:
        return __import__("json").loads(text)
    except ValueError:
        return None


def _hit(mon, cx, cy):
    scale = float(mon.get("scale") or 1) or 1.0
    w, h = float(mon.get("width") or 0) / scale, float(mon.get("height") or 0) / scale
    if int(mon.get("transform") or 0) % 2 == 1:
        w, h = h, w
    mx, my = float(mon.get("x") or 0), float(mon.get("y") or 0)
    return mx <= cx < mx + w and my <= cy < my + h


def _pick(cx, cy, monitors, clients, name="", ws_id=None):
    mon = next((m for m in monitors if m.get("name") == name), None) if name else None
    if mon is None:
        mon = next((m for m in monitors if _hit(m, cx, cy)), None)
    else:
        cx, cy = float(mon.get("x") or 0) + cx, float(mon.get("y") or 0) + cy
    special = ((mon.get("specialWorkspace") or {}).get("id") or 0) if mon is not None else 0
    if mon is not None:
        active = (mon.get("activeWorkspace") or {}).get("id")
        allowed = {active} if active is not None else set()
        allowed.update([special] if special else [])
    elif ws_id is not None:
        allowed = {ws_id}
    else:
        allowed = {(m.get("activeWorkspace") or {}).get("id") for m in monitors} - {None}
    hits = []
    for client in clients:
        at, size = client.get("at") or (), client.get("size") or ()
        if not client.get("mapped", True) or client.get("hidden", False) or client.get("visible") is False:
            continue
        if len(at) != 2 or len(size) != 2:
            continue
        if allowed and (client.get("workspace") or {}).get("id") not in allowed:
            continue
        x, y, w, h = float(at[0]), float(at[1]), float(size[0]), float(size[1])
        if w > 0 and h > 0 and x <= cx < x + w and y <= cy < y + h:
            hits.append(client)
    if not hits:
        return "", ""

    def order(client):
        focus = client.get("focusHistoryID", -1)
        return (
            0 if (special and (client.get("workspace") or {}).get("id") == special) else 1,
            0 if client.get("pinned") else 1,
            0 if (int(client.get("fullscreen") or 0) & 2) != 0 else 1,
            0 if client.get("floating") else 1,
            focus if isinstance(focus, int) and focus >= 0 else 10**9,
        )
    winner = min(hits, key=order)
    return _clean(winner.get("class")), _clean(winner.get("title"))


def _resolve(mode, arg1="", arg2="", arg3=""):
    if mode == "screen":
        active = _hyprctl("activewindow")
        if isinstance(active, dict) and (active.get("address") or active.get("class")):
            return _clean(active.get("class")), _clean(active.get("title"))
        return "", ""
    if mode == "window":
        clients = _hyprctl("clients") if arg1 else None
        for client in clients if isinstance(clients, list) else ():
            if client.get("address") == arg1:
                return _clean(client.get("class")), _clean(client.get("title"))
        return _clean(arg2), _clean(arg3)
    if mode == "region":
        try:
            lx, ly = float(arg2), float(arg3)
        except ValueError:
            return "", ""
        monitors, clients = _hyprctl("monitors") or [], _hyprctl("clients") or []
        if not isinstance(monitors, list) or not isinstance(clients, list):
            return "", ""
        return _pick(lx, ly, monitors, clients, name=arg1)
    if mode == "geom":
        import re
        match = re.compile(_GEOM).match(arg1 or "")
        if not match:
            return "", ""
        x, y, w, h = map(float, match.groups())
        monitors, clients = _hyprctl("monitors") or [], _hyprctl("clients") or []
        if not isinstance(monitors, list) or not isinstance(clients, list):
            return "", ""
        active = _hyprctl("activeworkspace")
        return _pick(x + w / 2.0, y + h / 2.0, monitors, clients,
                     ws_id=active.get("id") if isinstance(active, dict) else None)
    return "", ""


def _tag_arguments():
    """`tag [--] path mode [arg1] [arg2] [arg3]` as argparse would accept it, else None for the core."""
    tokens = sys.argv[2:]
    if tokens and tokens[0] == "--":
        tokens = tokens[1:]
    if not 2 <= len(tokens) <= 5 or tokens[1] not in _MODES:
        return None
    for token in tokens:
        if token == "--" or not _positional_token(token):
            return None
    return tokens + [""] * (5 - len(tokens))


def _positional_token(token) -> bool:
    """argparse's _parse_optional() is None: not an option token (negative numbers/spaces count)."""
    if not token or token[0] != "-" or len(token) == 1:
        return True
    if " " in token:
        return True
    if len(token) > 1 and token[1:].isdigit():
        return True
    whole, dot, frac = token[1:].partition(".")
    return bool(dot) and "." not in frac and (not whole or whole.isdigit()) and frac.isdigit()


def _fast_path():
    """Exit code for `--help`/`tag`, or None when the core has to answer."""
    if len(sys.argv) < 2:
        return None
    command = sys.argv[1]
    if len(sys.argv) == 2 and command in ("-h", "--help"):
        text = _help_text()
        if text is None:
            return None
        sys.stdout.write(text)
        return 0
    if command != "tag":
        return None
    arguments = _tag_arguments()
    if arguments is None:
        return None
    path, mode, arg1, arg2, arg3 = arguments
    try:
        window_class, window_title = _resolve(mode, arg1, arg2, arg3)
        if window_class or window_title:
            if hasattr(posix, "setxattr"):
                for attr, value in zip(_ATTRS, (window_class, window_title)):
                    text = _clean(value, 240)
                    if not text:
                        continue
                    try:
                        posix.setxattr(path, attr, text.encode("utf-8"), follow_symlinks=False)
                    except OSError:
                        break
    except (OSError, ValueError) as error:
        print(f"Screenshot search: {error}", file=sys.stderr)
        return 1
    return 0


def _stdin_waiting() -> bool:
    """True when stdin holds bytes to serve, False when a readable stdin is simply at EOF.

    FIONREAD (Linux TIOCINQ) is the only way to tell the two apart without consuming a request that the
    client loop below has to read from this same fd.
    """
    import fcntl
    try:
        pending = fcntl.ioctl(0, 0x541B, b"\0\0\0\0")
    except OSError:
        return True
    return int.from_bytes(pending, "little") > 0


def _client_fast_entry() -> int:
    # Emit ready before importing select/json/core so cold-start stays ~5-7 ms.
    try:
        sys.stdout.write('{"type":"ready"}\n')
        sys.stdout.flush()
    except BrokenPipeError:
        _silence_stdout()
        return 0
    import select
    idle = 600.0
    for key in (b"MACSHELL_SCREENSHOT_CLIENT_IDLE", b"MACSHELL_CLIENT_IDLE"):
        raw = posix.environ.get(key)
        if raw:
            try:
                idle = max(0.05, min(86400.0, float(raw.decode())))
                break
            except (ValueError, UnicodeDecodeError):
                pass
    ready, _, _ = select.select([0], [], [], idle)
    if not ready or not _stdin_waiting():
        return 0
    return _core().client_loop(ready_emitted=True)


def _silence_stdout() -> None:
    try:
        import os
        fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(fd, sys.stdout.fileno())
        finally:
            os.close(fd)
    except Exception:
        pass


def main() -> int:
    try:
        if len(sys.argv) >= 2 and sys.argv[1] == "client":
            return _client_fast_entry()
        fast = _fast_path()
        if fast is not None:
            return fast
        return _core().main(description=__doc__)
    except BrokenPipeError:
        _silence_stdout()
        return 0


if __name__ == "__main__":
    sys.exit(main())
