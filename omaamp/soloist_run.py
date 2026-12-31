"""Private Soloist launcher. Keep secrets out of unit files, output and exception text."""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import shutil
import stat
import subprocess
import time

from . import host, paths

KEY = paths.APP_CONFIG / "soloist.env"
DATA = paths.DATA_HOME / "omaamp/soloist"
STATE = paths.STATE_DIR / "soloist.json"
UNIT = "omaamp-soloist.service"


def device_name():
    return f"{host.name()} (Omaamp)"


def key(path=KEY):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
                return ""
            for line in f:
                if line.startswith("SOLOIST_API_KEY="):
                    return line.partition("=")[2].strip().strip('"\'')
    except (OSError, ValueError):
        pass
    return ""


def version():
    try:
        p = subprocess.run(["soloist", "--version"], capture_output=True, timeout=4, text=True)
        return (p.stdout or p.stderr).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def days_left(build, now=None):
    match = re.search(r"\bbuild\s+(\d{10})\b", build)
    if not match:
        return None
    age = (time.time() if now is None else now) - int(match[1])
    return math.ceil(90 - age / 86400)


def expired(build):
    left = days_left(build)
    if left is not None and left <= 0:
        return True
    try:
        state = json.loads(STATE.read_text())
        return state.get("expired", False) and state.get("version") == build
    except (OSError, ValueError, AttributeError):
        return False


def local_player_choice(prefs, installed, key_ok, expired):
    if prefs.get("local_player") != "desktop" and installed and key_ok and not expired:
        return "soloist"
    return "desktop"


def available(prefs):
    return local_player_choice(prefs, bool(shutil.which("soloist")), bool(key()), expired(version())) == "soloist"


def start():
    return available({}) and subprocess.run(
        ["systemctl", "--user", "start", "--no-block", UNIT], timeout=5, capture_output=True
    ).returncode == 0


async def authenticated():
    import aiohttp
    from .backends.soloist import endpoint, local_session
    try:
        async with asyncio.timeout(3), local_session() as session:
            async with session.ws_connect(endpoint(DATA)) as ws:
                event = await ws.receive_json()
                return event.get("type") == "auth_state" and event.get("logged_in")
    except (OSError, ValueError, TypeError, aiohttp.ClientError, TimeoutError):
        return False


def diagnose():
    if not shutil.which("soloist"):
        return "info", "optional player missing, using Spotify desktop"
    build = version()
    if expired(build):
        return "fail", "expired, update spotify-soloist-bin"
    left = days_left(build)
    if not key():
        return "warn", "create a private soloist.env (0600), then run omaamp setup"
    if not asyncio.run(authenticated()):
        return "warn", f"check {UNIT} and pair {device_name()} in Spotify"
    if left is None or left <= 14:
        return "warn", f"update spotify-soloist-bin ({left} days left)" if left is not None else "unknown build date"
    return "ok", f"paired, key present (0600), {left} days left"


def main():
    from . import dsp, outputs, pweq
    from .model import Prefs

    secret = key()
    if not secret or not shutil.which("soloist"):
        return 1
    build = version()
    if expired(build):
        return 10
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    prefs = Prefs()
    eq = pweq.PipeWireEQ()
    bands = prefs["eq_bands"] if prefs["eq_on"] else [0.] * 10
    pre = prefs["eq_preamp"] if prefs["eq_on"] else 0.
    if prefs["eq_auto_headroom"]:
        pre -= dsp.headroom_db(bands, pre)
    sink = pweq.destination(outputs.sinks(), prefs["local_sink"], outputs.default_sink())
    if not sink or not eq.ensure(bands, pre, sink):
        return 1
    try:
        result = subprocess.run(["soloist", "-n", device_name(), "-D", str(DATA),
                                 "-w", "127.0.0.1:0", "-d", pweq.INPUT, "-k", secret],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return 1
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"expired":result.returncode == 10, "version":build}))
    tmp.replace(STATE)
    return result.returncode
