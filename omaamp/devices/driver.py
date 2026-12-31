"""What every speaker driver offers, and the plumbing that keeps their network I/O off the main loop."""

from __future__ import annotations

import asyncio
import logging
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Literal

from gi.repository import GLib

log = logging.getLogger(__name__)


@dataclass
class DspControl:
    """One of the speaker's own sound settings, as the EQ panel draws it."""

    key: str
    label: str
    kind: Literal["toggle", "steps"]
    values: list
    value: Any
    unit: str = ""
    default: Any = None


class Driver(ABC):
    """A speaker driver. Unsupported operations raise NotImplementedError; the hub hides them by caps."""

    volume_elsewhere = False  # True: volume belongs to another box (an amplifier); never send it anywhere
    active = False  # the speaker Spotify plays on right now (the hub sets it)

    def __init__(self, speaker, on_state: Callable):
        self.speaker = speaker
        self.on_state = on_state

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    def set_volume(self, pct: int) -> None:
        raise NotImplementedError

    def set_mute(self, on: bool) -> None:
        raise NotImplementedError

    def set_source(self, name: str) -> None:
        raise NotImplementedError

    def set_power(self, on: bool) -> None:
        raise NotImplementedError

    def sources(self) -> list[str]:
        return []

    def dsp_controls(self) -> list[DspControl]:
        return []

    def set_dsp(self, key: str, value) -> None:
        raise NotImplementedError


def _deliver(fn, value) -> bool:
    try:
        fn(value)
    except Exception:  # noqa: BLE001 - a UI callback must not kill the main loop
        log.exception("driver callback failed")
    return GLib.SOURCE_REMOVE


class AsyncWorker:
    """One daemon thread running an asyncio loop; results come back on the GLib main loop."""

    def __init__(self, name: str = "speaker"):
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, name=f"omaamp-{name}", daemon=True)
        self._thread.start()

    def submit(self, coro, done: Callable | None = None, fail: Callable | None = None):
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)

        def finished(fut):
            try:
                value = fut.result()
            except Exception as exc:  # noqa: BLE001
                if fail is not None:
                    GLib.idle_add(_deliver, fail, exc)
                else:
                    log.debug("speaker call failed: %s", exc)
                return
            if done is not None:
                GLib.idle_add(_deliver, done, value)

        future.add_done_callback(finished)
        return future

    def stop(self) -> None:
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=2)


class Backoff:
    """Reconnect delays: 2, 5, 15, then 60 s until reset."""

    def __init__(self, steps=(2, 5, 15, 60)):
        self.steps = tuple(steps)
        self._i = 0

    def next(self) -> float:
        delay = self.steps[min(self._i, len(self.steps) - 1)]
        self._i += 1
        return delay

    def reset(self) -> None:
        self._i = 0
