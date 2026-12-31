"""The live speaker list: Avahi + BlueZ + Spotify Connect devices + PipeWire sinks, merged and debounced."""

from __future__ import annotations

from gi.repository import GLib

from .. import host
from .avahi import TYPES, AvahiBrowser
from .bluez import BlueZ
from .merge import merge


def _signature(speakers) -> tuple:
    return tuple(sorted((s.id, s.name, s.kind, s.host, tuple(sorted(s.routes.items())), s.driver,
                         s.connect_id, s.connect_type, s.ambiguous) for s in speakers))


def _browser(on_change):
    if host.MAC:
        from .bonjour import BonjourBrowser

        return BonjourBrowser(TYPES, on_change)
    return AvahiBrowser(TYPES, on_change)


def _bluetooth(on_change):
    if host.MAC:
        from ..macaudio import MacBluetooth

        return MacBluetooth(on_change)
    return BlueZ(on_change)


class SpeakerRegistry:
    def __init__(self, on_change, avahi=None, bluez=None, debounce_ms: int = 300):
        self.on_change = on_change
        self.avahi = avahi if avahi is not None else _browser(self._changed)
        self.bluez = bluez if bluez is not None else _bluetooth(self._changed)
        self.debounce_ms = debounce_ms
        self.speakers: list = []
        self._connect: list[dict] = []
        self._sinks: list = []
        self._timer = 0
        self._sig: tuple | None = None

    def start(self) -> None:
        self.avahi.start()
        self.bluez.start()
        self._changed()

    def stop(self) -> None:
        self.avahi.stop()
        self.bluez.stop()
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def update_connect(self, devices: list[dict]) -> None:
        self._connect = list(devices)
        self._changed()

    def update_sinks(self, sinks: list) -> None:
        self._sinks = list(sinks)
        self._changed()

    def _changed(self) -> None:
        if not self._timer:
            self._timer = GLib.timeout_add(self.debounce_ms, self._remerge)

    def _remerge(self) -> bool:
        self._timer = 0
        speakers = merge(self.avahi.services, self._connect, self._sinks, self.bluez.devices)
        if host.MAC:  # only macOS itself can connect an AirPlay speaker: until it has, there is no way in from here
            for s in speakers:
                if not s.routes.get("airplay"):
                    s.routes.pop("airplay", None)
            speakers = [s for s in speakers if s.routes or s.driver]
        sig = _signature(speakers)
        if sig != self._sig:
            self._sig = sig
            self.speakers = speakers
            self.on_change(speakers)
        return GLib.SOURCE_REMOVE
