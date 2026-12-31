"""``omaamp --self-check``: can this copy run on this computer? The updater asks before it puts a new version in place.

It loads everything the player loads, without a window, a sound or the network. A missing 3D scene is no reason to
refuse: Omaamp has a flat one."""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    from . import __version__

    if sys.platform == "darwin":
        from . import macaudio, theme

        theme.bundled_mono()  # before GTK, as the player does
        if macaudio.helper():
            subprocess.run([macaudio.helper(), "filter"], capture_output=True, timeout=20)  # raises if it cannot run at all
    from . import app  # noqa: F401 - everything the player imports
    from .devices import libs

    for name in ("pykefcontrol", "soco", "pygfx"):
        if libs.load(name) is None:
            print(f"without {name}: {libs.missing_reason(name)}", file=sys.stderr)
    print(f"omaamp {__version__} ok")
    return 0
