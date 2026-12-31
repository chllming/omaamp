"""Vendored libraries (SoCo and pykefcontrol for speakers, pygfx for the scene): installed to /usr/lib/omaamp/vendor, or ./vendor in a checkout.

load() returns None when a library is missing, so Omaamp keeps working with Spotify Connect alone.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)
VENDOR_DIRS = (Path(os.environ.get("OMAAMP_VENDOR") or "/usr/lib/omaamp/vendor"), Path(__file__).resolve().parents[2] / "vendor")
if VENDOR_DIRS[1].is_dir() and not os.environ.get("OMAAMP_VENDOR"):  # this copy's own, whatever else is installed
    VENDOR_DIRS = VENDOR_DIRS[1:]
_missing: dict[str, str] = {}


def _add_paths() -> None:
    """Put the vendor directory first: it holds only the pinned libraries, and a system-wide
    copy (an AUR python-soco, say) must not replace the pinned version."""
    for d in reversed(VENDOR_DIRS):
        if d.is_dir() and str(d) not in sys.path:
            sys.path.insert(0, str(d))


def load(name: str):
    """Import a vendored library, or None (the reason is kept for `omaamp doctor`)."""
    _add_paths()
    try:
        return importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - ImportError, or a broken dependency underneath it
        if name not in _missing:
            log.info("vendored library %s unavailable: %s", name, exc)
        _missing[name] = f"{type(exc).__name__}: {exc}"
        return None


def missing_reason(name: str) -> str:
    return _missing.get(name, "")
