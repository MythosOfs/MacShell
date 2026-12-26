"""Lightweight single-source-of-truth Hyprland window resolver & xattr tagger for screenshot-search.

Uses only `posix` and `sys` at module top level (no `os`, `__future__`, or `subprocess` import on
the fast path) so `screenshot-search.py tag` stays under the 9 ms cold-start budget while sharing
one implementation with `screenshot_search_core.py`.
"""

import posix
import sys

XATTR_WINDOW_CLASS = "user.macshell.window_class"
XATTR_WINDOW_TITLE = "user.macshell.window_title"
WINDOW_XATTRS = (XATTR_WINDOW_CLASS, XATTR_WINDOW_TITLE)
MODES = ("screen", "window", "region", "geom")
GEOM_PATTERN_STR = r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)\s*$"


def clean_text(value, limit=240):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _child_env():
    """Return live environment dict for posix_spawnp (honors os.environ patches when os is loaded)."""
    os_mod = sys.modules.get("os")
    if os_mod is not None:
        return dict(os_mod.environ)
    return {
        k.decode("utf-8", "surrogateescape"): (v or b"").decode("utf-8", "surrogateescape")
        for k, v in posix.environ.items()
    }


def hyprctl_json(command):
    """Run `hyprctl -j <command>` via posix_spawnp (avoids the ~8 ms subprocess import)."""
    out_r, out_w = posix.pipe()
    try:
        pid = posix.posix_spawnp(
            "hyprctl",
            ["hyprctl", "-j", command],
            _child_env(),
            file_actions=[
                (posix.POSIX_SPAWN_OPEN, 2, "/dev/null", posix.O_WRONLY, 0),
                (posix.POSIX_SPAWN_DUP2, out_w, 1),
            ],
        )
    except OSError:
        posix.close(out_r)
        posix.close(out_w)
        return None
    posix.close(out_w)
    import select
    import time
    deadline = time.monotonic() + 2.0
    chunks, completed, status, timed_out = [], False, None, False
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
        if status is None:
            while True:
                try:
                    done_pid, wait_status = posix.waitpid(pid, posix.WNOHANG)
                except InterruptedError:
                    continue
                except OSError:
                    break
                if done_pid == pid:
                    status = wait_status
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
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
                    break
                try:
                    select.select([], [], [], min(0.01, remaining))
                except OSError:
                    pass
    text = b"".join(chunks).strip()
    if timed_out or not completed or status is None or not text or posix.waitstatus_to_exitcode(status) != 0:
        return None
    try:
        return __import__("json").loads(text)
    except ValueError:
        return None


def monitor_contains(monitor, cx, cy):
    scale = float(monitor.get("scale") or 1) or 1.0
    width = float(monitor.get("width") or 0) / scale
    height = float(monitor.get("height") or 0) / scale
    if int(monitor.get("transform") or 0) % 2 == 1:
        width, height = height, width
    mx = float(monitor.get("x") or 0)
    my = float(monitor.get("y") or 0)
    return mx <= cx < mx + width and my <= cy < my + height


def pick_window_at(cx, cy, monitors, clients, monitor_name="", active_ws_id=None):
    chosen_mon = None
    if monitor_name:
        for mon in monitors:
            if mon.get("name") == monitor_name:
                chosen_mon = mon
                break
        if chosen_mon is not None:
            cx = float(chosen_mon.get("x") or 0) + cx
            cy = float(chosen_mon.get("y") or 0) + cy
    if chosen_mon is None:
        for mon in monitors:
            if monitor_contains(mon, cx, cy):
                chosen_mon = mon
                break

    allowed_ws = set()
    special_ws = 0
    if chosen_mon is not None:
        active_id = (chosen_mon.get("activeWorkspace") or {}).get("id")
        if active_id is not None:
            allowed_ws.add(active_id)
        special_id = (chosen_mon.get("specialWorkspace") or {}).get("id") or 0
        if special_id:
            special_ws = special_id
            allowed_ws.add(special_id)
    elif active_ws_id is not None:
        allowed_ws.add(active_ws_id)
    elif monitors:
        for mon in monitors:
            active_id = (mon.get("activeWorkspace") or {}).get("id")
            if active_id is not None:
                allowed_ws.add(active_id)

    candidates = []
    for client in clients:
        if not client.get("mapped", True) or client.get("hidden", False):
            continue
        if client.get("visible") is False:
            continue
        ws_id = (client.get("workspace") or {}).get("id")
        if allowed_ws and ws_id not in allowed_ws:
            continue
        at = client.get("at") or ()
        size = client.get("size") or ()
        if len(at) != 2 or len(size) != 2:
            continue
        x, y = float(at[0]), float(at[1])
        w, h = float(size[0]), float(size[1])
        if w > 0 and h > 0 and x <= cx < x + w and y <= cy < y + h:
            candidates.append(client)

    if not candidates:
        return "", ""

    def z_key(client):
        ws_id = (client.get("workspace") or {}).get("id", 0)
        fh = client.get("focusHistoryID", -1)
        return (
            0 if (special_ws and ws_id == special_ws) else 1,
            0 if client.get("pinned") else 1,
            0 if (int(client.get("fullscreen") or 0) & 2) != 0 else 1,
            0 if client.get("floating") else 1,
            fh if isinstance(fh, int) and fh >= 0 else 10**9,
        )

    winner = min(candidates, key=z_key)
    return clean_text(winner.get("class"), 240), clean_text(winner.get("title"), 240)


def resolve_hyprland_window(mode, arg1="", arg2="", arg3="", *, hyprctl=None, pick_window=None):
    call_hypr = hyprctl_json if hyprctl is None else hyprctl
    picker = pick_window_at if pick_window is None else pick_window
    if mode == "screen":
        active = call_hypr("activewindow")
        if isinstance(active, dict) and (active.get("address") or active.get("class")):
            return clean_text(active.get("class"), 240), clean_text(active.get("title"), 240)
        return "", ""
    if mode == "window":
        if arg1:
            clients = call_hypr("clients")
            if isinstance(clients, list):
                for client in clients:
                    if client.get("address") == arg1:
                        return clean_text(client.get("class"), 240), clean_text(client.get("title"), 240)
        return clean_text(arg2, 240), clean_text(arg3, 240)
    if mode == "region":
        try:
            lx, ly = float(arg2), float(arg3)
        except ValueError:
            return "", ""
        monitors = call_hypr("monitors") or []
        clients = call_hypr("clients") or []
        if not isinstance(monitors, list) or not isinstance(clients, list):
            return "", ""
        return picker(lx, ly, monitors, clients, monitor_name=arg1)
    if mode == "geom":
        import re
        match = re.compile(GEOM_PATTERN_STR).match(arg1 or "")
        if not match:
            return "", ""
        x, y, w, h = map(float, match.groups())
        cx, cy = x + w / 2.0, y + h / 2.0
        monitors = call_hypr("monitors") or []
        clients = call_hypr("clients") or []
        if not isinstance(monitors, list) or not isinstance(clients, list):
            return "", ""
        active_ws = call_hypr("activeworkspace")
        active_ws_id = active_ws.get("id") if isinstance(active_ws, dict) else None
        return picker(cx, cy, monitors, clients, active_ws_id=active_ws_id)
    return "", ""


def write_window_xattrs(path, window_class, window_title):
    os_mod = sys.modules.get("os")
    setter = getattr(os_mod, "setxattr", None) if os_mod is not None else getattr(posix, "setxattr", None)
    if setter is None:
        return False
    wrote = False
    for attr, value in zip(WINDOW_XATTRS, (window_class, window_title)):
        text = clean_text(value, 240)
        if not text:
            continue
        try:
            setter(path, attr, text.encode("utf-8"), follow_symlinks=False)
            wrote = True
        except OSError:
            return False
    return wrote


def tag_screenshot(path, mode, arg1="", arg2="", arg3=""):
    window_class, window_title = resolve_hyprland_window(mode, arg1, arg2, arg3)
    if window_class or window_title:
        return write_window_xattrs(path, window_class, window_title)
    return False
