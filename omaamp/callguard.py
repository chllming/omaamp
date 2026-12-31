"""Call guard: pause Omaamp while you're on a call, resume when it ends.

Runs as ``omaamp-callguard.service`` beside the engine (it starts and stops
with ``omaamp-engine.service``). A "call" is another app capturing from a real
microphone: that is what browsers (Meet, Teams, Slack, Zoom web), Discord and
native call apps all do when you join, muted or not. Monitor sources (audio
visualisers), dictation (Voxtype) and screen recorders are ignored.

PipeWire is watched through ``pactl subscribe`` (pipewire-pulse), with a slow
poll as a safety net. State for the bar widget is written to
``~/.local/state/omaamp/callguard.json``.
"""

from __future__ import annotations

import argparse
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field

from . import paths
from .model import Prefs

STATUS_PATH = paths.STATE_DIR / "callguard.json"
START_DEBOUNCE = 1.5  # seconds a capture must last before we call it a call
END_DEBOUNCE = 4.0  # seconds of silence before we call the call over
POLL = 5.0

DEFAULT_IGNORE = [
    "voxtype", "omaamp", "cliamp", "quickshell", "omarchy-shell", "pavucontrol", "wireplumber",
    "easyeffects", "cava", "jjaeng", "agent-screen", "obs", "gpu-screen-recorder", "wf-recorder",
    "wl-screenrec", "kooha", "audacity", "pw-record", "parec", "pw-cat",
]


@dataclass
class Capture:
    app: str
    binary: str
    source: str

    @property
    def label(self) -> str:
        return self.app or self.binary or "an app"


def _pactl_json(*args: str):
    try:
        out = subprocess.run(["pactl", "-f", "json", *args], capture_output=True, text=True, timeout=5).stdout
        return json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def active_captures(ignore: list[str]) -> list[Capture]:
    """Live recording streams from real microphones, minus ignored apps."""
    sources = {s.get("index"): s for s in _pactl_json("list", "sources")}
    found = []
    for out in _pactl_json("list", "source-outputs"):
        if out.get("corked"):
            continue
        props = out.get("properties") or {}
        source = sources.get(out.get("source")) or {}
        src_name = str(source.get("name") or "")
        src_class = str((source.get("properties") or {}).get("device.class") or "")
        if src_name.endswith(".monitor") or src_class == "monitor":
            continue  # visualisers and recorders tapping an output
        cap = Capture(
            app=str(props.get("application.name") or ""),
            binary=str(props.get("application.process.binary") or ""),
            source=src_name,
        )
        hay = f"{cap.app} {cap.binary} {props.get('media.name', '')}".lower()
        if any(word.lower() in hay for word in ignore):
            continue
        found.append(cap)
    return found


@dataclass
class Guard:
    """Decides when to pause and resume; pure enough to unit-test."""

    paused_by_us: bool = False
    in_call: bool = False
    since: float = 0.0
    quiet_since: float = 0.0
    app: str = ""
    events: list = field(default_factory=list)

    def step(self, now: float, captures: list[Capture], playing: bool, autopause: bool, autoresume: bool) -> str | None:
        """Feed one observation; return "pause", "play" or None."""
        if captures:
            self.quiet_since = 0.0
            if not self.in_call:
                if not self.since:
                    self.since = now
                if now - self.since >= START_DEBOUNCE:
                    self.in_call = True
                    self.app = captures[0].label
                    if autopause and playing:
                        self.paused_by_us = True
                        return "pause"
            return None
        self.since = 0.0
        if self.in_call:
            if not self.quiet_since:
                self.quiet_since = now
            if now - self.quiet_since >= END_DEBOUNCE:
                self.in_call = False
                self.quiet_since = 0.0
                resume = self.paused_by_us and autoresume
                self.paused_by_us = False
                self.app = ""
                if resume:
                    return "play"
        return None


def control(method, value):
    from .cli import call
    from gi.repository import GLib
    try:
        call(method, value)
        return True
    except GLib.Error:
        return False


def write_status(guard: Guard, enabled: bool, lowered=False, autoresume=True, mode="pause") -> None:
    data = {"action": mode, "autoresume": autoresume, "lowered": lowered, "enabled": enabled, "in_call": guard.in_call, "paused_for_call": guard.paused_by_us,
            "app": guard.app, "updated": int(time.time())}
    try:
        paths.STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATUS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(STATUS_PATH)
    except OSError:
        pass


MPRIS_NAME = "org.mpris.MediaPlayer2.omaamp"
MPRIS_PATH = "/org/mpris/MediaPlayer2"


def _bus():
    from gi.repository import Gio

    return Gio.bus_get_sync(Gio.BusType.SESSION, None)


def engine_state() -> str:
    """Omaamp's playback state over MPRIS: playing, paused, stopped or offline.

    The name belongs to the cliamp engine in engine mode and to the Omaamp
    window in Spotify Connect mode, so one path covers both.
    """
    from gi.repository import GLib

    try:
        reply = _bus().call_sync(MPRIS_NAME, MPRIS_PATH, "org.freedesktop.DBus.Properties", "Get",
                                 GLib.Variant("(ss)", ("org.mpris.MediaPlayer2.Player", "PlaybackStatus")),
                                 None, 0, 3000, None)
        return str(reply.unpack()[0]).lower()
    except Exception:  # noqa: BLE001 - no player on the bus
        return "offline"


def engine_op(op: str) -> None:
    method = {"pause": "Pause", "play": "Play"}[op]
    try:
        _bus().call_sync(MPRIS_NAME, MPRIS_PATH, "org.mpris.MediaPlayer2.Player", method, None, None, 0, 5000, None)
    except Exception as exc:  # noqa: BLE001
        print(f"omaamp-callguard: {op} failed: {exc}", file=sys.stderr)


def run() -> int:
    if not shutil.which("pactl"):
        print("omaamp-callguard: pactl not found (pipewire-pulse)", file=sys.stderr)
        return 1
    stop = False

    def _term(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT, _term)
    guard = Guard()
    duck = False
    sub = subprocess.Popen(["pactl", "subscribe"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
    pending_until = 0.0
    try:
        while not stop:
            timeout = POLL
            if guard.since or guard.quiet_since:
                timeout = 0.5  # inside a debounce window: look again soon
            ready, _, _ = select.select([sub.stdout], [], [], timeout)
            if ready:
                line = sub.stdout.readline()
                if not line:
                    break  # pipewire-pulse went away; systemd restarts us
                if "source" not in line:
                    continue  # only capture streams and sources matter
            now = time.monotonic()
            if ready and now < pending_until:
                continue
            pending_until = now + 0.2  # coalesce bursts of events
            prefs = Prefs()
            mode = prefs["call_action"]
            autopause = mode == "pause"
            autoresume = bool(prefs.get("call_autoresume", True))
            ignore = list(prefs.get("call_ignore") or DEFAULT_IGNORE)
            captures = active_captures(ignore)
            state = engine_state() if captures or guard.in_call else "unknown"
            before = guard.in_call
            action = guard.step(now, captures, state == "playing", autopause, autoresume)
            if guard.in_call and not before and mode == "lower" and state == "playing":
                duck = control("Duck", True)
            if duck and not guard.in_call:
                control("Duck", False)
                duck = False
            if action == "pause":
                print(f"omaamp-callguard: call started ({guard.app}); pausing", flush=True)
                engine_op("pause")
            elif action == "play":
                if engine_state() == "paused":
                    print("omaamp-callguard: call ended; resuming", flush=True)
                    engine_op("play")
            write_status(guard, mode != "off", duck and state == "playing", autoresume, mode)
    finally:
        sub.terminate()
        guard.in_call = guard.paused_by_us = False
        guard.app = ""
        mode = Prefs()["call_action"]
        write_status(guard, mode != "off", mode=mode)
    return 0


class InApp:
    """The call guard on a Mac, where Omaamp has no service beside it: the same rules, inside the player."""

    def __init__(self, app, captures, clock=time.monotonic):
        self.app, self._captures, self._clock = app, captures, clock
        self.guard = Guard()
        self._ducked = False

    def tick(self) -> bool:
        """Called every half second, and when an app starts or stops using a microphone."""
        app, prefs = self.app, self.app.prefs
        mode = prefs["call_action"]
        captures = self._captures(prefs.get("call_ignore") or DEFAULT_IGNORE) if mode != "off" else []
        before = self.guard.in_call
        action = self.guard.step(self._clock(), captures, app.model.playing, mode == "pause",
                                 bool(prefs.get("call_autoresume", True)))
        if action == "pause":
            app.action("pause")
            app.model.say(f"paused: {self.guard.app} uses the microphone" if self.guard.app else "paused for a call", 4)
        elif action == "play" and app.model.paused:
            app.action("pause")  # it toggles
        if self.guard.in_call and not before and mode == "lower":
            app.handoff.duck(True)
            self._ducked = True
        elif self._ducked and not self.guard.in_call:
            app.handoff.duck(False)
            self._ducked = False
        return True


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="omaamp callguard", description="Pause Omaamp during calls.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--on", action="store_true", help="enable auto-pause on calls")
    group.add_argument("--off", action="store_true", help="disable auto-pause on calls")
    group.add_argument("--toggle", action="store_true", help="toggle auto-pause on calls")
    group.add_argument("--status", action="store_true", help="print the guard status as JSON")
    group.add_argument("--check", action="store_true", help="list the captures that count as a call right now")
    args = parser.parse_args(argv)
    if args.on or args.off or args.toggle:
        prefs = Prefs()
        value = True if args.on else False if args.off else prefs["call_action"] == "off"
        prefs["call_autopause"] = value
        prefs["call_action"] = "pause" if value else "off"
        if not control("CallAction", prefs["call_action"]):
            prefs.save()
        try:
            data = json.loads(STATUS_PATH.read_text())
        except (OSError, ValueError):
            data = {}
        data.update(enabled=value, action=prefs["call_action"])
        try:
            paths.STATE_DIR.mkdir(parents=True, exist_ok=True)
            STATUS_PATH.write_text(json.dumps(data))
        except OSError:
            pass
        print(f"auto-pause on calls: {'on' if value else 'off'}")
        return 0
    if args.status:
        try:
            print(STATUS_PATH.read_text())
        except OSError:
            print("{}")
        return 0
    if args.check:
        caps = active_captures(list(Prefs().get("call_ignore") or DEFAULT_IGNORE))
        for c in caps:
            print(f"{c.label}\t{c.binary}\t{c.source}")
        if not caps:
            print("no call detected")
        return 0
    return run()
