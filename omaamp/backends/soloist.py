"""Local Spotify Soloist WebSocket transport."""

from __future__ import annotations

import asyncio
import itertools
import threading
import time
from pathlib import Path

import aiohttp
from gi.repository import GLib

from ..devices.driver import AsyncWorker, Backoff
from .connect import REPEAT_TO_API, REPEAT_TO_UI


def endpoint(data_dir: Path) -> str:
    """Discover the ephemeral port, always on the wrapper's IPv4 loopback address."""
    addr = data_dir / "ws.addr"
    if addr.exists() and addr.read_text().strip() != "127.0.0.1":
        raise ValueError("Soloist must listen on 127.0.0.1")
    port = int((data_dir / "ws.port").read_text().strip())
    if not 1 <= port <= 65535:
        raise ValueError("Invalid Soloist port")
    return f"ws://127.0.0.1:{port}"


def local_session() -> aiohttp.ClientSession:
    # A stale ws.port can point at a different HTTP service. Never follow it elsewhere.
    async def reject_redirect(*args):
        raise aiohttp.ClientConnectionError("Unexpected redirect from Soloist")

    trace = aiohttp.TraceConfig()
    trace.on_request_redirect.append(reject_redirect)
    return aiohttp.ClientSession(trace_configs=[trace], timeout=aiohttp.ClientTimeout(total=5))


_COVER_SIZE = {"small": 1, "default": 2, "large": 3, "xlarge": 4}
_CHANGES = {"track_changed": "item", "volume_changed": "volume", "options_changed": "options",
            "playback_changed": "status", "context_changed": "context", "position_sync": "position"}


def _name(entity):
    return ((entity.get("decorations") or {}).get("identity") or {}).get("name") or ""


def _track(item) -> dict | None:
    if not item or not item.get("uri"):
        return None
    d = item.get("decorations") or {}
    parent = (d.get("parent") or {}).get("entity") or {}
    creators = [_name(c.get("entity") or {}) for c in d.get("creators") or []]
    artist = ", ".join(filter(None, creators))
    track = {
        "path": item["uri"], "title": _name(item), "album": _name(parent),
        "artist": artist or (_name(parent) if item.get("entity_type") == "episode" else ""),
        "duration_secs": int(((d.get("playback") or {}).get("duration_ms") or 0) / 1000),
    }
    covers = (d.get("visual_identity") or {}).get("cover") or []
    best = max((c for c in covers if c.get("url")), key=lambda c: _COVER_SIZE.get(c.get("size"), 0), default=None)
    if best:
        track["album_art_url"] = best["url"]
    return track


def _position(state: dict, now_ms: int) -> float:
    pos = state.get("position") or {}
    ms = pos.get("position_ms") or 0
    if state.get("status") == "playing":
        ms += max(0, now_ms - pos.get("timestamp_ms", now_ms)) * (pos.get("speed") or 0)
    return max(0.0, ms)


def snapshot_from(state: dict, now_ms: int) -> dict:
    """Map a Soloist anchor to Connect's units. Only Connect can supply a real device ID."""
    track = _track(state.get("item"))
    options = state.get("options") or {}
    status = state.get("status")
    duration = float((track or {}).get("duration_secs") or 0)
    position = _position(state, now_ms) / 1000
    snap = {
        "mode": "connect", "revision": state.get("revision", 0), "playlist_revision": 0,
        "state": "playing" if status == "playing" else ("paused" if track and status != "idle" else "stopped"),
        "track": track, "duration": duration,
        "position": min(duration, position) if duration else position,
        "seekable": "seek" in (state.get("available_actions") or {}),
        "shuffle": bool(options.get("shuffle")),
        "repeat": REPEAT_TO_UI.get(options.get("repeat"), "Off"),
        "is_active": state.get("is_active") is True,
        "device": state.get("device_name") or "", "device_id": "", "device_type": "",
        "context_uri": (state.get("context") or {}).get("uri") or "",
    }
    if state.get("volume") is not None:
        snap["volume_pct"] = max(0, min(100, int(state["volume"])))
    return snap


class _Playback:
    """A single socket owns its anchors and outgoing queue. Never replay a command after reconnecting."""

    def __init__(self):
        self.commands = asyncio.Queue()
        self.generation = 0
        self.logged_in = self.active = False
        self.device_name = ""
        self.state = {}

    def update(self, event, now_ms):
        kind = event.get("type")
        if kind == "auth_state":
            self.logged_in = event.get("logged_in") is True
        if kind in ("auth_state", "device_changed", "playback_state"):
            name = event.get("device_name") or self.device_name
            active = self.logged_in and event.get("is_active") is True
            if kind == "auth_state" or active != self.active or name != self.device_name:
                self.generation += 1
                self.state = {}
            self.device_name, self.active = name, active
        if not self.active:
            return False
        if kind == "playback_state":
            self.state = dict(event)
        elif kind in _CHANGES and self.state:
            field = _CHANGES[kind]
            if field not in event:
                return False
            if kind == "track_changed":
                self.state["position"] = {}  # next position_sync belongs to this track
            elif kind == "playback_changed":
                # Freeze at the interpolated position. A resume can follow its position_sync.
                speed = (self.state.get("position") or {}).get("speed", 0) if event[field] == "playing" else 0
                self.state["position"] = {"position_ms": _position(self.state, now_ms),
                                          "timestamp_ms": now_ms, "speed": speed}
            self.state[field] = event[field]
        else:
            return False  # includes command_result and error, neither confirms a state change
        return True

    async def write(self, ws):
        while True:
            generation, frame = await self.commands.get()
            if generation != self.generation:
                continue
            if self.logged_in and (self.active or frame["command"] == "activate"):
                await ws.send_json(frame)


class SoloistClient:
    """Local, push-only playback on AsyncWorker. Public callbacks run on GLib."""

    def __init__(self, data_dir: Path, on_state, on_auth, on_queue, session_factory=None, *,
                 on_disconnect=None, on_exhausted=None):
        self.data_dir = data_dir
        self.on_state, self.on_auth, self.on_queue = on_state, on_auth, on_queue
        self.on_disconnect, self.on_exhausted = on_disconnect, on_exhausted
        self._factory = session_factory or local_session
        self._revision = itertools.count(1)
        self._worker = None
        self._stream = None
        self._task = None

    @property
    def connected(self) -> bool:
        return self._stream is not None

    @property
    def logged_in(self) -> bool:
        stream = self._stream
        return bool(stream and stream.logged_in)

    @property
    def active(self) -> bool:
        stream = self._stream
        return bool(stream and stream.active)

    @property
    def device_name(self) -> str:
        stream = self._stream
        return stream.device_name if stream else ""

    def start(self):
        if self._worker is not None:
            return
        worker = self._worker = AsyncWorker("soloist")
        future = worker.submit(self._run(worker))

        def dispose():
            # AsyncWorker.stop joins the thread. Never join on GTK or on the worker itself.
            worker.stop()
            worker.loop.close()

        def finished(_):
            self._emit(worker, self._exhausted)
            threading.Thread(target=dispose, daemon=True).start()

        future.add_done_callback(finished)

    def stop(self):
        worker, task = self._worker, self._task
        stream = self._stream
        if stream:
            stream.generation += 1
        self._worker = self._stream = self._task = None
        if worker and task and not task.done():
            worker.loop.call_soon_threadsafe(task.cancel)

    def _emit(self, worker, callback, *args, stream=None):
        generation = stream.generation if stream else None

        def deliver():
            if self._worker is worker and (not stream or self._stream is stream and generation == stream.generation):
                callback(*args)
            return GLib.SOURCE_REMOVE

        if callback:
            GLib.idle_add(deliver)

    def _exhausted(self):
        self._worker = self._task = None
        if self.on_exhausted:
            self.on_exhausted()

    async def _run(self, worker):
        if self._worker is not worker:
            return
        self._task = asyncio.current_task()
        backoff = Backoff()
        for attempt in range(len(backoff.steps) + 1):
            if self._worker is not worker:
                return
            try:
                url = endpoint(self.data_dir)
                async with self._factory() as session, session.ws_connect(url, heartbeat=15) as ws:
                    if self._worker is not worker:
                        return
                    stream = self._stream = _Playback()
                    try:
                        await self._watch(worker, stream, ws)
                    except* (OSError, aiohttp.ClientError):
                        pass  # TaskGroup wraps failed reads and writes.
                    finally:
                        if self._stream is stream:
                            self._stream = None
                            self._emit(worker, self.on_disconnect)
            except (OSError, ValueError, aiohttp.ClientError):
                pass  # port absent, player starting, or a socket read/write failed
            if attempt < len(backoff.steps):
                await asyncio.sleep(backoff.next())

    async def _watch(self, worker, stream, ws):
        async with asyncio.TaskGroup() as group:
            writer = group.create_task(stream.write(ws))
            # Soloist sends auth_state immediately. Bound the wait if ws.port is stale.
            async with asyncio.timeout(5) as deadline:
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        continue
                    try:
                        event = msg.json()
                        if isinstance(event, dict):
                            if event.get("type") == "auth_state":
                                deadline.reschedule(None)
                            self._receive(worker, stream, event)
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        continue  # Ignore malformed/unknown data without logging payloads.
            writer.cancel()

    def _receive(self, worker, stream, event):
        now_ms = time.time_ns() // 1_000_000
        generation = stream.generation
        changed = stream.update(event, now_ms)
        kind = event.get("type")
        if kind in ("auth_state", "device_changed") or generation != stream.generation:
            auth = {"type": "auth_state", "logged_in": stream.logged_in, "is_active": stream.active,
                    "device_name": stream.device_name}
            # Always deliver deactivation so the app clears the previous queue.
            self._emit(worker, self.on_auth, auth, stream=stream if stream.active else None)
        if not stream.active:
            return
        if generation != stream.generation:
            if kind != "playback_state":
                stream.commands.put_nowait((stream.generation, {"type": "command", "command": "get_state"}))
            stream.commands.put_nowait((stream.generation, {"type": "command", "command": "get_queue", "limit": 10}))
        if changed:
            snap = snapshot_from(stream.state, now_ms)
            snap.update(revision=next(self._revision), device=stream.device_name)
            self._emit(worker, self.on_state, snap, stream=stream)
        elif kind == "queue_changed":
            queue = {side: [track for entry in event.get(side) or [] if (track := _track(entry.get("item")))]
                     for side in ("previous", "upcoming")}
            self._emit(worker, self.on_queue, queue, stream=stream)

    def _send(self, command, **fields):
        worker, stream = self._worker, self._stream
        if not worker or not stream:
            return
        generation = stream.generation
        if stream.logged_in and (stream.active or command == "activate"):
            frame = {"type": "command", "command": command, **fields}
            worker.loop.call_soon_threadsafe(stream.commands.put_nowait, (generation, frame))

    def activate(self):
        self._send("activate")

    def play(self, uri: str = ""):
        self._send("play", **({"uri": uri} if uri else {}))

    def pause(self):
        self._send("pause")

    def next(self):
        self._send("skip_next")

    def previous(self):
        self._send("skip_prev")

    def seek(self, seconds: float):
        self._send("seek", position_ms=int(max(0.0, seconds) * 1000))

    def volume(self, pct: int):
        self._send("set_volume", volume=max(0, min(100, int(pct))))

    def shuffle(self, on: bool):
        self._send("set_shuffle", enabled=bool(on))

    def repeat(self, mode: str):
        mode = REPEAT_TO_API.get(mode.lower(), mode.lower())
        if mode == "track":
            self._send("set_repeat_context", enabled=False)
            self._send("set_repeat_track", enabled=True)
        else:
            self._send("set_repeat_track", enabled=False)
            self._send("set_repeat_context", enabled=mode == "context")

    def add_to_queue(self, uri: str):
        self._send("add_to_queue", uri=uri)
