"""The real window with a made-up library and a scripted Spotify. It is built but never shown."""

import itertools
import tempfile
import unittest
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from omaamp import demo  # noqa: E402
from omaamp.library import Library  # noqa: E402

COUNT = itertools.count()


def settle(ms=0):
    """Run what the main loop has waiting, and with ``ms`` whatever is due by then."""
    ctx, done = GLib.MainContext.default(), []
    GLib.timeout_add(ms, lambda: (done.append(1), GLib.SOURCE_REMOVE)[1])
    while not done:
        ctx.iteration(True)


class Api:
    """Answers at once from ``answers`` (path -> data or exception), unless ``hold`` keeps them for later."""

    connected, blocked_until, block_reason = True, 0.0, ""

    def __init__(self):
        self.asked, self.answers, self.hold, self.held = [], {}, False, []

    def blocked_for(self):
        return 0.0

    def get_sync(self, path, params=None):
        self.asked.append((path, params))
        answer = self.answers.get(path, {})
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, path, params=None, done=None, failed=None):
        self.run(lambda: self.get_sync(path, params), done, failed)

    def run(self, work, done=None, failed=None):
        try:
            value, tell = work(), done
        except Exception as exc:  # noqa: BLE001 - what the real one hands to ``failed``
            value, tell = exc, failed
        if tell:
            self.held.append((tell, value)) if self.hold else tell(value)


def build(connected=True):
    if not Gtk.init_check():
        raise unittest.SkipTest("no display")
    from omaamp.app import OmaampApp, _NullEngine
    from omaamp.theme import Fonts
    from omaamp.window import OmaampWindow
    from omaamp import spotify

    spotify.read_client_id = lambda: "a-key" if connected else ""  # not the one of whoever runs the tests

    app = OmaampApp(isolated=True)
    app.set_application_id(f"christianlanng.OmaampTest{next(COUNT)}")  # one per test on the bus
    app.register()
    app.prefs.clear()
    from omaamp.model import DEFAULT_PREFS
    import copy

    app.prefs.update(copy.deepcopy(DEFAULT_PREFS))
    app.prefs.readonly = True
    app._fonts, app.api, app.images, app.engine = Fonts(), Api(), demo.Images(), _NullEngine()
    app.api.connected = connected
    app.library = Library(Path(tempfile.mkdtemp()) / "library.json")
    demo.fill(app.library)
    app.library.refresh = lambda *a, **k: False
    app.model.connected = True
    app.model.apply({"state": "playing", "duration": 200, "position": 5.0, "device": "KEF", "device_id": "kef",
                     "track": {**app.library.songs[0]["track"]}})
    app.played = []
    app.play_tracks = lambda tracks, start=0, label="": app.played.append(([t["title"] for t in tracks], start))
    app._load_look()
    app.window = OmaampWindow(app)
    app.window.scene.submit = lambda *a: False  # no 3D process in tests of the tiles
    return app
