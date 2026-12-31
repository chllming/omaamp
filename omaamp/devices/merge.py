"""Merge mDNS services, Spotify Connect devices, PipeWire sinks and BlueZ devices into speakers.

mDNS records are grouped by host: a KEF announces _kef-info, _raop, _airplay and
_spotify-connect from one host, a Sonos _sonos, _raop, _airplay and _spotify-connect.
The human name comes from _airplay, or the part after "@" in _raop / _sonos
("8417151A2B3C@LSX II LT-1a2b3c"); the MAC from the part before it.
"""

from __future__ import annotations

import re
from collections import defaultdict

from .. import host
from .base import BtDevice, MdnsService, Speaker

KEF_TYPE, SONOS_TYPE = "_kef-info._tcp", "_sonos._tcp"
RAOP_TYPE, AIRPLAY_TYPE, CONNECT_TYPE = "_raop._tcp", "_airplay._tcp", "_spotify-connect._tcp"
_MAC_AT = re.compile(r"^([0-9A-Fa-f]{12})@(.+)$")
_RINCON_AT = re.compile(r"^RINCON_([0-9A-Fa-f]{12})\w*@(.+)$")
DRIVER_CAPS = {
    "kef": {"volume", "mute", "source", "power", "dsp"},
    "sonos": {"volume", "mute", "source", "dsp", "transport", "group", "line_in"},
}
CONNECT_KINDS = {"Computer": "computer", "Smartphone": "phone", "Tablet": "phone", "TV": "tv",
                 "CastVideo": "tv", "STB": "tv"}


def _key(name: str) -> str:
    return " ".join((name or "").casefold().split())


def _group_mdns(services: list[MdnsService]) -> list[Speaker]:
    hosts: dict[str, list[MdnsService]] = {}
    for s in services:
        hosts.setdefault(s.host.lower(), []).append(s)
    speakers = []
    for where, group in hosts.items():
        types = {s.type for s in group}
        mac, name = "", ""
        for s in group:
            m = (_RINCON_AT if s.type == SONOS_TYPE else _MAC_AT).match(s.name)
            if m and s.type in (RAOP_TYPE, SONOS_TYPE, KEF_TYPE):
                mac = mac or m.group(1).lower()
                if s.type != KEF_TYPE:  # _kef-info carries the model ("LSXIILT"), not the name
                    name = name or m.group(2)
        airplay = next((s.name for s in group if s.type == AIRPLAY_TYPE), "")
        name = airplay or name
        if not name:
            continue  # e.g. a bare _spotify-connect record with an opaque id: the Web API names it
        kind = "kef" if KEF_TYPE in types else "sonos" if SONOS_TYPE in types else "airplay"
        sid = f"{kind}:{mac}" if kind != "airplay" and mac else (f"raop:{mac}" if mac else f"mdns:{where.removesuffix('.local')}")
        routes = {}
        if AIRPLAY_TYPE in types or RAOP_TYPE in types:
            routes["airplay"] = ""  # routable once PipeWire offers its raop sink
        sp = Speaker(id=sid, name=name, kind=kind, host=group[0].address, routes=routes,
                     driver=kind if kind in DRIVER_CAPS else "")
        sp.caps = set(DRIVER_CAPS.get(sp.driver, ()))
        speakers.append(sp)
    return speakers


def _compatible(sp: Speaker, device_type: str) -> bool:
    if not device_type:
        return True
    if sp.connect_type:
        return device_type.casefold() == sp.connect_type.casefold()
    if sp.kind in DRIVER_CAPS or sp.kind == "speaker":
        return device_type.casefold() in ("speaker", "avr", "audiodongle", "castaudio")
    return sp.kind == "airplay" or CONNECT_KINDS.get(device_type) == sp.kind


def _merge_connect(speakers: list[Speaker], connect: list[dict]) -> dict[str, list[Speaker]]:
    """Only join a physical speaker and a Connect record when both matches are unique."""
    by_name = defaultdict(list)
    for sp in speakers:
        by_name[_key(sp.name)].append(sp)
    groups = defaultdict(list)
    local = _key(host.name())
    seen = set()
    for dev in sorted(connect, key=lambda d: not d.get("is_active")):
        name, cid = _key(dev.get("name")), dev.get("id")
        if not name or (cid and cid in seen):
            continue
        if cid:
            seen.add(cid)
        if name == local and dev.get("type") == "Computer" and any(
                other.get("type") == "Computer" for other in groups[name]):
            continue  # desktop and Soloist are alternative local backends
        groups[name].append(dev)

    for name in dict.fromkeys((*by_name, *groups)):
        physical, devices = list(by_name[name]), groups[name]
        candidates = [[sp for sp in physical if _compatible(sp, d.get("type"))] for d in devices]
        for sp in physical:
            if len(physical) > 1 or sum(sp in group for group in candidates) > 1:
                sp.ambiguous = True
                sp.driver, sp.caps = "", set()
        for i, (dev, matches) in enumerate(zip(devices, candidates)):
            dtype, cid = dev.get("type") or "", dev.get("id") or ""
            if len(matches) == 1 and not matches[0].ambiguous:
                sp = matches[0]
            else:
                kind = CONNECT_KINDS.get(dtype, "speaker")
                # Keep the stable 0.8 preference key for unique names. Dispatch
                # always uses connect_id, which Spotify can change independently.
                key = name if len(devices) == 1 else cid or name
                if not cid and len(devices) > 1:
                    key = f"{name}:{i}"
                sp = Speaker(id=f"connect:{key}", name=dev["name"], kind=kind)
                sp.ambiguous = bool(matches) or sum(d.get("type") == dev.get("type") for d in devices) > 1
                speakers.append(sp)
                by_name[name].append(sp)
            sp.connect_id, sp.connect_type = cid, dtype
            sp.routes["connect"] = dev["name"]
    return by_name


def merge(mdns: list[MdnsService], connect: list[dict], sinks: list, bt: list[BtDevice]) -> list[Speaker]:
    speakers = _group_mdns(mdns)
    by_name = _merge_connect(speakers, connect)

    bt_by_addr = {d.address.upper(): d for d in bt}
    bt_sinks = {}
    for sink in sinks:
        if sink.name.startswith("omaamp_"):
            continue
        if sink.kind == "bluetooth" and sink.name.startswith("bluez_output."):
            addr = sink.name.split(".")[1].replace("_", ":").upper()
            bt_sinks[addr] = sink
            continue
        if sink.kind == "airplay":
            matches = by_name.get(_key(sink.description), [])
            if len(matches) == 1:
                matches[0].routes["airplay"] = sink.name
                continue
        speakers.append(Speaker(id=f"sink:{sink.name}", name=sink.description, kind=sink.kind
                                if sink.kind in ("usb", "hdmi") else "speaker", routes={"local": sink.name}))
    for addr in sorted(set(bt_by_addr) | set(bt_sinks)):
        dev, sink = bt_by_addr.get(addr), bt_sinks.get(addr)
        if dev is not None and sink is None and not (dev.icon or "").startswith("audio"):
            continue  # mice, keyboards, phones: not speakers
        same = by_name.get(_key(dev.name if dev else sink.description), [])
        if len(same) == 1 and "bluetooth" not in same[0].routes:
            same[0].routes["bluetooth"] = dev.address if dev else addr  # the KEF over Bluetooth: one card
            if sink is not None:
                same[0].routes["local"] = sink.name
            continue
        routes = {"bluetooth": dev.address if dev else addr}
        if sink is not None:
            routes["local"] = sink.name
        speakers.append(Speaker(id=f"bt:{addr.lower()}", name=(dev.name if dev else sink.description),
                                kind="bluetooth", routes=routes))
    return speakers


def match_connect(speakers: list[Speaker], device_name: str, device_type: str = "",
                  device_id: str = "") -> Speaker | None:
    """An id always wins. Never fall back from an unknown id to a namesake."""
    if device_id:
        found = [s for s in speakers if s.connect_id == device_id]
    else:
        key = _key(device_name)
        if not key:
            return None
        found = [s for s in speakers if _compatible(s, device_type) and
                 (_key(s.routes.get("connect", "")) == key or (s.driver and _key(s.name) == key))]
        if any(s.ambiguous for s in found):
            return None
    return found[0] if len(found) == 1 else None
