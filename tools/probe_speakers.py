#!/usr/bin/env python3
"""Probe the speakers on this LAN and record sanitised fixtures for the tests.

    PYTHONPATH=vendor python3 tools/probe_speakers.py --read [--watch 60] [--out tests/fixtures/speakers]

--read never changes anything on a speaker: it reads KEF state and EQ, follows KEF
events, reads Sonos state and follows its events, and dumps Avahi services, BlueZ
objects and PipeWire sinks. Audible probes are separate (--audible ...) and are
run only with the user's go-ahead.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import enum
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

SENSITIVE = re.compile(r"serial|token|uuid|password|psk|ssid|secret|cookie|household|^(pk|psi|pi|p?s?gid|tsid|fex|hhid|deviceid)$", re.I)


def plain(value):
    """Dataclasses, enums and datetimes -> JSON-able values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [plain(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def sanitise(value):
    if isinstance(value, dict):
        return {k: ("<redacted>" if SENSITIVE.search(k) else sanitise(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitise(v) for v in value]
    return value


def save(out: Path, name: str, data) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps(sanitise(plain(data)), indent=1, ensure_ascii=False) + "\n")
    print(f"  wrote {name} ({len(json.dumps(plain(data)))} bytes)")


# ------------------------------------------------------------------ discovery
def avahi_services() -> list[dict]:
    out = subprocess.run(["avahi-browse", "-aprtk"], capture_output=True, text=True, timeout=15).stdout
    found = []
    for line in out.splitlines():
        f = line.split(";")
        if f[0] != "=" or len(f) < 10:
            continue
        txt = {}
        for part in re.findall(r'"((?:[^"\\]|\\.)*)"', f[9]):
            k, _, v = part.partition("=")
            txt[k] = v
        found.append(dict(interface=f[1], protocol=f[2], name=avahi_unescape(f[3]), type=f[4], domain=f[5],
                          host=f[6], address=f[7], port=int(f[8]), txt=txt))
    keep = ("_kef-info._tcp", "_sonos._tcp", "_raop._tcp", "_spotify-connect._tcp", "_airplay._tcp")
    seen, unique = set(), []
    for s in found:  # one record per service, not one per network interface
        if s["type"] in keep and s["protocol"] == "IPv4" and (s["name"], s["type"]) not in seen:
            seen.add((s["name"], s["type"]))
            unique.append(s)
    return unique


def avahi_unescape(s: str) -> str:
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), s).encode("latin-1", "replace").decode("utf-8", "replace")


def bluez_objects():
    out = subprocess.run(["busctl", "--system", "--json=short", "call", "org.bluez", "/",
                          "org.freedesktop.DBus.ObjectManager", "GetManagedObjects"],
                         capture_output=True, text=True, timeout=10).stdout
    return json.loads(out or "{}")


def pactl_sinks():
    out = subprocess.run(["pactl", "-f", "json", "list", "sinks"], capture_output=True, text=True, timeout=10).stdout
    return json.loads(out or "[]")


# ------------------------------------------------------------------------ KEF
async def kef_read(host: str, watch_s: float, out: Path) -> None:
    from pykefcontrol import KefAsyncClient

    async with KefAsyncClient(host) as kef:
        state = await kef.get_state()
        info = await kef.get_device_info()
        save(out, "kef_state.json", {"state": state, "device": info, "source_options": [s.value for s in __import__("pykefcontrol").Source]})
        profile = await kef.get_eq_profile()
        ranges = await kef.get_eq_ranges()
        try:
            desc = await kef.get_eq_descriptors()
        except Exception as exc:  # noqa: BLE001
            desc = {"error": repr(exc)}
        save(out, "kef_dsp.json", {"profile": profile, "ranges": ranges, "descriptors": desc})
        events = []
        print(f"  following KEF events for {watch_s:.0f} s (change the volume on the speaker now if you can)")

        async def follow():
            async for st in kef.watch():
                events.append({"t": round(time.monotonic() - t0, 2), "state": st})
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(follow(), watch_s)
        except TimeoutError:
            pass
        save(out, "kef_events.json", events)


# ---------------------------------------------------------------------- Sonos
def sonos_read(ip: str, watch_s: float, out: Path) -> None:
    import soco

    dev = soco.SoCo(ip)
    info = dev.get_speaker_info()
    state = {
        "player_name": dev.player_name, "volume": dev.volume, "mute": dev.mute, "bass": dev.bass,
        "treble": dev.treble, "loudness": dev.loudness, "balance": dev.balance,
        "fixed_volume": dev.fixed_volume, "supports_fixed_volume": getattr(dev, "supports_fixed_volume", None),
        "is_playing_line_in": dev.is_playing_line_in, "transport": dev.get_current_transport_info(),
        "track": dev.get_current_track_info(), "group": [m.player_name for m in dev.group.members] if dev.group else [],
        "speaker_info": {k: v for k, v in info.items() if k in ("zone_name", "model_name", "model_number", "software_version", "hardware_version", "display_version")},
    }
    save(out, "sonos_state.json", state)
    subs = [dev.renderingControl.subscribe(), dev.avTransport.subscribe()]
    events = []
    t0 = time.monotonic()
    print(f"  following Sonos events for {watch_s:.0f} s")
    while time.monotonic() - t0 < watch_s:
        for sub in subs:
            try:
                ev = sub.events.get(timeout=0.5)
            except Exception:  # noqa: BLE001 - queue.Empty
                continue
            events.append({"t": round(time.monotonic() - t0, 2), "service": ev.service.service_type,
                           "variables": {k: (v if isinstance(v, (str, int, float, bool, dict, list)) or v is None else str(v))
                                         for k, v in ev.variables.items()}})
    for sub in subs:
        try:
            sub.unsubscribe()
        except Exception:  # noqa: BLE001
            pass
    soco.events.event_listener.stop()
    save(out, "sonos_events.json", events)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--watch", type=float, default=60.0)
    ap.add_argument("--kef", default="")
    ap.add_argument("--sonos", default="")
    ap.add_argument("--out", default="tests/fixtures/speakers")
    a = ap.parse_args(argv)
    if not a.read:
        ap.error("only --read is implemented; audible probes are run by hand with the user's go-ahead")
    out = Path(a.out)
    print("discovery")
    services = avahi_services()
    save(out, "avahi_services.json", services)
    save(out, "bluez_objects.json", bluez_objects())
    save(out, "pactl_sinks.json", pactl_sinks())
    kef = a.kef or next((s["address"] for s in services if s["type"] == "_kef-info._tcp"), "")
    sonos = a.sonos or next((s["address"] for s in services if s["type"] == "_sonos._tcp"), "")
    if kef:
        print(f"KEF {kef}")
        asyncio.run(kef_read(kef, a.watch, out))
    if sonos:
        print(f"Sonos {sonos}")
        sonos_read(sonos, a.watch, out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
