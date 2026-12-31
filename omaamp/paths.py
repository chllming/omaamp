"""Where Omaamp keeps things, for both the installed package and a checkout.

Installed (pacman package ``omaamp``):

    /usr/bin/omaamp                       launcher
    /usr/lib/omaamp/omaamp/               this Python package
    /usr/lib/omaamp/cliamp                embedded cliamp engine (pinned, patched)
    /usr/lib/omaamp/omaamp-engine         engine wrapper (isolated config, MPRIS name)
    /usr/lib/systemd/user/omaamp-engine.service
    /usr/share/omaamp/                    engine config template, Hyprland module

Installed from npm (see update.py) the same tree is in ~/.local/share/omaamp/app/VERSION instead of /usr, and
``current`` beside it points at the version in use.

From a checkout, ``bin/`` and ``data/`` in the repository stand in for the
library and share directories, and the engine falls back to the system cliamp.

Per user:

    ~/.config/omaamp/engine/              the engine's own cliamp home (config,
                                          socket, Spotify credentials, playlists)
    ~/.local/state/omaamp/                prefs.json, spotify-token.json (0600)
    ~/.cache/omaamp/img/                  artwork cache

On a Mac all of it is inside Omaamp.app, which sets OMAAMP_SHARE and OMAAMP_VENDOR (packaging/mac), and per
user in ~/Library/Application Support/omaamp and ~/Library/Caches/omaamp. There is no engine.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

HOME = Path.home()
_MAC = sys.platform == "darwin"  # there, the places a Mac app keeps its things
_SUPPORT = HOME / "Library/Application Support"
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or (_SUPPORT if _MAC else HOME / ".config"))
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or (_SUPPORT if _MAC else HOME / ".local/state"))
CACHE_HOME = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ("Library/Caches" if _MAC else ".cache"))
DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share")

PKG_ROOT = Path(__file__).resolve().parent.parent
INSTALLED = not (PKG_ROOT / "data").is_dir()
PREFIX = PKG_ROOT.parents[1] if INSTALLED and PKG_ROOT.parent.name == "lib" else Path("/usr")
OWN = INSTALLED and not _MAC and PREFIX != Path("/usr")  # the user's own copy, which keeps itself up to date
LASTING = PREFIX.parent / "current" if OWN else PREFIX  # the same after an update: for units, links and menus
LIBEXEC = Path(os.environ.get("OMAAMP_LIBEXEC") or (PREFIX / "lib/omaamp" if INSTALLED else PKG_ROOT / "bin"))
SHARE = Path(os.environ.get("OMAAMP_SHARE") or (PREFIX / "share/omaamp" if INSTALLED else PKG_ROOT / "data"))
LAUNCHER = HOME / ".local/bin/omaamp" if OWN else PREFIX / "bin/omaamp" if INSTALLED else PKG_ROOT / "bin/omaamp"
ENGINE_WRAPPER = LIBEXEC / "omaamp-engine"
ENGINE_UNIT = "omaamp-engine.service"

APP_CONFIG = CONFIG_HOME / "omaamp"
ENGINE_DIR = Path(os.environ.get("OMAAMP_ENGINE_DIR") or APP_CONFIG / "engine")
ENGINE_SOCKET = ENGINE_DIR / "cliamp.sock"
ENGINE_PID = ENGINE_DIR / "cliamp.sock.pid"
ENGINE_CONFIG = ENGINE_DIR / "config.toml"
ENGINE_CREDENTIALS = ENGINE_DIR / "spotify_credentials.json"

STATE_DIR = STATE_HOME / "omaamp"
CACHE_DIR = CACHE_HOME / "omaamp"

MPRIS_NAME = "omaamp"
MPRIS_IDENTITY = "Omaamp"
APP_ID = "christianlanng.Omaamp"


def cliamp_binary() -> str:
    """The embedded engine when installed, else a system cliamp."""
    override = os.environ.get("OMAAMP_CLIAMP")
    if override:
        return override
    embedded = LIBEXEC / "cliamp"
    if embedded.exists():
        return str(embedded)
    return shutil.which("cliamp") or "cliamp"


def engine_env(base: dict | None = None) -> dict:
    """Environment that points cliamp at Omaamp's private engine home."""
    env = dict(os.environ if base is None else base)
    env["CLIAMP_CONFIG_DIR"] = str(ENGINE_DIR)
    env["CLIAMP_MPRIS_NAME"] = MPRIS_NAME
    env["CLIAMP_MPRIS_IDENTITY"] = MPRIS_IDENTITY
    env["CLIAMP_MPRIS_DESKTOP"] = APP_ID
    return env


def ensure_engine_dir() -> None:
    """Create the engine home and seed its config from the template."""
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(ENGINE_DIR, 0o700)
    if not ENGINE_CONFIG.exists():
        template = SHARE / "engine-config.toml"
        text = template.read_text() if template.exists() else '[spotify]\nbitrate = 320\n'
        fd = os.open(ENGINE_CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
