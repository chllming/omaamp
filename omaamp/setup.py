"""``omaamp setup``: per-user desktop integration, and ``--remove``.

A pacman package installs files system-wide but never edits a user's config, so this step wires Omaamp into the
user's Hyprland and the Omarchy bar. For a copy from npm and for a checkout it also installs the user-level
launcher, desktop entry and services that the package would provide.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import paths

HYPR = paths.CONFIG_HOME / "hypr"
HYPR_ENTRY = HYPR / "hyprland.lua"
REQUIRE = 'require("hypr.omaamp")'
COMMENT = "-- Omaamp window rule and Super+Shift+M (managed by `omaamp setup`; undo: omaamp setup --remove)"
ANCHOR = "-- Keep all ordinary workspaces fitted"  # that module, for those who have it, must stay last

PLUGIN_ID = "christianlanng.omaamp"
PLUGIN_LINK = paths.CONFIG_HOME / "omarchy/plugins" / PLUGIN_ID
SHELL_JSON = paths.CONFIG_HOME / "omarchy/shell.json"

USER_FILES = {
    "launcher": paths.HOME / ".local/bin/omaamp",
    "desktop": paths.DATA_HOME / "applications/christianlanng.Omaamp.desktop",
    "icon": paths.DATA_HOME / "icons/hicolor/scalable/apps/omaamp.svg",
    "unit": paths.CONFIG_HOME / "systemd/user/omaamp-engine.service",
    "guard": paths.CONFIG_HOME / "systemd/user/omaamp-callguard.service",
    "soloist": paths.CONFIG_HOME / "systemd/user/omaamp-soloist.service",
}


def say(msg: str) -> None:
    print(f"  {msg}")


def run(*argv, check=False) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), capture_output=True, text=True, check=check)


def template(name: str) -> Path:
    for candidate in (paths.SHARE / name, paths.SHARE / "hypr" / name):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(name)


def remove_path(path: Path) -> bool:
    if path.is_symlink() or path.is_file():
        path.unlink()
        return True
    if path.is_dir():
        shutil.rmtree(path)
        return True
    return False


# ------------------------------------------------------------------ hypr
def _strip_lines(text: str, *needles: str) -> str:
    """Drop our managed lines and the one blank line we add after them."""
    out: list[str] = []
    skip_blank = False
    for line in text.splitlines():
        if any(line.strip() == n or line.startswith(n) for n in needles):
            skip_blank = True
            continue
        if skip_blank and not line.strip():
            skip_blank = False
            continue
        skip_blank = False
        out.append(line)
    return "\n".join(out).rstrip("\n") + "\n"


def install_hypr(launcher: Path) -> None:
    if not HYPR_ENTRY.exists():
        say("Hyprland Lua config not found; skipped the window rule and Super+Shift+M")
        return
    module = HYPR / "omaamp.lua"
    module.write_text(template("omaamp.lua").read_text().replace("@OMAAMP_BIN@", str(launcher)))
    say(f"wrote {module}")
    text = HYPR_ENTRY.read_text()
    cleaned = _strip_lines(text, COMMENT, REQUIRE)
    if ANCHOR in cleaned:
        new = cleaned.replace(ANCHOR, f"{COMMENT}\n{REQUIRE}\n\n{ANCHOR}", 1)
    else:
        new = cleaned.rstrip("\n") + f"\n\n{COMMENT}\n{REQUIRE}\n"
    if new != text:
        backup = HYPR_ENTRY.with_name(f"hyprland.lua.before-omaamp-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(HYPR_ENTRY, backup)
        HYPR_ENTRY.write_text(new)
        say(f"updated {HYPR_ENTRY} (backup: {backup.name})")
    else:
        say(f"{HYPR_ENTRY} already loads hypr.omaamp")
    reload_hypr()


def remove_hypr() -> None:
    if HYPR_ENTRY.exists():
        text = HYPR_ENTRY.read_text()
        new = _strip_lines(text, COMMENT, REQUIRE)
        if new != text:
            shutil.copy2(HYPR_ENTRY, HYPR_ENTRY.with_name(f"hyprland.lua.before-omaamp-remove-{time.strftime('%Y%m%d-%H%M%S')}"))
            HYPR_ENTRY.write_text(new)
            say(f"removed {REQUIRE} from {HYPR_ENTRY}")
    if remove_path(HYPR / "omaamp.lua"):
        say("removed hypr/omaamp.lua")
    reload_hypr()


def reload_hypr() -> None:
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not shutil.which("hyprctl"):
        say("Hyprland not running here; reload it later with: hyprctl reload")
        return
    run("hyprctl", "reload")
    errors = run("hyprctl", "configerrors").stdout.strip()
    if errors:
        say(f"hyprctl configerrors reported:\n{errors}")
    else:
        say("Hyprland reloaded, no config errors")


# ------------------------------------------------------------ bar widget
def _on_bar() -> bool:
    try:
        import json

        layout = json.loads(SHELL_JSON.read_text()).get("bar", {}).get("layout", {})
        return any((i if isinstance(i, str) else (i or {}).get("id")) == PLUGIN_ID
                   for section in layout.values() for i in section)
    except (OSError, ValueError, AttributeError):
        return False


def install_bar_widget() -> None:
    """Link the Omaamp bar widget into the Omarchy shell and place it."""
    source = (paths.LASTING / "share/omaamp" if paths.OWN else paths.SHARE) / "shell-plugin"
    if not (paths.CONFIG_HOME / "omarchy").is_dir() or not source.is_dir():
        say("Omarchy shell not found; skipped the bar widget")
        return
    PLUGIN_LINK.parent.mkdir(parents=True, exist_ok=True)
    if PLUGIN_LINK.is_symlink() or not PLUGIN_LINK.exists():
        if PLUGIN_LINK.is_symlink() and os.readlink(PLUGIN_LINK) == str(source):
            pass
        else:
            if PLUGIN_LINK.is_symlink():
                PLUGIN_LINK.unlink()
            PLUGIN_LINK.symlink_to(source)
            say(f"bar widget: {PLUGIN_LINK} -> {source}")
    else:
        say(f"bar widget: {PLUGIN_LINK} is your own folder; left as it is")
    if _on_bar():
        say("bar widget already on the bar")
        return
    if not shutil.which("omarchy"):
        return
    for _ in range(10):  # the shell rescans plugins a moment after the link appears
        res = run("omarchy", "bar", "put", PLUGIN_ID, "--after", "omarchy.network")
        if res.returncode == 0 and "not a known widget" not in (res.stdout + res.stderr):
            say("bar widget placed after Network (move it with: omarchy bar move christianlanng.omaamp ...)")
            return
        time.sleep(1)
    say("bar widget installed; add it with: omarchy bar put christianlanng.omaamp")


def remove_bar_widget() -> None:
    if shutil.which("omarchy") and _on_bar():
        run("omarchy", "plugin", "disable", PLUGIN_ID)
        say("bar widget removed from the bar")
    if PLUGIN_LINK.is_symlink():
        PLUGIN_LINK.unlink()


def seed_callguard_status() -> None:
    status = paths.STATE_DIR / "callguard.json"
    if not status.exists():
        paths.STATE_DIR.mkdir(parents=True, exist_ok=True)
        status.write_text('{"enabled": true, "in_call": false, "paused_for_call": false, "app": ""}')


# ---------------------------------------------------------- user files
def install_checkout_files() -> None:
    """User-level stand-ins for what the package installs: for a checkout, and for a copy from npm."""
    root = paths.LASTING if paths.OWN else paths.PKG_ROOT
    engine = root / ("lib/omaamp/omaamp-engine" if paths.OWN else "bin/omaamp-engine")
    launcher = USER_FILES["launcher"]
    launcher.parent.mkdir(parents=True, exist_ok=True)
    if launcher.is_symlink() or launcher.exists():
        launcher.unlink()
    launcher.symlink_to(root / "bin/omaamp")
    desktop = USER_FILES["desktop"]
    desktop.parent.mkdir(parents=True, exist_ok=True)
    desktop.write_text(template("christianlanng.Omaamp.desktop").read_text().replace("@OMAAMP_BIN@", str(launcher)))
    USER_FILES["icon"].parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template("omaamp.svg"), USER_FILES["icon"])
    unit = USER_FILES["unit"]
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(template("omaamp-engine.service").read_text().replace("@OMAAMP_ENGINE@", str(engine)))
    USER_FILES["guard"].write_text(template("omaamp-callguard.service").read_text().replace("@OMAAMP_BIN@", str(root / "bin/omaamp")))
    if paths.OWN:
        USER_FILES["soloist"].write_text(template("omaamp-soloist.service").read_text().replace("@OMAAMP_BIN@", str(root / "bin/omaamp")))
    run("systemctl", "--user", "daemon-reload")
    if shutil.which("update-desktop-database"):
        run("update-desktop-database", "-q", str(desktop.parent))
    say(f"launcher, desktop entry and services point at {root}")


def remove_checkout_files() -> None:
    """Drop user-level copies that would shadow the package's files."""
    removed = []
    launcher = USER_FILES["launcher"]
    if launcher.is_symlink() and "/usr/" not in os.readlink(launcher):
        launcher.unlink()
        removed.append("launcher")
    for key in ("desktop", "icon", "unit", "guard", "soloist"):
        if remove_path(USER_FILES[key]):
            removed.append(key)
    if removed:
        run("systemctl", "--user", "daemon-reload")
        say("removed user-level copies that would shadow the package: " + ", ".join(removed))


# ----------------------------------------------------------------- main
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="omaamp setup", description=__doc__.split("\n\n")[0])
    parser.add_argument("--remove", action="store_true", help="undo the per-user integration (keeps your data)")
    parser.add_argument("--no-hypr", action="store_true", help="leave Hyprland config alone")
    parser.add_argument("--no-bar", action="store_true", help="leave the Omarchy bar alone")
    args = parser.parse_args(argv)
    packaged = Path("/usr/lib/omaamp/omaamp/setup.py")
    system = paths.INSTALLED and not paths.OWN
    if (not paths.INSTALLED or paths.OWN) and packaged.exists() and not os.environ.get("OMAAMP_DEV"):
        # ~/.local/bin/omaamp (a checkout) comes first in PATH; the package wins.
        if os.environ.get("OMAAMP_HANDOVER"):
            print(f"error: /usr/bin/omaamp still loaded {paths.PKG_ROOT}; "
                  "set OMAAMP_DEV=1 to set that one up on purpose", file=sys.stderr)
            return 1
        print("The omaamp package is installed; handing over to /usr/bin/omaamp setup")
        env = dict(os.environ, OMAAMP_HANDOVER="1")
        os.execve("/usr/bin/omaamp", ["/usr/bin/omaamp", "setup", *argv], env)
    mode = "package" if system else f"yours ({paths.LASTING})" if paths.OWN else f"checkout ({paths.PKG_ROOT})"
    print(f"Omaamp setup · {mode}")

    if args.remove:
        run("systemctl", "--user", "disable", "--now", "omaamp-soloist.service")
        if run("systemctl", "--user", "is-active", "--quiet", paths.ENGINE_UNIT).returncode == 0:
            run("systemctl", "--user", "stop", paths.ENGINE_UNIT)
            say("stopped the engine")
        if not args.no_hypr:
            remove_hypr()
        remove_bar_widget()
        if not system:
            for key in ("launcher", "desktop", "icon", "unit", "guard", "soloist"):
                remove_path(USER_FILES[key])
            run("systemctl", "--user", "daemon-reload")
            say("removed the launcher, desktop entry and services")
        say(f"kept your data: {paths.ENGINE_DIR}, {paths.STATE_DIR}")
        return 0

    if system:
        remove_checkout_files()
    else:
        install_checkout_files()
    paths.ensure_engine_dir()
    seed_callguard_status()
    if paths.INSTALLED and shutil.which("soloist"):
        from .soloist_run import key, UNIT
        say("Soloist uses a key in its process arguments. Local users may see it.")
        if key():
            if run("systemctl", "--user", "enable", UNIT).returncode:
                say("Could not enable Soloist. Check your user services.")
        else:
            say("Create ~/.config/omaamp/soloist.env (0600) with SOLOIST_API_KEY and rerun setup. Pair in Spotify.")
    say(f"engine home: {paths.ENGINE_DIR}")
    if not args.no_hypr:
        install_hypr(paths.LAUNCHER if system else USER_FILES["launcher"])
    if not args.no_bar:
        install_bar_widget()
    if run("systemctl", "--user", "is-active", "--quiet", paths.ENGINE_UNIT).returncode == 0:
        run("systemctl", "--user", "start", "omaamp-callguard.service")  # engine already up
    print("Done. Super+Shift+M or the app launcher opens Omaamp; first run shows Connect Spotify.")
    return 0
