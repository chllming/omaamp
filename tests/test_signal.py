"""The signal path readout: what actually plays, where, at what rate."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import outputs  # noqa: E402
from omaamp.signalpath import describe, parse_spec  # noqa: E402


class ParseSpecTests(unittest.TestCase):
    def test_float_stereo(self):
        self.assertEqual(parse_spec("float32le 2ch 44100Hz"), (44.1, 2))

    def test_s16_mono_48k(self):
        self.assertEqual(parse_spec("s16le 1ch 48000Hz"), (48.0, 1))

    def test_garbage(self):
        self.assertEqual(parse_spec(""), (None, None))
        self.assertEqual(parse_spec("weird"), (None, None))


class DescribeTests(unittest.TestCase):
    def test_local_with_eq_and_codec(self):
        path = describe("local", "LSX II LT", True, "ldac", "float32le 2ch 44100Hz")
        self.assertEqual(path.text, "Spotify app → EQ → LSX II LT · LDAC")
        self.assertEqual((path.rate_khz, path.channels), (44.1, 2))

    def test_codec_shown_uppercase(self):
        self.assertEqual(describe("local", "Buds", False, "sbc_xq", "").hops[-1], "Buds · SBC_XQ")

    def test_describe_without_stream_spec(self):
        path = describe("local", "Jabra", True, "", "")
        self.assertEqual((path.rate_khz, path.channels), (None, None))
        self.assertEqual(path.text, "Spotify app → EQ → Jabra")

    def test_remote(self):
        path = describe("remote", "", True, "", "")
        self.assertEqual(path.text, "Spotify Connect → another device")
        self.assertEqual((path.rate_khz, path.channels), (None, None))

    def test_engine(self):
        path = describe("engine", "Omaamp engine", True, "", "")
        self.assertEqual((path.text, path.rate_khz, path.channels), ("Omaamp engine", 44.1, 2))

    def test_none_is_empty(self):
        self.assertEqual(describe("none", "", True, "", "").hops, [])


class OutputsTests(unittest.TestCase):
    def test_bluetooth_codec_read(self):
        sink = {"name": "bluez_output.84_17.1", "index": 5, "description": "LSX II",
                "properties": {"api.bluez5.codec": "aac"}}
        with mock.patch.object(outputs, "_pactl", return_value=[sink]):
            self.assertEqual(outputs.sinks()[0].codec, "aac")

    def test_sinks_without_properties(self):
        with mock.patch.object(outputs, "_pactl", return_value=[{"name": "x", "index": 3}]):
            self.assertEqual(outputs.sinks()[0].codec, "")

    def test_stream_spec_of_spotify_input(self):
        inputs = [{"index": 1, "properties": {"application.name": "Firefox"}, "sample_specification": "s16le 2ch 48000Hz"},
                  {"index": 2, "properties": {"application.name": "spotify"},
                   "sample_specification": "float32le 2ch 44100Hz"}]
        with mock.patch.object(outputs, "_pactl", return_value=inputs):
            self.assertEqual(outputs.spotify_stream_spec(), "float32le 2ch 44100Hz")

    def test_no_spotify_stream(self):
        with mock.patch.object(outputs, "_pactl", return_value=[]):
            self.assertEqual(outputs.spotify_stream_spec(), "")


if __name__ == "__main__":
    unittest.main()
