#!/usr/bin/env python3
"""Mock MPRIS2 player on the private session bus (scenario S17 of tests/e2e_interactive_hyprland.py).

  mock_mpris.py <bus suffix> <identity> [--art FILE] [--full]
--full adds Shuffle, LoopStatus and the Playlists interface; without it the player looks like a Chromium browser.
stdin, one command per line:  status Playing|Paused|Stopped   track <title>|<artist>|<album>|<seconds>   quit
stdout: "ready", then one line per method call or property write the shell makes.
"""
import argparse
import os
import sys
import time
from gi.repository import Gio, GLib

V = GLib.Variant
PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"


def xml(full: bool) -> str:
    extra = ('<property name="Shuffle" type="b" access="readwrite"/><property name="LoopStatus" type="s" access="readwrite"/>'
             if full else "")
    lists = ("""<interface name="org.mpris.MediaPlayer2.Playlists">
  <method name="ActivatePlaylist"><arg type="o" direction="in"/></method>
  <method name="GetPlaylists"><arg type="u" direction="in"/><arg type="u" direction="in"/><arg type="s" direction="in"/>
    <arg type="b" direction="in"/><arg type="a(oss)" direction="out"/></method>
  <property name="PlaylistCount" type="u" access="read"/></interface>""" if full else "")
    return f"""<node><interface name="org.mpris.MediaPlayer2"><method name="Raise"/><method name="Quit"/>
  <property name="CanQuit" type="b" access="read"/><property name="CanRaise" type="b" access="read"/>
  <property name="HasTrackList" type="b" access="read"/><property name="Identity" type="s" access="read"/>
  <property name="SupportedUriSchemes" type="as" access="read"/><property name="SupportedMimeTypes" type="as" access="read"/>
</interface><interface name="{PLAYER}">
  <method name="Next"/><method name="Previous"/><method name="Pause"/><method name="PlayPause"/><method name="Stop"/><method name="Play"/>
  <method name="Seek"><arg type="x" direction="in"/></method>
  <method name="SetPosition"><arg type="o" direction="in"/><arg type="x" direction="in"/></method>
  <property name="PlaybackStatus" type="s" access="read"/><property name="Rate" type="d" access="readwrite"/>
  <property name="Metadata" type="a{{sv}}" access="read"/><property name="Volume" type="d" access="readwrite"/>
  <property name="Position" type="x" access="read"/><property name="MinimumRate" type="d" access="read"/>
  <property name="MaximumRate" type="d" access="read"/><property name="CanGoNext" type="b" access="read"/>
  <property name="CanGoPrevious" type="b" access="read"/><property name="CanPlay" type="b" access="read"/>
  <property name="CanPause" type="b" access="read"/><property name="CanSeek" type="b" access="read"/>
  <property name="CanControl" type="b" access="read"/>{extra}
</interface>{lists}</node>"""


class Player:
    def __init__(self, a):
        self.a = a
        self.status, self.shuffle, self.loop = "Playing", False, "None"
        self.track, self.length, self.n = ("Midnight City", "M83", "Hurry Up, We're Dreaming"), 243, 1
        self.pos, self.since = 97.0, time.monotonic()
        self.con = Gio.bus_get_sync(Gio.BusType.SESSION)
        for iface in Gio.DBusNodeInfo.new_for_xml(xml(a.full)).interfaces:
            self.con.register_object(PATH, iface, self.call, self.get, self.set)

    def position(self) -> float:
        run = time.monotonic() - self.since if self.status == "Playing" else 0
        return min(self.length, self.pos + run)

    def props(self) -> dict:
        title, artist, album = self.track
        meta = {"mpris:trackid": V("o", f"/mock/{self.n}"), "xesam:title": V("s", title), "xesam:artist": V("as", [artist] if artist else []),
                "xesam:album": V("s", album), "mpris:length": V("x", int(self.length * 1e6))}
        if self.a.art:
            meta["mpris:artUrl"] = V("s", "file://" + self.a.art)
        out = {"PlaybackStatus": V("s", self.status), "Metadata": V("a{sv}", meta), "Position": V("x", int(self.position() * 1e6))}
        if self.a.full:
            out.update(Shuffle=V("b", self.shuffle), LoopStatus=V("s", self.loop))
        return out

    def changed(self):
        p = self.props()
        p.pop("Position")
        self.con.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged", V("(sa{sv}as)", (PLAYER, p, [])))

    def to(self, status: str):
        self.pos, self.since, self.status = self.position(), time.monotonic(), status
        self.changed()

    def play(self, *track, length=200):
        self.track, self.length, self.n = track, length, self.n + 1
        self.pos, self.since = 0.0, time.monotonic()
        self.changed()

    def call(self, con, sender, path, iface, name, args, inv):
        print(name, *args.unpack(), flush=True)
        if name == "GetPlaylists":
            rows = [(f"/mock/list/{i}", n, "") for i, n in enumerate(["Focus Flow", "Late Night Drive", "Liked Songs"])]
            return inv.return_value(V("(a(oss))", (rows,)))
        if name == "PlayPause":
            self.to("Paused" if self.status == "Playing" else "Playing")
        elif name in ("Play", "Pause"):
            self.to("Playing" if name == "Play" else "Paused")
        elif name in ("Next", "Previous"):
            self.play(f"{name} Song", "The Mocks", "Fixtures")
        elif name == "SetPosition":
            self.pos, self.since = args.unpack()[1] / 1e6, time.monotonic()
            con.emit_signal(None, PATH, PLAYER, "Seeked", V("(x)", (int(self.pos * 1e6),)))
        inv.return_value(None)

    def get(self, con, sender, path, iface, name):
        known = {**self.props(), "Identity": V("s", self.a.identity), "HasTrackList": V("b", False), "SupportedUriSchemes": V("as", []),
                 "SupportedMimeTypes": V("as", []), "Rate": V("d", 1.0), "MinimumRate": V("d", 1.0), "MaximumRate": V("d", 1.0),
                 "Volume": V("d", 1.0), "PlaylistCount": V("u", 3)}
        if name == "CanGoNext":
            return V("b", not self.a.no_next)
        return known[name] if name in known else V("b", True)       # an empty Variant is falsy

    def set(self, con, sender, path, iface, name, value):
        print("set", name, value.unpack(), flush=True)
        if name == "Shuffle":
            self.shuffle = value.unpack()
        elif name == "LoopStatus":
            self.loop = value.unpack()
        self.changed()
        return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suffix")
    ap.add_argument("identity")
    ap.add_argument("--art", default="")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--no-next", action="store_true")
    a = ap.parse_args()
    loop, player = GLib.MainLoop(), Player(a)

    def command(fd, cond):
        data = os.read(fd, 65536).decode()
        for line in data.splitlines():
            cmd, _, arg = line.strip().partition(" ")
            if cmd == "status":
                player.to(arg)
            elif cmd == "track":
                title, artist, album, secs = arg.split("|")
                player.play(title, artist, album, length=float(secs))
            elif cmd == "quit":
                data = ""
        if not data:
            loop.quit()
        return bool(data)

    GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP, command)
    Gio.bus_own_name_on_connection(player.con, "org.mpris.MediaPlayer2." + a.suffix, Gio.BusNameOwnerFlags.NONE,
                                   lambda *_: print("ready", flush=True), lambda *_: loop.quit())
    loop.run()


if __name__ == "__main__":
    main()
