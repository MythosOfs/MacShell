#!/usr/bin/env python3
"""Mock UPower, power-profiles-daemon and two tray items on a private bus (tests/e2e/battery-a11y.sh).

UPower and PowerProfiles take the bus in DBUS_SYSTEM_BUS_ADDRESS, the tray items the one in DBUS_SESSION_BUS_ADDRESS (the
harness points both at its private bus). Commands come one per line on stdin:
  battery <percent> <state> <time-to-full s> <time-to-empty s> <on-battery 0|1>    (state: UPower's enum, 1 charging, 2 discharging, 4 full)
  nobattery
Every ActiveProfile change is logged to stdout as "profile <name>".
"""
import sys
from gi.repository import Gio, GLib

V = GLib.Variant
UP_XML = """<node>
<interface name="org.freedesktop.UPower">
  <method name="EnumerateDevices"><arg type="ao" direction="out"/></method>
  <method name="GetDisplayDevice"><arg type="o" direction="out"/></method>
  <method name="GetCriticalAction"><arg type="s" direction="out"/></method>
  <signal name="DeviceAdded"><arg type="o"/></signal>
  <signal name="DeviceRemoved"><arg type="o"/></signal>
  <property name="DaemonVersion" type="s" access="read"/>
  <property name="OnBattery" type="b" access="read"/>
  <property name="LidIsClosed" type="b" access="read"/>
  <property name="LidIsPresent" type="b" access="read"/>
</interface></node>"""
DEV_PROPS = {"NativePath": "s", "Vendor": "s", "Model": "s", "Serial": "s", "UpdateTime": "t", "Type": "u",
             "PowerSupply": "b", "HasHistory": "b", "HasStatistics": "b", "Online": "b", "Energy": "d", "EnergyEmpty": "d",
             "EnergyFull": "d", "EnergyFullDesign": "d", "EnergyRate": "d", "Voltage": "d", "ChargeCycles": "i",
             "Luminosity": "d", "TimeToEmpty": "x", "TimeToFull": "x", "Percentage": "d", "Temperature": "d",
             "IsPresent": "b", "State": "u", "IsRechargeable": "b", "Capacity": "d", "Technology": "u",
             "WarningLevel": "u", "BatteryLevel": "u", "IconName": "s"}
DEV_XML = ('<node><interface name="org.freedesktop.UPower.Device"><method name="Refresh"/>'
           + "".join(f'<property name="{k}" type="{t}" access="read"/>' for k, t in DEV_PROPS.items())
           + "</interface></node>")
PP_XML = """<node><interface name="org.freedesktop.UPower.PowerProfiles">
  <method name="HoldProfile"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="u" direction="out"/></method>
  <method name="ReleaseProfile"><arg type="u" direction="in"/></method>
  <signal name="ProfileReleased"><arg type="u"/></signal>
  <property name="ActiveProfile" type="s" access="readwrite"/>
  <property name="PerformanceInhibited" type="s" access="read"/>
  <property name="PerformanceDegraded" type="s" access="read"/>
  <property name="Profiles" type="aa{sv}" access="read"/>
  <property name="Actions" type="as" access="read"/>
  <property name="ActiveProfileHolds" type="aa{sv}" access="read"/>
  <property name="Version" type="s" access="read"/>
</interface></node>"""
SNI_XML = """<node><interface name="org.kde.StatusNotifierItem">
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
  <property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
  <property name="IconThemePath" type="s" access="read"/>
  <property name="IconPixmap" type="a(iiay)" access="read"/><property name="OverlayIconName" type="s" access="read"/>
  <property name="OverlayIconPixmap" type="a(iiay)" access="read"/><property name="AttentionIconName" type="s" access="read"/>
  <property name="AttentionIconPixmap" type="a(iiay)" access="read"/><property name="AttentionMovieName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/><property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
</interface></node>"""

DEV_PATH = "/org/freedesktop/UPower/devices/DisplayDevice"
dev = {"NativePath": "", "Vendor": "", "Model": "", "Serial": "", "UpdateTime": 0, "Type": 0, "PowerSupply": False,
       "HasHistory": False, "HasStatistics": False, "Online": False, "Energy": 0.0, "EnergyEmpty": 0.0, "EnergyFull": 0.0,
       "EnergyFullDesign": 0.0, "EnergyRate": 0.0, "Voltage": 0.0, "ChargeCycles": -1, "Luminosity": 0.0, "TimeToEmpty": 0,
       "TimeToFull": 0, "Percentage": 0.0, "Temperature": 0.0, "IsPresent": False, "State": 0, "IsRechargeable": False,
       "Capacity": 0.0, "Technology": 0, "WarningLevel": 1, "BatteryLevel": 0, "IconName": ""}
up = {"DaemonVersion": "1.90.0", "OnBattery": False, "LidIsClosed": False, "LidIsPresent": False}
pp = {"ActiveProfile": "balanced"}


def pp_value(name):
    if name == "ActiveProfile":
        return V("s", pp["ActiveProfile"])
    if name == "Profiles":
        return V("aa{sv}", [{"Profile": V("s", p), "Driver": V("s", "mock"), "PlatformDriver": V("s", "mock"),
                             "CpuDriver": V("s", "mock")} for p in ("power-saver", "balanced", "performance")])
    if name == "Actions":
        return V("as", [])
    if name == "ActiveProfileHolds":
        return V("aa{sv}", [])
    if name == "Version":
        return V("s", "0.30")
    return V("s", "")


def changed(conn, path, iface, props):
    conn.emit_signal(None, path, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                     V("(sa{sv}as)", (iface, props, [])))


def serve(conn, xml, path, get, set_=None, call=None):
    info = Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0]
    conn.register_object(path, info,
                         (lambda c, s, p, i, m, a, inv: inv.return_value(call(m, a)) if call else inv.return_value(None)),
                         (lambda c, s, p, i, n: get(n)),
                         (lambda c, s, p, i, n, v: set_(n, v)) if set_ else None)


def on_system(conn):
    serve(conn, UP_XML, "/org/freedesktop/UPower",
          lambda n: V("b" if n != "DaemonVersion" else "s", up[n]),
          call=lambda m, a: {"EnumerateDevices": V("(ao)", ([],)), "GetDisplayDevice": V("(o)", (DEV_PATH,)),
                             "GetCriticalAction": V("(s)", ("PowerOff",))}.get(m))
    serve(conn, DEV_XML, DEV_PATH, lambda n: V(DEV_PROPS[n], dev[n]))

    def pp_set(n, v):
        if n != "ActiveProfile":
            return False
        pp["ActiveProfile"] = v.unpack()
        print("profile", pp["ActiveProfile"], flush=True)
        changed(conn, "/org/freedesktop/UPower/PowerProfiles", "org.freedesktop.UPower.PowerProfiles",
                {"ActiveProfile": V("s", pp["ActiveProfile"])})
        return True
    serve(conn, PP_XML, "/org/freedesktop/UPower/PowerProfiles", pp_value, pp_set,
          call=lambda m, a: V("(u)", (1,)) if m == "HoldProfile" else None)
    for name in ("org.freedesktop.UPower", "org.freedesktop.UPower.PowerProfiles"):
        conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                       V("(su)", (name, 4)), None, Gio.DBusCallFlags.NONE, -1, None)

    def command(src, cond):
        line = src.readline()
        if not line:
            return False
        f = line.split()
        if f and f[0] == "battery":
            pct, state, ttf, tte, onb = float(f[1]), int(f[2]), int(f[3]), int(f[4]), f[5] == "1"
            new = {"Type": 2, "PowerSupply": True, "IsPresent": True, "IsRechargeable": True, "Percentage": pct,
                   "State": state, "TimeToFull": ttf, "TimeToEmpty": tte, "EnergyFull": 50.0, "Energy": 50.0 * pct / 100,
                   "IconName": "battery-good-symbolic"}
        elif f and f[0] == "nobattery":
            new = {"Type": 0, "PowerSupply": False, "IsPresent": False, "Percentage": 0.0, "State": 0}
            onb = False
        else:
            return True
        dev.update(new)
        changed(conn, DEV_PATH, "org.freedesktop.UPower.Device", {k: V(DEV_PROPS[k], v) for k, v in new.items()})
        up["OnBattery"] = onb
        changed(conn, "/org/freedesktop/UPower", "org.freedesktop.UPower", {"OnBattery": V("b", onb)})
        print("ok", line.strip(), flush=True)
        return True
    GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, command)


def tray_item(n, ident, title, tip_title, icon):
    conn = Gio.DBusConnection.new_for_address_sync(
        Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None),
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    props = {"Category": V("s", "ApplicationStatus"), "Id": V("s", ident), "Title": V("s", title),
             "Status": V("s", "Active"), "WindowId": V("i", 0), "IconName": V("s", icon), "IconThemePath": V("s", ""),
             "IconPixmap": V("a(iiay)", []), "OverlayIconName": V("s", ""), "OverlayIconPixmap": V("a(iiay)", []),
             "AttentionIconName": V("s", ""), "AttentionIconPixmap": V("a(iiay)", []), "AttentionMovieName": V("s", ""),
             "ToolTip": V("(sa(iiay)ss)", ("", [], tip_title, "")), "ItemIsMenu": V("b", False), "Menu": V("o", "/NO_DBUSMENU")}
    serve(conn, SNI_XML, "/StatusNotifierItem", lambda name: props[name])
    name = f"org.kde.StatusNotifierItem-{GLib.get_prgname() or 'mock'}-{n}"
    conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName",
                   V("(su)", (name, 4)), None, Gio.DBusCallFlags.NONE, -1, None)

    def register(*_):   # the watcher is the shell itself: (re-)register whenever one appears, e.g. after a restart
        conn.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                  "RegisterStatusNotifierItem", V("(s)", (name,)), None, Gio.DBusCallFlags.NONE, 2000, None,
                  lambda c, r: (c.call_finish(r), print("tray registered", ident, flush=True)))
    Gio.bus_watch_name_on_connection(conn, "org.kde.StatusNotifierWatcher", Gio.BusNameWatcherFlags.NONE, register, None)
    return conn


def main():
    on_system(Gio.bus_get_sync(Gio.BusType.SYSTEM, None))
    keep = [tray_item(1, "syncmock", "Sync Mock", "Sync Mock – Up to date", "folder"),
            tray_item(2, "chatmock", "Chat Mock", "", "user-available")]
    print("ready", flush=True)
    GLib.MainLoop().run()
    del keep


main()
