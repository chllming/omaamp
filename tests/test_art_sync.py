"""The song page follows every snapshot, not only track changes seen while it was mapped.

Before 0.7.5 a track change that arrived while the window was minimized (or before the
panel was first mapped) was lost until the next track: the panel said "Nothing playing"
during playback.
"""

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")

from omaamp.app import OmaampApp  # noqa: E402

TRACK = {"title": "Song", "artist": "Band", "path": "spotify:track:x"}


class FakeArt:
    def __init__(self, mapped):
        self.mapped = mapped
        self.calls = []

    def get_mapped(self):
        return self.mapped

    def refresh(self, force=False):
        self.calls.append(force)


class FakeModel:
    def __init__(self):
        self.snapshot = {}
        self.drag = {}

    def apply(self, snap):
        self.snapshot = snap


def make_app(mapped):
    window = types.SimpleNamespace(
        song=FakeArt(mapped), pl=types.SimpleNamespace(on_snapshot=lambda old, new: None),
        redraw=lambda: None, set_visible=lambda v: None, present=lambda: None)
    app = types.SimpleNamespace(
        control=types.SimpleNamespace(publish=lambda: None), window=window, model=FakeModel(), prefs={}, mpris=None, connect=None, speakers=None, connect_mode=True,
        _snapshot_path="", _manage_local_audio=lambda snap: None, artist_info={})
    app._sync_art = lambda: OmaampApp._sync_art(app)
    return app


class SyncArtTests(unittest.TestCase):
    def test_sync_art_refreshes_when_mapped(self):
        app = make_app(mapped=True)
        OmaampApp._sync_art(app)
        self.assertEqual(app.window.song.calls, [False])

    def test_sync_art_skips_unmapped(self):
        app = make_app(mapped=False)
        OmaampApp._sync_art(app)
        self.assertEqual(app.window.song.calls, [])

    def test_snapshot_with_same_track_still_syncs(self):
        # The track changed while the window was hidden; the next poll repeats the same track.
        app = make_app(mapped=True)
        app.model.snapshot = {"state": "playing", "track": dict(TRACK)}
        OmaampApp.on_connect_snapshot(app, {"state": "playing", "track": dict(TRACK)})
        self.assertEqual(app.window.song.calls, [False])

    def test_restore_syncs_art(self):
        app = make_app(mapped=True)
        OmaampApp.restore(app)
        self.assertEqual(app.window.song.calls, [False])


if __name__ == "__main__":
    unittest.main()
