#!/usr/bin/env python3
"""One tray item with a real dbusmenu on the session bus (tests/e2e_dogfood_r8.py).

  mock_tray_menu.py plain|lead     plain: text rows only; lead: also a check mark, an icon and an icon name that does not exist
Activated rows are logged to stdout as "clicked <label>".
"""
import sys

from gi.repository import Gio, GLib

V = GLib.Variant
SNI = {"Category": ("s", "ApplicationStatus"), "Id": ("s", "menumock"), "Title": ("s", "Menu Mock"), "Status": ("s", "Active"),
       "WindowId": ("i", 0), "IconName": ("s", "folder"), "IconThemePath": ("s", ""), "ItemIsMenu": ("b", True),
       "Menu": ("o", "/Menu")}
MENU = {"Version": ("u", 3), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"), "IconThemePath": ("as", [])}
ROWS = {"plain": [{"label": "Open Window"}, {"label": "Pause Syncing"}, {"type": "separator"}, {"label": "Quit"}],
        "lead": [{"label": "Open Window"}, {"label": "Start at Login", "toggle-type": "checkmark", "toggle-state": 1},
                 {"label": "Folder", "icon-name": "folder"}, {"label": "Lost Icon", "icon-name": "no-such-icon-e2e"}]}
rows = ROWS[sys.argv[1]]


def props_xml(props):
    return "".join(f'<property name="{k}" type="{t}" access="read"/>' for k, (t, _) in props.items())


SNI_XML = (f'<node><interface name="org.kde.StatusNotifierItem">{props_xml(SNI)}'
           '<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>'
           '</interface></node>')
MENU_XML = f"""<node><interface name="com.canonical.dbusmenu">{props_xml(MENU)}
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
  <arg type="u" direction="out"/><arg type="(ia{{sv}}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/>
  <arg type="a(ia{{sv}})" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/>
  <arg type="u" direction="in"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
</interface></node>"""


def row(i):
    return {k: V("i" if k == "toggle-state" else "s", v) for k, v in rows[i - 1].items()}


def menu_call(method, args):
    if method == "GetLayout":
        kids = [V("(ia{sv}av)", (i, row(i), [])) for i in range(1, len(rows) + 1)] if args[0] == 0 else []
        return V("(u(ia{sv}av))", (1, (args[0], {"children-display": V("s", "submenu")} if args[0] == 0 else row(args[0]), kids)))
    if method == "GetGroupProperties":
        return V("(a(ia{sv}))", ([(i, row(i)) for i in (args[0] or range(1, len(rows) + 1)) if i > 0],))
    if method == "AboutToShow":
        return V("(b)", (False,))
    if args[1] == "clicked":
        print("clicked", rows[args[0] - 1].get("label"), flush=True)
    return None


def serve(conn, xml, path, props, call):
    conn.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0],
                         lambda c, s, p, i, m, a, inv: inv.return_value(call(m, a.unpack())),
                         lambda c, s, p, i, n: V(*props[n]), None)


bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
serve(bus, SNI_XML, "/StatusNotifierItem", SNI, lambda m, a: None)
serve(bus, MENU_XML, "/Menu", MENU, menu_call)
Gio.bus_watch_name_on_connection(
    bus, "org.kde.StatusNotifierWatcher", Gio.BusNameWatcherFlags.NONE,
    lambda c, *_: c.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                         "RegisterStatusNotifierItem", V("(s)", (bus.get_unique_name(),)), None, Gio.DBusCallFlags.NONE, 2000,
                         None, lambda s, r: (s.call_finish(r), print("registered", flush=True))), None)
GLib.MainLoop().run()
