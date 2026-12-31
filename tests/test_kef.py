"""KEF driver: push state from watch(), writes through the async client, the speaker's sound settings.

FakeKefClient replays tests/fixtures/speakers/kef_events.json and kef_dsp.json (recorded 2026-12-13).
"""

import asyncio
import json
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import GLib  # noqa: E402

from omaamp.devices.base import Speaker  # noqa: E402
from omaamp.devices.driver import AsyncWorker  # noqa: E402
from omaamp.devices.kef import KefDriver  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "speakers"


def pump_until(cond, timeout=2.0):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():
        while ctx.pending():
            ctx.iteration(False)
        time.sleep(0.005)
    return cond()


def kef_state(d):
    """A recorded SpeakerState dict -> an object with the library's attributes."""
    player = types.SimpleNamespace(state=d["player"]["state"], track=None,
                                   is_playing=d["player"]["state"] == "playing")
    st = types.SimpleNamespace(status=d["status"], source=d["source"], volume=d["volume"], muted=d["muted"],
                               player=player, name=d["name"])
    st.is_on = not (d["status"] == "standby" or d["source"] == "standby")
    return st


class FakeKefClient:
    def __init__(self, host, events=None, fail_watch=0, profile_fail=0):
        self.host = host
        self.profile_fail = profile_fail
        self.calls = []
        self.events = events if events is not None else [kef_state(e["state"]) for e in
                                                          json.loads((FIX / "kef_events.json").read_text())]
        dsp = json.loads((FIX / "kef_dsp.json").read_text())
        self.profile = types.SimpleNamespace(**dsp["profile"])
        self.ranges = {k: types.SimpleNamespace(**v) for k, v in dsp["ranges"].items()}
        self.closed = asyncio.Event()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed.set()

    async def watch(self):
        for ev in self.events:
            yield ev
        await self.closed.wait()

    async def get_eq_profile(self):
        if self.profile_fail:
            self.profile_fail -= 1
            raise OSError("KEF in standby: no answer")
        return self.profile

    async def get_eq_ranges(self):
        return self.ranges

    async def update_eq_profile(self, **changes):
        self.calls.append(("update_eq_profile", changes))
        for k, v in changes.items():
            setattr(self.profile, k, v)

    async def set_volume(self, volume):
        self.calls.append(("set_volume", volume))

    async def set_mute(self, muted):
        self.calls.append(("set_mute", muted))

    async def set_source(self, source):
        self.calls.append(("set_source", source))

    async def power_on(self, source=None):
        self.calls.append(("power_on",))

    async def power_off(self):
        self.calls.append(("power_off",))

    async def aclose(self):
        self.closed.set()


KEF = Speaker(id="kef:8417151a2b3c", name="LSX II LT-1a2b3c", kind="kef", host="192.168.1.219", driver="kef")


class KefDriverTests(unittest.TestCase):
    def setUp(self):
        self.worker = AsyncWorker("kef-test")
        self.states = []
        self.client = None
        self.drivers = []

    def tearDown(self):
        for d in self.drivers:
            run, done = d._run_future, d.stop()
            pump_until(lambda: (run is None or run.done()) and (done is None or done.done()))
        self.worker.stop()

    def make(self, writable=True, events=None, profile_fail=0):
        def factory(host):
            self.client = FakeKefClient(host, events, profile_fail=profile_fail)
            return self.client

        d = KefDriver(KEF, self.states.append, client_factory=factory, worker=self.worker, writable=writable)
        self.drivers.append(d)
        d.start()
        self.assertTrue(pump_until(lambda: self.states))
        return d

    def test_events_become_state(self):
        self.make()
        st = self.states[-1]
        self.assertTrue(st.reachable)
        self.assertEqual((st.volume, st.power, st.source, st.playing), (29, "standby", "standby", False))

    def test_track_key_from_player_track(self):
        from omaamp.devices.kef import KefDriver
        st = kef_state(json.loads((FIX / "kef_state.json").read_text())["state"])
        st.player = types.SimpleNamespace(is_playing=True, track=types.SimpleNamespace(title="Song", artist="Band"))
        self.assertEqual(KefDriver._convert(st).track_uri, "Song|Band")
        st.player.track = None
        self.assertEqual(KefDriver._convert(st).track_uri, "")

    def test_set_volume_calls_client(self):
        d = self.make()
        d.set_volume(31)
        d.set_volume(140)  # clamped
        self.assertTrue(pump_until(lambda: len(self.client.calls) >= 2))
        self.assertEqual(self.client.calls[:2], [("set_volume", 31), ("set_volume", 100)])

    def test_power_and_source(self):
        d = self.make()
        d.set_power(True)
        d.set_source("tv")
        d.set_power(False)
        self.assertTrue(pump_until(lambda: len(self.client.calls) >= 3))
        self.assertEqual([c[0] for c in self.client.calls], ["power_on", "set_source", "power_off"])
        self.assertEqual(str(getattr(self.client.calls[1][1], "value", self.client.calls[1][1])), "tv")
        self.assertEqual(d.sources(), ["wifi", "bluetooth", "tv", "optical", "usb"])

    def test_dsp_controls_from_profile(self):
        d = self.make()
        self.assertTrue(pump_until(lambda: d.dsp_controls()))
        controls = {c.key: c for c in d.dsp_controls()}
        self.assertEqual(controls["desk_mode"].kind, "toggle")
        self.assertIs(controls["desk_mode"].value, False)
        treble = controls["treble"]
        self.assertEqual((treble.kind, treble.values[0], treble.values[-1], treble.unit), ("steps", -3, 3, "dB"))
        self.assertEqual(treble.values[1] - treble.values[0], 0.25)
        self.assertEqual(controls["bass_extension"].values, ["less", "standard", "extra"])
        self.assertEqual(controls["balance"].default, 0)
        d.set_dsp("desk_mode", True)
        self.assertTrue(pump_until(lambda: self.client.calls))
        self.assertEqual(self.client.calls[0], ("update_eq_profile", {"desk_mode": True}))
        self.assertTrue(pump_until(lambda: {c.key: c for c in d.dsp_controls()}["desk_mode"].value is True))

    def test_unreachable_then_recovers(self):
        on = json.loads((FIX / "kef_events.json").read_text())[0]["state"]
        self.make(events=[kef_state(on), None, kef_state(on)])
        self.assertTrue(pump_until(lambda: len(self.states) >= 3))
        self.assertTrue(self.states[0].reachable)
        self.assertFalse(self.states[1].reachable)
        self.assertEqual(self.states[1].note, "Not reachable")
        self.assertTrue(self.states[2].reachable)

    def test_read_only_when_probe_failed(self):
        d = self.make(writable=False)
        self.assertEqual(d.caps, set())
        with self.assertRaises(NotImplementedError):
            d.set_volume(30)
        self.assertEqual(self.client.calls, [])
        self.assertTrue(all(c.kind for c in d.dsp_controls()), "settings still readable")

    def test_stop_closes_the_client_and_ends_the_run(self):
        d = self.make()
        run = d._run_future
        done = d.stop()
        self.assertTrue(pump_until(lambda: self.client.closed.is_set() and run.done() and done.done()))
        self.assertIsNone(d.stop(), "a second stop does nothing")

    def test_stop_with_own_worker_finishes_cleanly(self):
        def factory(host):
            self.client = FakeKefClient(host)
            return self.client

        d = KefDriver(KEF, self.states.append, client_factory=factory)
        d.start()
        self.assertTrue(pump_until(lambda: self.states))
        worker = d._worker
        d.stop()
        self.assertTrue(pump_until(lambda: not worker.loop.is_running()))
        self.assertTrue(self.client.closed.is_set())

    def test_settings_load_when_the_speaker_comes_back(self):
        """Off when the driver started (no profile, watch yields None), then on: the settings load."""
        st = kef_state(json.loads((FIX / "kef_state.json").read_text())["state"])
        d = self.make(events=[None, st], profile_fail=1)
        self.assertTrue(pump_until(lambda: len(self.states) >= 2 and self.states[-1].reachable))
        self.assertTrue(pump_until(lambda: d.dsp_controls() != []), "the profile is read again once the KEF answers")

    def test_volume_writes_land_in_order(self):
        """A slow write at 35 must not land after the final 40."""
        d = self.make()
        applied = []

        async def slow_set_volume(v):
            if v == 35:
                await asyncio.sleep(0.2)
            applied.append(v)

        self.client.set_volume = slow_set_volume
        d.set_volume(35)
        d.set_volume(40)
        self.assertTrue(pump_until(lambda: 40 in applied and (35 in applied or len(applied) == 1), 3.0))
        time.sleep(0.3)
        pump_until(lambda: False, 0.1)
        self.assertEqual(applied[-1], 40, applied)

    def test_injected_client_never_loads_the_vendored_library(self):
        from unittest import mock

        from omaamp.devices import libs
        d = self.make()
        with mock.patch.object(libs, "load", side_effect=AssertionError("vendored library loaded in a test")):
            d.set_source("tv")
            d.set_dsp("bass_extension", "extra")
        self.assertTrue(pump_until(lambda: ("set_source", "tv") in self.client.calls))

    def test_writable_caps(self):
        d = self.make()
        self.assertEqual(d.caps, {"volume", "mute", "source", "power", "dsp"},
                         "no transport: play/pause/skip on the KEF go through Spotify Connect")
        from omaamp.devices.merge import DRIVER_CAPS
        self.assertEqual(DRIVER_CAPS["kef"], d.caps)


if __name__ == "__main__":
    unittest.main()
