"""Ask Hyprland whether this process has a window on a workspace that is shown.

Hyprland does not send xdg_toplevel's ``suspended`` state for windows on hidden
workspaces (checked on 0.56), so GTK cannot tell a tile on workspace 2 from one
in front of the user. The compositor's IPC socket can, in well under a
millisecond. Callers get None when Hyprland is not reachable.
"""

from __future__ import annotations

import json
import os
import socket


def _socket_path() -> str:
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not sig or not runtime:
        return ""
    return os.path.join(runtime, "hypr", sig, ".socket.sock")


def _query(command: str, path: str):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        sock.connect(path)
        sock.sendall(command.encode())
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return json.loads(b"".join(chunks))


def shown_workspaces(monitors: list[dict]) -> set[int]:
    shown: set[int] = set()
    for mon in monitors:
        if mon.get("disabled"):
            continue
        for key in ("activeWorkspace", "specialWorkspace"):
            ws_id = (mon.get(key) or {}).get("id")
            if ws_id:  # 0 means no special workspace is open on this monitor
                shown.add(ws_id)
    return shown


def on_screen(clients: list[dict], monitors: list[dict], pid: int) -> bool:
    shown = shown_workspaces(monitors)
    return any(
        c.get("pid") == pid and c.get("mapped", True) and not c.get("hidden")
        and (c.get("workspace") or {}).get("id") in shown
        for c in clients
    )


def window_on_screen(pid: int | None = None) -> bool | None:
    """True if a window of ``pid`` sits on a shown workspace; None if unknown."""
    path = _socket_path()
    if not path:
        return None
    try:
        clients = _query("j/clients", path)
        monitors = _query("j/monitors", path)
    except (OSError, ValueError):
        return None
    return on_screen(clients, monitors, os.getpid() if pid is None else pid)


def option(name: str, key: str, default):
    """One Hyprland setting, e.g. option("general:border_size", "int", 2); ``default`` when unreachable."""
    path = _socket_path()
    if not path:
        return default
    try:
        value = _query(f"j/getoption {name}", path).get(key)
    except (OSError, ValueError, AttributeError):
        return default
    return default if value is None else value
