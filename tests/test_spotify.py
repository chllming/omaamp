"""Offline tests for Spotify config handling, track mapping and the sign-in server."""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp import signin  # noqa: E402
from omaamp import spotify as sp  # noqa: E402

CID = "0123456789abcdef0123456789abcdef"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.toml"
        self.patch = mock.patch.object(sp, "CLIAMP_CONFIG", self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_adds_client_id_to_existing_section(self):
        self.path.write_text('provider = "spotify"\n\n# keep me\n[spotify]\nbitrate = 320\n\n[qobuz]\nx = 1\n')
        sp.write_client_id(CID)
        text = self.path.read_text()
        self.assertEqual(sp.read_client_id(), CID)
        self.assertIn("# keep me", text)
        self.assertIn("bitrate = 320", text)
        self.assertIn("[qobuz]\nx = 1", text)
        self.assertEqual(text.count("client_id"), 1)

    def test_replaces_existing_client_id(self):
        self.path.write_text('[spotify]\nclient_id = "old"\nbitrate = 160\n')
        sp.write_client_id(CID)
        self.assertEqual(sp.read_client_id(), CID)
        self.assertEqual(self.path.read_text().count("client_id"), 1)
        self.assertIn("bitrate = 160", self.path.read_text())

    def test_creates_section_when_missing(self):
        self.path.write_text('provider = "radio"\n')
        sp.write_client_id(CID)
        self.assertEqual(sp.read_client_id(), CID)
        self.assertIn('provider = "radio"', self.path.read_text())

    def test_client_id_shape(self):
        self.assertTrue(sp.CLIENT_ID_RE.match(CID))
        self.assertFalse(sp.CLIENT_ID_RE.match("not-an-id"))


class TrackInfoTests(unittest.TestCase):
    def test_maps_web_api_track_to_cliamp_track(self):
        track = {
            "id": "abc", "uri": "spotify:track:abc", "name": "Song", "duration_ms": 213500, "track_number": 3,
            "artists": [{"name": "A"}, {"name": "B"}],
            "album": {"name": "Album", "release_date": "2013-05-17",
                      "images": [{"url": "https://i.scdn.co/image/big", "width": 640},
                                 {"url": "https://i.scdn.co/image/mid", "width": 300}]},
        }
        info = sp.track_info(track)
        self.assertEqual(info["path"], "spotify:track:abc")
        self.assertEqual(info["artist"], "A, B")
        self.assertEqual(info["duration_secs"], 213)
        self.assertEqual(info["year"], 2013)
        self.assertEqual(info["album_art_url"], "https://i.scdn.co/image/mid")

    def test_spotify_id(self):
        self.assertEqual(sp.spotify_id("spotify:track:4uLU6hMCjMI75M1A2tKUQC"), "4uLU6hMCjMI75M1A2tKUQC")
        self.assertIsNone(sp.spotify_id("spotify:track:demo"))  # not a base62 id: no API call
        self.assertIsNone(sp.spotify_id("/music/x.flac"))

    def test_the_scopes_cover_playing_through_connect(self):
        self.assertLessEqual({"user-read-playback-state", "user-modify-playback-state"}, set(sp.SCOPES))
        self.assertFalse([s for s in sp.SCOPES if s.startswith(("playlist-modify", "user-library-modify", "streaming"))])

    def test_omaamp_scopes_are_within_cliamps(self):
        # One consent screen only works if cliamp's own step asks for nothing new.
        self.assertTrue(set(sp.SCOPES) <= set(signin.CLIAMP_SCOPES))


class FakeHidden:
    url = ""

    def alive(self):
        return True


class CallbackServer(unittest.TestCase):
    ENGINE = False

    def setUp(self):
        app = mock.Mock()
        app.pal.roles = {"bg": "#000000"}
        self.flow = signin.SignInFlow(app, CID, lambda *a: None, lambda *a: None, with_engine=self.ENGINE)
        self.flow.hidden = FakeHidden() if self.ENGINE else None
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), signin._handler_for(self.flow))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()



class ConnectSignInTests(CallbackServer):
    """Playback through Spotify Connect: one consent, one page, done."""

    def back(self):
        return self.get(f"/callback?code=thecode&state={self.flow.state}")

    def test_one_consent_and_a_greeting(self):
        self.flow.app.api.get_sync.return_value = {"display_name": "Ada <b>"}
        code, body = self.back()
        self.assertEqual(code, 200)
        self.assertIn("Hello Ada &lt;b&gt;.", body)
        self.assertNotIn("fetch('/status'", body)  # nothing left to wait for
        self.flow.app.api.exchange_code.assert_called_once_with("thecode", self.flow.verifier, CID)
        self.assertTrue(self.flow.omaamp_ok)

    def test_an_account_the_app_does_not_know_is_told_so_and_not_kept(self):
        self.flow.app.api.get_sync.side_effect = sp.SpotifyError(403, "forbidden")
        _code, body = self.back()
        self.assertIn("User Management", body)
        self.flow.app.api.disconnect.assert_called_once()
        self.assertFalse(self.flow.omaamp_ok)

    def test_a_hiccup_after_the_token_does_not_undo_the_sign_in(self):
        self.flow.app.api.get_sync.side_effect = sp.SpotifyError(429, "slow down")
        self.assertEqual(self.back()[0], 200)
        self.assertTrue(self.flow.omaamp_ok)
        self.flow.app.api.disconnect.assert_not_called()

    def test_the_whole_flow_opens_one_page_and_starts_no_engine(self):
        opened = []
        self.flow.app.api.get_sync.return_value = {"display_name": "Ada"}

        def browser(url):
            opened.append(url)
            state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
            threading.Thread(target=urllib.request.urlopen, daemon=True, args=(
                f"http://127.0.0.1:{self.flow.server.server_address[1]}/callback?code=c&state={state}",)).start()
            return True

        free = ThreadingHTTPServer
        with mock.patch.object(signin.host, "open_url", browser), mock.patch.object(signin.sp, "write_client_id"), \
             mock.patch.object(signin.sp, "read_client_id", return_value=CID), \
             mock.patch.object(signin, "HiddenCliamp") as hidden, mock.patch.object(signin.eng, "stop_engine") as stop, \
             mock.patch.object(signin, "ThreadingHTTPServer", lambda _addr, h: free(("127.0.0.1", 0), h)):
            self.assertTrue(self.flow._flow())
        self.flow.server.shutdown()
        self.flow.server.server_close()
        self.assertEqual(len(opened), 1)
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(opened[0]).query)["scope"][0].split(), sp.SCOPES)
        hidden.assert_not_called()
        stop.assert_not_called()


class EngineSignInTests(CallbackServer):
    """The embedded engine as the player: its own sign-in follows in the same tab."""

    ENGINE = True

    def test_rejects_stale_state(self):
        code, body = self.get("/callback?code=x&state=wrong")
        self.assertEqual(code, 400)
        self.assertIn("stale", body)

    def test_reports_spotify_error(self):
        code, _body = self.get(f"/callback?error=access_denied&state={self.flow.state}")
        self.assertEqual(code, 200)
        self.assertIn("access_denied", self.flow.omaamp_error)

    def test_status_hands_over_cliamp_url(self):
        _code, body = self.get("/status")
        self.assertEqual(json.loads(body), {"text": "Starting cliamp…"})
        self.flow.hidden.url = "https://accounts.spotify.com/authorize?x=1"
        _code, body = self.get("/status")
        self.assertEqual(json.loads(body)["next"], self.flow.hidden.url)
        self.flow.done = True
        _code, body = self.get("/status")
        self.assertTrue(json.loads(body)["done"])

    def test_successful_callback_exchanges_code_and_polls(self):
        code, body = self.get(f"/callback?code=thecode&state={self.flow.state}")
        self.assertEqual(code, 200)
        self.flow.app.api.exchange_code.assert_called_once_with("thecode", self.flow.verifier, CID)
        self.assertTrue(self.flow.omaamp_ok)
        self.assertIn("fetch('/status'", body)


if __name__ == "__main__":
    unittest.main()
