"""Theme: colour roles from the active Omarchy theme, and Omarchy's font.

"auto" follows Omarchy, live. Night and Day are Omaamp's own (palettes.py), the same under every theme.
look.py turns the roles into the window's CSS.
"""

from __future__ import annotations

import functools
import os
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from gi.repository import Gio, GLib

from . import host
from .palettes import DAY, NIGHT

STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
CURRENT_DIR = STATE_HOME / "omarchy" / "current"
COLORS_FILE = CURRENT_DIR / "theme" / "colors.toml"
FONT_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "fontconfig"  # omarchy font set

THEME_CHOICES = [
    ("auto", "Light or dark like macOS" if host.MAC else "Omarchy theme"),
    ("neon", "Night"),
    ("day", "Day"),
]


def hex_to_rgb(value: str) -> tuple[float, float, float]:
    value = value.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    try:
        return tuple(int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (1.0, 0.0, 1.0)


def rgb_to_hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in c[:3])


def mix(a, b, t: float):
    return tuple(a[i] * (1.0 - t) + b[i] * t for i in range(3))


def luminance(c) -> float:
    def lin(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(v) for v in c[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


@dataclass
class Fonts:
    mono: str = "monospace"


@dataclass
class Palette:
    roles: dict = field(default_factory=lambda: dict(NIGHT))
    name: str = "Night"
    dark: bool = True
    glow: bool = True
    fonts: Fonts = field(default_factory=Fonts)

    def hex(self, key: str) -> str:
        return self.roles.get(key) or NIGHT.get(key) or "#ff00ff"

    def rgb(self, key: str):
        return hex_to_rgb(self.hex(key))

    def __getattr__(self, key: str):
        roles = self.__dict__.get("roles") or {}
        if key in roles or key in NIGHT:
            return self.rgb(key)
        raise AttributeError(key)


# ---------------------------------------------------------------- Omarchy
def read_omarchy() -> tuple[dict, str]:
    colors: dict[str, str] = {}
    name = ""
    try:
        data = tomllib.loads(COLORS_FILE.read_text())
        colors = {k: v for k, v in data.items() if isinstance(v, str)}
    except (OSError, tomllib.TOMLDecodeError):
        pass
    try:
        name = (CURRENT_DIR / "theme.name").read_text().strip()
    except OSError:
        pass
    return colors, name


def omarchy_is_dark(colors: dict) -> bool:
    bg = colors.get("background") or colors.get("color0")
    if not bg:
        return True
    return luminance(hex_to_rgb(bg)) < 0.5


def roles_from_omarchy(c: dict) -> dict:
    """Derive Omaamp's roles from any Omarchy colors.toml (new or old format)."""

    def pick(*keys, default=None):
        for k in keys:
            v = c.get(k)
            if isinstance(v, str) and v.startswith("#"):
                return hex_to_rgb(v)
        return default

    dark = omarchy_is_dark(c)
    bg = pick("background", "color0", default=(0.1, 0.1, 0.15) if dark else (0.95, 0.95, 0.96))
    fg = pick("bright_foreground", "foreground", "color15" if dark else "color7",
              default=(0.95, 0.95, 0.97) if dark else (0.12, 0.12, 0.15))
    if contrast(fg, bg) < 7:
        fg = (0.96, 0.95, 1.0) if dark else (0.12, 0.13, 0.17)
    ink = (0, 0, 0) if not dark else (1, 1, 1)
    deep = (0, 0, 0)
    frame = pick("darker_background", default=mix(bg, deep, 0.35) if dark else mix(bg, (0.2, 0.22, 0.3), 0.09))
    raised = pick("lighter_background", default=mix(bg, ink, 0.06))
    accent = pick("accent", "color4", default=(0.48, 0.64, 0.97))
    if contrast(accent, bg) < 3:
        accent = pick("blue", "color4", "color5", default=accent)
    if contrast(accent, bg) < 3:
        accent = mix(accent, fg, 0.5)

    def ink_for(*keys, default):
        col = pick(*keys, default=default)
        return col if contrast(col, bg) >= 3 else mix(col, fg, 0.45)

    roles = {
        "bg": bg,
        "frame": frame,
        "raised": raised,
        "lifted": mix(bg, ink, 0.12),
        "rule": mix(bg, fg, 0.18),
        "rule_strong": mix(bg, fg, 0.45),
        "fg": fg,
        "muted": mix(fg, bg, 0.22),
        "faint": mix(fg, bg, 0.38),
        "withheld": mix(fg, bg, 0.45),
        "accent": accent,
        "on_accent": bg if contrast(bg, accent) >= contrast(fg, accent) else fg,
        "focus": accent,
        "success": ink_for("green", "color2", default=(0.4, 0.7, 0.3)),
        "warning": ink_for("yellow", "color3", default=(0.85, 0.65, 0.2)),
        "danger": ink_for("red", "color1", default=(0.9, 0.3, 0.4)),
        "info": ink_for("cyan", "color6", default=(0.3, 0.7, 0.8)),
        "reasoning": ink_for("magenta", "color5", default=(0.6, 0.5, 0.9)),
        "selection": pick("selection", default=mix(bg, accent, 0.25)),
        "selection_fg": fg,
        "grad_a": accent,
        "grad_b": pick("magenta", "color5", default=accent),
        "led_low": pick("green", "color2", "bright_green", default=(0.5, 0.8, 0.3)),
        "led_mid": pick("yellow", "color3", default=(0.9, 0.75, 0.3)),
        "led_high": pick("red", "color1", default=(0.9, 0.35, 0.4)),
    }
    out = {k: rgb_to_hex(v) for k, v in roles.items()}
    out["_dark"] = dark
    out["_glow"] = dark
    return out


# ------------------------------------------------------------------ fonts
def omarchy_mono() -> str:
    try:
        out = subprocess.run(["omarchy", "font", "current"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out and "\n" not in out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return "monospace"


@functools.cache
def bundled_mono() -> str:
    """The Mac app brings Omarchy's default font with it: Omaamp's icons are its glyphs. Only this process sees it."""
    import ctypes

    found = False
    try:
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ct = ctypes.CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
        url_for = cf.CFURLCreateFromFileSystemRepresentation
        url_for.restype, url_for.argtypes = ctypes.c_void_p, (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool)
        register = ct.CTFontManagerRegisterFontsForURL
        register.restype, register.argtypes = ctypes.c_bool, (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p)
        cf.CFRelease.restype, cf.CFRelease.argtypes = None, (ctypes.c_void_p,)
        for path in sorted(Path(os.environ.get("OMAAMP_FONTS") or "/nonexistent").glob("*.ttf")):
            raw = os.fsencode(path)
            url = url_for(None, raw, len(raw), False)
            found = register(url, 1, None) or found  # 1: for this process
            cf.CFRelease(url)
    except (OSError, AttributeError) as exc:
        print(f"omaamp: its font did not load: {exc}", file=sys.stderr)
    return "JetBrainsMono Nerd Font" if found else "Menlo"


def resolve_fonts() -> Fonts:
    return Fonts(mono=bundled_mono() if host.MAC else omarchy_mono())


# -------------------------------------------------------------- resolving
def mac_is_light() -> bool:
    """macOS writes "Dark" here in dark mode, and nothing in light mode."""
    try:
        return "Dark" not in subprocess.run(["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
                                            capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return False


def load_palette(choice: str = "auto", fonts: Fonts | None = None) -> Palette:
    fonts = fonts or resolve_fonts()
    if choice in ("neon", "day"):
        roles, label = (dict(NIGHT), "Night") if choice == "neon" else (dict(DAY), "Day")
    else:
        colors, name = read_omarchy()
        if host.MAC:
            light = mac_is_light()
            roles, label = dict(DAY if light else NIGHT), "Day" if light else "Night"
        elif colors:
            roles, label = roles_from_omarchy(colors), name or "Omarchy theme"
        else:  # no Omarchy here
            roles, label = dict(NIGHT), "Night"
    return Palette(roles=roles, name=label, dark=bool(roles["_dark"]), glow=bool(roles["_glow"]), fonts=fonts)


class ThemeWatcher:
    """Calls ``callback()`` (debounced) after the Omarchy theme or font changes."""

    def __init__(self, callback):
        self._callback = callback
        self._monitors: list[Gio.FileMonitor] = []
        self._pending = 0
        if host.MAC:
            self._light = mac_is_light()
            GLib.timeout_add_seconds(5, self._check_mac)
            return
        for path in (CURRENT_DIR, CURRENT_DIR / "theme", COLORS_FILE, FONT_DIR):
            try:
                gfile = Gio.File.new_for_path(str(path))
                if path.suffix:
                    mon = gfile.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
                else:
                    mon = gfile.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                mon.connect("changed", self._on_changed)
                self._monitors.append(mon)
            except GLib.Error:
                continue

    def _check_mac(self):
        """macOS tells GTK nothing about a switch between light and dark."""
        if (light := mac_is_light()) != self._light:
            self._light = light
            self._callback()
        return GLib.SOURCE_CONTINUE

    def _on_changed(self, *_args):
        if self._pending:
            GLib.source_remove(self._pending)
        self._pending = GLib.timeout_add(350, self._fire)

    def _fire(self):
        self._pending = 0
        self._callback()
        return GLib.SOURCE_REMOVE
