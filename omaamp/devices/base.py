"""The speaker model every source and driver shares."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Route = Literal["connect", "airplay", "bluetooth", "local"]
Cap = Literal["volume", "mute", "source", "power", "dsp", "transport", "group", "line_in"]


@dataclass(frozen=True)
class MdnsService:
    """One resolved mDNS service (Avahi)."""

    name: str
    type: str
    host: str
    address: str
    port: int
    txt: dict = field(default_factory=dict, hash=False, compare=False)


@dataclass(frozen=True)
class BtDevice:
    """A Bluetooth device BlueZ knows about."""

    address: str
    name: str
    paired: bool
    connected: bool
    trusted: bool
    battery: int | None
    icon: str


@dataclass
class SpeakerState:
    reachable: bool = True
    volume: int | None = None  # 0-100
    muted: bool = False
    power: str = ""  # "on" | "standby" | ""
    source: str = ""
    playing: bool = False
    track_uri: str = ""
    fixed_volume: bool = False
    note: str = ""


@dataclass
class Speaker:
    id: str  # stable: kef:<mac>, sonos:<mac>, raop:<mac>, mdns:<host>, connect:<id>, bt:<addr>, sink:<name>
    name: str
    kind: str  # kef | sonos | airplay | bluetooth | usb | hdmi | tv | computer | phone | speaker
    host: str = ""
    routes: dict = field(default_factory=dict)  # Route -> handle (Connect name, sink name, BT address)
    caps: set = field(default_factory=set)
    state: SpeakerState = field(default_factory=SpeakerState)
    driver: str = ""  # "kef" | "sonos" | ""
    connect_id: str = ""  # real Spotify id, independent of the display name and speaker id
    connect_type: str = ""
    ambiguous: bool = False  # name and type cannot confidently identify a physical speaker
