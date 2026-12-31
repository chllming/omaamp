"""How the player and the scene process talk: messages over a socket pair, pixels through shared memory.

Player to scene: ("frame", slot, state)   Scene to player: ("ready", gpu name) | ("done", slot, w, h, info) | ("error", text)
Two slots, so the scene never draws into the picture the player is still copying.
"""

from __future__ import annotations

import mmap
import os
import tempfile
from multiprocessing.connection import Connection

MAX_PIXELS = 2_300_000  # about 1080 x 2100: past this the scene is drawn at a lower scale
SLOTS = 2
SLOT_BYTES = (MAX_PIXELS + 100_000) * 4


def scale_for(w: int, h: int, scale: float) -> float:
    """Pixels per logical pixel that keep a w x h window inside the budget."""
    return min(float(scale), (MAX_PIXELS / max(1, w * h)) ** 0.5)


def shared_file() -> int:
    """Memory without a name that another process can map; a Mac has no memfd, there it is an unlinked file."""
    if hasattr(os, "memfd_create"):
        return os.memfd_create("omaamp-scene")
    fd, path = tempfile.mkstemp(prefix="omaamp-scene-")
    os.unlink(path)
    return fd


class Frames:
    """The two shared picture slots."""

    def __init__(self, fd: int | None = None):
        self.fd = shared_file() if fd is None else fd
        if fd is None:
            os.ftruncate(self.fd, SLOT_BYTES * SLOTS)
        self._map = mmap.mmap(self.fd, SLOT_BYTES * SLOTS)

    def write(self, slot: int, data) -> None:
        if len(data) > SLOT_BYTES:
            raise ValueError("frame larger than its slot")
        at = slot * SLOT_BYTES
        self._map[at:at + len(data)] = data

    def read(self, slot: int, size: int) -> bytes:
        at = slot * SLOT_BYTES
        return self._map[at:at + min(size, SLOT_BYTES)]

    def close(self) -> None:
        self._map.close()
        os.close(self.fd)


def connection(fd: int) -> Connection:
    return Connection(fd)
