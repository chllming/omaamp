"""Bluetooth decisions for local playback, kept pure so they can be tested: codecs from the
PipeWire card, following the preferred speaker when it connects, pausing when it drops."""

from __future__ import annotations

import subprocess

A2DP = "a2dp-sink"


def sink_address(sink_name: str) -> str:
    """bluez_output.84_17_15_11_22_33.1 -> 84:17:15:11:22:33; "" for any other sink."""
    if not sink_name.startswith("bluez_output."):
        return ""
    return sink_name.split(".")[1].replace("_", ":").upper()


def bt_codecs(card: dict) -> tuple[list[str], str]:
    """(available A2DP codecs, the active one) from a `pactl -f json list cards` entry."""
    def codec(profile: str) -> str:
        return "sbc" if profile == A2DP else profile[len(A2DP) + 1:]

    found = [codec(name) for name, p in (card.get("profiles") or {}).items()
             if (name == A2DP or name.startswith(A2DP + "-")) and p.get("available", True)]
    active = card.get("active_profile") or ""
    return found, codec(active) if active == A2DP or active.startswith(A2DP + "-") else ""


def set_codec(card_name: str, codec: str) -> bool:
    """Switch the speaker's A2DP codec (the stream keeps playing; PipeWire reconnects it)."""
    try:
        res = subprocess.run(["pactl", "set-card-profile", card_name, f"{A2DP}-{codec}"], capture_output=True,
                             timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0


def drop_should_pause(before, after, local_sink: str, playing_here: bool) -> bool:
    """The Bluetooth speaker this computer plays to went away while music played."""
    if not playing_here or not sink_address(local_sink):
        return False
    return local_sink in {s.name for s in before} and local_sink not in {s.name for s in after}


def follow_sink(before, after, prefs):
    """The preferred Bluetooth speaker's output just appeared and "follow" is on: move the music there."""
    want = (prefs.get("bt_preferred") or "").upper()
    if not prefs.get("bt_follow") or not want:
        return None
    old = {s.name for s in before}
    return next((s for s in after if s.name not in old and sink_address(s.name) == want), None)


def reconnect_target(devices, prefs) -> str | None:
    """At start: the preferred speaker's address when it is paired but not connected."""
    want = (prefs.get("bt_preferred") or "").upper()
    dev = next((d for d in devices if d.address.upper() == want), None) if want else None
    return dev.address if dev is not None and dev.paired and not dev.connected else None
