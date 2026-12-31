"""Sonos speakers through SoCo. A Port is a bridge into a hi-fi amplifier.

The firewall blocks UPnP event callbacks, so state is polled over the LAN (every 2 s while
it is the active speaker or the Output panel is open, 15 s otherwise). LAN calls cost no
Spotify quota. Volume, mute and tone stay with the amplifier unless the user asks Omaamp
to control them and the Port's line-out is Variable.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib

from . import libs
from .base import SpeakerState
from .driver import Backoff, DspControl, Driver

log = logging.getLogger(__name__)
AMP_NOTE = "Volume on your amplifier"
BASE_CAPS = {"transport", "group", "line_in", "source"}
VOLUME_CAPS = {"volume", "mute", "dsp"}
ACTIVE_S, IDLE_S = 2.0, 15.0


def _soco_factory(ip: str):
    lib = libs.load("soco")
    if lib is None:
        raise RuntimeError("SoCo is not installed")
    lib.config.REQUEST_TIMEOUT = 3.0
    return lib.SoCo(ip)


def _share_link_factory(dev):
    libs.load("soco")
    from soco.plugins.sharelink import ShareLinkPlugin  # vendored; load() put it on sys.path
    return ShareLinkPlugin(dev)


class SonosDriver(Driver):
    def __init__(self, speaker, on_state, soco_factory=None, share_link_factory=None, control_volume: bool = False,
                 autopoll: bool = True):
        super().__init__(speaker, on_state)
        self._soco_factory = soco_factory or _soco_factory
        self._share_factory = share_link_factory or _share_link_factory
        self.control_volume = control_volume
        self.autopoll = autopoll
        self._active = False
        self.state = SpeakerState(reachable=False, note="Connecting…")
        self.last_delay_history: list[float] = []
        self._dev = None
        self._pool: ThreadPoolExecutor | None = None
        self._timer = 0
        self._backoff = Backoff()
        self._raw: dict = {}

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="omaamp-sonos")
        if self.autopoll:
            self.poll_now()

    def stop(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    @property
    def active(self) -> bool:
        return self._active

    @active.setter
    def active(self, on: bool) -> None:
        if on == self._active:
            return
        self._active = on
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = GLib.timeout_add(int(self.interval() * 1000), self._tick)

    def interval(self) -> float:
        return ACTIVE_S if self.active else IDLE_S

    @property
    def volume_controlled(self) -> bool:
        return self.control_volume and not self._raw.get("fixed_volume", True)

    @property
    def volume_elsewhere(self) -> bool:
        return not self.volume_controlled

    @property
    def caps(self) -> set:
        return BASE_CAPS | (VOLUME_CAPS if self.volume_controlled else set())

    # --------------------------------------------------------------- polling
    def _device(self):
        if self._dev is None:
            self._dev = self._soco_factory(self.speaker.host)
        return self._dev

    def _run(self, work, done=None) -> None:
        """Run blocking SoCo calls on our thread; ``done(result_or_exc, ok)`` runs on the main loop."""
        if self._pool is None:
            return

        def finished(fut):
            try:
                value, ok = fut.result(), True
            except Exception as exc:  # noqa: BLE001
                value, ok = exc, False
            if done is not None:
                GLib.idle_add(lambda: (done(value, ok), GLib.SOURCE_REMOVE)[1])
            elif not ok:
                log.info("Sonos %s: %s", self.speaker.host, value)

        try:
            self._pool.submit(work).add_done_callback(finished)
        except RuntimeError:  # shut down
            pass

    def poll_now(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

        def read():
            dev = self._device()
            transport = dev.get_current_transport_info()
            track = dev.get_current_track_info()
            return {"transport": transport, "track": track, "volume": dev.volume, "mute": dev.mute,
                    "fixed_volume": bool(dev.fixed_volume), "line_in": bool(dev.is_playing_line_in),
                    "bass": dev.bass, "treble": dev.treble, "loudness": bool(dev.loudness)}

        self._run(read, self._polled)

    def _polled(self, value, ok) -> None:
        if ok:
            self._backoff.reset()
            self._raw = value
            delay = self.interval()
            state = SpeakerState(
                reachable=True, volume=value["volume"], muted=bool(value["mute"]), power="on",
                source="line_in" if value["line_in"] else "network",
                playing=value["transport"].get("current_transport_state") == "PLAYING",
                track_uri=value["track"].get("uri", "") or "", fixed_volume=value["fixed_volume"],
                note="" if self.volume_controlled else AMP_NOTE)
        else:
            log.info("Sonos %s: %s", self.speaker.host, value)
            self._dev = None
            delay = self._backoff.next()
            state = SpeakerState(reachable=False, note="Not reachable")
        self.last_delay_history.append(delay)
        self.state = state
        self.on_state(state)
        if self.autopoll and self._pool is not None:
            if self._timer:  # a command's read and a timed read overlapped: keep one polling chain
                GLib.source_remove(self._timer)
            self._timer = GLib.timeout_add(int(delay * 1000), self._tick)

    def _tick(self) -> bool:
        self._timer = 0
        self.poll_now()
        return GLib.SOURCE_REMOVE

    # -------------------------------------------------------------- commands
    def _command(self, fn) -> None:
        self._run(lambda: fn(self._device()), lambda _v, _ok: self.poll_now())

    def play(self) -> None:
        self._command(lambda d: d.play())

    def pause(self) -> None:
        self._command(lambda d: d.pause())

    def next(self) -> None:
        self._command(lambda d: d.next())

    def previous(self) -> None:
        self._command(lambda d: d.previous())

    def play_spotify(self, uri: str) -> None:
        """Queue a Spotify link on the Sonos (its linked account plays it) and start it."""
        def go(d):
            pos = int(self._share_factory(d).add_share_link_to_queue(uri))
            d.play_from_queue(pos - 1)
        self._command(go)

    def sources(self) -> list[str]:
        return ["network", "line_in"]

    def set_source(self, name: str) -> None:
        if name != "line_in":
            raise NotImplementedError("pick music in Omaamp to play on the Sonos")
        self._command(lambda d: d.switch_to_line_in())

    def set_volume(self, pct: int) -> None:
        if "volume" not in self.caps:
            raise NotImplementedError(AMP_NOTE)
        pct = max(0, min(100, int(round(pct))))
        self._command(lambda d: setattr(d, "volume", pct))

    def set_mute(self, on: bool) -> None:
        if "mute" not in self.caps:
            raise NotImplementedError(AMP_NOTE)
        self._command(lambda d: setattr(d, "mute", bool(on)))

    def dsp_controls(self) -> list[DspControl]:
        if "dsp" not in self.caps or not self._raw:
            return []
        steps = list(range(-10, 11))
        return [DspControl("bass", "Bass", "steps", steps, int(self._raw["bass"]), default=0),
                DspControl("treble", "Treble", "steps", steps, int(self._raw["treble"]), default=0),
                DspControl("loudness", "Loudness", "toggle", [False, True], self._raw["loudness"], default=True)]

    def set_dsp(self, key: str, value) -> None:
        if "dsp" not in self.caps or key not in ("bass", "treble", "loudness"):
            raise NotImplementedError(AMP_NOTE)
        self._command(lambda d: setattr(d, key, value))
