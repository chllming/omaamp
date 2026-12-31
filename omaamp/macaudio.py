"""Sound on a Mac: the interfaces of ``pweq``, ``outputs``, ``analyzer`` and ``room``, on ``omaamp-audio``.

``omaamp-audio`` (packaging/mac/audio.m) is a small program inside Omaamp.app. It hears the Spotify app through a
Core Audio process tap, equalizes it and plays it on the output you pick. It needs macOS 14.2; without it, or
without the permission, the Spotify app plays by itself, as it does without Omaamp.

Outputs keep the names the rest of Omaamp knows from PipeWire: ``bluez_output.<address>`` for Bluetooth and
``raop_sink.<id>`` for AirPlay, so speakers are merged, followed and paused by the same rules on both systems.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import threading
import time

import numpy as np

from . import host
from .analyzer import HOP, Analyzer
from .outputs import Sink
from .room import Mic, Room

_ADDRESS = re.compile(r"^([0-9A-Fa-f]{2}(?:[-:][0-9A-Fa-f]{2}){5})")
IGNORE = ("corespeech", "assistantd", "com.apple.siri", "controlcenter", "voicememos", "quicktime")  # not a call
HOP_BYTES = HOP * 2 * 4


def helper() -> str:
    return os.environ.get("OMAAMP_AUDIO") or ""


@functools.cache
def available() -> bool:
    """Is this a Mac that can do it? (asks the helper once)"""
    if not host.MAC or not helper():
        return False
    try:
        return subprocess.run([helper(), "devices"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ------------------------------------------------------------------------- devices
def sink_name(uid: str, kind: str) -> str:
    if kind == "bluetooth" and (m := _ADDRESS.match(uid)):
        return "bluez_output." + re.sub("[-:]", "_", m[1]).upper() + ".1"
    return f"raop_sink.{uid}" if kind == "airplay" else uid


class Watch:
    """The Mac's outputs, microphones and who uses one, kept current by ``omaamp-audio watch``."""

    def __init__(self):
        self.state: dict = {}
        self.on_change = lambda: None  # called on this object's own thread
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._proc = subprocess.Popen([helper(), "watch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, text=True)
            threading.Thread(target=self._read, args=(self._proc,), name="omaamp-watch", daemon=True).start()

    def _read(self, proc) -> None:
        for line in proc.stdout:
            try:
                self.state = json.loads(line)
            except ValueError:
                continue
            self.on_change()

    def get(self) -> dict:
        """The state now; the first call waits for it."""
        if self._proc is None or self._proc.poll() is not None:
            try:
                self.start()
            except OSError:
                return {}
        deadline = time.monotonic() + 3
        while not self.state and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.state

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.terminate()


watch = Watch()


def sinks() -> list[Sink]:
    found = []
    for i, d in enumerate(watch.get().get("outputs") or []):
        if d["kind"] in ("aggregate", "virtual") and d["uid"] != watch.state.get("output"):
            continue  # made by other programs; not something with a loudspeaker
        kind = d["kind"] if d["kind"] in ("bluetooth", "airplay", "usb", "hdmi") else "other"
        found.append(Sink(name=sink_name(d["uid"], d["kind"]), description=d["name"], kind=kind, index=i))
    return found


def uid(name: str) -> str:
    """Core Audio's id of an output by its name in Omaamp ("" when it is not there)."""
    return next((d["uid"] for d in watch.get().get("outputs") or [] if sink_name(d["uid"], d["kind"]) == name), "")


def default_sink() -> str:
    now = watch.get()
    return next((sink_name(d["uid"], d["kind"]) for d in now.get("outputs") or [] if d["uid"] == now.get("output")), "")


def mics() -> list[Mic]:
    """As ``room.mics``: the default first, and no Bluetooth headset, whose microphone spoils its sound."""
    now = watch.get()
    found = [d for d in now.get("inputs") or [] if d["kind"] not in ("bluetooth", "aggregate", "virtual", "phone")]
    return [Mic(d["uid"], d["name"]) for d in sorted(found, key=lambda d: d["uid"] != now.get("input"))]


def captures(ignore) -> list:
    """As ``callguard.active_captures``: apps that use a microphone now."""
    return _calls(watch.get(), ignore)


def captures_now(ignore) -> list:
    """The same without waiting for the helper: for the main thread."""
    return _calls(watch.state, ignore)


def _calls(state: dict, ignore) -> list:
    from .callguard import Capture

    found = []
    for c in state.get("captures") or []:
        hay = f"{c['name']} {c['bundle']}".lower()
        if not any(word.lower() in hay for word in (*ignore, *IGNORE)):
            found.append(Capture(app=c["name"], binary=c["bundle"], source="microphone"))
    return found


# ---------------------------------------------------------------------- the equalizer
class TapEQ:
    """``pweq.PipeWireEQ`` for a Mac. ``state`` is what the helper says it does:

    waiting (no Spotify app), idle (it is quiet), listening (heard, plays by itself), playing (through the equalizer),
    silent (it plays but nothing arrives: macOS has not been allowed), gone (the output left), failed.
    """

    def __init__(self):
        self.gains, self.preamp, self.target = [0.0] * 10, 0.0, ""
        self.state, self.spec = "", ""
        self.refused = False  # nothing arrives though Spotify plays: until something does, no equalizer is promised
        self.on_state = lambda: None  # called on a thread of this object
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._listener = None
        self._quiet_until = 0.0

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def ensure(self, gains, preamp: float, target: str) -> bool:
        with self._lock:
            self.gains, self.preamp = list(gains), float(preamp)
            if target:
                self.target = target
            if self.running():
                return True
            if time.monotonic() < self._quiet_until:  # it just ended by itself: not in a loop
                return False
            self._quiet_until = time.monotonic() + 10
            try:
                self._proc = subprocess.Popen([helper(), "eq"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                              stderr=subprocess.PIPE, bufsize=0)
            except OSError:
                self._proc = None
                return False
            for read in (self._samples, self._events):
                threading.Thread(target=read, args=(self._proc,), name="omaamp-eq", daemon=True).start()
            return self._send(f"device {uid(self.target)}") and self._send_gains()

    def _send(self, line: str) -> bool:
        with self._lock:
            if not self.running():
                return False
            try:
                self._proc.stdin.write((line + "\n").encode())
            except OSError:
                return False
            return True

    def _send_gains(self) -> bool:
        return self._send("gains " + " ".join(f"{v:.2f}" for v in (self.preamp, *self.gains)))

    def set(self, gains, preamp: float) -> None:
        self.gains, self.preamp = list(gains), float(preamp)
        self._send_gains()

    def set_target(self, name: str) -> bool:
        there = uid(name)
        self.target = name
        return bool(there) and self._send(f"device {there}")

    def route_spotify(self) -> int:
        return 0  # the helper finds the Spotify app by itself

    def stop(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            self.state = ""
        self._quiet_until = 0.0
        if proc is None:
            return
        proc.terminate()  # it unmutes the Spotify app on its way out
        try:
            proc.wait(2)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _events(self, proc) -> None:
        for raw in proc.stderr:
            what, _, value = raw.decode("utf-8", "replace").strip().partition(" ")
            if what == "format" and value.isdigit():
                self.spec = f"float32le 2ch {value}Hz"
            elif what == "state" and proc is self._proc:
                self._now(value)
        if proc is self._proc:
            self._now("failed")

    def _now(self, state: str) -> None:
        self.state = state
        if state in ("silent", "failed"):
            self.refused = True
        elif state in ("listening", "playing"):
            self.refused = False
        self.on_state()

    def _samples(self, proc) -> None:
        data = b""
        while chunk := proc.stdout.read(HOP_BYTES - len(data)):
            data += chunk
            if len(data) == HOP_BYTES:
                if (listener := self._listener) is not None:
                    listener(np.frombuffer(data, dtype=np.float32).reshape(-1, 2))
                data = b""

    def listen(self, listener) -> None:
        self._listener = listener


class TapAnalyzer(Analyzer):
    """The analyzer on what the equalizer hears, instead of a ``pw-record`` of its own."""

    def __init__(self, eq: TapEQ, points: int = 160):
        super().__init__(points)
        self.eq = eq
        self._on = False
        self._last = 0.0

    @property
    def running(self) -> bool:
        return self._on and self.eq.running()

    def start(self, target: str = "") -> None:
        if not self._on:
            self._on = True
            self._last = time.monotonic()
            self.eq.listen(self._take)

    def stop(self) -> None:
        self._on = False
        self.eq.listen(None)

    def _take(self, stereo) -> None:
        now = time.monotonic()
        self.hop(stereo, now, min(0.2, now - self._last))
        self._last = now

    def fresh(self) -> bool:
        return self.eq.state in ("listening", "playing") and super().fresh()


def allow_listening() -> None:
    """Where macOS keeps the permission to hear another app."""
    host.open_url("x-apple.systempreferences:com.apple.preference.security?Privacy_AudioCapture")


class MacRoom(Room):
    """``room.Room`` on a microphone of the Mac."""

    def command(self, target: str) -> list[str]:
        return [helper(), "listen", target]


# --------------------------------------------------------------------------- bluetooth
class MacBluetooth:
    """``devices.bluez.BlueZ`` for a Mac: paired speakers, connect and disconnect.

    macOS asks before an app may use Bluetooth, so nothing is asked of it until the user looks for a Bluetooth
    speaker here. Pairing a new one stays with System Settings.
    """

    SETTINGS = "x-apple.systempreferences:com.apple.BluetoothSettings"

    def __init__(self, on_change=None, run=None, later=None):
        from gi.repository import GLib

        self.on_change = on_change or (lambda: None)
        self.devices: list = []
        self.asked = False
        self._run = run or self._helper
        self._later = later or (lambda fn, *a: GLib.idle_add(lambda: (fn(*a), False)[1]))

    @staticmethod
    def _helper(*args) -> tuple[bool, str]:
        try:
            p = subprocess.run([helper(), "bluetooth", *args], capture_output=True, text=True, timeout=40)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return p.returncode == 0, (p.stdout if p.returncode == 0 else p.stderr).strip()

    def start(self) -> None:
        pass

    stop = start

    def _thread(self, work) -> None:
        threading.Thread(target=work, name="omaamp-bluetooth", daemon=True).start()

    def refresh(self) -> None:
        def work():
            ok, out = self._run()
            self._later(self._got, out if ok else "[]")

        self.asked = True
        self._thread(work)

    def _got(self, out: str) -> None:
        from .devices.base import BtDevice

        try:
            found = [BtDevice(address=d["address"], name=d["name"], paired=True, connected=bool(d["connected"]),
                              trusted=True, battery=None, icon="audio" if d["audio"] else "")
                     for d in json.loads(out or "[]")]
        except (ValueError, KeyError, TypeError):
            return
        found.sort(key=lambda d: d.address)
        if found != self.devices:
            self.devices = found
            self.on_change()

    def _act(self, what: str, address: str, done, fail) -> None:
        def work():
            ok, out = self._run(what, address)
            self._later(ended, ok, out)

        def ended(ok, out):
            if ok and done:
                done()
            elif not ok and fail:
                fail(out or "Bluetooth did not answer")
            self.refresh()

        self._thread(work)

    def connect(self, address: str, done=None, fail=None) -> None:
        self._act("connect", address, done, fail)

    def disconnect(self, address: str, done=None, fail=None) -> None:
        self._act("disconnect", address, done, fail)

    def pair(self, address: str, done=None, fail=None) -> None:
        host.open_url(self.SETTINGS)

    def trust(self, address: str, on: bool) -> None:
        pass

    def scan(self, seconds: int = 20) -> None:
        self.refresh()
