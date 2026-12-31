"""The signal path readout: where the music comes from and what it passes through.

Replaces the main window's kbps, kHz and MONO/STEREO lights, which were dead in
Spotify Connect mode: Omaamp cannot know the bitrate a Connect device streams,
but it can say honestly where the sound goes and, when this computer plays,
the stream's real sample rate and channel count as PipeWire reports them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SPEC = re.compile(r"(\d+)ch\s+(\d+)Hz")


@dataclass
class SignalPath:
    hops: list[str] = field(default_factory=list)
    rate_khz: float | None = None
    channels: int | None = None

    @property
    def text(self) -> str:
        return " → ".join(self.hops)


def parse_spec(spec: str) -> tuple[float | None, int | None]:
    """PipeWire's sample specification ("float32le 2ch 44100Hz") -> (44.1, 2)."""
    match = _SPEC.search(spec or "")
    if not match:
        return None, None
    return int(match.group(2)) / 1000.0, int(match.group(1))


def describe(mode: str, target: str, eq_on: bool, codec: str, spec: str) -> SignalPath:
    """``mode`` is the app's eq_mode(): local, remote, speaker, engine, plain or none."""
    if mode == "local":
        hops = ["Spotify app"]
        if eq_on:
            hops.append("EQ")
        if target:
            hops.append(f"{target} · {codec.upper()}" if codec else target)
        rate, channels = parse_spec(spec)
        return SignalPath(hops, rate, channels)
    if mode in ("remote", "speaker"):
        return SignalPath(["Spotify Connect", target or "another device"])
    if mode == "plain":
        return SignalPath(["Spotify app", target] if target else [])
    if mode == "engine":
        return SignalPath(["Omaamp engine"], 44.1, 2)
    return SignalPath()
