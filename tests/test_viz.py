"""Tests for the GPU visualizer: data feed, colours, paths and render nodes."""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gsk, Gtk  # noqa: E402

from omaamp import dsp, viz  # noqa: E402
from omaamp.theme import load_palette  # noqa: E402


class FakeAnalyzer:
    def __init__(self, peak_hz=1000.0):
        f = dsp.log_freqs(160)
        self.spectrum = -70 + 40 * np.exp(-((np.log10(f) - np.log10(peak_hz)) / 0.15) ** 2)
        self.updated = 1.0
        self.wave = np.sin(np.arange(1024) * 2 * np.pi * 440 / 48000)


def run(feed, seconds=1.0, start=10.0, **kw):
    t = start
    for _ in range(int(seconds * 60)):
        t += 1 / 60
        feed.update(t, **kw)
    return t


class FeedTests(unittest.TestCase):
    def test_simulated_playback_animates_and_decays(self):
        feed = viz.Feed()
        t = run(feed, 2.0, simulate=True)
        self.assertEqual(feed.source, "sim")
        self.assertTrue(feed.active)
        self.assertTrue(0.0 <= feed.levels.min() and feed.levels.max() <= 1.0)
        self.assertTrue(np.all(feed.peaks >= feed.levels - 1e-9))
        self.assertEqual(len(feed.wave), 512)
        run(feed, 3.0, start=t)  # paused: nothing feeds it
        self.assertEqual(feed.source, "none")
        self.assertFalse(feed.active)

    def test_live_spectrum_peaks_where_the_music_is(self):
        feed = viz.Feed()
        run(feed, 1.0, analyzer=FakeAnalyzer(1000.0))
        self.assertEqual(feed.source, "live")
        k = int(np.argmax(feed.levels))
        self.assertTrue(500 < feed.centers[k] < 2000, feed.centers[k])

    def test_eq_boost_raises_its_band(self):
        flat, boosted = viz.Feed(), viz.Feed()
        boosted.set_eq([0, 0, 0, 0, 0, 0, 0, 0, 0, 12], True)  # +12 dB at 16 kHz
        run(flat, 1.0, analyzer=FakeAnalyzer(1000.0))
        run(boosted, 1.0, analyzer=FakeAnalyzer(1000.0))
        hi = int(np.argmin(np.abs(flat.centers - 16000)))
        self.assertGreater(boosted.levels[hi], flat.levels[hi] + 0.05)

    def test_waterfall_history_scrolls(self):
        feed = viz.Feed()
        rev = feed.history_rev
        run(feed, 0.5, simulate=True)
        self.assertGreater(feed.history_rev, rev)
        self.assertGreater(float(feed.history[0].max()), 0.0)


class PathTests(unittest.TestCase):
    def test_paths_parse(self):
        xs = np.linspace(0, 100, 20)
        ys = 50 + 10 * np.sin(xs)
        for d in (viz._rects_path(xs, ys, 3.0, 100.0), viz._poly(xs, ys), viz._smooth_path(xs, ys)):
            self.assertIsNotNone(Gsk.Path.parse(d), d[:60])

    def test_empty_bars_make_no_path(self):
        self.assertEqual(viz._rects_path(np.arange(4.0), np.full(4, 100.0), 2.0, 100.0), "")


class ColourTests(unittest.TestCase):
    def test_every_scheme_has_stops_and_a_lut(self):
        colors = viz.Colors()
        for pal in (load_palette("neon"), load_palette("day")):
            for scheme in viz.SCHEMES:
                axis, stops = colors.gsk(scheme, pal, 1.0)
                self.assertIn(axis, ("v", "h"))
                self.assertGreaterEqual(len(stops), 2)
                self.assertEqual(colors.lut(scheme, pal, 1.0).shape, (256, 4))

    def test_album_colours_follow_the_cover(self):
        img = np.zeros((64, 64, 4), np.uint8)
        img[..., 3] = 255
        img[:, :40, 0] = 230  # mostly red
        img[:, 40:, 2] = 230  # some blue
        tex = Gdk.MemoryTexture.new(64, 64, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(img.tobytes()), 64 * 4)
        cols = viz.album_colors(tex)
        self.assertIsNotNone(cols)
        dark, mid, light = cols
        self.assertGreater(mid[0], mid[2])  # the dominant hue is red
        self.assertGreater(light[2], light[0])  # the second is blue

    def test_greyscale_cover_has_no_colours(self):
        img = np.full((32, 32, 4), 128, np.uint8)
        tex = Gdk.MemoryTexture.new(32, 32, Gdk.MemoryFormat.R8G8B8A8, GLib.Bytes.new(img.tobytes()), 32 * 4)
        self.assertIsNone(viz.album_colors(tex))


class RenderTests(unittest.TestCase):
    def test_every_mode_builds_render_nodes(self):
        feed = viz.Feed()
        run(feed, 1.0, simulate=True)
        colors = viz.Colors()
        pal = load_palette("neon")
        for mode in viz.MODES:
            for small, area in ((False, (0, 0, 480, 140)), (True, (0, 0, 160, 36))):
                snap = Gtk.Snapshot()
                viz.Renderer().draw(snap, area, mode, feed, colors, "rainbow", pal, 3.0, small=small, pre=True)
                self.assertIsNotNone(snap.to_node(), (mode, small))

    def test_off_draws_nothing(self):
        snap = Gtk.Snapshot()
        viz.Renderer().draw(snap, (0, 0, 100, 40), "off", viz.Feed(), viz.Colors(), "neon", load_palette("neon"), 0.0)
        self.assertIsNone(snap.to_node())


if __name__ == "__main__":
    unittest.main()
