"""Tests for the Spotify Connect state mapping (no network)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.backends.connect import REPEAT_TO_API, to_snapshot  # noqa: E402

PLAYER = {
    "is_playing": True,
    "progress_ms": 68000,
    "shuffle_state": True,
    "repeat_state": "context",
    "device": {"id": "dev1", "name": "Hifi", "type": "Speaker", "volume_percent": 21},
    "context": {"uri": "spotify:playlist:abc"},
    "item": {
        "id": "t1", "uri": "spotify:track:t1", "name": "Da Art of Storytellin' (Pt. 1)", "duration_ms": 222000,
        "artists": [{"name": "Outkast"}],
        "album": {"name": "Aquemini", "release_date": "1998-09-29",
                  "images": [{"url": "https://i.scdn.co/image/a", "width": 300}]},
    },
}


class ConnectSnapshotTests(unittest.TestCase):
    def test_maps_player_state(self):
        s = to_snapshot(PLAYER, 7)
        self.assertEqual(s["mode"], "connect")
        self.assertEqual(s["state"], "playing")
        self.assertEqual(s["track"]["path"], "spotify:track:t1")
        self.assertEqual(s["track"]["artist"], "Outkast")
        self.assertEqual(s["duration"], 222.0)
        self.assertAlmostEqual(s["position"], 68.0)
        self.assertEqual(s["repeat"], "All")
        self.assertTrue(s["shuffle"])
        self.assertEqual(s["volume_pct"], 21)
        self.assertEqual(s["device"], "Hifi")
        self.assertEqual(s["revision"], 7)

    def test_paused_and_empty(self):
        s = to_snapshot(dict(PLAYER, is_playing=False), 1)
        self.assertEqual(s["state"], "paused")
        empty = to_snapshot({}, 1)  # 204 No Content: nothing playing anywhere
        self.assertEqual(empty["state"], "stopped")
        self.assertIsNone(empty["track"])
        self.assertNotIn("volume_pct", empty)

    def test_repeat_round_trip(self):
        for ui, api in REPEAT_TO_API.items():
            s = to_snapshot(dict(PLAYER, repeat_state=api), 1)
            self.assertEqual(s["repeat"].lower(), ui)


if __name__ == "__main__":
    unittest.main()
