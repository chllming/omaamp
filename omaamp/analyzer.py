"""Live spectrum analyzer for the EQ display and the main visualizer.

Captures the monitor of Omaamp's EQ sink (so it hears only Spotify, before
the EQ) with ``pw-record`` and runs a windowed FFT ~47 times a second. The
post-EQ spectrum is derived by adding the EQ's exact response to it.
"""

from __future__ import annotations

import subprocess
import threading
import time

import numpy as np

from .dsp import FREQS, log_freqs

RATE = 48000
WINDOW = 4096
HOP = 1024  # frames per read -> ~47 FPS
FLOOR_DB, CEIL_DB = -96.0, -6.0
BAR_EDGES = np.geomspace(40, 16000, 21)


class Analyzer:
    def __init__(self, points: int = 160):
        self.freqs = log_freqs(points)
        self.spectrum = np.full(points, FLOOR_DB)  # dB, smoothed
        self.peaks = np.full(points, FLOOR_DB)
        self.bars = [0.0] * 20  # 0..1 for the main visualizer
        self.bands = [0.0] * 10  # 0..1 energy at each EQ band (fader meters)
        self.wave = np.zeros(1024, dtype=np.float32)  # latest mono samples (oscilloscope)
        self.updated = 0.0
        self.peak_dbfs = -96.0  # largest sample of the latest hop (before the EQ), dBFS
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._target = ""
        self._buf = np.zeros(WINDOW, dtype=np.float32)
        fft_freqs = np.fft.rfftfreq(WINDOW, 1 / RATE)
        self._interp_x = fft_freqs
        self._window = np.hanning(WINDOW).astype(np.float32)
        self._norm = np.sum(self._window) / 2
        edges = np.searchsorted(fft_freqs, BAR_EDGES)
        self._bar_slices = [(max(1, a), max(a + 1, b)) for a, b in zip(edges[:-1], edges[1:])]
        self._band_bins = [int(np.argmin(np.abs(fft_freqs - f))) for f in FREQS]

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def capture_props(self) -> str:
        return '{ stream.capture.sink = true node.name = omaamp_analyzer media.name = "Omaamp analyzer" }'

    def command(self, target: str) -> list[str]:
        """The program that writes ``target``'s samples to stdout: 48 kHz stereo floats."""
        return ["pw-record", "--target", target, "-P", self.capture_props(), "--rate", str(RATE), "--channels", "2",
                "--format", "f32", "--latency", "20ms", "--raw", "-"]

    def refine(self, spec: np.ndarray, now: float, dt: float) -> np.ndarray:
        """A place to clean the spectrum up before it is smoothed (the room does)."""
        return spec

    def start(self, target: str) -> None:
        if self.running and target == self._target:
            return
        self.stop()
        self._target = target
        self._stop.clear()
        # its stdin stays open: omaamp-audio on a Mac ends when that closes
        self._proc = subprocess.Popen(self.command(target), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, bufsize=0)
        self._thread = threading.Thread(target=self._run, name="omaamp-analyzer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None

    def _run(self) -> None:
        proc = self._proc
        self._buf = np.zeros(WINDOW, dtype=np.float32)
        need = HOP * 2 * 4
        last = time.monotonic()
        while not self._stop.is_set() and proc and proc.poll() is None:
            data = b""
            while len(data) < need:
                chunk = proc.stdout.read(need - len(data))
                if not chunk:
                    return
                data += chunk
            now = time.monotonic()
            self.hop(np.frombuffer(data, dtype=np.float32).reshape(-1, 2), now, min(0.2, now - last))
            last = now

    def hop(self, stereo: np.ndarray, now: float, dt: float) -> None:
        """Take the next ``HOP`` frames in."""
        buf = self._buf
        self.peak_dbfs = max(-96.0, 20 * float(np.log10(float(np.max(np.abs(stereo))) + 1e-9)))
        frames = stereo.mean(axis=1)
        buf = self._buf = np.concatenate((buf[len(frames):], frames))
        self.wave = buf[-1024:].copy()
        mag = np.abs(np.fft.rfft(buf * self._window)) / self._norm
        db = 20 * np.log10(mag + 1e-9)
        spec = self.refine(np.interp(self.freqs, self._interp_x, db), now, dt)
        # fast attack, ~30 dB/s release, like a hardware analyzer
        self.spectrum = np.maximum(spec, self.spectrum - 30 * dt)
        fall = np.maximum(self.peaks - 12 * dt, self.spectrum)
        self.peaks = np.maximum(fall, self.spectrum)
        bars = []
        for a, b in self._bar_slices:
            level = float(np.max(db[a:b]))
            bars.append(min(1.0, max(0.0, (level - FLOOR_DB) / (CEIL_DB - FLOOR_DB))))
        self.bars = bars
        self.bands = [min(1.0, max(0.0, (float(np.max(db[max(1, k - 2):k + 3])) - FLOOR_DB) / (CEIL_DB - FLOOR_DB)))
                      for k in self._band_bins]
        self.updated = now

    def fresh(self) -> bool:
        return self.running and time.monotonic() - self.updated < 0.5
