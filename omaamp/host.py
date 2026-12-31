"""What differs between Omarchy and a Mac: this computer's name, opening links, and the Spotify app on it.

Omaamp is built for Omarchy. On a Mac the player, the library, the speakers on the network and the 3D scene are the
same; what needs PipeWire, systemd, BlueZ or D-Bus (the equalizer, the live analyzer, the microphone, Bluetooth and
AirPlay outputs, the call guard, the bar widget) is not there, and Omaamp does not offer it.
"""

from __future__ import annotations

import functools
import shutil
import socket
import subprocess
import sys
from pathlib import Path

MAC = sys.platform == "darwin"
SPOTIFY_DOWNLOAD = "https://www.spotify.com/download/mac/"
MAC_SPOTIFY = (Path("/Applications/Spotify.app"), Path.home() / "Applications/Spotify.app")


@functools.cache
def _mac_name() -> str:
    try:
        out = subprocess.run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True, text=True,
                             timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    return out or socket.gethostname().removesuffix(".local")


def name() -> str:
    """This computer as the Spotify app on it calls itself: the host name, on a Mac the computer's name."""
    return _mac_name() if MAC else socket.gethostname()


def spawn(*argv: str) -> bool:
    """Start something and forget it. False when it is not on this computer."""
    try:
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        return False
    return True


def open_url(url: str) -> bool:
    return spawn("/usr/bin/open" if MAC else "xdg-open", url)


def spotify_installed() -> bool:
    return any(p.is_dir() for p in MAC_SPOTIFY) if MAC else shutil.which("spotify") is not None


def spotify_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "Spotify" if MAC else "spotify"], capture_output=True,
                              timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def missing_spotify() -> str:
    """What to do when the Spotify app is not here."""
    return "get it from spotify.com/download" if MAC else "omarchy pkg add spotify"
