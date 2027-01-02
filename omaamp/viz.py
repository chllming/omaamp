"""The GPU visualizer.

Everything drawn here is a GSK render node (gradient fills on paths, alpha
masks, blur, conic and radial gradients, scaled textures). GTK renders those
on the GPU with Vulkan or GL, so the visualizer runs at the display's refresh
rate with little CPU. The cairo-drawn panel chrome is cached as a texture and
composited underneath (see ``panels.SkinArea``).

Data comes from a :class:`Feed`:

- **live**: the PipeWire analyzer, when Spotify plays on this computer;
- **engine**: the embedded cliamp engine's spectrum;
- **sim**: a music-like simulation, when a speaker or phone plays the music.
  Spotify closed its audio-analysis API to new apps, so no real data exists
  for remote playback. The panels label the simulated mode.
"""

from __future__ import annotations

import colorsys
import math
import zlib
from collections import deque

import numpy as np

import gi

gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Pango  # noqa: E402

from . import dsp  # noqa: E402

PARTY = ["bars", "tunnel", "prism", "landscape", "wave", "balls", "orbit", "twister", "waterfall", "scroller", "scope"]
CHILL = ["lights", "tide", "halo", "lanterns"]  # slow and quiet: nothing in them follows a beat
CONCERT = ["club", "rock", "stadium", "festival", "alien"]  # a stage, a crowd that hears the music, and cameras that cut
FAMILIES = {"party": PARTY, "concert": CONCERT, "chill": CHILL}
MODES = PARTY + CHILL + CONCERT
# the demo-scene classics, the concerts and the chill scenes exist in 3D only; without it the nearest flat view stands in
FLAT = {"tunnel": "orbit", "landscape": "waterfall", "balls": "prism", "twister": "prism", "scroller": "bars",
        "lights": "wave", "tide": "waterfall", "halo": "orbit", "lanterns": "bars",
        "club": "bars", "rock": "bars", "stadium": "wave", "festival": "prism", "alien": "orbit"}
MODE_LABELS = {"bars": "Bars", "prism": "Prism", "wave": "Wave", "orbit": "Orbit", "waterfall": "Waterfall",
               "scope": "Scope", "tunnel": "Dot tunnel", "landscape": "Landscape", "balls": "Vector balls",
               "twister": "Twister", "scroller": "Scroller", "lights": "Northern lights", "tide": "Tide",
               "halo": "Halo", "lanterns": "Lanterns", "club": "House club", "rock": "Hard rock", "stadium": "Stadium",
               "festival": "Festival", "alien": "Alien planet", "off": "Off"}
SCHEMES = ["theme", "neon", "sunset", "fire", "ice", "aurora", "classic", "rainbow", "album"]
SCHEME_LABELS = {"theme": "Theme", "neon": "Neon", "sunset": "Sunset", "fire": "Fire", "ice": "Ice",
                 "aurora": "Aurora", "classic": "Classic LED", "rainbow": "Rainbow", "album": "Album art"}

FIXED = {
    "neon": [(0.0, "#5b2bff"), (0.45, "#ff2bd6"), (1.0, "#21f3ff")],
    "sunset": [(0.0, "#3a0ca3"), (0.4, "#f72585"), (0.75, "#ff8500"), (1.0, "#ffd60a")],
    "fire": [(0.0, "#7a0000"), (0.35, "#e01e00"), (0.65, "#ff7b00"), (0.88, "#ffd000"), (1.0, "#fff4c2")],
    "ice": [(0.0, "#0b2a8f"), (0.4, "#0077ff"), (0.75, "#00d4ff"), (1.0, "#e6fbff")],
    "aurora": [(0.0, "#00b37a"), (0.5, "#00e5c8"), (1.0, "#b98cff")],
    "classic": [(0.0, "#11c400"), (0.55, "#d8e600"), (0.8, "#ff9a00"), (1.0, "#ff2200")],
}

N = 64  # analysis bands across the spectrum (25 Hz .. 18 kHz, log spaced)
HISTORY = 96  # waterfall rows
RANGE_DB = 50.0  # dynamic range shown, below the auto-gain reference


# =========================================================================
# helpers
def kind(mode: str) -> str:
    return next((name for name, scenes in FAMILIES.items() if mode in scenes), "party")


def family(mode: str) -> list:
    """The scenes that ``v`` and the automatic change step through from here."""
    return FAMILIES[kind(mode)]


def after(mode: str) -> str:
    kin = family(mode)
    return kin[(kin.index(mode) + 1) % len(kin)] if mode in kin else kin[0]


def rect(x, y, w, h) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


def point(x, y) -> Graphene.Point:
    return Graphene.Point().init(x, y)


def rgba(c, a: float = 1.0) -> Gdk.RGBA:
    return Gdk.RGBA(red=c[0], green=c[1], blue=c[2], alpha=a)


def _hex(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _lum(c):
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _approach(cur, tgt, dt, up=30.0, down=7.0):
    k_up = 1 - math.exp(-up * dt)
    k_dn = 1 - math.exp(-down * dt)
    return np.where(tgt > cur, cur + (tgt - cur) * k_up, cur + (tgt - cur) * k_dn)


def _fmt(v: float) -> str:
    return f"{v:.1f}"


# =========================================================================
# colours
class Colors:
    """Colour schemes as gradient stops, cached as GSK colour stops."""

    def __init__(self):
        self._gsk: dict = {}
        self._lut: dict = {}
        self.album: list | None = None  # [dark, mid, light] from the cover

    def stops(self, scheme: str, pal, now: float = 0.0):
        """(axis, [(offset, rgb), ...]); axis 'v' runs low->high level, 'h' runs along frequency."""
        if scheme == "rainbow":
            base = (now * 0.04) % 1.0
            return "h", [(k / 6, colorsys.hsv_to_rgb((base + k / 6 * 0.85) % 1.0, 0.85, 1.0 if pal.dark else 0.85))
                         for k in range(7)]
        if scheme == "album" and self.album:
            d, m, l_ = self.album
            stops = [(0.0, d), (0.55, m), (1.0, l_)]
        elif scheme in FIXED:
            stops = [(o, _hex(c)) for o, c in FIXED[scheme]]
        else:  # theme: the palette's LED ramp, brightened toward the accent
            stops = [(0.0, pal.led_low), (0.6, pal.led_mid), (1.0, pal.led_high)]
        if not pal.dark:  # very light tips vanish on a light background
            stops = [(o, _mix(c, (0, 0, 0), 0.22) if _lum(c) > 0.72 else c) for o, c in stops]
        return "v", stops

    def key(self, scheme: str, now: float) -> tuple:
        return (scheme, round(now * 4) if scheme == "rainbow" else 0, id(self.album) if scheme == "album" else 0)

    def gsk(self, scheme, pal, now, a0: float = 1.0, a1: float = 1.0, cyclic: bool = False):
        k = (self.key(scheme, now), pal.dark, a0, a1, cyclic)
        hit = self._gsk.get(k)
        if hit is None:
            axis, stops = self.stops(scheme, pal, now)
            if cyclic:
                stops = [(o * 0.86, c) for o, c in stops] + [(1.0, stops[0][1])]
            hit = []
            for o, c in stops:
                s = Gsk.ColorStop()
                s.offset = o
                s.color = rgba(c, a0 + (a1 - a0) * o)
                hit.append(s)
            hit = (axis, hit)
            if len(self._gsk) > 64:
                self._gsk.clear()
            self._gsk[k] = hit
        return hit

    def at(self, scheme, pal, now, t: float):
        _axis, stops = self.stops(scheme, pal, now)
        t = max(0.0, min(1.0, t))
        for (o0, c0), (o1, c1) in zip(stops, stops[1:]):
            if t <= o1:
                return _mix(c0, c1, 0.0 if o1 == o0 else (t - o0) / (o1 - o0))
        return stops[-1][1]

    def lut(self, scheme, pal, now) -> np.ndarray:
        """256 RGBA entries for the waterfall; quiet levels fade to transparent."""
        k = (self.key(scheme, now), pal.dark)
        hit = self._lut.get(k)
        if hit is None:
            t = np.linspace(0, 1, 256)
            _axis, stops = self.stops(scheme, pal, now)
            offs = [o for o, _c in stops]
            cols = np.array([c for _o, c in stops])
            rgb = np.stack([np.interp(t, offs, cols[:, i]) for i in range(3)], axis=1)
            alpha = np.clip((t - 0.03) / 0.45, 0, 1) ** 1.2
            rgb = rgb * (0.45 + 0.55 * np.sqrt(t))[:, None]  # darker when quiet
            hit = np.concatenate([rgb, alpha[:, None]], axis=1)
            hit = (hit * 255).astype(np.uint8)
            if len(self._lut) > 16:
                self._lut.clear()
            self._lut[k] = hit
        return hit


def album_colors(texture) -> list | None:
    """Two vivid colours from a cover, as [dark, mid, light] (None if greyscale)."""
    try:
        down = Gdk.TextureDownloader.new(texture)
        down.set_format(Gdk.MemoryFormat.R8G8B8A8)
        data, stride = down.download_bytes()
        w, h = texture.get_width(), texture.get_height()
        arr = np.frombuffer(data.get_data(), np.uint8).reshape(h, stride)[:, :w * 4].reshape(h, w, 4)
    except Exception:  # noqa: BLE001 - colours are decoration
        return None
    step = max(1, min(w, h) // 64)
    px = arr[::step, ::step, :3].reshape(-1, 3).astype(np.float32) / 255
    mx, mn = px.max(axis=1), px.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    score = sat * mx * (mx > 0.25)
    if score.sum() < len(px) * 0.03:
        return None
    hsv = np.array([colorsys.rgb_to_hsv(*p) for p in px[score > 0.08][:4000]]) if (score > 0.08).any() else None
    if hsv is None or len(hsv) < 8:
        return None
    weights = hsv[:, 1] * hsv[:, 2]
    hist, _ = np.histogram(hsv[:, 0], bins=24, range=(0, 1), weights=weights)
    first = int(np.argmax(hist))
    masked = hist.copy()
    for d in range(-3, 4):
        masked[(first + d) % 24] = 0
    second = int(np.argmax(masked)) if masked.max() > hist[first] * 0.15 else (first + 8) % 24

    def colour(bin_):
        h = (bin_ + 0.5) / 24
        sel = np.abs(((hsv[:, 0] - h + 0.5) % 1.0) - 0.5) < 1 / 24
        s = float(np.average(hsv[sel, 1], weights=weights[sel])) if sel.any() else 0.8
        return colorsys.hsv_to_rgb(h, max(0.65, s), 1.0)

    c1, c2 = colour(first), colour(second)
    return [_mix(c1, (0, 0, 0), 0.45), c1, _mix(c2, (1, 1, 1), 0.25)]


# =========================================================================
# data
class Simulator:
    """A music-like spectrum and waveform for playback Omaamp cannot hear."""

    def __init__(self, freqs: np.ndarray):
        self.lf = np.log10(freqs)
        self.rng = np.random.default_rng(7)
        self.noise = np.zeros(len(freqs))
        self.bpm = 118.0
        self.fc = np.array([2.55, 2.95, 3.35])  # melodic formants (log10 Hz)
        self.famp = np.array([0.6, 0.4, 0.3])
        self._half = -1
        self._phase = 0.0
        self._key = None

    def seed(self, key: str) -> None:
        if key == self._key:
            return
        self._key = key
        h = zlib.crc32((key or "").encode())
        self.bpm = 92.0 + (h % 40)
        self.rng = np.random.default_rng(h)

    def step(self, t: float, dt: float):
        """Spectrum in display dB (already tilted), plus kick, snare, hat envelopes."""
        beat = t * self.bpm / 60.0
        ph = beat % 1.0
        kick = math.exp(-ph * 8.0)
        snare = math.exp(-((beat - 1.0) % 2.0) * 9.0)
        hat = math.exp(-((beat * 2.0) % 1.0) * 14.0)
        half = int(beat * 2)
        if half != self._half:
            self._half = half
            self.fc = np.clip(self.fc + self.rng.normal(0, 0.06, 3), 2.3, 3.7)
            self.famp = self.rng.uniform(0.25, 1.0, 3) * (self.rng.random(3) > 0.2)
        x = self.lf
        db = -27.0 + 7.0 * np.exp(-((x - 2.0) / 0.4) ** 2) - 14.0 * np.clip(x - 3.95, 0, None)
        db += 24.0 * kick * np.exp(-((x - 1.8) / 0.16) ** 2) + 10.0 * kick * np.exp(-((x - 1.6) / 0.12) ** 2)
        db += 15.0 * snare * np.exp(-((x - 3.15) / 0.42) ** 2)
        db += 13.0 * hat * np.exp(-((x - 3.98) / 0.16) ** 2)
        for c, a in zip(self.fc, self.famp):
            db += 13.0 * a * np.exp(-((x - c) / 0.05) ** 2) + 5.0 * a * np.exp(-((x - c - 0.301) / 0.05) ** 2)
        self.noise = 0.82 * self.noise + 0.18 * self.rng.normal(0, 7.0, len(x))
        db += self.noise
        return db, kick, snare, hat

    def wave(self, dt: float, kick: float, mid: float, hat: float, n: int = 1024) -> np.ndarray:
        self._phase = (self._phase + dt * 0.37) % 1.0
        tau = np.arange(n) / 48000.0
        p = self._phase * 2 * math.pi
        w = (0.75 * kick + 0.1) * np.sin(2 * math.pi * 55 * tau + p)
        w += 0.35 * mid * np.sin(2 * math.pi * 220 * tau + 3 * p) + 0.2 * mid * np.sin(2 * math.pi * 330 * tau + 5 * p)
        w += 0.12 * hat * self.rng.normal(0, 1, n)
        return w


class Feed:
    """One smoothed set of visualizer data, updated once per display frame."""

    def __init__(self):
        self.freqs = dsp.log_freqs(160)
        self._lf = np.log10(self.freqs)
        self.centers = np.geomspace(25, 18000, N)
        self._clf = np.log10(self.centers)
        self._tilt = 3.0 * np.log2(self.freqs / 1000.0)
        self.levels = np.zeros(N)
        self.peaks = np.zeros(N)
        self._pv = np.zeros(N)
        self._hold = np.zeros(N)
        self.spec = np.zeros(160)  # post-EQ, 0..1
        self.pre = np.zeros(160)  # pre-EQ, 0..1
        self.wave = np.zeros(512)
        self.trails: deque = deque(maxlen=4)
        self.bands = np.zeros(10)
        self.bass = 0.0
        self.energy = 0.0
        self.history = np.zeros((HISTORY, N), np.float32)
        self.history_rev = 0
        self.source = "none"  # live | room | engine | sim | none
        self.ref, self._ref_source = -30.0, ""
        self._wamp = 0.2
        self._eq = np.zeros(160)
        self._last_in = None
        self._last_row = 0.0
        self._last_trail = 0.0
        self._t: float | None = None
        self.sim = Simulator(self.freqs)

    def set_eq(self, bands, on: bool) -> None:
        self._eq = dsp.response(self.freqs, bands, 0.0) if on else np.zeros(160)

    @property
    def active(self) -> bool:
        return self.energy > 0.004 or float(self.peaks.max()) > 0.01 or float(np.abs(self.wave).max()) > 0.01

    def update(self, now: float, *, analyzer=None, engine_bars=None, simulate: bool = False,
               room: bool = False) -> None:
        dt = 0.0 if self._t is None else max(0.0, min(0.1, now - self._t))
        self._t = now
        new_row = False
        wave_in = None
        target = pre_t = None
        if analyzer is not None:
            self.source = "room" if room else "live"
            eq = 0.0 if room else self._eq  # a microphone hears the speaker, which the EQ here does not reach
            pre_db = np.asarray(analyzer.spectrum, dtype=float) + self._tilt
            target, pre_t = self._normalise(pre_db + eq, pre_db, dt)
            new_row = analyzer.updated != self._last_in
            self._last_in = analyzer.updated
            wave_in = getattr(analyzer, "wave", None)
            if wave_in is None:
                wave_in = self.sim.wave(dt, self.bass, self.energy, 0.2)
        elif engine_bars is not None:
            self.source = "engine"
            xs = np.log10(np.geomspace(40, 16000, len(engine_bars)))
            target = np.interp(self._lf, xs, np.asarray(engine_bars, dtype=float))
            pre_t = target
            new_row = True
            wave_in = self.sim.wave(dt, float(target[:30].mean()), float(target[60:110].mean()), float(target[130:].mean()))
        elif simulate:
            self.source = "sim"
            sim_db, kick, snare, hat = self.sim.step(now, dt)
            target, pre_t = self._normalise(sim_db + self._eq, sim_db, dt)
            new_row = True
            wave_in = self.sim.wave(dt, kick, 0.5 + 0.5 * snare, hat)
        else:
            self.source = "none"
        if target is None:
            target = np.zeros(160)
            pre_t = target
        self.spec = _approach(self.spec, target, dt, 32.0, 9.0)
        self.pre = _approach(self.pre, pre_t, dt, 32.0, 9.0)
        lv = np.interp(self._clf, self._lf, target)
        self.levels = _approach(self.levels, lv, dt, 34.0, 6.5)
        # peaks: hold, then fall with gravity
        rising = self.levels >= self.peaks
        self.peaks = np.where(rising, self.levels, self.peaks)
        self._hold = np.where(rising, 0.45, self._hold - dt)
        self._pv = np.where(rising, 0.0, np.where(self._hold <= 0, self._pv + 2.4 * dt, self._pv))
        self.peaks = np.maximum(self.levels, self.peaks - self._pv * dt)
        self.bands = _approach(self.bands, np.interp(np.log10(dsp.FREQS), self._lf, target), dt, 30.0, 6.0)
        self.bass = float(_approach(np.array([self.bass]), np.array([float(lv[:10].mean())]), dt, 40.0, 5.0)[0])
        self.energy = float(self.levels.mean())
        # waveform (oscilloscope): trigger on a rising zero crossing, auto-scale
        if wave_in is not None and len(wave_in) >= 1024 and self.source != "none":
            w = np.asarray(wave_in[-1024:], dtype=float)
            amp = float(np.abs(w).max())
            self._wamp = max(amp, self._wamp * math.exp(-dt * 1.2), 1e-4)
            w = w / self._wamp * 0.9
            cross = np.nonzero((w[:511] <= 0) & (w[1:512] > 0))[0]
            i = int(cross[0]) if len(cross) else 0
            self.wave = w[i:i + 512]
        else:
            self.wave = self.wave * math.exp(-dt * 8.0)
        if now - self._last_trail > 1 / 24:
            self._last_trail = now
            self.trails.append(self.wave.copy())
        if (new_row and now - self._last_row > 1 / 75) or (self.source == "none" and now - self._last_row > 1 / 30):
            self._last_row = now
            self.history = np.roll(self.history, 1, axis=0)
            self.history[0] = self.levels
            self.history_rev += 1

    def _normalise(self, post_db, pre_db, dt):
        top = float(np.percentile(post_db, 98))
        if top < -100:
            z = np.zeros(160)
            return z, z
        if self.source != self._ref_source:  # another ear, another loudness: do not wait for the level to drift there
            self._ref_source, self.ref = self.source, -75.0
        self.ref = max(top, self.ref - 3.5 * dt, -75.0)
        lo = self.ref - RANGE_DB
        post = np.clip((post_db - lo) / RANGE_DB, 0, 1) ** 1.15
        pre = np.clip((pre_db - lo) / RANGE_DB, 0, 1) ** 1.15
        return post, pre


# =========================================================================
# rendering
def _resample(values: np.ndarray, n: int) -> np.ndarray:
    if n >= len(values):
        return np.interp(np.linspace(0, len(values) - 1, n), np.arange(len(values)), values)
    edges = np.linspace(0, len(values), n + 1).astype(int)
    return np.maximum.reduceat(values, edges[:-1])


def _rects_path(xs, tops, bw, bottom) -> str:
    keep = bottom - tops > 0.3
    if not keep.any():
        return ""
    xs, tops = xs[keep], tops[keep]
    arr = np.column_stack([xs, tops, np.full(len(xs), bw), np.full(len(xs), bottom), xs]).ravel()
    return ("M%.1f %.1fh%.1fV%.1fH%.1fZ" * len(xs)) % tuple(arr)


def _poly(xs, ys, start: str = "M") -> str:
    """A polyline through the points (dense data needs no smoothing)."""
    pts = tuple(np.column_stack([xs, ys]).ravel())
    return start + ("%.1f %.1fL" * len(xs))[:-1] % pts


def _smooth_path(xs, ys, start: str = "M") -> str:
    """Catmull-Rom through the points, as cubic Beziers."""
    p = np.stack([xs, ys], axis=1)
    pad = np.vstack([p[:1], p, p[-1:]])
    c1 = pad[1:-2] + (pad[2:-1] - pad[:-3]) / 6
    c2 = pad[2:-1] - (pad[3:] - pad[1:-2]) / 6
    end = pad[2:-1]
    segs = ("C%.1f %.1f %.1f %.1f %.1f %.1f " * len(end)) % tuple(np.hstack([c1, c2, end]).ravel())
    return f"{start}{xs[0]:.1f} {ys[0]:.1f} {segs}"


class Renderer:
    """Draws one visualizer surface into a Gtk.Snapshot."""

    def __init__(self):
        self._tex = None
        self._tex_key = None
        self._layout = None

    def draw(self, snap, area, mode: str, feed: Feed, colors: Colors, scheme: str, pal, now: float, *,
             small: bool = False, span=None, radius: float = 3.0, pre: bool = False, dim: float = 1.0,
             widget=None):
        x, y, w, h = area
        if mode == "off" or w < 8 or h < 6:
            return
        mode = FLAT.get(mode, mode)
        if mode == "orbit" and (h < 70 or w < 90):
            mode = "prism"
        rr = Gsk.RoundedRect()
        rr.init_from_rect(rect(x, y, w, h), radius)
        snap.push_rounded_clip(rr)
        if dim < 1.0:
            snap.push_opacity(dim)
        span = span or (x, x + w)
        getattr(self, "_" + mode)(snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre)
        if dim < 1.0:
            snap.pop()
        snap.pop()

    # ------------------------------------------------------------ shared
    def _gradient_fill(self, snap, path, x, y, w, h, colors, scheme, pal, now, a0=1.0, a1=1.0, force_axis=None):
        axis, stops = colors.gsk(scheme, pal, now, a0, a1)
        axis = force_axis or axis
        snap.push_fill(path, Gsk.FillRule.WINDING)
        if axis == "h":
            snap.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
        else:
            snap.append_linear_gradient(rect(x, y, w, h), point(0, y + h), point(0, y), stops)
        snap.pop()

    def _glow(self, snap, node, radius, pal, strength=1.0):
        snap.push_blur(radius)
        snap.push_opacity(min(1.0, (0.8 if pal.dark else 0.42) * strength))
        snap.append_node(node)
        snap.pop()
        snap.pop()

    def _leds(self, snap, x, y, w, h, pitch):
        """Begin an LED-segment alpha mask (pop twice after drawing the source)."""
        snap.push_mask(Gsk.MaskMode.ALPHA)
        top = y + h - pitch * math.ceil(h / pitch)
        snap.push_repeat(rect(x, y, w, h), rect(x, top, w, pitch))
        snap.append_color(Gdk.RGBA(red=1, green=1, blue=1, alpha=1), rect(x, top, w, pitch - 1))
        snap.pop()
        snap.pop()

    def _sub(self):
        from gi.repository import Gtk

        return Gtk.Snapshot()

    # -------------------------------------------------------------- bars
    def _bars(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        x0, x1 = span
        n = int(max(8, min(N, (x1 - x0) / (7 if small else 10))))
        vals = _resample(feed.levels, n)
        peaks = _resample(feed.peaks, n)
        step = (x1 - x0) / n
        gap = max(1.0, step * 0.2)
        bw = step - gap
        bottom = y + h
        xs = x0 + np.arange(n) * step + gap / 2
        tops = bottom - vals * (h - 2)
        pitch = 3 if small else (4 if h < 120 else 5)
        # bass bloom behind the bars
        if feed.bass > 0.05:
            mid = colors.at(scheme, pal, now, 0.5)
            s0, s1 = Gsk.ColorStop(), Gsk.ColorStop()
            s0.offset, s0.color = 0.0, rgba(mid, min(0.35, feed.bass * 0.38) * (1 if pal.dark else 0.6))
            s1.offset, s1.color = 1.0, rgba(mid, 0.0)
            snap.append_radial_gradient(rect(x, y, w, h), point(x0 + (x1 - x0) * 0.18, bottom), w * 0.45, h * 1.1,
                                        0.0, 1.0, [s0, s1])
        # unlit LEDs
        gkey = (n, round(x0, 1), round(x1, 1), round(y, 1), round(h, 1))
        if gkey != getattr(self, "_ghost_key", None):
            self._ghost_key = gkey
            self._ghost = Gsk.Path.parse(_rects_path(xs, np.full(n, y + 1.0), bw, bottom))
        ghost = self._ghost
        self._leds(snap, x, y, w, h, pitch)
        snap.append_fill(ghost, Gsk.FillRule.WINDING, rgba(pal.fg, 0.05 if pal.dark else 0.07))
        snap.pop()
        d = _rects_path(xs, tops, bw, bottom)
        if d:
            path = Gsk.Path.parse(d)
            sub = self._sub()
            self._gradient_fill(sub, path, x, y, w, h, colors, scheme, pal, now)
            node = sub.to_node()
            self._glow(snap, node, 4 if small else 9, pal)
            self._leds(snap, x, y, w, h, pitch)
            snap.append_node(node)
            snap.pop()
        # falling peak caps
        cap = 1.5 if small else 2.0
        ptops = bottom - peaks * (h - 2) - cap - 1
        keep = peaks > 0.02
        if keep.any():
            pd = "".join(f"M{a:.1f} {t:.1f}h{bw:.1f}v{cap}h{-bw:.1f}Z" for a, t in zip(xs[keep], ptops[keep]))
            top_c = colors.at(scheme, pal, now, 1.0) if pal.dark else pal.fg
            snap.append_fill(Gsk.Path.parse(pd), Gsk.FillRule.WINDING, rgba(top_c, 0.95))

    # ------------------------------------------------------------- prism
    def _prism(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        x0, x1 = span
        half = int(max(6, min(N // 2, (x1 - x0) / (8 if small else 12) / 2)))
        vals = _resample(feed.levels, half)
        vals = np.concatenate([vals[::-1], vals])  # bass in the middle
        n = len(vals)
        step = (x1 - x0) / n
        gap = max(1.0, step * 0.28)
        bw = step - gap
        cy = y + h * (0.62 if not small else 0.66)
        up = vals * (cy - y - 2)
        xs = x0 + np.arange(n) * step + gap / 2
        d_up = "".join(f"M{a:.1f} {cy - u:.1f}h{bw:.1f}V{cy:.1f}H{a:.1f}Z" for a, u in zip(xs, up) if u > 0.3)
        if not d_up:
            return
        down = vals * (y + h - cy - 1)
        d_dn = "".join(f"M{a:.1f} {cy + 1:.1f}h{bw:.1f}V{cy + 1 + u:.1f}H{a:.1f}Z" for a, u in zip(xs, down) if u > 0.3)
        axis, stops = colors.gsk(scheme, pal, now)
        sub = self._sub()
        sub.push_fill(Gsk.Path.parse(d_up), Gsk.FillRule.WINDING)
        if axis == "h":
            sub.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
        else:
            sub.append_linear_gradient(rect(x, y, w, h), point(0, cy), point(0, y), stops)
        sub.pop()
        node = sub.to_node()
        self._glow(snap, node, 4 if small else 10, pal, 1.1)
        snap.append_node(node)
        if d_dn:
            _axis, fade = colors.gsk(scheme, pal, now, 0.45, 0.0)
            snap.push_fill(Gsk.Path.parse(d_dn), Gsk.FillRule.WINDING)
            if axis == "h":
                snap.push_opacity(0.4)
                snap.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
                snap.pop()
            else:
                snap.append_linear_gradient(rect(x, cy, w, y + h - cy), point(0, cy), point(0, y + h), fade)
            snap.pop()
        snap.append_color(rgba(colors.at(scheme, pal, now, 0.9), 0.35 + 0.4 * feed.bass), rect(x0, cy, x1 - x0, 1))

    # -------------------------------------------------------------- wave
    def _wave(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        x0, x1 = span
        n = 80 if small else 160
        spec = _resample(feed.spec, n) if n != 160 else feed.spec
        xs = np.linspace(x0, x1, n)
        bottom = y + h
        ys = bottom - 1 - spec * (h - 4)
        if pre and float(feed.pre.max()) > 0.01:
            pys = bottom - 1 - feed.pre * (h - 4)
            pd = _poly(np.linspace(x0, x1, 160), pys) + f" L{x1:.1f} {bottom:.1f} L{x0:.1f} {bottom:.1f} Z"
            snap.append_fill(Gsk.Path.parse(pd), Gsk.FillRule.WINDING, rgba(pal.fg, 0.08 if pal.dark else 0.1))
        curve = _smooth_path(xs, ys)
        area = Gsk.Path.parse(curve + f" L{x1:.1f} {bottom:.1f} L{x0:.1f} {bottom:.1f} Z")
        self._gradient_fill(snap, area, x, y, w, h, colors, scheme, pal, now, 0.06, 0.7 if pal.dark else 0.5)
        line = Gsk.Path.parse(curve)
        axis, stops = colors.gsk(scheme, pal, now)
        sub = self._sub()
        sub.push_stroke(line, Gsk.Stroke.new(1.4 if small else 2.2))
        sub.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
        sub.pop()
        node = sub.to_node()
        self._glow(snap, node, 3 if small else 7, pal, 1.2)
        snap.append_node(node)
        if not small:
            pk = np.interp(np.linspace(0, N - 1, 120), np.arange(N), feed.peaks)
            pys = bottom - 1 - pk * (h - 4)
            st = Gsk.Stroke.new(1.0)
            st.set_dash([2.0, 3.0])
            snap.append_stroke(Gsk.Path.parse(_poly(np.linspace(x0, x1, 120), pys)), st,
                               rgba(pal.fg, 0.28 if pal.dark else 0.35))

    # ------------------------------------------------------------- orbit
    def _orbit(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        cx, cy = x + w / 2, y + h / 2
        size = min(w, h)
        r0 = size * 0.19 * (1 + 0.16 * feed.bass)
        length = size * 0.29
        half = 36
        vals = _resample(feed.levels[:56], half)
        vals = np.concatenate([vals, vals[::-1]])
        n = len(vals)
        theta = -math.pi / 2 + (np.arange(n) + 0.5) * (2 * math.pi / n)
        dlt = math.pi / n * 0.62
        r1 = r0 + 1.5 + vals * length
        a, b = theta - dlt, theta + dlt
        quad = np.column_stack([cx + r0 * np.cos(a), cy + r0 * np.sin(a), cx + r1 * np.cos(a), cy + r1 * np.sin(a),
                                cx + r1 * np.cos(b), cy + r1 * np.sin(b), cx + r0 * np.cos(b), cy + r0 * np.sin(b)])
        spokes = ("M%.1f %.1fL%.1f %.1fL%.1f %.1fL%.1f %.1fZ" * n) % tuple(quad.ravel())
        # wide tiles: a mirrored spectrum horizon either side
        if w > h * 2.2:
            spec = feed.spec
            xs = np.linspace(x, x + w, 160)
            amp = spec * h * 0.32
            top = _poly(xs, cy - amp)
            bot = _poly(xs[::-1], (cy + amp)[::-1], start="L")
            horizon = Gsk.Path.parse(top + " " + bot + " Z")
            self._gradient_fill(snap, horizon, x, y, w, h, colors, scheme, pal, now, 0.22, 0.22, force_axis="h")
        mid = colors.at(scheme, pal, now, 0.55)
        s0, s1 = Gsk.ColorStop(), Gsk.ColorStop()
        s0.offset, s0.color = 0.0, rgba(mid, 0.18 + 0.5 * feed.bass)
        s1.offset, s1.color = 1.0, rgba(mid, 0.0)
        snap.append_radial_gradient(rect(cx - r0 * 1.6, cy - r0 * 1.6, r0 * 3.2, r0 * 3.2), point(cx, cy),
                                    r0 * 1.6, r0 * 1.6, 0.0, 1.0, [s0, s1])
        path = Gsk.Path.parse(spokes)
        _axis, stops = colors.gsk(scheme, pal, now, cyclic=True)
        sub = self._sub()
        sub.push_fill(path, Gsk.FillRule.WINDING)
        sub.append_conic_gradient(rect(x, y, w, h), point(cx, cy), (now * 18.0) % 360.0, stops)
        sub.pop()
        node = sub.to_node()
        self._glow(snap, node, 8, pal, 1.2)
        snap.append_node(node)
        ring = Gsk.PathBuilder.new()
        ring.add_circle(point(cx, cy), max(1.0, r0 - 3))
        snap.append_stroke(ring.to_path(), Gsk.Stroke.new(1.5), rgba(colors.at(scheme, pal, now, 0.85), 0.75))

    # --------------------------------------------------------- waterfall
    def _waterfall(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        x0, x1 = span
        key = (feed.history_rev, colors.key(scheme, now), pal.dark)
        if key != self._tex_key:
            self._tex_key = key
            lut = colors.lut(scheme, pal, now)
            idx = (np.clip(feed.history, 0, 1) ** 1.9 * 255).astype(np.uint8)
            img = np.ascontiguousarray(lut[idx])
            self._tex = Gdk.MemoryTexture.new(N, HISTORY, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(img.tobytes()), N * 4)
        snap.append_scaled_texture(self._tex, Gsk.ScalingFilter.LINEAR, rect(x0, y, x1 - x0, h))
        # the newest row glows along the top edge
        sub = self._sub()
        sub.append_scaled_texture(self._tex, Gsk.ScalingFilter.LINEAR, rect(x0, y, x1 - x0, h))
        snap.push_clip(rect(x, y, w, max(6.0, h * 0.18)))
        self._glow(snap, sub.to_node(), 5, pal, 1.0)
        snap.pop()

    # ------------------------------------------------------------- scope
    def _scope(self, snap, x, y, w, h, feed, colors, scheme, pal, now, small, span, pre):
        cy = y + h / 2
        amp = h / 2 - 3
        n = 256 if not small else 128
        xs = np.linspace(x + 2, x + w - 2, n)
        snap.append_color(rgba(pal.fg, 0.10), rect(x, round(cy), w, 1))
        _axis, stops = colors.gsk(scheme, pal, now)
        trails = list(feed.trails)[:-1]
        for k, tw in enumerate(trails):
            ys = cy - np.interp(np.linspace(0, 511, n), np.arange(512), tw) * amp if len(tw) == 512 else np.full(n, cy)
            alpha = 0.08 + 0.08 * k
            snap.push_opacity(alpha)
            snap.push_stroke(Gsk.Path.parse(_poly(xs, ys)), Gsk.Stroke.new(1.5))
            snap.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
            snap.pop()
            snap.pop()
        wave = feed.wave if len(feed.wave) == 512 else np.zeros(512)
        ys = cy - np.interp(np.linspace(0, 511, n), np.arange(512), wave) * amp
        sub = self._sub()
        sub.push_stroke(Gsk.Path.parse(_poly(xs, ys)), Gsk.Stroke.new(1.4 if small else 2.2))
        sub.append_linear_gradient(rect(x, y, w, h), point(x, 0), point(x + w, 0), stops)
        sub.pop()
        node = sub.to_node()
        self._glow(snap, node, 3 if small else 8, pal, 1.3)
        snap.append_node(node)

    # --------------------------------------------------------- captions
    def caption(self, snap, widget, area, text: str, pal, alpha: float, size: float, family: str, corner: bool = False):
        """Text drawn by the GPU (mode toasts, the SIMULATED tag)."""
        if alpha <= 0.01 or widget is None:
            return
        x, y, w, h = area
        layout = widget.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription.from_string(f"{family} Bold {size:.1f}px"))
        tw, th = layout.get_pixel_size()
        if corner:
            px, py = x + w - tw - 8, y + h - th - 5
            box = rect(px - 5, py - 1, tw + 10, th + 2)
            rr = Gsk.RoundedRect()
            rr.init_from_rect(box, 3)
            snap.push_rounded_clip(rr)
            snap.append_color(rgba(pal.frame, 0.75 * alpha), box)
            snap.pop()
        else:
            px, py = x + (w - tw) / 2, y + (h - th) / 2
            box = rect(px - 12, py - 4, tw + 24, th + 8)
            rr = Gsk.RoundedRect()
            rr.init_from_rect(box, 6)
            snap.push_rounded_clip(rr)
            snap.append_color(rgba(pal.frame, 0.82 * alpha), box)
            snap.pop()
        snap.save()
        snap.translate(point(px, py))
        snap.append_layout(layout, rgba(pal.fg if not corner else pal.muted, alpha))
        snap.restore()
