"""SpeakerHub: the speaker list plus a driver per KEF or Sonos speaker.

Drivers start lazily (the active speaker, or when the Output panel opens) and
stop when their speaker leaves the network. Without the vendored library a
speaker simply has no driver, and Omaamp keeps Spotify Connect for it.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import replace

from . import host
from .devices import libs
from .devices.base import Speaker, SpeakerState
from .devices.merge import match_connect

log = logging.getLogger(__name__)
LIBRARIES = {"kef": "pykefcontrol", "sonos": "soco"}


def speaker_pref(prefs, speaker_id: str, key: str, default=None):
    """prefs["speakers"][id][key]: per-speaker memory (volume_cap, eq_preset, control_volume)."""
    return ((prefs.get("speakers") or {}).get(speaker_id) or {}).get(key, default)


def set_speaker_pref(prefs, speaker_id: str, key: str, value) -> None:
    """Copy on write, so the shared DEFAULT_PREFS dict is never mutated."""
    allp = dict(prefs.get("speakers") or {})
    mine = dict(allp.get(speaker_id) or {})
    if key == "pinned":
        if value and not mine.get("pinned"):
            mine["pinned_at"] = time.time_ns()
        elif not value:
            mine.pop("pinned_at", None)
    if value is None:
        mine.pop(key, None)
    else:
        mine[key] = value
    if mine:
        allp[speaker_id] = mine
    else:
        allp.pop(speaker_id, None)
    prefs["speakers"] = allp


def speaker_for_sink(speakers: list[Speaker], sink_name: str) -> Speaker | None:
    if not sink_name:
        return None
    return next((sp for sp in speakers if sink_name in
                 (sp.routes.get("local"), sp.routes.get("airplay"))), None)


def display_name(speaker: Speaker, prefs: dict) -> str:
    name = (speaker_pref(prefs, speaker.id, "name") or "").strip()
    if name:
        return name
    if speaker.kind == "computer" and speaker.name.casefold() == host.name().casefold():
        return "This computer"
    return re.sub(r"-[0-9a-f]{6}$", "", speaker.name, flags=re.IGNORECASE) or speaker.name


def resolve_speaker(query: str, speakers: list[Speaker], prefs: dict) -> Speaker | list[Speaker]:
    """Resolve an id, a displayed or real name, then a prefix. Never guess between matches."""
    query = query.strip()
    if not query:
        return []
    key = query.casefold()
    tests = (
        lambda s: s.id == query,
        lambda s: display_name(s, prefs).casefold() == key,
        lambda s: s.name.casefold() == key,
        lambda s: display_name(s, prefs).casefold().startswith(key) or s.name.casefold().startswith(key),
    )
    for test in tests:
        matches = [s for s in speakers if test(s)]
        if matches:
            return matches[0] if len(matches) == 1 else matches
    return []


def visible_rows(rows, prefs: dict, active_id: str, show_hidden: bool = False) -> list:
    """Active first, then pins in pin order, driver speakers, Connect, AirPlay and local outputs."""
    ordered = []
    for row in rows:
        sid = row.speaker_id
        settings = (prefs.get("speakers") or {}).get(sid) or {}
        if sid == active_id:
            group = 0
        elif settings.get("hidden") and not show_hidden:
            continue
        elif settings.get("pinned"):
            group = 1
        elif row.kind in ("kef", "sonos"):
            group = 2 if row.kind == "kef" else 3
        else:
            routes = {route for route, _, _ in row.routes}
            group = 4 if "connect" in routes else 5 if "airplay" in routes else 6
        order = settings.get("pinned_at", 0) if group == 1 else 0
        ordered.append(((group, order, row.name.casefold(), sid), row))
    return [row for _, row in sorted(ordered, key=lambda pair: pair[0])]


def _kef_factory(speaker, on_state):
    from .devices.kef import KefDriver
    return KefDriver(speaker, on_state)


class SpeakerHub:
    def __init__(self, on_change, registry=None, driver_factories=None, prefs=None, on_driver_event=None,
                 on_state=None):
        self.on_change = on_change
        self.on_driver_event = on_driver_event  # (speaker, state): playing or track changed
        self.on_state = on_state  # (speaker, state): every driver update
        self.prefs = prefs if prefs is not None else {}
        if registry is None:
            from .devices.registry import SpeakerRegistry
            registry = SpeakerRegistry(self._speakers_changed)
        self.registry = registry
        self.factories = driver_factories or {"kef": _kef_factory, "sonos": self._sonos_factory}
        self._drivers: dict[str, object] = {}
        self._last: dict[str, tuple] = {}
        self._libs_ok: dict[str, bool] = {}
        self._active_id = ""
        self._attention = False
        self._pending: dict[str, dict[str, tuple[str, float]]] = {}

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.registry.start()

    def stop(self) -> None:
        self.registry.stop()
        for d in self._drivers.values():
            d.stop()
        self._drivers.clear()

    @property
    def speakers(self) -> list[Speaker]:
        return self.registry.speakers

    def _speakers_changed(self, speakers) -> None:
        current = {s.id: s for s in speakers}
        for sid, driver in list(self._drivers.items()):
            sp = current.get(sid)
            if sp and sp.driver == driver.speaker.driver and sp.host == driver.speaker.host:
                driver.speaker = sp
                continue
            self._drivers.pop(sid).stop()
            self._last.pop(sid, None)
            self._pending.pop(sid, None)
            if sp and sp.driver:
                self.driver(sid)
        self.on_change(speakers)

    # -------------------------------------------------------------- drivers
    def library_ok(self, kind: str) -> bool:
        if kind not in self._libs_ok:
            name = LIBRARIES.get(kind)
            self._libs_ok[kind] = bool(name) and libs.load(name) is not None
        return self._libs_ok[kind]

    def _speaker(self, speaker_id: str) -> Speaker | None:
        return next((s for s in self.speakers if s.id == speaker_id), None)

    def driver(self, speaker_id: str, start: bool = True):
        """The speaker's running driver, started on first use; None without a driver or library."""
        if speaker_id in self._drivers or not start:
            return self._drivers.get(speaker_id)
        speaker = self._speaker(speaker_id)
        if speaker is None or not speaker.driver or speaker.driver not in self.factories:
            return None
        if not self.library_ok(speaker.driver):
            return None

        d = None

        def changed(state):
            if d is not None and self._drivers.get(speaker_id) is d:  # ignore a late reply from a replaced driver
                self._state(d.speaker, state)

        try:
            d = self.factories[speaker.driver](speaker, changed)
        except Exception:  # noqa: BLE001 - a driver that cannot start leaves Connect in charge
            log.exception("speaker driver for %s failed to start", speaker.name)
            return None
        d.active = self._attention or speaker.id == self._active_id
        self._drivers[speaker_id] = d
        d.start()
        return d

    def _sonos_factory(self, speaker, on_state):
        from .devices.sonos import SonosDriver
        return SonosDriver(speaker, on_state, control_volume=bool(speaker_pref(self.prefs, speaker.id, "control_volume")))

    def _state(self, speaker: Speaker, state: SpeakerState) -> None:
        if speaker.id in self._pending:
            self.overlay(speaker.id, state)
        if self.on_state:
            self.on_state(speaker, state)
        key = (state.playing, state.track_uri)
        if self._last.get(speaker.id) != key:
            self._last[speaker.id] = key
            if self.on_driver_event:
                self.on_driver_event(speaker, state)

    def pending(self, speaker_id: str, action: str, value) -> None:
        """Show the requested setting while the device catches up. Playback uses actual state."""
        if action == "power":
            value = "on" if value else "standby"
        elif action != "source":
            raise ValueError(action)
        self._pending.setdefault(speaker_id, {})[action] = (value, time.monotonic() + 4)

    def overlay(self, speaker_id: str, state: SpeakerState) -> SpeakerState:
        fields = self._pending.get(speaker_id)
        if not fields:
            return state
        now = time.monotonic()
        for key, (value, expires) in list(fields.items()):
            if now >= expires or getattr(state, key) == value:
                del fields[key]
        if not fields:
            self._pending.pop(speaker_id)
            return state
        return replace(state, **{k: v for k, (v, _) in fields.items()})

    # ---------------------------------------------------- the active device
    def active(self, device_name: str, device_type: str = "", device_id: str = "") -> Speaker | None:
        return match_connect(self.speakers, device_name, device_type, device_id)

    def attention(self, on: bool) -> None:
        """Poll all open drivers at their active rate while the Output panel is visible."""
        self._attention = on
        for sid, driver in self._drivers.items():
            driver.active = on or sid == self._active_id

    def follow(self, device_name: str, device_type: str = "", device_id: str = "") -> None:
        speaker = self.active(device_name, device_type, device_id)
        self._active_id = speaker.id if speaker else ""
        self.attention(self._attention)
        if speaker:
            self.driver(speaker.id)

    def pushing(self, device_name: str, device_type: str = "", device_id: str = "") -> bool:
        speaker = self.active(device_name, device_type, device_id)
        d = self._drivers.get(speaker.id) if speaker else None
        return bool(d is not None and d.state.reachable)
