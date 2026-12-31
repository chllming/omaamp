"""How Omaamp looks: the Omarchy theme's colours and font, Hyprland's own border, gaps and rounding.

Everything on screen is drawn from here, so a theme switch or a different gap size simply shows up.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass

from . import hypr
from .theme import contrast, hex_to_rgb, luminance, mix, read_omarchy, rgb_to_hex

SIZES = {"compact": 11, "reading": 12, "large": 14}
HUES = [p + h for p in ("", "bright_") for h in ("red", "orange", "yellow", "green", "cyan", "blue", "magenta")]
HUES += [f"color{i}" for i in range(1, 15)]


@dataclass
class Metrics:
    gap: int = 5
    border: int = 2
    rounding: int = 0
    idle: tuple = (0.35, 0.35, 0.35)
    idle_alpha: float = 0.67


def _first_int(value, default: int) -> int:
    try:
        return max(0, int(str(value).split()[0]))
    except (ValueError, IndexError):
        return default


def desktop_metrics() -> Metrics:
    m = Metrics()
    m.gap = min(16, _first_int(hypr.option("general:gaps_in", "css", m.gap), m.gap))
    m.border = min(6, _first_int(hypr.option("general:border_size", "int", m.border), m.border))
    m.rounding = min(24, _first_int(hypr.option("decoration:rounding", "int", m.rounding), m.rounding))
    argb = str(hypr.option("general:col.inactive_border", "gradient", "aa595959")).split()[0]
    if len(argb) == 8:
        try:
            m.idle, m.idle_alpha = hex_to_rgb(argb[2:]), int(argb[:2], 16) / 255
        except ValueError:
            pass
    return m


def scene_stops(accent, colors: dict) -> list:
    """The scene's gradient: the accent, with the theme's nearest hue on either side of it."""
    def hsv(c):
        return colorsys.rgb_to_hsv(*c)

    def turn(c):
        return (hsv(c)[0] - hsv(accent)[0] + 0.5) % 1 - 0.5

    def rich(c):
        h, s, v = hsv(c)
        return colorsys.hsv_to_rgb(h, max(s, 0.74) if s > 0.12 else s, max(v, 0.92))

    found = [hex_to_rgb(colors[k]) for k in HUES if k in colors]
    found = [c for c in found if hsv(c)[1] > 0.15 and hsv(c)[2] > 0.35 and 0.035 < abs(turn(c)) < 0.42]
    below = sorted((c for c in found if turn(c) < 0), key=turn, reverse=True)
    above = sorted((c for c in found if turn(c) > 0), key=turn)
    low = below[0] if below else above[-1] if above else accent
    high = above[0] if above else below[-1] if below else accent
    return [(0.0, rich(high)), (0.5, rich(accent)), (1.0, rich(low))]


class Look:
    def __init__(self, pal, text_size: str = "reading", metrics: Metrics | None = None, colors: dict | None = None):
        self.pal, self.metrics = pal, metrics or desktop_metrics()
        colors = read_omarchy()[0] if colors is None else colors
        self.size = SIZES.get(text_size, SIZES["reading"])
        self.font, self.name = pal.fonts.mono, pal.name
        self.bg, self.fg, self.accent = pal.bg, pal.fg, pal.accent
        self.dark = luminance(self.bg) < 0.4
        self.bright = mix(self.fg, (1, 1, 1), 0.5) if self.dark else self.fg
        # secondary text: as quiet as it can be while staying readable (4.5:1) on a tile
        t = 0.42
        while t > 0 and contrast(mix(self.fg, self.bg, t), self.bg) < 4.7:
            t -= 0.03
        self.dim = mix(self.fg, self.bg, max(0.0, t))
        self.warn, self.bad, self.good = pal.warning, pal.danger, pal.success
        self.stops = scene_stops(self.accent, colors)

    def tint(self, tile: str) -> float:
        """How much of the theme's background covers the scene behind a tile."""
        if not self.dark:
            return 0.88
        return {"list": 0.68, "keys": 0.86, "stage": 0.0}.get(tile, 0.60)

    def css(self) -> str:
        x, s = rgb_to_hex, self.size
        fg, dim, acc, bg, bright = x(self.fg), x(self.dim), x(self.accent), x(self.bg), x(self.bright)
        line, lift = f"alpha({fg},.18)", x(mix(self.bg, self.fg, 0.06))
        r = min(self.metrics.rounding, 8)
        ease = "160ms cubic-bezier(.23,1,.32,1)"
        # the stage is a dark room under every theme, so its labels are light ones
        night, moon = (bg, dim) if self.dark else ("#0d0d14", "#a9abb8")
        glow = acc if contrast(self.accent, hex_to_rgb(night)) >= 5 else x(mix(self.accent, (1, 1, 1), 0.45))
        on_acc = x(self.pal.on_accent)
        return f"""
window.omaamp {{ background:{bg}; }}
.omaamp headerbar {{ background:{bg}; border:none; box-shadow:none; min-height:28px; padding:0; }}
.omaamp *, popover.omaamp *, .omaamp-output * {{ font-family:"{self.font}",monospace; font-size:{s}px; color:{fg}; letter-spacing:0; }}
.omaamp label.head {{ font-size:{s + 3}px; font-weight:700; color:{bright}; }}
.omaamp .dim, .omaamp .sub, .omaamp .num, .omaamp .hint {{ color:{dim}; }}
.omaamp .acc {{ color:{acc}; }} .omaamp .warn {{ color:{x(self.warn)}; }}
.omaamp .error {{ color:{x(self.bad)}; }} .omaamp .ok {{ color:{x(self.good)}; }}
.omaamp button {{ background:none; border:none; box-shadow:none; outline:none; border-radius:{r}px; padding:1px 7px; min-height:{s + 12}px; min-width:0; font-weight:normal; }}
/* direct children only: a menu opened from a button hangs inside it and must not take its colours */
.omaamp button > label, .omaamp button image {{ transition:color {ease}; }}
.omaamp button:hover > label, .omaamp button:hover > box > label, .omaamp button.lit > label, .omaamp button:checked > label, .omaamp button.accent > label,
.omaamp button:hover image, .omaamp button.lit image {{ color:{acc}; }}
.omaamp button:active > label {{ color:{bright}; }}
.omaamp button:focus-visible {{ background:alpha({acc},.18); }}
.omaamp button.plain {{ padding-left:0; padding-right:0; }}
.omaamp button.icon > label {{ font-size:{s + 7}px; }} .omaamp button.small > label {{ font-size:{s + 3}px; }}
.omaamp button.quiet > label, .omaamp button.quiet > box > label {{ color:{dim}; }} .omaamp button.quiet:hover > label, .omaamp button.quiet:hover > box > label, .omaamp button.quiet.lit > label {{ color:{acc}; }}
.omaamp button.tab {{ padding:1px 0; margin-right:14px; border-bottom:2px solid transparent; transition:border-color {ease}; }}
.omaamp .slim button.tab {{ margin-right:7px; }}
.omaamp button.tab > label {{ color:{dim}; }} .omaamp button.tab:checked > label {{ color:{acc}; }}
.omaamp button.tab.none:not(:checked) {{ opacity:.45; }}
.omaamp button.tab:checked {{ border-bottom-color:{acc}; }}
.omaamp listview, .omaamp gridview, .omaamp scrolledwindow, .omaamp viewport, .omaamp listview > row, .omaamp gridview > child {{ background:none; }}
.omaamp listview > row {{ padding:4px 10px 4px 8px; border-left:2px solid transparent; border-radius:0; min-height:0; outline:none; transition:background {ease}; }}
.omaamp listview.dense > row {{ padding:1px 10px 1px 8px; }}
.omaamp listview > row:hover, .omaamp gridview > child:hover {{ background:alpha({fg},.07); }}
.omaamp listview > row:selected, .omaamp gridview > child:selected {{ background:alpha({acc},.16); }}
.omaamp listview > row:selected {{ border-left-color:{acc}; }}
.omaamp gridview > child {{ padding:5px; border-radius:{r}px; outline:none; transition:background {ease}; }}
.omaamp row label.title, .omaamp gridview label.title {{ font-weight:600; }}
.omaamp .current label.title {{ color:{acc}; }}
.omaamp .section label.title {{ color:{dim}; font-weight:normal; }}
.omaamp .thumb {{ border-radius:{r}px; background:{lift}; }}
.omaamp entry, .omaamp-output entry {{ background:none; border:none; box-shadow:none; outline:none; border-radius:0; min-height:{s + 18}px; padding:0; caret-color:{acc}; }}
.omaamp entry placeholder {{ color:{dim}; }} .omaamp entry selection {{ background:alpha({acc},.4); }}
.omaamp .find {{ border-bottom:1px solid {line}; padding:0 10px; transition:border-color {ease}; }}
.omaamp .find:focus-within {{ border-bottom-color:{acc}; }} .omaamp .find .slash {{ color:{acc}; }}
.omaamp .bar {{ padding:3px 10px; }}
.omaamp .chip {{ color:{dim}; border:1px solid {line}; border-radius:{r}px; padding:0 6px; margin:0 4px 4px 0; }}
.omaamp .label {{ color:{dim}; }}
.omaamp scrollbar, .omaamp scrollbar trough, .omaamp-output scrollbar {{ background:none; border:none; box-shadow:none; }}
.omaamp scrollbar slider, .omaamp-output scrollbar slider {{ background:alpha({fg},.35); border-radius:0; border:none; margin:0; min-width:3px; min-height:28px; }}
.omaamp scrollbar slider:hover {{ background:{acc}; }}
.omaamp dropdown > button {{ padding:0 8px; }}
.omaamp .setup {{ padding:12px; }} .omaamp .setup .h1 {{ font-size:{s + 3}px; font-weight:700; color:{bright}; }}
.omaamp .setup entry {{ border:1px solid {line}; padding:0 8px; }} .omaamp .setup entry:focus-within {{ border-color:{acc}; }}
.omaamp .setup .step {{ color:{on_acc}; background:{acc}; padding:1px 7px; }}
.omaamp .setup .code {{ background:{lift}; border:1px solid {line}; padding:2px 6px; }}
.omaamp .setup button {{ border:1px solid {line}; }} .omaamp .setup button:hover, .omaamp .setup button.accent {{ border-color:{acc}; }}
.omaamp .key {{ color:{acc}; }}
.omaamp .shade {{ background:linear-gradient(to top, alpha({night},.82), alpha({night},.5) 55%, alpha({night},0)); padding:14px 2px 2px 8px; }}
.omaamp .shade > label {{ color:{moon}; }} .omaamp .shade button.quiet > label {{ color:{moon}; }}
.omaamp .shade > label.acc, .omaamp .shade button.quiet:hover > label, .omaamp .shade button.quiet.lit > label {{ color:{glow}; }}
.omaamp .step-row {{ padding:0 10px; }}
popover.omaamp, popover.omaamp-output {{ background:none; }}
popover.omaamp > contents, popover.omaamp-output > contents {{ background:{bg}; border:{max(1, self.metrics.border)}px solid {acc}; border-radius:{self.metrics.rounding}px; box-shadow:none; padding:5px; }}
popover.omaamp modelbutton {{ border-radius:0; padding:3px 9px; min-height:{s + 9}px; outline:none; }}
popover.omaamp modelbutton:hover, popover.omaamp modelbutton:focus {{ background:alpha({acc},.18); }}
popover.omaamp modelbutton check:checked, popover.omaamp modelbutton radio:checked {{ color:{acc}; }}
popover.omaamp modelbutton accelerator {{ color:{dim}; }}
popover.omaamp separator {{ background:{line}; min-height:1px; margin:4px 0; }}
.omaamp-output .sub, .omaamp-output .dim, .omaamp-output .heading {{ color:{dim}; }}
.omaamp-output .heading {{ padding:6px 4px 2px 4px; }}
.omaamp-output .icon {{ font-size:{s + 7}px; min-width:26px; }} .omaamp-output .name {{ font-weight:600; }}
.omaamp-output .card {{ padding:4px 6px; border-left:2px solid transparent; }}
.omaamp-output .card.active {{ border-left-color:{acc}; background:alpha({acc},.12); }} .omaamp-output .card.active .name {{ color:{acc}; }}
.omaamp-output button {{ background:none; border:none; box-shadow:none; border-radius:0; padding:1px 7px; min-height:{s + 11}px; min-width:0; font-weight:normal; }}
.omaamp-output button:hover {{ background:alpha({acc},.18); }} .omaamp-output button.on, .omaamp-output button.on label {{ color:{acc}; }}
.omaamp-output .foot button {{ border:1px solid {line}; }}
.omaamp-output .change-name {{ border:1px solid {line}; padding:0 6px; }} .omaamp-output .change-name:focus-within {{ border-color:{acc}; }}
.omaamp-output switch {{ background:{lift}; border:1px solid {line}; border-radius:0; }} .omaamp-output switch:checked {{ background:{acc}; }}
.omaamp-output switch slider {{ background:{fg}; border-radius:0; box-shadow:none; }}
.omaamp-output checkbutton radio {{ background:none; border:1px solid {line}; border-radius:99px; box-shadow:none; color:transparent; }}
.omaamp-output checkbutton radio:checked {{ background:{acc}; border-color:{acc}; box-shadow:inset 0 0 0 3px {bg}; }}
.omaamp-output checkbutton check {{ background:none; border:1px solid {line}; border-radius:0; box-shadow:none; }}
.omaamp-output checkbutton check:checked {{ background:{acc}; border-color:{acc}; color:{on_acc}; }}
.omaamp-output scale trough {{ background:alpha({fg},.16); min-height:4px; border:none; border-radius:0; }}
.omaamp-output scale highlight {{ background:{acc}; border-radius:0; border:none; margin:0; }}
.omaamp-output scale slider {{ background:{bright}; border:none; border-radius:0; box-shadow:none; min-width:3px; min-height:12px; margin:-4px 0; }}
.omaamp-output scrolledwindow, .omaamp-output viewport {{ background:none; }}
tooltip, tooltip.background {{ background:{bg}; border:1px solid {acc}; border-radius:{r}px; box-shadow:none; }}
tooltip label {{ font-family:"{self.font}",monospace; font-size:{s}px; color:{fg}; }}
"""
