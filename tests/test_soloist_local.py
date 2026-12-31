import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from omaamp import soloist_run as run
from omaamp.backends.connect import Connect

VERSION = "soloist 2.0.0.25 build 1797206471 (20261214) (g9ed23c064a) (linux/x86_64)"


class SoloistLocal(unittest.TestCase):
    def test_choice_auto_prefers_soloist(self):
        self.assertEqual(run.local_player_choice({}, True, True, False), 'soloist')
        for flags in [(False, True, False), (True, False, False), (True, True, True)]:
            self.assertEqual(run.local_player_choice({}, *flags), 'desktop')
        self.assertEqual(run.local_player_choice({'local_player':'desktop'}, True, True, False), 'desktop')

    def test_version_parse_and_expiry_days(self):
        self.assertEqual(run.days_left(VERSION, 1797206471), 90)
        self.assertEqual(run.days_left(VERSION, 1797206471 + 90*86400), 0)
        self.assertIsNone(run.days_left('unknown'))

    def test_doctor_soloist_key_perms(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"key"
            f.write_text("SOLOIST_API_KEY=test-only\n")
            os.chmod(f, 0o644)
            self.assertFalse(run.key(f))
            os.chmod(f, 0o600)
            self.assertEqual(run.key(f), "test-only")
            link = Path(tmp)/'link'
            link.symlink_to(f)
            self.assertFalse(run.key(link))

    def test_active_transport(self):
        api = Mock()
        c = Connect(api, Mock(), Mock())
        client = c.soloist = Mock(active=True, connected=True, logged_in=True)
        for name, args in [('play',()),('volume',(30,)), ('seek',(2,)),('shuffle',(True,)),('repeat',('all',)),('next',()),('previous',()),('pause',())]:
            getattr(c,name)(*args)
            getattr(client,name).assert_called_once_with(*args)
        api.run.assert_not_called()

    def test_expired_soloist_falls_back_once(self):
        c = Connect(Mock(), Mock(), Mock())
        c.prefer_soloist = True
        c.start_local = Mock(side_effect=lambda cb: cb(False))
        with patch.object(c, '_ensure_desktop') as desktop:
            c.ensure_local(Mock())
            desktop.assert_called_once()
            c.start_local.assert_called_once()

    def test_drop_does_not_transfer(self):
        c = Connect(Mock(), Mock(), Mock())
        c.snapshot = {'device':run.device_name(), 'state':'playing'}
        c.soloist_lost()
        c.api.run.assert_not_called()
        self.assertFalse(c.soloist_active)


class LocalAudioSafety(unittest.TestCase):
    def test_missing_speaker_never_selects_another_sink(self):
        from omaamp import pweq
        sinks = [Mock(), Mock()]
        sinks[0].name, sinks[1].name = "desktop", pweq.INPUT
        self.assertEqual(pweq.destination(sinks, "missing", "desktop"), "")
        self.assertEqual(pweq.destination(sinks, "", pweq.INPUT), "")
        self.assertEqual(pweq.destination(sinks, "desktop", pweq.INPUT), "desktop")

    def test_quit_fallback_addresses_only_the_same_soloist(self):
        from omaamp.app import OmaampApp
        app = Mock()
        app.connect.snapshot = {"device_id": "solo", "soloist": True, "state": "playing"}
        app.api.run.side_effect = lambda work, done, fail: done(work())
        OmaampApp._check_pause(app, "solo")
        app.api.request_sync.assert_called_once_with("PUT", "/me/player/pause", {"device_id": "solo"})
        for current in ({"state":"paused", "device_id":"solo"}, {"state":"playing", "device_id":"other"}):
            app.connect.snapshot = current
            OmaampApp._check_pause(app, "solo")
        self.assertEqual(app.api.request_sync.call_count, 1)
