"""EQ maths: band layout, presets, and the exact filter response for drawing.

The bands are biquad peaking filters (RBJ Audio EQ Cookbook), the same design
PipeWire's filter-chain ``bq_peaking`` uses, so the curve Omaamp draws is the
curve you hear.
"""

from __future__ import annotations

import functools

import numpy as np

FREQS = [70, 180, 320, 600, 1000, 3000, 6000, 12000, 14000, 16000]
LABELS = ["70", "180", "320", "600", "1K", "3K", "6K", "12K", "14K", "16K"]
Q = 1.1
FS = 48000.0
GAIN_RANGE = 12.0

PRESETS = {
    "Flat": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Rock": [5, 4, 2, -1, -2, 2, 4, 5, 5, 5],
    "Pop": [-1, 2, 4, 5, 4, 1, -1, -1, 1, 2],
    "Jazz": [3, 4, 2, 1, -1, -1, 1, 2, 3, 4],
    "Classical": [3, 2, 1, 0, -1, -1, 0, 2, 3, 4],
    "Bass Boost": [8, 6, 4, 2, 0, 0, 0, 0, 0, 0],
    "Treble Boost": [0, 0, 0, 0, 0, 1, 3, 5, 6, 7],
    "Vocal": [-2, -1, 1, 4, 5, 4, 2, 0, -1, -2],
    "Electronic": [6, 4, 1, -1, -2, 1, 3, 4, 5, 6],
    "Acoustic": [3, 3, 2, 0, 1, 2, 3, 3, 2, 1],
    "Hip-Hop": [7, 5, 3, 1, -1, -1, 1, 3, 3, 3],
    "R&B": [4, 6, 3, 1, -1, 1, 2, 2, 1, 0],
    "Loudness": [6, 4, 1, 0, -2, -1, 1, 4, 5, 5],
    "Late Night": [5, 3, 1, 0, -2, -1, 0, 2, 3, 3],
    "Podcast": [-3, -1, 2, 4, 4, 3, 1, -1, -2, -3],
    "Small Speakers": [7, 5, 4, 2, 1, 0, -1, 0, 1, 2],
}


def log_freqs(n: int = 160, lo: float = 20.0, hi: float = 20000.0) -> np.ndarray:
    return np.geomspace(lo, hi, n)


def _peaking_db(freqs: np.ndarray, f0: float, gain_db: float, q: float = Q, fs: float = FS) -> np.ndarray:
    if abs(gain_db) < 1e-6:
        return np.zeros_like(freqs)
    a = 10 ** (gain_db / 40.0)
    w0 = 2 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2 * q)
    cw = np.cos(w0)
    b0, b1, b2 = 1 + alpha * a, -2 * cw, 1 - alpha * a
    a0, a1, a2 = 1 + alpha / a, -2 * cw, 1 - alpha / a
    w = 2 * np.pi * freqs / fs
    z1 = np.exp(-1j * w)
    z2 = z1 * z1
    h = (b0 + b1 * z1 + b2 * z2) / (a0 + a1 * z1 + a2 * z2)
    return 20 * np.log10(np.abs(h) + 1e-12)


def response(freqs: np.ndarray, gains, preamp: float = 0.0) -> np.ndarray:
    """Total EQ response in dB at ``freqs`` for 10 band gains plus a preamp."""
    total = np.full_like(freqs, float(preamp), dtype=float)
    for f0, g in zip(FREQS, gains):
        total += _peaking_db(freqs, f0, float(g))
    return total


_CHECK_FREQS = log_freqs(256)


@functools.lru_cache(maxsize=64)
def _curve_peak(gains: tuple) -> float:
    return float(np.max(response(_CHECK_FREQS, gains, 0.0)))


def curve_peak(gains) -> float:
    """The EQ curve's highest point in dB, without the preamp (cached: the display asks
    for it several times a frame, and it only changes when a band moves)."""
    return _curve_peak(tuple(round(float(g), 2) for g in gains))


def headroom_db(gains, preamp_db: float = 0.0) -> float:
    """How far the output must come down so the curve, preamp included, never rises above 0 dB.

    Neighbouring boosts overlap, so this follows the summed curve, not the largest band.
    A curve that stays below 0 dB needs none (never a boost).
    """
    return round(max(0.0, curve_peak(gains) + preamp_db), 1)


def clip_risk(peak_dbfs: float, gains, preamp_db: float) -> bool:
    """Would a signal peaking at ``peak_dbfs`` (before the EQ) go past full scale after it?

    An estimate: it assumes the loudest sample sits at the curve's highest point.
    """
    return peak_dbfs + curve_peak(gains) + preamp_db > -0.1


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3
