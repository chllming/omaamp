"""What the app sends to PipeWire: auto headroom lowers the preamp, never the user's pref."""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")

from omaamp import dsp  # noqa: E402
from omaamp.app import OmaampApp  # noqa: E402


def app_with(**prefs):
    base = {"eq_on": True, "eq_bands": [0.0] * 10, "eq_preamp": 0.0, "eq_auto_headroom": True}
    base.update(prefs)
    return types.SimpleNamespace(prefs=base)


class EqOutputTests(unittest.TestCase):
    def test_boost_lowers_the_preamp_by_the_headroom(self):
        bands = dsp.PRESETS["Bass Boost"]
        app = app_with(eq_bands=bands, eq_preamp=-1.0)
        out_bands, preamp = OmaampApp._eq_output(app)
        self.assertEqual(out_bands, bands)
        self.assertAlmostEqual(preamp, -1.0 - dsp.headroom_db(bands, -1.0))
        self.assertEqual(app.prefs["eq_preamp"], -1.0)

    def test_auto_headroom_off_keeps_the_preamp(self):
        app = app_with(eq_bands=dsp.PRESETS["Bass Boost"], eq_preamp=-1.0, eq_auto_headroom=False)
        self.assertEqual(OmaampApp._eq_output(app)[1], -1.0)

    def test_positive_preamp_cannot_clip(self):
        app = app_with(eq_bands=dsp.PRESETS["Bass Boost"], eq_preamp=3.0)
        bands, preamp = OmaampApp._eq_output(app)
        self.assertLessEqual(float(max(dsp.response(dsp.log_freqs(256), bands, preamp))), 0.06)

    def test_negative_preamp_is_not_cut_twice(self):
        # Bass Boost peaks near +9 dB; a -12 dB preamp already leaves room, so nothing more comes off.
        app = app_with(eq_bands=dsp.PRESETS["Bass Boost"], eq_preamp=-12.0)
        self.assertEqual(OmaampApp._eq_output(app)[1], -12.0)

    def test_eq_off_is_flat(self):
        app = app_with(eq_on=False, eq_bands=dsp.PRESETS["Rock"], eq_preamp=-3.0)
        self.assertEqual(OmaampApp._eq_output(app), ([0.0] * 10, 0.0))


if __name__ == "__main__":
    unittest.main()
