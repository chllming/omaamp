#!/usr/bin/env python3
"""Read sanitised events from a running Soloist. Use --play only with permission."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.backends.soloist import endpoint, local_session  # noqa: E402
from omaamp.paths import DATA_HOME  # noqa: E402

SNAPSHOTS = {"auth_state": "auth", "playback_state": "state", "queue_changed": "queue"}
FIELDS = set("""
    type logged_in is_active device_name status item context position position_ms timestamp_ms speed
    volume options shuffle repeat playback_speed available_actions seek seek_forward seek_backward
    step_ms pause play skip_next skip_prev add_to_queue set_repeat previous upcoming source uri entity_type
    decorations identity name visual_identity cover url size parent entity creators playback duration_ms
""".split())
CATALOGUE = {"track", "episode", "artist", "show", "album"}


def sanitise(value):
    """Allow only public entity metadata and playback fields, including in nested events."""
    if isinstance(value, list):
        return [sanitise(v) for v in value]
    if not isinstance(value, dict):
        return value
    if "entity_type" in value and value["entity_type"] not in CATALOGUE:
        # A playlist may be private. Its title, URI and cover can all identify the owner.
        return {"entity_type": value["entity_type"], "uri": "", "decorations": {}}
    clean = {}
    for key, v in value.items():
        if key not in FIELDS:
            continue
        if key == "device_name":
            v = "Local (Omaamp)"
        elif key == "uri" and not re.fullmatch(r"spotify:(track|episode|artist|show|album):[A-Za-z0-9]+", v):
            v = ""
        elif key == "url":
            url = urlsplit(v)
            if url.scheme != "https" or not url.netloc.endswith((".scdn.co", ".spotifycdn.com")) or url.username:
                continue
            v = url._replace(query="", fragment="").geturl()
        clean[key] = sanitise(v)
    return clean


async def read(ws, watch: float) -> dict:
    await ws.send_json({"type": "command", "command": "get_auth_state"})
    data = {"events": []}
    try:
        async with asyncio.timeout(watch):
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                event = sanitise(msg.json())
                kind = event["type"]
                if kind == "auth_state" and event.get("logged_in") and not data.get("auth", {}).get("logged_in"):
                    await ws.send_json({"type": "command", "command": "get_state"})
                    await ws.send_json({"type": "command", "command": "get_queue", "limit": 10})
                if kind == "auth_state" or kind in SNAPSHOTS and SNAPSHOTS[kind] not in data:
                    data[SNAPSHOTS[kind]] = event
                else:
                    data["events"].append(event)
    except TimeoutError:
        pass
    return data


async def play(ws, uri: str) -> bool:
    """A single explicit play command. Acceptance alone does not confirm audible output."""
    await ws.send_json({"type": "command", "command": "play", "uri": uri})
    async with asyncio.timeout(5):
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            event = msg.json()
            if event.get("type") == "error":
                return False
            if event.get("type") == "command_result" and event.get("command") == "play":
                return True
    return False


async def probe(args) -> int:
    async with local_session() as session, session.ws_connect(endpoint(args.data_dir)) as ws:
        if args.play:
            accepted = await play(ws, args.play)
            print("Play accepted" if accepted else "Play failed")
            return 0 if accepted else 1
        data = await read(ws, args.watch)
    if "auth" not in data:
        print("No Soloist authentication event received", file=sys.stderr)
        return 1
    out = args.out or Path(tempfile.mkdtemp(prefix="omaamp-soloist-"))
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, payload in data.items():
        with (out / f"{name}.json").open("x") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(f"Saved sanitised samples in {out}")
    if not data["auth"].get("logged_in"):
        print("Soloist is not paired", file=sys.stderr)
        return 1
    return 0 if "state" in data and "queue" in data else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read", action="store_true", help="Record playback and queue events without changing playback")
    mode.add_argument("--play", metavar="URI", help="Start a Spotify track (audible)")
    ap.add_argument("--data-dir", type=Path, default=DATA_HOME / "omaamp" / "soloist")
    ap.add_argument("--watch", type=float, default=60, help="Seconds to record (default 60)")
    ap.add_argument("--out", type=Path, help="Output directory (default is a new temporary directory)")
    args = ap.parse_args(argv)
    if args.play is not None and not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", args.play):
        ap.error("--play requires a Spotify track URI")
    try:
        return asyncio.run(probe(args))
    except (OSError, aiohttp.ClientError, ValueError, KeyError) as exc:
        # Never echo an arbitrary server response or a user's URL.
        print(f"Soloist probe failed ({type(exc).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
