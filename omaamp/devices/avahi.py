"""mDNS speakers through Avahi's D-Bus API (avahi-daemon is already running on Omarchy).

Uses ServiceBrowserPrepare + Start so no ItemNew signal can arrive before we subscribe.
Everything is asynchronous on the GLib main loop; without Avahi the list stays empty.
"""

from __future__ import annotations

import logging

from gi.repository import Gio, GLib

from .base import MdnsService

log = logging.getLogger(__name__)
TYPES = ("_kef-info._tcp", "_sonos._tcp", "_raop._tcp", "_airplay._tcp", "_spotify-connect._tcp")
AVAHI = "org.freedesktop.Avahi"
PROTO_INET = 0  # IPv4 only: one record per service and interface family


def parse_resolved(args) -> MdnsService:
    """ResolveService's reply (i i s s s s i s q aay u) -> MdnsService."""
    _iface, _proto, name, stype, _domain, host, _aproto, address, port, txt, _flags = args
    fields = {}
    for raw in txt or []:
        k, _, v = bytes(raw).decode("utf-8", "replace").partition("=")
        fields[k] = v
    return MdnsService(name=name, type=stype, host=host, address=address, port=int(port), txt=fields)


class AvahiBrowser:
    def __init__(self, types=TYPES, on_change=None, bus_factory=None):
        self.types = tuple(types)
        self.on_change = on_change or (lambda: None)
        self._bus_factory = bus_factory or (lambda: Gio.bus_get_sync(Gio.BusType.SYSTEM, None))
        self._bus = None
        self._found: dict[tuple[str, str], MdnsService] = {}
        self._where: dict[tuple[str, str], set] = {}  # (name, type) -> {(interface, protocol)} that see it
        self._subs: list[int] = []
        self._browsers: list[str] = []
        self._warned = False

    @property
    def services(self) -> list[MdnsService]:
        return list(self._found.values())

    def _warn(self, what, exc) -> None:
        if not self._warned:
            self._warned = True
            log.info("Avahi unavailable (%s): %s", what, exc)

    def start(self) -> None:
        try:
            self._bus = self._bus_factory()
        except GLib.Error as exc:
            self._warn("bus", exc)
            return
        for stype in self.types:
            self._bus.call(AVAHI, "/", "org.freedesktop.Avahi.Server2", "ServiceBrowserPrepare",
                           GLib.Variant("(iissu)", (-1, PROTO_INET, stype, "local", 0)), GLib.VariantType("(o)"),
                           Gio.DBusCallFlags.NONE, 5000, None, self._prepared, stype)

    def _prepared(self, bus, result, stype) -> None:
        try:
            (path,) = bus.call_finish(result).unpack()
        except GLib.Error as exc:
            self._warn(stype, exc)
            return
        self._browsers.append(path)
        for signal, handler in (("ItemNew", self._item_new), ("ItemRemove", self._item_remove)):
            self._subs.append(bus.signal_subscribe(AVAHI, "org.freedesktop.Avahi.ServiceBrowser", signal, path, None,
                                                   Gio.DBusSignalFlags.NONE, handler))
        bus.call(AVAHI, path, "org.freedesktop.Avahi.ServiceBrowser", "Start", None, None,
                 Gio.DBusCallFlags.NONE, 5000, None, None)

    def _item_new(self, bus, _sender, _path, _iface, _signal, params) -> None:
        iface, proto, name, stype, domain, _flags = params.unpack()
        self._where.setdefault((name, stype), set()).add((iface, proto))  # Ethernet and Wi-Fi each report it
        if (name, stype) in self._found:
            return
        bus.call(AVAHI, "/", "org.freedesktop.Avahi.Server", "ResolveService",
                 GLib.Variant("(iisssiu)", (iface, proto, name, stype, domain, PROTO_INET, 0)), None,
                 Gio.DBusCallFlags.NONE, 5000, None, self._resolved)

    def _resolved(self, bus, result) -> None:
        try:
            svc = parse_resolved(bus.call_finish(result).unpack())
        except (GLib.Error, ValueError) as exc:
            log.debug("Avahi resolve failed: %s", exc)
            return
        key = (svc.name, svc.type)
        if self._found.get(key) != svc:
            self._found[key] = svc
            self.on_change()

    def _item_remove(self, _bus, _sender, _path, _iface, _signal, params) -> None:
        iface, proto, name, stype, _domain, _flags = params.unpack()
        where = self._where.get((name, stype), set())
        where.discard((iface, proto))
        if where:  # still seen on another interface
            return
        self._where.pop((name, stype), None)
        if self._found.pop((name, stype), None) is not None:
            self.on_change()

    def stop(self) -> None:
        if self._bus is None:
            return
        for sub in self._subs:
            self._bus.signal_unsubscribe(sub)
        for path in self._browsers:
            self._bus.call(AVAHI, path, "org.freedesktop.Avahi.ServiceBrowser", "Free", None, None,
                           Gio.DBusCallFlags.NONE, 2000, None, None)
        self._subs, self._browsers = [], []
