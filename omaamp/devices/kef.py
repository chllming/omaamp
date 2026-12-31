"""KEF W2 speakers (LSX II LT and friends) through pykefcontrol's async client.

State is pushed by the speaker (watch() keeps a long-poll open and reconnects by itself,
yielding None while the speaker is unreachable). Writes go through the same client on
the worker's asyncio loop; nothing here blocks the GTK main loop.
"""

from __future__ import annotations

import asyncio
import logging

from gi.repository import GLib

from . import libs
from .base import SpeakerState
from .driver import AsyncWorker, Backoff, DspControl, Driver

log = logging.getLogger(__name__)
LT_SOURCES = ["wifi", "bluetooth", "tv", "optical", "usb"]
WRITE_CAPS = {"volume", "mute", "source", "power", "dsp"}  # play/pause/skip: Spotify Connect
# The speaker's own room settings, in the order the EQ panel shows them. Subwoofer settings are left out.
TOGGLES = {"desk_mode": ("Desk mode", False), "wall_mode": ("Wall mode", False),
           "phase_correction": ("Phase correction", True), "high_pass_mode": ("High-pass", False)}
STEPS = {"desk_mode_setting": ("Desk mode level", "dB"), "wall_mode_setting": ("Wall mode level", "dB"),
         "treble": ("Treble", "dB"), "balance": ("Balance", ""), "high_pass_freq": ("High-pass frequency", "Hz")}
ORDER = ["desk_mode", "desk_mode_setting", "wall_mode", "wall_mode_setting", "treble", "bass_extension",
         "balance", "phase_correction", "high_pass_mode", "high_pass_freq"]
FALLBACK_RANGES = {"balance": (-30, 30, 1, 0), "desk_mode_setting": (-10, 0, 0.5, -3.0),
                   "wall_mode_setting": (-10, 0, 0.5, 0.0), "treble": (-3, 3, 0.25, 0.0),
                   "high_pass_freq": (50, 120, 5, 95)}


def _plain(v):
    return getattr(v, "value", v)


def _num(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


def _steps(lo, hi, step) -> list:
    n = int(round((hi - lo) / step))
    return [_num(lo + i * step) for i in range(n + 1)]


def _client_factory(host: str):
    lib = libs.load("pykefcontrol")
    if lib is None:
        raise RuntimeError("pykefcontrol is not installed")
    return lib.KefAsyncClient(host)


class KefDriver(Driver):
    def __init__(self, speaker, on_state, client_factory=None, worker: AsyncWorker | None = None,
                 writable: bool = True):
        super().__init__(speaker, on_state)
        self._factory = client_factory or _client_factory
        # pykefcontrol's Source/BassExtension enums; an injected client (tests) takes plain strings
        self._lib = libs.load("pykefcontrol") if client_factory is None else None
        self._worker = worker
        self._own_worker = worker is None
        self.writable = writable
        self._client = None
        self._run_future = None
        self._stopping = False  # set by stop(); start() clears it
        self._profile = None
        self._ranges: dict = {}
        self._write_lock = None  # asyncio.Lock, made on the worker loop: writes reach the speaker in order
        self.state = SpeakerState(reachable=False, note="Connecting…")

    @property
    def caps(self) -> set:
        return set(WRITE_CAPS) if self.writable else set()

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._worker is None:
            self._worker = AsyncWorker("kef")
        self._stopping = False
        self._run_future = self._worker.submit(self._run())

    def stop(self) -> None:
        """Close the client and end the watch on the worker loop, then stop our own worker. Never blocks.

        Returns the shutdown future (None when already stopped)."""
        if self._stopping:
            return None
        self._stopping = True
        worker, run, client = self._worker, self._run_future, self._client
        if worker is None:
            return None

        async def shutdown():
            if client is not None and hasattr(client, "aclose"):
                try:
                    await client.aclose()
                except Exception as exc:  # noqa: BLE001
                    log.debug("KEF close: %s", exc)
            if run is not None:
                run.cancel()
                await asyncio.sleep(0)  # let the cancelled run unwind on this loop

        future = worker.submit(shutdown())
        if self._own_worker:
            self._worker = None
            future.add_done_callback(lambda _f: worker.loop.call_soon_threadsafe(worker.loop.stop))
        return future

    async def _run(self) -> None:
        backoff = Backoff()
        while not self._stopping:
            try:
                async with self._factory(self.speaker.host) as client:
                    self._client = client
                    backoff.reset()
                    await self._load_dsp()
                    async for st in client.watch():  # an unreachable KEF yields None; watch() reconnects itself
                        if self._stopping:
                            return
                        if st is not None and self._profile is None:
                            await self._load_dsp()  # it was off when we started: read the settings now
                        GLib.idle_add(self._emit, self._convert(st))
                    return  # the client was closed
            except asyncio.CancelledError:
                return
            except Exception as exc:  # noqa: BLE001 - unreachable at connect time
                self._client = None
                log.info("KEF %s: %s", self.speaker.host, exc)
                GLib.idle_add(self._emit, SpeakerState(reachable=False, note="Not reachable"))
                await asyncio.sleep(backoff.next())

    async def _load_dsp(self) -> None:
        try:
            self._profile = await self._client.get_eq_profile()
            self._ranges = await self._client.get_eq_ranges()
        except Exception as exc:  # noqa: BLE001 - the settings are optional
            log.info("KEF %s: no EQ profile: %s", self.speaker.host, exc)

    @staticmethod
    def _convert(st) -> SpeakerState:
        if st is None:
            return SpeakerState(reachable=False, note="Not reachable")
        player = getattr(st, "player", None)
        track = getattr(player, "track", None)
        key = f"{track.title or ''}|{track.artist or ''}" if track is not None else ""  # a change → one Connect refresh
        return SpeakerState(reachable=True, volume=st.volume, muted=bool(st.muted),
                            power="on" if st.is_on else "standby", source=str(_plain(st.source) or ""),
                            playing=bool(player is not None and getattr(player, "is_playing", False)),
                            track_uri=key)

    def _emit(self, state: SpeakerState) -> bool:
        self.state = state
        self.on_state(state)
        return GLib.SOURCE_REMOVE

    # ---------------------------------------------------------------- writes
    def _call(self, make_coro, then=None) -> None:
        if not self.writable:
            raise NotImplementedError("this KEF is read-only")
        if self._client is None:
            log.info("KEF %s not connected; dropped a command", self.speaker.host)
            return
        client = self._client

        async def go():
            if self._write_lock is None:
                self._write_lock = asyncio.Lock()
            async with self._write_lock:  # pykefcontrol does not serialise requests
                await make_coro(client)
                if then is not None:
                    await then()

        self._worker.submit(go(), fail=lambda exc: log.info("KEF command failed: %s", exc))

    def set_volume(self, pct: int) -> None:
        pct = max(0, min(100, int(round(pct))))
        self._call(lambda c: c.set_volume(pct))

    def set_mute(self, on: bool) -> None:
        self._call(lambda c: c.set_mute(bool(on)))

    def set_source(self, name: str) -> None:
        lib = self._lib
        source = lib.Source(name) if lib is not None else name
        self._call(lambda c: c.set_source(source))

    def set_power(self, on: bool) -> None:
        self._call((lambda c: c.power_on()) if on else (lambda c: c.power_off()))

    def sources(self) -> list[str]:
        return list(LT_SOURCES)

    # ------------------------------------------------------- sound settings
    def _range(self, key):
        r = self._ranges.get(key)
        if r is not None:
            return r.minimum, r.maximum, r.step, getattr(r, "default", None)
        return FALLBACK_RANGES[key]

    def dsp_controls(self) -> list[DspControl]:
        p = self._profile
        if p is None:
            return []
        out = []
        for key in ORDER:
            if not hasattr(p, key):
                continue
            value = _plain(getattr(p, key))
            if key in TOGGLES:
                label, default = TOGGLES[key]
                out.append(DspControl(key, label, "toggle", [False, True], bool(value), default=default))
            elif key == "bass_extension":
                out.append(DspControl(key, "Bass extension", "steps", ["less", "standard", "extra"], value,
                                      default="standard"))
            else:
                label, unit = STEPS[key]
                lo, hi, step, default = self._range(key)
                out.append(DspControl(key, label, "steps", _steps(lo, hi, step), _num(value), unit=unit,
                                      default=_num(default) if default is not None else None))
        return out

    def set_dsp(self, key: str, value) -> None:
        if key == "bass_extension":
            lib = self._lib
            value = lib.BassExtension(value) if lib is not None else value

        async def reload():
            self._profile = await self._client.get_eq_profile()
            GLib.idle_add(self._emit, self.state)  # tell the panel the settings changed

        self._call(lambda c: c.update_eq_profile(**{key: value}), then=reload)
