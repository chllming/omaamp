"""Offline replay of synthetic Soloist frames. No player, account or network."""

import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.backends.soloist import SoloistClient, endpoint, snapshot_from  # noqa: E402
from tools import probe_soloist  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "soloist"


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeSocket:
    def __init__(self, *events, hold=False):
        self.events = events
        self.hold = hold
        self.sent = []
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def send_json(self, frame):
        self.sent.append(frame)

    async def __aiter__(self):
        for event in self.events:
            msg = Mock(type=aiohttp.WSMsgType.TEXT)
            msg.json.return_value = event
            yield msg
        if self.hold:
            await asyncio.Event().wait()


class ProbeTests(unittest.TestCase):
    def test_endpoint_only_uses_local_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for value in ("0", "-1", "65536", "1234@elsewhere"):
                (directory / "ws.port").write_text(value)
                with self.assertRaises(ValueError):
                    endpoint(directory)
            (directory / "ws.port").write_text("9090\n")
            self.assertEqual(endpoint(directory), "ws://127.0.0.1:9090")
            (directory / "ws.addr").write_text("0.0.0.0")
            with self.assertRaises(ValueError):
                endpoint(directory)

    def test_probe_only_sends_queries(self):
        samples = {key: fixture(key) for key in ("auth", "state", "queue", "events")}
        ws = FakeSocket(samples["auth"], samples["auth"], samples["state"], samples["queue"], *samples["events"])
        data = asyncio.run(probe_soloist.read(ws, 1))
        self.assertEqual([frame["command"] for frame in ws.sent], ["get_auth_state", "get_state", "get_queue"])
        self.assertEqual(data, {k: probe_soloist.sanitise(v) for k, v in samples.items()})

    def test_probe_removes_private_fields(self):
        clean = probe_soloist.sanitise({
            "device_name": "secret", "session_id": "secret", "uid": "secret",
            "context": {"entity_type": "playlist", "uri": "spotify:playlist:secret",
                        "decorations": {"identity": {"name": "secret"}}},
            "item": {"entity_type": "track", "uri": "spotify:track:example",
                     "url": "https://i.scdn.co/image/sample?token=secret#secret"},
        })
        self.assertNotIn("secret", json.dumps(clean))
        self.assertEqual(clean["item"]["url"], "https://i.scdn.co/image/sample")
        self.assertEqual(clean["item"]["uri"], "spotify:track:example")


class SnapshotTests(unittest.TestCase):
    def test_snapshot_from_state_fixture(self):
        snap = snapshot_from(fixture("state"), now_ms=1700000001750)
        self.assertEqual(snap["mode"], "connect")
        self.assertEqual(snap["state"], "playing")
        self.assertTrue(snap["is_active"])
        self.assertEqual(snap["device_id"], "")
        self.assertEqual(snap["track"], {
            "path": "spotify:track:syntheticFirstTrack001",
            "title": "First light", "artist": "Example band, Sample guest", "album": "Northbound",
            "album_art_url": "https://i.scdn.co/image/synthetic-xlarge", "duration_secs": 192,
        })
        self.assertEqual(snap["duration"], 192.0)
        self.assertEqual(snap["position"], 38.45)
        self.assertEqual(snap["volume_pct"], 24)
        self.assertEqual(snap["repeat"], "All")
        self.assertTrue(snap["shuffle"])
        self.assertTrue(snap["seekable"])
        self.assertEqual(snap["context_uri"], "spotify:album:syntheticFirstAlbum001")

    def test_interpolation_stops_on_pause_and_at_end(self):
        state = fixture("state")
        state["position"]["speed"] = 1.5
        self.assertAlmostEqual(snapshot_from(state, 1700000001000)["position"], 38.2)
        self.assertEqual(snapshot_from(state, 1800000000000)["position"], 192.0)
        state["status"] = "paused"
        self.assertEqual(snapshot_from(state, 1800000000000)["position"], 36.7)
        state.update(status="idle", item={})
        snap = snapshot_from(state, 1800000000000)
        self.assertIsNone(snap["track"])
        self.assertEqual(snap["state"], "stopped")


class FakeSession:
    def __init__(self, *attempts):
        self.attempts = iter(attempts)
        self.urls = []
        self.io_threads = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        pass

    def ws_connect(self, url, **kwargs):
        self.urls.append(url)
        self.io_threads.append(threading.current_thread())
        attempt = next(self.attempts)
        if isinstance(attempt, Exception):
            raise attempt
        return attempt


def pump_until(condition):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + 2
    while not condition() and time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.002)
    return condition()


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.port = self.directory / "ws.port"
        self.port.write_text("9090")
        self.states, self.auth, self.queues, self.lifecycle, self.callbacks = [], [], [], [], []

    def start(self, *attempts):
        self.session = FakeSession(*attempts)
        self.client = SoloistClient(
            self.directory, self.state_update, self.auth.append, self.queues.append,
            session_factory=lambda: self.session, on_disconnect=lambda: self.lifecycle.append("drop"),
            on_exhausted=lambda: self.lifecycle.append("exhausted"),
        )
        self.addCleanup(self.client.stop)
        self.client.start()

    def state_update(self, snap):
        self.callbacks.append(threading.current_thread())
        self.states.append(snap)

    def test_events_patch_snapshot(self):
        self.start(FakeSocket(fixture("auth"), fixture("state"), *fixture("events")[:-1], hold=True))
        self.assertTrue(pump_until(lambda: len(self.states) == 7))
        self.assertEqual(self.states[0]["device"], "Synthetic (Omaamp)")
        self.assertEqual(self.states[1]["position"], 0)
        snap = self.states[-1]
        self.assertGreater(snap["revision"], self.states[0]["revision"])
        self.assertEqual(snap["track"]["title"], "Daybreak")
        self.assertEqual(snap["state"], "paused")
        self.assertEqual(snap["volume_pct"], 19)
        self.assertEqual(snap["duration"], 154.0)
        self.assertEqual(snap["position"], 1.25)
        self.assertFalse(snap["shuffle"])
        self.assertEqual(snap["repeat"], "One")
        self.assertEqual(snap["context_uri"], "")
        self.assertIs(self.callbacks[0], threading.main_thread())
        self.assertIsNot(self.session.io_threads[0], threading.main_thread())

    def test_only_active_authenticated_session_can_drive_playback(self):
        ws = FakeSocket(fixture("auth"), fixture("events")[-1], fixture("queue"),
                        dict(fixture("state"), is_active=False), hold=True)
        self.start(ws)
        self.assertTrue(pump_until(lambda: self.auth and not self.auth[-1]["is_active"]))
        self.assertTrue(self.client.logged_in)
        self.assertFalse(self.client.active)
        self.assertEqual(self.states, [])
        self.assertEqual(self.queues, [])
        self.client.volume(70)
        self.client.play()
        self.client.activate()
        self.assertTrue(pump_until(lambda: any(m["command"] == "activate" for m in ws.sent)))
        self.assertFalse({"play", "set_volume"}.intersection(m["command"] for m in ws.sent))

    def test_logout_clears_state(self):
        self.start(FakeSocket(fixture("auth"), fixture("state"), dict(fixture("auth"), logged_in=False),
                              fixture("state"), fixture("queue"), hold=True))
        self.assertTrue(pump_until(lambda: self.auth and not self.auth[-1]["logged_in"]))
        self.assertFalse(self.client.logged_in)
        self.assertFalse(self.client.active)
        self.assertEqual(self.queues, [])
        self.assertLessEqual(len(self.states), 1)

    def test_queue_is_ready_for_the_playlist(self):
        ws = FakeSocket(fixture("auth"), fixture("state"), fixture("queue"), hold=True)
        self.start(ws)
        self.assertTrue(pump_until(lambda: self.queues and len(ws.sent) >= 2))
        upcoming = self.queues[0]["upcoming"]
        self.assertEqual(upcoming[0]["path"], "spotify:track:syntheticLaterTrack001")
        self.assertEqual(upcoming[0]["title"], "Daybreak")
        self.assertEqual(upcoming[1]["artist"], "Sample show")
        self.assertEqual(self.queues[0]["previous"][0]["path"], "spotify:track:syntheticPriorTrack001")
        self.assertIn({"type": "command", "command": "get_queue", "limit": 10}, ws.sent)

    def test_repeat_sends_two_commands_in_order(self):
        ws = FakeSocket(fixture("auth"), fixture("state"), hold=True)
        self.start(ws)
        self.assertTrue(pump_until(lambda: self.states))
        for mode in ("off", "context", "track", "all", "one"):
            self.client.repeat(mode)
        self.assertTrue(pump_until(lambda: len([m for m in ws.sent if "enabled" in m]) == 10))
        self.assertEqual([(m["command"], m["enabled"]) for m in ws.sent if "enabled" in m], [
            ("set_repeat_track", False), ("set_repeat_context", False),
            ("set_repeat_track", False), ("set_repeat_context", True),
            ("set_repeat_context", False), ("set_repeat_track", True),
            ("set_repeat_track", False), ("set_repeat_context", True),
            ("set_repeat_context", False), ("set_repeat_track", True),
        ])

    def test_transport_fields_and_clamping(self):
        ws = FakeSocket(fixture("auth"), fixture("state"), hold=True)
        self.start(ws)
        self.assertTrue(pump_until(lambda: self.states))
        self.client.play()
        self.client.play("spotify:album:album")
        self.client.pause()
        self.client.next()
        self.client.previous()
        self.client.seek(1.25)
        self.client.volume(125)
        self.client.shuffle(True)
        self.client.add_to_queue("spotify:track:track")
        self.assertTrue(pump_until(lambda: ws.sent and ws.sent[-1]["command"] == "add_to_queue"))
        self.assertEqual(ws.sent[-9:], [
            {"type": "command", "command": "play"},
            {"type": "command", "command": "play", "uri": "spotify:album:album"},
            {"type": "command", "command": "pause"},
            {"type": "command", "command": "skip_next"},
            {"type": "command", "command": "skip_prev"},
            {"type": "command", "command": "seek", "position_ms": 1250},
            {"type": "command", "command": "set_volume", "volume": 100},
            {"type": "command", "command": "set_shuffle", "enabled": True},
            {"type": "command", "command": "add_to_queue", "uri": "spotify:track:track"},
        ])

    def test_error_frame_does_not_drop_connection(self):
        self.start(FakeSocket(fixture("auth"), {"type": "error", "message": "rejected"},
                              {"type": "command_result", "command": "pause"}, fixture("state"), hold=True))
        self.assertTrue(pump_until(lambda: self.states))
        self.assertTrue(self.client.connected)
        self.assertEqual(self.lifecycle, [])

    def test_ws_drop_backs_off(self):
        delays = []

        async def delay(seconds):
            delays.append(seconds)
            self.port.write_text(str(9090 + len(delays)))

        with patch("omaamp.backends.soloist.asyncio.sleep", delay):
            self.start(OSError(), OSError(), OSError(), FakeSocket(fixture("auth"), fixture("state"), hold=True))
            self.assertTrue(pump_until(lambda: self.states))
        self.assertEqual(delays, [2, 5, 15])
        self.assertEqual(self.session.urls, [f"ws://127.0.0.1:{port}" for port in range(9090, 9094)])

    def test_repeated_short_lived_sessions_stop_and_allow_explicit_restart(self):
        delays = []

        async def delay(seconds):
            delays.append(seconds)

        with patch("omaamp.backends.soloist.asyncio.sleep", delay):
            self.start(*(FakeSocket(fixture("auth")) for _ in range(5)),
                       FakeSocket(fixture("auth"), fixture("state"), hold=True))
            self.assertTrue(pump_until(lambda: "exhausted" in self.lifecycle))
        self.assertEqual(delays, [2, 5, 15, 60])
        self.assertEqual(self.lifecycle, ["drop"] * 5 + ["exhausted"])
        self.assertFalse(self.client.connected)
        self.assertFalse(self.client.logged_in)
        self.assertFalse(self.client.active)
        self.client.start()
        self.assertTrue(pump_until(lambda: self.states))
        self.assertTrue(self.client.active)

    def test_stop_cancels_without_retry_or_stale_callbacks(self):
        ws = FakeSocket(fixture("auth"), fixture("state"), hold=True)
        self.start(ws)
        self.assertTrue(pump_until(lambda: self.states))
        self.client.stop()
        self.assertFalse(self.client.connected)
        self.assertTrue(pump_until(lambda: ws.closed))
        self.assertEqual(self.lifecycle, [])
        self.assertEqual(len(self.session.urls), 1)

    def test_device_change_discards_stale_state_and_queue(self):
        # The worker may see a hand-off before GTK has run the callbacks for the old session.
        ws = FakeSocket(fixture("auth"), fixture("state"), fixture("queue"), fixture("events")[-1],
                        dict(fixture("events")[-1], is_active=True), fixture("events")[1],
                        dict(fixture("state"), volume=10), hold=True)
        self.start(ws)
        end = time.monotonic() + 2
        while not ws.sent and time.monotonic() < end:
            time.sleep(0.002)
        self.assertTrue(pump_until(lambda: self.states))
        self.assertEqual(self.queues, [])
        self.assertEqual([state["volume_pct"] for state in self.states], [10])
