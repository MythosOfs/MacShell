#!/usr/bin/env python3
"""Lightweight DBusMenu / com.canonical.AppMenu.Registrar bridge for MacShell.

Claims com.canonical.AppMenu.Registrar on the session bus when available, tracks
registered app menu trees (matched by window ID or Unix PID), and answers JSON-line
queries on stdin without any idle polling.
"""

from __future__ import annotations

import codecs
import concurrent.futures
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
import warnings
from typing import Any

REGISTRAR_NAME = "com.canonical.AppMenu.Registrar"
REGISTRAR_PATH = "/com/canonical/AppMenu/Registrar"
REGISTRAR_XML = """
<node>
  <interface name="com.canonical.AppMenu.Registrar">
    <method name="RegisterWindow">
      <arg type="u" name="windowId" direction="in"/>
      <arg type="o" name="menuObjectPath" direction="in"/>
    </method>
    <method name="UnregisterWindow">
      <arg type="u" name="windowId" direction="in"/>
    </method>
    <method name="GetMenuForWindow">
      <arg type="u" name="windowId" direction="in"/>
      <arg type="s" name="service" direction="out"/>
      <arg type="o" name="menuObjectPath" direction="out"/>
    </method>
    <signal name="WindowRegistered">
      <arg type="u" name="windowId"/>
      <arg type="s" name="service"/>
      <arg type="o" name="menuObjectPath"/>
    </signal>
    <signal name="WindowUnregistered">
      <arg type="u" name="windowId"/>
    </signal>
  </interface>
</node>
"""

DBUSMENU_IFACE = "com.canonical.dbusmenu"
MENU_DEPTH = 5          # ask for the same depth the parser walks, so deep submenus are not truncated
MENU_PROPS = [
    "label",
    "enabled",
    "visible",
    "type",
    "children-display",
    "toggle-type",
    "toggle-state",
    "shortcut",
]


def clean_mnemonic(label: str) -> str:
    return (
        str(label or "")
        .replace("__", "\x01")
        .replace("_", "")
        .replace("\x01", "_")
        .strip()
    )


def format_shortcut(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    seq = raw[0] if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], (list, tuple)) else raw
    if not isinstance(seq, (list, tuple)):
        return ""
    out: list[str] = []
    for tok in seq:
        s = str(tok or "").strip()
        if not s:
            continue
        low = s.lower()
        if low in ("control", "ctrl"):
            out.append("Ctrl")
        elif low == "shift":
            out.append("Shift")
        elif low in ("alt", "mod1"):
            out.append("Alt")
        elif low in ("super", "meta", "mod4"):
            out.append("Super")
        else:
            out.append(s.upper() if len(s) == 1 else s)
    return "+".join(out)


def parse_dbusmenu_node(node: Any, depth: int = 0) -> dict[str, Any] | None:
    """Convert a (id, props, children) DBusMenu tuple into a normalized dict."""
    if not isinstance(node, (list, tuple)) or len(node) < 3 or depth > 5:
        return None
    item_id, props, raw_children = node[0], node[1], node[2]
    if not isinstance(props, dict):
        props = {}
    if props.get("visible", True) is False:
        return None

    item_type = str(props.get("type", "standard") or "standard")
    if item_type == "separator":
        return {"id": int(item_id), "kind": "sep"}

    label = clean_mnemonic(props.get("label", ""))
    enabled = bool(props.get("enabled", True))
    toggle_type = str(props.get("toggle-type", "") or "")
    raw_toggle = props.get("toggle-state", -1)
    try:
        toggle_state = int(raw_toggle) if raw_toggle is not None else -1
    except (TypeError, ValueError):
        toggle_state = -1
    shortcut = format_shortcut(props.get("shortcut"))

    children: list[dict[str, Any]] = []
    if isinstance(raw_children, (list, tuple)):
        for ch in raw_children:
            parsed = parse_dbusmenu_node(ch, depth + 1)
            if parsed is not None:
                children.append(parsed)

    # Collapse leading/trailing/duplicate separators
    cleaned: list[dict[str, Any]] = []
    for ch in children:
        if ch.get("kind") == "sep":
            if not cleaned or cleaned[-1].get("kind") == "sep":
                continue
        cleaned.append(ch)
    while cleaned and cleaned[-1].get("kind") == "sep":
        cleaned.pop()

    out: dict[str, Any] = {
        "id": int(item_id),
        "label": label,
        "disabled": not enabled,
    }
    if shortcut:
        out["shortcut"] = shortcut
    if toggle_type in ("checkmark", "radio") and toggle_state >= 0:
        out["checked"] = toggle_state == 1
    if cleaned:
        out["children"] = cleaned
    elif props.get("children-display") == "submenu":
        out["submenu"] = True
    return out


def extract_top_menus(layout_root: Any) -> list[dict[str, Any]]:
    """Extract top-level menu bar entries from a DBusMenu GetLayout root node."""
    parsed = parse_dbusmenu_node(layout_root, depth=0)
    if not parsed:
        return []
    menus: list[dict[str, Any]] = []
    for ch in parsed.get("children", []):
        if ch.get("kind") == "sep":
            continue
        label = ch.get("label", "").strip()
        if not label:
            continue
        menus.append({
            "id": ch["id"],
            "label": label,
            "items": ch.get("children", []),
            "submenu": bool(ch.get("submenu", False)),
        })
    return menus


def match_registration(
    by_win: dict[int, dict[str, Any]],
    pid: int = 0,
    xid: int = 0,
) -> dict[str, Any] | None:
    """Resolve the best matching registered app menu entry by XID or Unix PID."""
    if xid and xid in by_win:
        return by_win[xid]
    if pid > 0:
        best: dict[str, Any] | None = None
        for entry in by_win.values():
            if entry.get("pid") == pid:
                if best is None or entry.get("ts", 0) >= best.get("ts", 0):
                    best = entry
        return best
    return None


def valid_pid(pid: Any) -> bool:
    return not isinstance(pid, bool) and isinstance(pid, int) and pid > 0


def parse_int_arg(value: Any, default: int = 0) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


_LAUNCHER_BOOT: dict[str, Any] | None = None


def _launcher_boot() -> dict[str, Any]:
    global _LAUNCHER_BOOT
    if _LAUNCHER_BOOT is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_launcher_boot.py")
        ns: dict[str, Any] = {"__name__": "macshell_launcher_boot", "__file__": path, "__package__": None}
        with open(path, "r", encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        _LAUNCHER_BOOT = ns
    return _LAUNCHER_BOOT


def find_program(name: str) -> str:
    """PATH lookup without shutil, delegating to canonical zero-dep `_launcher_boot.which`."""
    return _launcher_boot()["which"](name)


def _pid_is_x11_client(pid: int) -> bool:
    """True when the process has a connected X11 socket in /proc, so its bus PID can own X11 windows."""
    if not valid_pid(pid):
        return False
    try:
        x_inodes: set[str] = set()
        with open("/proc/net/unix", "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if "/tmp/.X11-unix/" not in line and "@/tmp/.X11-unix/" not in line:
                    continue
                parts = line.split()
                if len(parts) >= 7:
                    x_inodes.add(parts[6])
        if not x_inodes:
            return False
        fd_dir = f"/proc/{pid}/fd"
        for fd in os.listdir(fd_dir):
            try:
                target = os.readlink(os.path.join(fd_dir, fd))
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in x_inodes:
                return True
    except OSError:
        pass
    return False


def window_owner_pid(xid: int, sender_pid: int = 0) -> int:
    """Best-effort _NET_WM_PID of an X11 window, so a client cannot register a menu for someone else's window."""
    if valid_pid(sender_pid) and _pid_is_x11_client(sender_pid):
        return sender_pid
    xprop = find_program("xprop")
    if not xprop or xid <= 0:
        return 0
    try:
        out = subprocess.run(
            [xprop, "-id", hex(int(xid)), "_NET_WM_PID"],
            capture_output=True, text=True, timeout=0.3, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    m = re.search(r"=\s*(\d+)", out)
    pid = int(m.group(1)) if m else 0
    return pid if valid_pid(pid) else 0


def emit(obj: dict[str, Any]) -> None:
    """One JSON line on stdout. A vanished reader (the shell restarted, the pipe closed) must not kill the bridge."""
    line = json.dumps(obj, separators=(",", ":")) + "\n"
    try:
        sys.stdout.write(line)
        sys.stdout.flush()
    except (BrokenPipeError, ValueError):
        pass


def forget_window_queries(seq_by_window: dict[Any, int], xid: Any) -> None:
    """Drop the query generations of a window that went away: the map must not grow with every window ever seen.

    The keys are (xid, service, path), so a re-registered window simply starts again at generation 1.
    """
    for key in [k for k in seq_by_window if k[0] == xid]:
        seq_by_window.pop(key, None)


def valid_menu_target(service: str, path: str) -> bool:
    """Sane service name and an absolute object path without traversal segments."""
    return bool(service) and path.startswith("/") and ".." not in path.split("/")


MAX_STDIN_LINE = 64 * 1024


def split_command_lines(buffer: str, chunk: str, max_line: int = MAX_STDIN_LINE,
                        dropping: bool = False) -> tuple[list[str], str, bool]:
    """Append one decoded stdin chunk to `buffer`, split on newlines and return (complete lines, leftover, dropping).

    Every complete line in a single write is returned so none is swallowed by a buffered readline().
    Lines larger than `max_line` are discarded (and an overlong unterminated buffer is dropped) so a
    hostile writer cannot grow the bridge's heap without bound; `dropping` stays set until the newline
    that terminates the discarded line has been consumed, so its tail can never run as a command.
    """
    buffer += chunk
    if dropping:
        nl = buffer.find("\n")
        if nl < 0:
            return [], "", True
        buffer = buffer[nl + 1:]
        dropping = False
    parts = buffer.split("\n")
    rest = parts.pop()
    if len(rest) > max_line:
        rest = ""
        dropping = True
    lines = [line for line in parts if len(line) <= max_line]
    return lines, rest, dropping


def run_watch() -> int:
    try:
        from gi.repository import Gio, GLib  # type: ignore[import-not-found]
    except Exception as exc:
        emit({"type": "ready", "registrar": False, "error": f"gi unavailable: {exc}"})
        return 0

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    by_win: dict[int, dict[str, Any]] = {}
    name_owners: dict[str, set[int]] = {}
    sender_watches: dict[str, int] = {}
    query_seq_by_window: dict[Any, int] = {}
    register_seq_by_window: dict[int, int] = {}
    menu_subs: dict[tuple[str, str], list[int]] = {}
    pending_refresh: dict[tuple[str, str], int] = {}

    def sender_pid_async(sender: str, on_done) -> None:
        def finished(connection: Any, res: Any) -> None:
            try:
                pid = connection.call_finish(res).unpack()[0]
            except Exception as exc:
                pid = 0
                if Gio.DBusError.get_remote_error(exc) == "org.freedesktop.DBus.Error.NameHasNoOwner":
                    sender_gone(sender)     # it left before its watch was in place
            if not valid_pid(pid):
                pid = 0
            on_done(pid)
        try:
            bus.call(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                GLib.Variant("(s)", (sender,)),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
                finished,
            )
        except Exception:
            on_done(0)

    # Two workers at most: a spamming XWayland app used to spawn one xprop thread per RegisterWindow call.
    owner_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="appmenu-xprop")

    def window_owner_pid_async(xid: int, sender_pid: int, on_done) -> None:
        if xid <= 0:
            on_done(0)
            return
        if not (valid_pid(sender_pid) and _pid_is_x11_client(sender_pid)) and not find_program("xprop"):
            on_done(0)
            return
        def worker() -> None:
            owner = window_owner_pid(xid, sender_pid)
            GLib.idle_add(lambda: (on_done(owner), False)[1])
        try:
            owner_pool.submit(worker)
        except RuntimeError:        # pool already shut down while the main loop drains
            on_done(0)

    def notify_changed() -> None:
        pids = sorted({int(e["pid"]) for e in by_win.values() if e.get("pid", 0) > 0})
        emit({"type": "changed", "pids": pids})

    def unsubscribe_menu(service: str, path: str) -> None:
        key = (service, path)
        for sub_id in menu_subs.pop(key, []):
            try:
                bus.signal_unsubscribe(sub_id)
            except Exception:
                pass
        src = pending_refresh.pop(key, 0)
        if src:
            try:
                GLib.source_remove(src)
            except Exception:
                pass

    def prune_unused_subs() -> None:
        active = {(e["service"], e["path"]) for e in by_win.values()}
        for key in list(menu_subs.keys()):
            if key not in active:
                unsubscribe_menu(key[0], key[1])

    def _entry_for_menu(service: str, path: str) -> dict[str, Any] | None:
        for entry in by_win.values():
            if entry.get("service") == service and entry.get("path") == path:
                return entry
        return None

    def schedule_menu_refresh(service: str, path: str, event_type: str, extra: dict[str, Any] | None = None) -> None:
        key = (service, path)
        if key in pending_refresh:
            return
        def do_refresh() -> bool:
            pending_refresh.pop(key, None)
            entry = _entry_for_menu(service, path)
            if not entry:
                return False
            pid = int(entry.get("pid") or 0)
            payload: dict[str, Any] = {"type": event_type, "pid": pid, "service": service, "path": path}
            if extra:
                payload.update(extra)
            emit(payload)
            def on_layout(root: Any) -> None:
                if _entry_for_menu(service, path) is None:
                    return
                emit({
                    "type": "menu",
                    "pid": pid,
                    "service": service,
                    "path": path,
                    "menus": extract_top_menus(root),
                })
            def on_err(_exc: Exception) -> None:
                pass
            fetch_layout_async(service, path, on_layout, on_err)
            return False
        pending_refresh[key] = GLib.timeout_add(40, do_refresh)

    def ensure_menu_subscribed(service: str, path: str) -> None:
        key = (service, path)
        if key in menu_subs:
            return
        def on_layout_updated(_conn: Any, _sender: str, _obj_path: str, _iface: str, _sig: str, params: Any) -> None:
            try:
                rev, parent_id = params.unpack()
                extra = {"revision": int(rev), "parentId": int(parent_id)}
            except Exception:
                extra = {}
            schedule_menu_refresh(service, path, "layoutUpdated", extra)

        def on_items_props_updated(_conn: Any, _sender: str, _obj_path: str, _iface: str, _sig: str, params: Any) -> None:
            try:
                updated, removed = params.unpack()
                extra = {"updatedCount": len(updated), "removedCount": len(removed)}
            except Exception:
                extra = {}
            schedule_menu_refresh(service, path, "itemsUpdated", extra)

        ids: list[int] = []
        try:
            ids.append(bus.signal_subscribe(
                service, DBUSMENU_IFACE, "LayoutUpdated", path, None,
                Gio.DBusSignalFlags.NONE, on_layout_updated,
            ))
            ids.append(bus.signal_subscribe(
                service, DBUSMENU_IFACE, "ItemsPropertiesUpdated", path, None,
                Gio.DBusSignalFlags.NONE, on_items_props_updated,
            ))
        except Exception:
            for sid in ids:
                try:
                    bus.signal_unsubscribe(sid)
                except Exception:
                    pass
            ids = []
        if ids:
            menu_subs[key] = ids

    def on_method_call(
        connection: Any,
        sender: str,
        object_path: str,
        interface_name: str,
        method_name: str,
        parameters: Any,
        invocation: Any,
    ) -> None:
        if method_name == "RegisterWindow":
            win_id, menu_path = parameters.unpack()
            wid = int(win_id)
            mpath = str(menu_path)
            if not valid_menu_target(sender, mpath):
                invocation.return_value(None)
                return
            state: dict[str, Any] = {"pid": None, "owner": None}
            reg_seq = register_seq_by_window.get(wid, 0) + 1
            register_seq_by_window[wid] = reg_seq

            def finish_register() -> None:
                if state["pid"] is None or state["owner"] is None:
                    return
                if register_seq_by_window.get(wid) != reg_seq:
                    invocation.return_value(None)
                    return
                if sender not in sender_watches:        # vanished while its PID was being looked up
                    register_seq_by_window.pop(wid, None)
                    invocation.return_value(None)
                    return
                pid = state["pid"]
                owner = state["owner"]
                # A same-session client must not register a menu for another app's XID (session-bus hijack).
                if owner and pid and owner != pid:
                    invocation.return_value(None)
                    return
                existing = by_win.get(wid)
                if existing and existing.get("pid") and pid and existing["pid"] != pid:
                    invocation.return_value(None)
                    return
                if existing and existing["service"] in name_owners and existing["service"] != sender:
                    name_owners[existing["service"]].discard(wid)
                by_win[wid] = {
                    "xid": wid,
                    "service": sender,
                    "path": mpath,
                    "pid": pid,
                    "ts": time.monotonic(),
                }
                name_owners.setdefault(sender, set()).add(wid)
                ensure_menu_subscribed(sender, mpath)
                prune_unused_subs()
                invocation.return_value(None)
                try:
                    connection.emit_signal(
                        None,
                        REGISTRAR_PATH,
                        REGISTRAR_NAME,
                        "WindowRegistered",
                        GLib.Variant("(uso)", (wid, sender, mpath)),
                    )
                except Exception:
                    pass
                notify_changed()

            def got_owner(owner: int) -> None:
                state["owner"] = owner
                finish_register()

            def got_pid(pid: int) -> None:
                state["pid"] = pid
                if valid_pid(pid) and _pid_is_x11_client(pid):
                    state["owner"] = pid
                    finish_register()
                else:
                    window_owner_pid_async(wid, pid, got_owner)

            watch_sender(sender)
            sender_pid_async(sender, got_pid)
        elif method_name == "UnregisterWindow":
            (win_id,) = parameters.unpack()
            wid = int(win_id)
            entry = by_win.get(wid)
            # Only the service that registered the window may remove it.
            if entry is None or entry.get("service") != sender:
                invocation.return_value(None)
                return
            by_win.pop(wid, None)
            register_seq_by_window.pop(wid, None)
            if entry["service"] in name_owners:
                name_owners[entry["service"]].discard(wid)
            forget_window_queries(query_seq_by_window, wid)
            prune_unused_subs()
            invocation.return_value(None)
            try:
                connection.emit_signal(
                    None,
                    REGISTRAR_PATH,
                    REGISTRAR_NAME,
                    "WindowUnregistered",
                    GLib.Variant("(u)", (wid,)),
                )
            except Exception:
                pass
            notify_changed()
        elif method_name == "GetMenuForWindow":
            (win_id,) = parameters.unpack()
            entry = by_win.get(int(win_id))
            if entry:
                invocation.return_value(GLib.Variant("(so)", (entry["service"], entry["path"])))
            else:
                invocation.return_value(GLib.Variant("(so)", ("", "/")))

    def sender_gone(name: str) -> None:
        sub_id = sender_watches.pop(name, 0)
        if sub_id:
            bus.signal_unsubscribe(sub_id)
        wids = name_owners.pop(name, set())
        for wid in wids:
            # Only drop windows that still belong to this vanished owner: a re-registration by a new owner
            # that happened in the same turn must not be thrown away.
            entry = by_win.get(wid)
            if entry is not None and entry.get("service") == name:
                by_win.pop(wid, None)
                register_seq_by_window.pop(wid, None)
                forget_window_queries(query_seq_by_window, wid)
        prune_unused_subs()
        if wids:
            notify_changed()

    def on_name_owner_changed(
        _conn: Any, _sender: str, _path: str, _iface: str, _sig: str, params: Any
    ) -> None:
        name, _old, new_owner = params.unpack()
        if not new_owner:
            sender_gone(name)

    def watch_sender(sender: str) -> None:
        """Follow the lifetime of one menu owner. An unfiltered NameOwnerChanged match would wake the bridge for
        every client that connects to or leaves the session bus."""
        if sender not in sender_watches:
            sender_watches[sender] = bus.signal_subscribe(
                "org.freedesktop.DBus",
                "org.freedesktop.DBus",
                "NameOwnerChanged",
                "/org/freedesktop/DBus",
                sender,
                Gio.DBusSignalFlags.NONE,
                on_name_owner_changed,
            )

    node_info = Gio.DBusNodeInfo.new_for_xml(REGISTRAR_XML)
    reg_id = bus.register_object(
        REGISTRAR_PATH,
        node_info.interfaces[0],
        on_method_call,
        None,
        None,
    )

    def fetch_layout_async(service: str, path: str, on_done, on_error,
                           parent_id: int = 0, depth: int = MENU_DEPTH) -> None:
        """Non-blocking GetLayout: the stdin watch keeps draining commands instead of stalling up to 1500 ms."""
        def finished(connection: Any, res: Any) -> None:
            try:
                on_done(connection.call_finish(res).unpack()[1])
            except Exception as exc:
                on_error(exc)
        try:
            bus.call(
                service, path, DBUSMENU_IFACE, "GetLayout",
                GLib.Variant("(iias)", (parent_id, depth, MENU_PROPS)),
                GLib.VariantType("(u(ia{sv}av))"),
                Gio.DBusCallFlags.NONE, 1500, None, finished,
            )
        except Exception as exc:
            on_error(exc)

    def handle_cmd(line: str) -> None:
        try:
            msg = json.loads(line)
        except Exception:
            return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        if cmd == "query":
            pid = parse_int_arg(msg.get("pid"))
            xid = parse_int_arg(msg.get("xid"))
            if pid is None or xid is None:
                return
            entry = match_registration(by_win, pid=pid, xid=xid)
            if not entry:
                emit({"type": "menu", "pid": pid, "menus": [], "service": "", "path": ""})
                return

            # Generation guard per window: two quick queries for the same window may finish out of order,
            # but parallel queries for different windows must not discard each other's replies.
            win_key = (entry.get("xid"), entry.get("service"), entry.get("path"))
            seq = query_seq_by_window.get(win_key, 0) + 1
            query_seq_by_window[win_key] = seq

            def on_layout(root: Any) -> None:
                if query_seq_by_window.get(win_key) != seq:
                    return
                emit({
                    "type": "menu",
                    "pid": pid,
                    "service": entry["service"],
                    "path": entry["path"],
                    "menus": extract_top_menus(root),
                })

            def on_layout_error(exc: Exception) -> None:
                if query_seq_by_window.get(win_key) != seq:
                    return
                emit({"type": "menu", "pid": pid, "menus": [], "service": "", "path": "", "error": str(exc)})

            ensure_menu_subscribed(entry["service"], entry["path"])
            fetch_layout_async(entry["service"], entry["path"], on_layout, on_layout_error)
        elif cmd == "activate":
            service = str(msg.get("service") or "")
            path = str(msg.get("path") or "")
            item_id = parse_int_arg(msg.get("id"))
            if item_id is None:
                return
            # Only the service that actually registered a menu for this (service, path) may be driven, with a sane
            # object path and item id. This keeps a foreign/rogue service from being activated through the bridge.
            if not valid_menu_target(service, path):
                return
            if _entry_for_menu(service, path) is None:
                return
            if item_id < 0 or item_id > 0x7FFFFFFF:
                return
            def activate_done(connection: Any, res: Any) -> None:
                try:
                    connection.call_finish(res)
                except Exception:
                    pass
            try:
                bus.call(
                    service,
                    path,
                    DBUSMENU_IFACE,
                    "Event",
                    GLib.Variant("(isvu)", (item_id, "clicked", GLib.Variant("s", ""), int(time.time()) & 0xFFFFFFFF)),
                    None,
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                    activate_done,
                )
            except Exception:
                pass
        elif cmd == "aboutToShow":
            service = str(msg.get("service") or "")
            path = str(msg.get("path") or "")
            item_id = parse_int_arg(msg.get("id"))
            if item_id is None:
                return
            if not valid_menu_target(service, path):
                return
            if _entry_for_menu(service, path) is None:
                return
            if item_id < 0 or item_id > 0x7FFFFFFF:
                return
            def about_done(connection: Any, res: Any) -> None:
                try:
                    need_update = bool(connection.call_finish(res).unpack()[0])
                except Exception:
                    need_update = False
                if need_update:
                    schedule_menu_refresh(service, path, "layoutUpdated", {"parentId": item_id})
            try:
                bus.call(
                    service,
                    path,
                    DBUSMENU_IFACE,
                    "AboutToShow",
                    GLib.Variant("(i)", (item_id,)),
                    GLib.VariantType("(b)"),
                    Gio.DBusCallFlags.NONE,
                    1000,
                    None,
                    about_done,
                )
            except Exception:
                pass

    loop = GLib.MainLoop()
    stdin_buf = {"text": "", "dropping": False,
                 "decoder": codecs.getincrementaldecoder("utf-8")(errors="replace")}

    def on_stdin(_channel: Any, cond: Any) -> bool:
        # Read raw bytes from the fd into our own buffer instead of sys.stdin.readline(): Python's buffered
        # readline() would pull more than one line out of the kernel while GLib watches the same fd, so a write
        # carrying two commands could leave the second one stuck in Python's buffer.
        try:
            chunk = os.read(sys.stdin.fileno(), 65536)
        except BlockingIOError:
            return True             # level-triggered watch woke us without data: stay subscribed
        except OSError:
            loop.quit()
            return False
        if not chunk:
            loop.quit()
            return False
        # Incremental decoder: a multi-byte UTF-8 character split across two reads (common with umlauts
        # in menu labels) must not turn into replacement characters.
        lines, stdin_buf["text"], stdin_buf["dropping"] = split_command_lines(
            stdin_buf["text"], stdin_buf["decoder"].decode(chunk), dropping=stdin_buf["dropping"]
        )
        for line in lines:
            if line.strip():
                try:
                    handle_cmd(line)
                except Exception:
                    pass
        if cond & (GLib.IOCondition.HUP | GLib.IOCondition.ERR):
            loop.quit()
            return False
        return True

    # Non-blocking stdin so the watch can never block the main loop (a blocking read would stall every D-Bus
    # callback while the writer keeps the pipe open without sending a full line).
    try:
        os.set_blocking(sys.stdin.fileno(), False)
    except (OSError, ValueError):
        pass
    stdin_ch = GLib.IOChannel.unix_new(sys.stdin.fileno())
    GLib.io_add_watch(
        stdin_ch,
        GLib.PRIORITY_DEFAULT,
        GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR,
        on_stdin,
    )

    def on_sigterm() -> bool:
        loop.quit()
        return False

    try:
        from gi.repository import GLibUnix  # type: ignore[import-not-found]

        sigterm_id = GLibUnix.signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, on_sigterm)
    except (ImportError, AttributeError):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            sigterm_id = GLib.unix_signal_add(GLib.PRIORITY_HIGH, signal.SIGTERM, on_sigterm)

    own_id = Gio.bus_own_name_on_connection(
        bus,
        REGISTRAR_NAME,
        Gio.BusNameOwnerFlags.NONE,
        lambda _c, _n: emit({"type": "ready", "registrar": True}),
        lambda _c, _n: emit({"type": "ready", "registrar": False}),
    )

    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        except (OSError, ValueError):
            pass
        try:
            GLib.source_remove(sigterm_id)
        except Exception:
            pass
        for key in list(menu_subs.keys()):
            unsubscribe_menu(key[0], key[1])
        for key in list(pending_refresh.keys()):
            src = pending_refresh.pop(key, 0)
            if src:
                try:
                    GLib.source_remove(src)
                except Exception:
                    pass
        Gio.bus_unown_name(own_id)
        bus.unregister_object(reg_id)
        owner_pool.shutdown(wait=False, cancel_futures=True)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "watch":
        return run_watch()
    emit({"type": "error", "error": "usage: appmenu-bridge.py watch"})
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
