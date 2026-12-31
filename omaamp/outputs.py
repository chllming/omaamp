"""This computer's audio outputs (PipeWire), for Spotify Connect's local device.

Moves only the Spotify app's playback stream, so picking "Bluetooth speaker"
in Omaamp does not change the system default for everything else.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass

from . import host


@dataclass
class Sink:
    name: str
    description: str
    kind: str  # bluetooth | airplay | usb | hdmi | other
    index: int
    codec: str = ""  # Bluetooth codec as PipeWire names it (sbc, aac, ldac…), else ""


def _pactl(*args: str):
    try:
        out = subprocess.run(["pactl", "-f", "json", *args], capture_output=True, text=True, timeout=5).stdout
        return json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def bt_cards() -> dict:
    """Bluetooth cards by name (bluez_card.84_17_…), as `pactl -f json list cards` gives them."""
    return {c.get("name", ""): c for c in _pactl("list", "cards") if str(c.get("name", "")).startswith("bluez_card.")}


def _pretty(name: str) -> str:
    """alsa_output.usb-R__DE_VideoMic_GO_II_6AA3C734-00.analog-stereo -> 'R DE VideoMic GO II'."""
    base = name.split(".", 1)[1] if "." in name else name
    base = base.split(".", 1)[0]  # drop the profile (.analog-stereo)
    for prefix in ("usb-", "pci-", "bluez_output.", "raop_sink."):
        if base.startswith(prefix):
            base = base[len(prefix):]
    words = [w for w in base.replace("-", "_").split("_") if w]
    words = [w for w in words if not (len(w) >= 6 and any(c.isdigit() for c in w)) and w not in ("00", "01")]
    return " ".join(words) or name


def sinks() -> list[Sink]:
    if host.MAC:
        from . import macaudio

        return macaudio.sinks()
    found = []
    for s in _pactl("list", "sinks"):
        name = s.get("name") or ""
        props = s.get("properties") or {}
        candidates = [s.get("description"), props.get("device.description"), props.get("device.product.name"),
                      props.get("alsa.card_name"), props.get("device.nick")]
        desc = next((c for c in candidates if c and c != "(null)"), "") or _pretty(name)
        if name.startswith("bluez_"):
            kind = "bluetooth"
        elif name.startswith("raop_") or "raop" in (props.get("factory.name") or ""):
            kind = "airplay"
        elif "hdmi" in name:
            kind = "hdmi"
        elif "usb" in name:
            kind = "usb"
        else:
            kind = "other"
        found.append(Sink(name=name, description=desc, kind=kind, index=int(s.get("index", -1)),
                          codec=str(props.get("api.bluez5.codec") or "")))
    return found


def spotify_inputs(soloist=False) -> list[dict]:
    out = []
    for si in _pactl("list", "sink-inputs"):
        props = si.get("properties") or {}
        who = f"{props.get('application.process.binary', '')} {props.get('application.name', '')}".lower()
        if ("soloist" in who) if soloist else ("spotify" in who and "soloist" not in who):
            out.append(si)
    return out


def spotify_stream_spec(soloist=False) -> str:
    """The Spotify app's stream format as PipeWire reports it ("float32le 2ch 44100Hz"), or ''."""
    inputs = spotify_inputs(soloist)
    return str(inputs[0].get("sample_specification") or "") if inputs else ""


def spotify_sink() -> str:
    """The sink the Spotify app plays to now ('' when it isn't playing locally)."""
    inputs = spotify_inputs()
    if not inputs:
        return ""
    by_index = {s.index: s.name for s in sinks()}
    return by_index.get(inputs[0].get("sink"), "")


def move_spotify(sink_name: str) -> int:
    moved = 0
    for si in spotify_inputs():
        if subprocess.run(["pactl", "move-sink-input", str(si.get("index")), sink_name],
                          capture_output=True, timeout=5).returncode == 0:
            moved += 1
    return moved


def default_sink() -> str:
    if host.MAC:
        from . import macaudio

        return macaudio.default_sink()
    try:
        return subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def airplay_supported() -> bool:
    return any(os.path.exists(os.path.join(d, "libpipewire-module-raop-discover.so"))
               for d in ("/usr/lib/pipewire-0.3", "/usr/lib64/pipewire-0.3"))


def airplay_enabled() -> bool:
    try:
        out = subprocess.run(["pactl", "list", "short", "modules"], capture_output=True, text=True, timeout=5).stdout
        return "raop-discover" in out
    except (OSError, subprocess.SubprocessError):
        return False


def set_airplay(on: bool) -> bool:
    if on:
        return subprocess.run(["pactl", "load-module", "module-raop-discover"], capture_output=True, timeout=5).returncode == 0
    ok = True
    try:
        out = subprocess.run(["pactl", "list", "short", "modules"], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            if "raop-discover" in line:
                ok &= subprocess.run(["pactl", "unload-module", line.split()[0]], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    return ok
