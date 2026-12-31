"""Web API budget: Connect poll cadence, 429 handling and usage counts (no network)."""

import email.message
import io
import json
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from omaamp.backends import connect as cn  # noqa: E402
from omaamp import hypr  # noqa: E402
from omaamp import spotify as sp  # noqa: E402


def player(progress_ms=60000, duration_ms=222000, playing=True, uri="spotify:track:t1"):
    return {
        "is_playing": playing,
        "progress_ms": progress_ms,
        "device": {"id": "dev1", "name": "Hifi", "type": "Speaker", "volume_percent": 30},
        "item": {"id": uri.rsplit(":", 1)[-1], "uri": uri, "name": "Song", "duration_ms": duration_ms,
                 "artists": [{"name": "Artist"}], "album": {"name": "Album"}},
    }


class FakeAPI:
    connected = True

    def __init__(self):
        self.blocked_until = 0.0
        self.block_reason = ""
        self.calls = 0

    def blocked_for(self):
        return max(0.0, self.blocked_until - time.time())

    def run(self, work, done, fail=None):
        self.calls += 1


class PollScheduleTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeAPI()
        self.visible = True
        self.c = cn.Connect(self.api, lambda snap: None, lambda exc, quiet=False: None, lambda: self.visible)

    def poll_and_answer(self, data):
        self.c.poll()
        self.c._got(data)

    def test_cadence_by_state_and_visibility(self):
        self.poll_and_answer({})  # 204: nothing playing anywhere
        self.assertEqual(self.c.interval(), 20.0)
        self.visible = False
        self.assertEqual(self.c.interval(), 90.0)
        self.poll_and_answer(player())
        self.assertEqual(self.c.interval(), 30.0)
        self.visible = True
        self.assertEqual(self.c.interval(), 6.0)

    def test_never_faster_than_one_call_per_six_seconds_when_idle(self):
        # The old poller made 60 calls a minute in every state.
        for state in POLL_STATES:
            self.assertGreaterEqual(cn.POLL_INTERVALS[state], 6.0)

    def test_polls_at_track_end(self):
        self.poll_and_answer(player(progress_ms=218000))  # 4 s left
        due = self.c.next_due() - time.monotonic()
        self.assertAlmostEqual(due, 4.0 + cn.TRACK_END_SLACK, delta=0.2)

    def test_track_end_never_closer_than_min_repoll(self):
        self.poll_and_answer(player(progress_ms=221900))
        due = self.c.next_due() - self.c._last_poll
        self.assertGreaterEqual(due, cn.MIN_REPOLL - 0.01)

    def test_stalled_track_end_falls_back_to_interval(self):
        for _ in range(4):
            self.poll_and_answer(player(progress_ms=221500))
        self.assertEqual(self.c._track_end, 0.0)
        self.assertAlmostEqual(self.c.next_due() - self.c._last_poll, 6.0, delta=0.01)
        self.poll_and_answer(player(progress_ms=1000, uri="spotify:track:t2"))  # next song resets it
        self.assertGreater(self.c._track_end, 0.0)

    def test_paused_has_no_track_end_poll(self):
        self.poll_and_answer(player(progress_ms=221000, playing=False))
        self.assertEqual(self.c._track_end, 0.0)

    def test_kick_is_two_polls(self):
        self.poll_and_answer(player())
        self.c.kick()
        self.assertEqual(len(self.c._kicks), len(cn.KICK_DELAYS))
        self.assertAlmostEqual(self.c.next_due() - time.monotonic(), cn.KICK_DELAYS[0], delta=0.1)

    def test_no_calls_while_blocked(self):
        self.api.blocked_until = time.time() + 120
        self.api.block_reason = sp.QUOTA_EXCEEDED
        self.c.poll()
        self.c._tick()
        self.assertEqual(self.api.calls, 0)

    def test_quota_block_stretches_intervals(self):
        self.poll_and_answer(player())
        self.api.block_reason = sp.QUOTA_EXCEEDED
        for expected in (12.0, 24.0, 24.0):  # doubles per new block, capped at 4x
            self.api.blocked_until = time.time() + 10 + expected  # a distinct block each time
            self.c._note_block(time.monotonic())
            self.assertEqual(self.c.interval(), expected)
        self.c._note_block(time.monotonic())  # the same block again changes nothing
        self.assertEqual(self.c.interval(), 24.0)
        self.assertEqual(self.c.interval(time.monotonic() + cn.QUOTA_BACKOFF_HOLD + 60), 6.0)

    def test_burst_limit_does_not_stretch(self):
        self.poll_and_answer(player())
        self.api.blocked_until = time.time() + 30
        self.api.block_reason = ""
        self.c._note_block(time.monotonic())
        self.assertEqual(self.c.interval(), 6.0)


POLL_STATES = list(cn.POLL_INTERVALS)


def http_429(body: bytes, retry_after: str | None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://api.spotify.com/v1/me/player", 429, "Too Many Requests",
                                  headers, io.BytesIO(body))


QUOTA_BODY = json.dumps({"error": {"status": 429, "message": "Too many requests", "reason": "QUOTA_EXCEEDED"}}).encode()


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        state = Path(self.tmp.name)
        self.patches = [
            mock.patch.object(sp, "STATE_DIR", state),
            mock.patch.object(sp, "TOKEN_PATH", state / "spotify-token.json"),
            mock.patch.object(sp, "USAGE_PATH", state / "api-usage.json"),
        ]
        for p in self.patches:
            p.start()
        self.api = sp.SpotifyAPI()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_quota_exceeded_is_recognised(self):
        err = self.api._limited(http_429(QUOTA_BODY, "276"))
        self.assertEqual(err.status, 429)
        self.assertTrue(err.quota)
        self.assertEqual(err.retry_after, 276)
        self.assertIn("quota", str(err))
        self.assertAlmostEqual(self.api.blocked_for(), 276, delta=2)
        self.assertEqual(self.api.block_reason, sp.QUOTA_EXCEEDED)
        with self.assertRaises(sp.SpotifyError) as ctx:
            self.api.get_sync("/me/player")  # refused locally, no request
        self.assertTrue(ctx.exception.quota)

    def test_long_retry_after_is_capped(self):
        self.api._limited(http_429(QUOTA_BODY, "61887"))
        self.assertLessEqual(self.api.blocked_for(), sp.MAX_BLOCK)

    def test_burst_limit_without_header(self):
        err = self.api._limited(http_429(b"", None))
        self.assertFalse(err.quota)
        self.assertEqual(err.retry_after, 30)

    def test_quota_without_header_waits_five_minutes(self):
        err = self.api._limited(http_429(QUOTA_BODY, None))
        self.assertEqual(err.retry_after, 300)

    def test_endpoint_labels_fold_ids(self):
        self.assertEqual(sp.endpoint_label("GET", "https://api.spotify.com/v1/me/player?additional_types=episode"),
                         "GET /me/player")
        self.assertEqual(sp.endpoint_label("GET", "https://api.spotify.com/v1/artists/0OdUWJ0sBjDrqHygGUXeCF/albums"),
                         "GET /artists/{id}/albums")

    def test_usage_is_counted_and_written(self):
        req = urllib.request.Request("https://api.spotify.com/v1/me/player")
        for _ in range(3):
            self.api._record(req, 200)
        self.api._record(req, 429)
        self.assertEqual(self.api.usage()["GET /me/player"], 4)
        self.api._write_usage(force=True)
        report = json.loads(sp.USAGE_PATH.read_text())
        self.assertEqual(report["calls_last_hour"], 4)
        self.assertEqual(report["limited_last_hour"], 1)
        self.assertEqual(report["by_endpoint"], {"GET /me/player": 4})


class HyprVisibilityTests(unittest.TestCase):
    MONITORS = [{"name": "DP-1", "activeWorkspace": {"id": 1}, "specialWorkspace": {"id": 0}}]

    def test_on_shown_workspace(self):
        clients = [{"pid": 42, "workspace": {"id": 1}, "mapped": True, "hidden": False}]
        self.assertTrue(hypr.on_screen(clients, self.MONITORS, 42))

    def test_on_hidden_workspace(self):
        clients = [{"pid": 42, "workspace": {"id": 2}, "mapped": True, "hidden": False}]
        self.assertFalse(hypr.on_screen(clients, self.MONITORS, 42))

    def test_other_process_does_not_count(self):
        clients = [{"pid": 7, "workspace": {"id": 1}}]
        self.assertFalse(hypr.on_screen(clients, self.MONITORS, 42))

    def test_open_special_workspace_counts(self):
        monitors = [{"activeWorkspace": {"id": 1}, "specialWorkspace": {"id": -98}}]
        clients = [{"pid": 42, "workspace": {"id": -98}}]
        self.assertTrue(hypr.on_screen(clients, monitors, 42))

    def test_unknown_without_hyprland(self):
        with mock.patch.dict("os.environ", {"HYPRLAND_INSTANCE_SIGNATURE": ""}):
            self.assertIsNone(hypr.window_on_screen())


if __name__ == "__main__":
    unittest.main()
