"""Omaamp as an MPRIS player (org.mpris.MediaPlayer2.omaamp).

In Spotify Connect mode the audio plays in the Spotify app or on a speaker, so
Omaamp itself publishes the now-playing state. That keeps the Omarchy bar
widget, the media keys (omarchy-shell media ...) and the call guard working.
"""

from __future__ import annotations

from gi.repository import Gio, GLib

BUS_NAME = "org.mpris.MediaPlayer2.omaamp"
PATH = "/org/mpris/MediaPlayer2"

XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="DesktopEntry" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek"><arg direction="in" name="Offset" type="x"/></method>
    <method name="SetPosition"><arg direction="in" name="TrackId" type="o"/><arg direction="in" name="Position" type="x"/></method>
    <method name="OpenUri"><arg direction="in" name="Uri" type="s"/></method>
    <signal name="Seeked"><arg name="Position" type="x"/></signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""


class MprisServer:
    def __init__(self, app):
        self.app = app
        self.conn: Gio.DBusConnection | None = None
        self._owner = 0
        self._regs: list[int] = []
        self._last: dict = {}
        self.owned = False

    def start(self) -> None:
        if self._owner:
            return
        self._owner = Gio.bus_own_name(
            Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
            self._on_bus, self._on_name, self._on_lost,
        )

    def stop(self) -> None:
        if self.conn:
            for reg in self._regs:
                self.conn.unregister_object(reg)
        self._regs = []
        if self._owner:
            Gio.bus_unown_name(self._owner)
        self._owner = 0
        self.owned = False

    def _on_bus(self, conn, _name):
        self.conn = conn
        self._regs.append(self.app.control.register(conn))
        info = Gio.DBusNodeInfo.new_for_xml(XML)
        for iface in info.interfaces:
            self._regs.append(conn.register_object(PATH, iface, self._call, self._get, self._set))

    def _on_name(self, _conn, _name):
        self.owned = True
        self.app.control.publish()

    def _on_lost(self, _conn, _name):
        self.owned = False  # the cliamp engine owns the name; it publishes itself

    # --------------------------------------------------------------- state
    def _status(self) -> str:
        m = self.app.model
        return "Playing" if m.playing else "Paused" if m.paused else "Stopped"

    def _metadata(self) -> dict:
        t = self.app.model.track
        if not t:
            return {"mpris:trackid": GLib.Variant("o", "/org/mpris/MediaPlayer2/TrackList/NoTrack")}
        tid = "/org/omaamp/track/" + "".join(c if c.isalnum() else "_" for c in (t.get("path") or "none"))[:200]
        md = {
            "mpris:trackid": GLib.Variant("o", tid),
            "xesam:title": GLib.Variant("s", t.get("title") or ""),
            "xesam:artist": GLib.Variant("as", [t.get("artist") or ""]),
            "xesam:album": GLib.Variant("s", t.get("album") or ""),
            "mpris:length": GLib.Variant("x", int(self.app.model.duration * 1_000_000)),
        }
        if t.get("album_art_url"):
            md["mpris:artUrl"] = GLib.Variant("s", t["album_art_url"])
        if t.get("path", "").startswith("spotify:track:"):
            md["xesam:url"] = GLib.Variant("s", "https://open.spotify.com/track/" + t["path"].split(":")[-1])
        return md

    def _props(self, iface: str) -> dict:
        m = self.app.model
        if iface == "org.mpris.MediaPlayer2":
            return {
                "CanQuit": GLib.Variant("b", True), "CanRaise": GLib.Variant("b", True),
                "HasTrackList": GLib.Variant("b", False), "Identity": GLib.Variant("s", "Omaamp"),
                "DesktopEntry": GLib.Variant("s", "christianlanng.Omaamp"),
                "SupportedUriSchemes": GLib.Variant("as", ["spotify"]), "SupportedMimeTypes": GLib.Variant("as", []),
            }
        has = bool(m.track)
        return {
            "PlaybackStatus": GLib.Variant("s", self._status()),
            "LoopStatus": GLib.Variant("s", {"one": "Track", "all": "Playlist"}.get(m.repeat, "None")),
            "Rate": GLib.Variant("d", 1.0), "MinimumRate": GLib.Variant("d", 1.0), "MaximumRate": GLib.Variant("d", 1.0),
            "Shuffle": GLib.Variant("b", m.shuffle),
            "Metadata": GLib.Variant("a{sv}", self._metadata()),
            "Volume": GLib.Variant("d", m.volume_frac),
            "Position": GLib.Variant("x", int(m.position() * 1_000_000)),
            "CanGoNext": GLib.Variant("b", has), "CanGoPrevious": GLib.Variant("b", has),
            "CanPlay": GLib.Variant("b", True), "CanPause": GLib.Variant("b", has),
            "CanSeek": GLib.Variant("b", has), "CanControl": GLib.Variant("b", True),
        }

    def changed(self) -> None:
        """Emit PropertiesChanged for whatever differs since last time."""
        if not self.conn or not self.owned:
            return
        props = self._props("org.mpris.MediaPlayer2.Player")
        props.pop("Position", None)
        diff = {k: v for k, v in props.items() if self._last.get(k) != v.print_(False)}
        if not diff:
            return
        self._last.update({k: v.print_(False) for k, v in diff.items()})
        try:
            self.conn.emit_signal(None, PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                                  GLib.Variant("(sa{sv}as)", ("org.mpris.MediaPlayer2.Player", diff, [])))
        except GLib.Error:
            pass

    # ------------------------------------------------------------- handlers
    def _get(self, _conn, _sender, _path, iface, prop):
        return self._props(iface).get(prop)

    def _set(self, _conn, _sender, _path, _iface, prop, value):
        app = self.app
        if prop == "Volume":
            app.set_volume(float(value.unpack()), final=True)
        elif prop == "Shuffle":
            if bool(value.unpack()) != app.model.shuffle:
                app.action("shuffle")
        elif prop == "LoopStatus":
            app._set_repeat({"Track": "one", "Playlist": "all"}.get(value.unpack(), "off"))
        return True

    def _call(self, _conn, _sender, _path, _iface, method, params, invocation):
        app = self.app
        m = app.model
        if method == "PlayPause":
            app.action("pause")
        elif method == "Play":
            if not m.playing:
                app.action("pause" if m.paused else "play")
        elif method == "Pause":
            if m.playing:
                app.action("pause")
        elif method == "Stop":
            app.action("stop")
        elif method == "Next":
            app.action("next")
        elif method == "Previous":
            app.action("prev")
        elif method == "Seek":
            app.seek_to(max(0.0, m.position() + params.unpack()[0] / 1_000_000))
        elif method == "SetPosition":
            app.seek_to(params.unpack()[1] / 1_000_000)
        elif method == "Raise":
            app.restore()
        elif method == "Quit":
            app.quit_all()
        invocation.return_value(None)
