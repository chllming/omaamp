"""Spotify Connect playback: Omaamp drives a Spotify device over the Web API.

Spotify refuses audio keys to open-source clients (librespot, go-librespot) on
many accounts, so playback runs on a real Spotify device instead: the official
Spotify app on this computer (started hidden on demand), a WiFi speaker, a
phone, a TV. Omaamp sends commands with the Web API player endpoints and
polls ``GET /me/player`` for state, converted into the same snapshot shape
the panels already draw from the cliamp engine.
"""

from __future__ import annotations

import itertools
import json
import time

from gi.repository import GLib

from .. import host, soloist_run, spotify as sp

REPEAT_TO_UI = {"off": "Off", "context": "All", "track": "One"}
REPEAT_TO_API = {"off": "off", "all": "context", "one": "track"}
LOCAL_SPECIAL = "special:omaamp-spotify"

# Seconds between GET /me/player, by (playing, window on screen). Spotify counts
# every Development Mode call against one unpublished budget per developer
# account, and polling once a second ran it dry (429 QUOTA_EXCEEDED). The
# position is interpolated locally and a poll is timed for the end of the
# current track, so this cadence only bounds how soon a change made somewhere
# else (a phone, a speaker's own app) shows up here.
PUSH_STRETCH = 5  # a speaker driver reports changes itself
POLL_INTERVALS = {
    (True, True): 6.0,
    (True, False): 30.0,
    (False, True): 20.0,
    (False, False): 90.0,
}
KICK_DELAYS = (0.6, 2.0)  # follow-up polls after a command, instead of a fast burst
TRACK_END_SLACK = 1.0  # poll this long after the current track should have ended
MIN_REPOLL = 2.0  # never schedule two polls closer than this, except kicks
QUOTA_BACKOFF_MAX = 4.0  # intervals multiply by up to this after a quota 429
QUOTA_BACKOFF_HOLD = 3600.0  # and stay stretched this long after the last one


def local_device_name() -> str:
    return host.name()


def to_snapshot(player: dict, revision: int) -> dict:
    """Web API player state -> cliamp-style runtime snapshot."""
    item = player.get("item") or {}
    device = player.get("device") or {}
    track = sp.track_info(item) if item else None
    if item and item.get("type") == "episode":
        show = item.get("show") or {}
        track = {
            "path": item.get("uri", ""), "title": item.get("name", ""), "artist": show.get("name", ""),
            "album": show.get("name", ""), "duration_secs": int((item.get("duration_ms") or 0) / 1000),
        }
    playing = bool(player.get("is_playing"))
    snap = {
        "revision": revision,
        "playlist_revision": 0,
        "mode": "connect",
        "state": "playing" if playing else ("paused" if track else "stopped"),
        "track": track,
        "position": (player.get("progress_ms") or 0) / 1000.0,
        "duration": float((track or {}).get("duration_secs") or 0),
        "seekable": True,
        "shuffle": bool(player.get("shuffle_state")),
        "repeat": REPEAT_TO_UI.get(player.get("repeat_state") or "off", "Off"),
        "device": device.get("name", ""),
        "device_id": device.get("id", ""),
        "device_type": device.get("type", ""),
        "context_uri": (player.get("context") or {}).get("uri", ""),
    }
    if device.get("volume_percent") is not None:
        snap["volume_pct"] = int(device["volume_percent"])
    return snap


class Connect:
    def __init__(self, api: sp.SpotifyAPI, on_snapshot, on_error, on_screen=None):
        self.api = api
        self.on_snapshot = on_snapshot
        self.on_error = on_error
        self.on_screen = on_screen or (lambda: True)
        self.devices: list[dict] = []
        self.snapshot: dict = {}
        self.preferred: str = ""  # device id the user picked
        self._revision = itertools.count(1)
        self._busy = False
        self._last_key = None
        self._timer = 0
        self._last_poll = float("-inf")
        self._kicks: list[float] = []
        self._track_end = 0.0
        self._end_uri = ""
        self._end_hits = 0
        self._backoff = 1.0
        self._backoff_until = 0.0
        self._seen_block = 0.0
        self.soloist = None
        self.prefer_soloist = False
        self.lost_local = False
        self._selection = 0
        self._closing = False
        self.upcoming = None
        self.on_queue = None
        self.pushing = None  # callable -> bool: a speaker driver follows the active device (SpeakerHub)

    # ---------------------------------------------------------------- polling
    def configure_local(self, prefs):
        self.prefer_soloist = prefs.get("local_player") != "desktop"
        if self.prefer_soloist:
            self.api.run(lambda: soloist_run.available(prefs), self._listen)

    def _listen(self, available):
        if not available or self._closing:
            return
        if not self.soloist:
            from .soloist import SoloistClient
            self.soloist = SoloistClient(soloist_run.DATA, self.soloist_state, self.soloist_auth,
                                         self.soloist_queue, on_disconnect=self.soloist_lost,
                                         on_exhausted=self.soloist_lost)
        if not self.soloist.connected:
            self.soloist.start()

    @property
    def soloist_active(self):
        c = self.soloist
        return bool(c and c.connected and c.logged_in and c.active and not self._closing)

    def soloist_auth(self, event):
        if not event.get("is_active"):
            self.upcoming = None
            if self.snapshot.get("soloist") and not self._closing:
                self.refresh(0)

    def soloist_queue(self, event):
        if self.soloist_active:
            self.upcoming = event.get("upcoming", [])
            if self.on_queue:
                self.on_queue(self.upcoming)

    def soloist_lost(self):
        self.upcoming = None
        if self._closing or self.lost_local:
            return
        if self.snapshot.get("soloist") or self.snapshot.get("device") == soloist_run.device_name():
            self.lost_local = True
            self.snapshot = dict(self.snapshot, state="paused")
            self.on_snapshot(self.snapshot)
            self.on_error(sp.SpotifyError(0, "Soloist disconnected. Press Play to use the Spotify app."), info=True)

    def soloist_state(self, snap):
        if not self.soloist_active or not snap.get("is_active"):
            return
        self.lost_local = False
        dev = self._device(soloist_run.device_name()) or {}
        active_id = self.snapshot.get("device_id") if self.snapshot.get("soloist") else ""
        self.snapshot = dict(snap, soloist=True, revision=next(self._revision), device=local_device_name(),
                             device_type="Computer", device_id=dev.get("id") or active_id or "")
        self._track_end = 0
        self.on_snapshot(self.snapshot)

    def _device(self, name):
        matches = [d for d in self.devices if (d.get("name") or "").casefold() == name.casefold()
                   and d.get("id") and not d.get("is_restricted")]
        return matches[0] if len(matches) == 1 else None

    def start_local(self, done):
        def started(ok):
            self._listen(ok)
            done(ok)
        self.api.run(soloist_run.start, started, lambda e: done(False))

    def start(self) -> None:
        if not self._timer:
            self._timer = GLib.timeout_add(250, self._tick)
        self.poll()

    def stop(self) -> None:
        self._closing = True
        self._selection += 1
        if self.soloist:
            self.soloist.stop()
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def interval(self, now: float | None = None, pushing: bool | None = None) -> float:
        """Seconds to the next GET /me/player. When a speaker driver pushes the
        active device's state, polls stretch ×5 and a driver event asks for one refresh."""
        now = time.monotonic() if now is None else now
        if self._backoff > 1.0 and now > self._backoff_until:
            self._backoff = 1.0
        if pushing is None:
            pushing = self.soloist_active or bool(self.pushing and self.pushing())
        playing = self.snapshot.get("state") == "playing"
        return POLL_INTERVALS[(playing, bool(self.on_screen()))] * self._backoff * (PUSH_STRETCH if pushing else 1)

    def next_due(self, now: float | None = None) -> float:
        """Monotonic time of the next GET /me/player."""
        now = time.monotonic() if now is None else now
        due = self._last_poll + self.interval(now)
        if self._kicks:
            due = min(due, self._kicks[0])
        if self._track_end:
            due = min(due, max(self._track_end, self._last_poll + MIN_REPOLL))
        return due

    def _note_block(self, now: float) -> None:
        """Stretch every interval after a quota 429, whichever call drew it."""
        until = self.api.blocked_until
        if until and until != self._seen_block and self.api.block_reason == sp.QUOTA_EXCEEDED:
            self._seen_block = until
            self._backoff = min(QUOTA_BACKOFF_MAX, self._backoff * 2)
            self._backoff_until = now + self.api.blocked_for() + QUOTA_BACKOFF_HOLD

    def _tick(self):
        now = time.monotonic()
        self._note_block(now)
        if not self._busy and self.api.blocked_for() <= 0 and now >= self.next_due(now):
            self.poll()
        return GLib.SOURCE_CONTINUE

    def poll(self) -> None:
        if self._busy or not self.api.connected or self.api.blocked_for() > 0:
            return
        self._busy = True
        now = time.monotonic()
        self._last_poll = now
        self._kicks = [t for t in self._kicks if t > now]
        self.api.run(lambda: self.api.get_sync("/me/player", {"additional_types": "episode"}), self._got, self._poll_failed)

    def _got(self, data: dict) -> None:
        self._busy = False
        raw = data.get("device") or {}
        if self._closing:
            return
        if self.soloist_active:
            if raw.get("name") == soloist_run.device_name() and self.snapshot.get("soloist"):
                self.snapshot["device_id"] = raw.get("id") or ""
            return
        if raw.get("name") == soloist_run.device_name():
            data = dict(data, device=dict(raw, name=local_device_name(), type="Computer"))
        elif raw.get("id"):
            self.lost_local = False
        key = json.dumps({k: data.get(k) for k in ("is_playing", "shuffle_state", "repeat_state")}, sort_keys=True) \
            + str((data.get("item") or {}).get("uri")) + str((data.get("device") or {}).get("id")) \
            + str((data.get("device") or {}).get("volume_percent"))
        if key != self._last_key:
            self._last_key = key
            rev = next(self._revision)
        else:
            rev = self.snapshot.get("revision", 0)
        self.snapshot = to_snapshot(data, rev)
        if raw.get("name") == soloist_run.device_name():
            self.snapshot["soloist"] = True
        self._schedule_track_end(self.snapshot)
        self.on_snapshot(self.snapshot)

    def _schedule_track_end(self, snap: dict) -> None:
        """Time a poll for when this track should end, to catch the next one.

        A device that keeps reporting the same track at its very end (stalled
        stream, speaker gone offline) gets two more tries, then the plain
        interval takes over so a stuck player is not polled every two seconds.
        """
        self._track_end = 0.0
        if snap["state"] != "playing" or snap["duration"] <= 0:
            return
        uri = (snap.get("track") or {}).get("path") or ""
        left = max(0.0, snap["duration"] - snap["position"])
        if uri == self._end_uri and left < 3.0:
            self._end_hits += 1
        else:
            self._end_uri, self._end_hits = uri, 0
        if self._end_hits < 3:
            self._track_end = time.monotonic() + left + TRACK_END_SLACK

    def _poll_failed(self, exc) -> None:
        self._busy = False
        self._note_block(time.monotonic())
        self.on_error(exc, quiet=True)

    def kick(self) -> None:
        """Re-read the player shortly after a command: two polls, not a burst."""
        now = time.monotonic()
        self._kicks = sorted(set(self._kicks) | {now + d for d in KICK_DELAYS})

    def refresh(self, min_age: float = 3.0) -> None:
        """Poll now unless the state is fresher than ``min_age`` seconds."""
        if time.monotonic() - self._last_poll >= min_age:
            self.poll()

    # --------------------------------------------------------------- commands
    def _send(self, method: str, path: str, params=None, body=None, done=None, device: bool = False):
        if device and self.preferred and not self.snapshot.get("device_id"):
            params = dict(params or {}, device_id=self.preferred)

        def work():
            return self.api.request_sync(method, path, params, body)

        def ok(_value):
            self.kick()
            if done:
                done()

        def failed(exc):
            if getattr(exc, "status", 0) == 404 and "device" in str(exc).lower() or "NO_ACTIVE_DEVICE" in str(exc):
                self.on_error(sp.SpotifyError(404, "No Spotify device is active. Pick one under Output."))
            else:
                self.on_error(exc)

        self.api.run(work, ok, failed)

    @property
    def play_target(self):
        if not self.snapshot.get("track") and self.preferred:
            return self.preferred
        return self.snapshot.get("device_id") or self.preferred

    def _play_locally(self):
        return self.soloist_active and (not self.play_target or self.play_target == self.snapshot.get("device_id"))

    def play(self):
        if self._play_locally():
            return self.soloist.play()
        if self.lost_local:
            self.lost_local = False
            self._ensure_desktop(lambda dev: self._send("PUT", "/me/player/play", {"device_id": dev["id"]}))
            return
        if self.preferred and not self.snapshot.get("track"):
            self._send("PUT", "/me/player/play", {"device_id": self.preferred})
        else:
            self._send("PUT", "/me/player/play", device=True)

    def pause(self):
        if self.soloist_active:
            return self.soloist.pause()
        self._send("PUT", "/me/player/pause")

    def toggle(self):
        if self.snapshot.get("state") == "playing":
            self.pause()
        else:
            self.play()

    def next(self):
        if self.soloist_active:
            return self.soloist.next()
        self._send("POST", "/me/player/next")

    def previous(self):
        if self.soloist_active:
            return self.soloist.previous()
        self._send("POST", "/me/player/previous")

    def seek(self, seconds: float):
        if self.soloist_active:
            return self.soloist.seek(seconds)
        self._send("PUT", "/me/player/seek", {"position_ms": int(max(0.0, seconds) * 1000)})

    def volume(self, pct: int):
        if self.soloist_active:
            return self.soloist.volume(pct)
        params = {"volume_percent": max(0, min(100, int(pct)))}
        if self.snapshot.get("device_id"):
            params["device_id"] = self.snapshot["device_id"]
        self._send("PUT", "/me/player/volume", params)

    def shuffle(self, on: bool):
        if self.soloist_active:
            return self.soloist.shuffle(on)
        self._send("PUT", "/me/player/shuffle", {"state": "true" if on else "false"})

    def repeat(self, mode: str):
        if self.soloist_active:
            return self.soloist.repeat(mode)
        self._send("PUT", "/me/player/repeat", {"state": REPEAT_TO_API.get(mode, "off")})

    def queue_add(self, uri: str):
        if self.soloist_active:
            return self.soloist.add_to_queue(uri)
        self._send("POST", "/me/player/queue", {"uri": uri})

    def play_context(self, context_uri: str, offset: int | str | None = None):
        if self._play_locally() and not offset:
            return self.soloist.play(context_uri)
        body = {"context_uri": context_uri}
        if isinstance(offset, int) and offset > 0:
            body["offset"] = {"position": offset}
        elif isinstance(offset, str) and offset:
            body["offset"] = {"uri": offset}
        self._play_body(body)

    def play_uris(self, uris: list[str], offset: int = 0):
        uris = [u for u in uris if u and u.startswith("spotify:")]
        if not uris:
            return
        # The play body takes a bounded list; keep a window around the start.
        start = max(0, min(offset, len(uris) - 1))
        window = uris[start:start + 100]
        if self._play_locally() and (len(window) == 1 or not self.snapshot.get("device_id")):
            self.soloist.play(window[0])
            for uri in window[1:]:
                self.soloist.add_to_queue(uri)
            return
        self._play_body({"uris": window})

    def _play_body(self, body: dict):
        target = self.play_target
        if target:
            self._send("PUT", "/me/player/play", {"device_id": target}, body)
            return
        # Nothing active and nothing chosen: use this computer's Spotify app.
        self.ensure_local(lambda dev: self._send("PUT", "/me/player/play", {"device_id": dev["id"]}, body))

    # ---------------------------------------------------------------- devices
    def list_devices(self, done, fail=None):
        def work():
            return self.api.get_sync("/me/player/devices").get("devices") or []

        def ok(devices):
            self.devices = devices
            done(devices)

        self.api.run(work, ok, fail or (lambda e: self.on_error(e)))

    def transfer(self, device_id: str, play: bool | None = None):
        self._selection += 1
        self.preferred = device_id
        self.lost_local = False
        body = {"device_ids": [device_id]}
        body["play"] = bool(play if play is not None else self.snapshot.get("state") == "playing")
        self._send("PUT", "/me/player", body=body)

    def local_device(self) -> dict | None:
        if self.prefer_soloist and self.soloist and self.soloist.logged_in:
            dev = self._device(soloist_run.device_name())
            if dev:
                return dev
        return self._desktop_device()

    def _desktop_device(self):
        name = local_device_name().lower()
        for dev in self.devices:
            if ((dev.get("name") or "").lower() == name and (dev.get("type") or "").lower() == "computer"
                    and dev.get("id") and not dev.get("is_restricted")):
                return dev
        return None

    def ensure_local(self, then, timeout: float = 25.0):
        self._selection += 1
        selection = self._selection
        if not self.prefer_soloist:
            return self._ensure_desktop(then, timeout)
        deadline = time.monotonic() + 15

        def ready(ok):
            if selection != self._selection or self._closing:
                return
            if not ok or time.monotonic() >= deadline:
                if ok or self.soloist or soloist_run.KEY.exists():
                    self.on_error(sp.SpotifyError(0, "Soloist unavailable. Using Spotify desktop (omaamp doctor)."), info=True)
                self._ensure_desktop(then, timeout)
                return
            if self.soloist and self.soloist.connected and self.soloist.logged_in:
                dev = self._device(soloist_run.device_name())
                if dev:
                    then(dev)
                    return
                self.list_devices(lambda devices: retry(), lambda e: retry())
            else:
                retry()

        def retry():
            GLib.timeout_add(750, lambda: (ready(True), GLib.SOURCE_REMOVE)[1])

        self.start_local(ready)

    def _ensure_desktop(self, then, timeout=25.0):
        """Make sure this computer's Spotify app is a Connect device, then call ``then(device)``."""
        selection = self._selection
        state = {"launched": False, "deadline": time.monotonic() + timeout}

        def check():
            if selection != self._selection or self._closing:
                return
            self.list_devices(found, lambda e: retry())

        def found(devices):
            if selection != self._selection or self._closing:
                return
            dev = self._desktop_device()
            if dev:
                self.preferred = dev["id"]
                then(dev)
                return
            if not state["launched"]:
                state["launched"] = True
                if not launch_local_app():
                    self.on_error(sp.SpotifyError(0, f"The Spotify app is not installed ({host.missing_spotify()})."))
                    return
                self.on_error(sp.SpotifyError(0, "Starting the Spotify app in the background…"), quiet=False, info=True)
            retry()

        def retry():
            if time.monotonic() > state["deadline"]:
                self.on_error(sp.SpotifyError(0, "The Spotify app did not show up as a device. Is it signed in?"))
                return
            GLib.timeout_add(1500, lambda: (check(), GLib.SOURCE_REMOVE)[1])

        check()


def local_app_running() -> bool:
    return host.spotify_running()


def launch_local_app() -> bool:
    """Start the official Spotify app out of sight: on a special workspace, on a Mac hidden and behind."""
    if local_app_running():
        return True
    if not host.spotify_installed():
        return False
    if host.MAC:
        return host.spawn("/usr/bin/open", "-g", "-j", "-a", "Spotify")
    cmd = f'hl.exec_cmd("uwsm-app -- spotify", {{ workspace = "{LOCAL_SPECIAL} silent" }})'
    return host.spawn("hyprctl", "eval", cmd)
