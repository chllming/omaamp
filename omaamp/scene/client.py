"""The player's side of the scene: start it, hand it one frame at a time, survive its failures.

Nothing here imports the 3D libraries, so a broken GPU stack can only ever cost the picture.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

from gi.repository import GLib

from .link import Frames, connection, scale_for

HANG_S = 6.0  # a frame that takes longer means the process is stuck
START_S = 30.0  # the first frame compiles shaders
IDLE_S = 30.0  # nobody looked for this long: give the GPU memory back
FAILS, FAIL_WINDOW = 3, 60.0


def command() -> list[str]:
    # a Mac app is its own Python and has no such options: it names the plain one beside it
    return [os.environ.get("OMAAMP_PYTHON") or sys.executable, "-W", "ignore", "-P", "-m", "omaamp.scene.worker"]


class Scene:
    """States: off (not started), starting, on, failed (gave up; the GTK visualizer takes over)."""

    def __init__(self, on_frame, on_state=None, argv=None, clock=time.monotonic):
        self.on_frame, self.on_state = on_frame, on_state or (lambda state: None)
        self._argv, self._clock = argv or command(), clock
        self.state, self.gpu, self.error = "off", "", ""
        self.info = {"kick": 0.0, "burst": 9.0, "yaw": 0.0, "pitch": 0.0, "ms": 0.0}
        self.memory: Frames | None = None
        self._proc = self._conn = None
        self._watch = self._timer = 0
        self._slot, self._busy_at = 0, None
        self._first = True
        self._used = 0.0
        self._fails: list[float] = []
        self._events: list[tuple] = []
        self._sticky: dict[str, tuple] = {}  # what a new process must be told: cover, colours, theme

    # ------------------------------------------------------------- telling it things
    def tell(self, *event) -> None:
        """Queue an event for the next frame. Cover, colours, theme and text also reach a restarted scene."""
        if event[0] in ("cover", "colors", "theme", "text"):
            self._sticky[event[0]] = event
            self._events = [e for e in self._events if e[0] != event[0]]
        if self.state in ("starting", "on"):
            self._events.append(event)

    @property
    def ready(self) -> bool:
        return self.state == "on" and self._busy_at is None

    def submit(self, w: int, h: int, scale: float, stage, mode: int, feed: dict) -> bool:
        """Ask for a frame. False when the scene is starting, busy or gone."""
        self._used = self._clock()
        if self.state == "off":
            self.start()
        if not self.ready:
            return False
        events, self._events = self._events, []
        state = dict(feed, size=(w, h, scale_for(w, h, scale)), stage=stage, mode=mode, events=events)
        self._slot ^= 1
        try:
            self._conn.send(("frame", self._slot, state))
        except OSError as exc:
            self._failed(str(exc))
            return False
        self._busy_at = self._clock()
        return True

    # ------------------------------------------------------------- process
    def start(self) -> None:
        if self.state in ("starting", "on", "failed"):
            return
        ours, theirs = socket.socketpair()
        self.memory = Frames()
        env = dict(os.environ)
        root = str(Path(__file__).resolve().parents[2])
        env["PYTHONPATH"] = root + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        fds = (theirs.fileno(), self.memory.fd)
        try:
            self._proc = subprocess.Popen([*self._argv, *map(str, fds)], pass_fds=fds, env=env,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        except OSError as exc:
            ours.close()
            theirs.close()
            self._failed(str(exc))
            return
        theirs.close()
        self._conn = connection(ours.detach())
        self._events = [("theme", *self._sticky["theme"][1:])] if "theme" in self._sticky else []
        if "colors" in self._sticky:
            self._events.append(("colors", self._sticky["colors"][1], False))
        if "cover" in self._sticky:
            self._events.append(("cover", self._sticky["cover"][1], False))
        if "text" in self._sticky:
            self._events.append(self._sticky["text"])
        self._first, self._busy_at = True, self._clock()
        self._watch = GLib.unix_fd_add_full(GLib.PRIORITY_DEFAULT, self._conn.fileno(),
                                            GLib.IOCondition.IN | GLib.IOCondition.HUP, self._readable)
        self._timer = GLib.timeout_add_seconds(2, self._check)
        self._set("starting")

    def _readable(self, *_args):
        try:
            while self._conn is not None and self._conn.poll():
                self._got(self._conn.recv())
        except (EOFError, OSError):
            if self._conn is not None:
                self._failed("the scene process ended")
        return GLib.SOURCE_CONTINUE if self._conn is not None else GLib.SOURCE_REMOVE

    def _got(self, message) -> None:
        kind = message[0]
        if kind == "ready":
            self.gpu, self._busy_at = message[1], None
            self._set("on")
        elif kind == "done":
            _kind, slot, w, h, self.info = message
            self._busy_at, self._first = None, False
            self.on_frame(self.memory.read(slot, w * h * 4), w, h)
        elif kind == "error":
            self._failed(message[1])

    def _check(self):
        now = self._clock()
        if self._busy_at is not None and now - self._busy_at > (START_S if self._first else HANG_S):
            self._failed("the scene stopped answering")
        elif self.state == "on" and now - self._used > IDLE_S:
            self.stop()
        return GLib.SOURCE_CONTINUE if self._conn is not None else GLib.SOURCE_REMOVE

    def _failed(self, why: str) -> None:
        now = self._clock()
        self.error = why
        print(f"omaamp: 3D scene: {why}", file=sys.stderr)
        self._fails = [t for t in self._fails if now - t < FAIL_WINDOW] + [now]
        self._close()
        self._set("failed" if len(self._fails) >= FAILS else "off")

    def retry(self) -> None:
        """Start again after giving up (the user asked, from the menu)."""
        self._fails = []
        if self.state == "failed":
            self._set("off")

    def stop(self) -> None:
        self._close()
        if self.state != "failed":
            self._set("off")

    def _close(self) -> None:
        for source in (self._watch, self._timer):
            if source and (found := GLib.MainContext.default().find_source_by_id(source)) and not found.is_destroyed():
                GLib.source_remove(source)
        self._watch = self._timer = 0
        conn, self._conn = self._conn, None
        if conn is not None:
            conn.close()
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.terminate()
            GLib.timeout_add(1500, _reap, proc)
        if self.memory is not None:
            self.memory.close()
            self.memory = None
        self._busy_at = None

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.on_state(state)


def _reap(proc):
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    return GLib.SOURCE_REMOVE
