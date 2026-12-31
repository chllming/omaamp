"""The scene process: python -m omaamp.scene.worker SOCKET_FD MEMORY_FD

It draws one frame per request and leaves when the player closes the socket.
"""

from __future__ import annotations

import sys
import time


def apply(world, event) -> None:
    kind, *args = event
    if kind == "cover":
        world.set_cover(*args)
    elif kind == "colors":
        world.recolour(*args)
    elif kind == "theme":
        world.theme(args[0])
    elif kind == "text":
        world.classics.write(args[0])
    elif kind == "poke":
        world.poke(args[0])


def serve(conn, frames, make_world) -> None:
    world = None
    while True:
        try:
            _kind, slot, state = conn.recv()
        except (EOFError, OSError):
            return
        t0 = time.perf_counter()
        w, h, ratio = state["size"]
        if world is None:
            world = make_world(w, h, ratio)
            world.go(state["mode"], True)
        world.resize(w, h, ratio)
        world.frame_on(*state["stage"])
        world.bling = state["bling"]
        if state.get("turn") is not None:
            world.yaw, world.pitch = state["turn"]
        for event in state.get("events", ()):
            apply(world, event)
        world.go(state["mode"])
        picture = world.draw(state["now"], state)
        ph, pw = picture.shape[:2]
        frames.write(slot, memoryview(picture if picture.flags.c_contiguous else picture.copy()).cast("B"))
        info = {"kick": float(world.kick), "burst": float(world.burst) if world.calm < 0.5 else 9.0, "yaw": world.yaw, "pitch": world.pitch,
                "ms": (time.perf_counter() - t0) * 1e3}
        try:
            conn.send(("done", slot, pw, ph, info))
        except (BrokenPipeError, OSError):
            return


def main(argv) -> int:
    from ..devices import libs
    from .link import Frames, connection

    conn, frames = connection(int(argv[1])), Frames(int(argv[2]))
    if libs.load("pygfx") is None:
        conn.send(("error", libs.missing_reason("pygfx")))
        return 1
    try:
        from .world import World, pick_adapter

        conn.send(("ready", pick_adapter()))
        serve(conn, frames, World)
    except (BrokenPipeError, ConnectionResetError):
        return 0
    except Exception as exc:  # noqa: BLE001 - the player decides whether to try again
        import traceback

        traceback.print_exc()
        try:
            conn.send(("error", f"{type(exc).__name__}: {exc}"))
        except OSError:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
