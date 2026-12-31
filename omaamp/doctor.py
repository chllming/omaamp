"""`omaamp doctor`: what Omaamp needs on this machine, what is missing, and the fix.

Read-only: it never starts, stops or changes anything.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__, host, paths


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str


def _run(*argv: str, timeout: float = 5) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


class Probe:
    """The facts the checks need. Tests subclass it; every method tolerates a bare machine."""

    def soloist(self):
        from .soloist_run import diagnose
        return diagnose()

    def installed_version(self) -> str:
        res = _run("pacman", "-Q", "omaamp")
        if res is None or res.returncode != 0 or not res.stdout.split():
            return ""
        return res.stdout.split()[-1].rsplit("-", 1)[0]

    def spotify_connected(self) -> bool:
        from . import spotify as sp

        try:
            token = json.loads(sp.TOKEN_PATH.read_text())
        except (OSError, ValueError):
            return False
        cid = sp.read_client_id()
        return bool(cid and isinstance(token, dict) and token.get("refresh_token") and token.get("client_id") == cid)

    def quota_blocked_until(self) -> float:
        from . import spotify as sp

        try:
            return float(json.loads(sp.USAGE_PATH.read_text()).get("blocked_until") or 0.0)
        except (OSError, ValueError, AttributeError, TypeError):
            return 0.0

    def spotify_app(self) -> bool:
        return host.spotify_installed()

    def has_command(self, name: str) -> bool:
        return shutil.which(name) is not None

    def unit_active(self, unit: str) -> bool:
        res = _run("systemctl", "--user", "is-active", "--quiet", unit)
        return res is not None and res.returncode == 0

    def airplay_supported(self) -> bool:
        from . import outputs

        return outputs.airplay_supported()

    def airplay_enabled(self) -> bool:
        from . import outputs

        return outputs.airplay_enabled()

    def airplay_receivers(self) -> list[str]:
        from . import outputs

        return sorted(s.description for s in outputs.sinks() if s.kind == "airplay")

    def bluetooth_powered(self) -> bool | None:
        res = _run("bluetoothctl", "show")
        if res is None:
            return None
        return "Powered: yes" in res.stdout

    def hypr_module_present(self) -> bool:
        from . import setup

        return (setup.HYPR / "omaamp.lua").exists()

    def bar_widget_installed(self) -> bool:
        from . import setup

        return setup._on_bar()

    def speaker_libs(self) -> dict[str, str]:
        """Vendored library -> "" when it imports, else why not."""
        from .devices import libs

        return {name: "" if libs.load(name) is not None else (libs.missing_reason(name) or "missing")
                for name in ("pykefcontrol", "soco")}

    def scene(self) -> str:
        """Can the 3D scene draw here? The GPU's name, or "!" and why not. Asked in a process of its own."""
        code = ("from omaamp.devices import libs\nimport sys\n"
                "if libs.load('pygfx') is None: sys.exit(libs.missing_reason('pygfx'))\n"
                "from omaamp.scene.world import pick_adapter\nprint(pick_adapter())")
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        try:
            res = subprocess.run([os.environ.get("OMAAMP_PYTHON") or sys.executable, "-W", "ignore", "-P", "-c", code], capture_output=True, text=True,
                                 timeout=20, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            return f"!{exc}"
        lines = (res.stdout if res.returncode == 0 else res.stderr).strip().splitlines() or ["no answer"]
        return ("" if res.returncode == 0 else "!") + lines[-1]

    def room(self) -> tuple[str, list[str]]:
        """Whether the scene may listen, and the microphones it could use. Opens none."""
        from . import model, room

        try:
            choice = json.loads(model.PREFS_PATH.read_text()).get("room", "ask")
        except (OSError, ValueError, AttributeError):
            choice = "ask"
        return choice, [m.description for m in room.mics()] if choice == "on" else []

    def avahi_active(self) -> bool:
        res = _run("systemctl", "is-active", "--quiet", "avahi-daemon")
        return res is not None and res.returncode == 0

    def driver_speakers(self) -> list[tuple[str, str, str, bool]]:
        """(name, kind, address, reachable) for each KEF and Sonos speaker on the network."""
        out, seen = [], set()
        for kind, stype, port in (("kef", "_kef-info._tcp", 80), ("sonos", "_sonos._tcp", 1400)):
            res = _run("avahi-browse", "-prtk", stype, timeout=6)
            if res is None or res.returncode != 0:
                continue
            for name, address in browse_records(res.stdout):
                if (kind, address) in seen:
                    continue
                seen.add((kind, address))
                out.append((name, kind, address, _reachable(address, port)))
        return out


def browse_records(stdout: str) -> list[tuple[str, str]]:
    """`avahi-browse -prtk` output -> (name after the @, IPv4 address) for each resolved record."""
    out = []
    for line in stdout.splitlines():
        f = line.split(";")
        if len(f) < 9 or f[0] != "=" or f[2] != "IPv4":
            continue
        name = re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), f[3])  # avahi escapes as \DDD
        out.append((name.split("@", 1)[-1], f[7]))
    return out


def _reachable(address: str, port: int) -> bool:
    try:
        with socket.create_connection((address, port), timeout=2):
            return True
    except OSError:
        return False


KIND_LABELS = {"kef": "KEF", "sonos": "Sonos"}
LIB_ROLES = {"pykefcontrol": "KEF", "soco": "Sonos"}


def _libs(probe: Probe) -> Check:
    missing = {name: why for name, why in probe.speaker_libs().items() if why}
    if missing:
        names = ", ".join(f"{n} ({why})" for n, why in sorted(missing.items()))
        roles = " and ".join(LIB_ROLES[n] for n in sorted(missing))
        return Check("speaker-libs", "warn", f"cannot load {names}: {roles} speakers use Spotify Connect only "
                                             "(reinstall the omaamp package)")
    return Check("speaker-libs", "ok", "pykefcontrol and soco load")


def _scene(probe: Probe) -> Check:
    scene = probe.scene()
    if scene.startswith("!"):
        return Check("3d-scene", "warn", f"unavailable, the flat visualizer is used: {scene[1:]}")
    return Check("3d-scene", "ok", scene)


def run_checks(probe: Probe) -> list[Check]:
    checks = []

    installed = probe.installed_version()
    if host.MAC:
        checks.append(Check("app", "ok", f"omaamp {__version__}"))
    elif paths.OWN:
        checks.append(Check("package", "ok", f"omaamp {__version__}, your own copy, which keeps itself up to date"))
    elif not installed:
        checks.append(Check("package", "warn", f"running {__version__} from a checkout; the omaamp package is not installed"))
    elif installed != __version__:
        checks.append(Check("package", "warn", f"installed {installed}, but this is {__version__}; restart Omaamp"))
    else:
        checks.append(Check("package", "ok", f"omaamp {installed}"))

    if probe.spotify_connected():
        checks.append(Check("spotify-account", "ok", "connected"))
    else:
        checks.append(Check("spotify-account", "fail", "not connected: open Omaamp and press Connect Spotify"))

    until = probe.quota_blocked_until()
    if until > time.time():
        checks.append(Check("web-api-quota", "warn",
                            f"Spotify blocked Web API calls; blocked until {time.strftime('%H:%M', time.localtime(until))}"))
    else:
        checks.append(Check("web-api-quota", "ok", "not blocked"))

    if probe.spotify_app():
        checks.append(Check("spotify-app", "ok", "installed (plays on this computer)"))
    else:
        checks.append(Check("spotify-app", "warn", f"missing; to play on this computer: {host.missing_spotify()}"))

    if host.MAC:  # the rest is Omarchy: its sound system, its services, its desktop
        return checks + [_libs(probe), _scene(probe)]

    checks.append(Check("soloist", *probe.soloist()))

    if not probe.airplay_supported():
        checks.append(Check("airplay", "warn", "pipewire-zeroconf is not installed: omarchy pkg add pipewire-zeroconf"))
    else:
        if probe.airplay_enabled():
            found = probe.airplay_receivers()
            checks.append(Check("airplay", "ok", "discovery on · " + (", ".join(found) if found
                                                                    else "no receivers found yet")))
        else:
            checks.append(Check("airplay", "ok", "discovery off (Output panel: Find AirPlay)"))

    powered = probe.bluetooth_powered()
    if powered is None:
        checks.append(Check("bluetooth", "warn", "bluetoothctl not found (bluez-utils)"))
    elif powered:
        checks.append(Check("bluetooth", "ok", "adapter on"))
    else:
        checks.append(Check("bluetooth", "warn", "adapter off: turn it on in Omarchy's Bluetooth panel"))

    checks += [_libs(probe), _scene(probe)]
    choice, found = probe.room()
    if choice != "on":
        checks.append(Check("microphone", "ok", "off, the scene simulates speakers it cannot hear" if choice == "off"
                                                else "not asked yet: click \"use mic?\" while a speaker plays"))
    elif found:
        checks.append(Check("microphone", "ok", f"listens for the beat while a speaker plays · {', '.join(found)}"))
    else:
        checks.append(Check("microphone", "warn", "on, but no microphone was found"))
    if probe.avahi_active():
        checks.append(Check("avahi", "ok", "avahi-daemon running"))
    else:
        checks.append(Check("avahi", "warn", "avahi-daemon is not running, so speakers on the network are not found: "
                                             "sudo systemctl enable --now avahi-daemon"))
    speakers = probe.driver_speakers()
    down = [(n, k, a) for n, k, a, ok in speakers if not ok]
    if down:
        checks.append(Check("speakers", "warn", "; ".join(f"{n} ({KIND_LABELS.get(k, k)}) not reachable at {a}"
                                                          for n, k, a in down)))
    elif speakers:
        checks.append(Check("speakers", "ok", ", ".join(f"{n} ({KIND_LABELS.get(k, k)})" for n, k, _a, _ok in speakers)
                            + " reachable"))
    else:
        checks.append(Check("speakers", "ok", "no KEF or Sonos speakers found on the network"))

    if probe.unit_active("omaamp-callguard.service"):
        checks.append(Check("callguard", "ok", "pausing during calls"))
    else:
        checks.append(Check("callguard", "warn", "not running; it starts with Omaamp (or run omaamp setup)"))

    if probe.hypr_module_present():
        checks.append(Check("hyprland-rule", "ok", "~/.config/hypr/omaamp.lua"))
    else:
        checks.append(Check("hyprland-rule", "warn", "missing: run omaamp setup"))

    if probe.bar_widget_installed():
        checks.append(Check("bar-widget", "ok", "on the bar"))
    else:
        checks.append(Check("bar-widget", "warn", "not on the bar: run omaamp setup"))
    return checks


def main(argv: list[str], probe: Probe | None = None) -> int:
    checks = run_checks(probe or Probe())
    for c in checks:
        print(f"{c.status:<5} {c.name:<16} {c.detail}")
    return 1 if any(c.status == "fail" for c in checks) else 0
