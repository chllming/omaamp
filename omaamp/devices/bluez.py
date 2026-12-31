"""Bluetooth devices from BlueZ over D-Bus: the device list, and scan, pair, connect, disconnect, trust."""

from __future__ import annotations

import logging

from gi.repository import Gio, GLib

from .base import BtDevice

log = logging.getLogger(__name__)
BLUEZ = "org.bluez"


def parse_device(path: str, ifaces: dict) -> BtDevice | None:
    """One ObjectManager entry -> BtDevice, or None when it is not a device (an adapter, a service)."""
    dev = ifaces.get("org.bluez.Device1")
    if not dev or not dev.get("Address"):
        return None
    battery = (ifaces.get("org.bluez.Battery1") or {}).get("Percentage")
    return BtDevice(address=str(dev["Address"]), name=str(dev.get("Alias") or dev.get("Name") or dev["Address"]),
                    paired=bool(dev.get("Paired")), connected=bool(dev.get("Connected")),
                    trusted=bool(dev.get("Trusted")), battery=int(battery) if battery is not None else None,
                    icon=str(dev.get("Icon") or ""))


class BlueZ:
    def __init__(self, on_change=None, bus_factory=None):
        self.on_change = on_change or (lambda: None)
        self._bus_factory = bus_factory or (lambda: Gio.bus_get_sync(Gio.BusType.SYSTEM, None))
        self._bus = None
        self._subs: list[int] = []
        self.devices: list[BtDevice] = []
        self.adapter = "/org/bluez/hci0"

    def start(self) -> None:
        try:
            self._bus = self._bus_factory()
        except GLib.Error as exc:
            log.info("BlueZ unavailable: %s", exc)
            return
        for iface, signal, ns in (("org.freedesktop.DBus.ObjectManager", "InterfacesAdded", None),
                                  ("org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", None),
                                  # arg0 of PropertiesChanged is the interface name (org.bluez.Device1, …)
                                  ("org.freedesktop.DBus.Properties", "PropertiesChanged", "org.bluez")):
            self._subs.append(self._bus.signal_subscribe(
                BLUEZ, iface, signal, None, ns,
                Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE if ns else Gio.DBusSignalFlags.NONE,
                lambda *_: self.refresh()))
        self.refresh()

    def refresh(self) -> None:
        if self._bus is None:
            return
        self._bus.call(BLUEZ, "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None, None,
                       Gio.DBusCallFlags.NONE, 5000, None, self._got)

    def _got(self, bus, result) -> None:
        try:
            (objects,) = bus.call_finish(result).unpack()
        except GLib.Error as exc:
            log.info("BlueZ GetManagedObjects failed: %s", exc)
            return
        adapters = sorted(p for p, i in objects.items() if "org.bluez.Adapter1" in i)
        if adapters:
            self.adapter = adapters[0]
        devices = sorted((d for p, i in objects.items() if (d := parse_device(p, i))), key=lambda d: d.address)
        if devices != self.devices:
            self.devices = devices
            self.on_change()

    # -------------------------------------------------------------- actions
    def _path(self, address: str) -> str:
        return f"{self.adapter}/dev_{address.upper().replace(':', '_')}"

    def _call(self, path, iface, method, params=None, done=None, fail=None, timeout=25000) -> None:
        if self._bus is None:
            if fail:
                fail("Bluetooth is not available")
            return

        def finished(bus, result, *_):
            try:
                bus.call_finish(result)
            except GLib.Error as exc:
                log.info("BlueZ %s %s: %s", method, path, exc.message)
                if fail:
                    fail(exc.message)
                return
            if done:
                done()
            self.refresh()

        self._bus.call(BLUEZ, path, iface, method, params, None, Gio.DBusCallFlags.NONE, timeout, None, finished)

    def pair(self, address: str, done=None, fail=None) -> None:
        """Pair, then trust (so the speaker may reconnect on its own)."""
        def paired():
            self.trust(address, True)
            if done:
                done()

        self._call(self._path(address), "org.bluez.Device1", "Pair", None, paired,
                   (lambda msg: fail(f"Pairing failed: {msg}")) if fail else None, timeout=60000)

    def connect(self, address: str, done=None, fail=None) -> None:
        self._call(self._path(address), "org.bluez.Device1", "Connect", None, done, fail)

    def disconnect(self, address: str, done=None, fail=None) -> None:
        self._call(self._path(address), "org.bluez.Device1", "Disconnect", None, done, fail)

    def trust(self, address: str, on: bool) -> None:
        self._call(self._path(address), "org.freedesktop.DBus.Properties", "Set",
                   GLib.Variant("(ssv)", ("org.bluez.Device1", "Trusted", GLib.Variant("b", bool(on)))))

    def scan(self, seconds: int = 20) -> None:
        """Look for new speakers for ``seconds``; found ones appear through InterfacesAdded."""
        self._call(self.adapter, "org.bluez.Adapter1", "StartDiscovery")

        def stop():
            self._call(self.adapter, "org.bluez.Adapter1", "StopDiscovery")
            return GLib.SOURCE_REMOVE

        GLib.timeout_add_seconds(seconds, stop)

    def stop(self) -> None:
        if self._bus is not None:
            for sub in self._subs:
                self._bus.signal_unsubscribe(sub)
        self._subs = []
