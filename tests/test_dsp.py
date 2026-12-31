"""Tests for the EQ maths and the PipeWire filter-chain config."""

import sys
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import dsp  # noqa: E402
from omaamp.pweq import build_conf  # noqa: E402


class ResponseTests(unittest.TestCase):
    def test_flat_is_zero(self):
        r = dsp.response(dsp.log_freqs(64), [0] * 10, 0.0)
        self.assertTrue(np.allclose(r, 0.0, atol=1e-9))

    def test_peak_gain_lands_at_band_centre(self):
        for i, f in enumerate(dsp.FREQS[:6]):
            gains = [0.0] * 10
            gains[i] = 6.0
            r = dsp.response(np.array([float(f)]), gains, 0.0)[0]
            self.assertAlmostEqual(r, 6.0, delta=0.05)

    def test_preamp_adds_everywhere(self):
        r = dsp.response(dsp.log_freqs(16), [0] * 10, -3.0)
        self.assertTrue(np.allclose(r, -3.0))

    def test_presets_are_ten_bands_in_range(self):
        for name, gains in dsp.PRESETS.items():
            self.assertEqual(len(gains), 10, name)
            self.assertTrue(all(-12 <= g <= 12 for g in gains), name)


class ConfTests(unittest.TestCase):
    def test_conf_has_chain_and_target(self):
        conf = build_conf([1.5] + [0.0] * 9, -6.0, "alsa_output.test")
        self.assertIn('target.object = "alsa_output.test"', conf)
        self.assertIn('node.name = "omaamp_eq_input"', conf)
        self.assertIn('"Gain" = 1.50', conf)
        self.assertIn('"Gain 1" = 0.501187', conf)  # -6 dB preamp as linear gain
        for i in range(1, 10):
            self.assertIn(f'output = "eq{i}:Out" input = "eq{i + 1}:In"', conf)


class HeadroomTests(unittest.TestCase):
    def test_flat_needs_no_headroom(self):
        self.assertEqual(dsp.headroom_db([0] * 10), 0.0)

    def test_single_boost_needs_its_gain(self):
        g = [0.0] * 10
        g[4] = 6.0
        self.assertAlmostEqual(dsp.headroom_db(g), 6.0, delta=0.1)

    def test_overlapping_boosts_need_more_than_the_largest_band(self):
        self.assertGreater(dsp.headroom_db(dsp.PRESETS["Bass Boost"]), 8.0)

    def test_headroom_never_boosts(self):
        self.assertEqual(dsp.headroom_db([-6] * 10), 0.0)

    def test_headroom_counts_the_preamp(self):
        g = [0.0] * 10
        g[4] = 6.0
        self.assertAlmostEqual(dsp.headroom_db(g, 3.0), 9.0, delta=0.1)
        self.assertEqual(dsp.headroom_db(g, -8.0), 0.0)

    def test_curve_peak_is_computed_once_per_curve(self):
        g = [1.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 3.25]
        with mock.patch.object(dsp, "response", wraps=dsp.response) as spy:
            dsp.headroom_db(g)
            dsp.headroom_db(list(g), -2.0)
            dsp.clip_risk(-3.0, g, -1.0)
        self.assertEqual(spy.call_count, 1)


class ClipRiskTests(unittest.TestCase):
    def test_flat_quiet_input_is_safe(self):
        self.assertFalse(dsp.clip_risk(-3.0, [0] * 10, 0.0))

    def test_boost_on_loud_input_clips(self):
        g = [0.0] * 10
        g[0] = 6.0
        self.assertTrue(dsp.clip_risk(-3.0, g, 0.0))

    def test_auto_headroom_removes_the_risk(self):
        g = [0.0] * 10
        g[0] = 6.0
        self.assertFalse(dsp.clip_risk(-0.5, g, -dsp.headroom_db(g)))


if __name__ == "__main__":
    unittest.main()
