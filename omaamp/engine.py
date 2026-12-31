"""cliamp IPC v2 client.

cliamp (shipped with Omarchy) does the actual Spotify streaming through
go-librespot, its own EQ and FFT, and exposes newline-delimited JSON over
``~/.config/omaamp/engine/cliamp.sock`` (the embedded engine's own home). Omaamp
is only a skin on top of that socket.

Three kinds of connection are used, each on its own thread so the GTK main
loop never blocks:

* short-lived request connections for operations (submit, then poll the job);
* one long-lived subscription for runtime snapshots (state, playlist, EQ ...);
* one long-lived connection polling ``spectrum.get`` while audio is playing.

Results are delivered back on the GTK main loop with ``GLib.idle_add``.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gi.repository import GLib

from . import paths

SOCKET_PATH = paths.ENGINE_SOCKET
PID_PATH = paths.ENGINE_PID
CREDENTIALS_PATH = paths.ENGINE_CREDENTIALS
ENGINE_UNIT = paths.ENGINE_UNIT

TOPICS = ["runtime.state", "runtime.playback", "runtime.playlist", "runtime.settings"]
TERMINAL_JOB_STATES = {"succeeded", "failed", "canceled"}


class EngineError(Exception):
    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(detail or message)
        self.code = code
        self.message = message
        self.detail = detail

    @property
    def needs_auth(self) -> bool:
        text = f"{self.message} {self.detail}".lower()
        return "sign-in required" in text or "needs auth" in text or "sign in" in text

    def __str__(self) -> str:
        return self.detail or self.message or self.code


class _Conn:
    """A blocking NDJSON request/response connection."""

    def __init__(self, path: Path, timeout: float):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(timeout)
        self.sock.connect(str(path))
        self.file = self.sock.makefile("rwb")

    def send(self, obj: dict) -> None:
        self.file.write((json.dumps(obj, separators=(",", ":")) + "\n").encode())
        self.file.flush()

    def recv(self) -> dict:
        line = self.file.readline()
        if not line:
            raise ConnectionError("cliamp closed the connection")
        return json.loads(line)

    def request(self, obj: dict) -> dict:
        self.send(obj)
        return self.recv()

    def close(self) -> None:
        for closer in (self.file.close, self.sock.close):
            try:
                closer()
            except OSError:
                pass


def socket_alive(path: Path = SOCKET_PATH) -> bool:
    try:
        conn = _Conn(path, 0.5)
    except OSError:
        return False
    conn.close()
    return True


def engine_unit_installed() -> bool:
    unit_dirs = [
        paths.CONFIG_HOME / "systemd/user",
        Path("/usr/lib/systemd/user"),
        Path("/etc/systemd/user"),
    ]
    return any((d / ENGINE_UNIT).exists() for d in unit_dirs)


def engine_unit_active() -> bool:
    try:
        res = subprocess.run(["systemctl", "--user", "is-active", "--quiet", ENGINE_UNIT], timeout=3)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def engine_pid() -> int | None:
    try:
        return int(PID_PATH.read_text().strip())
    except (OSError, ValueError):
        return None


def cliamp_running() -> bool:
    """True if Omaamp's own engine (daemon or the sign-in TUI) is alive.

    The engine writes its PID next to its private socket, so a cliamp the user
    runs on their own (Super+Shift+Alt+M) never counts.
    """
    pid = engine_pid()
    if not pid:
        return False
    try:
        comm = Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return False
    return comm.startswith("cliamp")


def start_engine() -> str:
    """Start Omaamp's headless engine. Returns how it was started."""
    paths.ensure_engine_dir()
    if engine_unit_installed():
        subprocess.Popen(["systemctl", "--user", "start", ENGINE_UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "systemd"
    wrapper = paths.ENGINE_WRAPPER
    argv = [str(wrapper)] if wrapper.exists() else [paths.cliamp_binary(), "--daemon"]
    if not wrapper.exists() and not shutil.which(argv[0]):
        raise FileNotFoundError("no cliamp engine found (install the omaamp package)")
    subprocess.Popen(argv, env=paths.engine_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return "spawn"


def stop_engine() -> bool:
    """Stop Omaamp's engine (systemd unit, or the spawned daemon by PID)."""
    if engine_unit_active():
        subprocess.Popen(["systemctl", "--user", "stop", ENGINE_UNIT], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    if cliamp_running():
        try:
            os.kill(engine_pid(), 15)
            return True
        except (OSError, TypeError):
            return False
    return False


class Engine:
    """Threaded cliamp client. Callbacks always run on the GTK main loop."""

    def __init__(self, on_snapshot, on_connection, path: Path = SOCKET_PATH):
        self.path = path
        self._on_snapshot = on_snapshot
        self._on_connection = on_connection
        self._ids = itertools.count(1)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="omaamp-ipc")
        self._stop = threading.Event()
        self._spectrum_wanted = threading.Event()
        self._bands: list[float] = []
        self._bands_time = 0.0
        self.connected = False
        self.autostart = True
        self._autostart_hold_until = 0.0
        self._last_autostart = 0.0
        self._threads = [
            threading.Thread(target=self._event_loop, name="omaamp-events", daemon=True),
            threading.Thread(target=self._spectrum_loop, name="omaamp-spectrum", daemon=True),
        ]

    # ----------------------------------------------------------------- control
    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        self._spectrum_wanted.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def hold_autostart(self, seconds: float) -> None:
        """Do not auto-start the daemon for a while (e.g. TUI sign-in)."""
        self._autostart_hold_until = time.monotonic() + seconds

    def set_spectrum_active(self, active: bool) -> None:
        if active:
            self._spectrum_wanted.set()
        else:
            self._spectrum_wanted.clear()

    def bands(self) -> tuple[list[float], float]:
        return self._bands, self._bands_time

    # --------------------------------------------------------------- requests
    def _next_id(self) -> str:
        return f"omaamp-{next(self._ids)}"

    def call(self, operation: str, params: dict | None = None, done=None, fail=None, timeout: float = 90.0):
        """Submit ``operation`` and deliver ``(result, snapshot)`` to ``done``."""

        def work():
            return self.call_sync(operation, params, timeout)

        self._submit(work, done, fail)

    def state(self, done=None, fail=None):
        def work():
            conn = _Conn(self.path, 5)
            try:
                resp = conn.request({"version": 2, "id": self._next_id(), "method": "state.get"})
            finally:
                conn.close()
            if not resp.get("ok"):
                err = resp.get("error") or {}
                raise EngineError(err.get("code", "error"), err.get("message", ""), err.get("detail", ""))
            return resp.get("snapshot") or {}

        self._submit(work, done, fail)

    def _submit(self, work, done, fail):
        def deliver(future):
            try:
                value = future.result()
            except Exception as exc:  # noqa: BLE001 - surfaced to the UI
                if fail:
                    GLib.idle_add(_call_once, fail, exc)
                return
            if done:
                GLib.idle_add(_call_once, done, value)

        try:
            self._pool.submit(work).add_done_callback(deliver)
        except RuntimeError:
            pass  # pool shut down

    def call_sync(self, operation: str, params: dict | None, timeout: float = 90.0):
        conn = _Conn(self.path, min(timeout, 15.0))
        try:
            resp = conn.request(
                {
                    "version": 2,
                    "id": self._next_id(),
                    "method": "operation.submit",
                    "operation": operation,
                    "params": params or {},
                }
            )
            if not resp.get("ok"):
                err = resp.get("error") or {}
                raise EngineError(err.get("code", "error"), err.get("message", ""), err.get("detail", ""))
            job = resp.get("job") or {}
            deadline = time.monotonic() + timeout
            delay = 0.015
            while job.get("state") not in TERMINAL_JOB_STATES:
                if time.monotonic() > deadline:
                    try:
                        conn.request({"version": 2, "id": self._next_id(), "method": "job.cancel", "job_id": job.get("id")})
                    except OSError:
                        pass
                    raise EngineError("timeout", f"{operation} timed out")
                time.sleep(delay)
                delay = min(delay * 1.6, 0.25)
                resp = conn.request({"version": 2, "id": self._next_id(), "method": "job.get", "job_id": job.get("id")})
                if not resp.get("ok"):
                    err = resp.get("error") or {}
                    raise EngineError(err.get("code", "error"), err.get("message", ""), err.get("detail", ""))
                job = resp.get("job") or {}
        finally:
            conn.close()
        if job.get("state") != "succeeded":
            err = job.get("error") or {}
            raise EngineError(err.get("code", job.get("state", "failed")), err.get("message", ""), err.get("detail", ""))
        return job.get("result") or {}, job.get("snapshot")

    # ----------------------------------------------------------------- events
    def _set_connected(self, value: bool) -> None:
        if value != self.connected:
            self.connected = value
            GLib.idle_add(_call_once, self._on_connection, value)

    def _maybe_autostart(self) -> None:
        now = time.monotonic()
        if not self.autostart or now < self._autostart_hold_until:
            return
        if now - self._last_autostart < 8.0:
            return
        self._last_autostart = now
        if cliamp_running():
            return  # a TUI or daemon is still starting/stopping; wait for it
        try:
            start_engine()
        except (OSError, FileNotFoundError):
            pass

    def _event_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn = _Conn(self.path, 5)
            except OSError:
                self._set_connected(False)
                self._maybe_autostart()
                self._stop.wait(0.4)
                continue
            try:
                ack = conn.request(
                    {"version": 2, "id": self._next_id(), "method": "subscribe", "topics": TOPICS}
                )
                if not ack.get("ok"):
                    raise ConnectionError("subscribe rejected")
                conn.sock.settimeout(None)
                self._set_connected(True)
                last_revision = None
                while not self._stop.is_set():
                    event = conn.recv()
                    name = event.get("event", "")
                    if name == "system.overflow":
                        break
                    data = event.get("data")
                    if not isinstance(data, dict) or "revision" not in data:
                        continue
                    key = (data.get("revision"), data.get("playlist_revision"))
                    if key == last_revision:
                        continue  # same snapshot replayed on another topic
                    last_revision = key
                    GLib.idle_add(_call_once, self._on_snapshot, data)
            except (OSError, ValueError, ConnectionError):
                pass
            finally:
                conn.close()
            self._set_connected(False)
            self._stop.wait(0.3)

    # --------------------------------------------------------------- spectrum
    def _spectrum_loop(self) -> None:
        conn = None
        frame = 1.0 / 30.0
        while not self._stop.is_set():
            if not self._spectrum_wanted.is_set():
                if conn:
                    conn.close()
                    conn = None
                self._bands = []
                self._spectrum_wanted.wait(1.0)
                continue
            started = time.monotonic()
            try:
                if conn is None:
                    conn = _Conn(self.path, 2)
                resp = conn.request({"version": 2, "id": "vis", "method": "spectrum.get"})
                result = resp.get("result") or {}
                bands = result.get("bands")
                if isinstance(bands, list):
                    self._bands = [float(b) for b in bands]
                    self._bands_time = time.monotonic()
            except (OSError, ValueError, ConnectionError):
                if conn:
                    conn.close()
                conn = None
                self._stop.wait(0.5)
                continue
            spent = time.monotonic() - started
            if spent < frame:
                time.sleep(frame - spent)
        if conn:
            conn.close()


def _call_once(fn, *args):
    try:
        fn(*args)
    except Exception:  # noqa: BLE001 - keep the main loop alive, but show the bug
        traceback.print_exc()
    return GLib.SOURCE_REMOVE
