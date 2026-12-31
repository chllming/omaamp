"""The scene hears the room: a microphone stands in when a speaker streams the music by itself.

Sound is analyzed in memory and thrown away: nothing is written, kept or sent. The microphone is open only
while Omaamp is on screen and music plays on another device, and only after the user said yes.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from .analyzer import FLOOR_DB, HOP, RATE, Analyzer

FPS = RATE / HOP
WINDOW_S = 6.0  # what "is there music?" looks back on
FIRST_S = 2.5  # the first answer comes after this long
HOLD_S = 12.0  # a quiet passage is still music
JUDGE_S = 0.5
MOVES_DB = 10.0  # a band of steady noise swings by 2-7 dB, music by 10-40
BASS_DB = 15.0  # a voice's lowest band lies further than this below its loudest one
BEAT = 0.4  # how much a rhythm repeats itself, 0..1; chance reaches about 0.25 in six seconds
DEAD_S = 3.0  # digital silence this long: a camera that sleeps, or a muted microphone
EDGES = (40, 85, 250, 900, 2800, 9000)  # the lowest band lies below most voices


@dataclass(frozen=True)
class Mic:
    name: str
    description: str


def mics() -> list[Mic]:
    """Microphones that can be opened without side effects, the default one first.

    Bluetooth headsets are left out: opening their microphone switches the music to telephone quality.
    """
    from . import host, outputs

    if host.MAC:
        from . import macaudio

        return macaudio.mics()
    default = (outputs._pactl("info") or {}).get("default_source_name") or ""
    found = []
    for s in outputs._pactl("list", "sources"):
        name, props = s.get("name") or "", s.get("properties") or {}
        if (name.endswith(".monitor") or props.get("device.class") == "monitor" or s.get("mute")
                or name.startswith(("bluez_", "omaamp_")) or props.get("device.api") == "bluez5"):
            continue
        found.append(Mic(name, s.get("description") or name))
    return sorted(found, key=lambda m: m.name != default)


def choose(found: list[Mic], wanted: str = "", dead=()) -> Mic | None:
    """The user's choice if it is there; else the first that is not known to be silent."""
    for mic in found:
        if mic.name == wanted:
            return mic
    return next((m for m in found if m.name not in dead), None)


def beat_strength(onsets: np.ndarray) -> float:
    """How strongly the onsets repeat at a tempo of 60 to 180 beats a minute."""
    o = onsets - onsets.mean()
    power = float(o @ o)
    if power < 1e-9:
        return 0.0
    lags = range(int(FPS * 60 / 180), min(len(o) // 2, int(FPS * 60 / 60)) + 1)
    return max((float(o[k:] @ o[:-k]) / power * len(o) / (len(o) - k) for k in lags), default=0.0)


def is_music(bands: np.ndarray) -> bool:
    """frames x bands in dB: something with a real, moving low end, or with a beat."""
    loud = np.percentile(bands, 90, axis=0)
    swing = loud - np.percentile(bands, 20, axis=0)
    if swing[0] > MOVES_DB and loud[0] > loud.max() - BASS_DB:
        return True
    rises = np.maximum(0, np.diff(bands, axis=0)).mean(1)
    return bool(swing.max() > MOVES_DB - 3) and beat_strength(rises) > BEAT


class Room(Analyzer):
    """The analyzer on a microphone: takes the room's own noise out, and says when it hears music."""

    def __init__(self, points: int = 160):
        super().__init__(points)
        self._slices = [slice(*np.searchsorted(self.freqs, (a, b))) for a, b in zip(EDGES[:-1], EDGES[1:])]
        x = np.log10(self.freqs)  # beats and bass count more than the range of voices and keyboards
        self._lean = 5.0 * np.clip((2.35 - x) / 0.35, 0, 1) - 5.0 * np.exp(-((x - 3.1) / 0.35) ** 2)
        self.reset()

    def reset(self) -> None:
        self._soft = self._floor = None
        self._seen: deque = deque(maxlen=int(WINDOW_S * FPS))
        self._judged = self._sound_at = 0.0
        self._music_at = -1e9
        self._opened = None

    def capture_props(self) -> str:
        return '{ node.name = omaamp_room media.name = "Omaamp listens for the beat" }'

    def start(self, target: str) -> None:
        if not (self.running and target == self._target):
            self.reset()
        super().start(target)

    def refine(self, spec: np.ndarray, now: float, dt: float) -> np.ndarray:
        if self._opened is None:
            self._opened = self._sound_at = now
            self._soft, self._floor = spec.copy(), spec.copy()
        if self.peak_dbfs > -95.0:
            self._sound_at = now
        self._soft += (spec - self._soft) * (1 - np.exp(-dt * 6))
        self._floor = np.minimum(self._floor + 1.5 * dt, self._soft)
        self._seen.append([float(spec[s].mean()) for s in self._slices])
        if now - self._judged > JUDGE_S and len(self._seen) >= FIRST_S * FPS:
            self._judged = now
            if is_music(np.array(self._seen)):
                self._music_at = now
        # what barely stands out from the room is pushed down, so silence between beats looks like silence
        return np.maximum(FLOOR_DB, spec - 2.0 * np.clip(self._floor + 8 - spec, 0, 12) + self._lean)

    def dead(self, now: float | None = None) -> bool:
        """Open for a while, and not even noise comes in."""
        now = time.monotonic() if now is None else now
        return self.running and self._opened is not None and now - self._sound_at > DEAD_S

    def hears_music(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return self.fresh() and now - self._music_at < HOLD_S
